"""Compile the SRD's wilderness encounters, high-level parties and evasion chances."""

import re
from itertools import batched

from osrlib.core.dice import _highest_total, _lowest_total, parse
from osrlib.core.tables import _SPAWN_LIMIT, WildernessGroup

from .pipetable import parse_range, parse_tables, section_prose, tables_after_heading

SOURCE_PAGES = ("Wilderness_Encounters.md", "Evasion_and_Pursuit.md")

# Additional names beyond the dungeon table's vocabulary. Resolve the printed
# names exactly, including the category prefixes that aren't in the template ids.
_LAND_ENTRIES = {
    "Boar": "boar",
    "Brigand": "brigand",
    "Camel": "camel",
    "Cat, Lion": "lion",
    "Cat, Panther": "panther",
    "Cat, Tiger": "tiger",
    "Centaur": "centaur",
    "Crab, Giant": "crab_giant",
    "Crocodile": "normal_crocodile",
    "Crocodile, Giant": "giant_crocodile",
    "Crocodile, Large": "large_crocodile",
    "Cyclops": "cyclops",
    "Dervish": "dervish",
    "Dryad": "dryad",
    "Elephant": "elephant",
    "Ferret, Giant": "ferret_giant",
    "Fish, Catfish": "giant_catfish",
    "Giant, Cloud": "cloud_giant",
    "Giant, Fire": "fire_giant",
    "Giant, Frost": "frost_giant",
    "Giant, Storm": "storm_giant",
    "Griffon": "griffon",
    "Hawk": "normal_hawk",
    "Hawk, Giant": "giant_hawk",
    "Herd Animal": ("large_herd_animal", "medium_herd_animal", "small_herd_animal_1", "small_herd_animal_2"),
    "Hippogriff": "hippogriff",
    "Horse, Wild": "wild_horse",
    # Hydra.md gives "1d8+4 heads", one equally likely template per total.
    "Hydra": tuple(f"hydra_{heads}" for heads in range(5, 13)),
    "Insect Swarm": ("insect_swarm_2", "insect_swarm_3", "insect_swarm_4"),
    "Leech, Giant": "leech_giant",
    "Lizard, Horned Chameleon": "horned_chameleon",
    "Merchant": "merchant",
    "Mule": "mule",
    "Nixie": "nixie",
    "Nomad": "nomad",
    "Pegasus": "pegasus",
    "Rat, Giant": "giant_rat",
    "Roc, Giant": "giant_roc",
    "Roc, Large": "large_roc",
    "Roc, Small": "small_roc",
    "Salamander": ("flame_salamander", "frost_salamander"),
    "Snake, Rattler": "giant_rattler",
    "Snake, Rock Python": "rock_python",
    "Snake, Spitting Cobra": "spitting_cobra",
    "Termite, Water": "swamp_termite",  # Only S - Swimmer is reachable on foot.
    "Treant": "treant",
    "Unicorn": "unicorn",
    "Wolf, Dire": "dire_wolf",
    "Wyvern": "wyvern",
}


def _columns(table: list[list[str]], sides: int) -> dict[str, list[str]]:
    header, *rows = table
    if header[0] != f"d{sides}" or [r[0] for r in rows] != [str(i) for i in range(1, sides + 1)]:
        raise ValueError(f"expected d{sides} rows in order for {header}")
    return {key: list(values) for key, *values in list(zip(*table, strict=True))[1:]}


def land_tables(page: str) -> tuple[dict, dict]:
    """Read the stacked d8 table and only the d12 columns it references on land."""
    stacked, *subtables = parse_tables(page)
    if len(stacked) != 18:
        raise ValueError("expected two stacked d8 blocks")
    # Exclude lake/river and ocean/sea. Following only land references keeps
    # flyers and swamp swimmers, but skips aerial-only and Lost World results.
    terrain = {**_columns(stacked[:9], 8), **_columns(stacked[9:], 8)}
    del terrain["Lake, River"], terrain["Ocean, Sea"]
    for label in ("City", "Settled"):
        terrain[label] = [f"{key}, {label}" if key == "C - Human" else key for key in terrain[label]]
    needed = {key for keys in terrain.values() for key in keys}
    columns = {}
    headings = re.findall(r"^## Sub-Table (\w)\b", page, re.MULTILINE)
    for code, table in zip(headings, subtables, strict=True):
        for label, names in _columns(table, 12).items():
            key = f"{code} - {label}"
            if key in needed:
                columns[key] = {"id": key, "names": names}
    if missing := needed - columns.keys():
        raise ValueError(f"unresolved wilderness columns {sorted(missing)}")
    # An override must never hide an unknown name at one of the four sea-specific cells.
    dragon = columns["1 - Dragon"]["names"]
    if dragon[7:9] != ["Hydra (or Sea Hydra)"] * 2 or dragon[10:] != ["Basilisk*", "Salamander*"]:
        raise ValueError("unexpected names in the wilderness dragon column's land overrides")
    return terrain, columns


# Match the composition sentences, keeping class, count and level tied together.
_COMPOSITIONS = {
    "High-Level Cleric": (
        r"Leader \(cleric of level (\S+)\), (\S+) clerics \(level (\S+)\), "
        r"(\S+) fighters \(level (\S+)\)"
    ),
    "High-Level Fighter": r"Leader \(fighter of level (\S+)\), (\S+) retainers \(level (\S+), any class\)",
    "High-Level Magic-User": (
        r"Leader \(magic-user of level (\S+)\), (\S+) apprentices \(magic-users of level (\S+)\), "
        r"(\S+) mercenaries \(fighters of level (\S+)\)"
    ),
}


def high_level_parties(page: str, caps: dict[str, int]) -> dict:
    """Parse and check the three high-level parties against class and spawn limits."""
    parties = {}
    for name, pattern in _COMPOSITIONS.items():
        match = re.search(r"Composition: " + pattern + r"\.", section_prose(page, name))
        if match is None:
            raise ValueError(f"cannot parse {name} composition")
        leader = name.removeprefix("High-Level ").lower().replace("-", "_")
        classes = (leader, None) if leader == "fighter" else (leader, leader, "fighter")
        roles = []
        maximum = 0
        # Each pair is (number appearing, level). The leader always appears alone.
        dice = batched((None, *match.groups()), 2, strict=True)
        for class_id, (count, level) in zip(classes, dice, strict=True):
            cap = caps[class_id] if class_id else min(caps.values())
            if _lowest_total(parse(level)) < 1 or _highest_total(parse(level)) > cap:
                raise ValueError(f"{name} level dice {level!r} outside class limits")
            if count and _lowest_total(parse(count)) < 1:
                raise ValueError(f"{name} has an empty role")
            maximum += _highest_total(parse(count)) if count else 1
            roles.append({"class_id": class_id, "count_dice": count, "level_dice": level})
        if maximum > _SPAWN_LIMIT:
            raise ValueError(f"{name} can exceed the spawn limit")
        parties[name] = roles
    return parties


def _bounds(cell: str, expected: int | None) -> tuple[int, int | None]:
    low, high = parse_range(cell.removesuffix("+"))
    if low != expected or high < low:
        raise ValueError(f"non-contiguous evasion range {cell!r}")
    return low, None if cell.endswith("+") else high + 1


def evasion(page: str) -> list[dict]:
    """Compile the wilderness percentile table into contiguous bands."""
    header, *rows = tables_after_heading(page, "In the Wilderness")[0]
    if header[0] != "Fleeing Group Size" or len(rows) != 4:
        raise ValueError("expected four evasion rows")
    bands = []
    next_size = 1
    for size, *cells in rows:
        fleeing, next_size = _bounds(size, next_size)
        next_count = 1
        for cell in cells:
            match = re.fullmatch(r"(\S+) pursuers?: (\d+)%", cell)
            if match is None:
                raise ValueError(f"cannot parse evasion cell {cell!r}")
            pursuers, next_count = _bounds(match[1], next_count)
            bands.append({"fleeing": fleeing, "pursuers": pursuers, "chance": int(match[2])})
        if len(cells) != 3 or next_count is not None:
            raise ValueError(f"incomplete evasion row {size!r}")
    if next_size is not None:
        raise ValueError("missing open-ended evasion band")
    return bands


def groups(columns: dict, monsters: list[dict], entries: dict, parties: set[str]) -> dict:
    """Resolve every reachable land cell and copy each template's wilderness count."""
    catalog = {m["id"]: m for m in monsters}
    mapping = entries | _LAND_ENTRIES
    groups = {}
    names = {name for column in columns.values() for name in column["names"]}
    for name in sorted(names - parties):
        if name not in mapping:
            raise ValueError(f"unmapped wilderness encounter {name!r}")
        ids = mapping[name]
        groups[name] = []
        for monster_id in (ids,) if isinstance(ids, str) else ids:
            if monster_id not in catalog:
                raise ValueError(f"{name!r} references unknown monster {monster_id!r}")
            count = catalog[monster_id]["number_appearing"]["lair"]
            groups[name].append(WildernessGroup(monster_id=monster_id, count=count).model_dump())
    return groups

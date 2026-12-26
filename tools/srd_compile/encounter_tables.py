"""Compile dungeon and wilderness encounters into `encounter_tables.json`.

The six dungeon level columns each have twenty d20 results. Use the count in
`Dungeon_Encounters.md` even when it differs from the monster description.
The wilderness parser shares the dungeon name map and NPC tables, but takes
monster counts from the second Number Appearing value on each monster page.

Resolve printed names through `_TABLE_ENTRIES` because a link can point to a
missing variant page or use different punctuation or encoding. For example,
"Beetle, Oil" refers to `oil_beetle` on the Giant Beetle page. Check every
ID against the compiled monster catalog after applying the name overrides.
"""

import re
from pathlib import Path

from osrlib.core.dice import _highest_total, parse
from osrlib.core.tables import _spawn_count_dice

from . import wilderness
from .overrides import apply_overrides, load_overrides
from .pipetable import parse_range, parse_tables, section_prose, tables_after_heading

SOURCE_PAGES = ("Dungeon_Encounters.md", "Adventuring_Parties.md", *wilderness.SOURCE_PAGES)

# (table id, printed column header, min level, max level or None for the open band).
_TABLES = (
    ("level_1", "Level 1", 1, 1),
    ("level_2", "Level 2", 2, 2),
    ("level_3", "Level 3", 3, 3),
    ("level_4_5", "Level 4–5", 4, 5),
    ("level_6_7", "Level 6-7", 6, 7),
    ("level_8_plus", "Level 8+", 8, None),
)

_CELL = re.compile(r"(?P<name>.+?) \((?P<count>[^)]+)\)")

# Exact (post-override) cell names → compiled monster ids. A tuple is a packed-variant
# pool: at spawn time each individual picks uniformly on the wandering stream (pinned:
# RAW leaves the pick to the referee; per-individual uniform is deterministic and
# matches the pages' "3 to 7" spreads). An unknown name is an error, so SRD drift is
# caught at compile time instead of shipping a dangling reference.
_TABLE_ENTRIES: dict[str, str | tuple[str, ...]] = {
    "Acolyte": "acolyte",
    "Ape, White": "ape_white",
    "Bandit": "bandit",
    "Basilisk": "basilisk",
    "Bear, Cave": "cave_bear",
    "Beetle, Fire": "fire_beetle",
    "Beetle, Oil": "oil_beetle",
    "Beetle, Tiger": "tiger_beetle",
    "Berserker": "berserker",
    "Black Pudding": "black_pudding",
    "Blink Dog": "blink_dog",
    "Bugbear": "bugbear",
    "Caecilia": "caecilia",
    "Carcass Crawler": "carcass_crawler",
    "Cat, Mountain Lion": "mountain_lion",
    "Chimera": "chimera",
    "Cockatrice": "cockatrice",
    "Doppelgänger": "doppelganger",
    "Dragon, Black": "black_dragon",
    "Dragon, Blue": "blue_dragon",
    "Dragon, Gold": "gold_dragon",
    "Dragon, Green": "green_dragon",
    "Dragon, Red": "red_dragon",
    "Dragon, White": "white_dragon",
    "Driver Ant": "driver_ant",
    "Dwarf": "dwarf_monster",
    "Elf": "elf_monster",
    "Gargoyle": "gargoyle",
    "Gelatinous Cube": "gelatinous_cube",
    "Ghoul": "ghoul",
    "Giant, Hill": "hill_giant",
    "Giant, Stone": "stone_giant",
    "Gnoll": "gnoll",
    "Gnome": "gnome",
    "Goblin": "goblin",
    "Golem, Amber": "amber_golem",
    "Golem, Bone": "bone_golem",
    "Gorgon": "gorgon",
    "Green Slime": "green_slime",
    "Grey Ooze": "grey_ooze",
    "Halfling": "halfling_monster",
    "Harpy": "harpy",
    "Hellhound": ("hellhound_3", "hellhound_4", "hellhound_5", "hellhound_6", "hellhound_7"),
    "Hobgoblin": "hobgoblin",
    "Killer Bee": "killer_bee",
    "Kobold": "kobold",
    "Living Statue, Crystal": "crystal_living_statue",
    "Lizard, Draco": "draco",
    "Lizard, Gecko": "gecko",
    "Lizard, Tuatara": "tuatara",
    "Lizard Man": "lizard_man",
    "Lycanthrope, Devil Swine": "devil_swine",
    "Lycanthrope, Werebear": "werebear",
    "Lycanthrope, Wereboar": "wereboar",
    "Lycanthrope, Wererat": "wererat",
    "Lycanthrope, Weretiger": "weretiger",
    "Lycanthrope, Werewolf": "werewolf",
    "Manticore": "manticore",
    "Medium": "medium",
    "Medusa": "medusa",
    "Minotaur": "minotaur",
    "Mummy": "mummy",
    "Neanderthal": "neanderthal_caveman",
    "Noble": "noble",
    "Ochre Jelly": "ochre_jelly",
    "Ogre": "ogre",
    "Orc": "orc",
    "Owl Bear": "owl_bear",
    "Pixie": "pixie",
    "Purple Worm": "purple_worm",
    "Rhagodessa": "rhagodessa",
    "Robber Fly": "robber_fly",
    "Rock Baboon": "rock_baboon",
    "Rust Monster": "rust_monster",
    "Salamander, Flame": "flame_salamander",
    "Salamander, Frost": "frost_salamander",
    "Scorpion, Giant": "scorpion_giant",
    "Shadow": "shadow",
    "Shrew, Giant": "shrew_giant",
    "Skeleton": "skeleton",
    "Snake, Cobra": "spitting_cobra",
    "Snake, Pit Viper": "pit_viper",
    "Spectre": "spectre",
    "Spider, Black Widow": "black_widow",
    "Spider, Crab": "crab_spider",
    "Spider, Tarantella": "tarantella",
    "Sprite": "sprite",
    "Stirge": "stirge",
    "Thoul": "thoul",
    "Trader": "trader",
    "Troglodyte": "troglodyte",
    "Troll": "troll",
    "Veteran": ("veteran_1", "veteran_2", "veteran_3"),
    "Vampire": ("vampire_7", "vampire_8", "vampire_9"),
    "Warp Beast": "warp_beast",
    "Weasel, Giant": "weasel_giant",
    "Wight": "wight",
    "Wolf": "normal_wolf",
    "Wraith": "wraith",
    "Zombie": "zombie",
}

# The two hydra cells compile as variant pools with `variant_dice`: the printed HD
# dice roll on the wandering stream selects the template (pinned). The pool is
# ordered so the dice minimum maps to index 0.
_HYDRA_ENTRIES: dict[str, tuple[str, tuple[str, ...]]] = {
    "Hydra 1d4+4HD": ("1d4+4", ("hydra_5", "hydra_6", "hydra_7", "hydra_8")),
    "Hydra 1d4+8HD": ("1d4+8", ("hydra_9", "hydra_10", "hydra_11", "hydra_12")),
}

# NPC adventuring party rows: kind plus the printed count dice on the cell.
_NPC_ENTRIES: dict[str, str] = {"Basic Adventurers": "basic", "Expert Adventurers": "expert"}


_NPC_CLASS_IDS = {
    "Cleric": "cleric",
    "Dwarf": "dwarf",
    "Elf": "elf",
    "Fighter": "fighter",
    "Halfling": "halfling",
    "Magic-User": "magic_user",
    "Thief": "thief",
}


def _parse_npc_tables(page: str, caps: dict[str, int]) -> dict[str, object]:
    """Parse the NPC adventurer class/level, alignment, and composition tables.

    Skip the first of two header rows on the class table. Check each possible
    expert level against the class maximum before compiling high-level parties.
    """
    tables = parse_tables(page)
    class_table = next(table for table in tables if len(table[0]) == 4 and "Level" in table[0])
    if class_table[1] != ["d8", "Class", "Basic", "Expert"]:
        raise ValueError(f"unexpected NPC class table header {class_table[1]!r}")
    rows = []
    for roll_cell, class_name, basic_dice, expert_dice in class_table[2:]:
        class_id = _NPC_CLASS_IDS[class_name]
        maximum = _highest_total(parse(expert_dice))
        if maximum > caps[class_id]:
            raise ValueError(f"NPC expert dice {expert_dice!r} exceed the {class_id} cap of {caps[class_id]}")
        rows.append(
            {"roll": int(roll_cell), "class_id": class_id, "basic_dice": basic_dice, "expert_dice": expert_dice}
        )
    alignment_table = next(table for table in tables if table[0] == ["d6", "Alignment"])
    bands = []
    for roll_cell, alignment in alignment_table[1:]:
        low, high = parse_range(roll_cell)
        bands.append({"roll_min": low, "roll_max": high, "alignment": alignment.lower()})
    compositions = []
    for heading, kind in _NPC_ENTRIES.items():
        prose = section_prose(page, heading)
        match = re.search(r"Composition: (\d+d\d+\+\d+) characters", prose)
        if match is None:
            raise ValueError(f"cannot find the {kind} composition dice")
        compositions.append({"kind": kind, "count_dice": _spawn_count_dice(match[1])})
    return {
        "npc_class_levels": rows,
        "npc_alignment": bands,
        "npc_compositions": compositions,
        "high_level_parties": wilderness.high_level_parties(page, caps),
    }


def compile_encounter_tables(
    srd_dir: Path, monsters: list[dict[str, object]], classes: list[dict[str, object]]
) -> dict[str, object]:
    """Compile the dungeon and wilderness encounter tables into the `encounter_tables.json` structure.

    Args:
        srd_dir: The directory holding the scraped SRD markdown.
        monsters: The compiled monster entries, whose ids every reference must
            resolve against.
        classes: The compiled class entries, whose level caps the NPC expert level
            dice are asserted against.

    Returns:
        A dictionary ready for `EncounterTables` validation, without the `_meta` source list.

    Raises:
        ValueError: If a printed header, cell, or count doesn't parse, a cell name
            is unmapped, or a mapped id doesn't resolve against the monster catalog.
    """
    page = (srd_dir / "Dungeon_Encounters.md").read_text(encoding="utf-8")
    printed = [
        *_columns(tables_after_heading(page, "By Level: 1–3")[0]),
        *_columns(tables_after_heading(page, "By Level: 4+")[0]),
    ]
    if [header for header, _ in printed] != [label for _, label, _, _ in _TABLES]:
        raise ValueError(f"unexpected encounter column headers: {[header for header, _ in printed]}")

    tables: list[dict[str, object]] = []
    for (table_id, label, min_level, max_level), (_, cells) in zip(_TABLES, printed, strict=True):
        rows = []
        for roll, cell in enumerate(cells, start=1):
            match = _CELL.fullmatch(cell)
            if match is None:
                raise ValueError(f"unparseable encounter cell {cell!r} in {label}")
            row: dict[str, object] = {"roll": roll, "name": match["name"]}
            count = match["count"]
            if count.isdigit():
                row["count_fixed"] = int(count)
            else:
                row["count_dice"] = count
            rows.append(row)
        tables.append({"id": table_id, "label": label, "min_level": min_level, "max_level": max_level, "rows": rows})

    # Correct printed names such as "Basic Adventures" before looking up monster and party IDs.
    terrain, columns = wilderness.land_tables((srd_dir / "Wilderness_Encounters.md").read_text(encoding="utf-8"))
    apply_overrides([*tables, *columns.values()], load_overrides("encounter_tables.json"))

    monster_ids = {str(monster["id"]) for monster in monsters}
    for table in tables:
        for row in table["rows"]:
            row["entry"] = _resolve_entry(str(row["name"]), monster_ids)
    parties_page = (srd_dir / "Adventuring_Parties.md").read_text(encoding="utf-8")
    caps = {c["id"]: c["max_level"] for c in classes if c["id"] in _NPC_CLASS_IDS.values()}
    npc = _parse_npc_tables(parties_page, caps)
    parties = _NPC_ENTRIES.keys() | npc["high_level_parties"].keys()
    return {
        "tables": tables,
        **npc,
        "wilderness_by_terrain": terrain,
        "wilderness_columns": columns,
        "wilderness_groups": wilderness.groups(columns, monsters, _TABLE_ENTRIES, parties),
        "evasion": wilderness.evasion((srd_dir / "Evasion_and_Pursuit.md").read_text(encoding="utf-8")),
    }


def _columns(table: list[list[str]]) -> list[tuple[str, list[str]]]:
    """Split one printed table into its per-level columns of twenty cells."""
    header, *rows = table
    if header[0] != "d20" or len(rows) != 20:
        raise ValueError(f"unexpected encounter table shape: header {header}, {len(rows)} rows")
    if [row[0] for row in rows] != [str(roll) for roll in range(1, 21)]:
        raise ValueError("encounter table d20 rows must run 1-20 in order")
    return [(label, [row[index] for row in rows]) for index, label in enumerate(header[1:], start=1)]


def _resolve_entry(name: str, monster_ids: set[str]) -> dict[str, object]:
    """Resolve one (post-override) cell name to its structured entry."""
    if name in _NPC_ENTRIES:
        return {"kind": "npc_party", "party_kind": _NPC_ENTRIES[name]}
    if name in _HYDRA_ENTRIES:
        variant_dice, ids = _HYDRA_ENTRIES[name]
        entry: dict[str, object] = {"kind": "monster", "monster_ids": list(ids), "variant_dice": variant_dice}
    elif name in _TABLE_ENTRIES:
        mapped = _TABLE_ENTRIES[name]
        ids = (mapped,) if isinstance(mapped, str) else mapped
        entry = {"kind": "monster", "monster_ids": list(ids)}
    else:
        raise ValueError(f"unmapped encounter cell name {name!r}")
    unresolved = [monster_id for monster_id in ids if monster_id not in monster_ids]
    if unresolved:
        raise ValueError(f"encounter cell {name!r} references unknown monster ids {unresolved}")
    return entry

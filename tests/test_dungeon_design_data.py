"""The dungeon design tables: fidelity to the SRD, the osrlib values, and the compiler's refusals.

The expected values below are the SRD's "Designing a Dungeon" page, quoted, and each test also checks
that the quoted text is still on the page, so the frozen copy and these expectations can't drift apart.
"""

import shutil
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from osrlib.core.combat import SaveCategory
from osrlib.core.dungeon_design import DungeonDesignTables, DungeonSettingRow, RoomTrapExample
from osrlib.data import load_dungeon_design_tables
from osrlib.errors import ContentValidationError

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from tools.srd_compile.dungeon_design import compile_dungeon_design, parse_room_trap  # noqa: E402
from tools.srd_compile.overrides import load_overrides  # noqa: E402

SRD_PAGE = REPO_ROOT / "srd" / "Designing_a_Dungeon.md"

SETTINGS = (
    (1, "crypt_or_tomb_complex", "Crypt or tomb complex"),
    (2, "natural_caverns", "Natural caverns"),
    (3, "settlement", "Settlement (e.g. stronghold, city)"),
    (4, "subterranean_delving", "Subterranean delving (e.g. mine)"),
    (5, "temple", "Temple"),
    (6, "tower_or_fortification", "Tower or fortification"),
)

# Each example's printed line, as the SRD's markdown has it, and its compiled values.
ROOM_TRAPS = {
    "falling_block": (
        "1. **Falling block:** Inflicts 1d10 damage (save versus petrification to avoid).",
        {"damage_dice": "1d10", "save": (SaveCategory.PARALYSIS, "negates"), "affects": "triggerer"},
    ),
    "gas": (
        "2. **Gas:** Poisonous gas fills the room (save versus poison or die).",
        {"kills": True, "poison": True, "save": (SaveCategory.DEATH, "negates"), "affects": "party"},
    ),
    "mist": ("3. **Mist:** Harmless; looks like poison gas.", {"affects": "party"}),
    "pit": (
        "4. **Pit:** Opens up beneath characters’ feet, inflicting falling damage on any who fall in",
        {"fall_feet": 10, "affects": "party"},
    ),
    "scything_blade": (
        "5. **Scything blade:** Swings from the ceiling, attacking for 1d8 damage.",
        {"damage_dice": "1d8", "affects": "triggerer"},
    ),
    "slide": (
        "6. **Slide:** Opens up beneath characters’ feet, sending them to a lower level.",
        {"slide": True, "affects": "party"},
    ),
}

# The values the SRD's words leave open, which osrlib sets in overrides.
OSRLIB_VALUES = {
    "falling_block": ("affects",),
    "gas": (),
    "mist": ("affects",),
    "pit": ("fall_feet",),
    "scything_blade": ("affects",),
    "slide": (),
}


class TestSettingsFidelity:
    def test_the_rows_match_the_srd(self):
        page = SRD_PAGE.read_text(encoding="utf-8")
        tables = load_dungeon_design_tables()
        assert [(row.roll, row.id, row.name) for row in tables.settings] == list(SETTINGS)
        for roll, _, name in SETTINGS:
            assert f"| {roll} | {name} |" in page

    def test_lookup_by_id(self):
        tables = load_dungeon_design_tables()
        assert tables.setting("temple").roll == 5
        with pytest.raises(ValueError, match="unknown dungeon setting id"):
            tables.setting("castle")


class TestRoomTrapFidelity:
    def test_the_examples_are_the_srds_six_in_order(self):
        tables = load_dungeon_design_tables()
        assert [example.id for example in tables.room_traps] == list(ROOM_TRAPS)
        assert [example.roll for example in tables.room_traps] == list(range(1, 7))

    @pytest.mark.parametrize("example_id", list(ROOM_TRAPS))
    def test_each_example_compiles_to_its_values(self, example_id: str):
        line, expected = ROOM_TRAPS[example_id]
        assert line in SRD_PAGE.read_text(encoding="utf-8")
        example = load_dungeon_design_tables().room_trap(example_id)
        assert example.name == line.split("**")[1].removesuffix(":")
        assert example.affects == expected["affects"]
        assert example.damage_dice == expected.get("damage_dice")
        assert example.kills is expected.get("kills", False)
        assert example.poison is expected.get("poison", False)
        assert example.fall_feet == expected.get("fall_feet")
        assert example.slide is expected.get("slide", False)
        save = expected.get("save")
        if save is None:
            assert example.save is None
        else:
            assert example.save is not None
            assert (example.save.category, example.save.on_save, example.save.modifier) == (*save, 0)

    @pytest.mark.parametrize("example_id", list(ROOM_TRAPS))
    def test_osrlib_values_are_overrides_with_reasons(self, example_id: str):
        assert load_dungeon_design_tables().room_trap(example_id).overrides_applied == OSRLIB_VALUES[example_id]
        reasons = {override["id"]: override["reason"] for override in load_overrides("dungeon_design.json")}
        if OSRLIB_VALUES[example_id]:
            assert "osrlib's" in reasons[example_id]
        else:
            assert example_id not in reasons

    def test_lookup_by_id(self):
        with pytest.raises(ValueError, match="unknown room trap example id"):
            load_dungeon_design_tables().room_trap("darts")


class TestCompilerRefusals:
    def test_an_unknown_clause_fails_the_build(self):
        with pytest.raises(ValueError, match="unrecognized clause 'dissolves the floor'"):
            parse_room_trap(7, "Acid", "Dissolves the floor, inflicts 1d6 damage.")

    def test_two_clauses_for_one_field_fail_the_build(self):
        with pytest.raises(ValueError, match="sets 'damage_dice' twice"):
            parse_room_trap(7, "Blades", "Inflicts 1d6 damage, attacking for 1d8 damage.")

    def test_an_example_without_affects_fails_the_build(self, tmp_path: Path):
        srd = tmp_path / "srd"
        srd.mkdir()
        shutil.copy(SRD_PAGE, srd / SRD_PAGE.name)
        overrides = [override for override in load_overrides("dungeon_design.json") if override["id"] != "mist"]
        with pytest.raises(ValueError, match="room trap 'mist' has no 'affects'"):
            compile_dungeon_design(srd, overrides)

    def test_a_fall_without_a_depth_fails_the_build(self, tmp_path: Path):
        srd = tmp_path / "srd"
        srd.mkdir()
        shutil.copy(SRD_PAGE, srd / SRD_PAGE.name)
        overrides = [override for override in load_overrides("dungeon_design.json") if override["id"] != "pit"]
        with pytest.raises(ValueError, match="room trap 'pit' falls with no 'fall_feet'"):
            compile_dungeon_design(srd, overrides)

    def test_the_compiled_dict_validates_and_matches_the_shipped_tables(self):
        compiled = compile_dungeon_design(REPO_ROOT / "srd", load_overrides("dungeon_design.json"))
        assert DungeonDesignTables.model_validate(compiled) == load_dungeon_design_tables()


class TestModelRefusals:
    def test_poison_needs_kills(self):
        with pytest.raises(ValidationError, match="needs kills=True"):
            RoomTrapExample(roll=1, id="x", name="X", affects="party", poison=True)

    def test_damage_dice_must_parse(self):
        with pytest.raises(ContentValidationError, match="invalid dice expression"):
            RoomTrapExample(roll=1, id="x", name="X", affects="party", damage_dice="lots")

    def test_rolls_must_cover_the_d6_in_order(self):
        tables = load_dungeon_design_tables()
        with pytest.raises(ValidationError, match="settings rows must cover d6 rolls 1-6 in order"):
            DungeonDesignTables(settings=tables.settings[1:], room_traps=tables.room_traps)

    def test_ids_must_be_unique(self):
        tables = load_dungeon_design_tables()
        settings = (*tables.settings[:5], DungeonSettingRow(roll=6, id="temple", name="Temple"))
        with pytest.raises(ValidationError, match="settings ids must be unique"):
            DungeonDesignTables(settings=settings, room_traps=tables.room_traps)

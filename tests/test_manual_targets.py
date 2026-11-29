"""What each manual spell usage is aimed at, from the spell's page to the player view (issue #423).

A manual usage is one the referee resolves, so the session checks nothing about its targets. A client still needs to
know whether to offer a target list: *find traps* names no target, and *remove curse* names a creature.
`SpellMode.manual_target` states it, the compiler sets it on every built-in manual usage from
`tools/srd_compile/overrides/spells.json`, and `SpellModeView.manual_target` carries it to the player view. The table
tests quote the SRD lines each value comes from.
"""

import copy
import json
import re
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

import positions_fixtures as pf
from osrlib.core.events import Visibility
from osrlib.core.spells import ManualTarget, SpellMode, SpellTemplate
from osrlib.crawl.commands import CastSpell
from osrlib.crawl.views import PlayerView
from osrlib.data import load_spells
from test_custom_spells import custom_spell, prepare, session

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from tools.srd_compile.spells import check_manual_targets  # noqa: E402

SPELLS_JSON = REPO / "src" / "osrlib" / "data" / "spells.json"
OVERRIDES = REPO / "tools" / "srd_compile" / "overrides" / "spells.json"


def _forms(spell: SpellTemplate):
    yield "normal", spell.modes
    if spell.reversed_form is not None:
        yield "reverse", spell.reversed_form.modes


def _mode(spell_id: str, key: str, *, reversed: bool = False) -> SpellMode:
    spell = load_spells().get(spell_id)
    form = spell.reversed_form if reversed else spell
    assert form is not None
    return next(mode for mode in form.modes if mode.key == key)


# ---------------------------------------------------------------------- the compiled catalog


def test_every_built_in_manual_usage_states_its_target_and_no_automated_usage_does():
    for spell in load_spells().spells:
        for form, modes in _forms(spell):
            for mode in modes:
                if mode.manual:
                    assert mode.manual_target is not None, f"{spell.id} {form} {mode.key}"
                else:
                    assert mode.manual_target is None, f"{spell.id} {form} {mode.key}"


def test_the_compiler_refuses_a_manual_usage_with_no_classification():
    entries = json.loads(SPELLS_JSON.read_text(encoding="utf-8"))["spells"]
    check_manual_targets(entries)

    unclassified = copy.deepcopy(entries)
    find_traps = next(entry for entry in unclassified if entry["id"] == "find_traps")
    del find_traps["modes"][0]["manual_target"]
    with pytest.raises(ValueError, match=r"no manual_target.*find_traps modes\.0 \(cast\)"):
        check_manual_targets(unclassified)

    reverse_unclassified = copy.deepcopy(entries)
    curse = next(entry for entry in reverse_unclassified if entry["id"] == "remove_curse_c")
    curse["reversed_form"]["modes"][0]["manual_target"] = None
    with pytest.raises(ValueError, match=r"remove_curse_c reversed_form\.modes\.0"):
        check_manual_targets(reverse_unclassified)


def test_the_compiler_refuses_a_classification_on_an_automated_usage():
    entries = json.loads(SPELLS_JSON.read_text(encoding="utf-8"))["spells"]
    sleep = next(entry for entry in entries if entry["id"] == "sleep")
    sleep["modes"][0]["manual_target"] = "creature"
    with pytest.raises(ValueError, match=r"automated modes with a manual_target.*sleep"):
        check_manual_targets(entries)


def test_each_classification_quotes_the_range_line_and_a_sentence_of_its_page():
    catalog = load_spells()
    for override in json.loads(OVERRIDES.read_text(encoding="utf-8")):
        if not any(path.endswith("manual_target") for path in override["set"]):
            continue
        spell = catalog.get(override["id"])
        match = re.match(r"manual_target: Range: (.+?)\. The page says: '(.+?)' ", override["reason"])
        assert match is not None, override["id"]
        range_line, sentence = match.groups()
        assert range_line == spell.range, override["id"]
        text = [spell.intro, *(mode.prose for _, modes in _forms(spell) for mode in modes)]
        if spell.reversed_form is not None:
            text.append(spell.reversed_form.prose)
        assert sentence in "\n".join(text), override["id"]


# ---------------------------------------------------------------------- the classifications, against the SRD

TABLE = [
    # Find_Traps.md: "**Range:** 30’", "Trapped areas are caused to magically glow with a faint blue light."
    ("find_traps", "cast", False, ManualTarget.NONE),
    # Detect_Magic (MU): "**Range:** 60’", "Enchanted objects, areas, or creatures are caused to glow."
    ("detect_magic_mu", "cast", False, ManualTarget.NONE),
    # Create_Food.md: "**Range:** Appears in the caster’s presence", "Conjures food from thin air."
    ("create_food", "cast", False, ManualTarget.NONE),
    # Read_Magic.md: "**Range:** The caster", "Allows the caster to decipher magical script or runes, as follows:"
    ("read_magic", "cast", False, ManualTarget.CASTER),
    # Commune.md: "**Range:** The caster", "This spell allows the caster to contact a divine power and ask questions."
    ("commune", "cast", False, ManualTarget.CASTER),
    # Remove_Curse (C): "**Range:** The caster or a creature touched", "This spell removes a single curse from the
    # subject."
    ("remove_curse_c", "cast", False, ManualTarget.CREATURE),
    # The reverse, curse: "Places a deleterious effect upon a creature, if it fails a save versus spells."
    ("remove_curse_c", "cast", True, ManualTarget.CREATURE),
    # Know_Alignment.md: "**Range:** 10’", "Reveals the alignment of one character, monster, object, or area within
    # range." A creature is the first the page lists.
    ("know_alignment", "cast", False, ManualTarget.CREATURE),
    # Cure_Disease.md: "**Range:** 30’", "Kill green slime: This monster is killed instantly."
    ("cure_disease", "kill_green_slime", False, ManualTarget.CREATURE),
    # Knock.md: "**Range:** 60’", "Causes locked, barred, secured, or stuck doors, gates, chests, and so forth to open."
    ("knock", "cast", False, ManualTarget.OBJECT_OR_PLACE),
    # Wall_of_Stone.md: "**Range:** 60’", "A wall of solid rock appears."
    ("wall_of_stone", "cast", False, ManualTarget.OBJECT_OR_PLACE),
    # Silence_15’_Radius.md: "**Range:** 180’", "A 15’ radius area is rendered utterly silent."
    ("silence_15_radius", "area", False, ManualTarget.OBJECT_OR_PLACE),
    # Transmute_Rock_to_Mud.md, the reverse: "Permanently changes an area of mud ... into rock."
    ("transmute_rock_to_mud", "cast", True, ManualTarget.OBJECT_OR_PLACE),
]


@pytest.mark.parametrize(("spell_id", "key", "reversed", "expected"), TABLE)
def test_a_manual_usage_is_aimed_where_its_page_says(spell_id, key, reversed, expected):
    mode = _mode(spell_id, key, reversed=reversed)
    assert mode.manual
    assert mode.manual_target is expected


def test_the_table_samples_every_classification():
    assert {expected for *_, expected in TABLE} == set(ManualTarget)


# ---------------------------------------------------------------------- the player view

BOOK = ("read_magic", "detect_magic_mu", "hold_portal", "sleep")


def _view(game) -> PlayerView:
    view = game.view(Visibility.PLAYER)
    assert isinstance(view, PlayerView)
    return view


def test_the_view_shows_each_manual_usages_target_and_none_for_an_automated_usage():
    game = session(book=BOOK)
    view = _view(game)
    shown = {spell_id: [mode.manual_target for mode in view.spell_modes[spell_id]] for spell_id in BOOK}
    assert shown == {
        "read_magic": [ManualTarget.CASTER],
        "detect_magic_mu": [ManualTarget.NONE],
        "hold_portal": [ManualTarget.OBJECT_OR_PLACE],
        "sleep": [None, None],
    }
    assert all(not mode.manual for mode in view.spell_modes["sleep"])
    document = json.loads(view.model_dump_json())
    assert document["spell_modes"]["read_magic"][0]["manual_target"] == "caster"
    assert document["spell_modes"]["sleep"][0]["manual_target"] is None


def test_the_session_accepts_a_manual_cast_with_or_without_a_target_whatever_the_value():
    """`none` is a statement for a client: the session still records a target it's given."""
    game = session(book=("detect_magic_mu", "read_magic"))
    assert prepare(game, "detect_magic_mu", "read_magic").accepted
    wren, hild = pf.named(game, "Wren"), pf.named(game, "Hild")
    assert game.execute(CastSpell(character_id=wren, spell_id="detect_magic_mu", mode="cast", targets=(hild,))).accepted
    assert game.execute(CastSpell(character_id=wren, spell_id="read_magic", mode="cast")).accepted


# ---------------------------------------------------------------------- a bundled spell in an adventure


def _bundled(manual_target: str | None) -> SpellTemplate:
    """*Remove curse* under a new id, as an author writes it, with or without `manual_target` on its usages."""
    document = custom_spell("remove_curse_mu", "unbinding").model_dump(mode="json")
    for form in (document, document["reversed_form"]):
        for mode in form["modes"]:
            if manual_target is None:
                del mode["manual_target"]
            else:
                mode["manual_target"] = manual_target
    return SpellTemplate.model_validate_json(json.dumps(document))


def test_a_bundled_manual_spell_can_state_its_target():
    spell = _bundled("creature")
    game = session(spell, book=("unbinding",))
    view = _view(game)
    assert [mode.manual_target for mode in view.spell_modes["unbinding"]] == [ManualTarget.CREATURE]
    assert [mode.manual_target for mode in view.reversed_spell_modes["unbinding"]] == [ManualTarget.CREATURE]


def test_a_bundled_manual_spell_without_the_field_loads_with_none():
    spell = _bundled(None)
    assert all(mode.manual_target is None for _, modes in _forms(spell) for mode in modes)
    game = session(spell, book=("unbinding",))
    view = _view(game)
    assert [mode.manual for mode in view.spell_modes["unbinding"]] == [True]
    assert [mode.manual_target for mode in view.spell_modes["unbinding"]] == [None]


def test_an_unknown_value_is_refused():
    with pytest.raises(ValidationError):
        SpellMode(key="cast", manual=True, manual_target="everyone")  # pyright: ignore[reportArgumentType]

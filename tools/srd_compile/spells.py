"""Parser for the 106 SRD spell pages → `spells.json`.

The manifest is the two list pages, `Cleric_Spells.md` (34 entries over levels 1 to 5)
and `Magic-User_Spells.md` (72 entries, 12 per level over levels 1 to 6), read as the
authority, exactly like `Monster_Descriptions.md` was for monsters. Spell pages are
identified by the italic level line (`*3rd Level [Magic-User Spell](...)*`), never by
the `**Duration:**`/`**Range:**` labels, which also appear on potion, hazard, and
water-vessel pages and would false-positive a label scanner.

Hazards handled here: filename encoding is inconsistent: parentheses are
single-encoded (`%28`) but the typographic foot mark `’` is double-encoded on disk
(`Silence_15%25E2%2580%2599_Radius.md`), and the list-page hrefs use single encoding
for the same files, so the href→file resolver re-encodes `%` → `%25` (the same
`quote()` mapping the monster manifest uses). Durations range from keywords through
dice and per-level arithmetic to pure prose and slash-separated dual forms; anything
unparseable keeps `kind="special"` with the raw string, so the parser never fails on
prose. *Charm person*/*charm monster* put a second `**Duration:**` label deeper in
the page. The parser takes the first. `Sticks_to_Snakes.md` and
`Conjure_Elemental.md` embed inline stat lines (`**AC** 6 [13], **HD** 1 (4hp), …`)
parsed with the Phase 2 cell parsers; the elemental blocks are matched against
`monsters.json` instead of recompiled. `Spells.md` is the single rules source.
`Rules_of_Magic.md` carries identical content and is never read.

Structured mechanics are hand-curated in `_SPELL_MECHANICS` below (the Phase 1
`_CLASS_ABILITIES` precedent), never parsed from prose; the SRD prose ships
alongside and stays the authority for narration. The compiler fails if a mechanics
id doesn't resolve to a parsed page. The nine concepts with separate `(C)` and
`(MU)` pages compile as two entries with `_c`/`_mu` suffixes (the pairs differ
mechanically); the *invisible stalker* spell page's `(MU)` marker distinguishes it
from the monster page, not a dual-class pair, so its id stays plain
`invisible_stalker`.

Each mode of a multi-mode form takes its `display_name` from the lead-in of the numbered
usage it binds, through `_LEAD_IN_VERBS`, and `_SPELL_MECHANICS` contains a written label
for every other mode of such a form. The forms in `_PROSE_DIVISIONS` describe several usages in
one passage, so the compiler divides the passage among their modes in the page's own words
and fails if the page no longer reads the way the division expects.

Each manual mode's `manual_target`, which says whether a cast names nothing, the caster, a creature, or an
object or place, comes from `overrides/spells.json`. Each override's `reason` quotes the page's **Range** line and
the sentence that says what the spell affects, and `check_manual_targets` fails the compile when a manual mode has
no value or an automated mode has one. Each automated area mode's `area_scope` param, which says whether the area
covers allies, enemies, or every creature in it, comes from the same file, and `check_area_scopes` fails the compile
when an area mode has none.
"""

import re
from pathlib import Path
from urllib.parse import quote

from . import monsters
from .pipetable import slugify, strip_emphasis, strip_links

LIST_PAGES = ("Cleric_Spells.md", "Magic-User_Spells.md")

_LIST_CLASSES = {"Cleric_Spells.md": "cleric", "Magic-User_Spells.md": "magic_user"}

_LEVEL_LINE = re.compile(r"\*(\d)(?:st|nd|rd|th) Level \[(Cleric|Magic-User) Spell\]\([^)]*\)\*")
_LEVEL_CLASSES = {"Cleric": "cleric", "Magic-User": "magic_user"}
_LIST_HEADING = re.compile(r"^## (\d)(?:st|nd|rd|th) Level$")
_LIST_ENTRY = re.compile(r"^\d+\. \[([^\]]+)\]\(/srd/index\.php/((?:[^()\s]|\([^()]*\))+)\s+\"")
_CLASS_MARKER = re.compile(r"\s*\((C|MU)\)$")
_REVERSED_HEADING = re.compile(r"^## Reversed: (.+)$")
_STAT_LINE_KEY = re.compile(r"\*\*(AC|HD|Att|THAC0|MV|SV|ML|AL|XP)\*\*")
_NUMBERED_ITEM = re.compile(r"^(\d+)\. (.+)$")

_DUAL_EXEMPT = {"invisible_stalker"}  # the (MU) marker distinguishes the monster page, not a (C) twin

_DURATION_FIXED = re.compile(r"^(?:(\d+)|(\d*d\d+(?:[+-]\d+)?)) (round|turn|day)s?( \+(\d+) per level)?$")
_DURATION_PER_LEVEL = re.compile(r"^(\d+) (round|turn|day)s? per level$")
_DURATION_CONCENTRATION = re.compile(r"^Concentration( \(up to (\d+) (round|turn|day)s?\))?$")

_RANGE_FEET = re.compile(r"^(\d+)’( around the caster)?$")
_RANGE_YARDS = re.compile(r"^(\d+) yards around the caster$")
_RANGE_PER_LEVEL = re.compile(r"^(?:(\d+)’ \+)?(\d+)’ per level$")
_TOUCH_RANGES = {
    "Touch",
    "The caster or a creature touched",
    "The caster or a creature or object touched",
}


def _mode(
    key: str,
    *,
    targeting: dict[str, object] | None = None,
    save: dict[str, object] | None = None,
    effect: dict[str, object] | None = None,
    manual: bool = False,
    usage: int | None = None,
    display_name: str = "",
) -> dict[str, object]:
    """Build one `_SPELL_MECHANICS` mode entry.

    `usage` binds a numbered item's prose. `display_name` is the label written for a mode of a
    multi-mode form whose page prints no lead-in for it, or a lead-in that isn't an instruction.
    """
    return {
        "key": key,
        "targeting": targeting,
        "save": save,
        "effect": effect,
        "manual": manual,
        "usage": usage,
        "display_name": display_name,
    }


def _cond(
    condition: str,
    *,
    params: dict[str, object] | None = None,
    modifiers: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {"kind": "condition", "condition": condition, "params": params or {}, "modifiers": modifiers or []}


def _charm_effect(person_gate: bool) -> dict[str, object]:
    params: dict[str, object] = {"excludes_undead": True, "indefinite": True, "tick": "charm_resave"}
    if person_gate:
        params["person_gate"] = True
    return _cond("charmed", params=params)


_HOLD_EFFECT_PERSON = _cond("paralysed", params={"person_gate": True, "excludes_undead": True})
_HOLD_EFFECT_ANY = _cond("paralysed", params={"excludes_undead": True})

_HOLD_MODES = [
    _mode(
        "individual",
        targeting={"mode": "single"},
        save={"category": "spells", "modifier": -2},
        effect=_HOLD_EFFECT_PERSON,
        usage=1,
        display_name="Hold an individual",
    ),
    _mode(
        "group",
        targeting={"mode": "up_to_n", "count_dice": "1d4"},
        save={"category": "spells"},
        effect=_HOLD_EFFECT_PERSON,
        usage=2,
        display_name="Hold a group",
    ),
]

_LIGHT_MODES = [
    _mode(
        "illuminate",
        targeting={"mode": "single"},
        effect={"kind": "attach_only", "params": {"effect_kind": "light", "radius_feet": 15, "brightness": "reading"}},
        usage=1,
    ),
    _mode(
        "blind",
        targeting={"mode": "single"},
        save={"category": "spells"},
        effect=_cond("blind"),
        usage=2,
    ),
    _mode(
        "cancel",
        targeting={"mode": "single"},
        effect={"kind": "cure", "cures_effect_kinds": ["darkness"]},
        usage=3,
    ),
]

_DARKNESS_MODES = [
    _mode(
        "darken",
        targeting={"mode": "single"},
        effect={
            "kind": "attach_only",
            "params": {"effect_kind": "darkness", "radius_feet": 15, "blocks_infravision": False},
        },
        display_name="Conjure darkness",
    ),
    _mode(
        "blind",
        targeting={"mode": "single"},
        save={"category": "spells"},
        effect=_cond("blind"),
        display_name="Blind a creature",
    ),
    _mode(
        "cancel",
        targeting={"mode": "single"},
        effect={"kind": "cure", "cures_effect_kinds": ["light"]},
        display_name="Cancel light",
    ),
]


def _continual_light_modes(brightness: str) -> list:
    """The modes of a *continual light*, whose light has the brightness its page states."""
    return [
        _mode(
            "illuminate",
            targeting={"mode": "single"},
            effect={
                "kind": "attach_only",
                "params": {"effect_kind": "continual_light", "radius_feet": 30, "brightness": brightness},
            },
            usage=1,
        ),
        _mode("blind", targeting={"mode": "single"}, save={"category": "spells"}, effect=_cond("blind"), usage=2),
        _mode(
            "cancel",
            targeting={"mode": "single"},
            effect={"kind": "cure", "cures_effect_kinds": ["continual_darkness"]},
            usage=3,
        ),
    ]


# The cleric's page: "The magical light is as bright as full daylight (creatures that suffer attack penalties in
# daylight are affected)." The magic-user's page: "The magical light is sufficient for reading, but is not as bright
# as daylight.", the brightness of *light*.
_CONTINUAL_LIGHT_C_MODES = _continual_light_modes("daylight")
_CONTINUAL_LIGHT_MU_MODES = _continual_light_modes("reading")

_CONTINUAL_DARKNESS_MODES = [
    _mode(
        "darken",
        targeting={"mode": "single"},
        effect={
            "kind": "attach_only",
            "params": {"effect_kind": "continual_darkness", "radius_feet": 30, "blocks_infravision": True},
        },
        display_name="Conjure darkness",
    ),
    _mode(
        "blind",
        targeting={"mode": "single"},
        save={"category": "spells"},
        effect=_cond("blind"),
        display_name="Blind a creature",
    ),
    _mode(
        "cancel",
        targeting={"mode": "single"},
        effect={"kind": "cure", "cures_effect_kinds": ["continual_light"]},
        display_name="Cancel light",
    ),
]

_PROTECTION_FROM_EVIL_MODES = [
    _mode(
        "ward",
        targeting={"mode": "self"},
        effect={
            "kind": "modifiers",
            "modifiers": [
                {"kind": "save_bonus", "value": 1, "versus_other_alignment": True},
                {"kind": "attack_penalty_of_attackers", "value": -1, "versus_other_alignment": True},
            ],
            "params": {"bars_melee_from": ("enchanted", "constructed", "summoned")},
        },
    ),
]

_PROTECTION_RADIUS_MODES = [
    _mode(
        "ward",
        targeting={"mode": "area", "shape": "sphere", "dimensions": {"radius_feet": 10}},
        effect={
            "kind": "modifiers",
            "modifiers": [
                {"kind": "save_bonus", "value": 1, "versus_other_alignment": True},
                {"kind": "attack_penalty_of_attackers", "value": -1, "versus_other_alignment": True},
            ],
            # The ward covers the caster plus the supplied allies (the caster stands
            # at the radius' center by definition); the 10' geometry is Phase 4's.
            "params": {"bars_melee_from": ("enchanted", "constructed", "summoned"), "includes_caster": True},
        },
    ),
]


def _resist_modes(element: str, targeting: dict[str, object]) -> list[dict[str, object]]:
    return [
        _mode(
            "resist",
            targeting=targeting,
            effect={
                "kind": "modifiers",
                "modifiers": [
                    {"kind": "save_bonus", "value": 2, "element": element},
                    {"kind": "damage_reduction_per_die", "value": 1, "element": element},
                ],
                "params": {"unharmed_by_nonmagical": element},
            },
        ),
    ]


# Spell id → structured mechanics: the automated census pinned by the Phase 3 plan.
# Everything absent here compiles with a single manual "cast" mode carrying the page
# prose (and a manual reversed mode when a reversed form exists), a supported cast,
# not a gap. "usage" binds a mode's prose to the page's numbered usage item.
_SPELL_MECHANICS: dict[str, dict[str, list[dict[str, object]]]] = {
    # --- damage and save-or-die -------------------------------------------------
    "magic_missile": {
        "modes": [
            _mode(
                "missiles",
                targeting={"mode": "up_to_n"},
                effect={
                    "kind": "damage",
                    "params": {
                        "dice": "1d6+1",
                        "auto_hit": True,
                        "missiles_base": 1,
                        "missiles_step": 2,
                        "missiles_per_levels": 5,
                    },
                },
            ),
        ],
    },
    "fire_ball": {
        "modes": [
            _mode(
                "damage",
                targeting={"mode": "area", "shape": "sphere", "dimensions": {"radius_feet": 20}},
                save={"category": "spells", "on_save": "half"},
                effect={"kind": "damage", "params": {"dice_per_level": "1d6", "element": "fire"}},
            ),
        ],
    },
    "lightning_bolt": {
        "modes": [
            _mode(
                "damage",
                targeting={"mode": "area", "shape": "line", "dimensions": {"length_feet": 60, "width_feet": 5}},
                save={"category": "spells", "on_save": "half"},
                effect={
                    "kind": "damage",
                    "params": {"dice_per_level": "1d6", "element": "lightning", "destructive": True},
                },
            ),
        ],
    },
    "death_spell": {
        "modes": [
            _mode(
                "kill",
                targeting={
                    "mode": "hd_budget",
                    "hd_budget_dice": "4d8",
                    "hd_cap": 7,
                    "shape": "cube",
                    "dimensions": {"side_feet": 60},
                },
                save={"category": "death"},
                effect={"kind": "kill", "params": {"excludes_undead": True}},
            ),
        ],
    },
    "disintegrate": {
        "modes": [
            _mode(
                "kill",
                targeting={"mode": "single"},
                save={"category": "death"},
                effect={"kind": "kill", "params": {"permanent": True, "destroy_equipment": True}},
            ),
        ],
    },
    # --- sleep --------------------------------------------------------------------
    "sleep": {
        "modes": [
            _mode(
                "single_4_plus",
                targeting={"mode": "single"},
                effect=_cond("asleep", params={"excludes_undead": True, "hd_count": 4, "hd_bonus_required": True}),
                usage=1,
                display_name="Put a creature with 4+1 Hit Dice to sleep",
            ),
            _mode(
                "hd_budget",
                targeting={"mode": "hd_budget", "hd_budget_dice": "2d8", "hd_cap": 4},
                effect=_cond("asleep", params={"excludes_undead": True, "excludes_hd_4_plus": True}),
                usage=2,
                display_name="Put creatures of 4 Hit Dice or lower to sleep",
            ),
        ],
    },
    # --- hold and charm -------------------------------------------------------
    "hold_person_c": {"modes": _HOLD_MODES},
    "hold_person_mu": {"modes": _HOLD_MODES},
    "hold_monster": {
        "modes": [
            _mode(
                "individual",
                targeting={"mode": "single"},
                save={"category": "spells", "modifier": -2},
                effect=_HOLD_EFFECT_ANY,
                usage=1,
                display_name="Hold an individual",
            ),
            _mode(
                "group",
                targeting={"mode": "up_to_n", "count_dice": "1d4"},
                save={"category": "spells"},
                effect=_HOLD_EFFECT_ANY,
                usage=2,
                display_name="Hold a group",
            ),
        ],
    },
    "charm_person": {
        "modes": [
            _mode(
                "charm",
                targeting={"mode": "single"},
                save={"category": "spells"},
                effect=_charm_effect(person_gate=True),
            ),
        ],
    },
    "charm_monster": {
        "modes": [
            _mode(
                "individual",
                targeting={"mode": "single", "hd_min": 4},
                save={"category": "spells"},
                effect=_charm_effect(person_gate=False),
                display_name="Charm an individual",
            ),
            _mode(
                "group",
                targeting={"mode": "up_to_n", "count_dice": "3d6", "hd_cap": 3},
                save={"category": "spells"},
                effect=_charm_effect(person_gate=False),
                display_name="Charm a group",
            ),
        ],
    },
    # --- cures and restoration ----------------------------------------------------
    "cure_light_wounds": {
        "modes": [
            _mode(
                "heal",
                targeting={"mode": "single"},
                effect={"kind": "heal", "params": {"dice": "1d6+1"}},
                usage=1,
            ),
            _mode(
                "cure_paralysis",
                targeting={"mode": "single"},
                effect={"kind": "cure", "cures_conditions": ["paralysed"]},
                usage=2,
            ),
        ],
        "reversed_modes": [
            _mode(
                "harm",
                targeting={"mode": "single"},
                effect={"kind": "damage", "params": {"dice": "1d6+1", "touch_attack": True}},
            ),
        ],
    },
    "cure_serious_wounds": {
        "modes": [
            _mode("heal", targeting={"mode": "single"}, effect={"kind": "heal", "params": {"dice": "2d6+2"}}),
        ],
        "reversed_modes": [
            _mode(
                "harm",
                targeting={"mode": "single"},
                effect={"kind": "damage", "params": {"dice": "2d6+2", "touch_attack": True}},
            ),
        ],
    },
    "cure_disease": {
        "modes": [
            _mode(
                "cure",
                targeting={"mode": "single"},
                effect={"kind": "cure", "cures_conditions": ["diseased"]},
                usage=1,
            ),
            _mode("kill_green_slime", manual=True, usage=2),
        ],
        "reversed_modes": [
            _mode(
                "afflict",
                targeting={"mode": "single"},
                save={"category": "spells"},
                effect=_cond(
                    "diseased",
                    params={
                        "effect_kind": "cause_disease",
                        "duration_dice": "2d12",
                        "duration_unit": "day",
                        "expiry": "death",
                        "healing_rest_days": 2,
                    },
                    modifiers=[{"kind": "attack_bonus", "value": -2}],
                ),
            ),
        ],
    },
    "neutralize_poison": {
        "modes": [
            _mode(
                "neutralize",
                targeting={"mode": "single"},
                effect={
                    "kind": "cure",
                    "cures_conditions": ["poisoned"],
                    "params": {"revives_poison_dead": True, "revive_window_rounds": 10},
                },
                usage=1,
                display_name="Neutralize poison on a character",
            ),
            _mode("items", manual=True, usage=2, display_name="Remove poison from an item"),
        ],
    },
    "raise_dead": {
        "modes": [
            _mode(
                "restore_life",
                targeting={"mode": "single"},
                effect={
                    "kind": "restore_life",
                    "params": {"days_per_level_above": 7, "weakness_days": 14},
                },
                usage=1,
            ),
            _mode(
                "destroy_undead",
                targeting={"mode": "single"},
                save={"category": "spells"},
                effect={"kind": "kill", "params": {"undead_only": True, "permanent": True}},
                usage=2,
            ),
        ],
        "reversed_modes": [
            _mode(
                "kill",
                targeting={"mode": "single"},
                save={"category": "death"},
                effect={"kind": "kill"},
            ),
        ],
    },
    "remove_fear": {
        "modes": [
            _mode(
                "remove",
                targeting={"mode": "single"},
                effect={
                    "kind": "cure",
                    "cures_conditions": ["afraid"],
                    "params": {"magical_fear_save": "spells", "save_bonus_per_level": 1},
                },
            ),
        ],
        "reversed_modes": [
            _mode(
                "frighten",
                targeting={"mode": "single"},
                save={"category": "spells"},
                effect=_cond("afraid"),
            ),
        ],
    },
    "stone_to_flesh": {
        "modes": [
            _mode(
                "restore",
                targeting={"mode": "single"},
                effect={"kind": "cure", "cures_conditions": ["petrified"]},
            ),
        ],
        "reversed_modes": [
            _mode(
                "petrify",
                targeting={"mode": "single"},
                save={"category": "paralysis"},
                effect=_cond("petrified", params={"permanent": True}),
            ),
        ],
    },
    # --- buffs and wards ------------------------------------------------------------
    "bless": {
        "modes": [
            _mode(
                "battle",
                targeting={"mode": "area", "shape": "square", "dimensions": {"side_feet": 20}},
                effect={
                    "kind": "modifiers",
                    "modifiers": [
                        {"kind": "attack_bonus", "value": 1},
                        {"kind": "damage_bonus", "value": 1},
                        {"kind": "morale_bonus", "value": 1},
                    ],
                },
                usage=1,
                display_name="Bless allies in battle",
            ),
            _mode("ritual", manual=True, usage=2, display_name="Bless a ritual"),
        ],
        "reversed_modes": [
            _mode(
                "battle",
                targeting={"mode": "area", "shape": "square", "dimensions": {"side_feet": 20}},
                save={"category": "spells"},
                effect={
                    "kind": "modifiers",
                    "modifiers": [
                        {"kind": "attack_bonus", "value": -1},
                        {"kind": "damage_bonus", "value": -1},
                        {"kind": "morale_bonus", "value": -1},
                    ],
                },
            ),
        ],
    },
    "striking": {
        "modes": [
            _mode(
                "enchant",
                targeting={"mode": "single"},
                effect={
                    "kind": "modifiers",
                    "modifiers": [
                        {"kind": "weapon_damage_dice_bonus", "dice": "1d6"},
                        {"kind": "counts_as_magical"},
                    ],
                },
            ),
        ],
    },
    "resist_cold": {
        "modes": _resist_modes("cold", {"mode": "area", "shape": "sphere", "dimensions": {"radius_feet": 30}})
    },
    "resist_fire": {"modes": _resist_modes("fire", {"mode": "single"})},
    "shield": {
        "modes": [
            _mode(
                "shield",
                targeting={"mode": "self"},
                effect={
                    "kind": "modifiers",
                    "modifiers": [
                        {"kind": "ac_set_vs_missile", "value": 2},
                        {"kind": "ac_set", "value": 4},
                    ],
                },
            ),
        ],
    },
    "protection_from_evil_c": {"modes": _PROTECTION_FROM_EVIL_MODES},
    "protection_from_evil_mu": {"modes": _PROTECTION_FROM_EVIL_MODES},
    "protection_from_evil_10_radius_c": {"modes": _PROTECTION_RADIUS_MODES},
    "protection_from_evil_10_radius_mu": {"modes": _PROTECTION_RADIUS_MODES},
    "protection_from_normal_missiles": {
        "modes": [
            _mode(
                "ward",
                targeting={"mode": "single"},
                effect={"kind": "modifiers", "modifiers": [{"kind": "missile_immunity_nonmagical"}]},
            ),
        ],
    },
    # --- light and darkness ---------------------------------------------------------
    "light_c": {"modes": _LIGHT_MODES, "reversed_modes": _DARKNESS_MODES},
    "light_mu": {"modes": _LIGHT_MODES, "reversed_modes": _DARKNESS_MODES},
    "continual_light_c": {"modes": _CONTINUAL_LIGHT_C_MODES, "reversed_modes": _CONTINUAL_DARKNESS_MODES},
    "continual_light_mu": {"modes": _CONTINUAL_LIGHT_MU_MODES, "reversed_modes": _CONTINUAL_DARKNESS_MODES},
    # --- silence, web, dispel, feeblemind -----------------------------------------
    "silence_15_radius": {
        "modes": [
            _mode(
                "creature",
                targeting={"mode": "single"},
                save={"category": "spells"},
                effect=_cond("silenced", params={"effect_kind": "silence", "radius_feet": 15}),
                display_name="Silence a creature",
            ),
            _mode("area", manual=True, display_name="Silence an area"),
        ],
    },
    "web": {
        "modes": [
            _mode(
                "entangle",
                targeting={"mode": "area", "shape": "cube", "dimensions": {"side_feet": 10}},
                effect=_cond(
                    "entangled",
                    params={
                        "effect_kind": "web",
                        "escape_dice": "2d4",
                        "escape_unit": "turn",
                        "augmented_strength_rounds": 4,
                        "giant_strength_rounds": 2,
                    },
                ),
            ),
        ],
    },
    # --- doors: the session applies a `door` effect to the door the cast names --------------------
    "knock": {
        "modes": [
            _mode("cast", targeting={"mode": "single"}, effect={"kind": "door", "params": {"door_effect": "knock"}}),
        ],
    },
    "hold_portal": {
        "modes": [
            _mode(
                "cast", targeting={"mode": "single"}, effect={"kind": "door", "params": {"door_effect": "hold_portal"}}
            ),
        ],
    },
    "wizard_lock": {
        "modes": [
            _mode(
                "cast", targeting={"mode": "single"}, effect={"kind": "door", "params": {"door_effect": "wizard_lock"}}
            ),
        ],
    },
    "dispel_magic": {
        "modes": [
            _mode(
                "dispel",
                targeting={"mode": "area", "shape": "cube", "dimensions": {"side_feet": 20}},
                effect={"kind": "dispel", "params": {"survival_pct_per_level": 5}},
            ),
        ],
    },
    "feeblemind": {
        "modes": [
            _mode(
                "feeblemind",
                targeting={"mode": "single"},
                save={"category": "spells", "modifier": -4},
                effect=_cond("feebleminded", params={"permanent": True, "arcane_caster_only": True}),
            ),
        ],
    },
    # --- attach-only census -----------------------------------------------------
    "haste": {
        "modes": [
            _mode(
                "haste",
                targeting={
                    "mode": "up_to_n",
                    "count": 24,
                    "shape": "sphere",
                    "dimensions": {"radius_feet": 30},
                    # "Up to 24 creatures in a 30’ radius area are enchanted": a cell has nothing to speed up.
                    "creatures_only": True,
                },
                effect={
                    "kind": "attach_only",
                    "params": {"effect_kind": "haste", "attacks_multiplier": 2, "movement_multiplier": 2},
                },
            ),
        ],
    },
    "invisibility": {
        "modes": [
            _mode(
                "invisibility",
                targeting={"mode": "single"},
                effect=_cond("invisible", params={"effect_kind": "invisibility", "broken_by_attack_or_cast": True}),
            ),
        ],
    },
    "invisibility_10_radius": {
        "modes": [
            _mode(
                "invisibility",
                targeting={"mode": "area", "shape": "sphere", "dimensions": {"radius_feet": 10}},
                effect=_cond("invisible", params={"effect_kind": "invisibility", "broken_by_attack_or_cast": True}),
            ),
        ],
    },
    "mirror_image": {
        "modes": [
            _mode(
                "images",
                targeting={"mode": "self"},
                effect={"kind": "attach_only", "params": {"effect_kind": "mirror_image", "images_dice": "1d4"}},
            ),
        ],
    },
    "confusion": {
        "modes": [
            _mode(
                "confuse",
                targeting={
                    "mode": "up_to_n",
                    "count_dice": "3d6",
                    "shape": "sphere",
                    "dimensions": {"radius_feet": 30},
                },
                effect=_cond(
                    "confused",
                    params={
                        "behaviour_dice": "2d6",
                        "behaviour_table": ("2-5:attack_caster_group", "6-8:no_action", "9-12:attack_own_group"),
                        # "2+1 HD or greater" re-saves each round: HD count 3+, or
                        # count 2 with a positive fixed modifier (the sleep pin's
                        # count-plus-bonus vocabulary); "2 HD or lower" never saves.
                        "resave_hd_min_count": 3,
                        "resave_at_hd_count_2_with_bonus": True,
                        "resave_category": "spells",
                        "resave_interval": "round",
                    },
                ),
            ),
        ],
    },
    "anti_magic_shell": {
        "modes": [
            _mode(
                "shell",
                targeting={"mode": "self"},
                effect={
                    "kind": "attach_only",
                    "params": {
                        "effect_kind": "anti_magic_shell",
                        "blocks_casting": True,
                        "blocks_spell_effects": True,
                    },
                },
            ),
        ],
    },
    "infravision": {
        "modes": [
            _mode(
                "grant",
                # Range: "The caster or a creature touched". A cell has no eyes to grant infravision to.
                targeting={"mode": "single", "creatures_only": True},
                effect={"kind": "attach_only", "params": {"effect_kind": "infravision", "range_feet": 60}},
            ),
        ],
    },
    "fly": {
        "modes": [
            _mode(
                "grant",
                # Range: "The caster or a creature touched", and "The subject gains the ability to fly".
                targeting={"mode": "single", "creatures_only": True},
                effect={"kind": "attach_only", "params": {"effect_kind": "fly", "rate_feet": 360}},
            ),
        ],
    },
    "levitate": {
        "modes": [
            _mode(
                "grant",
                targeting={"mode": "self"},
                effect={"kind": "attach_only", "params": {"effect_kind": "levitate", "rate_feet_per_round": 60}},
            ),
        ],
    },
    "water_breathing": {
        "modes": [
            _mode(
                "grant",
                # "Bestows the ability to breathe water upon a single subject."
                targeting={"mode": "single", "creatures_only": True},
                effect={"kind": "attach_only", "params": {"effect_kind": "water_breathing"}},
            ),
        ],
    },
}

# Spell id → the range the reverse's text states, as the page would print it on a range line. The range line
# belongs to the normal form, so a reverse that reaches a different distance says so in its text: *cause fear*
# "Causes a target within 120’ to flee". The compiler fails if the reverse's text no longer says "within" the
# range, or if another reverse's text names a distance "within" that this table lacks.
_REVERSED_RANGES = {"remove_fear": "120’"}
_WITHIN_DISTANCE = re.compile(r"\bwithin (\d+’)")


def _reversed_range(spell_id: str, reversed_body: str) -> tuple[str | None, dict[str, object] | None]:
    """Return the reverse's own `(range, range spec)`, or `(None, None)` when the normal form's range covers it."""
    printed = _REVERSED_RANGES.get(spell_id)
    stated = _WITHIN_DISTANCE.findall(reversed_body)
    if printed is None:
        if stated:
            raise ValueError(f"{spell_id}'s reverse states a range within {stated}, but _REVERSED_RANGES lacks it")
        return None, None
    if stated != [printed]:
        raise ValueError(f"{spell_id}'s reverse no longer states its range as within {printed}: {reversed_body!r}")
    return printed, _parse_range(printed)


_CONJURED_MONSTER_PAGES = {"sticks_to_snakes": "Sticks_to_Snakes.md", "conjure_elemental": "Conjure_Elemental.md"}

_ELEMENTAL_IDS = {
    "Air Elemental": "air_elemental_greater",
    "Earth Elemental": "earth_elemental_greater",
    "Fire Elemental": "fire_elemental_greater",
    "Water Elemental": "water_elemental_greater",
}


def _manifest(srd_dir: Path) -> list[tuple[str, str, int, str]]:
    """Return the list-page inventory: `(display name, filename, level, spell_list)`."""
    entries = []
    for list_page in LIST_PAGES:
        spell_list = _LIST_CLASSES[list_page]
        level = None
        for line in (srd_dir / list_page).read_text(encoding="utf-8").splitlines():
            heading = _LIST_HEADING.match(line.strip())
            if heading:
                level = int(heading[1])
                continue
            entry = _LIST_ENTRY.match(line.strip())
            if entry and level is not None:
                filename = quote(entry[2], safe="_.-") + ".md"
                entries.append((entry[1], filename, level, spell_list))
    return entries


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", strip_emphasis(strip_links(text))).strip()


def _parse_duration(raw: str) -> tuple[dict[str, object], dict[str, object] | None, str | None]:
    """Parse a Duration value into `(normal spec, reversed spec, reversed raw)`.

    Slash-separated dual forms (`Instant / Permanent (curse)`) split across the
    normal and reversed forms; the parenthetical names the reversed spell and is
    dropped before parsing.
    """
    parts = [part.strip() for part in strip_emphasis(raw).split(" / ")]
    if len(parts) == 2:
        reversed_raw = parts[1]
        normal = _parse_single_duration(re.sub(r"\s*\([^)]*\)$", "", parts[0]).strip())
        reverse = _parse_single_duration(re.sub(r"\s*\([^)]*\)$", "", parts[1]).strip())
        return normal, reverse, reversed_raw
    return _parse_single_duration(parts[0]), None, None


def _parse_single_duration(text: str) -> dict[str, object]:
    if text.lower() == "instant":
        return {"kind": "instant"}
    if text.startswith("Permanent"):
        return {"kind": "permanent"}
    concentration = _DURATION_CONCENTRATION.fullmatch(text)
    if concentration:
        spec: dict[str, object] = {"kind": "concentration"}
        if concentration[2]:
            spec["concentration_cap_amount"] = int(concentration[2])
            spec["concentration_cap_unit"] = concentration[3]
        return spec
    per_level = _DURATION_PER_LEVEL.fullmatch(text)
    if per_level:
        return {"kind": "fixed", "unit": per_level[2], "amount": 0, "per_level": int(per_level[1])}
    fixed = _DURATION_FIXED.fullmatch(text)
    if fixed:
        spec = {"kind": "fixed", "unit": fixed[3]}
        if fixed[1]:
            spec["amount"] = int(fixed[1])
        else:
            spec["dice"] = fixed[2]
        if fixed[4]:
            spec["per_level"] = int(fixed[5])
        return spec
    return {"kind": "special"}


def _parse_range(raw: str) -> dict[str, object]:
    text = strip_emphasis(raw).strip()
    if text == "The caster":
        return {"kind": "caster"}
    if text in _TOUCH_RANGES:
        return {"kind": "touch"}
    feet = _RANGE_FEET.fullmatch(text)
    if feet:
        return {"kind": "feet", "feet": int(feet[1])}
    yards = _RANGE_YARDS.fullmatch(text)
    if yards:
        return {"kind": "yards", "feet": int(yards[1]) * 3}
    per_level = _RANGE_PER_LEVEL.fullmatch(text)
    if per_level:
        spec: dict[str, object] = {"kind": "per_level", "per_level_feet": int(per_level[2])}
        if per_level[1]:
            spec["feet"] = int(per_level[1])
        return spec
    return {"kind": "special"}


def _parse_stat_line(line: str) -> dict[str, str]:
    """Split an inline stat line (`**AC** 6 [13], **HD** 1 (4hp), …`) into cells."""
    parts = _STAT_LINE_KEY.split(line)
    cells: dict[str, str] = {}
    for index in range(1, len(parts), 2):
        cells[parts[index]] = strip_links(parts[index + 1]).strip().strip(",").strip()
    expected = {"AC", "HD", "Att", "THAC0", "MV", "SV", "ML", "AL", "XP"}
    if set(cells) != expected:
        raise ValueError(f"stat line is missing keys {expected - set(cells)}: {line!r}")
    return cells


def _stat_line_template(name: str, page: str, intro: str, cells: dict[str, str]) -> dict[str, object]:
    """Build a monster-template dict from an inline stat line.

    Number appearing and treasure are not printed on spell pages: number appearing
    compiles as `see below` (the spell's own dice govern it) and treasure as none.
    """
    xp_match = re.match(r"(\d+)", cells["XP"])
    if xp_match is None:
        raise ValueError(f"unparseable stat-line XP {cells['XP']!r}")
    thac0_match = re.fullmatch(r"(\d+) \[([+-]?\d+)\]", cells["THAC0"])
    if thac0_match is None:
        raise ValueError(f"unparseable stat-line THAC0 {cells['THAC0']!r}")
    return {
        "id": slugify(name),
        "name": name,
        **monsters.names(name, slugify(name)),
        "page": page,
        "intro": intro,
        **monsters._parse_ac(cells["AC"]),
        "hit_dice": monsters._parse_hd(cells["HD"]),
        "attacks": monsters._parse_attacks(cells["Att"]),
        "thac0": int(thac0_match[1]),
        "attack_bonus": int(thac0_match[2]),
        "movement": monsters._parse_movement(cells["MV"]),
        "saves": monsters._parse_saves(cells["SV"]),
        "morale": int(cells["ML"]),
        "morale_alternates": [],
        "alignment": monsters._parse_alignment(cells["AL"]),
        "xp": int(xp_match[1]),
        "xp_notes": [],
        "number_appearing": {
            "dungeon": {"dice": None, "fixed": None, "see_below": True},
            "lair": {"dice": None, "fixed": None, "see_below": True},
        },
        "treasure": {
            "letters": [],
            "parenthetical": [],
            "extra_gp": 0,
            "multiplier": 1,
            "special": [],
            "see_below": False,
        },
        "abilities": [],
        "defenses": {"harmed_only_by": [], "reductions": [], "energy": {}, "condition_immunities": []},
        "categories": [],
    }


class _ParsedPage:
    """One spell page's parsed pieces, before mechanics are merged in."""

    def __init__(self, filename: str, text: str) -> None:
        self.filename = filename
        lines = text.splitlines()
        title = strip_links(lines[0].lstrip("# ").strip())
        marker_match = _CLASS_MARKER.search(title)
        self.class_marker = marker_match[1].lower() if marker_match else None
        if marker_match:
            title = title[: marker_match.start()].strip()
        level_match = next((m for line in lines for m in [_LEVEL_LINE.search(line)] if m), None)
        if level_match is None:
            raise ValueError(f"{filename} has no spell level line")
        self.level = int(level_match[1])
        self.spell_list = _LEVEL_CLASSES[level_match[2]]
        self.duration_raw = self._first_label(lines, "Duration")
        self.range_raw = self._first_label(lines, "Range")

        reversed_index = next((index for index, line in enumerate(lines) if _REVERSED_HEADING.match(line)), None)
        self.reversed_name: str | None = None
        reversed_lines: list[str] = []
        if reversed_index is not None:
            self.reversed_name = _clean(_REVERSED_HEADING.match(lines[reversed_index])[1])
            reversed_lines = lines[reversed_index + 1 :]
            lines = lines[:reversed_index]
        # The title's reversed parenthetical (abbreviated forms like "Cause Lt.
        # Wounds") is dropped from the name, because the reversed section heading carries
        # the full reversed name.
        if self.reversed_name is not None:
            title = re.sub(r"\s*\([^)]*\)$", "", title).strip()
        self.name = title
        self.base_id = slugify(title)

        range_index = next(index for index, line in enumerate(lines) if line.startswith("**Range:**"))
        self.usages, self.body, self.intro, self.stat_lines, self.after_usages = self._parse_body(
            lines[range_index + 1 :]
        )
        self.reversed_usages, self.reversed_body, _, _, self.reversed_after_usages = self._parse_body(reversed_lines)

    @staticmethod
    def _first_label(lines: list[str], label: str) -> str:
        for line in lines:
            if line.startswith(f"**{label}:**"):
                return _clean(line.split(":**", 1)[1])
        raise ValueError(f"no {label} label found")

    @staticmethod
    def _parse_body(
        lines: list[str],
    ) -> tuple[dict[int, str], str, str, list[tuple[str | None, str]], list[str]]:
        """Split body lines into numbered usages, joined prose, the intro, stat lines, and the text after the usages.

        The prose keeps every line of text the page prints: its paragraphs and list items, its headings as
        lines of their own, each row of a pipe table in pipe syntax, and each stat line. Only the contents list
        and the horizontal rules are left out. The text after the usages is the prose lines that follow the last
        numbered usage, which is empty on a page with no usages.
        """
        usages: dict[int, str] = {}
        prose: list[str] = []
        stat_lines: list[tuple[str | None, str]] = []
        heading: str | None = None
        in_contents = False
        last_usage_index: int | None = None
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("#"):
                heading_text = stripped.lstrip("# ").strip()
                in_contents = heading_text == "Contents"
                if not in_contents:
                    heading = heading_text
                    prose.append(_clean(heading_text))
                continue
            if in_contents or not stripped or stripped == "---":
                continue
            if stripped.startswith("|"):
                prose.append(_clean(stripped))
                continue
            if stripped.startswith("**AC**"):
                stat_lines.append((heading, stripped))
                # Only the bold markers go: an asterisk after the Hit Dice, like `12*`, is data.
                prose.append(re.sub(r"\s+", " ", strip_links(stripped).replace("**", "")).strip())
                continue
            numbered = _NUMBERED_ITEM.match(stripped)
            if numbered:
                usages[int(numbered[1])] = _clean(numbered[2])
            cleaned = _clean(re.sub(r"^- ", "", stripped))
            if cleaned:
                prose.append(cleaned)
                if numbered:
                    last_usage_index = len(prose) - 1
        body = "\n".join(prose)
        intro = prose[0] if prose else ""
        after_usages = prose[last_usage_index + 1 :] if last_usage_index is not None else []
        return usages, body, intro, stat_lines, after_usages


_LEAD_IN = re.compile(r"^(?P<verb>[A-Z][a-z]+)(?P<rest>[^:.\n]*): ")

# The first word of a usage's lead-in → the instruction verb its label starts with. The SRD prints most
# lead-ins as gerunds ("Blinding a creature:") and a few as instructions already ("Kill green slime:").
# A lead-in whose first word is missing here names a situation or a subject ("Battle:", "Against a
# group:", "Characters:"), so that mode's label is written in `_SPELL_MECHANICS` from the page's words.
_LEAD_IN_VERBS = {
    "Blinding": "Blind",
    "Cancelling": "Cancel",
    "Conjuring": "Conjure",
    "Cure": "Cure",
    "Curing": "Cure",
    "Destroy": "Destroy",
    "Healing": "Heal",
    "Kill": "Kill",
    "Restore": "Restore",
}


def _lead_in_label(prose: str) -> str:
    """Return the instruction a usage's lead-in gives, like "Blind a creature", or "" when it gives none."""
    match = _LEAD_IN.match(prose)
    if match is None or match["verb"] not in _LEAD_IN_VERBS:
        return ""
    return _LEAD_IN_VERBS[match["verb"]] + match["rest"]


_SLEEP_HD_RULES = "When targeting creatures of 4 HD or less, the following rules apply:"
_SLEEP_SHARED_RULES = ("Killing:", "Awakening:")
_RAISE_DEAD_STIPULATIONS = "Restoring life:"


def _divide_sleep_rules(after_usages: list[str]) -> dict[str, list[str]]:
    """Give *sleep*'s rules for creatures of 4 HD or less to `hd_budget`, and its last two rules to both modes.

    The page introduces the first rules with "When targeting creatures of 4 HD or less", so they cover only the
    mode that targets those creatures. The **Killing** and **Awakening** rules that follow cover any creature
    the spell puts to sleep.
    """
    shared_start = next((i for i, line in enumerate(after_usages) if line.startswith(_SLEEP_SHARED_RULES[0])), None)
    if (
        shared_start is None
        or not after_usages
        or after_usages[0] != _SLEEP_HD_RULES
        or tuple(line.split(":", 1)[0] + ":" for line in after_usages[shared_start:]) != _SLEEP_SHARED_RULES
    ):
        raise ValueError(
            f"sleep no longer prints its HD rules and then its killing and awakening rules: {after_usages}"
        )
    shared = after_usages[shared_start:]
    return {"single_4_plus": shared, "hd_budget": after_usages}


def _divide_raise_dead_stipulations(after_usages: list[str]) -> dict[str, list[str]]:
    """Give the stipulations for restoring life to `restore_life` alone, whose usage line ends "See below."."""
    if not after_usages or not after_usages[0].startswith(_RAISE_DEAD_STIPULATIONS):
        raise ValueError(f"raise dead no longer follows its usages with its stipulations: {after_usages}")
    return {"restore_life": after_usages, "destroy_undead": []}


# (spell id, reversed) → the function that divides the text after a form's numbered usages among the modes
# bound to them. A form missing here gives that text to each of its usage-bound modes whole, as the
# **Restrictions** line of *hold person* covers both of its modes.
_AFTER_USAGE_DIVISIONS = {
    ("sleep", False): _divide_sleep_rules,
    ("raise_dead", False): _divide_raise_dead_stipulations,
}


def _after_usages_by_mode(
    spell_id: str, reversed_form: bool, bound_keys: list[str], after_usages: list[str]
) -> dict[str, list[str]]:
    """Return the lines of text after the usages that each usage-bound mode's prose ends with.

    A form with no usage-bound mode needs none, because each of its modes has the whole body.

    Raises:
        ValueError: If a division names other modes than the usage-bound ones, or a line of the text
            reaches no mode.
    """
    if not after_usages or not bound_keys:
        return {}
    divide = _AFTER_USAGE_DIVISIONS.get((spell_id, reversed_form))
    if divide is None:
        return {key: after_usages for key in bound_keys}
    parts = divide(after_usages)
    if set(parts) != set(bound_keys):
        raise ValueError(f"{spell_id}: the text after the usages divides into {sorted(parts)}, not {bound_keys}")
    reached = {line for lines in parts.values() for line in lines}
    if reached != set(after_usages):
        raise ValueError(f"{spell_id}: lines after the usages reach no mode: {set(after_usages) - reached}")
    return parts


def _build_modes(
    spell_id: str,
    reversed_form: bool,
    raw_modes: list[dict[str, object]],
    usages: dict[int, str],
    body: str,
    after_usages: list[str],
) -> list[dict[str, object]]:
    """Build one form's modes, labelling each mode of a multi-mode form.

    A mode bound to a usage whose lead-in gives an instruction takes its label from the lead-in, and
    every other mode of a multi-mode form takes the label written in `_SPELL_MECHANICS`. The mode of a
    single-mode form compiles with an empty label, which `SpellMode` fills from the key.

    A mode bound to a usage has that usage's line as its prose, followed by the lines of text after the
    usages that cover it, which `_after_usages_by_mode` chooses. Every other mode has the form's whole body.

    Raises:
        ValueError: If a mode binds a usage the page lacks, a written label stands in for a lead-in's,
            a mode of a multi-mode form ends with no label or with a sibling's label, or the text after the
            usages doesn't divide among the usage-bound modes.
    """
    multi_mode = len(raw_modes) > 1
    bound_keys = [str(raw["key"]) for raw in raw_modes if isinstance(raw.get("usage"), int)]
    after_by_mode = _after_usages_by_mode(spell_id, reversed_form, bound_keys, after_usages)
    modes = []
    for raw in raw_modes:
        usage = raw.get("usage")
        if isinstance(usage, int) and usage not in usages:
            raise ValueError(f"mode {raw['key']!r} binds usage {usage}, but the page has usages {sorted(usages)}")
        prose = "\n".join([usages[usage], *after_by_mode.get(str(raw["key"]), [])]) if isinstance(usage, int) else body
        lead_in = _lead_in_label(usages[usage]) if isinstance(usage, int) else ""
        written = raw["display_name"]
        if lead_in and written:
            raise ValueError(f"{spell_id} mode {raw['key']!r} has a written label, but its lead-in gives {lead_in!r}")
        if written and not multi_mode:
            raise ValueError(f"{spell_id} mode {raw['key']!r} is its form's only mode, so its label comes from its key")
        display_name = (lead_in or written) if multi_mode else ""
        if multi_mode and not display_name:
            raise ValueError(f"{spell_id} mode {raw['key']!r} has no lead-in and no written label")
        modes.append(
            {
                "key": raw["key"],
                "display_name": display_name,
                "targeting": raw["targeting"],
                "save": raw["save"],
                "effect": raw["effect"],
                "manual": raw["manual"],
                "prose": prose,
            }
        )
    labels = [mode["display_name"] for mode in modes]
    if len(set(labels)) != len(labels):
        raise ValueError(f"{spell_id}: two modes of one form have the same label: {labels}")
    return modes


def _default_mode(body: str) -> dict[str, object]:
    return {"key": "cast", "targeting": None, "save": None, "effect": None, "manual": True, "prose": body}


_DARKNESS_PASSAGE = re.compile(
    r"(?P<darken>.+?) (?P<like>Like [^,]+, it may alternatively be used to) (?P<blind>blind creatures) "
    r"or to (?P<cancel>dispel an? [^.]+ spell)\.",
    re.DOTALL,
)
_CHARM_MONSTER_PASSAGE = re.compile(
    r"(?P<lead>This spell places a charm upon) either (?P<group>3d6 creatures of 3 HD or less) "
    r"or (?P<individual>a single creature of more than 3 HD)\.(?P<rest>.*)",
    re.DOTALL,
)
_SILENCE_UPON_A_CREATURE = "Casting upon a creature:"


def _divide_darkness(passage: str) -> dict[str, str]:
    """Divide the reverse of *light* or *continual light* among its three modes.

    The passage describes the darkness, then offers both other usages in one sentence: "Like light, it may
    alternatively be used to blind creatures or to dispel a light spell." The `darken` mode takes the
    description, and `blind` and `cancel` each take the sentence's shared opening with their own alternative.
    """
    match = _DARKNESS_PASSAGE.fullmatch(passage)
    if match is None:
        raise ValueError(f"the reverse no longer offers its two alternative usages in one sentence: {passage!r}")
    return {
        "darken": match["darken"],
        "blind": f"{match['like']} {match['blind']}.",
        "cancel": f"{match['like']} {match['cancel']}.",
    }


def _divide_charm_monster(passage: str) -> dict[str, str]:
    """Give each mode of *charm monster* its alternative from the first sentence, then the rest of the page."""
    match = _CHARM_MONSTER_PASSAGE.fullmatch(passage)
    if match is None:
        raise ValueError(f"charm monster no longer opens with its two alternatives: {passage!r}")
    return {
        "individual": f"{match['lead']} {match['individual']}.{match['rest']}",
        "group": f"{match['lead']} {match['group']}.{match['rest']}",
    }


def _divide_silence(passage: str) -> dict[str, str]:
    """Give the `area` mode of *silence 15' radius* the page without its last bullet, which covers `creature`.

    The `creature` mode keeps the whole page, because the area that moves with the creature is the same
    silent area the earlier lines describe.
    """
    *area, upon = passage.split("\n")
    if not upon.startswith(_SILENCE_UPON_A_CREATURE) or any(_SILENCE_UPON_A_CREATURE in line for line in area):
        raise ValueError(f"silence no longer ends with its {_SILENCE_UPON_A_CREATURE!r} bullet: {passage!r}")
    return {"creature": passage, "area": "\n".join(area)}


# (spell id, reversed) → the function that divides the form's one passage among its modes. A form here
# describes several usages in one passage, so without a division every mode would have the same prose.
_PROSE_DIVISIONS = {
    ("light_c", True): _divide_darkness,
    ("light_mu", True): _divide_darkness,
    ("continual_light_c", True): _divide_darkness,
    ("continual_light_mu", True): _divide_darkness,
    ("charm_monster", False): _divide_charm_monster,
    ("silence_15_radius", False): _divide_silence,
}


def _divide_prose(spell_id: str, reversed_form: bool, modes: list[dict[str, object]], passage: str) -> None:
    """Replace each mode's prose with its part of the form's passage, for the forms in `_PROSE_DIVISIONS`."""
    divide = _PROSE_DIVISIONS.get((spell_id, reversed_form))
    if divide is None:
        return
    parts = divide(passage)
    if set(parts) != {mode["key"] for mode in modes}:
        raise ValueError(f"{spell_id}: the prose divides into {sorted(parts)}, not the form's modes")
    for mode in modes:
        mode["prose"] = parts[mode["key"]]


def compile_spells(srd_dir: Path, monster_entries: list[dict[str, object]]) -> dict[str, object]:
    """Compile the spell pages into the `spells.json` structure (sans `_meta`).

    Args:
        srd_dir: The directory holding the scraped SRD markdown.
        monster_entries: The compiled `monsters.json` entries, for validating
            *conjure elemental*'s references.

    Returns:
        The raw dict ready for `SpellCatalog` validation, entries sorted by id.
    """
    entries = _manifest(srd_dir)
    if len(entries) != 106:
        raise ValueError(f"expected 106 spell list entries, found {len(entries)}")
    counts = {"cleric": 0, "magic_user": 0}
    for _, _, _, spell_list in entries:
        counts[spell_list] += 1
    if counts != {"cleric": 34, "magic_user": 72}:
        raise ValueError(f"unexpected list census: {counts}")

    pages: list[_ParsedPage] = []
    for display_name, filename, level, spell_list in entries:
        page = _ParsedPage(filename, (srd_dir / filename).read_text(encoding="utf-8"))
        if page.level != level or page.spell_list != spell_list:
            raise ValueError(
                f"{filename}: level line says {page.spell_list} {page.level}, "
                f"list says {spell_list} {level} ({display_name!r})"
            )
        pages.append(page)

    reversed_count = sum(1 for page in pages if page.reversed_name is not None)
    parenthesized = sum(1 for display_name, _, _, _ in entries if display_name.endswith(")"))
    if reversed_count != 16 or parenthesized != 16:
        raise ValueError(f"expected 16 reversible spells, found {reversed_count} sections / {parenthesized} entries")

    # Dual-page suffixing: base ids appearing on both lists take _c/_mu.
    by_base: dict[str, list[_ParsedPage]] = {}
    for page in pages:
        by_base.setdefault(page.base_id, []).append(page)
    duals = {base: group for base, group in by_base.items() if len(group) == 2}
    if len(duals) != 9:
        raise ValueError(f"expected 9 dual-page concepts, found {len(duals)}: {sorted(duals)}")
    ids: dict[str, str] = {}
    for page in pages:
        if page.base_id in duals:
            if page.class_marker not in ("c", "mu"):
                raise ValueError(f"{page.filename} is one of a dual pair but carries no (C)/(MU) marker")
            ids[page.filename] = f"{page.base_id}_{page.class_marker}"
        else:
            if page.class_marker is not None and page.base_id not in _DUAL_EXEMPT:
                raise ValueError(f"{page.filename} carries a class marker but has no twin")
            ids[page.filename] = page.base_id

    known_ids = set(ids.values())
    unknown_mechanics = set(_SPELL_MECHANICS) - known_ids
    if unknown_mechanics:
        raise ValueError(f"_SPELL_MECHANICS ids do not resolve to parsed pages: {sorted(unknown_mechanics)}")
    reversible_ids = {ids[page.filename] for page in pages if page.reversed_name is not None}
    if set(_REVERSED_RANGES) - reversible_ids:
        raise ValueError(
            f"_REVERSED_RANGES ids are not reversible spells: {sorted(set(_REVERSED_RANGES) - reversible_ids)}"
        )

    monster_ids = {entry["id"]: entry for entry in monster_entries}
    spells = []
    for page in pages:
        spell_id = ids[page.filename]
        duration_spec, reversed_duration_spec, reversed_duration_raw = _parse_duration(page.duration_raw)
        mechanics = _SPELL_MECHANICS.get(spell_id, {})
        raw_modes = mechanics.get("modes")
        modes = (
            _build_modes(spell_id, False, raw_modes, page.usages, page.body, page.after_usages)
            if raw_modes
            else [_default_mode(page.body)]
        )
        _divide_prose(spell_id, False, modes, page.body)
        entry: dict[str, object] = {
            "id": spell_id,
            "name": page.name,
            "spell_list": page.spell_list,
            "level": page.level,
            "duration": page.duration_raw,
            "duration_spec": duration_spec,
            "range": page.range_raw,
            "range_spec": _parse_range(page.range_raw),
            "modes": modes,
            "intro": page.intro,
            "conjured_monsters": [],
            "conjured_monster_ids": [],
        }
        if page.reversed_name is not None:
            raw_reversed = mechanics.get("reversed_modes")
            reversed_modes = (
                _build_modes(
                    spell_id, True, raw_reversed, page.reversed_usages, page.reversed_body, page.reversed_after_usages
                )
                if raw_reversed
                else [_default_mode(page.reversed_body)]
            )
            _divide_prose(spell_id, True, reversed_modes, page.reversed_body)
            reversed_range, reversed_range_spec = _reversed_range(spell_id, page.reversed_body)
            entry["reversed_form"] = {
                "name": page.reversed_name,
                "prose": page.reversed_body,
                "modes": reversed_modes,
                "duration": reversed_duration_raw,
                "duration_spec": reversed_duration_spec,
                "range": reversed_range,
                "range_spec": reversed_range_spec,
            }
        else:
            entry["reversed_form"] = None
            if reversed_duration_spec is not None:
                raise ValueError(f"{spell_id} has a dual-form duration but no reversed section")
        if spell_id == "sticks_to_snakes":
            if len(page.stat_lines) != 1:
                raise ValueError(f"expected one snake stat line, found {len(page.stat_lines)}")
            cells = _parse_stat_line(page.stat_lines[0][1])
            entry["conjured_monsters"] = [
                _stat_line_template(
                    "Conjured Snake", page.filename, "Sticks miraculously transformed into snakes.", cells
                )
            ]
        if spell_id == "conjure_elemental":
            if len(page.stat_lines) != 4:
                raise ValueError(f"expected four elemental stat lines, found {len(page.stat_lines)}")
            references = []
            for heading, line in page.stat_lines:
                if heading not in _ELEMENTAL_IDS:
                    raise ValueError(f"unexpected elemental heading {heading!r}")
                monster_id = _ELEMENTAL_IDS[heading]
                target = monster_ids.get(monster_id)
                if target is None:
                    raise ValueError(f"conjure elemental references unknown monster {monster_id!r}")
                cells = _parse_stat_line(line)
                page_hd = monsters._parse_hd(cells["HD"])
                if target["hit_dice"]["count"] != 16 or page_hd["count"] != 16:
                    raise ValueError(f"{monster_id} should be the 16 HD greater elemental")
                references.append(monster_id)
            entry["conjured_monster_ids"] = references
        spells.append(entry)
    spells.sort(key=lambda entry: entry["id"])
    return {"spells": spells}


def source_pages(srd_dir: Path) -> tuple[str, ...]:
    """Return every SRD page the spell compiler reads."""
    return (*(filename for _, filename, _, _ in _manifest(srd_dir)), *LIST_PAGES)


def check_manual_targets(spells: list[dict[str, object]]) -> None:
    """Check that every manual mode states its `manual_target`, and that no automated mode does.

    The `manual_target` of each manual mode comes from `overrides/spells.json`, whose `reason` gives the page's
    **Range** line and the sentence that says what the spell affects. The compiler runs this after it applies the
    overrides, so a new manual mode can't compile without a classification, and an override whose path names an
    automated mode or a mode the page no longer has fails here or in `apply_overrides`.

    Raises:
        ValueError: If a manual mode has no `manual_target`, or an automated mode has one.
    """
    missing = []
    misplaced = []
    for entry in spells:
        reversed_form = entry.get("reversed_form")
        forms = [("modes", entry["modes"])]
        if isinstance(reversed_form, dict):
            forms.append(("reversed_form.modes", reversed_form["modes"]))
        for path, modes in forms:
            assert isinstance(modes, list)
            for index, mode in enumerate(modes):
                where = f"{entry['id']} {path}.{index} ({mode['key']})"
                if mode["manual"] and mode.get("manual_target") is None:
                    missing.append(where)
                elif not mode["manual"] and mode.get("manual_target") is not None:
                    misplaced.append(where)
    if missing:
        raise ValueError(f"manual modes with no manual_target in overrides/spells.json: {missing}")
    if misplaced:
        raise ValueError(f"automated modes with a manual_target: {misplaced}")


_AREA_SCOPES = ("allies", "enemies", "all")


def check_area_scopes(spells: list[dict[str, object]]) -> None:
    """Check that every automated `area` mode states its `area_scope`, and that no other mode does.

    The `area_scope` param says which creatures in the area the spell's page names: `allies`, as *protection from
    evil 10' radius* "wards the caster and all allies within 10’", `enemies`, as *blight* harms "enemies within a
    20’ square area", or `all`, as *fire ball*'s "Creatures caught in the fire ball". A battle reads it when a member
    centres the area on the party. It comes from `overrides/spells.json`, whose `reason` quotes the page's **Range**
    line and the sentence that names the creatures. The compiler runs this after it applies the overrides, so a new
    area mode can't compile without a classification.

    Raises:
        ValueError: If an automated `area` mode has no `area_scope` or one that isn't a known scope, or another mode
            has one.
    """
    missing = []
    misplaced = []
    for entry in spells:
        reversed_form = entry.get("reversed_form")
        forms = [("modes", entry["modes"])]
        if isinstance(reversed_form, dict):
            forms.append(("reversed_form.modes", reversed_form["modes"]))
        for path, modes in forms:
            assert isinstance(modes, list)
            for index, mode in enumerate(modes):
                where = f"{entry['id']} {path}.{index} ({mode['key']})"
                targeting = mode.get("targeting") or {}
                effect = mode.get("effect") or {}
                scope = (effect.get("params") or {}).get("area_scope")
                area = targeting.get("mode") == "area" and not mode["manual"] and bool(effect)
                if area and scope not in _AREA_SCOPES:
                    missing.append(where)
                elif not area and scope is not None:
                    misplaced.append(where)
    if missing:
        raise ValueError(f"area modes with no area_scope of {_AREA_SCOPES} in overrides/spells.json: {missing}")
    if misplaced:
        raise ValueError(f"modes with an area_scope that aren't automated area modes: {misplaced}")

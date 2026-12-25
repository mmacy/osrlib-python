"""A spell effect's params and a saved effect's params that play can't read are refused when they load (issue #426).

An adventure document and a save are client input. A spell that `Adventure.spells` supplies carries free-form params
that casting reads as numbers, dice expressions, time units, saving throw categories, flags, and lists, and the
effect a cast attaches carries many of them on into the ledger, where the crawl reads them again. A value play
couldn't read used to load, and the command or the view that read it raised out of `GameSession.execute` or
`GameSession.view`. The sweeps here put malformed values in each param that play reads, in a copy of each built-in
spell supplied through an adventure and in each kind of effect that a save's ledger can hold, and check one of two
outcomes for each: the document is refused when it loads, or play runs through casts, battle rounds, and views
without raising.

A substitution that plays only counts when play reads the value that was put in, so each sweep also records the
params that play reads, and asserts that every played substitution was read.
"""

import sys
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from pydantic import ValidationError

import positions_fixtures as pf
from osrlib.core.clock import TimeUnit
from osrlib.core.effects import Condition, EffectDefinition, ModifierSpec
from osrlib.core.events import Visibility
from osrlib.core.frozen import FrozenMap
from osrlib.core.spells import MemorizedSpell, SpellMode, SpellTemplate, TargetingMode
from osrlib.crawl.adventure import Adventure
from osrlib.crawl.commands import CastSpell, Direction, MoveParty, Rest, SessionMode
from osrlib.crawl.dungeon import door_ref
from osrlib.crawl.session import DARKNESS_EFFECT_KINDS, LIGHT_EFFECT_KINDS, GameSession
from osrlib.data import load_spells
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game

ELIGIBILITY_KEYS = (
    "excludes_undead",
    "undead_only",
    "person_gate",
    "arcane_caster_only",
    "hd_bonus_required",
    "hd_count",
    "excludes_hd_4_plus",
    "includes_caster",
)
"""The params that target selection reads from an automated mode of any kind."""

ATTACHED_KEYS = (
    "attacks_multiplier",
    "movement_multiplier",
    "movement_multiplier_pct",
    "bars_melee_from",
    "radius_feet",
    "light_radius_feet",
    "range_feet",
    "blocks_infravision",
    "resave_category",
    "behaviour_dice",
    "resave_hd_min_count",
    "resave_at_hd_count_2_with_bonus",
    "behaviour_table",
    "healing_rest_days",
)
"""The params a cast copies onto the effect it attaches, which the crawl reads from the ledger."""

READ_KEYS: dict[str, tuple[str, ...]] = {
    "damage": (
        "element",
        "destructive",
        "missiles_base",
        "missiles_step",
        "missiles_per_levels",
        "touch_attack",
        "dice",
        "dice_per_level",
    ),
    "heal": ("dice",),
    "cure": ("magical_fear_save", "save_bonus_per_level", "revives_poison_dead", "revive_window_rounds"),
    "attach": (
        "permanent",
        "indefinite",
        "duration_dice",
        "duration_amount",
        "duration_unit",
        "effect_kind",
        "tick",
        "expiry",
        "escape_dice",
        "escape_unit",
        "augmented_strength_rounds",
        "giant_strength_rounds",
        "images_dice",
        *ATTACHED_KEYS,
    ),
    "kill": ("permanent", "destroy_equipment"),
    "dispel": ("survival_pct_per_level",),
    "restore_life": ("days_per_level_above", "weakness_days"),
    "door": ("door_effect",),
}
"""Every spell effect param that play reads, by effect kind, from the audit of the readers in `osrlib`. The
`attach` entry stands for the `condition`, `modifiers`, and `attach_only` kinds. Every kind also reads
`ELIGIBILITY_KEYS`."""

REQUIRED = {
    ("damage", "dice"),
    ("heal", "dice"),
    ("damage", "dice_per_level"),
    ("attach", "duration_unit"),
    ("attach", "escape_dice"),
    ("attach", "escape_unit"),
    ("door", "door_effect"),
}
"""The params whose reader can't do without them, by kind. The sweep also removes these."""

REMOVED = object()

MALFORMED: tuple[object, ...] = ("ninety", "", ("a", "b"), -1, "9.5")
"""The values the sweep puts in each param: a word, an empty string, a list, a negative number, and a float."""

EXTRA_MALFORMED: dict[str, tuple[object, ...]] = {
    "missiles_per_levels": (0,),
    "dice": ("1d2-5",),
    "dice_per_level": ("1d2-5", "999d6+99999", "1d6x2"),
    "images_dice": ("1d2-5",),
    "duration_dice": ("1d2-5",),
    "behaviour_dice": ("1d2-5",),
    "escape_dice": ("1d2-5",),
}
"""More values for some params: 0 where the reader divides, dice that can roll below 0, and per-level dice whose
count and modifier at a high caster level pass what the dice grammar can write."""

FLAG_VALUES: tuple[object, ...] = ("false", "TRUE", 1, 0, 2, "yes")
"""More values for each flag: the strings and numbers that mean true or false, and some that mean neither."""

FLAGS = {
    "excludes_undead",
    "undead_only",
    "person_gate",
    "arcane_caster_only",
    "hd_bonus_required",
    "excludes_hd_4_plus",
    "includes_caster",
    "destructive",
    "touch_attack",
    "revives_poison_dead",
    "permanent",
    "indefinite",
    "destroy_equipment",
    "blocks_infravision",
    "resave_at_hd_count_2_with_bonus",
    "all_affected",
}
"""The params play reads as flags. The sweep also puts the string `"false"` in each (#432)."""

COMPANIONS: dict[str, dict[str, object]] = {
    "duration_amount": {"duration_unit": "turn", "duration_dice": None, "permanent": None, "indefinite": None},
    "duration_dice": {"duration_unit": "turn", "permanent": None, "indefinite": None},
    "duration_unit": {"permanent": None, "indefinite": None},
    "hd_count": {"hd_bonus_required": True},
    "save_bonus_per_level": {"magical_fear_save": "spells"},
    "revive_window_rounds": {"revives_poison_dead": True},
    "light_radius_feet": {"radius_feet": None},
}
"""The params a substitution sets beside its own, so that play reads the substituted one. `None` removes a param."""

CAST_LOG: list[bool] = []
LEVELS = {"Hild": 9, "Tam": 14, "Wren": 14}
ROUNDS = 4
ALWAYS_PASS = 20
ALWAYS_FAIL = -20
SWEPT = "swept_"

VALIDATORS = {
    "_params_can_play",
    "_effect_params_can_play",
    "_definition_must_run",
    "_check_mode_params",
    "_check_attachment_params",
}
"""The functions that check params when a model is built. A read made under one of these isn't play reading."""


@contextmanager
def recorded_reads() -> Iterator[set[tuple[str, str]]]:
    """Record each param play reads, as its key and the repr of its value, while the block runs.

    A read is a `get` or an index of a params mapping by osrlib's code. A read made while a model checks its params
    isn't counted.
    """
    reads: set[tuple[str, str]] = set()
    original_get, original_getitem = FrozenMap.get, FrozenMap.__getitem__

    def checking() -> bool:
        frame = sys._getframe(2)
        if "/src/osrlib/" not in frame.f_code.co_filename:
            return True  # the test's own read
        while frame is not None:
            if frame.f_code.co_name in VALIDATORS:
                return True
            frame = frame.f_back
        return False

    def get(self, key, default=None):
        value = original_get(self, key, default)
        if key in self and not checking():
            reads.add((key, repr(original_getitem(self, key))))
        return value

    def getitem(self, key):
        value = original_getitem(self, key)
        if not checking():
            reads.add((key, repr(value)))
        return value

    FrozenMap.get, FrozenMap.__getitem__ = get, getitem
    try:
        yield reads
    finally:
        FrozenMap.get, FrozenMap.__getitem__ = original_get, original_getitem


def _read_value(value: object) -> str:
    """The repr a read of `value` records: a list in a document becomes a tuple in the params."""
    return repr(tuple(value) if isinstance(value, list) else value)


# ---------------------------------------------------------------------- spells supplied by an adventure


def _family(kind: str) -> str:
    return "attach" if kind in ("condition", "modifiers", "attach_only") else kind


def _forms(spell: SpellTemplate) -> Iterator[tuple[bool, SpellMode]]:
    for mode in spell.modes:
        yield False, mode
    if spell.reversed_form is not None:
        for mode in spell.reversed_form.modes:
            yield True, mode


def _spell_document(spell: SpellTemplate, reversed: bool, key: str, patch: dict[str, object]) -> dict:
    """The spell as a document under a new id, with `patch` applied to one mode's params.

    An attached effect's kind is the spell's id unless the params give an `effect_kind`, so the copy gives its own id
    as one, and the crawl reads its effect as it reads the built-in spell's.
    """
    document = spell.model_dump(mode="json")
    document["id"] = SWEPT + spell.id
    modes = document["reversed_form"]["modes"] if reversed else document["modes"]
    for mode in modes:
        effect = mode.get("effect")
        if effect is None:
            continue
        params = dict(effect["params"])
        if _family(effect["kind"]) == "attach":
            params.setdefault("effect_kind", spell.id)
        if mode["key"] == key:
            params.update(patch)
        effect["params"] = {name: value for name, value in params.items() if value is not None and value is not REMOVED}
    return document


def _adventure(spell_document: dict, *, door: bool = False) -> Adventure:
    """The corridor with no wandering monsters, so a rest runs its whole length, and the spell.

    With `door`, a door stands between the corridor's two cells, for a spell that acts on a door.
    """
    document = pf.corridor().model_dump(mode="json")
    document["dungeons"][0]["levels"][0]["wandering"] = {"chance_in_six": 0}
    if door:
        document["dungeons"][0]["levels"][0]["edges"]["1,0:west"] = {"kind": "door", "door": {}}
    return Adventure.model_validate({**document, "spells": [spell_document]})


def _acts_on_a_door(mode: SpellMode) -> bool:
    """Whether the mode's effect acts on a door, which a battle can't name, so the sweep casts it outside one."""
    return mode.effect is not None and mode.effect.kind == "door"


def _attached_kind(spell: SpellTemplate, mode: SpellMode) -> str:
    """The kind of the effect a cast of the mode attaches."""
    return str(mode.effect.params.get("effect_kind", spell.id))


ATTACHED_READERS: dict[str, Any] = {
    "radius_feet": lambda kind, condition: kind in LIGHT_EFFECT_KINDS or kind == "silence",
    "light_radius_feet": lambda kind, condition: kind in LIGHT_EFFECT_KINDS,
    "range_feet": lambda kind, condition: kind == "infravision",
    "blocks_infravision": lambda kind, condition: kind in DARKNESS_EFFECT_KINDS,
    **dict.fromkeys(
        (
            "resave_category",
            "behaviour_dice",
            "resave_hd_min_count",
            "resave_at_hd_count_2_with_bonus",
            "behaviour_table",
        ),
        lambda kind, condition: condition is Condition.CONFUSED,
    ),
}
"""The attached params whose reader reads them only from an effect of some kinds or conditions. A light reads its
radius, infravision its range, darkness its flag, and confusion its re-saves and behaviour. *Silence* reads its
`radius_feet` to leave a stationary area where its target passed the save."""


def _read_by_play(spell: SpellTemplate, mode: SpellMode, key: str) -> bool:
    """Whether a reader reads the key from the mode, by the audit."""
    reader = ATTACHED_READERS.get(key)
    return reader is None or reader(_attached_kind(spell, mode), mode.effect.condition)


def _monster_for(mode: SpellMode) -> str:
    """A monster the mode can affect and whose params play reads.

    Undead for a mode that affects only undead, 4+1 HD for one that needs it, and 2+1 HD for confusion, whose
    `resave_at_hd_count_2_with_bonus` lets that monster re-save.
    """
    params = mode.effect.params
    if params.get("undead_only") is True:
        return "skeleton"
    if params.get("hd_bonus_required") is True:
        return "ogre"
    if mode.effect.condition is Condition.CONFUSED:
        return "lizard_man"
    return "goblin"


def _friendly(mode: SpellMode) -> bool:
    """Whether the sweep casts the mode on the party: a mode that heals, cures, or helps."""
    kind = mode.effect.kind
    if kind in ("heal", "cure", "restore_life"):
        return True
    if kind == "condition":
        return mode.effect.condition is Condition.INVISIBLE
    if kind in ("modifiers", "attach_only"):
        return mode.save is None
    return False


def _caster(spell: SpellTemplate) -> str:
    return "Tam" if spell.spell_list == "cleric" else "Wren"


def _roster(spell: SpellTemplate) -> tuple[tuple[str, str], ...]:
    """The party, with the caster in the front rank beside Hild, so a monster can reach the caster in melee."""
    return (pf.HILD, pf.TAM, pf.WREN) if _caster(spell) == "Tam" else (pf.HILD, pf.WREN, pf.TAM)


def _memorize(game: GameSession, name: str, spell_id: str, reversed: bool) -> str:
    member = game.member(pf.named(game, name))
    arcane = member.class_id == "magic_user"
    if arcane:
        member.spell_book = (spell_id,)
    member.memorized_spells = (MemorizedSpell(spell_id=spell_id, reversed=reversed and arcane),) * 2
    return member.id


def _views(game: GameSession) -> None:
    game.view(Visibility.PLAYER)
    game.view(Visibility.REFEREE)


def _curse_saves(game: GameSession, target_id: str, bonus: int) -> None:
    pf.attach(
        game,
        EffectDefinition(kind="test_save_curse", modifiers=(ModifierSpec(kind="save_bonus", value=bonus),)),
        target_id,
    )


def _fight(game: GameSession, *, strike: bool = True) -> None:
    """Fight up to `ROUNDS` rounds, Hild striking or closing, with views before and after each round.

    Without `strike`, the party holds, and only the monsters attack.
    """
    for _ in range(ROUNDS):
        if game.mode is not SessionMode.BATTLE:
            break
        _views(game)
        hild = pf.named(game, "Hild")
        if not strike:
            pf.round_(game)
            continue
        if hild in pf.able(game) and pf.round_(game, pf.strike(game, hild)).accepted:
            continue
        if hild in pf.able(game) and pf.round_(game, pf.close(game, hild)).accepted:
            continue
        pf.round_(game)
    _views(game)


def _cast_in_battle(spell: SpellTemplate, reversed: bool, mode: SpellMode, adventure: Adventure, light: bool) -> None:
    """Cast the mode in a battle against monsters that fail every save, then fight with views.

    *Silence*'s target passes its save instead, so the silence anchors to the cell. *Feeblemind* affects only an
    arcane caster, so the battle is against a party of NPC adventurers, and the cast targets their magic-user.
    """
    arcane_only = mode.effect.params.get("arcane_caster_only") is True
    game = pf.battle(
        _roster(spell),
        levels=LEVELS,
        adventure=adventure,
        light=light,
        distance=5,
        template_id=_monster_for(mode),
        count=2,
        npc_party=arcane_only,
    )
    swept_id = SWEPT + spell.id
    caster = _memorize(game, _caster(spell), swept_id, reversed)
    group = game.encounter.groups[0]
    bonus = ALWAYS_PASS if _attached_kind(spell, mode) == "silence" else ALWAYS_FAIL
    for monster_id in group.monster_ids:
        _curse_saves(game, monster_id, bonus)
    _views(game)
    swept = game.effective_spells.get(swept_id).mode(mode.key, reversed=reversed)
    fields: dict[str, Any] = {"spell_id": swept_id, "spell_mode": mode.key, "reversed": reversed}
    monster = group.monster_ids[0]
    if arcane_only:
        monster = next(npc_id for npc_id in group.monster_ids if game.npcs[npc_id].class_id in ("magic_user", "elf"))
    targeting = swept.targeting.mode
    if targeting is TargetingMode.SELF:
        pass
    elif targeting is TargetingMode.AREA and swept.effect.params.get("area_scope") == "allies":
        pass  # an area whose page names allies is centred on the caster (#583)
    elif targeting is TargetingMode.AREA or targeting is TargetingMode.HD_BUDGET:
        fields["target_group_id"] = group.id  # a battle takes an area's targets from a group
    elif _friendly(swept):
        fields["targets"] = (pf.named(game, "Hild"),)
    elif "missiles_base" in swept.effect.params:
        member = next(view_member for view_member in game.view(Visibility.PLAYER).party if view_member.id == caster)
        counts = member.reversed_missile_counts if reversed else member.missile_counts
        fields["targets"] = (monster,) * max(1, counts.get(swept_id, 1))
    elif targeting is TargetingMode.SINGLE:
        fields["targets"] = (monster,)
    else:
        fields["targets"] = tuple(group.monster_ids)
    cast = pf.round_(game, pf.declare(caster, "cast", **fields))
    CAST_LOG.append(cast.accepted)
    _fight(game)


def _die_of_poison(game: GameSession, member_id: str) -> None:
    """Kill the member with a poison whose onset runs out in a round, and let a turn pass."""
    poison = EffectDefinition(
        kind="poison", condition=Condition.POISONED, duration_unit=TimeUnit.ROUND, duration_amount=1, expiry="death"
    )
    pf.attach(game, poison, member_id)
    assert game.execute(Rest(kind="turn")).accepted
    assert game.member(member_id).current_hp <= 0 or game.member(member_id).conditions


def _cast_exploring(spell: SpellTemplate, reversed: bool, mode: SpellMode, adventure: Adventure, light: bool) -> None:
    """Cast the mode on Hild in the dungeon outside a battle, then rest, walk, and build views.

    Hild fails every save. Hild is afraid before *remove fear*, and dead of poison before *raise dead* and
    *neutralize poison*. A web is also cast at the next cell, which the party walks into. A mode that sets how long
    natural healing takes is followed by three days' rest.
    """
    game = pf.session(0, _roster(spell), levels=LEVELS, adventure=adventure, light=light)
    swept_id = SWEPT + spell.id
    caster = _memorize(game, _caster(spell), swept_id, reversed)
    swept = game.effective_spells.get(swept_id).mode(mode.key, reversed=reversed)
    params = swept.effect.params
    hild = pf.named(game, "Hild")
    if "missiles_base" in params:
        return  # missiles need monsters
    _curse_saves(game, hild, ALWAYS_FAIL)
    if "magical_fear_save" in params:
        pf.attach(game, EffectDefinition(kind="scare", condition=Condition.AFRAID, dispellable=True), hild)
    if swept.effect.kind == "restore_life" or "revives_poison_dead" in params:
        _die_of_poison(game, hild)
    targets = () if swept.targeting.mode is TargetingMode.SELF else (hild,)
    if _acts_on_a_door(swept):
        targets = (door_ref("crypt", 1, game.dungeon_state.location.position, Direction.EAST),)
    game.execute(CastSpell(character_id=caster, spell_id=swept_id, mode=mode.key, reversed=reversed, targets=targets))
    _views(game)
    if "escape_dice" in params:
        position = game.dungeon_state.location.position
        cell = f"cell:crypt:1:{position[0] + 1},{position[1]}"
        game.execute(
            CastSpell(character_id=caster, spell_id=swept_id, mode=mode.key, reversed=reversed, targets=(cell,))
        )
        game.execute(MoveParty(direction=Direction.EAST))
    if "healing_rest_days" in params:
        game.member(hild).current_hp = 1
        for _ in range(3):
            game.execute(Rest(kind="day"))
    _views(game)


def _play_spell(spell: SpellTemplate, reversed: bool, mode: SpellMode, document: dict) -> bool:
    """Load the adventure and play the mode. Return False when the adventure is refused at load."""
    try:
        adventure = _adventure(document, door=_acts_on_a_door(mode))
    except ValidationError:
        return False
    dark = _attached_kind(spell, mode) == "infravision"
    if not _acts_on_a_door(mode):
        _cast_in_battle(spell, reversed, mode, adventure, light=not dark)
    _cast_exploring(spell, reversed, mode, adventure, light=not dark)
    return True


def _spell_substitutions() -> Iterator[tuple[SpellTemplate, bool, SpellMode, str, object]]:
    for spell in load_spells().spells:
        for reversed, mode in _forms(spell):
            if mode.manual or mode.effect is None or not mode.effect.params:
                continue
            family = _family(mode.effect.kind)
            for key in (*READ_KEYS[family], *ELIGIBILITY_KEYS):
                if key not in mode.effect.params or not _read_by_play(spell, mode, key):
                    continue
                values = [*MALFORMED, *EXTRA_MALFORMED.get(key, ())]
                if key in FLAGS:
                    values.extend(FLAG_VALUES)
                if (family, key) in REQUIRED:
                    values.append(REMOVED)
                for value in values:
                    yield spell, reversed, mode, key, value


def _sweep_spells(substitutions) -> tuple[Counter[str], list[str]]:
    outcomes: Counter[str] = Counter()
    unread: list[str] = []
    for spell, reversed, mode, key, value, *extra in substitutions:
        patch = {**COMPANIONS.get(key, {}), **(extra[0] if extra else {}), key: value}
        document = _spell_document(spell, reversed, mode.key, patch)
        with recorded_reads() as reads:
            played = _play_spell(spell, reversed, mode, document)  # raising here is the third outcome
        if not played:
            outcomes["refused"] += 1
            continue
        outcomes["played"] += 1
        if value is not REMOVED and (key, _read_value(value)) not in reads:
            unread.append(f"{spell.id}{' (reversed)' if reversed else ''}/{mode.key}: {key}={value!r}")
    return outcomes, unread


SPELL_FAMILIES = sorted(READ_KEYS)


@pytest.mark.parametrize(
    "family",
    # The attach family has several times the params of any other.
    [pytest.param(family, marks=pytest.mark.slow) if family == "attach" else family for family in SPELL_FAMILIES],
)
def test_a_malformed_spell_effect_param_is_refused_at_load_or_plays(family):
    """Each substitution is refused when the adventure loads, or play runs without raising (no third way).

    Each substitution that plays is read by play, unless `UNREAD` lists it with the reason.
    """
    substitutions = [entry for entry in _spell_substitutions() if _family(entry[2].effect.kind) == family]
    outcomes, unread = _sweep_spells(substitutions)
    assert outcomes, f"no built-in spell has a {family} effect with params"
    print(family, dict(outcomes))
    assert unread == []


@pytest.mark.slow
def test_the_sweep_reaches_the_reader_of_each_built_in_param():
    """An unchanged copy of each built-in spell, cast as the sweep casts it, has each param that play reads read.

    So the sweep's cast reaches the readers, and a substitution that plays was played through them.
    """
    unread = []
    for spell in load_spells().spells:
        for reversed, mode in _forms(spell):
            if mode.manual or mode.effect is None or not mode.effect.params:
                continue
            keys = [
                key
                for key in (*READ_KEYS[_family(mode.effect.kind)], *ELIGIBILITY_KEYS)
                if key in mode.effect.params and _read_by_play(spell, mode, key)
            ]
            CAST_LOG.clear()
            with recorded_reads() as reads:
                assert _play_spell(spell, reversed, mode, _spell_document(spell, reversed, mode.key, {}))
            expected = [] if _acts_on_a_door(mode) else [True]
            assert CAST_LOG == expected, f"the sweep's battle cast of {spell.id}/{mode.key} was refused"
            read = {key for key, _ in reads}
            unread.extend(f"{spell.id}/{mode.key}: {key}" for key in keys if key not in read)
    assert unread == []


SOON = {"duration_dice": None, "duration_amount": 1, "duration_unit": "round"}
"""Companions that make *cause disease* end after a round, so its expiry runs while the sweep plays."""

ABSENT_KEYS: tuple[tuple[str, bool, str, str, dict[str, object]], ...] = (
    ("cure_disease", True, "afflict", "duration_amount", {}),
    ("light_mu", False, "illuminate", "light_radius_feet", {}),
    ("continual_light_mu", False, "illuminate", "light_radius_feet", {}),
    ("cure_disease", True, "afflict", "dice", {**SOON, "expiry": "splash_damage"}),
    ("cure_disease", True, "afflict", "strength_set", {**SOON, "expiry": "weakness_strength_set"}),
)
"""Params that play reads but no built-in spell has, a spell whose cast reads each, and the params set beside it."""


def test_a_malformed_param_no_built_in_spell_has_is_refused_at_load_or_plays():
    catalog = load_spells()
    substitutions = []
    for spell_id, reversed, mode_key, key, companions in ABSENT_KEYS:
        spell = catalog.get(spell_id)
        mode = spell.mode(mode_key, reversed=reversed)
        values = (*MALFORMED, 30, "1d2-5", "1d4", 99, 3)
        substitutions.extend((spell, reversed, mode, key, value, companions) for value in values)
    outcomes, unread = _sweep_spells(substitutions)
    print(dict(outcomes))
    assert outcomes["refused"] and outcomes["played"]
    assert unread == []


# ---------------------------------------------------------------------- effects held in a save's ledger


def _quiet_corridor() -> Adventure:
    document = pf.corridor().model_dump(mode="json")
    document["dungeons"][0]["levels"][0]["wandering"] = {"chance_in_six": 0}
    return Adventure.model_validate(document)


CONFUSION_PARAMS = {
    key: value
    for key, value in load_spells().get("confusion").mode("confuse").effect.params.items()
    if key in ATTACHED_READERS
}
"""The params of the effect a *confusion* cast attaches that the crawl reads."""

WARD = {"bars_categories": ("person",), "bars_template_ids": ("orc",), "all_affected": False}
"""A scroll of protection's ward that bars persons, as a save holds it, without its count of monsters barred."""

SAVED_EFFECTS: dict[str, tuple[dict[str, Any], str, str, str]] = {
    "haste": (
        {"kind": "haste", "params": {"attacks_multiplier": 2, "movement_multiplier": 2}},
        "Hild",
        "battle",
        "goblin",
    ),
    "protection_from_evil": (
        {"kind": "protection_from_evil_c", "params": {"bars_melee_from": ("enchanted", "conjured")}},
        "Hild",
        "battle",
        "goblin",
    ),
    "confusion": (
        {"kind": "confusion", "condition": "confused", "params": CONFUSION_PARAMS},
        "monster",
        "battle",
        "lizard_man",
    ),
    "torch": (
        {"kind": "light", "params": {"source": "torch", "light_radius_feet": 30, "brightness": "flame"}},
        "Hild",
        "battle",
        "goblin",
    ),
    "continual_light": ({"kind": "continual_light", "params": {"radius_feet": 60}}, "Hild", "battle", "goblin"),
    "darkness": ({"kind": "darkness", "params": {"blocks_infravision": True}}, "Hild", "explore", ""),
    "infravision": ({"kind": "infravision", "params": {"range_feet": 60}}, "Hild", "dark battle", "goblin"),
    "ward_1_3": (
        {"kind": "protection_ward", "params": {**WARD, "affected_1_3": 1}},
        "Hild",
        "held battle",
        "goblin",
    ),
    "ward_4_5": ({"kind": "protection_ward", "params": {**WARD, "affected_4_5": 1}}, "Hild", "held battle", "ogre"),
    "ward_6_plus": (
        {
            "kind": "protection_ward",
            "params": {"bars_template_ids": ("troll",), "all_affected": False, "affected_6_plus": 1},
        },
        "Hild",
        "held battle",
        "troll",
    ),
    "web": ({"kind": "web", "params": {"escape_unit": "turn", "escape_dice": "2d4"}}, "next cell", "explore", ""),
    "burning_oil_pool": ({"kind": "burning_oil_pool", "params": {"dice": "1d8"}}, "next cell", "explore", ""),
    "slow_healing": ({"kind": "cursed_slow_healing", "params": {"healing_rest_days": 2}}, "Hild", "rest", ""),
    "splash": (
        {
            "kind": "splash_douse",
            "duration_unit": "round",
            "duration_amount": 1,
            "expiry": "splash_damage",
            "params": {"dice": "1d8", "element": "fire"},
        },
        "Hild",
        "rest",
        "",
    ),
    "weakness_onset": (
        {
            "kind": "ring_of_weakness_onset",
            "duration_unit": "round",
            "duration_amount": 1,
            "expiry": "weakness_strength_set",
            "params": {"strength_set": 3},
        },
        "Hild",
        "rest",
        "",
    ),
}
"""An effect of each kind whose params the crawl reads, where the save holds it, how the sweep plays the save, and the
monster a battle is against. A ward is read for the monsters in one band of Hit Dice, so there's one for each band."""


def _saved_game(definition: EffectDefinition, where: str, scenario: str, template: str) -> dict:
    """A save whose ledger holds the definition on `where`, from a session set up for the scenario."""
    if scenario in ("battle", "dark battle", "held battle"):
        game = pf.battle(
            (pf.HILD, pf.TAM),
            adventure=_quiet_corridor(),
            light=scenario != "dark battle" and definition.kind not in LIGHT_EFFECT_KINDS,
            distance=5,
            template_id=template,
        )
    else:
        game = pf.session(0, (pf.HILD, pf.TAM), adventure=_quiet_corridor(), light=True)
    if where == "Hild":
        target = pf.named(game, "Hild")
    elif where == "monster":
        target = game.encounter.groups[0].monster_ids[0]
        _curse_saves(game, target, ALWAYS_FAIL)
    else:
        position = game.dungeon_state.location.position
        target = f"cell:crypt:1:{position[0] + 1},{position[1]}"
    pf.attach(game, definition, target)
    return save_game(game)


def _set_param(document: dict, definition: EffectDefinition, key: str, value: object) -> int:
    """Put `value` in the `key` param of each ledger effect with the definition, and return how many changed."""
    changed = 0
    saved = definition.model_dump(mode="json")
    for effect in document["payload"]["party_state"]["ledger"]["effects"]:
        definition_document = effect["definition"]
        if definition_document == saved:
            definition_document = effect["definition"] = {**saved, "params": dict(saved["params"])}
            if value is REMOVED:
                definition_document["params"].pop(key, None)
            else:
                definition_document["params"][key] = list(value) if isinstance(value, tuple) else value
            changed += 1
    return changed


def _play_save(document: dict, scenario: str) -> bool:
    """Load the save and play it. Return False when `load_game` refuses it."""
    try:
        game = load_game(document)
    except ContentValidationError:
        return False
    _views(game)
    if scenario in ("battle", "dark battle", "held battle"):
        _fight(game, strike=scenario != "held battle")
    elif scenario == "rest":
        game.member(pf.named(game, "Hild")).current_hp = 1
        for _ in range(3):
            game.execute(Rest(kind="day"))
    else:
        game.execute(MoveParty(direction=Direction.EAST))
        game.execute(Rest(kind="turn"))
    _views(game)
    return True


def _saved_substitutions() -> Iterator[tuple[str, str, object]]:
    for label, (fields, _, _, _) in SAVED_EFFECTS.items():
        for key in fields["params"]:
            values = [*MALFORMED, *EXTRA_MALFORMED.get(key, ())]
            if key == "dice":
                values.append("1d2-5")
            if key in FLAGS:
                values.extend(FLAG_VALUES)
            for value in values:
                yield label, key, value


@pytest.mark.slow
def test_a_malformed_saved_effect_param_is_refused_at_load_or_plays():
    """Each substitution in a save's ledger is refused by `load_game`, or the save plays without raising."""
    outcomes: Counter[str] = Counter()
    unread = []
    for label, key, value in _saved_substitutions():
        fields, where, scenario, template = SAVED_EFFECTS[label]
        definition = EffectDefinition.model_validate(fields)
        document = _saved_game(definition, where, scenario, template)
        assert _set_param(document, definition, key, value) == 1
        with recorded_reads() as reads:
            played = _play_save(document, scenario)  # raising here is the third outcome
        if not played:
            outcomes["refused"] += 1
            continue
        outcomes["played"] += 1
        if (key, _read_value(value)) not in reads:
            unread.append(f"{label}: {key}={value!r}")
    print(dict(outcomes))
    assert unread == []


@pytest.mark.parametrize("label", sorted(SAVED_EFFECTS))
def test_the_save_sweep_reaches_the_reader_of_each_param(label):
    """An unchanged save of each effect, played as the sweep plays it, has each of the effect's params read."""
    fields, where, scenario, template = SAVED_EFFECTS[label]
    definition = EffectDefinition.model_validate(fields)
    document = _saved_game(definition, where, scenario, template)
    with recorded_reads() as reads:
        assert _play_save(document, scenario)
    read = {key for key, _ in reads}
    assert [key for key in fields["params"] if key not in read] == []


# ---------------------------------------------------------------------- what loads, what is refused, and the fixes


def _built_in_document(spell_id: str, mode_key: str, patch: dict[str, object], *, reversed: bool = False) -> dict:
    return _spell_document(load_spells().get(spell_id), reversed, mode_key, patch)


@pytest.mark.parametrize(
    ("spell_id", "mode_key", "reversed", "patch", "message"),
    [
        ("cure_light_wounds", "heal", False, {"dice": "lots"}, "the dice param has to be a dice expression"),
        ("cure_light_wounds", "heal", False, {"dice": "1d2-5"}, "can roll a total below 0"),
        ("magic_missile", "missiles", False, {"missiles_base": "many"}, "missiles_base param has to be a whole number"),
        ("magic_missile", "missiles", False, {"missiles_per_levels": 0}, "missiles_per_levels param can't be 0"),
        ("magic_missile", "missiles", False, {"missiles_base": 0, "missiles_step": 0}, "can't be below 1"),
        ("magic_missile", "missiles", False, {"missiles_base": -3}, "missiles_base param can't be below 1, got -3"),
        ("magic_missile", "missiles", False, {"missiles_step": -1}, "missiles_step param can't be below 0, got -1"),
        ("magic_missile", "missiles", False, {"missiles_per_levels": -5}, "can't be below 1 while missiles_step"),
        ("fire_ball", "damage", False, {"dice_per_level": None}, "the dice param is required"),
        ("cure_disease", "afflict", True, {"duration_unit": None}, "the duration_unit param is required"),
        ("cure_disease", "afflict", True, {"expiry": "explode"}, "expiry"),
        ("web", "entangle", False, {"escape_unit": "x"}, "escape_unit param has to be round, turn, or day"),
        ("confusion", "confuse", False, {"behaviour_table": 7}, "behaviour_table param has to be a list"),
        ("confusion", "confuse", False, {"resave_category": "nope"}, "resave_category param"),
        ("haste", "haste", False, {"attacks_multiplier": "x2"}, "attacks_multiplier param"),
        ("light_mu", "illuminate", False, {"radius_feet": "far"}, "radius_feet param"),
        ("infravision", "grant", False, {"range_feet": "far"}, "range_feet param"),
        ("protection_from_evil_c", "ward", False, {"bars_melee_from": 5}, "bars_melee_from param"),
        ("remove_fear", "remove", False, {"magical_fear_save": "nope"}, "magical_fear_save param"),
        ("feeblemind", "feeblemind", False, {"permanent": "yes"}, "the permanent param has to be true or false"),
        ("feeblemind", "feeblemind", False, {"permanent": 2}, "the permanent param has to be true or false"),
        ("feeblemind", "feeblemind", False, {"permanent": ""}, "the permanent param has to be true or false"),
        (
            "cure_disease",
            "afflict",
            True,
            {"expiry": "splash_damage", "dice": "1d2-5"},
            "the dice param '1d2-5' can roll a total below 0",
        ),
        (
            "cure_disease",
            "afflict",
            True,
            {"expiry": "weakness_strength_set", "strength_set": 99},
            "ability score must be in 3-18, got 99",
        ),
        ("raise_dead", "destroy_undead", False, {"undead_only": "yes"}, "undead_only param has to be true or false"),
        ("magic_missile", "missiles", False, {"missiles_step": True}, "missiles_step param has to be a whole number"),
        ("haste", "haste", False, {"movement_multiplier_pct": "abc"}, "movement_multiplier_pct param"),
        ("haste", "haste", False, {"movement_multiplier_pct": True}, "movement_multiplier_pct param"),
        ("haste", "haste", False, {"movement_multiplier_pct": 0}, "has to be from 1 to 100"),
        ("haste", "haste", False, {"movement_multiplier_pct": 101}, "has to be from 1 to 100"),
    ],
)
def test_a_spell_param_play_cant_read_is_refused_with_the_mode_and_key(spell_id, mode_key, reversed, patch, message):
    with pytest.raises(ValidationError, match=f"the {'reversed ' if reversed else ''}{mode_key} mode's params") as e:
        SpellTemplate.model_validate(_built_in_document(spell_id, mode_key, patch, reversed=reversed))
    assert message in str(e.value)


@pytest.mark.parametrize(
    ("spell_id", "mode_key", "patch"),
    [
        ("magic_missile", "missiles", {"missiles_base": "3"}),
        ("magic_missile", "missiles", {"missiles_step": 0, "missiles_per_levels": -5}),
        ("cure_light_wounds", "heal", {"dice": "1d4-1"}),
        ("dispel_magic", "dispel", {"survival_pct_per_level": "10"}),
        ("haste", "haste", {"attacks_multiplier": "2", "rate_feet": "anything"}),
        ("protection_from_evil_c", "ward", {"bars_melee_from": "enchanted"}),
        ("confusion", "confuse", {"behaviour_table": "2-12:no_action", "resave_interval": "lots"}),
        ("feeblemind", "feeblemind", {"permanent": False}),
        ("feeblemind", "feeblemind", {"permanent": 1}),
        ("feeblemind", "feeblemind", {"permanent": "True"}),
        ("raise_dead", "destroy_undead", {"undead_only": "FALSE"}),
        ("fire_ball", "damage", {"dice_per_level": "999d6+99999"}),
    ],
)
def test_spell_params_that_play_reads_or_ignores_still_load(spell_id, mode_key, patch):
    """A value `int()` reads, a dice expression that can't roll below 0, a string list, and a key nobody reads."""
    assert SpellTemplate.model_validate(_built_in_document(spell_id, mode_key, patch)).id == SWEPT + spell_id


def test_a_manual_mode_is_checked_only_for_its_missile_count():
    """`validate_cast` and the spell views count a manual mode's missiles, and casting reads nothing else from it."""
    document = _built_in_document("magic_missile", "missiles", {"dice": "lots"})
    document["modes"][0]["manual"] = True
    assert SpellTemplate.model_validate(document).modes[0].manual
    document["modes"][0]["effect"]["params"]["missiles_per_levels"] = 0
    with pytest.raises(ValidationError, match="missiles_per_levels param can't be 0"):
        SpellTemplate.model_validate(document)


def test_an_adventure_and_a_save_with_a_spell_param_play_cant_read_are_refused_when_they_load():
    """The adventure is refused by `model_validate` and the save by `load_game`, before any cast."""
    good = _built_in_document("magic_missile", "missiles", {"missiles_base": "1"})
    adventure = _adventure(good)
    with pytest.raises(ValidationError, match="missiles_base") as refused:
        _adventure(_built_in_document("magic_missile", "missiles", {"missiles_base": "many"}))
    assert refused.value.error_count() == 1
    document = save_game(GameSession.new(pf.session(0, (pf.WREN,)).party, adventure, seed=1))
    (spell,) = document["payload"]["adventure"]["spells"]
    spell["modes"][0]["effect"]["params"]["missiles_base"] = "many"
    with pytest.raises(ContentValidationError):
        load_game(document)


@pytest.mark.parametrize(
    "patch",
    [{"missiles_base": 0, "missiles_step": 0}, {"missiles_base": -3}],
    ids=["no missiles", "a negative count"],
)
def test_an_adventure_whose_missile_spell_can_shoot_no_missile_is_refused(patch):
    """In 2.14.1 the adventure loaded, and a cast with no target did nothing or every cast was refused (#449)."""
    with pytest.raises(ValidationError, match="missiles_base param can't be below 1"):
        _adventure(_built_in_document("magic_missile", "missiles", patch))


@pytest.mark.parametrize("kind", sorted(LIGHT_EFFECT_KINDS))
def test_a_light_of_each_kind_the_session_lights_by_is_checked(kind):
    with pytest.raises(ValidationError, match="light_radius_feet param"):
        EffectDefinition(kind=kind, params={"light_radius_feet": "far"})
    assert EffectDefinition(kind=kind, params={"light_radius_feet": "30"}).kind == kind


@pytest.mark.parametrize("kind", sorted(DARKNESS_EFFECT_KINDS))
def test_a_darkness_of_each_kind_the_session_darkens_by_is_checked(kind):
    with pytest.raises(ValidationError, match="blocks_infravision param has to be true or false"):
        EffectDefinition(kind=kind, params={"blocks_infravision": "yes"})


def test_a_melee_bar_given_as_one_string_bars_that_category():
    """`bars_melee_from` of `"person"` keeps goblins, which are persons, from starting a melee with Hild.

    Before, the string was read one letter at a time, so it barred nobody.
    """
    game = pf.battle((pf.HILD,), adventure=_quiet_corridor(), light=True, distance=5)
    pf.attach(game, EffectDefinition(kind="ward", params={"bars_melee_from": "person"}), pf.named(game, "Hild"))
    events = [event for _ in range(3) for event in pf.play(game)]
    assert pf.monster_attacks(game, events) == []


def test_a_web_holds_a_strength_tier_it_gives_no_rounds_for_as_normal_strength():
    """A spell like *web* without `giant_strength_rounds` holds a giant-strength creature for its escape dice.

    Before, the cast raised `KeyError`.
    """
    from osrlib.core.clock import ROUNDS_PER_TURN
    from osrlib.core.spells import CastContext, cast_spell
    from test_casting import Harness, build_caster, profile_of

    web = SpellTemplate.model_validate(_built_in_document("web", "entangle", {"giant_strength_rounds": None}))
    harness = Harness()
    magic_user = build_caster("magic_user", 3, spell_book=(web.id,), memorized=(web.id,))
    giant = build_caster("fighter", 1, name="giant")
    harness.add(magic_user, giant)
    cast_spell(
        magic_user,
        web,
        "entangle",
        profile=profile_of(magic_user),
        targets=[giant],
        context=CastContext(strength_tiers={giant.id: "giant"}),
        ledger=harness.ledger,
        clock=harness.clock,
        allocator=harness.allocator,
        registry=harness.registry,
        ruleset=harness.ruleset,
        stream=harness.magic,
        effects_stream=harness.effects,
    )
    (held,) = harness.ledger.active_on(giant.id, "web")
    assert 2 * ROUNDS_PER_TURN <= held.expires_round <= 8 * ROUNDS_PER_TURN  # 2d4 turns


def test_every_effect_kind_has_a_params_check():
    """A kind added to `EFFECT_KINDS` without a check would load with any params."""
    from osrlib.core.spells import _SPELL_EFFECT_PARAM_CHECKS, EFFECT_KINDS

    assert set(_SPELL_EFFECT_PARAM_CHECKS) == EFFECT_KINDS


def test_the_checked_light_and_darkness_kinds_are_the_sessions():
    """`osrlib.core` can't import the crawl, so it writes the session's light and darkness kinds out again."""
    from osrlib.core.effects import _DARKNESS_EFFECT_KINDS, _LIGHT_EFFECT_KINDS

    assert _LIGHT_EFFECT_KINDS == LIGHT_EFFECT_KINDS
    assert _DARKNESS_EFFECT_KINDS == DARKNESS_EFFECT_KINDS


@pytest.mark.parametrize(
    ("value", "permanent"), [("false", False), ("FALSE", False), (0, False), ("True", True), (1, True)]
)
def test_a_flag_is_read_by_its_meaning(value, permanent):
    """`permanent` of `"false"` or `0` leaves *cause disease* its duration. Before, any non-empty string was true."""
    document = _built_in_document("cure_disease", "afflict", {"permanent": value}, reversed=True)
    spell = SpellTemplate.model_validate(document)
    game = pf.session(0, (pf.HILD, pf.TAM), levels=LEVELS, adventure=_adventure(document), light=True)
    hild = pf.named(game, "Hild")
    _curse_saves(game, hild, ALWAYS_FAIL)
    caster = _memorize(game, "Tam", spell.id, True)
    cast = CastSpell(character_id=caster, spell_id=spell.id, mode="afflict", reversed=True, targets=(hild,))
    assert game.execute(cast).accepted
    (disease,) = game.ledger.active_on(hild, "cause_disease")
    assert disease.definition.permanent is permanent
    assert (disease.definition.duration_unit is None) is permanent


def test_a_splash_or_weakness_expiry_play_cant_resolve_is_refused_in_a_save():
    """A splash `dice` that can roll below 0, or a weakness `strength_set` that isn't an ability score, is refused.

    Before, the save loaded, and the expiry raised `ValueError` from `GameSession.execute` or from the view.
    """
    for label, key, value in (("splash", "dice", "1d2-5"), ("weakness_onset", "strength_set", 99)):
        fields, where, scenario, template = SAVED_EFFECTS[label]
        definition = EffectDefinition.model_validate(fields)
        document = _saved_game(definition, where, scenario, template)
        assert _set_param(document, definition, key, value) == 1
        with pytest.raises(ContentValidationError):
            load_game(document)


def test_a_strength_set_modifier_that_isnt_an_ability_score_is_refused():
    """A spell's `strength_set` modifier of 99 and a member's live one are refused when they load.

    Before, the adventure or the save loaded, and the view raised `ValueError` from the ability tables.
    """
    with pytest.raises(ValidationError, match="ability score must be in 3-18, got 99"):
        ModifierSpec(kind="strength_set", value=99)
    assert ModifierSpec(kind="strength_set", value=18).value == 18
    document = _built_in_document("shield", "shield", {})
    document["modes"][0]["effect"]["modifiers"] = [{"kind": "strength_set", "value": 99}]
    with pytest.raises(ValidationError, match="ability score"):
        _adventure(document)
    game = pf.session(0, (pf.HILD,), adventure=_quiet_corridor(), light=True)
    curse = EffectDefinition(kind="ring_of_weakness", modifiers=(ModifierSpec(kind="strength_set", value=3),))
    pf.attach(game, curse, pf.named(game, "Hild"))
    saved = save_game(game)
    saved["payload"]["party_state"]["party"]["members"][0]["stat_modifiers"][0]["value"] = 99
    with pytest.raises(ContentValidationError):
        load_game(saved)


MODIFIER_VALUES = (99, -99, 0, -1, 10**6, -(10**6))


@pytest.mark.parametrize("kind", sorted(__import__("osrlib.core.effects").core.effects.MODIFIER_KINDS))
def test_a_modifier_of_any_kind_and_value_is_refused_or_plays(kind):
    """Each modifier kind with extreme values is refused when it's built, or a battle with it on Hild or on a goblin
    runs, with views, without raising."""
    outcomes: Counter[str] = Counter()
    for value in MODIFIER_VALUES:
        try:
            spec = ModifierSpec(kind=kind, value=value, dice="1d4" if kind == "weapon_damage_dice_bonus" else None)
        except ValidationError:
            outcomes["refused"] += 1
            continue
        for on_monster in (False, True):
            game = pf.battle((pf.HILD, pf.TAM), adventure=_quiet_corridor(), light=True, distance=5)
            target = game.encounter.groups[0].monster_ids[0] if on_monster else pf.named(game, "Hild")
            pf.attach(game, EffectDefinition(kind="test_modifier", modifiers=(spec,)), target)
            _fight(game)  # raising here is the third outcome
            outcomes["played"] += 1
    assert outcomes["refused"] == (len(MODIFIER_VALUES) if kind == "strength_set" else 0)


def test_per_level_damage_dice_keep_their_multiplier_and_scale_past_the_grammar():
    """`1d6x2` per level at level 14 rolls 14 dice and doubles them. Before, the multiplier was dropped.

    A per-level `999d6` at level 14 rolls 13986 dice. Before, the cast raised `ContentValidationError`, because the
    scaled count had more digits than the dice grammar allows.
    """
    for per_level, dice, doubled in (("1d6x2", 14, True), ("999d6", 999 * 14, False)):
        document = _built_in_document("fire_ball", "damage", {"dice_per_level": per_level})
        spell = SpellTemplate.model_validate(document)
        game = pf.battle(_roster(spell), levels=LEVELS, adventure=_adventure(document), light=True, distance=30)
        caster = _memorize(game, "Wren", spell.id, False)
        events = pf.play(
            game, pf.declare(caster, "cast", spell_id=spell.id, spell_mode="damage", target_group_id=pf.group_id(game))
        )
        dealt = [event for event in events if event.code == "combat.damage.dealt" and event.attacker_id == caster]
        assert dealt
        for event in dealt:
            assert len(event.rolls) == dice
            if doubled:
                assert event.amount == 2 * sum(event.rolls)


def test_a_dice_duration_keeps_its_multiplier():
    """A *sleep* lasting `1d4x10` turns attaches as `1d4x10`. Before, the multiplier was dropped, so it lasted 1d4.

    A multiplier with a per-level bonus is refused, because the bonus would be added before the multiplier.
    """
    document = _built_in_document("sleep", "hd_budget", {})
    document["duration_spec"] = {"kind": "fixed", "unit": "turn", "dice": "1d4x10"}
    with pytest.raises(ValidationError, match="multiplier can't have a per-level bonus"):
        SpellTemplate.model_validate({**document, "duration_spec": {**document["duration_spec"], "per_level": 1}})
    spell = SpellTemplate.model_validate(document)
    game = pf.battle(_roster(spell), levels=LEVELS, adventure=_adventure(document), light=True, distance=30)
    caster = _memorize(game, "Wren", spell.id, False)
    pf.play(
        game, pf.declare(caster, "cast", spell_id=spell.id, spell_mode="hd_budget", target_group_id=pf.group_id(game))
    )
    asleep = [effect for effect in game.ledger.effects if effect.definition.condition is Condition.ASLEEP]
    assert asleep
    assert {effect.definition.duration_dice for effect in asleep} == {"1d4x10"}


def test_a_duration_bonus_past_the_dice_grammar_holds_at_the_bound():
    """*Fly* with a `per_level` of 100,000 cast at level 14 attaches `1d6+999999` turns.

    Before, the cast raised `ContentValidationError`, because `1d6+1400000` isn't a dice expression.
    """
    document = _built_in_document("fly", "grant", {})
    document["duration_spec"]["per_level"] = 100_000
    spell = SpellTemplate.model_validate(document)
    game = pf.session(0, _roster(spell), levels=LEVELS, adventure=_adventure(document), light=True)
    caster = _memorize(game, "Wren", spell.id, False)
    hild = pf.named(game, "Hild")
    assert game.execute(CastSpell(character_id=caster, spell_id=spell.id, mode="grant", targets=(hild,))).accepted
    (flight,) = game.ledger.active_on(hild, "fly")
    assert flight.definition.duration_dice == "1d6+999999"


@pytest.mark.parametrize("per_level", [100_000, -100_000, 10**6, -(10**6), 10**12, -(10**12)])
def test_a_dice_duration_with_any_per_level_bonus_loads_and_plays(per_level):
    """Each built-in spell with a dice duration, given a huge per-level bonus, casts and plays without raising."""
    played = []
    for spell in load_spells().spells:
        if spell.duration_spec.dice is None:
            continue
        for reversed, mode in _forms(spell):
            if mode.manual or mode.effect is None:
                continue
            document = _spell_document(spell, reversed, mode.key, {})
            document["duration_spec"] = {**document["duration_spec"], "per_level": per_level}
            assert _play_spell(spell, reversed, mode, document)  # raising here fails the test
            played.append(spell.id)
    assert {"fly", "sleep"} <= set(played)

"""Qualify local IDs and collect the definitions each state needs from other adventures.

For example, a `silver-key` from `mines` becomes `@mines/silver-key` so it can't satisfy
a gate in another adventure that requires its own `silver-key`. Display names stay the same.
"""

import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from functools import cache
from typing import TYPE_CHECKING, Annotated, Any, Literal, TypeAliasType, get_args

from pydantic import BaseModel, Field

from osrlib.core.character import Character
from osrlib.core.classes import WeaponPolicy
from osrlib.core.effects import ActiveEffect, Condition, EffectDefinition
from osrlib.core.items import (
    AmmunitionTemplate,
    ItemTemplate,
    MagicItemInstance,
    ValuableInstance,
    _EquipmentTemplate,
)
from osrlib.core.monsters import MonsterAbility
from osrlib.core.spells import MemorizedSpell, SpellEffect, SpellMode, SpellTemplate
from osrlib.crawl.dungeon import DroppedItem
from osrlib.crawl.gates import _LASTING_MODIFIER_PREFIX
from osrlib.data import load_magic_items, load_spells

if TYPE_CHECKING:
    from osrlib.crawl.adventure import Adventure
    from osrlib.crawl.states import AdventureState, PartyState, RegionState, TownState


_KEY_PATTERN = r"[a-z0-9][a-z0-9_-]{0,39}"
_Key = Annotated[str, Field(pattern=rf"^{_KEY_PATTERN}$")]
"""Format shared by adventure keys and setting IDs."""
_TownKey = Annotated[str, Field(pattern=rf"^{_KEY_PATTERN}(:[^:]+)?$", max_length=241)]
"""The key of a town: its adventure's key, or `<setting>:<town>` for a town on a map, which no adventure key can be."""

_QUALIFIED = re.compile(rf"@({_KEY_PATTERN})/(.+)", re.DOTALL)


def _qualified_id(text: str) -> tuple[str, str] | None:
    """Split a qualified id into its key and local id. An ordinary id such as `@key` has no key."""
    match = _QUALIFIED.fullmatch(text)
    return (match[1], match[2]) if match else None


def _check_key(key: str) -> None:
    """Raise `ValueError` if the key isn't a string or has an invalid format."""
    if not isinstance(key, str) or not re.fullmatch(_KEY_PATTERN, key):
        raise ValueError(
            f"invalid adventure key {key!r}: use 1 to 40 lowercase ASCII letters, digits, hyphens, or underscores, "
            "starting with a letter or digit"
        )


type _Kind = Literal["item", "spell", "effect", "valuable"]
type _Change = Callable[[_Kind, str], str]

_PLACES: dict[tuple[type, str], _Kind | dict[str, _Kind]] = {
    (_EquipmentTemplate, "id"): "item",
    (AmmunitionTemplate, "fired_by"): "item",
    (WeaponPolicy, "weapon_ids"): "item",
    (DroppedItem, "item_id"): "item",
    (MagicItemInstance, "base_item_id"): "item",
    (MagicItemInstance, "state"): {"spells": "spell"},
    (ValuableInstance, "authored_id"): "valuable",
    (Character, "spell_book"): "spell",
    (MemorizedSpell, "spell_id"): "spell",
    (SpellTemplate, "id"): "spell",
    (SpellEffect, "cures_effect_kinds"): "effect",
    (SpellEffect, "params"): {"effect_kind": "effect"},
    (MonsterAbility, "params"): {"kind": "effect"},
    (EffectDefinition, "kind"): "effect",
}
"""Each field that holds an adventure's names. In a mapping only the listed keys hold names."""


@cache
def _places(model: type) -> dict[str, _Kind | dict[str, _Kind]]:
    return {field: kind for (base, field), kind in _PLACES.items() if issubclass(model, base)}


def _models(annotation: object) -> list[type[BaseModel]]:
    """Return the models that a field's annotation names."""
    if isinstance(annotation, TypeAliasType):
        return _models(annotation.__value__)
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    return [model for argument in get_args(annotation) for model in _models(argument)]


@cache
def _walk_fields(model: type[BaseModel]) -> tuple[str, ...]:
    """Skip fields without names or nested models, including opaque listener data."""
    return tuple(
        name for name, field in model.model_fields.items() if name in _places(model) or _models(field.annotation)
    )


def _walk(value: Any, change: _Change, kind: _Kind | dict[str, _Kind] | None = None) -> Any:
    """Visit each name once, copying only the paths to changed names, including through frozen models."""
    if isinstance(value, ActiveEffect) and value.rule is not None:
        # The effect is osrlib's own, whatever an adventure calls its kinds.
        return value
    if isinstance(value, BaseModel):
        places = _places(type(value))
        updates = {}
        for field in _walk_fields(type(value)):
            if field == "params" and isinstance(value, MonsterAbility) and value.tag != "disease":
                continue
            old = getattr(value, field)
            new = _walk(old, change, places.get(field))
            if new is not old:
                updates[field] = new
        return value.model_copy(update=updates) if updates else value
    if isinstance(value, Mapping):
        updates = {}
        for key, old in value.items():
            if isinstance(kind, dict) and key not in kind:
                continue
            new = _walk(old, change, kind.get(key) if isinstance(kind, dict) else None)
            if new is not old:
                updates[key] = new
        return {**value, **updates} if updates else value
    if isinstance(value, tuple | list):
        entries = [_walk(entry, change, kind) for entry in value]
        return type(value)(entries) if any(a is not b for a, b in zip(value, entries, strict=True)) else value
    if isinstance(value, str) and isinstance(kind, str) and value:
        new = change(kind, value)
        return value if new == value else new
    return value


def _names_in(value: object) -> set[tuple[_Kind, str]]:
    """Return the names in a state or definition, each with the kind of thing it names."""
    names: set[tuple[_Kind, str]] = set()

    def note(kind: _Kind, text: str) -> str:
        names.add((kind, text))
        return text

    _walk(value, note)
    return names


def _effects(spell: SpellTemplate) -> Iterable[SpellEffect]:
    for form in (spell, spell.reversed_form):
        if form:
            for mode in form.modes:
                if mode.effect:
                    yield mode.effect


@cache
def _shared_kinds() -> frozenset[str]:
    """Effect kinds that play or the built-in catalogs give the same meaning everywhere."""
    kinds: set[str] = set(
        "anti_magic_shell blindness burning_oil_pool confusion cursed_slow_healing deprivation disease fatigue fear "
        "infravision invulnerability_cooldown light mummy_rot paralysis petrification poison potion_sickness "
        "protection_ward raise_dead_weakness regeneration ring_of_weakness ring_of_weakness_onset silence sleep "
        "splash_douse web".split()
    )
    kinds.update(condition.value for condition in Condition)
    kinds.update(f"trap_{condition.value}" for condition in Condition)
    for spell in load_spells().spells:
        kinds.add(spell.id)
        for effect in _effects(spell):
            kinds.add(str(effect.params.get("effect_kind", spell.id)))
            kinds.update(effect.cures_effect_kinds)
    for item in load_magic_items().items:
        if item.effect and item.effect.kind in ("potion", "condition_area"):
            kinds.add(str(item.effect.params.get("effect_kind", item.id)))
    return frozenset(kinds)


def _carried_spell(spell: SpellTemplate) -> SpellTemplate:
    """Make a shared effect kind explicit if it previously defaulted to the spell's local ID."""
    parts = _qualified_id(spell.id)
    if not parts or parts[1] not in _shared_kinds():
        return spell
    original = parts[1]

    def explicit(mode: SpellMode) -> SpellMode:
        effect = mode.effect
        if not effect or effect.kind not in ("condition", "modifiers", "attach_only") or "effect_kind" in effect.params:
            return mode
        params = {**effect.params, "effect_kind": original}
        return mode.model_copy(update={"effect": effect.model_copy(update={"params": params})})

    reverse = spell.reversed_form
    if reverse:
        reverse = reverse.model_copy(update={"modes": tuple(map(explicit, reverse.modes))})
    return spell.model_copy(update={"modes": tuple(map(explicit, spell.modes)), "reversed_form": reverse})


def _local(kind: _Kind, text: str, key: str | None) -> str:
    """Remove exactly one matching qualifier, or any one qualifier when measuring a template."""
    prefix = _LASTING_MODIFIER_PREFIX if kind == "effect" and text.startswith(_LASTING_MODIFIER_PREFIX) else ""
    parts = _qualified_id(text.removeprefix(prefix))
    return prefix + parts[1] if parts and key in (None, parts[0]) else text


def _local_template[T](template: T) -> T:
    """Return a carried definition as measured in its adventure, before qualification."""
    return _walk(template, lambda kind, text: _local(kind, text, None))


def _local_items(key: str, *states: PartyState | RegionState | TownState) -> list[ItemTemplate]:
    """Restore local IDs in the definitions of items qualified with `key` at hand-off."""
    return [
        _walk(item, lambda kind, text: _local(kind, text, key))
        for state in states
        for item in state.items
        if _local("item", item.id, key) != item.id
    ]


def _restore_names[T: (PartyState, RegionState, TownState, AdventureState)](state: T, key: str) -> T:
    """Restore this adventure's names. Its own definitions come from the adventure again."""
    foreign = state.model_copy(
        update={
            "items": tuple(item for item in state.items if _local("item", item.id, key) == item.id),
            "spells": tuple(spell for spell in state.spells if _local("spell", spell.id, key) == spell.id),
        }
    )
    return _walk(foreign, lambda kind, text: _local(kind, text, key))


class _AdventureNames:
    """Map an adventure's local IDs to their qualified forms.

    Call `qualify` on the party and town, then `collect_definitions` on the two results and a
    copy of the adventure state. The adventure's own state stays local.
    """

    def __init__(self, adventure: Adventure, key: str) -> None:
        """Index the adventure's definitions. Raise `ValueError` for an invalid key."""
        _check_key(key)
        self.key = key
        self._items = {item.id for item in adventure.items}
        self._spells = {spell.id for spell in adventure.spells}
        effects = _names_in((adventure.spells, adventure.monsters))
        effect_names = {name for role, name in effects if role == "effect"}
        self._kinds = (self._spells | effect_names) - _shared_kinds()
        self._definitions = (adventure.items, adventure.spells)

    def qualify_name(self, kind: _Kind, text: str) -> str:
        """Give one local name its qualified spelling, leaving shared and foreign names alone."""
        if (kind == "item" and text not in self._items) or (kind == "spell" and text not in self._spells):
            return text
        prefix = ""
        if kind == "effect":
            if text.startswith(_LASTING_MODIFIER_PREFIX):
                prefix = _LASTING_MODIFIER_PREFIX
                text = text.removeprefix(prefix)
            elif text not in self._kinds:
                return text
        return prefix + (text if _qualified_id(text) else f"@{self.key}/{text}")

    def qualify[T: (PartyState, RegionState, TownState, AdventureState)](self, state: T) -> T:
        """Return an independent copy, even when the block has no local names to qualify."""
        return _walk(state.model_copy(deep=True), self.qualify_name)

    def collect_definitions(self, *states: PartyState | RegionState | TownState | AdventureState) -> None:
        """Replace each state's definitions in place with those it needs, sorted by ID.

        Pool definitions first because an item can move between states. Start with references
        outside the definitions, then follow dependencies. Include a bow's ammunition even when
        the party has none, since `fired_by` determines whether the bow needs ammunition.
        """
        own_items, own_spells = _walk(self._definitions, self.qualify_name)
        items = {item.id: item for item in own_items}
        spells = {spell.id: spell for spell in own_spells}
        for state in states:
            items.update((item.id, item) for item in state.items)
            spells.update((spell.id, spell) for spell in state.spells)

        ammunition: dict[str, list[str]] = defaultdict(list)
        for item in items.values():
            if isinstance(item, AmmunitionTemplate):
                for weapon in item.fired_by:
                    if weapon in items:
                        ammunition[weapon].append(item.id)
        makers: dict[str, list[str]] = defaultdict(list)
        for spell in spells.values():
            for effect in _effects(spell):
                kind = effect.params.get("effect_kind")
                if isinstance(kind, str) and _qualified_id(kind):
                    makers[kind].append(spell.id)

        for state in states:
            state.items = ()
            state.spells = ()
            pending = list(_names_in(state))
            seen: set[tuple[_Kind, str]] = set()
            needed_items: dict[str, ItemTemplate] = {}
            needed_spells: dict[str, SpellTemplate] = {}
            while pending:
                role, name = pending.pop()
                if (role, name) in seen:
                    continue
                seen.add((role, name))
                if role == "item" and name in items:
                    needed_items[name] = items[name]
                    pending.extend(("item", arrow) for arrow in ammunition.get(name, ()))
                    pending.extend(_names_in(items[name]))
                elif role == "effect":
                    pending.extend(("spell", source) for source in makers.get(name, ()))
                    pending.append(("spell", name))
                elif role == "spell" and name in spells:
                    needed_spells[name] = spells[name]
                    pending.extend(_names_in(spells[name]))
            state.items = tuple(needed_items[name] for name in sorted(needed_items))
            state.spells = tuple(needed_spells[name] for name in sorted(needed_spells))

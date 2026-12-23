"""The handler of `ChooseClass`, and the check it shares with the player view.

A normal human, a member of a class whose one level is level 0, takes an adventuring class once they have gained
experience. The kernel's [`choose_class`][osrlib.core.character.choose_class] makes the change, and this module wraps
it in the session's checks and events.
"""

from collections.abc import Mapping

from osrlib.core.abilities import AbilityScore
from osrlib.core.character import (
    ADVANCEMENT_STREAM,
    Character,
    choose_class,
    validate_chosen_class,
    validate_class_choice,
    validate_starting_spells,
)
from osrlib.core.classes import ClassDefinition
from osrlib.core.events import Event
from osrlib.core.items import MagicItemInstance
from osrlib.core.validation import Rejection
from osrlib.crawl._magic_items import _release_instance_effects
from osrlib.crawl._party_members import _member_able
from osrlib.crawl.commands import ChooseClass
from osrlib.crawl.events import ClassChosenEvent
from osrlib.data import load_classes


def _adventuring_classes() -> list[ClassDefinition]:
    """The built-in classes a normal human can take, in the catalog's order: every class whose lowest level is 1."""
    return [definition for definition in load_classes().classes if definition.min_level >= 1]


def _allowed_classes(scores: Mapping[AbilityScore, int], level: int = 1) -> list[ClassDefinition]:
    """The built-in classes somebody with these scores can take at `level`, in the catalog's order.

    They're the classes that reach the level and whose minimum scores `validate_class_choice` finds met.
    """
    return [
        definition
        for definition in _adventuring_classes()
        if level <= definition.max_level and not validate_class_choice(dict(scores), definition)
    ]


def _choice_check(session, character_id: str, class_id: str) -> tuple[Character | None, ClassDefinition | None, list]:
    """Return the member and the class a `ChooseClass` names, or the reason the session refuses it.

    The checks, in order: `_member_able` for the member, `creation.class.unknown` for a class id that names no
    built-in class, and then [`validate_chosen_class`][osrlib.core.character.validate_chosen_class]. The spell book
    is checked after these, by the handler. The check reads state and takes no draw.
    """
    member, rejections = _member_able(session, character_id)
    if rejections or member is None:
        return None, None, rejections
    definition = next((known for known in load_classes().classes if known.id == class_id), None)
    if definition is None:
        return None, None, [Rejection(code="creation.class.unknown", params={"class": class_id})]
    rejections = validate_chosen_class(member, definition)
    if rejections:
        return None, None, rejections
    return member, definition, []


def _class_choice_rejections(session, members) -> dict[str, dict[str, tuple[Rejection, ...]]]:
    """The player view's `class_choice_rejections`: for each normal human, the refusal each adventuring class gets.

    `members` is the view's `_sheet_members`, the members whose sheets the players see, so a companion the referee
    runs has no entry. Only a member whose class's lowest level is 0 has an entry, and only while the session is in
    a mode that accepts `ChooseClass`, so the map is empty in a game with no normal human.
    """
    if session.mode not in ChooseClass.allowed_modes:
        return {}
    classes = _adventuring_classes()
    return {
        member.id: {definition.id: tuple(_choice_check(session, member.id, definition.id)[2]) for definition in classes}
        for member in members
        if member.id is not None and member.definition.min_level == 0
    }


def _handle_choose_class(session, command: ChooseClass) -> tuple[list[Rejection], list[Event]]:
    member, definition, rejections = _choice_check(session, command.character_id, command.class_id)
    if member is None or definition is None:
        return rejections, []
    spells = session.effective_spells
    book_rejections = validate_starting_spells(definition, spells, command.spell_ids)
    if book_rejections:
        return book_rejections, []
    # Every refusal is behind us, so the hit die is the command's first draw.
    result = choose_class(
        member,
        definition,
        ruleset=session.ruleset,
        stream=session.streams.get(ADVANCEMENT_STREAM),
        spell_ids=command.spell_ids,
        spell_catalog=spells,
    )
    events: list[Event] = []
    for item_id in result.unequipped_item_ids:
        magic = member.inventory.magic_item(item_id)
        if isinstance(magic, MagicItemInstance):
            events.extend(_release_instance_effects(session, magic))
    events.insert(
        0,
        ClassChosenEvent(
            character_id=command.character_id,
            class_id=result.class_id,
            previous_class_id=result.previous_class_id,
            level=result.level,
            xp_before=result.xp_before,
            xp_after=result.xp_after,
            hp_rolled=result.hit_point_roll.hit_points,
            hp_gained=result.hp_gained,
            unequipped_item_ids=result.unequipped_item_ids,
        ),
    )
    return [], events


_HANDLERS = {ChooseClass: _handle_choose_class}

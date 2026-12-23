"""The bonus or the penalty a hazard leaves on a member: laying one, lifting it, and telling the players when it ends.

A `LastingModifier` runs on the effects ledger, under a kind made from its authored id. The players never see the id.
They tie the events and the player view's entry together by an opaque `modifier:` handle.
"""

import hmac
from hashlib import sha256
from typing import Any, Literal

from osrlib.core.effects import EFFECTS_STREAM, ActiveEffect, EffectDefinition
from osrlib.core.events import Event
from osrlib.crawl._feature_handles import _player_handle_key
from osrlib.crawl.dungeon import LastingModifier
from osrlib.crawl.events import LastingModifierEvent
from osrlib.crawl.gates import _LASTING_MODIFIER_PREFIX, _lasting_modifier_kind

_HANDLE_DOMAIN = b"osrlib:player-modifier-handle:v1\0"
_HANDLE_PREFIX = "modifier:"
_LABEL_PARAM = "label"
"""The param of the effect's definition that has the author's label, so the ledger alone can name what a member
carries."""
_CURSE_PARAM = "curse"
"""The param that marks a modifier *remove curse* lifts. It's absent from any other modifier's definition."""


def _is_lasting_modifier(effect: ActiveEffect) -> bool:
    return effect.definition.kind.startswith(_LASTING_MODIFIER_PREFIX)


def _is_curse(effect: ActiveEffect) -> bool:
    """Whether the effect is a lasting modifier its author marked as a curse, which *remove curse* lifts."""
    return _is_lasting_modifier(effect) and effect.definition.params.get(_CURSE_PARAM) is True


def _modifier_view_fields(session, effect: ActiveEffect) -> dict[str, Any]:
    """What the players are told of a lasting modifier: its handle, its label, and what it does."""
    modifier_id = effect.definition.kind.removeprefix(_LASTING_MODIFIER_PREFIX)
    digest = hmac.digest(_player_handle_key(session), _HANDLE_DOMAIN + modifier_id.encode(), sha256)
    return {
        "modifier_handle": _HANDLE_PREFIX + digest.hex(),
        "label": str(effect.definition.params.get(_LABEL_PARAM, "")),
        "modifiers": effect.definition.modifiers,
    }


def _modifier_event(
    session, effect: ActiveEffect, change: Literal["laid", "lifted", "expired"]
) -> LastingModifierEvent:
    return LastingModifierEvent(
        code=f"party.modifier.{change}",
        character_id=effect.target_ref,
        modifier_id=effect.definition.kind.removeprefix(_LASTING_MODIFIER_PREFIX),
        **_modifier_view_fields(session, effect),
    )


def _carried(session, member_id: str, modifier_id: str) -> list[ActiveEffect]:
    """The effects of one lasting modifier on a member: one, or none."""
    return session.ledger.active_on(member_id, _lasting_modifier_kind(modifier_id))


def _lay_modifier(session, member, modifier: LastingModifier) -> list[Event]:
    """Attach a lasting modifier to a member in place of the one with the same id, and tell the players.

    The duration rolls on the effects stream, as every effect's does.
    """
    events: list[Event] = []
    for effect in _carried(session, member.id, modifier.id):
        events.extend(session.ledger.release(effect.effect_id, session.registry()))
    definition = EffectDefinition(
        kind=_lasting_modifier_kind(modifier.id),
        duration_unit=modifier.duration_unit,
        duration_amount=modifier.duration_amount,
        duration_dice=modifier.duration_dice,
        modifiers=modifier.modifiers,
        params={_LABEL_PARAM: modifier.label, **({_CURSE_PARAM: True} if modifier.curse else {})},
    )
    effect, attached = session.ledger.attach(
        definition,
        member.id,
        clock=session.clock,
        allocator=session.allocator,
        registry=session.registry(),
        stream=session.streams.get(EFFECTS_STREAM),
    )
    return [*events, *attached, _modifier_event(session, effect, "laid")]


def _lift_modifier(session, member_id: str, modifier_id: str) -> list[Event]:
    """Take a lasting modifier off a member, and tell the players."""
    return [event for effect in _carried(session, member_id, modifier_id) for event in _lift_effect(session, effect)]


def _lift_effect(session, effect: ActiveEffect) -> list[Event]:
    """End a lasting modifier's effect, and tell the players it's lifted."""
    released = session.ledger.release(effect.effect_id, session.registry())
    return [*released, _modifier_event(session, effect, "lifted")]

"""Waking a creature that a *sleep* spell put to sleep.

The OSE SRD's Sleep page says "**Awakening:** Enchanted creatures can be forcefully awakened (e.g. by slapping)."
[`WakeMember`][osrlib.crawl.commands.WakeMember], a battle's `wake` declaration, and a policy's `wake` monster action
all judge the sleeper with `_sleeper_rejection` and wake them with `_wake`, so the three agree.
"""

from typing import Any

from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import Event, Visibility
from osrlib.core.validation import Rejection
from osrlib.crawl._party_members import _member_able
from osrlib.crawl.commands import SessionMode, WakeMember
from osrlib.crawl.events import SleeperWokenEvent

_SLEEP_SPELL_KIND = "sleep"
"""The effect kind that a *sleep* spell's effect has, from the spell's id. Only a sleep of this kind can be woken."""


def _sleep_effects(session, creature) -> list:
    """The effects that hold `creature` asleep, in ledger order. The call reads state and takes no draw."""
    return [
        effect
        for effect in session.ledger.active_on(getattr(creature, "id", "") or "")
        if effect.definition.condition is Condition.ASLEEP
    ]


def _sleeper_rejection(session, sleeper) -> Rejection | None:
    """Why `sleeper` can't be shaken awake now, or None when every sleep on them is the *sleep* spell's.

    The checks, in order: a dead sleeper gets `party.member.dead`, a petrified one
    `exploration.wake.target_petrified`, one who isn't asleep `exploration.wake.not_asleep`, and one with a sleep of
    any other kind, such as a referee's `asleep` or a trap's `trap_asleep`, `exploration.wake.not_enchanted`. Each
    has the sleeper's id as `character`. The call reads state and takes no draw.
    """
    sleeper_id = getattr(sleeper, "id", "") or ""
    if has_condition(sleeper, Condition.DEAD):
        return Rejection(code="party.member.dead", params={"character": sleeper_id})
    if has_condition(sleeper, Condition.PETRIFIED):
        return Rejection(code="exploration.wake.target_petrified", params={"character": sleeper_id})
    if not has_condition(sleeper, Condition.ASLEEP):
        return Rejection(code="exploration.wake.not_asleep", params={"character": sleeper_id})
    held = {record.effect_id for record in sleeper.conditions if record.condition is Condition.ASLEEP}
    spell = {
        effect.effect_id for effect in _sleep_effects(session, sleeper) if effect.definition.kind == _SLEEP_SPELL_KIND
    }
    if not held <= spell:
        return Rejection(code="exploration.wake.not_enchanted", params={"character": sleeper_id})
    return None


def _wake_rejections(session, waker_id: str, sleeper_id: str) -> tuple[Any, Any, list[Rejection]]:
    """The checks [`WakeMember`][osrlib.crawl.commands.WakeMember] makes of its two members.

    `_handle_wake_member` asks this for its one pair, and a battle's `wake` declaration for its one. The player view's
    `PlayerView.wake_member_rejections` combines the same two checks, one answer for each waker and one for each
    sleeper, so they can't disagree. The waker must be a party member who
    can act (see `_member_able`), and the sleeper a party member who passes `_sleeper_rejection`. The call reads state
    and takes no draw.

    Returns:
        `(waker, sleeper, [])` when both members pass, else `(None, None, rejections)`.
    """
    waker, rejections = _member_able(session, waker_id)
    if rejections:
        return None, None, rejections
    try:
        sleeper = session.member(sleeper_id)
    except ValueError:
        return None, None, [Rejection(code="session.command.unknown_member", params={"character": sleeper_id})]
    refused = _sleeper_rejection(session, sleeper)
    if refused is not None:
        return None, None, [refused]
    return waker, sleeper, []


def _wake(session, waker, sleeper, *, visibility: Visibility = Visibility.PLAYER) -> list[Event]:
    """Wake `sleeper`, whom `_sleeper_rejection` has passed: end each *sleep* effect on them. It takes no draw."""
    events: list[Event] = [
        SleeperWokenEvent(waker_id=waker.id, sleeper_id=sleeper.id, visibility=visibility),
    ]
    for effect in _sleep_effects(session, sleeper):
        events.extend(session.ledger.release(effect.effect_id, session.registry()))
    return events


def _handle_wake_member(session, command: WakeMember) -> tuple[list[Rejection], list[Event]]:
    waker, sleeper, rejections = _wake_rejections(session, command.character_id, command.target_id)
    if rejections:
        return rejections, []
    events = _wake(session, waker, sleeper)
    if session.mode is SessionMode.ENCOUNTER:
        from osrlib.crawl import encounter as encounter_module

        events.extend(encounter_module._pass_round(session))
    return [], events

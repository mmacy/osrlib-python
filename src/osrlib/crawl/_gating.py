"""Applying an authored gate in a command: the check, the tolls the party pays, and the text for a success.

A door, a stair, a trapdoor, a chute, a passage, or a feature's use can have a gate. The check comes after the
command's other validation, so a refusal costs no draw, no time, and no item.
"""

from osrlib.core.events import Event
from osrlib.core.items import _goods_name_fields
from osrlib.crawl import gates
from osrlib.crawl._party_members import _consume_item, _consumed_item_id
from osrlib.crawl.events import ItemConsumedEvent


def _gate_refusal(session, gate, *, setting: bool = False) -> str | None:
    """The gate's refusal beat when one of its conditions fails right now, else `None`.

    A gate check is the last validation step of the command that checks it: every
    other check has already passed, so a refusal from here means the gate alone
    barred the way, and the authored line is the only refusal the player sees. The
    check draws no dice, costs no time, and mutates nothing.

    Args:
        session (osrlib.crawl.session.GameSession): The running session.
        gate (osrlib.crawl.gates.GateSpec | None): The authored gate, or `None`
            for an ungated door or transition.
        setting: Whether to read the setting's flags. Only features supplied by the setting use them.

    Returns:
        `None` when the way is open (an absent gate included), else the gate's
        authored refusal text, which is the empty string when the author wrote none.
    """
    if gate is None:
        return None
    if all(session._condition_holds(condition, setting=setting) for condition in gate.all_conditions):
        return None
    return gate.narrative.refusal if gate.narrative is not None else ""


def _pay_toll(session, gate) -> list[Event]:
    """Take a gate's tolls: for each consuming condition, one instance from the first holder in marching order.

    Consumption is an effect of the successful command, never of evaluation, and
    it happens per success: a toll gate charges again every time it is passed.
    """
    if gate is None:
        return []
    return [_take_toll(session, item_id) for item_id in gates._toll_item_ids(gate.all_conditions)]


def _take_toll(session, item_id: str) -> Event:
    """Take one of an item, or the valuable with that authored id, from the first member who carries it."""
    holder = gates.first_holder(session.party.members, item_id, valuable_ids=session.valuable_ids)
    valuable = gates._carried_valuable(holder, item_id) if holder is not None else None
    if holder is not None and holder.id is not None and valuable is not None:
        # An authored id names a valuable or an item, never both, so the piece is the toll.
        holder.inventory.valuables.remove(valuable)
        return ItemConsumedEvent(character_id=holder.id, item_id=valuable.instance_id, **_goods_name_fields([valuable]))
    instance = _consume_item(holder, item_id) if holder is not None else None
    if holder is None or holder.id is None or instance is None:
        # Unreachable: the gate passed on this very matching rule a moment ago.
        raise ValueError(f"the toll {item_id!r} went missing between the check and the taking")
    return ItemConsumedEvent(
        character_id=holder.id, item_id=_consumed_item_id(instance), **_goods_name_fields([instance])
    )


def _gate_success(gate) -> str | None:
    """The gate's authored success text, when its author wrote one.

    The text goes out on the successful command's event, either the door event or
    the arrival's boundary event, so the text appears with the event it describes.
    """
    if gate is None or gate.narrative is None or not gate.narrative.success:
        return None
    return gate.narrative.success

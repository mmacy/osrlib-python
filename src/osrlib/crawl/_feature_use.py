"""Working a feature: the checks `UseFeature` makes, the price the party pays, and the act.

A `custom` feature with a use is something the players choose to do, such as pulling a lever or asking the hermit
about the well. The command checks that the feature is one the party reaches where it stands, that the use is one the
players are offered, that any creatures the party has met are calm, that the member named, or anyone, can act, the
use's gate, and the use's price, in that order. A party in town reaches every feature of the town. The player view's
`MapFeatureView.uses` reads the same checks. An accepted use takes the gate's tolls and the price, gives the feature's
trap its chance to spring, reports the act, and spends the use's turns, or a round when it has none and an encounter is
open. What the act does is the adventure's trigger.
"""

import hmac
from typing import NamedTuple

from osrlib.core.character import Character
from osrlib.core.combat import incapacitated
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import Event
from osrlib.core.items import (
    Coins,
    ItemInstance,
    MagicItemInstance,
    ValuableInstance,
    _goods_name_fields,
)
from osrlib.core.validation import Rejection
from osrlib.crawl import gates
from osrlib.crawl._arrival import _feature_trap_check
from osrlib.crawl._feature_handles import (
    _USE_HANDLE_PREFIX,
    _FeatureCandidates,
    _resolve_current_feature,
    _ResolvedFeature,
    _setting_feature,
    _shown_uses,
    _use_handle,
)
from osrlib.crawl._gating import _gate_refusal, _gate_success, _pay_toll
from osrlib.crawl._odometer import _spend_turn
from osrlib.crawl._party_location import _level, _position
from osrlib.crawl._party_members import _consumed_item_id, _member_able, _remove_instance
from osrlib.crawl._pay import _party_coin_cp, _paying_members
from osrlib.crawl.commands import UseFeature
from osrlib.crawl.dungeon import FeatureSpec, FeatureUseSpec, PriceSpec
from osrlib.crawl.encounter import _calm, _pass_round, _spend_act_turns
from osrlib.crawl.events import FeatureUsedEvent, ItemsRemovedEvent


class _ResolvedUse(NamedTuple):
    """The use a `UseFeature` names, resolved to its feature and its spec."""

    target: _ResolvedFeature
    feature: FeatureSpec
    use: FeatureUseSpec
    actor: Character
    """The member who acts."""


def _use_feature_rejections(
    session,
    feature_id: str,
    use_id: str | None = None,
    candidates: _FeatureCandidates | None = None,
    *,
    character_id: str | None = None,
) -> tuple[list[Rejection], _ResolvedUse | None]:
    """Return why the session refuses a `UseFeature` of `feature_id` now, or no rejection and the use it names.

    The checks come in this order:

    1. `exploration.feature.unknown` for an id that names no feature the party reaches where it stands.
    2. The use, among those on offer now (see `_resolve_use`).
    3. `exploration.feature.not_calm` while an encounter is open whose monsters aren't calm (see `encounter._calm`).
    4. The member in `character_id`, as `_member_able` checks a member who is told to act. When `character_id` is
       `None`, `exploration.feature.nobody_able_to_act` when no living member can act.
    5. `exploration.feature.gate_refused` for a use whose gate the party doesn't meet, as a door checks its gate.
    6. `exploration.feature.cannot_pay` for a use whose price the party can't pay in full.

    The feature comes first, so a feature the party can't reach answers `unknown` whatever state the party is in, and
    the view offers no button for it. A construction trick the party hasn't found, and a feature or a use whose
    `shown_when` doesn't hold, get the answer an id that names nothing gets, so a refusal never shows the players
    something the view doesn't.
    The command's mode check comes before all of these, in the session. `UseFeature` asks this function, and the
    player view asks `_use_rejections_by_member`, which makes the same checks, so the two can't disagree. Pass
    `candidates` as `_current_feature_candidates` returns them to skip building them again. The call reads state and
    takes no draw.
    """
    found = _find_use(session, feature_id, use_id, candidates)
    if isinstance(found, Rejection):
        return [found], None
    if character_id is not None:
        actor, unable = _member_able(session, character_id)
        if unable:
            return unable, None
    else:
        actor = _first_able_member(session)
        if actor is None:
            return [Rejection(code="exploration.feature.nobody_able_to_act")], None
    refusal = _terms_refusal(session, found)
    if refusal is not None:
        return [refusal], None
    return [], _ResolvedUse(found.target, found.feature, found.use, actor)


def _use_rejections_by_member(
    session, feature_id: str, use_id: str, candidates: _FeatureCandidates
) -> tuple[tuple[Rejection, ...], dict[str, tuple[Rejection, ...]]]:
    """What a `UseFeature` of a use would get with no member named, and with each member named, by their id.

    The player view asks this, and the answers are the ones `_use_feature_rejections` gives, from the same checks in
    the same order. The feature, the use, its gate, and its price are read once for all the members, because an
    adventure can have any number of uses and reading each one for each member made a view take half a minute. The map
    is empty for a feature the party can't reach.
    """
    found = _find_use(session, feature_id, use_id, candidates)
    members = [member.id for member in session.party.members]
    if isinstance(found, Rejection):
        reached = found.code != "exploration.feature.unknown"
        return (found,), dict.fromkeys(members, (found,)) if reached else {}
    refusal = _terms_refusal(session, found)
    terms = () if refusal is None else (refusal,)
    nobody = _first_able_member(session) is None
    anyone = (Rejection(code="exploration.feature.nobody_able_to_act"),) if nobody else terms
    return anyone, {member_id: tuple(_member_able(session, member_id)[1]) or terms for member_id in members}


class _FoundUse(NamedTuple):
    """A use on offer now that passes every check that comes before the member who acts."""

    target: _ResolvedFeature
    feature: FeatureSpec
    use: FeatureUseSpec
    params: dict[str, int | str | tuple[int | str, ...]]
    """The params of a refusal: the ids the command gave."""


def _find_use(
    session, feature_id: str, use_id: str | None, candidates: _FeatureCandidates | None
) -> _FoundUse | Rejection:
    """Make checks 1 to 3 of `_use_feature_rejections`, the ones that come before the member who acts."""
    params: dict[str, int | str | tuple[int | str, ...]] = {"feature": feature_id}
    target = _resolve_current_feature(session, feature_id, candidates)
    feature = None if target is None else target.feature
    if target is None or (
        feature is not None
        and feature.kind == "construction_trick"
        and target.ref not in session.dungeon_state.found_tricks
    ):
        return Rejection(code="exploration.feature.unknown", params=params)
    if feature is None or feature.kind != "custom":
        return Rejection(code="exploration.feature.not_usable", params=params)
    use = _resolve_use(session, target, feature, use_id, params)
    if isinstance(use, Rejection):
        return use
    if session.encounter is not None and not _calm(session.encounter):
        return Rejection(code="exploration.feature.not_calm", params={"stance": session.encounter.stance or ""})
    if use_id is not None:
        params["use"] = use_id
    return _FoundUse(target, feature, use, params)


def _terms_refusal(session, found: _FoundUse) -> Rejection | None:
    """Make checks 5 and 6 of `_use_feature_rejections`, the gate and the price, which don't read who acts."""
    use, params = found.use, dict(found.params)
    refusal = _gate_refusal(session, use.requires, setting=_setting_feature(session, found.feature))
    if refusal is not None:
        if refusal:
            params["refusal"] = refusal
        return Rejection(code="exploration.feature.gate_refused", params=params)
    if use.price is not None and not _can_pay(session, use.price):
        if use.narrative is not None and use.narrative.refusal:
            params["refusal"] = use.narrative.refusal
        return Rejection(code="exploration.feature.cannot_pay", params=params)
    return None


def _first_able_member(session) -> Character | None:
    """The first living member in marching order who can choose what they do, or `None` when nobody can.

    It's `None` exactly when `encounter._nobody_able_to_act` is true: each member is paralysed, petrified, asleep, or
    confused. While a player view is being built, the session's `_MemberFacts` keeps the answer.
    """
    facts = session._member_facts
    if facts is not None and facts.first_able is not None:
        return facts.first_able[0]
    first = next(
        (
            member
            for member in session.party.living_members()
            if not incapacitated(member) and not has_condition(member, Condition.CONFUSED)
        ),
        None,
    )
    if facts is not None:
        facts.first_able = (first,)
    return first


def _resolve_use(
    session,
    target: _ResolvedFeature,
    feature: FeatureSpec,
    use_id: str | None,
    params: dict[str, int | str | tuple[int | str, ...]],
) -> FeatureUseSpec | Rejection:
    """Return the use on offer that `use_id` names, or the refusal, with `params` naming the feature.

    Only the uses on offer count, so a use whose `shown_when` doesn't hold is as unknown as an id no use has, and a
    refusal for a missing id never tells the players that the feature has another use. With no id, the feature's one
    use on offer is the one meant.
    """
    shown = _shown_uses(session, feature)
    if use_id is None:
        if len(shown) == 1:
            return shown[0]
        if shown:
            return Rejection(code="exploration.feature.use_required", params=params)
        return Rejection(code="exploration.feature.not_usable", params=params)
    if use_id.startswith(_USE_HANDLE_PREFIX):
        for use in shown:
            handle = _use_handle(session, target.dungeon_id, target.level_number, feature.id, use.id)
            if hmac.compare_digest(handle.encode(), use_id.encode()):
                return use
    else:
        for use in shown:
            if use.id == use_id:
                return use
    return Rejection(code="exploration.feature.use_unknown", params={**params, "use": use_id})


def _handle_use_feature(session, command: UseFeature) -> tuple[list[Rejection], list[Event]]:
    rejections, resolved = _use_feature_rejections(
        session, command.feature_id, command.use_id, character_id=command.character_id
    )
    if resolved is None:
        return rejections, []
    target, feature, use, actor = resolved
    # The party reaches an area's feature only from the area that owns its cell, so the area that lists it is that one.
    area = None if target.dungeon_id is None else _level(session).area_at(_position(session))
    listed_by_area = area is not None and any(listed is feature for listed in area.features)
    # The tolls and the price are paid as the party acts, so their events come before the act's, as at a gated door.
    events: list[Event] = _pay_toll(session, use.requires)
    if use.price is not None:
        events.extend(_pay_price(session, use.price))
    # The trap springs on the act, so whoever it kills still acted. It can also move the party, so everything the act's
    # event says about the place was read before it.
    in_front_of = session.encounter
    if target.ref is not None:
        events.extend(_feature_trap_check(session, feature, target.ref, target.public_id, triggerer=actor))
    events.append(
        FeatureUsedEvent(
            feature_id=feature.id,
            feature_handle=target.public_id,
            use_id=use.id,
            use_handle=_use_handle(session, target.dungeon_id, target.level_number, feature.id, use.id),
            dungeon_id=target.dungeon_id,
            level_number=target.level_number,
            town_id=target.town_id,
            area_id=area.id if listed_by_area and area is not None else None,
            character_id=actor.id,
            label=use.label,
            narrative=_use_narrative(use),
        )
    )
    if session.encounter is not None:
        # A chute can land the party among other monsters, and the act's time doesn't pass in front of them.
        if session.encounter is in_front_of and session.party.living_members():
            # An act in front of calm creatures takes its turns, with no wandering check, or else the encounter's round.
            events.extend(_spend_act_turns(session, use.turns) if use.turns else _pass_round(session))
    elif use.turns:
        turn_events, _ = _spend_turn(session, turns=use.turns)
        events.extend(turn_events)
    return [], events


def _use_narrative(use: FeatureUseSpec) -> str | None:
    """The text for an accepted use: the gate's success text, then the use's own, with a space between, or `None`."""
    own = use.narrative.success if use.narrative is not None else ""
    return " ".join(text for text in (_gate_success(use.requires), own) if text) or None


# ---------------------------------------------------------------------------- the price


def _can_pay(session, price: PriceSpec) -> bool:
    """Whether the party can pay all of a price now, in coin and in every item. It reads state and takes nothing."""
    if _party_coin_cp(session) < price.value_cp:
        return False
    members = _paying_members(session)
    return all(
        sum(_units_carried(session, member, item.item_id) for member in members) >= item.quantity
        for item in price.items
    )


def _units_carried(session, member: Character, item_id: str) -> int:
    """How many of an item a member carries, by the matching a `has_item` condition does, or 1 for a valuable."""
    if item_id in session.valuable_ids:
        return int(gates._carried_valuable(member, item_id) is not None)
    return sum(instance.quantity for instance in _stacks(member, item_id))


def _stacks(member: Character, item_id: str) -> list[ItemInstance | MagicItemInstance]:
    """A member's stacks of an item, the ones in the pack before anything in use, without spent stacks.

    A payment then takes the spare sword before the one in hand, as a referee's `RemoveItem` does.
    """
    inventory = member.inventory
    return [
        instance
        for instance in (*inventory.items, *inventory.equipped_instances())
        if instance.quantity > 0
        and (instance.template_id if isinstance(instance, MagicItemInstance) else instance.template.id) == item_id
    ]


def _pay_price(session, price: PriceSpec) -> list[Event]:
    """Take a price from the party's packs and purses, in marching order, with one event for each member who pays.

    Each member gives what they have of the items still owed, and as much of the coin still owed as their purse is
    worth, so the first members in marching order pay first. A purse pays its smallest coins first and takes its
    change as the fewest coins, as a referee's `RemoveCoins` by value does. A companion the referee controls pays
    nothing, as for a temple's fee. A magic item in use releases its effects first. Call it only once `_can_pay` holds.

    What a member pays in coin and valuables comes off their treasure baseline, because what they brought on the
    adventure is spent before anything they found. The treasure snapshot stays, so the payment lowers the return award,
    as a referee's `RemoveCoins` does.
    """
    from osrlib.crawl._magic_items import _release_instance_effects
    from osrlib.crawl._peril import _lower_treasure_baseline

    owed_cp = price.value_cp
    owed = {item.item_id: item.quantity for item in price.items}
    events: list[Event] = []
    for member in _paying_members(session):
        item_ids: list[str] = []
        given: list[ItemInstance | MagicItemInstance | ValuableInstance] = []
        for item_id in owed:
            if owed[item_id] and item_id in session.valuable_ids:
                valuable = gates._carried_valuable(member, item_id)
                if valuable is not None:
                    member.inventory.valuables.remove(valuable)
                    given.append(valuable)
                    item_ids.append(valuable.instance_id)
                    owed[item_id] = 0
                continue
            for instance in _stacks(member, item_id):
                taken = min(owed[item_id], instance.quantity)
                if not taken:
                    break
                if taken == instance.quantity:
                    if isinstance(instance, MagicItemInstance):
                        events.extend(_release_instance_effects(session, instance))
                    _remove_instance(member, instance)
                else:
                    instance.quantity -= taken
                owed[item_id] -= taken
                given.append(instance)
                item_ids.extend([_consumed_item_id(instance)] * taken)
        share = min(owed_cp, member.inventory.purse.value_cp)
        paid, change = member.inventory.purse._pay_cp(share) if share else (Coins(), Coins())
        owed_cp -= share
        treasure_cp = share + sum(piece.value_gp * 100 for piece in given if isinstance(piece, ValuableInstance))
        if (item_ids or share) and member.id is not None:
            _lower_treasure_baseline(session, member.id, treasure_cp)
            events.append(
                ItemsRemovedEvent(
                    character_id=member.id,
                    item_ids=tuple(item_ids),
                    coins_gp_value=paid.value_gp,
                    coins=paid,
                    change=change,
                    **_goods_name_fields(given),
                )
            )
    return events

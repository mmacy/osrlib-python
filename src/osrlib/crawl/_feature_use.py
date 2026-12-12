"""Working a feature: the checks `UseFeature` makes, and the act.

A `custom` feature with a `use` is something the players choose to do, such as pulling a lever. The command checks
that the feature is one the party reaches where it stands, that it has a use, that someone can act, and the use's
gate, in that order, and the player view's `MapFeatureView.use_rejections` reads the same checks. An accepted use
takes the gate's toll, reports the act, and spends the use's turns. What the act does is the adventure's trigger.
"""

from osrlib.core.events import Event
from osrlib.core.validation import Rejection
from osrlib.crawl._feature_handles import _resolve_current_feature, _ResolvedFeature
from osrlib.crawl._gating import _gate_refusal, _gate_success, _pay_toll
from osrlib.crawl._odometer import _spend_turn
from osrlib.crawl._party_location import _dungeon_coords, _level
from osrlib.crawl.commands import UseFeature
from osrlib.crawl.encounter import _nobody_able_to_act
from osrlib.crawl.events import FeatureUsedEvent


def _use_feature_rejections(
    session, feature_id: str, candidates: list[_ResolvedFeature] | None = None
) -> tuple[list[Rejection], _ResolvedFeature | None]:
    """Return why the session refuses a `UseFeature` of `feature_id` now, or no rejection and the feature it names.

    The checks come in this order: `exploration.feature.unknown` for an id that names no feature the party reaches
    where it stands, `exploration.feature.not_usable` for a feature here without a `use`,
    `exploration.feature.nobody_able_to_act` when no living member can act, and `exploration.feature.gate_refused` for
    a use whose gate the party doesn't meet, last, as a door checks its gate. The feature comes first, so a feature the
    party can't reach answers `unknown` whatever state the party is in, and the view offers no button for it. A
    construction trick the party hasn't found is unknown, as it is to every feature command, so a refusal never
    shows the players something the view doesn't.
    The command's mode check comes before all of these, in the session. `UseFeature` and the player view's
    `use_rejections` both ask this function, so the two can't disagree. Pass `candidates` as
    `_current_feature_candidates` returns them to skip building them again. The call reads state and takes no draw.

    Returns:
        The rejections and `None`, or no rejection and the resolved feature, whose `feature` is a `custom` feature
            with a `use`.
    """
    params: dict[str, int | str | tuple[int | str, ...]] = {"feature": feature_id}
    target = _resolve_current_feature(session, feature_id, candidates)
    feature = None if target is None else target.feature
    if target is None or (
        feature is not None
        and feature.kind == "construction_trick"
        and target.ref not in session.dungeon_state.found_tricks
    ):
        return [Rejection(code="exploration.feature.unknown", params=params)], None
    if feature is None or feature.use is None:
        return [Rejection(code="exploration.feature.not_usable", params=params)], None
    if _nobody_able_to_act(session):
        return [Rejection(code="exploration.feature.nobody_able_to_act")], None
    refusal = _gate_refusal(session, feature.use.requires)
    if refusal is not None:
        if refusal:
            params["refusal"] = refusal
        return [Rejection(code="exploration.feature.gate_refused", params=params)], None
    return [], target


def _handle_use_feature(session, command: UseFeature) -> tuple[list[Rejection], list[Event]]:
    rejections, target = _use_feature_rejections(session, command.feature_id)
    feature = None if target is None else target.feature
    use = None if feature is None else feature.use
    if target is None or feature is None or use is None:
        return rejections, []
    dungeon_id, level_number, position = _dungeon_coords(session)
    # The party reaches an area's feature only from the area that owns its cell, so the area that lists it is that one.
    area = _level(session).area_at(position)
    listed_by_area = area is not None and any(listed is feature for listed in area.features)
    # The toll is paid as the party acts, so its event comes before the act's, as at a gated door.
    events: list[Event] = _pay_toll(session, use.requires)
    events.append(
        FeatureUsedEvent(
            feature_id=feature.id,
            feature_handle=target.public_id,
            dungeon_id=dungeon_id,
            level_number=level_number,
            area_id=area.id if listed_by_area and area is not None else None,
            label=use.label,
            narrative=_gate_success(use.requires),
        )
    )
    if use.turns:
        turn_events, _ = _spend_turn(session, turns=use.turns)
        events.extend(turn_events)
    return [], events

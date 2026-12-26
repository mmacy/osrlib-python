"""Running from an encounter in the open, where a chase lasts days instead of rounds.

`Evade` on the road and a retreat from a battle there both come here. A dungeon's chase, which counts rounds, is in
`osrlib.crawl.encounter`.
"""

from osrlib.core.clock import ROUNDS_PER_DAY
from osrlib.core.combat import cannot_move
from osrlib.core.events import Event
from osrlib.core.tables import ReactionResult
from osrlib.core.validation import Rejection
from osrlib.core.wilderness import (
    TERRAIN_RULES,
    WILDERNESS_STREAM,
    evasion_chance,
    roll_catch_up,
    roll_encounter_distance,
    roll_evasion,
    roll_flight_direction,
)
from osrlib.crawl import _travel, battle, encounter
from osrlib.crawl._journey import _believed_at, _journey, _sight, _take_road
from osrlib.crawl.commands import SessionMode
from osrlib.crawl.events import EvasionEvent, EvasionRolledEvent, FlightEvent, FlightRolledEvent
from osrlib.crawl.region import HexDirection
from osrlib.crawl.states import TravelDay

_CHASING_STANCES = (ReactionResult.ATTACKS.value, ReactionResult.HOSTILE.value)


def _pursuers(session) -> list:
    """Return the groups that will chase a party that runs from the open encounter. The others let it go."""
    state = session.encounter
    if state.stance not in _CHASING_STANCES:
        return []
    return [group for group in state.groups if encounter._group_pursues(session, group)]


def _rejections(session) -> list[Rejection]:
    """Return why the party can't run from what it has met in the open.

    A group that won't chase for a reason that the players can't see still counts, so that the answer doesn't tell
    them.
    """
    state = session.encounter
    if state.stance not in _CHASING_STANCES or not any(
        encounter._group_able_to_pursue(session, group) for group in state.groups
    ):
        return []
    terrain = TERRAIN_RULES[_sight(session).look.terrain]
    if state.flight is not None and state.flight.caught:
        return [Rejection(code="encounter.evade.caught")]
    if state.party_surprised and not state.monsters_surprised and not terrain.dense_woodland:
        return [Rejection(code="encounter.evade.surprised")]
    return []


def _run(session) -> list[Event]:
    """Roll for the party to get away, and run for a day if it doesn't."""
    state = session.encounter
    # The turned and the afraid run the other way.
    events = battle._split_off_shaken(session)
    pursuers = _pursuers(session)
    if not pursuers:
        return [*events, *_get_away(session)]
    # Surprised monsters lose a round. Once it has passed, they know that the party is there.
    unaware = state.monsters_surprised if state.party_surprised else state.monsters_skip_rounds > 0
    chance = evasion_chance(
        _sight(session).look.terrain,
        fleeing=len(session.party.living_members()),
        pursuers=sum(
            not cannot_move(monster) for group in pursuers for monster in battle._living_monsters(session, group)
        ),
        fleeing_rate=encounter._party_run_rate(session),
        pursuit_rate=_pursuit_rate(session, pursuers),
        fleeing_surprised=state.party_surprised,
        pursuers_surprised=unaware,
    )
    die, escaped = roll_evasion(chance, session.streams.get(WILDERNESS_STREAM))
    events.append(EvasionRolledEvent(chance=chance, roll=die, escaped=escaped))
    if escaped:
        return [*events, *_get_away(session)]
    return [*events, EvasionEvent(code="encounter.evasion.pursuit"), *_run_for_a_day(session, pursuers)]


def _get_away(session) -> list[Event]:
    return [EvasionEvent(code="encounter.evasion.succeeded"), *encounter.end_encounter(session, "evaded")]


def _pursuit_rate(session, pursuers) -> int:
    """Return the rate of the fastest group, which is the one that can catch the party."""
    return max(battle._group_run_rate(session, group) for group in pursuers)


def _run_for_a_day(session, pursuers) -> list[Event]:
    """Run from the pursuers for 24 hours, end on a neighbouring hex, and find out whether they caught up."""
    state, journey = session.encounter, _journey(session)
    events = _leave_the_rest(session, pursuers)
    flight = state.flight = encounter.FlightState(days=1 if state.flight is None else state.flight.days + 1)
    state.campfire = state.party_surprised = state.monsters_surprised = False
    state.monsters_skip_rounds = 0
    # The flight is the day's march, and a party that has run all night needs its sleep before the next.
    journey.day = TravelDay(began=session.clock.rounds, marched=_travel._FORCED_MARCH_ROUNDS)
    events.extend(_pass_the_day(session))
    if session.encounter is not state or not session.party.living_members():
        # Nobody is left to chase, or nobody to run.
        return events
    stream = session.streams.get(WILDERNESS_STREAM)
    heading = roll_flight_direction(stream)
    rate = encounter._party_run_rate(session)
    way = _step(session, heading) if rate else None
    if way is not None:
        events.extend(_arrive(session, way))
    if way is not None and _sight(session).look.town is not None:
        events.append(FlightRolledEvent(heading=heading))
        events.append(_flight_event("sheltered", flight, way))
        return [*events, *encounter.end_encounter(session, "escaped")]
    # A party that can no longer run stops where it is, and they have it.
    die, caught = (
        roll_catch_up(fleeing_rate=rate, pursuit_rate=_pursuit_rate(session, state.groups), stream=stream)
        if rate
        else (None, True)
    )
    flight.caught = caught
    distance = battle.MELEE_RANGE_FEET if caught else roll_encounter_distance(surprised=False, stream=stream)
    for group in state.groups:
        group.distance_feet = distance
    # They attack at the end of the next round, whatever the party spends it on.
    state.hostile_deadline = state.round + 1
    events.append(FlightRolledEvent(heading=heading, catch_up=die))
    events.append(_flight_event("caught" if caught else "pursued", flight, way))
    return events


def _flight_event(outcome: str, flight, way: HexDirection | None) -> FlightEvent:
    return FlightEvent(
        code=f"encounter.flight.{outcome}", day=flight.days, direction=None if way is None else way.value
    )


def _leave_the_rest(session, pursuers) -> list[Event]:
    """Settle everyone who stays on the hex that the party runs from: the slain, the calm, and the helpless."""
    state = session.encounter
    events: list[Event] = []
    for group in pursuers:
        events.extend(battle._leave_helpless_behind(session, group))
    chasing = {group.id for group in pursuers}
    left = [group for group in state.groups if group.id not in chasing]
    settled, _ = encounter._settle_groups(session, left)
    events.extend(settled)
    events.extend(encounter._drop_loot(session, state))
    events.extend(encounter._release_left_behind(session, left))
    state.groups = [group for group in state.groups if group.id in chasing]
    return events


def _pass_the_day(session) -> list[Event]:
    """Pass 24 hours of flight, or fewer if the last pursuer or the last of the party dies."""
    state, end = session.encounter, session.clock.rounds + ROUNDS_PER_DAY
    events: list[Event] = []
    while session.clock.rounds < end and session.party.living_members():
        # A vampire that chases the party into the daylight saves each round.
        sunlit, _ = battle._sunlit_rounds(session, end - session.clock.rounds)
        events.extend(sunlit)
        if session.encounter is not state:
            return events
        due = _travel._next_due(session, end)
        if due > session.clock.rounds:
            events.extend(_travel._pass_outdoors(session, due - session.clock.rounds)[0])
        events.extend(encounter._end_if_none_left(session))
        if session.encounter is not state:
            return events
    return events


def _step(session, heading: int) -> HexDirection | None:
    """Return the way that the party runs, turning aside from water and the edge of the map."""
    rolled = tuple(HexDirection)[heading - 1]
    return session._placed.setting.region.open_way(_journey(session).at, rolled)


def _arrive(session, way: HexDirection) -> list[Event]:
    """Bring the party to the next hex with its pursuers behind it. It knows which way it ran."""
    region, journey = session._placed.setting.region, _journey(session)
    at, believed = region.neighbour(journey.at, way), region.neighbour(_believed_at(journey), way)
    assert at is not None and believed is not None, "the edge of the map looks the same from both hexes"
    events = _take_road(session, at, believed=believed, way=way)
    session.mode = SessionMode.ENCOUNTER
    return events

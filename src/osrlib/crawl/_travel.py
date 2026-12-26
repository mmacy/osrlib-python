"""Travel on a setting's map: setting out, marching, making camp, and the rest that a marching party owes."""

from typing import Literal, NamedTuple

from osrlib.core.clock import ROUNDS_PER_DAY, ROUNDS_PER_TURN
from osrlib.core.effects import ActiveEffect, EffectDefinition, ModifierSpec
from osrlib.core.events import Event
from osrlib.core.tables import roll_encounter_row
from osrlib.core.validation import Rejection
from osrlib.core.wilderness import (
    HEX_PARTS,
    TERRAIN_RULES,
    TRAVEL_STREAM,
    WILDERNESS_STREAM,
    crossed_after,
    roll_encounter_check,
    roll_encounter_hour,
    roll_losing_direction,
    roll_wilderness_encounter,
    rounds_to_leave,
)
from osrlib.crawl import _expeditions, _pay
from osrlib.crawl._arrival import _cannot_move_rejection
from osrlib.crawl._chart import _Look
from osrlib.crawl._journey import _believed_at, _enter_town, _guided, _journey, _Sight, _sight, _survey, _take_road
from osrlib.crawl._party_location import _can_travel_to_town
from osrlib.crawl.commands import EnterTown, LeaveDungeon, SetOut, Travel
from osrlib.crawl.dungeon import WanderingRow
from osrlib.crawl.events import CourseRolledEvent, EncounterCheckEvent, MarchEndedEvent, RestOwedEvent
from osrlib.crawl.party import _anyone_standing
from osrlib.crawl.region import HexDirection
from osrlib.crawl.states import DayCheck, Journey, TravelDay

_ROUNDS_PER_HOUR = 6 * ROUNDS_PER_TURN
_MARCH_ROUNDS = 8 * _ROUNDS_PER_HOUR
"""A day's march. The SRD's movement rates are miles per day, and osrlib's day of travel is 8 hours."""
_FORCED_MARCH_ROUNDS = 12 * _ROUNDS_PER_HOUR
"""osrlib allows four more hours for the SRD's 50% increase in daily distance."""
_NIGHT_ROUNDS = 8 * _ROUNDS_PER_HOUR
"""The shortest night in camp, as long as a night's rest anywhere else."""
_MARCHES_PER_REST = 6
"""The days of travel for which the party owes a day of rest. The SRD's rule is "one day per six days of travel"."""

_MARCH_DEFINITION = EffectDefinition(
    kind="march_fatigue",
    modifiers=(ModifierSpec(kind="attack_bonus", value=-1), ModifierSpec(kind="damage_bonus", value=-1)),
)
"""The penalty for owing a day's rest. [`ActiveEffect.rule`][osrlib.core.effects.ActiveEffect.rule] tells it from an
authored effect of the same kind."""

# ---------------------------------------------------------------------------- time outdoors


class _Passage(NamedTuple):
    """Time that passed outdoors, and what cut it short, if anything did."""

    events: list[Event]
    rounds: int
    """How long the party marched or rested. An encounter that it met can have taken more rounds on the clock."""
    cut: Literal["death", "met"] | None


def _pass_outdoors(
    session, rounds: int, *, until_death: bool = False, checks: bool = False, campfire: bool = False
) -> _Passage:
    """Advance time outdoors.

    All time on the road passes through this function. Stop at each hour, each mark of an elapsed-time
    trigger, each round when an effect needs attention, and the round of the day's encounter check, so events record
    the right round. Marches and rests set `until_death` to stop as soon as a party member dies, and `checks` to make
    the day's check when it's due, where an encounter stops the advance. Otherwise the check waits for the next march
    or rest. Set `campfire` for a night or day in camp.
    """
    from osrlib.crawl.session import _causes_of_death

    events: list[Event] = []
    began = session.clock.rounds
    end = began + rounds
    while session.clock.rounds < end:
        _roll_the_hour(session)
        passed = session._pass_rounds(_next_due(session, end) - session.clock.rounds)
        events.extend(passed)
        # A guide who waits for nightfall finds a lost party then, however long the command goes on.
        events.extend(_survey(session))
        died = _causes_of_death(passed, {member.id for member in session.party.members})
        session._death_rounds.update(dict.fromkeys(died, session.clock.rounds))
        passed_rounds = session.clock.rounds - began
        if checks and _check_is_due(session) and _anyone_standing(session.party):
            check, met = _check_for_encounter(session, campfire=campfire)
            events.extend(check)
            if met:
                return _Passage(events, passed_rounds, "met")
        if died and until_death:
            return _Passage(events, passed_rounds, "death")
    return _Passage(events, rounds, None)


def _roll_the_hour(session) -> None:
    """Roll the hour of the day's check, the first time the clock moves outdoors after a dawn.

    The roll replaces a check that hasn't been made. A check whose hour is the next dawn or later never comes, because
    that dawn's roll replaces it, so there's at most one from each dawn to the next.
    """
    journey, now = _journey(session), session.clock.rounds
    if journey.check is not None and now < journey.check.next_dawn:
        return
    hours = roll_encounter_hour(session.streams.get(WILDERNESS_STREAM))
    due, next_dawn = now + hours * _ROUNDS_PER_HOUR, _dawn_after(session, now)
    journey.check = DayCheck(next_dawn=next_dawn, due=due if due < next_dawn else None)


def _check_is_due(session) -> bool:
    check = _journey(session).check
    return check is not None and check.due is not None and check.due <= session.clock.rounds < check.next_dawn


def _make_waiting_check(session, *, campfire: bool = False) -> tuple[list[Event], bool]:
    """Make the check that came due since the last march or rest, as the next one begins.

    Return the events, and whether something came.
    """
    # A completed crossing can take no time. Only advancing the clock schedules a new check.
    return _check_for_encounter(session, campfire=campfire) if _check_is_due(session) else ([], False)


def _check_for_encounter(session, *, campfire: bool) -> tuple[list[Event], bool]:
    """Make the day's check on the party's hex, and open the encounter if something comes."""
    from osrlib.crawl import exploration

    region, journey = session._placed.setting.region, _journey(session)
    assert journey.check is not None, "the hour is rolled before a check is due"
    journey.check.due = None
    at = journey.at
    terrain, zone = region.terrain(at), region._zones_by_hex.get(at)
    chance = TERRAIN_RULES[terrain].encounter_in_six
    if zone is not None and zone.chance_in_six is not None:
        chance = zone.chance_in_six
    stream = session.streams.get(WILDERNESS_STREAM)
    die, comes = roll_encounter_check(chance, stream)
    row = absent = None
    if comes:
        table = None if zone is None else zone.table
        row = roll_wilderness_encounter(terrain, stream) if table is None else roll_encounter_row(table, stream)
        requires = row.requires if isinstance(row, WanderingRow) else None
        if requires is not None and not session._condition_holds(requires, setting=True):
            row, absent = None, row.name
    events: list[Event] = [
        EncounterCheckEvent(
            at=at,
            terrain=terrain.value,
            zone=None if zone is None else zone.id,
            chance=chance,
            roll=die,
            encounter=row is not None,
            absent_row=absent,
        )
    ]
    if row is None:
        return events, False
    # The rule that nothing surprises wandering monsters belongs to dungeons.
    met = exploration._meet(session, row, stream, kind="wandering", monsters_roll_surprise=True, campfire=campfire)
    return [*events, *met], True


def _next_due(session, end: int) -> int:
    """Return the earliest of the next hour, trigger mark, encounter check, round due for an effect, and `end`."""
    now = session.clock.rounds
    # Dawn, dusk, and the day's meal all come on the hour.
    end = min(end, (now // _ROUNDS_PER_HOUR + 1) * _ROUNDS_PER_HOUR)
    if marks := session._time_elapsed(now, end):
        end = marks[0][0]
    if (check := _journey(session).check) is not None and check.due is not None and check.due > now:
        end = min(end, check.due)
    return min(end, session.ledger._next_busy_round(now + 1, end, session.registry()))


def _dawn_after(session, moment: int) -> int:
    """Return the round of the first dawn after a round."""
    dawn, _ = session._day_hours
    since_midnight = (session.party_state.start_hour * _ROUNDS_PER_HOUR + moment) % ROUNDS_PER_DAY
    return moment + ((dawn * _ROUNDS_PER_HOUR - since_midnight) % ROUNDS_PER_DAY or ROUNDS_PER_DAY)


def _camp_rounds(session, kind: Literal["turn", "night", "day"]) -> int:
    """Return how long a rest on the road takes. A night lasts until dawn, and at least 8 hours."""
    if kind == "night":
        now = session.clock.rounds
        return max(_NIGHT_ROUNDS, _dawn_after(session, now) - now)
    return ROUNDS_PER_TURN if kind == "turn" else ROUNDS_PER_DAY


# ---------------------------------------------------------------------------- the rest that a march calls for


def _owes_rest(journey: Journey) -> bool:
    return journey.overmarched or journey.days_marched >= _MARCHES_PER_REST


def _count_rest(session, kind: Literal["night", "day"]) -> list[Event]:
    """Count a completed night's or day's rest, wherever the party took it, toward its marches."""
    journey: Journey | None = session.party_state.journey
    if kind == "day":
        if journey is not None:
            journey.days_marched, journey.overmarched = 0, False
            if journey.day is not None:
                journey.day.slept = True
        return _recover(session)
    if journey is None or journey.day is None or journey.day.slept:
        return []
    owed = _owes_rest(journey)
    journey.day.slept = True
    journey.days_marched += 1
    return _begin_to_owe(session) if _owes_rest(journey) and not owed else []


def _penalties(session, member) -> list[ActiveEffect]:
    return [effect for effect in session.ledger.active_on(member.id) if effect.rule == "march"]


def _tire(session) -> list[Event]:
    """Apply the marching penalty to each living member who doesn't have it, even if the party owes more rest."""
    events: list[Event] = []
    for member in session.party.living_members():
        if _penalties(session, member):
            continue
        effect, attached = session.ledger.attach(
            _MARCH_DEFINITION,
            member.id,
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
        )
        assert effect is not None, "nobody is immune to a penalty with no condition"
        effect.rule = "march"
        events.extend(attached)
    return events


def _begin_to_owe(session) -> list[Event]:
    """Apply the marching penalty and tell the players the party owes a full day's rest."""
    return [*_tire(session), RestOwedEvent(code="travel.rest.owed")]


def _lift_penalties(session) -> list[Event]:
    tired = [effect for member in session.party.members for effect in _penalties(session, member)]
    return [event for one in tired for event in session.ledger.release(one.effect_id, session.registry())]


def _recover(session) -> list[Event]:
    """Lift the penalty from every member who has it, and tell the players."""
    events = _lift_penalties(session)
    return [*events, RestOwedEvent(code="travel.rest.taken")] if events else []


# ---------------------------------------------------------------------------- marching


def _marching_day(session, journey: Journey) -> TravelDay:
    """Return the day of marching under way, or a new one after a rest and a dawn since it began."""
    day, now = journey.day, session.clock.rounds
    if day is None or (day.slept and _dawn_after(session, day.began) <= now):
        return TravelDay(began=now)
    return day


def _travel_refusal(look: _Look, journey: Journey, day: TravelDay, command: Travel) -> Rejection | None:
    """Return why a party that's able to set out can't make this march, from what it sees."""
    if command.direction in look.edge:
        return Rejection(code="travel.direction.off_map")
    if command.direction in look.shore:
        return Rejection(code="travel.direction.water")
    if journey.crossed == HEX_PARTS:
        return None
    if command.forced and not _can_force(journey, day):
        return Rejection(code="travel.day.rest_owed")
    if day.marched >= _day_limit(command):
        return Rejection(code="travel.day.spent")
    return None


def _can_force(journey: Journey, day: TravelDay) -> bool:
    # A party past hour eight can finish today's forced march despite the rest it now owes.
    return not _owes_rest(journey) or day.marched > _MARCH_ROUNDS


def _begin_day(journey: Journey, day: TravelDay) -> None:
    """Make this the party's marching day. A new one brings a foraging roll."""
    if day is not journey.day:
        journey.day = day
        journey.forages += 1


def _day_limit(command: Travel) -> int:
    return _FORCED_MARCH_ROUNDS if command.forced else _MARCH_ROUNDS


def _handle_travel(session, command: Travel) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl.exploration import exploration_rate

    journey = _journey(session)
    day = _marching_day(session, journey)
    look = _sight(session).look
    refusal = _expeditions._setting_out_refusal(session) or _travel_refusal(look, journey, day, command)
    if refusal is not None:
        return [refusal], []
    events, met = _make_waiting_check(session)
    if met:
        return [], [*events, _march_ended("stopped", command, 0)]
    if journey.crossed == HEX_PARTS:
        # Even after camp and dawn, the crossing belongs to the day the party walked it.
        day = journey.day or day
        return [], [*events, _march_ended("arrived", command, 0), *_cross_over(session, day, command.direction)]
    terrain, road = look.terrain, look.has_road(command.direction)
    _begin_day(journey, day)
    limit = _day_limit(command)
    # New members share the penalty from their first march. A member raised after the party rested loses it.
    events.extend(_tire(session) if _owes_rest(journey) else _lift_penalties(session))
    walked, ending = 0, "spent"
    while day.marched < limit:
        # Recheck the pace after each step. Meals change the load, and hunger or an effect can change speed.
        rate = exploration_rate(session)
        now = session.clock.rounds
        step = min(limit - day.marched, rounds_to_leave(terrain, rate, road=road, crossed=journey.crossed))
        passed, marched, cut = _pass_outdoors(
            session, _next_due(session, now + step) - now, until_death=True, checks=True
        )
        events.extend(passed)
        walked += marched
        day.marched += marched
        journey.crossed = crossed_after(terrain, rate, marched, road=road, crossed=journey.crossed)
        if journey.crossed == HEX_PARTS and cut != "met":
            ending = "arrived"
            break
        if cut is not None or _cannot_move_rejection(session) is not None:
            ending = "stopped"
            break
    if day.marched > _MARCH_ROUNDS and not journey.overmarched:
        journey.overmarched = True
        events.extend(_begin_to_owe(session))
    events.append(_march_ended(ending, command, walked))
    if ending == "arrived":
        events.extend(_cross_over(session, day, command.direction))
    return [], events


def _march_ended(ending: str, command: Travel, rounds: int) -> MarchEndedEvent:
    return MarchEndedEvent(code=f"travel.march.{ending}", direction=command.direction.value, rounds=rounds)


def _cross_over(session, day: TravelDay, aim: HexDirection) -> list[Event]:
    """Apply the marching day's course and record the actual and intended destinations."""
    journey = _journey(session)
    region = session._placed.setting.region
    sight = _sight(session)
    events: list[Event] = []
    way: HexDirection | None = aim
    if not _keeps_course(session, sight, aim):
        if day.veer is None:
            roll, turn = roll_losing_direction(sight.look.terrain, session.streams.get(TRAVEL_STREAM))
            assert roll is not None, "a step across terrain with no chance of losing direction keeps the course"
            day.veer = -1 if turn < 0 else 1 if turn else 0
            events.append(
                CourseRolledEvent(
                    code="travel.course.lost" if day.veer else "travel.course.kept",
                    roll=roll,
                    chance=TERRAIN_RULES[sight.look.terrain].lost_in_six,
                    veer=day.veer,
                )
            )
        way = region.open_way(journey.at, aim.turned(day.veer), aim)
    assert way is not None, "a party that set out has at least one open way"
    at, believed = region.neighbour(journey.at, way), region.neighbour(_believed_at(journey), aim)
    assert at is not None and believed is not None, "the edge of the map looks the same from both hexes"
    return [*events, *_take_road(session, at, believed=believed, way=way)]


def _keeps_course(session, sight: _Sight, aim: HexDirection) -> bool:
    """Return whether this crossing is safe even if the party veers off course elsewhere today."""
    return (
        bool(sight.look.follows(aim))
        or any(aim in landmark.ways for landmark in sight.landmarks)
        or not TERRAIN_RULES[sight.look.terrain].lost_in_six
        or _guided(session)
    )


# ---------------------------------------------------------------------------- between the road and a town or a dungeon


def _handle_set_out(session, command: SetOut) -> tuple[list[Rejection], list[Event]]:
    if session._placed is None:
        return [Rejection(code="travel.map.none")], []
    if (refusal := _expeditions._setting_out_refusal(session)) is not None:
        return [refusal], []
    session.snapshot_treasure()
    return [], _take_road(session)


def _enter_town_refusal(session) -> Rejection | None:
    """Return why a party on the road can't go into a town here."""
    if (refusal := _cannot_move_rejection(session) or _pay._unsettled_refusal(session)) is not None:
        return refusal
    return Rejection(code="travel.town.none_here") if _sight(session).look.town is None else None


def _handle_enter_town(session, command: EnterTown) -> tuple[list[Rejection], list[Event]]:
    if (refusal := _enter_town_refusal(session)) is not None:
        return [refusal], []
    town = _sight(session).look.town
    return [], [*_enter_town(session, town), *_expeditions._come_home(session, settle=True)]


def _leave_dungeon_refusal(session) -> Rejection | None:
    """Return why a party in a dungeon can't step outside onto the map."""
    if (stuck := _cannot_move_rejection(session)) is not None:
        return stuck
    return None if _can_travel_to_town(session) else Rejection(code="exploration.travel.not_at_entrance")


def _handle_leave_dungeon(session, command: LeaveDungeon) -> tuple[list[Rejection], list[Event]]:
    if session._placed is None:
        return [Rejection(code="travel.map.none")], []
    if (refusal := _leave_dungeon_refusal(session)) is not None:
        return [refusal], []
    return [], _take_road(session)


_HANDLERS = {
    SetOut: _handle_set_out,
    Travel: _handle_travel,
    EnterTown: _handle_enter_town,
    LeaveDungeon: _handle_leave_dungeon,
}

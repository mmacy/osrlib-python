"""Track the party's true position and the position it marks on the chart.

`_open_place` sets the initial position. After that, `_enter_town`, `_take_road`, and `_go_underground` update the
journey, location, and mode together.

`_sight` describes the surroundings at `Journey.at` without giving an address. While lost, the party charts those
surroundings at `Journey.reckoned`. `_survey` checks for evidence of a mistake. The two addresses can coincide
by chance without the party regaining its bearings.
"""

from typing import Literal, NamedTuple

from osrlib.core.events import Event
from osrlib.crawl._arrival import _leave_level
from osrlib.crawl._chart import (
    _Chart,
    _edge,
    _is_only_landmark,
    _is_only_place,
    _Landmark,
    _landmarks,
    _Look,
    _look,
)
from osrlib.crawl.adventure import _on_dry_land, _Placed
from osrlib.crawl.commands import SessionMode
from osrlib.crawl.dungeon import PartyLocation
from osrlib.crawl.events import BearingsFoundEvent, HexEnteredEvent, HexReachedEvent, LocationEnteredEvent
from osrlib.crawl.region import HexAddress, HexDirection, RegionSpec
from osrlib.crawl.states import (
    AdventureState,
    ChartNote,
    Journey,
    KnownSite,
    PartyState,
    RegionState,
    SettingState,
    TownState,
)

# ---------------------------------------------------------------------------- the towns


def _town_key(setting_id: str, town_id: str) -> str:
    """Return the key of a map's town in `SettingState.towns`, which no adventure's key can be."""
    return f"{setting_id}:{town_id}"


def _towns_in_play(setting_state: SettingState, key: str, placed: _Placed | None) -> dict[str, TownState]:
    """Return the states of the towns that an adventure is played in, by key: its own town, or every one on its map.

    While the adventure is in play, its names are local in these towns. In every other town they're qualified.
    """
    towns = setting_state.towns
    if placed is None:
        return {key: towns.get(key, TownState())}
    prefix = _town_key(placed.setting.id, "")
    return {name: town for name, town in towns.items() if name.startswith(prefix)}


def _regions_in_play(setting_state: SettingState, placed: _Placed | None) -> dict[str, RegionState]:
    """Only the current map uses local names while an adventure is in play."""
    if placed is None or placed.setting.id not in setting_state.regions:
        return {}
    return {placed.setting.id: setting_state.regions[placed.setting.id]}


def _keys_on_maps(setting_state: SettingState) -> set[str]:
    """Return the key of each adventure that has been played on a map."""
    return {key for region in setting_state.regions.values() for key in region.sites}


# ---------------------------------------------------------------------------- where a game starts


def _open_place(
    party: PartyState, setting_state: SettingState, adventure: AdventureState, placed: _Placed | None
) -> None:
    """Put the party where the game starts: where it stopped on this map, or else in the adventure's home town.

    Without a map that's the adventure's own town, and the party's place on any other map is gone. A party that was
    lost there has put its chart right by the time it's back.
    """
    journey = party.journey
    if journey is not None and (placed is None or journey.setting != placed.setting.id):
        if (left := setting_state.regions.get(journey.setting)) is not None:
            _correct(journey, left)
    if placed is None:
        party.journey = None
        if adventure.dungeon.location.kind == "wilderness" or adventure.dungeon.location.town_id is not None:
            adventure.dungeon.location = PartyLocation(kind="town")
        setting_state.towns = {**setting_state.towns, **_towns_in_play(setting_state, adventure.key, None)}
        return
    setting = placed.setting
    region = setting_state.regions.get(setting.id, RegionState())
    if journey is None or journey.setting != setting.id:
        # Changing maps preserves rest owed and any scheduled encounter checks.
        owed = {} if journey is None else journey.model_dump(include={"day", "days_marched", "overmarched", "check"})
        journey = Journey(setting=setting.id, at=setting.town(placed.home_id).at, town=placed.home_id, **owed)
        party.journey = journey
    elif _surface(journey):
        # The party won its last adventure at the far end of a tunnel. It starts outdoors, and sees where that is.
        _correct(journey, region)
    adventure.dungeon.location = (
        PartyLocation(kind="wilderness") if journey.town is None else PartyLocation(kind="town", town_id=journey.town)
    )
    for town_id in (placed.home_id, journey.town or placed.home_id):
        _open_town(setting_state, _town_key(setting.id, town_id))
    region.sites.setdefault(adventure.key, [])
    setting_state.regions = {**setting_state.regions, setting.id: region}


def _open_town(setting_state: SettingState, key: str) -> None:
    if key not in setting_state.towns:
        setting_state.towns = {**setting_state.towns, key: TownState()}


# ---------------------------------------------------------------------------- moving


def _journey(session) -> Journey:
    """Return the party's journey. The caller runs only in a game on a map, which always has one."""
    journey: Journey | None = session.party_state.journey
    if journey is None:
        raise ValueError("the party isn't on a map")
    return journey


def _mode_here(session) -> SessionMode:
    """Return the mode of a party in a town or on the road."""
    return SessionMode.TRAVELING if session.dungeon_state.location.kind == "wilderness" else SessionMode.TOWN


def _enter_town(session, town_id: str | None) -> list[Event]:
    """Put the party in a town, and return the events of its arrival, or none when it's there already.

    `town_id` is `None` in a game without a map. The arrival comes last, after the doors of a dungeon swing shut and a
    lost party finds out where it is.
    """
    state = session.dungeon_state
    events: list[Event] = _leave_level(state) if state.location.kind == "dungeon" else []
    town = PartyLocation(kind="town", town_id=town_id)
    arrives = state.location != town
    state.location = town
    session.mode = SessionMode.TOWN
    if town_id is not None:
        journey = _journey(session)
        _surface(journey)
        _move(journey, session._placed.setting.town(town_id).at)
        journey.town = town_id
        _open_town(session.setting_state, session._town_key)
        events.extend(_get_bearings(session, "town"))
    if arrives:
        events.append(
            LocationEnteredEvent(
                location_kind="town", location_id=town_id or "town", display_name=session._town.name.strip()
            )
        )
    return events


def _take_road(
    session, at: HexAddress | None = None, *, believed: HexAddress | None = None, way: HexDirection | None = None
) -> list[Event]:
    """Put the party outdoors, on the hex `at` or on the one it's in, and return the events of its arrival.

    For a march, `way` is the actual direction and `believed` is the party's estimate of its destination.
    Supplying `at` alone means a referee placed the party there with its bearings.
    Going outdoors clears dungeon fatigue. The marching penalty still applies.
    """
    from osrlib.crawl.exploration import _clear_fatigue

    state = session.dungeon_state
    journey = _journey(session)
    left = state.location.kind
    events: list[Event] = _leave_level(state) if left == "dungeon" else []
    tunnelled = _surface(journey)
    moved = _move(journey, at or journey.at)
    if believed is not None and (journey.reckoned is not None or believed != journey.at):
        journey.reckoned = believed
    journey.town = None
    state.location = PartyLocation(kind="wilderness")
    session.mode = SessionMode.TRAVELING
    setting = session._placed.setting
    if left != "wilderness":
        _lapse_check(session)
        events.extend(_clear_fatigue(session))
        events.append(
            LocationEnteredEvent(location_kind="wilderness", location_id=setting.id, display_name=setting.name.strip())
        )
    came: _Arrival | None = None
    if at is not None and believed is None:
        came = "placed"
    elif moved:
        came = "marched"
    elif left == "dungeon":
        came = "tunnelled" if tunnelled else "emerged"
    if moved or left == "dungeon":
        gone = None if way is None else way.value
        events.append(HexReachedEvent(at=journey.at, reckoned=journey.reckoned, direction=gone))
    if came is not None:
        events.extend(_survey(session, came))
    if moved or left == "dungeon":
        sight = _sight(session)
        name, _ = sight.look.place or ("", "")
        town = sight.look.town
        events.append(
            HexEnteredEvent(
                at=_believed_at(journey),
                terrain=sight.look.terrain.value,
                name=name,
                town_id=town,
                town_name="" if town is None else setting.town(town).town.name.strip(),
                entrances=_entrances(session, sight),
            )
        )
    return events


def _lapse_check(session, *, since: int = -1) -> None:
    """Drop the day's encounter check if it has come due, but not one that came due by the round `since`."""
    check = _journey(session).check
    if check is not None and check.due is not None and since < check.due <= session.clock.rounds:
        check.due = None


def _go_underground(session, dungeon_id: str, *, placed: bool = False) -> list[Event]:
    """Update the true hex on dungeon entry and report any correction after a referee placement.

    The party is on the dungeon's hex, or where it was if the dungeon isn't on the map. A tunnel to another hex says
    nothing about where it leads, so the players' map keeps the party where it went in. A party that a referee has
    `placed` knows where it is.
    """
    if session._placed is None:
        return []
    journey = _journey(session)
    journey.town = None
    if journey.entered is None:
        journey.entered = journey.at
    if (site := session.adventure.placement.dungeons.get(dungeon_id)) is not None:
        _move(journey, site.at)
    if not placed:
        return []
    journey.entered = journey.at
    return _get_bearings(session, "arrival")


def _surface(journey: Journey) -> bool:
    """Bring the party out of a dungeon, and return whether a tunnel has taken it to another hex than it went in from.

    Such a party still believes that it's where it went in, until it looks around.
    """
    entered, journey.entered = journey.entered, None
    if entered is None or entered == journey.at:
        return False
    journey.reckoned = journey.reckoned or entered
    return True


def _move(journey: Journey, at: HexAddress) -> bool:
    """Return whether the party changed hexes. Reset progress only when it does."""
    if journey.at == at:
        return False
    journey.at, journey.crossed = at, 0
    return True


# ---------------------------------------------------------------------------- what the party sees


class _Sight(NamedTuple):
    """What the party sees from its hex. It never says which hex that is."""

    look: _Look
    landmarks: tuple[_Landmark, ...]
    sites: tuple[tuple[str, str], ...]
    """The dungeon entrances here, each as the key of the adventure that has it and the dungeon's id. The adventure in
    play comes first, in its placement's order."""
    pile: bool
    """Whether goods lie on the ground here."""


def _sight(session) -> _Sight:
    """Return what the party sees from its true hex.

    The players' view, their events, the moves they can make, and what a move costs all come from here. So does the
    comparison with their chart. Nothing else tells them about the hex.
    """
    journey = _journey(session)
    setting = session._placed.setting
    own = session.adventure_state.key
    here = [
        (own, dungeon_id)
        for dungeon_id, site in session.adventure.placement.dungeons.items()
        if site.at == journey.at and _shown(session, site)
    ]
    # Another adventure's entrance is here when the party has seen it here. Its own condition can't be read now.
    region: RegionState = session.setting_state.regions[journey.setting]
    for sites in (region.sites, *(note.sites for note in journey.notes)):
        here += [(key, site.dungeon_id) for key in sites if key != own for site in sites[key] if site.at == journey.at]
    return _Sight(
        look=_look(setting, journey.at),
        landmarks=_landmarks(setting.region, journey.at),
        sites=tuple(here),
        pile=journey.at in region.piles,
    )


def _entrances(session, sight: _Sight) -> dict[str, str]:
    """Name this adventure's visible entrances for the arrival event and travel menu alike."""
    return {
        dungeon_id: session.adventure.dungeon(dungeon_id).name.strip()
        for key, dungeon_id in sight.sites
        if key == session.adventure_state.key
    }


def _site_here(session, dungeon_id: str) -> bool:
    """Return whether the party can see an entrance to this dungeon on its current hex."""
    return (session.adventure_state.key, dungeon_id) in _sight(session).sites


def _shown(session, site) -> bool:
    return site.shown_when is None or session._condition_holds(site.shown_when)


def _guided(session) -> bool:
    """Return whether the party has a guide, by the adventure's own conditions."""
    guide = session.adventure.placement.guided_when
    return bool(guide) and all(session._condition_holds(condition) for condition in guide)


# ---------------------------------------------------------------------------- what the party knows of the map

_Arrival = Literal["marched", "emerged", "tunnelled", "placed"]
"""How the party came to the hex: on foot, out of a dungeon where it went in or somewhere else, or by a referee."""

_Reason = Literal["town", "landmark", "guide", "place", "chart", "arrival", "fall"]


def _believed_at(journey: Journey) -> HexAddress:
    """Return the address where the party believes it is, the only one that players may see."""
    return journey.reckoned or journey.entered or journey.at


def _known_chart(session) -> _Chart:
    """Return the chart as the players see it."""
    journey = _journey(session)
    return _Chart(session._placed.setting, session.setting_state.regions[journey.setting], journey)


def _survey(session, came: _Arrival | None = None) -> list[Event]:
    """Put what the party sees on its chart, and return the event of a lost party that finds out where it is.

    Check at game start, as the party arrives on a hex, whenever time stops outdoors, and after each accepted command.
    Even if the party stays put, a command or the hour can change whether a condition of the adventure holds. The party
    learns nothing about the map while underground.
    """
    if session._placed is None or session.dungeon_state.location.kind == "dungeon":
        return []
    journey = _journey(session)
    region: RegionState = session.setting_state.regions[journey.setting]
    key = session.adventure_state.key
    region.sites[key] += _new_sites(session, charted=True)
    if came is None and (note := _note_here(journey)) is not None:
        # Goods that a party puts down or picks up while it stays on a hex tell it nothing about where it is.
        note.pile = journey.at in region.piles
    events: list[Event] = []
    if journey.reckoned is not None and (reason := _what_tells(session, journey, came)) is not None:
        events = _get_bearings(session, reason)
    if journey.reckoned is None:
        if journey.at not in region.charted:
            region.charted.append(journey.at)
        region.sites[key] += _new_sites(session)
        return events
    note = _note_here(journey)
    if note is None:
        note = ChartNote(reckoned=journey.reckoned, at=journey.at)
        journey.notes.append(note)
    note.pile = journey.at in region.piles
    if found := _new_sites(session):
        note.sites = {**note.sites, key: [*note.sites.get(key, ()), *found]}
    return events


def _new_sites(session, *, charted: bool = False) -> list[KnownSite]:
    """Return the sites that the chart lacks and the party sees here, or those that the placement charts from the start.

    Outside a dungeon, a charted site appears at its true address when its condition holds, even at a distance.
    """
    at = _journey(session).at
    known = _known_chart(session).sites()
    return [
        KnownSite(dungeon_id=dungeon_id, name=session.adventure.dungeon(dungeon_id).name.strip(), at=site.at)
        for dungeon_id, site in session.adventure.placement.dungeons.items()
        if (session.adventure_state.key, dungeon_id) not in known
        and (site.charted if charted else site.at == at)
        and _shown(session, site)
    ]


def _note_here(journey: Journey) -> ChartNote | None:
    """Return the note that a lost party made of its hex when it last marched here."""
    return next(
        (note for note in journey.notes if (note.reckoned, note.at) == (journey.reckoned, journey.at)),
        None,
    )


def _what_tells(session, journey: Journey, came: _Arrival | None) -> _Reason | None:
    """Return what tells a lost party where it is, or `None` when nothing does."""
    if came == "placed":
        return "arrival"
    believed = _believed_at(journey)
    region = session._placed.setting.region
    sight = _sight(session)
    if sight.look.town is not None:
        return "town"
    if any(_is_only_landmark(region, landmark.name) for landmark in sight.landmarks):
        return "landmark"
    if _guided(session):
        return "guide"
    if came == "tunnelled":
        return "arrival"
    chart = _known_chart(session)
    shown, piles = chart.sites(), chart.piles()
    if (
        (
            sight.look.place is not None
            and _is_only_place(region, sight.look.place)
            and chart.shows(journey.at) - {believed}
        )
        or any(site in shown and shown[site][0] != believed for site in sight.sites)
        or (sight.pile and piles[journey.at] != believed)
    ):
        return "place"
    own = session.adventure_state.key
    sites = session.adventure.placement.dungeons
    # A dungeon whose condition fails now shows nowhere, so missing it here tells the party nothing.
    missing = any(
        address == believed and (key, dungeon_id) not in sight.sites
        for (key, dungeon_id), (address, _) in shown.items()
        if key != own or dungeon_id not in sites or _shown(session, sites[dungeon_id])
    ) or (not sight.pile and believed in piles.values())
    if missing or chart.disagrees(sight.look, sight.landmarks, believed):
        return "chart"
    return "arrival" if came is not None and journey.at in session._entry_hexes else None


def _get_bearings(session, reason: _Reason) -> list[Event]:
    """Correct a lost party's chart and report a change to the marker or to any earlier entry."""
    journey: Journey | None = session.party_state.journey
    if journey is None or (believed := journey.reckoned) is None:
        return []
    # A tunnel doesn't say where it leads, so a party that fell underground tells only where it went in.
    at = journey.entered or journey.at
    wrong = believed != at or any(note.reckoned != note.at for note in journey.notes)
    _correct(journey, session.setting_state.regions[journey.setting])
    return [BearingsFoundEvent(at=at, reckoned=believed, reason=reason)] if wrong else []


def _correct(journey: Journey, region: RegionState) -> None:
    """Correct the chart and cancel the day's wrong turn without granting another roll."""
    for note in journey.notes:
        if note.at not in region.charted:
            region.charted.append(note.at)
        for key, sites in note.sites.items():
            region.sites.setdefault(key, []).extend(sites)
    if journey.reckoned is not None and journey.day is not None and journey.day.veer:
        journey.day.veer = 0
    journey.reckoned, journey.notes = None, []


# ---------------------------------------------------------------------------- checks


def _map_state_problems(party: PartyState, setting_state: SettingState, placed: _Placed) -> list[str]:
    """Check saved hexes and towns against the map, including the towns where members stayed behind."""
    problems: list[str] = []
    region = placed.setting.region
    journey = party.journey
    if journey is not None and journey.setting == placed.setting.id:
        town = placed.setting._towns_by_hex.get(journey.at)
        if not _on_dry_land(journey.at, region):
            problems.append(f"the party is on hex {journey.at}, which isn't dry land on the map")
        elif journey.town is not None and (town is None or town.id != journey.town):
            problems.append(f"the party is in town {journey.town!r}, which isn't on hex {journey.at} of the map")
    state = setting_state.regions.get(placed.setting.id, RegionState())
    for address in state.piles:
        if not _on_dry_land(address, region):
            problems.append(f"the pile on hex {address} isn't on dry land on the map")
    named = dict.fromkeys((*state.charted, *(site.at for sites in state.sites.values() for site in sites)))
    if strangers := [address for address in named if not region.in_bounds(address)]:
        problems.append(f"the map's state has hexes that aren't on the map: {', '.join(strangers)}")
    if journey is not None and journey.setting == placed.setting.id:
        problems.extend(_reckoning_problems(journey, region))
    prefix = _town_key(placed.setting.id, "")
    keys = dict.fromkeys((*setting_state.towns, *(record.town for record in party.away)))
    lost = [key for key in keys if key.startswith(prefix) and key.removeprefix(prefix) not in placed.towns]
    if lost:
        problems.append(f"the party or the setting's state has towns that aren't on the map: {', '.join(lost)}")
    return problems


def _reckoning_problems(journey: Journey, region: RegionSpec) -> list[str]:
    """Return a line for each way in which a lost party's journey couldn't come from play on this map."""
    problems: list[str] = []
    if journey.reckoned is None and journey.notes:
        problems.append("the party has its bearings, and it has notes for a lost party's chart")
    if journey.reckoned is not None and journey.town is not None:
        problems.append(f"the party is lost in town {journey.town!r}")
    noted = [address for note in journey.notes for address in (note.reckoned, note.at)]
    noted += [site.at for note in journey.notes for sites in note.sites.values() for site in sites]
    named = dict.fromkeys((*filter(None, (journey.reckoned, journey.entered)), *noted))
    if strangers := [address for address in named if not region.in_bounds(address)]:
        problems.append(f"the party's reckoning has hexes that aren't on the map: {', '.join(strangers)}")
    return problems


def _session_place_problems(session) -> list[str]:
    """Return a line for each way in which a loaded game's states disagree about where the party is."""
    location = session.dungeon_state.location
    journey: Journey | None = session.party_state.journey
    placed: _Placed | None = session._placed
    if placed is None:
        if journey is not None or location.kind == "wilderness" or location.town_id is not None:
            return ["the party is on a map, and the adventure has none"]
        return []
    setting_id = placed.setting.id
    if journey is None or journey.setting != setting_id:
        return [f"the party has no journey on the adventure's map, {setting_id!r}"]
    problems = _map_state_problems(session.party_state, session.setting_state, placed)
    if location.town_id != journey.town or (location.kind == "town") != (journey.town is not None):
        problems.append(f"the party's location is {location.kind!r}, and its journey has it in town {journey.town!r}")
    towns = {_town_key(setting_id, town_id) for town_id in (placed.home_id, journey.town or placed.home_id)}
    if missing := sorted(towns - session.setting_state.towns.keys()):
        problems.append(f"setting_state has no towns {missing!r}")
    region = session.setting_state.regions.get(setting_id)
    if region is None or session.adventure_state.key not in region.sites:
        problems.append(f"setting_state has no region {setting_id!r} with the sites of the adventure")
    if journey.entered is not None and location.kind != "dungeon":
        problems.append(f"the party's location is {location.kind!r}, and its journey has it in a dungeon")
    if journey.day is not None and journey.day.began > session.clock.rounds:
        problems.append("the journey's day began after the current round")
    if not problems and location.kind == "wilderness" and journey.reckoned is not None:
        # A march in any direction needs a hex to come to and one for the party to believe it comes to.
        if _edge(placed.setting.region, journey.at) != _edge(placed.setting.region, journey.reckoned):
            problems.append(
                f"the party is on hex {journey.at} and believes that it's on {journey.reckoned}, and the edge of the"
                " map would have told it otherwise"
            )
    return problems

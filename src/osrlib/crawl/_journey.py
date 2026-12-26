"""Keep the party's place on a setting's map: the town, the dungeon, or the hex it's in.

`_open_place` puts the party where a game starts. After that, `_enter_town`, `_take_road`, and `_go_underground` are the
only functions that move it from one kind of place to another, so the journey, the location, and the mode agree.
"""

from osrlib.core.events import Event
from osrlib.crawl._arrival import _leave_level
from osrlib.crawl.adventure import SettingTown, _on_dry_land, _Placed
from osrlib.crawl.commands import SessionMode
from osrlib.crawl.dungeon import PartyLocation
from osrlib.crawl.events import HexEnteredEvent, LocationEnteredEvent
from osrlib.crawl.region import HexAddress
from osrlib.crawl.states import (
    AdventureState,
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


def _town_at(placed: _Placed, address: HexAddress) -> SettingTown | None:
    return next((town for town in placed.setting.towns if town.at == address), None)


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

    Without a map that's the adventure's own town, and the party's place on any other map is gone.
    """
    if placed is None:
        party.journey = None
        if adventure.dungeon.location.kind == "wilderness" or adventure.dungeon.location.town_id is not None:
            adventure.dungeon.location = PartyLocation(kind="town")
        setting_state.towns = {**setting_state.towns, **_towns_in_play(setting_state, adventure.key, None)}
        return
    setting = placed.setting
    journey = party.journey
    if journey is None or journey.setting != setting.id:
        # The party owes the same rest on any map.
        owed = {} if journey is None else journey.model_dump(include={"day", "days_marched", "overmarched"})
        journey = Journey(setting=setting.id, at=setting.town(placed.home_id).at, town=placed.home_id, **owed)
        party.journey = journey
    adventure.dungeon.location = (
        PartyLocation(kind="wilderness") if journey.town is None else PartyLocation(kind="town", town_id=journey.town)
    )
    for town_id in (placed.home_id, journey.town or placed.home_id):
        _open_town(setting_state, _town_key(setting.id, town_id))
    region = setting_state.regions.get(setting.id, RegionState())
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

    `town_id` is `None` in a game without a map. The arrival comes last, after the doors of a dungeon swing shut.
    """
    state = session.dungeon_state
    events: list[Event] = _leave_level(state) if state.location.kind == "dungeon" else []
    town = PartyLocation(kind="town", town_id=town_id)
    arrives = state.location != town
    state.location = town
    session.mode = SessionMode.TOWN
    if town_id is not None:
        journey = _journey(session)
        _move(journey, session._placed.setting.town(town_id).at)
        journey.town = town_id
        _open_town(session.setting_state, session._town_key)
    if arrives:
        events.append(
            LocationEnteredEvent(
                location_kind="town", location_id=town_id or "town", display_name=session._town.name.strip()
            )
        )
    return events


def _take_road(session, at: HexAddress | None = None) -> list[Event]:
    """Put the party outdoors, on the hex `at` or on the one it's in, and return the events of its arrival.

    A march calls this too, to put the party on the next hex. The fatigue of a party that hasn't rested in a dungeon
    ends in the open.
    """
    from osrlib.crawl.exploration import _clear_fatigue

    state = session.dungeon_state
    journey = _journey(session)
    left = state.location.kind
    events: list[Event] = _leave_level(state) if left == "dungeon" else []
    moved = _move(journey, at or journey.at)
    journey.town = None
    state.location = PartyLocation(kind="wilderness")
    session.mode = SessionMode.TRAVELING
    setting = session._placed.setting
    if left != "wilderness":
        events.extend(_clear_fatigue(session))
        events.append(
            LocationEnteredEvent(location_kind="wilderness", location_id=setting.id, display_name=setting.name.strip())
        )
    if moved or left == "dungeon":
        place = next((place.name.strip() for place in setting.region.places if place.at == journey.at), "")
        events.append(HexEnteredEvent(at=journey.at, terrain=setting.region.terrain(journey.at).value, name=place))
    return events


def _go_underground(session, dungeon_id: str) -> None:
    """Note on the journey that the party is in a dungeon, on the dungeon's hex if it's placed on the map.

    Entering an unplaced dungeon leaves the party's hex unchanged.
    """
    if session._placed is None:
        return
    journey = _journey(session)
    journey.town = None
    site = session.adventure.placement.dungeons.get(dungeon_id)
    if site is not None:
        _move(journey, site.at)


def _move(journey: Journey, at: HexAddress) -> bool:
    """Return whether the party changed hexes. Reset progress only when it does."""
    if journey.at == at:
        return False
    journey.at, journey.crossed = at, 0
    return True


# ---------------------------------------------------------------------------- what the party knows of the map


def _site_here(session, dungeon_id: str) -> bool:
    """Return whether the party can see an entrance to this dungeon on its current hex."""
    site = session.adventure.placement.dungeons.get(dungeon_id)
    return site is not None and site.at == _journey(session).at and _shown(session, site)


def _shown(session, site) -> bool:
    return site.shown_when is None or session._condition_holds(site.shown_when)


def _survey(session) -> None:
    """Record the party's hex, and each site that the players now know of: a charted one, or one on this hex.

    A game calls it when it starts and after every command, because any command can move the party or change what a
    `shown_when` reads. A party in a dungeon sees nothing of the map.
    """
    if session._placed is None or session.dungeon_state.location.kind == "dungeon":
        return
    journey = _journey(session)
    region: RegionState = session.setting_state.regions[journey.setting]
    if journey.at not in region.charted:
        region.charted.append(journey.at)
    known = region.sites[session.adventure_state.key]
    names = {site.dungeon_id for site in known}
    for dungeon_id, site in session.adventure.placement.dungeons.items():
        if dungeon_id in names or not (site.charted or site.at == journey.at) or not _shown(session, site):
            continue
        name = session.adventure.dungeon(dungeon_id).name.strip()
        known.append(KnownSite(dungeon_id=dungeon_id, name=name, at=site.at))


# ---------------------------------------------------------------------------- checks


def _map_state_problems(party: PartyState, setting_state: SettingState, placed: _Placed) -> list[str]:
    """Return a line for each hex and town that the party, someone away, or the map's state names and the map lacks."""
    problems: list[str] = []
    region = placed.setting.region
    journey = party.journey
    if journey is not None and journey.setting == placed.setting.id:
        town = _town_at(placed, journey.at)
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
    prefix = _town_key(placed.setting.id, "")
    keys = dict.fromkeys((*setting_state.towns, *(record.town for record in party.away)))
    lost = [key for key in keys if key.startswith(prefix) and key.removeprefix(prefix) not in placed.towns]
    if lost:
        problems.append(f"the party or the setting's state has towns that aren't on the map: {', '.join(lost)}")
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
    if journey.day is not None and journey.day.began > session.clock.rounds:
        problems.append("the journey's day began after the current round")
    return problems

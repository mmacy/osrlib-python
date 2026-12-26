"""Separate the party and towns from the adventure after play ends.

`GameSession.check_hand_off` and `GameSession.hand_off` call this module. It copies the states without
advancing the clock or drawing from a random stream.
"""

from collections.abc import Iterable, Iterator

from osrlib.core.effects import ActiveEffect, EffectsLedger
from osrlib.core.items import ItemInstance, ItemTemplate
from osrlib.core.validation import Rejection
from osrlib.crawl import _arrival, _journey
from osrlib.crawl._limits import _reserved_id
from osrlib.crawl._names import _AdventureNames, _check_key, _names_in, _qualified_id
from osrlib.crawl.adventure import Adventure, _equipment_ids
from osrlib.crawl.commands import SessionMode
from osrlib.crawl.dungeon import PartyLocation
from osrlib.crawl.gates import _LASTING_MODIFIER_PREFIX
from osrlib.crawl.hiring import Applicant
from osrlib.crawl.party import _put_retainer
from osrlib.crawl.states import AdventureState, Handoff, Journey, PartyState, RegionState, SettingState, TownState

# ---------------------------------------------------------------------------- keys


def _keys_named(*states: PartyState | RegionState | TownState | AdventureState) -> set[str]:
    """Return the key of every adventure that wrote something these states mention, or whose town they mention."""
    named = (_qualified_id(name.removeprefix(_LASTING_MODIFIER_PREFIX)) for _, name in _names_in(states))
    towns = {record.town for state in states if isinstance(state, PartyState) for record in state.away}
    return towns | {parts[0] for parts in named if parts is not None}


def _hand_off_rejections(session, key: str) -> list[Rejection]:
    """Return all refusals for a hand-off under `key`. See `GameSession.check_hand_off` for the codes."""
    _check_key(key)
    rejections = []
    if not session.mode.terminal:
        rejections.append(Rejection(code="session.hand_off.still_playing", params={"mode": session.mode.value}))
    if (reserved := _reserved_id(session.adventure)) is not None:
        rejections.append(Rejection(code="session.hand_off.reserved_id", params={"id": reserved}))
    party, setting, adventure = session.party_state, session.setting_state, session.adventure_state
    if key != adventure.key and _began_with_a_return(session):
        rejections.append(Rejection(code="session.hand_off.key_fixed", params={"key": adventure.key}))
    elif key != adventure.key and key in (
        _keys_named(party, *setting.towns.values(), *setting.regions.values(), adventure)
        | party.needed.keys()
        | setting.towns.keys()
        | _journey._keys_on_maps(setting)
    ):
        rejections.append(Rejection(code="session.hand_off.key_in_use", params={"key": key}))
    return rejections


def _began_with_a_return(session) -> bool:
    """Check the opening because resuming clears `left_round` on the live state."""
    return session.opening is not None and session.opening["adventure_state"].get("left_round") is not None


# ---------------------------------------------------------------------------- the hand-off


def _hand_off(session, key: str) -> Handoff:
    """Prepare copies of the party, setting, and adventure for a hand-off."""
    party: PartyState = session.party_state.model_copy(deep=True)
    setting: SettingState = session.setting_state.model_copy(deep=True)
    adventure: AdventureState = session.adventure_state.model_copy(deep=True)
    towns = _journey._towns_in_play(setting, adventure.key, session._placed)

    left_on_road = session.mode is SessionMode.LEFT and adventure.dungeon.location.kind == "wilderness"
    if not left_on_road or party.expedition is None:
        _close_trip(party)
    if adventure.dungeon.location.kind == "dungeon":
        _arrival._leave_level(adventure.dungeon)
        adventure.dungeon.location = PartyLocation(kind="town" if party.journey is None else "wilderness")
    _park_effects(party, adventure)
    names = _AdventureNames(_with_brought_items(session, party, *towns.values()), key)
    if adventure.won_round is None and (needed := _needed_names(session, names)):
        party.needed = {**party.needed, key: needed}
    for record in party.away:
        if record.town == adventure.key:
            record.town = key
    old_key, adventure.key = adventure.key, key
    adventure.left_round = party.clock.rounds

    party = names.qualify(party)
    towns = {name: names.qualify(town) for name, town in towns.items()}
    regions = {
        name: names.qualify(region) for name, region in _journey._regions_in_play(setting, session._placed).items()
    }
    setting.regions.update(regions)
    names.collect_definitions(party, *towns.values(), *regions.values(), adventure)
    if session._placed is None:
        del setting.towns[old_key]
        towns = {key: towns[old_key]}
    elif key != old_key:
        _rename_on_map(setting, party.journey, towns.values(), old_key, key)
    setting.towns = {**setting.towns, **towns}
    return Handoff(party_state=party, setting_state=setting, adventure_state=adventure)


def _rename_on_map(
    setting: SettingState, journey: Journey | None, towns: Iterable[TownState], old_key: str, key: str
) -> None:
    """Give the adventure its new key in the map's state, a lost party's notes, and the ids of candidates for hire."""
    for charted in (*setting.regions.values(), *(() if journey is None else journey.notes)):
        charted.sites = {(key if name == old_key else name): sites for name, sites in charted.sites.items()}
    prefix = f"@{old_key}/"

    def renamed(candidate_id: str) -> str:
        return f"@{key}/{candidate_id.removeprefix(prefix)}" if candidate_id.startswith(prefix) else candidate_id

    def with_new_ids(people: Iterable[Applicant]) -> list[Applicant]:
        return [
            applicant.model_copy(update={"candidate_id": renamed(applicant.candidate_id)})
            if applicant.candidate_id is not None
            else applicant
            for applicant in people
        ]

    for town in towns:
        town.departed_candidates = [renamed(candidate_id) for candidate_id in town.departed_candidates]
        town.applicants = with_new_ids(town.applicants)
        town.met_candidates = with_new_ids(town.met_candidates)


def _close_trip(party: PartyState) -> None:
    """Close any remaining trip without an award. Level gains can roll hit points and a hand-off never rolls."""
    party.expedition = None
    for record in list(party.party.retainers):
        if record.treasure_baseline_cp is not None:
            _put_retainer(party.party, record.model_copy(update={"treasure_baseline_cp": None}))


def _park_effects(party: PartyState, adventure: AdventureState) -> None:
    """Move the effects on anything but a member, and the ids the players know them by, to the adventure."""
    members = {member.id for member in party.party.members}
    kept: list[ActiveEffect] = []
    parked: list[ActiveEffect] = []
    for effect in party.ledger.effects:
        (kept if effect.target_ref in members else parked).append(effect)
    party.ledger = EffectsLedger(effects=kept)
    adventure.parked_effects = parked
    # A condition can outlast its effect, and the players still know the condition by the effect's id.
    theirs: set[str | None] = {effect.effect_id for effect in kept}
    theirs.update(condition.effect_id for member in party.party.members for condition in member.conditions)
    known = party.player_effect_ids
    party.player_effect_ids = {effect_id: known[effect_id] for effect_id in known if effect_id in theirs}
    adventure.parked_player_effect_ids = {effect_id: known[effect_id] for effect_id in known if effect_id not in theirs}


def _needed_names(session, names: _AdventureNames) -> list[str]:
    """List required items and valuables in ID order, qualifying local IDs."""
    from osrlib.crawl.session import _quest_item_ids

    return sorted(
        names.qualify_name("valuable" if item_id in session.valuable_ids else "item", item_id)
        for item_id in _quest_item_ids(session)
    )


# ---------------------------------------------------------------------------- items that no catalog defines


def _carried_templates(*states: PartyState | TownState) -> Iterator[ItemTemplate]:
    """Yield the template of each stack of gear that the party's characters and the people for hire have, in order."""
    for state in states:
        people: Iterable = (
            state._characters()
            if isinstance(state, PartyState)
            else (applicant.character for applicant in state._people())
        )
        for character in people:
            for instance in character.inventory.all_instances():
                if isinstance(instance, ItemInstance):
                    yield instance.template


def _with_brought_items(session, *states: PartyState | TownState) -> Adventure:
    """Return the adventure with the items a plain party brought into it, so they're qualified with its own.

    Such an item can have the id of another adventure's key, and nothing says which adventure wrote it. The adventure's
    state defines the ones the party dropped, which the party's arrows can still name, and after a return the ones it
    had when it left.
    """
    adventure: Adventure = session.adventure
    known = _equipment_ids(session.effective_equipment)
    brought = {
        template.id: template
        for template in (*session.adventure_state.items, *_carried_templates(*states))
        if template.id not in known and not _qualified_id(template.id)
    }
    return adventure.model_copy(update={"items": (*adventure.items, *brought.values())}) if brought else adventure

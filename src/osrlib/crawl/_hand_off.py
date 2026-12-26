"""Separate the party and towns from the adventure after play ends.

`GameSession.check_hand_off` and `GameSession.hand_off` call this module. It copies the states without
advancing the clock or drawing from a random stream.
"""

from collections.abc import Iterable, Iterator

from osrlib.core.effects import ActiveEffect, EffectsLedger
from osrlib.core.items import ItemInstance, ItemTemplate
from osrlib.core.validation import Rejection
from osrlib.crawl import _arrival
from osrlib.crawl._limits import _reserved_id
from osrlib.crawl._names import _AdventureNames, _check_key, _names_in, _qualified_id
from osrlib.crawl.adventure import Adventure, _equipment_ids
from osrlib.crawl.gates import _LASTING_MODIFIER_PREFIX
from osrlib.crawl.party import _put_retainer
from osrlib.crawl.states import AdventureState, Handoff, PartyState, SettingState, TownState

# ---------------------------------------------------------------------------- keys


def _keys_named(*states: PartyState | TownState | AdventureState) -> set[str]:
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
        _keys_named(party, *setting.towns.values(), adventure) | party.needed.keys() | setting.towns.keys()
    ):
        rejections.append(Rejection(code="session.hand_off.key_in_use", params={"key": key}))
    return rejections


def _began_with_a_return(session) -> bool:
    """Whether the party has left the adventure before, so things in other adventures have names with its key."""
    return session.opening is not None and session.opening["adventure_state"].get("left_round") is not None


# ---------------------------------------------------------------------------- the hand-off


def _hand_off(session, key: str) -> Handoff:
    """Prepare copies of the party, setting, and adventure for a hand-off."""
    party: PartyState = session.party_state.model_copy(deep=True)
    town: TownState = session._town_state.model_copy(deep=True)
    adventure: AdventureState = session.adventure_state.model_copy(deep=True)

    _close_trip(party)
    if adventure.dungeon.location.kind == "dungeon":
        _arrival._leave_for_town(adventure.dungeon)
    _park_effects(party, adventure)
    names = _AdventureNames(_with_brought_items(session, party, town), key)
    if adventure.won_round is None and (needed := _needed_names(session, names)):
        party.needed = {**party.needed, key: needed}
    for record in party.away:
        if record.town == adventure.key:
            record.town = key
    adventure.key = key
    adventure.left_round = party.clock.rounds

    party, town = names.qualify(party), names.qualify(town)
    names.collect_definitions(party, town, adventure)
    towns = {
        name: town if name == session.adventure_state.key else other.model_copy(deep=True)
        for name, other in session.setting_state.towns.items()
    }
    towns[key] = towns.pop(session.adventure_state.key)
    return Handoff(party_state=party, setting_state=SettingState(towns=towns), adventure_state=adventure)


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
    """Yield the template of each stack of gear that the party's characters and the applicants have, in order."""
    for state in states:
        people: Iterable = (
            state._characters()
            if isinstance(state, PartyState)
            else (applicant.character for applicant in state.applicants)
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

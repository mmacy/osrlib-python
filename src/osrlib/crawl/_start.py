"""Start a game with a plain party or a party from another adventure.

`GameSession.new` and `GameSession.check_new` run the same checks. The latter works on copies.
"""

from collections import Counter
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from itertools import count

from osrlib._parsing import _parse_problems
from osrlib.core.character import Character
from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.items import Inventory, MagicItemInstance, ValuableInstance
from osrlib.core.monsters import IdAllocator
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.validation import Rejection
from osrlib.crawl import _control, _peril
from osrlib.crawl._hand_off import _keys_named
from osrlib.crawl._magic_items import _attach_worn_item_effects, _forget_last_game
from osrlib.crawl._names import _check_key
from osrlib.crawl.adventure import Adventure, validate_adventure
from osrlib.crawl.party import Party, _anyone_standing
from osrlib.crawl.states import AdventureState, PartyState, SettingState, TownState, _adventure_key
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError, StartRefused


def _start(
    cls,
    party: Party | PartyState,
    adventure: Adventure,
    *,
    seed: int,
    ruleset: Ruleset | None,
    player_handle_key: bytes | None,
    key: str | None,
    setting_state: SettingState | None,
):
    """Build a GameSession and leave member IDs unchanged if the start fails.

    Use a plain `Party` directly and copy any supplied `PartyState` or `SettingState`.
    """
    if key is not None:
        _check_key(key)
    try:
        validate_adventure(adventure, load_monsters(), load_equipment())
    except ContentValidationError as error:
        raise StartRefused(str(error), (Rejection(code="session.start.adventure_invalid"),)) from error
    try:
        state, setting = _starting_states(party, adventure, setting_state)
        _refuse_unready(state, setting, key, continued=isinstance(party, PartyState))
        key = key or _free_key(state, setting, adventure)
        setting.towns = {**setting.towns, key: TownState()}
        with _member_ids(state):
            session = cls(
                party=state.party,
                adventure=adventure,
                ruleset=ruleset if ruleset is not None else Ruleset(),
                streams=RngStreams(master_seed=seed),
                master_seed=seed,
                player_handle_key=player_handle_key,
                _saved_states=(state, setting, AdventureState(key=key, opened_round=state.clock.rounds)),
            )
    except StartRefused:
        raise
    except ContentValidationError as error:
        raise StartRefused(str(error), (Rejection(code="session.start.party_invalid"),)) from error
    if isinstance(party, Party):
        _clean(session)
    session._identify_packed_bags()
    _control._settle_control(session)
    _peril._sync_treasure_baselines(session)
    return session


def _starting_states(
    party: Party | PartyState, adventure: Adventure, setting_state: SettingState | None
) -> tuple[PartyState, SettingState]:
    """Return the party's state and the towns to start with, checked as the same blocks of a save are.

    A block that's passed in is copied through its JSON form, so it gets the validation a loaded one gets. A plain
    party's own members go into a new state. Either way, the counters start past every id in use, and they have to
    leave room for the ids that `_start` gives out.
    """
    # The import is here because `osrlib.persistence` imports the session.
    from osrlib.persistence import (
        _BAD_SAVE,
        _check_counters,
        _check_numbers,
        _check_party_state,
        _check_setting_state,
    )

    try:
        items = 0
        if isinstance(party, PartyState):
            state = PartyState.model_validate(party.model_dump(mode="json"))
            items = _check_party_state(state)
            members = {member.id for member in state.party.members}
            if strangers := sorted({effect.target_ref for effect in state.ledger.effects} - members):
                raise ContentValidationError(f"the party's ledger has effects on {strangers!r}, who aren't members")
        else:
            state = PartyState(party=party, start_hour=adventure.start_hour)
        setting = SettingState()
        if setting_state is not None:
            setting = SettingState.model_validate(setting_state.model_dump(mode="json"))
            _check_numbers(items=items, setting_state=setting)
            _check_setting_state(setting)
    except _BAD_SAVE as error:
        raise ContentValidationError(_parse_problems(error)) from error
    applicants = [applicant for town in setting.towns.values() for applicant in town.applicants]
    for applicant in applicants:
        state.allocator._count_past("applicant", applicant.id)
    _count_past(state.allocator, [*state.party.members, *(applicant.character for applicant in applicants)])
    if isinstance(party, Party):
        planned = Counter(state.allocator.counters)
        planned.update("character" for member in party.members if member.id is None)
        planned.update(prefix for prefix, _ in _repeats(party))
        _check_counters(planned)
    return state, setting


# ---------------------------------------------------------------------------- refusals and keys


def _refuse_unready(state: PartyState, setting: SettingState, key: str | None, *, continued: bool) -> None:
    """Raise `StartRefused` for a party that can't set out yet, or a `key` that belongs to another adventure."""
    problems: list[tuple[Rejection, str]] = []
    if continued and (state.fallen or not _anyone_standing(state.party)):
        problems.append((Rejection(code="session.start.party_fallen"), "the party fell, and nobody was brought back"))
    if state.expedition is not None:
        problems.append((Rejection(code="session.start.expedition_open"), "the party is in the middle of a trip"))
    if key is not None and key in _keys_used(state, setting):
        problems.append(
            (
                Rejection(code="session.start.key_in_use", params={"key": key}),
                f"the party has been to another adventure with the key {key!r}",
            )
        )
    if problems:
        raise StartRefused("\n".join(text for _, text in problems), [rejection for rejection, _ in problems])


def _keys_used(state: PartyState, setting: SettingState) -> set[str]:
    """Return the keys of the towns, and those that the party's or a town's things are named with."""
    return _keys_named(state, *setting.towns.values()) | state.needed.keys() | setting.towns.keys()


def _free_key(state: PartyState, setting: SettingState, adventure: Adventure) -> str:
    """Return the key made from the adventure's name, or the first of `mines-2`, `mines-3`, and so on that's free."""
    used = _keys_used(state, setting)
    key = first = _adventure_key(adventure.name)
    for number in count(2):
        if key not in used:
            break
        suffix = f"-{number}"
        key = first[: 40 - len(suffix)] + suffix
    return key


# ---------------------------------------------------------------------------- a plain party


def _instances(character: Character) -> Iterator[tuple[str, MagicItemInstance | ValuableInstance]]:
    """Yield each thing a character has that has an id of its own, in inventory order, with the prefix of its ids."""
    for item in character.inventory.all_instances():
        if isinstance(item, MagicItemInstance):
            yield "magic-item", item
    for valuable in character.inventory.valuables:
        yield "valuable", valuable


def _count_past(allocator: IdAllocator, people: Iterable[Character]) -> None:
    """Start the counters past every id these people and their things have."""
    for character in people:
        if character.id is not None:
            allocator._count_past("character", character.id)
        for prefix, thing in _instances(character):
            allocator._count_past(prefix, thing.instance_id)


def _repeats(party: Party) -> Iterator[tuple[str, MagicItemInstance | ValuableInstance]]:
    """Yield each thing whose id an earlier one has, as `_instances` does. A caller can give it another id."""
    seen: set[str] = set()
    for member in party.members:
        for prefix, thing in _instances(member):
            if thing.instance_id in seen:
                yield prefix, thing
            seen.add(thing.instance_id)


def _separate_packs(party: Party) -> None:
    """Copy each pack that has an object in two places, or one that an earlier member's pack has too.

    Otherwise a new id, a use, or a sale would change both.
    """
    held: dict[int, object] = {}
    for member in party.members:
        pack = member.inventory
        lists = {"items": pack.items, "wielded": pack.wielded, "rings": pack.rings, "valuables": pack.valuables}
        singles = {"purse": pack.purse, "worn_armour": pack.worn_armour, "shield": pack.shield}
        parts = [pack, *lists.values(), pack.purse, *pack.all_instances(), *pack.valuables]
        found = {id(part): part for part in parts}
        if len(found) < len(parts) or found.keys() & held.keys():
            member.inventory = Inventory(
                **{name: [thing.model_copy(deep=True) for thing in things] for name, things in lists.items()},
                **{name: thing and thing.model_copy(deep=True) for name, thing in singles.items()},
            )
        held |= found


@contextmanager
def _member_ids(state: PartyState) -> Iterator[None]:
    """Give each member who has no id the next one, and take them back if the block raises."""
    unassigned = [member for member in state.party.members if member.id is None]
    for member in unassigned:
        member.id = state.allocator.allocate("character")
    try:
        yield
    except BaseException:
        for member in unassigned:
            member.id = None
        raise


def _clean(session) -> None:
    """Remove references to effects from an earlier game. A plain party has no effects ledger.

    - Separate an object that two packs share or that one pack holds twice.
    - Reassign duplicate magic item and valuable IDs in inventory lookup order.
    - Clear stat modifiers and conditions linked to old effects. Give every statue a new petrification effect, so
      it stays stone and a cure can end it. Death has no effect ID, so it survives the cleanup.
    - Clear each item's old effect references and the days a staff of healing was used.
    - A worn item gets its effect back, as if its wearer had just put it on.
    """
    _separate_packs(session.party)
    for prefix, thing in _repeats(session.party):
        thing.instance_id = session.allocator.allocate(prefix)
    for member in session.party.members:
        stone = has_condition(member, Condition.PETRIFIED)
        member.conditions = tuple(
            condition
            for condition in member.conditions
            if condition.effect_id is None and condition.condition is not Condition.PETRIFIED
        )
        member.stat_modifiers = ()
        if stone:
            petrification = EffectDefinition(kind="petrification", condition=Condition.PETRIFIED, permanent=True)
            session.ledger.attach(
                petrification, member.id, clock=session.clock, allocator=session.allocator, registry=session.registry()
            )
        for item in member.inventory.all_instances():
            if isinstance(item, MagicItemInstance):
                _forget_last_game(item)
        for item in member.inventory.equipped_instances():
            if isinstance(item, MagicItemInstance):
                _attach_worn_item_effects(session, member, item)

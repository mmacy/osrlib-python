"""Start a game with a plain party, or with one that another session handed off.

`GameSession.new` calls `_start`, and `GameSession.check_new` calls it on a copy and returns what it refuses.
"""

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from itertools import count

from osrlib._parsing import _parse_problems
from osrlib.core.character import Character
from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.items import MagicItemInstance, ValuableInstance
from osrlib.core.monsters import IdAllocator
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.validation import Rejection
from osrlib.crawl import _control, _peril
from osrlib.crawl._hand_off import _keys_named
from osrlib.crawl._magic_items import _attach_worn_item_effects
from osrlib.crawl._names import _check_key, _restore_names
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
    """Build the session that `GameSession.new` returns, or raise `StartRefused` and give no member an id.

    The session keeps a `Party` it's given and copies a `PartyState` and a `SettingState`.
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
        town = setting.towns.get(key)
        setting.towns = {**setting.towns, key: TownState() if town is None else _restore_names(town, key)}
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
    party's own members go into a new state. Either way, the counters start past every id in use.
    """
    # The import is here because `osrlib.persistence` imports the session.
    from osrlib.persistence import _BAD_SAVE, _check_numbers, _check_party_state, _check_setting_state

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
    return state, setting


# ---------------------------------------------------------------------------- refusals and keys


def _refuse_unready(state: PartyState, setting: SettingState, key: str | None, *, continued: bool) -> None:
    """Raise `StartRefused` for a party that can't set out yet, or a `key` that belongs to another adventure."""
    problems: list[tuple[Rejection, str]] = []
    if continued and (state.fallen or not _anyone_standing(state.party)):
        problems.append((Rejection(code="session.start.party_fallen"), "the party fell, and nobody was brought back"))
    if state.expedition is not None:
        problems.append((Rejection(code="session.start.expedition_open"), "the party is in the middle of a trip"))
    if key is not None and key in _keys_used(state, setting, but=key):
        problems.append(
            (
                Rejection(code="session.start.key_in_use", params={"key": key}),
                f"the party has been to another adventure with the key {key!r}",
            )
        )
    if problems:
        raise StartRefused("\n".join(text for _, text in problems), [rejection for rejection, _ in problems])


def _keys_used(state: PartyState, setting: SettingState, *, but: str | None = None) -> set[str]:
    """Return the keys that the party's or a town's things are named with, leaving out the town with the key `but`."""
    towns = (town for key, town in setting.towns.items() if key != but)
    return _keys_named(state, *towns) | state.needed.keys()


def _free_key(state: PartyState, setting: SettingState, adventure: Adventure) -> str:
    """Return the key made from the adventure's name, or the first of `mines-2`, `mines-3`, and so on that's free."""
    used = _keys_used(state, setting) | setting.towns.keys()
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
    """Take out what an earlier game left on a plain party, whose ledger didn't come with it.

    - A magic item or a valuable with an id that an earlier one has gets the next id.
    - Every condition and modifier that names an effect goes, because no ledger can end it. A statue gets a new
      petrification, which would otherwise turn it back into a person. Death names no effect, so it stays.
    - A worn item gets its effect back, as if its wearer had just put it on.
    """
    seen: set[str] = set()
    for member in session.party.members:
        for prefix, thing in _instances(member):
            if thing.instance_id in seen:
                thing.instance_id = session.allocator.allocate(prefix)
            seen.add(thing.instance_id)
        stone = has_condition(member, Condition.PETRIFIED)
        member.conditions = tuple(condition for condition in member.conditions if condition.effect_id is None)
        member.stat_modifiers = ()
        if stone and not has_condition(member, Condition.PETRIFIED):
            petrification = EffectDefinition(kind="petrification", condition=Condition.PETRIFIED, permanent=True)
            session.ledger.attach(
                petrification, member.id, clock=session.clock, allocator=session.allocator, registry=session.registry()
            )
        for item in member.inventory.all_instances():
            if isinstance(item, MagicItemInstance) and "effect_ids" in item.state:
                item.state = {name: value for name, value in item.state.items() if name != "effect_ids"}
        for item in member.inventory.equipped_instances():
            if isinstance(item, MagicItemInstance):
                _attach_worn_item_effects(session, member, item)

"""Resolve the time characters spent in town when they return to play.

`LeaveBehind` in `_lifecycle` saves each character in `PartyState.away`. Resolving the absence on return
keeps the party's rolls and events independent of who stayed behind. `Rejoin` restores one character in
town. After a fall, `CarryOn` replaces the party with the characters the players choose.
"""

from collections.abc import Collection, Mapping, Sequence

from osrlib.core.character import Character
from osrlib.core.clock import ROUNDS_PER_DAY, ROUNDS_PER_TURN
from osrlib.core.combat import _healing_blocked, natural_healing
from osrlib.core.effects import EFFECTS_STREAM, Condition, EffectsLedger, has_condition
from osrlib.core.events import DamageDealtEvent, DeathEvent, EffectExpiredEvent, Event
from osrlib.core.monsters import IdAllocator
from osrlib.core.rng import RngStream
from osrlib.core.validation import Rejection
from osrlib.crawl import _control, _items, _journey, _party_location
from osrlib.crawl._companions import _member_added
from osrlib.crawl._expeditions import _fallen_refusal
from osrlib.crawl._journey import _town_key
from osrlib.crawl._lifecycle import _player_characters_full
from osrlib.crawl._party_members import _party_full
from osrlib.crawl.commands import CarryOn, DropItems, Rejoin
from osrlib.crawl.exploration import _EXHAUSTION_REST_TURNS, DEPRIVATION_KIND, EXHAUSTED_KIND, FATIGUE_KIND
from osrlib.crawl.hiring import _remember_refusals
from osrlib.crawl.party import (
    MemberKind,
    MemberLeaveReason,
    Party,
    _drop_record,
    _put_companion,
    _put_retainer,
    _stands,
)
from osrlib.crawl.states import DeathRecord, Journey, MemberRecord, PartyState

_MOST_REST_DAYS = 3_650
"""The most days of rest a return counts, ten years. Even with mummy rot, that's hundreds of hit points, and it bounds
the work for a save whose clock is far ahead."""


# ---------------------------------------------------------------------------- the time away


def _spend_time_away(session, record: MemberRecord, stream: RngStream, allocator: IdAllocator) -> list[Event]:
    """Update a character's record through the current round and return the events in order.

    Resolve effects before natural healing at the end of each day of rest. Damage or the end of
    petrification restarts the count from that round. The limit on healing days doesn't shorten an
    effect's duration or change the round of a death.

    For a character who returns standing, count turns for fatigue and exhaustion, a change of day for
    food and water, and a full day for sleep. The town supplies provisions.
    """
    from osrlib.crawl.session import _with_expiry_notices

    character = record.character
    member_id = _control._member_id(character)
    ledger = EffectsLedger(effects=record.effects)
    registry = {member_id: character}
    at, now = record.left_round, session.clock.rounds
    away_rounds = now - at
    was_dead = has_condition(character, Condition.DEAD)
    events: list[Event] = []

    def pass_to(end: int) -> list[Event]:
        running = list(ledger.effects)
        passed = ledger._settle_absence(at, end, registry, stream=stream, allocator=allocator)
        events.extend(_with_expiry_notices(session, passed, running, {member_id}))
        return passed

    rested_from, rests = at, 0
    # Skip to the next effect expiry or full day of healing, whichever comes first.
    while at < now and not has_condition(character, Condition.DEAD):
        resting = _stands(character) and character.current_hp < character.max_hp and rests < _MOST_REST_DAYS
        stop = _next_ending(ledger, registry, at, now)
        if resting:
            stop = min(stop, rested_from + ROUNDS_PER_DAY)
        passed = pass_to(stop)
        at = stop
        if not resting or any(isinstance(event, DamageDealtEvent) and event.amount for event in passed):
            rested_from = stop
        elif stop == rested_from + ROUNDS_PER_DAY:
            # A ring can have healed them already.
            hurt = character.current_hp < character.max_hp
            if hurt and _stands(character) and not _healing_blocked(character, "natural"):
                events.extend(natural_healing(character, stream, ledger=ledger))
            rested_from, rests = stop, rests + 1
    pass_to(now)

    if _stands(character):
        turns = away_rounds // ROUNDS_PER_TURN
        fed = session.clock.days > record.left_round // ROUNDS_PER_DAY
        for effect in list(ledger.effects):
            kind = effect.definition.kind
            if (
                (kind == FATIGUE_KIND and turns >= 1)
                or (effect.rule == "march" and away_rounds >= ROUNDS_PER_DAY)
                or (kind == EXHAUSTED_KIND and turns + effect.state.get("rest_turns", 0) >= _EXHAUSTION_REST_TURNS)
                or (kind == DEPRIVATION_KIND and fed)
            ):
                events.extend(ledger.release(effect.effect_id, registry))
        if fed:
            record.deprivation = None
        if away_rounds >= ROUNDS_PER_DAY:
            record.last_prepared_sleep = None
    elif has_condition(character, Condition.DEAD) and not was_dead:
        record.death_record = _death_while_away(events, member_id)
    record.effects = ledger.effects
    return events


def _next_ending(ledger: EffectsLedger, registry: Mapping[str, Character], after: int, until: int) -> int:
    """The first round after `after` on which an effect ends, or `until` when none ends sooner.

    An effect that waits while the character is stone doesn't count: its end moves along with the time.
    """
    endings = [
        effect.expires_round
        for effect in ledger.effects
        if effect.expires_round is not None and not ledger._suspended(effect, registry)
    ]
    return min([until, *(ending for ending in endings if ending > after)])


def _death_while_away(events: Sequence[Event], member_id: str) -> DeathRecord:
    """The record of a death among these events, on the round it happened: the round of the effect that killed."""
    from osrlib.crawl.session import _causes_of_death

    at = 0
    for event in events:
        if isinstance(event, EffectExpiredEvent):
            at = event.round
        elif isinstance(event, DeathEvent):
            break
    return DeathRecord(round=at, cause=_causes_of_death(events, {member_id}).get(member_id, "unknown"))


def _who_can_carry_on(session, records: Sequence[MemberRecord]) -> list[str]:
    """Return the IDs of those who would come back as standing player characters, in selection order.

    Someone alive at departure can die of poison. Resolve the absence on copies so checking a command
    or a campaign close neither creates a stream nor consumes a roll in the game.
    """
    position = session.streams.export_states().get(EFFECTS_STREAM)
    if position is None:
        stream = RngStream.from_seed_material(session.streams.master_seed, EFFECTS_STREAM)
    else:
        stream = RngStream.restore(position)
    allocator = session.allocator.model_copy(deep=True)
    employers = {record.character.id for record in records if not _has_terms(record)}
    able: list[str] = []
    for record in records:
        trial = record.model_copy(deep=True)
        _spend_time_away(session, trial, stream, allocator)
        if _stands(trial.character) and _kind_on_return(record, employers) is MemberKind.PLAYER_CHARACTER:
            able.append(_control._member_id(trial.character))
    return able


# ---------------------------------------------------------------------------- coming back


def _return_rejections(away: Mapping[str, MemberRecord], character_ids: Sequence[str]) -> list[Rejection]:
    """Why these characters can't come back together, whoever is in the party, or an empty list.

    A retainer comes back to the employer they worked for, so while the employer is away too, they come back together
    or the employer comes first.
    """
    for character_id in character_ids:
        if character_id not in away:
            return [Rejection(code="party.rejoin.not_away", params={"character": character_id})]
    for character_id in character_ids:
        terms = away[character_id].retainer
        if terms is not None and terms.employer_id in away and terms.employer_id not in character_ids:
            return [
                Rejection(
                    code="party.rejoin.employer_away",
                    params={"character": character_id, "employer": terms.employer_id},
                )
            ]
    return []


def _kind_when_left(record: MemberRecord) -> MemberKind:
    """The character's role at departure, before their employer could leave the party."""
    if record.companion is not None:
        return MemberKind.COMPANION
    return MemberKind.PLAYER_CHARACTER if record.retainer is None else MemberKind.RETAINER


def _has_terms(record: MemberRecord) -> bool:
    """Whether the character left as a retainer or a companion."""
    return record.retainer is not None or record.companion is not None


def _kind_on_return(record: MemberRecord, employers: Collection[str | None]) -> MemberKind:
    """What a character comes back as, when `employers` are the player characters who can have them in service.

    A retainer whose employer is gone for good comes back as a player character.
    """
    if record.companion is not None:
        return MemberKind.COMPANION
    if record.retainer is not None and record.retainer.employer_id in employers:
        return MemberKind.RETAINER
    return MemberKind.PLAYER_CHARACTER


def _player_character_ids(party: Party) -> set[str]:
    """The ids of the player characters in the party, whatever their state."""
    member_ids = [_control._member_id(member) for member in party.members]
    return {member_id for member_id in member_ids if party.kind_of(member_id) is MemberKind.PLAYER_CHARACTER}


def _take_records(state: PartyState, character_ids: Sequence[str]) -> list[MemberRecord]:
    """Take the records of these characters off the away list, in the order they're named."""
    away = {record.character.id: record for record in state.away}
    state.away = [record for record in state.away if record.character.id not in character_ids]
    return [away[character_id] for character_id in character_ids]


def _restore(session, records: Sequence[MemberRecord]) -> None:
    """Restore records and effects after adding the returning characters to the party.

    Restore a retainer's terms and debt only if the employer is still a player character in the party.
    Otherwise the retainer returns as a player character. Reassign companions whose controller is gone.
    """
    from osrlib.crawl.session import _count_as_brought

    party: Party = session.party
    state: PartyState = session.party_state
    # Until we restore their records, returning retainers and companions look like player characters.
    employers = _player_character_ids(party) - {record.character.id for record in records if _has_terms(record)}
    for record in records:
        if record.companion is not None:
            _put_companion(party, record.companion.model_copy(update={"controller_id": None}))
        elif record.retainer is not None and _kind_on_return(record, employers) is MemberKind.RETAINER:
            _put_retainer(party, record.retainer)
    for record in records:
        companion = record.companion
        if companion is None or companion.controller_id is None:
            continue
        controller_id: str | None = companion.controller_id
        if controller_id not in employers:
            controller_id = _control._companion_controller(session)
        _put_companion(party, companion.model_copy(update={"controller_id": controller_id}))
    for record in records:
        member_id = _control._member_id(record.character)
        state.player_effect_ids = {**state.player_effect_ids, **record.player_effect_ids}
        if record.death_record is not None:
            state.death_records[member_id] = record.death_record
        if record.deprivation is not None:
            state.deprivation[member_id] = record.deprivation
        if record.reputation:
            state.reputation[member_id] = record.reputation
        if record.last_prepared_sleep is not None:
            state.last_prepared_sleep[member_id] = record.last_prepared_sleep
        _remember_refusals(session, member_id, record.refused_by)
        _count_as_brought(session, record.character, record.treasure_baseline_cp)
    # Effects that end on one round are resolved in the order they began, whoever left and came back in between.
    state.ledger._take_back(effect for record in records for effect in record.effects)


def _town_on_map(session, record: MemberRecord) -> str | None:
    """Return the id of the town where a character is waiting on the map in play, or `None` for one waiting elsewhere.

    A character who was left in the town of an adventure without a map can come back anywhere.
    """
    if session._placed is None:
        return None
    prefix = _town_key(session._placed.setting.id, "")
    return record.town.removeprefix(prefix) if record.town.startswith(prefix) else None


def _rejoin_rejections(session, away: Mapping[str, MemberRecord], character_id: str) -> list[Rejection]:
    """Read the same checks for a single return in the view and the command, without resolving time away."""
    if (fallen := _fallen_refusal(session)) is not None:
        return [fallen]
    if rejections := _return_rejections(away, (character_id,)):
        return rejections
    record = away[character_id]
    elsewhere = _town_on_map(session, record)
    if elsewhere is not None and elsewhere != session._town_id:
        return [Rejection(code="party.rejoin.other_town", params={"character": character_id, "town": elsewhere})]
    kind = _kind_on_return(record, _player_character_ids(session.party))
    counts = kind is MemberKind.PLAYER_CHARACTER and not has_condition(record.character, Condition.DEAD)
    full = (_player_characters_full(session) if counts else None) or _party_full(session)
    return [full] if full is not None else []


def _town_rejoin_rejections(session) -> dict[str, tuple[Rejection, ...]]:
    """The refusal, if any, for each waiting character in departure order."""
    if session.mode not in Rejoin.allowed_modes:
        return {}
    away = {_control._member_id(record.character): record for record in session.party_state.away}
    return {key: tuple(_rejoin_rejections(session, away, key)) for key in away}


def _handle_rejoin(session, command: Rejoin) -> tuple[list[Rejection], list[Event]]:
    away = {_control._member_id(record.character): record for record in session.party_state.away}
    if rejections := _rejoin_rejections(session, away, command.character_id):
        return rejections, []
    record = away[command.character_id]
    _take_records(session.party_state, (command.character_id,))
    passed = _spend_time_away(session, record, session.streams.get(EFFECTS_STREAM), session.allocator)
    session.party.members = [*session.party.members, record.character]
    _restore(session, [record])
    return [], [_member_added(session, record.character, previous_kind=_kind_when_left(record)), *passed]


# ---------------------------------------------------------------------------- when only those away are left


def _by_town(session, records: Sequence[MemberRecord]) -> dict[str | None, list[MemberRecord]]:
    """Group possible successors by town, retaining selection order within each group.

    Characters waiting off this map can join a group in one town. On their own they start in the home town.
    """
    towns = [_town_on_map(session, record) for record in records]
    destinations = dict.fromkeys(town for town in towns if town is not None)
    fallback = next(iter(destinations)) if len(destinations) == 1 else session._home_id
    groups: dict[str | None, list[MemberRecord]] = {}
    for town, record in zip(towns, records, strict=True):
        groups.setdefault(town or fallback, []).append(record)
    return groups


def _carry_on_params(town: str | None, characters: Sequence[str]) -> dict[str, int | str | tuple[int | str, ...]]:
    """Name the characters and, in a game on a map, the town where they would start."""
    if town is None:
        return {"characters": tuple(characters)}
    return {"characters": tuple(characters), "town": town}


def _carry_on_options(session) -> tuple[Rejection, ...]:
    """Return one refusal per town with players who can continue together after a fall."""
    away = session.party_state.away
    eligible = []
    waiting = {record.character.id for record in away}
    for town, group in _by_town(session, away).items():
        elsewhere = waiting.difference(record.character.id for record in group)
        present = [r for r in group if r.retainer is None or r.retainer.employer_id not in elsewhere]
        if able := _who_can_carry_on(session, present):
            eligible.append(Rejection(code="campaign.party.can_carry_on", params=_carry_on_params(town, able)))
    return tuple(eligible)


def _handle_carry_on(session, command: CarryOn) -> tuple[list[Rejection], list[Event]]:
    """Replace the fallen party with the selected characters.

    Keep the party nonempty through the change of members. Report drops first, then departures,
    returns, and finally any transfers in town.
    """
    from osrlib.crawl.session import _depart, _end_expedition, _pass_on_needed, _still_needed_ids

    state: PartyState = session.party_state
    if not state.fallen:
        return [Rejection(code="party.carry_on.not_fallen")], []
    away = {_control._member_id(record.character): record for record in state.away}
    rejections = _return_rejections(away, command.character_ids)
    if rejections:
        return rejections, []
    groups = _by_town(session, [away[character_id] for character_id in command.character_ids])
    if len(groups) > 1:
        towns = tuple(sorted(town for town in groups if town is not None))
        return [Rejection(code="party.carry_on.apart", params={"towns": towns})], []
    ((start, selected),) = groups.items()
    able = _who_can_carry_on(session, selected)
    if not able:
        params = _carry_on_params(start, command.character_ids)
        return [Rejection(code="party.carry_on.nobody_stands", params=params)], []

    records = _take_records(state, command.character_ids)
    stream = session.streams.get(EFFECTS_STREAM)
    passed = [_spend_time_away(session, record, stream, session.allocator) for record in records]
    fallen: list[Character] = list(session.party.members)
    events: list[Event] = []
    handed_over: list[Event] = []
    # As for a hand-off, an adventure that's won needs nothing more.
    unfinished = session.adventure_state.won_round is None
    needed = _still_needed_ids(session) if unfinished else set().union(*state.needed.values())
    in_town = _party_location._pile_site(session) is None
    if not in_town:
        for member in fallen:
            events.extend(_drop_needed(session, member, needed))
        events.extend(_journey._get_bearings(session, "fall"))
    session.party.members = [*fallen, *(record.character for record in records)]
    if in_town:
        recipient = session.party.member(able[0])
        for member in fallen:
            handed_over.extend(_pass_on_needed(session, member, recipient, needed))
    # Everyone's record goes before anyone does, because an employer can't leave a retainer in the party.
    for member in fallen:
        _drop_record(session.party, _control._member_id(member))
    for member in fallen:
        events.extend(_depart(session, member, reason=MemberLeaveReason.LEFT_BEHIND))
    # The mode stays terminal, and nobody is there to see the doors of a dungeon swing shut.
    ending = session.mode
    if start is not None:
        setting = session._placed.setting
        state.journey = Journey(setting=setting.id, at=setting.town(start).at, town=start)
    _journey._enter_town(session, start)
    session.mode = ending
    _restore(session, records)
    for record, during in zip(records, passed, strict=True):
        events.extend((_member_added(session, record.character, previous_kind=_kind_when_left(record)), *during))
    state.fallen = []
    _end_expedition(session)
    # The turns without rest were the turns of the characters who fell.
    session.turns_since_rest = 0
    return [], [*events, *handed_over]


def _drop_needed(session, member: Character, needed: set[str]) -> list[Event]:
    """Put what `member` carries of the `needed` things in a pile where the party lies, and return the events."""
    from osrlib.crawl.session import _take_out_needed

    item_ids = _take_out_needed(session, member, needed)
    if not item_ids:
        return []
    drop = DropItems(character_id=_control._member_id(member), item_ids=item_ids)
    return _items._apply_drop(session, member, drop, to_pile=True, keeps_rest=True)


_HANDLERS = {
    Rejoin: _handle_rejoin,
    CarryOn: _handle_carry_on,
}

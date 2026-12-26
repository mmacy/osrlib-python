"""Bring back characters who stayed behind in a town, with what the time away did to them.

`Rejoin` brings one back to a party in town. After the last member has fallen, `CarryOn` makes the characters who are
away the party. `LeaveBehind`, in `_lifecycle`, is how they come to be away, and `PartyState.away` holds them.

Nothing happens to a character while they're away, because the clock moves only where the party is, and a command that
moves it draws and reports the same whoever is away. So their days are made up when they come back, by
`_spend_time_away`.
"""

from collections.abc import Sequence

from osrlib.core.character import Character
from osrlib.core.clock import ROUNDS_PER_DAY, ROUNDS_PER_TURN, GameClock, TimeUnit
from osrlib.core.combat import _healing_blocked, natural_healing
from osrlib.core.effects import EFFECTS_STREAM, Condition, EffectsLedger, has_condition
from osrlib.core.events import DeathEvent, EffectExpiredEvent, Event
from osrlib.core.monsters import IdAllocator
from osrlib.core.rng import RngStream
from osrlib.core.validation import Rejection
from osrlib.crawl import _arrival, _control, _items
from osrlib.crawl._companions import _member_added
from osrlib.crawl._expeditions import _fallen_refusal
from osrlib.crawl._lifecycle import _player_characters_full
from osrlib.crawl._magic_items import _release_instance_effects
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
from osrlib.crawl.states import DeathRecord, MemberRecord, PartyState

_MOST_REST_DAYS = 3_650
"""The most days of rest a return counts, ten years. Even with mummy rot, that's hundreds of hit points, and it bounds
the work for a save whose clock is far ahead."""


# ---------------------------------------------------------------------------- the time away


def _spend_time_away(session, record: MemberRecord, stream: RngStream, allocator: IdAllocator) -> list[Event]:
    """Bring a record up to the party's clock, in place, and return what happened to the character meanwhile.

    The character rests in town, one day at a time, as `Rest` does a day: the effects on them run for the day, and then
    `natural_healing` heals someone who is neither dead nor stone. The rolls stop at full hit points. Each effect ends
    on the round it was due, so a slow poison kills on that round, and the death record says so. An effect on a statue
    waits, as it does in the party.

    Someone who stands at the end has also shaken off fatigue after a turn of rest and exhaustion after three, has
    eaten and drunk if a new day began, because nobody goes short in town, and has slept if a full day passed. They eat
    none of their own rations.
    """
    from osrlib.crawl.session import _with_expiry_notices

    character = record.character
    member_id = _control._member_id(character)
    clock = GameClock(rounds=record.left_round)
    ledger = EffectsLedger(effects=record.effects)
    registry = {member_id: character}
    away_rounds = session.clock.rounds - record.left_round
    was_dead = has_condition(character, Condition.DEAD)
    events: list[Event] = []

    def pass_rounds(rounds: int) -> None:
        running = list(ledger.effects)
        passed = ledger.advance(clock, rounds, TimeUnit.ROUND, registry, stream=stream, allocator=allocator)
        events.extend(_with_expiry_notices(session, passed, running, {member_id}))

    days = away_rounds // ROUNDS_PER_DAY
    for _ in range(min(days, _MOST_REST_DAYS)):
        if has_condition(character, Condition.DEAD) or character.current_hp >= character.max_hp:
            break
        pass_rounds(ROUNDS_PER_DAY)
        if _stands(character) and not _healing_blocked(character, "natural"):
            events.extend(natural_healing(character, stream, ledger=ledger))
    pass_rounds(session.clock.rounds - clock.rounds)

    if _stands(character):
        turns = away_rounds // ROUNDS_PER_TURN
        fed = session.clock.days > record.left_round // ROUNDS_PER_DAY
        for effect in list(ledger.effects):
            kind = effect.definition.kind
            if (
                (kind == FATIGUE_KIND and turns >= 1)
                or (kind == EXHAUSTED_KIND and turns + effect.state.get("rest_turns", 0) >= _EXHAUSTION_REST_TURNS)
                or (kind == DEPRIVATION_KIND and fed)
            ):
                events.extend(ledger.release(effect.effect_id, registry))
        if fed:
            record.deprivation = None
        if days:
            record.last_prepared_sleep = None
    elif has_condition(character, Condition.DEAD) and not was_dead:
        record.death_record = _death_while_away(events, member_id)
    record.effects = ledger.effects
    return events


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


def _would_stand(session, records: Sequence[MemberRecord]) -> list[str]:
    """Return which of these characters would stand if they came back together now.

    A slow poison can kill someone who walked away from the party, so this spends their time on copies, with a copy of
    the stream they would draw from. It changes nothing, creates no stream, and makes none of the session's draws.
    """
    position = session.streams.export_states().get(EFFECTS_STREAM)
    if position is None:
        stream = RngStream.from_seed_material(session.streams.master_seed, EFFECTS_STREAM)
    else:
        stream = RngStream.restore(position)
    allocator = session.allocator.model_copy(deep=True)
    standing: list[str] = []
    for record in records:
        trial = record.model_copy(deep=True)
        _spend_time_away(session, trial, stream, allocator)
        if _stands(trial.character):
            standing.append(_control._member_id(trial.character))
    return standing


# ---------------------------------------------------------------------------- coming back


def _return_rejections(session, character_ids: Sequence[str]) -> list[Rejection]:
    """Why these characters can't come back together, whoever is in the party, or an empty list.

    A retainer comes back to the employer they worked for, so while the employer is away too, they come back together
    or the employer comes first.
    """
    away = {record.character.id: record for record in session.party_state.away}
    for character_id in character_ids:
        if character_id not in away:
            return [Rejection(code="party.rejoin.not_away", params={"character": character_id})]
    for character_id in character_ids:
        terms = away[character_id].retainer
        if terms is not None and terms.employer_id in away and terms.employer_id not in character_ids:
            params = {"character": character_id, "employer": terms.employer_id}
            return [Rejection(code="party.rejoin.employer_away", params=params)]
    return []


def _take_records(state: PartyState, character_ids: Sequence[str]) -> list[MemberRecord]:
    """Take the records of these characters off the away list, in the order they're named."""
    away = {record.character.id: record for record in state.away}
    state.away = [record for record in state.away if record.character.id not in character_ids]
    return [away[character_id] for character_id in character_ids]


def _restore(session, records: Sequence[MemberRecord]) -> None:
    """Give the party's state back what it had on these members, who are in the party again.

    A retainer works for the same employer on the same terms, with the same debt, while the employer is a player
    character in the party. When the employer is gone for good, the terms and the debt went with them, and the
    retainer comes back as a player character. A companion whose controller is gone passes to another.
    """
    from osrlib.crawl.session import _count_as_brought

    party: Party = session.party
    state: PartyState = session.party_state
    # The rules for records look at the whole party, so nobody can be named as an employer who is about to get one.
    with_terms = {record.character.id for record in records if record.retainer or record.companion}
    for record in records:
        terms, companion = record.retainer, record.companion
        if companion is not None:
            _put_companion(party, companion.model_copy(update={"controller_id": None}))
        elif terms is not None and terms.employer_id not in with_terms and _employs(party, terms.employer_id):
            _put_retainer(party, terms)
    for record in records:
        companion = record.companion
        if companion is None or companion.controller_id is None:
            continue
        controller_id: str | None = companion.controller_id
        if controller_id in with_terms or not _employs(party, companion.controller_id):
            controller_id = _control._companion_controller(session)
        _put_companion(party, companion.model_copy(update={"controller_id": controller_id}))
    for record in records:
        member_id = _control._member_id(record.character)
        state.ledger.effects = [*state.ledger.effects, *record.effects]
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
        _count_as_brought(session, record.character)


def _employs(party: Party, character_id: str) -> bool:
    """Whether a character can have a retainer or a companion: a player character in the party, whatever their state."""
    return _control._is_member(party, character_id) and party.kind_of(character_id) is MemberKind.PLAYER_CHARACTER


def _handle_rejoin(session, command: Rejoin) -> tuple[list[Rejection], list[Event]]:
    if (fallen := _fallen_refusal(session)) is not None:
        return [fallen], []
    rejections = _return_rejections(session, (command.character_id,))
    if rejections:
        return rejections, []
    record = next(found for found in session.party_state.away if found.character.id == command.character_id)
    employed = record.retainer is not None and _employs(session.party, record.retainer.employer_id)
    counts = not (employed or record.companion or has_condition(record.character, Condition.DEAD))
    full = (_player_characters_full(session) if counts else None) or _party_full(session)
    if full is not None:
        return [full], []
    _take_records(session.party_state, (command.character_id,))
    passed = _spend_time_away(session, record, session.streams.get(EFFECTS_STREAM), session.allocator)
    session.party.members = [*session.party.members, record.character]
    _restore(session, [record])
    return [], [_member_added(session, record.character), *passed]


# ---------------------------------------------------------------------------- when only those away are left


def _handle_carry_on(session, command: CarryOn) -> tuple[list[Rejection], list[Event]]:
    """Make the named characters the party.

    The characters who fell and the ones who come back are members together for a moment inside this, because a party is
    never empty and an item is handed from one member to another. The events are in the order of the change: the fallen
    leave, the others come back, and the first of them who stands takes what an adventure still needs.
    """
    from osrlib.crawl.session import _end_expedition, _pass_on_needed, _remove_one_member

    state: PartyState = session.party_state
    if not state.fallen:
        return [Rejection(code="party.carry_on.not_fallen")], []
    rejections = _return_rejections(session, command.character_ids)
    if rejections:
        return rejections, []
    away = {record.character.id: record for record in state.away}
    if not _would_stand(session, [away[character_id] for character_id in command.character_ids]):
        return [Rejection(code="party.carry_on.nobody_stands", params={"characters": command.character_ids})], []

    records = _take_records(state, command.character_ids)
    stream = session.streams.get(EFFECTS_STREAM)
    passed = [_spend_time_away(session, record, stream, session.allocator) for record in records]
    fallen: list[Character] = list(session.party.members)
    session.party.members = [*fallen, *(record.character for record in records)]

    events: list[Event] = []
    handed_over: list[Event] = []
    if session.dungeon_state.location.kind == "dungeon":
        for member in fallen:
            events.extend(_drop_needed(session, member))
        # Nobody is there to see the doors swing shut.
        _arrival._leave_for_town(session.dungeon_state)
    else:
        recipient = next(record.character for record in records if _stands(record.character))
        for member in fallen:
            handed_over.extend(_pass_on_needed(session, member, recipient))
    # Everyone's record goes before anyone does, because an employer can't leave a retainer in the party.
    for member in fallen:
        _drop_record(session.party, _control._member_id(member))
    for member in fallen:
        events.extend(
            _remove_one_member(session, member, None, removed_with=None, reason=MemberLeaveReason.LEFT_BEHIND)
        )
    _restore(session, records)
    for record, during in zip(records, passed, strict=True):
        events.extend((_member_added(session, record.character), *during))
    state.fallen = []
    _end_expedition(session)
    # The turns without rest were the turns of the characters who fell.
    session.turns_since_rest = 0
    return [], [*events, *handed_over]


def _drop_needed(session, member: Character) -> list[Event]:
    """Put what `member` carries that an adventure depends on in a pile where the party lies, and return the events."""
    from osrlib.crawl.session import _take_out_needed

    item_ids = _take_out_needed(session, member)
    if not item_ids:
        return []
    events: list[Event] = []
    for item_id in item_ids:
        magic = member.inventory.magic_item(item_id)
        if magic is not None:
            events.extend(_release_instance_effects(session, magic))
    drop = DropItems(character_id=_control._member_id(member), item_ids=item_ids)
    return [*events, *_items._apply_drop(session, member, drop, to_pile=True)]


_HANDLERS = {
    Rejoin: _handle_rejoin,
    CarryOn: _handle_carry_on,
}

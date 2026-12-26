"""Bring back characters who stayed behind in a town, with what the time away did to them.

`Rejoin` brings one back to a party in town. After the last member has fallen, `CarryOn` makes the characters who are
away the party. `LeaveBehind`, in `_lifecycle`, is how they come to be away, and `PartyState.away` holds them.

Nothing happens to a character while they're away, because the clock moves only where the party is, and a command that
moves it draws and reports the same whoever is away. So their days are made up when they come back, by
`_spend_time_away`.
"""

import re
from collections.abc import Collection, Mapping, Sequence

from osrlib.core.character import Character
from osrlib.core.clock import ROUNDS_PER_DAY, ROUNDS_PER_TURN, GameClock, TimeUnit
from osrlib.core.combat import _healing_blocked, natural_healing
from osrlib.core.effects import EFFECTS_STREAM, ActiveEffect, Condition, EffectsLedger, has_condition
from osrlib.core.events import DamageDealtEvent, DeathEvent, EffectExpiredEvent, Event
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
    `natural_healing` heals someone who is neither dead nor stone. Nobody rolls at full hit points. Each effect ends on
    the round it was due, so a slow poison kills on that round, and the death record says so. When an effect hurts them
    as it ends, or they stop being stone, the days of rest count from that round. An effect on a statue waits, as it
    does in the party.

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

    def pass_rounds(rounds: int) -> list[Event]:
        running = list(ledger.effects)
        passed = ledger.advance(clock, rounds, TimeUnit.ROUND, registry, stream=stream, allocator=allocator)
        events.extend(_with_expiry_notices(session, passed, running, {member_id}))
        return passed

    now = session.clock.rounds
    rested_from, rests = clock.rounds, 0
    # Each pass ends a day of rest or an effect, so the passes are as few as the days that count and the effects.
    while clock.rounds < now and not has_condition(character, Condition.DEAD):
        resting = _stands(character) and character.current_hp < character.max_hp and rests < _MOST_REST_DAYS
        stop = _next_ending(ledger, registry, clock.rounds, now)
        if resting:
            stop = min(stop, rested_from + ROUNDS_PER_DAY)
        passed = pass_rounds(stop - clock.rounds)
        if not resting or any(isinstance(event, DamageDealtEvent) and event.amount for event in passed):
            rested_from = stop
        elif stop == rested_from + ROUNDS_PER_DAY:
            if _stands(character) and not _healing_blocked(character, "natural"):
                events.extend(natural_healing(character, stream, ledger=ledger))
            rested_from, rests = stop, rests + 1
    pass_rounds(now - clock.rounds)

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
    """Return which of these characters would be a player character who stands, if they alone were the party now.

    That's what a party needs to go on, as `_player_character_stands` has it: a retainer whose employer is among them,
    or a companion, can't lead it. A slow poison can kill someone who walked away from the party, so this spends their
    time on copies, with a copy of the stream they would draw from. It changes nothing, creates no stream, and makes
    none of the session's draws.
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
    """Give the party's state back what it had on these members, who are in the party again.

    A retainer works for the same employer on the same terms, with the same debt, while the employer is a player
    character in the party. When the employer is gone for good, the terms and the debt went with them, and the
    retainer comes back as a player character. A companion whose controller is gone passes to another.
    """
    from osrlib.crawl.session import _count_as_brought

    party: Party = session.party
    state: PartyState = session.party_state
    # The rules for records look at the whole party, so nobody can be named as an employer who is about to get one.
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
    theirs = [effect for record in records for effect in record.effects]
    state.ledger.effects = sorted([*state.ledger.effects, *theirs], key=_attachment)


def _attachment(effect: ActiveEffect) -> int:
    """Where an effect belongs among the others: the number in its id, because the ids count up as effects attach.

    Effects that end on one round are resolved in the ledger's order, so somebody who leaves and comes back mustn't
    change it.
    """
    numbered = re.fullmatch(r"effect-([0-9]{4,13})", effect.effect_id)
    return int(numbered[1]) if numbered else 0


def _handle_rejoin(session, command: Rejoin) -> tuple[list[Rejection], list[Event]]:
    if (fallen := _fallen_refusal(session)) is not None:
        return [fallen], []
    rejections = _return_rejections(session, (command.character_id,))
    if rejections:
        return rejections, []
    record = next(found for found in session.party_state.away if found.character.id == command.character_id)
    kind = _kind_on_return(record, _player_character_ids(session.party))
    counts = kind is MemberKind.PLAYER_CHARACTER and not has_condition(record.character, Condition.DEAD)
    full = (_player_characters_full(session) if counts else None) or _party_full(session)
    if full is not None:
        return [full], []
    _take_records(session.party_state, (command.character_id,))
    passed = _spend_time_away(session, record, session.streams.get(EFFECTS_STREAM), session.allocator)
    session.party.members = [*session.party.members, record.character]
    _restore(session, [record])
    return [], [_member_added(session, record.character, returned=True), *passed]


# ---------------------------------------------------------------------------- when only those away are left


def _handle_carry_on(session, command: CarryOn) -> tuple[list[Rejection], list[Event]]:
    """Make the named characters the party.

    The characters who fell and the ones who come back are members together for a moment inside this, because a party is
    never empty and an item is handed from one member to another. The events are in the order of the change: the fallen
    leave, the others come back, and the first player character of them who stands takes what an adventure still needs.
    """
    from osrlib.crawl.session import _depart, _end_expedition, _pass_on_needed, _still_needed_ids

    state: PartyState = session.party_state
    if not state.fallen:
        return [Rejection(code="party.carry_on.not_fallen")], []
    rejections = _return_rejections(session, command.character_ids)
    if rejections:
        return rejections, []
    away = {record.character.id: record for record in state.away}
    able = _who_can_carry_on(session, [away[character_id] for character_id in command.character_ids])
    if not able:
        return [Rejection(code="party.carry_on.nobody_stands", params={"characters": command.character_ids})], []

    records = _take_records(state, command.character_ids)
    stream = session.streams.get(EFFECTS_STREAM)
    passed = [_spend_time_away(session, record, stream, session.allocator) for record in records]
    fallen: list[Character] = list(session.party.members)
    session.party.members = [*fallen, *(record.character for record in records)]

    events: list[Event] = []
    handed_over: list[Event] = []
    # As for a hand-off, an adventure that's won needs nothing more.
    unfinished = session.adventure_state.won_round is None
    needed = _still_needed_ids(session) if unfinished else set().union(*state.needed.values())
    if session.dungeon_state.location.kind == "dungeon":
        for member in fallen:
            events.extend(_drop_needed(session, member, needed))
        # Nobody is there to see the doors swing shut.
        _arrival._leave_for_town(session.dungeon_state)
    else:
        recipient = session.party.member(able[0])
        for member in fallen:
            handed_over.extend(_pass_on_needed(session, member, recipient, needed))
    # Everyone's record goes before anyone does, because an employer can't leave a retainer in the party.
    for member in fallen:
        _drop_record(session.party, _control._member_id(member))
    for member in fallen:
        events.extend(_depart(session, member, reason=MemberLeaveReason.LEFT_BEHIND))
    _restore(session, records)
    for record, during in zip(records, passed, strict=True):
        events.extend((_member_added(session, record.character, returned=True), *during))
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

"""The handlers of the hiring commands, and the checks they share with the player view.

The player view imports the checks, and the session module imports the view, so this module imports nothing from
the session module at its top: the two handlers that need its helpers import them when they run.
"""

from osrlib.core.abilities import AbilityScore
from osrlib.core.character import Character
from osrlib.core.clock import TURNS_PER_DAY
from osrlib.core.dice import roll
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import Event
from osrlib.core.items import ArmourTemplate, ItemInstance, WeaponTemplate, equip, validate_equip
from osrlib.core.npc import generate_npc_adventurer, roll_npc_class_and_level
from osrlib.core.retainers import HIRING_STREAM, HiringReaction, roll_hiring_reaction, starting_loyalty
from osrlib.core.rng import RngStream
from osrlib.core.validation import Rejection
from osrlib.crawl._party_members import _grant_mundane, _member_able
from osrlib.crawl._town import _purse_payable_gp, _temple_funds_gp
from osrlib.crawl.commands import OfferRetainer, SeekRetainers, SetHiringIllWill, SetReputation
from osrlib.crawl.events import (
    ApplicantFound,
    ApplicantsFoundEvent,
    IllWillChangedEvent,
    LoyaltyChangedEvent,
    MemberAddedEvent,
    OfferAnsweredEvent,
    RetainerHiredEvent,
)
from osrlib.crawl.hiring import Applicant, HiringState, _set_reputation
from osrlib.crawl.party import MemberKind, RetainerRecord, _put_retainer

_WAGE_CP_PER_LEVEL = 100
"""The daily fee an applicant asks for each of their levels, in copper pieces: the OSE SRD's example of a standard
rate, "a fee of 1gp per day", for a 1st-level retainer. Scaling it by level is osrlib's ruling, from the SRD's "More
experienced retainers will want a higher rate of pay"."""

_TREASURE_SHARE_PCT = 50
"""The share of treasure an applicant asks: the "half share of treasure" of the SRD's standard rate."""

_DEFAULT_APPLICANTS_DICE = "1d4-1"
"""The dice a search rolls for the number of applicants in a town that sets none. The number is osrlib's."""

_NAMES = (
    "Aldith",
    "Berold",
    "Cenric",
    "Dagny",
    "Edda",
    "Fenn",
    "Gisela",
    "Halvar",
    "Ilsa",
    "Jorund",
    "Kestrel",
    "Leofric",
    "Maren",
    "Nessa",
    "Odo",
    "Petra",
    "Quill",
    "Rurik",
    "Sunniva",
    "Tobin",
    "Una",
    "Varek",
    "Wenna",
    "Yorick",
    "Zella",
    "Alaric",
    "Brisa",
    "Corin",
    "Dunstan",
    "Elska",
    "Garrick",
    "Hedda",
    "Ivo",
    "Jessamy",
    "Kell",
    "Lysa",
    "Morcant",
    "Nils",
    "Oswin",
    "Runa",
)
"""The names a rolled applicant can have. The list is osrlib's: the SRD has no table of names. A search gives each
applicant a name nobody in the party or among the applicants has, so two people for hire can be told apart."""


# ---------------------------------------------------------------------------- seeking


def _applicants_dice(session) -> str:
    retainers = session.adventure.town.retainers
    return _DEFAULT_APPLICANTS_DICE if retainers is None else retainers.applicants_dice


def _search_fee_gp(session) -> int:
    """What the session's town charges for a search for retainers, in gold pieces: the town's fee, or nothing."""
    retainers = session.adventure.town.retainers
    return 0 if retainers is None else retainers.search_fee_gp


def _seek_rejections(session) -> list[Rejection]:
    """Why the session would refuse a `SeekRetainers` in town now, or an empty list.

    The handler and the player view's `town_seek_retainers_rejections` both ask this, so they can't disagree. The
    one refusal is a fee the party's purses can't pay, by the funds test a temple fee gets. The check reads state
    and takes no draw.
    """
    fee = _search_fee_gp(session)
    if _temple_funds_gp(session) < fee:
        return [Rejection(code="items.purchase.insufficient_funds", params={"cost_gp": fee})]
    return []


def _fee_payers(session, fee_gp: int) -> list[tuple[Character, int]]:
    """Plan which purses pay a search fee: each member's whole gold pieces in marching order, until it's paid.

    It's the plan a temple fee gets, without a patient to charge first: the dead pay too, and a purse keeps any
    value below a gold piece. Call it only once `_temple_funds_gp` covers the fee.
    """
    plan: list[tuple[Character, int]] = []
    outstanding = fee_gp
    for member in session.party.members:
        if outstanding <= 0:
            break
        share = min(outstanding, _purse_payable_gp(member))
        if share > 0:
            plan.append((member, share))
            outstanding -= share
    return plan


def _level_cap(session) -> int:
    """The highest level a rolled applicant can have: the highest level among the living player characters.

    A character hires only an applicant of their own level or lower, so the cap keeps every rolled applicant within
    reach of somebody. With no living player character, nobody can hire, and the cap is 1.
    """
    party = session.party
    levels = [
        member.level
        for member in party.members
        if party.kind_of(member.id) is MemberKind.PLAYER_CHARACTER and not has_condition(member, Condition.DEAD)
    ]
    return max(levels, default=1)


def _free_name(taken: set[str], fallback: str, stream: RngStream) -> str:
    """Draw a name from `_NAMES` that nobody in `taken` has, or return `fallback` when every name is taken.

    The draw is one `randbelow` over the names still free, in the list's order. No draw is made when none is free.
    """
    free = [name for name in _NAMES if name not in taken]
    if not free:
        return fallback
    return free[stream.randbelow(len(free))]


def _next_applicant_id(session) -> str:
    """Allocate the next `applicant-NNNN` id that nobody for hire has.

    The allocator counts up and never repeats, so the loop runs once in a session that osrlib wrote. It guards a
    loaded save whose counter is behind its applicants.
    """
    taken = {applicant.id for applicant in session.hiring.applicants}
    applicant_id = session.allocator.allocate("applicant")
    while applicant_id in taken:
        applicant_id = session.allocator.allocate("applicant")
    return applicant_id


def _candidate_applicant(session, candidate, stream: RngStream) -> Applicant:
    """Build the applicant for a named candidate of the town, with the gear and the asking terms the adventure states.

    `validate_adventure` and the session's own check of a loaded adventure have vouched for the class, the level,
    and every item id, so nothing here raises for a candidate the session holds.
    """
    character = generate_npc_adventurer(
        candidate.class_id, candidate.level, stream=stream, name=candidate.name, kit=candidate.item_ids is None
    )
    if candidate.item_ids is not None:
        equipment = session.effective_equipment
        listed = list(dict.fromkeys(candidate.item_ids))
        for item_id in candidate.item_ids:
            template = equipment.get(item_id)
            _grant_mundane(character, template, getattr(template, "lot_size", 1))
        definition = character.definition
        for item_id in listed:
            instance = next(
                (
                    held
                    for held in character.inventory.items
                    if isinstance(held, ItemInstance) and held.template.id == item_id
                ),
                None,
            )
            if instance is None or not isinstance(instance.template, ArmourTemplate | WeaponTemplate):
                continue
            if not validate_equip(definition, instance, character.inventory):
                equip(character.inventory, definition, instance)
    wage = _WAGE_CP_PER_LEVEL * candidate.level if candidate.wage_cp_per_day is None else candidate.wage_cp_per_day
    share = _TREASURE_SHARE_PCT if candidate.treasure_share_pct is None else candidate.treasure_share_pct
    return Applicant(
        id=_next_applicant_id(session),
        character=character,
        wage_cp_per_day=wage,
        treasure_share_pct=share,
        candidate_id=candidate.id,
    )


def _rolled_applicant(session, cap: int, taken: set[str], stream: RngStream) -> Applicant:
    """Roll one applicant: a class and a level on the SRD's table, a name, and then the character.

    The draws come from `stream` in that order. The level is the Basic column's, lowered to `cap`.
    """
    rolled = roll_npc_class_and_level("basic", stream=stream)
    level = min(rolled.level, cap)
    applicant_id = _next_applicant_id(session)
    name = _free_name(taken, f"Applicant {int(applicant_id.rsplit('-', 1)[1])}", stream)
    taken.add(name)
    character = generate_npc_adventurer(rolled.class_id, level, stream=stream, name=name)
    return Applicant(
        id=applicant_id,
        character=character,
        wage_cp_per_day=_WAGE_CP_PER_LEVEL * level,
        treasure_share_pct=_TREASURE_SHARE_PCT,
    )


def _found(applicant: Applicant) -> ApplicantFound:
    return ApplicantFound(
        applicant_id=applicant.id,
        name=applicant.character.name,
        class_id=applicant.character.class_id,
        level=applicant.character.level,
        wage_cp_per_day=applicant.wage_cp_per_day,
        treasure_share_pct=applicant.treasure_share_pct,
    )


def _handle_seek_retainers(session, command: SeekRetainers) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl.session import _member_id

    rejections = _seek_rejections(session)
    if rejections:
        return rejections, []
    state: HiringState = session.hiring
    fee = _search_fee_gp(session)
    payers = _fee_payers(session, fee)
    for payer, share in payers:
        payer.inventory.purse.spend(share)
    events, _ = session.advance_turns(TURNS_PER_DAY)
    # The hiring stream comes into being here, after the last refusal, so a refused search leaves no trace of it.
    stream = session.streams.get(HIRING_STREAM)
    staying = [applicant for applicant in state.applicants if applicant.candidate_id is not None]
    here = {applicant.candidate_id for applicant in staying}
    retainers = session.adventure.town.retainers
    arrived: list[Applicant] = []
    for candidate in () if retainers is None else retainers.candidates:
        if candidate.id in here or candidate.id in state.departed_candidates:
            continue
        arrived.append(_candidate_applicant(session, candidate, stream))
    count = max(0, roll(_applicants_dice(session), stream).total)
    cap = _level_cap(session)
    taken = {member.name for member in session.party.members}
    taken.update(applicant.character.name for applicant in (*staying, *arrived))
    rolled = [_rolled_applicant(session, cap, taken, stream) for _ in range(count)]
    # The named candidates keep the adventure's order, whenever each one arrived.
    order = [] if retainers is None else [candidate.id for candidate in retainers.candidates]
    named = sorted(
        (*staying, *arrived),
        key=lambda applicant: order.index(applicant.candidate_id) if applicant.candidate_id in order else len(order),
    )
    state.applicants = [*named, *rolled]
    events.append(
        ApplicantsFoundEvent(
            applicants=tuple(_found(applicant) for applicant in state.applicants),
            new_applicant_ids=tuple(applicant.id for applicant in (*arrived, *rolled)),
            fee_gp=fee,
            payers=tuple(_member_id(payer) for payer, _ in payers),
            payments_gp=tuple(share for _, share in payers),
        )
    )
    return [], events


# ---------------------------------------------------------------------------- offering


def _term_modifier(offered: int, asked: int, generous: int) -> int:
    """Score one term of an offer: -1 below what the applicant asks, 1 at `generous` or more, and 0 between.

    An offer has to better what was asked to count as generous, so an applicant who asks a full share isn't
    flattered by one.
    """
    if offered < asked:
        return -1
    if offered > asked and offered >= generous:
        return 1
    return 0


def _offer_modifier(applicant: Applicant, wage_cp_per_day: int, treasure_share_pct: int) -> int:
    """The modifier the terms of an offer give the hiring roll, from -2 to 2: the sum of the two terms' scores.

    The wage scores -1 below what the applicant asks, 0 at it, and 1 at twice as much. The share of treasure scores
    -1 below what the applicant asks, 0 at it, and 1 at a full share.
    """
    wage = _term_modifier(wage_cp_per_day, applicant.wage_cp_per_day, 2 * applicant.wage_cp_per_day)
    share = _term_modifier(treasure_share_pct, applicant.treasure_share_pct, 100)
    return wage + share


def _offer_check(session, character_id: str, applicant_id: str) -> tuple[Character | None, Applicant | None, list]:
    """Return the employer and the applicant an offer names, or the reason the session refuses the offer.

    `OfferRetainer` and the player view's `town_offer_rejections` both ask this, so they can't disagree. The terms
    of the offer play no part: any wage and any share the command can state is an offer the applicant answers. The
    checks, in order:

    1. `_member_able` for the employer: an id that names no member, or a member who can't act.
    2. `town.hiring.employer_not_player_character` for a retainer or a companion.
    3. `town.hiring.unknown_applicant` for an id that names nobody for hire.
    4. `town.hiring.offer_already_refused` for an applicant who has refused this character.
    5. `town.hiring.retainer_limit_reached` for a character with as many living retainers as their Charisma allows.
    6. `town.hiring.applicant_level_too_high` for an applicant of a higher level than the character.

    The check reads state and takes no draw.
    """
    member, rejections = _member_able(session, character_id)
    if rejections:
        return None, None, rejections
    party = session.party
    kind = party.kind_of(character_id)
    if kind is not MemberKind.PLAYER_CHARACTER:
        refusal = Rejection(
            code="town.hiring.employer_not_player_character", params={"character": character_id, "kind": kind.value}
        )
        return None, None, [refusal]
    applicant = session.hiring.applicant(applicant_id)
    if applicant is None:
        return None, None, [Rejection(code="town.hiring.unknown_applicant", params={"applicant": applicant_id})]
    if character_id in applicant.refused:
        refusal = Rejection(
            code="town.hiring.offer_already_refused", params={"character": character_id, "applicant": applicant_id}
        )
        return None, None, [refusal]
    limit = party.retainer_limit(character_id)
    if len(party.living_retainers_of(character_id)) >= limit:
        refusal = Rejection(
            code="town.hiring.retainer_limit_reached", params={"character": character_id, "limit": limit}
        )
        return None, None, [refusal]
    if applicant.character.level > member.level:
        refusal = Rejection(
            code="town.hiring.applicant_level_too_high",
            params={
                "character": character_id,
                "applicant": applicant_id,
                "level": member.level,
                "applicant_level": applicant.character.level,
            },
        )
        return None, None, [refusal]
    return member, applicant, []


def _leave_town(state: HiringState, applicant: Applicant) -> None:
    """Take an applicant out of the pool for good: one who was hired, or who left with ill will."""
    state.applicants = [other for other in state.applicants if other is not applicant]
    if applicant.candidate_id is not None and applicant.candidate_id not in state.departed_candidates:
        state.departed_candidates.append(applicant.candidate_id)


def _handle_offer_retainer(session, command: OfferRetainer) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl.session import _join_party, _member_id

    member, applicant, rejections = _offer_check(session, command.character_id, command.applicant_id)
    if member is None or applicant is None:
        return rejections, []
    state: HiringState = session.hiring
    employer_id = command.character_id
    # The hiring stream comes into being here, after the last refusal, so a refused offer leaves no trace of it.
    answer = roll_hiring_reaction(
        employer_id,
        applicant.id,
        charisma_modifier=member.npc_reaction_modifier,
        offer_modifier=_offer_modifier(applicant, command.wage_cp_per_day, command.treasure_share_pct),
        reputation_modifier=state.reputation_of(employer_id),
        ill_will_modifier=-1 if state.ill_will else 0,
        stream=session.streams.get(HIRING_STREAM),
    )
    events: list[Event] = list(answer.events)
    answered = OfferAnsweredEvent(
        code=_ANSWER_CODES[answer.result],
        character_id=employer_id,
        applicant_id=applicant.id,
        name=applicant.character.name,
        wage_cp_per_day=command.wage_cp_per_day,
        treasure_share_pct=command.treasure_share_pct,
    )
    if answer.result is HiringReaction.REFUSED:
        turned_down = applicant.model_copy(update={"refused": (*applicant.refused, employer_id)})
        state.applicants = [turned_down if other is applicant else other for other in state.applicants]
        return [], [*events, answered]
    _leave_town(state, applicant)
    if answer.result is HiringReaction.ILL_WILL:
        events.append(answered)
        if not state.ill_will:
            state.ill_will = True
            events.append(IllWillChangedEvent(ill_will=True))
        return [], events
    hired = _join_party(session, applicant.character)
    hired_id = _member_id(hired)
    record = RetainerRecord(
        member_id=hired_id,
        employer_id=employer_id,
        controller_id=employer_id,
        loyalty=starting_loyalty(member.scores[AbilityScore.CHA], answer.loyalty_modifier),
        wage_cp_per_day=command.wage_cp_per_day,
        treasure_share_pct=command.treasure_share_pct,
        xp_share_pct=session.ruleset.retainer_xp_pct,
    )
    _put_retainer(session.party, record)
    events.extend(
        [
            answered.model_copy(update={"member_id": hired_id}),
            MemberAddedEvent(
                character_id=hired_id,
                name=hired.name,
                class_id=hired.class_id,
                level=hired.level,
                kind=MemberKind.RETAINER,
                controller_id=employer_id,
            ),
            RetainerHiredEvent(
                character_id=hired_id,
                employer_id=employer_id,
                wage_cp_per_day=record.wage_cp_per_day,
                treasure_share_pct=record.treasure_share_pct,
                xp_share_pct=record.xp_share_pct,
            ),
            LoyaltyChangedEvent(character_id=hired_id, loyalty=record.loyalty),
        ]
    )
    return [], events


_ANSWER_CODES = {
    HiringReaction.ACCEPTED: "town.hiring.offer_accepted",
    HiringReaction.REFUSED: "town.hiring.offer_refused",
    HiringReaction.ILL_WILL: "town.hiring.offer_ill_will",
}
"""The message code of an `OfferAnsweredEvent` for each answer the hiring roll returns."""


# ---------------------------------------------------------------------------- the referee's rulings


def _handle_set_reputation(session, command: SetReputation) -> tuple[list[Rejection], list[Event]]:
    if not any(member.id == command.character_id for member in session.party.members):
        return [Rejection(code="session.command.unknown_member", params={"character": command.character_id})], []
    events = _set_reputation(session, command.character_id, command.reputation)
    if not events:
        return [Rejection(code="party.reputation.unchanged", params={"character": command.character_id})], []
    return [], events


def _handle_set_hiring_ill_will(session, command: SetHiringIllWill) -> tuple[list[Rejection], list[Event]]:
    state: HiringState = session.hiring
    if state.ill_will == command.ill_will:
        return [Rejection(code="town.hiring.ill_will_unchanged", params={})], []
    state.ill_will = command.ill_will
    return [], [IllWillChangedEvent(ill_will=command.ill_will)]


_HANDLERS = {
    SeekRetainers: _handle_seek_retainers,
    OfferRetainer: _handle_offer_retainer,
    SetReputation: _handle_set_reputation,
    SetHiringIllWill: _handle_set_hiring_ill_will,
}

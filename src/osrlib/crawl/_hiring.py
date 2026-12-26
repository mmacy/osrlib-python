"""The handlers of the hiring commands, and the checks they share with the player view.

The player view imports the checks, and the session module imports the view, so this module imports nothing from
the session module at its top: the two handlers that need its helpers import them when they run.
"""

from collections.abc import Collection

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
from osrlib.crawl._journey import _town_key
from osrlib.crawl._names import _qualified_id
from osrlib.crawl._party_members import _grant_mundane, _member_able, _party_full
from osrlib.crawl._town import _paying_members, _purse_payable_gp, _temple_funds_gp
from osrlib.crawl.adventure import RetainerCandidate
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
from osrlib.crawl.hiring import Applicant, MetCandidate, _set_reputation
from osrlib.crawl.party import MemberKind, RetainerRecord, _put_retainer
from osrlib.crawl.states import TownState

_WAGE_CP_PER_LEVEL = 100
"""The daily fee an applicant asks for each of their levels, in copper pieces: the OSE SRD's example of a standard
rate, "a fee of 1gp per day", for a 1st-level retainer. Scaling it by level is osrlib's ruling, from the SRD's "More
experienced retainers will want a higher rate of pay"."""

_NORMAL_HUMAN_WAGE_CP = 50
"""The daily fee a normal human asks, in copper pieces: 5 sp, half the 1st-level rate. The SRD says "those employed
for unskilled tasks will have lower demands", and a normal human is level 0, so the level-scaled rate would ask
nothing. The number is osrlib's ruling. The generous mark for the fee is twice this, 1 gp a day."""


def _asking_wage_cp(level: int) -> int:
    """The daily fee an applicant of `level` asks by default: 1 gp for each level, or 5 sp for a normal human."""
    return _WAGE_CP_PER_LEVEL * level if level else _NORMAL_HUMAN_WAGE_CP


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


def _named_candidates(session, town_id: str | None) -> dict[str, RetainerCandidate]:
    """Return the people a town names for hire in the adventure in play, by the id that the town remembers each by.

    Several adventures on a map can share a town, so what an adventure adds to its home town has the adventure's key in
    its id. Then a Hild who left with one adventure isn't the Hild of another.
    """
    retainers = session._towns[town_id].retainers
    candidates = () if retainers is None else retainers.candidates
    own: set[str] = set()
    placed = session._placed
    if placed is not None and town_id == placed.home_id and session.adventure.town.retainers is not None:
        own = {candidate.id for candidate in session.adventure.town.retainers.candidates}
    key = session.adventure_state.key
    return {(f"@{key}/{candidate.id}" if candidate.id in own else candidate.id): candidate for candidate in candidates}


def _offer_only_the_named(session) -> None:
    """Take the candidates of other adventures off the lists of the map's towns as a game starts, and remember them.

    Each town then offers the people of the adventure in play, whose number validation limits, and the ones its last
    search rolled. It forgets a candidate whom neither the setting nor their own adventure names any more, so it never
    remembers more of them than those documents can name.
    """
    if session._placed is None:
        return
    for town_id in session._placed.towns:
        town = session.setting_state.towns.get(_town_key(session._placed.setting.id, town_id))
        if town is None:
            continue
        named = _named_candidates(session, town_id)
        retainers = session._placed.setting.town(town_id).town.retainers
        known = named.keys() | (set() if retainers is None else {candidate.id for candidate in retainers.candidates})
        staying: list[Applicant] = []
        met = list(town.met_candidates)
        for one in town.applicants:
            if one.candidate_id is None or one.candidate_id in named:
                staying.append(one)
            else:
                met.append(MetCandidate(candidate_id=one.candidate_id, applicant_id=one.id, refused=one.refused))
        key = session.adventure_state.key
        town.applicants = staying
        town.met_candidates = [one for one in met if one.candidate_id in known or _of_another(one.candidate_id, key)]
        town.departed_candidates = [one for one in town.departed_candidates if one in known or _of_another(one, key)]


def _of_another(candidate_id: str, key: str) -> bool:
    """Whether an adventure other than the one with the key names the candidate."""
    parts = _qualified_id(candidate_id)
    return parts is not None and parts[0] != key


def _applicants_dice(session) -> str:
    retainers = session._town.retainers
    return _DEFAULT_APPLICANTS_DICE if retainers is None else retainers.applicants_dice


def _search_fee_gp(session) -> int:
    """What the session's town charges for a search for retainers, in gold pieces: the town's fee, or nothing."""
    retainers = session._town.retainers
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
    """Plan which purses pay a search fee: each paying member's whole gold pieces in marching order, until it's paid.

    It's the plan a temple fee gets, without a patient to charge first: the dead pay too, a purse keeps any value
    below a gold piece, and a companion the referee controls pays nothing, because the players don't see their purse
    (see `_paying_members`). Call it only once `_temple_funds_gp` covers the fee.
    """
    plan: list[tuple[Character, int]] = []
    outstanding = fee_gp
    for member in _paying_members(session):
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
    reach of somebody. With no living player character, nobody can hire, and the cap is 1. The cap is 1 too when
    every living player character is a normal human at level 0: an applicant the session rolls has a class, so
    level 1 is their lowest, and such a party can hire only a normal human the adventure names.
    """
    party = session.party
    levels = [
        member.level
        for member in party.members
        if party.kind_of(member.id) is MemberKind.PLAYER_CHARACTER and not has_condition(member, Condition.DEAD)
    ]
    return max(1, max(levels, default=1))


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
    town: TownState = session._town_state
    taken = {applicant.id for applicant in town.applicants} | {met.applicant_id for met in town.met_candidates}
    applicant_id = session.allocator.allocate("applicant")
    while applicant_id in taken:
        applicant_id = session.allocator.allocate("applicant")
    return applicant_id


def _candidate_applicant(
    session, candidate_id: str, candidate: RetainerCandidate, met: MetCandidate | None, stream: RngStream
) -> Applicant:
    """Build the applicant for a named candidate of the town, with the gear and the asking terms the adventure states.

    One whom the party has `met` before keeps their applicant id and the refusals they gave.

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
    wage = _asking_wage_cp(candidate.level) if candidate.wage_cp_per_day is None else candidate.wage_cp_per_day
    share = _TREASURE_SHARE_PCT if candidate.treasure_share_pct is None else candidate.treasure_share_pct
    return Applicant(
        id=_next_applicant_id(session) if met is None else met.applicant_id,
        character=character,
        wage_cp_per_day=wage,
        treasure_share_pct=share,
        candidate_id=candidate_id,
        refused=() if met is None else met.refused,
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
        wage_cp_per_day=_asking_wage_cp(level),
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
    town: TownState = session._town_state
    fee = _search_fee_gp(session)
    payers = _fee_payers(session, fee)
    for payer, share in payers:
        payer.inventory.purse.spend(share)
    events, _ = session.advance_turns(TURNS_PER_DAY)
    # The hiring stream comes into being here, after the last refusal, so a refused search leaves no trace of it.
    stream = session.streams.get(HIRING_STREAM)
    staying = [applicant for applicant in town.applicants if applicant.candidate_id is not None]
    here = {applicant.candidate_id for applicant in staying} | set(town.departed_candidates)
    candidates = _named_candidates(session, session._town_id)
    met = {one.candidate_id: one for one in town.met_candidates}
    arrived = [
        _candidate_applicant(session, candidate_id, candidate, met.pop(candidate_id, None), stream)
        for candidate_id, candidate in candidates.items()
        if candidate_id not in here
    ]
    if len(met) < len(town.met_candidates):
        town.met_candidates = list(met.values())
    count = max(0, roll(_applicants_dice(session), stream).total)
    cap = _level_cap(session)
    taken = {member.name for member in session.party.members}
    taken.update(applicant.character.name for applicant in (*staying, *arrived))
    rolled = [_rolled_applicant(session, cap, taken, stream) for _ in range(count)]
    # The named candidates keep the adventure's order, whenever each one arrived.
    order: dict[str | None, int] = {candidate_id: place for place, candidate_id in enumerate(candidates)}
    named = sorted((*staying, *arrived), key=lambda applicant: order.get(applicant.candidate_id, len(order)))
    town.applicants = [*named, *rolled]
    events.append(
        ApplicantsFoundEvent(
            applicants=tuple(_found(applicant) for applicant in town.applicants),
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

    The wage scores -1 below what the applicant asks, 0 at it, and 1 at twice as much. Twice nothing is nothing, so
    for an applicant who asks no wage the generous mark is `_WAGE_CP_PER_LEVEL`, the SRD's example of a standard
    rate. The share of treasure scores -1 below what the applicant asks, 0 at it, and 1 at a full share.
    """
    generous_wage = 2 * applicant.wage_cp_per_day if applicant.wage_cp_per_day else _WAGE_CP_PER_LEVEL
    wage = _term_modifier(wage_cp_per_day, applicant.wage_cp_per_day, generous_wage)
    share = _term_modifier(treasure_share_pct, applicant.treasure_share_pct, 100)
    return wage + share


def _employer_check(session, character_id: str) -> tuple[Character | None, list[Rejection]]:
    """Return the member who would make an offer, or the reason the session refuses any offer from them.

    The two checks, in order: `_member_able`, for an id that names no member or a member who can't act, and
    `town.hiring.employer_not_player_character` for a retainer or a companion.
    """
    member, rejections = _member_able(session, character_id)
    if rejections or member is None:
        return None, rejections
    kind = session.party.kind_of(character_id)
    if kind is not MemberKind.PLAYER_CHARACTER:
        refusal = Rejection(
            code="town.hiring.employer_not_player_character", params={"character": character_id, "kind": kind.value}
        )
        return None, [refusal]
    return member, []


def _limit_refusal(session, character_id: str) -> Rejection | None:
    """The refusal of an offer from a character with as many living retainers as their Charisma allows, or `None`."""
    party = session.party
    limit = party.retainer_limit(character_id)
    if len(party.living_retainers_of(character_id)) < limit:
        return None
    return Rejection(code="town.hiring.retainer_limit_reached", params={"character": character_id, "limit": limit})


def _applicant_check(
    character_id: str,
    member: Character,
    applicant: Applicant,
    limit_refusal: Rejection | None,
    full_refusal: Rejection | None,
    refused: Collection[str],
) -> list[Rejection]:
    """Return the reason the session refuses an offer from an employer who can make one to this applicant, or nothing.

    `member` is the member with `character_id`, who has passed `_employer_check`, and `limit_refusal` is their
    `_limit_refusal`, which the caller works out once for the employer however many applicants it asks about.
    `full_refusal` is the party's `_party_full`, the same for every pair, and `refused` has the ids in
    `Applicant.refused`, as a set when the caller asks about many characters. The checks, in order: the applicant has
    refused this character, the character is at their limit, the applicant is of a higher level than the character,
    and the party is full.
    """
    if character_id in refused:
        refusal = Rejection(
            code="town.hiring.offer_already_refused", params={"character": character_id, "applicant": applicant.id}
        )
        return [refusal]
    if limit_refusal is not None:
        return [limit_refusal]
    if applicant.character.level > member.level:
        refusal = Rejection(
            code="town.hiring.applicant_level_too_high",
            params={
                "character": character_id,
                "applicant": applicant.id,
                "level": member.level,
                "applicant_level": applicant.character.level,
            },
        )
        return [refusal]
    return [] if full_refusal is None else [full_refusal]


def _offer_check(session, character_id: str, applicant_id: str) -> tuple[Character | None, Applicant | None, list]:
    """Return the employer and the applicant an offer names, or the reason the session refuses the offer.

    The terms of the offer play no part: any wage and any share the command can state is an offer the applicant
    answers. The checks, in order:

    1. `_member_able` for the employer: an id that names no member, or a member who can't act.
    2. `town.hiring.employer_not_player_character` for a retainer or a companion.
    3. `town.hiring.unknown_applicant` for an id that names nobody for hire.
    4. `town.hiring.offer_already_refused` for an applicant who has refused this character.
    5. `town.hiring.retainer_limit_reached` for a character with as many living retainers as their Charisma allows.
    6. `town.hiring.applicant_level_too_high` for an applicant of a higher level than the character.
    7. `party.full` for a party with `MAX_PARTY_MEMBERS` members, whatever the applicant would have answered.

    The check reads state and takes no draw. `_offer_rejections` asks the same checks in the same order for every
    member and every applicant, so `OfferRetainer` and the player view can't disagree.
    """
    member, rejections = _employer_check(session, character_id)
    if member is None:
        return None, None, rejections
    applicant = next((other for other in session._town_state.applicants if other.id == applicant_id), None)
    if applicant is None:
        return None, None, [Rejection(code="town.hiring.unknown_applicant", params={"applicant": applicant_id})]
    rejections = _applicant_check(
        character_id, member, applicant, _limit_refusal(session, character_id), _party_full(session), applicant.refused
    )
    if rejections:
        return None, None, rejections
    return member, applicant, []


def _offer_rejections(session) -> dict[str, dict[str, tuple[Rejection, ...]]]:
    """The refusal `_offer_check` gives an offer from each member to each applicant, by member id and applicant id.

    It asks about each member once and about each pair once, with no lookup by id, so the work is the number of
    members times the number of applicants.
    """
    applicants = session._town_state.applicants
    full_refusal = _party_full(session)
    pairs = [(applicant, frozenset(applicant.refused)) for applicant in applicants]
    answers: dict[str, dict[str, tuple[Rejection, ...]]] = {}
    for member_id in [member.id for member in session.party.members if member.id is not None]:
        employer, rejections = _employer_check(session, member_id)
        if employer is None:
            refused = tuple(rejections)
            answers[member_id] = {applicant.id: refused for applicant in applicants}
            continue
        limit_refusal = _limit_refusal(session, member_id)
        answers[member_id] = {
            applicant.id: tuple(
                _applicant_check(member_id, employer, applicant, limit_refusal, full_refusal, refused_by)
            )
            for applicant, refused_by in pairs
        }
    return answers


def _leave_town(town: TownState, applicant: Applicant) -> None:
    """Remove a hired or offended applicant and prevent a named candidate from returning."""
    town.applicants = [other for other in town.applicants if other is not applicant]
    if applicant.candidate_id is not None and applicant.candidate_id not in town.departed_candidates:
        town.departed_candidates.append(applicant.candidate_id)


def _handle_offer_retainer(session, command: OfferRetainer) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl.session import _join_party, _member_id

    member, applicant, rejections = _offer_check(session, command.character_id, command.applicant_id)
    if member is None or applicant is None:
        return rejections, []
    town: TownState = session._town_state
    employer_id = command.character_id
    # The hiring stream comes into being here, after the last refusal, so a refused offer leaves no trace of it.
    answer = roll_hiring_reaction(
        employer_id,
        applicant.id,
        charisma_modifier=member.npc_reaction_modifier,
        offer_modifier=_offer_modifier(applicant, command.wage_cp_per_day, command.treasure_share_pct),
        reputation_modifier=session.party_state.reputation.get(employer_id, 0),
        ill_will_modifier=-1 if town.ill_will else 0,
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
        town.applicants = [turned_down if other is applicant else other for other in town.applicants]
        return [], [*events, answered]
    _leave_town(town, applicant)
    if answer.result is HiringReaction.ILL_WILL:
        events.append(answered)
        if not town.ill_will:
            town.ill_will = True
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
    town: TownState = session._town_state
    if town.ill_will == command.ill_will:
        return [Rejection(code="town.hiring.ill_will_unchanged", params={})], []
    town.ill_will = command.ill_will
    return [], [IllWillChangedEvent(ill_will=command.ill_will)]


_HANDLERS = {
    SeekRetainers: _handle_seek_retainers,
    OfferRetainer: _handle_offer_retainer,
    SetReputation: _handle_set_reputation,
    SetHiringIllWill: _handle_set_hiring_ill_will,
}

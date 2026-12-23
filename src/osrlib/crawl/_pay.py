"""Paying retainers: the daily wage, the share of treasure, the settlement after an adventure, and changes of service.

The OSE SRD's Retainers page has a character pay a retainer "a fee of 1gp per day plus a half share of treasure", and
has the retainer check loyalty "After an adventure". This module holds what the session does about both:

- `_pay_wages`, which the session calls at each day boundary, where it uses up food and water.
- `_shares_come_due`, which `TravelToTown` calls after the experience award.
- The handlers of `SettleRetainers`, `DismissRetainer`, and `PromoteRetainer`, and the checks they share with the
  player view.

osrlib doesn't model a retainer's own money: everything on a retainer's sheet is the party's, so pay leaves the
party. Every payment comes from the employer's purse first, then from the other purses in marching order, the dead
and the retainers included, and each purse pays in copper pieces down to its last coin, smallest coins first, taking
its change as the fewest coins. A companion the referee controls never pays, because the players don't see their
purse.

The player view imports the checks, and the session module imports the view, so this module imports nothing from
the session module at its top: what needs the session's helpers imports them when it runs.
"""

from osrlib.core.character import Character
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import Event
from osrlib.core.retainers import LOYALTY_STREAM, adjust_loyalty, check_loyalty
from osrlib.core.validation import Rejection
from osrlib.crawl._member_facts import _player_character_stands
from osrlib.crawl._stated_hit_points import _creatures_with_stated_hit_points, _referee_companion_ids
from osrlib.crawl.commands import _BONUS_LIMIT_CP, DismissRetainer, PromoteRetainer, SettleRetainers
from osrlib.crawl.events import (
    LoyaltyChangedEvent,
    RetainerPaidEvent,
    RetainersSettledEvent,
    TreasureShareDueEvent,
    WagePaidEvent,
)
from osrlib.crawl.hiring import _lower_reputation
from osrlib.crawl.party import (
    LoyaltyCheckCause,
    MemberKind,
    MemberLeaveReason,
    Party,
    RetainerRecord,
    _put_retainer,
    _stands,
)

__all__ = []

_FULL_SHARES = 100
"""The shares a player character holds when treasure is divided. A retainer holds their `treasure_share_pct`, so a
half share is 50 against a player character's 100."""


def _dead(member: Character) -> bool:
    return has_condition(member, Condition.DEAD)


def _petrified(member: Character) -> bool:
    return has_condition(member, Condition.PETRIFIED)


def _in_service(member: Character, record: RetainerRecord) -> bool:
    """Whether a retainer is in their employer's service: neither dead, turned to stone, nor deserting.

    Only a retainer in service earns a wage, is paid at a settlement, takes a bonus, makes the check after an
    adventure, and holds the party back from a dungeon. A statue is stone with their pack, and a deserter has left
    the service and leaves by the peril rules alone.
    """
    return not record.deserting and not _dead(member) and not _petrified(member)


def _id(member: Character) -> str:
    if member.id is None:
        raise ValueError(f"{member.name} has no session-assigned id")
    return member.id


# ---------------------------------------------------------------------------- paying


def _paying_members(session) -> list[Character]:
    """The members whose purses pay a retainer, in marching order: everyone but a companion the referee controls.

    The players don't see such a companion's purse, so the party doesn't spend from it, as a temple fee doesn't.
    """
    hidden = _referee_companion_ids(session)
    return [member for member in session.party.members if member.id not in hidden]


def _party_coin_cp(session) -> int:
    """The value of every coin in the paying purses, in copper pieces: what a payment can draw on."""
    return sum(member.inventory.purse.value_cp for member in _paying_members(session))


def _payers(session, employer_id: str) -> list[Character]:
    """The purses a retainer's pay comes from, in the order they're charged: the employer's, then the others'.

    The others are the paying members in marching order, so a companion the referee controls pays nothing.
    """
    paying = _paying_members(session)
    employer = [member for member in paying if member.id == employer_id]
    return [*employer, *(member for member in paying if member.id != employer_id)]


def _pay(session, employer_id: str, amount_cp: int) -> list[tuple[Character, int]]:
    """Take up to `amount_cp` from the party's purses, the employer's first, and return who paid how much.

    Each purse pays as much of what's still to pay as it holds, in copper pieces, smallest coins first, and takes its
    change as the fewest coins, as a referee's `RemoveCoins` with `value_cp` does. A purse that pays nothing isn't
    listed. What the purses can't cover is left unpaid, and the caller works it out from the payments.

    The coin leaves the party. While the party is away from town, the payment is added to the session's
    `adventure_wages_cp`, which the return award and the shares add back to the treasure gain, so a payment isn't
    treasure lost. Each purse that pays lowers its member's treasure baseline by its payment too, through
    `_peril._lower_treasure_baseline`, because the coin they brought has left with the payment, and a member who
    leaves later takes only what remains of it off the snapshot.
    """
    from osrlib.crawl import _peril

    payments: list[tuple[Character, int]] = []
    outstanding = amount_cp
    for payer in _payers(session, employer_id):
        if outstanding <= 0:
            break
        purse = payer.inventory.purse
        share = min(outstanding, purse.value_cp)
        if share <= 0:
            continue
        purse._pay_cp(share)
        payments.append((payer, share))
        outstanding -= share
        _peril._lower_treasure_baseline(session, _id(payer), share)
    paid = amount_cp - outstanding
    if paid and session.treasure_snapshot_cp is not None:
        session.adventure_wages_cp += paid
    return payments


def _earns_wage(member: Character, record: RetainerRecord) -> bool:
    """Whether a retainer is due a wage at a day boundary: in service, and on a wage of more than 0."""
    return record.wage_cp_per_day > 0 and _in_service(member, record)


def _pay_wages(session) -> list[Event]:
    """Pay each retainer in service their wage for the day that has just begun, and return one event for each.

    The session calls this once for each day boundary the clock crosses, after the day's food and water. A party with no
    retainers gets no event and no change. A dead retainer earns no wage, and neither does one turned to stone, nor one
    who is deserting, because they have left the employer's service. A retainer whose employer is dead is still in
    service until a promotion or a dismissal, so their wage comes due, from the dead employer's purse first. Nothing
    here draws.
    """
    party: Party = session.party
    if not party.retainers:
        return []
    events: list[Event] = []
    for member in list(party.members):
        record = party.retainer_record(_id(member))
        if record is None or not _earns_wage(member, record):
            continue
        payments = _pay(session, record.employer_id, record.wage_cp_per_day)
        paid = sum(cp for _, cp in payments)
        owed = record.owed_cp + record.wage_cp_per_day - paid
        if owed != record.owed_cp:
            _put_retainer(party, record.model_copy(update={"owed_cp": owed}))
        payers, payments_cp = _merged_payments(payments)
        events.append(
            WagePaidEvent(
                code="session.retainer.wage_paid" if paid == record.wage_cp_per_day else "session.retainer.wage_owed",
                character_id=record.member_id,
                employer_id=record.employer_id,
                wage_cp=record.wage_cp_per_day,
                paid_cp=paid,
                owed_cp=owed,
                payers=payers,
                payments_cp=payments_cp,
            )
        )
    return events


# ---------------------------------------------------------------------------- the share of treasure


def _treasure_gain_cp(session) -> int:
    """What the party's treasure gained since it left town, in copper pieces, and 0 for a loss or no delve.

    It's the gain the return award counts, before the award rounds it down to gold pieces: what the party's coins
    and valuables are worth now, less the snapshot, plus the wages paid during the adventure. The caller asks before
    the award clears the snapshot.
    """
    baseline = session.treasure_snapshot_cp
    if baseline is None:
        return 0
    return max(0, session.party_valuation_cp() - baseline + session.adventure_wages_cp)


def _shares_come_due(session, gain_cp: int) -> list[Event]:
    """Mark every retainer in service unsettled, and add each one's share of `gain_cp` to what they're owed.

    `TravelToTown` calls this once per return, after the experience award, with the gain `_treasure_gain_cp` read
    before the award, so the share is the same under both award timings. The treasure divides into shares: 100 for
    each living player character and each retainer in service's `treasure_share_pct`. A companion holds no share, and
    a retainer out of service, turned to stone or deserting, earns none, as they earn no wage, so they hold none,
    count for none, and aren't marked. A retainer's
    share is `gain_cp * treasure_share_pct // total_shares`, rounded down to the copper piece. A share of nothing
    still marks the retainer unsettled, because the loyalty check after the adventure comes whatever it brought
    home. A party with no retainers gets no event and no change.
    """
    party: Party = session.party
    if not party.retainers:
        return []
    living = [member for member in party.members if not _dead(member)]
    holders: list[tuple[Character, RetainerRecord]] = []
    total = 0
    for member in living:
        kind = party.kind_of(_id(member))
        if kind is MemberKind.PLAYER_CHARACTER:
            total += _FULL_SHARES
            continue
        record = party.retainer_record(_id(member))
        if record is None or not _in_service(member, record):
            continue
        holders.append((member, record))
        total += record.treasure_share_pct
    events: list[Event] = []
    for _, record in holders:
        share = gain_cp * record.treasure_share_pct // total if total > 0 else 0
        updated = record.model_copy(
            update={"owed_cp": record.owed_cp + share, "adventure_share_cp": share, "unsettled": True}
        )
        _put_retainer(party, updated)
        if share > 0:
            events.append(
                TreasureShareDueEvent(
                    character_id=record.member_id,
                    employer_id=record.employer_id,
                    gain_cp=gain_cp,
                    total_shares=total,
                    treasure_share_pct=record.treasure_share_pct,
                    share_cp=share,
                    owed_cp=updated.owed_cp,
                )
            )
    return events


# ---------------------------------------------------------------------------- the dungeon's door


def _unsettled_refusal(session) -> Rejection | None:
    """The refusal of an `EnterDungeon` while a retainer in service is unsettled after an adventure, or `None`.

    The rejection names every such retainer, in marching order, as `retainers`. The check reads state and takes no
    draw.
    """
    party: Party = session.party
    if not party.retainers:
        return None
    waiting = tuple(
        _id(member)
        for member in party.members
        if (record := party.retainer_record(_id(member))) is not None
        and record.unsettled
        and _in_service(member, record)
    )
    if not waiting:
        return None
    return Rejection(code="town.retainers.unsettled", params={"retainers": waiting})


# ---------------------------------------------------------------------------- settling


def _serving_retainers(party: Party) -> list[tuple[Character, RetainerRecord]]:
    """Each retainer in service and their record, in marching order."""
    pairs = []
    for member in party.members:
        record = party.retainer_record(_id(member))
        if record is not None and _in_service(member, record):
            pairs.append((member, record))
    return pairs


def _retainer_refusal(
    session, member_id: str, *, allow_petrified: bool = False
) -> tuple[RetainerRecord | None, Rejection | None]:
    """Return a retainer's record, or the refusal of an id that names no member, no retainer, or one out of service.

    A dead retainer, a deserting one, and, unless `allow_petrified`, one turned to stone are refused, in that order.
    """
    party: Party = session.party
    try:
        member = party.member(member_id)
    except ValueError:
        return None, Rejection(code="session.command.unknown_member", params={"character": member_id})
    record = party.retainer_record(member_id)
    if record is None:
        kind = party.kind_of(member_id)
        return None, Rejection(code="town.retainers.not_retainer", params={"character": member_id, "kind": kind.value})
    if _dead(member):
        return None, Rejection(code="town.retainers.retainer_dead", params={"character": member_id})
    if record.deserting:
        return None, Rejection(code="town.retainers.retainer_deserting", params={"character": member_id})
    if _petrified(member) and not allow_petrified:
        return None, Rejection(code="town.retainers.retainer_petrified", params={"character": member_id})
    return record, None


def _settle_rejections(session, command: SettleRetainers) -> list[Rejection]:
    """Why the session would refuse a `SettleRetainers`, or an empty list.

    The checks, in order: `town.retainers.nothing_to_settle`, then each bonus in the order given (an unknown member, a
    member who isn't a retainer, a dead, deserting, or petrified retainer, a second bonus for one retainer), then
    whether the party's coin pays every bonus once it has paid what the retainers in service are owed. The handler and
    the player view's `town_settle_rejections` both ask this, the view with no bonuses, so they can't disagree. The
    check reads state and takes no draw.
    """
    party: Party = session.party
    serving = _serving_retainers(party)
    owed_total = sum(record.owed_cp for _, record in serving)
    if not command.bonuses and not owed_total and not any(record.unsettled for record in party.retainers):
        return [Rejection(code="town.retainers.nothing_to_settle", params={})]
    named: set[str] = set()
    for bonus in command.bonuses:
        _, refusal = _retainer_refusal(session, bonus.member_id)
        if refusal is not None:
            return [refusal]
        if bonus.member_id in named:
            return [Rejection(code="town.retainers.duplicate_bonus", params={"character": bonus.member_id})]
        named.add(bonus.member_id)
    bonus_total = sum(bonus.bonus_cp for bonus in command.bonuses)
    funds = _party_coin_cp(session)
    if bonus_total and funds < owed_total + bonus_total:
        return [
            Rejection(
                code="town.retainers.bonus_unaffordable",
                params={"cost_cp": owed_total + bonus_total, "funds_cp": funds},
            )
        ]
    return []


def _merged_payments(payments: list[tuple[Character, int]]) -> tuple[tuple[str, ...], tuple[int, ...]]:
    """The `payers` and `payments_cp` of an event, with each purse once, in the order each first paid."""
    merged: dict[str, int] = {}
    for payer, cp in payments:
        merged[_id(payer)] = merged.get(_id(payer), 0) + cp
    return tuple(merged), tuple(merged.values())


def _pay_owed(session, record: RetainerRecord) -> tuple[RetainerRecord, list[tuple[Character, int]]]:
    """Pay what a retainer is owed as far as the party's coin goes, write the record, and return it and the payments."""
    payments = _pay(session, record.employer_id, record.owed_cp)
    paid = sum(cp for _, cp in payments)
    updated = record.model_copy(update={"owed_cp": record.owed_cp - paid})
    _put_retainer(session.party, updated)
    return updated, payments


def _handle_settle_retainers(session, command: SettleRetainers) -> tuple[list[Rejection], list[Event]]:
    rejections = _settle_rejections(session, command)
    if rejections:
        return rejections, []
    party: Party = session.party
    bonuses = {bonus.member_id: bonus.bonus_cp for bonus in command.bonuses}
    living = _serving_retainers(party)
    # Everything owed is paid first, in marching order, then the bonuses, so a bonus never takes the coin another
    # retainer is owed. Validation has made sure the coin covers every bonus.
    payments: dict[str, list[tuple[Character, int]]] = {}
    owed_paid: dict[str, int] = {}
    for member, record in living:
        if record.owed_cp:
            _, paid = _pay_owed(session, record)
            payments[_id(member)] = paid
            owed_paid[_id(member)] = sum(cp for _, cp in paid)
    for member, record in living:
        bonus = bonuses.get(_id(member), 0)
        if bonus:
            payments.setdefault(_id(member), []).extend(_pay(session, record.employer_id, bonus))
    events: list[Event] = []
    for member, record in living:
        if _id(member) not in payments:
            continue
        settled = party.retainer_record(_id(member))
        owed = record.owed_cp if settled is None else settled.owed_cp
        payers, payments_cp = _merged_payments(payments[_id(member)])
        events.append(
            RetainerPaidEvent(
                character_id=record.member_id,
                employer_id=record.employer_id,
                paid_cp=owed_paid.get(_id(member), 0),
                bonus_cp=bonuses.get(_id(member), 0),
                owed_cp=owed,
                payers=payers,
                payments_cp=payments_cp,
            )
        )
    stayed: list[str] = []
    for member in list(party.members):
        record = party.retainer_record(_id(member))
        if record is None or not record.unsettled:
            continue
        if not _in_service(member, record):
            # A dead retainer, a statue, and a deserter make no check and take no pay. The flag goes, so a retainer
            # raised or restored later isn't held to an adventure they didn't come back from in service, and a
            # deserter leaves by the peril rules alone.
            _put_retainer(party, record.model_copy(update={"unsettled": False}))
            continue
        check_events, quits = _check_after_adventure(session, member, record, bonuses.get(_id(member), 0))
        events.extend(check_events)
        if not quits:
            stayed.append(_id(member))
    events.append(RetainersSettledEvent(character_ids=tuple(stayed)))
    return [], events


def _loyalty_bonus_cp(member: Character, record: RetainerRecord) -> int | None:
    """The smallest bonus that raises a retainer's loyalty at a settlement now, or `None` when no bonus would.

    It's the larger of the retainer's share of the adventure and one day's wage, and at least 1 copper piece. The
    day's wage is the floor so that a tip after an adventure that brought nothing home doesn't buy loyalty. No bonus
    raises the loyalty of a retainer who has nothing to settle or is out of service, because the settlement adjusts
    the loyalty only of those it checks, nor of one whose share is more than a `RetainerBonus` can be.

    The settlement and `RetainerView.loyalty_bonus_cp` both ask this, so they can't disagree. It doesn't count what
    the retainer is owed, which cancels any bonus when the party can't pay it: that depends on the coin the party
    has when it settles.
    """
    if not record.unsettled or not _in_service(member, record):
        return None
    amount = max(1, record.adventure_share_cp, record.wage_cp_per_day)
    return amount if amount <= _BONUS_LIMIT_CP else None


def _check_after_adventure(
    session, member: Character, record: RetainerRecord, bonus_cp: int
) -> tuple[list[Event], bool]:
    """Adjust one unsettled retainer's loyalty, roll their check, and let them go on a failure.

    Returns the events and whether the retainer quit. The loyalty falls by 1 for pay still owed and rises by 1 for a
    bonus of at least `_loyalty_bonus_cp`, each within 2 to 12. The check is rolled only while
    `Ruleset.retainer_adventure_checks` is on, and the `loyalty` stream comes into being at the first roll, so a
    settlement that rolls nothing leaves no trace of it.
    """
    party: Party = session.party
    events: list[Event] = []
    enough_cp = _loyalty_bonus_cp(member, record)
    change = 0
    if record.owed_cp:
        change = -1
    elif enough_cp is not None and bonus_cp >= enough_cp:
        change = 1
    loyalty = adjust_loyalty(record.loyalty, change)
    updated = record.model_copy(update={"loyalty": loyalty, "unsettled": False})
    _put_retainer(party, updated)
    if loyalty != record.loyalty:
        events.append(
            LoyaltyChangedEvent(character_id=record.member_id, loyalty=loyalty, previous_loyalty=record.loyalty)
        )
    if not session.ruleset.retainer_adventure_checks:
        return events, False
    result = check_loyalty(
        record.member_id,
        loyalty,
        cause=LoyaltyCheckCause.AFTER_ADVENTURE.value,
        stream=session.streams.get(LOYALTY_STREAM),
    )
    events.extend(result.events)
    if result.passed:
        return events, False
    events.extend(_let_go(session, member, updated, MemberLeaveReason.QUIT))
    return events, True


# ---------------------------------------------------------------------------- leaving and promotion


def _recipient(party: Party, leaver: Character, employer_id: str) -> Character:
    """Who receives the coins and treasure of a retainer who quits or is dismissed.

    The employer receives them, dead or alive, because a dead member's pack is still the party's and the party can
    take from it. A member turned to stone is stone with their pack, so when the employer is turned to stone, the
    first other member in marching order who isn't receives them instead. When every other member is stone too, the
    employer receives them.
    """
    employer = party.member(employer_id)
    if not has_condition(employer, Condition.PETRIFIED):
        return employer
    return next(
        (other for other in party.members if other is not leaver and not has_condition(other, Condition.PETRIFIED)),
        employer,
    )


def _let_go(session, member: Character, record: RetainerRecord, reason: MemberLeaveReason) -> list[Event]:
    """Take a retainer out of the party for `reason`, and lower the employer's reputation when they leave unpaid.

    The retainer leaves through the session's one removal path with their mundane gear, and their coins, gems,
    jewellery, magic items, and any item the adventure depends on pass to `_recipient`. A retainer turned to stone
    is stone with their pack: the statue keeps everything, nobody receives anything, and the employer's reputation
    doesn't change, because a statue spreads no word. `_dismiss_rejections` has refused the dismissal of a statue
    that carries an item the adventure depends on.
    """
    from osrlib.crawl import _control
    from osrlib.crawl.session import _remove_one_member

    party: Party = session.party
    statue = _petrified(member)
    recipient = None if statue else _recipient(party, member, record.employer_id)
    _control._drop_record(party, record.member_id)
    events = _remove_one_member(session, member, recipient, removed_with=None, reason=reason)
    # As for a deserter, the reputation's event follows the departure's.
    if record.owed_cp and not statue:
        events.extend(_lower_reputation(session, record.employer_id))
    return events


def _dismiss_rejections(session, member_id: str) -> list[Rejection]:
    """Why the session would refuse a `DismissRetainer` of `member_id`, or an empty list.

    The checks, in order: an unknown member, a member who isn't a retainer, a dead retainer, a deserting one, a
    retainer whose departure would leave nobody standing, and a retainer turned to stone who carries an item the
    adventure depends on, which would leave the game inside the statue. The handler and the player view's
    `town_dismiss_rejections` both ask this. The check reads state and takes no draw.
    """
    from osrlib.crawl.session import _quest_item_carried, _quest_item_ids

    _, refusal = _retainer_refusal(session, member_id, allow_petrified=True)
    if refusal is not None:
        return [refusal]
    party: Party = session.party
    if not any(_stands(other) for other in party.members if other.id != member_id):
        return [Rejection(code="party.remove.last_standing", params={"character": member_id})]
    member = party.member(member_id)
    if _petrified(member):
        item = _quest_item_carried(session, member, _quest_item_ids(session))
        if item is not None:
            return [Rejection(code="party.remove.carries_quest_item", params={"character": member_id, "item": item})]
    return []


def _handle_dismiss_retainer(session, command: DismissRetainer) -> tuple[list[Rejection], list[Event]]:
    rejections = _dismiss_rejections(session, command.member_id)
    if rejections:
        return rejections, []
    party: Party = session.party
    member = party.member(command.member_id)
    record = party.retainer_record(command.member_id)
    if record is None:  # unreachable: the check above found the record
        raise ValueError(f"{command.member_id!r} is no retainer")
    events: list[Event] = []
    # Coin paid to a statue would leave the game in its purse, so a statue is paid nothing.
    if record.owed_cp and not _petrified(member):
        record, payments = _pay_owed(session, record)
        payers, payments_cp = _merged_payments(payments)
        events.append(
            RetainerPaidEvent(
                character_id=record.member_id,
                employer_id=record.employer_id,
                paid_cp=sum(cp for _, cp in payments),
                owed_cp=record.owed_cp,
                payers=payers,
                payments_cp=payments_cp,
            )
        )
    events.extend(_let_go(session, member, record, MemberLeaveReason.DISMISSED))
    return [], events


def _promote_rejections(session, member_id: str) -> list[Rejection]:
    """Why the session would refuse a `PromoteRetainer` of `member_id`, or an empty list.

    An unknown member is refused first. While no player character stands, any retainer or companion who stands is
    then accepted, whoever employs them and whether or not they're deserting, so the players can go on. For everyone
    else, and at any other time, the checks are, in order: a member who isn't a retainer, an employer who isn't dead,
    and a retainer who is deserting. The handler and the player view's `promote_rejections` both ask this. The check
    reads state and takes no draw.
    """
    party: Party = session.party
    try:
        member = party.member(member_id)
    except ValueError:
        return [Rejection(code="session.command.unknown_member", params={"character": member_id})]
    if (
        party.kind_of(member_id) is not MemberKind.PLAYER_CHARACTER
        and _stands(member)
        and not _player_character_stands(session)
    ):
        return []
    record = party.retainer_record(member_id)
    if record is None:
        kind = party.kind_of(member_id)
        return [Rejection(code="party.promote.not_retainer", params={"character": member_id, "kind": kind.value})]
    if not _dead(party.member(record.employer_id)):
        return [
            Rejection(
                code="party.promote.employer_living", params={"character": member_id, "employer": record.employer_id}
            )
        ]
    if record.deserting:
        return [Rejection(code="party.promote.deserting", params={"character": member_id})]
    return []


def _handle_promote_retainer(session, command: PromoteRetainer) -> tuple[list[Rejection], list[Event]]:
    rejections = _promote_rejections(session, command.member_id)
    if rejections:
        return rejections, []
    from osrlib.crawl import _control

    return [], _control._become_player_character(session.party, command.member_id)


# ---------------------------------------------------------------------------- the player view


def _town_settle_rejections(session) -> tuple[Rejection, ...]:
    """The view's `town_settle_rejections`: what a `SettleRetainers` with no bonuses would get now."""
    if session.mode not in SettleRetainers.allowed_modes:
        return ()
    return tuple(_settle_rejections(session, SettleRetainers()))


def _town_dismiss_rejections(session) -> dict[str, tuple[Rejection, ...]]:
    """The view's `town_dismiss_rejections`: what a `DismissRetainer` of each member would get now.

    A companion the referee controls has no entry, as in every map of what a member could do.
    """
    if session.mode not in DismissRetainer.allowed_modes:
        return {}
    members = _creatures_with_stated_hit_points(session)
    return {_id(member): tuple(_dismiss_rejections(session, _id(member))) for member in members}


def _promote_rejections_by_member(session) -> dict[str, tuple[Rejection, ...]]:
    """The view's `promote_rejections`: what a `PromoteRetainer` of each member would get now.

    Unlike the maps of what a member could do, it has an entry for a companion the referee controls too, because one
    can be promoted while no player character stands. The answer reads the member's kind, whether they're dead or
    turned to stone, and who else stands, all of which the players see, so the entry tells them nothing of the sheet.
    """
    if session.mode not in PromoteRetainer.allowed_modes:
        return {}
    return {_id(member): tuple(_promote_rejections(session, _id(member))) for member in session.party.members}


def _town_enter_dungeon_rejections(session) -> tuple[Rejection, ...]:
    """The view's `town_enter_dungeon_rejections`: what any `EnterDungeon` would get now, whatever dungeon it names.

    These are the checks the handler makes before it looks up the dungeon: the party's ability to move, then an
    unsettled retainer.
    """
    from osrlib.crawl._arrival import _cannot_move_rejection
    from osrlib.crawl.commands import EnterDungeon

    if session.mode not in EnterDungeon.allowed_modes:
        return ()
    stuck = _cannot_move_rejection(session)
    if stuck is not None:
        return (stuck,)
    refusal = _unsettled_refusal(session)
    return () if refusal is None else (refusal,)


_HANDLERS = {
    SettleRetainers: _handle_settle_retainers,
    DismissRetainer: _handle_dismiss_retainer,
    PromoteRetainer: _handle_promote_retainer,
}

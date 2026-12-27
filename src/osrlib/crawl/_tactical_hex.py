"""A tactical battle on a hex: when it moves to the grid, and the groups still on their way there.

A wilderness encounter can open hundreds of feet apart, so a battle on a hex can start as an abstract battle. It's on
the grid as soon as a group that will fight stands within 120 feet of a member (see `_close_in`), which can be as it
opens, and stays there until it ends. A group farther away than that stays off the field and approaches it (see
`_approach`) until it arrives and enters (see `_enter`). Nothing here draws a random number.
"""

from osrlib.core.combat import cannot_move
from osrlib.core.events import Event
from osrlib.crawl._group_fields import _group_fields
from osrlib.crawl._tactical_battle import (
    _alive,
    _enter_waiting,
    _is_member,
    _lay_bodies,
    _lay_the_fallen,
    _on_hex,
    _place,
    _placed_events,
    _positions,
    _present,
)
from osrlib.crawl.commands import SessionMode
from osrlib.crawl.events import BattlefieldSetEvent, GroupApproachedEvent
from osrlib.crawl.tactical import (
    OPEN_FIELD_FEET,
    TacticalBattle,
    open_field,
    open_field_square,
    place_on_open_field,
)

_OUTDOOR_SCALE = 3
"""How many times faster a group moves while it's still off the field, at outdoor distances."""


def _awaits_grid(session) -> bool:
    """Whether the open battle is on a hex, under a tactical ruleset, and hasn't moved to the grid yet."""
    battle = session.battle
    return battle is not None and battle.grid is None and session.ruleset.combat_mode == "tactical" and _on_hex(session)


def _opens_grid(session, group) -> bool:
    """Whether the group brings the battle to the grid: it's alive, will fight, and is within 120 feet of a member."""
    from osrlib.crawl.battle import _group_runs, _living_monsters, _nearest_member_distance

    return (
        not group.fled
        and bool(_living_monsters(session, group))
        and not _group_runs(session, group)
        and _nearest_member_distance(session, group) <= OPEN_FIELD_FEET
    )


def _escape(session, group) -> list[Event]:
    """Take a group that runs out of the encounter when one of its monsters can move, and return the events.

    A group whose running rate is 0, such as a yellow mould, stays where it is, as one that's asleep does.
    """
    from osrlib.crawl.battle import _run_clear
    from osrlib.crawl.encounter import _group_can_pursue

    return _run_clear(session, group) if _group_can_pursue(session, group) else []


def _approached_event(session, group, feet: int) -> Event:
    return GroupApproachedEvent(group_id=group.id, distance_feet=feet, **_group_fields(session, group))


def _close_in(session) -> list[Event]:
    """Move a battle on a hex to the grid when a group that will fight is near enough, and return the events.

    The session asks this as the battle opens, at the end of each abstract round, and when a group joins, after the
    steps that can take a group out of the fight. Otherwise, and in every other battle, it changes nothing.

    A group within 120 feet of a member, by the distance the abstract battle measures, goes on the field. A runner
    farther away has escaped, and every other group farther away approaches. The field is the referee's, or else the
    open field. The last events give each approaching group's distance from the party's anchor, because the last one
    the players had was measured from the party line. A group with no living monster gets none, as in the view.
    """
    from osrlib.crawl.battle import _living_monsters, _nearest_member_distance, _rank_width

    encounter, battle = session.encounter, session.battle
    if not _awaits_grid(session) or not any(_opens_grid(session, group) for group in encounter.groups):
        return []
    events: list[Event] = []
    for group in list(encounter.groups):
        if _nearest_member_distance(session, group) > OPEN_FIELD_FEET:
            events.extend(_escape(session, group))
    gaps = {group.id: _nearest_member_distance(session, group) for group in encounter.groups if not group.fled}
    approaching = {group_id: feet for group_id, feet in gaps.items() if feet > OPEN_FIELD_FEET}
    field, squares = encounter.supplied_field, {}
    if field is not None:
        positions, waiting = _place(
            session, field.battlefield, field.party_anchor, field.monster_anchor, None, approaching
        )
    else:
        field = open_field()
        # The members who had come farther forward stand in front, then those who came sooner. The sort keeps the
        # marching order of the rest.
        members = sorted(
            session.party.living_members(),
            key=lambda member: (-battle.advance_feet.get(member.id, 0), battle.arrived_round.get(member.id, 0)),
        )
        near = [group for group in encounter.groups if group.id in gaps and group.id not in approaching]
        squares = {group.id: open_field_square(gaps[group.id]) for group in near}
        placement = place_on_open_field(
            field,
            [member.id for member in members],
            [
                (group.id, gaps[group.id], [monster.id for monster in _living_monsters(session, group)])
                for group in near
            ],
            columns=_rank_width(session),
        )
        positions, waiting = _positions(placement), list(placement.unplaced)
    grid = TacticalBattle(
        battlefield=field.battlefield,
        party_anchor=field.party_anchor,
        monster_anchor=field.monster_anchor,
        positions=positions,
        waiting=waiting,
        opened_after=battle.round,
        approaching=approaching,
    )
    battle.grid = grid
    battle.range_scale = 1
    battle.advance_feet = {}
    battle.arrived_round = {}
    session.mode = SessionMode.TACTICAL
    # The grid has squares instead of ranks, so nothing later in this command states the ranks.
    session._ranks_stated = None
    _lay_the_fallen(session, grid, squares)
    code = "tactical.field.open" if encounter.supplied_field is None else "tactical.field.supplied"
    return [
        *events,
        BattlefieldSetEvent(code=code, width=field.battlefield.width, height=field.battlefield.height),
        *_placed_events(session, grid),
        *(
            _approached_event(session, group, approaching[group.id])
            for group in encounter.groups
            if group.id in approaching and _living_monsters(session, group)
        ),
    ]


def _enter(session, grid: TacticalBattle) -> list[Event]:
    """Bring the groups that have arrived, and everyone else who waits, onto the field, and return the events.

    A group arrives at 120 feet and stays in `approaching` until the next round is declared, so the players still see
    it coming. The first of its monsters to enter ends that, and any left over wait as reinforcements do. Its dead lie
    at the monsters' anchor. A group that finds no free square stays 120 feet away.
    """
    from osrlib.crawl.battle import _living_monsters

    arrived = {
        group.id: (group, [monster.id for monster in _living_monsters(session, group)])
        for group in session.encounter.groups
        if grid.approaching.get(group.id) == OPEN_FIELD_FEET
    }
    grid.waiting = [*grid.waiting, *(monster_id for _, living in arrived.values() for monster_id in living)]
    events = _enter_waiting(session, grid)
    for group_id, (group, living) in arrived.items():
        if living and set(living) <= set(grid.waiting):
            grid.waiting = [combatant_id for combatant_id in grid.waiting if combatant_id not in living]
            continue
        grid.approaching = {key: feet for key, feet in grid.approaching.items() if key != group_id}
        _lay_bodies(session, grid, dict.fromkeys(group.monster_ids, grid.monster_anchor))
    return events


def _approach(session, grid: TacticalBattle) -> tuple[list[Event], bool]:
    """Bring the groups off the field nearer as a round is declared. One that arrives enters in the next round.

    A group that runs has escaped if it can move. Each other group moves at three times the encounter rate of its
    slowest monster that can move, doubled when the whole group is hasted, as when it closes in an abstract battle. It
    arrives at 120 feet. When no living monster is on the field or waiting and no group has arrived, the nearest one
    arrives at once. `_enter` has already brought on the groups that arrived earlier and dropped the waiting monsters of
    a group that fled, so whoever still waits belongs to a group that's in the fight.

    Returns the events and whether the battle ended, as it does when the last group left has escaped.
    """
    from osrlib.crawl._tactical_turns import _settle
    from osrlib.crawl.battle import _encounter_rate, _living_monsters, _side_move_multiplier

    events: list[Event] = []
    for group in list(session.encounter.groups):
        if group.id in grid.approaching:
            events.extend(_escape(session, group))
    if events:
        end = _settle(session)
        if end is not None:
            return [*events, *end], True
    before = grid.approaching
    after = dict(before)
    groups = [group for group in session.encounter.groups if group.id in before]
    for group in groups:
        living = _living_monsters(session, group)
        rates = [_encounter_rate(monster, session) for monster in living if not cannot_move(monster)]
        if rates:
            moved = _OUTDOOR_SCALE * min(rates) * _side_move_multiplier(session, living)
            after[group.id] = max(OPEN_FIELD_FEET, before[group.id] - moved)
    coming = [group for group in groups if _living_monsters(session, group)]
    if coming and OPEN_FIELD_FEET not in after.values() and not _monsters_at_hand(session, grid):
        after[min(coming, key=lambda group: after[group.id]).id] = OPEN_FIELD_FEET
    grid.approaching = after
    events.extend(
        _approached_event(session, group, after[group.id]) for group in groups if after[group.id] != before[group.id]
    )
    return events, False


def _monsters_at_hand(session, grid: TacticalBattle) -> bool:
    """Whether a living monster is on the field or waiting to enter it."""
    if any(not _is_member(session, combatant_id) for combatant_id in _present(session, grid)):
        return True
    return any(_alive(session, combatant_id) and not _is_member(session, combatant_id) for combatant_id in grid.waiting)

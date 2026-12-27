"""The commands that play a tactical battle: the round, the turn order, movement, and the monsters' turns.

`DeclareTacticalRound` opens a round and rolls initiative, `MoveCombatant` moves a member along a path, and
`EndTacticalTurn` ends a member's turn or delays it, and `_tactical_actions` handles `TakeTacticalAction`. Whenever a
command leaves the order at a monster, the monsters' turns run inside it, through the default tactical policy in
`_tactical_actions`, until a member's turn comes up or the round ends.
After every other accepted command, the session calls `_carry_on`, so a referee command that takes out the combatant
whose turn it is never leaves the round stuck.

Each handler checks the command in a pure pre-phase first: a refused command takes no draw and changes nothing.
The draws here are the initiative roll's, on the combat stream. The monsters' moves take none, and their attacks draw
as `_tactical_actions` says.
"""

from osrlib.core import tactical as _kernel
from osrlib.core.combat import (
    COMBAT_STREAM,
    Participant,
    cannot_move,
    incapacitated,
    participant_modifier,
    roll_initiative,
)
from osrlib.core.events import Event, Visibility
from osrlib.core.tactical import Battlefield, Facing, MoveProblem, Square
from osrlib.core.validation import Rejection
from osrlib.crawl._tactical_battle import (
    _able,
    _barring_walls,
    _budget,
    _declared_move,
    _edge_between,
    _engaged_with,
    _enter_waiting,
    _flee,
    _grid,
    _group_of,
    _handle_set_battlefield,
    _is_member,
    _members_by_id,
    _movement_left,
    _naming,
    _neighbours,
    _party_fled,
    _present,
    _remember,
    _seen_monsters,
    _seen_squares,
    _shown_blocked,
    _side_sees,
    _sides,
    _stopping_squares,
    _visibility,
    _visible_enemies,
)
from osrlib.crawl.commands import (
    DeclareTacticalRound,
    EndTacticalTurn,
    MoveCombatant,
    SetBattlefield,
)
from osrlib.crawl.events import (
    CombatantBlockedEvent,
    CombatantLeftEvent,
    CombatantMovedEvent,
    SpellDeclaredEvent,
    TacticalInitiativeRolledEvent,
    TacticalRoundEvent,
    TacticalTurnEvent,
)
from osrlib.crawl.tactical import CombatantSquare, Disengagement, LeftField, TacticalBattle, TacticalRound

# ---------------------------------------------------------------------- whose turn it is


def _side_of(session, combatant_id: str) -> str:
    return "party" if _is_member(session, combatant_id) else "monsters"


def _individual(session) -> bool:
    return session.ruleset.individual_initiative


def _by_phases(session) -> bool:
    """Whether the party's members share its run in any order (side initiative with `"phases"`)."""
    return not _individual(session) and session.ruleset.tactical_side_turns == "phases"


def _by_combatants(session) -> bool:
    """Whether each member takes a whole turn in the side's run (side initiative with `"combatants"`)."""
    return not _individual(session) and session.ruleset.tactical_side_turns == "combatants"


def _round(grid: TacticalBattle) -> TacticalRound:
    """The open round of a grid. Every caller runs only after a check that a round is open."""
    round_ = grid.round
    if round_ is None:  # unreachable: each handler refuses a command with no round open before it gets here
        raise ValueError("no round is open")
    return round_


def _pending(round_: TacticalRound) -> list[str]:
    finished = set(round_.finished)
    return [combatant_id for combatant_id in round_.order if combatant_id not in finished]


def _block(session, round_: TacticalRound) -> list[str]:
    """The combatants who may act now: the leader alone under individual initiative, or the leader's side's run.

    The leader is the first combatant in the order whose turn isn't over. Under side initiative the run is every
    combatant of the leader's side that comes after it in the order before the first of the other side.
    """
    pending = _pending(round_)
    if not pending:
        return []
    if _individual(session):
        return pending[:1]
    side = _side_of(session, pending[0])
    block = []
    for combatant_id in pending:
        if _side_of(session, combatant_id) != side:
            break
        block.append(combatant_id)
    return block


def _can_act(session, grid: TacticalBattle, combatant_id: str) -> bool:
    """Whether the combatant can take a turn: on the field, able, and not a monster held by the party's surprise."""
    round_ = grid.round
    if combatant_id not in _present(session, grid) or not _able(session, combatant_id):
        return False
    return not (round_ is not None and round_.monsters_held and not _is_member(session, combatant_id))


def _takes_orders(session, grid: TacticalBattle, combatant_id: str) -> bool:
    """Whether the combatant is a party member who can act and whose turn the players direct."""
    from osrlib.crawl import _tactical_confusion

    return (
        _is_member(session, combatant_id)
        and _can_act(session, grid, combatant_id)
        and not _tactical_confusion._turn_is_taken(session, grid, combatant_id)
    )


def _acting_members(session, grid: TacticalBattle) -> tuple[str, ...]:
    """The party members who may act now, in the order of the round. The view lists them.

    A confused member who didn't make the round's save isn't one, because the session takes that member's turn (see
    `_tactical_confusion._turn_is_taken`).
    """
    round_ = grid.round
    if round_ is None:
        return ()
    block = [combatant_id for combatant_id in _block(session, round_) if _takes_orders(session, grid, combatant_id)]
    if _by_combatants(session) and round_.acting is not None:
        return (round_.acting,) if round_.acting in block else ()
    return tuple(block)


def _session_played(session, grid: TacticalBattle) -> tuple[str, ...]:
    """The able members on the field whose turns the session takes this round, in marching order. The view lists them.

    They're the confused members who didn't make the round's save (see `_tactical_confusion._turn_is_taken`), whether
    their turn is still to come or over. `_advance` takes a turn for no other member who can act.
    """
    from osrlib.crawl import _tactical_confusion

    if grid.round is None:
        return ()
    return tuple(
        member.id
        for member in session.party.members
        if member.id is not None
        and _can_act(session, grid, member.id)
        and _tactical_confusion._turn_is_taken(session, grid, member.id)
    )


def _turn_enders(session, grid: TacticalBattle, member_id: str | None) -> tuple[str, ...]:
    """The members whose turns an `EndTacticalTurn` for `member_id` ends, in the order of the round.

    A command that names a member ends or delays that member's turn. A command that names nobody ends the turn of
    every party member who may act now. Under side initiative by combatants, where one member acts at a time, that
    is the whole of the party's run: the member whose turn has started and every member of the run who can act and
    whose turn hasn't. A confused member whose turn the session takes isn't among them. The run is empty when no round
    is open or when no member may act, which is when the handler
    refuses the command.

    The handler ends exactly these turns, and `GameSession.ordered_members` answers with them, so the two can't
    disagree about whom the command gives an order to.
    """
    if member_id is not None:
        return (member_id,)
    round_ = grid.round
    if round_ is None:
        return ()
    acting = _acting_members(session, grid)
    if not acting or not _by_combatants(session):
        return acting
    # The members who may act now are the one whose turn has started, but the whole party's run passes.
    return tuple(other for other in _block(session, round_) if _takes_orders(session, grid, other))


def _turn_event(session, grid: TacticalBattle, code: str, combatant_id: str) -> TacticalTurnEvent:
    return TacticalTurnEvent(
        code=code,
        combatant_id=combatant_id,
        visibility=_visibility(session, grid, combatant_id),
        **_naming(session, combatant_id),
    )


def _start(session, grid: TacticalBattle, combatant_id: str) -> list[Event]:
    round_ = _round(grid)
    if combatant_id in round_.started:
        return []
    round_.started = [*round_.started, combatant_id]
    # What lasts until a combatant's own turn ends when it starts: who struck at it, and its turn toward an attacker.
    if combatant_id in grid.struck_at:
        grid.struck_at = {key: value for key, value in grid.struck_at.items() if key != combatant_id}
    if combatant_id in grid.turned:
        grid.turned = [other for other in grid.turned if other != combatant_id]
    return [_turn_event(session, grid, "tactical.turn.started", combatant_id)]


def _finish(session, grid: TacticalBattle, combatant_id: str, *, announce: bool = False) -> list[Event]:
    """End a combatant's turn. A turn that never started ends with no event, unless `announce` asks for one."""
    round_ = _round(grid)
    if combatant_id in round_.finished:
        return []
    round_.finished = [*round_.finished, combatant_id]
    if round_.acting == combatant_id:
        round_.acting = None
    if announce or combatant_id in round_.started:
        return [_turn_event(session, grid, "tactical.turn.ended", combatant_id)]
    return []


def _settle(session) -> list[Event] | None:
    """The battle's end, when the last command or turn brought one: victory, defeat, or the party's flight."""
    from osrlib.crawl.battle import _check_ends

    if session.battle is None:
        return []
    grid = _grid(session)
    end = _check_ends(session, party_retreating=False)
    if end is None and grid is not None and _party_fled(session, grid):
        end = _flee(session, grid)
    return end


def _advance(session) -> list[Event]:
    """Carry the round on from where the last command left it, and return the events.

    Combatants who can't act lose their turns, the monsters whose turns come next take them, and the round ends when
    every turn is over. The call stops when a party member may act, or when the battle ends. When a member may act
    already, it changes nothing, so calling it twice is the same as calling it once.

    A confused member who doesn't make the round's save has their turn taken here (see `_tactical_confusion`). It
    comes at the member's own place in the order under individual initiative, and after the members the players direct
    under side initiative, as the abstract battle resolves a confused member's blow at the end of the party's block.
    """
    from osrlib.crawl import _tactical_confusion

    events: list[Event] = []
    while True:
        grid = _grid(session)
        if grid is None or grid.round is None:
            return events
        round_ = grid.round
        block = _block(session, round_)
        if not block:
            events.extend(_end_round(session))
            return events
        idle = [combatant_id for combatant_id in block if not _can_act(session, grid, combatant_id)]
        if idle:
            for combatant_id in idle:
                events.extend(_finish(session, grid, combatant_id))
            continue
        if _side_of(session, block[0]) == "monsters":
            from osrlib.crawl._tactical_actions import _monster_run

            ran, ended = _monster_run(session, grid, block)
            events.extend(ran)
            if ended:
                return events
            continue
        # The party's part of the order. A member whom confusion caught since the round opened saves now.
        events.extend(_tactical_confusion._turn_saves(session, grid, block))
        directed = [member_id for member_id in block if _takes_orders(session, grid, member_id)]
        if round_.acting is not None and round_.acting not in directed:
            round_.acting = None
        if not directed:
            ran, ended = _tactical_confusion._member_turn(session, grid, block[0])
            events.extend(ran)
            if ended:
                return events
            continue
        # Under "phases" every member of the run starts together, at the movement phase.
        if _by_phases(session):
            if not any(member_id in round_.started for member_id in directed):
                round_.phase = "movement"
            for member_id in directed:
                events.extend(_start(session, grid, member_id))
        elif _individual(session):
            events.extend(_start(session, grid, block[0]))
        return events


def _carry_on(session) -> list[Event]:
    """Settle the order after an accepted command, referee commands included, and return the events.

    A referee command can kill, put to sleep, or remove the combatant whose turn it is. The call skips every
    combatant who can't act and runs the monsters' turns up to the next member who can act or the round's end. It
    does nothing between rounds.
    """
    grid = _grid(session)
    if grid is None or grid.round is None:
        return []
    return _advance(session)


def _end_round(session) -> list[Event]:
    """End the round: the clock's round, the round's end, and the battle's end if the round brought one.

    A party in which nobody can act at the round's end, with a monster that can act still on the field, is slain here
    (see `battle._slay_helpless_party`), so the battle's end that follows is a defeat.
    """
    from osrlib.crawl import _tactical_monsters
    from osrlib.crawl.battle import _by_table, _note_damage, _round_passes, _slay_helpless_party, _stop_hiding

    state = session.battle
    if state.grid is not None and state.grid.round is not None:
        state.fired_last_round = list(state.grid.round.fired)
    tail_events = _round_passes(session)
    events = tail_events
    if session.battle is not None:
        _note_damage(session, tail_events)
        # A member who can't act, or is confused, at the end of the round stops hiding, as in an abstract battle.
        for member_id in list(state.hiding):
            hider = session.member(member_id)
            if incapacitated(hider) or _by_table(session, hider):
                _stop_hiding(session, member_id)
    if session.battle is not None and state.grid is not None:
        _tactical_monsters._end_averting(session, state.grid)
        state.grid.round = None
        events.append(TacticalRoundEvent(code="tactical.round.ended", round=state.round))
    # A party in which nobody can act is slain as the round ends, before the end check finds it lost.
    events.extend(_slay_helpless_party(session))
    end = _settle(session)
    if end is not None:
        events.extend(end)
    return events


def _actor_rejection(session, grid: TacticalBattle, character_id: str) -> Rejection | None:
    """Why a tactical command can't name this id as the member who acts, or `None` when it can.

    The codes tell apart an id that names nobody, a monster's id, a member who can't act, a member who has left the
    field, and a member waiting to enter it.
    """
    params: dict[str, int | str | tuple[int | str, ...]] = {"character": character_id}
    members = _members_by_id(session)
    member = members.get(character_id)
    if member is None:
        if _group_of(session, character_id) is not None or session.combatant(character_id) is not None:
            return Rejection(code="tactical.actor.monster", params=params)
        return Rejection(code="tactical.actor.unknown", params=params)
    if incapacitated(member):
        return Rejection(code="tactical.actor.cannot_act", params=params)
    if character_id in grid.positions:
        return None
    if any(left.id == character_id for left in grid.left):
        return Rejection(code="tactical.actor.left_field", params=params)
    if character_id in grid.waiting:
        return Rejection(code="tactical.actor.waiting", params=params)
    return Rejection(code="tactical.actor.not_on_field", params=params)


def _turn_rejection(session, grid: TacticalBattle, member_id: str) -> Rejection | None:
    """Why the member can't act now, or `None` when they may.

    A confused member whose turn the session takes this round gets `session.command.member_confused`, the code a
    confused member gets outside a battle, for as long as their side's run lasts.
    """
    from osrlib.crawl import _tactical_confusion

    round_ = _round(grid)
    if member_id in round_.finished:
        return Rejection(code="tactical.turn.finished", params={"character": member_id})
    block = _block(session, round_)
    if member_id in block and _tactical_confusion._turn_is_taken(session, grid, member_id):
        return Rejection(code="session.command.member_confused", params={"character": member_id})
    if member_id not in block or (_by_combatants(session) and round_.acting not in (None, member_id)):
        return Rejection(code="tactical.turn.not_yours", params={"character": member_id})
    return None


# ---------------------------------------------------------------------- declaring a round


def _declaration_rejections(session, grid: TacticalBattle, command: DeclareTacticalRound) -> list[Rejection]:
    from osrlib.crawl import _tactical_magic, _tactical_monsters
    from osrlib.crawl.battle import _find_wielded

    present = _present(session, grid)
    rejections: list[Rejection] = []
    seen: set[str] = set()
    members = _members_by_id(session)
    for declaration in command.declarations:
        member_id = declaration.character_id
        if member_id in seen:
            rejections.append(Rejection(code="tactical.declaration.duplicate", params={"character": member_id}))
            continue
        seen.add(member_id)
        if member_id not in members or member_id not in present:
            rejections.append(Rejection(code="tactical.declaration.unknown_member", params={"character": member_id}))
            continue
        unable = _unable_rejection(members[member_id], declaration)
        if unable is not None:
            rejections.append(unable)
            continue
        fleeing = _fleeing_rejection(session, members[member_id], declaration)
        if fleeing is not None:
            rejections.append(fleeing)
            continue
        weapon_id = declaration.weapon_id
        if weapon_id is not None and _find_wielded(session, members[member_id], weapon_id) is None:
            rejections.append(
                Rejection(
                    code="battle.declaration.weapon_not_wielded", params={"character": member_id, "item": weapon_id}
                )
            )
            continue
        casting = _tactical_magic._declaration_rejections(session, members[member_id], declaration)
        if casting:
            rejections.extend(casting)
            continue
        mirror = _tactical_monsters._gaze_defense_rejections(session, [declaration])
        if mirror:
            rejections.extend(mirror)
            continue
        if declaration.move is None:
            continue
        if cannot_move(members[member_id]):
            rejections.append(Rejection(code="tactical.declaration.cannot_move", params={"character": member_id}))
        elif not _engaged_with(session, grid, member_id, present):
            rejections.append(Rejection(code="tactical.declaration.not_in_melee", params={"character": member_id}))
    return rejections


def _fleeing_rejection(session, member, declaration) -> Rejection | None:
    """The refusal of a declaration that would have a member who flees do anything but flee, or `None`.

    It's the abstract battle's check (see `battle._fleeing_rejection`) on the grid. A member who is afraid flees, and so
    does a retainer whom a desertion binds (see `_peril._flees_service`), so the only `move` the session takes from
    either is a `retreat`, and none from one who can't move. It takes no spell, scroll, or weapon from them, because
    each is an action they won't take. The refusal is the abstract battle's, `battle.declaration.member_afraid` or
    `battle.declaration.member_deserting` (see `battle._flight_refusal`), with the member's id as `character`. A
    `gaze_defense` passes, because it guards the member and does nothing to the enemy. So does a declaration with
    nothing else in it, which leaves the member free to run on their turn.
    """
    from osrlib.crawl.battle import _flight_refusal

    refusal = _flight_refusal(session, member)
    if refusal is None:
        return None
    acts = declaration.spell_id is not None or declaration.item_id is not None or declaration.weapon_id is not None
    runs = declaration.move is None or (declaration.move == "retreat" and not cannot_move(member))
    return refusal if acts or not runs else None


def _unable_rejection(member, declaration) -> Rejection | None:
    """The refusal of a spell, scroll, or weapon declaration from a member who can't act, or `None`.

    A member who is asleep, paralysed, or turned to stone takes no part in the round, so a declaration of what they
    would do is refused with the check the cast, the read, or the attack itself makes: `magic.cast.caster_incapacitated`
    for a spell or a scroll, and `combat.attack.attacker_incapacitated` for a weapon, each with the `condition` and
    the member's id as `character`. A `gaze_defense` gets `tactical.actor.cannot_act`, with the member's id as
    `character`, because an abstract battle takes no declaration from such a member. A `move` gets
    `tactical.declaration.cannot_move` from its own check.
    """
    from osrlib.core.combat import _CANNOT_ACT
    from osrlib.core.effects import has_condition

    condition = next((condition for condition in _CANNOT_ACT if has_condition(member, condition)), None)
    if condition is None:
        return None
    if declaration.spell_id is not None or declaration.item_id is not None:
        params = {"caster": member.id, "condition": condition.value, "character": member.id}
        return Rejection(code="magic.cast.caster_incapacitated", params=params)
    if declaration.weapon_id is not None:
        params = {"attacker": member.id, "condition": condition.value, "character": member.id}
        return Rejection(code="combat.attack.attacker_incapacitated", params=params)
    if declaration.gaze_defense is not None:
        # An abstract battle takes no declaration at all from a member who can't act, so no guard against a gaze either.
        return Rejection(code="tactical.actor.cannot_act", params={"character": member.id})
    return None


def _participants(session, grid: TacticalBattle, declarations: dict | None = None) -> list[Participant]:
    """Everyone who rolls for the round.

    They're the able members on the field in marching order, then the able monsters on the field group by group,
    each with its group's fixed place and modifier. A sleeping or paralysed combatant doesn't roll. A member whose
    declaration in `declarations` names a slow weapon is slow, so their turn comes after everyone who isn't.
    """
    from osrlib.crawl._tactical_actions import _slow
    from osrlib.crawl.battle import _find_wielded, _group_initiative

    present = _present(session, grid)
    declarations = declarations or {}
    participants = []
    for member in session.party.living_members():
        if member.id not in present or not _able(session, member.id):
            continue
        declared = declarations.get(member.id)
        weapon = (
            _find_wielded(session, member, declared.weapon_id)
            if declared is not None and declared.weapon_id is not None
            else None
        )
        participants.append(
            Participant(key=member.id, side="party", modifier=participant_modifier(member), slow=_slow(weapon))
        )
    for group in session.encounter.groups:
        if group.fled:
            continue
        place, modifier = _group_initiative(session, group)
        participants.extend(
            Participant(key=monster_id, side="monsters", modifier=modifier, fixed=place)
            for monster_id in group.monster_ids
            if monster_id in present and _able(session, monster_id)
        )
    return participants


def _handle_declare(session, command: DeclareTacticalRound) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl import _tactical_confusion, _tactical_hex, _tactical_magic, _tactical_monsters

    grid = _grid(session)
    if grid is None or session.encounter is None:
        return [Rejection(code="battle.none_active")], []
    if grid.round is not None:
        return [Rejection(code="tactical.round.already_open")], []
    rejections = _declaration_rejections(session, grid, command)
    if rejections:
        return rejections, []
    state = session.battle
    state.round += 1
    held = state.monsters_hold_rounds > 0
    if held:
        state.monsters_hold_rounds -= 1
    # The round is open from here, without its order, because it records the confusion saves. They come before
    # anything is announced: a member who acts by the behaviour table has declared nothing.
    round_ = TacticalRound(
        order=[],
        declarations={declaration.character_id: declaration for declaration in command.declarations},
        monsters_held=held,
    )
    grid.round = round_
    saves = _tactical_confusion._round_saves(session, grid)
    declarations = round_.declarations
    moves = {member_id: declaration.move for member_id, declaration in declarations.items() if declaration.move}
    events: list[Event] = [TacticalRoundEvent(code="tactical.round.opened", round=state.round, moves=moves), *saves]
    events.extend(_tactical_magic._declared_events(session, declarations.values()))
    # A group that arrives now enters in the next round, so the party always has a round to answer it.
    events.extend(_enter_waiting(session, grid))
    if grid.approaching and not held:
        came, ended = _tactical_hex._approach(session, grid)
        events.extend(came)
        if ended:
            return [], events
    npc_casts, declared = _tactical_monsters._npc_declarations(session, grid, held)
    events.extend(declared)
    initiative = roll_initiative(
        _participants(session, grid, declarations), ruleset=session.ruleset, stream=session.streams.get(COMBAT_STREAM)
    )
    seen = _seen_monsters(session, grid)
    unseen = tuple(key for key in initiative.order if not _is_member(session, key) and key not in seen)
    for event in initiative.events:
        events.append(
            TacticalInitiativeRolledEvent(**event.model_dump(exclude={"event_type"}), unseen=unseen)
            if event.code == "combat.initiative.rolled"
            else event
        )
    round_.order = list(initiative.order)
    round_.npc_casts = npc_casts
    round_.npc_casts_seen = [
        event.caster_id
        for event in declared
        if isinstance(event, SpellDeclaredEvent) and event.visibility is Visibility.PLAYER
    ]
    _tactical_monsters._open_averting(session, grid)
    events.extend(_advance(session))
    return [], events


def _free_round(session) -> list[Event]:
    """Play the monsters' free round after they surprised the party, inside `start_battle`, and return the events.

    Every monster on the field takes a turn in the encounter's order, group by group, and the party takes none, as
    the SRD's Encounters page says: "The surprised side cannot act that round." Nobody rolls initiative.
    """
    from osrlib.crawl import _tactical_confusion

    state = session.battle
    grid = state.grid
    state.round += 1
    present = _present(session, grid)
    order = [
        monster_id
        for group in session.encounter.groups
        if not group.fled
        for monster_id in group.monster_ids
        if monster_id in present
    ]
    grid.round = TacticalRound(order=order, free=True)
    return [
        TacticalRoundEvent(code="tactical.round.opened", round=state.round),
        *_tactical_confusion._round_saves(session, grid),
        *_advance(session),
    ]


# ---------------------------------------------------------------------- moving


def _holding(session, grid: TacticalBattle, member_id: str, present: dict[str, Square]) -> tuple[Disengagement, list]:
    """The member's disengagement this round, recorded or as their first move would record it, and its enemies.

    The enemies are the recorded ones still present, able, and seen by the party, in the record's order.
    """
    round_ = _round(grid)
    record = round_.disengaging.get(member_id)
    if record is None:
        record = Disengagement(
            square=present[member_id], enemies=tuple(_engaged_with(session, grid, member_id, present))
        )
    seen = _side_sees(session, grid, member_id)
    holding = [enemy for enemy in record.enemies if enemy in present and enemy in seen and _able(session, enemy)]
    return record, holding


def _move_rejections(session, grid: TacticalBattle, command: MoveCombatant) -> list[Rejection]:
    from osrlib.crawl import _tactical_magic

    member_id = command.character_id
    refused = _actor_rejection(session, grid, member_id) or _turn_rejection(session, grid, member_id)
    if refused is None and cannot_move(_members_by_id(session)[member_id]):
        refused = Rejection(code="tactical.move.cannot_move", params={"character": member_id})
    if refused is None and _tactical_magic._casting(grid, member_id):
        refused = Rejection(code="tactical.move.casting", params={"character": member_id})
    phase = _round(grid).phase if refused is None else None
    if phase is not None and phase != "movement" and _by_phases(session):
        refused = Rejection(code="tactical.phase.passed", params={"character": member_id, "phase": phase})
    if refused is not None:
        return [refused]
    round_ = _round(grid)
    present = _present(session, grid)
    start = present[member_id]
    path = _squares(command.path)
    declared = _declared_move(grid, member_id)
    engaged = _engaged_with(session, grid, member_id, present)
    if engaged and declared is None:
        return [Rejection(code="tactical.move.in_melee", params={"character": member_id, "enemy": engaged[0]})]
    if path[0] != start:
        return [Rejection(code="tactical.move.wrong_start", params={"character": member_id})]
    if len(path) == 1 and command.exit is None:
        return [Rejection(code="tactical.move.no_steps", params={"character": member_id})]
    holding = _holding(session, grid, member_id, present)[1] if declared is not None else []
    allies, _ = _sides(session, present, member_id)
    enemies = _visible_enemies(session, grid, member_id, present)
    stopping = _stopping_squares(session, grid, enemies, holding)
    blocking = frozenset(enemies.values())
    pass_through = frozenset(allies.values())
    # From the path's first step into ground the party hasn't seen, the check reads no terrain but what the player
    # view shows (issues #761 and #784): a square there stops the move when it's within a square of an enemy that
    # `_stopping_squares` counts, walls or not, and `_shown_problem` refuses a step the view alone rules out.
    seen = _seen_squares(session, grid)
    known = _known_length(path, seen)
    stoppers = [square for enemy, square in enemies.items() if enemy not in holding and _able(session, enemy)]
    halts = [square in stopping if index < known else _beside(square, stoppers) for index, square in enumerate(path)]
    check = _kernel.check_path(
        grid.battlefield, path[:known], blocking=blocking, pass_through=pass_through, stopping=stopping
    )
    step, problem = check.step, check.problem
    if known < len(path) and (check.allowed or problem is MoveProblem.CANNOT_STOP):
        shown = (frozenset(_shown_blocked(session, grid)), _barring_walls(session, grid))
        step, problem = _unknown_problem(path, known, halts, blocking, pass_through, shown)
    leaving = command.exit is not None
    if problem is not None and not (leaving and problem is MoveProblem.CANNOT_STOP):
        return [_step_refusal(member_id, step, problem)]
    if leaving and len(path) > 1 and halts[-1]:
        return [_step_refusal(member_id, len(path), MoveProblem.STOPPED)]
    if leaving and (
        (seen is not None and path[-1] not in seen)
        or command.exit not in _kernel.exits_from(grid.battlefield, path[-1])
    ):
        return [Rejection(code="tactical.move.no_exit", params={"character": member_id, "exit": command.exit or ""})]
    left = _budget(session, member_id, declared) - round_.movement_spent.get(member_id, 0)
    spent = 0
    for index in range(1, len(path) + (1 if leaving else 0)):
        spent += (
            _kernel.STRAIGHT_STEP_COST if index == len(path) else _kernel.distance_points(path[index - 1], path[index])
        )
        if spent > left:
            return [
                Rejection(
                    code="tactical.move.over_budget",
                    params={"character": member_id, "step": index, "left": max(left, 0)},
                )
            ]
    for index in range(1, len(path)):
        for enemy in holding:
            there = present[enemy]
            if _kernel.distance_points(path[index], there) < _kernel.distance_points(path[index - 1], there):
                return [
                    Rejection(
                        code="tactical.move.nearer_enemy",
                        params={"character": member_id, "step": index, "enemy": enemy},
                    )
                ]
    if not leaving:
        for enemy in holding:
            beside = (
                _kernel.adjacent(grid.battlefield, path[-1], present[enemy])
                if known == len(path)
                else _beside(path[-1], [present[enemy]])
            )
            if beside:
                return [Rejection(code="tactical.move.no_clear_path", params={"character": member_id, "enemy": enemy})]
    return []


def _known_length(path: list[Square], seen: frozenset[Square] | None) -> int:
    """The length of the path before its first step into ground the party hasn't seen, or the whole path's length.

    A step goes into that ground when the party hasn't seen the square it enters or, for a diagonal step, either
    square it passes between. Every wall and blocked square of the steps before is in the player view. With `seen`
    of `None`, on a supplied battlefield, the party has seen every square.
    """
    if seen is None:
        return len(path)
    for index in range(1, len(path)):
        (x0, y0), (x1, y1) = path[index - 1], path[index]
        corners = ((x1, y0), (x0, y1)) if abs(x1 - x0) == 1 and abs(y1 - y0) == 1 else ()
        if (x1, y1) not in seen or any(corner not in seen for corner in corners):
            return index
    return len(path)


def _beside(square: Square, others: list[Square]) -> bool:
    """Whether the square is one of the eight around any of `others`, whatever the terrain between them."""
    return any(max(abs(square[0] - other[0]), abs(square[1] - other[1])) == 1 for other in others)


def _unknown_problem(
    path: list[Square],
    known: int,
    halts: list[bool],
    blocking: frozenset[Square],
    pass_through: frozenset[Square],
    shown: tuple[frozenset[Square], frozenset[str]],
) -> tuple[int | None, MoveProblem | None]:
    """The first problem of the path's steps from position `known` on, which read no unseen terrain.

    The checks are `check_path`'s, in its order, with `_shown_problem` in place of the terrain's: `halts[i]` says
    whether the move ends on `path[i]`, and `shown` is the blocked squares and the walls the player view shows.
    """
    for index in range(known, len(path)):
        here, there = path[index - 1], path[index]
        if index > 1 and halts[index - 1]:
            return index, MoveProblem.STOPPED
        if max(abs(there[0] - here[0]), abs(there[1] - here[1])) != 1:
            return index, MoveProblem.NOT_A_STEP
        problem = _shown_problem(here, there, *shown)
        if problem is not None:
            return index, problem
        if there in blocking:
            return index, MoveProblem.OCCUPIED
    if path[-1] in pass_through:
        return len(path) - 1, MoveProblem.CANNOT_STOP
    return None, None


def _shown_problem(
    here: Square, there: Square, blocked: frozenset[Square], walls: frozenset[str]
) -> MoveProblem | None:
    """The problem the player view alone proves for a step to a neighbouring square, or `None` when it proves none.

    `blocked` is the blocked squares the view lists, and `walls` the sides it lists as walls and not as exits (see
    `_barring_walls`). The view shows the players each of these, so refusing the step tells them nothing, and a
    refusal here never depends on ground the view doesn't show:

    - A step into a listed blocked square is `BLOCKED`.
    - A straight step across a listed wall is `WALL`, whatever lies past the wall: rock, the end of the battlefield,
      or floor the party hasn't seen.
    - A diagonal step is `CUT_CORNER` when one of the two squares it passes between is a listed blocked square, or
      when one of the four sides that meet at the corner it passes through is a listed wall.

    The kernel refuses every such step whatever the unseen terrain is. It may give the step another problem, such as
    `BLOCKED` for rock past a wall, which the view doesn't show and this doesn't read.
    """
    if there in blocked:
        return MoveProblem.BLOCKED
    if here[0] == there[0] or here[1] == there[1]:
        return MoveProblem.WALL if _edge_between(here, there) in walls else None
    for corner in ((there[0], here[1]), (here[0], there[1])):
        if corner in blocked or _edge_between(here, corner) in walls or _edge_between(corner, there) in walls:
            return MoveProblem.CUT_CORNER
    return None


def _squares(path) -> list[Square]:
    return [(square[0], square[1]) for square in path]


def _step_refusal(member_id: str, step: int | None, problem: MoveProblem | None) -> Rejection:
    return Rejection(
        code="tactical.move.illegal_step",
        params={
            "character": member_id,
            "step": step if step is not None else 0,
            "problem": problem.value if problem is not None else "",
        },
    )


def _path_cost(path: list[Square]) -> int:
    return sum(_kernel.distance_points(path[index - 1], path[index]) for index in range(1, len(path)))


def _walk(
    session, grid: TacticalBattle, mover_id: str, path: list[Square], *, leaving: bool = False
) -> tuple[list[Square], Square | None]:
    """The part of a checked path the mover walks, and the square of an unseen creature that stopped it, if any.

    A creature the mover's side can't see doesn't show in the check, so the walk stops on the square before the
    first one that holds it. A walk that ends on the field, cut short by that stop or by the caller's budget, as a
    fleeing monster's run is, then backs off any square a fellow combatant stands on, where nobody stops (#735). A
    member's path was checked not to end on one, so the back-off leaves a whole member's move as it is. With
    `leaving`, the mover crosses an exit from the path's last square, so a whole walk keeps that square even where a
    fellow member stands on it, because the mover never stops there.
    """
    present = _present(session, grid)
    seen = _side_sees(session, grid, mover_id)
    allies, enemies = _sides(session, present, mover_id)
    unseen = {square for enemy, square in enemies.items() if enemy not in seen}
    walked = [path[0]]
    blocked: Square | None = None
    for square in path[1:]:
        if square in unseen:
            blocked = square
            break
        walked.append(square)
    if leaving and blocked is None:
        return walked, blocked
    taken = set(allies.values())
    while len(walked) > 1 and walked[-1] in taken:
        walked.pop()
    return walked, blocked


def _relocate(grid: TacticalBattle, combatant_id: str, path: list[Square]) -> Facing:
    """Put the combatant on the path's last square, facing the way of its last step, and return the facing."""
    where = grid.positions[combatant_id]
    facing = _kernel.facing_toward(path[-2], path[-1]) if len(path) > 1 else where.facing
    positions = dict(grid.positions)
    positions[combatant_id] = CombatantSquare(square=path[-1], facing=facing)
    grid.positions = positions
    return facing


def _spend(grid: TacticalBattle, combatant_id: str, cost: int) -> int:
    round_ = _round(grid)
    spent = dict(round_.movement_spent)
    spent[combatant_id] = spent.get(combatant_id, 0) + cost
    round_.movement_spent = spent
    return spent[combatant_id]


def _blocked_event(
    session,
    grid: TacticalBattle,
    combatant_id: str,
    square: Square,
    problem: MoveProblem = MoveProblem.OCCUPIED,
    cost: int = 0,
) -> CombatantBlockedEvent:
    return CombatantBlockedEvent(
        combatant_id=combatant_id,
        square=square,
        problem=problem.value,
        cost=cost,
        visibility=_visibility(session, grid, combatant_id),
        **_naming(session, combatant_id),
    )


def _member_moved(
    session, grid: TacticalBattle, member_id: str, walked: list[Square], cost: int, spent: int
) -> list[Event]:
    """Put a member at the end of a walk whose movement is spent, and return its event, or nothing for no step.

    `cost` is the walk's movement points and `spent` the member's total for the round, the walk included.
    """
    if len(walked) < 2:
        return []
    declared = _declared_move(grid, member_id)
    facing = _relocate(grid, member_id, walked)
    _remember(session, grid, walked)
    return [
        CombatantMovedEvent(
            combatant_id=member_id,
            path=tuple(walked),
            facing=facing.value,
            cost=cost,
            movement_left=max(0, _budget(session, member_id, declared) - spent),
            move=declared,
        )
    ]


def _handle_move(session, command: MoveCombatant) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl import _tactical_confusion, _tactical_magic
    from osrlib.crawl.battle import _release_concentration

    grid = _grid(session)
    if grid is None or grid.round is None:
        return [Rejection(code="tactical.round.not_open")], []
    rejections = _move_rejections(session, grid, command)
    if rejections:
        return rejections, []
    member_id = command.character_id
    events, taken = _tactical_confusion._command_saves(session, grid, member_id)
    if taken:
        return [], [*events, *_advance(session)]
    round_ = _round(grid)
    if _by_combatants(session) and round_.acting is None:
        round_.acting = member_id
        events.extend(_start(session, grid, member_id))
    declared = _declared_move(grid, member_id)
    if declared is not None and member_id not in round_.disengaging:
        record, _ = _holding(session, grid, member_id, _present(session, grid))
        round_.disengaging = {**round_.disengaging, member_id: record}
    # A web stops the walk on its first square, and the terrain the check didn't read stops it on the square before
    # the first step the terrain refuses. `_walk` then backs a walk cut short off an ally's square.
    path = _squares(command.path)
    caught = _tactical_magic._web_stop(session, grid, path)
    terrain = _kernel.check_path(grid.battlefield, caught)
    reach = caught if terrain.step is None else caught[: terrain.step]
    whole = command.exit is not None and len(reach) == len(path)
    walked, blocked = _walk(session, grid, member_id, reach, leaving=whole)
    leaving = whole and blocked is None
    cost = _path_cost(walked) + (_kernel.STRAIGHT_STEP_COST if leaving else 0)
    # A step the terrain refuses costs its movement, so a bump into unseen ground is never a free probe.
    refused = terrain.step if blocked is None and terrain.problem is not None else None
    bump = _kernel.distance_points(caught[refused - 1], caught[refused]) if refused is not None else 0
    spent = _spend(grid, member_id, cost + bump)
    events.extend(_member_moved(session, grid, member_id, walked, cost, spent))
    if blocked is not None:
        events.append(_blocked_event(session, grid, member_id, blocked))
    elif refused is not None and terrain.problem is not None:
        events.append(_blocked_event(session, grid, member_id, caught[refused], terrain.problem, bump))
    events.extend(_tactical_magic._entered(session, grid, member_id, walked))
    events.extend(_release_concentration(session, member_id, session.battle))
    if leaving and command.exit is not None:
        events.extend(_leave(session, grid, member_id, command.exit))
        end = _settle(session)
        if end is not None:
            events.extend(end)
            return [], events
    events.extend(_advance(session))
    return [], events


def _leave(session, grid: TacticalBattle, combatant_id: str, exit_key: str) -> list[Event]:
    """Take a combatant off the field across an exit, ending its turn, and return the events."""
    visibility = _visibility(session, grid, combatant_id)
    positions = dict(grid.positions)
    positions.pop(combatant_id, None)
    grid.positions = positions
    grid.left = [*grid.left, LeftField(id=combatant_id, exit=exit_key)]
    events: list[Event] = [
        CombatantLeftEvent(
            combatant_id=combatant_id, exit=exit_key, visibility=visibility, **_naming(session, combatant_id)
        )
    ]
    if grid.round is not None:
        events.extend(_finish(session, grid, combatant_id, announce=True))
    return events


# ---------------------------------------------------------------------- ending a turn


def _end_turn_rejections(session, grid: TacticalBattle, command: EndTacticalTurn) -> list[Rejection]:
    member_id = command.character_id
    if command.delay and not _individual(session):
        return [Rejection(code="tactical.turn.delay_side_initiative")]
    if member_id is None:
        if command.delay:
            return [Rejection(code="tactical.turn.delay_needs_actor")]
        if not _acting_members(session, grid):
            return [Rejection(code="tactical.turn.nobody_acting")]
        return []
    refused = _actor_rejection(session, grid, member_id) or _turn_rejection(session, grid, member_id)
    if refused is not None:
        return [refused]
    round_ = _round(grid)
    if command.delay:
        if member_id in round_.delayed:
            return [Rejection(code="tactical.turn.already_delayed", params={"character": member_id})]
        if round_.movement_spent.get(member_id, 0) > 0:
            return [Rejection(code="tactical.turn.already_acting", params={"character": member_id})]
    return []


def _handle_end_turn(session, command: EndTacticalTurn) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl import _tactical_confusion

    grid = _grid(session)
    if grid is None or grid.round is None:
        return [Rejection(code="tactical.round.not_open")], []
    rejections = _end_turn_rejections(session, grid, command)
    if rejections:
        return rejections, []
    member_id = command.character_id
    events, taken = _tactical_confusion._command_saves(session, grid, member_id)
    if taken:
        return [], [*events, *_advance(session)]
    round_ = _round(grid)
    if command.delay and member_id is not None:
        round_.order = [*(other for other in round_.order if other != member_id), member_id]
        round_.delayed = [*round_.delayed, member_id]
        round_.started = [other for other in round_.started if other != member_id]
        events.append(_turn_event(session, grid, "tactical.turn.delayed", member_id))
    else:
        for other in _turn_enders(session, grid, member_id):
            events.extend(_finish(session, grid, other, announce=True))
    events.extend(_advance(session))
    return [], events


# ---------------------------------------------------------------------- the monsters' turns


def _monster_path(
    session, grid: TacticalBattle, monster_id: str, *, battlefield: Battlefield | None = None, whole: bool = False
) -> list[Square] | None:
    """The default policy's move: the cheapest walk to a square next to the nearest member the monster can see.

    The monster stays put when it can't move, stands next to an able member it sees already, sees no member, or has
    no way to reach one. A member it sees is one who isn't invisible and to whom it has line of sight. It stops when
    it steps next to an able member it sees, and it walks no farther than its budget, stopping short of a fellow
    monster's square. A square in the monster's `TacticalBattle.blocked_memory` blocks its way. Ties go to the
    member first in marching order, then to the goal square with the smaller `y`, then `x`, and the kernel's
    `shortest_path` breaks ties between paths. No draw is taken.

    The walk and the line of sight are planned on `battlefield`, or on the grid's when it's `None`, and the goal is a
    square next to the member on the grid's. `_tactical_doors._monster_route` passes the battlefield with the doors
    the monster can open taken out of the walls, so the monster heads for a square it can strike from. With `whole`
    set, the path is the whole way to the goal, not cut to the monster's budget, and the caller cuts it.
    """
    present = _present(session, grid)
    monster = session.combatant(monster_id)
    if monster is None or cannot_move(monster) or _engaged_with(session, grid, monster_id, present):
        return None
    enemies = _visible_enemies(session, grid, monster_id, present)
    targets = [member.id for member in session.party.members if member.id in enemies]
    return _approach(session, grid, monster_id, targets, battlefield=battlefield, whole=whole)


def _approach(
    session,
    grid: TacticalBattle,
    mover_id: str,
    targets: list[str],
    *,
    battlefield: Battlefield | None = None,
    whole: bool = False,
) -> list[Square] | None:
    """The cheapest walk to a square next to the nearest of `targets` in the mover's line of sight, or `None`.

    The targets can be of either side. The walk goes around the enemies the mover's side can see, passes through its
    allies' squares, ends beside an able enemy it sees, and covers no more than the movement the mover has left this
    round. Equal walks go to the target that comes first in `targets`, then to the goal square with the smaller `y`,
    then `x`. `battlefield` and `whole` are `_monster_path`'s. The call takes no draw.
    """
    battlefield = grid.battlefield if battlefield is None else battlefield
    present = _present(session, grid)
    start = present[mover_id]
    allies, _ = _sides(session, present, mover_id)
    enemies = _visible_enemies(session, grid, mover_id, present)
    # A square where something unseen stopped a monster stays blocked in its plans (#724).
    blocking = frozenset(enemies.values()) | frozenset(grid.blocked_memory.get(mover_id, []))
    pass_through = frozenset(allies.values())
    stopping = _stopping_squares(session, grid, enemies)
    taken = set(present.values())
    # Each goal keeps the best place in `targets` of the ones it stands next to.
    goals: dict[Square, int] = {}
    for rank, target_id in enumerate(targets):
        square = present[target_id]
        if not _kernel.has_line_of_sight(battlefield, start, square):
            continue
        # A goal is a square the mover could strike from, across no wall or shut door.
        for goal in _neighbours(grid.battlefield, square):
            if goal not in taken and rank < goals.get(goal, rank + 1):
                goals[goal] = rank
    if not goals:
        return None
    cheapest = _kernel.nearest(
        battlefield, start, goals.keys(), blocking=blocking, pass_through=pass_through, stopping=stopping
    )
    if not cheapest:
        return None
    target = min((square for square, _ in cheapest), key=lambda goal: (goals[goal], goal[1], goal[0]))
    route = _kernel.shortest_path(
        battlefield, start, target, blocking=blocking, pass_through=pass_through, stopping=stopping
    )
    if route is None:
        return None
    if whole:
        return list(route)
    budget = _movement_left(session, grid, mover_id)
    walked = [route[0]]
    spent = 0
    for square in route[1:]:
        spent += _kernel.distance_points(walked[-1], square)
        if spent > budget:
            break
        walked.append(square)
    while len(walked) > 1 and walked[-1] in pass_through:
        walked.pop()
    return walked if len(walked) > 1 else None


_HANDLERS = {
    DeclareTacticalRound: _handle_declare,
    MoveCombatant: _handle_move,
    EndTacticalTurn: _handle_end_turn,
    SetBattlefield: _handle_set_battlefield,
}
"""The tactical battle's commands, keyed by command class, which the session merges into its handler table."""

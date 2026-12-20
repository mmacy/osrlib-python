"""A statue doesn't run with the party, so it doesn't count in the party's run, chase, or evasion (#684, #680).

osrlib reads a petrified member as a dead member's body for the party's movement (#646): the party brings the statue
along, and its rate and load don't count. The party's running rate in a chase, its battle formation move, and the
`Evade` check for a member caught in a *web* or carrying too much read only the members who stand, as the party's walk
does. A party whose living members are all petrified keeps the answers it has always had: it can't run.
"""

import pytest

from osrlib.core.effects import ActiveCondition, Condition, EffectDefinition
from osrlib.core.events import Visibility
from osrlib.core.tables import ReactionResult
from osrlib.core.validation import Rejection
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.battle import _formation_feet
from osrlib.crawl.commands import (
    BattleDeclaration,
    EngageBattle,
    Evade,
    GrantItem,
    MoveParty,
    ResolveBattleRound,
    SessionMode,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.session import GameSession
from test_party_cannot_walk import _statues_alone, petrify
from test_pursuit_distances import corridor_session

STATUE = "character-0002"
HASTE = EffectDefinition(kind="haste", params={"attacks_multiplier": 2, "movement_multiplier": 2})
WEB = EffectDefinition(kind="web", condition=Condition.ENTANGLED)
CANNOT_MOVE = "encounter.evade.cannot_move"


def party_with(member_state: str, member_id: str = STATUE, *, seed: int = 5) -> GameSession:
    """The stock party in a corridor with one member turned to stone or killed."""
    session = corridor_session(seed=seed)
    if member_state == "petrified":
        petrify(session, member_id)
    else:
        member = session.member(member_id)
        member.conditions = (ActiveCondition(condition=Condition.DEAD),)
        member.current_hp = 0
    return session


def haste_everyone_but(session: GameSession, *skipped: str) -> None:
    for member in session.party.living_members():
        if member.id not in skipped:
            session.ledger.attach(
                HASTE, member.id, clock=session.clock, allocator=session.allocator, registry=session.registry()
            )


def open_encounter(session: GameSession, template_id: str = "orc", distance: int = 60) -> None:
    encounter_module.start_encounter(
        session,
        groups=[(template_id, session.spawn(template_id, 2))],
        kind="spawned",
        distance_feet=distance,
        pinned_stance=ReactionResult.HOSTILE,
        party_aware=True,
    )


def rejections_of(result) -> list[tuple[str, dict]]:
    return [(rejection.code, dict(rejection.params)) for rejection in result.rejections]


# ---------------------------------------------------------------------- #684: haste


@pytest.mark.parametrize("state", ["petrified", "dead"])
def test_an_unhasted_statue_doesnt_stop_haste_from_doubling_the_chase_rate(state):
    """Every member who stands is hasted, so the party runs at twice its rate, as beside a dead member's body."""
    session = party_with(state)
    haste_everyone_but(session, STATUE)
    open_encounter(session)

    assert encounter_module._party_run_rate(session) == 240


@pytest.mark.parametrize("state", ["petrified", "dead"])
def test_a_hasted_party_with_an_unhasted_statue_outruns_orcs_at_once(state):
    """The orcs run at 120', so a party at 240' gets away with no chase."""
    session = party_with(state)
    haste_everyone_but(session, STATUE)
    open_encounter(session)

    result = session.execute(Evade(drop="none"))

    assert [event.code for event in result.events][:2] == ["encounter.evasion.succeeded", "encounter.ended"]


def test_a_walker_who_isnt_hasted_still_halves_the_doubling_beside_a_statue():
    session = party_with("petrified")
    haste_everyone_but(session, STATUE, "character-0003")
    open_encounter(session)

    assert encounter_module._party_run_rate(session) == 120


@pytest.mark.parametrize("state", ["petrified", "dead"])
@pytest.mark.parametrize("formation", ["retreat", "withdrawal"])
def test_an_unhasted_statue_doesnt_stop_haste_from_doubling_a_formation_move(state, formation):
    session = party_with(state)
    haste_everyone_but(session, STATUE)
    open_encounter(session, distance=20)
    assert session.execute(EngageBattle()).accepted
    assert session.mode is SessionMode.BATTLE

    assert _formation_feet(session, formation) == (80 if formation == "retreat" else 40)


@pytest.mark.parametrize("state", ["petrified", "dead"])
def test_a_hasted_party_with_a_statue_retreats_from_orcs_and_gets_away_at_once(state):
    session = party_with(state)
    haste_everyone_but(session, STATUE)
    open_encounter(session, distance=20)
    assert session.execute(EngageBattle()).accepted

    result = session.execute(
        ResolveBattleRound(
            declarations=tuple(
                BattleDeclaration(character_id=member.id, action="move", move="retreat")
                for member in session.party.living_members()
                if member.id != STATUE
            )
        )
    )

    codes = [event.code for event in result.events]
    assert codes[codes.index("battle.ended.fled") + 1] == "encounter.evasion.succeeded"
    assert session.mode is SessionMode.EXPLORING


# ---------------------------------------------------------------------- #684: web


def entangle(session: GameSession, member_id: str) -> None:
    session.ledger.attach(WEB, member_id, clock=session.clock, allocator=session.allocator, registry=session.registry())


def test_a_statue_caught_in_a_web_doesnt_block_an_evade():
    session = party_with("petrified")
    entangle(session, STATUE)
    open_encounter(session, "normal_wolf", distance=60)

    assert encounter_module._evade_rejections(session, "none") == []
    assert encounter_module._party_run_rate(session) == 120
    result = session.execute(Evade(drop="none"))
    assert result.accepted, result.rejections


def test_a_dead_members_body_in_a_web_gives_the_same_answer_as_a_statue():
    statue = party_with("petrified")
    entangle(statue, STATUE)
    body = party_with("dead")
    entangle(body, STATUE)
    for session in (statue, body):
        open_encounter(session, "normal_wolf", distance=60)

    assert encounter_module._evade_rejections(statue, "none") == encounter_module._evade_rejections(body, "none") == []
    assert encounter_module._party_run_rate(statue) == encounter_module._party_run_rate(body) == 120


def test_a_walker_caught_in_a_web_still_blocks_an_evade_beside_a_statue():
    session = party_with("petrified")
    entangle(session, STATUE)
    entangle(session, "character-0003")
    open_encounter(session, "normal_wolf", distance=60)

    result = session.execute(Evade(drop="none"))

    assert rejections_of(result) == [(CANNOT_MOVE, {"character": "character-0003", "reason": "entangled"})]
    assert result.events == ()


# ---------------------------------------------------------------------- #680: overload


def overload(session: GameSession, member_id: str) -> None:
    session.member(member_id).inventory.purse.gp = 1601  # tops the 1,600-coin maximum load


@pytest.mark.parametrize("drop", ["none", "treasure", "food"])
def test_an_overloaded_statue_doesnt_block_an_evade(drop):
    """The statue's coins don't weigh the party down, as a dead member's purse doesn't."""
    session = party_with("petrified", "character-0001")
    overload(session, "character-0001")
    session.member("character-0003").inventory.purse.gp = 1  # something for `drop="treasure"` to scatter
    assert session.execute(GrantItem(character_id="character-0003", item_id="rations_standard")).accepted
    open_encounter(session, "normal_wolf", distance=40)

    assert encounter_module._evade_rejections(session, drop) == []
    assert session.execute(Evade(drop=drop)).accepted


def test_an_overloaded_statue_and_an_overloaded_dead_member_give_the_same_answer():
    statue = party_with("petrified", "character-0001")
    body = party_with("dead", "character-0001")
    for session in (statue, body):
        overload(session, "character-0001")
        open_encounter(session, "normal_wolf", distance=40)

    assert encounter_module._evade_rejections(statue, "none") == encounter_module._evade_rejections(body, "none") == []


def test_an_overloaded_walker_is_named_beside_an_overloaded_statue():
    session = party_with("petrified", "character-0001")
    overload(session, "character-0001")
    overload(session, "character-0003")
    open_encounter(session, "normal_wolf", distance=40)

    result = session.execute(Evade(drop="none"))

    assert rejections_of(result) == [(CANNOT_MOVE, {"character": "character-0003", "reason": "overloaded"})]


def test_the_player_view_agrees_with_the_commands_about_a_statue():
    """`EncounterView.evade_rejections` is the pre-phase's own answer for every drop."""
    session = party_with("petrified", "character-0001")
    overload(session, "character-0001")
    entangle(session, "character-0001")
    assert session.execute(GrantItem(character_id="character-0003", item_id="rations_standard")).accepted
    open_encounter(session, "normal_wolf", distance=40)

    view = session.view(Visibility.PLAYER)

    assert view.encounter is not None
    assert view.encounter.evade_rejections == {"none": (), "treasure": (), "food": ()}

    overload(session, "character-0003")
    view = session.view(Visibility.PLAYER)
    expected = (Rejection(code=CANNOT_MOVE, params={"character": "character-0003", "reason": "overloaded"}),)
    # Scattering the coins lightens the walker's pack, so only the treasure drop clears the refusal.
    assert view.encounter.evade_rejections == {"none": expected, "treasure": (), "food": expected}


# ---------------------------------------------------------------------- a party of statues


def test_a_party_of_statues_cant_evade_whatever_a_statue_carries_or_is_caught_in():
    session = corridor_session()
    _statues_alone(session)
    overload(session, STATUE)
    entangle(session, STATUE)
    open_encounter(session, "normal_wolf", distance=40)

    assert rejections_of(session.execute(Evade(drop="none"))) == [("encounter.evade.nobody_able_to_act", {})]
    assert encounter_module._party_run_rate(session) == 0


def test_a_party_of_statues_is_refused_a_walk_as_before():
    session = corridor_session()
    _statues_alone(session)

    result = session.execute(MoveParty(direction=Direction.EAST))

    assert rejections_of(result) == [("exploration.move.cannot_move", {"character": STATUE})]

"""Every command that moves the party on foot asks one question: can the party walk (#622).

`MoveParty`, `UseStairs`, `TravelToTown`, and `EnterDungeon` refuse a party that can't walk with
`exploration.move.cannot_move`: a party with an overloaded member, a party with a living member caught in a *web*,
a party whose living members are all confused, and a party with no living member. A refusal draws nothing, takes no
time, and changes nothing, and the player view's `can_travel_to_town` is False while the party can't walk.
"""

from collections.abc import Callable

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core.effects import ActiveCondition, Condition, EffectDefinition
from osrlib.core.events import Visibility
from osrlib.crawl.commands import Command, EnterDungeon, MoveParty, Rest, TravelToTown, UseStairs
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.session import GameSession, SessionMode
from osrlib.persistence import save_game
from test_confused_party import MEMBERS, confuse
from test_encounter import quiet_session
from test_leave_traps import keep_session, place


def _in_town() -> GameSession:
    return GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=5)


def _on_the_stairs() -> GameSession:
    session = keep_session(None)
    place(session, 1)
    return session


# Each command with a session where the command is accepted from a party that can walk.
COMMANDS: dict[str, tuple[Callable[[], GameSession], Command]] = {
    "move": (quiet_session, MoveParty(direction=Direction.EAST)),
    "stairs": (_on_the_stairs, UseStairs()),
    "town": (quiet_session, TravelToTown()),
    "dungeon": (_in_town, EnterDungeon(dungeon_id="delve")),
}


def _entangle(session: GameSession) -> dict[str, str]:
    definition = EffectDefinition(kind="web", condition=Condition.ENTANGLED)
    session.ledger.attach(
        definition, "character-0002", clock=session.clock, allocator=session.allocator, registry=session.registry()
    )
    return {"character": "character-0002"}


def _overload(session: GameSession) -> dict[str, str]:
    session.member("character-0001").inventory.purse.gp = 1601  # tops the 1,600-coin maximum load
    return {"reason": "overloaded"}


def _confuse_everyone(session: GameSession) -> dict[str, str]:
    for member_id in MEMBERS:
        confuse(session, member_id)
    return {"reason": "confused"}


def _kill_everyone(session: GameSession) -> dict[str, str]:
    """Leave no living member. No load is carried, so the walking rate alone can't tell this from an overload (#658)."""
    for member in session.party.members:
        member.conditions = (ActiveCondition(condition=Condition.DEAD),)
        member.current_hp = 0
    return {"reason": "no_living_member"}


STUCK = {
    "entangled": _entangle,
    "overloaded": _overload,
    "confused": _confuse_everyone,
    "no_living_member": _kill_everyone,
}


@pytest.mark.parametrize("command_name", COMMANDS)
def test_a_party_that_can_walk_is_accepted(command_name):
    make, command = COMMANDS[command_name]
    assert make().execute(command).accepted


@pytest.mark.parametrize("command_name", COMMANDS)
@pytest.mark.parametrize("stuck", STUCK)
def test_a_party_that_cant_walk_is_refused_at_no_cost(command_name, stuck):
    make, command = COMMANDS[command_name]
    session = make()
    params = STUCK[stuck](session)
    before = save_game(session)

    result = session.execute(command)

    assert [(rejection.code, dict(rejection.params)) for rejection in result.rejections] == [
        ("exploration.move.cannot_move", params)
    ]
    assert save_game(session) == before


@pytest.mark.parametrize("stuck", STUCK)
def test_the_view_offers_no_trip_to_town_to_a_party_that_cant_walk(stuck):
    session = quiet_session()
    assert session.view(Visibility.PLAYER).can_travel_to_town
    STUCK[stuck](session)
    assert not session.view(Visibility.PLAYER).can_travel_to_town


@pytest.mark.parametrize("command_name", ["town", "dungeon"])
def test_one_member_who_isnt_confused_leads_the_others(command_name):
    make, command = COMMANDS[command_name]
    session = make()
    for member_id in MEMBERS[1:]:
        confuse(session, member_id)
    assert session.execute(command).accepted


@pytest.mark.parametrize("command_name", ["town", "dungeon"])
def test_a_confused_party_rests_until_it_can_travel(command_name):
    make, command = COMMANDS[command_name]
    session = make()
    _confuse_everyone(session)
    assert session.execute(Rest(kind="turn")).accepted
    result = session.execute(command)
    assert result.accepted, result.rejections
    assert session.mode is (SessionMode.TOWN if command_name == "town" else SessionMode.EXPLORING)


@pytest.mark.parametrize("command_name", ["town", "dungeon"])
def test_a_weakened_member_over_the_heavy_limit_stops_the_trip(command_name):
    """Under detailed encumbrance, a member weakened by *raise dead* can't move past 800 coins (#608)."""
    from osrlib.core.ruleset import EncumbranceMode
    from osrlib.crawl.commands import PlaceParty
    from osrlib.crawl.dungeon import PartyLocation
    from test_weakened_heavy_load import give_wren, party

    session = party(EncumbranceMode.DETAILED)
    if command_name == "town":
        command: Command = TravelToTown()
    else:
        assert session.execute(PlaceParty(location=PartyLocation(kind="town"))).accepted
        command = EnterDungeon(dungeon_id="crypt")
    give_wren(session, 900)
    before = save_game(session)

    result = session.execute(command)

    assert [(rejection.code, dict(rejection.params)) for rejection in result.rejections] == [
        ("exploration.move.cannot_move", {"reason": "overloaded"})
    ]
    assert save_game(session) == before

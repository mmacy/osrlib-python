"""Every command that moves the party on foot asks one question: can the party walk (#622).

`MoveParty`, `UseStairs`, `TravelToTown`, and `EnterDungeon` refuse a party that can't walk with
`exploration.move.cannot_move`: a party with an overloaded member, a party with a living member caught in a *web*,
a party whose living members are all confused, a party with no living member, and a party whose living members are
all petrified. A refusal draws nothing, takes no time, and changes nothing, and the player view's `can_travel_to_town`
is False while the party can't walk. A petrified member doesn't stop the party, which brings the statue along as it
brings a dead member's body (#646).
"""

from collections.abc import Callable

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core.effects import ActiveCondition, Condition, EffectDefinition
from osrlib.core.events import Visibility
from osrlib.crawl.commands import (
    Command,
    EnterDungeon,
    MoveParty,
    Rest,
    SetMemberCondition,
    TravelToTown,
    UseStairs,
)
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


def petrify(session: GameSession, member_id: str) -> None:
    """Turn one member to stone with the referee's command, as a basilisk's gaze would leave them."""
    assert session.execute(SetMemberCondition(character_id=member_id, condition="petrified")).accepted


def _statues_alone(session: GameSession) -> dict[str, str]:
    """Leave one statue and no other living member: nobody is left to walk, so the statue is named."""
    petrify(session, "character-0002")
    for member in session.party.members:
        if member.id != "character-0002":
            member.conditions = (ActiveCondition(condition=Condition.DEAD),)
            member.current_hp = 0
    return {"character": "character-0002"}


def _confused_beside_a_statue(session: GameSession) -> dict[str, str]:
    """Confuse every member but one, who is a statue, so nobody who walks can lead."""
    petrify(session, MEMBERS[0])
    for member_id in MEMBERS[1:]:
        confuse(session, member_id)
    return {"reason": "confused"}


STUCK = {
    "entangled": _entangle,
    "overloaded": _overload,
    "confused": _confuse_everyone,
    "no_living_member": _kill_everyone,
    "statues_alone": _statues_alone,
    "confused_beside_a_statue": _confused_beside_a_statue,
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


MODE_AFTER = {
    "move": SessionMode.EXPLORING,
    "stairs": SessionMode.EXPLORING,
    "town": SessionMode.TOWN,
    "dungeon": SessionMode.EXPLORING,
}


@pytest.mark.parametrize("command_name", COMMANDS)
def test_a_petrified_member_comes_along_and_doesnt_stop_the_party(command_name):
    """The party brings the statue along as it brings a dead member's body (#646)."""
    make, command = COMMANDS[command_name]
    session = make()
    petrify(session, "character-0002")

    result = session.execute(command)

    assert result.accepted, result.rejections
    assert session.mode is MODE_AFTER[command_name]
    assert session.member("character-0002") in session.party.members


def test_the_view_offers_the_trip_to_town_to_a_party_with_a_statue():
    session = quiet_session()
    petrify(session, "character-0002")
    assert session.view(Visibility.PLAYER).can_travel_to_town


def test_a_statue_neither_sets_the_pace_nor_weighs_the_party_down():
    """A dead member's load and rate don't count, so a statue's don't either."""
    from osrlib.crawl.exploration import exploration_rate

    session = quiet_session()
    rate = exploration_rate(session)
    statue = session.member("character-0001")
    statue.inventory.purse.gp = 1601  # tops the 1,600-coin maximum load
    assert exploration_rate(session) == 0
    petrify(session, statue.id)

    assert exploration_rate(session) == rate
    assert session.execute(MoveParty(direction=Direction.EAST)).accepted


def test_a_statue_at_the_head_of_the_marching_order_springs_no_trap():
    """The first member who stands takes a room trap's spring, on the way in and on the way out."""
    from osrlib.crawl.dungeon import TrapEffect, TrapSpec
    from osrlib.crawl.events import TrapEvent
    from test_leave_traps import keep_session, leave_trap

    def victims(result) -> list[str]:
        return [
            event.character_id
            for event in result.events
            if isinstance(event, TrapEvent) and event.code.endswith("sprung")
        ]

    entering = keep_session(
        TrapSpec(kind="room", trigger="enter", chance_in_six=6, effect=TrapEffect(damage_dice="1d2"))
    )
    leaving = keep_session(leave_trap(chance_in_six=6))
    for session in (entering, leaving):
        petrify(session, session.party.members[0].id)
    assert victims(entering.execute(MoveParty(direction=Direction.EAST))) == [entering.party.members[1].id]
    assert leaving.execute(MoveParty(direction=Direction.EAST)).accepted
    assert leaving.execute(MoveParty(direction=Direction.EAST)).accepted
    assert victims(leaving.execute(MoveParty(direction=Direction.EAST))) == [leaving.party.members[1].id]


# Nothing on the walk, at a trap, or in a haul harms, tests, or loads a statue, as nothing does a dead member's body.


def _burning_cell(session: GameSession) -> None:
    """Set burning oil on the cell east of the entrance, where the next step goes."""
    from osrlib.core.clock import TimeUnit

    pool = EffectDefinition(
        kind="burning_oil_pool", duration_unit=TimeUnit.TURN, duration_amount=10, params={"dice": "1d8"}
    )
    session.ledger.attach(
        pool, "cell:delve:1:1,0", clock=session.clock, allocator=session.allocator, registry=session.registry()
    )


def _damaged(result) -> list[str]:
    return [event.target_id for event in result.events if event.code == "combat.damage.dealt"]


def test_burning_oil_on_the_way_burns_the_walkers_and_not_the_statue():
    """Seed 17 rolls enough fire to kill the statue if it were burned."""
    session = quiet_session(seed=17)
    petrify(session, "character-0002")
    hp = session.member("character-0002").current_hp
    _burning_cell(session)

    result = session.execute(MoveParty(direction=Direction.EAST))

    assert result.accepted
    assert _damaged(result) == ["character-0001", "character-0003", "character-0004"]
    assert session.member("character-0002").current_hp == hp


def test_burning_oil_burns_every_member_of_a_party_with_no_statue():
    session = quiet_session(seed=17)
    _burning_cell(session)
    assert _damaged(session.execute(MoveParty(direction=Direction.EAST))) == list(MEMBERS)


def test_a_web_on_the_way_catches_the_walkers_and_not_the_statue():
    session = quiet_session()
    petrify(session, "character-0002")
    web = EffectDefinition(kind="web")
    session.ledger.attach(
        web, "cell:delve:1:1,0", clock=session.clock, allocator=session.allocator, registry=session.registry()
    )

    assert session.execute(MoveParty(direction=Direction.EAST)).accepted

    caught = [member.id for member in session.party.members if session.ledger.active_on(member.id, "web")]
    assert caught == ["character-0001", "character-0003", "character-0004"]


def _party_trap_victims(petrified: bool) -> tuple[list[str], dict]:
    from osrlib.crawl.dungeon import TrapEffect, TrapSpec

    trap = TrapSpec(
        kind="room", trigger="enter", chance_in_six=6, affects="party", effect=TrapEffect(damage_dice="2d6")
    )
    session = keep_session(trap)
    if petrified:
        petrify(session, session.party.members[1].id)
    result = session.execute(MoveParty(direction=Direction.EAST))
    assert result.accepted
    return _damaged(result), session.streams.export_states()


def test_a_trap_that_hits_the_whole_party_passes_the_statue_by():
    victims, _ = _party_trap_victims(petrified=True)
    assert victims == ["character-0001", "character-0003", "character-0004"]
    everyone, _ = _party_trap_victims(petrified=False)
    assert everyone == list(MEMBERS)


def test_a_treasure_trap_that_hits_the_whole_party_passes_the_statue_by():
    """Seed 4 springs the coffer's killing trap, which takes everyone who stands."""
    from crawl_fixtures import build_lethal_coffer_adventure
    from osrlib.core.effects import has_condition
    from osrlib.crawl.commands import TakeTreasure

    session = GameSession.new(build_party(), build_lethal_coffer_adventure(), seed=4)
    assert session.execute(EnterDungeon(dungeon_id="strongroom")).accepted
    statue = session.party.members[1]
    petrify(session, statue.id)

    result = session.execute(TakeTreasure(feature_id="coffer"))

    assert any(event.code == "exploration.trap.sprung" for event in result.events)
    assert not has_condition(statue, Condition.DEAD)
    assert all(has_condition(member, Condition.DEAD) for member in session.party.members if member is not statue)


def test_a_door_trap_passes_a_statue_at_the_head_of_the_party_by():
    """The blade falls on the first member who stands when nobody names who opens the door."""
    from crawl_fixtures import build_blade_adventure
    from osrlib.crawl.commands import OpenDoor
    from osrlib.crawl.events import TrapEvent

    for seed in range(1, 40):
        session = GameSession.new(build_party(), build_blade_adventure(), seed=seed)
        assert session.execute(EnterDungeon(dungeon_id="blades")).accepted
        petrify(session, session.party.members[0].id)
        assert session.execute(MoveParty(direction=Direction.EAST)).accepted
        result = session.execute(OpenDoor(direction=Direction.EAST))
        sprung = [event for event in result.events if isinstance(event, TrapEvent) and event.code.endswith("sprung")]
        if sprung:
            assert sprung[0].character_id == session.party.members[1].id
            return
    raise AssertionError("no seed sprang the blade")


@pytest.mark.parametrize("condition", ["petrified", "dead"])
def test_a_statue_takes_no_share_of_a_haul_as_a_dead_member_takes_none(condition):
    from osrlib.core.items import Coins
    from osrlib.crawl.commands import DropItems, TakeTreasure

    session = quiet_session()
    leader, other = "character-0001", "character-0002"
    if condition == "petrified":
        petrify(session, other)
    else:
        member = session.member(other)
        member.conditions = (ActiveCondition(condition=Condition.DEAD),)
        member.current_hp = 0
    for _ in range(3):
        session.member(leader).inventory.purse.gp = 1600
        assert session.execute(DropItems(character_id=leader, coins=Coins(gp=1600))).accepted

    assert session.execute(TakeTreasure(feature_id="pile")).accepted

    assert {member.id: member.inventory.purse.gp for member in session.party.members} == {
        "character-0001": 1600,
        "character-0002": 0,
        "character-0003": 1600,
        "character-0004": 1600,
    }


def test_a_party_of_statues_takes_no_haul():
    from osrlib.crawl.commands import TakeTreasure

    session = quiet_session()
    _statues_alone(session)
    before = save_game(session)

    result = session.execute(TakeTreasure(feature_id="pile"))

    assert [rejection.code for rejection in result.rejections] == ["session.command.no_living_members"]
    assert save_game(session) == before


def test_a_paralysed_member_behind_a_statue_is_the_one_named():
    session = quiet_session()
    petrify(session, "character-0001")
    assert session.execute(SetMemberCondition(character_id="character-0003", condition="paralysed")).accepted

    result = session.execute(MoveParty(direction=Direction.EAST))

    assert [(r.code, dict(r.params)) for r in result.rejections] == [
        ("exploration.move.cannot_move", {"character": "character-0003"})
    ]


def test_an_overloaded_statue_alone_is_named_as_the_statue():
    session = quiet_session()
    _statues_alone(session)
    session.member("character-0002").inventory.purse.gp = 1601

    result = session.execute(MoveParty(direction=Direction.EAST))

    assert [(r.code, dict(r.params)) for r in result.rejections] == [
        ("exploration.move.cannot_move", {"character": "character-0002"})
    ]

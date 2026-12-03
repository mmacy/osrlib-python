"""No accepted command leaves a session that can't be saved and loaded, or that refuses every command (#427).

A random driver plays sessions that start with the party whole, with some members dead, and with every member dead,
through a mix of exploration, encounter, battle, and referee commands. After each accepted command it checks that
`load_game` takes the session's own save, and that the loaded copy accepts at least one of a handful of commands
that some mode always allows. Before, a battle that a fallen party entered ended in defeat and left the session in
`battle` mode with no battle open, where every command was refused and `load_game` refused the save.
"""

import random

import pytest

import crawl_fixtures as cf
import positions_fixtures as pf
from osrlib.core.clock import TimeUnit
from osrlib.core.combat import incapacitated
from osrlib.core.effects import ActiveCondition, Condition
from osrlib.crawl.commands import (
    AdvanceTime,
    BattleDeclaration,
    Direction,
    EndEncounter,
    EngageBattle,
    EnterDungeon,
    Evade,
    MoveParty,
    OpenDoor,
    Parley,
    PlaceParty,
    ResolveBattleRound,
    Rest,
    Search,
    SessionMode,
    SpawnMonsters,
    SpawnNpcParty,
    TravelToTown,
    UseStairs,
    Wait,
)
from osrlib.crawl.dungeon import PartyLocation
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, save_game

STEPS = 150


def _party(fallen: int) -> Party:
    members = [pf.character(name, class_id, hp=12) for name, class_id in (pf.HILD, pf.NIM, pf.WREN, pf.TAM)]
    for member in members[:fallen]:
        member.conditions = (ActiveCondition(condition=Condition.DEAD),)
        member.current_hp = 0
    return Party(members=members)


def _declarations(game: GameSession, rng: random.Random) -> tuple[BattleDeclaration, ...]:
    groups = [group.id for group in game.encounter.groups] if game.encounter is not None else []
    declared = []
    for member in game.party.living_members():
        if incapacitated(member):
            continue
        action = rng.choice(("attack", "hold", "close", "retreat", "fighting_withdrawal"))
        if action in ("attack",) and groups:
            declared.append(BattleDeclaration(character_id=member.id, action="attack", target_group_id=groups[0]))
        elif action in ("close",) and groups:
            declared.append(
                BattleDeclaration(character_id=member.id, action="move", move="close", target_group_id=groups[0])
            )
        elif action in ("retreat", "fighting_withdrawal"):
            declared.append(BattleDeclaration(character_id=member.id, action="move", move=action))
        else:
            declared.append(BattleDeclaration(character_id=member.id, action="hold"))
    return tuple(declared)


def _command(game: GameSession, rng: random.Random):
    member = rng.choice(game.party.members)
    direction = rng.choice(list(Direction))
    choices = [
        lambda: MoveParty(direction=direction),
        lambda: OpenDoor(direction=direction),
        lambda: Search(character_id=member.id, kind="secret_doors"),
        lambda: Rest(kind=rng.choice(("turn", "night"))),
        lambda: TravelToTown(),
        lambda: EnterDungeon(dungeon_id="delve"),
        lambda: UseStairs(),
        lambda: SpawnMonsters(
            template_id=rng.choice(("goblin", "ogre")), count_fixed=rng.randint(1, 3), distance_feet=30
        ),
        lambda: SpawnNpcParty(party_kind="basic", distance_feet=40),
        lambda: EngageBattle(),
        lambda: Evade(),
        lambda: Wait(),
        lambda: Parley(character_id=member.id),
        lambda: EndEncounter(outcome=rng.choice(("parley", "departed"))),
        lambda: ResolveBattleRound(declarations=_declarations(game, rng)),
        lambda: ResolveBattleRound(declarations=_declarations(game, rng)),
        lambda: AdvanceTime(n=rng.randint(1, 30), unit=TimeUnit.ROUND),
        lambda: PlaceParty(location=PartyLocation(kind="town")),
        lambda: PlaceParty(
            location=PartyLocation(
                kind="dungeon", dungeon_id="delve", level_number=1, position=(0, 0), facing=Direction.EAST
            )
        ),
    ]
    return rng.choice(choices)()


UNSTICKING = (
    lambda: PlaceParty(location=PartyLocation(kind="town")),
    lambda: EndEncounter(outcome="departed"),
    lambda: TravelToTown(),
    lambda: Rest(kind="turn"),
    lambda: EnterDungeon(dungeon_id="delve"),
)
"""Commands one of which some mode always accepts: the referee commands that end an encounter or move the party,
and the ones that move between town and the dungeon."""


def _check(game: GameSession, after: str) -> None:
    copy = load_game(save_game(game))
    if copy.mode is SessionMode.BATTLE:
        able = [m for m in copy.party.living_members() if not incapacitated(m)]
        hold = tuple(BattleDeclaration(character_id=m.id, action="hold") for m in able)
        if copy.execute(ResolveBattleRound(declarations=hold)).accepted:
            return
    for make in UNSTICKING:
        if copy.execute(make()).accepted:
            return
    raise AssertionError(f"after {after}, the session in {copy.mode.value!r} accepts none of the commands tried")


@pytest.mark.parametrize("fallen", [0, 3, 4])
@pytest.mark.parametrize("seed", range(6))
def test_no_accepted_command_leaves_a_session_stuck_or_unloadable(fallen, seed):
    rng = random.Random(seed * 10 + fallen)
    game = GameSession.new(_party(fallen), cf.build_adventure(wandering_chance=2), seed=seed)
    _check(game, "the session started")
    for step in range(STEPS):
        command = _command(game, rng)
        if game.execute(command).accepted:
            _check(game, f"step {step}, {command.command_type}")


def test_a_battle_a_fallen_party_enters_ends_the_session():
    game = GameSession.new(_party(4), cf.build_adventure(wandering_chance=0), seed=7)
    # A party with nobody alive can't walk into the dungeon, so the referee places it there.
    entrance = PartyLocation(
        kind="dungeon", dungeon_id="delve", level_number=1, position=(0, 0), facing=Direction.NORTH
    )
    assert game.execute(PlaceParty(location=entrance)).accepted
    assert game.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30)).accepted
    engaged = game.execute(EngageBattle())
    codes = [getattr(event, "code", "") for event in engaged.events]
    assert codes[-2:] == ["battle.ended.defeat", "session.game_over"]
    assert game.mode is SessionMode.GAME_OVER
    assert game.encounter is None and game.battle is None
    load_game(save_game(game))
    assert game.execute(PlaceParty(location=PartyLocation(kind="town"))).accepted

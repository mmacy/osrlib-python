"""Commands sent between battle rounds state what they change, as a round does (#482 review).

The session checks the ranks around every command other than `ResolveBattleRound` while a battle is open, so a board
that a client builds from the events alone matches the view after the command and after the next round. Damage above 0
ends a hiding member's attempt, and a party that falls between rounds ends the battle in defeat before the game ends.

The battles are the hall battle of `test_battle_ranks.py`: after one round, Hild has closed on the goblins and Osric
has withdrawn, so the party stands in two rows.
"""

import pytest

from osrlib.core.clock import TimeUnit
from osrlib.core.effects import Condition, EffectDefinition
from osrlib.crawl.commands import (
    AdvanceTime,
    DamageMember,
    HealMember,
    ResolveBattleRound,
    SessionMode,
    SetMemberCondition,
    SpawnMonsters,
)
from osrlib.crawl.events import BattleEndedEvent, GameOverEvent, PartyRanksChangedEvent
from positions_fixtures import able, attach, declare, group_id, hold_monsters, named
from test_battle_ranks import Board, as_board, as_view, encounter, in_hall, withdraw

POISON = EffectDefinition(
    kind="delayed_poison", condition=Condition.POISONED, duration_unit=TimeUnit.ROUND, duration_amount=1, expiry="death"
)
"""A poison that kills when it runs out, a round from now."""


def after_a_round(hide: bool = False):
    game = in_hall(distance=30)
    hold_monsters(game)
    hild, osric, nim = named(game, "Hild"), named(game, "Osric"), named(game, "Nim")
    plan = []
    for member_id in able(game):
        if member_id == hild:
            plan.append(declare(member_id, "move", move="close", target_group_id=group_id(game)))
        elif member_id == osric:
            plan.append(withdraw(member_id))
        elif member_id == nim and hide:
            plan.append(declare(member_id, "hide"))
        else:
            plan.append(declare(member_id))
    assert game.execute(ResolveBattleRound(declarations=tuple(plan))).accepted
    return game


def holds(game) -> ResolveBattleRound:
    return ResolveBattleRound(declarations=tuple(declare(member_id) for member_id in able(game)))


def kill(name: str):
    return lambda game: DamageMember(character_id=named(game, name), amount=1_000)


def poison(name: str):
    def command(game):
        attach(game, POISON, named(game, name))
        return AdvanceTime(n=1, unit=TimeUnit.ROUND)

    return command


def spawn_nearer(game):
    return SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=10)


@pytest.mark.parametrize(
    "make",
    [kill("Hild"), kill("Tam"), kill("Osric"), kill("Aelin"), poison("Hild"), poison("Tam"), spawn_nearer],
    ids=["damage_front", "damage_back", "damage_withdrawn", "damage_front_row", "poison_front", "poison_back", "spawn"],
)
def test_a_board_from_events_matches_the_view_after_the_command_and_the_next_round(make):
    game = after_a_round()
    board = Board(encounter(game))
    ranks_before = encounter(game).ranks
    result = game.execute(make(game))
    assert result.accepted
    assert game.mode is SessionMode.BATTLE
    assert encounter(game).ranks != ranks_before or make is spawn_nearer, "precondition: the command moved the ranks"
    changed = [event for event in result.events if isinstance(event, PartyRanksChangedEvent)]
    assert len(changed) == 1
    for event in result.events:
        board.apply(event)
    assert as_board(board) == as_view(encounter(game))
    hold_monsters(game)
    for event in game.execute(holds(game)).events:
        board.apply(event)
    assert as_board(board) == as_view(encounter(game))


@pytest.mark.parametrize(
    "make",
    [
        lambda game: HealMember(character_id=named(game, "Hild"), amount=1),
        lambda game: DamageMember(character_id=named(game, "Hild"), amount=1),
        lambda game: SetMemberCondition(character_id=named(game, "Hild"), condition=Condition.PARALYSED),
        lambda game: AdvanceTime(n=1, unit=TimeUnit.ROUND),
    ],
    ids=["heal", "wound", "paralyse", "advance"],
)
def test_a_command_that_leaves_the_ranks_states_nothing(make):
    game = after_a_round()
    result = game.execute(make(game))
    assert result.accepted
    assert not any(isinstance(event, PartyRanksChangedEvent) for event in result.events)


def test_damage_ends_a_hiding_members_attempt():
    game = after_a_round(hide=True)
    nim = named(game, "Nim")
    assert nim in game.battle.hiding, "precondition: Nim is hiding"
    game.execute(DamageMember(character_id=nim, amount=1))
    assert nim not in game.battle.hiding


@pytest.mark.parametrize("how", ["damage", "petrify", "poison"])
def test_a_party_that_falls_between_rounds_ends_the_battle_in_defeat(how):
    game = after_a_round()
    *others, last = game.party.living_members()
    for member in others:
        game.execute(DamageMember(character_id=member.id, amount=1_000))
    assert game.mode is SessionMode.BATTLE, "precondition: one member still stands"
    if how == "damage":
        result = game.execute(DamageMember(character_id=last.id, amount=1_000))
    elif how == "petrify":
        result = game.execute(SetMemberCondition(character_id=last.id, condition=Condition.PETRIFIED))
    else:
        attach(game, POISON, last.id)
        result = game.execute(AdvanceTime(n=1, unit=TimeUnit.ROUND))
    ending = [event for event in result.events if isinstance(event, (BattleEndedEvent, GameOverEvent))]
    assert [event.code for event in ending] == ["battle.ended.defeat", "session.game_over"]
    assert result.events[-1] is ending[-1]
    assert not any(isinstance(event, PartyRanksChangedEvent) for event in result.events)
    assert (game.mode, game.battle, game.encounter) == (SessionMode.GAME_OVER, None, None)

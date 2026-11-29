"""A member weakened by *raise dead* moves at half rate (#604).

The OSE SRD's Raise Dead page says: "Weakness: Returning from death is an ordeal. Until the subject gets two full
weeks of bed rest, they have 1 hit point, move at half the normal rate, cannot carry heavy items, and cannot attack,
cast spells, or use other class abilities." The weakness effect carries `movement_multiplier_pct: 50`, and every rate
the session moves a member by reads it, so the party moves at its slowest member's halved rate.
"""

import pytest

import positions_fixtures as pf
from osrlib.core.events import Visibility
from osrlib.core.tables import ReactionResult
from osrlib.crawl.commands import CastSpell, DamageMember, Evade, SessionMode
from osrlib.crawl.encounter import start_encounter
from osrlib.crawl.exploration import exploration_rate
from osrlib.crawl.session import DeprivationState, GameSession

ROSTER = (pf.WREN, ("Cleo", "cleric"))
"""Two unarmoured members, who move 120' a turn and 40' a round."""


def party(*, raised: bool) -> GameSession:
    game = pf.session(1, roster=ROSTER, spells={"Cleo": ("raise_dead",)}, levels={"Cleo": 9}, light=True)
    if raised:
        wren = pf.named(game, "Wren")
        assert game.execute(DamageMember(character_id=wren, amount=1000)).accepted
        result = game.execute(
            CastSpell(character_id=pf.named(game, "Cleo"), spell_id="raise_dead", mode="restore_life", targets=(wren,))
        )
        assert "effects.condition.gained" in [event.code for event in result.events], "precondition: Wren is weakened"
    return game


def member_view(game: GameSession, name: str):
    return next(member for member in game.view(Visibility.PLAYER).party if member.name == name)


def test_the_weakened_member_moves_at_half_rate_in_the_view():
    whole, raised = party(raised=False), party(raised=True)
    assert member_view(whole, "Wren").movement_rate_feet == 120
    view = member_view(raised, "Wren")
    assert view.movement_rate_feet == 60
    assert view.encounter_rate_feet == 20
    assert [band.movement_rate_feet for band in view.encumbrance.movement_bands] == [
        band.movement_rate_feet // 2 for band in member_view(whole, "Wren").encumbrance.movement_bands
    ]
    assert member_view(raised, "Cleo").movement_rate_feet == 120


def test_the_party_moves_at_its_weakened_members_rate():
    assert exploration_rate(party(raised=False)) == 120
    assert exploration_rate(party(raised=True)) == 60


@pytest.mark.parametrize("raised", [False, True])
def test_a_weakened_member_slows_the_party_running_from_goblins(raised):
    """Goblins move 60' a turn. Unarmoured members outrun them, and a party with a weakened member doesn't."""
    game = party(raised=raised)
    start_encounter(
        game,
        groups=[("goblin", game.spawn("goblin", 2))],
        kind="spawned",
        distance_feet=60,
        pinned_stance=ReactionResult.HOSTILE,
        party_aware=True,
    )
    assert game.mode is SessionMode.ENCOUNTER
    result = game.execute(Evade(drop="none"))
    assert result.accepted, result.rejections
    codes = [event.code for event in result.events]
    if raised:
        assert "encounter.evasion.pursuit" in codes
    else:
        assert "encounter.evasion.succeeded" in codes


def test_the_rate_steps_come_in_one_order_with_haste_last():
    """Wren's 120' a turn: halved by the weakness, halved by two days of deprivation, then doubled by *haste*."""
    game = party(raised=True)
    wren = pf.named(game, "Wren")
    game.ledger.attach(pf.HASTE, wren, clock=game.clock, allocator=game.allocator, registry=game.registry())
    view = member_view(game, "Wren")
    assert (view.movement_rate_feet, view.encounter_rate_feet) == (60, 40)
    game.ruleset = game.ruleset.model_copy(update={"deprivation_penalties": True})
    game.deprivation[wren] = DeprivationState(food_days=2)
    view = member_view(game, "Wren")
    assert (view.movement_rate_feet, view.encounter_rate_feet) == (30, 20)
    assert exploration_rate(game) == 30

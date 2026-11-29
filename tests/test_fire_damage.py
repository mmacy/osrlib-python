"""Acceptance tests for the fire that a burning torch, a flaming sword, and an area deal in a battle.

The OSE SRD's troll: "Fire and acid: Cannot regenerate damage from these sources. The only way to permanently kill a
troll." and "Fear of fire: Morale 8 when attacked with fire or acid." Its torch: "When lit, casts light in a 30'
radius", and its weapon table lists the torch as a 1d4 melee weapon. The yellow mould's page says "a burning torch
does 1d4 damage" against a creature that only fire harms.
"""

import pytest

import positions_fixtures
from osrlib.core.events import AttackRolledEvent, DamageAbsorbedEvent, DamageDealtEvent
from osrlib.crawl.session import GameSession
from positions_fixtures import HILD, battle, hold_monsters, named, play, strike


def _torch_fight(monkeypatch, template_id: str, *, light: bool) -> GameSession:
    """Hild alone, wielding torches, 5' from one `template_id`, with a torch burning when `light` is true."""
    monkeypatch.setitem(positions_fixtures.WEAPONS, HILD[0], ("torch",))
    game = battle(roster=(HILD,), template_id=template_id, count=1, distance=5, light=light)
    hold_monsters(game)
    return game


def _first_hit(game: GameSession, **fields) -> list:
    """Hild swings until a swing hits or is absorbed, and return that round's events."""
    hild = named(game, HILD[0])
    for _ in range(20):
        events = play(game, strike(game, hild, **fields))
        if any(isinstance(event, DamageDealtEvent | DamageAbsorbedEvent) for event in events):
            return events
    raise AssertionError("precondition: a swing landed")


def _dealt(events) -> list[DamageDealtEvent]:
    return [event for event in events if isinstance(event, DamageDealtEvent)]


class TestABurningTorch:
    def test_its_blow_at_a_troll_is_fire_the_troll_cannot_regenerate(self, monkeypatch):
        game = _torch_fight(monkeypatch, "troll", light=True)

        events = _first_hit(game, weapon_id="torch")

        (hit,) = _dealt(events)
        assert hit.keys == ("fire",)
        assert hit.non_regenerable
        troll = game.combatant(hit.target_id)
        assert troll.nonregen_damage == hit.amount
        (rolled,) = [event for event in events if isinstance(event, AttackRolledEvent)]
        assert rolled.attack_name == "improvised"

    def test_an_unlit_torch_deals_plain_damage(self, monkeypatch):
        game = _torch_fight(monkeypatch, "troll", light=False)

        (hit,) = _dealt(_first_hit(game, weapon_id="torch"))

        assert hit.keys == ()
        assert not hit.non_regenerable

    def test_the_default_weapon_burns_too(self, monkeypatch):
        """An `attack` that names no weapon swings the wielded torch, which is still burning."""
        game = _torch_fight(monkeypatch, "troll", light=True)

        (hit,) = _dealt(_first_hit(game))

        assert hit.keys == ("fire",)

    def test_it_harms_a_creature_only_fire_harms(self, monkeypatch):
        """The ochre jelly's page: harmed only by fire or cold. A plain torch blow is absorbed."""
        lit = _torch_fight(monkeypatch, "ochre_jelly", light=True)
        unlit = _torch_fight(monkeypatch, "ochre_jelly", light=False)

        assert _dealt(_first_hit(lit, weapon_id="torch"))[0].keys == ("fire",)
        absorbed = [e for e in _first_hit(unlit, weapon_id="torch") if isinstance(e, DamageAbsorbedEvent)]
        assert absorbed

    @pytest.mark.parametrize("template_id", ["hellhound_3", "flame_salamander"])
    def test_a_creature_immune_to_fire_takes_none(self, monkeypatch, template_id):
        """The hellhound is immune to nonmagical fire, and the flame salamander to all fire."""
        game = _torch_fight(monkeypatch, template_id, light=True)

        events = _first_hit(game, weapon_id="torch")

        assert not _dealt(events)
        (absorbed,) = [event for event in events if isinstance(event, DamageAbsorbedEvent)]
        assert "fire" in absorbed.keys

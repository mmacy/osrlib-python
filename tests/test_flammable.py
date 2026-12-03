"""Acceptance tests for the wood golem's Flammable ability, for each fire source a battle deals.

The OSE SRD's Golem page gives the wood golem "Flammable: -2 to saves against fire attacks; suffers one extra point of
damage per die." The page also says a golem "Can only be harmed by magical attacks", so a burning torch and a flask
of burning oil, which aren't magical, still harm it not at all. Fire is a damage source whose element is `fire`, the
same test a troll's regeneration and its fear of fire make.

Each die of fire damage the golem takes deals 1 point more. A flat bonus, such as the flaming sword's +1, isn't a die,
so it adds nothing more. A *fire ball* that the golem saves against deals half its rolled total, and then 1 point more
for each die rolled. Neither part draws.
"""

import pytest

import test_fallen_targets as fallen
import test_fire_damage as fire
from osrlib.core.events import DamageAbsorbedEvent, DamageDealtEvent, SavingThrowRolledEvent
from osrlib.crawl.session import GameSession
from osrlib.data import load_monsters
from positions_fixtures import HILD, OSRIC, WREN, battle, declare, hold_monsters, named, play

GOLEM = "wood_golem"


def _golem_id(game: GameSession) -> str:
    return game.encounter.groups[0].monster_ids[0]


def _dealt_to(events, target_id: str) -> list[DamageDealtEvent]:
    return [event for event in events if isinstance(event, DamageDealtEvent) and event.target_id == target_id]


def _saves_by(events, target_id: str) -> list[SavingThrowRolledEvent]:
    return [event for event in events if isinstance(event, SavingThrowRolledEvent) and event.target_id == target_id]


class TestTheCatalog:
    def test_the_ability_is_played_and_only_the_wood_golem_has_it(self):
        catalog = load_monsters()
        flammable = catalog.get(GOLEM).ability("flammable")
        assert flammable is not None and not flammable.manual
        assert "one extra point of damage per die" in flammable.prose
        others = [template.id for template in catalog.monsters if template.ability("flammable") is not None]
        assert others == [GOLEM]


class TestNonmagicalFire:
    """A golem "Can only be harmed by magical attacks", so the extra point never opens that defense."""

    def test_a_burning_torch_is_absorbed(self, monkeypatch):
        game = fire._torch_fight(monkeypatch, GOLEM, light=True)

        events = fire._first_hit(game, weapon_id="torch")

        assert not _dealt_to(events, _golem_id(game))
        (absorbed,) = [event for event in events if isinstance(event, DamageAbsorbedEvent)]
        assert "fire" in absorbed.keys

    def test_a_flask_of_burning_oil_is_absorbed_and_deals_no_second_round(self):
        game = battle(roster=(HILD,), template_id=GOLEM, count=1, distance=10)
        hold_monsters(game)
        hild = named(game, HILD[0])
        fallen.grant(game, HILD[0], "oil_flask", 6)
        golem = _golem_id(game)

        for _ in range(6):
            events = play(
                game, declare(hild, "use_item", item_id="oil_flask", target_group_id=game.encounter.groups[0].id)
            )
            if any(isinstance(event, DamageAbsorbedEvent) for event in events):
                break
        else:
            pytest.fail("precondition: a flask hit the golem")
        after = play(game)

        assert not _dealt_to(events, golem) and not _dealt_to(after, golem)
        assert game.combatant(golem).current_hp == game.combatant(golem).max_hp


class TestTheFlamingSword:
    def test_a_burning_blow_deals_one_more_point_for_its_die(self, monkeypatch):
        game = fire._sword_fight(monkeypatch, GOLEM)
        fire._command(game)

        (hit,) = _dealt_to(fire._first_hit(game), _golem_id(game))

        assert hit.keys == ("magic", "fire")
        assert len(hit.rolls) == 1
        assert hit.amount == sum(hit.rolls) + 1 + 1, "the die, the sword's +1, and the extra point for the die"

    def test_an_unlit_blow_deals_no_extra_point(self, monkeypatch):
        """A guard: without the flame the blow is plain magic, not fire."""
        game = fire._sword_fight(monkeypatch, GOLEM)

        (hit,) = _dealt_to(fire._first_hit(game), _golem_id(game))

        assert hit.keys == ("magic",)
        assert hit.amount == sum(hit.rolls) + 1


def _area_fight(spell: str) -> GameSession:
    """A wood golem 5' from Hild and Osric, and Wren a 6th-level magic-user with `spell`."""
    game = battle(
        roster=(HILD, OSRIC, WREN),
        template_id=GOLEM,
        count=1,
        distance=5,
        spells={WREN[0]: (spell,)},
        levels={WREN[0]: 6},
    )
    hold_monsters(game)
    return game


def _expected(save: SavingThrowRolledEvent, hit: DamageDealtEvent, *, flammable: bool) -> int:
    total = sum(hit.rolls)
    amount = total // 2 if save.code == "combat.save.passed" else total
    return amount + (len(hit.rolls) if flammable else 0)


class TestAreaFire:
    def test_a_fire_ball_takes_two_off_the_save_and_adds_a_point_per_die(self):
        game = _area_fight("fire_ball")
        golem = _golem_id(game)
        wren = named(game, WREN[0])

        events = play(
            game,
            declare(
                wren, "cast", spell_id="fire_ball", spell_mode="damage", target_group_id=game.encounter.groups[0].id
            ),
        )

        (save,) = _saves_by(events, golem)
        assert save.modifier == -2
        (hit,) = _dealt_to(events, golem)
        assert "fire" in hit.keys and len(hit.rolls) == 6
        assert hit.amount == _expected(save, hit, flammable=True)

    def test_a_wand_of_fire_balls_does_the_same(self):
        game = _area_fight("fire_ball")
        golem = _golem_id(game)
        wren = named(game, WREN[0])
        fallen.grant(game, WREN[0], "wand_of_fire_balls")
        wand = next(
            item
            for item in game.member(wren).inventory.items
            if getattr(item, "template_id", None) == "wand_of_fire_balls"
        )

        events = play(
            game, declare(wren, "use_item", item_id=wand.instance_id, target_group_id=game.encounter.groups[0].id)
        )

        (save,) = _saves_by(events, golem)
        assert save.modifier == -2
        (hit,) = _dealt_to(events, golem)
        assert "fire" in hit.keys and hit.rolls
        assert hit.amount == _expected(save, hit, flammable=True)

    def test_a_lightning_bolt_is_not_fire(self):
        """A guard: another element takes nothing off the save and adds nothing to the damage."""
        game = _area_fight("lightning_bolt")
        golem = _golem_id(game)
        wren = named(game, WREN[0])

        events = play(
            game,
            declare(
                wren,
                "cast",
                spell_id="lightning_bolt",
                spell_mode="damage",
                target_group_id=game.encounter.groups[0].id,
            ),
        )

        (save,) = _saves_by(events, golem)
        assert save.modifier == 0
        (hit,) = _dealt_to(events, golem)
        assert hit.amount == _expected(save, hit, flammable=False)


class TestDraws:
    def test_the_ability_draws_nothing(self):
        """The same fire ball at a golem with and without the ability makes the same draws."""
        with_ability = _area_fight("fire_ball")
        without = _area_fight("fire_ball")
        golem = without.combatant(_golem_id(without))
        golem.template = golem.template.model_copy(
            update={"abilities": tuple(a for a in golem.template.abilities if a.tag != "flammable")}
        )

        for game in (with_ability, without):
            wren = named(game, WREN[0])
            play(
                game,
                declare(
                    wren, "cast", spell_id="fire_ball", spell_mode="damage", target_group_id=game.encounter.groups[0].id
                ),
            )

        assert with_ability.streams.export_states() == without.streams.export_states()

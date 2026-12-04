"""Tests for a reduction per damage die, such as *resist fire*'s, and how it meets a save that halves the damage.

The OSE SRD's Resist Fire page says fire-based damage "Is reduced by 1 point per damage die rolled. (Each die inflicts a
minimum of 1 damage.)" *Resist cold*, the ring of fire resistance, and the potion of fire resistance take the same
step in `deal_damage`. When a save halves the damage, the reduction comes off each die first and the halved total
rounds down, and a half that comes to 0 deals no damage. Without a reduction, a halved amount is what it was when each
caller halved the total itself.
"""

import pytest

import test_fallen_targets as fallen
from osrlib.core.combat import DamageSource, deal_damage, resolve_breath
from osrlib.core.dice import RollResult
from osrlib.core.effects import ActiveModifier
from osrlib.core.events import DamageDealtEvent, SavingThrowRolledEvent
from osrlib.core.items import MagicItemInstance
from osrlib.crawl.commands import UseItem
from positions_fixtures import HILD, OSRIC, SEEDS, WREN, battle, declare, hold_monsters, named, play
from test_casting import MASTER_SEED, Harness, build_caster
from test_magic_items import session_with_item

FIRE = DamageSource(keys=("magic",), element="fire", magical=True, kind="spell")
ROLLS = (3, 1, 6, 1, 2, 1)


def _reduced(rolls: tuple[int, ...], per_die: int = 1) -> int:
    return sum(max(1, die - per_die) for die in rolls)


def _dealt(events, target_id: str | None = None) -> list[DamageDealtEvent]:
    return [
        event
        for event in events
        if isinstance(event, DamageDealtEvent) and (target_id is None or event.target_id == target_id)
    ]


def _warded(spell_id: str):
    """A fighter that a 4th-level cleric warded with `spell_id`, and the harness they stand in."""
    harness = Harness()
    cleric = build_caster("cleric", 4, memorized=(spell_id,))
    ally = build_caster("fighter", 6, name="ally")
    harness.add(cleric, ally)
    harness.cast(cleric, spell_id, "resist", targets=[ally])
    return harness, ally


class TestEachDieKeepsOne:
    def test_resist_fire_takes_one_from_each_die_above_one(self):
        _, ally = _warded("resist_fire")

        (hit,) = _dealt(deal_damage(ally, sum(ROLLS), source=FIRE, rolls=ROLLS))

        assert hit.amount == 2 + 1 + 5 + 1 + 1 + 1

    def test_resist_cold_does_the_same_for_cold(self):
        _, ally = _warded("resist_cold")
        cold = DamageSource(element="cold", kind="breath")

        (hit,) = _dealt(deal_damage(ally, sum(ROLLS), source=cold, rolls=ROLLS))
        (unwarded,) = _dealt(deal_damage(ally, sum(ROLLS), source=FIRE, rolls=ROLLS))

        assert hit.amount == _reduced(ROLLS)
        assert unwarded.amount == sum(ROLLS), "resist cold doesn't touch fire"

    def test_the_ring_of_fire_resistance(self):
        harness = Harness()
        ally = harness.add(build_caster("fighter", 6, name="ally"))
        ally.inventory.rings.append(
            MagicItemInstance(instance_id="magic-item-0001", template_id="ring_of_fire_resistance")
        )

        (hit,) = _dealt(deal_damage(ally, sum(ROLLS), source=FIRE, rolls=ROLLS))

        assert hit.amount == _reduced(ROLLS)

    def test_the_potion_of_fire_resistance(self):
        session, member, potion = session_with_item("potion_of_fire_resistance")
        assert session.execute(UseItem(character_id=member.id, item_id=potion.instance_id)).accepted
        member.max_hp = member.current_hp = 40

        (hit,) = _dealt(deal_damage(member, sum(ROLLS), source=FIRE, rolls=ROLLS))

        assert hit.amount == _reduced(ROLLS)

    def test_a_flat_bonus_stays_whole(self):
        """The reduction comes off the dice, so a modifier on the roll, such as a flaming sword's +1, stays whole."""
        _, ally = _warded("resist_fire")

        (hit,) = _dealt(deal_damage(ally, 6 + 1, source=FIRE, rolls=(6,)))

        assert hit.amount == 5 + 1


class TestHalvedBySave:
    def test_the_reduction_comes_off_each_die_before_the_halving(self):
        _, ally = _warded("resist_fire")

        (hit,) = _dealt(deal_damage(ally, sum(ROLLS), source=FIRE, rolls=ROLLS, halved_by_save=True))

        assert hit.amount == _reduced(ROLLS) // 2
        assert hit.rolls == ROLLS

    def test_without_a_reduction_the_half_rounds_down(self):
        _, ally = _warded("resist_cold")

        (hit,) = _dealt(deal_damage(ally, 7, source=FIRE, rolls=(4, 3), halved_by_save=True))

        assert hit.amount == 3

    @pytest.mark.parametrize(("spell_id", "rolls"), [("resist_fire", (2,)), ("resist_cold", (1,))])
    def test_a_half_of_zero_deals_nothing(self, spell_id, rolls):
        _, ally = _warded(spell_id)

        events = deal_damage(ally, sum(rolls), source=FIRE, rolls=rolls, halved_by_save=True)

        assert events == []
        assert ally.current_hp == ally.max_hp


def _hellhound_breath(ring: bool):
    """Breathe a 3-HD hellhound's 3d6 of fire at a fighter, across seeds, until the fighter saves; return the hit."""
    for seed in range(MASTER_SEED, MASTER_SEED + 60):
        harness = Harness(seed)
        hound = harness.monster("hellhound_3")
        ally = harness.add(build_caster("fighter", 6, name="ally"))
        if ring:
            ally.inventory.rings.append(
                MagicItemInstance(instance_id="magic-item-0001", template_id="ring_of_fire_resistance")
            )
        events = resolve_breath(hound, [ally], ruleset=harness.ruleset, stream=harness.streams.get("combat"))
        saves = [event for event in events if isinstance(event, SavingThrowRolledEvent)]
        if saves and saves[0].code == "combat.save.passed":
            return _dealt(events)
    pytest.fail("precondition: the fighter saved against the breath")


def _fire_ball_at(spell_id: str | None):
    """A 5th-level magic-user's *fire ball* at a fighter, across seeds, until the fighter saves; return the hit."""
    for seed in range(MASTER_SEED, MASTER_SEED + 60):
        harness = Harness(seed)
        caster = build_caster("magic_user", 5, spell_book=("fire_ball",), memorized=("fire_ball",))
        cleric = build_caster("cleric", 4, memorized=(spell_id,) if spell_id else ())
        ally = build_caster("fighter", 6, name="ally")
        harness.add(caster, cleric, ally)
        if spell_id:
            harness.cast(cleric, spell_id, "resist", targets=[ally])
        result = harness.cast(caster, "fire_ball", "damage", targets=[ally])
        saves = [event for event in result.events if isinstance(event, SavingThrowRolledEvent)]
        if saves and saves[0].code == "combat.save.passed":
            return _dealt(result.events)
    pytest.fail("precondition: the fighter saved against the fire ball")


class TestEachCallerThatHalves:
    def test_a_breath_without_a_reduction_halves_as_before(self):
        (hit,) = _hellhound_breath(ring=False)
        assert hit.amount == sum(hit.rolls) // 2

    def test_a_breath_at_a_ring_wearer_reduces_each_die_then_halves(self):
        (hit,) = _hellhound_breath(ring=True)
        assert hit.amount == _reduced(hit.rolls) // 2

    def test_a_fire_ball_without_a_reduction_halves_as_before(self):
        (hit,) = _fire_ball_at("resist_cold")
        assert hit.amount == sum(hit.rolls) // 2

    def test_a_fire_ball_at_a_warded_target_reduces_each_die_then_halves(self):
        (hit,) = _fire_ball_at("resist_fire")
        assert hit.amount == _reduced(hit.rolls) // 2

    def test_a_breath_whose_half_is_zero_deals_nothing(self, monkeypatch):
        monkeypatch.setattr(
            "osrlib.core.combat.roll",
            lambda expression, stream: RollResult(rolls=(1,), modifier=0, multiplier=1, total=1),
        )
        for seed in range(MASTER_SEED, MASTER_SEED + 60):
            harness = Harness(seed)
            hound = harness.monster("hellhound_3")
            ally = harness.add(build_caster("fighter", 6, name="ally"))
            events = resolve_breath(hound, [ally], ruleset=harness.ruleset, stream=harness.streams.get("combat"))
            if any(
                isinstance(event, SavingThrowRolledEvent) and event.code == "combat.save.passed" for event in events
            ):
                assert not _dealt(events)
                return
        pytest.fail("precondition: the fighter saved against the breath")

    def test_a_fire_ball_whose_half_is_zero_deals_nothing(self, monkeypatch):
        monkeypatch.setattr(
            "osrlib.core.spells.roll",
            lambda expression, stream: RollResult(rolls=(1,), modifier=0, multiplier=1, total=1),
        )
        for seed in range(MASTER_SEED, MASTER_SEED + 60):
            harness = Harness(seed)
            caster = build_caster("magic_user", 5, spell_book=("fire_ball",), memorized=("fire_ball",))
            ally = build_caster("fighter", 6, name="ally")
            harness.add(caster, ally)
            result = harness.cast(caster, "fire_ball", "damage", targets=[ally])
            if any(
                isinstance(event, SavingThrowRolledEvent) and event.code == "combat.save.passed"
                for event in result.events
            ):
                assert not _dealt(result.events)
                assert ally.id not in result.affected_ids
                return
        pytest.fail("precondition: the fighter saved against the fire ball")


def _wand_at_golem(*, ward: bool, saved: bool):
    """Wren's wand of fire balls at a wood golem, across battles, until the golem's save comes out as `saved`."""
    for first_seed in range(SEEDS.start, SEEDS.start + 40):
        game = battle(roster=(HILD, OSRIC, WREN), template_id="wood_golem", count=1, distance=5, first_seed=first_seed)
        hold_monsters(game)
        golem_id = game.encounter.groups[0].monster_ids[0]
        golem = game.combatant(golem_id)
        golem.max_hp = golem.current_hp = 200
        if ward:
            golem.stat_modifiers = (
                ActiveModifier(kind="damage_reduction_per_die", value=1, element="fire", effect_id="effect-9001"),
            )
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
        saves = [event for event in events if isinstance(event, SavingThrowRolledEvent) and event.target_id == golem_id]
        if saves and (saves[0].code == "combat.save.passed") == saved:
            return _dealt(events, golem_id)
    pytest.fail("precondition: the golem's save came out as wanted")


class TestTheWandAndTheWoodGolem:
    """A device's area damage halves inside `deal_damage`, and the golem's extra point per die comes after the half."""

    def test_an_unwarded_golem_that_saves_takes_half_then_a_point_per_die(self):
        (hit,) = _wand_at_golem(ward=False, saved=True)
        assert hit.amount == sum(hit.rolls) // 2 + len(hit.rolls)

    def test_a_warded_golem_that_saves_takes_the_reduced_half_then_a_point_per_die(self):
        (hit,) = _wand_at_golem(ward=True, saved=True)
        assert hit.amount == _reduced(hit.rolls) // 2 + len(hit.rolls)

    def test_a_warded_golem_that_fails_takes_the_reduced_dice_then_a_point_per_die(self):
        (hit,) = _wand_at_golem(ward=True, saved=False)
        assert hit.amount == _reduced(hit.rolls) + len(hit.rolls)

    def test_a_wand_whose_half_is_zero_deals_nothing(self, monkeypatch):
        """Without the golem's extra point: a plain target, the device's half of a single 1 is 0 and deals nothing."""
        monkeypatch.setattr(
            "osrlib.crawl._magic_items.roll",
            lambda expression, stream: RollResult(rolls=(1,), modifier=0, multiplier=1, total=1),
        )
        for first_seed in range(SEEDS.start, SEEDS.start + 40):
            game = battle(roster=(HILD, OSRIC, WREN), template_id="ogre", count=1, distance=5, first_seed=first_seed)
            hold_monsters(game)
            ogre_id = game.encounter.groups[0].monster_ids[0]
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
            if any(
                isinstance(event, SavingThrowRolledEvent)
                and event.target_id == ogre_id
                and event.code == "combat.save.passed"
                for event in events
            ):
                assert not _dealt(events, ogre_id)
                return
        pytest.fail("precondition: the ogre saved against the wand")

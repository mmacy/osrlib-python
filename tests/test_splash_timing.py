"""When a thrown flask's second die of damage lands in a battle (#480).

The OSE SRD's splash weapon quality (Weapons and Armour): "On a successful attack, the container smashes and douses
the target with the liquid. The listed damage is inflicted for two rounds, as the liquid drips off." osrlib deals the
first die when the flask hits and the second at the end of the next round, so a target that survives the first die has
a round to act. The douse attaches on every hit that deals damage. When it comes due on a creature that has died, the
second die lands only when it still counts: on a regenerating creature that the element harms for good, such as a troll
under burning oil, however it fell. An ordinary corpse takes no second die. In 2.17.0 both dice landed in the round of
the hit, because the douse expired when that round's clock advanced.
"""

from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import DamageDealtEvent
from osrlib.crawl.commands import GrantItem, SpawnMonsters
from osrlib.crawl.session import GameSession
from positions_fixtures import HILD, OSRIC, battle, declare, group_id, hold_monsters, named, play
from test_fallen_targets import at_body, fell, fight, grant


def damage_to(events, target_id: str) -> list[DamageDealtEvent]:
    return [event for event in events if isinstance(event, DamageDealtEvent) and event.target_id == target_id]


def throw_until_it_hits(game: GameSession, item_id: str = "oil_flask") -> tuple[str, list]:
    """Hild throws flasks at the first monster until one hits, and returns that monster and the round's events."""
    target = game.encounter.groups[0].monster_ids[0]
    hild = named(game, HILD[0])
    for _ in range(20):
        events = play(game, declare(hild, "use_item", item_id=item_id, target_group_id=group_id(game)))
        if damage_to(events, target):
            return target, events
    raise AssertionError("precondition: a flask hit")


def flask_battle(
    template_id: str, item_id: str = "oil_flask", *, distance: int = 10, first_seed: int = 0
) -> GameSession:
    game = battle(roster=(HILD, OSRIC), template_id=template_id, count=1, distance=distance, first_seed=first_seed)
    assert game.execute(GrantItem(character_id=named(game, HILD[0]), item_id=item_id, quantity=20)).accepted
    hold_monsters(game)
    return game


class TestTheSecondDie:
    def test_it_lands_at_the_end_of_the_next_round(self):
        game = flask_battle("ogre")
        ogre, hit_round = throw_until_it_hits(game)
        assert has_condition(game.combatant(ogre), Condition.DEAD) is False, "precondition: the ogre survived the hit"

        (first,) = damage_to(hit_round, ogre)
        assert first.attacker_id == named(game, HILD[0])
        (second,) = damage_to(play(game), ogre)
        assert second.attacker_id is None
        assert "fire" in second.keys
        assert damage_to(play(game), ogre) == []

    def test_an_ordinary_target_the_first_die_kills_takes_no_second_die(self):
        """A far goblin keeps the battle running after the near one dies to the first die."""
        for first_seed in range(0, 60):
            game = flask_battle("goblin", first_seed=first_seed)
            assert game.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=120)).accepted
            hold_monsters(game)
            goblin, hit_round = throw_until_it_hits(game)
            if has_condition(game.combatant(goblin), Condition.DEAD):
                break
        else:
            raise AssertionError("precondition: a first die killed the goblin")
        assert len(damage_to(hit_round, goblin)) == 1

        assert damage_to(play(game), goblin) == []
        assert not game.ledger.active_on(goblin, "splash_douse")

    def test_a_regenerator_the_first_die_kills_for_good_takes_no_second_die(self):
        """Oil that kills a standing 1 hp hulk for good leaves an ordinary corpse, which the douse doesn't burn.

        The troll's page says fire is "The only way to permanently kill a troll", so once it's dead for good, more fire
        changes nothing. In 2.18.0 the second die still landed on the body.
        """
        game = fight()
        hild = named(game, HILD[0])
        assert game.execute(GrantItem(character_id=hild, item_id="oil_flask", quantity=20)).accepted
        hulk, hit_round = throw_until_it_hits(game)
        assert has_condition(game.combatant(hulk), Condition.DEAD), "precondition: the first die felled the hulk"
        assert "combat.death.permanent" in [event.code for event in hit_round]

        assert damage_to(play(game), hulk) == []


class TestAFlaskAtABody:
    def test_an_ordinary_corpse_burns_once(self):
        """A hulk that doesn't regenerate burns on the throw, and the douse finds nothing to burn a round later."""
        game = fight(regenerates=False, hp=40)
        body = fell(game)
        grant(game, HILD[0], "oil_flask")

        first = damage_to(play(game, at_body(game, HILD[0], "use_item", body, item_id="oil_flask")), body)
        second = damage_to(play(game), body)

        assert len(first) == 1 and first[0].attacker_id == named(game, HILD[0])
        assert second == []

    def test_a_regenerators_body_felled_by_a_sword_burns_twice(self):
        """A hulk that a sword felled burns on the throw and at the end of the next round."""
        game = fight(hp=40)
        body = fell(game)
        grant(game, HILD[0], "oil_flask")

        (first,) = damage_to(play(game, at_body(game, HILD[0], "use_item", body, item_id="oil_flask")), body)
        (second,) = damage_to(play(game), body)

        assert first.attacker_id == named(game, HILD[0]) and second.attacker_id is None
        assert first.non_regenerable and second.non_regenerable

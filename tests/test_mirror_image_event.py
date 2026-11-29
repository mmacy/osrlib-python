"""Acceptance tests for the player event that says an attack destroyed a mirror image (#557).

The OSE SRD's Mirror Image page: "1d4 illusory images of the caster appear", "The mirror images look and behave
exactly as the caster", and "Attacks on the caster: Destroy one of the mirror images (even if the attack misses)". The
attackers see the image they struck vanish, so the players get a `MirrorImageDestroyedEvent` that names the attacker
and the target. The page doesn't say that anyone can count the images, which look and behave exactly as the caster, so
the event doesn't say how many remain. In 2.16.0 the only event was the referee's `EffectTickedEvent`, so a weapon blow
at a target under the spell gave the players nothing, and a touch gave them only `magic.cast.no_effect`.
"""

import positions_fixtures
from osrlib.core.events import MirrorImageDestroyedEvent, Visibility
from osrlib.crawl.commands import GrantItem
from osrlib.crawl.events import player_copy
from positions_fixtures import HILD, TAM, battle, declare, group_id, hold_monsters, named, play, strike
from test_confused_member_weapon import mirror_images


def destroyed(events) -> list[MirrorImageDestroyedEvent]:
    return [event for event in events if isinstance(event, MirrorImageDestroyedEvent)]


class TestTheEvent:
    def test_a_members_blow_at_an_npc_under_mirror_image(self):
        game = battle(roster=(HILD,), distance=5, npc_party=True)
        hold_monsters(game)
        hild = named(game, HILD[0])
        npc = game.encounter.groups[0].monster_ids[0]
        mirror_images(game, npc)

        events = play(game, strike(game, hild))

        (event,) = destroyed(events)
        assert (event.attacker_id, event.target_id) == (hild, npc)
        assert event.visibility is Visibility.PLAYER
        assert player_copy(event) == event
        assert "images" not in MirrorImageDestroyedEvent.model_fields

    def test_a_touch_spell_at_an_npc_under_mirror_image(self):
        game = battle(roster=(TAM, HILD), distance=5, npc_party=True, spells={TAM[0]: ("cure_light_wounds",)})
        hold_monsters(game)
        tam = named(game, TAM[0])
        npc = game.encounter.groups[0].monster_ids[0]
        mirror_images(game, npc)
        cast = declare(tam, "cast", spell_id="cure_light_wounds", spell_mode="harm", reversed=True, targets=(npc,))

        (event,) = destroyed(play(game, cast))

        assert (event.attacker_id, event.target_id) == (tam, npc)

    def test_a_thrown_flask_at_an_npc_under_mirror_image(self):
        game = battle(roster=(HILD,), distance=5, npc_party=True)
        hold_monsters(game)
        hild = named(game, HILD[0])
        assert game.execute(GrantItem(character_id=hild, item_id="holy_water")).accepted
        npc = game.encounter.groups[0].monster_ids[0]
        mirror_images(game, npc)

        events = play(game, declare(hild, "use_item", item_id="holy_water", target_group_id=group_id(game)))

        assert [(event.attacker_id, event.target_id) for event in destroyed(events)] == [(hild, npc)]

    def test_a_staffs_strike_at_an_npc_under_mirror_image(self, monkeypatch):
        monkeypatch.setitem(positions_fixtures.WEAPONS, TAM[0], ("staff_of_striking",))
        game = battle(roster=(TAM, HILD), distance=5, npc_party=True)
        hold_monsters(game)
        tam = named(game, TAM[0])
        (staff,) = game.member(tam).inventory.wielded
        npc = game.encounter.groups[0].monster_ids[0]
        mirror_images(game, npc)

        events = play(game, declare(tam, "use_item", item_id=staff.instance_id, target_group_id=group_id(game)))

        assert [(event.attacker_id, event.target_id) for event in destroyed(events)] == [(tam, npc)]

    def test_a_monsters_blow_at_a_member_under_mirror_image(self):
        game = battle(roster=(HILD,), distance=5, count=1)
        hild = named(game, HILD[0])
        goblin = game.encounter.groups[0].monster_ids[0]
        mirror_images(game, hild).state["images"] = 4

        for _ in range(10):
            events = play(game)
            if destroyed(events):
                break

        assert (destroyed(events)[0].attacker_id, destroyed(events)[0].target_id) == (goblin, hild)

    def test_the_referees_record_is_still_there(self):
        game = battle(roster=(HILD,), distance=5, npc_party=True)
        hold_monsters(game)
        npc = game.encounter.groups[0].monster_ids[0]
        mirror_images(game, npc)

        events = play(game, strike(game, named(game, HILD[0])))

        ticks = [event for event in events if event.code == "effects.effect.ticked" and event.kind == "mirror_image"]
        assert len(ticks) == 1 and ticks[0].visibility is Visibility.REFEREE
        assert events.index(destroyed(events)[0]) < events.index(ticks[0])

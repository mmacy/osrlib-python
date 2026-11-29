"""Acceptance tests for a touch spell's attack on a target under *mirror image* (#471).

The OSE SRD's Mirror Image page says "Attacks on the caster: Destroy one of the mirror images (even if the attack
misses)". The reversed *cure light wounds* says "In combat, a melee attack roll is required". In a battle, osrlib
reads the touch as an attack on the caster: it destroys one image, makes no attack roll, and has no effect on the
target, as a weapon attack, a staff's strike, and a thrown flask do. The spell is cast all the same, so the caster's
memorized copy or the scroll's spell is spent. In 2.16.0 the touch rolled its attack and ignored the images.
"""

from osrlib.core.effects import EffectDefinition
from osrlib.core.events import EffectTickedEvent
from osrlib.core.items import MagicItemInstance
from osrlib.core.spells import MemorizedSpell, memorize_spells
from osrlib.crawl.battle import MonsterAction
from osrlib.crawl.session import GameSession
from positions_fixtures import HILD, TAM, attacks_by, battle, declare, group_id, hold_monsters, named, play
from test_retreating_defender import SMITE_ADVENTURE


def mirror_images(game: GameSession, target_id: str):
    """Give `target_id` two mirror images, and return the effect that holds them."""
    images, _ = game.ledger.attach(
        EffectDefinition(kind="mirror_image", params={}),
        target_id,
        clock=game.clock,
        allocator=game.allocator,
        registry=game.registry(),
    )
    assert images is not None
    images.state["images"] = 2
    return images


def image_ticks(events, target_id: str) -> list[EffectTickedEvent]:
    return [
        event
        for event in events
        if isinstance(event, EffectTickedEvent) and event.kind == "mirror_image" and event.target_ref == target_id
    ]


class TestAPartyMembersTouch:
    def test_a_cast_at_an_npc_under_mirror_image_destroys_an_image(self):
        game = battle(roster=(TAM, HILD), distance=5, npc_party=True, spells={TAM[0]: ("cure_light_wounds",)})
        hold_monsters(game)
        tam = named(game, TAM[0])
        npc = game.encounter.groups[0].monster_ids[0]
        images = mirror_images(game, npc)
        hit_points = game.combatant(npc).current_hp
        cast = declare(tam, "cast", spell_id="cure_light_wounds", spell_mode="harm", reversed=True, targets=(npc,))

        events = play(game, cast)

        assert attacks_by(events, tam) == []
        assert len(image_ticks(events, npc)) == 1
        assert images.state["images"] == 1
        assert game.combatant(npc).current_hp == hit_points
        assert not game.member(tam).memorized_spells, "the copy is spent, as for any cast"

    def test_a_touch_read_from_a_scroll_destroys_an_image(self):
        game = battle(roster=(TAM, HILD), distance=5, npc_party=True, adventure=SMITE_ADVENTURE, light=True)
        hold_monsters(game)
        tam = named(game, TAM[0])
        scroll = MagicItemInstance(
            instance_id="magic-item-9001",
            template_id="spell_scroll_1",
            state={"spell_list": "cleric", "spells": ("smite",)},
            identified=True,
        )
        game.member(tam).inventory.items.append(scroll)
        npc = game.encounter.groups[0].monster_ids[0]
        images = mirror_images(game, npc)
        hit_points = game.combatant(npc).current_hp
        read = declare(
            tam,
            "use_item",
            item_id=scroll.instance_id,
            spell_id="smite",
            spell_mode="harm",
            targets=(npc,),
            target_group_id=group_id(game),
        )

        events = play(game, read)

        assert attacks_by(events, tam) == []
        assert images.state["images"] == 1
        assert game.combatant(npc).current_hp == hit_points
        assert scroll not in game.member(tam).inventory.items, "the scroll's one spell is spent"

    def test_the_last_image_goes_and_the_effect_is_released(self):
        game = battle(roster=(TAM, HILD), distance=5, npc_party=True, spells={TAM[0]: ("cure_light_wounds",)})
        hold_monsters(game)
        tam = named(game, TAM[0])
        npc = game.encounter.groups[0].monster_ids[0]
        mirror_images(game, npc).state["images"] = 1
        cast = declare(tam, "cast", spell_id="cure_light_wounds", spell_mode="harm", reversed=True, targets=(npc,))

        events = play(game, cast)

        assert attacks_by(events, tam) == []
        assert not game.ledger.active_on(npc, "mirror_image")


class _CastSmiteAt:
    """A policy in which one NPC casts `smite` at one member and the others do nothing."""

    def __init__(self, npc_id: str, target_id: str):
        self.npc_id, self.target_id = npc_id, target_id

    def choose(self, session, group, stream):
        return [
            MonsterAction(
                monster_id=self.npc_id, kind="npc_cast", target_id=self.target_id, spell_id="smite", spell_mode="harm"
            )
        ]


class TestAnNpcsTouch:
    def test_a_cast_at_a_member_under_mirror_image_destroys_an_image(self):
        game = battle(distance=5, npc_party=True, adventure=SMITE_ADVENTURE, first_seed=26)
        group = game.encounter.groups[0]
        npcs = [game.combatant(npc_id) for npc_id in group.monster_ids]
        cleric = max((npc for npc in npcs if npc.class_id == "cleric"), key=lambda npc: npc.level)
        assert cleric.level >= 2, "precondition: a cleric with a 1st-level slot"
        assert memorize_spells(
            cleric, cleric.definition, game.effective_spells, [MemorizedSpell(spell_id="smite")]
        ).accepted
        hild = named(game, HILD[0])
        images = mirror_images(game, hild)
        hit_points = game.member(hild).current_hp
        game.action_policies[group.id] = _CastSmiteAt(cleric.id, hild)

        events = play(game)

        assert attacks_by(events, cleric.id) == []
        assert len(image_ticks(events, hild)) == 1
        assert images.state["images"] == 1
        assert game.member(hild).current_hp == hit_points
        assert not cleric.memorized_spells, "the copy is spent, as for any cast"

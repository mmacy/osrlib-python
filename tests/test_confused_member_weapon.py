"""Acceptance tests for a confused party member's blow, which is made with the weapon they wield (#455).

The OSE SRD's Confusion page gives a confused subject's behaviour as "Attack caster's group" or "Attack subject's
group" and says nothing about the weapon. osrlib reads the blow as one ordinary melee attack with the wielded weapon a
member attacks with at 5' when no weapon is named: the first wielded weapon with the `melee` quality. A member who
wields none strikes unarmed. In 2.14.0 every confused blow was unarmed.

Every member here has ability scores of 10, so no ability modifier reaches the attack roll.
"""

import pytest

import positions_fixtures
from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.items import MagicItemInstance
from osrlib.crawl.commands import GrantItem
from osrlib.crawl.events import ItemIdentifiedEvent
from osrlib.crawl.session import GameSession
from positions_fixtures import (
    AELIN,
    HILD,
    OSRIC,
    TAM,
    WREN,
    attach,
    attacks_by,
    battle,
    declare,
    group_id,
    hold_monsters,
    named,
    play,
    strike,
)


def _confusion(outcome: str) -> EffectDefinition:
    """A confusion whose every behaviour roll gives `outcome`, and which never lets its victim re-save."""
    return EffectDefinition(
        kind="confusion",
        condition=Condition.CONFUSED,
        permanent=True,
        params={
            "behaviour_dice": "1d6",
            "behaviour_table": (f"1-6:{outcome}",),
            "resave_category": "spells",
            "resave_hd_min_count": 99,
        },
    )


AT_THE_FOES = _confusion("attack_caster_group")
AT_THE_PARTY = _confusion("attack_own_group")

BRYN = ("Bryn", "fighter")
"""A fighter the fixtures arm with nothing, so a test can name her weapon in `WEAPONS`."""


INVISIBLE = EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE)
WEAKENED = EffectDefinition(kind="weakness", condition=Condition.WEAKENED, permanent=True)
BLIND = EffectDefinition(kind="blindness", condition=Condition.BLIND, permanent=True)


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


def confused(game: GameSession, name: str, definition: EffectDefinition) -> str:
    member_id = named(game, name)
    attach(game, definition, member_id)
    return member_id


class TestAConfusedMemberStrikesWithTheirWeapon:
    def test_a_blow_at_the_nearest_group_is_made_with_the_sword(self):
        game = battle(roster=(HILD,), distance=5)
        hild = confused(game, HILD[0], AT_THE_FOES)

        (blow,) = attacks_by(play(game), hild)

        assert blow.attack_name == "Sword"
        assert blow.defender_id in game.encounter.groups[0].monster_ids

    def test_a_blow_at_a_fellow_member_is_made_with_the_sword(self):
        game = battle(roster=(HILD, OSRIC), distance=30)
        hild = confused(game, HILD[0], AT_THE_PARTY)

        (blow,) = attacks_by(play(game), hild)

        assert blow.attack_name == "Sword"
        assert blow.defender_id == named(game, OSRIC[0])

    def test_a_magic_sword_adds_its_bonus_and_is_identified(self, monkeypatch):
        monkeypatch.setitem(positions_fixtures.WEAPONS, BRYN[0], ("sword_plus_1",))
        game = battle(roster=(BRYN,), distance=5)
        bryn = confused(game, BRYN[0], AT_THE_FOES)
        (sword,) = game.member(bryn).inventory.wielded

        events = play(game)

        (blow,) = attacks_by(events, bryn)
        assert blow.attack_name == "Sword +1"
        assert blow.modifier == 1
        assert any(
            isinstance(event, ItemIdentifiedEvent) and event.instance_id == sword.instance_id for event in events
        )

    def test_a_blow_at_a_group_engages_the_monster_it_strikes(self):
        """A melee attack on a monster breaks the *protection from evil* ban against it, a confused blow included."""
        game = battle(roster=(HILD,), distance=5)
        hild = confused(game, HILD[0], AT_THE_FOES)

        (blow,) = attacks_by(play(game), hild)

        assert blow.defender_id in game.battle.melee_engagements[hild]


class TestWhoCanStrike:
    def test_a_member_behind_the_front_rank_attacks_no_one(self):
        """Tam stands in the third rank of a 10' corridor, where an ordinary melee attack can't reach the goblins."""
        game = battle(distance=5)
        hold_monsters(game)
        tam = confused(game, TAM[0], AT_THE_FOES)

        assert attacks_by(play(game), tam) == []

    @pytest.mark.parametrize("state", [WEAKENED, BLIND], ids=["weakened", "blind"])
    @pytest.mark.parametrize("outcome", [AT_THE_FOES, AT_THE_PARTY], ids=["foes", "party"])
    def test_a_member_who_cannot_attack_makes_no_blow(self, state, outcome):
        game = battle(roster=(HILD, OSRIC), distance=5)
        hold_monsters(game)
        hild = confused(game, HILD[0], outcome)
        attach(game, state, hild)

        assert attacks_by(play(game), hild) == []

    def test_a_weakened_monster_makes_no_blow(self):
        game = battle(roster=(HILD,), distance=5)
        goblin = game.encounter.groups[0].monster_ids[0]
        attach(game, AT_THE_FOES, goblin)
        attach(game, WEAKENED, goblin)

        assert attacks_by(play(game), goblin) == []


class TestWhatAConfusedMemberWithoutAMeleeWeaponDoes:
    def test_a_member_with_only_a_bow_strikes_the_adjacent_group_unarmed(self):
        """A bow has no `melee` quality, so a blow at 5' is unarmed, as an attack declared there without a weapon is."""
        game = battle(roster=(AELIN,), distance=5)
        aelin = confused(game, AELIN[0], AT_THE_FOES)

        (blow,) = attacks_by(play(game), aelin)

        assert blow.attack_name == "unarmed"

    def test_a_member_with_only_a_bow_does_not_shoot_a_distant_group(self):
        game = battle(roster=(AELIN,), distance=30)
        aelin = confused(game, AELIN[0], AT_THE_FOES)

        assert attacks_by(play(game), aelin) == []

    def test_a_member_who_wields_nothing_strikes_unarmed(self):
        game = battle(roster=(WREN, HILD), distance=30)
        wren = confused(game, WREN[0], AT_THE_PARTY)

        (blow,) = attacks_by(play(game), wren)

        assert blow.attack_name == "unarmed"
        assert blow.defender_id == named(game, HILD[0])


class TestTheFellowAConfusedMemberAttacks:
    def test_a_fellow_under_mirror_image_loses_an_image_instead(self):
        game = battle(roster=(HILD, OSRIC), distance=30)
        hild = confused(game, HILD[0], AT_THE_PARTY)
        images = mirror_images(game, named(game, OSRIC[0]))

        events = play(game)

        assert attacks_by(events, hild) == []
        assert images.state["images"] == 1

    def test_an_invisible_fellow_is_never_the_target(self):
        game = battle(roster=(HILD, OSRIC), distance=30)
        hild = confused(game, HILD[0], AT_THE_PARTY)
        attach(game, INVISIBLE, named(game, OSRIC[0]))

        assert attacks_by(play(game), hild) == []

    def test_a_confused_monster_never_attacks_an_invisible_fellow(self):
        game = battle(roster=(HILD,), distance=30)
        goblin, other = game.encounter.groups[0].monster_ids
        attach(game, AT_THE_PARTY, goblin)
        attach(game, INVISIBLE, other)

        assert attacks_by(play(game), goblin) == []

    def test_a_magic_sword_whose_blow_destroys_an_image_stays_unidentified(self, monkeypatch):
        monkeypatch.setitem(positions_fixtures.WEAPONS, BRYN[0], ("sword_plus_1",))
        game = battle(roster=(BRYN, OSRIC), distance=30)
        bryn = confused(game, BRYN[0], AT_THE_PARTY)
        images = mirror_images(game, named(game, OSRIC[0]))

        events = play(game)

        assert attacks_by(events, bryn) == []
        assert images.state["images"] == 1
        assert not any(isinstance(event, ItemIdentifiedEvent) for event in events)


class TestWhatTheBlowDoesBeyondTheRoll:
    def test_an_invisible_member_who_strikes_becomes_visible(self):
        """The Invisibility page: "If the subject attacks or casts a spell, the invisibility is broken"."""
        game = battle(roster=(HILD,), distance=5)
        hild = confused(game, HILD[0], AT_THE_FOES)
        attach(game, INVISIBLE, hild)

        play(game)

        assert not has_condition(game.member(hild), Condition.INVISIBLE)

    def test_an_ordinary_attack_on_an_npc_under_mirror_image_loses_an_image(self):
        """The Mirror Image page: "Attacks on the caster: Destroy one of the mirror images"."""
        game = battle(roster=(HILD,), distance=5, npc_party=True)
        hild = named(game, HILD[0])
        npc = game.encounter.groups[0].monster_ids[0]
        images = mirror_images(game, npc)

        events = play(game, strike(game, hild))

        assert attacks_by(events, hild) == []
        assert images.state["images"] == 1


class TestOtherAttacksOnMirrorImages:
    """The Mirror Image page: "Attacks on the caster: Destroy one of the mirror images (even if the attack misses)"."""

    def test_a_staffs_charged_strike_destroys_an_image_and_spends_the_charge(self, monkeypatch):
        monkeypatch.setitem(positions_fixtures.WEAPONS, TAM[0], ("staff_of_striking",))
        game = battle(roster=(TAM, HILD), distance=5, npc_party=True)
        hold_monsters(game)
        tam = named(game, TAM[0])
        (staff,) = game.member(tam).inventory.wielded
        assert isinstance(staff, MagicItemInstance)
        charges = staff.charges_remaining
        images = mirror_images(game, game.encounter.groups[0].monster_ids[0])

        events = play(game, declare(tam, "use_item", item_id=staff.instance_id, target_group_id=group_id(game)))

        assert attacks_by(events, tam) == []
        assert images.state["images"] == 1
        assert staff.charges_remaining == charges - 1

    def test_a_thrown_flask_destroys_an_image_and_deals_no_damage(self, monkeypatch):
        opened = positions_fixtures.session

        def with_holy_water(*args, **kwargs):
            game = opened(*args, **kwargs)
            hild = game.party.members[0].id
            assert game.execute(GrantItem(character_id=hild, item_id="holy_water")).accepted
            return game

        monkeypatch.setattr(positions_fixtures, "session", with_holy_water)
        game = battle(roster=(HILD,), distance=5, npc_party=True)
        hold_monsters(game)
        hild = named(game, HILD[0])
        npc = game.encounter.groups[0].monster_ids[0]
        images = mirror_images(game, npc)
        hit_points = game.combatant(npc).current_hp

        events = play(game, declare(hild, "use_item", item_id="holy_water", target_group_id=group_id(game)))

        assert attacks_by(events, hild) == []
        assert images.state["images"] == 1
        assert not game.ledger.active_on(npc, "splash_douse")
        assert game.combatant(npc).current_hp == hit_points
        assert not any(getattr(item.template, "id", None) == "holy_water" for item in game.member(hild).inventory.items)

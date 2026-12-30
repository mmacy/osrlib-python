"""Acceptance tests for the fire that a burning torch, a flaming sword, and an area deal in a battle.

The OSE SRD's troll: "Fire and acid: Cannot regenerate damage from these sources. The only way to permanently kill a
troll." and "Fear of fire: Morale 8 when attacked with fire or acid." Its torch: "When lit, casts light in a 30'
radius", and its weapon table lists the torch as a 1d4 melee weapon. The yellow mould's page says "a burning torch
does 1d4 damage" against a creature that only fire harms.
"""

import json
from pathlib import Path

import pytest

import positions_fixtures
import test_fallen_targets as fallen
from osrlib.core.effects import Condition
from osrlib.core.events import AttackRolledEvent, DamageAbsorbedEvent, DamageDealtEvent
from osrlib.core.items import MagicItemInstance
from osrlib.crawl.battle import preview_battle_round
from osrlib.crawl.commands import (
    DamageMember,
    DropItems,
    EngageBattle,
    GiveItems,
    RemoveMember,
    SessionMode,
    SetMemberCondition,
    TakeItems,
    UnequipItem,
    UseItem,
)
from osrlib.crawl.events import player_copy
from osrlib.crawl.session import GameSession
from osrlib.crawl.views import build_player_view
from osrlib.persistence import load_game
from positions_fixtures import HILD, OSRIC, battle, declare, hold_monsters, named, plan, play, refused, strike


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


FLAMING = "sword_plus_1_flaming"
LIGHT_SWORD = "sword_plus_1_light"


def _armed(monkeypatch, sword: str = FLAMING) -> None:
    monkeypatch.setitem(positions_fixtures.WEAPONS, HILD[0], (sword,))


def _sword(game: GameSession, name: str = HILD[0]):
    member = game.member(named(game, name))
    return next(item for item in member.inventory.wielded if isinstance(item, MagicItemInstance))


def _flames(game: GameSession) -> list:
    return [
        effect
        for effect in game.ledger.effects
        if effect.definition.kind == "light" and effect.definition.params.get("source") == "sword"
    ]


def _sword_fight(monkeypatch, template_id: str = "troll", *, sword: str = FLAMING) -> GameSession:
    _armed(monkeypatch, sword)
    game = battle(roster=(HILD,), template_id=template_id, count=1, distance=5)
    hold_monsters(game)
    return game


def _command(game: GameSession, name: str = HILD[0]) -> list:
    return play(game, declare(named(game, name), "use_item", item_id=_sword(game, name).instance_id))


class TestTheSwordCommandOutsideABattle:
    @pytest.mark.parametrize("sword", [FLAMING, LIGHT_SWORD])
    def test_the_command_lights_the_sword_for_a_round_and_a_second_puts_it_out(self, monkeypatch, sword):
        _armed(monkeypatch, sword)
        game = positions_fixtures.session(3, (HILD,))
        hild = named(game, HILD[0])
        instance = _sword(game)
        assert game.party_light() == (False, True), "precondition: the party has no light"
        before = game.clock.rounds

        lit = game.execute(UseItem(character_id=hild, item_id=instance.instance_id))

        assert lit.accepted
        codes = [event.code for event in lit.events]
        assert "items.item.identified" in codes and "exploration.light.lit" in codes
        assert game.clock.rounds == before + 1
        assert game.party_light()[0]
        (flame,) = _flames(game)
        assert flame.expires_round is None, "it blazes until commanded to cease"
        assert flame.definition.params["instance_id"] == instance.instance_id
        supplies = build_player_view(game).supplies
        assert supplies is not None and supplies.light_permanent and supplies.light_burning_rounds == 0

        out = game.execute(UseItem(character_id=hild, item_id=instance.instance_id))

        assert "exploration.light.extinguished" in [event.code for event in out.events]
        assert not _flames(game)
        assert not game.party_light()[0]

    @pytest.mark.parametrize("sword", [FLAMING, LIGHT_SWORD])
    def test_in_an_encounter_the_command_passes_the_round(self, monkeypatch, sword):
        _armed(monkeypatch, sword)
        game = battle(roster=(HILD,), template_id="goblin", count=1, distance=60, engage=False)
        assert game.mode is SessionMode.ENCOUNTER, "precondition: an encounter"
        before = game.clock.rounds

        result = game.execute(UseItem(character_id=named(game, HILD[0]), item_id=_sword(game).instance_id))

        assert result.accepted
        assert game.clock.rounds == before + 1
        assert len(_flames(game)) == 1

    def test_the_light_moves_with_a_given_sword_and_goes_out_when_it_is_dropped(self, monkeypatch):
        _armed(monkeypatch)
        game = positions_fixtures.session(3, (HILD, OSRIC))
        hild, osric = named(game, HILD[0]), named(game, OSRIC[0])
        instance = _sword(game)
        assert game.execute(UseItem(character_id=hild, item_id=instance.instance_id)).accepted
        assert game.execute(UnequipItem(character_id=hild, item_id=instance.instance_id)).accepted

        given = game.execute(GiveItems(character_id=hild, recipient_id=osric, item_ids=(instance.instance_id,)))

        assert given.accepted
        (flame,) = _flames(game)
        assert flame.target_ref == osric
        assert game.party_light()[0]

        dropped = game.execute(DropItems(character_id=osric, item_ids=(instance.instance_id,)))

        assert dropped.accepted
        assert "exploration.light.extinguished" in [event.code for event in dropped.events]
        assert not _flames(game)
        assert not game.party_light()[0]

    def test_the_light_stays_on_a_dead_bearer_and_moves_to_the_member_who_takes_the_sword(self, monkeypatch):
        """A light on a dead member lights nobody, and the sword's light follows it when it is taken."""
        _armed(monkeypatch)
        game = positions_fixtures.session(3, (HILD, OSRIC))
        hild, osric = named(game, HILD[0]), named(game, OSRIC[0])
        instance = _sword(game)
        assert game.execute(UseItem(character_id=hild, item_id=instance.instance_id)).accepted

        assert game.execute(DamageMember(character_id=hild, amount=1_000)).accepted

        (flame,) = _flames(game)
        assert flame.target_ref == hild
        assert not game.party_light()[0]

        assert game.execute(TakeItems(character_id=osric, from_id=hild, item_ids=(instance.instance_id,))).accepted

        (flame,) = _flames(game)
        assert flame.target_ref == osric
        assert game.party_light()[0]

    @pytest.mark.parametrize("give", [False, True])
    def test_a_bearer_who_leaves_takes_the_light_away_or_hands_it_on(self, monkeypatch, give):
        _armed(monkeypatch)
        game = positions_fixtures.session(3, (HILD, OSRIC))
        hild, osric = named(game, HILD[0]), named(game, OSRIC[0])
        assert game.execute(UseItem(character_id=hild, item_id=_sword(game).instance_id)).accepted

        left = game.execute(RemoveMember(character_id=hild, give_to=osric if give else None))

        assert left.accepted
        if give:
            (flame,) = _flames(game)
            assert flame.target_ref == osric
        else:
            assert not _flames(game), "the light leaves with the member, as every light a member carries does"


class TestTheFlamingSwordInABattle:
    def test_unlit_it_is_a_plain_sword_plus_1(self, monkeypatch):
        game = _sword_fight(monkeypatch)

        events = _first_hit(game)

        (rolled,) = [event for event in events if isinstance(event, AttackRolledEvent)]
        assert rolled.modifier == 1
        (hit,) = _dealt(events)
        assert hit.keys == ("magic",)
        assert not hit.non_regenerable

    def test_commanded_in_a_round_it_burns_from_the_next_round(self, monkeypatch):
        game = _sword_fight(monkeypatch)

        events = _command(game)

        codes = [event.code for event in events]
        assert "exploration.light.lit" in codes
        assert not [event for event in events if isinstance(event, AttackRolledEvent)], "the command is the action"
        hits = _first_hit(game)
        (rolled,) = [event for event in hits if isinstance(event, AttackRolledEvent)]
        assert rolled.modifier == 2, "+2 vs trolls, an attack bonus"
        (hit,) = _dealt(hits)
        assert hit.keys == ("magic", "fire")
        assert hit.non_regenerable
        assert game.combatant(hit.target_id).nonregen_damage == hit.amount

    def test_the_damage_bonus_stays_plus_1(self, monkeypatch):
        game = _sword_fight(monkeypatch)
        _command(game)

        (hit,) = _dealt(_first_hit(game))
        (dealt,) = [event for event in game.event_log if isinstance(event, DamageDealtEvent)]

        assert dealt.amount == hit.amount
        assert sum(dealt.rolls) + 1 == hit.amount or game.combatant(hit.target_id).current_hp == 0

    def test_a_second_command_puts_it_out(self, monkeypatch):
        game = _sword_fight(monkeypatch)
        _command(game)

        events = _command(game)

        assert "exploration.light.extinguished" in [event.code for event in events]
        (hit,) = _dealt(_first_hit(game))
        assert hit.keys == ("magic",)

    def test_it_is_plus_3_to_hit_undead(self, monkeypatch):
        game = _sword_fight(monkeypatch, "zombie")
        _command(game)

        (rolled,) = [event for event in _first_hit(game) if isinstance(event, AttackRolledEvent)]

        assert rolled.modifier == 3

    @pytest.mark.parametrize(("template_id", "harmed"), [("flame_salamander", False), ("red_dragon", True)])
    def test_magic_fire_against_fire_immunity(self, monkeypatch, template_id, harmed):
        """The salamander is immune to all fire. The red dragon only to nonmagical fire, so the sword harms it."""
        game = _sword_fight(monkeypatch, template_id)
        _command(game)

        events = _first_hit(game)

        assert bool(_dealt(events)) is harmed

    def test_the_command_is_a_candidate_and_the_preview_accepts_it(self, monkeypatch):
        game = _sword_fight(monkeypatch)
        declaration = declare(named(game, HILD[0]), "use_item", item_id=_sword(game).instance_id)

        preview = preview_battle_round(game, plan(game, declaration))

        assert not any(preview.rejections.values())

    def test_a_member_who_does_not_carry_the_sword_is_refused_at_no_cost(self, monkeypatch):
        _armed(monkeypatch)
        game = battle(roster=(HILD, OSRIC), template_id="troll", count=1, distance=5)
        hold_monsters(game)

        rejections = refused(game, declare(named(game, OSRIC[0]), "use_item", item_id=_sword(game).instance_id))

        assert rejections
        assert not _flames(game)

    def test_it_burns_a_fallen_regenerator(self, monkeypatch):
        """The regenerating bog hulk of `test_fallen_targets.py` has morale 12, so the fire doesn't rout its group."""
        _armed(monkeypatch)
        game = fallen.fight(roster=(HILD, OSRIC))
        _command(game)
        body = fallen.fell(game)

        events = play(game, fallen.at_body(game, HILD[0], "attack", body))

        (burn,) = fallen.damage_to(events, body)
        assert "fire" in burn.keys and burn.non_regenerable
        assert "combat.death.permanent" in [event.code for event in events]


class TestASwordLitInABattle:
    def test_its_light_lets_the_party_see_a_group_in_the_dark(self, monkeypatch):
        """Hild, a human fighter, has no infravision, so she sees a group 20' away only by a light."""
        _armed(monkeypatch)
        game = battle(roster=(HILD,), template_id="goblin", count=1, distance=20)
        hold_monsters(game)
        hild = named(game, HILD[0])
        (before,) = build_player_view(game).encounter.groups
        assert before.seen_by == (), "precondition: the group stands in the dark"

        _command(game)

        (after,) = build_player_view(game).encounter.groups
        assert after.seen_by == (hild,)
        assert game.party_light()[0]

    def test_a_hasted_member_burns_only_from_the_next_round(self, monkeypatch):
        """The command is the member's whole action, so *haste* gives no blow in the round it is spoken."""
        game = _sword_fight(monkeypatch)
        hild = named(game, HILD[0])
        positions_fixtures.attach(game, positions_fixtures.HASTE, hild)

        events = _command(game)

        assert not [event for event in events if isinstance(event, AttackRolledEvent)]
        assert _flames(game)


class TestAnUnidentifiedFlamingSword:
    def _record(self, monkeypatch, sword: str) -> list:
        """Hild strikes a fallen hulk with an unidentified `sword`, and the record of what the players see."""
        _armed(monkeypatch, sword)
        game = fallen.fight(roster=(HILD, OSRIC))
        assert not _sword(game).identified, "precondition: the sword is unidentified"
        body = fallen.fell(game)
        record: list = [build_player_view(game).model_dump(mode="json")]
        for _ in range(3):
            events = play(game, fallen.at_body(game, HILD[0], "attack", body))
            record.append([copy.model_dump(mode="json") for e in events if (copy := player_copy(e)) is not None])
            record.append(build_player_view(game).model_dump(mode="json"))
        return record

    def test_until_it_is_commanded_it_shows_as_any_sword_plus_1(self, monkeypatch):
        """Its blows at a body identify nothing, and deal what a sword +1's do, with no fire."""
        assert self._record(monkeypatch, FLAMING) == self._record(monkeypatch, "sword_plus_1")


SAVE_2_18_0 = Path(__file__).parent / "saves" / "sword_light_2.18.0.json"
"""Hild with a lit sword +1, light and Osric with an unlit flaming sword, exploring, saved by the osrlib 2.18.0 source.

Its light effect has no `instance_id` param, because 2.18.0 didn't record one."""


class TestASaveFrom2_18_0:
    def _game(self) -> GameSession:
        return load_game(json.loads(SAVE_2_18_0.read_text(encoding="utf-8")))

    def test_the_light_sword_still_burns_and_its_command_puts_it_out(self):
        game = self._game()
        hild = named(game, HILD[0])
        (flame,) = _flames(game)
        assert "instance_id" not in flame.definition.params, "precondition: the light names no sword"
        assert game.party_light()[0]

        out = game.execute(UseItem(character_id=hild, item_id=_sword(game).instance_id))

        assert "exploration.light.extinguished" in [event.code for event in out.events]
        assert not _flames(game)

    def test_the_old_light_does_not_light_the_flaming_sword(self):
        game = self._game()
        osric = named(game, OSRIC[0])

        lit = game.execute(UseItem(character_id=osric, item_id=_sword(game, OSRIC[0]).instance_id))

        assert "exploration.light.lit" in [event.code for event in lit.events]
        assert len(_flames(game)) == 2

    def test_the_old_light_never_belongs_to_a_flaming_sword_its_bearer_takes(self):
        """In 2.18.0 only the light sword's command lit a light, so the old light isn't the flaming sword's."""
        game = self._game()
        hild, osric = named(game, HILD[0]), named(game, OSRIC[0])
        flaming = _sword(game, OSRIC[0])
        assert game.execute(UnequipItem(character_id=osric, item_id=flaming.instance_id)).accepted
        assert game.execute(GiveItems(character_id=osric, recipient_id=hild, item_ids=(flaming.instance_id,))).accepted
        (old,) = _flames(game)

        lit = game.execute(UseItem(character_id=hild, item_id=flaming.instance_id))

        codes = [event.code for event in lit.events]
        assert "exploration.light.lit" in codes and "exploration.light.extinguished" not in codes
        assert old in _flames(game), "the light sword's old light still burns"
        new = [flame for flame in _flames(game) if flame is not old]
        assert [flame.definition.params["instance_id"] for flame in new] == [flaming.instance_id]


WREN = positions_fixtures.WREN


def _area_fight(*, count: int, regenerates: bool = True, warden: bool = True, spell: str = "fire_ball") -> GameSession:
    """Bog hulks at 5' from Hild and Osric, Wren a 6th-level magic-user with `spell`, and the warden 120' away."""
    game = battle(
        roster=(HILD, OSRIC, WREN),
        template_id="bog_hulk",
        count=count,
        distance=5,
        adventure=fallen.adventure(regenerates=regenerates),
        spells={WREN[0]: (spell, spell)},
        levels={WREN[0]: 6},
    )
    if warden:
        assert game.execute(fallen.SpawnMonsters(template_id="stone_warden", count_fixed=1, distance_feet=120)).accepted
    hold_monsters(game)
    return game


def _cast_at_hulks(game: GameSession, spell: str = "fire_ball") -> list:
    wren = named(game, WREN[0])
    return play(
        game, declare(wren, "cast", spell_id=spell, spell_mode="damage", target_group_id=game.encounter.groups[0].id)
    )


class TestAnAreaAtAGroupWithABody:
    def test_a_fire_ball_burns_a_fallen_regenerator_for_good(self):
        game = _area_fight(count=2)
        body = fallen.fell(game)

        events = _cast_at_hulks(game)

        (burn,) = fallen.damage_to(events, body)
        assert "fire" in burn.keys and burn.non_regenerable
        assert "combat.death.permanent" in [event.code for event in events]
        saves = [
            event
            for event in events
            if event.code.startswith("combat.save") and getattr(event, "target_id", None) == body
        ]
        assert not saves, "a body makes no saving throw"

    def test_an_ordinary_corpse_is_neither_a_target_nor_an_event(self):
        game = _area_fight(count=2, regenerates=False)
        body = fallen.fell(game)

        events = _cast_at_hulks(game)

        assert not [event for event in events if getattr(event, "target_id", None) == body]

    def test_a_body_already_dead_for_good_is_an_ordinary_corpse(self):
        """The troll's page: fire is "The only way to permanently kill a troll", so after that, fire changes nothing."""
        game = _area_fight(count=2)
        body = fallen.fell(game)
        assert "combat.death.permanent" in [event.code for event in _cast_at_hulks(game)], "precondition: burned"

        events = _cast_at_hulks(game)

        assert not [event for event in events if getattr(event, "target_id", None) == body]

    def test_a_lightning_bolt_does_not_reach_a_fallen_troll(self):
        """The hulk's regeneration, like the troll's, is blocked by fire and acid only."""
        game = _area_fight(count=2, spell="lightning_bolt")
        body = fallen.fell(game)

        events = _cast_at_hulks(game, "lightning_bolt")

        assert not fallen.damage_to(events, body)

    def test_a_body_takes_no_place_of_the_area_s_capacity(self):
        """A 20' radius in the 10' corridor covers 8 creatures. With 9 standing and 1 down, 8 standing are caught."""
        game = _area_fight(count=10)
        body = fallen.fell(game)
        hulks = game.encounter.groups[0].monster_ids

        events = _cast_at_hulks(game)

        caught = {event.target_id for event in _dealt(events) if event.target_id in hulks}
        assert body in caught
        assert len(caught - {body}) == 8

    def test_a_wand_of_fire_balls_burns_the_body(self):
        game = _area_fight(count=2)
        body = fallen.fell(game)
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

        (burn,) = fallen.damage_to(events, body)
        assert burn.non_regenerable
        assert "combat.death.permanent" in [event.code for event in events]

    def test_the_party_is_paid_once_for_a_troll_the_area_finishes(self):
        """The last hulk standing dies in the same blast that burns the fallen one, which ends the battle."""
        game = _area_fight(count=2, warden=False)
        body = fallen.fell(game)

        events = _cast_at_hulks(game)

        assert "combat.death.permanent" in [event.code for event in events]
        assert game.mode is not SessionMode.BATTLE, "precondition: the blast ended the battle"
        ids = [record.monster_id for record in game.defeated_monsters]
        assert sorted(ids) == sorted(game_ids := list(dict.fromkeys(ids)))
        assert body in game_ids

    @pytest.mark.parametrize("spell", ["fire_ball", "lightning_bolt"])
    def test_until_it_lands_the_players_cannot_tell_a_body_that_regenerates(self, spell):
        """The preview, the player view, and the refusals are the same for a regenerator's body and a goblin's."""

        def record(regenerates: bool) -> list:
            game = _area_fight(count=2, regenerates=regenerates, spell=spell)
            fallen.fell(game)
            wren = named(game, WREN[0])
            cast = declare(
                wren, "cast", spell_id=spell, spell_mode="damage", target_group_id=game.encounter.groups[0].id
            )
            return [
                build_player_view(game).model_dump(mode="json"),
                preview_battle_round(game, plan(game, cast)).model_dump(mode="json"),
                refused(game, declare(wren, "cast", spell_id=spell, spell_mode="nope", target_group_id="nobody")),
            ]

        assert record(True) == record(False)


class TestTheLastTorchLit:
    """A member who wields one torch and lights it holds it burning, with no torch left in the pack."""

    def _fight(self, monkeypatch) -> GameSession:
        monkeypatch.setitem(positions_fixtures.WEAPONS, HILD[0], ("torch",))
        game = battle(roster=(HILD,), template_id="troll", count=1, distance=5, light=True, spare_torches=0)
        hold_monsters(game)
        hild = game.member(named(game, HILD[0]))
        assert hild.inventory.carried_item("torch") is None, "precondition: the only torch burns"
        return game

    def test_the_member_swings_it_as_fire(self, monkeypatch):
        game = self._fight(monkeypatch)

        events = _first_hit(game)

        (rolled,) = [event for event in events if isinstance(event, AttackRolledEvent)]
        assert rolled.attack_name == "improvised"
        (hit,) = _dealt(events)
        assert hit.keys == ("fire",)
        assert len(hit.rolls) == 1 and 1 <= hit.rolls[0] <= 4

    def test_once_it_burns_out_the_member_strikes_unarmed(self, monkeypatch):
        """Six turns of battle is 360 rounds, so the test brings the torch's expiry forward to the next round."""
        game = self._fight(monkeypatch)
        (torch,) = [effect for effect in game.ledger.effects if effect.definition.params.get("source") == "torch"]
        torch.expires_round = game.clock.rounds + 1

        out = play(game)

        assert "exploration.light.expired" in [event.code for event in out]
        events = play(game, strike(game, named(game, HILD[0])))
        assert {e.attack_name for e in events if isinstance(e, AttackRolledEvent)} == {"unarmed"}
        refusals = fallen.refused(game, strike(game, named(game, HILD[0]), weapon_id="torch"))
        assert [code for code, _ in refusals] == ["battle.declaration.weapon_not_wielded"]


SAVE_TORCH_2_18_0 = Path(__file__).parent / "saves" / "last_torch_lit_2.18.0.json"
"""Hild, exploring, who wielded one torch and lit it, so she has a torch burning and none in her pack, saved by the
osrlib 2.18.0 source. Its light has no `in_hand` param, because 2.18.0 didn't record one."""


class TestATorchLitIn2_18_0:
    def _battle(self) -> GameSession:
        game = load_game(json.loads(SAVE_TORCH_2_18_0.read_text(encoding="utf-8")))
        assert game.execute(fallen.SpawnMonsters(template_id="troll", count_fixed=1, distance_feet=5)).accepted
        if game.mode is SessionMode.ENCOUNTER:
            assert game.execute(positions_fixtures.EngageBattle()).accepted
        assert game.mode is SessionMode.BATTLE, "precondition: a battle"
        hold_monsters(game)
        return game

    def test_naming_the_torch_swings_it_as_fire(self):
        game = self._battle()

        (hit,) = _dealt(_first_hit(game, weapon_id="torch"))

        assert hit.keys == ("fire",)

    def test_an_attack_that_names_no_weapon_is_unarmed(self):
        """The save doesn't say the torch was lit from the member's hand, so the default stays as 2.18.0 chose it."""
        game = self._battle()

        events = play(game, strike(game, named(game, HILD[0])))

        assert {e.attack_name for e in events if isinstance(e, AttackRolledEvent)} <= {"unarmed"}


class TestAnNpcAdventurersTorch:
    def test_its_blow_is_plain_1d4_because_an_npc_never_lights_one(self):
        """An NPC whose only wielded item is a torch swings it at Hild. No built-in kit wields a torch."""
        game = positions_fixtures.session(4, (HILD,))
        result = game.execute(positions_fixtures.SpawnNpcParty(party_kind="basic", count_fixed=1, distance_feet=5))
        (npc,) = game.npcs.values()
        assert positions_fixtures._opened(game, result, surprised=False, engage=True)
        torch = next(
            item
            for item in npc.inventory.items
            if getattr(item, "template", None) is not None and item.template.id == "torch"
        )
        npc.inventory.wielded = [torch]
        hild = game.member(named(game, HILD[0]))
        hits: list = []
        for _ in range(20):
            events = play(game)
            hits = [e for e in _dealt(events) if e.attacker_id == npc.id and e.target_id == hild.id]
            if hits:
                break
        assert hits, "precondition: the NPC landed a blow"
        assert hits[0].keys == ()


def _troll_fear_fight(*, adventure=None, spells=None) -> GameSession:
    """Two trolls 5' from Hild, Osric, and Wren, a 6th-level magic-user: one troll at 1 hp, the other at 200.

    The weak troll's death is a morale trigger, and the tough one stands, so its group checks morale that round.
    """
    game = battle(
        roster=(HILD, OSRIC, WREN),
        template_id="troll",
        count=2,
        distance=5,
        adventure=adventure,
        spells=spells,
        levels={WREN[0]: 6},
    )
    hold_monsters(game)
    weak, tough = game.encounter.groups[0].monster_ids
    game.combatant(weak).current_hp = 1
    game.combatant(tough).max_hp = 200
    game.combatant(tough).current_hp = 200
    return game


def _morale_scores(events) -> list[int]:
    return [event.score for event in events if event.code.startswith("combat.morale.")]


def _acid_ball():
    """A *fire ball* whose damage is acid, bundled by an adventure as `acid_ball`."""
    from osrlib.data import load_spells

    fire_ball = load_spells().get("fire_ball")
    (mode,) = fire_ball.modes
    effect = mode.effect.model_copy(update={"params": {**mode.effect.params, "element": "acid"}})
    return fire_ball.model_copy(
        update={
            "id": "acid_ball",
            "name": "Acid Ball",
            "modes": (mode.model_copy(update={"effect": effect}),),
            "overrides_applied": (),
        }
    )


class TestAreaFireAndTheTrollsFear:
    """The troll's page: "Fear of fire: Morale 8 when attacked with fire or acid." Its morale is otherwise 10."""

    def test_a_fire_ball_sets_off_the_fear(self):
        game = _troll_fear_fight(spells={WREN[0]: ("fire_ball",)})

        events = _cast_at_hulks(game)

        assert _morale_scores(events) and set(_morale_scores(events)) == {8}

    def test_a_wand_of_fire_balls_sets_off_the_fear(self):
        game = _troll_fear_fight()
        wren = named(game, WREN[0])
        fallen.grant(game, WREN[0], "wand_of_fire_balls")
        wand = game.member(wren).inventory.items[-1]

        events = play(
            game, declare(wren, "use_item", item_id=wand.instance_id, target_group_id=game.encounter.groups[0].id)
        )

        assert _morale_scores(events) and set(_morale_scores(events)) == {8}

    def test_a_group_that_held_two_checks_makes_none_under_fire(self):
        """The SRD Morale page: "If a monster makes two successful morale checks in an encounter, it will fight until
        killed". The fear of fire lowers the score of a check, and makes no check of its own."""
        game = _troll_fear_fight(spells={WREN[0]: ("fire_ball",)})
        game.encounter.groups[0].morale_checks_held = 2

        events = _cast_at_hulks(game)

        assert any(event.code == "combat.death.died" for event in events), "precondition: the weak troll died"
        assert _morale_scores(events) == []

    def test_a_lightning_bolt_does_not(self):
        game = _troll_fear_fight(spells={WREN[0]: ("lightning_bolt",)})

        events = _cast_at_hulks(game, "lightning_bolt")

        assert _morale_scores(events) and set(_morale_scores(events)) == {10}

    def test_acid_sets_off_the_fear_as_fire_does(self):
        from osrlib.core.spells import MemorizedSpell, memorize_spells
        from osrlib.data import load_classes

        acid = _acid_ball()
        adventure = positions_fixtures.corridor().model_copy(update={"spells": (acid,)})
        game = _troll_fear_fight(adventure=adventure)
        wren = game.member(named(game, WREN[0]))
        wren.spell_book = ("acid_ball",)
        memorize_spells(
            wren, load_classes().get("magic_user"), game.effective_spells, [MemorizedSpell(spell_id="acid_ball")]
        )

        events = _cast_at_hulks(game, "acid_ball")

        assert any("acid" in event.keys for event in _dealt(events)), "precondition: the acid landed"
        assert _morale_scores(events) and set(_morale_scores(events)) == {8}


class TestASwordLightInAHostileSave:
    @pytest.mark.parametrize("value", [7, [1, 2], True])
    def test_a_light_that_names_its_sword_by_no_string_is_refused_when_it_loads(self, value):
        """A light no command could reach would burn on for good, so the save is refused, as a bad radius is."""
        from osrlib.errors import ContentValidationError

        document = json.loads(SAVE_2_18_0.read_text(encoding="utf-8"))
        (effect,) = [
            effect
            for effect in document["payload"]["ledger"]["effects"]
            if effect["definition"]["params"].get("source") == "sword"
        ]
        effect["definition"]["params"]["instance_id"] = value

        with pytest.raises(ContentValidationError):
            load_game(document)

    def test_a_string_that_names_no_sword_loads_and_goes_out_on_the_next_command(self):
        document = json.loads(SAVE_2_18_0.read_text(encoding="utf-8"))
        (effect,) = [
            effect
            for effect in document["payload"]["ledger"]["effects"]
            if effect["definition"]["params"].get("source") == "sword"
        ]
        effect["definition"]["params"]["instance_id"] = "magic-item-bogus"
        game = load_game(document)

        result = game.execute(UseItem(character_id=named(game, OSRIC[0]), item_id=_sword(game, OSRIC[0]).instance_id))

        assert "exploration.light.extinguished" in [event.code for event in result.events]


def _torch_handed_over(monkeypatch, *, wielded: bool, how: str) -> GameSession:
    """Hild lights a torch, from the stack she wields or from her pack, and it goes to Osric, who wields nothing.

    `how` is `"give"` (`GiveItems`), `"take"` (`TakeItems` from a paralysed Hild), or `"battle"` (a `give_item`
    declaration). The hand-overs outside a battle come in the encounter, before the battle starts.
    """
    monkeypatch.setitem(positions_fixtures.WEAPONS, HILD[0], ("torch",) if wielded else ())
    monkeypatch.setitem(positions_fixtures.WEAPONS, OSRIC[0], ())
    game = battle(
        roster=(HILD, OSRIC),
        template_id="troll",
        count=1,
        distance=5,
        light=True,
        spare_torches=0 if wielded else 1,
        engage=how == "battle",
    )
    hild, osric = named(game, HILD[0]), named(game, OSRIC[0])
    (torch,) = [e for e in game.ledger.active_on(hild, "light") if e.definition.params.get("source") == "torch"]
    assert bool(torch.definition.params.get("in_hand")) is wielded, "precondition: lit in hand or from the pack"
    if how == "give":
        assert game.execute(GiveItems(character_id=hild, recipient_id=osric, item_ids=("torch",))).accepted
    elif how == "take":
        assert game.execute(SetMemberCondition(character_id=hild, condition=Condition.PARALYSED)).accepted
        assert game.execute(TakeItems(character_id=osric, from_id=hild, item_ids=("torch",))).accepted
    if how != "battle":
        assert game.execute(EngageBattle()).accepted
    hold_monsters(game)
    if how == "battle":
        play(game, declare(hild, "give_item", item_id="torch", targets=(osric,)))
    assert torch.target_ref == osric, "precondition: the torch's light went to Osric"
    return game


def _osric_hits(game: GameSession, **fields) -> list:
    osric = named(game, OSRIC[0])
    for _ in range(20):
        events = play(game, strike(game, osric, **fields))
        if any(isinstance(e, DamageDealtEvent) and e.target_id in game.encounter.groups[0].monster_ids for e in events):
            return events
    raise AssertionError("precondition: a swing landed")


class TestATorchHandedOverBurning:
    """The torch's light moves with its `in_hand` mark, so Osric fights with it as Hild would have."""

    @pytest.mark.parametrize("how", ["give", "take", "battle"])
    def test_a_torch_lit_in_hand_is_the_new_holder_s_default_weapon(self, monkeypatch, how):
        game = _torch_handed_over(monkeypatch, wielded=True, how=how)

        events = _osric_hits(game)

        (rolled,) = [e for e in events if isinstance(e, AttackRolledEvent) and e.attacker_id == named(game, OSRIC[0])]
        assert rolled.attack_name == "improvised"
        assert _dealt(events)[0].keys == ("fire",)

    @pytest.mark.parametrize("how", ["give", "take", "battle"])
    def test_a_torch_lit_from_the_pack_burns_only_when_named(self, monkeypatch, how):
        game = _torch_handed_over(monkeypatch, wielded=False, how=how)
        osric = named(game, OSRIC[0])

        default = _osric_hits(game)
        named_torch = _osric_hits(game, weapon_id="torch")

        (unarmed,) = [e for e in default if isinstance(e, AttackRolledEvent) and e.attacker_id == osric]
        assert unarmed.attack_name != "improvised"
        assert _dealt(default)[0].keys == ()
        assert _dealt(named_torch)[0].keys == ("fire",)


class TestATorchMarkInAHostileSave:
    @pytest.mark.parametrize("value", ["yes", 1, [], None])
    def test_an_in_hand_mark_that_is_not_true_or_false_is_refused_when_it_loads(self, monkeypatch, value):
        """The mark makes a torch the bearer's default weapon, so a value play can't read is refused at load."""
        from osrlib.errors import ContentValidationError
        from osrlib.persistence import save_game

        monkeypatch.setitem(positions_fixtures.WEAPONS, HILD[0], ("torch",))
        game = positions_fixtures.session(3, (HILD,), light=True, spare_torches=0)
        document = json.loads(json.dumps(save_game(game)))
        (effect,) = [
            effect
            for effect in document["payload"]["party_state"]["ledger"]["effects"]
            if effect["definition"]["params"].get("source") == "torch"
        ]
        assert effect["definition"]["params"]["in_hand"] is True, "precondition: the torch was lit in hand"
        assert load_game(json.loads(json.dumps(document))) is not None
        effect["definition"]["params"]["in_hand"] = value

        with pytest.raises(ContentValidationError):
            load_game(document)


def _torch_effects(game: GameSession, member_id: str) -> list:
    return [
        effect
        for effect in build_player_view(game).effects
        if effect.character_id == member_id and effect.light_source == "torch"
    ]


class TestTheViewShowsATorchInHand:
    """`MemberEffectView.in_hand` tells a client what an `attack` with no `weapon_id` swings."""

    @pytest.mark.parametrize("wielded", [True, False])
    def test_a_torch_lit_in_hand_and_one_lit_from_the_pack_show_apart(self, monkeypatch, wielded):
        """Hild lights the one torch she wields, or a torch from her pack. Only the first is her default weapon."""
        monkeypatch.setitem(positions_fixtures.WEAPONS, HILD[0], ("torch",) if wielded else ())
        game = positions_fixtures.session(3, (HILD,), light=True, spare_torches=0 if wielded else 1)

        (torch,) = _torch_effects(game, named(game, HILD[0]))

        assert torch.kind == "light"
        assert torch.in_hand is wielded

    def test_the_two_worlds_differ_only_in_that_mark(self, monkeypatch):
        def view(wielded: bool) -> dict:
            monkeypatch.setitem(positions_fixtures.WEAPONS, HILD[0], ("torch",) if wielded else ())
            game = positions_fixtures.session(3, (HILD,), light=True, spare_torches=0 if wielded else 1)
            return build_player_view(game).model_dump(mode="json")

        in_hand, from_pack = view(True), view(False)

        assert in_hand["effects"] != from_pack["effects"]
        assert [{**effect, "in_hand": False} for effect in in_hand["effects"]] == from_pack["effects"]
        assert {**in_hand, "effects": None} == {**from_pack, "effects": None}

    def test_other_lights_show_their_source_and_are_never_in_hand(self, monkeypatch):
        monkeypatch.setitem(positions_fixtures.WEAPONS, HILD[0], (FLAMING,))
        game = positions_fixtures.session(3, (HILD,))
        assert game.execute(UseItem(character_id=named(game, HILD[0]), item_id=_sword(game).instance_id)).accepted

        (light,) = [effect for effect in build_player_view(game).effects if effect.kind == "light"]

        assert (light.light_source, light.in_hand, light.light_radius_feet) == ("sword", False, 30)

    @pytest.mark.parametrize("how", ["give", "take", "battle"])
    def test_the_mark_shows_on_the_new_holder_after_a_hand_over(self, monkeypatch, how):
        game = _torch_handed_over(monkeypatch, wielded=True, how=how)

        (torch,) = _torch_effects(game, named(game, OSRIC[0]))

        assert torch.in_hand
        assert not _torch_effects(game, named(game, HILD[0]))

    def test_the_mark_shows_on_the_member_given_everything_by_one_who_leaves(self, monkeypatch):
        monkeypatch.setitem(positions_fixtures.WEAPONS, HILD[0], ("torch",))
        game = positions_fixtures.session(3, (HILD, OSRIC), light=True, spare_torches=0)
        hild, osric = named(game, HILD[0]), named(game, OSRIC[0])

        assert game.execute(RemoveMember(character_id=hild, give_to=osric)).accepted

        (torch,) = _torch_effects(game, osric)
        assert torch.in_hand

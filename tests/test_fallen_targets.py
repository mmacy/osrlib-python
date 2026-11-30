"""Acceptance tests for striking a fallen creature in a battle that is still running (#508).

The OSE SRD's troll: "Return from death: If killed (0hp), will regenerate and fight again in 2d6 rounds." and "Fire
and acid: Cannot regenerate damage from these sources. The only way to permanently kill a troll." In a battle that is
still running, a member's `attack`, thrown flask, or `damage` spell can name one fallen creature of a group that
hasn't fled in `targets`, and it then strikes that body, whether or not the body can get back up. A blow at a body
makes no attack roll. In 2.16.0 a declaration at a group whose only members were down was refused with
`battle.declaration.no_target`, and no declaration could reach a fallen creature among standing ones, so a party could
burn a fallen regenerator only with the second round of a flask thrown while it stood.

The bog hulk is the built-in goblin with fixed hit points and morale 12. The regenerating hulk has a `regeneration`
ability that revives it and that fire blocks. A stone warden 120' away keeps the battle running while the hulks are
down, and every group holds, so the monsters never strike.
"""

import pytest

import positions_fixtures
from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.events import AttackRolledEvent, DamageAbsorbedEvent, DamageDealtEvent, Visibility
from osrlib.core.items import MagicItemInstance
from osrlib.core.monsters import MonsterTemplate
from osrlib.core.spells import MemorizedSpell, memorize_spells
from osrlib.crawl.adventure import Adventure
from osrlib.crawl.battle import BattleCandidate, preview_battle_round
from osrlib.crawl.commands import GrantItem, SessionMode, SpawnMonsters
from osrlib.crawl.events import FallenStruckEvent, player_copy
from osrlib.crawl.session import GameSession
from osrlib.crawl.views import build_player_view
from osrlib.data import load_equipment, load_monsters, load_spells
from positions_fixtures import (
    AELIN,
    HILD,
    OSRIC,
    TAM,
    WREN,
    battle,
    corridor,
    declare,
    group_id,
    hold_monsters,
    named,
    plan,
    play,
    refused,
    strike,
)

REVIVE = "1d2+20"
"""A revival late enough that no hulk gets up during a test, unless the test waits for it."""


def _goblin_copy(monster_id: str, name: str, hp: int, *, regenerates: bool, revive: str = REVIVE) -> dict:
    goblin = load_monsters().get("goblin").model_dump()
    abilities = ()
    if regenerates:
        params = {"revive": revive, "blocked_by": ("fire", "acid")}
        abilities = ({"tag": "regeneration", "name": "Regeneration", "prose": "Gets back up.", "params": params},)
    return {
        **goblin,
        "id": monster_id,
        "name": name,
        "morale": 12,
        "hit_dice": {"count": 0, "fixed_hp": hp},
        "abilities": abilities,
    }


def _scorch() -> dict:
    """An adventure's own 1st-level cleric spell: 1d6 fire damage per level at one creature, save for half."""
    document = load_spells().get("magic_missile").model_dump(mode="json")
    (mode,) = load_spells().get("cure_light_wounds").model_dump(mode="json")["reversed_form"]["modes"]
    mode = {
        **mode,
        "key": "scorch",
        "display_name": "Scorch",
        "save": {"category": "spells", "modifier": 0, "on_save": "half"},
        "effect": {**mode["effect"], "params": {"dice_per_level": "1d6", "element": "fire"}},
    }
    return {
        **document,
        "id": "scorch",
        "name": "Scorch",
        "spell_list": "cleric",
        "modes": [mode],
        "reversed_form": None,
    }


def adventure(*, regenerates: bool = True, hp: int = 1, revive: str = REVIVE) -> Adventure:
    monsters = [
        MonsterTemplate.model_validate(
            _goblin_copy("bog_hulk", "Bog Hulk", hp, regenerates=regenerates, revive=revive)
        ),
        MonsterTemplate.model_validate(_goblin_copy("stone_warden", "Stone Warden", 2000, regenerates=False)),
    ]
    return Adventure.model_validate(
        {**corridor().model_dump(), "monsters": [m.model_dump() for m in monsters], "spells": [_scorch()]}
    )


def fight(
    *, roster=(HILD, OSRIC, TAM, WREN), count: int = 1, distance: int = 5, light: bool = False, **adventure_args
) -> GameSession:
    """The hulks at `distance`, and the warden 120' away, all holding. With `light`, the first member's torch burns."""
    game = battle(
        light=light,
        roster=roster,
        template_id="bog_hulk",
        count=count,
        distance=distance,
        adventure=adventure(**adventure_args),
        spells={TAM[0]: ("cure_light_wounds", "cure_light_wounds"), WREN[0]: ("magic_missile", "magic_missile")},
    )
    assert game.execute(SpawnMonsters(template_id="stone_warden", count_fixed=1, distance_feet=120)).accepted
    hold_monsters(game)
    return game


def grant(game: GameSession, name: str, item_id: str, quantity: int = 1) -> None:
    assert game.execute(GrantItem(character_id=named(game, name), item_id=item_id, quantity=quantity)).accepted


def fell(game: GameSession, index: int = 0) -> str:
    """Osric strikes the hulks until the one at `index` is down, and return its id. Each hulk dies to one hit."""
    hulk = game.encounter.groups[0].monster_ids[index]
    for _ in range(30):
        if has_condition(game.combatant(hulk), Condition.DEAD):
            return hulk
        play(game, strike(game, named(game, OSRIC[0])))
    raise AssertionError("precondition: the hulk fell")


def shoot_down(game: GameSession) -> str:
    """Wren's *magic missile* fells the first hulk, which dies to one hit, and return its id."""
    hulk = game.encounter.groups[0].monster_ids[0]
    wren = named(game, WREN[0])
    play(game, declare(wren, "cast", spell_id="magic_missile", spell_mode="missiles", targets=(hulk,)))
    assert has_condition(game.combatant(hulk), Condition.DEAD), "precondition: the missile felled the hulk"
    return hulk


def at_body(game: GameSession, name: str, action: str, body: str, **fields):
    return declare(named(game, name), action, target_group_id=group_id(game), targets=(body,), **fields)


def struck(events, body: str) -> list[FallenStruckEvent]:
    return [event for event in events if isinstance(event, FallenStruckEvent) and event.target_id == body]


def damage_to(events, body: str) -> list[DamageDealtEvent]:
    return [event for event in events if isinstance(event, DamageDealtEvent) and event.target_id == body]


def revives_within(game: GameSession, body: str, rounds: int) -> bool:
    for _ in range(rounds):
        if game.mode is not SessionMode.BATTLE:
            return False
        if any(event.code == "effects.regeneration.revived" for event in play(game)):
            return True
    return False


class TestBurningAFallenRegenerator:
    def test_burning_oil_kills_it_for_good(self):
        game = fight()
        body = fell(game)
        grant(game, HILD[0], "oil_flask")

        events = play(game, at_body(game, HILD[0], "use_item", body, item_id="oil_flask"))

        (blow,) = struck(events, body)
        assert (blow.character_id, blow.group_id, blow.item_id, blow.missile) == (
            named(game, HILD[0]),
            group_id(game),
            "oil_flask",
            True,
        )
        burn = damage_to(events, body)[0]
        assert burn.non_regenerable and "fire" in burn.keys
        assert "combat.death.permanent" in [event.code for event in events]
        assert not any(
            isinstance(event, AttackRolledEvent) and event.attacker_id == blow.character_id for event in events
        )
        assert game.member(named(game, HILD[0])).inventory.carried_item("oil_flask") is None

    def test_the_oil_burns_the_body_again_at_the_end_of_the_next_round(self):
        """The douse that deals the second round of damage expires at the end of the round after the throw (#480)."""
        game = fight(hp=40)
        body = fell(game)
        grant(game, HILD[0], "oil_flask")

        (first,) = damage_to(play(game, at_body(game, HILD[0], "use_item", body, item_id="oil_flask")), body)
        (second,) = damage_to(play(game), body)

        assert first.attacker_id == named(game, HILD[0])
        assert first.non_regenerable and second.non_regenerable
        assert game.combatant(body).nonregen_damage == first.amount + second.amount
        assert damage_to(play(game), body) == []

    def test_a_body_burned_for_good_never_gets_up(self):
        game = fight(revive="1d2")
        body = fell(game)
        grant(game, HILD[0], "oil_flask")
        play(game, at_body(game, HILD[0], "use_item", body, item_id="oil_flask"))

        assert not revives_within(game, body, 4)

    def test_a_burning_torch_burns_the_body(self, monkeypatch):
        """Hild, first in the marching order, has a torch burning (#550)."""
        monkeypatch.setitem(positions_fixtures.WEAPONS, HILD[0], ("sword", "torch"))
        game = fight(light=True)
        body = fell(game)

        events = play(game, at_body(game, HILD[0], "attack", body, weapon_id="torch"))

        (blow,) = struck(events, body)
        assert (blow.item_id, blow.missile) == ("torch", False)
        assert damage_to(events, body)[0].non_regenerable
        assert "fire" in damage_to(events, body)[0].keys

    def test_an_unlit_torch_deals_the_body_plain_damage(self, monkeypatch):
        monkeypatch.setitem(positions_fixtures.WEAPONS, HILD[0], ("sword", "torch"))
        game = fight()
        body = fell(game)

        events = play(game, at_body(game, HILD[0], "attack", body, weapon_id="torch"))

        (cut,) = damage_to(events, body)
        assert cut.keys == ()
        assert not cut.non_regenerable
        assert game.combatant(body).nonregen_damage == 0


class TestAWeaponBlowAtABody:
    def test_a_sword_blow_lands_without_a_roll_and_changes_nothing_lasting(self):
        game = fight()
        body = fell(game)
        hild = named(game, HILD[0])

        events = play(game, at_body(game, HILD[0], "attack", body))

        (blow,) = struck(events, body)
        assert blow.item_id == "sword"
        assert not [event for event in events if isinstance(event, AttackRolledEvent) and event.attacker_id == hild]
        (cut,) = damage_to(events, body)
        assert not cut.non_regenerable
        assert "combat.death.died" not in [event.code for event in events]
        assert game.combatant(body).current_hp == 0
        assert game.combatant(body).nonregen_damage == 0

    def test_the_body_still_gets_up(self):
        """A roll of 3 or 4 has the hulk up at the end of the second or third round after the round it died in."""
        game = fight(revive="1d2+2")
        body = fell(game)
        events = play(game, at_body(game, HILD[0], "attack", body))
        assert struck(events, body), "precondition: Hild struck the body"

        assert revives_within(game, body, 3)

    def test_a_body_among_standing_hulks_is_the_one_struck(self):
        game = fight(count=2)
        body = fell(game, 0)
        standing = game.encounter.groups[0].monster_ids[1]
        assert not has_condition(game.combatant(standing), Condition.DEAD), "precondition: the second hulk stands"

        events = play(game, at_body(game, HILD[0], "attack", body))

        assert struck(events, body)
        assert not damage_to(events, standing)

    def test_an_unidentified_magic_sword_stays_unidentified(self, monkeypatch):
        monkeypatch.setitem(positions_fixtures.WEAPONS, HILD[0], ("sword_plus_1",))
        game = fight()
        body = fell(game)
        (sword,) = game.member(named(game, HILD[0])).inventory.wielded
        assert isinstance(sword, MagicItemInstance) and not sword.identified, "precondition: an unidentified sword"

        events = play(game, at_body(game, HILD[0], "attack", body, weapon_id=sword.instance_id))

        assert not sword.identified
        (blow,) = struck(events, body)
        assert blow.item_names[sword.instance_id] == build_player_view(game).item_names[sword.instance_id]
        (cut,) = damage_to(events, body)
        # The mundane sword's damage: no `magic` key and no bonus, so the blow tells nothing of the enchantment.
        assert "magic" not in cut.keys
        assert cut.amount == sum(cut.rolls)

    def test_holy_water_at_a_body_that_isnt_undead_is_absorbed(self):
        game = fight()
        body = fell(game)
        grant(game, HILD[0], "holy_water")

        events = play(game, at_body(game, HILD[0], "use_item", body, item_id="holy_water"))

        assert struck(events, body)
        assert [event.target_id for event in events if isinstance(event, DamageAbsorbedEvent)] == [body]

    def test_an_arrow_at_a_body_is_a_missile_blow(self):
        game = fight(roster=(AELIN, HILD, OSRIC), distance=20, regenerates=False)
        aelin = named(game, AELIN[0])
        body = game.encounter.groups[0].monster_ids[0]
        for _ in range(30):
            if has_condition(game.combatant(body), Condition.DEAD):
                break
            play(game, declare(aelin, "attack", target_group_id=group_id(game), weapon_id="short_bow"))
        assert has_condition(game.combatant(body), Condition.DEAD), "precondition: Aelin's arrows felled the hulk"

        events = play(game, at_body(game, AELIN[0], "attack", body, weapon_id="short_bow"))

        (blow,) = struck(events, body)
        assert (blow.item_id, blow.missile) == ("short_bow", True)

    def test_the_party_gets_the_hulks_experience_once(self):
        game = fight(regenerates=False)
        body = fell(game)
        play(game, at_body(game, HILD[0], "attack", body))
        game.encounter.groups[1].fleeing = True
        for _ in range(10):
            if game.mode is not SessionMode.BATTLE:
                break
            play(game)
        assert game.mode is not SessionMode.BATTLE, "precondition: the battle ended"

        assert [record.monster_id for record in game.defeated_monsters].count(body) == 1


class TestSpellsAtABody:
    def test_magic_missile_strikes_the_body(self):
        game = fight()
        body = fell(game)

        events = play(
            game,
            declare(named(game, WREN[0]), "cast", spell_id="magic_missile", spell_mode="missiles", targets=(body,)),
        )

        assert damage_to(events, body)

    def test_a_touch_at_the_body_makes_no_attack_roll(self):
        game = fight(roster=(TAM, OSRIC, HILD, WREN))
        body = fell(game)
        tam = named(game, TAM[0])

        events = play(
            game,
            declare(tam, "cast", spell_id="cure_light_wounds", spell_mode="harm", reversed=True, targets=(body,)),
        )

        assert not [event for event in events if isinstance(event, AttackRolledEvent) and event.attacker_id == tam]
        assert damage_to(events, body)

    def test_a_body_makes_no_saving_throw(self):
        """An adventure's single-target fire spell with a save for half burns a body in full, with no save rolled."""
        game = fight()
        body = fell(game)
        tam = game.member(named(game, TAM[0]))
        assert memorize_spells(tam, tam.definition, game.effective_spells, [MemorizedSpell(spell_id="scorch")]).accepted

        events = play(game, declare(tam.id, "cast", spell_id="scorch", spell_mode="scorch", targets=(body,)))

        assert not [event for event in events if event.code.startswith("combat.save") and event.target_id == body]
        (burn,) = damage_to(events, body)
        assert burn.non_regenerable and burn.amount == sum(burn.rolls)

    def test_a_spell_that_isnt_a_damage_spell_cant_name_a_body(self):
        game = fight(roster=(TAM, OSRIC, HILD, WREN))
        body = fell(game)

        cure = declare(named(game, TAM[0]), "cast", spell_id="cure_light_wounds", spell_mode="heal", targets=(body,))

        assert [code for code, _ in refused(game, cure)] == ["magic.cast.unknown_target"]


class TestRefusals:
    def _game(self):
        game = fight(count=2)
        return game, fell(game, 0), game.encounter.groups[0].monster_ids[1]

    def test_a_living_creature_in_reach_is_the_target_since_498(self):
        """A named living creature is struck as `test_attack_choice.py` describes, so it's no longer refused."""
        game, _, standing = self._game()

        events = play(game, at_body(game, HILD[0], "attack", standing))

        assert any(isinstance(event, AttackRolledEvent) and event.defender_id == standing for event in events)

    @pytest.mark.parametrize("whose", ["member", "warden", "nobody"])
    def test_an_id_outside_the_group_is_refused(self, whose):
        game, _, _ = self._game()
        target = {
            "member": named(game, OSRIC[0]),
            "warden": game.encounter.groups[1].monster_ids[0],
            "nobody": "monster-9999",
        }[whose]

        assert refused(game, at_body(game, HILD[0], "attack", target)) == [
            (
                "battle.declaration.unknown_target",
                {"character": named(game, HILD[0]), "target": target, "reason": "not_in_group"},
            )
        ]

    def test_two_bodies_are_refused(self):
        game = fight(count=2)
        first, second = fell(game, 0), fell(game, 1)
        hild = named(game, HILD[0])
        both = declare(hild, "attack", target_group_id=group_id(game), targets=(first, second))

        assert refused(game, both) == [
            ("battle.declaration.unknown_target", {"character": hild, "reason": "count", "supplied": 2})
        ]

    def test_a_group_of_bodies_is_still_refused_without_targets(self):
        game = fight()
        fell(game)

        assert [code for code, _ in refused(game, strike(game, named(game, HILD[0])))] == [
            "battle.declaration.no_target"
        ]

    def test_a_candidate_judges_each_creature_of_the_group(self):
        game, body, standing = self._game()
        hild = named(game, HILD[0])
        candidate = BattleCandidate(
            declaration=declare(hild, "attack", target_group_id=group_id(game), weapon_id="sword"),
            target_field="targets",
            target_ids=(body, standing),
        )

        (judged,) = preview_battle_round(game, plan(game), candidates=(candidate,)).candidates

        assert judged.rejections[body] == ()
        assert judged.rejections[standing] == ()


class TestWhatThePlayersLearn:
    """A body that will get up and one that won't get the same answers until fire or acid lands on it."""

    def _record(self, regenerates: bool) -> list:
        game = fight(count=2, regenerates=regenerates)
        body = fell(game, 0)
        standing = game.encounter.groups[0].monster_ids[1]
        hild, osric = named(game, HILD[0]), named(game, OSRIC[0])
        candidate = BattleCandidate(
            declaration=declare(hild, "attack", target_group_id=group_id(game), weapon_id="sword"),
            target_field="targets",
            target_ids=(body, standing),
        )
        record: list = [build_player_view(game).model_dump(mode="json")]
        for _ in range(3):
            preview = preview_battle_round(game, plan(game), candidates=(candidate,))
            record.append(preview.model_dump(mode="json"))
            record.append(
                refused(game, declare(osric, "attack", target_group_id=group_id(game), targets=(body, standing)))
            )
            result = game.execute(
                positions_fixtures.ResolveBattleRound(
                    declarations=plan(game, at_body(game, HILD[0], "attack", body), declare(osric))
                )
            )
            assert result.accepted
            copies = [player_copy(event) for event in result.events]
            record.append([copy.model_dump(mode="json") for copy in copies if copy is not None])
            record.append(build_player_view(game).model_dump(mode="json"))
        return record

    def test_the_players_get_the_same_answers(self):
        assert self._record(True) == self._record(False)

    def test_an_invisible_body_is_struck_as_a_visible_one(self):
        """The view doesn't show a fallen creature's conditions, so its invisibility changes no answer."""
        game = fight()
        body = fell(game)
        game.ledger.attach(
            EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE),
            body,
            clock=game.clock,
            allocator=game.allocator,
            registry=game.registry(),
        )

        assert struck(play(game, at_body(game, HILD[0], "attack", body)), body)

    def test_the_new_event_is_a_player_event(self):
        assert FallenStruckEvent.model_fields["visibility"].default is Visibility.PLAYER


# ---------------------------------------------------------------------- the sweep


MISSILE_WEAPONS = frozenset(
    weapon.id for weapon in load_equipment().weapons if any(quality.value == "missile" for quality in weapon.qualities)
)
SWEEP = tuple((weapon.id, 5) for weapon in load_equipment().weapons) + (("torch", 5),)
SWEEP += tuple((weapon_id, 20) for weapon_id in sorted(MISSILE_WEAPONS))
STATES = ("can_revive", "cannot_revive", "dead_for_good")


def _state_fight(state: str, distance: int, roster=(OSRIC, HILD, TAM, WREN)) -> tuple[GameSession, str]:
    """A hulk felled by *magic missile*, then burned for good with a flask of oil when `state` asks for it."""
    game = fight(roster=roster, distance=distance, regenerates=state != "cannot_revive")
    body = shoot_down(game)
    if state == "dead_for_good":
        grant(game, HILD[0], "oil_flask")
        burned = play(game, at_body(game, HILD[0], "use_item", body, item_id="oil_flask"))
        assert "combat.death.permanent" in [event.code for event in burned], "precondition: the oil burned it for good"
    return game, body


def _check_truthful(game: GameSession, body: str, events) -> None:
    hulk = game.combatant(body)
    assert [event for event in events if event.code == "combat.death.died" and event.target_id == body] == []
    assert hulk.current_hp == 0
    assert 0 <= hulk.nonregen_damage <= hulk.max_hp
    assert all(event.amount >= 0 for event in events if isinstance(event, DamageDealtEvent))


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize(("weapon_id", "distance"), SWEEP)
def test_every_weapon_at_every_kind_of_body(monkeypatch, state, weapon_id, distance):
    monkeypatch.setitem(positions_fixtures.WEAPONS, HILD[0], (weapon_id,))
    monkeypatch.setitem(positions_fixtures.WEAPONS, OSRIC[0], ())
    game, body = _state_fight(state, distance)
    if weapon_id in ("crossbow", "long_bow", "short_bow", "sling"):
        ammunition = {"crossbow": "crossbow_bolts", "sling": "sling_stones"}.get(weapon_id, "arrows")
        grant(game, HILD[0], ammunition, 20)

    result = positions_fixtures.round_(game, at_body(game, HILD[0], "attack", body, weapon_id=weapon_id))

    if distance == 5:
        assert result.accepted, [rejection.code for rejection in result.rejections]
    elif not result.accepted:
        # A weapon that can't reach 20' is refused for the range, never for the body.
        assert {rejection.code for rejection in result.rejections} <= {"combat.attack.out_of_range"}
        return
    assert struck(result.events, body)
    _check_truthful(game, body, result.events)


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("throw", ["oil_flask", "holy_water", "magic_missile", "cure_light_wounds"])
def test_every_flask_and_damage_spell_at_every_kind_of_body(state, throw):
    game, body = _state_fight(state, 5, roster=(TAM, OSRIC, HILD, WREN))
    if throw in ("oil_flask", "holy_water"):
        grant(game, HILD[0], throw)
        declaration = at_body(game, HILD[0], "use_item", body, item_id=throw)
    elif throw == "magic_missile":
        # Wren's first *magic missile* felled the hulk, and the second strikes the body.
        declaration = declare(named(game, WREN[0]), "cast", spell_id=throw, spell_mode="missiles", targets=(body,))
    else:
        declaration = declare(
            named(game, TAM[0]), "cast", spell_id=throw, spell_mode="harm", reversed=True, targets=(body,)
        )

    events = play(game, declaration)

    _check_truthful(game, body, events)

"""Shooting uses up ammunition, and a silver tipped arrow's shot is silver (issues #652 and #651).

The SRD sells ammunition, "Arrows (quiver of 20)", "Crossbow bolts (case of 30)", "Silver tipped arrow (1)", and
"Sling stones", and defines "**Missile:** Thrown or fired weapon (greater than 5’ distance)." It doesn't say how a shot
uses ammunition. osrlib's readings, recorded in the adaptations register: a shot from a weapon in some ammunition's
`fired_by` needs one unit the weapon fires and uses it up, hit or miss. A shot that names no ammunition fires plain
ammunition only, never silver tipped or enchanted ammunition. A member with nothing to fire is refused with
`battle.declaration.no_ammunition`, before the round and at no cost. Fired ammunition isn't recovered. The SRD's
invulnerability rule says "Some monsters can only be harmed by magical or silver weapons", and a silver tipped arrow's
shot is a silver weapon's.
"""

import json
from collections.abc import Callable
from pathlib import Path

import pytest

import positions_fixtures
from crawl_fixtures import build_party
from osrlib.core.character import party_from_document, party_to_document
from osrlib.core.combat import AttackContext, check_immunity, damage_source_for, validate_attack
from osrlib.core.effects import EffectDefinition
from osrlib.core.events import AttackRolledEvent, DeclarationFizzledEvent, Visibility
from osrlib.core.items import ItemInstance, MagicItemInstance
from osrlib.core.monsters import MONSTER_SPAWN_STREAM, spawn_monster
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl import battle as battle_module
from osrlib.crawl.battle import BattleCandidate, preview_battle_round
from osrlib.crawl.commands import (
    BattleDeclaration,
    EngageBattle,
    EquipItem,
    GrantItem,
    ResolveBattleRound,
    RollDice,
    SessionMode,
    SpawnMonsters,
    SpawnNpcParty,
)
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.data import load_equipment, load_monsters
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game
from pair_worlds import player_view
from test_npc_magic_weapon import _adventurer, _rolls
from test_weapon_default_and_device_recheck import FIGHTER, _light_and_enter, declarations, long_delve

RULES = Ruleset()
CATALOG = load_equipment()


def _plain(item_id: str, quantity: int = 1) -> ItemInstance:
    return ItemInstance(template=CATALOG.get(item_id), quantity=quantity)


def _werewolf():
    stream = RngStreams(master_seed=1).get(MONSTER_SPAWN_STREAM)
    return spawn_monster(load_monsters().get("werewolf"), id="werewolf-1", stream=stream)


# ---------------------------------------------------------------------- the kernel


class TestTheKernel:
    def test_a_silver_tipped_arrow_harms_a_werewolf_from_a_mundane_bow(self):
        werewolf, archer = _werewolf(), _adventurer("fighter")
        bow = CATALOG.get("long_bow")
        plain = damage_source_for(archer, bow, AttackContext(distance_feet=30, ammunition=_plain("arrows")))
        silver = damage_source_for(
            archer, bow, AttackContext(distance_feet=30, ammunition=_plain("silver_tipped_arrow"))
        )
        assert plain.keys == () and check_immunity(werewolf, plain, ruleset=RULES, attacker=archer)
        assert silver.keys == ("silver",) and not check_immunity(werewolf, silver, ruleset=RULES, attacker=archer)

    def test_a_magic_bow_with_a_silver_arrow_has_both_keys(self):
        bow = MagicItemInstance(instance_id="magic-item-0001", template_id="bow_plus_1", base_item_id="long_bow")
        context = AttackContext(distance_feet=30, ammunition=_plain("silver_tipped_arrow"))
        assert damage_source_for(_adventurer("fighter"), bow, context).keys == ("magic", "silver")

    def test_a_shot_with_no_ammunition_named_is_unchanged(self):
        archer, bow = _adventurer("fighter"), CATALOG.get("long_bow")
        assert damage_source_for(archer, bow, AttackContext(distance_feet=30)).keys == ()
        assert validate_attack(archer, _werewolf(), bow, AttackContext(distance_feet=30), ruleset=RULES) == []

    @pytest.mark.parametrize(
        ("weapon_id", "ammunition_id", "distance", "code"),
        [
            ("crossbow", "arrows", 30, "combat.attack.wrong_ammunition"),
            ("sling", "silver_tipped_arrow", 30, "combat.attack.wrong_ammunition"),
            ("sword", "arrows", 5, "combat.attack.no_launcher"),
            ("long_bow", "arrows", 30, None),
            ("sling", "sling_stones", 30, None),
        ],
    )
    def test_a_plain_stack_gets_the_kernel_checks(self, weapon_id, ammunition_id, distance, code):
        context = AttackContext(distance_feet=distance, ammunition=_plain(ammunition_id))
        refused = validate_attack(_adventurer("fighter"), _werewolf(), CATALOG.get(weapon_id), context, ruleset=RULES)
        assert [rejection.code for rejection in refused] == ([code] if code else [])
        if code:
            assert refused[0].params["item"] == ammunition_id

    def test_a_context_refuses_an_item_that_is_not_ammunition(self):
        with pytest.raises(ValueError, match="isn't ammunition"):
            AttackContext(ammunition=_plain("sword"))


# ---------------------------------------------------------------------- a battle in a session


def _battle(
    wielded: tuple[str, ...],
    carried: tuple[tuple[str, int], ...] = (),
    *,
    distance: int = 40,
    party: Callable[[], Party] = build_party,
) -> GameSession:
    """A goblin battle at `distance`, with the fighter wielding `wielded` and carrying `(item_id, quantity)` pairs.

    Seed 0 leaves the goblins at the requested distance as the battle opens.
    """
    session = GameSession.new(party(), long_delve(), seed=0)
    for item_id in wielded:
        assert session.execute(GrantItem(character_id=FIGHTER, item_id=item_id)).accepted
        held = session.member(FIGHTER).inventory.items[-1]
        held_id = held.instance_id if isinstance(held, MagicItemInstance) else item_id
        assert session.execute(EquipItem(character_id=FIGHTER, item_id=held_id)).accepted
    for item_id, quantity in carried:
        assert session.execute(GrantItem(character_id=FIGHTER, item_id=item_id, quantity=quantity)).accepted
    _light_and_enter(session)
    session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=distance))
    if session.mode is SessionMode.ENCOUNTER:
        session.execute(EngageBattle())
    assert session.mode is SessionMode.BATTLE and session.encounter.groups[0].distance_feet == distance
    return session


def _shoot(session: GameSession, **fields) -> BattleDeclaration:
    return BattleDeclaration(
        character_id=FIGHTER, action="attack", target_group_id=session.encounter.groups[0].id, **fields
    )


def _round(session: GameSession, *extra: BattleDeclaration):
    return session.execute(ResolveBattleRound(declarations=declarations(session, *extra)))


def _shots(result) -> list[AttackRolledEvent]:
    return [event for event in result.events if isinstance(event, AttackRolledEvent) and event.attacker_id == FIGHTER]


def _count(session: GameSession, item_id: str) -> int:
    return sum(
        item.quantity
        for item in session.member(FIGHTER).inventory.items
        if isinstance(item, ItemInstance) and item.template.id == item_id
    )


def _launcher_id(session: GameSession) -> str:
    held = session.member(FIGHTER).inventory.wielded[0]
    return held.instance_id if isinstance(held, MagicItemInstance) else held.template.id


class TestTheRefusal:
    @pytest.mark.parametrize(
        ("wielded", "carried"),
        [
            pytest.param(("long_bow",), (), id="a long bow with nothing"),
            pytest.param(("short_bow",), (("crossbow_bolts", 30),), id="a short bow with bolts only"),
            pytest.param(("crossbow",), (("arrows", 20),), id="a crossbow with arrows only"),
            pytest.param(("sling",), (), id="a sling with nothing"),
            pytest.param(("bow_plus_1",), (), id="a bow +1 with nothing"),
            pytest.param(("sling_plus_1",), (), id="a sling +1 with nothing"),
            pytest.param(("long_bow",), (("silver_tipped_arrow", 3),), id="a long bow with silver arrows only"),
            pytest.param(("long_bow",), (("arrows_plus_1", 1),), id="a long bow with enchanted arrows only"),
        ],
    )
    def test_a_shot_with_nothing_plain_to_fire_is_refused_at_no_cost(self, wielded, carried):
        session = _battle(wielded, carried)
        before, streams = save_game(session), session.streams.export_states()
        result = _round(session, _shoot(session))
        assert [(rejection.code, rejection.params) for rejection in result.rejections] == [
            ("battle.declaration.no_ammunition", {"character": FIGHTER, "weapon": _launcher_id(session)})
        ]
        assert save_game(session) == before and session.streams.export_states() == streams

    @pytest.mark.parametrize("weapon_id", ["dagger", "javelin", "spear", "hand_axe", "silver_dagger"])
    def test_a_thrown_weapon_needs_no_ammunition(self, weapon_id):
        session = _battle((weapon_id,), distance=20)
        result = _round(session, _shoot(session))
        assert result.accepted, result.rejections
        assert [shot.missile for shot in _shots(result)] == [True]
        assert session.member(FIGHTER).inventory.carried_item(weapon_id) is None

    def test_a_thrown_dagger_is_unavailable_until_battle_ends_and_left_behind_on_flight(self):
        session = _battle(("dagger_plus_1",), distance=20)
        session.battle.monsters_hold_rounds = 1
        session.ledger.attach(
            EffectDefinition(kind="haste", params={"attacks_multiplier": 2, "movement_multiplier": 2}),
            FIGHTER,
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
        )
        dagger = session.member(FIGHTER).inventory.wielded[0]
        result = _round(session, _shoot(session))
        assert [shot.missile for shot in _shots(result)] == [True]
        assert not any(isinstance(event, DeclarationFizzledEvent) for event in result.events)
        assert dagger.identified and session.mode is SessionMode.BATTLE

        session = load_game(save_game(session))
        assert session.member(FIGHTER).inventory.magic_item(dagger.instance_id) is None
        before = save_game(session)
        retry = _round(session, _shoot(session, weapon_id=dagger.instance_id))
        assert [reason.code for reason in retry.rejections] == ["battle.declaration.weapon_not_wielded"]
        assert save_game(session) == before

        retreat = [BattleDeclaration(character_id=m.id, action="move", move="retreat") for m in session.party.members]
        assert any(event.code == "battle.ended.fled" for event in _round(session, *retreat).events)
        assert session.dungeon_state.piles["cell:delve:1:0,0"].magic_items == [dagger]
        assert session.member(FIGHTER).inventory.magic_item(dagger.instance_id) is None

    @pytest.mark.parametrize(
        ("wielded", "carried", "ammunition_id", "code"),
        [
            (("long_bow",), (("arrows", 20),), "silver_tipped_arrow", "battle.declaration.ammunition_not_carried"),
            (("long_bow",), (("arrows", 20), ("rope", 1)), "rope", "battle.declaration.not_ammunition"),
            (("long_bow",), (("crossbow_bolts", 30),), "crossbow_bolts", "combat.attack.wrong_ammunition"),
            (("crossbow",), (("silver_tipped_arrow", 2),), "silver_tipped_arrow", "combat.attack.wrong_ammunition"),
        ],
    )
    def test_naming_ammunition_gets_its_own_codes(self, wielded, carried, ammunition_id, code):
        session = _battle(wielded, carried)
        before = save_game(session)
        result = _round(session, _shoot(session, ammunition_id=ammunition_id))
        assert [rejection.code for rejection in result.rejections] == [code]
        assert save_game(session) == before, "the refusal changed the game"

    def test_a_default_attack_throws_the_dagger_past_an_empty_bow(self):
        session = _battle(("long_bow", "dagger"), distance=20)
        result = _round(session, _shoot(session))
        assert result.accepted, result.rejections
        assert [shot.attack_name for shot in _shots(result)] == ["Dagger"]

    def test_the_preview_refuses_a_candidate_bow_with_nothing_to_fire(self):
        session = _battle(("long_bow", "dagger"), distance=20)
        group_id = session.encounter.groups[0].id
        candidates = [
            BattleCandidate(
                declaration=BattleDeclaration(character_id=FIGHTER, action="attack", weapon_id=weapon_id),
                target_field="target_group_id",
                target_ids=(group_id,),
            )
            for weapon_id in ("long_bow", "dagger")
        ]
        preview = preview_battle_round(session, declarations(session)[1:], candidates)
        codes = [
            [rejection.code for rejection in judgement.rejections.get(group_id, ())] for judgement in preview.candidates
        ]
        assert codes == [["battle.declaration.no_ammunition"], []]

    def test_a_save_from_before_the_change_loads_and_its_archer_is_refused(self):
        """The 2.19.0 save's fighter wields a long bow and carries arrows +1 and no plain arrows.

        The save stands the party at the delve's entrance, whose sight line is 20 feet, so the goblins appear there.
        """
        path = Path(__file__).parent / "saves" / "magic_arrows_2.19.0.json"
        for seed_offset in range(20):
            session = load_game(json.loads(path.read_text(encoding="utf-8")))
            for _ in range(seed_offset):
                session.execute(RollDice(expression="1d6"))
            session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=20))
            if session.mode is SessionMode.ENCOUNTER:
                session.execute(EngageBattle())
            if session.mode is SessionMode.BATTLE and session.encounter.groups[0].distance_feet == 20:
                break
        else:
            raise AssertionError("no battle")
        refused = _round(session, _shoot(session))
        assert [rejection.code for rejection in refused.rejections] == ["battle.declaration.no_ammunition"]
        (stack,) = [item for item in session.member(FIGHTER).inventory.items if isinstance(item, MagicItemInstance)]
        assert _round(session, _shoot(session, ammunition_id=stack.instance_id)).accepted


class TestSpendingAmmunition:
    def test_each_shot_uses_one_plain_unit_and_the_last_removes_the_stack(self):
        session = _battle(("long_bow",), (("arrows", 2),))
        for left in (1, 0):
            result = _round(session, _shoot(session))
            assert result.accepted, result.rejections
            assert _count(session, "arrows") == left
            if session.battle is None:
                pytest.skip("the battle ended before the last arrow")
        assert not any(item.template.id == "arrows" for item in session.member(FIGHTER).inventory.items)
        refused = _round(session, _shoot(session))
        assert [rejection.code for rejection in refused.rejections] == ["battle.declaration.no_ammunition"]

    def test_a_shot_that_names_nothing_never_spends_silver(self):
        session = _battle(("long_bow",), (("silver_tipped_arrow", 2), ("arrows", 5)))
        assert _round(session, _shoot(session)).accepted
        assert (_count(session, "arrows"), _count(session, "silver_tipped_arrow")) == (4, 2)

    def test_naming_silver_spends_silver(self):
        session = _battle(("long_bow",), (("silver_tipped_arrow", 2), ("arrows", 5)))
        assert _round(session, _shoot(session, ammunition_id="silver_tipped_arrow")).accepted
        assert (_count(session, "arrows"), _count(session, "silver_tipped_arrow")) == (5, 1)

    def test_naming_silver_with_no_weapon_picks_the_bow(self):
        session = _battle(("dagger", "long_bow"), (("silver_tipped_arrow", 1),), distance=20)
        result = _round(session, _shoot(session, ammunition_id="silver_tipped_arrow"))
        assert result.accepted, result.rejections
        assert [shot.attack_name for shot in _shots(result)] == ["Long bow"]
        assert _count(session, "silver_tipped_arrow") == 0

    def test_a_shot_that_only_pops_a_mirror_image_uses_a_unit(self):
        session = _battle(("long_bow",), (("arrows", 5),))
        for monster_id in session.encounter.groups[0].monster_ids:
            effect, _ = session.ledger.attach(
                EffectDefinition(kind="mirror_image", params={}),
                monster_id,
                clock=session.clock,
                allocator=session.allocator,
                registry=session.registry(),
            )
            effect.state["images"] = 3
        result = _round(session, _shoot(session))
        assert _shots(result) == []
        assert _count(session, "arrows") == 4

    def test_under_haste_the_last_arrow_makes_one_shot_and_nothing_more(self):
        session = _battle(("long_bow",), (("arrows", 1),))
        session.ledger.attach(
            EffectDefinition(kind="haste", params={"attacks_multiplier": 2, "movement_multiplier": 2}),
            FIGHTER,
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
        )
        result = _round(session, _shoot(session))
        assert result.accepted
        assert len(_shots(result)) == 1
        assert not [event for event in result.events if isinstance(event, DeclarationFizzledEvent)]
        assert _count(session, "arrows") == 0

    def test_a_crossbow_whose_bolts_are_gone_when_it_comes_up_fizzles(self, monkeypatch):
        """Nothing in the rules takes a member's bolts mid-round today, so the test takes them in the magic phase,
        which runs before the slow crossbow's shot at the end of the round."""
        session = _battle(("crossbow",), (("crossbow_bolts", 5),))
        original = battle_module._party_magic

        def take_the_bolts_then_magic(game, *args, **kwargs):
            inventory = game.member(FIGHTER).inventory
            inventory.items = [item for item in inventory.items if item.template.id != "crossbow_bolts"]
            return original(game, *args, **kwargs)

        monkeypatch.setattr(battle_module, "_party_magic", take_the_bolts_then_magic)
        result = _round(session, _shoot(session))
        assert result.accepted
        fizzled = [event for event in result.events if isinstance(event, DeclarationFizzledEvent)]
        assert [(event.code, event.reason, event.actor_id) for event in fizzled] == [
            ("battle.missile.fizzled", "battle.declaration.no_ammunition", FIGHTER)
        ]
        assert fizzled[0].visibility is Visibility.PLAYER
        assert "has no ammunition left" in format_message(fizzled[0])
        assert _shots(result) == []


# ---------------------------------------------------------------------- the player view


class TestThePlayerView:
    @pytest.mark.parametrize("identified", [False, True])
    def test_an_enchanted_stack_shows_fired_by_and_quantity_without_its_bonus(self, identified):
        session = _battle(("long_bow",), (("arrows_plus_1", 1), ("arrows", 20)))
        (stack,) = [item for item in session.member(FIGHTER).inventory.items if isinstance(item, MagicItemInstance)]
        stack.identified = identified
        (member,) = [entry for entry in player_view(session)["party"] if entry["id"] == FIGHTER]
        items = member["inventory"]["items"]
        entry = next(item for item in items if item.get("instance_id") == stack.instance_id)
        plain = next(item for item in items if item.get("template", {}).get("id") == "arrows")
        assert entry["fired_by"] == plain["template"]["fired_by"] == ["short_bow", "long_bow"]
        assert entry["quantity"] == stack.quantity and plain["quantity"] == 20
        if not identified:
            assert "template_id" not in entry and "name" not in entry
            assert entry["display"] == "an arrow with a faint aura"


# ---------------------------------------------------------------------- NPC adventurers


class TestNpcKits:
    def test_the_halfling_has_twenty_sling_stones_and_the_elf_a_quiver(self):
        for class_id, item_id in (("halfling", "sling_stones"), ("elf", "arrows")):
            member = _adventurer(class_id)
            assert sum(item.quantity for item in member.inventory.items if item.template.id == item_id) == 20

    @pytest.mark.parametrize(
        ("class_id", "template_id", "base", "ammunition_id"),
        [("fighter", "sling_plus_1", "sling", "sling_stones"), ("elf", "sling_plus_1", "sling", "sling_stones")],
    )
    def test_a_wielded_rolled_launcher_comes_with_a_lot(self, class_id, template_id, base, ammunition_id):
        member = _adventurer(class_id)
        launcher = _rolls(member, template_id, base)
        assert any(held is launcher for held in member.inventory.wielded)
        assert (
            sum(
                item.quantity
                for item in member.inventory.items
                if isinstance(item, ItemInstance) and item.template.id == ammunition_id
            )
            == 20
        )

    def test_a_carried_launcher_gets_nothing(self):
        # The fighter wears a shield, so the two-handed bow +1 stays in the pack.
        member = _adventurer("fighter")
        launcher = _rolls(member, "bow_plus_1", "long_bow")
        assert not any(held is launcher for held in member.inventory.wielded)
        assert not any(
            item.template.id == "arrows" for item in member.inventory.items if isinstance(item, ItemInstance)
        )


class TestNpcShots:
    def _fight(self, arrows: int):
        """Hild against one NPC, 40' away, who wields a long bow and carries `arrows` plain arrows."""
        for seed in range(40):
            game = positions_fixtures.session(seed, (positions_fixtures.HILD,), light=True)
            result = game.execute(SpawnNpcParty(party_kind="basic", count_fixed=1, distance_feet=40))
            (npc,) = game.npcs.values()
            if not positions_fixtures._opened(game, result, surprised=False, engage=True):
                continue
            npc.inventory.wielded = [_plain("long_bow")]
            npc.inventory.items = [item for item in npc.inventory.items if item.template.item_type != "ammunition"]
            if arrows:
                npc.inventory.items.append(_plain("arrows", arrows))
            return game, npc
        raise AssertionError("no battle")

    def _npc_shots(self, events, npc) -> list[AttackRolledEvent]:
        return [event for event in events if isinstance(event, AttackRolledEvent) and event.attacker_id == npc.id]

    def test_an_npc_spends_its_arrows(self):
        game, npc = self._fight(arrows=5)
        hild = game.party.members[0]
        for _ in range(10):
            events = positions_fixtures.play(game, BattleDeclaration(character_id=hild.id, action="hold"))
            if self._npc_shots(events, npc):
                break
        else:
            raise AssertionError("the NPC never shot")
        assert sum(item.quantity for item in npc.inventory.items if item.template.id == "arrows") == 4

    def test_an_npc_with_nothing_to_fire_closes_instead(self):
        game, npc = self._fight(arrows=0)
        hild = game.party.members[0]
        group = next(group for group in game.encounter.groups if npc.id in group.monster_ids)
        before = group.distance_feet
        events = positions_fixtures.play(game, BattleDeclaration(character_id=hild.id, action="hold"))
        assert not [shot for shot in self._npc_shots(events, npc) if shot.missile]
        assert group.distance_feet < before


# ---------------------------------------------------------------------- saves from before `fired_by`


def _without_fired_by(node):
    """A document as osrlib 2.19.0 or earlier wrote it: no item template has `fired_by`, which arrived in 2.20.0."""
    if isinstance(node, dict):
        return {key: _without_fired_by(value) for key, value in node.items() if key != "fired_by"}
    if isinstance(node, list):
        return [_without_fired_by(value) for value in node]
    return node


class TestOldSaves:
    """A plain stack's `fired_by` comes from the built-in catalog, so a stack saved before `fired_by` existed fires."""

    def test_the_thief_in_the_2_16_0_manticore_save_fires_the_crossbow(self):
        session = load_game(json.loads((Path(__file__).parent / "saves" / "manticore_battle_2.16.0.json").read_text()))
        group_id = session.encounter.groups[0].id
        result = session.execute(
            ResolveBattleRound(
                declarations=tuple(
                    BattleDeclaration(character_id=member.id, action="attack", target_group_id=group_id)
                    if member.id == "character-0002"
                    else BattleDeclaration(character_id=member.id, action="hold")
                    for member in session.party.living_members()
                )
            )
        )
        # The manticores strike before the slow crossbow comes up, so the round's acceptance is what this pins.
        assert result.accepted, [rejection.code for rejection in result.rejections]

    def test_an_archer_in_a_save_without_fired_by_shoots_and_the_view_lists_the_bow(self):
        document = _without_fired_by(save_game(_battle(("long_bow",), (("arrows", 20),))))
        assert "fired_by" not in json.dumps(document)
        session = load_game(document)
        (member,) = [entry for entry in player_view(session)["party"] if entry["id"] == FIGHTER]
        (arrows,) = [item for item in member["inventory"]["items"] if item.get("template", {}).get("id") == "arrows"]
        assert arrows["template"]["fired_by"] == ["short_bow", "long_bow"]
        result = _round(session, _shoot(session))
        assert result.accepted, [rejection.code for rejection in result.rejections]
        assert _count(session, "arrows") == 19

    def test_a_party_document_without_fired_by_starts_a_session_whose_archer_shoots(self):
        armed = _battle(("long_bow",), (("arrows", 20),))
        document = _without_fired_by(party_to_document(armed.party.members))

        def old_party() -> Party:
            return Party(members=party_from_document(document))

        session = _battle((), party=old_party)
        result = _round(session, _shoot(session))
        assert result.accepted, [rejection.code for rejection in result.rejections]
        assert _count(session, "arrows") == 19

    def test_an_npc_archer_in_a_save_without_fired_by_shoots(self):
        game, npc = TestNpcShots()._fight(arrows=5)
        session = load_game(_without_fired_by(save_game(game)))
        npc = session.npcs[npc.id]
        hild = session.party.members[0]
        for _ in range(10):
            events = positions_fixtures.play(session, BattleDeclaration(character_id=hild.id, action="hold"))
            if [event for event in events if isinstance(event, AttackRolledEvent) and event.attacker_id == npc.id]:
                break
        else:
            raise AssertionError("the NPC never shot")
        assert sum(item.quantity for item in npc.inventory.items if item.template.id == "arrows") == 4

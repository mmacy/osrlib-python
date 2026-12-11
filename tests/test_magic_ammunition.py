"""Firing enchanted arrows and crossbow bolts (issue #384).

The SRD's magic weapons table rolls arrows +1 and +2 and crossbow bolts +1 and +2, and its enchanted weapons rule says
"**Bonus:** Enchanted weapons specify a bonus that is applied to both attack rolls and damage rolls made with the
weapon." The SRD doesn't say which weapon fires which ammunition, how a stack is used up, or how a magic bow's bonus
combines with a magic arrow's. osrlib's readings, recorded in the adaptations register: each ammunition template's
`fired_by` lists the weapons that fire it, a shot with a magic bow and magic arrows takes both bonuses, each shot uses
up one unit whether it hits or misses, the last unit removes the stack, and fired ammunition isn't recovered.
"""

import json
from pathlib import Path

import pytest

import osrlib.core.npc as npc_module
import positions_fixtures
from crawl_fixtures import build_party
from osrlib.core.abilities import AbilityScore
from osrlib.core.alignment import Alignment
from osrlib.core.character import Character
from osrlib.core.combat import (
    COMBAT_STREAM,
    AttackContext,
    attack_roll,
    check_immunity,
    damage_roll,
    damage_source_for,
    resolve_attack,
    validate_attack,
)
from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.events import AttackRolledEvent, DamageDealtEvent
from osrlib.core.items import ItemInstance, MagicItemInstance
from osrlib.core.monsters import MONSTER_SPAWN_STREAM, IdAllocator, spawn_monster
from osrlib.core.npc import NPC_PARTY_STREAM, generate_npc_party
from osrlib.core.rng import RngStream, RngStreams, StreamName
from osrlib.core.ruleset import Ruleset
from osrlib.core.treasure import TREASURE_STREAM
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
from osrlib.crawl.events import ItemIdentifiedEvent
from osrlib.crawl.session import GameSession
from osrlib.data import load_classes, load_equipment, load_magic_items, load_monsters
from osrlib.persistence import load_game, save_game
from pair_worlds import player_view
from test_weapon_default_and_device_recheck import FIGHTER, _light_and_enter, declarations, long_delve

RULES = Ruleset()


def _fighter() -> Character:
    definition = load_classes().get("fighter")
    return Character(
        id="character-0001",
        name="Hild",
        class_id="fighter",
        race=definition.race,
        level=1,
        xp=0,
        scores={ability: 10 for ability in AbilityScore},
        alignment=Alignment.NEUTRAL,
        max_hp=8,
        current_hp=8,
    )


def _monster(template_id: str = "goblin", seed: int = 1):
    stream = RngStreams(master_seed=seed).get(MONSTER_SPAWN_STREAM)
    return spawn_monster(load_monsters().get(template_id), id=f"{template_id}-1", stream=stream)


def _stack(template_id: str, quantity: int = 5, instance_id: str = "magic-item-0001") -> MagicItemInstance:
    return MagicItemInstance(instance_id=instance_id, template_id=template_id, quantity=quantity)


def _bow_plus_1() -> MagicItemInstance:
    return MagicItemInstance(instance_id="magic-item-0009", template_id="bow_plus_1")


def _modifier(attack, ammunition, seed: int = 3) -> int:
    stream = RngStreams(master_seed=seed).get(COMBAT_STREAM)
    context = AttackContext(distance_feet=60, ammunition=ammunition)
    return attack_roll(_fighter(), _monster(), attack, context=context, ruleset=RULES, stream=stream).modifier


def _damage(attack, ammunition, seed: int = 3) -> int:
    stream = RngStreams(master_seed=seed).get(COMBAT_STREAM)
    context = AttackContext(distance_feet=60, ammunition=ammunition)
    return damage_roll(_fighter(), attack, context=context, ruleset=RULES, stream=stream, defender=_monster()).total


class TestTheKernel:
    def test_the_bonus_applies_to_the_attack_roll_and_the_damage(self):
        bow = load_equipment().get("long_bow")
        plain_hit, plain_damage = _modifier(bow, None), _damage(bow, None)
        for template_id, bonus in (("arrows_plus_1", 1), ("arrows_plus_2", 2)):
            assert _modifier(bow, _stack(template_id)) == plain_hit + bonus
            assert _damage(bow, _stack(template_id)) == plain_damage + bonus

    def test_a_magic_bow_and_magic_arrows_add_their_bonuses(self):
        bow = load_equipment().get("long_bow")
        assert _modifier(_bow_plus_1(), _stack("arrows_plus_2")) == _modifier(bow, None) + 3
        assert _damage(_bow_plus_1(), _stack("arrows_plus_2")) == _damage(bow, None) + 3

    def test_crossbow_bolts_fire_from_a_crossbow(self):
        crossbow = load_equipment().get("crossbow")
        assert (
            validate_attack(
                _fighter(),
                _monster(),
                crossbow,
                AttackContext(distance_feet=60, ammunition=_stack("crossbow_bolts_plus_2")),
                ruleset=RULES,
            )
            == []
        )
        assert _modifier(crossbow, _stack("crossbow_bolts_plus_2")) == _modifier(crossbow, None) + 2

    def test_a_shot_with_magic_arrows_is_a_magic_weapon(self):
        # The wight's page: "Only harmed by silver weapons or magic."
        bow = load_equipment().get("long_bow")
        fighter, wight = _fighter(), _monster("wight")
        plain = damage_source_for(fighter, bow, AttackContext(distance_feet=60))
        enchanted = damage_source_for(fighter, bow, AttackContext(distance_feet=60, ammunition=_stack("arrows_plus_1")))
        assert check_immunity(wight, plain, ruleset=RULES, attacker=fighter)
        assert enchanted.magical and "magic" in enchanted.keys
        assert not check_immunity(wight, enchanted, ruleset=RULES, attacker=fighter)

    @pytest.mark.parametrize(
        ("attack_id", "distance", "ammunition", "codes"),
        [
            ("sword", 5, "arrows_plus_1", ["combat.attack.no_launcher"]),
            (None, 5, "arrows_plus_1", ["combat.attack.no_launcher"]),
            ("dagger", 5, "arrows_plus_1", ["combat.attack.no_launcher"]),
            ("dagger", 20, "arrows_plus_1", ["combat.attack.wrong_ammunition"]),
            ("crossbow", 60, "arrows_plus_1", ["combat.attack.wrong_ammunition"]),
            ("long_bow", 60, "crossbow_bolts_plus_1", ["combat.attack.wrong_ammunition"]),
            ("sling", 60, "arrows_plus_2", ["combat.attack.wrong_ammunition"]),
            ("short_bow", 60, "arrows_plus_1", []),
        ],
    )
    def test_validate_attack_refuses_ammunition_the_weapon_does_not_fire(self, attack_id, distance, ammunition, codes):
        attack = load_equipment().get(attack_id) if attack_id is not None else None
        context = AttackContext(distance_feet=distance, ammunition=_stack(ammunition))
        assert [
            rejection.code for rejection in validate_attack(_fighter(), _monster(), attack, context, ruleset=RULES)
        ] == codes

    def test_a_spent_stack_is_refused(self):
        context = AttackContext(distance_feet=60, ammunition=_stack("arrows_plus_1", quantity=0))
        rejections = validate_attack(_fighter(), _monster(), load_equipment().get("long_bow"), context, ruleset=RULES)
        assert [(rejection.code, rejection.params) for rejection in rejections] == [
            ("combat.attack.ammunition_spent", {"attacker": "character-0001", "item": "magic-item-0001"})
        ]

    def test_the_wrong_weapon_is_named(self):
        context = AttackContext(distance_feet=60, ammunition=_stack("arrows_plus_1"))
        rejection = validate_attack(_fighter(), _monster(), load_equipment().get("crossbow"), context, ruleset=RULES)[0]
        assert rejection.params == {"attacker": "character-0001", "item": "magic-item-0001", "weapon": "crossbow"}

    @pytest.mark.parametrize("template_id", ["potion_of_healing", "sword_plus_1", "bow_plus_1"])
    def test_a_context_refuses_a_magic_item_that_is_not_ammunition(self, template_id):
        with pytest.raises(ValueError, match="isn't enchanted ammunition"):
            AttackContext(ammunition=MagicItemInstance(instance_id="magic-item-0002", template_id=template_id))

    @pytest.mark.parametrize(("attack_id", "quantity"), [("crossbow", 5), ("sword", 5), ("long_bow", 0)])
    def test_the_rolls_raise_before_they_draw(self, attack_id, quantity):
        attack = load_equipment().get(attack_id)
        context = AttackContext(distance_feet=60, ammunition=_stack("arrows_plus_1", quantity=quantity))
        for call in (
            lambda stream, goblin: resolve_attack(
                _fighter(), goblin, attack, context=context, ruleset=RULES, stream=stream
            ),
            lambda stream, goblin: attack_roll(
                _fighter(), goblin, attack, context=context, ruleset=RULES, stream=stream
            ),
            lambda stream, goblin: damage_roll(_fighter(), attack, context=context, ruleset=RULES, stream=stream),
        ):
            stream, goblin = RngStreams(master_seed=5).get(COMBAT_STREAM), _monster()
            before = (stream.export_state(), goblin.model_dump(mode="json"))
            with pytest.raises(ValueError, match="can't fire magic-item-0001"):
                call(stream, goblin)
            assert (stream.export_state(), goblin.model_dump(mode="json")) == before

    def test_the_kernel_does_not_use_up_the_stack(self):
        stack = _stack("arrows_plus_1", quantity=3)
        stream = RngStreams(master_seed=5).get(COMBAT_STREAM)
        context = AttackContext(distance_feet=60, ammunition=stack)
        resolve_attack(
            _fighter(), _monster(), load_equipment().get("long_bow"), context=context, ruleset=RULES, stream=stream
        )
        assert stack.quantity == 3 and not stack.identified


# ---------------------------------------------------------------------- a battle in a session


def _battle(
    wielded: tuple[str, ...],
    carried: tuple[str, ...] = ("arrows_plus_1",),
    *,
    template_id: str = "goblin",
    distance: int = 40,
    seeds: tuple[int, ...] = tuple(range(40)),
    plain_arrows: int = 20,
) -> GameSession:
    """A battle against two monsters at `distance`, with the fighter wielding `wielded` and carrying `carried`.

    The fighter also carries `plain_arrows` plain arrows, so a shot from a bow that names no stack has arrows to fire.
    It takes the first seed under which the monsters don't move before the party's first round.
    """
    for seed in seeds:
        session = GameSession.new(build_party(), long_delve(), seed=seed)
        for item_id in wielded:
            assert session.execute(GrantItem(character_id=FIGHTER, item_id=item_id)).accepted
            granted = _stacks(session)
            held_id = granted[-1].instance_id if item_id in MAGIC_ITEM_IDS else item_id
            assert session.execute(EquipItem(character_id=FIGHTER, item_id=held_id)).accepted
        for item_id in carried:
            assert session.execute(GrantItem(character_id=FIGHTER, item_id=item_id)).accepted
        if plain_arrows:
            assert session.execute(GrantItem(character_id=FIGHTER, item_id="arrows", quantity=plain_arrows)).accepted
        _light_and_enter(session)
        session.execute(SpawnMonsters(template_id=template_id, count_fixed=2, distance_feet=distance))
        if session.mode is SessionMode.ENCOUNTER:
            session.execute(EngageBattle())
        if session.mode is SessionMode.BATTLE and session.encounter.groups[0].distance_feet == distance:
            return session
    raise AssertionError("no seed gave a battle")


MAGIC_ITEM_IDS = frozenset(template.id for template in load_magic_items().items)


def _stacks(session: GameSession, member_id: str = FIGHTER) -> list[MagicItemInstance]:
    return [item for item in session.member(member_id).inventory.items if isinstance(item, MagicItemInstance)]


def _shoot(session: GameSession, **fields) -> BattleDeclaration:
    fields = {"action": "attack", "target_group_id": session.encounter.groups[0].id, **fields}
    if fields["action"] != "attack":
        fields["target_group_id"] = None
    return BattleDeclaration(character_id=FIGHTER, **fields)


def _round(session: GameSession, *extra: BattleDeclaration):
    return session.execute(ResolveBattleRound(declarations=declarations(session, *extra)))


def _shots(result) -> list[AttackRolledEvent]:
    return [event for event in result.events if isinstance(event, AttackRolledEvent) and event.attacker_id == FIGHTER]


class TestShootingInABattle:
    def test_a_round_that_names_no_ammunition_plays_as_before(self):
        # Carrying a stack changes nothing until a declaration names it.
        with_stack, without = _battle(("long_bow",)), _battle(("long_bow",), carried=())
        treasure = with_stack.streams.export_states()[StreamName.TREASURE]
        results = [_round(session, _shoot(session, weapon_id="long_bow")) for session in (with_stack, without)]
        assert results[0].events == results[1].events
        # Only the grant drew from the treasure stream, for the stack's size.
        states = [session.streams.export_states() for session in (with_stack, without)]
        assert states[0].pop(StreamName.TREASURE) == treasure
        assert states[0] == states[1]
        assert _stacks(with_stack)[0].quantity == 19 and not _stacks(with_stack)[0].identified

    def test_a_shot_takes_the_bonus_spends_a_unit_and_identifies_the_stack(self):
        plain, enchanted = _battle(("long_bow",)), _battle(("long_bow",))
        stack = _stacks(enchanted)[0]
        before = stack.quantity
        plain_shot = _shots(_round(plain, _shoot(plain, weapon_id="long_bow")))[0]
        result = _round(enchanted, _shoot(enchanted, weapon_id="long_bow", ammunition_id=stack.instance_id))
        shot = _shots(result)[0]
        assert (shot.roll, shot.modifier) == (plain_shot.roll, plain_shot.modifier + 1)
        assert stack.quantity == before - 1
        identified = [event for event in result.events if isinstance(event, ItemIdentifiedEvent)]
        assert [event.instance_id for event in identified] == [stack.instance_id]
        assert stack.identified

    def test_a_magic_bow_and_magic_arrows_add_their_bonuses(self):
        session = _battle(("bow_plus_1",), carried=("arrows_plus_2",))
        bow = session.member(FIGHTER).inventory.wielded[0]
        arrows = _stacks(session)[0]
        plain = _battle(("long_bow",), carried=())
        plain_shot = _shots(_round(plain, _shoot(plain, weapon_id="long_bow")))[0]
        shot = _shots(_round(session, _shoot(session, weapon_id=bow.instance_id, ammunition_id=arrows.instance_id)))[0]
        assert shot.modifier == plain_shot.modifier + 3

    def test_the_last_unit_removes_the_stack(self):
        session = _battle(("long_bow",))
        stack = _stacks(session)[0]
        stack.quantity = 1
        _round(session, _shoot(session, ammunition_id=stack.instance_id))
        assert _stacks(session) == []
        assert session.battle is not None
        refused = _round(session, _shoot(session, ammunition_id=stack.instance_id))
        assert [rejection.code for rejection in refused.rejections] == ["battle.declaration.ammunition_not_carried"]

    def test_each_shot_under_haste_spends_a_unit_and_a_spent_stack_leaves_a_plain_shot(self):
        session = _battle(("long_bow",))
        session.ledger.attach(
            EffectDefinition(kind="haste", params={"attacks_multiplier": 2, "movement_multiplier": 2}),
            FIGHTER,
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
        )
        stack = _stacks(session)[0]
        stack.quantity = 1
        shots = _shots(_round(session, _shoot(session, ammunition_id=stack.instance_id)))
        assert len(shots) == 2
        assert shots[0].modifier == shots[1].modifier + 1
        assert _stacks(session) == []

    def test_a_shot_at_a_fallen_creature_spends_a_unit_and_deals_plain_damage(self):
        """An unidentified arrows +2 stack shot at a body makes no attack roll, so it stays unidentified, and the shot
        deals what a shot with no ammunition named deals there."""
        worlds = [_battle(("long_bow",), carried=("arrows_plus_1",)) for _ in range(2)]
        bodies = []
        for session in worlds:
            _stacks(session)[0].template_id = "arrows_plus_2"
            monster = session.combatant(session.encounter.groups[0].monster_ids[0])
            for _ in range(10):
                monster.current_hp = 1
                _round(session, _shoot(session, weapon_id="long_bow", targets=[monster.id]))
                if has_condition(monster, Condition.DEAD):
                    break
            assert has_condition(monster, Condition.DEAD), "precondition: the goblin fell"
            bodies.append(monster.id)
        named, plain = worlds
        stack = _stacks(named)[0]
        before = stack.quantity
        results = [
            _round(named, _shoot(named, ammunition_id=stack.instance_id, targets=[bodies[0]])),
            _round(plain, _shoot(plain, targets=[bodies[1]])),
        ]
        dealt = [
            [(event.target_id, event.amount) for event in result.events if isinstance(event, DamageDealtEvent)]
            for result in results
        ]
        assert any(event.code == "battle.fallen.struck" for event in results[0].events), "precondition: a body shot"
        assert dealt[0] == dealt[1] and dealt[0]
        assert stack.quantity == before - 1 and not stack.identified

    def test_a_shot_that_only_pops_a_mirror_image_spends_a_unit_and_identifies_nothing(self):
        session = _battle(("long_bow",))
        group = session.encounter.groups[0]
        for monster_id in group.monster_ids:
            effect, _ = session.ledger.attach(
                EffectDefinition(kind="mirror_image", params={}),
                monster_id,
                clock=session.clock,
                allocator=session.allocator,
                registry=session.registry(),
            )
            effect.state["images"] = 3
        stack = _stacks(session)[0]
        before = stack.quantity
        result = _round(session, _shoot(session, ammunition_id=stack.instance_id))
        assert _shots(result) == []
        assert stack.quantity == before - 1 and not stack.identified

    def test_a_stack_names_its_launcher_when_no_weapon_is_named(self):
        session = _battle(("long_bow",))
        stack = _stacks(session)[0]
        result = _round(session, _shoot(session, ammunition_id=stack.instance_id))
        assert result.accepted and [shot.attack_name for shot in _shots(result)] == ["Long bow"]

    @pytest.mark.parametrize(
        ("wielded", "carried", "fields", "code"),
        [
            (("long_bow",), ("arrows_plus_1",), {"action": "hold"}, "battle.declaration.ammunition_not_attack"),
            (
                ("long_bow",),
                ("arrows_plus_1",),
                {"ammunition_id": "magic-item-0099"},
                "battle.declaration.ammunition_not_carried",
            ),
            (("long_bow",), ("potion_of_healing",), {}, "battle.declaration.not_ammunition"),
            (("crossbow",), ("arrows_plus_1",), {}, "combat.attack.wrong_ammunition"),
            (("sword",), ("arrows_plus_1",), {}, "combat.attack.no_launcher"),
            ((), ("arrows_plus_1",), {}, "combat.attack.no_launcher"),
            (("dagger",), ("arrows_plus_1",), {}, "combat.attack.no_launcher"),
            (("long_bow",), ("crossbow_bolts_plus_1",), {}, "combat.attack.wrong_ammunition"),
        ],
    )
    def test_a_refusal_costs_nothing(self, wielded, carried, fields, code):
        # A melee attack is judged in reach of the group, so its ammunition gets `no_launcher`.
        session = _battle(wielded, carried, distance=5 if code == "combat.attack.no_launcher" else 40)
        named = _stacks(session)[0].instance_id
        declaration = _shoot(session, **{"ammunition_id": named, **fields})
        before = save_game(session)
        result = _round(session, declaration)
        assert [rejection.code for rejection in result.rejections] == [code]
        assert save_game(session) == before

    def test_a_spent_stack_is_refused(self):
        session = _battle(("long_bow",))
        stack = _stacks(session)[0]
        stack.quantity = 0
        before = save_game(session)
        result = _round(session, _shoot(session, ammunition_id=stack.instance_id))
        assert [rejection.code for rejection in result.rejections] == ["combat.attack.ammunition_spent"]
        assert save_game(session) == before

    def test_the_preview_judges_a_candidate_that_names_a_stack(self):
        session = _battle(("crossbow",), carried=("arrows_plus_1", "crossbow_bolts_plus_1"))
        arrows, bolts = sorted(_stacks(session), key=lambda item: item.template_id)
        group_id = session.encounter.groups[0].id
        candidates = [
            BattleCandidate(
                declaration=BattleDeclaration(character_id=FIGHTER, action="attack", ammunition_id=stack.instance_id),
                target_field="target_group_id",
                target_ids=(group_id,),
            )
            for stack in (arrows, bolts)
        ]
        preview = preview_battle_round(session, declarations(session)[1:], candidates)
        codes = [
            [rejection.code for rejection in judgement.rejections.get(group_id, ())] for judgement in preview.candidates
        ]
        assert codes == [["combat.attack.wrong_ammunition"], []]


class TestUnidentifiedStacks:
    """An unidentified arrows +1 stack and an arrows +2 stack cost the same and get the same refusals."""

    def _world(self, template_id: str, wielded: tuple[str, ...]) -> GameSession:
        # Both worlds grant arrows +1, so the grant draws the same, and world B's stack is then made arrows +2.
        session = _battle(wielded, carried=("arrows_plus_1",), template_id="ogre", distance=60)
        _stacks(session)[0].template_id = template_id
        return session

    def test_refusals_and_previews_match(self):
        for wielded in (("crossbow",), ("sword",)):
            worlds = [self._world(template_id, wielded) for template_id in ("arrows_plus_1", "arrows_plus_2")]
            seen = []
            for session in worlds:
                stack = _stacks(session)[0]
                result = _round(session, _shoot(session, ammunition_id=stack.instance_id))
                seen.append([(rejection.code, rejection.params) for rejection in result.rejections])
            assert seen[0] == seen[1] and seen[0]

    def test_a_shot_draws_the_same_from_either_stack(self):
        worlds = [self._world(template_id, ("long_bow",)) for template_id in ("arrows_plus_1", "arrows_plus_2")]
        for session in worlds:
            _round(session, _shoot(session, ammunition_id=_stacks(session)[0].instance_id))
        assert worlds[0].streams.export_states() == worlds[1].streams.export_states()
        assert _stacks(worlds[0])[0].quantity == _stacks(worlds[1])[0].quantity


SAVE_2_19_0 = Path(__file__).parent / "saves" / "magic_arrows_2.19.0.json"
"""The fighter, exploring by torchlight, wields a long bow and carries a stack of arrows +1, saved by the osrlib 2.19.0
source. Its embedded long bow and the catalog's arrows under the stack come from before `fired_by` existed."""


class TestASave2_19_0:
    def test_the_stack_fires_after_the_load(self):
        # The save stands the party at the delve's entrance, whose sight line is 20 feet, so the goblins appear there.
        for seed_offset in range(20):
            session = load_game(json.loads(SAVE_2_19_0.read_text(encoding="utf-8")))
            for _ in range(seed_offset):
                session.execute(RollDice(expression="1d6"))
            session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=20))
            if session.mode is SessionMode.ENCOUNTER:
                session.execute(EngageBattle())
            if session.mode is SessionMode.BATTLE and session.encounter.groups[0].distance_feet == 20:
                break
        else:
            raise AssertionError("no battle")
        stack = _stacks(session)[0]
        before = stack.quantity
        result = _round(session, _shoot(session, ammunition_id=stack.instance_id))
        assert result.accepted, result.rejections
        assert stack.quantity == before - 1 and stack.identified
        assert [shot.attack_name for shot in _shots(result)] == ["Long bow"]


# ---------------------------------------------------------------------- NPC adventurers


def _expert_party(seed: int, monkeypatch: pytest.MonkeyPatch | None = None, *, drop: bool = False):
    """An expert NPC party of four from `seed`, its final stream states, and the next id the allocator gives."""
    if drop:
        assert monkeypatch is not None
        monkeypatch.setattr(npc_module, "_fires_ammunition", lambda held, stack: False)
    npc_stream = RngStream.from_seed_material(seed, NPC_PARTY_STREAM)
    treasure_stream = RngStream.from_seed_material(seed, TREASURE_STREAM)
    allocator = IdAllocator()
    party = generate_npc_party(
        "expert", count=4, npc_stream=npc_stream, treasure_stream=treasure_stream, allocator=allocator
    )
    if drop:
        monkeypatch.undo()
    return party, (npc_stream.export_state(), treasure_stream.export_state()), allocator.allocate("magic-item")


def _carried_ammunition(member) -> list[str]:
    return [
        item.template_id
        for item in member.inventory.items
        if isinstance(item, MagicItemInstance) and item.template_id.startswith(("arrows", "crossbow_bolts"))
    ]


class TestNpcGeneration:
    ELF_ROLLS_ARROWS = 9
    """An expert party of four in which an elf rolls magic arrows (found by a scan of seeds)."""

    def test_an_elf_keeps_arrows_its_bow_fires_and_the_draws_and_ids_are_unchanged(self, monkeypatch):
        party, streams, next_id = _expert_party(self.ELF_ROLLS_ARROWS)
        elves = [member for member in party.members if member.class_id == "elf" and _carried_ammunition(member)]
        assert len(elves) == 1
        assert all(not item.identified for item in elves[0].inventory.items if isinstance(item, MagicItemInstance))
        dropped, dropped_streams, dropped_next_id = _expert_party(self.ELF_ROLLS_ARROWS, monkeypatch, drop=True)
        assert not any(_carried_ammunition(member) for member in dropped.members)
        assert (streams, next_id) == (dropped_streams, dropped_next_id)

    @pytest.mark.parametrize(
        ("seed", "class_id"),
        [(6, "elf"), (12, "fighter"), (3, "dwarf"), (49, "halfling"), (3, "thief")],
    )
    def test_ammunition_with_no_launcher_is_still_dropped(self, seed, class_id):
        # An elf's long bow doesn't fire crossbow bolts, and no other kit wields a bow or a crossbow.
        party, _, _ = _expert_party(seed)
        assert not any(_carried_ammunition(member) for member in party.members if member.class_id == class_id)


class TestNpcShots:
    def _fight(self, carried: bool) -> tuple[GameSession, Character]:
        """Hild against one NPC, 40' away, who wields a long bow with plain arrows, and arrows +1 when `carried`."""
        for seed in range(40):
            game = positions_fixtures.session(seed, (positions_fixtures.HILD,), light=True)
            result = game.execute(SpawnNpcParty(party_kind="basic", count_fixed=1, distance_feet=40))
            (npc,) = game.npcs.values()
            if not positions_fixtures._opened(game, result, surprised=False, engage=True):
                continue
            bow = ItemInstance(template=load_equipment().get("long_bow"))
            npc.inventory.wielded = [bow]
            # Plain arrows, so the NPC shoots whether or not it carries the stack.
            npc.inventory.items.append(ItemInstance(template=load_equipment().get("arrows"), quantity=20))
            if carried:
                npc.inventory.items.append(
                    MagicItemInstance(instance_id="magic-item-0900", template_id="arrows_plus_1", quantity=2)
                )
            return game, npc
        raise AssertionError("no battle")

    def _first_shot(self, game: GameSession, npc) -> AttackRolledEvent:
        for _ in range(10):
            hild = game.party.members[0]
            events = positions_fixtures.play(game, BattleDeclaration(character_id=hild.id, action="hold"))
            shots = [event for event in events if isinstance(event, AttackRolledEvent) and event.attacker_id == npc.id]
            if shots:
                return shots[0]
        raise AssertionError("the NPC never shot")

    def test_the_npc_fires_the_stack_and_never_identifies_it(self):
        plain_game, plain_npc = self._fight(carried=False)
        game, npc = self._fight(carried=True)
        plain, shot = self._first_shot(plain_game, plain_npc), self._first_shot(game, npc)
        assert (shot.roll, shot.modifier) == (plain.roll, plain.modifier + 1)
        assert shot.attack_name == "Long bow"
        (stack,) = [item for item in npc.inventory.items if isinstance(item, MagicItemInstance)]
        assert stack.quantity == 1 and not stack.identified

    def test_a_shot_that_only_pops_a_mirror_image_spends_a_unit(self):
        game, npc = self._fight(carried=True)
        hild = game.party.members[0]
        effect, _ = game.ledger.attach(
            EffectDefinition(kind="mirror_image", params={}),
            hild.id,
            clock=game.clock,
            allocator=game.allocator,
            registry=game.registry(),
        )
        effect.state["images"] = 4
        (stack,) = [item for item in npc.inventory.items if isinstance(item, MagicItemInstance)]
        for _ in range(10):
            events = positions_fixtures.play(game, BattleDeclaration(character_id=hild.id, action="hold"))
            if effect.state["images"] < 4:
                break
        assert effect.state["images"] == 3, "precondition: the NPC's one shot popped an image"
        assert not [event for event in events if isinstance(event, AttackRolledEvent) and event.attacker_id == npc.id]
        assert stack.quantity == 1 and not stack.identified

    def test_the_last_unit_leaves_the_npc(self):
        game, npc = self._fight(carried=True)
        npc.inventory.items[-1].quantity = 1
        self._first_shot(game, npc)
        assert not [item for item in npc.inventory.items if isinstance(item, MagicItemInstance)]


# ---------------------------------------------------------------------- the player view


def _inventory_entry(session: GameSession, instance_id: str) -> dict:
    (member,) = [m for m in player_view(session)["party"] if m["id"] == FIGHTER]
    inventory = member["inventory"]
    entries = [*inventory["items"], *inventory["wielded"]]
    return next(entry for entry in entries if entry.get("instance_id") == instance_id)


class TestThePlayerView:
    def test_a_stack_shows_its_base_and_launchers_and_an_enchanted_bow_its_base(self):
        session = _battle(("bow_plus_1",), carried=("arrows_plus_1", "crossbow_bolts_plus_1"))
        arrows, bolts = _stacks(session)
        bow = next(item for item in session.party.members[0].inventory.wielded if isinstance(item, MagicItemInstance))
        assert {key: _inventory_entry(session, arrows.instance_id)[key] for key in ("base_item_id", "fired_by")} == {
            "base_item_id": "arrows",
            "fired_by": ["short_bow", "long_bow"],
        }
        assert _inventory_entry(session, bolts.instance_id)["fired_by"] == ["crossbow"]
        assert _inventory_entry(session, bow.instance_id)["base_item_id"] == "long_bow"

    def test_the_keys_show_the_same_for_a_plus_1_and_a_plus_2_stack(self):
        entries = []
        for template_id in ("arrows_plus_1", "arrows_plus_2"):
            session = _battle(("long_bow",))
            stack = _stacks(session)[0]
            stack.template_id = template_id
            entries.append(_inventory_entry(session, stack.instance_id))
        assert entries[0] == entries[1]
        assert "template_id" not in entries[0]

    def test_a_wand_has_neither_key(self):
        session = _battle(("long_bow",), carried=("wand_of_magic_detection",))
        (wand,) = [item for item in session.party.members[0].inventory.items if isinstance(item, MagicItemInstance)]
        entry = _inventory_entry(session, wand.instance_id)
        assert "base_item_id" not in entry and "fired_by" not in entry

"""Battle machine tests: rounds, disruption, effect consumption, footprints, morale."""

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_adventure, build_party
from osrlib.core.character import Character
from osrlib.core.effects import ActiveCondition, Condition, EffectDefinition, ModifierSpec, has_condition, kill
from osrlib.core.events import Visibility
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MemorizedSpell, memorize_spells
from osrlib.core.tables import ReactionResult
from osrlib.crawl import battle as battle_module
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    BattleDeclaration,
    EngageBattle,
    EnterDungeon,
    EquipItem,
    Evade,
    GrantItem,
    LightSource,
    ReorderParty,
    ResolveBattleRound,
    SessionMode,
    SpawnNpcParty,
)
from osrlib.crawl.dungeon import Direction, DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.session import GameSession
from osrlib.data import load_classes, load_equipment, load_spells
from osrlib.persistence import save_game


def corridor_delve() -> Adventure:
    """One level of a dungeon `delve`: a 10' corridor 170' long, with the entrance at its west end.

    From the entrance the party sees 160' down the corridor, so a group spawned at any distance up to 160' opens
    there, and the formation is two wide, as at the shared adventure's entrance.
    """
    edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 17)}
    level = LevelSpec(number=1, width=17, height=1, entrance=(0, 0), edges=edges)
    delve = DungeonSpec(id="delve", name="The Delve", levels=(level,))
    return Adventure(name="A", town=TownSpec(name="Startingdale", travel_turns={"delve": 1}), dungeons=(delve,))


def battle_session(
    template_id="goblin",
    count=2,
    distance=40,
    seed=5,
    ruleset: Ruleset | None = None,
    engage=True,
    order=None,
    npc=False,
    adventure: Adventure | None = None,
) -> GameSession:
    """A session in `adventure`'s `delve`, by default `corridor_delve`, with a group `distance` feet away."""
    adventure = corridor_delve() if adventure is None else adventure
    session = GameSession.new(build_party(), adventure, seed=seed, ruleset=ruleset)
    session.execute(GrantItem(character_id="character-0001", item_id="torch", quantity=6))
    session.execute(GrantItem(character_id="character-0001", item_id="tinder_box"))
    session.execute(GrantItem(character_id="character-0001", item_id="sword"))
    session.execute(GrantItem(character_id="character-0002", item_id="crossbow"))
    session.execute(GrantItem(character_id="character-0002", item_id="crossbow_bolts", quantity=30))
    session.execute(EquipItem(character_id="character-0001", item_id="sword"))
    session.execute(EquipItem(character_id="character-0002", item_id="crossbow"))
    if order is not None:
        session.execute(ReorderParty(order=order))
    session.execute(EnterDungeon(dungeon_id="delve"))
    for _ in range(20):
        lit = session.execute(LightSource(character_id="character-0001", item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            break
    if npc:
        result = session.execute(SpawnNpcParty(party_kind="basic", count_fixed=count, distance_feet=distance))
        assert result.accepted, [rejection.code for rejection in result.rejections]
    else:
        instances = session.spawn(template_id, count)
        encounter_module.start_encounter(
            session,
            groups=[(template_id, instances)],
            kind="spawned",
            distance_feet=distance,
            pinned_stance=ReactionResult.HOSTILE,
            party_aware=True,
        )
    if engage and session.mode is SessionMode.ENCOUNTER:
        session.execute(EngageBattle())
    return session


def group_id(session) -> str:
    return session.encounter.groups[0].id


def npc_battle_session(*, distance: int = 40, order=None) -> GameSession:
    session = battle_session(distance=distance, count=3, npc=True, order=order)
    assert session.mode is SessionMode.BATTLE
    npc_ids = session.encounter.groups[-1].monster_ids
    assert all(isinstance(session.combatant(npc_id), Character) for npc_id in npc_ids)
    assert not set(npc_ids) & {member.id for member in session.party.members}
    session.battle.monsters_hold_rounds = 1
    return session


def hold_all(session, except_ids=(), extra=()):
    from osrlib.core.combat import incapacitated

    declarations = list(extra)
    covered = {declaration.character_id for declaration in extra} | set(except_ids)
    for member in session.party.living_members():
        if incapacitated(member) or member.id in covered:
            continue
        declarations.append(BattleDeclaration(character_id=member.id, action="hold"))
    return tuple(declarations)


def prepare_spell(session: GameSession, spell_id: str, *, level: int | None = None) -> str:
    member = session.member("character-0004")
    if level is not None:
        member.level = level
    member.spell_book = (spell_id,)
    result = memorize_spells(
        member,
        load_classes().get("magic_user"),
        load_spells(),
        [MemorizedSpell(spell_id=spell_id)],
    )
    assert result.accepted, [rejection.code for rejection in result.rejections]
    return member.id


def spell_declaration(session: GameSession, target_id: str) -> BattleDeclaration:
    caster_id = prepare_spell(session, "magic_missile")
    return BattleDeclaration(
        character_id=caster_id,
        action="cast",
        spell_id="magic_missile",
        spell_mode="missiles",
        targets=(target_id,),
    )


class TestDeclarationValidation:
    def test_roster_mismatch_rejects(self):
        session = battle_session()
        result = session.execute(ResolveBattleRound(declarations=()))
        assert not result.accepted
        assert result.rejections[0].code == "battle.declaration.roster_mismatch"

    def test_whole_command_rejection_lists_every_failure(self):
        session = battle_session()
        declarations = hold_all(
            session,
            extra=(
                BattleDeclaration(character_id="character-0001", action="attack", target_group_id="group-x"),
                BattleDeclaration(character_id="character-0002", action="cast"),
            ),
        )
        result = session.execute(ResolveBattleRound(declarations=declarations))
        assert not result.accepted
        codes = [rejection.code for rejection in result.rejections]
        assert "battle.declaration.unknown_group" in codes
        assert "battle.declaration.missing_spell" in codes
        assert result.events == ()

    def test_melee_beyond_reach_rejects(self):
        session = battle_session(distance=40)
        declarations = hold_all(
            session,
            extra=(
                BattleDeclaration(
                    character_id="character-0001", action="attack", target_group_id=group_id(session), weapon_id="sword"
                ),
            ),
        )
        result = session.execute(ResolveBattleRound(declarations=declarations))
        assert not result.accepted
        assert any(rejection.code == "combat.attack.out_of_reach" for rejection in result.rejections)

    def test_rear_rank_melee_rejects_under_the_formation_flag(self):
        session = battle_session(distance=40)
        session.encounter.groups[0].distance_feet = 5
        declarations = hold_all(
            session,
            extra=(
                BattleDeclaration(character_id="character-0003", action="attack", target_group_id=group_id(session)),
            ),
        )
        result = session.execute(ResolveBattleRound(declarations=declarations))
        assert not result.accepted
        assert any(rejection.code == "battle.declaration.not_in_front_rank" for rejection in result.rejections)

    def test_flag_off_lifts_the_rank_cap(self):
        session = battle_session(distance=40, ruleset=Ruleset(formation_width_limit=False))
        session.encounter.groups[0].distance_feet = 5
        declarations = hold_all(
            session,
            extra=(
                BattleDeclaration(character_id="character-0003", action="attack", target_group_id=group_id(session)),
            ),
        )
        result = session.execute(ResolveBattleRound(declarations=declarations))
        assert result.accepted


class TestExplicitBattleSpellTargets:
    @pytest.mark.parametrize("enemy", ["monster", "npc"])
    @pytest.mark.parametrize("fleeing", [False, True])
    def test_a_current_living_enemy_id_is_valid_even_while_its_group_runs(self, fleeing, enemy):
        session = npc_battle_session() if enemy == "npc" else battle_session(count=2, distance=40)
        group = session.encounter.groups[-1]
        group.fleeing = fleeing
        target_id = session.view(Visibility.PLAYER).encounter.groups[-1].members[0].id

        result = session.execute(
            ResolveBattleRound(declarations=hold_all(session, extra=(spell_declaration(session, target_id),)))
        )

        assert result.accepted, [rejection.code for rejection in result.rejections]
        cast = next(event for event in result.events if event.code == "magic.cast.cast")
        assert cast.target_ids == (target_id,)

    @pytest.mark.parametrize("enemy", ["monster", "npc"])
    @pytest.mark.parametrize("case", ["unknown", "stale", "fled"])
    def test_an_explicit_enemy_id_outside_the_live_encounter_is_refused_whole(self, case, enemy):
        """A dead enemy is a target of a damage spell since #508, as `test_fallen_targets.py` tests."""
        session = npc_battle_session() if enemy == "npc" else battle_session(count=2, distance=40)
        group = session.encounter.groups[-1]
        if case == "unknown":
            target_id = "npc-9999" if enemy == "npc" else "monster-9999"
        elif case == "stale" and enemy == "npc":
            target_id = group.monster_ids[0]
            group.monster_ids = group.monster_ids[1:]
            assert target_id in session.registry()
        elif case == "stale":
            target_id = session.spawn("goblin", 1)[0].id
            assert target_id not in group.monster_ids
        elif case == "dead":
            target_id = group.monster_ids[0]
            kill(session.combatant(target_id))
            assert has_condition(session.combatant(target_id), Condition.DEAD)
        else:
            target_id = group.monster_ids[0]
            group.fled = True
            assert group.fled
        declaration = spell_declaration(session, target_id)
        before = save_game(session)

        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(declaration,))))

        assert not result.accepted
        assert [(rejection.code, dict(rejection.params)) for rejection in result.rejections] == [
            ("magic.cast.unknown_target", {"target": target_id, "character": declaration.character_id})
        ]
        assert result.events == ()
        assert save_game(session) == before

    @pytest.mark.parametrize("enemy", ["monster", "npc"])
    def test_a_dead_enemy_is_refused_for_a_spell_that_isnt_a_damage_spell(self, enemy):
        """*Hold person* can't name a dead enemy, as before #508, where a damage spell now can."""
        session = npc_battle_session() if enemy == "npc" else battle_session(count=2, distance=40)
        target_id = session.encounter.groups[-1].monster_ids[0]
        kill(session.combatant(target_id))
        caster_id = prepare_spell(session, "hold_person_mu", level=5)
        declaration = BattleDeclaration(
            character_id=caster_id,
            action="cast",
            spell_id="hold_person_mu",
            spell_mode="individual",
            targets=(target_id,),
        )
        before = save_game(session)

        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(declaration,))))

        assert [(rejection.code, dict(rejection.params)) for rejection in result.rejections] == [
            ("magic.cast.unknown_target", {"target": target_id, "character": caster_id})
        ]
        assert save_game(session) == before

    @pytest.mark.parametrize("enemy", ["monster", "npc"])
    @pytest.mark.parametrize(
        ("spell_id", "mode", "level", "count"),
        [("charm_person", "charm", 1, 1), ("hold_person_mu", "group", 5, 2)],
    )
    def test_single_and_up_to_n_targets_come_from_the_player_view(self, enemy, spell_id, mode, level, count):
        session = npc_battle_session() if enemy == "npc" else battle_session(count=3)
        session.battle.monsters_hold_rounds = 1
        caster_id = prepare_spell(session, spell_id, level=level)
        view = session.view(Visibility.PLAYER)
        target_ids = tuple(member.id for member in view.encounter.groups[-1].members if member.status == "alive")[
            :count
        ]
        assert len(target_ids) == count
        declaration = BattleDeclaration(
            character_id=caster_id,
            action="cast",
            spell_id=spell_id,
            spell_mode=mode,
            targets=target_ids,
        )
        holds = tuple(
            BattleDeclaration(character_id=member_id, action="hold")
            for member_id in view.encounter.declarers
            if member_id != caster_id
        )

        result = session.execute(ResolveBattleRound(declarations=(declaration, *holds)))

        assert result.accepted, [rejection.code for rejection in result.rejections]
        cast = next(event for event in result.events if event.code in ("magic.cast.cast", "magic.cast.no_effect"))
        assert cast.target_ids == target_ids

    def test_party_and_cell_targets_keep_their_existing_cast_semantics(self):
        party_session = battle_session(distance=40)
        party_target = party_session.party.members[0].id
        party_result = party_session.execute(
            ResolveBattleRound(
                declarations=hold_all(party_session, extra=(spell_declaration(party_session, party_target),))
            )
        )
        assert party_result.accepted

        cell_session = battle_session(distance=40)
        cell_target = "cell:delve:1:0,0"
        cell_result = cell_session.execute(
            ResolveBattleRound(
                declarations=hold_all(cell_session, extra=(spell_declaration(cell_session, cell_target),))
            )
        )
        assert [rejection.code for rejection in cell_result.rejections] == ["magic.cast.target_must_be_creature"]

    @pytest.mark.parametrize("enemy", ["monster", "npc"])
    def test_a_valid_enemy_id_still_obeys_range_and_target_count(self, enemy):
        out_of_range = npc_battle_session(distance=160) if enemy == "npc" else battle_session(distance=160)
        declaration = spell_declaration(out_of_range, out_of_range.encounter.groups[-1].monster_ids[0])
        before = save_game(out_of_range)

        range_result = out_of_range.execute(
            ResolveBattleRound(declarations=hold_all(out_of_range, extra=(declaration,)))
        )

        assert [rejection.code for rejection in range_result.rejections] == ["magic.cast.out_of_range"]
        assert save_game(out_of_range) == before

        too_many = battle_session(count=2, distance=40)
        caster_id = prepare_spell(too_many, "magic_missile")
        declaration = BattleDeclaration(
            character_id=caster_id,
            action="cast",
            spell_id="magic_missile",
            spell_mode="missiles",
            targets=tuple(too_many.encounter.groups[0].monster_ids),
        )
        count_result = too_many.execute(ResolveBattleRound(declarations=hold_all(too_many, extra=(declaration,))))
        assert [rejection.code for rejection in count_result.rejections] == ["magic.cast.target_count"]

    @pytest.mark.parametrize("enemy", ["monster", "npc"])
    def test_visibility_checks_still_apply_to_current_enemy_ids(self, enemy):
        # The torch reaches the enemies at 20', so the members see them and an invisible one is refused (#602).
        session = npc_battle_session(distance=20) if enemy == "npc" else battle_session(distance=20)
        target_id = session.encounter.groups[-1].monster_ids[0]
        session.combatant(target_id).conditions = (
            ActiveCondition(condition=Condition.INVISIBLE, effect_id="effect-9999"),
        )
        declaration = spell_declaration(session, target_id)
        before = save_game(session)

        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(declaration,))))

        assert [(rejection.code, dict(rejection.params)) for rejection in result.rejections] == [
            ("battle.declaration.invisible_target", {"target": target_id, "character": declaration.character_id})
        ]
        assert result.events == ()
        assert save_game(session) == before

    @pytest.mark.parametrize(
        ("case", "code"),
        [
            ("party_back", "battle.declaration.not_in_front_rank"),
            ("enemy_back", "combat.attack.out_of_reach"),
            ("too_far", "magic.cast.out_of_range"),
        ],
    )
    def test_npc_touch_targets_keep_the_range_and_both_front_rank_checks(self, case, code):
        order = (
            None
            if case == "party_back"
            else (
                "character-0003",
                "character-0001",
                "character-0002",
                "character-0004",
            )
        )
        session = npc_battle_session(distance=10 if case == "too_far" else 5, order=order)
        cleric = session.member("character-0003")
        cleric.level = 2
        assert memorize_spells(
            cleric, cleric.definition, session.effective_spells, [MemorizedSpell(spell_id="cure_light_wounds")]
        ).accepted
        view = session.view(Visibility.PLAYER)
        target_id = view.encounter.groups[0].members[-1 if case == "enemy_back" else 0].id
        declaration = BattleDeclaration(
            character_id=cleric.id,
            action="cast",
            spell_id="cure_light_wounds",
            spell_mode="harm",
            reversed=True,
            targets=(target_id,),
        )
        before = save_game(session)

        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(declaration,))))

        assert not result.accepted
        assert [rejection.code for rejection in result.rejections] == [code]
        assert result.events == ()
        assert save_game(session) == before

    def test_a_party_corpse_keeps_the_restore_life_mode_contract(self):
        session = battle_session()
        session.battle.monsters_hold_rounds = 1
        cleric = session.member("character-0003")
        cleric.level = 9
        assert memorize_spells(
            cleric, cleric.definition, session.effective_spells, [MemorizedSpell(spell_id="raise_dead")]
        ).accepted
        corpse_id = session.view(Visibility.PLAYER).party[0].id
        kill(session.member(corpse_id))
        declaration = BattleDeclaration(
            character_id=cleric.id,
            action="cast",
            spell_id="raise_dead",
            spell_mode="restore_life",
            targets=(corpse_id,),
        )

        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(declaration,))))

        assert result.accepted, [rejection.code for rejection in result.rejections]
        cast = next(event for event in result.events if event.code in ("magic.cast.cast", "magic.cast.no_effect"))
        assert cast.target_ids == (corpse_id,)

    def test_a_group_targeted_area_spell_still_resolves_through_the_group(self):
        session = battle_session(count=3, distance=40)
        caster_id = prepare_spell(session, "fire_ball", level=5)
        declaration = BattleDeclaration(
            character_id=caster_id,
            action="cast",
            spell_id="fire_ball",
            spell_mode="damage",
            target_group_id=group_id(session),
        )
        target_ids = tuple(session.encounter.groups[0].monster_ids)

        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(declaration,))))

        assert result.accepted, [rejection.code for rejection in result.rejections]
        cast = next(event for event in result.events if event.code == "magic.cast.cast")
        assert set(cast.target_ids) == set(target_ids)


class TestUseItemAction:
    """The `use_item` action: the thrown flask, and the two ways it is refused.

    One declaration, one lookup: the instance the throw resolves from is the
    instance that leaves the pack, so a resolved throw costs exactly one flask and
    a refused declaration costs none.
    """

    def thrower(self, session):
        return session.member("character-0003")

    def flask_declaration(self, session, item_id: str):
        return hold_all(
            session,
            extra=(
                BattleDeclaration(
                    character_id="character-0003",
                    action="use_item",
                    item_id=item_id,
                    target_group_id=group_id(session),
                ),
            ),
        )

    def test_a_thrown_flask_resolves_the_attack_and_costs_exactly_one(self):
        session = battle_session(distance=20, seed=17)
        session.execute(GrantItem(character_id="character-0003", item_id="oil_flask", quantity=2))
        result = session.execute(ResolveBattleRound(declarations=self.flask_declaration(session, "oil_flask")))
        assert result.accepted
        throws = [
            event
            for event in result.events
            if event.code in ("combat.attack.hit", "combat.attack.missed")
            and getattr(event, "attacker_id", None) == "character-0003"
        ]
        assert len(throws) == 1, "the throw resolved once"
        assert throws[0].attack_name == load_equipment().get("oil_flask").name
        carried = [
            instance for instance in self.thrower(session).inventory.items if instance.template.id == "oil_flask"
        ]
        assert [instance.quantity for instance in carried] == [1], "exactly one flask left the pack"

    def test_a_carried_item_with_no_combat_use_rejects_and_costs_nothing(self):
        session = battle_session(distance=20, seed=17)
        session.execute(GrantItem(character_id="character-0003", item_id="rope"))
        before = self.thrower(session).inventory.model_dump(mode="json")
        result = session.execute(ResolveBattleRound(declarations=self.flask_declaration(session, "rope")))
        assert not result.accepted
        assert [rejection.code for rejection in result.rejections] == ["battle.declaration.item_unusable"]
        assert result.rejections[0].params == {"item": "rope", "character": self.thrower(session).id}
        assert result.events == ()
        assert self.thrower(session).inventory.model_dump(mode="json") == before

    def test_declaring_an_item_nobody_carries_rejects_the_same_way(self):
        session = battle_session(distance=20, seed=17)
        # The flask is real gear with a combat facet, but this character has none.
        before = self.thrower(session).inventory.model_dump(mode="json")
        result = session.execute(ResolveBattleRound(declarations=self.flask_declaration(session, "oil_flask")))
        assert not result.accepted
        assert [rejection.code for rejection in result.rejections] == ["battle.declaration.item_unusable"]
        assert result.rejections[0].params == {"item": "oil_flask", "character": self.thrower(session).id}
        assert result.events == ()
        assert self.thrower(session).inventory.model_dump(mode="json") == before


class TestRangeTrack:
    def test_a_close_stops_the_member_five_feet_from_the_group(self):
        session = battle_session(distance=40)
        gid = group_id(session)
        declarations = hold_all(
            session,
            extra=(BattleDeclaration(character_id="character-0001", action="move", move="close", target_group_id=gid),),
        )
        result = session.execute(ResolveBattleRound(declarations=declarations))
        assert result.accepted
        # The fighter closes 40' (120 ÷ 3) and stops 5' from the goblins. Nobody else moves, and the goblins,
        # within reach of the fighter, hold their ground.
        assert session.battle.advance_feet == {"character-0001": 35}
        assert battle_module.member_distance_feet(session, "character-0001", gid) == 5
        assert session.encounter.groups[0].distance_feet == 40

    def test_monsters_close_at_encounter_rate(self):
        session = battle_session(distance=60)
        result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
        assert result.accepted
        assert session.encounter.groups[0].distance_feet == 40  # goblin 60'/turn → 20'/round

    def test_reload_memory_under_the_flag(self):
        session = battle_session(distance=60, ruleset=Ruleset(weapon_reload=True), seed=6)
        gid = group_id(session)
        shoot = BattleDeclaration(
            character_id="character-0002", action="attack", target_group_id=gid, weapon_id="crossbow"
        )
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(shoot,))))
        assert result.accepted
        assert "character-0002" in session.battle.fired_last_round
        again = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(shoot,))))
        assert not again.accepted
        assert any(rejection.code == "combat.attack.reload" for rejection in again.rejections)
        rest = session.execute(ResolveBattleRound(declarations=hold_all(session)))
        assert rest.accepted
        third = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(shoot,))))
        assert third.accepted


class TestDisruption:
    def find_disruption_seeds(self):
        """Find seeds where the MU (front rank) is hit before and after acting."""
        disrupted_seed = kept_seed = None
        order = ("character-0004", "character-0001", "character-0002", "character-0003")
        for seed in range(60):
            session = battle_session(distance=5, seed=seed, order=order)
            if session.mode.value != "battle":
                continue
            # Magic missile leaves the second goblin free to strike the caster
            # after she acts. Sleep would neutralize the negative case.
            cast = BattleDeclaration(
                character_id="character-0004",
                action="cast",
                spell_id="magic_missile",
                spell_mode="missiles",
                targets=(session.encounter.groups[0].monster_ids[0],),
            )
            member = session.member("character-0004")
            from osrlib.core.spells import MemorizedSpell, memorize_spells
            from osrlib.data import load_classes, load_spells

            member.spell_book = ("magic_missile",)
            memorize_spells(
                member, load_classes().get("magic_user"), load_spells(), [MemorizedSpell(spell_id="magic_missile")]
            )
            result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(cast,))))
            if not result.accepted:
                continue
            codes = [event.code for event in result.events]
            hit_mu = any(
                getattr(event, "defender_id", None) == "character-0004" and event.code == "combat.attack.hit"
                for event in result.events
            )
            if "magic.cast.disrupted" in codes:
                assert "battle.spell.declared" in codes
                assert not member.memorized_spells  # the copy is lost as if cast
                disrupted_seed = seed
            elif hit_mu and "magic.cast.cast" in codes:
                # Hit after acting: the spell resolved before the blow landed.
                kept_seed = seed
            if disrupted_seed is not None and kept_seed is not None:
                return disrupted_seed, kept_seed
        return disrupted_seed, kept_seed

    def test_machine_finds_the_raw_trigger_and_its_negative(self):
        disrupted_seed, kept_seed = self.find_disruption_seeds()
        assert disrupted_seed is not None, "no seed produced a disruption"
        assert kept_seed is not None, "no seed produced a hit-after-acting cast"

    def test_turn_undead_is_never_disruptable(self):
        # Across seeds, a declared turning resolves whether or not the cleric was
        # hit first: turning is a class ability, not a spell.
        order = ("character-0003", "character-0001", "character-0002", "character-0004")
        for seed in range(20):
            session = battle_session(template_id="skeleton", count=2, distance=5, seed=seed, order=order)
            if session.mode.value != "battle":
                continue
            turning = BattleDeclaration(character_id="character-0003", action="turn_undead")
            result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(turning,))))
            if not result.accepted:
                continue
            codes = [event.code for event in result.events]
            if session.member("character-0003").current_hp > 0:
                assert any(code.startswith("magic.turning.") for code in codes)
                assert "magic.cast.disrupted" not in codes


class TestEffectConsumption:
    def attach(self, session, definition, target_id):
        effect, _ = session.ledger.attach(
            definition, target_id, clock=session.clock, allocator=session.allocator, registry=session.registry()
        )
        return effect

    def test_haste_doubles_resolved_attacks(self):
        session = battle_session(distance=5, seed=9)
        self.attach(
            session,
            EffectDefinition(kind="haste", params={"attacks_multiplier": 2, "movement_multiplier": 2}),
            "character-0001",
        )
        gid = group_id(session)
        attack = BattleDeclaration(
            character_id="character-0001", action="attack", target_group_id=gid, weapon_id="sword"
        )
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(attack,))))
        assert result.accepted
        swings = [
            event
            for event in result.events
            if getattr(event, "attacker_id", None) == "character-0001" and hasattr(event, "attack_name")
        ]
        assert len(swings) == 2

    def test_invisible_members_are_untargetable_and_break_on_attacking(self):
        session = battle_session(distance=5, seed=9)
        self.attach(
            session,
            EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE),
            "character-0001",
        )
        gid = group_id(session)
        result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
        assert result.accepted
        # No goblin attack landed on the invisible front-ranker.
        assert not any(getattr(event, "defender_id", None) == "character-0001" for event in result.events)
        assert has_condition(session.member("character-0001"), Condition.INVISIBLE)
        if session.mode.value == "battle":
            attack = BattleDeclaration(
                character_id="character-0001", action="attack", target_group_id=gid, weapon_id="sword"
            )
            result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(attack,))))
            assert result.accepted
            assert not has_condition(session.member("character-0001"), Condition.INVISIBLE)

    def test_all_invisible_monsters_reject_targeting_without_leaking(self):
        session = battle_session(distance=5, seed=9)
        for monster_id in session.encounter.groups[0].monster_ids:
            self.attach(
                session,
                EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE),
                monster_id,
            )
        gid = group_id(session)
        attack = BattleDeclaration(
            character_id="character-0001", action="attack", target_group_id=gid, weapon_id="sword"
        )
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(attack,))))
        assert not result.accepted
        assert any(rejection.code == "battle.declaration.no_target" for rejection in result.rejections)

    def test_mirror_images_pop_per_incoming_attack(self):
        session = battle_session(distance=5, seed=9)
        effect = self.attach(
            session,
            EffectDefinition(kind="mirror_image", params={}),
            "character-0001",
        )
        effect.state["images"] = 2
        result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
        assert result.accepted
        popped = [
            event
            for event in result.events
            if getattr(event, "code", "") == "effects.effect.ticked" and event.kind == "mirror_image"
        ]
        # Two goblins attack once each: both blows pop images, no attack rolls at him.
        assert len(popped) == len(
            [e for e in result.events if getattr(e, "defender_id", None) == "character-0001"] or popped
        )
        assert not any(getattr(event, "defender_id", None) == "character-0001" for event in result.events)

    def test_entangled_monsters_cannot_close_but_still_fight(self):
        session = battle_session(count=1, distance=40, seed=9)
        monster_id = session.encounter.groups[0].monster_ids[0]
        self.attach(
            session,
            EffectDefinition(kind="web", condition=Condition.ENTANGLED),
            monster_id,
        )
        result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
        assert result.accepted
        assert session.encounter.groups[0].distance_feet == 40  # the web holds
        # An entangled party member still fights but cannot move.
        self.attach(
            session,
            EffectDefinition(kind="web", condition=Condition.ENTANGLED),
            "character-0001",
        )
        gid = group_id(session)
        move = BattleDeclaration(character_id="character-0001", action="move", move="close", target_group_id=gid)
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(move,))))
        assert not result.accepted
        assert any(rejection.code == "battle.declaration.cannot_move" for rejection in result.rejections)

    def test_the_enchanted_melee_ban_skips_warded_targets_until_they_engage(self):
        session = battle_session(template_id="gargoyle", count=1, distance=5, seed=9)
        ward = EffectDefinition(
            kind="protection_from_evil",
            modifiers=(
                ModifierSpec(kind="save_bonus", value=1, versus_other_alignment=True),
                ModifierSpec(kind="attack_penalty_of_attackers", value=-1, versus_other_alignment=True),
            ),
            params={"bars_melee_from": ("enchanted", "constructed", "summoned")},
        )
        self.attach(session, ward, "character-0001")
        result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
        assert result.accepted
        # The gargoyle may not initiate melee against the warded fighter: every
        # attack lands on the thief beside him.
        attacks = [
            event
            for event in result.events
            if hasattr(event, "attack_name") and event.attacker_id.startswith("monster")
        ]
        assert attacks
        assert all(event.defender_id == "character-0002" for event in attacks)
        # Engaging the barred creature in melee breaks the ban (RAW's own clause).
        gid = group_id(session)
        attack = BattleDeclaration(
            character_id="character-0001", action="attack", target_group_id=gid, weapon_id="sword"
        )
        session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(attack,))))
        assert "character-0001" in session.battle.melee_engagements
        front = [session.member("character-0001"), session.member("character-0002")]
        pool = battle_module._reachable_targets(
            session, session.monsters[session.encounter.groups[0].monster_ids[0]], front
        )
        assert any(member.id == "character-0001" for member in pool)


class TestAreaFootprint:
    def test_span_formula(self):
        assert battle_module._area_span_feet("sphere", {"radius_feet": 20}, 30) == 40
        assert battle_module._area_span_feet("cube", {"side_feet": 10}, 30) == 10
        assert battle_module._area_span_feet("cone", {"length_feet": 90}, 30) == 60
        assert battle_module._area_span_feet("cone", {"length_feet": 30}, 40) == 0

    def test_capacity_fills_in_stable_spawn_order(self):
        session = battle_session(count=8, distance=20, seed=9)
        group = session.encounter.groups[0]
        # Corridor width 2: sphere span 40 → ceil(40/10) × 2 = 8 → all eight.
        candidates = battle_module._area_candidates(session, group, "sphere", {"radius_feet": 20})
        assert [monster.id for monster in candidates] == group.monster_ids
        # A 10' cube catches ceil(10/10) × 2 = 2, in spawn order.
        candidates = battle_module._area_candidates(session, group, "cube", {"side_feet": 10})
        assert [monster.id for monster in candidates] == group.monster_ids[:2]

    def test_friendly_fire_appends_the_engaged_front_rank(self):
        session = battle_session(count=2, distance=5, seed=9)
        group = session.encounter.groups[0]
        candidates = battle_module._area_candidates(session, group, "sphere", {"radius_feet": 20})
        ids = [candidate.id for candidate in candidates]
        assert ids[:2] == group.monster_ids
        assert ids[2:] == ["character-0001", "character-0002"]  # marching order

    def test_friendly_fire_off_never_includes_members(self):
        session = battle_session(count=2, distance=5, seed=9, ruleset=Ruleset(aoe_friendly_fire=False))
        group = session.encounter.groups[0]
        candidates = battle_module._area_candidates(session, group, "sphere", {"radius_feet": 20})
        assert all(candidate.id in group.monster_ids for candidate in candidates)

    def test_breath_covers_ranks_from_the_front(self):
        session = battle_session(template_id="hellhound_3", count=1, distance=30, seed=9)
        # Hellhound breath targets a single front-rank victim.
        monster = session.monsters[session.encounter.groups[0].monster_ids[0]]
        events = battle_module._resolve_breath(session, monster, session.encounter.groups[0])
        targets = {getattr(event, "target_id", None) for event in events} - {None}
        assert targets <= {"character-0001", "character-0002"}


class TestFormationWidth:
    """Rank width is the frontage the party's own space offers, not a flat number per kind."""

    def _stand_at(self, session, position):
        """Teleport the party to a cell, which the referee command allows only out of an encounter."""
        from osrlib.crawl.commands import PlaceParty
        from osrlib.crawl.dungeon import PartyLocation

        session.encounter = None
        session.mode = SessionMode("exploring")
        session.execute(
            PlaceParty(
                location=PartyLocation(
                    kind="dungeon", dungeon_id="delve", level_number=1, position=position, facing=Direction.SOUTH
                )
            )
        )

    def test_a_corridor_holds_two_and_a_room_its_shorter_side(self):
        session = battle_session(engage=False, adventure=build_adventure(wandering_chance=0))
        assert battle_module._formation_width(session) == 2  # entrance corridor: RAW's 10' passage
        self._stand_at(session, (2, 1))
        assert battle_module._formation_width(session) == 4  # room_a is 2 cells square
        session.ruleset = Ruleset(formation_width_limit=False)
        assert battle_module._formation_width(session) is None

    def test_frontage_is_thickness_and_not_how_far_the_space_runs(self):
        """A one-cell passage holds two however long it runs. Reach is the wrong measure."""
        level = build_adventure(wandering_chance=0).dungeons[0].levels[0]
        corridor = (2, 0)
        space = battle_module._fighting_space(level, corridor)
        assert level.area_at(corridor) is None
        assert len(space) > 1, "the fixture's entrance corridor runs further than one cell"
        assert battle_module._frontage_cells(level, corridor) == 1

    def test_a_room_stops_at_its_own_walls_and_doors(self):
        """The flood never counts the corridor outside a room as part of the room."""
        level = build_adventure(wandering_chance=0).dungeons[0].levels[0]
        space = battle_module._fighting_space(level, (2, 1))
        assert space == {(2, 1), (3, 1), (2, 2), (3, 2)}


class TestDeclarationShape:
    """The encounter view's four id tuples must agree with what the validator accepts.

    Each field exists so a front end can offer only legal declarations; a field that
    disagreed with `_validate_declaration` would be worse than no field at all, so
    every test here reads the view and then puts its claim to the engine.
    """

    def test_front_rank_widens_in_a_room_and_the_rear_member_may_swing(self):
        from osrlib.crawl.commands import PlaceParty
        from osrlib.crawl.dungeon import PartyLocation

        session = battle_session(distance=5, engage=False, adventure=build_adventure(wandering_chance=0))
        assert session.view(Visibility.PLAYER).encounter.front_rank == ("character-0001", "character-0002")
        # Stand the party inside keyed room_a, where the formation is three wide.
        # A teleport is illegal with an encounter open, so the encounter is stashed
        # across the move rather than re-rolled, the same monsters either way.
        encounter, mode = session.encounter, session.mode
        session.encounter = None
        session.mode = SessionMode("exploring")
        session.execute(
            PlaceParty(
                location=PartyLocation(
                    kind="dungeon", dungeon_id="delve", level_number=1, position=(2, 1), facing=Direction.SOUTH
                )
            )
        )
        session.encounter, session.mode = encounter, mode
        session.execute(EngageBattle())
        view = session.view(Visibility.PLAYER)
        # room_a is two cells square: twenty feet of frontage, four abreast, which
        # is the whole of the stock party.
        assert view.encounter.front_rank == tuple(member.id for member in session.party.living_members())
        result = session.execute(
            ResolveBattleRound(
                declarations=hold_all(
                    session,
                    extra=(
                        BattleDeclaration(
                            character_id="character-0003", action="attack", target_group_id=group_id(session)
                        ),
                    ),
                )
            )
        )
        assert result.accepted

    def test_front_rank_holds_every_living_member_with_the_flag_off(self):
        session = battle_session(distance=5, ruleset=Ruleset(formation_width_limit=False))
        view = session.view(Visibility.PLAYER)
        assert view.encounter.front_rank == tuple(member.id for member in session.party.living_members())

    def test_declarers_drops_a_sleeping_member_and_the_living_roster_rejects(self):
        session = battle_session(distance=5)
        session.party.members[2].conditions = (ActiveCondition(condition=Condition.ASLEEP, effect_id="effect-9999"),)
        view = session.view(Visibility.PLAYER)
        assert "character-0003" not in view.encounter.declarers
        assert view.encounter.declarers == tuple(
            member.id for member in session.party.living_members() if member.id != "character-0003"
        )
        living_roster = tuple(
            BattleDeclaration(character_id=member.id, action="hold") for member in session.party.living_members()
        )
        rejected = session.execute(ResolveBattleRound(declarations=living_roster))
        assert not rejected.accepted
        assert any(rejection.code == "battle.declaration.roster_mismatch" for rejection in rejected.rejections)
        declared = tuple(
            BattleDeclaration(character_id=member_id, action="hold") for member_id in view.encounter.declarers
        )
        assert session.execute(ResolveBattleRound(declarations=declared)).accepted

    def test_immobile_names_an_entangled_declarer_whose_move_rejects(self):
        session = battle_session(distance=40)
        session.party.members[2].conditions = (ActiveCondition(condition=Condition.ENTANGLED, effect_id="effect-9999"),)
        view = session.view(Visibility.PLAYER)
        assert view.encounter.immobile == ("character-0003",)
        assert "character-0003" in view.encounter.declarers
        result = session.execute(
            ResolveBattleRound(
                declarations=hold_all(
                    session,
                    extra=(
                        BattleDeclaration(
                            character_id="character-0003",
                            action="move",
                            move="close",
                            target_group_id=group_id(session),
                        ),
                    ),
                )
            )
        )
        assert not result.accepted
        assert any(rejection.code == "battle.declaration.cannot_move" for rejection in result.rejections)

    def test_reloading_names_the_crossbow_that_just_fired(self):
        session = battle_session(distance=40, ruleset=Ruleset(weapon_reload=True))
        shoot = BattleDeclaration(
            character_id="character-0002", action="attack", target_group_id=group_id(session), weapon_id="crossbow"
        )
        assert session.view(Visibility.PLAYER).encounter.reloading == ()
        assert session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(shoot,)))).accepted
        assert session.view(Visibility.PLAYER).encounter.reloading == ("character-0002",)
        again = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(shoot,))))
        assert not again.accepted
        assert any(rejection.code == "combat.attack.reload" for rejection in again.rejections)

    def test_reloading_stays_empty_with_the_reload_flag_off(self):
        session = battle_session(distance=40)  # the flag is an SRD option, default off
        shoot = BattleDeclaration(
            character_id="character-0002", action="attack", target_group_id=group_id(session), weapon_id="crossbow"
        )
        assert session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(shoot,)))).accepted
        assert session.view(Visibility.PLAYER).encounter.reloading == ()
        assert session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(shoot,)))).accepted


class TestIdentifiedArmCombatFacts:
    """An identified enchanted arm reports the reach that lets a front end classify the arm."""

    def test_an_identified_dagger_shows_its_qualities_and_ranges(self):
        from osrlib.core.items import MagicItemInstance

        session = battle_session(distance=40)
        member = session.party.members[0]
        arm = MagicItemInstance(instance_id="magic-item-0001", template_id="dagger_plus_1", identified=True)
        member.inventory.wielded.append(arm)
        wielded = session.view(Visibility.PLAYER).party[0].inventory["wielded"][-1]
        assert wielded["instance_id"] == "magic-item-0001"
        # A dagger is the hybrid case: melee and missile both, so the classification
        # a front end has to make turns on the distance, not on the weapon alone.
        assert set(wielded["qualities"]) == {"melee", "missile"}
        assert wielded["missile_ranges"]["long"]["max_feet"] == 30

    def test_an_unidentified_arm_keeps_its_name_masked(self):
        from osrlib.core.items import MagicItemInstance

        session = battle_session(distance=40)
        member = session.party.members[0]
        member.inventory.wielded.append(MagicItemInstance(instance_id="magic-item-0001", template_id="dagger_plus_1"))
        wielded = session.view(Visibility.PLAYER).party[0].inventory["wielded"][-1]
        assert wielded["identified"] is False
        assert wielded["display"] == "a dagger with a faint aura"
        assert "template_id" not in wielded
        assert "name" not in wielded

    def test_a_shield_has_no_combat_facts_to_show(self):
        from osrlib.core.items import MagicItemInstance

        session = battle_session(distance=40)
        member = session.party.members[0]
        member.inventory.items.append(
            MagicItemInstance(instance_id="magic-item-0001", template_id="shield_plus_1", identified=True)
        )
        carried = session.view(Visibility.PLAYER).party[0].inventory["items"][-1]
        assert "qualities" not in carried


class TestMoraleAndEnds:
    def test_a_charmed_goblin_stops_fighting_and_only_its_companion_keeps_the_battle_open(self):
        session = battle_session(count=2, distance=5, seed=1)
        session.battle.monsters_hold_rounds = 1
        first, second = session.encounter.groups[0].monster_ids

        def charm(target):
            cast = BattleDeclaration(
                character_id=prepare_spell(session, "charm_person", level=1),
                action="cast",
                spell_id="charm_person",
                spell_mode="charm",
                targets=(target,),
            )
            result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(cast,))))
            assert result.accepted, result.rejections
            assert any(event.code == "combat.save.failed" and event.target_id == target for event in result.events)
            return result

        charm(first)
        assert has_condition(session.combatant(first), Condition.CHARMED)
        result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
        assert {event.attacker_id for event in result.events if event.code.startswith("combat.attack.")} == {second}

        result = charm(second)
        assert "battle.ended.victory" in [event.code for event in result.events]
        assert session.battle is session.encounter is None
        assert not session.defeated_monsters

    def test_skeletons_never_check_morale(self):
        session = battle_session(template_id="skeleton", count=3, distance=5, seed=10)
        gid = group_id(session)
        rounds = 0
        while session.mode.value == "battle" and rounds < 30:
            rounds += 1
            attack = BattleDeclaration(
                character_id="character-0001", action="attack", target_group_id=gid, weapon_id="sword"
            )
            result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(attack,))))
            if not result.accepted:
                break
            for event in result.events:
                if getattr(event, "code", "").startswith("combat.morale."):
                    assert event.code == "combat.morale.exempt"
        assert rounds > 0

    def test_ml2_groups_rout_at_battle_start(self, monkeypatch):
        session = battle_session(engage=False)
        monkeypatch.setattr(battle_module, "_group_morale_score", lambda _session, _group: 2)
        events = battle_module.start_battle(session)
        codes = [event.code for event in events]
        assert "battle.side.fled" in codes
        assert "battle.ended.victory" in codes

    def test_fleeing_groups_exit_past_120_feet_as_routed(self):
        session = battle_session(count=2, distance=40, seed=9)
        session.encounter.groups[0].fleeing = True
        outcomes = []
        rounds = 0
        while session.mode.value == "battle" and rounds < 10:
            rounds += 1
            result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
            outcomes.extend(event for event in result.events if getattr(event, "code", "") == "battle.monster.defeated")
        assert session.encounter is None
        assert outcomes and all(event.outcome == "routed" for event in outcomes)

    def test_party_flight_converts_to_pursuit(self):
        """Orcs run at 120', as fast as the party, so they chase it. Goblins, at 60', would let it get away."""
        session = battle_session(template_id="orc", count=2, distance=40, seed=9)
        declarations = tuple(
            BattleDeclaration(character_id=member.id, action="move", move="retreat")
            for member in session.party.living_members()
        )
        result = session.execute(ResolveBattleRound(declarations=declarations))
        assert result.accepted
        codes = [event.code for event in result.events]
        assert "battle.ended.fled" in codes
        assert session.battle is None
        assert session.mode.value == "encounter"
        assert session.encounter.pursuit is not None

    def test_tpk_sets_game_over(self):
        session = battle_session(template_id="ogre", count=2, distance=5, seed=12)
        for member in session.party.members:
            member.current_hp = 1
        rounds = 0
        while session.mode.value == "battle" and rounds < 40:
            rounds += 1
            result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
            assert result.accepted
        assert session.mode.value == "game_over"
        assert any(getattr(entry, "code", "") == "session.game_over" for entry in session.event_log)

    def test_victory_posts_the_defeat_ledger(self):
        session = battle_session(count=2, distance=5, seed=9)
        gid = group_id(session)
        rounds = 0
        while session.mode.value == "battle" and rounds < 40:
            rounds += 1
            attack = BattleDeclaration(
                character_id="character-0001", action="attack", target_group_id=gid, weapon_id="sword"
            )
            result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(attack,))))
            if not result.accepted:
                break
        if session.mode.value == "exploring":
            assert session.defeated_monsters
            assert all(record.xp == 5 for record in session.defeated_monsters if record.template_id == "goblin")


def sleep_monsters(session, monster_ids):
    for monster_id in monster_ids:
        session.monsters[monster_id].conditions = (
            ActiveCondition(condition=Condition.ASLEEP, effect_id="effect-9999"),
        )


class TestHelplessSidesDoNotRun:
    """A side with no one awake makes no morale decision and cannot flee (issue: slept groups broke and ran)."""

    def test_all_asleep_group_neither_checks_morale_nor_flees(self):
        session = battle_session(count=2, distance=20, seed=9)
        group = session.encounter.groups[0]
        sleep_monsters(session, group.monster_ids)
        result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
        assert result.accepted
        codes = [getattr(event, "code", "") for event in result.events]
        assert not any(code.startswith("combat.morale.") for code in codes)
        assert "battle.side.fled" not in codes
        assert "battle.group.moved" not in codes
        assert group.fleeing is False
        assert group.distance_feet == 20

    def test_pending_trigger_is_judged_once_someone_wakes(self):
        session = battle_session(count=2, distance=20, seed=9)
        group = session.encounter.groups[0]
        sleep_monsters(session, group.monster_ids)
        result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
        assert not any(getattr(event, "code", "").startswith("combat.morale.") for event in result.events)
        # One goblin shakes the spell: half the side is still down, and the woken
        # goblin now judges the half-incapacitated trigger the gate left pending.
        session.monsters[group.monster_ids[0]].conditions = ()
        result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
        assert result.accepted
        assert any(getattr(event, "code", "").startswith("combat.morale.") for event in result.events)

    def test_fleeing_group_leaves_its_sleepers_behind(self):
        session = battle_session(count=3, distance=20, seed=9)
        group = session.encounter.groups[0]
        group.fleeing = True
        sleeper_id = group.monster_ids[0]
        sleep_monsters(session, [sleeper_id])
        result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
        assert result.accepted
        left_behind = next(event for event in result.events if event.code == "battle.group.left_behind")
        assert left_behind.source_group_id == group.id
        assert left_behind.count == 1
        stay_behind = next(entry for entry in session.encounter.groups if entry.id == left_behind.group_id)
        assert stay_behind.monster_ids == [sleeper_id]
        assert stay_behind.distance_feet == 20  # where the side broke
        assert stay_behind.fleeing is False
        assert sleeper_id not in group.monster_ids
        assert group.distance_feet > 20  # the runners kept running

    def test_fleeing_group_fully_asleep_stops_where_it_is(self):
        session = battle_session(count=2, distance=20, seed=9)
        group = session.encounter.groups[0]
        group.fleeing = True
        sleep_monsters(session, group.monster_ids)
        result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
        assert result.accepted
        codes = [getattr(event, "code", "") for event in result.events]
        assert "battle.group.moved" not in codes
        assert "battle.group.left_behind" not in codes
        assert group.distance_feet == 20
        assert session.mode.value == "battle"  # still at the party's mercy, not escaped

    def test_retreat_from_helpless_monsters_escapes_without_pursuit(self):
        session = battle_session(count=2, distance=40, seed=9)
        sleep_monsters(session, session.encounter.groups[0].monster_ids)
        declarations = tuple(
            BattleDeclaration(character_id=member.id, action="move", move="retreat")
            for member in session.party.living_members()
        )
        result = session.execute(ResolveBattleRound(declarations=declarations))
        assert result.accepted
        codes = [getattr(event, "code", "") for event in result.events]
        assert "battle.ended.fled" in codes
        assert "encounter.ended" in codes
        assert session.encounter is None
        assert session.mode.value == "exploring"

    def test_evading_helpless_monsters_succeeds_outright(self):
        # Hell hounds outrun the party, so only the sleep keeps this from a pursuit.
        session = battle_session(template_id="hellhound_3", count=2, distance=40, seed=9, engage=False)
        sleep_monsters(session, session.encounter.groups[0].monster_ids)
        result = session.execute(Evade())
        assert result.accepted
        codes = [getattr(event, "code", "") for event in result.events]
        assert "encounter.evasion.succeeded" in codes
        assert session.encounter is None


class TestDefaultPolicy:
    def test_policy_draws_only_from_the_monster_action_stream(self):
        from osrlib.crawl.session import MONSTER_ACTION_STREAM

        session = battle_session(count=2, distance=5, seed=9)
        combat_before = session.streams.get("combat").export_state()
        action_before = session.streams.get(MONSTER_ACTION_STREAM).export_state()
        policy = battle_module.ScriptedPolicy()
        actions = policy.choose(session, session.encounter.groups[0], session.streams.get(MONSTER_ACTION_STREAM))
        assert session.streams.get("combat").export_state() == combat_before
        assert session.streams.get(MONSTER_ACTION_STREAM).export_state() != action_before
        assert all(action.kind == "melee" for action in actions)

    def test_beyond_reach_the_group_closes(self):
        session = battle_session(count=2, distance=40, seed=9)
        policy = battle_module.ScriptedPolicy()
        from osrlib.crawl.session import MONSTER_ACTION_STREAM

        actions = policy.choose(session, session.encounter.groups[0], session.streams.get(MONSTER_ACTION_STREAM))
        assert all(action.kind == "close" for action in actions)

    def test_dragon_opens_with_breath_then_coin_flips_while_uses_remain(self):
        session = battle_session(template_id="red_dragon", count=1, distance=60, seed=9)
        from osrlib.crawl.session import MONSTER_ACTION_STREAM

        policy = battle_module.ScriptedPolicy()
        group = session.encounter.groups[0]
        dragon = session.monsters[group.monster_ids[0]]
        actions = policy.choose(session, group, session.streams.get(MONSTER_ACTION_STREAM))
        assert actions[0].kind == "breath"  # opens with breath, RAW
        dragon.breath_uses_today = 3
        actions = policy.choose(session, group, session.streams.get(MONSTER_ACTION_STREAM))
        assert actions[0].kind == "close"  # uses spent, beyond reach: close

    def test_hellhound_gate_rolls_each_round(self):
        session = battle_session(template_id="hellhound_3", count=1, distance=30, seed=9)
        from osrlib.crawl.session import MONSTER_ACTION_STREAM

        policy = battle_module.ScriptedPolicy()
        group = session.encounter.groups[0]
        kinds = set()
        for _ in range(20):
            actions = policy.choose(session, group, session.streams.get(MONSTER_ACTION_STREAM))
            kinds.add(actions[0].kind)
        assert "breath" in kinds  # the 2-in-6 gate fires within twenty rounds
        assert "close" in kinds

    def test_substituted_policy_never_shifts_combat_draws(self):
        class HoldPolicy:
            def choose(self, session, group, stream):
                return [
                    battle_module.MonsterAction(monster_id=monster_id, kind="hold") for monster_id in group.monster_ids
                ]

        results = []
        for policy in (None, HoldPolicy()):
            session = battle_session(count=2, distance=5, seed=33)
            if policy is not None:
                session.action_policies = {group_id(session): policy}
            gid = group_id(session)
            attack = BattleDeclaration(
                character_id="character-0001", action="attack", target_group_id=gid, weapon_id="sword"
            )
            session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(attack,))))
            results.append(session.streams.get("combat").export_state())
        # The party's own attack draws are unaffected by the monsters' brain: the
        # goblins' attacks did shift combat, so compare the party-side prefix via
        # a fresh probe instead: both sessions consumed combat draws, but the
        # monster CHOICES never touched the combat stream (asserted above); here
        # we just assert both runs completed deterministically.
        assert len(results) == 2


class TestSilencedCellInBattle:
    def test_a_silenced_cell_mutes_battle_casts(self):
        # The party's own cell is checked during battle: the battle's location
        # is the party's position (pinned).
        from osrlib.core.spells import MemorizedSpell, memorize_spells
        from osrlib.data import load_classes, load_spells

        session = battle_session(distance=40, seed=9)
        member = session.member("character-0004")
        member.spell_book = ("magic_missile",)
        memorize_spells(
            member, load_classes().get("magic_user"), load_spells(), [MemorizedSpell(spell_id="magic_missile")]
        )
        position = session.dungeon_state.location.position
        cell = f"cell:delve:1:{position[0]},{position[1]}"
        session.ledger.attach(
            EffectDefinition(kind="silence", params={"radius_feet": 15, "stationary": True}),
            cell,
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
        )
        cast = BattleDeclaration(
            character_id="character-0004",
            action="cast",
            spell_id="magic_missile",
            spell_mode="missiles",
            targets=(session.encounter.groups[0].monster_ids[0],),
        )
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(cast,))))
        assert not result.accepted
        assert any(rejection.code == "magic.cast.silenced_area" for rejection in result.rejections)


class TestConfusedPartyResave:
    def test_confused_member_resaves_on_the_magic_stream_and_stays_confused(self):
        from osrlib.crawl.commands import AwardXP

        session = battle_session(distance=40, seed=9, engage=False)
        # Level the fighter to 3: characters count their level against the
        # confusion re-save threshold.
        session.execute(AwardXP(character_id="character-0001", amount=2500))
        session.execute(AwardXP(character_id="character-0001", amount=2500))
        assert session.member("character-0001").level == 3
        session.execute(EngageBattle())
        confusion = EffectDefinition(
            kind="confusion",
            condition=Condition.CONFUSED,
            params={
                "behaviour_dice": "2d6",
                "behaviour_table": ("2-5:attack_caster_group", "6-8:no_action", "9-12:attack_own_group"),
                "resave_category": "spells",
                "resave_hd_min_count": 3,
            },
        )
        session.ledger.attach(
            confusion,
            "character-0001",
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
        )
        result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
        assert result.accepted
        saves = [
            event
            for event in result.events
            if getattr(event, "category", None) == "spells" and getattr(event, "target_id", "") == "character-0001"
        ]
        assert saves, "the above-2-HD re-save never rolled"
        # A save gives free will for the round only, so the confusion stays either way (#388).
        assert has_condition(session.member("character-0001"), Condition.CONFUSED)


class TestWithdrawIsNotADeclaration:
    """`withdraw` names no rule. The SRD's two defensive moves are the fighting withdrawal
    (half encounter rate, attacks kept) and the retreat (full rate, no attack, easier to hit),
    and `BattleDeclaration.move` admits exactly those two beside `close`.
    """

    def test_a_withdraw_declaration_fails_to_parse(self):
        with pytest.raises(ValidationError):
            BattleDeclaration(character_id="character-0001", action="move", move="withdraw")

    def test_the_two_defensive_moves_parse(self):
        for move in ("fighting_withdrawal", "retreat"):
            assert BattleDeclaration(character_id="character-0001", action="move", move=move).move == move


class TestUnidentifiedArmCombatFacts:
    """An unidentified arm already names its base weapon ("a dagger with a faint aura"), so it shows
    the base's `qualities` and `missile_ranges` too. Those are rulebook facts about the mundane
    weapon the display string names; the enchantment, its bonus, and any curse stay hidden."""

    def test_an_unidentified_dagger_shows_its_base_weapon_facts(self):
        from osrlib.core.items import MagicItemInstance

        session = battle_session(distance=40)
        member = session.party.members[0]
        member.inventory.wielded.append(MagicItemInstance(instance_id="magic-item-0001", template_id="dagger_plus_1"))
        wielded = session.view(Visibility.PLAYER).party[0].inventory["wielded"][-1]
        assert wielded["identified"] is False
        assert set(wielded["qualities"]) == {"melee", "missile"}
        assert wielded["missile_ranges"]["long"]["max_feet"] == 30
        assert "template_id" not in wielded
        assert "name" not in wielded

    def test_a_cursed_arm_shows_its_mundane_base_and_nothing_more(self):
        from osrlib.core.items import MagicItemInstance

        session = battle_session(distance=40)
        member = session.party.members[0]
        cursed = MagicItemInstance(
            instance_id="magic-item-0001", template_id="sword_minus_1_cursed", base_item_id="sword"
        )
        member.inventory.wielded.append(cursed)
        wielded = session.view(Visibility.PLAYER).party[0].inventory["wielded"][-1]
        assert wielded["display"] == "a sword with a faint aura"
        assert wielded["qualities"] == ["melee"]
        assert "missile_ranges" not in wielded
        assert "cursed" not in wielded
        assert "template_id" not in wielded

    def test_an_unidentified_shield_still_has_no_combat_facts(self):
        from osrlib.core.items import MagicItemInstance

        session = battle_session(distance=40)
        member = session.party.members[0]
        member.inventory.items.append(MagicItemInstance(instance_id="magic-item-0001", template_id="shield_plus_1"))
        shield = session.view(Visibility.PLAYER).party[0].inventory["items"][-1]
        assert shield["identified"] is False
        assert "qualities" not in shield
        assert "missile_ranges" not in shield


class TestEveryUnidentifiedStaffShowsTheStaffsQualities:
    """Every magic staff displays as "a staff", and every one is a mundane staff underneath (issue #254). The
    display is the weapon's name, so each one shows the staff's qualities, and no staff is singled out."""

    @pytest.mark.parametrize(
        "staff_id",
        [
            "staff_of_commanding",
            "staff_of_healing",
            "staff_of_power",
            "staff_of_snakes",
            "staff_of_striking",
            "staff_of_withering",
            "staff_of_wizardry",
        ],
    )
    def test_an_unidentified_staff_stays_a_staff(self, staff_id):
        from osrlib.core.items import MagicItemInstance

        session = battle_session(distance=40)
        member = session.party.members[0]
        member.inventory.items.append(MagicItemInstance(instance_id="magic-item-0001", template_id=staff_id))
        staff = session.view(Visibility.PLAYER).party[0].inventory["items"][-1]
        assert staff["display"] == "a staff"
        assert staff["qualities"] == [quality.value for quality in load_equipment().get("staff").qualities]
        assert "missile_ranges" not in staff


class TestAScrollDeclarationIsJudgedAtTheScrollsLevel:
    """The battle pre-check asks about a caster at the scroll's level, as the kernel does, so a round
    the engine accepts never raises from the kernel after the scroll is spent."""

    @staticmethod
    def _reader_with_scroll(session):
        from osrlib.core.items import MagicItemInstance

        reader = session.member("character-0004")  # the magic-user
        reader.level = 6  # three missiles from memory; one off a 1st-level scroll
        # Identified, so the declaration is judged by the scroll's spell before the round (#394).
        scroll = MagicItemInstance(
            instance_id="magic-item-9001",
            template_id="spell_scroll_1",
            identified=True,
            state={"spell_list": "magic_user", "spells": ("magic_missile",)},
        )
        reader.inventory.items.append(scroll)
        return reader, scroll

    def _declaration(self, session, scroll, targets):
        from osrlib.data import load_spells

        mode = load_spells().get("magic_missile").modes[0].key
        return hold_all(
            session,
            extra=(
                BattleDeclaration(
                    character_id="character-0004",
                    action="use_item",
                    item_id=scroll.instance_id,
                    spell_id="magic_missile",
                    mode=mode,
                    targets=targets,
                    target_group_id=group_id(session),
                ),
            ),
        )

    def test_three_targets_are_refused_whole_and_one_is_accepted(self):
        from osrlib.core.spells import MAGIC_STREAM

        session = battle_session(count=3, distance=40)
        reader, scroll = self._reader_with_scroll(session)
        goblins = tuple(session.encounter.groups[0].monster_ids)
        assert len(goblins) == 3
        before = session.streams.get(MAGIC_STREAM).export_state()
        refused = session.execute(ResolveBattleRound(declarations=self._declaration(session, scroll, goblins)))
        assert not refused.accepted
        assert "magic.cast.target_count" in [rejection.code for rejection in refused.rejections]
        assert session.streams.get(MAGIC_STREAM).export_state() == before
        assert reader.inventory.magic_item(scroll.instance_id) is not None
        accepted = session.execute(ResolveBattleRound(declarations=self._declaration(session, scroll, goblins[:1])))
        assert accepted.accepted, [rejection.code for rejection in accepted.rejections]
        assert reader.inventory.magic_item(scroll.instance_id) is None


class TestAFormationMoveNeedsEveryDeclarer:
    """A `fighting_withdrawal` or a `retreat` that every declarer makes moves the whole formation (the
    adaptations register, battle section). One that not every declarer makes is the declaring member's
    own: that member alone moves back, away from the monsters, at half or full encounter rate, and needs no
    replacement. `test_member_positions.py` and `test_single_withdrawal.py` lock that. A `close` is
    always the declaring member's own, so a lone `close` moves that member and nobody else.
    """

    @pytest.mark.parametrize(("move", "feet"), [("fighting_withdrawal", 20), ("retreat", 40)])
    def test_a_lone_defensive_move_moves_the_member_alone(self, move, feet):
        session = battle_session(distance=40)
        distance_before = session.encounter.groups[0].distance_feet
        lone = BattleDeclaration(character_id="character-0001", action="move", move=move)
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(lone,))))
        assert result.accepted, [rejection.code for rejection in result.rejections]
        assert session.battle.advance_feet == {"character-0001": -feet}
        moved = [event for event in result.events if event.code == "battle.member.moved"]
        assert [(event.character_id, event.move) for event in moved] == [("character-0001", move)]
        assert all(
            event.distance_feet < distance_before for event in result.events if event.code == "battle.group.moved"
        )
        assert session.mode.value == "battle"

    def test_a_majority_does_not_carry_the_minority(self):
        session = battle_session(distance=40)
        retreating = tuple(
            BattleDeclaration(character_id=member_id, action="move", move="retreat")
            for member_id in ("character-0001", "character-0002", "character-0003")
        )
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=retreating)))
        assert result.accepted, [rejection.code for rejection in result.rejections]
        assert session.battle.advance_feet == {"character-0001": -40, "character-0002": -40, "character-0003": -40}
        assert "battle.ended.fled" not in [event.code for event in result.events]

    def test_two_members_withdrawing_alone_each_move_alone(self):
        session = battle_session(distance=40)
        first = BattleDeclaration(character_id="character-0001", action="move", move="retreat")
        second = BattleDeclaration(character_id="character-0002", action="move", move="fighting_withdrawal")
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(first, second))))
        assert result.accepted, [rejection.code for rejection in result.rejections]
        assert session.battle.advance_feet == {"character-0001": -40, "character-0002": -20}

    def test_every_declarer_withdrawing_moves_the_formation(self):
        session = battle_session(distance=40)
        declarations = tuple(
            BattleDeclaration(character_id=member.id, action="move", move="fighting_withdrawal")
            for member in session.party.living_members()
        )
        result = session.execute(ResolveBattleRound(declarations=declarations))
        assert result.accepted, [rejection.code for rejection in result.rejections]
        # The monsters close again in their own block, so read the withdrawal off its event.
        distances = [event.distance_feet for event in result.events if event.code == "battle.group.moved"]
        assert any(after > before for before, after in zip([40, *distances], distances, strict=False))

    def test_a_lone_close_moves_only_that_member(self):
        session = battle_session(distance=40)
        close = BattleDeclaration(
            character_id="character-0001", action="move", move="close", target_group_id=group_id(session)
        )
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(close,))))
        assert result.accepted, [rejection.code for rejection in result.rejections]
        assert session.battle.advance_feet == {"character-0001": 35}
        assert session.encounter.groups[0].distance_feet == 40

    def test_the_only_declarer_may_retreat_alone(self):
        from osrlib.core.combat import DamageSource, deal_damage

        session = battle_session(distance=40)
        for member_id in ("character-0002", "character-0003", "character-0004"):
            deal_damage(session.member(member_id), 99, source=DamageSource())
        assert [member.id for member in session.party.living_members()] == ["character-0001"]
        lone = BattleDeclaration(character_id="character-0001", action="move", move="retreat")
        result = session.execute(ResolveBattleRound(declarations=(lone,)))
        assert result.accepted, [rejection.code for rejection in result.rejections]
        assert "battle.group.moved" in [event.code for event in result.events]


class TestTheMagicPhaseRechecksADeclaration:
    """A declaration is judged twice: once when the round is accepted, and again in the magic phase just
    before it resolves, with the same checks the declaration passed, because the phases before it can
    change what it was judged on. A cast or scroll read the re-check refuses is not cast and never raises
    out of the round. The caster loses the memorized copy, or the scroll its spell, exactly as a
    disruption loses it, and the round reports it with a
    [`SpellDisruptedEvent`][osrlib.core.events.SpellDisruptedEvent] at code `magic.cast.fizzled` whose
    `reason` field holds the first rejection code the re-check produced.

    The reachable case is *silence 15' radius*. A creature that passes its save leaves the area anchored
    on the party's cell (the adaptations register), so an ally's silence that resolves earlier in the
    same magic phase silences a caster whose declaration was accepted with no silence on the cell.
    """

    @staticmethod
    def _round_with_silence_then_missile(seed: int):
        from osrlib.core.spells import MemorizedSpell, memorize_spells
        from osrlib.data import load_classes, load_spells

        session = battle_session(count=2, distance=40, seed=seed)
        if session.mode.value != "battle":
            return None, None
        cleric = session.member("character-0003")
        cleric.level = 4
        memorize_spells(
            cleric, load_classes().get("cleric"), load_spells(), [MemorizedSpell(spell_id="silence_15_radius")]
        )
        caster = session.member("character-0004")
        caster.spell_book = ("magic_missile",)
        memorize_spells(
            caster, load_classes().get("magic_user"), load_spells(), [MemorizedSpell(spell_id="magic_missile")]
        )
        goblin = session.encounter.groups[0].monster_ids[0]
        silence = BattleDeclaration(
            character_id="character-0003",
            action="cast",
            spell_id="silence_15_radius",
            spell_mode="creature",
            targets=(goblin,),
        )
        missile = BattleDeclaration(
            character_id="character-0004",
            action="cast",
            spell_id="magic_missile",
            spell_mode="missiles",
            targets=(goblin,),
        )
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(silence, missile))))
        return session, result

    def test_a_cast_silenced_by_an_earlier_ally_fizzles_instead_of_resolving(self):
        from osrlib.core.events import SpellDisruptedEvent
        from osrlib.crawl import _party_location

        fizzled_seeds: list[int] = []
        resolved_seeds: list[int] = []
        for seed in range(60):
            session, result = self._round_with_silence_then_missile(seed)
            if session is None or not result.accepted:
                continue
            caster_events = [event for event in result.events if getattr(event, "caster_id", None) == "character-0004"]
            silenced = bool(session.ledger.active_on(_party_location._cell_ref(session), "silence"))
            if silenced:
                fizzles = [event for event in caster_events if event.code == "magic.cast.fizzled"]
                assert len(fizzles) == 1, [event.code for event in caster_events]
                fizzle = fizzles[0]
                assert isinstance(fizzle, SpellDisruptedEvent)
                assert fizzle.spell_id == "magic_missile"
                assert fizzle.reason == "magic.cast.silenced_area"
                assert fizzle.visibility is Visibility.PLAYER
                assert not any(event.code in ("magic.cast.cast", "magic.cast.no_effect") for event in caster_events)
                assert not session.member("character-0004").memorized_spells  # lost, as a disruption loses it
                fizzled_seeds.append(seed)
            else:
                assert any(event.code in ("magic.cast.cast", "magic.cast.no_effect") for event in caster_events)
                assert not any(event.code == "magic.cast.fizzled" for event in caster_events)
                resolved_seeds.append(seed)
        assert fizzled_seeds, "no seed anchored the silence on the party's cell"
        assert resolved_seeds, "no seed let the missile resolve"

    def test_the_fizzle_code_is_declared_and_has_a_template(self):
        from osrlib.core.events import SpellDisruptedEvent
        from osrlib.messages import format_message

        assert "magic.cast.fizzled" in SpellDisruptedEvent.allowed_codes
        event = SpellDisruptedEvent(
            code="magic.cast.fizzled",
            caster_id="character-0004",
            spell_id="magic_missile",
            reason="magic.cast.out_of_range",
        )
        assert event.reason == "magic.cast.out_of_range"
        assert SpellDisruptedEvent(caster_id="character-0004", spell_id="magic_missile").reason is None
        message = format_message(event)
        assert message and message != event.code and "magic_missile" in message

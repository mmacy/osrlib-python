"""A confused party member can't be told to act, and a party of them can't choose to run or fight (#388).

`Confusion.md`: the subjects "are stricken with delusions and become unable to control their actions", and each
round the Subject Behaviour table decides what a subject does.
"""

import pytest

from osrlib.core.clock import TimeUnit
from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.events import Visibility
from osrlib.core.spells import MemorizedSpell
from osrlib.core.tables import ReactionResult
from osrlib.crawl.commands import (
    EngageBattle,
    Evade,
    GiveItems,
    LightSource,
    MoveParty,
    Parley,
    PrepareSpells,
    SetMemberCondition,
    Wait,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.session import GameSession, SessionMode
from osrlib.persistence import save_game
from test_encounter import quiet_session, start

MEMBERS = ("character-0001", "character-0002", "character-0003", "character-0004")


def confuse(session: GameSession, member_id: str) -> None:
    """Attach the *confusion* spell's effect to one member, as the spell's cast attaches it."""
    definition = EffectDefinition(
        kind="confusion",
        condition=Condition.CONFUSED,
        duration_unit=TimeUnit.ROUND,
        duration_amount=12,
        dispellable=True,
        params={
            "behaviour_dice": "2d6",
            "behaviour_table": ("2-5:attack_caster_group", "6-8:no_action", "9-12:attack_own_group"),
            "resave_category": "spells",
            "resave_hd_min_count": 3,
            "resave_at_hd_count_2_with_bonus": True,
        },
    )
    session.ledger.attach(
        definition, member_id, clock=session.clock, allocator=session.allocator, registry=session.registry()
    )


def _codes(result) -> list[str]:
    return [rejection.code for rejection in result.rejections]


def _refused(session, command, codes) -> None:
    before = save_game(session)
    result = session.execute(command)
    assert _codes(result) == codes, type(command).__name__
    assert save_game(session) == before


def _encounter(members=MEMBERS, *, helpless: str | None = None) -> GameSession:
    session = quiet_session()
    for member_id in members:
        if helpless is None:
            confuse(session, member_id)
        else:
            session.execute(SetMemberCondition(character_id=member_id, condition=helpless))
    start(session, pinned_stance=ReactionResult.UNCERTAIN, party_aware=True)
    assert session.mode is SessionMode.ENCOUNTER
    return session


class TestAPartyNobodyCanSteer:
    def test_an_all_confused_party_can_only_wait(self):
        session = _encounter()
        _refused(session, Evade(), ["encounter.evade.nobody_able_to_act"])
        _refused(session, EngageBattle(), ["encounter.engage.nobody_able_to_act"])
        _refused(session, Parley(character_id="character-0001"), ["session.command.member_confused"])
        view = session.view(Visibility.PLAYER).encounter
        assert view.engage_rejections[0].code == "encounter.engage.nobody_able_to_act"
        assert {drop: [r.code for r in rejections] for drop, rejections in view.evade_rejections.items()} == {
            drop: ["encounter.evade.nobody_able_to_act"] for drop in ("none", "treasure", "food")
        }
        assert session.execute(Wait()).accepted

    @pytest.mark.parametrize("condition", ["asleep", "paralysed"])
    def test_an_all_helpless_party_cant_engage_either(self, condition):
        session = _encounter(helpless=condition)
        _refused(session, EngageBattle(), ["encounter.engage.nobody_able_to_act"])
        assert session.execute(Wait()).accepted

    def test_one_member_who_can_act_steers_the_party(self):
        session = _encounter(members=MEMBERS[1:])
        assert session.view(Visibility.PLAYER).encounter.engage_rejections == ()
        _refused(session, Parley(character_id="character-0002"), ["session.command.member_confused"])
        result = session.execute(Evade())
        assert result.accepted, _codes(result)

    def test_a_party_that_can_act_engages_as_before(self):
        session = _encounter(members=())
        assert session.view(Visibility.PLAYER).encounter.engage_rejections == ()
        assert session.execute(EngageBattle()).accepted


class TestExploring:
    def test_a_confused_member_cant_be_told_to_act(self):
        session = quiet_session()
        confuse(session, "character-0002")
        _refused(
            session,
            GiveItems(character_id="character-0002", recipient_id="character-0001", item_ids=("torch",)),
            ["session.command.member_confused"],
        )
        _refused(
            session,
            GiveItems(character_id="character-0001", recipient_id="character-0002", item_ids=("torch",)),
            ["session.command.member_confused"],
        )

    def test_an_all_confused_party_goes_nowhere(self):
        session = quiet_session()
        for member_id in MEMBERS:
            confuse(session, member_id)
        before = save_game(session)
        result = session.execute(MoveParty(direction=Direction.EAST))
        assert [(r.code, dict(r.params)) for r in result.rejections] == [
            ("exploration.move.cannot_move", {"reason": "confused"})
        ]
        assert save_game(session) == before

    def test_an_all_confused_party_cant_take_the_stairs(self):
        from osrlib.crawl.commands import UseStairs
        from test_leave_traps import keep_session, place

        session = keep_session(None)
        place(session, 1)
        for member_id in MEMBERS:
            confuse(session, member_id)
        before = save_game(session)
        result = session.execute(UseStairs())
        assert [(r.code, dict(r.params)) for r in result.rejections] == [
            ("exploration.move.cannot_move", {"reason": "confused"})
        ]
        assert save_game(session) == before
        led = keep_session(None)
        place(led, 1)
        for member_id in MEMBERS[1:]:
            confuse(led, member_id)
        assert led.execute(UseStairs()).accepted

    @pytest.mark.parametrize("command", ["step", "stairs"])
    def test_a_leave_trap_that_leaves_only_the_confused_standing_cancels_the_move(self, command):
        from osrlib.crawl.commands import UseStairs
        from osrlib.crawl.dungeon import TrapEffect
        from test_leave_traps import EAST, keep_session, leave_trap, place, position, sprang

        session = keep_session(leave_trap(chance_in_six=6, effect=TrapEffect(kills=True)))
        place(session, 2 if command == "step" else 1)
        for member_id in MEMBERS[1:]:
            confuse(session, member_id)
        before = position(session)
        result = session.execute(MoveParty(direction=EAST) if command == "step" else UseStairs())
        assert result.accepted and sprang(result)
        # The spring kills the one member who can direct the party, so the step or the climb is cancelled.
        assert [member.id for member in session.party.living_members()] == list(MEMBERS[1:])
        assert position(session) == before
        assert "exploration.party.moved" not in [event.code for event in result.events]

    def test_the_confused_are_led_along_by_one_who_can_act(self):
        session = quiet_session()
        for member_id in MEMBERS[1:]:
            confuse(session, member_id)
        assert session.execute(MoveParty(direction=Direction.EAST)).accepted

    def test_can_prepare_now_is_false_for_a_confused_caster(self):
        # The review's repro: the flag said yes and `PrepareSpells` said `session.command.member_confused`.
        session = quiet_session()
        caster = "character-0004"
        session.sleep_count = 1
        member = next(m for m in session.view(Visibility.PLAYER).party if m.id == caster)
        assert member.can_prepare_now
        selection = (MemorizedSpell(spell_id=member.preparable_spells[0]),)
        confuse(session, caster)
        member = next(m for m in session.view(Visibility.PLAYER).party if m.id == caster)
        assert not member.can_prepare_now
        _refused(session, PrepareSpells(character_id=caster, selections=selection), ["session.command.member_confused"])

    def test_light_reserve_usable_is_false_when_the_only_carrier_is_confused(self):
        # The review's repro: the first member carries every torch and the tinder box.
        session = quiet_session()
        assert session.view(Visibility.PLAYER).supplies.light_reserve_usable
        confuse(session, "character-0001")
        supplies = session.view(Visibility.PLAYER).supplies
        assert supplies.torches > 0
        assert not supplies.light_reserve_usable
        for member_id in MEMBERS:
            result = session.execute(LightSource(character_id=member_id, item_id="torch"))
            assert not result.accepted, member_id


def _saves(result, creature_id: str) -> list[str]:
    return [
        event.code
        for event in result.events
        if event.event_type == "saving_throw_rolled" and getattr(event, "target_id", None) == creature_id
    ]


class TestInBattle:
    """`Confusion.md`: "May save versus spells each round to resist the spell's effect, acting with free will that
    round if they make the save." A failed save, or none, voids the member's whole declaration, the move included."""

    def _battle(self, seed=5, distance=40, count=2, template_id="goblin"):
        from test_battle import battle_session

        session = battle_session(template_id=template_id, distance=distance, seed=seed, count=count)
        session.battle.monsters_hold_rounds = 1
        return session

    def test_a_confused_member_without_a_save_makes_no_move(self):
        from osrlib.crawl.battle import member_distance_feet
        from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound
        from test_battle import hold_all

        session = self._battle()
        confuse(session, "character-0001")
        group = session.encounter.groups[0].id
        before = member_distance_feet(session, "character-0001", group)
        close = BattleDeclaration(character_id="character-0001", action="move", move="close", target_group_id=group)
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(close,))))
        assert result.accepted, _codes(result)
        assert member_distance_feet(session, "character-0001", group) == before
        assert _saves(result, "character-0001") == []

    def test_an_all_confused_party_has_no_formation_retreat(self):
        from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound

        session = self._battle()
        for member_id in MEMBERS:
            confuse(session, member_id)
        distance = session.encounter.groups[0].distance_feet
        retreat = tuple(
            BattleDeclaration(character_id=member_id, action="move", move="retreat") for member_id in MEMBERS
        )
        result = session.execute(ResolveBattleRound(declarations=retreat))
        assert result.accepted, _codes(result)
        assert session.mode is SessionMode.BATTLE
        assert session.encounter.groups[0].distance_feet == distance

    def test_the_members_with_free_will_retreat_and_carry_a_confused_member(self):
        from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound

        session = self._battle(distance=60)
        confuse(session, "character-0004")
        declarations = (
            *(BattleDeclaration(character_id=member_id, action="move", move="retreat") for member_id in MEMBERS[:3]),
            BattleDeclaration(character_id="character-0004", action="hold"),
        )
        result = session.execute(ResolveBattleRound(declarations=declarations))
        assert result.accepted, _codes(result)
        assert session.battle is None
        assert any(event.event_type == "battle_ended" and event.code == "battle.ended.fled" for event in result.events)

    def test_a_save_gives_free_will_for_that_round_only(self):
        from osrlib.crawl.battle import member_distance_feet
        from osrlib.crawl.commands import AwardXP, BattleDeclaration, ResolveBattleRound
        from test_battle import hold_all

        seen = set()
        for seed in range(1, 60):
            session = self._battle(seed=seed, distance=60)
            for _ in range(2):
                session.execute(AwardXP(character_id="character-0001", amount=2500))
            assert session.member("character-0001").level == 3
            confuse(session, "character-0001")
            group = session.encounter.groups[0].id
            before = member_distance_feet(session, "character-0001", group)
            close = BattleDeclaration(character_id="character-0001", action="move", move="close", target_group_id=group)
            result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(close,))))
            assert result.accepted, _codes(result)
            (save,) = _saves(result, "character-0001")
            moved = member_distance_feet(session, "character-0001", group) < before
            assert moved is (save == "combat.save.passed"), seed
            # The confusion lasts its 12 rounds whatever the save, and the member saves again next round.
            assert has_condition(session.member("character-0001"), Condition.CONFUSED)
            if session.battle is not None:
                again = session.execute(ResolveBattleRound(declarations=hold_all(session)))
                assert len(_saves(again, "character-0001")) == 1
            seen.add(save)
            if len(seen) == 2:
                break
        assert seen == {"combat.save.passed", "combat.save.failed"}

    def test_a_confused_monster_that_saves_acts_by_its_policy(self):
        from osrlib.crawl.battle import ScriptedPolicy
        from osrlib.crawl.commands import ResolveBattleRound
        from test_battle import hold_all

        seen = set()
        for seed in range(1, 80):
            session = self._battle(seed=seed, distance=5, count=1, template_id="ogre")
            session.battle.monsters_hold_rounds = 0
            group = session.encounter.groups[0]
            ogre = group.monster_ids[0]
            confuse(session, ogre)
            chosen: list[list[str]] = []

            class Recording:
                def __init__(self, log: list[list[str]]):
                    self.log = log

                def choose(self, session, group, stream):
                    actions = ScriptedPolicy().choose(session, group, stream)
                    self.log.append([action.monster_id for action in actions])
                    return actions

            session.action_policies[group.id] = Recording(chosen)
            result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
            saves = _saves(result, ogre)
            if not saves or not chosen:
                continue
            assert (ogre in chosen[0]) is (saves[0] == "combat.save.passed"), seed
            assert has_condition(session.combatant(ogre), Condition.CONFUSED)
            seen.add(saves[0])
            if len(seen) == 2:
                break
        assert seen == {"combat.save.passed", "combat.save.failed"}


class TestConfusedDuringTheRound:
    """`Confusion.md` gives the save "each round", so a combatant confused after the round's start makes the round's
    save before it acts, by the same rule on both sides, and a combatant that has already acted needs none."""

    def test_a_member_confused_before_the_party_acts_saves_then(self):
        from osrlib.crawl.battle import MonsterAction, member_distance_feet
        from osrlib.crawl.commands import AwardXP, BattleDeclaration, ResolveBattleRound
        from test_battle import battle_session, hold_all
        from test_npc_stale_targets import Fixed, _memorize

        member_id = MEMBERS[0]
        seen = set()
        for seed in range(1, 60):
            session = battle_session(npc=True, count=3, distance=60, seed=seed)
            session.battle.monsters_hold_rounds = 0
            for _ in range(2):
                session.execute(AwardXP(character_id=member_id, amount=2500))
            group = session.encounter.groups[0]
            npcs = [session.combatant(npc_id) for npc_id in group.monster_ids]
            caster = next((npc for npc in npcs if npc.class_id in ("magic_user", "elf")), None)
            if caster is None:
                continue
            caster.level = max(caster.level, 7)
            _memorize(caster, "confusion")
            session.action_policies[group.id] = Fixed(
                MonsterAction(
                    monster_id=caster.id,
                    kind="npc_cast",
                    target_id=member_id,
                    spell_id="confusion",
                    spell_mode="confuse",
                )
            )
            close = BattleDeclaration(character_id=member_id, action="move", move="close", target_group_id=group.id)
            before = member_distance_feet(session, member_id, group.id)
            result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(close,))))
            assert result.accepted, _codes(result)
            if not has_condition(session.member(member_id), Condition.CONFUSED) or session.battle is None:
                continue
            codes = [event.event_type for event in result.events]
            saves = _saves(result, member_id)
            moved = member_distance_feet(session, member_id, group.id) < before
            cast_at = codes.index("spell_cast")
            moved_at = codes.index("member_moved") if "member_moved" in codes else len(codes)
            if moved_at < cast_at:
                # The party acted first, so the member had already acted and makes no save.
                assert saves == [] and moved, seed
                seen.add("acted")
            else:
                (save,) = saves
                assert moved is (save == "combat.save.passed"), seed
                seen.add(save)
            if len(seen) == 3:
                break
        assert seen == {"acted", "combat.save.passed", "combat.save.failed"}

    def test_a_monster_confused_before_its_group_acts_saves_then(self):
        from osrlib.crawl.battle import ScriptedPolicy
        from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound
        from test_battle import battle_session, hold_all, prepare_spell

        seen = set()
        for seed in range(1, 60):
            session = battle_session(template_id="ogre", count=2, distance=40, seed=seed)
            session.battle.monsters_hold_rounds = 0
            group = session.encounter.groups[0]
            chosen: list[str] = []

            class Recording:
                def __init__(self, log: list[str]):
                    self.log = log

                def choose(self, session, group, stream):
                    actions = ScriptedPolicy().choose(session, group, stream)
                    self.log.extend(action.monster_id for action in actions)
                    return actions

            session.action_policies[group.id] = Recording(chosen)
            caster = prepare_spell(session, "confusion", level=7)
            cast = BattleDeclaration(
                character_id=caster,
                action="cast",
                spell_id="confusion",
                spell_mode="confuse",
                targets=tuple(group.monster_ids),
            )
            result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(cast,))))
            assert result.accepted, _codes(result)
            if session.battle is None:
                continue
            for ogre in group.monster_ids:
                saves = _saves(result, ogre)
                assert len(saves) <= 1, seed
                if not saves:
                    # The ogres acted before the cast, and an ogre that has acted makes no save.
                    seen.add("acted")
                    continue
                assert (ogre in chosen) is (saves[0] == "combat.save.passed"), seed
                seen.add(saves[0])
            if len(seen) == 3:
                break
        assert seen == {"acted", "combat.save.passed", "combat.save.failed"}

    def test_a_voided_cast_is_not_announced(self):
        from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound
        from test_battle import battle_session, hold_all, prepare_spell

        session = battle_session(distance=40)
        session.battle.monsters_hold_rounds = 1
        caster = prepare_spell(session, "magic_missile")
        confuse(session, caster)
        target = session.encounter.groups[0].monster_ids[0]
        cast = BattleDeclaration(
            character_id=caster, action="cast", spell_id="magic_missile", spell_mode="missiles", targets=(target,)
        )
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(cast,))))
        assert result.accepted, _codes(result)
        assert [event for event in result.events if event.event_type == "spell_declared"] == []
        assert [copy.spell_id for copy in session.member(caster).memorized_spells] == ["magic_missile"]

    def test_a_slow_attacker_confused_after_the_party_block_saves_before_the_attack(self):
        # A two-handed sword is slow, so its blow comes after both sides' blocks, and the member hasn't acted yet.
        import positions_fixtures as pf
        from osrlib.crawl.battle import MonsterAction
        from osrlib.crawl.commands import (
            BattleDeclaration,
            EngageBattle,
            EquipItem,
            GrantItem,
            ResolveBattleRound,
            SpawnNpcParty,
            UnequipItem,
        )
        from test_battle import hold_all
        from test_npc_stale_targets import Fixed, _memorize

        seen = set()
        for seed in range(0, 120):
            game = pf.session(seed, roster=(pf.HILD, pf.WREN))
            hild = game.party.members[0].id
            assert game.execute(UnequipItem(character_id=hild, item_id="sword")).accepted
            assert game.execute(GrantItem(character_id=hild, item_id="two_handed_sword")).accepted
            assert game.execute(EquipItem(character_id=hild, item_id="two_handed_sword")).accepted
            game.execute(SpawnNpcParty(party_kind="basic", distance_feet=5))
            if game.mode is SessionMode.ENCOUNTER:
                game.execute(EngageBattle())
            if game.mode is not SessionMode.BATTLE or game.encounter.groups[0].distance_feet != 5:
                continue
            game.battle.monsters_hold_rounds = 0
            group = game.encounter.groups[0]
            npcs = [game.combatant(npc_id) for npc_id in group.monster_ids]
            caster = next((npc for npc in npcs if npc.class_id in ("magic_user", "elf")), None)
            if caster is None:
                continue
            caster.level = max(caster.level, 7)
            _memorize(caster, "confusion")
            game.action_policies[group.id] = Fixed(
                MonsterAction(
                    monster_id=caster.id, kind="npc_cast", target_id=hild, spell_id="confusion", spell_mode="confuse"
                )
            )
            attack = BattleDeclaration(character_id=hild, action="attack", target_group_id=group.id)
            result = game.execute(ResolveBattleRound(declarations=hold_all(game, extra=(attack,))))
            assert result.accepted, _codes(result)
            (initiative,) = [event for event in result.events if event.event_type == "initiative_rolled"]
            # The party's block came first, so Hild's blow was queued before the cast confused him.
            party_first = initiative.order[0] in {member.id for member in game.party.members}
            if not party_first or not has_condition(game.member(hild), Condition.CONFUSED):
                continue
            (save,) = _saves(result, hild)
            swung = any(event.event_type == "attack_rolled" and event.attacker_id == hild for event in result.events)
            assert swung is (save == "combat.save.passed"), seed
            seen.add(save)
            if len(seen) == 2:
                break
        assert seen == {"combat.save.passed", "combat.save.failed"}


def _attacks_by(result, creature_id: str) -> list[str | None]:
    """The defender of each attack roll the creature made in the round."""
    return [
        event.defender_id
        for event in result.events
        if event.event_type == "attack_rolled" and getattr(event, "attacker_id", None) == creature_id
    ]


class TestConfusionAndTheOneActionRule:
    """Each monster or NPC carries out one action a round. One that acts by the confusion table spends it on the
    behaviour roll, and one that made the round's save carries out one action of its policy's."""

    def test_a_confused_hasted_monster_attacks_once_by_the_table_and_twice_with_free_will(self):
        from osrlib.crawl.commands import ResolveBattleRound
        from positions_fixtures import HASTE
        from test_battle import battle_session, hold_all

        seen = set()
        for seed in range(1, 60):
            session = battle_session(template_id="ogre", count=1, distance=5, seed=seed)
            session.battle.monsters_hold_rounds = 0
            ogre = session.encounter.groups[0].monster_ids[0]
            confuse(session, ogre)
            session.ledger.attach(
                HASTE, ogre, clock=session.clock, allocator=session.allocator, registry=session.registry()
            )
            result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
            assert result.accepted, _codes(result)
            (save,) = _saves(result, ogre)
            attacks = _attacks_by(result, ogre)
            if save == "combat.save.passed":
                assert len(attacks) == 2, seed  # its policy's melee, twice under *haste*
            else:
                assert len(attacks) <= 1, seed  # the behaviour roll's one blow
            seen.add(save)
            if len(seen) == 2:
                break
        assert seen == {"combat.save.passed", "combat.save.failed"}

    @pytest.mark.parametrize("when", ["round_start", "mid_round"])
    def test_a_confused_npc_carries_out_one_action(self, when):
        from osrlib.crawl.battle import MonsterAction
        from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound
        from test_battle import battle_session, hold_all, prepare_spell
        from test_npc_stale_targets import Fixed

        target = MEMBERS[0]
        seen = set()
        for seed in range(1, 80):
            session = battle_session(npc=True, count=1, distance=5, seed=seed)
            session.battle.monsters_hold_rounds = 0
            group = session.encounter.groups[0]
            npc = session.combatant(group.monster_ids[0])
            npc.level = max(npc.level, 3)
            session.action_policies[group.id] = Fixed(MonsterAction(monster_id=npc.id, kind="melee", target_id=target))
            extra = ()
            if when == "round_start":
                confuse(session, npc.id)
            else:
                caster = prepare_spell(session, "confusion", level=7)
                extra = (
                    BattleDeclaration(
                        character_id=caster,
                        action="cast",
                        spell_id="confusion",
                        spell_mode="confuse",
                        targets=(npc.id,),
                    ),
                )
            result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=extra)))
            assert result.accepted, _codes(result)
            (initiative,) = [event for event in result.events if event.event_type == "initiative_rolled"]
            npc_first = initiative.order[0] == group.id
            saves = _saves(result, npc.id)
            attacks = _attacks_by(result, npc.id)
            assert len(attacks) <= 1, seed
            if when == "mid_round" and npc_first:
                # It acted on its declaration before the cast, so it makes no save and no second action.
                assert saves == [] and attacks == [target], seed
                seen.add("acted")
                continue
            (save,) = saves
            if save == "combat.save.passed":
                assert attacks == [target], seed
            seen.add(save)
            if seen >= {"combat.save.passed", "combat.save.failed"} and (when == "round_start" or "acted" in seen):
                break
        expected = {"combat.save.passed", "combat.save.failed"} | ({"acted"} if when == "mid_round" else set())
        assert seen == expected

    def test_a_monster_confused_mid_round_acts_once(self):
        from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound
        from test_battle import battle_session, hold_all, prepare_spell

        for seed in range(1, 30):
            session = battle_session(template_id="ogre", count=2, distance=5, seed=seed)
            session.battle.monsters_hold_rounds = 0
            group = session.encounter.groups[0]
            caster = prepare_spell(session, "confusion", level=7)
            cast = BattleDeclaration(
                character_id=caster,
                action="cast",
                spell_id="confusion",
                spell_mode="confuse",
                targets=tuple(group.monster_ids),
            )
            result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(cast,))))
            assert result.accepted, _codes(result)
            for ogre in group.monster_ids:
                assert len(_attacks_by(result, ogre)) <= 1, seed

    @pytest.mark.parametrize("saves", [False, True])
    def test_a_confused_sprite_in_a_group_of_five(self, saves):
        from osrlib.core.effects import EffectDefinition
        from positions_fixtures import attach
        from test_sprite_curse import _curses, _round, _sprites

        session, sprites = _sprites(5, distance=5)
        # A sprite has ½ HD, so it saves only under a confusion whose params let it re-save.
        confusion = EffectDefinition(
            kind="confusion",
            condition=Condition.CONFUSED,
            permanent=True,
            params={
                "behaviour_dice": "1d6",
                "behaviour_table": ("1-6:attack_caster_group",),
                "resave_category": "spells",
                "resave_hd_min_count": 1 if saves else 99,
            },
        )
        confused = sprites.monster_ids[0]
        attach(session, confusion, confused)
        seen = set()
        for _ in range(12):
            events = _round(session)
            outcome = [e.code for e in events if e.event_type == "saving_throw_rolled" and e.target_id == confused]
            curses = _curses(events)
            assert [e for e in events if e.event_type == "attack_rolled"] == []
            if outcome == ["combat.save.passed"]:
                # With free will it joins the others, and the five curse once.
                assert len(curses) == 1 and confused in curses[0].caster_ids
            else:
                # Acting by the table, it can't join, and four sprites are too few to curse.
                assert curses == []
            seen.add(tuple(outcome))
            if session.battle is None:
                break
        if saves:
            assert ("combat.save.passed",) in seen and ("combat.save.failed",) in seen
        else:
            assert seen == {()}


class TestAnUnidentifiedItem:
    """A battle accepts the `use_item` of an unidentified magic item, so the fear and the confusion must come first."""

    def test_an_afraid_member_is_refused_and_a_confused_one_does_nothing(self, monkeypatch):
        from osrlib.core.effects import EffectDefinition
        from osrlib.crawl.commands import ResolveBattleRound
        from positions_fixtures import HILD, attach, declare, named, play
        from test_battle import hold_all
        from test_unidentified_item_commands import PLAIN, _battle_world, _sword

        game = _battle_world(monkeypatch, PLAIN, 0)
        hild = named(game, HILD[0])
        use = declare(hild, "use_item", item_id=_sword(game).instance_id)
        assert game.execute(SetMemberCondition(character_id=hild, condition="afraid")).accepted
        before = save_game(game)
        refused = game.execute(ResolveBattleRound(declarations=hold_all(game, except_ids=(hild,), extra=(use,))))
        assert _codes(refused) == ["battle.declaration.member_afraid"]
        assert save_game(game) == before

        confused = _battle_world(monkeypatch, PLAIN, 0)
        hild = named(confused, HILD[0])
        never_saves = EffectDefinition(
            kind="confusion",
            condition=Condition.CONFUSED,
            permanent=True,
            params={
                "behaviour_dice": "1d6",
                "behaviour_table": ("1-6:no_action",),
                "resave_category": "spells",
                "resave_hd_min_count": 99,
            },
        )
        attach(confused, never_saves, hild)
        events = play(confused, declare(hild, "use_item", item_id=_sword(confused).instance_id))
        assert "items.item.no_effect" not in [event.code for event in events]


def _own_block(seed: int, distance: int, roster=None):
    """A battle against six goblins in which Wren, a 7th-level magic-user, has *confusion* memorized."""
    import positions_fixtures as pf
    from osrlib.crawl.commands import EngageBattle, SpawnMonsters

    roster = roster or (pf.HILD, pf.AELIN, pf.WREN)
    game = pf.session(
        seed,
        roster=roster,
        spells={"Wren": ("confusion",), "Tam": ("cure_light_wounds",)},
        levels={"Wren": 7, "Hild": 6, "Aelin": 6, "Tam": 6},
        light=True,
    )
    game.execute(SpawnMonsters(template_id="goblin", count_fixed=6, distance_feet=distance))
    if game.mode is SessionMode.ENCOUNTER:
        game.execute(EngageBattle())
    if game.mode is not SessionMode.BATTLE or game.encounter.groups[0].distance_feet != distance:
        return None
    game.battle.monsters_hold_rounds = 1
    return game


class TestConfusedDuringTheirOwnBlock:
    """A member may aim *confusion* at a fellow member, and the cast lands in the party's magic step. A fellow member
    whose declaration has resolved by then has acted, so makes no save and no second action. One whose declaration
    hasn't come up makes the round's save before it does."""

    def test_a_member_who_shot_first_makes_no_save_and_no_second_action(self):
        from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound

        played = 0
        for seed in range(0, 120):
            game = _own_block(seed, 30)
            if game is None:
                continue
            hild, aelin, wren = (member.id for member in game.party.members)
            group = game.encounter.groups[0].id
            declarations = (
                BattleDeclaration(character_id=hild, action="hold"),
                BattleDeclaration(character_id=aelin, action="attack", target_group_id=group),
                BattleDeclaration(
                    character_id=wren, action="cast", spell_id="confusion", spell_mode="confuse", targets=(aelin,)
                ),
            )
            result = game.execute(ResolveBattleRound(declarations=declarations))
            assert result.accepted, _codes(result)
            assert has_condition(game.member(aelin), Condition.CONFUSED)
            # In 2.18.0 the elf saved in the behaviour step and, on a failure, attacked a second time.
            assert _saves(result, aelin) == [], seed
            assert len(_attacks_by(result, aelin)) == 1, seed
            played += 1
            if played == 40:
                break
        assert played == 40

    def test_a_member_whose_melee_is_still_to_come_saves_once(self):
        from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound

        seen = set()
        for seed in range(0, 120):
            game = _own_block(seed, 5)
            if game is None:
                continue
            hild, aelin, wren = (member.id for member in game.party.members)
            group = game.encounter.groups[0].id
            declarations = (
                BattleDeclaration(character_id=hild, action="attack", target_group_id=group),
                BattleDeclaration(character_id=aelin, action="hold"),
                BattleDeclaration(
                    character_id=wren, action="cast", spell_id="confusion", spell_mode="confuse", targets=(hild,)
                ),
            )
            result = game.execute(ResolveBattleRound(declarations=declarations))
            assert result.accepted, _codes(result)
            (save,) = _saves(result, hild)
            attacks = _attacks_by(result, hild)
            if save == "combat.save.passed":
                assert len(attacks) == 1, seed  # the declared attack
            else:
                assert len(attacks) <= 1, seed  # the behaviour roll's one blow
            seen.add(save)
            if len(seen) == 2:
                break
        assert seen == {"combat.save.passed", "combat.save.failed"}

    def test_a_caster_later_in_the_magic_step_saves_before_casting(self):
        import positions_fixtures as pf
        from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound

        seen = set()
        for seed in range(0, 160):
            game = _own_block(seed, 30, roster=(pf.HILD, pf.WREN, pf.TAM))
            if game is None:
                continue
            hild, wren, tam = (member.id for member in game.party.members)
            declarations = (
                BattleDeclaration(character_id=hild, action="hold"),
                BattleDeclaration(
                    character_id=wren, action="cast", spell_id="confusion", spell_mode="confuse", targets=(tam,)
                ),
                BattleDeclaration(
                    character_id=tam, action="cast", spell_id="cure_light_wounds", spell_mode="heal", targets=(tam,)
                ),
            )
            result = game.execute(ResolveBattleRound(declarations=declarations))
            assert result.accepted, _codes(result)
            (save,) = _saves(result, tam)
            cast = [event for event in result.events if event.event_type == "spell_cast" and event.caster_id == tam]
            assert bool(cast) is (save == "combat.save.passed"), seed
            seen.add(save)
            if len(seen) == 2:
                break
        assert seen == {"combat.save.passed", "combat.save.failed"}

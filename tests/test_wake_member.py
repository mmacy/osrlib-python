"""Waking a creature that a *sleep* spell put to sleep (#566).

`Sleep.md`: "**Awakening:** Enchanted creatures can be forcefully awakened (e.g. by slapping)." The rule is about
creatures "enchanted by this spell", so a sleep of any other kind keeps its own rules.
"""

import json
from pathlib import Path

import pytest

from osrlib.core.clock import TimeUnit
from osrlib.core.effects import Condition, EffectDefinition, has_condition, kill
from osrlib.core.events import Visibility
from osrlib.core.tables import ReactionResult
from osrlib.crawl import battle as battle_module
from osrlib.crawl.battle import MonsterAction, NpcPartyPolicy, ScriptedPolicy, preview_battle_round
from osrlib.crawl.commands import (
    BattleDeclaration,
    CastSpell,
    ResolveBattleRound,
    SetMemberCondition,
    WakeMember,
)
from osrlib.crawl.events import SleeperWokenEvent
from osrlib.crawl.session import SessionMode
from osrlib.persistence import load_game, save_game
from test_battle import battle_session, hold_all, npc_battle_session, prepare_spell
from test_encounter import quiet_session, start

CASTER = "character-0004"
SLEEPERS = ("character-0001", "character-0002", "character-0003")


def _codes(result) -> list[str]:
    return [rejection.code for rejection in result.rejections]


def _sleep_party(session, targets=SLEEPERS) -> None:
    """The party's magic-user casts *sleep* at the other members, so they sleep by the spell, through play."""
    prepare_spell(session, "sleep")
    result = session.execute(CastSpell(character_id=CASTER, spell_id="sleep", mode="hd_budget", targets=targets))
    assert result.accepted, _codes(result)
    assert all(has_condition(session.member(member_id), Condition.ASLEEP) for member_id in targets)


def _view_map(session):
    return session.view(Visibility.PLAYER).wake_member_rejections


def _assert_view_matches_commands(session) -> None:
    """Every entry of the view's map is what a WakeMember of that pair gets, and the command changes nothing."""
    view = _view_map(session)
    for sleeper_id, wakers in view.items():
        for waker_id, rejections in wakers.items():
            before = save_game(session)
            probe = load_game(before)
            result = probe.execute(WakeMember(character_id=waker_id, target_id=sleeper_id))
            assert [(r.code, dict(r.params)) for r in result.rejections] == [
                (r.code, dict(r.params)) for r in rejections
            ], (sleeper_id, waker_id)
            if result.rejections:
                assert save_game(probe) == before


class TestOutsideBattle:
    def test_a_member_wakes_a_spell_sleeper_at_no_cost_in_time(self):
        session = quiet_session()
        _sleep_party(session)
        clock = session.clock.model_dump()
        result = session.execute(WakeMember(character_id=CASTER, target_id="character-0001"))
        assert result.accepted, _codes(result)
        assert not has_condition(session.member("character-0001"), Condition.ASLEEP)
        assert session.clock.model_dump() == clock
        woken = [event for event in result.events if isinstance(event, SleeperWokenEvent)]
        assert [(event.waker_id, event.sleeper_id, event.visibility) for event in woken] == [
            (CASTER, "character-0001", Visibility.PLAYER)
        ]
        assert [event.event_type for event in result.events][1:] == ["effect_released", "condition_removed"]
        # The woken member can act, and wakes the next sleeper.
        assert session.execute(WakeMember(character_id="character-0001", target_id="character-0002")).accepted

    def test_the_refusals_cost_nothing_and_say_why(self):
        session = quiet_session()
        _sleep_party(session, targets=("character-0001", "character-0002"))
        session.execute(SetMemberCondition(character_id="character-0003", condition="asleep"))
        cases = {
            ("character-0001", "character-0002"): "session.command.member_incapacitated",
            (CASTER, CASTER): "exploration.wake.not_asleep",
            (CASTER, "character-0003"): "exploration.wake.not_enchanted",
            (CASTER, "nobody"): "session.command.unknown_member",
            ("nobody", "character-0001"): "session.command.unknown_member",
        }
        for (waker, sleeper), code in cases.items():
            before = save_game(session)
            result = session.execute(WakeMember(character_id=waker, target_id=sleeper))
            assert _codes(result) == [code], (waker, sleeper)
            assert save_game(session) == before

    def test_a_sleeper_with_a_second_sleep_of_another_kind_is_refused(self):
        session = quiet_session()
        _sleep_party(session, targets=("character-0001",))
        session.execute(SetMemberCondition(character_id="character-0001", condition="asleep"))
        result = session.execute(WakeMember(character_id=CASTER, target_id="character-0001"))
        assert _codes(result) == ["exploration.wake.not_enchanted"]

    def test_a_trap_sleep_is_refused(self):
        session = quiet_session()
        definition = EffectDefinition(
            kind="trap_asleep", condition=Condition.ASLEEP, duration_unit=TimeUnit.TURN, duration_amount=3
        )
        session.ledger.attach(
            definition, "character-0001", clock=session.clock, allocator=session.allocator, registry=session.registry()
        )
        result = session.execute(WakeMember(character_id=CASTER, target_id="character-0001"))
        assert _codes(result) == ["exploration.wake.not_enchanted"]

    def test_a_dead_sleeper_is_refused(self):
        session = quiet_session()
        _sleep_party(session, targets=("character-0001",))
        kill(session.member("character-0001"))
        result = session.execute(WakeMember(character_id=CASTER, target_id="character-0001"))
        assert _codes(result) == ["party.member.dead"]

    def test_the_view_map_equals_the_command(self):
        session = quiet_session()
        _sleep_party(session, targets=("character-0001", "character-0002"))
        session.execute(SetMemberCondition(character_id="character-0003", condition="asleep"))
        view = _view_map(session)
        assert set(view) == {member.id for member in session.party.members}
        assert view["character-0001"][CASTER] == ()
        _assert_view_matches_commands(session)

    def test_a_save_from_before_the_marker_can_still_be_woken(self):
        # The marker is the effect's kind, `sleep`, which every save holds, so no new field is needed.
        session = quiet_session()
        _sleep_party(session, targets=("character-0001",))
        restored = load_game(save_game(session))
        assert restored.execute(WakeMember(character_id=CASTER, target_id="character-0001")).accepted

    def test_waking_in_an_encounter_takes_the_round(self):
        session = quiet_session()
        _sleep_party(session, targets=("character-0001",))
        start(session, pinned_stance=ReactionResult.UNCERTAIN, party_aware=True)
        assert session.mode is SessionMode.ENCOUNTER
        rounds = session.encounter.round
        result = session.execute(WakeMember(character_id=CASTER, target_id="character-0001"))
        assert result.accepted, _codes(result)
        assert session.encounter is None or session.encounter.round == rounds + 1
        if session.mode is SessionMode.ENCOUNTER:
            _assert_view_matches_commands(session)

    def test_the_command_is_refused_in_a_battle(self):
        session = battle_session()
        result = session.execute(WakeMember(character_id=CASTER, target_id="character-0001"))
        assert _codes(result) == ["session.command.wrong_mode"]
        assert _view_map(session) == {}


def _battle_with_sleeper(sleeper="character-0002"):
    session = battle_session(distance=60)
    definition = EffectDefinition(
        kind="sleep", condition=Condition.ASLEEP, duration_unit=TimeUnit.TURN, duration_amount=4, dispellable=True
    )
    session.ledger.attach(
        definition, sleeper, clock=session.clock, allocator=session.allocator, registry=session.registry()
    )
    session.battle.monsters_hold_rounds = 1
    return session


class TestInBattle:
    def test_a_wake_declaration_wakes_the_sleeper_in_the_magic_phase(self):
        session = _battle_with_sleeper()
        wake = BattleDeclaration(character_id="character-0001", action="wake", targets=("character-0002",))
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(wake,))))
        assert result.accepted, _codes(result)
        assert not has_condition(session.member("character-0002"), Condition.ASLEEP)
        assert any(isinstance(event, SleeperWokenEvent) for event in result.events)

    @pytest.mark.parametrize(
        ("targets", "code"),
        [
            ((), "battle.declaration.target_count"),
            (("character-0003",), "exploration.wake.not_asleep"),
            (("nobody",), "session.command.unknown_member"),
        ],
    )
    def test_a_wake_declaration_is_refused_for_nothing(self, targets, code):
        session = _battle_with_sleeper()
        wake = BattleDeclaration(character_id="character-0001", action="wake", targets=targets)
        before = save_game(session)
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(wake,))))
        assert _codes(result) == [code]
        assert save_game(session) == before

    def test_a_wake_out_of_reach_is_refused_and_the_preview_agrees(self):
        session = _battle_with_sleeper()
        group = session.encounter.groups[0].id
        close = BattleDeclaration(character_id="character-0001", action="move", move="close", target_group_id=group)
        session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(close,))))
        if session.battle is None:
            pytest.skip("the battle ended")
        apart = battle_module.member_distance_feet(
            session, "character-0001", group
        ) != battle_module.member_distance_feet(session, "character-0002", group)
        assert apart
        wake = BattleDeclaration(character_id="character-0001", action="wake", targets=("character-0002",))
        preview = preview_battle_round(session, hold_all(session, extra=(wake,)))
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(wake,))))
        assert _codes(result) == ["battle.declaration.member_out_of_reach"]
        assert [r.code for r in preview.rejections["character-0001"]] == _codes(result)

    def test_a_wake_takes_no_move(self):
        session = _battle_with_sleeper()
        wake = BattleDeclaration(
            character_id="character-0001", action="wake", targets=("character-0002",), move="retreat"
        )
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(wake,))))
        assert _codes(result) == ["battle.declaration.move_not_combinable"]


def _sleep_creature(session, creature_id: str, kind: str = "sleep") -> None:
    """Put one creature to sleep with an effect of `kind`, as a party's *sleep* cast would with `sleep`."""
    definition = EffectDefinition(
        kind=kind, condition=Condition.ASLEEP, duration_unit=TimeUnit.TURN, duration_amount=4, dispellable=True
    )
    session.ledger.attach(
        definition, creature_id, clock=session.clock, allocator=session.allocator, registry=session.registry()
    )


class TestMonsters:
    def test_the_default_monster_policy_never_wakes(self):
        session = battle_session(count=4, distance=5)
        group = session.encounter.groups[0]
        for monster_id in group.monster_ids[:2]:
            _sleep_creature(session, monster_id)
        actions = ScriptedPolicy().choose(session, group, session.streams.get("monster_action"))
        assert "wake" not in {action.kind for action in actions}

    def test_a_policy_can_wake_a_spell_sleeper_of_its_group(self):
        session = battle_session(count=3, distance=60)
        group = session.encounter.groups[0]
        sleeper, waker = group.monster_ids[0], group.monster_ids[1]
        _sleep_creature(session, sleeper)

        class Waker:
            def choose(self, session, group, stream):
                return [MonsterAction(monster_id=waker, kind="wake", target_id=sleeper)]

        session.action_policies[group.id] = Waker()
        result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
        assert result.accepted
        assert not has_condition(session.combatant(sleeper), Condition.ASLEEP)
        (woken,) = [event for event in result.events if isinstance(event, SleeperWokenEvent)]
        assert (woken.waker_id, woken.sleeper_id, woken.visibility) == (waker, sleeper, Visibility.REFEREE)

    @pytest.mark.parametrize("kind", ["asleep", "trap_asleep"])
    def test_a_policy_cant_wake_another_kind_of_sleep(self, kind):
        session = battle_session(count=3, distance=60)
        group = session.encounter.groups[0]
        sleeper, waker = group.monster_ids[0], group.monster_ids[1]
        _sleep_creature(session, sleeper, kind)

        class Waker:
            def choose(self, session, group, stream):
                return [MonsterAction(monster_id=waker, kind="wake", target_id=sleeper)]

        session.action_policies[group.id] = Waker()
        result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
        assert has_condition(session.combatant(sleeper), Condition.ASLEEP)
        assert not any(isinstance(event, SleeperWokenEvent) for event in result.events)

    def test_a_policy_cant_wake_a_creature_of_another_group(self):
        session = battle_session(count=2, distance=60)
        group = session.encounter.groups[0]
        waker = group.monster_ids[1]

        class Waker:
            def choose(self, session, group, stream):
                return [MonsterAction(monster_id=waker, kind="wake", target_id="character-0001")]

        _sleep_creature(session, "character-0001")
        session.action_policies[group.id] = Waker()
        session.execute(ResolveBattleRound(declarations=hold_all(session)))
        assert has_condition(session.member("character-0001"), Condition.ASLEEP)

    def test_an_npc_behind_the_front_rank_wakes_a_sleeper_of_its_band(self):
        session = npc_battle_session(distance=5)
        group = session.encounter.groups[-1]
        first, second, third = group.monster_ids
        before = NpcPartyPolicy().choose(session, group, session.streams.get("monster_action"))
        assert [(action.monster_id, action.kind) for action in before] == [
            (first, "melee"),
            (second, "melee"),
            (third, "melee"),
        ]
        _sleep_creature(session, first)
        actions = NpcPartyPolicy().choose(session, group, session.streams.get("monster_action"))
        # The sleeper keeps its place in the front rank, so the third NPC stands behind it and has no blow to make.
        assert [(action.monster_id, action.kind, action.target_id) for action in actions][-1] == (third, "wake", first)
        assert [action.kind for action in actions][:-1] == ["melee"]

    def test_the_npc_band_wakes_its_sleeper_in_play(self):
        session = npc_battle_session(distance=5)
        group = session.encounter.groups[-1]
        _sleep_creature(session, group.monster_ids[0])
        session.battle.monsters_hold_rounds = 0
        result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
        assert result.accepted
        if not has_condition(session.combatant(group.monster_ids[0]), Condition.DEAD):
            assert any(isinstance(event, SleeperWokenEvent) for event in result.events)
            assert not has_condition(session.combatant(group.monster_ids[0]), Condition.ASLEEP)


SAVE_SLEEPER_2_18_0 = Path(__file__).parent / "saves" / "sleep_spell_sleeper_2.18.0.json"
"""A save written by osrlib at `07da924e`, the commit 2.18.0 is released from, whose `engine_version` stamp still
reads 2.17.0. The party's magic-user has cast *sleep* on Brakk while exploring."""


def test_a_sleeper_in_a_save_from_2_18_0_can_be_woken():
    session = load_game(json.loads(SAVE_SLEEPER_2_18_0.read_text()))
    assert has_condition(session.member("character-0001"), Condition.ASLEEP)
    assert _view_map(session)["character-0001"][CASTER] == ()
    result = session.execute(WakeMember(character_id=CASTER, target_id="character-0001"))
    assert result.accepted, _codes(result)
    assert not has_condition(session.member("character-0001"), Condition.ASLEEP)

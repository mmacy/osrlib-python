"""The referee's commands that change a member's hit points and conditions (#482).

`DamageMember` deals damage through `deal_damage`, `HealMember` heals through `apply_healing`, and
`SetMemberCondition` and `ClearMemberCondition` attach and release a ledger effect that grants a condition. The
players see each change as they would from any other cause.
"""

import json

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_adventure, build_party
from osrlib.core.character import party_to_document
from osrlib.core.clock import TimeUnit
from osrlib.core.combat import DamageSource, deal_damage
from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.events import (
    ConditionGainedEvent,
    ConditionRemovedEvent,
    DamageDealtEvent,
    DeathEvent,
    EquipmentDestroyedEvent,
    HealingAppliedEvent,
    HitPointsReportedEvent,
    Visibility,
)
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.commands import (
    AdvanceTime,
    CastSpell,
    ClearMemberCondition,
    DamageMember,
    EnterDungeon,
    GrantItem,
    HealMember,
    ResolveBattleRound,
    SetMemberCondition,
)
from osrlib.crawl.events import GameOverEvent, PartyRanksChangedEvent, player_copy
from osrlib.crawl.session import ADJUDICATION_STREAM, GameSession, SessionMode
from osrlib.persistence import load_game, replay_game, save_game, session_state
from positions_fixtures import HILD, able, attach, battle, declare, hold_monsters, named, session, strike

FIGHTER = "character-0001"
SEED = 5


def _session(seed: int = SEED) -> GameSession:
    return GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=seed)


def _hp(session, member_id: str = FIGHTER) -> int:
    return session.member(member_id).current_hp


def _codes(result) -> list[str]:
    return [rejection.code for rejection in result.rejections]


def _streams(session) -> dict:
    return json.loads(json.dumps(save_game(session)))["payload"]["run"]["rng_streams"]


def _refused_unchanged(session, command, code: str) -> None:
    before = save_game(session)
    result = session.execute(command)
    assert _codes(result) == [code]
    assert save_game(session) == before


class TestDamageMember:
    def test_damage_takes_hit_points_and_the_players_see_damage_with_no_attacker(self):
        session = _session()
        before = _hp(session)
        streams = _streams(session)
        result = session.execute(DamageMember(character_id=FIGHTER, amount=2))
        assert result.accepted
        assert _hp(session) == before - 2
        assert _streams(session) == streams, "non-destructive damage draws nothing"
        players = [copy for event in result.events if (copy := player_copy(event)) is not None]
        dealt, reported = players
        assert (type(dealt), dealt.target_id, dealt.attacker_id, dealt.amount) == (DamageDealtEvent, FIGHTER, None, 2)
        # The players see the member's hit points after the damage, as their view states them (#787).
        assert (type(reported), reported.target_id, reported.current_hp) == (
            HitPointsReportedEvent,
            FIGHTER,
            before - 2,
        )

    def test_an_element_is_in_the_damage_keys(self):
        session = _session()
        result = session.execute(DamageMember(character_id=FIGHTER, amount=1, element="fire"))
        (dealt,) = [event for event in result.events if isinstance(event, DamageDealtEvent)]
        assert dealt.keys == ("fire",)

    def test_damage_to_zero_kills_and_records_the_death(self):
        session = _session()
        result = session.execute(DamageMember(character_id=FIGHTER, amount=1_000))
        assert any(isinstance(event, DeathEvent) for event in result.events)
        assert has_condition(session.member(FIGHTER), Condition.DEAD)
        assert session.death_records[FIGHTER].cause == "damage"
        assert session.mode is SessionMode.TOWN, "three members still stand"

    def test_killing_the_last_member_standing_ends_the_game(self):
        session = _session()
        for member in session.party.members:
            result = session.execute(DamageMember(character_id=member.id, amount=1_000))
        assert isinstance(result.events[-1], GameOverEvent)
        assert session.mode is SessionMode.GAME_OVER

    def test_a_destructive_kill_destroys_the_gear_and_draws_only_from_the_referee_stream(self):
        session = _session()
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        assert session.execute(GrantItem(character_id=FIGHTER, item_id="ring_of_delusion")).accepted
        streams = _streams(session)
        result = session.execute(DamageMember(character_id=FIGHTER, amount=1_000, destructive=True))
        assert any(isinstance(event, EquipmentDestroyedEvent) for event in result.events)
        after = _streams(session)
        moved = sorted(name for name in after if after[name] != streams.get(name))
        assert moved == [ADJUDICATION_STREAM]
        untouched = _session()
        untouched.streams.get(ADJUDICATION_STREAM)
        assert after[ADJUDICATION_STREAM] != _streams(untouched)[ADJUDICATION_STREAM], "the ring's save drew"

    def test_a_dead_member_and_an_unknown_member_are_refused(self):
        session = _session()
        session.execute(DamageMember(character_id=FIGHTER, amount=1_000))
        _refused_unchanged(session, DamageMember(character_id=FIGHTER, amount=1), "party.member.dead")
        _refused_unchanged(
            session, DamageMember(character_id="character-0099", amount=1), "session.command.unknown_member"
        )

    @pytest.mark.parametrize("amount", [0, -1, 1_001])
    def test_the_amount_is_bounded(self, amount):
        with pytest.raises(ValidationError):
            DamageMember(character_id=FIGHTER, amount=amount)

    def test_a_death_between_battle_rounds_states_the_new_ranks(self):
        game = battle()
        hild = named(game, HILD[0])
        front_before = game.view(Visibility.PLAYER).encounter.front_rank
        assert hild in front_before
        result = game.execute(DamageMember(character_id=hild, amount=1_000))
        assert game.mode is SessionMode.BATTLE
        changed = [event for event in result.events if isinstance(event, PartyRanksChangedEvent)]
        assert len(changed) == 1
        view = game.view(Visibility.PLAYER).encounter
        assert (changed[0].ranks, changed[0].front_rank) == (view.ranks, view.front_rank)
        assert hild not in changed[0].front_rank
        assert result.events[-1] is changed[0]

    def test_damage_that_leaves_the_ranks_alone_states_nothing(self):
        game = battle()
        result = game.execute(DamageMember(character_id=named(game, HILD[0]), amount=1))
        assert not any(isinstance(event, PartyRanksChangedEvent) for event in result.events)


class TestHealMember:
    def test_healing_restores_hit_points_up_to_the_maximum(self):
        session = _session()
        member = session.member(FIGHTER)
        session.execute(DamageMember(character_id=FIGHTER, amount=2))
        result = session.execute(HealMember(character_id=FIGHTER, amount=10))
        assert member.current_hp == member.max_hp
        (healed,) = [event for event in result.events if isinstance(event, HealingAppliedEvent)]
        assert (healed.amount, healed.source, healed.visibility) == (2, "magical", Visibility.PLAYER)

    def test_a_dead_member_is_refused(self):
        session = _session()
        session.execute(DamageMember(character_id=FIGHTER, amount=1_000))
        _refused_unchanged(session, HealMember(character_id=FIGHTER, amount=1), "party.member.dead")

    def test_a_weakened_member_is_refused_with_the_reason(self):
        session = _session()
        session.execute(SetMemberCondition(character_id=FIGHTER, condition=Condition.WEAKENED))
        session.execute(DamageMember(character_id=FIGHTER, amount=1))
        before = save_game(session)
        result = session.execute(HealMember(character_id=FIGHTER, amount=1, healing_source="natural"))
        assert [(rejection.code, dict(rejection.params)) for rejection in result.rejections] == [
            ("party.heal.blocked", {"character": FIGHTER, "reason": "weakened"})
        ]
        assert save_game(session) == before

    def test_a_diseased_member_heals_naturally_but_not_by_magic(self):
        session = _session()
        session.execute(SetMemberCondition(character_id=FIGHTER, condition=Condition.DISEASED))
        session.execute(DamageMember(character_id=FIGHTER, amount=2))
        refused = session.execute(HealMember(character_id=FIGHTER, amount=1))
        assert [dict(rejection.params)["reason"] for rejection in refused.rejections] == ["diseased"]
        hp = _hp(session)
        assert session.execute(HealMember(character_id=FIGHTER, amount=1, healing_source="natural")).accepted
        assert _hp(session) == hp + 1


class TestMemberConditions:
    def test_a_condition_is_a_ledger_effect_the_players_see_as_any_other(self):
        session = _session()
        result = session.execute(SetMemberCondition(character_id=FIGHTER, condition=Condition.PARALYSED, rounds=3))
        assert has_condition(session.member(FIGHTER), Condition.PARALYSED)
        players = [copy for event in result.events if (copy := player_copy(event)) is not None]
        assert [(type(event), event.condition) for event in players] == [(ConditionGainedEvent, "paralysed")]
        effects = [effect for effect in session.view(Visibility.PLAYER).effects if effect.character_id == FIGHTER]
        assert [(effect.kind, effect.remaining_rounds) for effect in effects] == [("paralysed", 3)]

    def test_the_condition_expires_after_its_rounds(self):
        session = _session()
        session.execute(SetMemberCondition(character_id=FIGHTER, condition=Condition.ASLEEP, rounds=2))
        session.execute(AdvanceTime(n=1, unit=TimeUnit.ROUND))
        assert has_condition(session.member(FIGHTER), Condition.ASLEEP)
        result = session.execute(AdvanceTime(n=1, unit=TimeUnit.ROUND))
        assert not has_condition(session.member(FIGHTER), Condition.ASLEEP)
        assert any(isinstance(event, ConditionRemovedEvent) for event in result.events)

    def test_clearing_ends_the_referee_condition(self):
        session = _session()
        session.execute(SetMemberCondition(character_id=FIGHTER, condition=Condition.BLIND))
        result = session.execute(ClearMemberCondition(character_id=FIGHTER, condition=Condition.BLIND))
        assert not has_condition(session.member(FIGHTER), Condition.BLIND)
        assert [type(copy) for event in result.events if (copy := player_copy(event)) is not None] == [
            ConditionRemovedEvent
        ]
        assert session.ledger.active_on(FIGHTER) == []

    def test_clearing_leaves_a_condition_that_a_rule_gave(self):
        session = _session()
        # A ghoul's touch, as the battle attaches it: an effect the referee didn't set.
        session.ledger.attach(
            EffectDefinition(
                kind="paralysis", condition=Condition.PARALYSED, duration_unit=TimeUnit.TURN, duration_amount=1
            ),
            FIGHTER,
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
        )
        _refused_unchanged(
            session,
            ClearMemberCondition(character_id=FIGHTER, condition=Condition.PARALYSED),
            "party.condition.not_set",
        )
        session.execute(SetMemberCondition(character_id=FIGHTER, condition=Condition.PARALYSED))
        result = session.execute(ClearMemberCondition(character_id=FIGHTER, condition=Condition.PARALYSED))
        assert has_condition(session.member(FIGHTER), Condition.PARALYSED), "the ghoul's paralysis stays"
        assert [effect.definition.kind for effect in session.ledger.active_on(FIGHTER)] == ["paralysis"]
        assert not any(isinstance(event, ConditionRemovedEvent) and event.effect_id is None for event in result.events)

    def test_clearing_never_removes_an_engine_state_with_no_effect(self):
        session = _session()
        session.execute(DamageMember(character_id=FIGHTER, amount=1_000))
        # `dead` has no effect behind it, and a referee can neither set nor clear it.
        with pytest.raises(ValidationError):
            ClearMemberCondition(character_id=FIGHTER, condition=Condition.DEAD)
        assert has_condition(session.member(FIGHTER), Condition.DEAD)

    @pytest.mark.parametrize(
        "condition",
        [Condition.DEAD, Condition.CONFUSED, Condition.EXHAUSTED, Condition.TURNED, Condition.AVERTED_EYES],
    )
    def test_the_conditions_a_referee_cannot_set_fail_validation(self, condition):
        with pytest.raises(ValidationError):
            SetMemberCondition(character_id=FIGHTER, condition=condition)
        with pytest.raises(ValidationError):
            ClearMemberCondition(character_id=FIGHTER, condition=condition)

    @pytest.mark.parametrize("rounds", [0, 241_921])
    def test_the_rounds_are_bounded(self, rounds):
        with pytest.raises(ValidationError):
            SetMemberCondition(character_id=FIGHTER, condition=Condition.ASLEEP, rounds=rounds)

    def test_setting_twice_is_refused_and_a_dead_member_is_refused(self):
        session = _session()
        session.execute(SetMemberCondition(character_id=FIGHTER, condition=Condition.SILENCED))
        _refused_unchanged(
            session,
            SetMemberCondition(character_id=FIGHTER, condition=Condition.SILENCED, rounds=5),
            "party.condition.already_set",
        )
        other = "character-0002"
        session.execute(DamageMember(character_id=other, amount=1_000))
        _refused_unchanged(
            session, SetMemberCondition(character_id=other, condition=Condition.SILENCED), "party.member.dead"
        )

    def test_turning_the_whole_party_to_stone_ends_the_game(self):
        session = _session()
        for member in session.party.members:
            result = session.execute(SetMemberCondition(character_id=member.id, condition=Condition.PETRIFIED))
        assert isinstance(result.events[-1], GameOverEvent)
        assert session.mode is SessionMode.GAME_OVER

    def test_a_cure_ends_the_referee_condition(self):
        session = _session()
        session.execute(SetMemberCondition(character_id=FIGHTER, condition=Condition.PARALYSED))
        # A rule that ends the condition releases the referee's effect, as a cure light wounds does.
        for effect in session.ledger.active_on(FIGHTER):
            session.ledger.release(effect.effect_id, session.registry())
        _refused_unchanged(
            session,
            ClearMemberCondition(character_id=FIGHTER, condition=Condition.PARALYSED),
            "party.condition.not_set",
        )


class TestLoggedAndReplayed:
    def _play(self, session) -> None:
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        assert session.execute(DamageMember(character_id=FIGHTER, amount=2, element="acid")).accepted
        assert session.execute(SetMemberCondition(character_id=FIGHTER, condition=Condition.ASLEEP, rounds=9)).accepted
        assert session.execute(HealMember(character_id=FIGHTER, amount=1)).accepted
        assert session.execute(DamageMember(character_id="character-0002", amount=1_000, destructive=True)).accepted

    def test_the_commands_replay_and_survive_a_save(self):
        session = _session()
        self._play(session)
        replayed = replay_game(
            SEED,
            party_to_document(build_party().members),
            build_adventure(wandering_chance=0),
            Ruleset(),
            list(session.command_log),
        )
        assert session_state(replayed) == session_state(session)
        loaded = load_game(save_game(session))
        assert loaded.execute(ClearMemberCondition(character_id=FIGHTER, condition=Condition.ASLEEP)).accepted

    def test_every_mode_but_returning_takes_them(self):
        for command_class in (DamageMember, HealMember, SetMemberCondition, ClearMemberCondition):
            assert command_class.allowed_modes == frozenset(SessionMode) - {SessionMode.RETURNING}

    def test_the_damage_source_matches_a_trap_for_the_players(self):
        """A referee's damage and a trap's look the same in the player copy.

        The trap's events here come straight from the kernel, which marks the hit points event for the referee. The
        session shows the players the one about a member (#787), so the comparison is of the damage events.
        """
        session = _session()
        member = session.member(FIGHTER)
        trap = [player_copy(event) for event in deal_damage(member, 1, source=DamageSource(kind="trap"))]
        referee = [player_copy(event) for event in session.execute(DamageMember(character_id=FIGHTER, amount=1)).events]
        assert [type(event) for event in trap] == [DamageDealtEvent, type(None)]
        assert [type(event) for event in referee] == [DamageDealtEvent, HitPointsReportedEvent]
        assert trap[0].model_dump() == referee[0].model_dump()

    """The referee's `invisible` and `afraid` follow their rules, and a clear's refusal says which case it is."""


def test_the_referees_invisibility_ends_when_the_member_attacks():
    game = battle(distance=5)
    hold_monsters(game)
    hild = named(game, "Hild")
    game.execute(SetMemberCondition(character_id=hild, condition=Condition.INVISIBLE))
    assert has_condition(game.member(hild), Condition.INVISIBLE)
    plan = tuple(strike(game, member_id) if member_id == hild else declare(member_id) for member_id in able(game))
    assert game.execute(ResolveBattleRound(declarations=plan)).accepted
    assert not has_condition(game.member(hild), Condition.INVISIBLE)
    result = game.execute(ClearMemberCondition(character_id=hild, condition=Condition.INVISIBLE))
    assert [dict(rejection.params)["reason"] for rejection in result.rejections] == ["not_held"]


class TestRemoveFear:
    def _cast(self, game, target: str):
        return game.execute(
            CastSpell(character_id=named(game, "Tam"), spell_id="remove_fear", mode="remove", targets=(target,))
        )

    def test_remove_fear_calms_the_referees_fear_with_no_save(self):
        game = session(0, spells={"Tam": ("remove_fear",)})
        hild = named(game, "Hild")
        game.execute(SetMemberCondition(character_id=hild, condition=Condition.AFRAID))
        result = self._cast(game, hild)
        assert result.accepted, result.rejections
        assert not has_condition(game.member(hild), Condition.AFRAID)
        assert not any(event.event_type == "saving_throw_rolled" for event in result.events)

    def test_remove_fear_still_rolls_against_other_fear(self):
        game = session(0, spells={"Tam": ("remove_fear",)})
        hild = named(game, "Hild")
        attach(game, EffectDefinition(kind="cause_fear", condition=Condition.AFRAID), hild)
        result = self._cast(game, hild)
        assert result.accepted, result.rejections
        assert any(event.event_type == "saving_throw_rolled" for event in result.events)


class TestClearReasons:
    def test_the_refusal_says_whether_another_cause_holds_the_condition(self):
        game = session(0)
        hild = named(game, "Hild")
        refused = game.execute(ClearMemberCondition(character_id=hild, condition=Condition.PARALYSED))
        assert [dict(rejection.params)["reason"] for rejection in refused.rejections] == ["not_held"]
        attach(game, EffectDefinition(kind="paralysis", condition=Condition.PARALYSED), hild)
        refused = game.execute(ClearMemberCondition(character_id=hild, condition=Condition.PARALYSED))
        assert [dict(rejection.params)["reason"] for rejection in refused.rejections] == ["other_cause"]

    def test_the_events_are_per_effect(self):
        game = session(0)
        hild = named(game, "Hild")
        attach(game, EffectDefinition(kind="paralysis", condition=Condition.PARALYSED), hild)
        gained = game.execute(SetMemberCondition(character_id=hild, condition=Condition.PARALYSED))
        assert [event.code for event in gained.events if event.visibility is Visibility.PLAYER] == [
            "effects.condition.gained"
        ]
        removed = game.execute(ClearMemberCondition(character_id=hild, condition=Condition.PARALYSED))
        assert [event.code for event in removed.events if event.visibility is Visibility.PLAYER] == [
            "effects.condition.removed"
        ]
        assert (
            "paralysed" in [member.conditions for member in game.view(Visibility.PLAYER).party if member.id == hild][0]
        )

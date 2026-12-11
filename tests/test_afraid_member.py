"""A frightened party member flees (#407).

`Remove_Fear_(Cause_Fear).md`: "Causes a target within 120’ to flee for the duration unless they save versus
spells." `Wand_of_Fear.md`: the creatures in the cone "will flee from the wielder of the wand at maximum speed".
"""

import json
from pathlib import Path

import pytest

from osrlib.core.clock import TimeUnit
from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.events import Visibility
from osrlib.core.items import MagicItemInstance
from osrlib.core.tables import ReactionResult
from osrlib.crawl.battle import BattleCandidate, preview_battle_round
from osrlib.crawl.commands import (
    BattleDeclaration,
    ClearMemberCondition,
    DropItems,
    Evade,
    GiveItems,
    GrantCoins,
    Parley,
    ResolveBattleRound,
    SetMemberCondition,
    Wait,
)
from osrlib.crawl.session import SessionMode
from osrlib.persistence import save_game
from test_battle import battle_session, hold_all
from test_battle_ranks import Board, as_board, as_view, encounter
from test_encounter import start
from test_pursuit_distances import chase, corridor_session

FIGHTER = "character-0001"


def _codes(result) -> list[str]:
    return [rejection.code for rejection in result.rejections]


def _frighten(session, member_id: str = FIGHTER) -> None:
    """A referee's fear, which a battle treats as any other fear."""
    assert session.execute(SetMemberCondition(character_id=member_id, condition="afraid")).accepted


def _round(session, *extra):
    return session.execute(ResolveBattleRound(declarations=hold_all(session, except_ids=(FIGHTER,), extra=extra)))


def _retreat(member_id: str = FIGHTER) -> BattleDeclaration:
    return BattleDeclaration(character_id=member_id, action="move", move="retreat")


class TestInBattle:
    def test_the_issue_repro_a_frightened_fighter_cant_attack(self):
        session = battle_session(count=4, distance=5, seed=1)
        session.member("character-0004").inventory.items.append(
            MagicItemInstance(
                instance_id="magic-item-9001", template_id="wand_of_fear", identified=True, charges_remaining=5
            )
        )
        group = session.encounter.groups[0]
        use = BattleDeclaration(
            character_id="character-0004", action="use_item", item_id="magic-item-9001", target_group_id=group.id
        )
        session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(use,))))
        assert has_condition(session.member(FIGHTER), Condition.AFRAID)
        target = next(candidate for candidate in session.encounter.groups if not candidate.fled)
        attack = BattleDeclaration(character_id=FIGHTER, action="attack", target_group_id=target.id)
        # Any other member the wand's cone caught has to run too.
        others = tuple(
            _retreat(member.id)
            for member in session.party.living_members()
            if member.id != FIGHTER and has_condition(member, Condition.AFRAID)
        )
        before = save_game(session)
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(attack, *others))))
        assert [(r.code, dict(r.params)) for r in result.rejections] == [
            ("battle.declaration.member_afraid", {"character": FIGHTER})
        ]
        assert save_game(session) == before

    @pytest.mark.parametrize(
        "declaration",
        [
            BattleDeclaration(character_id=FIGHTER, action="hold"),
            BattleDeclaration(character_id=FIGHTER, action="move", move="fighting_withdrawal"),
            BattleDeclaration(character_id=FIGHTER, action="move", move="close", target_group_id="group-0001"),
            BattleDeclaration(character_id=FIGHTER, action="turn_undead"),
        ],
        ids=["hold", "withdrawal", "close", "turn"],
    )
    def test_every_declaration_but_a_retreat_is_refused_and_the_preview_agrees(self, declaration):
        session = battle_session(distance=40)
        _frighten(session)
        plan = hold_all(session, except_ids=(FIGHTER,), extra=(declaration,))
        preview = preview_battle_round(session, plan)
        before = save_game(session)
        result = session.execute(ResolveBattleRound(declarations=plan))
        assert _codes(result) == ["battle.declaration.member_afraid"]
        assert [r.code for r in preview.rejections[FIGHTER]] == _codes(result)
        assert save_game(session) == before

    def test_the_candidate_judgements_equal_the_round(self):
        session = battle_session(distance=5)
        _frighten(session)
        group = session.encounter.groups[0].id
        candidate = BattleCandidate(
            declaration=BattleDeclaration(character_id=FIGHTER, action="attack"),
            target_field="target_group_id",
            target_ids=(group,),
        )
        plan = hold_all(session, except_ids=(FIGHTER,), extra=(_retreat(),))
        preview = preview_battle_round(session, plan, candidates=(candidate,))
        (judgement,) = preview.candidates
        codes = [r.code for r in judgement.rejections[group]]
        result = _round(session, candidate.declaration_for(group))
        assert codes == _codes(result) == ["battle.declaration.member_afraid"]
        view = session.view(Visibility.PLAYER)
        assert "afraid" in next(member for member in view.party if member.id == FIGHTER).conditions

    def test_a_frightened_thief_is_offered_no_hide_and_no_back_stab(self):
        # The thief stands last in marching order, out of the front rank, so only the fear stops a hide.
        thief = "character-0002"
        order = ("character-0001", "character-0003", "character-0004", thief)
        session = battle_session(distance=40, order=order)
        assert session.view(Visibility.PLAYER).encounter.can_hide == (thief,)
        hide = BattleDeclaration(character_id=thief, action="hide")
        assert session.execute(
            ResolveBattleRound(declarations=hold_all(session, except_ids=(thief,), extra=(hide,)))
        ).accepted
        group = next(candidate for candidate in session.encounter.groups if not candidate.fled).id
        stab = BattleDeclaration(character_id=thief, action="attack", target_group_id=group, back_stab=True)
        view = session.view(Visibility.PLAYER).encounter
        assert thief in view.hiding and view.can_back_stab == (thief,)
        _frighten(session, thief)
        view = session.view(Visibility.PLAYER).encounter
        assert (view.can_hide, view.can_back_stab) == ((), ())
        preview = preview_battle_round(session, hold_all(session, except_ids=(thief,), extra=(_retreat(thief),)))
        assert (preview.can_hide, preview.can_back_stab) == ((), ())
        for declaration in (hide, stab):
            before = save_game(session)
            result = session.execute(
                ResolveBattleRound(declarations=hold_all(session, except_ids=(thief,), extra=(declaration,)))
            )
            assert _codes(result) == ["battle.declaration.member_afraid"]
            assert save_game(session) == before

    def test_a_referee_who_clears_the_fear_frees_the_member(self):
        session = battle_session(distance=40)
        session.battle.monsters_hold_rounds = 1
        _frighten(session)
        group = session.encounter.groups[0].id
        close = BattleDeclaration(character_id=FIGHTER, action="move", move="close", target_group_id=group)
        assert _codes(_round(session, close)) == ["battle.declaration.member_afraid"]
        rejections = session.view(Visibility.REFEREE).clear_member_condition_rejections[FIGHTER]
        assert rejections["afraid"] == ()
        assert session.execute(ClearMemberCondition(character_id=FIGHTER, condition="afraid")).accepted
        assert _round(session, close).accepted

    def test_a_retreat_is_accepted_and_the_member_falls_back_alone(self):
        session = battle_session(distance=40)
        _frighten(session)
        result = _round(session, _retreat())
        assert result.accepted, _codes(result)
        assert session.mode is SessionMode.BATTLE
        assert session.battle.advance_feet.get(FIGHTER, 0) < 0 or any(
            event.event_type == "party_line_moved" for event in result.events
        )

    def test_a_frightened_member_who_cant_move_holds(self):
        session = battle_session(distance=40)
        _frighten(session)
        assert session.execute(SetMemberCondition(character_id=FIGHTER, condition="entangled")).accepted
        assert _codes(_round(session, _retreat())) == ["battle.declaration.member_afraid"]
        assert _round(session, BattleDeclaration(character_id=FIGHTER, action="hold")).accepted

    def test_a_party_all_afraid_retreats_as_a_formation_and_leaves(self):
        session = battle_session(distance=40)
        for member in session.party.living_members():
            _frighten(session, member.id)
        retreats = tuple(_retreat(member.id) for member in session.party.living_members())
        result = session.execute(ResolveBattleRound(declarations=retreats))
        assert result.accepted, _codes(result)
        assert session.battle is None
        assert any(event.event_type == "battle_ended" and event.code == "battle.ended.fled" for event in result.events)

    def test_the_rest_of_the_party_can_retreat_with_the_frightened_member(self):
        session = battle_session(distance=40)
        _frighten(session)
        retreats = tuple(_retreat(member.id) for member in session.party.living_members())
        result = session.execute(ResolveBattleRound(declarations=retreats))
        assert result.accepted, _codes(result)
        assert session.battle is None

    def test_remove_fear_ends_the_referees_fear_with_no_save(self):
        from osrlib.core.spells import MemorizedSpell, memorize_spells
        from osrlib.crawl.commands import CastSpell
        from osrlib.data import load_classes, load_spells

        session = corridor_session()
        _frighten(session)
        cleric = session.member("character-0003")
        cleric.level = 2
        assert memorize_spells(
            cleric, load_classes().get("cleric"), load_spells(), [MemorizedSpell(spell_id="remove_fear")]
        ).accepted
        result = session.execute(
            CastSpell(character_id=cleric.id, spell_id="remove_fear", mode="remove", targets=(FIGHTER,))
        )
        assert result.accepted, _codes(result)
        assert not has_condition(session.member(FIGHTER), Condition.AFRAID)
        assert not [event for event in result.events if event.event_type == "saving_throw_rolled"]


class TestPlayback:
    def test_a_lone_retreat_round_after_round_plays_back_from_its_events(self):
        from positions_fixtures import battle, declare, hold_monsters, named, plan

        game = battle()
        hold_monsters(game)
        runner = named(game, "Hild")
        definition = EffectDefinition(
            kind="cause_fear", condition=Condition.AFRAID, duration_unit=TimeUnit.TURN, duration_amount=2
        )
        game.ledger.attach(definition, runner, clock=game.clock, allocator=game.allocator, registry=game.registry())
        for _ in range(6):
            if game.battle is None:
                break
            board = Board(encounter(game))
            result = game.execute(ResolveBattleRound(declarations=plan(game, declare(runner, "move", move="retreat"))))
            assert result.accepted, _codes(result)
            for event in result.events:
                board.apply(event)
            if game.battle is not None:
                assert as_board(board) == as_view(encounter(game))


class TestOutsideBattle:
    def _encounter(self):
        session = corridor_session()
        _frighten(session)
        start(session, pinned_stance=ReactionResult.UNCERTAIN, party_aware=True)
        assert session.mode is SessionMode.ENCOUNTER
        return session

    def test_a_frightened_member_cant_be_the_one_who_acts(self):
        session = self._encounter()
        for command in (
            Parley(character_id=FIGHTER),
            GiveItems(character_id=FIGHTER, recipient_id="character-0002", item_ids=("torch",)),
        ):
            before = save_game(session)
            result = session.execute(command)
            assert _codes(result) == ["session.command.member_afraid"], type(command).__name__
            assert save_game(session) == before

    def test_the_party_commands_are_unaffected(self):
        session = self._encounter()
        assert session.execute(Wait()).accepted
        assert session.execute(Evade()).accepted

    def test_a_frightened_member_may_drop_items(self):
        # Evasion_and_Pursuit.md: "treasure dropped by fleeing characters".
        session = self._encounter()
        result = session.execute(DropItems(character_id=FIGHTER, item_ids=("torch",)))
        assert result.accepted, _codes(result)

    def test_an_all_afraid_party_drops_bait_in_a_pursuit(self):
        # The review's repro: wolves chase a party whose every member is afraid.
        for seed in range(1, 40):
            try:
                session = chase(seed, ("normal_wolf", 2), distance=100)
            except AssertionError:
                continue
            break
        assert session.encounter is not None and session.encounter.pursuit is not None
        assert session.execute(GrantCoins(character_id="character-0002", coins={"gp": 50})).accepted
        for member in session.party.living_members():
            _frighten(session, member.id)
        result = session.execute(DropItems(character_id="character-0002", item_ids=(), coins={"gp": 50}))
        assert result.accepted, _codes(result)

    def test_a_light_carrier_frightened_in_an_encounter_still_counts_for_the_light_reserve(self):
        # `LightSource` is legal only in town and while exploring, where the fear limits nothing.
        session = self._encounter()
        assert session.view(Visibility.PLAYER).supplies.light_reserve_usable

    def test_while_exploring_fear_limits_nothing(self):
        session = corridor_session()
        _frighten(session)
        result = session.execute(GiveItems(character_id=FIGHTER, recipient_id="character-0002", item_ids=("torch",)))
        assert result.accepted, _codes(result)


SAVE_AFRAID_2_18_0 = Path(__file__).parent / "saves" / "afraid_member_battle_2.18.0.json"
"""A save written by osrlib at `07da924e`, the commit 2.18.0 is released from, whose `engine_version` stamp still
reads 2.17.0. A battle against an ogre 5' away, with the referee's fear on Brakk."""


def test_a_battle_saved_by_2_18_0_loads_and_the_frightened_member_runs():
    from osrlib.persistence import load_game

    session = load_game(json.loads(SAVE_AFRAID_2_18_0.read_text()))
    group = session.encounter.groups[0].id
    attack = BattleDeclaration(character_id=FIGHTER, action="attack", target_group_id=group)
    assert _codes(_round(session, attack)) == ["battle.declaration.member_afraid"]
    assert _round(session, _retreat()).accepted

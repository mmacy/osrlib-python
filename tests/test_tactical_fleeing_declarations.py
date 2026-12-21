"""A member who flees in a tactical battle neither declares a cast nor stays pinned by one (#851).

The OSE SRD's *cause fear* makes its target "flee for the duration", and `Retainers.md` says a retainer who fails a
loyalty check in peril "will likely flee". So a member who is afraid, and a retainer who is deserting, takes no action
in a battle. The abstract battle refuses a frightened member's every declaration but a retreat, or a hold when they
can't move, and the grid's declarations take the same check:

- `DeclareTacticalRound` refuses a spell, a scroll, a weapon, or a fighting withdrawal from such a member, and a
  retreat from one who can't move, with `battle.declaration.member_afraid` or
  `battle.declaration.member_deserting`. `preview_tactical_declaration` offers them none of these.
- A member who declared a cast, which pins them in place, and then began to flee before their turn drops the
  declaration at the end of the command that frightened them, with a `DeclarationDroppedEvent`. They move and run as
  a member who declared nothing, and the spell stays memorized.
"""

import json

import pytest

from osrlib.core.effects import Condition
from osrlib.core.events import SavingThrowRolledEvent, Visibility
from osrlib.core.spells import MemorizedSpell
from osrlib.crawl import _tactical_magic
from osrlib.crawl.commands import (
    CheckLoyalty,
    DeclareTacticalRound,
    EndTacticalTurn,
    EngageBattle,
    MoveCombatant,
    SetMemberCondition,
    SetRetainer,
    TacticalAction,
    TacticalDeclaration,
    TakeTacticalAction,
)
from osrlib.crawl.events import DeclarationDroppedEvent, player_copy
from osrlib.crawl.party import CompanionRecord
from osrlib.crawl.session import GameSession
from osrlib.crawl.tactical import preview_tactical_declaration, preview_tactical_turn
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game, session_state
from test_party_records import LEAD, MAGE
from test_tactical_battle import (
    ALL_RULESETS,
    FIGHTER,
    RULESET_IDS,
    acting,
    afflict,
    finish_round,
    park,
    tactical_session,
    where,
)
from test_tactical_magic import MAGIC_USER, give, magic_session

AFRAID = "battle.declaration.member_afraid"
DESERTING = "battle.declaration.member_deserting"
SLEEP = TacticalDeclaration(character_id=MAGIC_USER, spell_id="sleep")


# ---------------------------------------------------------------------- fixtures


def codes(result) -> list[str]:
    return [rejection.code for rejection in result.rejections]


def refused_free(session: GameSession, command, code: str) -> None:
    """The command is refused with `code` alone, naming the member, and changes and draws nothing."""
    before = save_game(session)
    result = session.execute(command)
    assert codes(result) == [code], result.rejections
    assert result.rejections[0].params["character"] == MAGIC_USER
    assert save_game(session) == before


def frighten(session: GameSession, member_id: str = MAGIC_USER):
    result = session.execute(SetMemberCondition(character_id=member_id, condition="afraid"))
    assert result.accepted, result.rejections
    return result


def to_turn(session: GameSession, member_id: str) -> None:
    """End the turns of the members ahead of `member_id` until it's theirs."""
    for _ in range(8):
        if member_id in acting(session):
            return
        assert session.execute(EndTacticalTurn(character_id=acting(session)[0])).accepted
    raise AssertionError("the member's turn never came")


def sleeps(session: GameSession, member_id: str = MAGIC_USER) -> int:
    return sum(copy.spell_id == "sleep" for copy in session.member(member_id).memorized_spells)


def dropped(result) -> list[DeclarationDroppedEvent]:
    return [event for event in result.events if isinstance(event, DeclarationDroppedEvent)]


def declared_then_frightened(ruleset) -> GameSession:
    """The magic-user declares *sleep*, and a referee then frightens them before their turn."""
    session = magic_session(ruleset)
    park(session)
    declared = session.execute(DeclareTacticalRound(declarations=(SLEEP,)))
    assert declared.accepted, declared.rejections
    assert session.battle.grid.round.declarations[MAGIC_USER].spell_id == "sleep"
    return session


def deserter_after_declaring(ruleset) -> tuple[GameSession, object]:
    """The issue's reproduction: a retainer declares *sleep*, then fails a loyalty check before their turn."""
    session = tactical_session(ruleset, engage=False)
    assert session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD)).accepted
    assert session.execute(EngageBattle()).accepted
    session.battle.monsters_hold_rounds = 99
    park(session)
    session.member(MAGE).memorized_spells = [MemorizedSpell(spell_id="sleep")]
    sleep = TacticalDeclaration(character_id=MAGE, spell_id="sleep")
    assert session.execute(DeclareTacticalRound(declarations=(sleep,))).accepted
    deserts = session.execute(CheckLoyalty(member_id=MAGE, modifier=-12))
    assert deserts.accepted, deserts.rejections
    return session, deserts


# ---------------------------------------------------------------------- the declaration


@pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
class TestAFrightenedMemberDeclares:
    def test_the_issue_repro_a_frightened_magic_user_s_spell_is_refused(self, ruleset):
        session = magic_session(ruleset)
        park(session)
        frighten(session)

        refused_free(session, DeclareTacticalRound(declarations=(SLEEP,)), AFRAID)

    @pytest.mark.parametrize(
        "fields",
        [dict(weapon_id="dagger"), dict(item_id="magic-item-9001"), dict(move="fighting_withdrawal")],
        ids=["weapon", "scroll", "withdrawal"],
    )
    def test_every_other_action_is_refused_at_no_cost(self, ruleset, fields):
        session = magic_session(ruleset)
        give(session, MAGIC_USER, "spell_scroll_1", state={"spell_list": "magic_user", "spells": ("sleep",)})
        park(session)
        frighten(session)

        declaration = TacticalDeclaration(character_id=MAGIC_USER, **fields)
        refused_free(session, DeclareTacticalRound(declarations=(declaration,)), AFRAID)

    def test_a_frightened_member_who_cant_move_declares_no_retreat(self, ruleset):
        session = magic_session(ruleset)
        park(session)
        afflict(session.member(MAGIC_USER), Condition.ENTANGLED)
        frighten(session)

        retreat = TacticalDeclaration(character_id=MAGIC_USER, move="retreat")
        refused_free(session, DeclareTacticalRound(declarations=(retreat,)), AFRAID)

    def test_a_guard_against_a_gaze_and_a_round_that_leaves_them_out_are_accepted(self, ruleset):
        session = magic_session(ruleset)
        park(session)
        frighten(session)

        guard = TacticalDeclaration(character_id=MAGIC_USER, gaze_defense="avert_eyes")
        assert session.execute(DeclareTacticalRound(declarations=(guard,))).accepted

    def test_the_preview_offers_the_frightened_member_nothing_but_a_guard(self, ruleset):
        session = magic_session(ruleset)
        park(session)
        before = {option.character_id: option for option in preview_tactical_declaration(session).members}
        assert before[MAGIC_USER].spells and before[MAGIC_USER].weapons

        frighten(session)

        options = {option.character_id: option for option in preview_tactical_declaration(session).members}
        mage = options[MAGIC_USER]
        assert (mage.moves, mage.weapons, mage.slow_weapons, mage.spells, mage.scrolls) == ((), (), (), (), ())
        assert mage.gaze_defenses == before[MAGIC_USER].gaze_defenses != ()
        assert options[FIGHTER] == before[FIGHTER]

    def test_a_frightened_deserter_is_refused_for_the_fear(self, ruleset):
        session = magic_session(ruleset)
        park(session)
        assert session.execute(SetRetainer(member_id=MAGIC_USER, employer_id=FIGHTER, deserting=True)).accepted
        refused_free(session, DeclareTacticalRound(declarations=(SLEEP,)), DESERTING)

        frighten(session)

        refused_free(session, DeclareTacticalRound(declarations=(SLEEP,)), AFRAID)


# ---------------------------------------------------------------------- a cast declared before the flight


@pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
class TestADeclaredCastIsDropped:
    def test_a_member_frightened_after_declaring_drops_the_spell(self, ruleset):
        session = declared_then_frightened(ruleset)
        memorized = sleeps(session)

        result = frighten(session)

        assert dropped(result) == [DeclarationDroppedEvent(character_id=MAGIC_USER, cause="afraid", spell_id="sleep")]
        assert MAGIC_USER not in session.battle.grid.round.declarations
        tactical = session.view(Visibility.PLAYER).encounter.tactical
        assert MAGIC_USER not in tactical.casting and MAGIC_USER not in tactical.declarations
        assert sleeps(session) == memorized, "the spell was never cast, so it stays memorized"

    def test_on_their_turn_they_run_as_a_member_who_declared_nothing(self, ruleset):
        session = declared_then_frightened(ruleset)
        frighten(session)
        to_turn(session, MAGIC_USER)

        turn = preview_tactical_turn(session, MAGIC_USER)

        assert turn.rejection is None and turn.move_rejection is None
        assert turn.moves and turn.exits, "the way out is open"
        assert [option for option in turn.magic if option.action == "cast"] == []
        start = where(session, MAGIC_USER)
        step = turn.moves[0]
        moved = session.execute(MoveCombatant(character_id=MAGIC_USER, path=turn.path(step.square)))
        assert moved.accepted, moved.rejections
        assert where(session, MAGIC_USER) == step.square != start

    def test_the_spell_can_t_be_cast_and_stays_memorized_through_the_round(self, ruleset):
        session = declared_then_frightened(ruleset)
        memorized = sleeps(session)
        frighten(session)
        to_turn(session, MAGIC_USER)

        target = session.encounter.groups[0].monster_ids[0]
        cast = TakeTacticalAction(
            action=TacticalAction(character_id=MAGIC_USER, action="cast", spell_id="sleep", targets=(target,))
        )
        before = save_game(session)
        assert not session.execute(cast).accepted
        assert save_game(session) == before
        finish_round(session)

        assert sleeps(session) == memorized

    @pytest.mark.parametrize("afraid", [False, True], ids=["steady", "afraid"])
    def test_a_member_frightened_earlier_in_the_command_loses_nothing_to_a_later_hit(self, ruleset, afraid):
        # The party's wand of fear under `aoe_friendly_fire` can frighten the caster, and a monster can then hit them,
        # in one command, before the command's end drops the cast. The steady caster shows the save disrupts.
        session = declared_then_frightened(ruleset)
        memorized = sleeps(session)
        if afraid:
            afflict(session.member(MAGIC_USER), Condition.AFRAID)
        failed = SavingThrowRolledEvent(
            code="combat.save.failed", target_id=MAGIC_USER, category="death", roll=3, required=12
        )

        lost = _tactical_magic._watch(session, session.battle.grid, [failed])

        if afraid:
            assert lost == [] and session.battle.grid.round.disrupted == []
            assert sleeps(session) == memorized
            assert [event.spell_id for event in _tactical_magic._drop_fleeing(session)] == ["sleep"]
            assert sleeps(session) == memorized
        else:
            assert session.battle.grid.round.disrupted == [MAGIC_USER]
            assert sleeps(session) == memorized - 1

    def test_a_guard_declared_with_the_cast_still_holds(self, ruleset):
        session = magic_session(ruleset)
        park(session)
        guarded = TacticalDeclaration(character_id=MAGIC_USER, spell_id="sleep", gaze_defense="avert_eyes")
        assert session.execute(DeclareTacticalRound(declarations=(guarded,))).accepted

        frighten(session)

        kept = session.battle.grid.round.declarations[MAGIC_USER]
        assert kept == TacticalDeclaration(character_id=MAGIC_USER, gaze_defense="avert_eyes")
        loaded = load_game(json.loads(json.dumps(save_game(session))))
        assert session_state(loaded) == session_state(session)

    def test_a_declared_scroll_read_is_dropped_and_the_event_names_no_scroll(self, ruleset):
        session = magic_session(ruleset)
        scroll = give(session, MAGIC_USER, "spell_scroll_1", state={"spell_list": "magic_user", "spells": ("sleep",)})
        park(session)
        read = TacticalDeclaration(character_id=MAGIC_USER, item_id=scroll.instance_id)
        assert session.execute(DeclareTacticalRound(declarations=(read,))).accepted

        result = frighten(session)

        assert dropped(result) == [DeclarationDroppedEvent(character_id=MAGIC_USER, cause="afraid", scroll=True)]
        assert scroll in session.member(MAGIC_USER).inventory.items
        to_turn(session, MAGIC_USER)
        assert preview_tactical_turn(session, MAGIC_USER).moves

    def test_a_save_in_the_middle_of_the_round_keeps_the_declaration_dropped(self, ruleset):
        session = declared_then_frightened(ruleset)
        frighten(session)
        to_turn(session, MAGIC_USER)

        loaded = load_game(json.loads(json.dumps(save_game(session))))

        assert session_state(loaded) == session_state(session)
        assert MAGIC_USER not in loaded.battle.grid.round.declarations
        turn = preview_tactical_turn(loaded, MAGIC_USER)
        assert turn == preview_tactical_turn(session, MAGIC_USER) and turn.moves
        step = turn.moves[0]
        moved = loaded.execute(MoveCombatant(character_id=MAGIC_USER, path=turn.path(step.square)))
        assert moved.accepted, moved.rejections
        assert dropped(moved) == []

    def test_a_member_whose_turn_is_over_keeps_their_declaration(self, ruleset):
        session = declared_then_frightened(ruleset)
        to_turn(session, MAGIC_USER)
        assert session.execute(EndTacticalTurn(character_id=MAGIC_USER)).accepted
        if session.battle.grid.round is None:
            pytest.skip("the round ended with the magic-user's turn")

        result = frighten(session)

        assert dropped(result) == []
        assert session.battle.grid.round.declarations[MAGIC_USER] == SLEEP


# ---------------------------------------------------------------------- a retainer who deserts after declaring


@pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
class TestADeserterDropsTheirCast:
    def test_the_issue_repro_the_deserter_drops_sleep_and_can_run(self, ruleset):
        session, deserts = deserter_after_declaring(ruleset)

        assert dropped(deserts) == [DeclarationDroppedEvent(character_id=MAGE, cause="deserting", spell_id="sleep")]
        to_turn(session, MAGE)
        turn = preview_tactical_turn(session, MAGE)
        assert turn.move_rejection is None and turn.moves and turn.exits
        assert [option for option in turn.magic if option.action == "cast"] == []
        way_out = turn.exits[0]
        gone = session.execute(MoveCombatant(character_id=MAGE, path=turn.path(way_out.square), exit=way_out.exit))
        assert gone.accepted, gone.rejections
        assert sleeps(session, MAGE) == 1, "the spell was never cast, so it stays memorized"

    def test_the_deserter_still_takes_no_action(self, ruleset):
        session, _ = deserter_after_declaring(ruleset)
        to_turn(session, MAGE)

        before = save_game(session)
        hold = session.execute(TakeTacticalAction(action=TacticalAction(character_id=MAGE, action="hold")))
        assert codes(hold) == [DESERTING]
        assert save_game(session) == before

    def test_the_drop_comes_after_the_desertion_and_the_players_see_it(self, ruleset):
        _, deserts = deserter_after_declaring(ruleset)

        names = [type(event).__name__ for event in deserts.events]
        assert names[-3:] == ["RetainerSetEvent", "ControlChangedEvent", "DeclarationDroppedEvent"]
        event = deserts.events[-1]
        assert event.visibility is Visibility.PLAYER and player_copy(event) == event
        assert format_message(event) == "character-0004 gives up casting sleep and flees, deserting the party."


# ---------------------------------------------------------------------- what the players see


class TestTheEvent:
    def test_a_companion_the_referee_runs_drops_a_scroll_and_the_event_names_nothing_from_the_pack(self):
        session = magic_session()
        scroll = give(session, MAGIC_USER, "spell_scroll_1", state={"spell_list": "magic_user", "spells": ("sleep",)})
        session.party.companions = [CompanionRecord(member_id=MAGIC_USER)]
        park(session)
        read = TacticalDeclaration(character_id=MAGIC_USER, item_id=scroll.instance_id)
        assert session.execute(DeclareTacticalRound(declarations=(read,))).accepted

        (event,) = dropped(frighten(session))

        assert event.visibility is Visibility.PLAYER and player_copy(event) == event
        assert scroll.instance_id not in event.model_dump_json() and "sleep" not in event.model_dump_json()
        assert format_message(event) == "character-0004 gives up reading a scroll and flees in fear."

    def test_the_line_names_a_reversed_form(self):
        event = DeclarationDroppedEvent(character_id="character-0003", cause="afraid", spell_id="cure_light_wounds")
        reversed_ = event.model_copy(update={"reversed": True})
        assert format_message(reversed_) == (
            "character-0003 gives up casting cure_light_wounds (reversed) and flees in fear."
        )

    def test_a_round_with_nobody_fleeing_reports_nothing(self):
        session = magic_session()
        park(session)
        result = session.execute(DeclareTacticalRound(declarations=(SLEEP,)))
        assert dropped(result) == []
        assert session.battle.grid.round.declarations[MAGIC_USER] == SLEEP

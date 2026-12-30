"""A retainer who fails a loyalty check deserts: what a deserter may do, and how they leave.

`Retainers.md`: "**Peril:** In situations of unexpectedly great danger. If the roll fails, the retainer will likely
flee." osrlib's rulings, which `docs/adaptations.md` states:

- While `RetainerRecord.deserting` is set and a player character stands, the retainer flees as a frightened member
  does. In a battle the only declaration the session accepts from them is a retreat, whoever sends it. In an encounter
  outside a battle they carry out no command.
- At the end of the first command after which no encounter is open, the deserter leaves the party with everything
  they carry, through the removal path `RemoveMember` uses, with the reason `deserted`.
- An item the adventure depends on passes to a member who still stands, whose pack the players can see if anyone's.
- What the deserter takes is treasure the party lost, so it earns no experience.
- A deserter who is dead never leaves, and one who can't act leaves when they can.
- While no player character stands, a deserter stays and takes orders. `test_party_lifecycle.py` covers that.
- A referee who rules otherwise clears the flag with `SetRetainer` and returns control with `GrantControl`.

Every test here makes a retainer desert with a referee's `CheckLoyalty` at a modifier of -12, which no loyalty score
passes, or with `SetRetainer(deserting=True)`. `test_peril.py` covers the checks the session rolls itself.
"""

import json

import pytest

from crawl_fixtures import build_adventure, build_party, says_loyalty
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import ConditionRemovedEvent, LoyaltyCheckedEvent, Visibility
from osrlib.core.items import Coins, ValuableInstance
from osrlib.core.ruleset import Ruleset, XpAwardTiming
from osrlib.crawl import _party_location, _peril
from osrlib.crawl.battle import BattleCandidate, preview_battle_round
from osrlib.crawl.commands import (
    AddMember,
    BattleDeclaration,
    CheckLoyalty,
    ClearMemberCondition,
    DamageMember,
    DeclareTacticalRound,
    DropItems,
    EndEncounter,
    EndTacticalTurn,
    EngageBattle,
    Evade,
    GiveItems,
    GrantCoins,
    GrantControl,
    GrantItem,
    MoveCombatant,
    Parley,
    RemoveMember,
    ReorderParty,
    ResolveBattleRound,
    SessionMode,
    SetMemberCondition,
    SetRetainer,
    SettleRetainers,
    TacticalAction,
    TacticalDeclaration,
    TakeTacticalAction,
    TakeTreasure,
    TravelToTown,
    Wait,
)
from osrlib.crawl.dungeon import DropPile
from osrlib.crawl.events import (
    AdventureXpAwardEvent,
    ControlChangedEvent,
    ItemsGivenEvent,
    LightEvent,
    MemberRemovedEvent,
    ReputationChangedEvent,
    RetainerSetEvent,
    player_copy,
)
from osrlib.crawl.party import LoyaltyCheckCause, MemberLeaveReason, _drop_record
from osrlib.crawl.session import GameSession, _remove_one_member
from osrlib.crawl.tactical import preview_tactical_declaration, preview_tactical_turn
from osrlib.crawl.views import RetainerView
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game, session_state
from test_add_member import (
    NEW,
    SEED,
    enter,
    guard_adventure,
    into_guardroom,
    new_session,
    recruit,
    session_in,
    stream_states,
)
from test_battle import battle_session, hold_all
from test_party_records import CLERIC, LEAD, MAGE, THIEF
from test_remove_member import granted_magic, light, put_to_sleep
from test_remove_member_quest_items import grant, session_naming
from test_tactical_attacks import armed_session
from test_tactical_battle import ALL_RULESETS, RULESET_IDS, acting, park, tactical_session, where
from test_tactical_doors import door_action, door_session, stage, until_acting

DESERTING = "battle.declaration.member_deserting"


# ---------------------------------------------------------------------- fixtures


def hire(session: GameSession, member_id: str = MAGE, employer_id: str = LEAD) -> None:
    result = session.execute(SetRetainer(member_id=member_id, employer_id=employer_id))
    assert result.accepted, result.rejections


def desert(session: GameSession, member_id: str = MAGE):
    """Have a retainer fail a loyalty check no score passes, and return the result."""
    result = session.execute(CheckLoyalty(member_id=member_id, modifier=-12))
    assert result.accepted, result.rejections
    return result


def deserter_in_battle(member_id: str = MAGE, employer_id: str = LEAD, **kwargs) -> GameSession:
    """An abstract battle against goblins that hold, with one retainer deserting."""
    session = battle_session(engage=False, **kwargs)
    hire(session, member_id, employer_id)
    assert session.execute(EngageBattle()).accepted
    assert session.mode is SessionMode.BATTLE
    session.battle.monsters_hold_rounds = 99
    desert(session, member_id)
    return session


def deserter_on_grid(ruleset: Ruleset, member_id: str = MAGE) -> GameSession:
    """A tactical battle with the sides parked apart and the monsters holding, with one retainer deserting."""
    session = tactical_session(ruleset, engage=False)
    hire(session, member_id)
    assert session.execute(EngageBattle()).accepted
    session.battle.monsters_hold_rounds = 99
    park(session)
    desert(session, member_id)
    return session


def round_with(session: GameSession, declaration: BattleDeclaration) -> tuple:
    return hold_all(session, except_ids=(declaration.character_id,), extra=(declaration,))


def retreat(member_id: str = MAGE) -> BattleDeclaration:
    return BattleDeclaration(character_id=member_id, action="move", move="retreat")


def codes(result) -> list[str]:
    return [rejection.code for rejection in result.rejections]


def members(session: GameSession) -> list[str]:
    return [member.id for member in session.party.members]


def record(session: GameSession, member_id: str = MAGE):
    found = session.party.retainer_record(member_id)
    assert found is not None
    return found


def departures(result) -> list[MemberRemovedEvent]:
    return [event for event in result.events if isinstance(event, MemberRemovedEvent)]


def left(member_id: str, name: str) -> MemberRemovedEvent:
    return MemberRemovedEvent(character_id=member_id, name=name, reason=MemberLeaveReason.DESERTED, waits_in_town=False)


def refused_free(session: GameSession, command, code: str) -> None:
    """The command is refused with `code` alone, and changes and draws nothing."""
    before = save_game(session)
    result = session.execute(command)
    assert codes(result) == [code], result.rejections
    assert result.rejections[0].params["character"]
    assert save_game(session) == before


# ---------------------------------------------------------------------- a failed check


class TestAFailedCheck:
    def test_the_players_are_told_who_deserts_and_why_and_never_the_roll(self):
        session = session_in("encounter")
        hire(session)

        result = desert(session)

        check, terms, control = result.events
        assert isinstance(check, LoyaltyCheckedEvent) and check.visibility is Visibility.REFEREE
        assert (check.cause, check.modifier, check.passed) == ("ruling", -12, False)
        assert player_copy(check) is None
        assert isinstance(terms, RetainerSetEvent) and terms.deserting is True
        assert control == ControlChangedEvent(
            code="session.retainer.deserting",
            character_id=MAGE,
            controller_id=None,
            previous_controller_id=LEAD,
            cause=LoyaltyCheckCause.RULING,
        )
        for event in (terms, control):
            copy = player_copy(event)
            assert copy == event and copy.visibility is Visibility.PLAYER
            assert not {"roll", "loyalty", "modifier", "passed"} & set(json.loads(copy.model_dump_json()))
            assert "loyal" not in copy.model_dump_json()
        assert (
            format_message(control) == f"{MAGE} deserts: the danger is too great. The referee now gives their orders."
        )

    def test_the_views_show_a_deserter_and_no_score(self):
        session = session_in("encounter")
        hire(session)
        desert(session)
        (sheet,) = [member for member in session.view(Visibility.PLAYER).party if member.id == MAGE]
        assert sheet.retainer.deserting is True
        assert sheet.controller_id is None
        assert not says_loyalty(session.view(Visibility.PLAYER).model_dump_json())
        assert session.view(Visibility.REFEREE).party.retainer_record(MAGE).deserting is True

    def test_each_cause_has_a_line(self):
        for cause, words in (
            (LoyaltyCheckCause.EMPLOYER_FELL, "their employer has fallen"),
            (LoyaltyCheckCause.HALF_FALLEN, "half the party has fallen"),
            (LoyaltyCheckCause.RULING, "the danger is too great"),
        ):
            event = ControlChangedEvent(
                code="session.retainer.deserting",
                character_id=MAGE,
                controller_id=None,
                previous_controller_id=LEAD,
                cause=cause,
            )
            assert words in format_message(event)

    def test_a_departure_has_a_line_for_its_reason(self):
        assert format_message(left(MAGE, "Elara")) == "Elara deserts the party."
        assert format_message(MemberRemovedEvent(character_id=MAGE, name="Elara")) == "Elara leaves the party."

    def test_an_event_logged_before_the_fields_existed_still_loads(self):
        old = {"event_type": "member_removed", "code": "session.member.removed", "character_id": MAGE, "name": "Elara"}
        assert MemberRemovedEvent.model_validate(old).reason is MemberLeaveReason.REMOVED
        control = ControlChangedEvent(character_id=MAGE, controller_id=None, previous_controller_id=LEAD)
        assert control.code == "session.member.control_changed" and control.cause is None


# ---------------------------------------------------------------------- an abstract battle


class TestADeserterInABattle:
    @pytest.mark.parametrize(
        "declaration",
        [
            BattleDeclaration(character_id=MAGE, action="hold"),
            BattleDeclaration(character_id=MAGE, action="attack", target_group_id="group-0001"),
            BattleDeclaration(character_id=MAGE, action="move", move="fighting_withdrawal"),
            BattleDeclaration(character_id=MAGE, action="move", move="close", target_group_id="group-0001"),
            BattleDeclaration(character_id=MAGE, action="give_item", item_id="torch", recipient_id=LEAD),
            BattleDeclaration(character_id=MAGE, action="hide"),
        ],
        ids=["hold", "attack", "withdrawal", "close", "give", "hide"],
    )
    def test_every_declaration_but_a_retreat_is_refused_and_the_preview_agrees(self, declaration):
        session = deserter_in_battle()
        plan = round_with(session, declaration)
        preview = preview_battle_round(session, plan)

        refused_free(session, ResolveBattleRound(declarations=plan), DESERTING)

        assert [rejection.code for rejection in preview.rejections[MAGE]] == [DESERTING]
        assert preview.rejections[MAGE][0].params == {"character": MAGE}

    def test_a_retreat_is_accepted_and_the_deserter_falls_back_alone(self):
        session = deserter_in_battle()
        plan = round_with(session, retreat())
        assert preview_battle_round(session, plan).rejections[MAGE] == ()

        result = session.execute(ResolveBattleRound(declarations=plan))

        assert result.accepted, result.rejections
        assert session.mode is SessionMode.BATTLE
        assert members(session) == [LEAD, THIEF, CLERIC, MAGE], "they're still in the party while the battle lasts"

    def test_a_deserter_who_can_t_move_holds(self):
        session = deserter_in_battle()
        assert session.execute(SetMemberCondition(character_id=MAGE, condition="entangled")).accepted
        refused_free(session, ResolveBattleRound(declarations=round_with(session, retreat())), DESERTING)
        hold = BattleDeclaration(character_id=MAGE, action="hold")
        assert session.execute(ResolveBattleRound(declarations=round_with(session, hold))).accepted

    def test_the_refusal_doesn_t_depend_on_who_gives_the_orders(self):
        session = deserter_in_battle()
        assert session.execute(GrantControl(member_id=MAGE, character_id=LEAD)).accepted
        assert record(session).controller_id == LEAD and record(session).deserting is True
        hold = BattleDeclaration(character_id=MAGE, action="hold")
        refused_free(session, ResolveBattleRound(declarations=round_with(session, hold)), DESERTING)

    def test_a_referee_s_ruling_that_a_retainer_deserts_binds_them_the_same(self):
        session = battle_session(engage=False)
        hire(session)
        assert session.execute(EngageBattle()).accepted
        assert session.execute(SetRetainer(member_id=MAGE, deserting=True)).accepted
        assert record(session).controller_id == LEAD, "the ruling leaves the orders where they were"
        hold = BattleDeclaration(character_id=MAGE, action="hold")
        refused_free(session, ResolveBattleRound(declarations=round_with(session, hold)), DESERTING)

    def test_a_deserter_who_is_also_afraid_is_refused_for_the_fear(self):
        session = deserter_in_battle()
        assert session.execute(SetMemberCondition(character_id=MAGE, condition="afraid")).accepted
        hold = BattleDeclaration(character_id=MAGE, action="hold")
        refused_free(
            session, ResolveBattleRound(declarations=round_with(session, hold)), "battle.declaration.member_afraid"
        )

    def test_the_candidate_judgements_equal_the_round(self):
        session = deserter_in_battle(distance=5)
        group = session.encounter.groups[0].id
        candidate = BattleCandidate(
            declaration=BattleDeclaration(character_id=MAGE, action="attack"),
            target_field="target_group_id",
            target_ids=(group,),
        )
        preview = preview_battle_round(session, round_with(session, retreat()), candidates=(candidate,))
        (judgement,) = preview.candidates
        result = session.execute(ResolveBattleRound(declarations=round_with(session, candidate.declaration_for(group))))
        assert [rejection.code for rejection in judgement.rejections[group]] == codes(result) == [DESERTING]

    def test_a_deserting_thief_is_offered_no_hide_and_no_back_stab(self):
        # The thief stands last, out of the front rank, so only the desertion stops a hide.
        order = (LEAD, CLERIC, MAGE, THIEF)
        session = battle_session(engage=False, order=order)
        hire(session, THIEF)
        assert session.execute(EngageBattle()).accepted
        session.battle.monsters_hold_rounds = 99
        hide = BattleDeclaration(character_id=THIEF, action="hide")
        assert session.view(Visibility.PLAYER).encounter.can_hide == (THIEF,)
        assert session.execute(ResolveBattleRound(declarations=round_with(session, hide))).accepted
        view = session.view(Visibility.PLAYER).encounter
        assert THIEF in view.hiding and view.can_back_stab == (THIEF,)

        desert(session, THIEF)

        view = session.view(Visibility.PLAYER).encounter
        assert (view.can_hide, view.can_back_stab) == ((), ())
        preview = preview_battle_round(session, round_with(session, retreat(THIEF)))
        assert (preview.can_hide, preview.can_back_stab) == ((), ())
        group = session.encounter.groups[0].id
        stab = BattleDeclaration(character_id=THIEF, action="attack", target_group_id=group, back_stab=True)
        for declaration in (hide, stab):
            refused_free(session, ResolveBattleRound(declarations=round_with(session, declaration)), DESERTING)

    def test_the_party_can_retreat_with_the_deserter_who_leaves_once_it_has_got_away(self):
        session = deserter_in_battle()
        retreats = tuple(retreat(member.id) for member in session.party.living_members())

        fled = session.execute(ResolveBattleRound(declarations=retreats))

        # The goblins hold, so the party gets away at once, and the flight ends the encounter in the same command.
        assert fled.accepted, fled.rejections
        assert [event.code for event in fled.events][-4:] == [
            "battle.ended.fled",
            "encounter.evasion.succeeded",
            "encounter.ended",
            "session.member.removed",
        ]
        assert fled.events[-1] == left(MAGE, "Elara")
        assert session.mode is SessionMode.EXPLORING

    def test_the_deserter_leaves_with_the_command_that_ends_the_encounter(self):
        session = deserter_in_battle()

        ended = session.execute(EndEncounter(outcome="departed"))

        assert ended.accepted and session.mode is SessionMode.EXPLORING
        assert ended.events[-1] == left(MAGE, "Elara")
        assert members(session) == [LEAD, THIEF, CLERIC]
        assert session.party.retainers == []
        refused = session.execute(CheckLoyalty(member_id=MAGE))
        assert codes(refused) == ["session.command.unknown_member"], "the id is retired"

    def test_a_save_in_the_battle_keeps_the_deserter_fleeing(self):
        session = deserter_in_battle()
        loaded = load_game(json.loads(json.dumps(save_game(session))))
        assert session_state(loaded) == session_state(session)
        hold = BattleDeclaration(character_id=MAGE, action="hold")
        refused_free(loaded, ResolveBattleRound(declarations=round_with(loaded, hold)), DESERTING)
        assert loaded.execute(EndEncounter(outcome="departed")).events[-1] == left(MAGE, "Elara")


# ---------------------------------------------------------------------- the referee rules otherwise


class TestTheRefereeRulesOtherwise:
    def test_clearing_the_flag_and_granting_control_keeps_the_retainer(self):
        session = deserter_in_battle()

        cleared = session.execute(SetRetainer(member_id=MAGE, deserting=False))
        granted = session.execute(GrantControl(member_id=MAGE, character_id=LEAD))

        assert cleared.accepted and granted.accepted
        assert [type(event) for event in cleared.events] == [RetainerSetEvent]
        assert granted.events == (
            ControlChangedEvent(character_id=MAGE, controller_id=LEAD, previous_controller_id=None),
        )
        assert record(session).deserting is False and record(session).controller_id == LEAD
        hold = BattleDeclaration(character_id=MAGE, action="hold")
        assert session.execute(ResolveBattleRound(declarations=round_with(session, hold))).accepted
        ended = session.execute(EndEncounter(outcome="departed"))
        assert departures(ended) == []
        assert members(session) == [LEAD, THIEF, CLERIC, MAGE]

    def test_the_two_commands_cost_nothing_in_a_battle(self):
        session = deserter_in_battle()
        streams = stream_states(session)
        rounds = session.clock.rounds
        assert session.execute(SetRetainer(member_id=MAGE, deserting=False)).accepted
        assert session.execute(GrantControl(member_id=MAGE, character_id=LEAD)).accepted
        assert stream_states(session) == streams and session.clock.rounds == rounds

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_it_works_on_the_grid(self, ruleset):
        session = deserter_on_grid(ruleset)
        assert session.execute(SetRetainer(member_id=MAGE, deserting=False)).accepted
        assert session.execute(GrantControl(member_id=MAGE, character_id=LEAD)).accepted
        assert session.execute(DeclareTacticalRound()).accepted
        to_turn(session, MAGE)
        hold = TakeTacticalAction(action=TacticalAction(character_id=MAGE, action="hold"))
        assert session.execute(hold).accepted

    def test_a_kept_retainer_doesn_t_check_again_for_the_same_cause(self):
        session = battle_session(engage=False)
        assert session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD, loyalty=2)).accepted
        assert session.execute(EngageBattle()).accepted
        assert session.execute(DamageMember(character_id=LEAD, amount=999)).accepted
        assert record(session).deserting is True, "the seed's first roll is over 2"
        assert session.execute(SetRetainer(member_id=MAGE, deserting=False)).accepted
        streams = stream_states(session)

        later = session.execute(DamageMember(character_id=CLERIC, amount=1))

        assert later.accepted and stream_states(session) == streams
        assert record(session).deserting is False


# ---------------------------------------------------------------------- a tactical battle


def to_turn(session: GameSession, member_id: str) -> None:
    """End the turns of the members ahead of `member_id` until it's theirs."""
    for _ in range(8):
        if member_id in acting(session):
            return
        assert session.execute(EndTacticalTurn(character_id=acting(session)[0])).accepted
    raise AssertionError("the member's turn never came")


@pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
class TestADeserterOnTheGrid:
    def test_the_declaration_preview_offers_a_deserter_no_weapon(self, ruleset):
        # Every member is armed, and the fighter's sword is the retainer's to compare with.
        session = armed_session(ruleset)
        session.battle.monsters_hold_rounds = 99
        hire(session, THIEF)
        options = {option.character_id: option for option in preview_tactical_declaration(session).members}
        weapons = options[THIEF].weapons
        assert weapons and options[LEAD].weapons

        desert(session, THIEF)

        options = {option.character_id: option for option in preview_tactical_declaration(session).members}
        assert options[THIEF].weapons == () and options[THIEF].slow_weapons == ()
        assert options[THIEF].spells == () and options[THIEF].scrolls == ()
        assert options[THIEF].gaze_defenses == options[LEAD].gaze_defenses != ()
        assert options[LEAD].weapons
        declared = TacticalDeclaration(character_id=THIEF, weapon_id=weapons[0])
        refused_free(session, DeclareTacticalRound(declarations=(declared,)), DESERTING)

    @pytest.mark.parametrize(
        "fields",
        [
            dict(weapon_id="two_handed_sword"),
            dict(spell_id="sleep"),
            dict(item_id="magic-item-0001"),
            dict(move="fighting_withdrawal"),
        ],
        ids=["weapon", "spell", "scroll", "withdrawal"],
    )
    def test_a_declared_action_is_refused(self, ruleset, fields):
        session = deserter_on_grid(ruleset)
        declaration = TacticalDeclaration(character_id=MAGE, **fields)
        refused_free(session, DeclareTacticalRound(declarations=(declaration,)), DESERTING)

    def test_a_guard_against_a_gaze_is_accepted(self, ruleset):
        session = deserter_on_grid(ruleset)
        guard = TacticalDeclaration(character_id=MAGE, gaze_defense="avert_eyes")
        assert session.execute(DeclareTacticalRound(declarations=(guard,))).accepted

    def test_a_deserter_takes_no_action_and_may_move_or_end_the_turn(self, ruleset):
        session = deserter_on_grid(ruleset)
        assert session.execute(DeclareTacticalRound()).accepted
        to_turn(session, MAGE)

        turn = preview_tactical_turn(session, MAGE)
        assert turn.rejection is None and turn.move_rejection is None
        assert turn.attacks == () and turn.can_hide is False
        assert turn.moves and turn.exits, "the way out is open"
        hold = TakeTacticalAction(action=TacticalAction(character_id=MAGE, action="hold"))
        refused_free(session, hold, DESERTING)

        start = where(session, MAGE)
        step = turn.moves[0]
        moved = session.execute(MoveCombatant(character_id=MAGE, path=turn.path(step.square)))
        assert moved.accepted, moved.rejections
        assert where(session, MAGE) == step.square != start
        assert session.execute(EndTacticalTurn(character_id=MAGE)).accepted

    def test_a_deserter_who_runs_off_the_field_leaves_when_the_encounter_ends(self, ruleset):
        session = deserter_on_grid(ruleset)
        assert session.execute(DeclareTacticalRound()).accepted
        to_turn(session, MAGE)
        way_out = preview_tactical_turn(session, MAGE).exits[0]
        path = preview_tactical_turn(session, MAGE).path(way_out.square)
        gone = session.execute(MoveCombatant(character_id=MAGE, path=path, exit=way_out.exit))
        assert gone.accepted, gone.rejections
        assert departures(gone) == [] and MAGE in members(session), "off the field, and in the party still"

        ended = session.execute(EndEncounter(outcome="departed"))

        assert ended.accepted
        assert departures(ended) == [left(MAGE, "Elara")]
        assert members(session) == [LEAD, THIEF, CLERIC]

    def test_a_save_on_the_grid_keeps_the_deserter_fleeing(self, ruleset):
        session = deserter_on_grid(ruleset)
        loaded = load_game(json.loads(json.dumps(save_game(session))))
        assert session_state(loaded) == session_state(session)
        declaration = TacticalDeclaration(character_id=MAGE, move="fighting_withdrawal")
        refused_free(loaded, DeclareTacticalRound(declarations=(declaration,)), DESERTING)


class TestADoorOnTheGrid:
    def test_a_deserter_opens_no_door(self):
        session = door_session()
        stage(session)
        assert session.execute(SetRetainer(member_id=LEAD, employer_id=THIEF, deserting=True)).accepted
        assert session.execute(DeclareTacticalRound()).accepted
        until_acting(session, LEAD)
        before = save_game(session)
        result = door_action(session, LEAD, "open_door", "east")
        assert [(r.code, dict(r.params)) for r in result.rejections] == [(DESERTING, {"character": LEAD})]
        assert save_game(session) == before


# ---------------------------------------------------------------------- an encounter outside a battle


class TestADeserterInAnEncounter:
    def encounter(self) -> GameSession:
        session = session_in("encounter")
        hire(session)
        assert session.execute(GrantItem(character_id=MAGE, item_id="torch")).accepted
        assert session.execute(GrantItem(character_id=LEAD, item_id="torch")).accepted
        desert(session)
        assert session.mode is SessionMode.ENCOUNTER and MAGE in members(session)
        return session

    @pytest.mark.parametrize(
        "command",
        [
            Parley(character_id=MAGE),
            GiveItems(character_id=MAGE, recipient_id=LEAD, item_ids=("torch",)),
            GiveItems(character_id=LEAD, recipient_id=MAGE, item_ids=("torch",)),
            DropItems(character_id=MAGE, item_ids=("torch",)),
        ],
        ids=["parley", "give", "receive", "drop"],
    )
    def test_a_deserter_carries_out_no_command(self, command):
        refused_free(self.encounter(), command, "session.command.member_deserting")

    def test_the_party_s_commands_are_unaffected(self):
        assert self.encounter().execute(Wait()).accepted
        assert self.encounter().execute(Evade()).accepted

    def test_a_referee_still_rules_on_a_deserter(self):
        session = self.encounter()
        assert session.execute(GrantCoins(character_id=MAGE, coins=Coins(gp=5))).accepted
        assert session.execute(DamageMember(character_id=MAGE, amount=1)).accepted


# ---------------------------------------------------------------------- the departure


class TestTheDeparture:
    @pytest.mark.parametrize("mode", ["town", "exploring"])
    def test_with_no_encounter_open_a_failed_check_is_a_departure(self, mode):
        session = session_in(mode)
        hire(session)

        result = desert(session)

        assert [type(event) for event in result.events] == [
            LoyaltyCheckedEvent,
            RetainerSetEvent,
            ControlChangedEvent,
            MemberRemovedEvent,
        ]
        assert result.events[-1] == left(MAGE, "Elara")
        assert player_copy(result.events[-1]) == result.events[-1]
        assert members(session) == [LEAD, THIEF, CLERIC]
        assert session.party.retainers == []
        assert session.mode.value == mode

    @pytest.mark.parametrize("mode", ["town", "exploring"])
    def test_a_referee_s_ruling_that_a_retainer_deserts_is_a_departure_too(self, mode):
        session = session_in(mode)
        hire(session)
        streams = stream_states(session)

        result = session.execute(SetRetainer(member_id=MAGE, deserting=True))

        assert result.accepted
        assert [type(event) for event in result.events] == [RetainerSetEvent, MemberRemovedEvent]
        assert result.events[-1] == left(MAGE, "Elara")
        assert stream_states(session) == streams, "the ruling rolls nothing"

    def test_the_deserters_leave_in_marching_order(self):
        session = new_session(guard_adventure())
        assert session.execute(ReorderParty(order=(MAGE, LEAD, THIEF, CLERIC))).accepted
        enter(session, "crypt")
        into_guardroom(session)
        hire(session, CLERIC)
        hire(session, MAGE)
        desert(session, CLERIC)
        desert(session, MAGE)

        ended = session.execute(EndEncounter(outcome="departed"))

        assert departures(ended) == [left(MAGE, "Elara"), left(CLERIC, "Wynn")]
        assert members(session) == [LEAD, THIEF]

    def test_the_deserter_takes_everything_they_carry(self):
        session = session_in("exploring")
        hire(session)
        assert session.execute(GrantCoins(character_id=MAGE, coins=Coins(gp=40))).accepted
        potion = granted_magic(session, MAGE, "potion_of_healing")
        assert session.execute(GrantItem(character_id=MAGE, item_id="rope")).accepted
        carried_by_the_rest = [
            (member.id, member.inventory.model_dump(mode="json")) for member in session.party.members[:3]
        ]

        result = desert(session)

        assert not [event for event in result.events if isinstance(event, ItemsGivenEvent)]
        assert departures(result)[0].given_to is None
        assert [
            (member.id, member.inventory.model_dump(mode="json")) for member in session.party.members
        ] == carried_by_the_rest
        assert potion not in json.dumps(save_game(session)["payload"]["party_state"]["party"])

    def test_what_the_session_tracked_about_the_deserter_goes_with_them(self):
        session = session_in("exploring")
        hire(session)
        assert session.execute(SetMemberCondition(character_id=MAGE, condition="blind")).accepted
        session.last_prepared_sleep[MAGE] = 0
        assert session.ledger.active_on(MAGE)

        desert(session)

        assert not [effect for effect in session.ledger.effects if effect.target_ref == MAGE]
        assert MAGE not in session.last_prepared_sleep
        assert MAGE not in session.deprivation
        assert MAGE not in session.death_records


# ---------------------------------------------------------------------- treasure


def gold(session: GameSession, member_id: str, gp: int) -> None:
    assert session.execute(GrantCoins(character_id=member_id, coins=Coins(gp=gp))).accepted


def come_home(session: GameSession) -> int:
    """Travel to town, and return the experience the award gave for treasure, or 0 with no award."""
    result = session.execute(TravelToTown())
    assert result.accepted, result.rejections
    awards = [event for event in result.events if isinstance(event, AdventureXpAwardEvent)]
    return awards[0].treasure_xp if awards else 0


def delving(*, brought_gp: int = 0) -> GameSession:
    """A session in the dungeon whose magic-user is a retainer who brought `brought_gp` from town.

    Nobody else in the stock party has a coin, so the snapshot is the retainer's coin.
    """
    session = new_session()
    hire(session)
    if brought_gp:
        gold(session, MAGE, brought_gp)
    enter(session)
    assert session.treasure_snapshot_cp == brought_gp * 100
    return session


class TestTreasure:
    def test_a_delve_with_no_desertion_earns_for_all_of_it(self):
        session = delving(brought_gp=60)
        gold(session, LEAD, 100)
        gold(session, MAGE, 300)
        assert come_home(session) == 400

    def test_treasure_a_deserter_found_and_took_earns_nothing(self):
        # The retainer brought nothing, so everything they carry off is treasure the party found and lost.
        session = delving()
        gold(session, LEAD, 100)
        gold(session, MAGE, 300)
        session.member(MAGE).inventory.valuables.append(
            ValuableInstance(instance_id="valuable-9001", kind="gem", value_gp=50)
        )

        desert(session)

        assert session.treasure_snapshot_cp == 0, "nothing of the baseline left with them"
        assert session.view(Visibility.REFEREE).treasure_snapshot_cp == 0
        assert come_home(session) == 100, "the fighter's 100 gp came home, and the retainer's 350 gp didn't"

    def test_coin_a_deserter_brought_changes_no_award(self):
        # The retainer carries only what they had when the party went in, so the others' finds earn in full.
        session = delving(brought_gp=1000)
        gold(session, LEAD, 500)

        desert(session)

        assert session.treasure_snapshot_cp == 0, "the 1,000 gp came off the baseline with the retainer"
        assert session.party_valuation_cp() == 50_000
        assert come_home(session) == 500

    def test_the_rest_of_the_delve_earns_as_usual_after_a_desertion(self):
        session = delving(brought_gp=1000)
        gold(session, LEAD, 500)
        desert(session)

        gold(session, THIEF, 800)

        assert come_home(session) == 1300

    def test_a_deserter_with_both_takes_only_their_own_coin_off_the_baseline(self):
        session = delving(brought_gp=60)
        gold(session, LEAD, 100)
        gold(session, MAGE, 350)

        desert(session)

        assert session.treasure_snapshot_cp == 0, "60 gp of the 410 gp was the retainer's before the delve"
        assert come_home(session) == 100

    def test_a_deserter_who_left_their_coin_with_the_party_takes_less_off_the_baseline(self):
        # The retainer gives away 400 gp of the 500 gp they brought, and deserts with 100 gp. The 400 gp the
        # party still has was never found treasure, so it stays in the baseline and earns nothing.
        session = delving(brought_gp=500)
        give = GiveItems(character_id=MAGE, recipient_id=LEAD, coins=Coins(gp=400))
        assert session.execute(give).accepted

        desert(session)

        assert session.treasure_snapshot_cp == 40_000 == session.party_valuation_cp()
        assert come_home(session) == 0

    def test_coin_a_deserter_brought_goes_with_it_when_they_give_it_away(self):
        # Brought value moves first: the retainer's 500 gp go to the thief with what the retainer brought, and the
        # 300 gp the fighter found and handed over are found treasure, which the deserter then takes away.
        session = delving(brought_gp=500)
        gold(session, LEAD, 300)
        assert session.execute(GiveItems(character_id=MAGE, recipient_id=THIEF, coins=Coins(gp=500))).accepted
        assert session.execute(GiveItems(character_id=LEAD, recipient_id=MAGE, coins=Coins(gp=300))).accepted
        assert session.treasure_baselines_cp == {LEAD: 0, THIEF: 50_000, CLERIC: 0, MAGE: 0}

        desert(session)

        assert session.treasure_snapshot_cp == 50_000
        assert come_home(session) == 0

    def test_the_snapshot_never_goes_below_zero(self):
        # The retainer hands the 100 gp they brought to the thief, and what they brought goes with it, so the
        # thief's removal with the 100 gp takes it off the snapshot. The retainer then deserts with 100 gp the party
        # found, having nothing left of what they brought, and the snapshot stays at zero.
        session = delving(brought_gp=100)
        assert session.execute(GiveItems(character_id=MAGE, recipient_id=THIEF, coins=Coins(gp=100))).accepted
        assert session.execute(RemoveMember(character_id=THIEF)).accepted
        assert session.treasure_snapshot_cp == 0
        gold(session, MAGE, 100)

        desert(session)

        assert session.treasure_snapshot_cp == 0
        gold(session, LEAD, 70)
        assert come_home(session) == 70


class TestTheTreasureBaseline:
    def baseline(self, session: GameSession, member_id: str = MAGE) -> int | None:
        return record(session, member_id).treasure_baseline_cp

    def test_a_retainer_in_town_has_none(self):
        session = new_session()
        hire(session)
        gold(session, MAGE, 25)
        assert self.baseline(session) is None
        assert "treasure_baseline_cp" not in RetainerView.model_fields, "it's the session's bookkeeping"

    def test_entering_the_dungeon_records_what_each_retainer_carries(self):
        session = new_session()
        hire(session)
        hire(session, CLERIC)
        gold(session, MAGE, 25)
        session.member(CLERIC).inventory.valuables.append(
            ValuableInstance(instance_id="valuable-9001", kind="gem", value_gp=50)
        )
        gold(session, LEAD, 7)

        enter(session)

        assert (self.baseline(session), self.baseline(session, CLERIC)) == (2_500, 5_000)
        assert session.treasure_snapshot_cp == 8_200

    def test_what_the_retainer_finds_afterwards_doesn_t_change_it(self):
        session = delving(brought_gp=25)
        gold(session, MAGE, 300)
        assert self.baseline(session) == 2_500

    def test_coming_home_clears_it_and_the_next_delve_starts_again(self):
        session = delving(brought_gp=25)
        gold(session, MAGE, 300)
        # No share and a loyalty no check fails, so the settlement before the next delve moves no coin.
        assert session.execute(SetRetainer(member_id=MAGE, loyalty=12, treasure_share_pct=0)).accepted

        come_home(session)

        assert session.treasure_snapshot_cp is None and self.baseline(session) is None
        assert session.execute(SettleRetainers()).accepted
        enter(session)
        assert self.baseline(session) == 32_500

    def test_a_member_made_a_retainer_in_the_dungeon_keeps_what_they_brought(self):
        # Issue #862: the 300 gp they found before becoming a retainer is treasure the party found.
        session = new_session()
        gold(session, MAGE, 25)
        enter(session)
        gold(session, MAGE, 300)

        hire(session)

        assert self.baseline(session) == 2_500 == session.treasure_baselines_cp[MAGE]

    def test_a_member_who_joins_in_the_dungeon_and_is_hired_brings_their_coin_and_takes_it(self):
        # `AddMember` in a dungeon raises the snapshot by the newcomer's coins. Hiring them records the same
        # coins as their baseline, so their desertion takes off the snapshot exactly what their joining put on.
        session = delving()
        assert session.execute(AddMember(character=recruit(gp=40))).accepted
        assert session.treasure_snapshot_cp == 4_000
        hire(session, NEW)
        assert self.baseline(session, NEW) == 4_000
        gold(session, LEAD, 100)

        desert(session, NEW)

        assert session.treasure_snapshot_cp == 0
        assert come_home(session) == 100

    def test_a_save_keeps_it(self):
        session = delving(brought_gp=25)
        document = json.loads(json.dumps(save_game(session)))
        (saved,) = document["payload"]["party_state"]["party"]["retainers"]
        assert saved["treasure_baseline_cp"] == 2_500
        loaded = load_game(document)
        assert record(loaded).treasure_baseline_cp == 2_500
        assert session_state(loaded) == session_state(session)

    def test_a_save_from_before_the_field_existed_gets_one_as_it_loads(self):
        session = delving(brought_gp=25)
        document = json.loads(json.dumps(save_game(session)))
        del document["payload"]["party_state"]["party"]["retainers"][0]["treasure_baseline_cp"]

        loaded = load_game(document)

        assert record(loaded).treasure_baseline_cp == 2_500 == loaded.treasure_baselines_cp[MAGE]

    def test_a_party_with_no_retainers_saves_as_before(self):
        session = new_session()
        enter(session)
        assert "retainers" not in save_game(session)["payload"]["party_state"]["party"]

    def test_a_wage_from_the_retainer_s_purse_lowers_it(self):
        # The pay rules call this when a wage leaves a retainer's purse and the snapshot with it.
        session = delving(brought_gp=25)
        _peril._lower_treasure_baseline(session, MAGE, 1_000)
        assert self.baseline(session) == 1_500
        _peril._lower_treasure_baseline(session, MAGE, 9_999)
        assert self.baseline(session) == 0
        _peril._lower_treasure_baseline(session, LEAD, 100)
        assert session.party.retainer_record(LEAD) is None

    def test_lowering_changes_nothing_with_no_adventure_under_way(self):
        session = new_session()
        hire(session)
        _peril._lower_treasure_baseline(session, MAGE, 100)
        assert self.baseline(session) is None


class TestTreasureUnderImmediateTiming:
    def test_under_immediate_timing_what_was_awarded_at_the_find_stays_awarded(self):
        session = GameSession.new(
            build_party(),
            build_adventure(wandering_chance=0),
            seed=SEED,
            ruleset=Ruleset(xp_award_timing=XpAwardTiming.IMMEDIATE),
        )
        hire(session)
        enter(session)
        session.dungeon_state.piles[_party_location._cell_ref(session)] = DropPile(coins=Coins(gp=400))
        taken = session.execute(TakeTreasure(feature_id="pile"))
        assert taken.accepted and any(event.code == "session.xp.awarded" for event in taken.events)
        # The retainer ends up with all of it, and walks off with it.
        for member_id in (LEAD, THIEF, CLERIC):
            purse = session.member(member_id).inventory.purse
            if purse.value_cp:
                coins = Coins(**purse.model_dump())
                assert session.execute(GiveItems(character_id=member_id, recipient_id=MAGE, coins=coins)).accepted
        xp = [member.xp for member in session.party.members]
        assert all(xp), "every member was paid at the find"

        desert(session)
        home = session.execute(TravelToTown())

        assert MAGE not in members(session) and session.party_valuation_cp() == 0
        assert [member.xp for member in session.party.members] == xp[:3]
        assert not [event for event in home.events if isinstance(event, AdventureXpAwardEvent)]


# ---------------------------------------------------------------------- what the adventure depends on


class TestWhatTheAdventureDependsOn:
    def session(self, *, equip: bool = False) -> GameSession:
        session = session_naming(("door_gate", "brass_key"))
        hire(session)
        grant(session, MAGE, "brass_key", equip=equip)
        assert session.execute(GrantCoins(character_id=MAGE, coins=Coins(gp=9))).accepted
        assert session.execute(GrantItem(character_id=MAGE, item_id="rope")).accepted
        return session

    def test_the_item_passes_to_the_first_member_still_standing(self):
        session = self.session()

        result = desert(session)

        given, removed = result.events[-2:]
        assert isinstance(given, ItemsGivenEvent)
        assert (given.character_id, given.recipient_id, given.item_ids) == (MAGE, LEAD, ("brass_key",))
        assert given.coins == Coins() and given.coins_gp_value == 0
        assert removed == left(MAGE, "Elara"), "`given_to` stays empty, because the rest left with the deserter"
        assert session.member(LEAD).inventory.carried_item("brass_key") is not None
        assert session.member(LEAD).inventory.carried_item("rope") is None
        assert session.member(LEAD).inventory.purse.value_cp == 0

    def test_every_unit_of_it_passes(self):
        session = self.session()
        grant(session, MAGE, "brass_key")
        result = desert(session)
        (given,) = [event for event in result.events if isinstance(event, ItemsGivenEvent)]
        assert given.item_ids == ("brass_key", "brass_key")
        assert session.member(LEAD).inventory.carried_item("brass_key").quantity == 2

    def test_a_magic_item_the_adventure_names_passes_by_its_instance_id(self):
        session = session_naming(("door_gate", "potion_of_healing"))
        hire(session)
        potion = granted_magic(session, MAGE, "potion_of_healing")
        result = desert(session)
        (given,) = [event for event in result.events if isinstance(event, ItemsGivenEvent)]
        assert given.item_ids == (potion,)
        assert session.member(LEAD).inventory.magic_item(potion) is not None

    def test_a_valuable_the_adventure_names_passes(self, monkeypatch):
        # The stock delve places no valuable with an id, so the test names one where the session asks what the
        # adventure depends on. A valuable is matched by the id its author gave it.
        from osrlib.crawl import session as session_module

        monkeypatch.setattr(session_module, "_quest_item_ids", lambda session: {"idol"})
        session = new_session()
        hire(session)
        idol = ValuableInstance(instance_id="valuable-9001", kind="jewellery", value_gp=500, authored_id="idol")
        plain = ValuableInstance(instance_id="valuable-9002", kind="gem", value_gp=10)
        session.member(MAGE).inventory.valuables.extend([idol, plain])

        result = desert(session)

        (given,) = [event for event in result.events if isinstance(event, ItemsGivenEvent)]
        assert given.item_ids == ("valuable-9001",)
        assert [piece.instance_id for piece in session.member(LEAD).inventory.valuables] == ["valuable-9001"]

    def test_a_dead_member_is_passed_over_for_the_first_who_stands(self):
        session = self.session()
        assert session.execute(DamageMember(character_id=LEAD, amount=999)).accepted
        assert MAGE in members(session), "the employer's death is checked, and a default loyalty passed here"
        result = desert(session)
        (given,) = [event for event in result.events if isinstance(event, ItemsGivenEvent)]
        assert given.recipient_id == THIEF

    def test_a_member_who_can_act_is_preferred_to_one_who_can_t(self):
        session = self.session()
        put_to_sleep(session, LEAD)
        result = desert(session)
        (given,) = [event for event in result.events if isinstance(event, ItemsGivenEvent)]
        assert given.recipient_id == THIEF

    def test_when_nobody_else_can_act_the_first_who_stands_has_it(self):
        session = self.session()
        for member_id in (LEAD, THIEF, CLERIC):
            put_to_sleep(session, member_id)
        result = desert(session)
        (given,) = [event for event in result.events if isinstance(event, ItemsGivenEvent)]
        assert given.recipient_id == LEAD

    @pytest.mark.parametrize(
        "reason", [MemberLeaveReason.QUIT, MemberLeaveReason.DISMISSED, MemberLeaveReason.LEFT], ids=str
    )
    def test_every_departure_but_a_referee_s_removal_hands_it_over_in_the_one_removal_path(self, reason):
        # No command reports these reasons yet. The path every departure takes does the hand-over, so the
        # commands that will report them get it from there.
        session = self.session()
        _drop_record(session.party, MAGE)

        events = _remove_one_member(session, session.member(MAGE), None, removed_with=None, reason=reason)

        given, removed = events[-2:]
        assert isinstance(given, ItemsGivenEvent)
        assert (given.recipient_id, given.item_ids) == (LEAD, ("brass_key",))
        assert removed == MemberRemovedEvent(character_id=MAGE, name="Elara", reason=reason, waits_in_town=False)
        assert session.member(LEAD).inventory.carried_item("brass_key") is not None

    def test_with_nobody_else_standing_the_path_hands_nothing_over(self):
        session = self.session()
        for member_id in (LEAD, THIEF, CLERIC):
            assert session.execute(DamageMember(character_id=member_id, amount=999)).accepted
        _drop_record(session.party, MAGE)
        events = _remove_one_member(
            session, session.member(MAGE), None, removed_with=None, reason=MemberLeaveReason.LEFT
        )
        assert [type(event) for event in events] == [MemberRemovedEvent]

    def test_an_item_no_longer_depended_on_leaves_with_the_deserter(self):
        session = new_session()
        hire(session)
        grant(session, MAGE, "rope")
        result = desert(session)
        assert not [event for event in result.events if isinstance(event, ItemsGivenEvent)]


# ---------------------------------------------------------------------- the party's light


class TestThePartysOnlyLight:
    @pytest.mark.parametrize("source", ["torch", "lantern"])
    def test_the_light_leaves_with_the_deserter(self, source):
        session = session_in("exploring")
        hire(session)
        light(session, MAGE, source)
        assert [effect.target_ref for effect in session.ledger.effects if effect.definition.kind == "light"] == [MAGE]

        result = desert(session)

        assert result.events[-2:] == (
            left(MAGE, "Elara"),
            LightEvent(code="exploration.light.left_party", character_id=MAGE, source=source),
        )
        assert not [effect for effect in session.ledger.effects if effect.definition.kind == "light"]
        assert session.mode is SessionMode.EXPLORING, "the party plays on in the dark"

    def test_a_lit_lantern_the_adventure_depends_on_stays_lit_with_the_party(self):
        session = session_naming(("door_gate", "lantern"))
        enter(session)
        hire(session)
        light(session, MAGE, "lantern")

        result = desert(session)

        (given,) = [event for event in result.events if isinstance(event, ItemsGivenEvent)]
        assert given.item_ids == ("lantern",) and given.lit_item_ids == ("lantern",)
        assert not [event for event in result.events if isinstance(event, LightEvent)]
        assert [effect.target_ref for effect in session.ledger.effects if effect.definition.kind == "light"] == [LEAD]


# ---------------------------------------------------------------------- who can't leave


class TestWhoCantLeave:
    def test_the_last_member_standing_stays_and_the_game_goes_on(self):
        session = session_in("exploring")
        hire(session)
        for member_id in (THIEF, CLERIC):
            assert session.execute(DamageMember(character_id=member_id, amount=999)).accepted
        assert session.execute(SetRetainer(member_id=MAGE, loyalty=12)).accepted
        assert session.execute(DamageMember(character_id=LEAD, amount=999)).accepted
        assert session.mode is SessionMode.EXPLORING, "a retainer stands, so the game isn't over"

        result = desert(session)

        assert departures(result) == []
        assert members(session) == [LEAD, THIEF, CLERIC, MAGE]
        assert record(session).deserting is True and record(session).controller_id is None
        assert session.mode is SessionMode.EXPLORING

    def test_the_last_one_standing_leaves_once_another_member_stands(self):
        session = session_in("exploring")
        hire(session)
        for member_id in (THIEF, CLERIC):
            assert session.execute(DamageMember(character_id=member_id, amount=999)).accepted
        assert session.execute(SetRetainer(member_id=MAGE, loyalty=12)).accepted
        assert session.execute(DamageMember(character_id=LEAD, amount=999)).accepted
        desert(session)

        joined = session.execute(AddMember(character=recruit()))

        assert joined.accepted
        assert departures(joined) == [left(MAGE, "Elara")]
        assert members(session) == [LEAD, THIEF, CLERIC, NEW]

    def test_a_deserter_who_dies_before_the_encounter_ends_never_leaves(self):
        session = deserter_in_battle()
        assert session.execute(DamageMember(character_id=MAGE, amount=999)).accepted

        ended = session.execute(EndEncounter(outcome="departed"))
        later = session.execute(GrantCoins(character_id=LEAD, coins=Coins(gp=1)))

        assert ended.accepted and later.accepted
        assert departures(ended) == departures(later) == []
        assert members(session) == [LEAD, THIEF, CLERIC, MAGE]
        assert has_condition(session.member(MAGE), Condition.DEAD)
        assert record(session).deserting is True, "the body stays, as any dead member's does, with its record"

    @pytest.mark.parametrize("condition", ["asleep", "paralysed", "petrified"])
    def test_a_deserter_who_can_t_walk_leaves_when_they_can(self, condition):
        session = deserter_in_battle()
        assert session.execute(SetMemberCondition(character_id=MAGE, condition=condition)).accepted

        ended = session.execute(EndEncounter(outcome="departed"))

        assert ended.accepted and departures(ended) == []
        assert MAGE in members(session) and record(session).deserting is True
        freed = session.execute(ClearMemberCondition(character_id=MAGE, condition=condition))
        assert freed.accepted
        assert any(isinstance(event, ConditionRemovedEvent) for event in freed.events)
        assert freed.events[-1] == left(MAGE, "Elara")
        assert members(session) == [LEAD, THIEF, CLERIC]

    def test_a_deserter_caught_in_a_web_leaves_when_they_are_free(self):
        # In the battle they may only hold, so they don't walk out when it ends either.
        session = deserter_in_battle()
        assert session.execute(SetMemberCondition(character_id=MAGE, condition="entangled")).accepted

        ended = session.execute(EndEncounter(outcome="departed"))

        assert ended.accepted and departures(ended) == []
        assert MAGE in members(session) and record(session).deserting is True
        freed = session.execute(ClearMemberCondition(character_id=MAGE, condition="entangled"))
        assert freed.accepted and freed.events[-1] == left(MAGE, "Elara")

    def test_a_deserter_kept_by_the_referee_before_they_can_walk_stays(self):
        session = deserter_in_battle()
        assert session.execute(SetMemberCondition(character_id=MAGE, condition="asleep")).accepted
        assert session.execute(EndEncounter(outcome="departed")).accepted
        assert session.execute(SetRetainer(member_id=MAGE, deserting=False)).accepted

        freed = session.execute(ClearMemberCondition(character_id=MAGE, condition="asleep"))

        assert freed.accepted and departures(freed) == []
        assert MAGE in members(session)

    def test_a_session_that_has_ended_sees_no_departure(self):
        session = session_in("exploring")
        hire(session)
        session.mode = SessionMode.VICTORY
        result = session.execute(SetRetainer(member_id=MAGE, deserting=True))
        assert result.accepted and departures(result) == []
        assert MAGE in members(session)


# ---------------------------------------------------------------------- an unpaid deserter


def unpaid(session: GameSession, member_id: str = MAGE, owed_cp: int = 250) -> None:
    hire(session, member_id)
    assert session.execute(SetRetainer(member_id=member_id, owed_cp=owed_cp)).accepted


class TestADeserterLeftUnpaid:
    def test_a_deserter_still_owed_pay_costs_the_employer_one_reputation(self):
        session = session_in("exploring")
        unpaid(session)

        result = desert(session)

        lowered = ReputationChangedEvent(character_id=LEAD, reputation=-1, previous_reputation=0)
        assert list(result.events[-2:]) == [left(MAGE, "Elara"), lowered]
        assert player_copy(lowered) == lowered, "the players see their own reputation"
        assert session.hiring.reputation == {LEAD: -1}
        assert [member.reputation for member in session.view(Visibility.PLAYER).party] == [-1, 0, 0]

    def test_a_deserter_who_is_paid_up_costs_nothing(self):
        session = session_in("exploring")
        hire(session)

        result = desert(session)

        assert not any(isinstance(event, ReputationChangedEvent) for event in result.events)
        assert session.hiring.reputation == {}

    def test_the_cost_comes_when_the_deserter_leaves_and_not_when_they_fail(self):
        session = deserter_in_battle()
        assert session.execute(SetRetainer(member_id=MAGE, owed_cp=1)).accepted
        assert session.hiring.reputation == {}

        ended = session.execute(EndEncounter(outcome="departed"))

        assert departures(ended) == [left(MAGE, "Elara")]
        assert ended.events[-1] == ReputationChangedEvent(character_id=LEAD, reputation=-1, previous_reputation=0)

    def test_each_unpaid_deserter_counts_to_a_floor_of_minus_two(self):
        session = session_in("exploring")
        unpaid(session, MAGE)
        unpaid(session, CLERIC)
        unpaid(session, THIEF)
        desert(session, MAGE)
        desert(session, CLERIC)
        assert session.hiring.reputation == {LEAD: -2}
        name = session.member(THIEF).name

        result = desert(session, THIEF)

        assert result.events[-1] == left(THIEF, name), "nothing to lower at the floor"
        assert session.hiring.reputation == {LEAD: -2}

    def test_a_dead_employer_s_reputation_drops_too(self):
        session = session_in("exploring")
        unpaid(session)
        # Loyalty 12 passes the check for the employer's death, so the desertion is the ruling's.
        assert session.execute(SetRetainer(member_id=MAGE, loyalty=12)).accepted
        assert session.execute(DamageMember(character_id=LEAD, amount=999)).accepted
        assert MAGE in members(session) and session.hiring.reputation == {}

        desert(session)

        assert MAGE not in members(session)
        assert session.hiring.reputation == {LEAD: -1}

    def test_a_referee_s_ruling_that_a_retainer_deserts_unpaid_costs_the_same(self):
        session = session_in("town")
        unpaid(session)
        streams = stream_states(session)

        result = session.execute(SetRetainer(member_id=MAGE, deserting=True))

        assert [type(event) for event in result.events] == [
            RetainerSetEvent,
            MemberRemovedEvent,
            ReputationChangedEvent,
        ]
        assert session.hiring.reputation == {LEAD: -1}
        assert stream_states(session) == streams

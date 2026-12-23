"""Tests for whether a player may send a command, and for a table with no referee.

The contract these tests state:

- `GameSession.command_permission` answers for every command: the members `ordered_members` returns, who controls each,
  and a reason code when no player may send it. It draws nothing and changes nothing. It says nothing about the mode
  or about whether the session would accept the command.
- `MemberView.ordered_by` gives the same rule for each member the players see.
- `Ruleset.referee` at `"absent"` gives the players the orders of every member. It's enough alone, it survives a save,
  and it changes no draw.
- A companion whose controller stops being a player character in the party passes to the first living player character,
  or to the referee when the ruleset gives companions to the referee.
- The party spends no goods of a member the referee controls: a sale orders the members who carry the valuables, and a
  spike never comes from the referee's member.
"""

import json

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from companion_fixtures import CLERIC, FIRST_JOINED, GUIDE, LEAD, MAGE, PLAYER_RUN, THIEF, people_session
from crawl_fixtures import build_adventure, build_party
from osrlib.core.events import Visibility
from osrlib.core.items import ValuableInstance
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.commands import (
    ALL_COMMAND_CLASSES,
    AddMember,
    ApplyHazard,
    Approach,
    BattleDeclaration,
    CommandKind,
    CommandPermission,
    DamageMember,
    DeclareTacticalRound,
    DropItems,
    EndTacticalTurn,
    EngageBattle,
    Evade,
    GrantCoins,
    GrantControl,
    GrantItem,
    JoinParty,
    LiftModifier,
    MakePlayerCharacter,
    MoveCombatant,
    MoveParty,
    OrderedMember,
    PartWays,
    PurchaseHealing,
    RemoveMember,
    ReorderParty,
    ResolveBattleRound,
    RevokeControl,
    Search,
    SellTreasure,
    SetMemberCondition,
    SetRetainer,
    TacticalAction,
    TacticalDeclaration,
    TakeControl,
    TakeItems,
    TakeTacticalAction,
    UseFeature,
    WedgeDoor,
)
from osrlib.crawl.dungeon import Direction, TrapEffect
from osrlib.crawl.events import ControlChangedEvent, MemberAddedEvent, RetainerSetEvent, player_copy
from osrlib.crawl.party import CompanionRecord, LoyaltyCheckCause, MemberKind
from osrlib.crawl.session import GameSession
from osrlib.crawl.tactical import preview_tactical_turn
from osrlib.crawl.views import CompanionView, MemberView
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game, session_state
from test_add_member import SEED, frozen_state, new_session, session_in, stream_states
from test_battle import battle_session, hold_all
from test_command_kinds import ids_at
from test_crawl_properties import RECRUIT_SHAPES, command_strategy, recruit
from test_desertion import desert, deserter_in_battle, deserter_on_grid, hire, retreat, round_with, to_turn
from test_member_control import ALL_MODES, assert_free, assert_refused, round_is_open, with_member_ids
from test_party_records import party_with, retainer
from test_pursuit_doors import at_the_door, meet
from test_tactical_battle import ALL_RULESETS, RULESET_IDS, acting, where

NO_REFEREE = Ruleset(referee="absent")


def codes(permission) -> list[str]:
    return [rejection.code for rejection in permission.rejections]


def joined(ruleset: Ruleset | None = None, **kwargs) -> GameSession:
    """A session in town whose stock party the guide has joined."""
    session = people_session(ruleset=ruleset, **kwargs)
    assert session.execute(JoinParty(character_ref="guide")).accepted
    return session


def records(retainers=(), companions=(), ruleset: Ruleset | None = None) -> GameSession:
    """A session in town whose stock party starts with the given records."""
    return GameSession.new(
        party_with(retainers, companions), build_adventure(wandering_chance=0), seed=SEED, ruleset=ruleset or Ruleset()
    )


def give_valuable(session: GameSession, member_id: str, instance_id: str) -> str:
    session.party.member(member_id).inventory.valuables.append(
        ValuableInstance(instance_id=instance_id, kind="gem", value_gp=50, weight_coins=1)
    )
    return instance_id


def control_changes(events) -> list[tuple[str, str | None, str | None]]:
    return [
        (event.character_id, event.previous_controller_id, event.controller_id)
        for event in events
        if isinstance(event, ControlChangedEvent)
    ]


# ---------------------------------------------------------------------- the permission


class TestThePermission:
    def test_a_player_character_s_order_is_allowed_with_their_own_id(self):
        permission = new_session().command_permission(Search(character_id=THIEF, kind="secret_doors"))
        assert permission.allowed
        assert permission.members == (OrderedMember(member_id=THIEF, controller_id=THIEF),)
        assert permission.rejections == ()

    def test_a_retainer_s_and_a_companion_s_order_names_their_controller(self):
        session = records([retainer(MAGE, LEAD)], [CompanionRecord(member_id=CLERIC, controller_id=THIEF)])
        for member_id, controller_id in ((MAGE, LEAD), (CLERIC, THIEF)):
            permission = session.command_permission(Search(character_id=member_id, kind="secret_doors"))
            assert permission.allowed
            assert permission.members == (OrderedMember(member_id=member_id, controller_id=controller_id),)

    def test_a_party_command_is_allowed_and_orders_nobody(self):
        permission = new_session().command_permission(MoveParty(direction=Direction.EAST))
        assert (permission.allowed, permission.members) == (True, ())

    def test_a_referee_command_is_refused(self):
        permission = new_session().command_permission(RemoveMember(character_id=MAGE))
        assert not permission.allowed
        assert permission.members == ()
        assert codes(permission) == ["session.command.referee_only"]
        assert permission.rejections[0].params == {"command_type": "remove_member"}

    def test_the_referee_s_retainer_and_companion_are_refused(self):
        session = records([retainer(MAGE, LEAD, controller_id=None)], [CompanionRecord(member_id=CLERIC)])
        for member_id in (MAGE, CLERIC):
            permission = session.command_permission(Search(character_id=member_id, kind="secret_doors"))
            assert not permission.allowed
            assert permission.members == (OrderedMember(member_id=member_id, controller_id=None),)
            assert codes(permission) == ["party.control.referee_controls"]
            assert permission.rejections[0].params == {"character": member_id}

    def test_a_deserter_is_refused_with_a_code_of_their_own(self):
        session = battle_session(engage=False)
        hire(session)
        desert(session)
        permission = session.command_permission(DropItems(character_id=MAGE, item_ids=("torch",)))
        assert not permission.allowed
        assert codes(permission) == ["party.control.deserting"]
        assert permission.rejections[0].params == {"character": MAGE}

    def test_a_retainer_the_referee_rules_a_deserter_keeps_their_controller(self):
        # SetRetainer changes no controller, so the employer's player still gives the only order left: to flee.
        session = battle_session(engage=False)
        hire(session)
        assert session.execute(SetRetainer(member_id=MAGE, deserting=True)).accepted
        permission = session.command_permission(DropItems(character_id=MAGE, item_ids=("torch",)))
        assert permission.allowed
        assert permission.members == (OrderedMember(member_id=MAGE, controller_id=LEAD),)

    def test_a_feature_is_worked_by_the_member_named_or_by_the_party(self):
        session = records([retainer(MAGE, LEAD, controller_id=None)], [CompanionRecord(member_id=CLERIC)])
        together = session.command_permission(UseFeature(feature_id="lever"))
        assert (together.allowed, together.members) == (True, ())

        # A server compares each controller with the seat that sent the command, and refuses a seat that isn't one.
        named = session.command_permission(UseFeature(feature_id="lever", character_id=THIEF))
        assert named.allowed
        assert named.members == (OrderedMember(member_id=THIEF, controller_id=THIEF),)
        assert LEAD not in {member.controller_id for member in named.members}

        for member_id in (MAGE, CLERIC):
            refused = session.command_permission(UseFeature(feature_id="lever", character_id=member_id))
            assert not refused.allowed
            assert codes(refused) == ["party.control.referee_controls"]

    def test_a_feature_worked_by_a_deserter_is_refused(self):
        session = battle_session(engage=False)
        hire(session)
        desert(session)
        permission = session.command_permission(UseFeature(feature_id="lever", character_id=MAGE))
        assert codes(permission) == ["party.control.deserting"]
        assert session.command_permission(UseFeature(feature_id="lever")).allowed

    @pytest.mark.parametrize(
        "command",
        [
            ApplyHazard(character_ids=(LEAD,), effect=TrapEffect(damage_dice="1d6")),
            LiftModifier(character_ids=(LEAD,), modifier_id="idol_curse"),
        ],
        ids=lambda command: command.command_type,
    )
    def test_the_hazard_commands_are_the_referee_s_and_order_nobody(self, command):
        permission = new_session().command_permission(command)
        assert (permission.allowed, permission.members) == (False, ())
        assert codes(permission) == ["session.command.referee_only"]

    def test_each_refused_member_gets_a_rejection(self):
        session = records(companions=[CompanionRecord(member_id=MAGE), CompanionRecord(member_id=CLERIC)])
        items = tuple(
            give_valuable(session, member_id, f"valuable-90{number}")
            for number, member_id in enumerate((MAGE, LEAD, CLERIC))
        )
        permission = session.command_permission(SellTreasure(item_ids=items))
        assert [member.member_id for member in permission.members] == [LEAD, CLERIC, MAGE]
        assert [rejection.params["character"] for rejection in permission.rejections] == [CLERIC, MAGE]

    def test_it_doesn_t_judge_the_mode_or_the_rest_of_the_command(self):
        session = new_session()
        search = Search(character_id=THIEF, kind="secret_doors")
        assert session.command_permission(search).allowed
        assert not session.execute(search).accepted, "precondition: nobody searches in town"

    def test_something_that_is_no_command_is_refused(self):
        with pytest.raises(ValueError):
            new_session().command_permission(retreat())  # type: ignore[arg-type]

    @pytest.mark.parametrize("ruleset", [Ruleset(), NO_REFEREE], ids=["referee", "no_referee"])
    @pytest.mark.parametrize("command_class", ALL_COMMAND_CLASSES, ids=lambda cls: cls.__name__)
    def test_only_the_kind_refuses_a_party_of_player_characters(self, command_class, ruleset):
        permission = records(ruleset=ruleset).command_permission(with_member_ids(command_class))
        assert permission.allowed == (command_class.command_kind is CommandKind.PLAY)

    @pytest.mark.parametrize("ruleset", [Ruleset(), NO_REFEREE], ids=["referee", "no_referee"])
    @pytest.mark.parametrize("command", [PartWays(), Approach()], ids=lambda c: c.command_type)
    def test_leaving_and_approaching_monsters_are_the_party_s_decisions(self, command, ruleset):
        session = mixed_party_in("encounter", ruleset, deserting=False)
        allowed = CommandPermission(allowed=True, members=(), rejections=())
        assert session.command_permission(command) == allowed

        for member_id in (LEAD, THIEF):
            assert session.execute(DamageMember(character_id=member_id, amount=99)).accepted
        living = [member.id for member in session.party.living_members()]
        assert living == [CLERIC, MAGE], "precondition: only a companion and a retainer live"
        assert session.command_permission(command) == allowed

    @pytest.mark.parametrize("mode", ALL_MODES)
    def test_it_answers_in_every_mode_without_changing_the_session(self, mode):
        session = session_in(mode)
        state, streams = frozen_state(session), stream_states(session)
        for command_class in ALL_COMMAND_CLASSES:
            session.command_permission(with_member_ids(command_class))
        assert frozen_state(session) == state
        assert stream_states(session) == streams


CLOSES_THE_ROUND = {
    ("resolve_battle_round", "declarations[].character_id"),
    ("declare_tactical_round", "declarations[].character_id"),
    ("end_tactical_turn", "character_id"),
}
"""The only fields of a command's JSON in which a player may name a deserter the referee controls."""


def may_name_the_deserter(command) -> bool:
    """Whether every field of the command that orders the magic-user is one of `CLOSES_THE_ROUND`."""
    document = command.model_dump(mode="json")
    fields = {
        (document["command_type"], path)
        for path in type(command).command_order_fields
        if MAGE in ids_at(document, path)
    }
    return bool(fields) and fields <= CLOSES_THE_ROUND


ROUNDS_WITH_TRADES = st.builds(
    ResolveBattleRound,
    declarations=st.lists(
        st.builds(
            BattleDeclaration,
            character_id=st.sampled_from((LEAD, THIEF, CLERIC, MAGE)),
            action=st.just("move"),
            move=st.sampled_from(("fighting_withdrawal", "retreat")),
            replacement_id=st.sampled_from((None, LEAD, THIEF, CLERIC, MAGE)),
        ),
        max_size=4,
    ).map(tuple),
)
"""Rounds in which members name each other as replacements, which `command_strategy` seldom draws."""


PARTY_DECISIONS = st.one_of(
    st.just(PartWays()),
    st.just(Approach()),
    st.builds(
        UseFeature,
        feature_id=st.sampled_from(("lever", "nobody")),
        use_id=st.sampled_from((None, "pull", CLERIC, MAGE)),
    ),
)
"""Decisions of the whole party, with a member's id among the `use_id` values, which must not make them an order."""


def mixed_party_in(mode: str, ruleset: Ruleset, *, deserting: bool) -> GameSession:
    """A session in `mode` whose magic-user is a retainer and whose cleric is a companion, neither under a player's
    control when the table has a referee."""
    controller_id = LEAD if ruleset.referee == "absent" else None
    session = session_in(mode)
    session.ruleset = ruleset
    session.party.retainers = [
        retainer(MAGE, LEAD, controller_id=controller_id).model_copy(update={"deserting": deserting})
    ]
    session.party.companions = [CompanionRecord(member_id=CLERIC, controller_id=controller_id)]
    return session


@pytest.mark.parametrize("deserting", [False, True], ids=["in_service", "deserting"])
@pytest.mark.parametrize("ruleset", [Ruleset(), NO_REFEREE], ids=["referee", "no_referee"])
@pytest.mark.parametrize("mode", ["town", "exploring", "encounter", "battle"])
@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(command=st.one_of(command_strategy(include_pending=True), ROUNDS_WITH_TRADES, PARTY_DECISIONS))
def test_the_permission_agrees_with_ordered_members_and_the_view(mode, ruleset, deserting, command):
    session = mixed_party_in(mode, ruleset, deserting=deserting)
    state = frozen_state(session)

    permission = session.command_permission(command)

    assert frozen_state(session) == state
    assert tuple(member.member_id for member in permission.members) == session.ordered_members(command)
    for member in permission.members:
        assert member.controller_id == session.party.controller_of(member.member_id)
    view = session.view(Visibility.PLAYER)
    ordered_by = {member.id: member.ordered_by for member in (*view.party, *view.companions)}
    refused = [
        member.member_id
        for member in permission.members
        if ordered_by[member.member_id] is None
        and not (deserting and member.member_id == MAGE and may_name_the_deserter(command))
    ]
    kind = type(command).command_kind
    assert [r.params["character"] for r in permission.rejections if "character" in r.params] == refused
    assert permission.allowed == (kind is CommandKind.PLAY and not refused)


# ---------------------------------------------------------------------- a deserter in a battle


class TestADeserterInABattle:
    """In a battle, any player may send what the round needs from a deserter to close, and the referee the rest."""

    def test_an_abstract_round_with_the_deserter_s_own_entry_is_allowed_and_resolves(self):
        session = deserter_in_battle()
        round_ = ResolveBattleRound(declarations=round_with(session, retreat()))

        permission = session.command_permission(round_)

        assert permission.allowed
        assert OrderedMember(member_id=MAGE, controller_id=None) in permission.members
        assert session.execute(round_).accepted

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_tactical_round_closes_with_only_what_players_may_send(self, ruleset):
        session = deserter_on_grid(ruleset)
        start = where(session, MAGE)

        def send(command):
            permission = session.command_permission(command)
            assert permission.allowed, permission.rejections
            result = session.execute(command)
            assert result.accepted, result.rejections
            return permission

        guard = TacticalDeclaration(character_id=MAGE, gaze_defense="avert_eyes")
        opened = send(DeclareTacticalRound(declarations=(guard,)))
        assert opened.members == (OrderedMember(member_id=MAGE, controller_id=None),)
        ended = []
        while round_is_open(session):
            assert len(ended) < 8, "the round stays open"
            ended.append(acting(session)[0])
            send(EndTacticalTurn(character_id=ended[-1]))

        assert MAGE in ended, "precondition: the deserter had a turn to end"
        assert where(session, MAGE) == start

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_player_may_not_move_a_deserter_and_the_referee_can(self, ruleset):
        session = deserter_on_grid(ruleset)
        assert session.execute(DeclareTacticalRound()).accepted
        to_turn(session, MAGE)
        turn = preview_tactical_turn(session, MAGE)
        move = MoveCombatant(character_id=MAGE, path=turn.path(turn.moves[0].square))

        permission = session.command_permission(move)

        assert codes(permission) == ["party.control.deserting"]
        assert permission.members == (OrderedMember(member_id=MAGE, controller_id=None),)
        assert session.execute(move).accepted, "the session can't tell who sent it"

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_with_no_referee_the_employer_s_player_moves_the_deserter(self, ruleset):
        absent = ruleset.model_copy(update={"referee": "absent", "companion_control": "player"})
        session = deserter_on_grid(absent)
        assert session.execute(DeclareTacticalRound()).accepted
        to_turn(session, MAGE)
        turn = preview_tactical_turn(session, MAGE)
        permission = session.command_permission(MoveCombatant(character_id=MAGE, path=turn.path(turn.moves[0].square)))
        assert permission.allowed
        assert permission.members == (OrderedMember(member_id=MAGE, controller_id=LEAD),)

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_every_turn_at_once_is_allowed_with_a_deserter_among_them(self, ruleset):
        session = deserter_on_grid(ruleset)
        assert session.execute(DeclareTacticalRound()).accepted
        to_turn(session, MAGE)
        permission = session.command_permission(EndTacticalTurn())
        assert permission.allowed
        assert OrderedMember(member_id=MAGE, controller_id=None) in permission.members

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_an_action_on_the_grid_is_refused_by_both(self, ruleset):
        session = deserter_on_grid(ruleset)
        assert session.execute(DeclareTacticalRound()).accepted
        to_turn(session, MAGE)
        hold = TakeTacticalAction(action=TacticalAction(character_id=MAGE, action="hold"))
        assert codes(session.command_permission(hold)) == ["party.control.deserting"]
        assert not session.execute(hold).accepted

    def test_a_companion_the_referee_controls_gets_no_such_exception(self):
        session = mixed_party_in("battle", Ruleset(), deserting=False)
        for member_id in (MAGE, CLERIC):
            permission = session.command_permission(ResolveBattleRound(declarations=(retreat(member_id),)))
            assert codes(permission) == ["party.control.referee_controls"]


class TestATradeOrdersTheReplacement:
    """A member who falls back alone can name another to trade places with, and the trade outlasts the battle."""

    def withdrawal(self, replacement_id: str) -> BattleDeclaration:
        return BattleDeclaration(
            character_id=LEAD, action="move", move="fighting_withdrawal", replacement_id=replacement_id
        )

    def test_one_player_s_part_of_a_round_lists_another_player_s_member(self):
        session = battle_session(distance=5)
        part = ResolveBattleRound(declarations=(self.withdrawal(MAGE),))

        permission = session.command_permission(part)

        assert permission.members == (
            OrderedMember(member_id=LEAD, controller_id=LEAD),
            OrderedMember(member_id=MAGE, controller_id=MAGE),
        ), "a server that seats the lead's player sees the magic-user's player has to agree"
        whole = ResolveBattleRound(declarations=hold_all(session, except_ids=(LEAD,), extra=part.declarations))
        assert session.execute(whole).accepted
        assert [member.id for member in session.party.members] == [MAGE, THIEF, CLERIC, LEAD]

    def test_a_member_the_referee_controls_is_refused(self):
        session = mixed_party_in("battle", Ruleset(), deserting=False)
        permission = session.command_permission(ResolveBattleRound(declarations=(self.withdrawal(CLERIC),)))
        assert codes(permission) == ["party.control.referee_controls"]
        assert permission.rejections[0].params == {"character": CLERIC}

    @pytest.mark.parametrize("whole", [False, True], ids=["one_player_s_part", "the_whole_round"])
    def test_a_deserter_the_referee_controls_is_refused_as_a_replacement(self, whole):
        # A deserter who can't move holds, so the session accepts the trade and puts them in the front rank.
        session = deserter_in_battle(distance=5)
        assert session.execute(SetMemberCondition(character_id=MAGE, condition="entangled")).accepted
        trade = self.withdrawal(MAGE)
        complete = hold_all(session, except_ids=(LEAD,), extra=(trade,))
        round_ = ResolveBattleRound(declarations=complete if whole else (trade,))

        permission = session.command_permission(round_)

        assert OrderedMember(member_id=MAGE, controller_id=None) in permission.members
        assert codes(permission) == ["party.control.deserting"]
        assert permission.rejections[0].params == {"character": MAGE}
        assert session.preview(ResolveBattleRound(declarations=complete)) == (), "precondition: the session accepts it"

    def test_with_no_referee_a_deserter_s_trade_is_the_employer_s_to_agree_to(self):
        session = deserter_in_battle(distance=5, ruleset=NO_REFEREE)
        permission = session.command_permission(ResolveBattleRound(declarations=(self.withdrawal(MAGE),)))
        assert permission.allowed
        assert permission.members[1] == OrderedMember(member_id=MAGE, controller_id=LEAD)


# ---------------------------------------------------------------------- the view


class TestTheViewSaysWhoMayOrderEachMember:
    def ordered_by(self, session: GameSession) -> dict[str, str | None]:
        view = session.view(Visibility.PLAYER)
        assert {member.id for member in (*view.party, *view.companions)} == set(view.marching_order)
        return {member.id: member.ordered_by for member in (*view.party, *view.companions)}

    def test_each_kind_of_member(self):
        session = records([retainer(MAGE, LEAD)], [CompanionRecord(member_id=CLERIC, controller_id=THIEF)])
        assert self.ordered_by(session) == {LEAD: LEAD, THIEF: THIEF, CLERIC: THIEF, MAGE: LEAD}

    def test_the_referee_s_members_have_nobody(self):
        session = records([retainer(MAGE, LEAD, controller_id=None)], [CompanionRecord(member_id=CLERIC)])
        assert self.ordered_by(session) == {LEAD: LEAD, THIEF: THIEF, CLERIC: None, MAGE: None}
        assert isinstance(session.view(Visibility.PLAYER).companions[0], CompanionView)

    @pytest.mark.parametrize(("ruleset", "expected"), [(Ruleset(), None), (NO_REFEREE, LEAD)])
    def test_a_deserter(self, ruleset, expected):
        session = battle_session(engage=False, ruleset=ruleset)
        hire(session)
        desert(session)
        assert self.ordered_by(session)[MAGE] == expected

    def test_a_companion_with_no_referee(self):
        session = records(companions=[CompanionRecord(member_id=CLERIC)], ruleset=NO_REFEREE)
        assert self.ordered_by(session) == {LEAD: LEAD, THIEF: THIEF, CLERIC: LEAD, MAGE: MAGE}

    def test_a_view_from_before_the_field_validates_with_none(self):
        document = new_session().view(Visibility.PLAYER).party[0].model_dump(mode="json")
        del document["ordered_by"]
        assert MemberView.model_validate(document).ordered_by is None


# ---------------------------------------------------------------------- the ruleset field


class TestTheRulesetField:
    def test_the_default_has_a_referee(self):
        assert (Ruleset().referee, Ruleset().companion_control) == ("present", "referee")

    def test_absent_alone_gives_the_companions_to_the_players(self):
        for ruleset in (
            Ruleset(referee="absent"),
            Ruleset.model_validate({"referee": "absent"}),
            Ruleset.model_validate_json('{"referee": "absent"}'),
        ):
            assert (ruleset.referee, ruleset.companion_control) == ("absent", "player")

    def test_the_two_that_contradict_each_other_are_refused(self):
        with pytest.raises(ValidationError, match="needs a referee"):
            Ruleset(referee="absent", companion_control="referee")
        with pytest.raises(ValidationError, match="needs a referee"):
            Ruleset().model_copy(update={"referee": "absent"})
        assert PLAYER_RUN.model_copy(update={"referee": "absent"}) == NO_REFEREE

    def test_the_dump_loads_as_the_same_ruleset(self):
        assert Ruleset.model_validate(NO_REFEREE.model_dump()) == NO_REFEREE
        assert Ruleset.model_validate_json(NO_REFEREE.model_dump_json()) == NO_REFEREE
        assert Ruleset.model_validate(NO_REFEREE.model_dump(exclude_unset=True)) == NO_REFEREE
        assert Ruleset.model_validate(NO_REFEREE.model_dump(exclude_defaults=True)) == NO_REFEREE

    @pytest.mark.filterwarnings("ignore::pydantic.warnings.PydanticDeprecatedSince20")
    @pytest.mark.parametrize(
        "build",
        [lambda: Ruleset().copy(update={"referee": "absent"}), lambda: Ruleset.model_construct(referee="absent")],
        ids=["copy", "model_construct"],
    )
    def test_a_session_refuses_the_pair_when_pydantic_skipped_the_check(self, build):
        # Its save wouldn't load.
        ruleset = build()
        assert (ruleset.referee, ruleset.companion_control) == ("absent", "referee"), "precondition"
        party = build_party()
        before = party.model_dump(mode="json")
        with pytest.raises(ValueError, match="needs a referee"):
            GameSession.new(party, build_adventure(wandering_chance=0), seed=SEED, ruleset=ruleset)
        assert party.model_dump(mode="json") == before
        assert all(member.id is None for member in party.members)

    def test_a_save_round_trips(self):
        session = joined(NO_REFEREE)
        loaded = load_game(json.loads(json.dumps(save_game(session))))
        assert loaded.ruleset == NO_REFEREE
        assert session_state(loaded) == session_state(session)


# ---------------------------------------------------------------------- a table with no referee


class TestNoReferee:
    def test_a_companion_joins_under_the_first_living_player_character(self):
        session = people_session(ruleset=NO_REFEREE)
        assert session.execute(DamageMember(character_id=LEAD, amount=99)).accepted
        assert session.execute(JoinParty(character_ref="guide")).accepted
        assert session.party.controller_of(FIRST_JOINED) == THIEF

    def test_appears_as_has_no_effect(self):
        assert GUIDE.appears_as == "fighter", "precondition: the guide poses as another class"
        session = people_session(ruleset=NO_REFEREE)
        result = session.execute(JoinParty(character_ref="guide"))
        (event,) = [event for event in result.events if isinstance(event, MemberAddedEvent)]
        assert event.shown_class_id is None
        view = session.view(Visibility.PLAYER)
        assert view.companions == ()
        assert {member.id: member.class_id for member in view.party}[FIRST_JOINED] == "thief"

    def test_starting_records_with_no_controller_get_one(self):
        session = records(
            [retainer(MAGE, THIEF, controller_id=None)], [CompanionRecord(member_id=CLERIC)], ruleset=NO_REFEREE
        )
        assert session.party.controller_of(MAGE) == THIEF
        assert session.party.controller_of(CLERIC) == LEAD
        assert session.event_log == []

    def test_revoking_control_gives_a_companion_back_to_the_first_player_character(self):
        session = joined(NO_REFEREE)
        assert session.execute(GrantControl(member_id=FIRST_JOINED, character_id=CLERIC)).accepted
        revoke = RevokeControl(member_id=FIRST_JOINED)
        assert control_changes(assert_free(session, revoke)) == [(FIRST_JOINED, CLERIC, LEAD)]
        assert_refused(session, revoke, "party.control.unchanged", character=FIRST_JOINED)

    def test_revoking_control_leaves_a_retainer_with_their_employer(self):
        session = records([retainer(MAGE, THIEF)], ruleset=NO_REFEREE)
        assert_refused(session, RevokeControl(member_id=MAGE), "party.control.unchanged", character=MAGE)

    def test_a_deserter_keeps_their_employer_s_orders_until_they_leave(self):
        session = battle_session(engage=False, ruleset=NO_REFEREE)
        hire(session)
        assert session.execute(EngageBattle()).accepted
        result = desert(session)

        assert control_changes(result.events) == []
        (terms,) = [event for event in result.events if isinstance(event, RetainerSetEvent)]
        assert terms.deserting
        assert terms.cause is LoyaltyCheckCause.RULING
        assert player_copy(terms) == terms, "the players learn why from this event, because no orders change hands"
        assert format_message(terms).endswith("They mean to leave: the danger is too great.")
        assert session.party.controller_of(MAGE) == LEAD
        permission = session.command_permission(ResolveBattleRound(declarations=round_with(session, retreat())))
        assert permission.allowed
        assert OrderedMember(member_id=MAGE, controller_id=LEAD) in permission.members
        assert session.command_permission(DropItems(character_id=MAGE, item_ids=("torch",))).allowed

    def test_the_rules_of_desertion_and_the_draws_are_the_same(self):
        def played(ruleset: Ruleset) -> GameSession:
            session = battle_session(engage=False, ruleset=ruleset)
            hire(session)
            assert session.execute(EngageBattle()).accepted
            desert(session)
            hold = ResolveBattleRound(
                declarations=round_with(session, retreat().model_copy(update={"action": "hold", "move": None}))
            )
            result = session.execute(hold)
            assert [rejection.code for rejection in result.rejections] == ["battle.declaration.member_deserting"]
            assert session.execute(ResolveBattleRound(declarations=round_with(session, retreat()))).accepted
            return session

        assert stream_states(played(NO_REFEREE)) == stream_states(played(Ruleset()))

    def test_a_deserter_leaves_when_no_encounter_is_open(self):
        session = records([retainer(MAGE, LEAD)], ruleset=NO_REFEREE)
        desert(session)
        assert MAGE not in [member.id for member in session.party.members]

    def test_a_companion_with_no_player_character_left_waits_for_the_next_one(self):
        session = joined(NO_REFEREE)
        for member_id in (THIEF, CLERIC, MAGE, LEAD):
            assert session.execute(RemoveMember(character_id=member_id)).accepted
        assert session.party.controller_of(FIRST_JOINED) is None
        assert session.view(Visibility.PLAYER).party[0].ordered_by is None
        order = DropItems(character_id=FIRST_JOINED, item_ids=("rope",))
        assert session.command_permission(order).allowed, (
            "a player decides, though the party has no character of theirs"
        )

        result = session.execute(AddMember(character=recruit(RECRUIT_SHAPES[0])))

        assert result.accepted, result.rejections
        (newcomer,) = [member.id for member in session.party.members if member.id != FIRST_JOINED]
        assert control_changes(result.events) == [(FIRST_JOINED, None, newcomer)]
        assert session.party.controller_of(FIRST_JOINED) == newcomer

    def several_waiting(self) -> tuple[GameSession, list[str]]:
        """A session whose party is three companions with no player character to go to."""
        session = joined(NO_REFEREE)
        for character_ref in ("prisoner", "ward"):
            assert session.execute(JoinParty(character_ref=character_ref)).accepted
        for member_id in (THIEF, CLERIC, MAGE, LEAD):
            assert session.execute(RemoveMember(character_id=member_id)).accepted
        waiting = [member.id for member in session.party.members]
        assert len(waiting) == 3
        assert {session.party.controller_of(member_id) for member_id in waiting} == {None}
        return session, waiting

    def test_several_waiting_companions_all_go_to_the_newcomer_in_marching_order(self):
        session, waiting = self.several_waiting()
        assert session.execute(ReorderParty(order=tuple(reversed(waiting)))).accepted

        result = session.execute(AddMember(character=recruit(RECRUIT_SHAPES[0])))

        newcomer = session.party.members[-1].id
        assert control_changes(result.events) == [(member_id, None, newcomer) for member_id in reversed(waiting)]
        assert {session.party.controller_of(member_id) for member_id in waiting} == {newcomer}

    def test_several_waiting_companions_go_to_one_of_them_who_becomes_a_player_character(self):
        session, waiting = self.several_waiting()
        promoted, *others = waiting

        result = session.execute(MakePlayerCharacter(member_id=promoted))

        assert control_changes(result.events) == [
            (promoted, None, promoted),
            *((member_id, None, promoted) for member_id in others),
        ]

    def test_several_waiting_companions_survive_a_save(self):
        session, waiting = self.several_waiting()
        loaded = load_game(json.loads(json.dumps(save_game(session))))
        assert session_state(loaded) == session_state(session)
        assert {loaded.party.controller_of(member_id) for member_id in waiting} == {None}

    def test_the_session_still_accepts_every_referee_command(self):
        session = joined(NO_REFEREE)
        command = GrantItem(character_id=LEAD, item_id="torch")
        assert not session.command_permission(command).allowed
        assert session.execute(command).accepted


# ---------------------------------------------------------------------- a companion whose controller goes


def companion_changes(result) -> list[tuple[str, str | None, str | None]]:
    """The changes of control the command made to the companion, apart from those of a member it makes a retainer."""
    assert result.accepted, result.rejections
    return [change for change in control_changes(result.events) if change[0] == FIRST_JOINED]


class TestACompanionPassesOn:
    """Issue 894: a companion went to the referee when their controller left, whatever the ruleset said."""

    @pytest.mark.parametrize("ruleset", [PLAYER_RUN, NO_REFEREE], ids=["player", "no_referee"])
    @pytest.mark.parametrize(
        "command",
        [RemoveMember(character_id=LEAD), SetRetainer(member_id=LEAD, employer_id=CLERIC)],
        ids=lambda c: c.command_type,
    )
    def test_to_the_first_living_player_character(self, ruleset, command):
        session = joined(ruleset)
        assert session.party.controller_of(FIRST_JOINED) == LEAD, "precondition"
        assert session.execute(DamageMember(character_id=THIEF, amount=99)).accepted
        assert companion_changes(session.execute(command)) == [(FIRST_JOINED, LEAD, CLERIC)]
        assert session.party.controller_of(FIRST_JOINED) == CLERIC

    @pytest.mark.parametrize(
        "command",
        [RemoveMember(character_id=THIEF), SetRetainer(member_id=THIEF, employer_id=LEAD)],
        ids=lambda c: c.command_type,
    )
    def test_to_the_referee_when_the_ruleset_gives_companions_to_the_referee(self, command):
        session = joined()
        assert session.execute(GrantControl(member_id=FIRST_JOINED, character_id=THIEF)).accepted
        assert companion_changes(session.execute(command)) == [(FIRST_JOINED, THIEF, None)]

    def test_to_the_referee_when_no_player_character_is_left(self):
        session = joined(PLAYER_RUN)
        for member_id in (THIEF, CLERIC, MAGE):
            assert session.execute(RemoveMember(character_id=member_id)).accepted
        assert companion_changes(session.execute(RemoveMember(character_id=LEAD))) == [(FIRST_JOINED, LEAD, None)]

    def test_never_to_a_retainer_who_leaves_with_their_employer(self):
        session = joined(PLAYER_RUN)
        assert session.execute(SetRetainer(member_id=THIEF, employer_id=LEAD)).accepted
        assert companion_changes(session.execute(RemoveMember(character_id=LEAD))) == [(FIRST_JOINED, LEAD, CLERIC)]
        assert session.party.kind_of(CLERIC) is MemberKind.PLAYER_CHARACTER


# ---------------------------------------------------------------------- goods the party doesn't own


class TestASaleOrdersTheCarriers:
    """Issue 901: a sale ordered nobody, so a player could sell what the referee's companion carries."""

    def test_in_marching_order_each_once(self):
        session = new_session()
        items = [
            give_valuable(session, member_id, f"valuable-90{number}")
            for number, member_id in enumerate((MAGE, THIEF, MAGE))
        ]
        sale = SellTreasure(item_ids=tuple(items))
        before = {member.id: member.inventory.purse.gp for member in session.party.members}

        ordered = session.ordered_members(sale)

        assert ordered == (THIEF, MAGE)
        assert session.execute(sale).accepted
        paid = tuple(member.id for member in session.party.members if member.inventory.purse.gp != before[member.id])
        assert paid == ordered, "the members ordered are the ones whose goods were sold"

    def test_a_valuable_nobody_carries_orders_nobody(self):
        assert new_session().ordered_members(SellTreasure(item_ids=("valuable-9999",))) == ()

    def test_the_referee_s_companion_is_refused(self):
        session = joined()
        item = give_valuable(session, FIRST_JOINED, "valuable-9001")
        permission = session.command_permission(SellTreasure(item_ids=(item,)))
        assert codes(permission) == ["party.control.referee_controls"]

    def test_an_id_nobody_carries_is_allowed_and_then_refused_by_the_session(self):
        # The other half of what the docstring tells a server to answer the same way.
        sale = SellTreasure(item_ids=("valuable-9999",))
        session = joined()
        assert session.command_permission(sale).allowed
        assert not session.execute(sale).accepted


class TestASpikeIsNeverTheReferees:
    """Issue 901: a wedge drew on the first member with spikes, though no player gives that member orders."""

    def with_the_only_spikes(self, ruleset: Ruleset, controller_id: str | None) -> GameSession:
        session = at_the_door(ruleset=ruleset)  # The thief carries the spikes.
        session.party.companions = [CompanionRecord(member_id=THIEF, controller_id=controller_id)]
        return session

    def test_a_wedge_and_a_flight_pass_the_referee_s_member_by(self):
        session = self.with_the_only_spikes(Ruleset(), None)
        assert_refused(session, WedgeDoor(direction=Direction.EAST), "exploration.door.no_spike")
        meet(session)
        assert_refused(session, Evade(through=Direction.EAST, spike=True), "exploration.door.no_spike")

    def test_the_next_member_s_spike_is_used_instead(self):
        session = self.with_the_only_spikes(Ruleset(), None)
        assert session.execute(GrantItem(character_id=MAGE, item_id="iron_spikes")).accepted
        spikes = session.party.member(THIEF).inventory.carried_item("iron_spikes").quantity

        assert session.execute(WedgeDoor(direction=Direction.EAST)).accepted

        assert session.party.member(THIEF).inventory.carried_item("iron_spikes").quantity == spikes

    @pytest.mark.parametrize(("ruleset", "controller_id"), [(Ruleset(), LEAD), (NO_REFEREE, None)])
    def test_a_member_a_player_controls_gives_one(self, ruleset, controller_id):
        session = self.with_the_only_spikes(ruleset, controller_id)
        assert session.execute(WedgeDoor(direction=Direction.EAST)).accepted


class TestTheMembersTheCommandOnlyNames:
    def test_a_taker_is_ordered_and_the_helpless_member_isn_t(self):
        # The docstring tells a server that wants consent to check these two fields itself.
        session = records(companions=[CompanionRecord(member_id=CLERIC)])
        assert session.execute(GrantCoins(character_id=CLERIC, coins={"gp": 5})).accepted
        assert session.execute(SetMemberCondition(character_id=CLERIC, condition="paralysed")).accepted
        take = TakeItems(character_id=THIEF, from_id=CLERIC, coins={"gp": 1})
        permission = session.command_permission(take)
        assert permission.allowed
        assert permission.members == (OrderedMember(member_id=THIEF, controller_id=THIEF),)
        assert session.execute(take).accepted

    def test_the_character_who_takes_a_companion_is_ordered_and_their_controller_isn_t(self):
        session = records(companions=[CompanionRecord(member_id=CLERIC, controller_id=LEAD)])
        take = TakeControl(character_id=THIEF, member_id=CLERIC)
        assert session.command_permission(take).members == (OrderedMember(member_id=THIEF, controller_id=THIEF),)
        assert session.execute(take).accepted

    def test_the_patient_and_every_turn_with_no_battle_order_nobody(self):
        session = new_session()
        for command in (PurchaseHealing(character_id=LEAD, service="cure_light_wounds"), EndTacticalTurn()):
            assert session.command_permission(command).members == ()
            assert session.command_permission(command).allowed

    def test_a_promotion_is_the_controller_s(self):
        session = records([retainer(MAGE, LEAD)])
        assert session.execute(MakePlayerCharacter(member_id=MAGE)).accepted
        permission = session.command_permission(DropItems(character_id=MAGE, item_ids=("torch",)))
        assert permission.members == (OrderedMember(member_id=MAGE, controller_id=MAGE),)

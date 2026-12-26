"""Tests for control: who gives a member's orders, the two referee commands that change it, and
`GameSession.ordered_members`, which names the members a command gives orders to.

The contract these tests state:

- A player character gives their own orders. A retainer takes orders from their employer or from the referee, and a
  companion from the player character the referee names or from the referee.
- `GrantControl(member_id, character_id)` and `RevokeControl(member_id)` are referee commands, legal in every mode.
  Each refusal costs nothing: no draw, no time, no log entry, and no change. An accepted command makes no draw and
  takes no time, and reports one player-visible `ControlChangedEvent`.
- The session doesn't enforce control, because it can't tell who sent a command. `ordered_members` returns the
  members a command gives orders to, for every command in the union, so a server can.

No command makes a companion yet, so the companion tests build the party by hand, as `test_party_records.py` does.
"""

import json

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from crawl_fixtures import build_adventure, build_party
from osrlib.core.character import party_to_document
from osrlib.core.events import Visibility
from osrlib.core.ruleset import Ruleset
from osrlib.crawl import _control
from osrlib.crawl.commands import (
    ALL_COMMAND_CLASSES,
    BattleDeclaration,
    Command,
    CommandKind,
    CommandOrder,
    DeclareTacticalRound,
    DismissRetainer,
    DropItems,
    EndTacticalTurn,
    Evade,
    GiveItems,
    GrantCoins,
    GrantControl,
    MakePlayerCharacter,
    MoveCombatant,
    PromoteRetainer,
    RemoveMember,
    ResolveBattleRound,
    RevokeControl,
    SellTreasure,
    SessionMode,
    SetRetainer,
    TacticalAction,
    TacticalDeclaration,
    TakeItems,
    TakeTacticalAction,
    TakeTreasure,
    UseFeature,
    WakeMember,
    parse_command,
)
from osrlib.crawl.events import ControlChangedEvent, TacticalTurnEvent, parse_any_event, player_copy
from osrlib.crawl.party import CompanionRecord, MemberKind
from osrlib.crawl.session import GameSession
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_add_member import SEED, frozen_state, new_session, quiet_adventure, session_in, stream_states
from test_commands import REFEREE_COMMANDS, sample_command
from test_crawl_properties import command_strategy
from test_party_records import CLERIC, LEAD, MAGE, THIEF, party_with, retainer
from test_tactical_battle import (
    ALL_RULESETS,
    COMBATANTS,
    RULESET_IDS,
    acting,
    paralyse,
    tactical_session,
    where,
)

STRANGER = "character-0099"
"""An id no party holds."""

ALL_MODES = ("town", "exploring", "encounter", "battle", "game_over", "victory")


def records_session(retainers=(), companions=()) -> GameSession:
    """A session in town whose stock party starts with the given records."""
    return GameSession.new(party_with(retainers, companions), build_adventure(wandering_chance=0), seed=SEED)


def with_retainer(session: GameSession, member_id: str = MAGE, employer_id: str = LEAD) -> GameSession:
    assert session.execute(SetRetainer(member_id=member_id, employer_id=employer_id)).accepted
    return session


def assert_refused(session: GameSession, command: Command, code: str, **params) -> None:
    """The command is refused with `code` alone and these params, at no cost: no draws, no time, no change."""
    state = frozen_state(session)
    streams = stream_states(session)
    rounds = session.clock.rounds
    logged = len(session.command_log)
    recorded = len(session.event_log)
    result = session.execute(command)
    assert not result.accepted
    assert [rejection.code for rejection in result.rejections] == [code]
    assert result.rejections[0].params == params
    assert list(result.events) == []
    assert stream_states(session) == streams, "a refusal draws nothing"
    assert session.clock.rounds == rounds, "a refusal spends no time"
    assert len(session.command_log) == logged, "a refusal is not logged"
    assert len(session.event_log) == recorded, "a refusal records no event"
    assert frozen_state(session) == state, "a refusal changes nothing"


def assert_free(session: GameSession, command: Command):
    """The command is accepted, makes no draw, and takes no time. Returns its events."""
    streams = stream_states(session)
    rounds = session.clock.rounds
    result = session.execute(command)
    assert result.accepted, result.rejections
    assert stream_states(session) == streams, "the command draws nothing"
    assert session.clock.rounds == rounds, "the command spends no time"
    return list(result.events)


# ---------------------------------------------------------------------- the contract


class TestTheContract:
    @pytest.mark.parametrize("command_class", [GrantControl, RevokeControl])
    def test_the_commands_are_referee_commands_legal_in_every_mode_but_returning(self, command_class):
        assert (command_class.__doc__ or "").startswith("Referee:")
        assert command_class.allowed_modes == frozenset(SessionMode) - {SessionMode.RETURNING}
        assert command_class.model_fields["command_type"].default in REFEREE_COMMANDS

    def test_the_commands_round_trip_through_the_union(self):
        for command in (GrantControl(member_id=MAGE, character_id=LEAD), RevokeControl(member_id=MAGE)):
            assert parse_command(json.loads(command.model_dump_json())) == command

    def test_the_event_is_player_visible_and_copies_whole(self):
        event = ControlChangedEvent(character_id=MAGE, controller_id=None, previous_controller_id=LEAD)
        assert event.visibility is Visibility.PLAYER
        assert event.code == "session.member.control_changed"
        assert player_copy(event) == event
        assert parse_any_event(event.model_dump(mode="json")) == event

    def test_the_event_has_a_message(self):
        taken = ControlChangedEvent(character_id=MAGE, controller_id=None, previous_controller_id=LEAD)
        given_ = ControlChangedEvent(character_id=MAGE, controller_id=LEAD, previous_controller_id=None)
        own = ControlChangedEvent(character_id=MAGE, controller_id=MAGE, previous_controller_id=LEAD)
        assert format_message(taken) == f"the referee now gives {MAGE}'s orders."
        assert format_message(given_) == f"{LEAD} now gives {MAGE}'s orders."
        assert format_message(own) == f"{MAGE} now gives their own orders."


# ---------------------------------------------------------------------- a retainer


class TestARetainer:
    def test_the_referee_takes_a_retainer_s_orders_and_gives_them_back(self):
        session = with_retainer(new_session())
        assert session.party.controller_of(MAGE) == LEAD

        taken = assert_free(session, RevokeControl(member_id=MAGE))

        assert taken == [ControlChangedEvent(character_id=MAGE, controller_id=None, previous_controller_id=LEAD)]
        assert session.party.controller_of(MAGE) is None
        assert session.party.retainer_record(MAGE).employer_id == LEAD, "the retainer is still in service"

        returned = assert_free(session, GrantControl(member_id=MAGE, character_id=LEAD))

        assert returned == [ControlChangedEvent(character_id=MAGE, controller_id=LEAD, previous_controller_id=None)]
        assert session.party.controller_of(MAGE) == LEAD

    def test_only_the_employer_can_be_given_a_retainer(self):
        session = with_retainer(new_session())
        session.execute(RevokeControl(member_id=MAGE))
        assert_refused(
            session,
            GrantControl(member_id=MAGE, character_id=THIEF),
            "party.control.not_employer",
            character=MAGE,
            employer=LEAD,
        )

    def test_granting_what_the_employer_already_has_is_refused(self):
        session = with_retainer(new_session())
        assert_refused(
            session, GrantControl(member_id=MAGE, character_id=LEAD), "party.control.unchanged", character=MAGE
        )

    def test_revoking_what_the_referee_already_has_is_refused(self):
        session = with_retainer(new_session())
        session.execute(RevokeControl(member_id=MAGE))
        assert_refused(session, RevokeControl(member_id=MAGE), "party.control.unchanged", character=MAGE)


# ---------------------------------------------------------------------- a companion


class TestACompanion:
    def test_the_referee_gives_a_companion_to_any_player_character(self):
        session = records_session(companions=[CompanionRecord(member_id=MAGE)])
        assert session.party.controller_of(MAGE) is None

        events = assert_free(session, GrantControl(member_id=MAGE, character_id=THIEF))

        assert events == [ControlChangedEvent(character_id=MAGE, controller_id=THIEF, previous_controller_id=None)]
        assert session.party.companion_record(MAGE) == CompanionRecord(member_id=MAGE, controller_id=THIEF)

    def test_a_companion_passes_from_one_player_character_to_another(self):
        session = records_session(companions=[CompanionRecord(member_id=MAGE, controller_id=THIEF)])

        events = assert_free(session, GrantControl(member_id=MAGE, character_id=LEAD))

        assert events == [ControlChangedEvent(character_id=MAGE, controller_id=LEAD, previous_controller_id=THIEF)]

    def test_the_referee_takes_a_companion_back(self):
        session = records_session(companions=[CompanionRecord(member_id=MAGE, controller_id=THIEF)])

        events = assert_free(session, RevokeControl(member_id=MAGE))

        assert events == [ControlChangedEvent(character_id=MAGE, controller_id=None, previous_controller_id=THIEF)]
        assert session.party.companion_record(MAGE) == CompanionRecord(member_id=MAGE)

    def test_a_companion_keeps_their_share_when_control_changes(self):
        session = records_session(companions=[CompanionRecord(member_id=MAGE, xp_share_pct=75)])
        session.execute(GrantControl(member_id=MAGE, character_id=LEAD))
        assert session.party.companion_record(MAGE).xp_share_pct == 75

    def test_a_companion_can_t_be_given_to_a_retainer_or_to_another_companion(self):
        session = records_session(
            retainers=[retainer(CLERIC, LEAD)],
            companions=[CompanionRecord(member_id=MAGE), CompanionRecord(member_id=THIEF)],
        )
        assert_refused(
            session,
            GrantControl(member_id=MAGE, character_id=CLERIC),
            "party.control.controller_not_player_character",
            character=CLERIC,
            kind="retainer",
        )
        assert_refused(
            session,
            GrantControl(member_id=MAGE, character_id=THIEF),
            "party.control.controller_not_player_character",
            character=THIEF,
            kind="companion",
        )
        assert_refused(
            session,
            GrantControl(member_id=MAGE, character_id=MAGE),
            "party.control.controller_not_player_character",
            character=MAGE,
            kind="companion",
        )


# ---------------------------------------------------------------------- the refusals


class TestRefusals:
    def test_an_id_that_is_no_member_is_refused(self):
        session = with_retainer(new_session())
        unknown = "session.command.unknown_member"
        assert_refused(session, GrantControl(member_id=STRANGER, character_id=LEAD), unknown, character=STRANGER)
        assert_refused(session, GrantControl(member_id=MAGE, character_id=STRANGER), unknown, character=STRANGER)
        assert_refused(session, RevokeControl(member_id=STRANGER), unknown, character=STRANGER)

    def test_a_player_character_s_control_is_their_own(self):
        session = new_session()
        code = "party.control.player_character"
        assert_refused(session, GrantControl(member_id=THIEF, character_id=LEAD), code, character=THIEF)
        assert_refused(session, GrantControl(member_id=THIEF, character_id=THIEF), code, character=THIEF)
        assert_refused(session, RevokeControl(member_id=THIEF), code, character=THIEF)

    def test_the_checks_run_in_the_documented_order(self):
        for command_class in (GrantControl, RevokeControl):
            doc = command_class.__doc__ or ""
            rejections = doc[doc.index("Rejections:") : doc.index("Events:")]
            listed = [line.strip().split("`")[1] for line in rejections.splitlines() if line.strip().startswith("- `")]
            expected = [
                "session.command.unknown_member",
                "party.control.player_character",
                "party.control.controller_not_player_character",
                "party.control.not_employer",
                "party.control.unchanged",
            ]
            if command_class is RevokeControl:
                expected = [expected[0], expected[1], expected[4]]
            assert listed == expected

    def test_an_unknown_member_is_reported_before_a_controller_who_can_t_control(self):
        session = records_session(retainers=[retainer(CLERIC, LEAD)])
        assert_refused(
            session,
            GrantControl(member_id=STRANGER, character_id=CLERIC),
            "session.command.unknown_member",
            character=STRANGER,
        )
        # A player character named as the member is reported before the controller's kind is.
        assert_refused(
            session,
            GrantControl(member_id=THIEF, character_id=CLERIC),
            "party.control.player_character",
            character=THIEF,
        )


# ---------------------------------------------------------------------- every mode, saves, and replays


class TestEveryMode:
    @pytest.mark.parametrize("mode", ALL_MODES)
    def test_control_changes_in_every_mode(self, mode):
        session = session_in(mode)
        with_retainer(session)

        assert assert_free(session, RevokeControl(member_id=MAGE))
        assert assert_free(session, GrantControl(member_id=MAGE, character_id=LEAD))
        assert session.mode.value == mode

    def test_control_changes_in_a_tactical_battle(self):
        session = tactical_session()
        with_retainer(session)
        assert session.mode is SessionMode.TACTICAL

        assert assert_free(session, RevokeControl(member_id=MAGE))
        assert session.party.controller_of(MAGE) is None


class TestSavesAndReplays:
    def played(self) -> GameSession:
        session = with_retainer(new_session())
        assert session.execute(RevokeControl(member_id=MAGE)).accepted
        assert session.execute(SetRetainer(member_id=CLERIC, employer_id=THIEF)).accepted
        assert session.execute(RevokeControl(member_id=CLERIC)).accepted
        assert session.execute(GrantControl(member_id=CLERIC, character_id=THIEF)).accepted
        return session

    def test_a_save_keeps_each_controller(self):
        session = self.played()
        loaded = load_game(json.loads(json.dumps(save_game(session))))
        assert loaded.party.controller_of(MAGE) is None
        assert loaded.party.controller_of(CLERIC) == THIEF
        assert session_state(loaded) == session_state(session)

    def test_a_replay_reaches_the_same_state(self):
        session = self.played()
        again = replay_game(
            SEED,
            party_to_document(build_party().members),
            quiet_adventure(),
            Ruleset(),
            [json.loads(command.model_dump_json()) for command in session.command_log],
        )
        assert session_state(again) == session_state(session)

    def test_the_player_s_log_carries_each_control_change(self):
        session = self.played()
        changes = [event for event in session.event_log if isinstance(event, ControlChangedEvent)]
        assert [(event.character_id, event.controller_id) for event in changes] == [
            (MAGE, LEAD),
            (MAGE, None),
            (CLERIC, THIEF),
            (CLERIC, None),
            (CLERIC, THIEF),
        ]
        assert all(player_copy(event) == event for event in changes)


# ---------------------------------------------------------------------- the session doesn't enforce control


class TestEnforcementBelongsToTheServer:
    def test_the_session_accepts_an_order_for_a_member_the_referee_runs(self):
        session = with_retainer(new_session())
        session.execute(GrantCoins(character_id=MAGE, coins={"gp": 3}))
        session.execute(RevokeControl(member_id=MAGE))
        order = GiveItems(character_id=MAGE, recipient_id=LEAD, coins={"gp": 1})

        ordered = session.ordered_members(order)

        assert ordered == (MAGE,)
        assert [session.party.controller_of(member_id) for member_id in ordered] == [None]
        assert session.execute(order).accepted, "the session can't tell who sent the order, so it carries it out"

    def test_the_player_view_tells_a_server_who_gives_each_member_s_orders(self):
        session = records_session(
            retainers=[retainer(MAGE, LEAD, controller_id=None)],
            companions=[CompanionRecord(member_id=CLERIC, controller_id=THIEF)],
        )
        view = session.view(Visibility.PLAYER)
        assert {sheet.id: sheet.controller_id for sheet in view.party} == {
            LEAD: LEAD,
            THIEF: THIEF,
            CLERIC: THIEF,
            MAGE: None,
        }
        for sheet in view.party:
            assert sheet.controller_id == session.party.controller_of(sheet.id)


# ---------------------------------------------------------------------- the members a command orders

PARTY_COMMANDS = {
    "MoveParty",
    "TurnParty",
    "ReorderParty",
    "SetPartyColumns",
    "OpenDoor",
    "CloseDoor",
    "WedgeDoor",
    "Approach",
    "PartWays",
    "UseStairs",
    "EnterDungeon",
    "TravelToTown",
    "SetOut",
    "Travel",
    "EnterTown",
    "LeaveDungeon",
    "EndExpedition",
    "LeaveAdventure",
    "ResumeAdventure",
    "Rest",
    "PurchaseHealing",
    "EngageBattle",
    "Wait",
    "SeekRetainers",
    "SettleRetainers",
    "RollRecruit",
    "EnrolRecruit",
    "Rejoin",
    "CarryOn",
}
"""The play commands that give no one member an order: the party carries them out together, or, for
`PurchaseHealing`, the member named is the patient and does nothing. `Rejoin` names somebody who isn't a member."""

MEMBER_COMMANDS = {
    "ForceDoor",
    "ListenAtDoor",
    "PickLock",
    "Search",
    "InspectTreasure",
    "RemoveTreasureTrap",
    "DropItems",
    "GiveItems",
    "TakeItems",
    "WakeMember",
    "LightSource",
    "ExtinguishSource",
    "EquipItem",
    "UnequipItem",
    "PrepareSpells",
    "LearnSpell",
    "CastSpell",
    "UseItem",
    "ReadyItem",
    "PurchaseEquipment",
    "ExchangeCoins",
    "Parley",
    "TurnUndead",
    "MoveCombatant",
    "OfferRetainer",
    "TakeControl",
    "ChooseClass",
    "LeaveBehind",
}
"""The play commands whose `character_id` is the one member who carries the command out. For `TakeControl` that's
the player character who takes a companion's orders."""

OTHER_COMMANDS = {
    "UseFeature",
    "TakeTreasure",
    "Evade",
    "ResolveBattleRound",
    "DeclareTacticalRound",
    "TakeTacticalAction",
    "EndTacticalTurn",
    "DismissRetainer",
    "PromoteRetainer",
    "SellTreasure",
}
"""The play commands that name their members another way. `TestTheOtherCommands` covers each, and
`test_command_permission.py` covers `SellTreasure`."""

REFEREE_CLASSES = {
    command_class.__name__
    for command_class in ALL_COMMAND_CLASSES
    if command_class.model_fields["command_type"].default in REFEREE_COMMANDS
}

SAMPLE_IDS = {"pc-1": LEAD, "pc-2": THIEF, "pc-3": CLERIC}
"""The placeholder ids of `test_commands.sample_command`, and the stock members that stand in for them here."""


def with_member_ids(command_class) -> Command:
    """The class's sample command, with every placeholder id replaced by the id of a stock member."""
    text = sample_command(command_class).model_dump_json()
    for placeholder, member_id in SAMPLE_IDS.items():
        text = text.replace(f'"{placeholder}"', f'"{member_id}"')
    return parse_command(json.loads(text))


def class_named(name: str):
    (found,) = [command_class for command_class in ALL_COMMAND_CLASSES if command_class.__name__ == name]
    return found


class TestTheCommandCensus:
    """Every command in the union has a decision about whom it orders, here and in the session's table."""

    def test_every_command_is_in_exactly_one_group(self):
        names = [command_class.__name__ for command_class in ALL_COMMAND_CLASSES]
        groups = [PARTY_COMMANDS, MEMBER_COMMANDS, OTHER_COMMANDS, REFEREE_CLASSES]
        assert sorted(name for group in groups for name in group) == sorted(names)

    def test_each_group_is_the_one_its_class_attributes_state(self):
        def stated(order: CommandOrder | None) -> set[str]:
            return {cls.__name__ for cls in ALL_COMMAND_CLASSES if cls.command_order is order}

        assert stated(CommandOrder.PARTY) == PARTY_COMMANDS
        assert stated(CommandOrder.MEMBER) == MEMBER_COMMANDS
        assert stated(CommandOrder.VARIES) == OTHER_COMMANDS
        assert stated(None) == REFEREE_CLASSES
        assert {cls.__name__ for cls in ALL_COMMAND_CLASSES if cls.command_kind is CommandKind.REFEREE} == (
            REFEREE_CLASSES
        )

    def test_the_session_works_out_the_members_of_only_the_commands_whose_fields_can_t_say(self):
        assert set(_control._ORDERS_FROM_THE_SESSION) == {SellTreasure, EndTacticalTurn}

    @pytest.mark.parametrize("command_class", ALL_COMMAND_CLASSES, ids=lambda cls: cls.__name__)
    def test_every_command_answers_in_every_mode_without_changing_the_session(self, command_class):
        command = with_member_ids(command_class)
        for mode in ALL_MODES:
            session = session_in(mode)
            state = frozen_state(session)
            streams = stream_states(session)

            ordered = session.ordered_members(command)

            assert set(ordered) <= set(session.view(Visibility.PLAYER).marching_order)
            assert len(set(ordered)) == len(ordered)
            assert frozen_state(session) == state
            assert stream_states(session) == streams

    @pytest.mark.parametrize("name", sorted(MEMBER_COMMANDS))
    def test_a_member_command_orders_the_member_who_carries_it_out(self, name):
        command = with_member_ids(class_named(name))
        assert new_session().ordered_members(command) == (command.character_id,)

    @pytest.mark.parametrize("name", sorted(PARTY_COMMANDS))
    def test_a_party_command_orders_no_one_member(self, name):
        assert new_session().ordered_members(with_member_ids(class_named(name))) == ()

    @pytest.mark.parametrize("name", sorted(REFEREE_CLASSES))
    def test_a_referee_command_is_a_ruling_and_orders_nobody(self, name):
        command_class = class_named(name)
        assert (command_class.__doc__ or "").startswith("Referee:")
        assert new_session().ordered_members(with_member_ids(command_class)) == ()

    def test_a_play_command_with_a_character_id_is_a_member_command_or_a_stated_exception(self):
        # A new play command that names an actor in `character_id` must be listed, or say here why it isn't.
        with_actor = {
            command_class.__name__
            for command_class in ALL_COMMAND_CLASSES
            if "character_id" in command_class.model_fields and command_class.__name__ not in REFEREE_CLASSES
        }
        assert with_actor == MEMBER_COMMANDS | {"PurchaseHealing", "EndTacticalTurn", "UseFeature", "Rejoin"}


class TestTheOtherCommands:
    def test_a_feature_orders_the_member_named_to_use_it(self):
        session = new_session()
        assert session.ordered_members(UseFeature(feature_id="lever")) == ()
        assert session.ordered_members(UseFeature(feature_id="lever", character_id=THIEF)) == (THIEF,)
        assert session.ordered_members(UseFeature(feature_id="lever", character_id=STRANGER)) == ()

    def test_a_member_named_only_as_a_recipient_a_source_or_a_target_is_given_no_order(self):
        session = new_session()
        give = GiveItems(character_id=MAGE, recipient_id=LEAD, coins={"gp": 1})
        take = TakeItems(character_id=THIEF, from_id=CLERIC, item_ids=("torch",))
        wake = WakeMember(character_id=CLERIC, target_id=MAGE)
        assert session.ordered_members(give) == (MAGE,)
        assert session.ordered_members(take) == (THIEF,)
        assert session.ordered_members(wake) == (CLERIC,)

    def test_a_dismissal_or_a_promotion_orders_the_retainer_whose_controller_decides_it(self):
        session = new_session()
        assert session.ordered_members(DismissRetainer(member_id=MAGE)) == (MAGE,)
        assert session.ordered_members(PromoteRetainer(member_id=THIEF)) == (THIEF,)
        assert session.ordered_members(DismissRetainer(member_id=STRANGER)) == ()

    def test_take_treasure_orders_the_member_named_to_take_it(self):
        session = new_session()
        assert session.ordered_members(TakeTreasure(feature_id="chest")) == ()
        assert session.ordered_members(TakeTreasure(feature_id="chest", recipient_id=THIEF)) == (THIEF,)

    def test_evade_orders_the_member_who_casts_on_the_door(self):
        session = new_session()
        assert session.ordered_members(Evade()) == ()
        assert session.ordered_members(Evade(through="north", door_spell="hold_portal", caster_id=MAGE)) == (MAGE,)

    def test_a_battle_round_orders_each_member_who_declares(self):
        session = new_session()
        round_ = ResolveBattleRound(
            declarations=(
                BattleDeclaration(character_id=THIEF, action="hold"),
                BattleDeclaration(character_id=LEAD, action="move", move="fighting_withdrawal", replacement_id=CLERIC),
            )
        )
        # The member who trades places with the withdrawing member comes after the declarers: the trade moves them in
        # the marching order for good.
        assert session.ordered_members(round_) == (THIEF, LEAD, CLERIC)

    def test_a_tactical_declaration_orders_each_member_who_declares(self):
        session = new_session()
        round_ = DeclareTacticalRound(
            declarations=(
                TacticalDeclaration(character_id=MAGE, move="retreat"),
                TacticalDeclaration(character_id=THIEF, move=None),
            )
        )
        assert session.ordered_members(round_) == (MAGE, THIEF)

    def test_a_tactical_action_orders_the_member_who_acts(self):
        session = new_session()
        action = TakeTacticalAction(
            action=TacticalAction(character_id=CLERIC, action="attack", targets=("monster-0001",))
        )
        assert session.ordered_members(action) == (CLERIC,)

    def test_ending_one_member_s_turn_orders_that_member(self):
        assert new_session().ordered_members(EndTacticalTurn(character_id=THIEF)) == (THIEF,)

    def test_ending_every_turn_outside_a_tactical_battle_orders_nobody(self):
        assert new_session().ordered_members(EndTacticalTurn()) == ()
        assert session_in("battle").ordered_members(EndTacticalTurn()) == ()

    def test_an_id_that_is_no_member_is_left_out(self):
        session = new_session()
        assert session.ordered_members(DropItems(character_id=STRANGER, item_ids=("torch",))) == ()
        round_ = ResolveBattleRound(
            declarations=(
                BattleDeclaration(character_id=STRANGER, action="hold"),
                BattleDeclaration(character_id=THIEF, action="hold"),
            )
        )
        assert session.ordered_members(round_) == (THIEF,)

    def test_a_removed_member_is_left_out(self):
        session = new_session()
        assert session.execute(RemoveMember(character_id=MAGE)).accepted
        assert session.ordered_members(DropItems(character_id=MAGE, item_ids=("torch",))) == ()

    def test_something_that_is_no_command_is_refused(self):
        class Whistle(Command):
            command_type: str = "whistle"

        session = new_session()
        with pytest.raises(ValueError, match="whistle"):
            session.ordered_members(Whistle())
        with pytest.raises(ValueError):
            session.ordered_members(BattleDeclaration(character_id=LEAD, action="hold"))  # type: ignore[arg-type]

    def test_the_members_ordered_don_t_depend_on_their_kind_or_controller(self):
        session = records_session(
            retainers=[retainer(MAGE, LEAD, controller_id=None)],
            companions=[CompanionRecord(member_id=CLERIC)],
        )
        assert session.party.kind_of(CLERIC) is MemberKind.COMPANION
        round_ = ResolveBattleRound(
            declarations=tuple(
                BattleDeclaration(character_id=member_id, action="hold") for member_id in (LEAD, THIEF, CLERIC, MAGE)
            )
        )
        assert session.ordered_members(round_) == (LEAD, THIEF, CLERIC, MAGE)
        assert session.ordered_members(MakePlayerCharacter(member_id=MAGE)) == ()


# ---------------------------------------------------------------------- ending every turn


def turns_ended(session: GameSession, result) -> tuple[str, ...]:
    """The members whose turns the command's events say it ended, in the order of the events."""
    members = {member.id for member in session.party.members}
    return tuple(
        event.combatant_id
        for event in result.events
        if isinstance(event, TacticalTurnEvent)
        and event.code == "tactical.turn.ended"
        and event.combatant_id in members
    )


def step(session: GameSession, member_id: str) -> bool:
    """Move a member one square, whichever way is open, so their turn has started and isn't over.

    Returns whether the member moved. One who stands next to a monster, or is hemmed in, can't.
    """
    x, y = where(session, member_id)
    for dx, dy in ((1, 0), (0, 1), (0, -1), (-1, 0)):
        if session.execute(MoveCombatant(character_id=member_id, path=((x, y), (x + dx, y + dy)))).accepted:
            return True
    return False


def end_every_turn(session: GameSession) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Ask whom `EndTacticalTurn()` orders, execute it, and return the answer and the members whose turns ended."""
    ordered = session.ordered_members(EndTacticalTurn())
    result = session.execute(EndTacticalTurn())
    assert result.accepted, result.rejections
    return ordered, turns_ended(session, result)


def round_is_open(session: GameSession) -> bool:
    return session.battle is not None and session.battle.grid is not None and session.battle.grid.round is not None


class TestEndingEveryTurnOrdersTheMembersWhoseTurnsEnd:
    """`ordered_members(EndTacticalTurn())` is compared with what the handler does, not with what a view lists.

    The answer is the one entry of the table that reads the session. A server refuses a player's command when it
    orders a member that player doesn't control, so an answer that left out a member whose turn the command ends
    would let a player end the turn of a companion the referee runs.
    """

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_before_any_member_has_started(self, ruleset):
        session = tactical_session(ruleset)
        assert session.execute(DeclareTacticalRound(declarations=())).accepted

        ordered, ended = end_every_turn(session)

        assert ordered, "precondition: the party has a member to act"
        assert ordered == ended

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_after_a_member_has_started(self, ruleset):
        session = tactical_session(ruleset)
        assert session.execute(DeclareTacticalRound(declarations=())).accepted
        mover = acting(session)[0]
        assert step(session, mover), "precondition: the member has a square to step to"

        ordered, ended = end_every_turn(session)

        assert mover in ordered
        assert ordered == ended

    def test_by_combatants_the_whole_run_passes_once_one_member_has_started(self):
        # The view lists the one member whose turn it is, and the command ends the turn of each member of the run.
        session = tactical_session(COMBATANTS)
        assert session.execute(DeclareTacticalRound(declarations=())).accepted
        assert acting(session) == (LEAD, THIEF, CLERIC, MAGE), "precondition: the party's run is the whole party"
        assert step(session, LEAD), "precondition: the member has a square to step to"
        assert acting(session) == (LEAD,), "precondition: one member acts at a time"

        ordered, ended = end_every_turn(session)

        assert ordered == (LEAD, THIEF, CLERIC, MAGE)
        assert ended == (LEAD, THIEF, CLERIC, MAGE)

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_member_who_can_t_act_is_given_no_order_and_gets_no_event(self, ruleset):
        session = tactical_session(ruleset)
        paralyse(session.member(THIEF))
        assert session.execute(DeclareTacticalRound(declarations=())).accepted
        seen: list[str] = []
        for _ in range(8):
            if not round_is_open(session):
                break
            ordered, ended = end_every_turn(session)
            assert ordered == ended
            seen.extend(ordered)

        assert seen, "precondition: a member acted"
        assert THIEF not in seen

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_through_three_rounds_with_a_step_before_every_other_command(self, ruleset):
        session = tactical_session(ruleset)
        compared = stepped = 0
        for _ in range(3):
            if session.mode is not SessionMode.TACTICAL:
                break
            assert session.execute(DeclareTacticalRound(declarations=())).accepted
            for _ in range(12):
                if not round_is_open(session):
                    break
                if compared % 2 and acting(session):
                    stepped += step(session, acting(session)[-1])
                ordered, ended = end_every_turn(session)
                assert ordered, "an accepted command ends a turn"
                assert ordered == ended
                compared += 1

        assert compared >= 3, "precondition: the battle ran long enough to compare"
        assert stepped, "precondition: a member had started a turn before one of the commands"

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_command_the_session_would_refuse_orders_nobody(self, ruleset):
        session = tactical_session(ruleset)
        assert not round_is_open(session), "precondition: no round is open before the declarations"

        assert session.ordered_members(EndTacticalTurn()) == ()
        assert_refused(session, EndTacticalTurn(), "tactical.round.not_open")

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_named_member_is_the_one_whose_turn_ends(self, ruleset):
        session = tactical_session(ruleset)
        assert session.execute(DeclareTacticalRound(declarations=())).accepted
        member_id = acting(session)[0]
        command = EndTacticalTurn(character_id=member_id)

        ordered = session.ordered_members(command)
        result = session.execute(command)

        assert result.accepted, result.rejections
        assert ordered == turns_ended(session, result) == (member_id,)


@pytest.mark.slow
@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(commands=st.lists(command_strategy(include_pending=True), min_size=1, max_size=12))
def test_fuzzed_commands_always_get_an_answer_made_of_members(commands):
    session = new_session()
    for command in commands:
        members = [member.id for member in session.party.members]
        state = frozen_state(session)

        ordered = session.ordered_members(command)

        assert set(ordered) <= set(members)
        assert len(set(ordered)) == len(ordered)
        assert frozen_state(session) == state, "reading a command's members changes nothing"
        session.execute(command)

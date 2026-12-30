"""What a table can do when characters die: go on with a retainer or a companion, leave a member behind, and enrol.

The contract these tests state, which `docs/adaptations.md` rules on under "When characters die". A member stands
when they're neither dead nor turned to stone:

- While no player character stands, a deserter stays, takes any order a retainer in service takes, and can be
  promoted, as can every retainer and companion who stands. Once a player character stands, the deserters leave.
- `LeaveBehind` takes a dead or petrified member out in town, or retires a player character, and always leaves a
  player character standing.
- `RollRecruit` rolls a new player character's scores, and `EnrolRecruit` makes the character and adds them. Only
  `PartySpec.max_size` limits them.
- The player view's maps give the answer each command gets, and a refusal costs nothing.
"""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from companion_fixtures import FIRST_JOINED, PLAYER_RUN, PRISONER, WARD, people_session, with_people
from crawl_fixtures import build_adventure, build_party
from osrlib.core.abilities import AbilityAdjustment, AbilityScore
from osrlib.core.character import CHARACTER_CREATION_STREAM, AbilityScoreRolls, create_character
from osrlib.core.clock import ROUNDS_PER_DAY
from osrlib.core.events import Visibility
from osrlib.core.items import equip
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MemorizedSpell
from osrlib.crawl.adventure import PartySpec
from osrlib.crawl.battle import preview_battle_round
from osrlib.crawl.commands import (
    ApplyHazard,
    BattleDeclaration,
    CastSpell,
    CheckLoyalty,
    ClearMemberCondition,
    DamageMember,
    DeclareTacticalRound,
    DismissRetainer,
    EndEncounter,
    EndTacticalTurn,
    EngageBattle,
    EnrolRecruit,
    EnterDungeon,
    EquipItem,
    GrantCoins,
    GrantItem,
    JoinParty,
    LeaveBehind,
    MakePlayerCharacter,
    MoveParty,
    Parley,
    PlaceParty,
    PromoteRetainer,
    PurchaseEquipment,
    RemoveMember,
    ReorderParty,
    ResolveBattleRound,
    Rest,
    RollRecruit,
    SeekRetainers,
    SessionMode,
    SetFlag,
    SetMemberCondition,
    SetRetainer,
    SettleRetainers,
    SpawnMonsters,
    TacticalAction,
    TakeControl,
    TakeItems,
    TakeTacticalAction,
    TravelToTown,
    UseFeature,
)
from osrlib.crawl.dungeon import Direction, PartyLocation, TrapEffect
from osrlib.crawl.events import (
    GameOverEvent,
    ItemsGivenEvent,
    MemberAddedEvent,
    MemberRemovedEvent,
    RecruitRolledEvent,
    player_copy,
)
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.party import MemberKind, Party
from osrlib.crawl.session import RECRUIT_STREAM, GameSession, _hand_over_needed
from osrlib.crawl.tactical import preview_tactical_declaration, preview_tactical_turn
from osrlib.crawl.triggers import MemberJoinedPattern, MemberLeftPattern, TriggerSpec
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game, session_state
from test_add_member import SEED, session_in, stream_states
from test_battle import battle_session, group_id
from test_hazards import CURSE, build, idol
from test_member_control import assert_refused
from test_party_records import CLERIC, LEAD, MAGE, THIEF
from test_remove_member_quest_items import adventure_naming, grant, session_naming
from test_tactical_battle import ALL_RULESETS, RULESET_IDS, park, put, tactical_session

STOCK = (LEAD, THIEF, CLERIC, MAGE)
NO_REFEREE = Ruleset(referee="absent")
TABLES = [pytest.param(Ruleset(), id="referee"), pytest.param(NO_REFEREE, id="no_referee")]
FIGHTER = {"name": "Ysolde", "class_id": "fighter", "alignment": "lawful"}


# ---------------------------------------------------------------------- fixtures


def run(session: GameSession, command) -> list:
    result = session.execute(command)
    assert result.accepted, (command, result.rejections)
    return list(result.events)


def town(ruleset: Ruleset | None = None, max_size: int | None = None) -> GameSession:
    adventure = build_adventure(wandering_chance=0)
    if max_size is not None:
        adventure = adventure.model_copy(update={"party": PartySpec(min_level=1, max_level=3, max_size=max_size)})
    return GameSession.new(build_party(), adventure, seed=SEED, ruleset=ruleset or Ruleset())


def hire(session: GameSession, member_id: str = MAGE, employer_id: str = LEAD, **fields) -> None:
    run(session, SetRetainer(member_id=member_id, employer_id=employer_id, **{"loyalty": 12, **fields}))


def fell(session: GameSession, *member_ids: str) -> None:
    for member_id in member_ids:
        run(session, DamageMember(character_id=member_id, amount=999))


def petrify(session: GameSession, member_id: str) -> None:
    run(session, SetMemberCondition(character_id=member_id, condition="petrified"))


def desert(session: GameSession, member_id: str = MAGE) -> None:
    run(session, CheckLoyalty(member_id=member_id, modifier=-12))


def lone_deserter(session: GameSession, *, others=(LEAD, THIEF, CLERIC)) -> GameSession:
    """Make the mage the lead's retainer, kill everyone else, and have the mage desert."""
    hire(session)
    fell(session, *others)
    desert(session)
    return session


def arm(session: GameSession) -> None:
    """Put a dagger in the mage's hand, whatever mode the session is in."""
    run(session, GrantItem(character_id=MAGE, item_id="dagger"))
    mage = session.member(MAGE)
    equip(mage.inventory, mage.definition, mage.inventory.items[-1])


def ids(session: GameSession) -> list[str | None]:
    return [member.id for member in session.party.members]


def player(session: GameSession):
    return session.view(Visibility.PLAYER)


def codes(rejections) -> list[str]:
    return [rejection.code for rejection in rejections]


def departed(events) -> list[tuple[str, str]]:
    return [(event.character_id, event.reason.value) for event in events if isinstance(event, MemberRemovedEvent)]


def held(session: GameSession, **scores: int) -> GameSession:
    """Have a recruit with the given scores, 12 where none is given, wait in town."""
    totals = {ability: scores.get(ability.value, 12) for ability in AbilityScore}
    rolls = {ability: (total // 3, (total + 1) // 3, (total + 2) // 3) for ability, total in totals.items()}
    session.town_recruit = AbilityScoreRolls(scores=totals, rolls=rolls)
    return session


def assert_maps_agree(session: GameSession) -> None:
    """Each map of the view has the rejections that a command sent to a copy of the session gets, for everyone."""
    view = player(session)
    document = json.dumps(save_game(session))

    def answer(command):
        return load_game(json.loads(document)).execute(command).rejections

    assert set(view.promote_rejections) == set(ids(session))
    for member_id, rejections in view.promote_rejections.items():
        assert rejections == answer(PromoteRetainer(member_id=member_id)), member_id
    if session.mode is not SessionMode.TOWN:
        assert (view.town_leave_behind_rejections, view.town_enrol_recruit_rejections) == ({}, {})
        assert view.town_roll_recruit_rejections == ()
        return
    assert set(view.town_leave_behind_rejections) == set(ids(session))
    for member_id, rejections in view.town_leave_behind_rejections.items():
        assert rejections == answer(LeaveBehind(character_id=member_id)), member_id
    assert view.town_roll_recruit_rejections == answer(RollRecruit())
    assert bool(view.town_enrol_recruit_rejections) == (session.town_recruit is not None)
    for class_id, rejections in view.town_enrol_recruit_rejections.items():
        book = ("sleep",) if class_id in ("magic_user", "elf") else ()
        command = EnrolRecruit(name="Ysolde", class_id=class_id, alignment="lawful", starting_spell_ids=book)
        assert rejections == answer(command), class_id


# ---------------------------------------------------------------------- nobody left to lead


class TestALoneDeserter:
    @pytest.mark.parametrize("ruleset", TABLES)
    def test_the_party_goes_on_after_the_last_player_character_dies(self, ruleset):
        session = town(ruleset)
        run(session, EnterDungeon(dungeon_id="delve"))
        lone_deserter(session)
        assert ids(session) == [LEAD, THIEF, CLERIC, MAGE]
        assert session.party.retainer_record(MAGE).deserting is True
        assert player(session).promote_rejections[MAGE] == ()

        events = run(session, PromoteRetainer(member_id=MAGE))

        assert [event.code for event in events] == ["session.member.kind_changed", "session.member.control_changed"]
        assert session.party.kind_of(MAGE) is MemberKind.PLAYER_CHARACTER
        assert session.party.retainers == []
        run(session, TravelToTown())
        run(session, EnterDungeon(dungeon_id="delve"))
        run(session, MoveParty(direction=Direction.EAST))

    def test_they_stay_through_every_command_until_a_player_character_stands(self):
        session = lone_deserter(town())
        for command in (Rest(kind="turn"), EnterDungeon(dungeon_id="delve"), TravelToTown(), SeekRetainers()):
            assert departed(run(session, command)) == []
        assert MAGE in ids(session)

    def test_a_companion_who_stands_doesn_t_let_the_deserter_go(self):
        session = people_session(PRISONER)
        run(session, JoinParty(character_ref="prisoner"))
        lone_deserter(session)
        assert ids(session) == [LEAD, THIEF, CLERIC, MAGE, FIRST_JOINED]

    def test_a_player_character_turned_to_stone_doesn_t_stand(self):
        session = town()
        hire(session)
        fell(session, THIEF, CLERIC)
        petrify(session, LEAD)
        desert(session)
        assert MAGE in ids(session)
        assert departed(run(session, ClearMemberCondition(character_id=LEAD, condition="petrified"))) == [
            (MAGE, "deserted")
        ]

    def test_while_a_player_character_stands_a_deserter_leaves_as_before(self):
        session = town()
        hire(session)
        fell(session, LEAD, THIEF)
        assert departed(run(session, CheckLoyalty(member_id=MAGE, modifier=-12))) == [(MAGE, "deserted")]

    def test_a_dead_character_s_retainer_can_fail_and_leave_before_a_promotion_while_others_stand(self):
        # The register states this one: the player whose character died enrols a new one in town.
        session = town()
        hire(session, loyalty=2)
        events = run(session, DamageMember(character_id=LEAD, amount=999))
        while MAGE in ids(session):
            events = run(session, CheckLoyalty(member_id=MAGE, modifier=-12))
        assert departed(events) == [(MAGE, "deserted")]

    def test_a_party_with_nobody_standing_has_lost(self):
        session = lone_deserter(town())
        fell(session, MAGE)
        assert session.mode is SessionMode.GAME_OVER
        for command in (PromoteRetainer(member_id=MAGE), RollRecruit(), LeaveBehind(character_id=LEAD)):
            assert codes(session.execute(command).rejections) == ["session.command.wrong_mode"]

    def test_the_dice_and_the_flag_are_those_of_any_desertion(self):
        alone, together = town(), town()
        for session, others in ((alone, (LEAD, THIEF, CLERIC)), (together, ())):
            hire(session)
            fell(session, *others)
        for session in (alone, together):
            check, terms, control = run(session, CheckLoyalty(member_id=MAGE, modifier=-12))[:3]
            assert (check.passed, terms.deserting) == (False, True)
            assert control.code == "session.retainer.deserting"
        assert (MAGE in ids(alone), MAGE in ids(together)) == (True, False)


class TestWhoCanBePromoted:
    def test_every_retainer_and_companion_who_stands_and_nobody_else(self):
        session = people_session(PRISONER, WARD)
        run(session, JoinParty(character_ref="prisoner"))
        run(session, JoinParty(character_ref="ward"))
        ward = "character-0006"
        hire(session, CLERIC, THIEF)
        hire(session, MAGE, LEAD)
        petrify(session, THIEF)
        fell(session, ward)
        assert_maps_agree(session)
        assert codes(player(session).promote_rejections[CLERIC]) == ["party.promote.employer_living"]

        fell(session, LEAD)
        desert(session, MAGE)

        view = player(session)
        # The cleric's employer isn't dead but a statue, and nobody stands to object.
        assert {member_id for member_id, refused in view.promote_rejections.items() if not refused} == {
            CLERIC,
            MAGE,
            FIRST_JOINED,
        }
        assert codes(view.promote_rejections[ward]) == ["party.promote.not_retainer"]
        assert view.promote_rejections[ward][0].params == {"character": ward, "kind": "companion"}
        assert codes(view.promote_rejections[LEAD]) == ["party.promote.not_retainer"]
        assert_maps_agree(session)

    def test_a_promoted_companion_is_what_the_referee_s_command_makes_of_one(self):
        played, ruled = (people_session(PRISONER) for _ in range(2))
        for session in (played, ruled):
            run(session, JoinParty(character_ref="prisoner"))
            fell(session, *STOCK)
        hidden = player(played)
        assert [companion.id for companion in hidden.companions] == [FIRST_JOINED]

        events = run(played, PromoteRetainer(member_id=FIRST_JOINED))

        assert events == run(ruled, MakePlayerCharacter(member_id=FIRST_JOINED))
        assert played.party == ruled.party
        assert FIRST_JOINED in [sheet.id for sheet in player(played).party]
        assert player(played).companions == ()

    def test_a_promotion_sends_the_other_deserters_away_in_the_same_command(self):
        session = town()
        hire(session, MAGE)
        hire(session, CLERIC)
        fell(session, LEAD, THIEF)
        desert(session, MAGE)
        desert(session, CLERIC)
        assert ids(session) == list(STOCK)
        assert departed(run(session, PromoteRetainer(member_id=MAGE))) == [(CLERIC, "deserted")]
        assert session.party.retainers == []

    def test_a_player_character_who_stands_brings_today_s_rules_back(self):
        session = people_session(PRISONER)
        run(session, JoinParty(character_ref="prisoner"))
        hire(session)
        petrify(session, MAGE)
        run(session, SetRetainer(member_id=MAGE, deserting=True))
        fell(session, LEAD)
        assert_refused(session, PromoteRetainer(member_id=MAGE), "party.promote.deserting", character=MAGE)
        assert_refused(
            session,
            PromoteRetainer(member_id=FIRST_JOINED),
            "party.promote.not_retainer",
            character=FIRST_JOINED,
            kind="companion",
        )
        assert_maps_agree(session)


# ---------------------------------------------------------------------- a deserter who fights


def test_a_lone_deserter_uses_a_feature_in_an_encounter():
    session = GameSession.new(build_party(), build(idol()), seed=SEED)
    hire(session)
    run(session, EnterDungeon(dungeon_id="hut"))
    run(session, SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=20, stance="friendly"))
    fell(session, THIEF, CLERIC)
    petrify(session, LEAD)
    desert(session)
    touch = UseFeature(feature_id="idol", character_id=MAGE)
    assert session.mode is SessionMode.ENCOUNTER
    assert run(session, touch)[0].character_id == MAGE
    run(session, ClearMemberCondition(character_id=LEAD, condition="petrified"))
    assert_refused(session, touch, "session.command.member_deserting", character=MAGE)


def test_a_lone_deserter_parleys():
    session = lone_deserter(session_in("encounter"))
    run(session, Parley(character_id=MAGE))


@pytest.mark.parametrize("ruleset", TABLES)
def test_a_lone_deserter_fights_a_battle_to_its_end(ruleset):
    session = battle_session(engage=False, count=1, distance=5, ruleset=ruleset)
    arm(session)
    hire(session)
    run(session, EngageBattle())
    session.battle.monsters_hold_rounds = 99
    strike = BattleDeclaration(character_id=MAGE, action="attack", target_group_id=group_id(session))
    fell(session, THIEF, CLERIC)
    desert(session)
    holding = BattleDeclaration(character_id=LEAD, action="hold")
    refused = session.execute(ResolveBattleRound(declarations=(holding, strike)))
    assert codes(refused.rejections) == ["battle.declaration.member_deserting"]

    fell(session, LEAD)

    hold = ResolveBattleRound(declarations=(BattleDeclaration(character_id=MAGE, action="hold"),))
    assert preview_battle_round(session, hold.declarations).rejections[MAGE] == ()
    assert session.command_permission(hold).allowed is True
    run(session, hold)
    for _ in range(60):
        if session.mode is not SessionMode.BATTLE:
            break
        run(session, ResolveBattleRound(declarations=(strike,)))
    assert session.mode is SessionMode.EXPLORING, "the goblin is dead"
    assert MAGE in ids(session), "they're still deserting, and nobody stands for them to leave"
    assert session.party.retainer_record(MAGE).deserting is True
    run(session, PromoteRetainer(member_id=MAGE))


@pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
@pytest.mark.parametrize("referee", ["present", "absent"])
def test_a_lone_deserter_fights_a_tactical_battle_to_its_end(ruleset, referee):
    session = tactical_session(
        ruleset.model_copy(update={"referee": referee, "companion_control": "player"}), engage=False, count=1
    )
    arm(session)
    hire(session)
    run(session, EngageBattle())
    session.battle.monsters_hold_rounds = 99
    park(session)
    (goblin,) = session.encounter.groups[0].monster_ids
    fell(session, THIEF, CLERIC, LEAD)
    desert(session)
    put(session, magic_user=(10, 3))
    (option,) = [option for option in preview_tactical_declaration(session).members if option.character_id == MAGE]
    assert option.weapons, "a deserter alone may declare a weapon"

    for _ in range(60):
        if session.mode is not SessionMode.TACTICAL:
            break
        run(session, DeclareTacticalRound())
        assert MAGE in player(session).encounter.tactical.acting
        assert preview_tactical_turn(session, MAGE).attacks
        blow = TakeTacticalAction(action=TacticalAction(character_id=MAGE, action="attack", targets=(goblin,)))
        assert session.command_permission(blow).allowed is (referee == "absent")
        run(session, blow)
        while session.battle is not None and session.battle.grid.round is not None:
            run(session, EndTacticalTurn())

    assert session.mode is SessionMode.EXPLORING, "the goblin is dead"
    assert session.party.retainer_record(MAGE).deserting is True
    run(session, PromoteRetainer(member_id=MAGE))


def test_the_flag_binds_the_deserter_again_when_a_player_character_stands():
    session = battle_session(engage=False)
    hire(session)
    run(session, EngageBattle())
    session.battle.monsters_hold_rounds = 99
    fell(session, THIEF, CLERIC)
    petrify(session, LEAD)
    desert(session)
    hold = BattleDeclaration(character_id=MAGE, action="hold")
    run(session, ResolveBattleRound(declarations=(hold,)))
    run(session, ClearMemberCondition(character_id=LEAD, condition="petrified"))
    lead = BattleDeclaration(character_id=LEAD, action="hold")
    refused = session.execute(ResolveBattleRound(declarations=(lead, hold)))
    assert codes(refused.rejections) == ["battle.declaration.member_deserting"]
    assert departed(run(session, EndEncounter(outcome="departed"))) == [(MAGE, "deserted")]


class TestWhoSendsTheOrders:
    @pytest.mark.parametrize("mode", ["town", "exploring", "encounter", "battle"])
    def test_with_no_referee_every_order_of_a_lone_deserter_is_a_player_s(self, mode):
        session = (
            town(NO_REFEREE) if mode in ("town", "exploring") else battle_session(engage=False, ruleset=NO_REFEREE)
        )
        if mode == "exploring":
            run(session, EnterDungeon(dungeon_id="delve"))
        if mode == "battle":
            run(session, EngageBattle())
        lone_deserter(session)
        assert session.mode.value == mode
        for command in (
            PromoteRetainer(member_id=MAGE),
            Parley(character_id=MAGE),
            ResolveBattleRound(declarations=(BattleDeclaration(character_id=MAGE, action="hold"),)),
            RollRecruit(),
            EnrolRecruit(**FIGHTER),
            LeaveBehind(character_id=LEAD),
        ):
            assert session.command_permission(command).allowed is True, command

    def test_with_a_referee_the_deserter_s_orders_stay_the_referee_s(self):
        session = lone_deserter(town())
        permission = session.command_permission(PromoteRetainer(member_id=MAGE))
        assert (permission.allowed, codes(permission.rejections)) == (False, ["party.control.deserting"])
        assert session.command_permission(RollRecruit()).allowed is True

    def test_who_leaves_a_dead_companion_behind(self):
        for ruleset, permitted in ((Ruleset(), False), (NO_REFEREE, True), (PLAYER_RUN, True)):
            session = people_session(PRISONER, ruleset=ruleset)
            run(session, JoinParty(character_ref="prisoner"))
            fell(session, FIRST_JOINED)
            command = LeaveBehind(character_id=FIRST_JOINED)
            assert session.command_permission(command).allowed is permitted
            # The permission is advice to a server: the referee sends the same command.
            assert departed(run(session, command)) == [(FIRST_JOINED, "left_behind")]

    def test_a_dead_retainer_is_their_employer_s_player_s_to_leave(self):
        session = town()
        hire(session, MAGE, THIEF)
        fell(session, MAGE)
        (ordered,) = session.command_permission(LeaveBehind(character_id=MAGE)).members
        assert (ordered.member_id, ordered.controller_id) == (MAGE, THIEF)


# ---------------------------------------------------------------------- leaving a member behind


class TestLeaveBehind:
    @pytest.mark.parametrize("condition", ["dead", "petrified"])
    @pytest.mark.parametrize("kind", ["player_character", "retainer", "companion"])
    def test_a_fallen_member_of_every_kind_goes_with_what_they_carry(self, kind, condition):
        session = people_session(PRISONER)
        member_id = MAGE
        if kind == "retainer":
            hire(session)
        elif kind == "companion":
            member_id = FIRST_JOINED
            run(session, JoinParty(character_ref="prisoner"))
        run(session, GrantCoins(character_id=member_id, coins={"gp": 40}))
        run(session, GrantItem(character_id=member_id, item_id="rope"))
        fell(session, member_id) if condition == "dead" else petrify(session, member_id)
        carried = {other.id: other.inventory.model_copy(deep=True) for other in session.party.members}
        name = session.member(member_id).name
        rounds, streams = session.clock.rounds, stream_states(session)

        events = run(session, LeaveBehind(character_id=member_id))

        assert events == [
            MemberRemovedEvent(character_id=member_id, name=name, reason="left_behind", waits_in_town=True)
        ]
        assert format_message(events[0]) == f"{name} is left behind."
        assert member_id not in ids(session)
        assert all(member.inventory == carried[member.id] for member in session.party.members)
        assert (session.clock.rounds, stream_states(session)) == (rounds, streams)
        assert session.party.retainer_record(member_id) is None and session.party.companions == []
        assert load_game(json.loads(json.dumps(save_game(session)))).party == session.party

    def test_a_living_player_character_retires(self):
        session = town()
        events = run(session, LeaveBehind(character_id=LEAD))
        assert departed(events) == [(LEAD, "retired")]
        assert format_message(events[0]) == f"{events[0].name} retires from the party."

    def test_the_members_who_can_t_be_left(self):
        session = people_session(PRISONER)
        run(session, JoinParty(character_ref="prisoner"))
        hire(session, MAGE, LEAD)
        for member_id, kind in ((MAGE, "retainer"), (FIRST_JOINED, "companion")):
            assert_refused(
                session,
                LeaveBehind(character_id=member_id),
                "party.leave_behind.still_standing",
                character=member_id,
                kind=kind,
            )
        assert_refused(
            session,
            LeaveBehind(character_id="character-0099"),
            "session.command.unknown_member",
            character="character-0099",
        )
        fell(session, LEAD)
        assert_refused(
            session,
            LeaveBehind(character_id=LEAD),
            "party.leave_behind.employs_retainers",
            character=LEAD,
            retainers=(MAGE,),
        )
        assert_maps_agree(session)
        # A dead retainer is still employed, so they go first.
        fell(session, MAGE)
        assert codes(player(session).town_leave_behind_rejections[LEAD]) == ["party.leave_behind.employs_retainers"]
        run(session, LeaveBehind(character_id=MAGE))
        run(session, LeaveBehind(character_id=LEAD))
        assert ids(session) == [THIEF, CLERIC, FIRST_JOINED]

    def test_a_player_character_always_stands_afterwards(self):
        session = town()
        hire(session, MAGE, THIEF)
        fell(session, LEAD)
        petrify(session, CLERIC)
        run(session, LeaveBehind(character_id=LEAD))
        run(session, MakePlayerCharacter(member_id=MAGE))
        run(session, LeaveBehind(character_id=THIEF))
        assert_refused(
            session, LeaveBehind(character_id=MAGE), "party.leave_behind.last_player_character", character=MAGE
        )
        run(session, LeaveBehind(character_id=CLERIC))
        assert_maps_agree(session)

    def test_nobody_leaves_a_body_while_only_a_retainer_stands(self):
        session = lone_deserter(town())
        assert_refused(
            session, LeaveBehind(character_id=THIEF), "party.leave_behind.last_player_character", character=THIEF
        )
        assert_maps_agree(session)

    @pytest.mark.parametrize("condition", ["dead", "petrified", "retiring"])
    def test_what_the_adventure_needs_passes_to_a_member_who_stands(self, condition):
        session = session_naming(("carried_item", "rope"))
        grant(session, THIEF, "rope")
        grant(session, THIEF, "sword")
        if condition == "dead":
            fell(session, THIEF)
        elif condition == "petrified":
            petrify(session, THIEF)
        given, removed = run(session, LeaveBehind(character_id=THIEF))
        assert isinstance(given, ItemsGivenEvent)
        assert (given.character_id, given.recipient_id, given.item_ids) == (THIEF, LEAD, ("rope",))
        assert removed.given_to is None
        held_items = [item.template.id for item in session.member(LEAD).inventory.items]
        assert "rope" in held_items and "sword" not in held_items

    def test_a_lasting_modifier_goes_with_the_member(self):
        session = town()
        run(session, ApplyHazard(character_ids=STOCK, effect=TrapEffect(modifier=CURSE)))
        fell(session, THIEF)
        run(session, LeaveBehind(character_id=THIEF))
        run(session, LeaveBehind(character_id=LEAD))
        assert session.ledger.active_on(THIEF) == session.ledger.active_on(LEAD) == []
        assert {effect.target_ref for effect in session.ledger.effects} == {CLERIC, MAGE}
        run(session, RollRecruit())
        recruit_class = next(iter(player(session).town_enrol_recruit_rejections))
        run(
            session,
            EnrolRecruit(name="Ysolde", class_id=recruit_class, alignment="lawful"),
        )
        assert session.ledger.active_on(ids(session)[-1]) == []

    def test_a_refusal_leaves_the_recruit_waiting(self):
        session = held(lone_deserter(town()))
        waiting = session.town_recruit
        assert_refused(
            session, LeaveBehind(character_id=THIEF), "party.leave_behind.last_player_character", character=THIEF
        )
        assert session.town_recruit == waiting is not None

    def test_the_table_takes_what_it_wants_first(self):
        session = town()
        run(session, GrantCoins(character_id=THIEF, coins={"gp": 40}))
        run(session, GrantItem(character_id=THIEF, item_id="rope"))
        fell(session, THIEF)
        taking = TakeItems(character_id=LEAD, from_id=THIEF, item_ids=("rope",), coins={"gp": 40})
        run(session, taking)
        run(session, LeaveBehind(character_id=THIEF))
        assert "rope" in [item.template.id for item in session.member(LEAD).inventory.items]

    def test_owed_pay_lapses_and_no_reputation_changes(self):
        session = town()
        hire(session, owed_cp=500)
        fell(session, MAGE)
        purses = [member.inventory.purse.model_copy() for member in session.party.members[:3]]
        assert departed(run(session, LeaveBehind(character_id=MAGE))) == [(MAGE, "left_behind")]
        assert session.hiring.is_empty
        assert [member.inventory.purse for member in session.party.members] == purses

    def test_a_companion_the_member_ran_passes_to_another_player(self):
        session = people_session(PRISONER, ruleset=PLAYER_RUN)
        run(session, JoinParty(character_ref="prisoner"))
        run(session, TakeControl(character_id=THIEF, member_id=FIRST_JOINED))
        fell(session, THIEF)
        events = run(session, LeaveBehind(character_id=THIEF))
        assert [event.code for event in events] == ["session.member.removed", "session.member.control_changed"]
        assert session.party.controller_of(FIRST_JOINED) == LEAD


# ---------------------------------------------------------------------- what the adventure needs


class TestTheHandOverStaysInThePlayersSight:
    """A companion the referee controls has a pack the players can't see, so they receive last."""

    def session(self, leaver: str) -> GameSession:
        """The prisoner, whom the referee controls, walks first, and `leaver` has the rope the adventure needs."""
        adventure = with_people(adventure_naming(("carried_item", "rope")), PRISONER)
        session = GameSession.new(build_party(), adventure, seed=SEED)
        run(session, JoinParty(character_ref="prisoner"))
        run(session, ReorderParty(order=(FIRST_JOINED, *STOCK)))
        grant(session, leaver, "rope")
        assert [companion.id for companion in player(session).companions] == [FIRST_JOINED]
        return session

    def recipients(self, events) -> list[str]:
        return [event.recipient_id for event in events if isinstance(event, ItemsGivenEvent)]

    def test_a_deserter_s_rope_goes_to_a_member_the_players_see(self):
        session = self.session(MAGE)
        hire(session)
        assert self.recipients(run(session, CheckLoyalty(member_id=MAGE, modifier=-12))) == [LEAD]

    def test_a_member_left_behind_passes_theirs_to_a_member_the_players_see(self):
        session = self.session(THIEF)
        fell(session, THIEF)
        assert self.recipients(run(session, LeaveBehind(character_id=THIEF))) == [LEAD]

    def test_a_member_who_can_t_act_comes_before_a_companion_the_players_don_t_see(self):
        session = self.session(THIEF)
        fell(session, THIEF, CLERIC, MAGE)
        run(session, SetMemberCondition(character_id=LEAD, condition="paralysed"))
        assert self.recipients(run(session, LeaveBehind(character_id=THIEF))) == [LEAD]

    def test_that_companion_receives_when_nobody_else_can(self):
        session = self.session(THIEF)
        fell(session, LEAD, CLERIC, MAGE)
        # Every play command leaves a player character standing, and that one receives, so ask the helper itself.
        events = _hand_over_needed(session, session.member(THIEF))
        assert self.recipients(events) == [FIRST_JOINED]


# ---------------------------------------------------------------------- the last member standing leaves


class TestTheLastMemberStandingLeaves:
    """A party with nobody standing has lost, whatever play removed the last one who stood (#953)."""

    def home_with_a_disloyal_retainer(self, ruleset: Ruleset, *others: str) -> GameSession:
        session = town(ruleset)
        hire(session)
        run(session, EnterDungeon(dungeon_id="delve"))
        run(session, TravelToTown())
        for member_id in others:
            petrify(session, member_id) if member_id == LEAD else fell(session, member_id)
        assert session.mode is SessionMode.TOWN
        # The score drops only now, so no check in peril fails before the settlement. Its 2d6 roll is over 2.
        run(session, SetRetainer(member_id=MAGE, loyalty=2))
        return session

    @pytest.mark.parametrize("ruleset", TABLES)
    def test_a_retainer_who_quits_ends_the_game(self, ruleset):
        session = self.home_with_a_disloyal_retainer(ruleset, LEAD, THIEF, CLERIC)

        events = run(session, SettleRetainers())

        assert departed(events) == [(MAGE, "quit")]
        assert isinstance(events[-1], GameOverEvent) and events[-1].cause == "party_fallen"
        assert session.mode is SessionMode.GAME_OVER
        for command in (RollRecruit(), EnrolRecruit(**FIGHTER)):
            assert codes(session.execute(command).rejections) == ["session.command.wrong_mode"]
        loaded = load_game(json.loads(json.dumps(save_game(session))))
        assert loaded.mode is SessionMode.GAME_OVER

    def test_the_game_goes_on_while_anybody_stands(self):
        session = self.home_with_a_disloyal_retainer(Ruleset(), LEAD, THIEF)
        assert departed(run(session, SettleRetainers())) == [(MAGE, "quit")]
        assert session.mode is SessionMode.TOWN

    def test_a_promotion_before_the_settlement_keeps_the_game_going(self):
        session = self.home_with_a_disloyal_retainer(Ruleset(), LEAD, THIEF, CLERIC)
        run(session, PromoteRetainer(member_id=MAGE))
        assert session.mode is SessionMode.TOWN and MAGE in ids(session)

    def test_a_dismissal_of_the_last_one_standing_is_refused(self):
        session = self.home_with_a_disloyal_retainer(Ruleset(), LEAD, THIEF, CLERIC)
        assert_refused(session, DismissRetainer(member_id=MAGE), "party.remove.last_standing", character=MAGE)
        assert session.mode is SessionMode.TOWN

    def test_a_referee_s_removal_keeps_its_own_rule(self):
        session = town()
        fell(session, *STOCK)
        assert session.mode is SessionMode.GAME_OVER
        run(session, PlaceParty(location=PartyLocation(kind="town")))
        assert_refused(session, RemoveMember(character_id=THIEF), "party.remove.last_standing", character=THIEF)
        # The referee put the party back into play, so it may enrol somebody.
        run(session, RollRecruit())
        assert session.mode is SessionMode.TOWN


# ---------------------------------------------------------------------- the recruit


class TestRollRecruit:
    def test_it_takes_a_day_and_rolls_on_its_own_stream_by_the_ruleset(self):
        for method in ("3d6", "4d6_drop_lowest"):
            session = town(Ruleset(ability_score_method=method))
            before = stream_states(session)
            events = run(session, RollRecruit())
            assert session.clock.rounds == ROUNDS_PER_DAY
            rolled = events[-1]
            assert isinstance(rolled, RecruitRolledEvent)
            assert rolled.ability_rolls == session.town_recruit == player(session).town_recruit.ability_rolls
            assert bool(rolled.ability_rolls.dropped) == (method == "4d6_drop_lowest")
            assert set(stream_states(session)) - set(before) >= {RECRUIT_STREAM}
            assert player_copy(rolled) == rolled
            scores = rolled.ability_rolls.scores
            assert f"STR {scores[AbilityScore.STR]}, INT {scores[AbilityScore.INT]}" in format_message(rolled)

    def test_a_new_roll_replaces_the_one_who_waits_and_nothing_else_does(self):
        session = town()
        run(session, RollRecruit())
        first = session.town_recruit
        for command in (EnterDungeon(dungeon_id="delve"), TravelToTown(), SeekRetainers(), Rest(kind="day")):
            run(session, command)
            assert session.town_recruit == first
            assert player(session).town_recruit is not None
        run(session, RollRecruit())
        assert session.town_recruit is not None and session.town_recruit != first

    def test_a_recruit_isn_t_a_copy_of_a_character_made_from_the_session_s_seed(self):
        creation = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        heroes = [
            create_character(name=name, class_id="fighter", alignment="lawful", ruleset=Ruleset(), stream=creation)
            for name in ("Hild", "Orm")
        ]
        party = Party(members=[hero.character for hero in heroes])
        session = GameSession.new(party, build_adventure(wandering_chance=0), seed=7)
        for hero in heroes:
            run(session, RollRecruit())
            assert session.town_recruit is not None
            assert session.town_recruit.scores != hero.ability_rolls.scores
        assert CHARACTER_CREATION_STREAM not in stream_states(session)


class TestEnrolRecruit:
    def test_the_character_is_the_one_creation_makes_from_the_same_scores_and_stream(self):
        rules = Ruleset(hp_reroll_at_first_level=True, max_hp_at_first_level=False)
        choices = {"name": "Ysolde", "class_id": "magic_user", "alignment": "neutral", "starting_spell_ids": ("sleep",)}
        session = town(rules)
        run(session, RollRecruit())
        events = run(session, EnrolRecruit(**choices))

        stream = RngStreams(master_seed=SEED).get(RECRUIT_STREAM)
        expected = create_character(**choices, ruleset=rules, stream=stream).character

        assert events == [
            MemberAddedEvent(
                character_id="character-0005",
                name="Ysolde",
                class_id="magic_user",
                level=1,
                kind="player_character",
                controller_id="character-0005",
            )
        ]
        member = session.party.members[-1]
        ready = (MemorizedSpell(spell_id="sleep"),)
        assert member == expected.model_copy(update={"id": "character-0005", "memorized_spells": ready})
        assert member.inventory.purse.gp >= 30 and member.inventory.items == []
        assert session.party.kind_of(member.id) is MemberKind.PLAYER_CHARACTER
        assert session.town_recruit is None
        assert session.clock.rounds == ROUNDS_PER_DAY, "enrolling takes no time"

    def test_the_first_level_hit_point_rules_apply(self):
        session = held(town(Ruleset(max_hp_at_first_level=True)))
        run(session, EnrolRecruit(**FIGHTER))
        assert session.party.members[-1].max_hp == 8

    def test_the_new_member_buys_gear_and_goes_on_the_adventure(self):
        session = held(town())
        run(session, EnrolRecruit(**FIGHTER))
        run(session, PurchaseEquipment(character_id="character-0005", item_ids=("dagger",)))
        run(session, EquipItem(character_id="character-0005", item_id="dagger"))
        run(session, EnterDungeon(dungeon_id="delve"))

    def test_a_new_caster_can_cast_on_the_first_day(self):
        session = held(town(), int=12)
        choices = {"name": "Ysolde", "class_id": "magic_user", "alignment": "neutral"}
        run(session, EnrolRecruit(**choices, starting_spell_ids=("shield",)))
        run(session, CastSpell(character_id="character-0005", spell_id="shield", mode="shield"))
        assert session.party.members[-1].memorized_spells == ()

    def test_every_choice_reaches_the_sheet(self):
        session = held(town(), int=13, wis=12)
        command = EnrolRecruit(
            name="Ysolde",
            class_id="elf",
            alignment="chaotic",
            adjustment=AbilityAdjustment(lowered={"wis": 2}, raised={"int": 1}),
            starting_spell_ids=("sleep",),
            extra_languages=("dragon",),
        )
        run(session, command)
        member = session.party.members[-1]
        assert (member.scores[AbilityScore.INT], member.scores[AbilityScore.WIS]) == (14, 10)
        assert (member.alignment, member.spell_book, member.extra_languages) == ("chaotic", ("sleep",), ("dragon",))

    @pytest.mark.parametrize(
        ("fields", "code", "params"),
        [
            ({"class_id": "wizard"}, "creation.class.unknown", {"class": "wizard"}),
            ({"class_id": "normal_human"}, "creation.class.unknown", {"class": "normal_human"}),
            (
                {"class_id": "dwarf"},
                "creation.class.requirements_not_met",
                {"class": "dwarf", "ability": "con", "minimum": 9, "score": 8},
            ),
            (
                {"adjustment": AbilityAdjustment(lowered={"int": 2}, raised={"dex": 1})},
                "creation.adjustment.raise_not_prime_requisite",
                {"ability": "dex"},
            ),
            ({"starting_spell_ids": ("sleep",)}, "magic.book.not_arcane", {"class": "fighter"}),
            ({"extra_languages": ("elvish",)}, "creation.languages.too_many", {"allowed": 0, "chosen": 1}),
        ],
        ids=["unknown", "level_zero", "requirements", "trade", "spells", "languages"],
    )
    def test_each_illegal_choice_is_refused_and_the_recruit_keeps_waiting(self, fields, code, params):
        session = held(town(), con=8)
        assert_refused(session, EnrolRecruit(**{**FIGHTER, **fields}), code, **params)
        assert RECRUIT_STREAM not in stream_states(session)
        assert session.town_recruit is not None

    def test_the_languages_go_by_the_int_the_trade_leaves(self):
        session = held(town(), int=13, str=12)
        trade = AbilityAdjustment(lowered={"int": 2}, raised={"str": 1})
        command = EnrolRecruit(**FIGHTER, adjustment=trade, extra_languages=("elvish",))
        assert_refused(session, command, "creation.languages.too_many", allowed=0, chosen=1)

    def test_nobody_waits(self):
        assert_refused(town(), EnrolRecruit(**FIGHTER), "town.recruit.none_held")
        assert player(town()).town_enrol_recruit_rejections == {}

    def test_a_blank_name_doesn_t_build(self):
        for name in ("", "  "):
            with pytest.raises(ValidationError):
                EnrolRecruit(**{**FIGHTER, "name": name})

    def test_a_spell_the_adventure_adds_is_offered_and_accepted(self):
        session = held(town())
        spell = session.effective_spells.get("sleep").model_copy(update={"id": "drowse", "name": "Drowse"})
        adventure = build_adventure(wandering_chance=0).model_copy(update={"spells": (spell,)})
        session = held(GameSession.new(build_party(), adventure, seed=SEED))
        view = player(session)
        (option,) = [option for option in view.town_recruit.classes if option.class_id == "magic_user"]
        assert "drowse" in option.starting_spell_ids and view.spell_names["drowse"] == "Drowse"
        command = EnrolRecruit(**{**FIGHTER, "class_id": "magic_user"}, starting_spell_ids=("drowse",))
        run(session, command)

    @pytest.mark.parametrize("ruleset", TABLES)
    def test_a_party_with_no_player_character_standing_enrols_and_the_deserter_leaves(self, ruleset):
        session = lone_deserter(town(ruleset))
        run(session, RollRecruit())
        assert_maps_agree(session)
        held(session)
        events = run(session, EnrolRecruit(**FIGHTER))
        assert [event.code for event in events][:1] == ["session.member.added"]
        assert departed(events) == [(MAGE, "deserted")]
        for body in (LEAD, THIEF, CLERIC):
            run(session, LeaveBehind(character_id=body))
        assert ids(session) == ["character-0005"]
        run(session, EnterDungeon(dungeon_id="delve"))

    def test_the_member_patterns_hear_an_enrolment_and_a_leaving(self):
        adventure = with_people(
            build_adventure(wandering_chance=0),
            triggers=(
                TriggerSpec(
                    id="joined",
                    when=MemberJoinedPattern(kind="player_character"),
                    consequences=(SetFlag(key="joined", value=True),),
                ),
                TriggerSpec(
                    id="left",
                    when=MemberLeftPattern(reason="left_behind"),
                    consequences=(SetFlag(key="left", value=True),),
                ),
            ),
        )
        session = GameSession.new(build_party(), adventure, seed=SEED)
        session.register_listener(Interpreter(session))
        run(held(session), EnrolRecruit(**FIGHTER))
        assert session.fired_triggers == ["joined"]
        fell(session, LEAD)
        run(session, LeaveBehind(character_id=LEAD))
        assert session.fired_triggers == ["joined", "left"]


class TestThePartysSize:
    def test_the_living_player_characters_count_and_nobody_else(self):
        session = held(town(max_size=2))
        hire(session, MAGE)
        params = {"player_characters": 3, "limit": 2}
        assert_refused(session, RollRecruit(), "town.recruit.party_full", **params)
        assert_refused(session, EnrolRecruit(**FIGHTER), "town.recruit.party_full", **params)
        assert_maps_agree(session)
        petrify(session, CLERIC)
        assert codes(player(session).town_roll_recruit_rejections) == ["town.recruit.party_full"], "a statue lives"
        fell(session, LEAD)
        assert player(session).town_roll_recruit_rejections[0].params == {"player_characters": 2, "limit": 2}
        fell(session, THIEF)
        assert_maps_agree(session)
        run(session, EnrolRecruit(**FIGHTER))
        assert_refused(session, RollRecruit(), "town.recruit.party_full", player_characters=2, limit=2)

    def test_an_adventure_with_no_number_sets_no_limit(self):
        for session in (town(), town(max_size=None)):
            for _ in range(8):
                run(held(session), EnrolRecruit(**FIGHTER))
            assert player(session).town_roll_recruit_rejections == ()

    def test_nothing_else_reads_it(self):
        adventure = with_people(build_adventure(wandering_chance=0), PRISONER).model_copy(
            update={"party": PartySpec(min_level=1, max_level=1, max_size=1)}
        )
        session = GameSession.new(build_party(), adventure, seed=SEED)
        run(session, JoinParty(character_ref="prisoner"))


class TestTheRecruitView:
    def test_it_has_the_scores_and_what_every_class_asks(self):
        session = held(town(), int=14, con=8, wis=11)
        view = player(session).town_recruit
        assert view.ability_rolls.scores[AbilityScore.INT] == 14
        classes = {option.class_id: option for option in view.classes}
        assert "normal_human" not in classes and list(classes) == list(player(session).town_enrol_recruit_rejections)
        assert codes(classes["dwarf"].rejections) == ["creation.class.requirements_not_met"]
        assert classes["fighter"].rejections == ()
        assert (classes["magic_user"].starting_spell_count, classes["fighter"].starting_spell_count) == (1, 0)
        assert "sleep" in classes["magic_user"].starting_spell_ids and classes["cleric"].starting_spell_ids == ()
        assert player(session).spell_names["sleep"] == "Sleep"
        assert classes["fighter"].adjustment.max_points == 3
        assert "elvish" in classes["fighter"].extra_language_ids and "elvish" not in classes["elf"].extra_language_ids
        assert set(classes["fighter"].extra_language_ids) <= set(view.language_names)
        assert view.extra_languages_by_int == {13: 1, 14: 1, 15: 1, 16: 2, 17: 2, 18: 3}

    @pytest.mark.parametrize("class_id", ["cleric", "dwarf", "elf", "fighter", "halfling", "magic_user", "thief"])
    def test_each_offered_choice_is_accepted(self, class_id):
        session = held(town(), int=14)
        (option,) = [option for option in player(session).town_recruit.classes if option.class_id == class_id]
        command = EnrolRecruit(
            name="Ysolde",
            class_id=class_id,
            alignment="neutral",
            starting_spell_ids=option.starting_spell_ids[: option.starting_spell_count],
            extra_languages=option.extra_language_ids[:1],
        )
        run(session, command)

    def test_the_maps_agree_in_every_mode(self):
        for mode in ("town", "exploring"):
            assert_maps_agree(held(session_in(mode), con=8))
        for mode in ("encounter", "battle", "game_over"):
            view = player(held(session_in(mode)))
            assert view.town_recruit is not None
            assert (view.promote_rejections, view.town_leave_behind_rejections) == ({}, {})
            assert (view.town_roll_recruit_rejections, view.town_enrol_recruit_rejections) == ((), {})


# ---------------------------------------------------------------------- saves


class TestSaves:
    def test_a_waiting_recruit_loads_and_plays_the_same_game(self):
        session = town()
        assert session_state(session)["setting_state"]["towns"][session.adventure_state.key]["recruit"] is None
        run(session, RollRecruit())
        document = json.loads(json.dumps(save_game(session)))
        loaded = load_game(document)
        assert loaded.town_recruit == session.town_recruit
        assert save_game(loaded) == document
        assert loaded.view(Visibility.REFEREE).town_recruit == session.town_recruit
        choice = EnrolRecruit(**{**FIGHTER, "class_id": "thief"})
        assert loaded.execute(choice).events == session.execute(choice).events
        assert session_state(loaded) == session_state(session)
        assert session_state(session)["setting_state"]["towns"][session.adventure_state.key]["recruit"] is None

    def test_a_save_from_2_36_0_loads_with_nobody_waiting_and_its_deserter_can_be_promoted(self):
        saved = json.loads((Path(__file__).parent / "saves" / "lone_deserter_2.36.0.json").read_text())
        session = load_game(saved)
        assert session.town_recruit is None and player(session).town_recruit is None
        assert ids(session) == list(STOCK)
        assert_maps_agree(session)
        run(session, PromoteRetainer(member_id=MAGE))
        run(session, TravelToTown())
        assert RECRUIT_STREAM not in stream_states(session)
        run(session, RollRecruit())
        # The save has no state for the stream, so it starts where a new session with that seed starts it.
        fresh = GameSession.new(build_party(), session.adventure, seed=session.streams.master_seed)
        run(fresh, RollRecruit())
        assert session.town_recruit == fresh.town_recruit
        run(session, LeaveBehind(character_id=LEAD))


def test_a_dismissal_and_an_offer_keep_their_rules_for_a_lone_deserter():
    session = lone_deserter(town())
    assert_refused(session, DismissRetainer(member_id=MAGE), "town.retainers.retainer_deserting", character=MAGE)

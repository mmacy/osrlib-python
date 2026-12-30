"""Tests for what the players see of a companion: the whole sheet of one a player controls, and the reduced form of
one the referee controls.

The contract these tests state:

- A companion a player controls has a whole sheet in `PlayerView.party`, like any member.
- A companion the referee controls is absent from `PlayerView.party` and present in `PlayerView.companions` as a
  `CompanionView`: the name, the class or the class the author wrote for the players, the weapon in hand, the armour
  and shield worn, the conditions, and whether they are dead. Nothing the players get states their ability scores,
  alignment, level, experience, spells, pack contents, or hit points: no view, no player's copy of an event, and no
  map keyed by member.
- A change of control in either direction changes the form in the next view.
- `TakeTreasure` puts nothing in such a companion's pack unless the command names them, and the temple takes
  nothing from their purse.

The sweep plants distinctive values on a hidden companion's sheet and searches everything the players get for
them, over a played scenario, both kinds of battle, a save and a load, and fuzzed command sequences. It also checks
that the same search finds every planted value once a player controls the companion, so a search that finds nothing
means that nothing is there.
"""

import json

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from companion_fixtures import (
    CLERIC,
    FIRST_JOINED,
    GUIDE,
    LEAD,
    MAGE,
    PLAYER_RUN,
    PRISONER,
    SEED,
    THIEF,
    people_session,
    with_people,
)
from crawl_fixtures import build_adventure, build_party
from osrlib.core.clock import TimeUnit
from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.events import HitPointsReportedEvent, Visibility
from osrlib.core.items import CoinPurse, ItemInstance, MagicItemInstance, ValuableInstance
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MemorizedSpell
from osrlib.core.tactical import Battlefield
from osrlib.crawl.adventure import CharacterSpec
from osrlib.crawl.battle import preview_battle_round
from osrlib.crawl.commands import (
    AdvanceTime,
    AwardXP,
    BattleDeclaration,
    ClearMemberCondition,
    DamageMember,
    DeclareTacticalRound,
    DropItems,
    EndEncounter,
    EndTacticalTurn,
    EngageBattle,
    EnterDungeon,
    EquipItem,
    Evade,
    GiveItems,
    GrantCoins,
    GrantControl,
    GrantItem,
    GrantValuable,
    HealMember,
    JoinParty,
    LeaveParty,
    LightSource,
    MakePlayerCharacter,
    MoveCombatant,
    MoveParty,
    OfferRetainer,
    PurchaseHealing,
    RemoveItem,
    ReorderParty,
    ResolveBattleRound,
    RevokeControl,
    SeekRetainers,
    SessionMode,
    SetBattlefield,
    SetMemberCondition,
    SetRetainer,
    SpawnMonsters,
    TacticalAction,
    TakeControl,
    TakeTacticalAction,
    TakeTreasure,
    TravelToTown,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.events import (
    CRAWL_EVENT_CLASSES,
    ItemAcquiredEvent,
    MemberAddedEvent,
    ProvisionsEvent,
    XpAwardedEvent,
    player_copy,
)
from osrlib.crawl.party import CompanionRecord, MemberKind, Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.tactical import preview_tactical_area, preview_tactical_declaration, preview_tactical_turn
from osrlib.crawl.views import CompanionView, MemberView, PlayerView
from osrlib.data import load_classes, load_equipment
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game, session_state
from test_add_member import frozen_state, stream_states
from test_crawl_properties import command_strategy
from test_member_control import assert_refused
from test_party_records import members_with_ids

TACTICAL = Ruleset(combat_mode="tactical")
TACTICAL_PLAYER_RUN = Ruleset(combat_mode="tactical", companion_control="player")


def player_view(session: GameSession) -> PlayerView:
    return session.view(Visibility.PLAYER)


def reduced(session: GameSession, member_id: str = FIRST_JOINED) -> CompanionView:
    (found,) = [companion for companion in player_view(session).companions if companion.id == member_id]
    return found


def sheet(session: GameSession, member_id: str = FIRST_JOINED) -> MemberView:
    (found,) = [member for member in player_view(session).party if member.id == member_id]
    return found


def joined(character: CharacterSpec = GUIDE, ruleset: Ruleset | None = None) -> GameSession:
    """A session in town in which `character` has joined the stock party as `FIRST_JOINED`."""
    session = people_session(character, ruleset=ruleset)
    assert session.execute(JoinParty(character_ref=character.id)).accepted
    return session


# ---------------------------------------------------------------------- the two forms


class TestTheReducedView:
    def test_a_companion_the_referee_controls_is_in_companions_and_not_in_party(self):
        session = joined()
        view = player_view(session)
        assert [member.id for member in view.party] == [LEAD, THIEF, CLERIC, MAGE]
        assert [companion.id for companion in view.companions] == [FIRST_JOINED]
        assert view.marching_order == (LEAD, THIEF, CLERIC, MAGE, FIRST_JOINED)

    def test_the_reduced_form_has_exactly_what_the_party_can_observe(self):
        assert set(CompanionView.model_fields) == {
            "id",
            "ordered_by",
            "name",
            "class_id",
            "class_name",
            "wielded",
            "worn_armour",
            "shield",
            "conditions",
            "dead",
        }
        session = joined()
        companion = reduced(session)
        assert (companion.id, companion.name) == (FIRST_JOINED, "Brenna")
        assert companion.ordered_by is None
        assert [item["template"]["id"] for item in companion.wielded] == ["sword"]
        assert companion.worn_armour["template"]["id"] == "leather"
        assert companion.shield is None
        assert (companion.conditions, companion.dead) == ((), False)

    def test_a_torch_in_hand_shows_one_torch_and_not_the_pack_s_count(self):
        # Issue 863: `EquipItem` put the whole stack in hand, and the view stated its quantity.
        session = hidden_session(Ruleset(), seed=0)
        assert session.execute(EquipItem(character_id=FIRST_JOINED, item_id="torch")).accepted
        held = reduced(session).wielded
        assert [(item["template"]["id"], item["quantity"]) for item in held if item["template"]["id"] == "torch"] == [
            ("torch", 1)
        ]
        assert leaks(player_view(session).model_dump(mode="json")) == []
        assert session.party.member(FIRST_JOINED).inventory.wielded[-1].quantity == TORCHES, "the pack keeps its count"

    def test_no_stack_in_hand_or_on_shows_a_count(self):
        session = joined()
        inventory = session.party.member(FIRST_JOINED).inventory
        inventory.wielded.append(ItemInstance(template=load_equipment().get("dagger"), quantity=13))
        inventory.wielded.append(
            MagicItemInstance(instance_id="magic-arrows", template_id="arrows_plus_1", identified=True, quantity=17)
        )
        inventory.shield = ItemInstance(template=load_equipment().get("shield"), quantity=9)
        companion = reduced(session)
        assert [item["quantity"] for item in companion.wielded] == [1, 1, 1]
        assert companion.shield is not None and companion.shield["quantity"] == 1
        assert "13" not in json.dumps(companion.model_dump(mode="json"))

    def test_a_player_controlled_companion_s_sheet_keeps_every_count(self):
        session = hidden_session(Ruleset(), seed=0)
        assert session.execute(EquipItem(character_id=FIRST_JOINED, item_id="torch")).accepted
        assert session.execute(GrantControl(member_id=FIRST_JOINED, character_id=LEAD)).accepted
        assert any(item["quantity"] == TORCHES for item in sheet(session).inventory["wielded"])

    def test_the_class_is_the_one_the_author_wrote_for_the_players(self):
        # Brenna is a thief who poses as a fighter, and the view doesn't say that there is anything to tell apart.
        companion = reduced(joined())
        assert (companion.class_id, companion.class_name) == ("fighter", "Fighter")
        assert "thief" not in companion.model_dump_json().lower()

    def test_with_no_class_written_for_the_players_the_class_is_the_companion_s_own(self):
        plain = GUIDE.model_copy(update={"appears_as": None})
        companion = reduced(joined(plain))
        assert (companion.class_id, companion.class_name) == ("thief", "Thief")

    def test_a_companion_from_a_party_s_records_shows_their_own_class(self):
        party = Party(members=members_with_ids(), companions=[CompanionRecord(member_id=MAGE)])
        session = people_session(party=party)
        companion = reduced(session, MAGE)
        assert (companion.name, companion.class_id, companion.class_name) == ("Elara", "magic_user", "Magic-User")

    def test_the_conditions_and_the_death_show(self):
        session = joined()
        assert session.execute(SetMemberCondition(character_id=FIRST_JOINED, condition="asleep")).accepted
        assert reduced(session).conditions == ("asleep",)
        assert session.execute(DamageMember(character_id=FIRST_JOINED, amount=99)).accepted
        companion = reduced(session)
        assert companion.dead is True and "dead" in companion.conditions
        # The body stays in the marching order, as any member's does.
        assert FIRST_JOINED in player_view(session).marching_order

    def test_an_unidentified_magic_weapon_in_hand_is_masked_as_it_is_on_a_sheet(self):
        session = joined()
        member = session.party.member(FIRST_JOINED)
        blade = MagicItemInstance(instance_id="magic-item-7001", template_id="sword_plus_1", base_item_id="sword")
        member.inventory.wielded = [blade]
        (shown,) = reduced(session).wielded
        assert shown["display"] == "a sword with a faint aura"
        assert "sword_plus_1" not in json.dumps(shown)
        assert player_view(session).item_names["magic-item-7001"] == "sword with a faint aura"

    def test_a_view_built_before_the_field_existed_reads_with_no_companions(self):
        dumped = player_view(joined()).model_dump(mode="json")
        del dumped["companions"]
        assert PlayerView.model_validate(dumped).companions == ()

    def test_a_game_with_no_such_companion_has_none(self):
        assert player_view(people_session()).companions == ()
        assert player_view(joined(ruleset=PLAYER_RUN)).companions == ()


class TestAChangeOfControlChangesTheForm:
    def test_a_companion_a_player_controls_has_a_whole_sheet(self):
        session = joined(ruleset=PLAYER_RUN)
        member = sheet(session)
        assert (member.kind, member.controller_id) == (MemberKind.COMPANION, LEAD)
        # The sheet is the true one: the thief she is, with her level and her hit points.
        assert (member.class_id, member.level) == ("thief", 3)
        assert member.max_hp == session.party.member(FIRST_JOINED).max_hp
        assert player_view(session).companions == ()

    def test_granting_control_shows_the_sheet_at_once_and_revoking_hides_it_at_once(self):
        session = joined()
        assert [companion.id for companion in player_view(session).companions] == [FIRST_JOINED]

        assert session.execute(GrantControl(member_id=FIRST_JOINED, character_id=THIEF)).accepted
        view = player_view(session)
        assert view.companions == () and sheet(session).controller_id == THIEF
        assert [member.id for member in view.party] == list(view.marching_order)

        assert session.execute(TakeControl(character_id=CLERIC, member_id=FIRST_JOINED)).accepted
        assert sheet(session).controller_id == CLERIC

        assert session.execute(RevokeControl(member_id=FIRST_JOINED)).accepted
        view = player_view(session)
        assert [companion.id for companion in view.companions] == [FIRST_JOINED]
        assert FIRST_JOINED not in [member.id for member in view.party]

    def test_the_form_follows_the_marching_order(self):
        session = joined()
        assert session.execute(ReorderParty(order=(FIRST_JOINED, MAGE, LEAD, THIEF, CLERIC))).accepted
        view = player_view(session)
        assert view.marching_order == (FIRST_JOINED, MAGE, LEAD, THIEF, CLERIC)
        assert [member.id for member in view.party] == [MAGE, LEAD, THIEF, CLERIC]

    @pytest.mark.parametrize(
        "command",
        [MakePlayerCharacter(member_id=FIRST_JOINED), SetRetainer(member_id=FIRST_JOINED, employer_id=LEAD)],
        ids=["player character", "retainer"],
    )
    def test_a_companion_who_becomes_another_kind_of_member_has_a_sheet(self, command):
        session = joined()
        assert session.execute(command).accepted
        assert player_view(session).companions == ()
        assert sheet(session).class_id == "thief"

    def test_a_retainer_the_referee_runs_keeps_a_sheet(self):
        # The reduced form is for a companion. The players hired a retainer and know the sheet.
        session = people_session()
        assert session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD)).accepted
        assert session.execute(RevokeControl(member_id=MAGE)).accepted
        assert sheet(session, MAGE).controller_id is None
        assert player_view(session).companions == ()

    def test_the_form_survives_a_save_and_a_load(self):
        session = joined()
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert player_view(restored) == player_view(session)
        assert [companion.id for companion in player_view(restored).companions] == [FIRST_JOINED]


class TestTheJoiningEvent:
    def test_the_players_copy_names_the_class_they_see_and_no_level(self):
        session = people_session()
        (event,) = session.execute(JoinParty(character_ref="guide")).events
        assert event.visibility is Visibility.PLAYER
        copy = player_copy(event)
        assert copy == MemberAddedEvent(
            character_id=FIRST_JOINED,
            name="Brenna",
            class_id="fighter",
            level=0,
            kind=MemberKind.COMPANION,
            controller_id=None,
            shown_class_id="fighter",
        )
        assert "thief" not in copy.model_dump_json()
        assert format_message(copy) == "Brenna, a fighter, joins the party as character-0005, a companion."
        # The referee's event has both classes, and its line differs from the players' only in the class.
        assert (event.class_id, event.shown_class_id, event.level) == ("thief", "fighter", 3)
        assert format_message(event) == "Brenna, a thief, joins the party as character-0005, a companion."

    def test_a_companion_who_poses_as_nothing_still_has_the_marker_and_no_level(self):
        # The class the players see is the companion's own, so only the marker says the level is meaningless.
        session = people_session(PRISONER)
        (event,) = session.execute(JoinParty(character_ref="prisoner")).events
        copy = player_copy(event)
        assert (copy.class_id, copy.shown_class_id, copy.level) == ("cleric", "cleric", 0)
        assert format_message(copy) == "Ansel, a cleric, joins the party as character-0005, a companion."

    def test_the_players_copy_of_a_companion_a_player_controls_is_the_whole_event(self):
        session = people_session(ruleset=PLAYER_RUN)
        (event,) = session.execute(JoinParty(character_ref="guide")).events
        assert player_copy(event) == event
        assert (event.class_id, event.level, event.shown_class_id) == ("thief", 3, None)

    def test_an_event_from_before_the_field_existed_copies_unchanged(self):
        old = MemberAddedEvent(character_id=LEAD, name="Brakk", class_id="fighter", level=1)
        assert old.shown_class_id is None
        assert player_copy(old) == old


# ---------------------------------------------------------------------- the maps keyed by member


class TestTheMemberMaps:
    def test_the_offers_a_member_could_make_have_no_entry_for_the_companion(self):
        from osrlib.crawl._hiring import _offer_rejections
        from test_hiring import stand

        session = joined()
        applicant = stand(session)
        # The session knows whether the companion could hire, but the players don't see the companion's sheet.
        assert FIRST_JOINED in _offer_rejections(session)
        offers = player_view(session).town_offer_rejections
        assert LEAD in offers and applicant.id in offers[LEAD]
        assert FIRST_JOINED not in offers
        assert session.execute(GrantControl(member_id=FIRST_JOINED, character_id=LEAD)).accepted
        assert FIRST_JOINED in player_view(session).town_offer_rejections

    def test_no_map_of_what_a_member_could_do_has_an_entry_for_the_companion(self):
        session = joined()
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        view = player_view(session)
        assert set(view.search_rejections) and FIRST_JOINED not in view.search_rejections
        maps = _member_keyed_maps(view.model_dump(mode="json"))
        assert len(maps) > 4
        naming = {entry["path"] for entry in maps if FIRST_JOINED in entry["value"]}
        # Whom a member could take from and whom a member could wake: the companion can be either, as anyone can. And
        # who can be promoted, which reads the kind of each member and who stands, and nothing of a sheet.
        assert naming == {"take_items_rejections", "wake_member_rejections", "promote_rejections"}

    def test_the_temple_s_maps_have_no_entry_for_the_companion(self):
        session = joined()
        assert session.execute(DamageMember(character_id=FIRST_JOINED, amount=1)).accepted
        view = player_view(session)
        assert set(view.town_healing_rejections) == {LEAD, THIEF, CLERIC, MAGE}
        assert FIRST_JOINED not in view.town_healing_caster_levels
        assert FIRST_JOINED not in view.town_healing_mode_rejections

    def test_the_companion_is_no_taker_and_no_waker(self):
        session = joined()
        view = player_view(session)
        assert set(view.take_items_rejections) == {LEAD, THIEF, CLERIC, MAGE, FIRST_JOINED}
        for takers in view.take_items_rejections.values():
            assert FIRST_JOINED not in takers
        for wakers in view.wake_member_rejections.values():
            assert FIRST_JOINED not in wakers

    def test_the_effects_show_the_light_the_companion_carries_and_nothing_else(self):
        session = joined()
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        for item_id, quantity in (("torch", 6), ("tinder_box", 1)):
            assert session.execute(GrantItem(character_id=FIRST_JOINED, item_id=item_id, quantity=quantity)).accepted
        for _ in range(20):
            lit = session.execute(LightSource(character_id=FIRST_JOINED, item_id="torch"))
            if any(event.code == "exploration.light.lit" for event in lit.events):
                break
        assert session.execute(SetMemberCondition(character_id=FIRST_JOINED, condition="paralysed", rounds=30)).accepted
        on_companion = [effect for effect in player_view(session).effects if effect.character_id == FIRST_JOINED]
        assert [(effect.kind, effect.light_source) for effect in on_companion] == [("light", "torch")]
        # The condition itself shows, as it does on anyone the party can see.
        assert reduced(session).conditions == ("paralysed",)
        referee_effects = [effect for effect in session.ledger.effects if effect.target_ref == FIRST_JOINED]
        assert len(referee_effects) > len(on_companion)

    def test_continual_light_identifies_the_companion_without_showing_their_other_effects(self):
        session = joined()
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        assert not session.party_light()[0]
        assert session.execute(SetMemberCondition(character_id=FIRST_JOINED, condition="paralysed", rounds=30)).accepted
        session.ledger.attach(
            EffectDefinition(kind="continual_light", params={"brightness": "daylight", "radius_feet": 30}),
            FIRST_JOINED,
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
        )
        view = player_view(session)
        assert session.party_light()[0] and view.party_light == "carried" and view.supplies.light_permanent
        assert any(companion.id == FIRST_JOINED for companion in view.companions)
        (light,) = [effect for effect in view.effects if effect.character_id == FIRST_JOINED]
        assert (light.kind, light.light_radius_feet) == ("continual_light", 30)
        assert light.remaining_rounds is None and light.light_source is None

    def test_the_names_the_view_gives_cover_what_shows_and_not_the_pack(self):
        session = joined()
        assert session.execute(GrantItem(character_id=FIRST_JOINED, item_id="garlic")).accepted
        names = player_view(session).item_names
        assert "sword" in names and "leather" in names
        assert "garlic" not in names and "rope" not in names

    def test_an_encounter_offers_no_orders_for_the_companion(self):
        session = joined()
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        assert session.execute(SpawnMonsters(template_id="skeleton", count_fixed=2, distance_feet=30)).accepted
        encounter = player_view(session).encounter
        assert FIRST_JOINED not in encounter.ready_items and set(encounter.ready_items) == {LEAD, THIEF, CLERIC, MAGE}
        assert FIRST_JOINED not in encounter.turn_undead_rejections
        assert session.execute(EngageBattle()).accepted
        encounter = player_view(session).encounter
        # They fight in the ranks like anyone, and the referee declares for them.
        assert FIRST_JOINED in encounter.declarers
        assert FIRST_JOINED in [member_id for row in encounter.ranks for member_id in row]
        assert FIRST_JOINED not in encounter.can_hide and FIRST_JOINED not in encounter.can_back_stab
        assert FIRST_JOINED not in encounter.ready_items
        assert FIRST_JOINED not in encounter.turn_undead_rejections
        assert {LEAD, THIEF, CLERIC, MAGE} <= set(encounter.turn_undead_rejections)


def _member_keyed_maps(dumped: dict, path: str = "") -> list[dict]:
    """Every dict in a dumped view whose name ends in `_rejections`, with the path it was found at."""
    found = []
    for key, value in dumped.items():
        here = f"{path}.{key}" if path else key
        if isinstance(value, dict):
            if key.endswith("_rejections"):
                found.append({"path": here, "value": value})
            found.extend(_member_keyed_maps(value, here))
    return found


# ---------------------------------------------------------------------- hit points


def hit_points_events(result, member_id: str) -> list[HitPointsReportedEvent]:
    return [
        event for event in result.events if isinstance(event, HitPointsReportedEvent) and event.target_id == member_id
    ]


class TestHitPoints:
    def test_the_session_reports_no_hit_points_for_a_companion_the_referee_controls(self):
        session = joined()
        for command in (
            DamageMember(character_id=FIRST_JOINED, amount=2),
            HealMember(character_id=FIRST_JOINED, amount=1),
        ):
            reports = hit_points_events(session.execute(command), FIRST_JOINED)
            assert reports and all(event.visibility is Visibility.REFEREE for event in reports)

    def test_it_reports_them_for_a_companion_a_player_controls(self):
        session = joined(ruleset=PLAYER_RUN)
        reports = hit_points_events(session.execute(DamageMember(character_id=FIRST_JOINED, amount=2)), FIRST_JOINED)
        assert reports and all(event.visibility is Visibility.PLAYER for event in reports)

    def test_the_reports_follow_a_change_of_control(self):
        session = joined()
        assert session.execute(GrantControl(member_id=FIRST_JOINED, character_id=LEAD)).accepted
        shown = hit_points_events(session.execute(DamageMember(character_id=FIRST_JOINED, amount=1)), FIRST_JOINED)
        assert all(event.visibility is Visibility.PLAYER for event in shown)
        assert session.execute(RevokeControl(member_id=FIRST_JOINED)).accepted
        hidden = hit_points_events(session.execute(DamageMember(character_id=FIRST_JOINED, amount=1)), FIRST_JOINED)
        assert all(event.visibility is Visibility.REFEREE for event in hidden)

    def test_the_other_members_reports_are_unchanged(self):
        session = joined()
        reports = hit_points_events(session.execute(DamageMember(character_id=LEAD, amount=2)), LEAD)
        assert reports and all(event.visibility is Visibility.PLAYER for event in reports)

    def test_the_events_that_state_the_sheet_go_to_the_referee(self):
        session = joined()
        granted = session.execute(GrantItem(character_id=FIRST_JOINED, item_id="garlic"))
        (acquired,) = [event for event in granted.events if isinstance(event, ItemAcquiredEvent)]
        assert acquired.visibility is Visibility.REFEREE
        removed = session.execute(RemoveItem(character_id=FIRST_JOINED, item_id="garlic"))
        assert all(event.visibility is Visibility.REFEREE for event in removed.events)
        awarded = session.execute(AwardXP(character_id=FIRST_JOINED, amount=40))
        (award,) = [event for event in awarded.events if isinstance(event, XpAwardedEvent)]
        assert award.visibility is Visibility.REFEREE
        # The same grant to a member whose sheet the players see is theirs to read.
        (shown,) = session.execute(GrantItem(character_id=LEAD, item_id="garlic")).events
        assert shown.visibility is Visibility.PLAYER


# ---------------------------------------------------------------------- treasure and the temple


def pile_of_gold(session: GameSession, gp: int = 60) -> None:
    """Have the leader drop `gp` gold pieces on the party's cell, in the delve."""
    if session.mode is SessionMode.TOWN:
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
    assert session.execute(GrantCoins(character_id=LEAD, coins={"gp": gp})).accepted
    assert session.execute(DropItems(character_id=LEAD, coins={"gp": gp})).accepted


def gold(session: GameSession, member_id: str) -> int:
    return session.party.member(member_id).inventory.purse.gp


class TestTakeTreasure:
    def test_an_unnamed_haul_passes_the_companion_by(self):
        session = joined()
        pile_of_gold(session, 60)
        result = session.execute(TakeTreasure(feature_id="pile"))
        assert result.accepted
        assert gold(session, FIRST_JOINED) == 0
        assert [gold(session, member_id) for member_id in (LEAD, THIEF, CLERIC, MAGE)] == [15, 15, 15, 15]
        takers = [event.character_id for event in result.events if isinstance(event, ItemAcquiredEvent)]
        assert takers == [LEAD, THIEF, CLERIC, MAGE]

    def test_a_companion_a_player_controls_takes_a_share(self):
        session = joined(ruleset=PLAYER_RUN)
        pile_of_gold(session, 60)
        assert session.execute(TakeTreasure(feature_id="pile")).accepted
        assert [gold(session, member_id) for member_id in (LEAD, THIEF, CLERIC, MAGE, FIRST_JOINED)] == [12] * 5

    def test_the_command_can_name_the_companion(self):
        session = joined()
        pile_of_gold(session, 60)
        result = session.execute(TakeTreasure(feature_id="pile", recipient_id=FIRST_JOINED))
        assert result.accepted
        assert gold(session, FIRST_JOINED) == 60
        # The party watched them take it, so the players see the event.
        (acquired,) = [event for event in result.events if isinstance(event, ItemAcquiredEvent)]
        assert (acquired.character_id, acquired.visibility) == (FIRST_JOINED, Visibility.PLAYER)

    def test_with_only_the_companion_standing_an_unnamed_take_is_refused_at_no_cost(self):
        session = joined()
        pile_of_gold(session, 60)
        for member_id in (LEAD, THIEF, CLERIC, MAGE):
            assert session.execute(DamageMember(character_id=member_id, amount=99)).accepted
        assert session.mode is SessionMode.EXPLORING, "the companion stands, so the game goes on"
        assert_refused(session, TakeTreasure(feature_id="pile"), "exploration.treasure.no_carrier")
        assert session.execute(TakeTreasure(feature_id="pile", recipient_id=FIRST_JOINED)).accepted
        assert gold(session, FIRST_JOINED) == 60

    def test_a_party_with_no_such_companion_takes_treasure_as_before(self):
        with_companion, without = joined(ruleset=PLAYER_RUN), people_session(GUIDE)
        for session in (with_companion, without):
            pile_of_gold(session, 60)
            assert session.execute(TakeTreasure(feature_id="pile")).accepted
        assert [gold(without, member_id) for member_id in (LEAD, THIEF, CLERIC, MAGE)] == [15, 15, 15, 15]


class TestTheTemple:
    def test_the_party_s_funds_leave_out_the_companion_s_purse(self):
        session = joined()
        assert session.execute(GrantCoins(character_id=LEAD, coins={"gp": 40})).accepted
        assert session.execute(GrantCoins(character_id=FIRST_JOINED, coins={"gp": 500})).accepted
        assert player_view(session).town_healing_funds_gp == 40
        assert session.execute(GrantControl(member_id=FIRST_JOINED, character_id=LEAD)).accepted
        assert player_view(session).town_healing_funds_gp == 540

    def test_the_temple_takes_nothing_from_the_companion_even_for_their_own_cure(self):
        session = joined()
        assert session.execute(GrantCoins(character_id=LEAD, coins={"gp": 400})).accepted
        assert session.execute(GrantCoins(character_id=FIRST_JOINED, coins={"gp": 500})).accepted
        assert session.execute(DamageMember(character_id=FIRST_JOINED, amount=1)).accepted
        result = session.execute(PurchaseHealing(character_id=FIRST_JOINED, service="cure_light_wounds"))
        assert result.accepted, result.rejections
        assert gold(session, FIRST_JOINED) == 500
        assert gold(session, LEAD) < 400

    def test_a_fee_the_others_cannot_pay_is_refused_whatever_the_companion_carries(self):
        session = joined()
        assert session.execute(GrantCoins(character_id=FIRST_JOINED, coins={"gp": 5000})).accepted
        assert session.execute(DamageMember(character_id=LEAD, amount=1)).accepted
        assert_refused_code(
            session,
            PurchaseHealing(character_id=LEAD, service="cure_light_wounds"),
            "items.purchase.insufficient_funds",
        )


def assert_refused_code(session: GameSession, command, code: str) -> None:
    """The command is refused with `code`, whatever its params, and changes nothing."""
    state, streams = frozen_state(session), stream_states(session)
    result = session.execute(command)
    assert [rejection.code for rejection in result.rejections] == [code]
    assert (frozen_state(session), stream_states(session)) == (state, streams)


# ---------------------------------------------------------------------- the sweep

HIDDEN_ONE = CharacterSpec(
    id="the-hidden-one",
    name="Corwin",
    class_id="elf",
    level=5,
    scores={"str": 17, "int": 16, "wis": 15, "dex": 14, "con": 13, "cha": 12},
    alignment="chaotic",
    item_ids=("chainmail", "sword"),
    appears_as="fighter",
)
"""An elf who poses as a fighter. Only the elf has a score above 13 or is chaotic, so those values name the sheet."""

HP_NOW, HP_MAX = 1_000_773_100, 1_000_883_170
"""The hidden hit points: numbers near a billion, which nothing else in these games comes near."""

XP_NOW = load_classes().get("elf").row(5).xp + 777
"""The hidden experience, which has to suit the level, so the sweep looks for it only under a key that states
experience (`EXPERIENCE_KEYS`) and leaves alike numbers elsewhere, like a sum of coins, alone."""

EXPERIENCE_KEYS = frozenset({"xp", "xp_after", "award", "modified_award", "amount", "treasure_xp", "share"})

PLATINUM = 911
"""The platinum pieces in the hidden purse, few enough to carry. The sweep looks for the count under a `pp` key, and
for the purse's value in gold pieces or copper pieces anywhere, since 911 alone turns up by chance."""

TORCHES = 100_321
"""The torches in the hidden pack, a count no party carries and no game reaches by chance, so a supplies figure that
adds them is found. It's small enough that a referee's `RemoveMember` hand-over, which lists a stack's units one by one
in `ItemsGivenEvent.item_ids`, stays cheap, which a count near a billion didn't (issue 866)."""

TORCHES_SLACK = 200
"""How many more torches the other members' packs could add to the count in a supplies figure."""

BURN_ROUNDS = 360
"""The rounds one torch burns, which the supplies' light reserve multiplies a torch count by."""

GEM_GP = 987_654
"""The value of a gem a referee puts in the hidden pack during the delve, the most a valuable can be worth. A return
award that counted it would give each member at least a tenth of it, far more experience than anything else here."""

HIDDEN_TEXT = (
    "chaotic",
    "the-hidden-one",
    "elf",
    "Elf",
    "phantasmal_force",
    "invisibility",
    "garlic",
    "wolfsbane",
    "magic-item-7777",
    "ring_of_fire_resistance",
    "valuable-7777",
    "Star sapphire",
)
"""The strings that are on the hidden sheet and nowhere else: the alignment, the author's id, the true class, the
spells never cast, and what is in the pack. The scenario never has the companion show, give, or drop these."""

SHEET_KEYS = frozenset(
    {
        "scores",
        "alignment",
        "xp",
        "xp_after",
        "current_hp",
        "max_hp",
        "hit_points",
        "hp_lost",
        "memorized_spells",
        "spell_book",
        "preparable_spells",
        "learnable_spells",
        "prepared",
        "inventory",
        "level_after",
        "new_level",
        "award",
        "modified_award",
        "encumbrance",
        "saves",
        "thac0",
        "armour_class",
    }
)
"""The keys that state part of a sheet. No dict the players get that names the companion may have one."""


def plant(session: GameSession, member_id: str = FIRST_JOINED) -> None:
    """Put the distinctive values on the companion's sheet: hit points, experience, spells, and a pack."""
    member = session.party.member(member_id)
    member.max_hp = HP_MAX
    member.current_hp = HP_NOW
    member.xp = XP_NOW
    member.spell_book = ("magic_missile", "phantasmal_force", "invisibility")
    member.memorized_spells = [
        MemorizedSpell(spell_id="magic_missile"),
        MemorizedSpell(spell_id="phantasmal_force"),
        MemorizedSpell(spell_id="invisibility"),
    ]
    member.inventory.purse = CoinPurse(pp=PLATINUM)
    member.inventory.items.append(
        MagicItemInstance(instance_id="magic-item-7777", template_id="ring_of_fire_resistance", identified=True)
    )
    member.inventory.valuables.append(
        ValuableInstance(instance_id="valuable-7777", kind="gem", name="Star sapphire", value_gp=5_000)
    )
    member.inventory.items.append(ItemInstance(template=load_equipment().get("torch"), quantity=TORCHES))


def feed_from_the_companion_alone(session: GameSession) -> None:
    """Take the rations out of every other pack and give the hidden pack 7, so each member's meal is the companion's."""
    for member in session.party.members:
        if member.id != FIRST_JOINED:
            member.inventory.items = [
                item
                for item in member.inventory.items
                if isinstance(item, MagicItemInstance) or item.template.id not in ("rations_standard", "rations_iron")
            ]
    assert session.execute(GrantItem(character_id=FIRST_JOINED, item_id="rations_standard", quantity=7)).accepted


def hidden_session(ruleset: Ruleset | None = None, seed: int = SEED, *, sturdy: bool = False) -> GameSession:
    """A session in town with the hidden one in the party, the values planted, and garlic in the pack.

    With `sturdy` set, the stock members have 60 hit points each, so a fight with goblins ends with them standing.
    """
    session = GameSession.new(
        build_party(), with_people(build_adventure(wandering_chance=0), HIDDEN_ONE), seed=seed, ruleset=ruleset
    )
    if sturdy:
        for member in session.party.members:
            member.max_hp = member.current_hp = 60
    assert session.execute(JoinParty(character_ref=HIDDEN_ONE.id)).accepted
    plant(session)
    assert session.execute(GrantItem(character_id=FIRST_JOINED, item_id="garlic")).accepted
    return session


def _numbers(node, key: str = "") -> list[tuple[str, int]]:
    """Every whole number in a JSON value, with the key it is under, or the key of the list it is in."""
    if isinstance(node, bool):
        return []
    if isinstance(node, int):
        return [(key, node)]
    if isinstance(node, dict):
        return [found for name, value in node.items() for found in _numbers(value, name)]
    if isinstance(node, list):
        return [found for value in node for found in _numbers(value, key)]
    return []


def _dicts_naming(node, member_id: str) -> list[dict]:
    """Every dict in a JSON value that has the member's id as one of its own values."""
    found = []
    if isinstance(node, dict):
        if member_id in [value for value in node.values() if isinstance(value, str)]:
            found.append(node)
        for value in node.values():
            found.extend(_dicts_naming(value, member_id))
    elif isinstance(node, list):
        for value in node:
            found.extend(_dicts_naming(value, member_id))
    return found


def leaks(document: dict, member_id: str = FIRST_JOINED, *, text: tuple[str, ...] = HIDDEN_TEXT) -> list[str]:
    """What a JSON document the players get states of the hidden sheet, as a list of findings, empty when nothing."""
    found = []
    blob = json.dumps(document)
    found.extend(f"text {needle!r}" for needle in text if needle in blob)
    for key, number in _numbers(document):
        if HP_NOW - 5_000 <= number <= HP_MAX + 5_000:
            found.append(f"hit points {number}")
        if key in EXPERIENCE_KEYS and XP_NOW <= number <= XP_NOW + 20_000:
            found.append(f"experience {number}")
        if (key == "pp" and number == PLATINUM) or number in (PLATINUM * 5, PLATINUM * 500):
            found.append(f"purse {number}")
        if TORCHES <= number <= TORCHES + TORCHES_SLACK or BURN_ROUNDS * TORCHES <= number <= BURN_ROUNDS * (
            TORCHES + TORCHES_SLACK
        ):
            found.append(f"torches {number}")
        if key in EXPERIENCE_KEYS and number >= GEM_GP // 10:
            found.append(f"treasure {number}")
    for mapping in _dicts_naming(document, member_id):
        for key in sorted(SHEET_KEYS & set(mapping)):
            found.append(f"key {key!r} beside the member's id")
        if "level" in mapping and mapping["level"] != 0:
            found.append(f"level {mapping['level']}")
        found.extend(_sheet_numbers(mapping, member_id))
    found.extend(f"seen by the member in {key!r}" for key, seers in _seers(document) if member_id in seers)
    return found


def _sheet_numbers(mapping: dict, member_id: str) -> list[str]:
    """What the member's sheet decides in an attack, a save, a move, or a meal that the member made, took, or gave."""
    shown: list[str] = []
    if mapping.get("event_type") == "attack_rolled":
        if mapping.get("attacker_id") == member_id:
            shown.extend(f"attack {key}" for key in ("modifier", "total", "required") if mapping.get(key) is not None)
        if mapping.get("defender_id") == member_id:
            shown.extend(f"defence {key}" for key in ("defender_ac", "required") if mapping.get(key) is not None)
    elif mapping.get("event_type") == "saving_throw_rolled" and mapping.get("target_id") == member_id:
        shown.extend(f"save {key}" for key in ("modifier", "required") if mapping.get(key) is not None)
    elif mapping.get("event_type") == "combatant_moved" and mapping.get("combatant_id") == member_id:
        if mapping.get("movement_left") is not None or mapping.get("cost"):
            shown.append("movement")
    elif mapping.get("event_type") == "provisions":
        # Whether the companion ate from their own pack or went short, and whose pack fed a member, state the pack.
        if mapping.get("character_id") == member_id:
            shown.append(f"provisions {mapping.get('code')}")
        if mapping.get("from_id") == member_id:
            shown.append("ration from the member's pack")
    return shown


def _seers(node) -> list[tuple[str, list]]:
    """Every list of who sees a group in a JSON value."""
    found: list[tuple[str, list]] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "seen_by" and isinstance(value, list):
                found.append((key, value))
            found.extend(_seers(value))
    elif isinstance(node, list):
        for value in node:
            found.extend(_seers(value))
    return found


def players_get(session: GameSession, result=None) -> list[dict]:
    """Everything the players get after a command: the view, and their copy of each event they are shown."""
    documents = [player_view(session).model_dump(mode="json")]
    for event in result.events if result is not None else ():
        if event.visibility is Visibility.PLAYER:
            documents.append(player_copy(event).model_dump(mode="json"))
    return documents


def assert_nothing_leaks(session: GameSession, result=None, *, text: tuple[str, ...] = HIDDEN_TEXT) -> None:
    for document in players_get(session, result):
        found = leaks(document, text=text)
        assert not found, (found, document.get("event_type", "the player view"))


def run(session: GameSession, command, *, text: tuple[str, ...] = HIDDEN_TEXT):
    """Execute a command the session accepts, and check everything the players get from it."""
    result = session.execute(command)
    assert result.accepted, (command, result.rejections)
    assert_nothing_leaks(session, result, text=text)
    return result


class TestTheSweepFindsWhatIsThere:
    def test_the_referee_s_view_has_every_planted_value(self):
        session = hidden_session()
        found = leaks(session.view(Visibility.REFEREE).model_dump(mode="json"))
        # The class's name is on a sheet and not in the save, and the wolfsbane comes later in the scenario.
        for needle in set(HIDDEN_TEXT) - {"Elf", "wolfsbane"}:
            assert f"text {needle!r}" in found, needle
        assert f"hit points {HP_NOW}" in found and f"hit points {HP_MAX}" in found
        assert f"experience {XP_NOW}" in found and f"purse {PLATINUM}" in found and f"torches {TORCHES}" in found

    def test_the_players_view_has_them_once_a_player_controls_the_companion(self):
        session = hidden_session()
        assert leaks(player_view(session).model_dump(mode="json")) == []
        assert session.execute(GrantControl(member_id=FIRST_JOINED, character_id=LEAD)).accepted
        found = leaks(player_view(session).model_dump(mode="json"))
        # The author's id is never the players', whoever controls the companion.
        for needle in set(HIDDEN_TEXT) - {"the-hidden-one", "wolfsbane"}:
            assert f"text {needle!r}" in found, needle
        assert f"hit points {HP_NOW}" in found and f"experience {XP_NOW}" in found and f"purse {PLATINUM}" in found
        assert f"torches {TORCHES}" in found, "the supplies count the pack of a companion a player controls"
        assert "level 5" in found and "key 'scores' beside the member's id" in found
        assert session.execute(RevokeControl(member_id=FIRST_JOINED)).accepted
        assert leaks(player_view(session).model_dump(mode="json")) == []

    def test_the_events_that_state_the_sheet_would_be_found_if_the_players_were_shown_them(self):
        session = hidden_session()
        result = session.execute(AwardXP(character_id=FIRST_JOINED, amount=40))
        damage = session.execute(DamageMember(character_id=FIRST_JOINED, amount=3))
        referee_only = [event for event in (*result.events, *damage.events) if event.visibility is Visibility.REFEREE]
        assert referee_only
        assert any(leaks(event.model_dump(mode="json")) for event in referee_only)

    def test_the_daily_feeding_would_be_found_if_the_players_were_shown_it(self):
        session = hidden_session()
        feed_from_the_companion_alone(session)
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        result = session.execute(AdvanceTime(n=1, unit=TimeUnit.DAY))
        meals = [event for event in result.events if isinstance(event, ProvisionsEvent) and event.kind == "food"]
        found = [leaks(event.model_dump(mode="json")) for event in meals]
        assert any("ration from the member's pack" in each for each in found)
        assert any(
            f"provisions {event.code}" in each
            for event, each in zip(meals, found, strict=True)
            if event.character_id == FIRST_JOINED
        )


class TestTheSweepOverAPlayedScenario:
    def test_nothing_on_the_hidden_sheet_reaches_the_players(self):
        session = hidden_session(sturdy=True)
        assert_nothing_leaks(session)
        # Rulings on the sheet: a grant, a removal, experience, harm, and healing.
        run(session, GrantItem(character_id=FIRST_JOINED, item_id="wolfsbane"))
        run(session, RemoveItem(character_id=FIRST_JOINED, item_id="wolfsbane"))
        for member_id in (LEAD, THIEF, CLERIC, MAGE, FIRST_JOINED):
            run(session, AwardXP(character_id=member_id, amount=100))
        run(session, DamageMember(character_id=FIRST_JOINED, amount=7))
        run(session, HealMember(character_id=FIRST_JOINED, amount=3))
        run(session, GrantCoins(character_id=LEAD, coins={"gp": 300}))
        run(session, PurchaseHealing(character_id=FIRST_JOINED, service="cure_light_wounds"))
        # A level gained, which the players aren't told.
        run(session, AwardXP(character_id=FIRST_JOINED, amount=load_classes().get("elf").row(6).xp))
        # Into the delve, where the day's feeding comes from the companion's pack, which the players aren't told.
        feed_from_the_companion_alone(session)
        run(session, EnterDungeon(dungeon_id="delve"))
        fed = run(session, AdvanceTime(n=1, unit=TimeUnit.DAY))
        meals = [event for event in fed.events if isinstance(event, ProvisionsEvent)]
        assert any(event.from_id == FIRST_JOINED for event in meals), "the companion's rations fed the members"
        # With a light, and what a member does beside them.
        run(session, GrantItem(character_id=LEAD, item_id="torch", quantity=6))
        run(session, GrantItem(character_id=LEAD, item_id="tinder_box"))
        for _ in range(20):
            lit = run(session, LightSource(character_id=LEAD, item_id="torch"))
            if any(event.code == "exploration.light.lit" for event in lit.events):
                break
        run(session, MoveParty(direction=Direction.EAST))
        run(session, GiveItems(character_id=LEAD, recipient_id=FIRST_JOINED, coins={"gp": 2}))
        run(session, SetMemberCondition(character_id=FIRST_JOINED, condition="paralysed", rounds=2))
        run(session, ClearMemberCondition(character_id=FIRST_JOINED, condition="paralysed"))
        run(session, GrantCoins(character_id=LEAD, coins={"gp": 40}))
        run(session, DropItems(character_id=LEAD, coins={"gp": 40}))
        run(session, TakeTreasure(feature_id="pile"))
        # A referee's gem for the companion, which the return award mustn't count.
        run(session, GrantValuable(character_id=FIRST_JOINED, kind="gem", name="Moonstone", value_gp=GEM_GP))
        # Goblins the party runs from, dropping treasure, which the companion keeps.
        run(session, SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=60))
        assert player_view(session).encounter.evade_rejections["treasure"] == ()
        run(session, Evade(drop="treasure"))
        if session.mode is SessionMode.ENCOUNTER:
            run(session, EndEncounter(outcome="departed"))
        # A fight, in which the referee declares for the companion, who goes in front.
        run(session, ReorderParty(order=(FIRST_JOINED, LEAD, THIEF, CLERIC, MAGE)))
        run(session, SpawnMonsters(template_id="goblin", count_fixed=3, distance_feet=20))
        run(session, EngageBattle())
        # The players' preview refuses every order for the companion one way, whatever the sheet would say.
        group = session.encounter.groups[0].id
        for declaration in (
            BattleDeclaration(character_id=FIRST_JOINED, action="cast", spell_id="phantasmal_force"),
            BattleDeclaration(character_id=FIRST_JOINED, action="cast", spell_id="sleep"),
            BattleDeclaration(character_id=FIRST_JOINED, action="attack", target_group_id=group),
        ):
            judged = preview_battle_round(session, [declaration])
            assert [rejection.code for rejection in judged.rejections[FIRST_JOINED]] == [
                "party.control.referee_controls"
            ]
            assert leaks(judged.model_dump(mode="json")) == []
        fought = fight_abstract(session, run)
        assert any(getattr(event, "attacker_id", None) == FIRST_JOINED for event in fought), "the companion fought"
        # A save and a load show the players the same thing.
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert_nothing_leaks(restored)
        assert player_view(restored) == player_view(session)
        # Home again, where the adventure's experience is shared out.
        if session.mode is SessionMode.EXPLORING:
            run(session, MoveParty(direction=Direction.WEST))
            run(session, TravelToTown())
        moonstone = next(
            gem for gem in session.party.member(FIRST_JOINED).inventory.valuables if gem.name == "Moonstone"
        )
        run(session, RemoveItem(character_id=FIRST_JOINED, item_id=moonstone.instance_id))
        # The companion leaves with their own gear, and hands over what they carried for the party. The party
        # sees the hand-over, so what changes hands is no longer hidden: the event of it, and the view after,
        # state the coins and the things handed over, and nothing else.
        handed_over = ("magic-item-7777", "valuable-7777", "Star sapphire", "ring_of_fire_resistance")
        still_hidden = tuple(needle for needle in HIDDEN_TEXT if needle not in handed_over)
        result = session.execute(LeaveParty(character_ref=HIDDEN_ONE.id))
        assert result.accepted
        for document in players_get(session, result):
            found = leaks(document, text=still_hidden)
            if document.get("event_type") == "items_given":
                assert found == [f"purse {PLATINUM}"], found
            else:
                # The view shows the coins in the pack of the member who took them.
                assert set(found) <= {f"purse {PLATINUM}"}, found

    def test_every_event_class_that_names_a_member_is_shown_or_withheld_on_purpose(self):
        from osrlib.crawl._companions import _SHEET_EVENTS

        # A new event class with one of these fields states part of a sheet, and belongs in the table.
        stating = {
            event_class.__name__
            for event_class in CRAWL_EVENT_CLASSES
            if {"xp_after", "level_after", "new_level", "prepared"} & set(event_class.model_fields)
        }
        withheld = {event_class.__name__ for event_class in _SHEET_EVENTS}
        assert stating <= withheld, stating - withheld


# ---------------------------------------------------------------------- both kinds of battle


def fight_abstract(session: GameSession, step=None, rounds: int = 30) -> list:
    """Fight an abstract battle to its end, every declarer attacking where the session lets them. Returns the events."""
    events: list = []
    for _ in range(rounds):
        if session.mode is not SessionMode.BATTLE:
            break
        declarers = player_view(session).encounter.declarers
        groups = [group.id for group in session.encounter.groups if not group.fled]
        declarations = []
        for member_id in declarers:
            attack = BattleDeclaration(character_id=member_id, action="attack", target_group_id=groups[0])
            plan = [*declarations, attack]
            judged = preview_battle_round(session, plan, visibility=Visibility.REFEREE)
            if judged.rejections[member_id]:
                attack = BattleDeclaration(character_id=member_id, action="hold")
            declarations.append(attack)
        command = ResolveBattleRound(declarations=tuple(declarations))
        if step is not None:
            result = step(session, command)
        else:
            result = session.execute(command)
            assert result.accepted, result.rejections
        events.extend(result.events)
    return events


def fight_tactical(session: GameSession, step=None, commands: int = 400) -> list:
    """Fight a battle on the grid to its end, each member attacking or closing as their turn comes.

    Returns the events.
    """
    events: list = []

    def send(command) -> bool:
        if step is not None:
            result = step(session, command)
        else:
            result = session.execute(command)
            assert result.accepted, (command, result.rejections)
        events.extend(result.events)
        return True

    for _ in range(commands):
        if session.mode is not SessionMode.TACTICAL:
            break
        tactical = player_view(session).encounter.tactical
        if not tactical.round_open:
            send(DeclareTacticalRound())
            continue
        if not tactical.acting:
            send(EndTacticalTurn())
            continue
        member_id = tactical.acting[0]
        turn = preview_tactical_turn(session, member_id, visibility=Visibility.REFEREE)
        if turn.attacks:
            option = turn.attacks[0]
            action = TacticalAction(
                character_id=member_id,
                action="attack",
                targets=(option.target_id,),
                weapon_id=option.weapon_id,
                ammunition_id=option.ammunition_id,
            )
            send(TakeTacticalAction(action=action))
        elif turn.moves and turn.move_rejection is None and tactical.movement_left.get(member_id, 1) > 0:
            monsters = [where.square for key, where in session.battle.grid.positions.items() if key in session.monsters]
            here = session.battle.grid.positions[member_id].square

            def reach(square, monsters=monsters) -> int:
                return min(max(abs(square[0] - x), abs(square[1] - y)) for x, y in monsters)

            best = min(turn.moves, key=lambda option: (reach(option.square), option.cost))
            if monsters and reach(best.square) < reach(here):
                send(MoveCombatant(character_id=member_id, path=turn.path(best.square)))
                continue
            send(EndTacticalTurn(character_id=member_id))
        else:
            send(EndTacticalTurn(character_id=member_id))
    return events


def battle_session(ruleset: Ruleset, *, hidden: bool, in_front: bool = True) -> GameSession:
    """A lit party with the hidden one, facing three goblins, in the kind of battle the ruleset fights.

    The companion leads the marching order, so they are in the fight from its first round, unless `in_front` is
    false, which leaves them at the back where they joined.
    """
    session = hidden_session(ruleset, sturdy=True)
    if not hidden and session.party.controller_of(FIRST_JOINED) is None:
        assert session.execute(GrantControl(member_id=FIRST_JOINED, character_id=LEAD)).accepted
    assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
    for item_id, quantity in (("torch", 6), ("tinder_box", 1)):
        assert session.execute(GrantItem(character_id=LEAD, item_id=item_id, quantity=quantity)).accepted
    for _ in range(20):
        lit = session.execute(LightSource(character_id=LEAD, item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            break
    if in_front:
        assert session.execute(ReorderParty(order=(FIRST_JOINED, LEAD, THIEF, CLERIC, MAGE))).accepted
    assert session.execute(SpawnMonsters(template_id="goblin", count_fixed=3, distance_feet=20)).accepted
    if ruleset.combat_mode == "tactical":
        room = Battlefield(width=12, height=4, exits=("0,1:west", "0,2:west"))
        placed = session.execute(SetBattlefield(battlefield=room, party_anchor=(2, 1), monster_anchor=(8, 1)))
        assert placed.accepted, placed.rejections
    assert session.execute(EngageBattle()).accepted
    return session


BATTLES = [
    pytest.param(Ruleset(), True, id="abstract, the referee's"),
    pytest.param(PLAYER_RUN, False, id="abstract, a player's"),
    pytest.param(TACTICAL, True, id="tactical, the referee's"),
    pytest.param(TACTICAL_PLAYER_RUN, False, id="tactical, a player's"),
]


class TestBothKindsOfBattle:
    @pytest.mark.parametrize(("ruleset", "hidden"), BATTLES)
    def test_a_companion_fights_a_battle_to_its_end(self, ruleset, hidden):
        session = battle_session(ruleset, hidden=hidden)
        tactical = ruleset.combat_mode == "tactical"
        assert session.mode is (SessionMode.TACTICAL if tactical else SessionMode.BATTLE)
        assert (session.party.controller_of(FIRST_JOINED) is None) is hidden
        seen_hit_points: list[Visibility] = []

        def step(session, command):
            result = session.execute(command)
            assert result.accepted, (command, result.rejections)
            if hidden:
                assert_nothing_leaks(session, result)
            seen_hit_points.extend(event.visibility for event in hit_points_events(result, FIRST_JOINED))
            # A save between any two commands of the battle loads to the same state.
            restored = load_game(json.loads(json.dumps(save_game(session))))
            assert session_state(restored) == session_state(session)
            assert player_view(restored) == player_view(session)
            return result

        # The goblins get a blow in first, so the companion's hit points change during the fight.
        step(session, DamageMember(character_id=FIRST_JOINED, amount=4))
        events = fight_tactical(session, step) if tactical else fight_abstract(session, step)

        assert session.mode is SessionMode.EXPLORING, "the battle ended"
        assert any(getattr(event, "attacker_id", None) == FIRST_JOINED for event in events), "the companion fought"
        expected = Visibility.REFEREE if hidden else Visibility.PLAYER
        assert seen_hit_points and set(seen_hit_points) == {expected}
        view = player_view(session)
        assert (FIRST_JOINED in [companion.id for companion in view.companions]) is hidden
        assert (FIRST_JOINED in [member.id for member in view.party]) is not hidden

    @pytest.mark.parametrize(("ruleset", "hidden"), BATTLES[:2])
    def test_the_abstract_preview_offers_the_players_no_orders_for_the_referee_s_companion(self, ruleset, hidden):
        session = battle_session(ruleset, hidden=hidden, in_front=False)
        # The elf poses as a fighter, and a thief's place in these lists would say what a companion is.
        session.party.member(FIRST_JOINED).class_id = "thief"
        for_players = preview_battle_round(session, [])
        for_referee = preview_battle_round(session, [], visibility=Visibility.REFEREE)
        assert FIRST_JOINED in for_referee.can_hide
        assert (FIRST_JOINED not in for_players.can_hide) is hidden
        assert for_players.model_copy(update={"can_hide": (), "can_back_stab": ()}) == for_referee.model_copy(
            update={"can_hide": (), "can_back_stab": ()}
        )

    @pytest.mark.parametrize(("ruleset", "hidden"), BATTLES[2:])
    def test_the_tactical_previews_offer_the_players_no_orders_for_the_referee_s_companion(self, ruleset, hidden):
        session = battle_session(ruleset, hidden=hidden)
        state, streams = frozen_state(session), stream_states(session)
        for_players = preview_tactical_declaration(session)
        for_referee = preview_tactical_declaration(session, visibility=Visibility.REFEREE)
        offered = [option.character_id for option in for_players.members]
        assert FIRST_JOINED in [option.character_id for option in for_referee.members]
        assert (FIRST_JOINED not in offered) is hidden
        assert {LEAD, THIEF, CLERIC, MAGE} <= set(offered)

        assert session.execute(DeclareTacticalRound()).accepted
        state, streams = frozen_state(session), stream_states(session)
        turn = preview_tactical_turn(session, FIRST_JOINED)
        own = preview_tactical_turn(session, FIRST_JOINED, visibility=Visibility.REFEREE)
        cast = TacticalAction(character_id=FIRST_JOINED, action="cast", spell_id="magic_missile")
        area = preview_tactical_area(session, cast)
        if hidden:
            assert turn.rejection is not None and turn.rejection.code == "party.control.referee_controls"
            assert turn.rejection.params == {"character": FIRST_JOINED}
            assert (turn.moves, turn.attacks, turn.magic) == ((), (), ())
            assert [rejection.code for rejection in area.rejections] == ["party.control.referee_controls"]
            assert FIRST_JOINED not in player_view(session).encounter.tactical.movement_left
        else:
            assert turn == own
            assert area == preview_tactical_area(session, cast, visibility=Visibility.REFEREE)
            assert FIRST_JOINED in player_view(session).encounter.tactical.movement_left
        # Every other member's preview is the same for both audiences, and no preview changes the session.
        assert preview_tactical_turn(session, LEAD) == preview_tactical_turn(
            session, LEAD, visibility=Visibility.REFEREE
        )
        assert (frozen_state(session), stream_states(session)) == (state, streams)

    def test_the_previews_raise_the_same_errors_for_both_audiences(self):
        session = hidden_session(TACTICAL)
        for visibility in (Visibility.PLAYER, Visibility.REFEREE):
            with pytest.raises(ValueError, match="needs a tactical battle"):
                preview_tactical_turn(session, FIRST_JOINED, visibility=visibility)
            with pytest.raises(ValueError, match="needs a tactical battle"):
                preview_tactical_declaration(session, visibility=visibility)
            with pytest.raises(ValueError, match="needs a tactical battle"):
                action = TacticalAction(character_id=FIRST_JOINED, action="hold")
                preview_tactical_area(session, action, visibility=visibility)


# ---------------------------------------------------------------------- fuzz

FUZZ_TEXT = ("chaotic", "the-hidden-one", "phantasmal_force", "magic-item-7777", "valuable-7777")
"""The planted strings no fuzzed command can bring into the open while the referee controls the companion. The fuzz
gives, drops, and sells by ids of its own, and none of them is one of these. `invisibility` isn't here because a
referee's `SetMemberCondition` can make any member invisible, and the view then names the condition's effect."""

SWEEP_RULESETS = (Ruleset(), TACTICAL, Ruleset(combat_mode="tactical", individual_initiative=True))


def still_hidden(session: GameSession) -> bool:
    return any(record.member_id == FIRST_JOINED and record.controller_id is None for record in session.party.companions)


def without_others_alignment(document: dict, session: GameSession) -> dict:
    """The document less the alignment on each other member's own sheet, when that member is chaotic too.

    The players read those sheets, and a retainer the fuzz hires can share the hidden one's alignment (issue 944).
    Only the rows of `PlayerView.party` under other members' ids change, and only the two values that state the
    alignment: everything else in them, and everything that names the companion, is still searched.
    """
    if "party" not in document:
        return document
    chaotic = {
        member.id for member in session.party.members if member.id != FIRST_JOINED and member.alignment == "chaotic"
    }
    rows = [
        {**row, "alignment": None, "languages": [name for name in row["languages"] if name != "alignment_chaotic"]}
        if row["id"] in chaotic
        else row
        for row in document["party"]
    ]
    return {**document, "party": rows}


@pytest.mark.slow
@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    seed=st.integers(min_value=0, max_value=2**32),
    commands=st.lists(command_strategy(), min_size=1, max_size=25),
    ruleset=st.sampled_from(SWEEP_RULESETS),
)
@example(
    seed=25784,
    commands=[
        SeekRetainers(),
        OfferRetainer(character_id=LEAD, applicant_id="applicant-0001", wage_cp_per_day=0, treasure_share_pct=100),
    ],
    ruleset=SWEEP_RULESETS[0],
)
def test_fuzzed_commands_never_show_the_players_the_hidden_sheet(seed, commands, ruleset):
    session = hidden_session(ruleset, seed=seed)
    for command in commands:
        was_hidden = still_hidden(session)
        result = session.execute(command)  # must never raise
        if not was_hidden:
            continue
        if still_hidden(session):
            member = session.party.member(FIRST_JOINED)
            view = player_view(session)
            assert FIRST_JOINED not in [shown.id for shown in view.party]
            assert [companion.id for companion in view.companions] == [FIRST_JOINED]
            assert view.companions[0].dead is has_condition(member, Condition.DEAD)
            documents = players_get(session, result)
        else:
            # A referee gave the companion to a player, made them another kind of member, or took them out. What the
            # command did before that happened while the sheet was hidden, so its events are checked. The view after
            # shows the sheet, or the goods a departing companion handed over, in plain sight, and so does the
            # hand-over's event.
            documents = [
                document for document in players_get(session, result)[1:] if document["event_type"] != "items_given"
            ]
        for document in documents:
            found = leaks(without_others_alignment(document, session), text=FUZZ_TEXT)
            assert not found, (found, document.get("event_type", "the player view"), command)
    # A save and a load keep the form and the record.
    restored = load_game(json.loads(json.dumps(save_game(session))))
    assert session_state(restored) == session_state(session)
    assert player_view(restored) == player_view(session)

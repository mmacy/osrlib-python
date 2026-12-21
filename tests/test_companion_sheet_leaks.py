"""Tests that what the session answers about the party never reads the sheet of a companion the referee runs.

A view, a preview, or an event can state part of a sheet without naming any value on it, by answering a question
the sheet decides: whether the party has treasure to drop, how many torches it carries, who sees a monster in the
dark, or how hard a blow had to land. Each test here sets up such a question and checks the players' answer leaves
the hidden sheet out, and that the referee's keeps it.

- An `Evade` that drops treasure or food leaves the companion's coins and rations alone, and its refusals count
  only what the players see.
- `PlayerView.supplies` counts nothing in the companion's pack.
- The daily feeding tells the players which of their members ate and never whose ration it was, and says nothing of
  the companion's own meals or days without food.
- `preview_battle_round` refuses every declaration for the companion, and every candidate naming them, with
  `party.control.referee_controls` at player visibility.
- An authored grant or removal with `@party` or `@first` passes the companion by.
- A referee's grant to or removal from the companion's pack moves the treasure baseline, so the return award
  neither counts nor loses it.
- `EncounterGroupView.seen_by` leaves the companion out.
- The players' copies of an attack, a save, and a tactical move leave out the numbers that come from the sheet.
- Two companions with very different sheets give the players the same views at every step.
"""

import pytest

from companion_fixtures import CLERIC, FIRST_JOINED, LEAD, MAGE, SEED, THIEF, with_people
from crawl_fixtures import build_adventure, build_party
from osrlib.core.clock import TimeUnit
from osrlib.core.events import AttackRolledEvent, SavingThrowRolledEvent, Visibility
from osrlib.core.items import MagicItemInstance, ValuableInstance
from osrlib.core.ruleset import Ruleset
from osrlib.core.tactical import Battlefield
from osrlib.crawl import _companions
from osrlib.crawl.adventure import CharacterSpec
from osrlib.crawl.battle import BattleCandidate, preview_battle_round
from osrlib.crawl.commands import (
    AdvanceTime,
    BattleDeclaration,
    EngageBattle,
    EnterDungeon,
    Evade,
    GrantCoins,
    GrantControl,
    GrantItem,
    GrantValuable,
    JoinParty,
    MoveParty,
    RemoveCoins,
    RemoveItem,
    SetBattlefield,
    SetRetainer,
    SettleRetainers,
    SpawnMonsters,
    TravelToTown,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.events import (
    AdventureXpAwardEvent,
    CombatantMovedEvent,
    ItemsDroppedEvent,
    ProvisionsEvent,
    RetainerPaidEvent,
    WagePaidEvent,
    player_copy,
)
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import DungeonEnteredPattern, TriggerSpec
from osrlib.persistence import load_game, save_game
from test_companion_views import (
    TACTICAL,
    battle_session,
    fight_abstract,
    fight_tactical,
    hidden_session,
    player_view,
    run,
)

WEAK = CharacterSpec(
    id="x",
    name="Corwin",
    class_id="thief",
    level=1,
    scores={"str": 9, "int": 9, "wis": 9, "dex": 9, "con": 9, "cha": 9},
    hit_points=2,
    alignment="lawful",
    item_ids=("leather", "sword"),
    appears_as="fighter",
    xp_share_pct=0,
)
"""A first-level thief who poses as a fighter, with nothing in the pack."""

STRONG = WEAK.model_copy(
    update={
        "class_id": "elf",
        "level": 8,
        "scores": {"str": 18, "int": 18, "wis": 18, "dex": 18, "con": 18, "cha": 3},
        "hit_points": 70,
        "alignment": "chaotic",
        "xp_share_pct": 100,
    }
)
"""An eighth-level elf with the same name, gear in hand, and class for the players, so only the sheet differs."""


def companion_session(character: CharacterSpec, ruleset: Ruleset | None = None, *, rich: bool = False) -> GameSession:
    """A session in town with `character` joined under the referee, and the stock members at 60 hit points.

    With `rich` set, the companion's pack has coins, a gem, a ring, rations, torches, oil, a lantern, water, and
    plate mail, so the views would differ from a poor companion's if any of them read it.
    """
    session = GameSession.new(
        build_party(), with_people(build_adventure(wandering_chance=0), character), seed=SEED, ruleset=ruleset
    )
    for member in session.party.members:
        member.max_hp = member.current_hp = 60
    assert session.execute(JoinParty(character_ref=character.id)).accepted
    if rich:
        member = session.party.member(FIRST_JOINED)
        member.inventory.items.append(
            MagicItemInstance(instance_id="magic-item-7777", template_id="ring_of_fire_resistance", identified=True)
        )
        member.inventory.valuables.append(
            ValuableInstance(instance_id="valuable-7777", kind="gem", name="Star sapphire", value_gp=5_000)
        )
        assert session.execute(GrantCoins(character_id=FIRST_JOINED, coins={"gp": 1_500})).accepted
        for item_id in ("rations_standard", "rations_iron", "torch", "oil_flask", "lantern", "waterskin", "plate_mail"):
            assert session.execute(GrantItem(character_id=FIRST_JOINED, item_id=item_id, quantity=2)).accepted
    return session


def take_everything_from_the_others(session: GameSession) -> None:
    """Empty every pack but the companion's of treasure and food, so only the companion has any."""
    for member in session.party.members:
        if member.id == FIRST_JOINED:
            continue
        member.inventory.purse.pp = member.inventory.purse.gp = member.inventory.purse.ep = 0
        member.inventory.purse.sp = member.inventory.purse.cp = 0
        member.inventory.valuables = []
        member.inventory.items = [
            item
            for item in member.inventory.items
            if isinstance(item, MagicItemInstance) or item.template.id not in ("rations_standard", "rations_iron")
        ]


class TestEvade:
    @pytest.mark.parametrize("drop", ["treasure", "food"])
    def test_with_only_the_companion_carrying_it_there_is_nothing_to_drop(self, drop):
        session = companion_session(STRONG, rich=True)
        take_everything_from_the_others(session)
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        assert session.execute(SpawnMonsters(template_id="goblin", count_fixed=3, distance_feet=60)).accepted
        assert [rejection.code for rejection in player_view(session).encounter.evade_rejections[drop]] == [
            "encounter.evade.nothing_to_drop"
        ]
        result = session.execute(Evade(drop=drop))
        assert [rejection.code for rejection in result.rejections] == ["encounter.evade.nothing_to_drop"]

    @pytest.mark.parametrize("drop", ["treasure", "food"])
    def test_a_drop_leaves_the_companion_s_goods_with_them(self, drop):
        session = companion_session(STRONG, rich=True)
        member = session.party.member(FIRST_JOINED)
        purse = member.inventory.purse.model_copy()
        valuables = list(member.inventory.valuables)
        rations = sorted(
            (item.template.id, item.quantity)
            for item in member.inventory.items
            if not isinstance(item, MagicItemInstance)
        )
        assert session.execute(GrantCoins(character_id=LEAD, coins={"gp": 20})).accepted
        assert session.execute(GrantItem(character_id=LEAD, item_id="rations_standard")).accepted
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        assert session.execute(SpawnMonsters(template_id="goblin", count_fixed=3, distance_feet=60)).accepted
        assert player_view(session).encounter.evade_rejections[drop] == ()

        result = session.execute(Evade(drop=drop))

        assert result.accepted, result.rejections
        assert member.inventory.purse == purse and member.inventory.valuables == valuables
        assert (
            sorted(
                (item.template.id, item.quantity)
                for item in member.inventory.items
                if not isinstance(item, MagicItemInstance)
            )
            == rations
        )
        dropped = [event for event in result.events if isinstance(event, ItemsDroppedEvent)]
        assert dropped and all(event.character_id != FIRST_JOINED for event in dropped)


class TestSupplies:
    def test_the_counts_leave_out_the_companion_s_pack(self):
        poor, rich = companion_session(STRONG), companion_session(STRONG, rich=True)
        assert player_view(rich).supplies == player_view(poor).supplies
        assert session_supplies_differ_once_shown(rich, poor)

    def test_with_only_the_companion_carrying_water_the_party_is_short(self):
        session = companion_session(STRONG, rich=True)
        for member in session.party.members:
            if member.id != FIRST_JOINED:
                member.inventory.items = [
                    item
                    for item in member.inventory.items
                    if isinstance(item, MagicItemInstance) or item.template.id != "waterskin"
                ]
        supplies = player_view(session).supplies
        assert supplies.waterskins == 0
        # The companion drinks from the party's store, as the daily step waters them, so they're short too.
        assert FIRST_JOINED in supplies.water_short_ids


def feeding(session: GameSession, days: int = 1) -> list[ProvisionsEvent]:
    """Every provisions event of `days` days passing in the dungeon, in order, as the session reports them."""
    events = []
    for _ in range(days):
        result = session.execute(AdvanceTime(n=1, unit=TimeUnit.DAY))
        assert result.accepted
        events.extend(event for event in result.events if isinstance(event, ProvisionsEvent))
    return events


def fed_by_the_companion(ruleset: Ruleset | None = None, rations: int = 7) -> GameSession:
    """A session in the dungeon where only the hidden companion carries rations, `rations` of them."""
    session = companion_session(STRONG, ruleset)
    take_everything_from_the_others(session)
    assert session.execute(GrantItem(character_id=FIRST_JOINED, item_id="rations_standard", quantity=rations)).accepted
    assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
    return session


class TestTheDailyFeeding:
    """Issue 861: the events of the daily feeding named a pack the supplies count leaves out."""

    def test_the_players_never_learn_whose_ration_a_member_ate(self):
        session = fed_by_the_companion()
        meals = feeding(session, 3)
        # The referee's events say whose rations fed the four members on the first day and two on the second.
        assert len([event for event in meals if event.from_id == FIRST_JOINED]) == 6
        for event in meals:
            copy = player_copy(event)
            if copy is not None:
                assert copy.from_id is None, event
                assert event.character_id != FIRST_JOINED, event

    def test_the_players_still_learn_which_of_their_members_ate_and_which_went_short(self):
        session = fed_by_the_companion()
        shown = [
            (copy.character_id, copy.code)
            for event in feeding(session, 3)
            if event.kind == "food" and (copy := player_copy(event)) is not None
        ]
        ate, short = "exploration.provisions.consumed", "exploration.provisions.short"
        members = [LEAD, THIEF, CLERIC, MAGE]
        assert shown == [
            *[(member, ate) for member in members],
            (LEAD, ate),
            (THIEF, ate),
            (CLERIC, short),
            (MAGE, short),
            *[(member, short) for member in members],
        ]

    def test_the_referee_keeps_the_whole_account(self):
        session = fed_by_the_companion()
        events = feeding(session)
        own = [event for event in events if event.character_id == FIRST_JOINED]
        assert [(event.kind, event.code, event.visibility) for event in own] == [
            ("food", "exploration.provisions.consumed", Visibility.REFEREE),
            ("water", "exploration.provisions.short", Visibility.REFEREE),
        ]
        fed = [event for event in events if event.kind == "food" and event.character_id != FIRST_JOINED]
        assert [event.from_id for event in fed] == [FIRST_JOINED] * 4
        assert all(event.source_hidden and event.visibility is Visibility.PLAYER for event in fed)

    def test_the_view_and_the_log_agree(self):
        session = fed_by_the_companion()
        feeding(session, 2)
        assert FIRST_JOINED not in player_view(session).deprivation
        assert player_view(session).deprivation, "the members who went short on the second day show"
        logged = [event for event in session.event_log if isinstance(event, ProvisionsEvent)]
        assert logged
        assert all(event.character_id != FIRST_JOINED for event in logged if event.visibility is Visibility.PLAYER)

    def test_the_players_get_the_companion_s_hunger_once_a_player_controls_them(self):
        session = fed_by_the_companion()
        assert session.execute(GrantControl(member_id=FIRST_JOINED, character_id=LEAD)).accepted
        meals = feeding(session)
        assert all(event.visibility is Visibility.PLAYER and not event.source_hidden for event in meals)
        assert [player_copy(event).from_id for event in meals if event.kind == "food"][:4] == [FIRST_JOINED] * 4

    def test_a_meal_from_the_hidden_pack_is_flagged_and_a_meal_from_any_other_is_not(self):
        hidden = frozenset({FIRST_JOINED})
        meal = ProvisionsEvent(code="exploration.provisions.consumed", character_id=LEAD, kind="food", from_id=THIEF)
        assert _companions._sheet_flags(meal, hidden) == {}
        assert _companions._sheet_flags(meal.model_copy(update={"from_id": FIRST_JOINED}), hidden) == {
            "source_hidden": True
        }
        assert _companions._sheet_flags(meal.model_copy(update={"from_id": None}), hidden) == {}

    def test_an_event_that_names_no_hidden_pack_serializes_as_before_the_flag_existed(self):
        session = companion_session(STRONG)
        session.execute(EnterDungeon(dungeon_id="delve"))
        events = feeding(session)
        assert events and all("source_hidden" not in event.model_dump() for event in events)
        flagged = ProvisionsEvent(
            code="exploration.provisions.consumed",
            character_id=LEAD,
            kind="food",
            from_id=FIRST_JOINED,
            source_hidden=True,
        )
        assert flagged.model_dump()["source_hidden"] is True
        assert ProvisionsEvent.model_validate(flagged.model_dump()) == flagged

    def test_a_save_and_a_load_keep_what_the_players_get(self):
        session = fed_by_the_companion()
        feeding(session, 2)
        restored = load_game(save_game(session))
        assert player_view(restored) == player_view(session)
        copies = [player_copy(entry) for entry in restored.event_log]
        meals = [copy for copy in copies if isinstance(copy, ProvisionsEvent)]
        assert meals, "the restored log keeps the players' events of the feeding"
        assert all(copy.from_id is None for copy in meals)


class TestPayingRetainers:
    def test_the_wage_and_the_settlement_never_draw_on_or_name_the_hidden_purse(self):
        session = hidden_session(sturdy=True)
        terms = {"wage_cp_per_day": 100, "treasure_share_pct": 50}
        assert session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD, **terms)).accepted
        events = [
            *run(session, AdvanceTime(n=2, unit=TimeUnit.DAY)).events,
            *run(session, SettleRetainers()).events,
        ]
        paid = [event for event in events if isinstance(event, (WagePaidEvent, RetainerPaidEvent))]
        assert paid, "a wage came due and the settlement paid what it could"
        for event in paid:
            assert FIRST_JOINED not in event.payers, "the hidden purse pays nothing"
            assert FIRST_JOINED not in player_copy(event).model_dump_json()
        assert session.party.member(FIRST_JOINED).inventory.purse.pp == 911


def session_supplies_differ_once_shown(rich: GameSession, poor: GameSession) -> bool:
    """Whether the two sessions' supplies differ once a player controls each companion, which proves the packs do."""
    for session in (rich, poor):
        assert session.execute(GrantControl(member_id=FIRST_JOINED, character_id=LEAD)).accepted
    return player_view(rich).supplies != player_view(poor).supplies


class TestTheBattlePreview:
    def test_every_declaration_for_the_companion_is_refused_for_the_players(self):
        session = battle_session(Ruleset(), hidden=True)
        group = session.encounter.groups[0].id
        declarations = [
            BattleDeclaration(character_id=FIRST_JOINED, action="cast", spell_id="phantasmal_force"),
            BattleDeclaration(character_id=FIRST_JOINED, action="cast", spell_id="sleep"),
            BattleDeclaration(character_id=FIRST_JOINED, action="attack", target_group_id=group),
            BattleDeclaration(character_id=FIRST_JOINED, action="turn_undead"),
        ]
        for declaration in declarations:
            players = preview_battle_round(session, [declaration])
            referee = preview_battle_round(session, [declaration], visibility=Visibility.REFEREE)
            assert [(r.code, r.params) for r in players.rejections[FIRST_JOINED]] == [
                ("party.control.referee_controls", {"character": FIRST_JOINED})
            ], declaration
            assert all(
                rejection.code != "party.control.referee_controls" for rejection in referee.rejections[FIRST_JOINED]
            )

    def test_a_candidate_for_the_companion_is_refused_at_every_target_for_the_players(self):
        session = battle_session(Ruleset(), hidden=True)
        groups = tuple(group.id for group in session.encounter.groups)
        cast = BattleCandidate(
            declaration=BattleDeclaration(character_id=FIRST_JOINED, action="cast", spell_id="phantasmal_force"),
            target_field="target_group_id",
            target_ids=groups,
        )
        attack = BattleCandidate(
            declaration=BattleDeclaration(character_id=FIRST_JOINED, action="attack"),
            target_field="target_group_id",
            target_ids=groups,
        )
        players = preview_battle_round(session, [], [cast, attack])
        referee = preview_battle_round(session, [], [cast, attack], visibility=Visibility.REFEREE)
        refused = (("party.control.referee_controls", {"character": FIRST_JOINED}),)
        for judged in players.candidates:
            assert {
                target: tuple((r.code, r.params) for r in found) for target, found in judged.rejections.items()
            } == {target: refused for target in groups}
            assert judged.attack_kinds == {}
        assert referee.candidates[1].attack_kinds, "the referee's preview judges the companion's attack"


class TestSelectors:
    def session_with(self, *consequences) -> GameSession:
        trigger = TriggerSpec(id="gift", when=DungeonEnteredPattern(dungeon_id="delve"), consequences=consequences)
        adventure = with_people(build_adventure(wandering_chance=0), STRONG, triggers=(trigger,))
        session = GameSession.new(build_party(), adventure, seed=SEED)
        assert session.execute(JoinParty(character_ref=STRONG.id)).accepted
        session.register_listener(Interpreter(session))
        return session

    def test_a_grant_to_the_party_passes_the_companion_by(self):
        session = self.session_with(GrantItem(character_id="@party", item_id="garlic"))
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        given = {
            member.id
            for member in session.party.members
            if any(getattr(item, "template", None) and item.template.id == "garlic" for item in member.inventory.items)
        }
        assert FIRST_JOINED not in given and LEAD in given

    def test_a_grant_to_the_first_passes_a_companion_at_the_front_by(self):
        session = self.session_with(GrantCoins(character_id="@first", coins={"gp": 7}))
        session.party.members.insert(0, session.party.members.pop())
        assert session.party.members[0].id == FIRST_JOINED
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        assert session.party.member(FIRST_JOINED).inventory.purse.gp == 0
        assert session.party.member(LEAD).inventory.purse.gp >= 7

    def test_a_removal_from_the_party_leaves_the_companion_s_pack_alone(self):
        session = self.session_with(
            RemoveItem(character_id="@party", item_id="sword"), RemoveCoins(character_id="@party", value_cp=1)
        )
        assert session.execute(GrantCoins(character_id=FIRST_JOINED, coins={"gp": 3})).accepted
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        member = session.party.member(FIRST_JOINED)
        assert [weapon.template.id for weapon in member.inventory.wielded] == ["sword"]
        assert member.inventory.purse.gp == 3


class TestTheReturnAward:
    @pytest.mark.parametrize("hidden", [True, False], ids=["the referee's", "a player's"])
    def test_a_referee_s_grant_to_the_hidden_pack_is_neither_found_nor_lost(self, hidden):
        session = companion_session(STRONG)
        if not hidden:
            assert session.execute(GrantControl(member_id=FIRST_JOINED, character_id=LEAD)).accepted
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        assert session.execute(GrantCoins(character_id=THIEF, coins={"gp": 100})).accepted
        assert session.execute(GrantValuable(character_id=FIRST_JOINED, kind="gem", name="Opal", value_gp=900)).accepted
        assert session.execute(GrantCoins(character_id=FIRST_JOINED, coins={"gp": 400})).accepted
        assert session.execute(RemoveCoins(character_id=FIRST_JOINED, value_cp=10_000)).accepted
        assert session.execute(TravelToTown()).accepted
        (award,) = [event for event in session.event_log if isinstance(event, AdventureXpAwardEvent)]
        # 100 gp the players saw the thief get, and, from a player's companion, 900 + 400 - 100 gp more.
        assert award.treasure_xp == (100 if hidden else 1_300)
        assert player_copy(award) == award

    def test_a_referee_s_removal_from_the_hidden_pack_loses_nothing(self):
        session = companion_session(STRONG, rich=True)
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        assert session.execute(GrantCoins(character_id=THIEF, coins={"gp": 100})).accepted
        valuable = session.party.member(FIRST_JOINED).inventory.valuables[0].instance_id
        assert session.execute(RemoveItem(character_id=FIRST_JOINED, item_id=valuable)).accepted
        assert session.execute(RemoveCoins(character_id=FIRST_JOINED, value_cp=50_000)).accepted
        assert session.execute(TravelToTown()).accepted
        (award,) = [event for event in session.event_log if isinstance(event, AdventureXpAwardEvent)]
        assert award.treasure_xp == 100


class TestSeenBy:
    def test_the_players_never_learn_the_companion_sees_in_the_dark(self):
        session = companion_session(STRONG)
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        assert session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30)).accepted
        assert session.execute(EngageBattle()).accepted
        for group in player_view(session).encounter.groups:
            assert FIRST_JOINED not in group.seen_by
        # Once a player controls the elf, the players see that the elf sees the goblins in the dark.
        assert session.execute(GrantControl(member_id=FIRST_JOINED, character_id=LEAD)).accepted
        assert any(FIRST_JOINED in group.seen_by for group in player_view(session).encounter.groups)


class TestTheNumbersOfAFight:
    @pytest.mark.parametrize("ruleset", [Ruleset(), TACTICAL], ids=["abstract", "tactical"])
    def test_the_players_copies_leave_out_what_the_sheet_decides(self, ruleset):
        session = battle_session(ruleset, hidden=True)
        events = fight_tactical(session) if ruleset.combat_mode == "tactical" else fight_abstract(session)
        attacks = [event for event in events if isinstance(event, AttackRolledEvent)]
        by = [event for event in attacks if event.attacker_id == FIRST_JOINED]
        on = [event for event in attacks if event.defender_id == FIRST_JOINED]
        assert by and on, "the companion attacked and was attacked"
        for event in by:
            copy = player_copy(event)
            assert (copy.modifier, copy.total, copy.required) == (None, None, None)
            assert (copy.roll, copy.code, copy.defender_ac) == (event.roll, event.code, event.defender_ac)
            assert event.modifier is not None and event.required is not None
        for event in on:
            copy = player_copy(event)
            assert (copy.defender_ac, copy.required) == (None, None)
            assert (copy.roll, copy.code, copy.modifier, copy.total) == (
                event.roll,
                event.code,
                event.modifier,
                event.total,
            )
        for event in attacks:
            if FIRST_JOINED not in (event.attacker_id, event.defender_id):
                assert player_copy(event) == event
        if ruleset.combat_mode == "tactical":
            moves = [event for event in events if isinstance(event, CombatantMovedEvent)]
            own = [event for event in moves if event.combatant_id == FIRST_JOINED]
            assert own, "the companion moved"
            for event in own:
                copy = player_copy(event)
                assert (copy.cost, copy.movement_left) == (0, None)
                assert copy.path == event.path

    def test_a_player_s_companion_keeps_every_number(self):
        session = battle_session(Ruleset(), hidden=False)
        events = fight_abstract(session)
        attacks = [event for event in events if isinstance(event, AttackRolledEvent)]
        assert attacks and all(player_copy(event) == event for event in attacks)

    def test_a_save_by_the_companion_leaves_out_the_modifier_and_the_target(self):
        session = companion_session(STRONG)
        save = SavingThrowRolledEvent(
            code="combat.save.passed", target_id=FIRST_JOINED, category="spells", roll=15, modifier=2, required=10
        )
        (marked,) = _companions._withhold_hidden_sheets(session, [save])
        copy = player_copy(marked)
        assert (copy.modifier, copy.required, copy.roll, copy.code) == (None, None, 15, "combat.save.passed")
        assert marked.model_dump(mode="json")["target_sheet_hidden"] is True
        other = save.model_copy(update={"target_id": MAGE})
        assert _companions._withhold_hidden_sheets(session, [other]) == [other]
        # A save the companion makes once a player controls them is the whole event.
        assert session.execute(GrantControl(member_id=FIRST_JOINED, character_id=LEAD)).accepted
        assert _companions._withhold_hidden_sheets(session, [save]) == [save]

    def test_an_event_with_no_flags_serializes_as_before_the_flags_existed(self):
        attack = AttackRolledEvent(
            code="combat.attack.hit", attacker_id=LEAD, defender_id="monster-0001", attack_name="Sword", roll=12
        )
        dumped = attack.model_dump(mode="json")
        assert "attacker_sheet_hidden" not in dumped and "defender_sheet_hidden" not in dumped
        assert AttackRolledEvent.model_validate(dumped) == attack


class TestTwoCompanionsLookTheSame:
    @pytest.mark.parametrize("ruleset", [Ruleset(), TACTICAL], ids=["abstract", "tactical"])
    def test_the_views_match_at_every_step(self, ruleset):
        weak, strong = companion_session(WEAK, ruleset), companion_session(STRONG, ruleset, rich=True)

        def same(label: str) -> None:
            assert player_view(weak) == player_view(strong), label

        same("in town")
        for session in (weak, strong):
            assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        same("in the dark at the entrance")
        for session in (weak, strong):
            assert session.execute(MoveParty(direction=Direction.EAST)).accepted
        same("a step in")
        for session in (weak, strong):
            assert session.execute(SpawnMonsters(template_id="goblin", count_fixed=3, distance_feet=20)).accepted
        same("in an encounter in the dark")
        for session in (weak, strong):
            if ruleset.combat_mode == "tactical":
                room = Battlefield(width=12, height=4, exits=("0,1:west", "0,2:west"))
                placed = session.execute(SetBattlefield(battlefield=room, party_anchor=(2, 1), monster_anchor=(8, 1)))
                assert placed.accepted, placed.rejections
            assert session.execute(EngageBattle()).accepted
        same("in a battle")
        if ruleset.combat_mode != "tactical":
            assert preview_battle_round(weak, []) == preview_battle_round(strong, [])

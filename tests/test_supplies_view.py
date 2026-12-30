"""The player view's supplies summary: light and food left, and who has no water, counted as the session spends them."""

from copy import deepcopy

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core.clock import ROUNDS_PER_TURN, TimeUnit
from osrlib.core.effects import ActiveCondition, Condition, EffectDefinition
from osrlib.core.events import Visibility
from osrlib.core.ruleset import Ruleset
from osrlib.crawl._light import _light_definition
from osrlib.crawl.commands import (
    AdvanceTime,
    EngageBattle,
    EnterDungeon,
    GrantItem,
    LightSource,
    SessionMode,
    SpawnMonsters,
)
from osrlib.crawl.exploration import consume_provisions
from osrlib.crawl.session import DeprivationState, GameSession
from osrlib.crawl.views import PlayerView, SuppliesView
from osrlib.data import load_equipment

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

FIGHTER, THIEF, CLERIC, MAGIC_USER = "character-0001", "character-0002", "character-0003", "character-0004"
TORCH_ROUNDS = load_equipment().get("torch").params["burn_turns"] * ROUNDS_PER_TURN
FLASK_ROUNDS = load_equipment().get("lantern").params["burn_turns_per_flask"] * ROUNDS_PER_TURN


def new_session() -> GameSession:
    return GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=5)


def grant(session: GameSession, character_id: str, item_id: str, quantity: int = 1) -> None:
    assert session.execute(GrantItem(character_id=character_id, item_id=item_id, quantity=quantity)).accepted


def enter(session: GameSession) -> None:
    assert session.execute(EnterDungeon(dungeon_id="delve")).accepted


def supplies(session: GameSession) -> SuppliesView:
    view = session.view(Visibility.PLAYER)
    assert isinstance(view, PlayerView)
    assert view.supplies is not None
    return view.supplies


def light_until_lit(session: GameSession, character_id: str, item_id: str = "torch") -> None:
    for _ in range(30):
        result = session.execute(LightSource(character_id=character_id, item_id=item_id))
        assert result.accepted, result.rejections
        if any(event.code == "exploration.light.lit" for event in result.events):
            return
    raise AssertionError("the light never took")


def kill(session: GameSession, character_id: str) -> None:
    member = session.member(character_id)
    member.conditions = (*member.conditions, ActiveCondition(condition=Condition.DEAD))


def any_light_source_accepted(session: GameSession) -> bool:
    """Whether the session accepts some LightSource for a carried torch or lantern, tried on copies."""
    for member in session.party.members:
        for item_id in ("torch", "lantern"):
            if deepcopy(session).execute(LightSource(character_id=member.id, item_id=item_id)).accepted:
                return True
    return False


def assert_usable_agrees(session: GameSession) -> None:
    assert session.mode in (SessionMode.TOWN, SessionMode.EXPLORING)
    assert supplies(session).light_reserve_usable is any_light_source_accepted(session)


def refused_for_the_mode(session: GameSession) -> bool:
    result = session.execute(LightSource(character_id=FIGHTER, item_id="torch"))
    return [rejection.code for rejection in result.rejections] == ["session.command.wrong_mode"]


class TestLight:
    def test_two_torches_report_the_longer_one_not_the_sum(self):
        session = new_session()
        grant(session, FIGHTER, "torch", 2)
        grant(session, FIGHTER, "tinder_box")
        grant(session, THIEF, "torch")
        enter(session)
        light_until_lit(session, FIGHTER)
        assert session.execute(AdvanceTime(n=2, unit=TimeUnit.TURN)).accepted
        light_until_lit(session, THIEF)  # the fighter's flame lights it without a tinder box
        effects = session.view(Visibility.PLAYER).effects
        remaining = sorted(effect.remaining_rounds for effect in effects if effect.kind == "light")
        assert len(remaining) == 2 and remaining[0] < remaining[1]
        summary = supplies(session)
        assert summary.light_burning_rounds == remaining[1] == TORCH_ROUNDS - 1  # lighting takes a round
        assert not summary.light_permanent
        assert summary.torches == 1  # a lit torch is used up, so only the fighter's spare counts
        assert summary.light_reserve_rounds == TORCH_ROUNDS

    def test_continual_light_is_permanent_and_adds_no_burning_rounds(self):
        session = new_session()
        enter(session)
        definition = EffectDefinition(kind="continual_light", params={"brightness": "daylight", "radius_feet": 30})
        session.ledger.attach(
            definition, CLERIC, clock=session.clock, allocator=session.allocator, registry=session.registry()
        )
        summary = supplies(session)
        assert session.view(Visibility.PLAYER).effects[0].light_radius_feet == 30
        assert summary.light_permanent
        assert summary.light_burning_rounds == 0

    def test_a_light_on_a_dead_member_does_not_count(self):
        session = new_session()
        enter(session)
        definition = _light_definition("torch", load_equipment().get("torch").params)
        session.ledger.attach(
            definition, THIEF, clock=session.clock, allocator=session.allocator, registry=session.registry()
        )
        assert supplies(session).light_burning_rounds == TORCH_ROUNDS
        assert session.view(Visibility.PLAYER).party_light == "carried"
        kill(session, THIEF)
        view = session.view(Visibility.PLAYER)
        assert view.party_light == "none"
        assert view.effects[0].light_radius_feet == 30
        assert supplies(session).light_burning_rounds == 0

    def test_oil_without_a_lantern_adds_nothing_to_the_reserve(self):
        session = new_session()
        grant(session, FIGHTER, "oil_flask", 3)
        grant(session, FIGHTER, "tinder_box")
        enter(session)
        summary = supplies(session)
        assert (summary.oil_flasks, summary.lanterns, summary.light_reserve_rounds) == (3, 0, 0)
        assert not summary.light_reserve_usable
        assert_usable_agrees(session)

    def test_oil_with_a_lantern_on_another_member_counts_but_is_not_usable(self):
        session = new_session()
        grant(session, FIGHTER, "oil_flask", 2)
        grant(session, FIGHTER, "tinder_box")
        grant(session, THIEF, "lantern")
        grant(session, THIEF, "tinder_box")
        enter(session)
        summary = supplies(session)
        assert summary.light_reserve_rounds == 2 * FLASK_ROUNDS
        assert not summary.light_reserve_usable
        assert_usable_agrees(session)

    def test_a_lantern_and_oil_on_one_member_are_usable(self):
        session = new_session()
        grant(session, THIEF, "oil_flask", 2)
        grant(session, THIEF, "lantern")
        grant(session, THIEF, "tinder_box")
        enter(session)
        summary = supplies(session)
        assert summary.light_reserve_usable
        assert_usable_agrees(session)
        light_until_lit(session, THIEF, "lantern")
        summary = supplies(session)
        assert session.view(Visibility.PLAYER).effects[0].light_radius_feet == 30
        assert summary.oil_flasks == 1  # the burning flask is used up
        assert summary.lanterns == 1  # the lit lantern is still carried
        assert summary.light_burning_rounds == FLASK_ROUNDS - 1  # lighting takes a round
        assert summary.light_reserve_rounds == FLASK_ROUNDS

    def test_no_tinder_box_makes_a_nonzero_reserve_unusable(self):
        session = new_session()
        grant(session, FIGHTER, "torch", 4)
        enter(session)
        summary = supplies(session)
        assert summary.light_reserve_rounds == 4 * TORCH_ROUNDS
        assert not summary.light_reserve_usable
        assert_usable_agrees(session)

    def test_a_burning_flame_stands_in_for_the_tinder_box(self):
        session = new_session()
        grant(session, FIGHTER, "torch")
        grant(session, FIGHTER, "tinder_box")
        grant(session, THIEF, "torch")
        enter(session)
        light_until_lit(session, FIGHTER)
        summary = supplies(session)
        assert summary.light_reserve_usable  # the thief has no tinder box, but the fighter's torch burns
        assert_usable_agrees(session)

    def test_an_incapacitated_carrier_cannot_light(self):
        session = new_session()
        grant(session, FIGHTER, "torch")
        grant(session, FIGHTER, "tinder_box")
        enter(session)
        member = session.member(FIGHTER)
        member.conditions = (*member.conditions, ActiveCondition(condition=Condition.ASLEEP))
        summary = supplies(session)
        assert summary.torches == 1  # a sleeping member is living, so the torch counts
        assert not summary.light_reserve_usable
        assert_usable_agrees(session)

    def test_usable_ignores_the_mode_while_the_session_refuses_light_source(self):
        session = new_session()
        grant(session, FIGHTER, "torch")
        grant(session, FIGHTER, "tinder_box")
        enter(session)
        assert supplies(session).light_reserve_usable
        assert session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=60)).accepted
        assert session.mode is SessionMode.ENCOUNTER
        assert supplies(session).light_reserve_usable
        assert refused_for_the_mode(session)
        assert session.execute(EngageBattle()).accepted
        assert session.mode is SessionMode.BATTLE
        assert supplies(session).light_reserve_usable
        assert refused_for_the_mode(session)

    def test_dead_members_items_do_not_count(self):
        session = new_session()
        grant(session, FIGHTER, "torch", 2)
        grant(session, FIGHTER, "tinder_box")
        grant(session, FIGHTER, "lantern")
        grant(session, THIEF, "oil_flask", 2)
        grant(session, FIGHTER, "rations_standard", 5)
        enter(session)
        kill(session, FIGHTER)
        summary = supplies(session)
        assert (summary.torches, summary.lanterns, summary.oil_flasks) == (0, 0, 2)
        assert summary.light_reserve_rounds == 0  # no living member carries a lantern
        assert summary.rations == 0
        assert FIGHTER not in summary.food_short_first_ids
        assert_usable_agrees(session)

    def test_town_reports_the_same_light_numbers(self):
        session = new_session()
        grant(session, FIGHTER, "torch", 3)
        grant(session, FIGHTER, "tinder_box")
        grant(session, THIEF, "lantern")
        grant(session, THIEF, "oil_flask", 2)
        grant(session, CLERIC, "rations_iron", 7)
        in_town = supplies(session)
        assert session.mode is SessionMode.TOWN
        assert in_town.light_reserve_usable
        assert_usable_agrees(session)
        enter(session)
        assert supplies(session) == in_town


class TestFood:
    """The party eats from its rations together (#820).

    The OSE SRD's Wilderness Adventuring page has the referee update "time records, with special attention to
    rations", and nothing in it ties a ration to the pack that holds it.
    """

    def test_food_days_divides_the_partys_rations_among_its_members(self):
        session = new_session()
        for member_id in (FIGHTER, THIEF, CLERIC):
            grant(session, member_id, "rations_iron", 7)
        grant(session, THIEF, "rations_standard", 7)
        summary = supplies(session)
        assert summary.food_days == summary.food_days_shared == 28 // 4
        # No ration is left for the eighth feeding, so everyone goes short at it.
        assert summary.food_short_first_ids == (FIGHTER, THIEF, CLERIC, MAGIC_USER)

    def test_iron_and_standard_rations_count_together(self):
        session = new_session()
        for member_id in (FIGHTER, THIEF, CLERIC, MAGIC_USER):
            grant(session, member_id, "rations_standard", 2)
            grant(session, member_id, "rations_iron", 3)
        grant(session, CLERIC, "rations_iron", 1)
        summary = supplies(session)
        assert (summary.rations_standard, summary.rations_iron, summary.rations) == (8, 13, 21)
        assert summary.food_days == summary.food_days_shared == 5
        # The one ration left at the sixth feeding goes to the first in marching order.
        assert summary.food_short_first_ids == (THIEF, CLERIC, MAGIC_USER)

    def test_on_a_short_next_day_the_longest_hungry_eat(self):
        session = new_session()
        grant(session, FIGHTER, "rations_standard", 2)
        enter(session)
        session.deprivation[CLERIC] = DeprivationState(food_days=1)
        session.deprivation[MAGIC_USER] = DeprivationState(food_days=2)
        summary = supplies(session)
        assert summary.food_days == 0
        assert summary.food_short_first_ids == (FIGHTER, THIEF)

    def test_dead_members_do_not_eat_or_count(self):
        session = new_session()
        grant(session, FIGHTER, "rations_iron", 6)
        grant(session, THIEF, "rations_iron", 6)
        grant(session, CLERIC, "rations_iron", 7)
        grant(session, MAGIC_USER, "rations_iron", 9)
        kill(session, MAGIC_USER)
        summary = supplies(session)
        assert summary.rations == 19
        assert summary.food_days == summary.food_days_shared == 6
        assert summary.food_short_first_ids == (THIEF, CLERIC)

    def test_a_party_with_no_living_members_reports_zeros(self):
        session = new_session()
        grant(session, FIGHTER, "rations_iron", 6)
        grant(session, FIGHTER, "torch", 6)
        grant(session, FIGHTER, "tinder_box")
        for member_id in (FIGHTER, THIEF, CLERIC, MAGIC_USER):
            kill(session, member_id)
        summary = supplies(session)
        assert summary.food_days == summary.food_days_shared == summary.rations == 0
        assert summary.food_short_first_ids == ()
        assert summary.light_reserve_rounds == summary.torches == 0
        assert not summary.light_reserve_usable

    def test_town_reports_the_same_food_numbers(self):
        session = new_session()
        grant(session, FIGHTER, "rations_iron", 4)
        grant(session, THIEF, "rations_standard", 1)
        in_town = supplies(session)
        assert (in_town.food_days, in_town.food_short_first_ids) == (1, (THIEF, CLERIC, MAGIC_USER))
        enter(session)
        assert supplies(session) == in_town

    def test_a_large_stock_builds_the_view_at_once(self):
        session = new_session()
        grant(session, FIGHTER, "rations_iron")
        session.member(FIGHTER).inventory.carried_item("rations_iron").quantity = 10**12 + 2
        summary = supplies(session)
        assert summary.food_days == (10**12 + 2) // 4
        assert summary.food_short_first_ids == (CLERIC, MAGIC_USER)

    @pytest.mark.parametrize(
        ("packs", "hunger"),
        [
            ({FIGHTER: (2, 3), THIEF: (0, 3), CLERIC: (3, 0), MAGIC_USER: (0, 7)}, {}),
            ({FIGHTER: (5, 0)}, {}),
            ({MAGIC_USER: (0, 2)}, {THIEF: 1, MAGIC_USER: 3}),
            ({THIEF: (1, 1), CLERIC: (0, 4)}, {FIGHTER: 2}),
            ({FIGHTER: (1, 0), CLERIC: (0, 1)}, {FIGHTER: 1, THIEF: 1, CLERIC: 1, MAGIC_USER: 1}),
            ({}, {CLERIC: 2}),
            ({FIGHTER: (4, 4), THIEF: (4, 4), CLERIC: (4, 4), MAGIC_USER: (4, 4)}, {}),
            ({THIEF: (0, 9)}, {CLERIC: 1}),
        ],
    )
    def test_food_numbers_match_what_consume_provisions_does(self, packs, hunger):
        session = new_session()
        for member_id, (standard, iron) in packs.items():
            if standard:
                grant(session, member_id, "rations_standard", standard)
            if iron:
                grant(session, member_id, "rations_iron", iron)
        enter(session)
        for member_id, days in hunger.items():
            session.deprivation[member_id] = DeprivationState(food_days=days)
        summary = supplies(session)
        rations = summary.rations
        for day in range(1, summary.food_days + 1):
            events = consume_provisions(session)
            short = [event.character_id for event in events if event.kind == "food" and "short" in event.code]
            assert short == [], f"someone went short on day {day}"
            assert supplies(session).food_days == summary.food_days - day
            assert supplies(session).rations == rations - 4 * day
        events = consume_provisions(session)
        short = tuple(event.character_id for event in events if event.kind == "food" and "short" in event.code)
        assert short == summary.food_short_first_ids
        assert supplies(session).rations == 0, "every ration is eaten at the first short feeding"


class TestWater:
    """One waterskin waters the party (#502, #820).

    The OSE SRD's Adventuring Gear page says a waterskin "holds up to 2 pints (1 quart) of liquid", and its Hazards
    and Challenges page says "Characters who go without food or water for a whole day or longer may begin to suffer
    penalties". osrlib doesn't track water by the pint, so a waterskin that any member carries covers the party every
    day, and water has no time left to report.
    """

    def test_one_waterskin_leaves_nobody_short(self):
        session = new_session()
        grant(session, MAGIC_USER, "waterskin", 2)
        summary = supplies(session)
        assert summary.waterskins == 2
        assert summary.water_short_ids == ()

    def test_a_party_with_no_waterskin_names_every_member_in_marching_order(self):
        summary = supplies(new_session())
        assert summary.waterskins == 0
        assert summary.water_short_ids == (FIGHTER, THIEF, CLERIC, MAGIC_USER)

    def test_dead_members_do_not_count(self):
        session = new_session()
        grant(session, FIGHTER, "waterskin")
        kill(session, THIEF)
        assert supplies(session).water_short_ids == ()
        kill(session, FIGHTER)
        summary = supplies(session)
        assert (summary.waterskins, summary.water_short_ids) == (0, (CLERIC, MAGIC_USER))
        for member_id in (CLERIC, MAGIC_USER):
            kill(session, member_id)
        summary = supplies(session)
        assert (summary.waterskins, summary.water_short_ids) == (0, ())

    @pytest.mark.parametrize("carrier", [None, THIEF])
    def test_the_list_is_who_goes_short_at_the_next_day_and_every_day_after(self, carrier):
        session = new_session()
        if carrier is not None:
            grant(session, carrier, "waterskin")
        enter(session)
        expected = supplies(session).water_short_ids
        assert expected == (() if carrier else (FIGHTER, THIEF, CLERIC, MAGIC_USER))
        for day in (1, 2):
            result = session.execute(AdvanceTime(n=1, unit=TimeUnit.DAY))
            assert result.accepted
            short = tuple(
                event.character_id
                for event in result.events
                if event.code == "exploration.provisions.short" and event.kind == "water"
            )
            assert short == expected, f"day {day}"
            assert supplies(session).water_short_ids == expected, "the waterskin is never used up"
        assert session.view(Visibility.PLAYER).deprivation.get(MAGIC_USER, {}).get("water_days", 0) == (
            0 if carrier else 2
        )

    def test_town_reports_the_same_water_numbers_though_nobody_goes_short_there(self):
        session = new_session()
        in_town = supplies(session)
        assert in_town.water_short_ids == (FIGHTER, THIEF, CLERIC, MAGIC_USER)
        events = consume_provisions(session)
        assert not [event for event in events if event.kind == "water" and "short" in event.code]
        enter(session)
        assert supplies(session) == in_town

    def test_a_summary_from_2_16_0_parses_with_no_water_fields(self):
        document = supplies(new_session()).model_dump(mode="json")
        del document["waterskins"], document["water_short_ids"]
        restored = SuppliesView.model_validate(document)
        assert (restored.waterskins, restored.water_short_ids) == (0, ())


class TestStatues:
    """A petrified member neither eats nor drinks, and the summary leaves the statue out (#565).

    The OSE SRD's *flesh to stone* "Transforms a living creature (including equipment) into stone", so the statue's
    rations and waterskin are stone with it.
    """

    @pytest.mark.parametrize("penalties", [False, True])
    def test_a_statue_keeps_its_rations_and_its_days_without_food_and_water(self, penalties):
        session = GameSession.new(
            build_party(), build_adventure(wandering_chance=0), seed=5, ruleset=Ruleset(deprivation_penalties=penalties)
        )
        grant(session, MAGIC_USER, "rations_iron", 2)
        for member_id in (FIGHTER, THIEF, CLERIC):
            grant(session, member_id, "rations_iron", 2)
            grant(session, member_id, "waterskin")
        enter(session)
        session.member(MAGIC_USER).conditions = (
            *session.member(MAGIC_USER).conditions,
            ActiveCondition(condition=Condition.PETRIFIED),
        )
        summary = supplies(session)
        assert (summary.rations, summary.waterskins) == (6, 3)
        assert summary.food_days == summary.food_days_shared == 2
        assert summary.food_short_first_ids == (FIGHTER, THIEF, CLERIC)
        assert summary.water_short_ids == ()
        result = session.execute(AdvanceTime(n=1, unit=TimeUnit.DAY))
        assert result.accepted
        assert not [event for event in result.events if getattr(event, "character_id", None) == MAGIC_USER]
        statue = session.member(MAGIC_USER)
        assert statue.inventory.carried_item("rations_iron").quantity == 2
        assert MAGIC_USER not in session.deprivation
        assert not session.ledger.active_on(MAGIC_USER, "deprivation")


class TestSerialization:
    def test_the_summary_round_trips(self):
        session = new_session()
        grant(session, FIGHTER, "torch", 2)
        grant(session, FIGHTER, "tinder_box")
        view = session.view(Visibility.PLAYER)
        assert isinstance(view, PlayerView)
        restored = PlayerView.model_validate_json(view.model_dump_json())
        assert restored.supplies == view.supplies

    def test_a_view_document_without_supplies_parses(self):
        session = new_session()
        document = session.view(Visibility.PLAYER).model_dump(mode="json")
        del document["supplies"]
        assert PlayerView.model_validate(document).supplies is None

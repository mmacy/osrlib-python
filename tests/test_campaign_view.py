"""The party and its history between games, on both sides of the screen."""

import json

import pytest

from companion_fixtures import FIRST_JOINED, GUIDE, with_people
from crawl_fixtures import build_adventure, build_fetch_quest, build_party
from module_text_fixtures import REFEREE_MARKERS, build_module_text_adventure
from osrlib.core.effects import ActiveCondition, Condition
from osrlib.core.events import Visibility
from osrlib.core.items import MagicItemInstance
from osrlib.core.monsters import IdAllocator
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MemorizedSpell
from osrlib.crawl.campaign import Campaign
from osrlib.crawl.commands import (
    AdvanceTime,
    ApplyHazard,
    CastSpell,
    CompleteQuest,
    DamageMember,
    EquipItem,
    GrantItem,
    GrantValuable,
    JoinParty,
    LeaveAdventure,
    LeaveBehind,
    ReorderParty,
    SetFlag,
    SetMemberCondition,
    SetRetainer,
)
from osrlib.crawl.dungeon import TrapEffect
from osrlib.crawl.party import MemberKind
from osrlib.crawl.session import GameSession
from osrlib.crawl.states import DeprivationState, PartyState
from osrlib.crawl.views import CampaignView, PartyView
from osrlib.persistence import load_campaign, load_party_state, save_campaign, save_game, save_party_state
from test_campaign import prepared, restored
from test_campaign_names import _secret_game
from test_companion_views import HIDDEN_ONE, leaks, plant
from test_crawl_properties import (
    FUZZ_CURSE,
    LEVEL_GUIDANCE,
    QUEST_GUIDANCE,
    VIGIL_ID,
    VIGIL_NAME,
    leaky_quest_adventure,
)
from test_hand_off import LEAD, MAGE, SECOND, THIRD, adventure, play
from test_phase21_goldens import roll_leaks
from test_retainer_views import schema_property_names
from test_unrevealed_curse_view import LOOKALIKES

PLAYER, REFEREE = Visibility.PLAYER, Visibility.REFEREE


def test_every_secret_stays_out_of_both_player_views():
    seed = 93124768501234
    campaign = Campaign.start("Road", build_party(), id="road")
    unseen = build_module_text_adventure().model_copy(update={"name": "Lost emerald", "description": "Sunken spire"})
    campaign.add_adventure(unseen, key="never-opened")
    campaign.add_adventure(with_people(leaky_quest_adventure(), HIDDEN_ONE), key="keep")
    game = campaign.open("keep", seed=seed, player_handle_key=b"private-handle-key" * 2)
    play(
        game,
        SetFlag(key="private-flag", value="private-value"),
        SetRetainer(member_id=SECOND, employer_id=LEAD, loyalty=11),
        JoinParty(character_ref=HIDDEN_ONE.id),
        GrantItem(character_id=FIRST_JOINED, item_id="garlic"),
        LeaveBehind(character_id=THIRD),
        ApplyHazard(character_ids=(LEAD,), effect=TrapEffect(modifier=FUZZ_CURSE)),
    )
    plant(game)
    game.listener_state["private-listener"] = {"note": "private-memory"}
    game.member(LEAD).inventory.items.append(
        MagicItemInstance(
            instance_id="magic-item-8002",
            template_id="wand_of_fire_balls",
            charges_remaining=7,
            state={"description": "private-inscription"},
        )
    )
    # The companion's hidden ring and gem come before the wand in marching order.
    assert game.member(FIRST_JOINED).inventory.magic_item("magic-item-7777") is not None
    play(game, ReorderParty(order=(FIRST_JOINED, LEAD, SECOND, MAGE)), LeaveAdventure())
    campaign.close(game)
    campaign = restored(campaign)
    referee = campaign.view(REFEREE)
    assert [entry.key for entry in referee.adventures] == ["never-opened", "keep"]
    assert referee.runs[0].opening_digest == campaign.runs[0].opening_digest
    player = campaign.view(PLAYER)
    party = campaign.party_state.view()
    assert referee.party == player.party
    assert player.party.away == (party.away[0].model_copy(update={"town_name": game.adventure.town.name}),)
    assert player.party.model_copy(update={"away": party.away}) == party
    assert [member.kind for member in party.members] == [
        MemberKind.PLAYER_CHARACTER,
        MemberKind.RETAINER,
        MemberKind.PLAYER_CHARACTER,
    ]
    assert party.companions[0].class_id == "fighter" and party.away[0].id == THIRD
    assert party.effects[0].modifier_handle == "party:modifier:1"
    assert party.members[0].inventory["items"][0]["instance_id"] == "party:item:1"
    assert party.item_names["party:item:1"] == "wand"
    assert set(party.item_names) == {"party:item:1", "sword", "chainmail"}
    for view in (player, party):
        document = view.model_dump(mode="json")
        assert not leaks(document) and not roll_leaks(document)
        assert {key for key in schema_property_names(type(view).model_json_schema()) if "loyal" in key} == {
            "loyalty_bonus_cp"
        }
        blob = json.dumps(document).lower()
        for secret in (
            *REFEREE_MARKERS,
            "PLAYER-",
            "never-opened",
            "Lost emerald",
            "Sunken spire",
            "private-",
            "wand_of_fire_balls",
            "wand of fire balls",
            "wands of fire balls",
            "conjures fire balls",
            "magic-item-8002",
            "charges",
            "sensory_powers",
            "drains_remaining",
            "listener_state",
            "flags",
            "opening_digest",
            campaign.runs[0].opening_digest,
            str(seed),
            "master_seed",
            "player_handle_key",
            FUZZ_CURSE.id,
            VIGIL_ID,
            VIGIL_NAME,
            QUEST_GUIDANCE,
            LEVEL_GUIDANCE,
            "pattern_type",
            "condition_type",
            "guidance",
            "cache-",
            "trap_ref",
            '"Start"',
        ):
            assert secret.lower() not in blob, secret


def test_an_opening_reveals_only_its_adventure_and_keeps_the_last_hand_off():
    campaign = Campaign.start("Road", build_party(), id="road")
    before = campaign.view(PLAYER)
    assert before.adventures == before.runs == () and not before.run_open
    quest = build_fetch_quest(concludes_adventure=True, activation=None)
    mines = build_adventure().model_copy(update={"name": "Salt Mines", "quests": (quest,), "start_hour": 23})
    campaign.add_adventure(mines, key="mines")
    campaign.add_adventure(adventure("Buried secret"), key="hidden")
    campaign.add_adventure(adventure("Tomb"), key="tomb")
    assert campaign.view("player") == before
    with pytest.raises(ValueError):
        campaign.view("unknown")
    campaign.open("tomb", seed=13)
    campaign.abandon()
    game = campaign.open("mines", seed=14)
    play(game, AdvanceTime(n=1, unit="day"), AdvanceTime(n=6, unit="turn"))
    current = restored(campaign).view(PLAYER)
    assert current.run_open and current.party == before.party and game.hour == 0
    assert [(r.number, r.key, r.adventure_name, r.outcome) for r in current.runs] == [
        (1, "tomb", "Tomb", "abandoned"),
        (2, "mines", "Salt Mines", None),
    ]
    assert [(a.key, a.status) for a in current.adventures] == [("mines", "new"), ("tomb", "new")]
    assert current.runs[1].closed_round is None
    # As for PlayerView, each new field needs a decision about who may see it.
    document = current.model_dump(mode="json")
    assert set(document) == {"id", "name", "party", "runs", "run_open", "over", "adventures"}
    assert set(document["runs"][1]) == {"number", "key", "adventure_name", "opened_round", "closed_round", "outcome"}
    assert set(document["adventures"][0]) == {"key", "name", "status"}
    assert set(document["party"]) == {
        "members",
        "companions",
        "away",
        "effects",
        "marching_order",
        "deprivation",
        "clock_rounds",
        "start_hour",
        "hour",
        "fallen",
        "spell_names",
        "reversed_spell_names",
        "item_names",
        "item_names_plural",
        "valuable_names",
        "valuable_phrases",
    }
    play(game, CompleteQuest(quest_id=quest.id))
    campaign.close(game)
    won = campaign.view(PLAYER)
    live = game.view(PLAYER)
    assert (won.party.clock_rounds, won.party.start_hour, won.party.hour) == (
        live.clock_rounds,
        live.start_hour,
        live.hour,
    )
    assert divmod(won.party.start_hour + won.runs[-1].closed_round // 360, 24) == (2, 0)
    assert won.adventures[0].status == won.runs[-1].outcome == "won"
    assert (won.runs[-1].opened_round, won.runs[-1].closed_round) == (0, game.clock.rounds)
    assert not won.run_open and not won.over
    # No count, ordering gap, or handle depends on the extra entry.
    saved = save_campaign(campaign)
    del saved["payload"]["adventures"][1]
    assert load_campaign(saved).view(PLAYER).model_dump(mode="json") == won.model_dump(mode="json")


def test_a_party_keeps_names_from_two_games_without_either_adventure():
    party = build_party()
    party.members[3].memorized_spells = (MemorizedSpell(spell_id="glow"),)
    first = GameSession.new(party, adventure(), seed=7, key="mines")
    play(
        first,
        CastSpell(character_id=MAGE, spell_id="glow", mode="cast", targets=(LEAD,)),
        GrantItem(character_id=LEAD, item_id="silver-key"),
        LeaveAdventure(),
    )
    tomb = adventure("Tomb")
    key = tomb.items[-1].model_copy(update={"display_name": "bone key", "display_name_plural": "bone keys"})
    glow = tomb.spells[0].model_copy(update={"name": "Ghost light"})
    tomb = tomb.model_copy(update={"items": (*tomb.items[:-1], key), "spells": (glow,)})
    second = GameSession.new(first.hand_off().party_state, tomb, seed=8)
    second.member(MAGE).spell_book = ("glow",)
    play(second, GrantItem(character_id=LEAD, item_id="silver-key"), LeaveAdventure())
    state = load_party_state(save_party_state(second.hand_off().party_state))
    view = state.view()
    assert view.item_names == {"@mines/silver-key": "Silver key", "@tomb/silver-key": "bone key"}
    assert view.item_names_plural["@tomb/silver-key"] == "bone keys"
    assert view.spell_names == {"@mines/glow": "Silver light", "@tomb/glow": "Ghost light"}
    assert view.effects[0].kind == "@mines/glow" and view.members[3].spell_book == ("@tomb/glow",)
    assert all(
        not m.can_prepare_now and not m.preparable_spells and not m.learnable_spells and m.ordered_by is None
        for m in view.members
    )
    assert Campaign.start("Road", state, id="road").view(PLAYER).party == view


@pytest.mark.parametrize("companion", [None, MAGE])
def test_a_hidden_foreign_spell_changes_neither_view(companion):
    def views(secret):
        game = _secret_game(secret, companion=companion)
        play(game, LeaveAdventure())
        state = game.hand_off().party_state
        return state.view(), Campaign.start("Road", state, id="road").view(PLAYER)

    assert views("zq-glow") == views("sleep")


@pytest.mark.parametrize(("cursed", "lookalike"), LOOKALIKES)
def test_unrevealed_curses_stay_hidden_on_worn_equipment(cursed, lookalike):
    def views(item_id):
        campaign = prepared()
        game = campaign.open("mines", seed=5)
        play(
            game,
            GrantItem(character_id=LEAD, item_id=item_id),
            EquipItem(character_id=LEAD, item_id="magic-item-0001"),
            LeaveAdventure(),
        )
        campaign.close(game)
        return campaign.view(PLAYER), campaign.party_state.view()

    assert views(cursed) == views(lookalike)


def test_display_handles_are_repeatable_and_do_not_belong_to_the_game(monkeypatch):
    campaign = prepared()
    first = campaign.open("mines", seed=7)
    play(
        first,
        GrantItem(character_id=LEAD, item_id="potion_of_healing"),
        GrantValuable(character_id=LEAD, kind="gem", value_gp=75, name="Ruby"),
        ApplyHazard(character_ids=(LEAD,), effect=TrapEffect(modifier=FUZZ_CURSE)),
        LeaveAdventure(),
    )
    campaign.close(first)
    game = campaign.open("tomb", seed=0)
    live = game.view(PLAYER)
    saved, running = save_campaign(campaign), save_game(game)
    reloaded = restored(campaign)

    def forbidden(*args, **kwargs):
        pytest.fail("a view used a stream or allocated an ID")

    monkeypatch.setattr(RngStreams, "get", forbidden)
    monkeypatch.setattr(IdAllocator, "allocate", forbidden)
    view = campaign.view(PLAYER)
    assert view == campaign.view(PLAYER) == reloaded.view(PLAYER)
    assert view.party == campaign.party_state.view()
    assert CampaignView.model_validate(view.model_dump(mode="json")) == view
    assert PartyView.model_validate(view.party.model_dump(mode="json")) == view.party
    assert campaign.view(REFEREE).party == view.party
    assert live.effects[0].modifier_handle.startswith("modifier:")
    assert view.party.effects[0].modifier_handle == "party:modifier:1"
    assert view.party.item_names.keys().isdisjoint(live.item_names)
    inventory = view.party.members[0].inventory
    assert view.party.item_names[inventory["items"][0]["instance_id"]] == "potion"
    assert view.party.valuable_names[inventory["valuables"][0]["instance_id"]] == "Ruby"
    assert "potion of healing" not in view.model_dump_json().lower()
    inventory["items"].clear()
    assert save_campaign(campaign) == saved and save_game(game) == running


@pytest.mark.parametrize("condition", ["dead", "petrified"])
def test_an_ended_campaign_can_still_be_read(condition):
    campaign = prepared()
    game = campaign.open("mines", seed=7)
    play(
        game,
        DamageMember(character_id=LEAD, amount=6)
        if condition == "dead"
        else SetMemberCondition(character_id=LEAD, condition="petrified"),
    )
    campaign.close(game)
    campaign = restored(campaign)
    for visibility in Visibility:
        view = campaign.view(visibility)
        assert view.over and view.party.fallen and view.runs[-1].outcome == "fallen"
        assert condition in view.party.members[0].conditions
        assert campaign.party_state.view() == view.party


def test_a_party_of_statues_before_its_first_game():
    state = PartyState(party=build_party())
    for member in state.party.members:
        member.conditions = (ActiveCondition(condition=Condition.PETRIFIED),)
    before = state.model_copy(deep=True)
    view = state.view()
    assert len({m.id for m in view.members}) == len(state.party.members)
    assert all("petrified" in member.conditions for member in view.members)
    assert state == before


def test_marching_order_includes_a_hidden_companion_but_deprivation_omits_them():
    game = GameSession.new(build_party(), with_people(adventure(), GUIDE), seed=5)
    order = (LEAD, FIRST_JOINED, SECOND, MAGE)
    play(game, JoinParty(character_ref=GUIDE.id), LeaveBehind(character_id=THIRD), ReorderParty(order=order))
    game.deprivation[LEAD] = DeprivationState(food_days=2, water_days=1)
    game.deprivation[SECOND] = DeprivationState()
    game.deprivation[FIRST_JOINED] = DeprivationState(water_days=3)
    play(game, LeaveAdventure())
    live = game.view(PLAYER)
    party = game.hand_off().party_state.view()
    assert party.marching_order == live.marching_order == order
    assert party.deprivation == live.deprivation == {LEAD: {"food_days": 2, "water_days": 1}}


def test_campaign_rules_and_away_disguises():
    campaign = Campaign.start("Road", build_party(), id="road", ruleset=Ruleset(encumbrance="detailed"))
    campaign.add_adventure(with_people(adventure(), GUIDE), key="mines")
    game = campaign.open("mines", seed=7)
    play(
        game,
        JoinParty(character_ref=GUIDE.id),
        GrantItem(character_id=LEAD, item_id="plate_mail"),
        DamageMember(character_id=FIRST_JOINED, amount=999),
        LeaveBehind(character_id=FIRST_JOINED),
        LeaveAdventure(),
    )
    campaign.close(game)
    player = campaign.view(PLAYER).party
    live = game.view(PLAYER)
    assert player.away == live.away and player.away[0].class_id == "fighter"
    standalone = campaign.party_state.view(ruleset=game.ruleset)
    assert player.away[0].town_name == game.adventure.town.name
    assert standalone.away == (player.away[0].model_copy(update={"town_name": ""}),)
    assert player.model_copy(update={"away": standalone.away}) == standalone
    basic = campaign.party_state.view().members[0]
    assert player.members[0].encumbrance.mode == "detailed"
    assert player.members[0].encumbrance == live.party[0].encumbrance
    assert player.members[0].movement_rate_feet == live.party[0].movement_rate_feet
    assert basic.encumbrance.carried_coins < live.party[0].encumbrance.carried_coins
    assert basic.movement_rate_feet > live.party[0].movement_rate_feet
    without_referee = campaign.party_state.view(ruleset=Ruleset(referee="absent"))
    assert without_referee.away[0].class_id == "thief"

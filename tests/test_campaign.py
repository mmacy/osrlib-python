"""Play, save and recover campaigns independently of their open games."""

import hashlib
import json
from pathlib import Path

import pytest

from crawl_fixtures import build_adventure, build_fetch_quest, build_party
from osrlib import persistence
from osrlib.core.effects import ActiveCondition, Condition
from osrlib.core.items import GearTemplate
from osrlib.core.ruleset import Ruleset
from osrlib.crawl import _limits
from osrlib.crawl import adventure as documents
from osrlib.crawl.adventure import AdventurePlacement, Setting, SitePlacement, TownSpec
from osrlib.crawl.campaign import Campaign
from osrlib.crawl.commands import (
    AdvanceTime,
    CarryOn,
    ClearMemberCondition,
    CompleteQuest,
    DamageMember,
    DropItems,
    EnterDungeon,
    EnterTown,
    GrantCoins,
    GrantItem,
    IncrementFlag,
    LeaveAdventure,
    LeaveBehind,
    LeaveDungeon,
    MoveParty,
    OpenDoor,
    PlaceParty,
    Rejoin,
    Rest,
    ResumeAdventure,
    SellTreasure,
    SessionMode,
    SetFlag,
    SetHiringIllWill,
    SetMemberCondition,
    SetOut,
    TakeTreasure,
    Travel,
    TravelToTown,
    UseStairs,
)
from osrlib.crawl.dungeon import DescriptionVariant, Direction
from osrlib.crawl.gates import FlagEqualsCondition
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.region import ZoneSpec
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import TimeElapsedPattern, TriggerSpec
from osrlib.errors import ContentValidationError, StartRefused
from osrlib.persistence import (
    MAX_CAMPAIGN_ADVENTURES,
    MAX_CAMPAIGN_RUNS,
    load_campaign,
    load_game,
    replay_session,
    save_campaign,
    save_game,
)
from test_hand_off import IN_THE_VAULT, LEAD, MAGE, SECOND, THIRD, adventure, play
from test_losing_the_way import LEFT, NORTH, wood
from test_setting import ALDER, ASHVALE, BELL, one_zone
from test_travel import CRYPT, HOUR, TO_THE_CRYPT, cave, crypt, listening, loot

QUIET_VALE = one_zone(ASHVALE, 0)
"""The map that `crypt` bundles, where nothing comes at the party on the road."""


def prepared(identity="road"):
    party = build_party([("Ada", "fighter")])
    campaign = Campaign.start("The Long Road", party, id=identity)
    assert party.members[0].id is None
    campaign.add_adventure(build_adventure().model_copy(update={"start_hour": 14}), key="mines")
    campaign.add_adventure(build_adventure(), key="tomb")
    return campaign


def restored(campaign):
    document = save_campaign(campaign)
    assert document["kind"] == "campaign"
    assert "over" not in document["payload"]
    assert all("status" not in entry for entry in document["payload"]["adventures"])
    loaded = load_campaign(json.loads(json.dumps(document, sort_keys=True)))
    assert save_campaign(loaded) == document
    return loaded


def resume(campaign, game):
    document = save_game(game)
    loaded = load_game(json.loads(json.dumps(document, sort_keys=True)))
    assert save_game(loaded) == document
    return restored(campaign), loaded


def refused(campaign, game, code="campaign.run.mismatch"):
    before = save_campaign(campaign), save_game(game)
    assert [reason.code for reason in campaign.check_close(game)] == [code]
    with pytest.raises(ValueError, match=code):
        campaign.close(game)
    assert (save_campaign(campaign), save_game(game)) == before


def test_two_adventures_and_independent_saves():
    campaign = restored(prepared())
    assert campaign.check_open("elsewhere")[0].code == "campaign.adventure.unknown"
    assert campaign.check_open("mines") == ()
    game = campaign.open("mines", seed=7)
    campaign, game = resume(campaign, game)
    assert game.hour == 14 and game.opening["run_number"] == 1
    assert campaign.open_run.key == "mines"
    assert campaign.check_open("tomb")[0].code == "campaign.run.open"
    with pytest.raises(ValueError, match="campaign.run.open"):
        campaign.ruleset = Ruleset(max_hp_at_first_level=True)
    assert game.execute(SetHiringIllWill(ill_will=True)).accepted
    assert game.execute(SetFlag(key="gate", value=True)).accepted
    assert game.execute(AdvanceTime(n=5, unit="round")).accepted
    campaign, game = resume(campaign, game)
    assert campaign.party_state.clock.rounds == 0 and not campaign.setting_state.towns
    refused(campaign, game, "session.hand_off.still_playing")

    assert game.execute(LeaveAdventure()).accepted
    campaign, game = resume(campaign, game)
    replay = replay_session(save_game(game))
    assert save_game(replay) == save_game(game)
    campaign.close(replay)
    campaign, game = resume(campaign, game)
    refused(campaign, game)
    assert campaign.adventures[0].state.flags == {"gate": True}
    assert [entry.status for entry in campaign.adventures] == ["unfinished", "new"]
    assert campaign.check_open("mines") == ()

    campaign.ruleset = Ruleset(max_hp_at_first_level=True)
    tomb = campaign.open("tomb", seed=9)
    campaign, tomb = resume(campaign, tomb)
    assert tomb.ruleset == campaign.ruleset and tomb.ruleset.max_hp_at_first_level
    assert tomb.mode == SessionMode.TOWN and tomb.hour == 14
    assert tomb.clock.rounds == tomb.adventure_state.opened_round == 5
    assert tomb.setting_state.towns["mines"].ill_will
    assert not tomb.hiring.ill_will and not tomb.flags
    assert tomb.execute(DamageMember(character_id="character-0001", amount=6)).accepted
    campaign, tomb = resume(campaign, tomb)
    assert not campaign.over and tomb.mode == SessionMode.GAME_OVER
    campaign.close(tomb)
    campaign, tomb = resume(campaign, tomb)
    assert [run.outcome for run in campaign.runs] == ["left", "fallen"]
    assert campaign.setting_state.towns["mines"].ill_will and not campaign.setting_state.towns["tomb"].ill_will
    assert campaign.over and campaign.check_open("mines")[0].code == "campaign.over"
    with pytest.raises(StartRefused, match="campaign.over"):
        campaign.open("mines", seed=2)


def test_same_start_in_two_campaigns_and_a_lost_game_found_after_abandoning():
    first, second = prepared(), prepared("other")
    lost = first.open("mines", seed=13)
    other = second.open("mines", seed=13)
    assert lost.execute(LeaveAdventure()).accepted
    first, lost = resume(first, lost)
    second, other = resume(second, other)
    assert lost.opening | {"campaign_id": "other"} == other.opening
    refused(second, lost)

    first.abandon()
    first, lost = resume(first, lost)
    assert first.runs[0].outcome == "abandoned" and first.adventures[0].status == "new"
    again = first.open("mines", seed=13)
    first, again = resume(first, again)
    assert lost.opening | {"run_number": 2} == again.opening
    refused(first, lost)
    assert again.execute(LeaveAdventure()).accepted
    altered = load_game(save_game(again))
    altered.opening["party_state"]["start_hour"] = 1
    refused(first, altered)
    first.close(again)
    assert restored(first).runs[-1].number == 2


def test_a_party_returns_to_an_adventure_it_left_wins_it_and_visits_it_again():
    def go(game, *commands):
        for command in commands:
            result = game.execute(command)
            assert result.accepted, result.rejections

    relic = GearTemplate(id="relic", name="Relic", cost_gp=0)
    quest = build_fetch_quest(concludes_adventure=True, activation=None)
    ritual = TriggerSpec(
        id="ritual", when=TimeElapsedPattern(turns=3), consequences=(SetFlag(key="ritual", value=True),)
    )
    campaign = prepared()
    mines = build_adventure(0).model_copy(update={"items": (relic,), "quests": (quest,), "triggers": (ritual,)})
    campaign.add_adventure(mines, key="salt")
    game = campaign.open("salt", seed=7)
    go(game, GrantItem(character_id="character-0001", item_id="relic"), SetFlag(key="gate", value=True))
    go(game, AdvanceTime(n=1, unit="turn"), LeaveAdventure())
    campaign.close(game)
    campaign = restored(campaign)

    tomb = campaign.open("tomb", seed=8)
    campaign, tomb = resume(campaign, tomb)
    assert tomb.member("character-0001").inventory.items[-1].template.id == "@salt/relic"
    go(tomb, AdvanceTime(n=5, unit="turn"), LeaveAdventure())
    campaign.close(tomb)
    campaign = restored(campaign)

    at_rest = save_campaign(campaign)
    assert campaign.check_open("salt") == () and save_campaign(campaign) == at_rest
    lost = campaign.open("salt", seed=9)
    go(lost, ResumeAdventure(), SetFlag(key="gate", value=False), AdvanceTime(n=1, unit="day"), LeaveAdventure())
    campaign = restored(campaign)
    campaign.abandon()
    campaign = restored(campaign)
    refused(campaign, lost)
    assert save_campaign(campaign)["payload"] | {"runs": at_rest["payload"]["runs"]} == at_rest["payload"]

    game = campaign.open("salt", seed=9)
    campaign, game = resume(campaign, game)
    assert game.mode is SessionMode.RETURNING
    assert campaign.open_run.opened_round == game.clock.rounds == 360
    refused(campaign, game, "session.hand_off.still_playing")
    game.register_listener(Interpreter(game))
    go(game, ResumeAdventure())
    assert game.flags == {"gate": True, "ritual": True}
    assert game.member("character-0001").inventory.items[-1].template.id == "relic"
    campaign, game = resume(campaign, game)
    go(game, AdvanceTime(n=1, unit="turn"), CompleteQuest(quest_id=quest.id))
    campaign, game = resume(campaign, game)
    campaign.close(replay_session(save_game(game)))
    campaign = restored(campaign)
    assert [run.outcome for run in campaign.runs] == ["left", "left", "abandoned", "won"]
    state = campaign.adventures[-1].state
    assert (state.opened_round, state.won_round, state.left_round) == (0, 420, 420)
    assert "salt" not in campaign.party_state.needed

    # The party can look in again, and the adventure stays won by the run that won it.
    game = campaign.open("salt", seed=10)
    go(game, ResumeAdventure(), AdvanceTime(n=1, unit="turn"), LeaveAdventure())
    campaign.close(game)
    campaign = restored(campaign)
    assert campaign.runs[-1].outcome == "left" and campaign.adventures[-1].status == "won"
    assert (campaign.adventures[-1].state.won_round, campaign.adventures[-1].state.left_round) == (420, 480)
    document = save_campaign(campaign)
    document["payload"]["runs"][-1]["outcome"] = "won"
    with pytest.raises(ContentValidationError, match="victory"):
        load_campaign(document)


def test_who_stayed_in_town_carries_on_and_goes_back_for_what_the_dead_carried():
    """A member is away for four runs, a lost one and a return among them. Every command is followed by a load."""

    def go(*commands):
        nonlocal campaign, game
        for command in commands:
            play(game, command)
            campaign, game = resume(campaign, game)

    def begin(key, *commands):
        nonlocal campaign, game
        campaign, game = resume(campaign, campaign.open(key, seed=len(campaign.runs)))
        go(*commands)

    def end():
        nonlocal campaign
        replayed = replay_session(save_game(game))
        assert save_game(replayed) == save_game(game)
        campaign.close(replayed)
        campaign = restored(campaign)

    def away():
        return [record.character.id for record in campaign.party_state.away]

    game = GameSession.new(build_party(), adventure(), seed=3, key="old")
    game.member(MAGE).max_hp, game.member(MAGE).current_hp = 9, 1
    play(game, GrantItem(character_id=MAGE, item_id="yew-bow"), CompleteQuest(quest_id="last"))
    campaign = restored(Campaign.start("Road", game.hand_off().party_state, id="road"))
    for key in ("barrow", "mines", "tomb"):
        campaign.add_adventure(adventure(), key=key)

    begin("barrow", GrantItem(character_id=LEAD, item_id="silver-key"), LeaveBehind(character_id=MAGE))
    go(AdvanceTime(n=1, unit="day"), LeaveAdventure())
    end()
    assert away() == [MAGE]
    with pytest.raises(ValueError, match="'old' is already in use"):
        campaign.add_adventure(adventure(), key="old")

    begin("mines", Rejoin(character_id=MAGE))
    campaign.abandon()
    assert away() == [MAGE], "nothing that happened in a lost game counts"
    begin("mines", LeaveBehind(character_id=THIRD), LeaveAdventure())
    end()

    begin("mines", ResumeAdventure(), Rejoin(character_id=THIRD), IN_THE_VAULT)
    go(GrantItem(character_id=SECOND, item_id="silver-key"))
    go(*(DamageMember(character_id=member_id, amount=99) for member_id in (LEAD, SECOND, THIRD)))
    refused(campaign, game, "campaign.party.can_carry_on")
    assert campaign.check_close(game)[0].params == {"characters": (MAGE,)}
    go(CarryOn(character_ids=(MAGE,)))
    end()
    assert campaign.runs[-1].outcome == "fallen" and not campaign.over and away() == []
    assert campaign.party_state.needed.keys() == {"barrow", "mines"}

    begin("tomb", AdvanceTime(n=1, unit="day"), LeaveAdventure())
    end()
    begin("mines", ResumeAdventure(), IN_THE_VAULT, TakeTreasure(feature_id="pile"), TravelToTown(), LeaveAdventure())
    end()
    begin("barrow", ResumeAdventure(), IN_THE_VAULT)
    carried = [item.template.id for item in game.member(MAGE).inventory.items]
    assert carried[-3:] == ["@old/yew-bow", "silver-key", "@mines/silver-key"]
    for _ in range(2):
        go(OpenDoor(direction=Direction.EAST), MoveParty(direction=Direction.EAST))
    assert game.dungeon_state.location.position == (2, 0), "the barrow's own key opens its last door"


def test_winning_on_round_zero_survives_the_document():
    campaign = prepared()
    quest = build_fetch_quest(concludes_adventure=True, activation=None)
    adventure = build_adventure().model_copy(update={"quests": (quest,)})
    campaign.add_adventure(adventure, key="road")
    with pytest.raises(ValueError, match="duplicate"):
        campaign.add_adventure(adventure, key="road")
    game = campaign.open("road", seed=0)
    assert game.execute(CompleteQuest(quest_id=quest.id)).accepted
    # A wipe after victory ends the campaign without taking the win away.
    assert game.execute(DamageMember(character_id="character-0001", amount=6)).accepted
    campaign.close(game)
    campaign = restored(campaign)
    assert campaign.runs[-1].outcome == "won" and campaign.adventures[-1].status == "won"
    assert campaign.over


@pytest.mark.parametrize(
    "damage",
    [
        lambda p: p["adventures"][1].update(key="mines"),
        lambda p: p["adventures"][1]["adventure"]["dungeons"][0]["levels"][0].update(entrance=[500, 0]),
        lambda p: p["runs"][0].update(number=2),
        lambda p: p["runs"][0].update(closed_round=None),
        lambda p: p["runs"][0].update(outcome="won"),
        lambda p: p["party_state"].update(provisions_day=9),
        lambda p: p["setting_state"]["towns"].clear(),
        lambda p: p["adventures"][0]["state"].update(left_round=9),
        lambda p: p["adventures"][0]["state"].update(flag_rounds={"absent": 0}),
        lambda p: p["adventures"][0]["state"]["dungeon"].update(piles={"delve:1:500,0": []}),
        lambda p: p.update(adventures=[{}] * (MAX_CAMPAIGN_ADVENTURES + 1)),
        lambda p: p.update(runs=[{}] * (MAX_CAMPAIGN_RUNS + 1)),
    ],
    ids=[
        "duplicate",
        "unplayed",
        "number",
        "open",
        "outcome",
        "party",
        "town",
        "round",
        "flag",
        "pile",
        "count",
        "runs",
    ],
)
def test_bad_campaign_documents_are_refused(damage):
    campaign = prepared()
    game = campaign.open("mines", seed=11)
    assert game.execute(LeaveAdventure()).accepted
    campaign.close(game)
    document = save_campaign(campaign)
    damage(document["payload"])
    with pytest.raises(ContentValidationError):
        load_campaign(document)


def test_campaign_limits_refuse_growth_before_it_would_prevent_loading(monkeypatch):
    monkeypatch.setattr(persistence, "MAX_CAMPAIGN_ADVENTURES", 2)
    monkeypatch.setattr(persistence, "MAX_CAMPAIGN_RUNS", 1)
    campaign = prepared()
    campaign.open("mines", seed=7)
    campaign.abandon()
    with pytest.raises(ValueError, match="at most 2"):
        campaign.add_adventure(build_adventure(), key="third")
    assert campaign.check_open("mines")[0].code == "campaign.run.limit"
    with pytest.raises(StartRefused, match="campaign.run.limit"):
        campaign.open("mines", seed=8)
    assert len(restored(campaign).runs) == 1


def test_a_new_authoring_rule_can_refuse_an_opening_without_blocking_the_campaign():
    document = save_campaign(prepared())
    document["payload"]["adventures"][0]["adventure"]["town"]["travel_turns"]["nowhere"] = 1
    campaign = load_campaign(document)
    with pytest.raises(StartRefused) as error:
        campaign.open("mines", seed=7)
    assert error.value.rejections[0].code == "session.start.adventure_invalid"
    assert campaign.check_open("tomb") == ()


def test_listener_data_is_opaque_to_serialization_and_the_costly_keys_check():
    campaign = prepared()
    game = campaign.open("mines", seed=7)
    assert game.execute(LeaveAdventure()).accepted
    game.listener_state["probe"] = {"bytes": b"\xff", 3: (1, 2), "k" * 2_000: [0] * 1_000}
    expected = save_game(game)["payload"]["adventure_state"]["listener_state"]
    campaign.close(game)
    document = save_campaign(campaign)
    assert document["payload"]["adventures"][0]["state"]["listener_state"] == expected
    assert load_campaign(document).adventures[0].state.listener_state == expected

    again = campaign.open("mines", seed=8)
    again.listener_state["probe"].clear()
    assert campaign.adventures[0].state.listener_state == expected
    loaded = load_game(save_game(again))
    assert loaded.opening == again.opening
    assert loaded.execute(ResumeAdventure()).accepted and loaded.execute(LeaveAdventure()).accepted
    assert campaign.check_close(loaded) == ()


def test_a_handed_off_party_keeps_its_clock_and_prior_commitments():
    original = build_adventure().model_copy(update={"start_hour": 16, "quests": (build_fetch_quest(),)})
    game = GameSession.new(build_party(), original, seed=7, key="first")
    assert game.execute(AdvanceTime(n=15, unit="round")).accepted
    assert game.execute(LeaveAdventure()).accepted
    state = game.hand_off().party_state
    assert "holy_water" in state.needed["first"]
    campaign = Campaign.start("Road", state, id="road")
    assert campaign.party_state == state and campaign.party_state.party is not state.party
    campaign.add_adventure(build_adventure(), key="second")
    campaign = restored(campaign)
    second = campaign.open("second", seed=8)
    assert second.clock.rounds == 15 and second.hour == 16
    assert second.execute(LeaveAdventure()).accepted
    campaign.close(second)
    assert restored(campaign).party_state.needed["first"] == state.needed["first"]


def test_a_malformed_key_is_an_unknown_adventure():
    campaign = prepared()
    reasons = campaign.check_open("Not a key")
    assert [reason.code for reason in reasons] == ["campaign.adventure.unknown"]
    with pytest.raises(StartRefused) as error:
        campaign.open("Not a key", seed=7)
    assert error.value.rejections == reasons and not campaign.runs


def test_a_foreign_key_stays_taken_when_the_party_leaves_the_relic_in_another_adventure():
    relic = GearTemplate(id="relic", name="Relic", cost_gp=0)
    tomb = build_adventure().model_copy(update={"items": (relic,)})
    game = GameSession.new(build_party(), tomb, key="tomb", seed=7)
    assert game.execute(GrantItem(character_id="character-0001", item_id="relic")).accepted
    assert game.execute(LeaveAdventure()).accepted
    campaign = Campaign.start("Road", game.hand_off().party_state, id="road")
    assert "tomb" not in campaign.party_state.needed
    with pytest.raises(ValueError, match="tomb"):
        campaign.add_adventure(tomb, key="tomb")

    campaign.add_adventure(build_adventure(wandering_chance=0), key="mines")
    mines = campaign.open("mines", seed=8)
    assert mines.execute(EnterDungeon(dungeon_id="delve")).accepted
    assert mines.execute(DropItems(character_id="character-0001", item_ids=("@tomb/relic",))).accepted
    assert mines.execute(TravelToTown()).accepted
    assert mines.execute(LeaveAdventure()).accepted
    campaign.close(mines)
    campaign = restored(campaign)
    assert not campaign.party_state.items
    assert campaign.adventures[0].state.items[0].id == "@tomb/relic"
    with pytest.raises(ValueError, match="tomb"):
        campaign.add_adventure(tomb, key="tomb")


def test_the_campaign_clock_tracks_uninterrupted_runs_from_the_first_opening():
    campaign = prepared()
    document = save_campaign(campaign)
    document["payload"]["party_state"]["clock"]["rounds"] = 1
    with pytest.raises(ContentValidationError, match="clock"):
        load_campaign(document)

    campaign.open("mines", seed=7)
    campaign.abandon()
    campaign.open("tomb", seed=8)
    document = save_campaign(campaign)
    payload = document["payload"]
    payload["party_state"]["clock"]["rounds"] = 1
    with pytest.raises(ContentValidationError, match="clock"):
        load_campaign(document)
    payload["runs"][1]["opened_round"] = 1
    with pytest.raises(ContentValidationError, match="opening round"):
        load_campaign(document)
    payload["runs"][0].update(opened_round=1, closed_round=1)
    with pytest.raises(ContentValidationError, match="opening round"):
        load_campaign(document)
    payload["from_party_state"] = True
    assert load_campaign(document).open_run.opened_round == 1


def test_a_plain_party_of_statues_cannot_start_a_campaign():
    party = build_party([("Ada", "fighter")])
    party.members[0].conditions = (ActiveCondition(condition=Condition.PETRIFIED),)
    with pytest.raises(StartRefused) as error:
        Campaign.start("Road", party, id="road")
    assert [reason.code for reason in error.value.rejections] == ["session.start.party_fallen"]
    assert party.members[0].id is None


def test_a_campaign_saved_by_3_1_keeps_its_document_and_plays_on():
    document = json.loads((Path(__file__).parent / "saves" / "campaign_3.1.0.json").read_text(encoding="utf-8"))
    assert document["engine_version"] == "3.1.0"
    campaign = load_campaign(document)
    assert save_campaign(campaign)["payload"] == document["payload"]
    assert campaign.setting is campaign.view("player").chart is None
    game = campaign.open("mine", seed=12)
    play(game, ResumeAdventure(), AdvanceTime(n=1, unit="turn"), LeaveAdventure())
    campaign.close(replay_session(save_game(game)))
    assert restored(campaign).adventures[0].state.flags == {"dug": 1}
    assert [(run.opened_round, run.closed_round) for run in campaign.runs] == [(0, 7), (7, 67)]


def test_the_refusal_for_a_bundled_map_says_how_to_play_it():
    with pytest.raises(ValueError, match="start the campaign with"):
        prepared().add_adventure(crypt(), key="crypt")
    campaign = Campaign.start("Road", build_party(), id="road", setting=QUIET_VALE)
    with pytest.raises(ValueError, match="different setting.*pass a placement"):
        campaign.add_adventure(wood(), key="other")


def test_a_campaign_chooses_one_map_and_fixes_a_placement_at_the_first_opening():
    here, there = AdventurePlacement(town="alder"), AdventurePlacement(town="bell")
    invalid = AdventurePlacement(town="nowhere")
    no_map = prepared()
    with pytest.raises(ValueError, match="setting"):
        no_map.add_adventure(adventure(), key="crypt", placement=here)
    with pytest.raises(ValueError, match="setting"):
        no_map.place_adventure("mines", here)
    with pytest.raises(ValueError, match="frozen"):
        no_map.setting = ASHVALE
    with pytest.raises(ContentValidationError, match="off the map"):
        bad = ASHVALE.model_copy(update={"towns": (ALDER.model_copy(update={"at": "9901"}),)})
        Campaign.start("Road", build_party(), id="road", setting=bad)
    campaign = Campaign.start("Road", build_party(), id="road", setting=QUIET_VALE)
    with pytest.raises(ContentValidationError, match="unknown town"):
        campaign.add_adventure(adventure(), key="crypt", placement=invalid)
    campaign.add_adventure(adventure(), key="crypt")
    campaign = restored(campaign)
    assert campaign.check_open("crypt")[0].code == "campaign.adventure.unplaced"
    with pytest.raises(StartRefused, match="campaign.adventure.unplaced"):
        campaign.open("crypt", seed=11)
    assert not campaign.runs
    with pytest.raises(ValueError, match="unknown adventure"):
        campaign.place_adventure("absent", here)
    campaign.place_adventure("crypt", here)
    with pytest.raises(ContentValidationError, match="unknown town"):
        campaign.place_adventure("crypt", invalid)
    assert campaign.adventures[0].placement == here
    campaign.place_adventure("crypt", there)
    game = campaign.open("crypt", seed=11)
    assert game.view("player").town_name == "Bell"
    with pytest.raises(ValueError, match="fixed"):
        campaign.place_adventure("crypt", here)
    campaign.abandon()
    with pytest.raises(ValueError, match="fixed"):
        campaign.place_adventure("crypt", here)


def test_a_bundled_map_is_stored_once_and_close_compares_both_documents():
    campaign = Campaign.start("Road", build_party(), id="road", setting=QUIET_VALE)
    bundled = crypt(placement=AdventurePlacement(town="alder"), dungeons=(), quests=())
    campaign.add_adventure(bundled, key="road")
    game = campaign.open("road", seed=0)
    play(game, LeaveAdventure())
    campaign, game = resume(campaign, game)
    payload = save_campaign(campaign)["payload"]
    assert payload["setting"] == QUIET_VALE.model_dump(mode="json")
    entry = payload["adventures"][0]
    assert entry["placement"] == bundled.placement.model_dump(mode="json")
    assert {"setting", "placement"}.isdisjoint(entry["adventure"])
    original = game.adventure
    game.adventure = original.model_copy(update={"setting": QUIET_VALE.model_copy(update={"name": "Elsewhere"})})
    refused(campaign, game)
    game.adventure = original.model_copy(update={"placement": AdventurePlacement(town="bell")})
    refused(campaign, game)
    game.adventure = original
    campaign.close(game)
    assert restored(campaign).adventures[0].adventure == bundled


def test_starting_a_campaign_keeps_the_marching_day_but_starts_at_the_new_home_town():
    game = listening(GameSession.new(build_party(), crypt(setting=QUIET_VALE), seed=3))
    play(game, SetOut(), *TO_THE_CRYPT, Travel(direction="south", forced=True), Travel(direction="north", forced=True))
    play(game, PlaceParty(location={"kind": "town", "town_id": "alder"}, ends_expedition=True), LeaveAdventure())
    party = game.hand_off().party_state
    assert party.journey.overmarched and party.journey.day.marched == 12 * HOUR
    campaign = Campaign.start("Road", party, id="road", setting=QUIET_VALE)
    campaign.add_adventure(crypt(home="bell", setting=QUIET_VALE), key="next")
    campaign = restored(campaign)
    assert campaign.view("player").at is None
    game = campaign.open("next", seed=5)
    assert game.view("player").town_name == "Bell"
    play(game, SetOut())
    march = Travel(direction="northwest", forced=True)
    assert [reason.code for reason in game.preview(march)] == ["travel.day.spent"]
    play(game, Rest(kind="night"))
    assert [reason.code for reason in game.preview(march)] == ["travel.day.rest_owed"]
    play(game, Rest(kind="day"), march)


def on_the_road():
    campaign = Campaign.start("Road", build_party(), id="road", setting=QUIET_VALE)
    campaign.add_adventure(crypt(at="0302", setting=QUIET_VALE), key="first")
    other = crypt("The tomb", at="0402", home="bell")
    bare = other.model_copy(update={"setting": None, "placement": None})
    campaign.add_adventure(bare, key="second", placement=other.placement)
    assert campaign.view("player").chart.sites == ()
    game = campaign.open("first", seed=3)
    assert game.view("player").town_name == "Alder"
    play(game, LeaveBehind(character_id=MAGE), SetOut(), *TO_THE_CRYPT[:2])
    play(game, GrantCoins(character_id=LEAD, coins={"gp": 100}), LeaveAdventure())
    campaign, game = resume(campaign, game)
    campaign.close(game)
    return campaign


def test_the_chart_keeps_the_name_found_even_after_a_dungeon_is_renamed():
    document = save_campaign(on_the_road())
    dungeon = document["payload"]["adventures"][0]["adventure"]["dungeons"][0]
    original = dungeon["name"]
    dungeon["name"] = "The renamed vault"
    campaign = load_campaign(document)
    game = campaign.open("first", seed=8)
    play(game, ResumeAdventure(), LeaveAdventure())
    campaign.close(game)
    assert campaign.view("player").chart.sites[0].name == original
    document["payload"]["adventures"][0]["placement"]["dungeons"]["vault"]["at"] = "0402"
    with pytest.raises(ContentValidationError, match="first.*vault"):
        load_campaign(document)


def test_loading_checks_the_whole_setting_only_once(monkeypatch):
    document = save_campaign(on_the_road())
    checked, measured = [], []
    check_map, excesses = documents._map_problems, _limits._excesses

    def check(setting):
        checked.append(setting.id)
        return check_map(setting)

    def measure(value, *args, **kwargs):
        if isinstance(value, Setting):
            measured.append(value.id)
        yield from excesses(value, *args, **kwargs)

    monkeypatch.setattr(documents, "_map_problems", check)
    monkeypatch.setattr(_limits, "_excesses", measure)
    load_campaign(document)
    assert checked == measured == ["ashvale"]


def test_a_campaign_document_checks_the_trip_map_and_history_together():
    campaign = on_the_road()
    game = campaign.open("second", seed=8)
    play(game, LeaveAdventure())
    game.party_state.expedition = None
    refused(campaign, game)
    campaign.abandon()
    campaign = restored(campaign)
    good = json.dumps(save_campaign(campaign))
    for damage in (
        lambda p: p.pop("setting"),
        lambda p: p["adventures"][1].pop("placement"),
        lambda p: p["adventures"][1]["placement"].update(town="gone"),
        lambda p: p["adventures"][1]["placement"].update(flags={"a": "same", "b": "same"}),
        lambda p: p["adventures"][0]["adventure"].update(setting=p["setting"]),
        lambda p: p["adventures"][0]["state"]["dungeon"]["location"].update(kind="town", town_id="alder"),
        lambda p: p["party_state"].pop("journey"),
        lambda p: p["party_state"].update(expedition=None),
        lambda p: p["party_state"]["journey"].update(setting="elsewhere"),
        lambda p: p["party_state"]["journey"].update(at="9999"),
        lambda p: p["setting_state"]["towns"].pop("ashvale:alder"),
        lambda p: p["setting_state"]["towns"].update(gone=p["setting_state"]["towns"]["ashvale:alder"]),
        lambda p: p["setting_state"]["regions"].pop("ashvale"),
        lambda p: p["setting_state"]["regions"]["ashvale"]["sites"].update(second=[]),
        lambda p: p["setting_state"]["regions"]["ashvale"]["sites"]["first"][0].update(at="0101"),
        lambda p: p["setting_state"]["regions"]["ashvale"].update(flags={"a": 1}, flag_rounds={"a": 99999}),
    ):
        document = json.loads(good)
        damage(document["payload"])
        with pytest.raises(ContentValidationError):
            load_campaign(document)


def test_one_trip_between_adventures_to_a_win_and_a_return_in_the_other_town():
    campaign = restored(on_the_road())
    before = save_campaign(campaign)
    assert campaign.check_open("second") == () and save_campaign(campaign) == before
    view = campaign.view("player")
    assert view.at == "0302" and view.town_id is None
    (waiting,) = view.party.away
    assert (waiting.id, waiting.town_id, waiting.town_name) == (MAGE, "alder", "Alder")
    assert [(site.adventure, site.at) for site in view.chart.sites] == [("first", "0302")]
    assert "The tomb" not in view.model_dump_json() and "0402" not in view.model_dump_json()
    game = listening(campaign.open("second", seed=9))
    assert game.mode == SessionMode.TRAVELING and game.party_state.expedition == campaign.party_state.expedition
    travel = game.view("player").travel
    assert travel.at == "0302" and not travel.entrances and not game.execute(CRYPT).accepted
    assert [(site.adventure, site.at) for site in travel.chart.sites] == [("first", "0302"), ("second", "0402")]
    play(game, Travel(direction="southeast"), CRYPT)
    play(game, loot(game), LeaveDungeon(), Travel(direction="southeast"))
    events = play(game, EnterTown())
    assert next(event for event in events if event.code == "session.xp.adventure_award").treasure_xp == 600
    assert game.mode == SessionMode.VICTORY
    campaign.close(replay_session(save_game(game)))
    campaign = restored(campaign)
    assert campaign.party_state.expedition is None
    assert [run.outcome for run in campaign.runs] == ["left", "won"]
    assert campaign.view("player").town_id == "bell"
    game = campaign.open("first", seed=5)
    play(game, ResumeAdventure())
    assert game.view("player").town_name == "Bell"


def test_a_party_that_falls_on_the_same_trip_can_carry_on_from_the_first_town():
    campaign = restored(on_the_road())
    game = campaign.open("second", seed=9)
    play(game, *(DamageMember(character_id=member, amount=99) for member in (LEAD, SECOND, THIRD)))
    campaign, game = resume(campaign, game)
    refused(campaign, game, "campaign.party.can_carry_on")
    assert campaign.check_close(game)[0].params == {"town": "alder", "characters": (MAGE,)}
    play(game, CarryOn(character_ids=(MAGE,)))
    campaign.close(replay_session(save_game(game)))
    campaign = restored(campaign)
    assert not campaign.over and campaign.runs[-1].outcome == "fallen"
    assert campaign.party_state.expedition is None
    back = campaign.open("second", seed=8)
    play(back, ResumeAdventure())
    assert back.view("player").town_name == "Alder" and back.party.members[0].id == MAGE


def test_the_campaign_and_the_next_game_keep_a_lost_partys_chart_and_another_adventures_site():
    quiet = {"zones": (ZoneSpec(id="patrol", hexes=("0505", "0504", "0404"), chance_in_six=0),)}
    first = wood(dungeons={"vault": SitePlacement(at="0404", charted=False)}, region=quiet)
    campaign = Campaign.start("Wood", build_party(), id="wood", setting=first.setting)
    campaign.add_adventure(first, key="first")
    campaign.add_adventure(wood(region=quiet), key="second")
    game = campaign.open("first", seed=LEFT)
    play(game, SetOut(), NORTH, LeaveAdventure())
    assert game.party_state.journey.at == "0404" and game.party_state.journey.reckoned == "0504"
    campaign.close(game)
    campaign = restored(campaign)
    view = campaign.view("player")
    assert view.at == "0504" and "0404" not in view.model_dump_json()
    assert view.chart == game.view("player").travel.chart
    assert [(site.adventure, site.at) for site in view.chart.sites] == [("first", "0504")]
    second = campaign.open("second", seed=5)
    travel = second.view("player").travel
    assert travel.chart == view.chart and not travel.entrances


def test_a_win_underground_settles_the_trip_and_only_the_next_game_reveals_the_exit():
    campaign = Campaign.start("Road", build_party(), id="road", setting=QUIET_VALE)
    caves = (cave("vault", "grotto"), cave("grotto", "vault"))
    quest = build_fetch_quest(
        concludes_adventure=True, activation=None, wins_on="completion", objectives=build_fetch_quest().objectives[:1]
    )
    first = build_adventure().model_copy(update={"dungeons": caves, "quests": (quest,), "town": TownSpec(name="Inn")})
    sites = {"vault": SitePlacement(at="0103"), "grotto": SitePlacement(at="0402", charted=False)}
    campaign.add_adventure(first, key="first", placement=AdventurePlacement(town="alder", dungeons=sites))
    campaign.add_adventure(crypt(), key="next")
    game = campaign.open("first", seed=3)
    play(game, SetOut(), CRYPT, UseStairs(), CompleteQuest(quest_id=quest.id))
    assert game.mode == SessionMode.VICTORY
    campaign.close(game)
    campaign = restored(campaign)
    assert campaign.party_state.expedition is None and campaign.view("player").at == "0103"
    assert "0402" not in campaign.view("player").model_dump_json()
    second = campaign.open("next", seed=4)
    assert second.view("player").travel.at == "0402" and second.party_state.expedition is not None


def test_a_shared_mark_before_the_first_opening_fires_once_when_time_first_moves():
    campaign = Campaign.start("Road", build_party(), id="road", setting=QUIET_VALE)
    alarm = TriggerSpec(
        id="alarm",
        when=TimeElapsedPattern(turns=6, since_flag="omen"),
        consequences=(IncrementFlag(key="rings", by=1),),
        repeatable=True,
    )
    campaign.add_adventure(adventure(), key="first", placement=AdventurePlacement(town="alder", flags={"lit": "fire"}))
    next_game = adventure().model_copy(update={"triggers": (alarm,)})
    campaign.add_adventure(next_game, key="next", placement=AdventurePlacement(town="bell", flags={"omen": "fire"}))
    first = campaign.open("first", seed=1)
    play(first, SetFlag(key="lit", value=True), AdvanceTime(n=8, unit="turn"), LeaveAdventure())
    campaign.close(first)
    game = campaign.open("next", seed=2)
    play(game, SetFlag(key="ready", value=True))
    assert "rings" not in game.flags
    campaign, game = resume(campaign, game)
    events = play(listening(game), AdvanceTime(n=1, unit="round"))
    assert [(e.rounds_total, e.missed_for) for e in events if e.code == "session.time.elapsed"] == [(360, "once")]
    assert game.flags["rings"] == 1
    play(game, AdvanceTime(n=1, unit="turn"), LeaveAdventure())
    campaign.close(replay_session(save_game(game)))
    again = listening(restored(campaign).open("next", seed=3))
    play(again, ResumeAdventure(), AdvanceTime(n=1, unit="day"))
    assert again.flags["rings"] == 1


def test_a_shared_flag_changes_town_and_keeps_the_round_of_a_write_while_away():
    changed = DescriptionVariant(condition=FlagEqualsCondition(key="saved", value=True), text="The bells ring.")
    town = TownSpec(name="Alder", description_when=(changed,))
    setting = ASHVALE.model_copy(update={"towns": (ALDER.model_copy(update={"town": town}), BELL)})
    campaign = Campaign.start("Road", build_party(), id="road", setting=setting)
    timer = TriggerSpec(
        id="alarm", when=TimeElapsedPattern(turns=1, since_flag="idol"), consequences=(SetFlag(key="rang", value=True),)
    )
    first = adventure().model_copy(update={"triggers": (timer,)})
    campaign.add_adventure(first, key="first", placement=AdventurePlacement(town="alder", flags={"idol": "saved"}))
    campaign.add_adventure(adventure(), key="next", placement=AdventurePlacement(town="bell", flags={"key": "saved"}))
    game = campaign.open("first", seed=7)
    play(game, AdvanceTime(n=5, unit="round"), SetFlag(key="idol", value=True), LeaveAdventure())
    campaign.close(game)
    second = campaign.open("next", seed=9)
    assert second.flags == {"key": True} and second.flag_rounds == {"key": 5}
    assert second.view("player").town_description == "The bells ring."
    play(second, AdvanceTime(n=8, unit="round"), SetFlag(key="key", value=False))
    play(second, AdvanceTime(n=65, unit="round"), LeaveAdventure())
    campaign.close(second)
    campaign = restored(campaign)
    game = campaign.open("first", seed=9)
    assert game.flags == {"idol": False} and game.flag_rounds == {"idol": 13}
    campaign, game = resume(campaign, game)
    events = play(listening(game), ResumeAdventure())
    assert game.flags["rang"] and not game.view("player").town_description
    assert [event.rounds_total for event in events if event.code == "session.time.elapsed"] == [73]
    assert replay_session(save_game(game)).flags == game.flags


def as_first_run(game, **options):
    before = save_game(game)
    assert Campaign.check_from_game(game, **options) == ()
    assert save_game(game) == before
    campaign = Campaign.from_game("Road", game, id="road", **options)
    assert save_game(game) == before
    assert campaign.party_state.party is not game.party
    assert campaign.setting_state is not game.setting_state
    assert campaign.adventures[0].state is not game.adventure_state
    assert campaign.adventures[0].adventure is game.adventure
    if options.get("ruleset") is None:
        assert campaign.ruleset is game.ruleset
    opening = before["payload"]["run"].get("opening")
    if opening is not None:
        opening["adventure_state"].pop("listener_state")
        assert (
            campaign.runs[0].opening_digest == hashlib.sha256(json.dumps(opening, sort_keys=True).encode()).hexdigest()
        )
    return restored(campaign)


def compare_first_runs(played, commands, *, seed=3, state=None):
    """Play the same commands in a campaign and a standalone game, then compare both histories."""
    campaign = Campaign.start("Road", state or build_party(), id="road", setting=played.setting)
    campaign.add_adventure(played, key="first")
    opened = campaign.open("first", seed=seed)
    standalone = GameSession.new(state or build_party(), played, seed=seed, key="original")
    for game in (opened, standalone):
        play(listening(game), *commands)
    campaign.close(opened)
    converted = as_first_run(load_game(save_game(standalone)), key="first")
    expected, actual = (save_campaign(c)["payload"] for c in (campaign, converted))
    assert expected["runs"][0].pop("opening_digest") != actual["runs"][0].pop("opening_digest")
    if state is not None:
        # Campaign.start drops a previous map's encounter check (#1086).
        assert actual["party_state"]["journey"].pop("check") == state.journey.check.model_dump(mode="json")
    assert actual == expected
    assert converted.view("player") == campaign.view("player")
    return campaign, converted


def test_from_game_renames_the_adventure_after_a_fall_and_a_new_party():
    commands = (
        LeaveBehind(character_id=MAGE),
        GrantItem(character_id=SECOND, item_id="silver-key"),
        IN_THE_VAULT,
        *(DamageMember(character_id=member, amount=99) for member in (LEAD, SECOND, THIRD)),
        CarryOn(character_ids=(MAGE,)),
    )
    _, converted = compare_first_runs(adventure(), commands)
    assert converted.runs[0].outcome == "fallen" and not converted.over
    assert converted.party_state.needed["first"] == ["@first/idol", "@first/silver-key"]


def test_from_game_preserves_an_open_trip_and_a_lost_partys_position():
    campaign, converted = compare_first_runs(wood(), (SetOut(), NORTH, LeaveAdventure()), seed=LEFT)
    assert converted.view("player").at == "0504"
    game = converted.open("first", seed=77)
    assert save_game(game) == save_game(campaign.open("first", seed=77))
    assert game.party_state.journey.at == "0404" and game.party_state.expedition is not None
    play(game, ResumeAdventure())
    assert game.mode is SessionMode.TRAVELING


def test_from_game_preserves_a_previous_maps_encounter_check():
    game = GameSession.new(build_party(), crypt(at="0302"), seed=3)
    play(game, SetOut(), *TO_THE_CRYPT[:2], Rest(kind="night"))
    play(game, PlaceParty(location={"kind": "town", "town_id": "alder"}, ends_expedition=True), LeaveAdventure())
    state = game.hand_off().party_state
    assert state.journey.check is not None and state.journey.check.due is None
    compare_first_runs(wood(), (LeaveAdventure(),), state=state)


def test_from_game_protects_the_idol_in_other_adventures_until_the_party_wins():
    game = GameSession.new(build_party(), adventure(), key="first", seed=3)
    play(game, IN_THE_VAULT)
    play(game, loot(game), TravelToTown(), LeaveAdventure())
    campaign = as_first_run(game)
    campaign.add_adventure(build_adventure(), key="second")
    second = campaign.open("second", seed=4)
    (idol,) = second.member(LEAD).inventory.valuables
    sell = SellTreasure(item_ids=(idol.instance_id,))
    assert [r.code for r in second.execute(sell).rejections] == ["town.sell.still_needed"]
    play(second, LeaveAdventure())
    campaign.close(second)
    first = campaign.open("first", seed=5)
    play(first, ResumeAdventure(), CompleteQuest(quest_id="last"))
    assert first.mode is SessionMode.VICTORY
    campaign.close(first)
    play(campaign.open("second", seed=6), ResumeAdventure(), sell)


def test_from_game_records_the_opening_round_of_a_party_from_another_game():
    previous = GameSession.new(build_party(), build_adventure(), key="old", seed=7)
    play(previous, AdvanceTime(n=15, unit="round"), LeaveAdventure())
    game = GameSession.new(previous.hand_off().party_state, adventure(), seed=8)
    play(game, AdvanceTime(n=2, unit="round"), LeaveAdventure())
    campaign = as_first_run(game)
    assert campaign.from_party_state
    assert (campaign.runs[0].opened_round, campaign.runs[0].closed_round) == (15, 17)


@pytest.mark.parametrize("evidence", ["none", "hour", "needed", "away"])
def test_from_game_recognizes_prior_history_at_round_zero(evidence):
    previous = GameSession.new(
        build_party(), adventure() if evidence == "needed" else build_adventure(), key="old", seed=4
    )
    if evidence == "away":
        play(previous, LeaveBehind(character_id=MAGE))
    play(previous, LeaveAdventure())
    state = previous.hand_off().party_state
    assert state.clock.rounds == 0
    assert bool(state.needed) == (evidence == "needed")
    assert bool(state.away) == (evidence == "away")
    hour = (state.start_hour + 1) % 24 if evidence == "hour" else state.start_hour
    game = GameSession.new(state, adventure().model_copy(update={"start_hour": hour}), key="first", seed=3)
    play(game, LeaveAdventure())
    assert as_first_run(game).from_party_state == (evidence != "none")
    if evidence == "needed":
        refused_first_run(game, "session.hand_off.key_in_use", {"key": "old"}, key="old")


def test_from_game_uses_the_ending_mode_after_a_cure_on_the_road():
    game = GameSession.new(build_party(), crypt(), key="first", seed=3)
    play(game, SetOut(), GrantCoins(character_id=LEAD, coins={"gp": 400}))
    for member in (LEAD, SECOND, THIRD, MAGE):
        play(game, SetMemberCondition(character_id=member, condition=Condition.PETRIFIED))
    play(game, ClearMemberCondition(character_id=LEAD, condition=Condition.PETRIFIED))
    assert game.mode is SessionMode.GAME_OVER and not game.party_state.fallen
    assert game.party_state.expedition is not None
    campaign = as_first_run(game)
    assert campaign.runs[0].outcome == "fallen" and not campaign.over
    assert campaign.party_state.expedition is None
    back = campaign.open("first", seed=5)
    play(back, ResumeAdventure())
    assert back.member(LEAD).xp == game.member(LEAD).xp == 0

    play(game, PlaceParty(location={"kind": "wilderness"}, hex="0302"), LeaveAdventure())
    campaign = as_first_run(game)
    assert campaign.runs[0].outcome == "left" and campaign.party_state.expedition is not None


@pytest.mark.parametrize("outcome", ["left", "won"])
def test_from_game_keeps_the_outcome_when_the_party_later_falls_and_carries_on(outcome):
    game = GameSession.new(build_party(), crypt() if outcome == "left" else adventure(), seed=3)
    play(game, LeaveBehind(character_id=MAGE))
    if outcome == "left":
        play(game, SetOut(), LeaveAdventure())
    else:
        play(game, CompleteQuest(quest_id="last"))
        assert game.mode is SessionMode.VICTORY
    play(game, *(DamageMember(character_id=member, amount=99) for member in (LEAD, SECOND, THIRD)))
    assert game.party_state.fallen
    play(game, CarryOn(character_ids=(MAGE,)))
    assert as_first_run(game).runs[0].outcome == outcome


def refused_first_run(game, code, params, **options):
    before = save_game(game)
    reasons = Campaign.check_from_game(game, **options)
    assert save_game(game) == before
    assert [(reason.code, reason.params) for reason in reasons] == [(code, params)]
    with pytest.raises(StartRefused) as error:
        Campaign.from_game("Road", game, id="road", **options)
    assert error.value.rejections == reasons
    assert save_game(game) == before
    return str(error.value)


@pytest.mark.parametrize(
    ("case", "code", "params"),
    [
        ("campaign", "campaign.game.in_campaign", {"campaign": "road", "run": 1}),
        ("return", "campaign.game.earlier_runs", {"adventures": ("first",)}),
        ("playing", "session.hand_off.still_playing", {"mode": "town"}),
        ("waiting", "campaign.party.can_carry_on", {"characters": (MAGE,)}),
        ("fallen", "session.start.party_fallen", {}),
        ("rules", "campaign.ruleset.field_fixed", {"fields": ("deprivation_penalties", "xp_award_timing")}),
        ("seed", "campaign.game.inconsistent", {}),
        ("flag", "campaign.game.inconsistent", {}),
        ("digest", "campaign.game.inconsistent", {}),
    ],
)
def test_from_game_refusals(case, code, params):
    game = GameSession.new(build_party(), adventure(), key="first", seed=3)
    options = {}
    if case == "campaign":
        game = prepared().open("mines", seed=3)
    elif case in ("waiting", "fallen"):
        if case == "waiting":
            # Checking who can carry on rolls for healing on a copy.
            play(game, DamageMember(character_id=MAGE, amount=1), LeaveBehind(character_id=MAGE))
            play(game, AdvanceTime(n=2, unit="day"))
        play(game, *(DamageMember(character_id=member.id, amount=99) for member in game.party.members))
    elif case != "playing":
        play(game, AdvanceTime(n=10, unit="round"), LeaveAdventure())
        if case == "return":
            left = game.hand_off()
            game = GameSession.new(
                left.party_state,
                game.adventure,
                seed=4,
                setting_state=left.setting_state,
                adventure_state=left.adventure_state,
            )
            play(game, ResumeAdventure(), LeaveAdventure())
            options["key"] = "renamed"
        elif case == "rules":
            assert game.party_state.expedition is None
            options["ruleset"] = Ruleset(deprivation_penalties=True, xp_award_timing="immediate")
        elif case == "flag":
            game.adventure_state.flag_rounds["missing"] = 0
        else:
            document = save_game(game)
            opening = document["payload"]["run"]["opening"]
            if case == "seed":
                opening["seed"] += 1
            elif case == "digest":
                opening["adventure_digest"] = "0" * 64
            game = load_game(document)
    message = refused_first_run(game, code, params, **options)
    if case == "flag":
        assert "flag" in message


def test_from_game_refuses_statues_even_without_fallen_records():
    game = GameSession.new(build_party([("Ada", "fighter")]), adventure(), seed=3)
    play(game, SetMemberCondition(character_id=LEAD, condition=Condition.PETRIFIED))
    document = save_game(game)
    document["payload"]["party_state"]["fallen"] = []
    game = load_game(document)
    assert not game.party_state.fallen
    refused_first_run(game, "session.start.party_fallen", {})


@pytest.mark.parametrize(
    ("block", "field", "value"),
    [
        ("party_state", "provisions_day", 1),
        ("party_state", "turns_since_rest", 10**1001),
        ("adventure_state", "won_round", 1),
        ("adventure_state", "flag_rounds", {"missing": 0}),
        ("setting_state", "towns", {}),
    ],
)
def test_from_game_requires_a_starting_session_that_replay_can_load(block, field, value):
    game = GameSession.new(build_party(), adventure(), seed=1)
    play(game, LeaveAdventure())
    document = save_game(game)
    document["payload"]["run"]["opening"][block][field] = value
    with pytest.raises(ContentValidationError):
        replay_session(document)
    refused_first_run(load_game(document), "campaign.game.inconsistent", {})


@pytest.mark.parametrize(
    ("block", "field"),
    [
        ("party_state", "turns_since_rest"),
        ("party_state", "clock"),
        ("clock", "rounds"),
        ("setting_state", "towns"),
        ("adventure_state", "won_round"),
        ("ruleset", "xp_award_timing"),
    ],
)
def test_from_game_requires_saved_fields_even_when_the_default_matches(block, field):
    game = GameSession.new(build_party(), crypt(), seed=3)
    play(game, LeaveAdventure())
    document = save_game(game)
    opening = document["payload"]["run"]["opening"]
    fields = opening["party_state"]["clock"] if block == "clock" else opening[block]
    del fields[field]
    message = refused_first_run(load_game(document), "campaign.game.inconsistent", {})
    assert field in message
    if field == "towns":
        # A later check would also reject a party whose town is missing from the map.
        assert "missing required fields" in message


@pytest.mark.parametrize(
    ("field", "value"),
    [("ruleset", {}), ("seed", True), ("seed", "1"), ("rounds", False), ("opened_round", "0")],
)
def test_from_game_refuses_defaults_and_coercions_that_replay_accepts(field, value):
    game = GameSession.new(build_party(), adventure(), seed=1)
    play(game, LeaveAdventure())
    document = save_game(game)
    opening = document["payload"]["run"]["opening"]
    if field == "rounds":
        opening["party_state"]["clock"][field] = value
    elif field == "opened_round":
        opening["adventure_state"][field] = value
    else:
        opening[field] = value
    assert replay_session(document).mode is SessionMode.LEFT
    refused_first_run(load_game(document), "campaign.game.inconsistent", {})


@pytest.mark.parametrize("left", [[], "bad", "0", False, -1])
def test_from_game_refuses_invalid_left_round_before_reporting_a_return(left):
    game = GameSession.new(build_party(), adventure(), seed=3)
    document = save_game(game)
    document["payload"]["run"]["opening"]["adventure_state"]["left_round"] = left
    refused_first_run(load_game(document), "campaign.game.inconsistent", {})


@pytest.mark.parametrize("number", [None, 0, True, "1", MAX_CAMPAIGN_RUNS + 1, pytest.param(10**5001, id="oversized")])
def test_from_game_checks_the_campaign_run_before_reporting_it(number):
    game = prepared().open("mines", seed=3)
    if number is None:
        del game.opening["run_number"]
    else:
        game.opening["run_number"] = number
        if type(number) is int and number > MAX_CAMPAIGN_RUNS:
            game = load_game(save_game(game))
    refused_first_run(game, "campaign.game.inconsistent", {})


def test_from_game_checks_the_opening_adventure_key_even_when_it_has_a_town():
    game = GameSession.new(build_party(), adventure(), seed=3, key="first")
    play(game, LeaveAdventure())
    document = save_game(game)
    opening = document["payload"]["run"]["opening"]
    opening["adventure_state"]["key"] = "other"
    towns = opening["setting_state"]["towns"]
    towns["other"] = towns.pop("first")
    assert "key" in refused_first_run(load_game(document), "campaign.game.inconsistent", {})


@pytest.mark.parametrize(("clock", "opened", "live"), [(5, 0, 0), (5, 0, 5), (0, 0, 5)])
def test_from_game_checks_all_three_opening_rounds(clock, opened, live):
    game = GameSession.new(build_party(), adventure(), seed=3)
    play(game, AdvanceTime(n=10, unit="round"), LeaveAdventure())
    document = save_game(game)
    opening = document["payload"]["run"]["opening"]
    opening["party_state"]["clock"]["rounds"] = clock
    opening["adventure_state"]["opened_round"] = opened
    document["payload"]["adventure_state"]["opened_round"] = live
    assert replay_session(document).mode is SessionMode.LEFT
    assert "round" in refused_first_run(load_game(document), "campaign.game.inconsistent", {})


@pytest.mark.parametrize("mismatch", ["levels", "quests"])
def test_from_game_refuses_progress_that_belongs_to_another_adventure(mismatch):
    game = GameSession.new(build_party(), adventure(), key="first", seed=3)
    play(game, IN_THE_VAULT)
    play(game, loot(game), TravelToTown(), LeaveAdventure())
    document = save_game(game)
    state = document["payload"]["adventure_state"]
    if mismatch == "levels":
        state["dungeon"]["explored"]["bogus:1"] = []
    else:
        state["quests"] = {}
    assert mismatch in refused_first_run(load_game(document), "campaign.game.inconsistent", {})


def test_from_game_lists_earlier_adventures_from_both_the_towns_and_the_chart():
    game = GameSession.new(build_party(), adventure(), seed=3, key="vault")
    play(game, LeaveAdventure())
    first = game.hand_off()
    game = GameSession.new(first.party_state, crypt(), seed=5, key="crypt", setting_state=first.setting_state)
    play(game, LeaveAdventure())
    second = game.hand_off()
    game = GameSession.new(second.party_state, adventure(), seed=7, key="new", setting_state=second.setting_state)
    refused_first_run(game, "campaign.game.earlier_runs", {"adventures": ("crypt", "vault")})


def test_from_game_recognizes_an_earlier_adventure_only_in_a_lost_partys_notes():
    forest = wood(dungeons={"vault": SitePlacement(at="0404", charted=False)})
    game = GameSession.new(build_party(), forest, seed=LEFT, key="old")
    play(game, SetOut(), NORTH)
    for member in (LEAD, SECOND, THIRD, MAGE):
        play(game, SetMemberCondition(character_id=member, condition=Condition.PETRIFIED))
    play(game, ClearMemberCondition(character_id=LEAD, condition=Condition.PETRIFIED))
    state = game.hand_off().party_state
    assert state.expedition is None and "old" in state.journey.notes[0].sites
    next_game = GameSession.new(state, wood(), seed=2, key="new")
    play(next_game, LeaveAdventure())
    refused_first_run(next_game, "campaign.game.earlier_runs", {"adventures": ("old",)})


def test_from_game_checks_the_start_without_executing_the_log():
    game = GameSession.new(build_party(), adventure(), seed=3)
    play(game, LeaveAdventure())
    game.command_log.append(ResumeAdventure())
    document = save_game(game)
    with pytest.raises(ContentValidationError, match="replayed command"):
        replay_session(document)
    assert as_first_run(load_game(document)).runs[0].outcome == "left"


def test_from_game_accepts_null_campaign_fields_and_a_digest_from_an_older_engine():
    game = GameSession.new(build_party(), adventure(), seed=3)
    play(game, LeaveAdventure())
    document = save_game(game)
    opening = document["payload"]["run"]["opening"]
    opening.update(campaign_id=None, run_number=None)
    as_first_run(load_game(document))
    opening.update(engine_version="3.2.0", adventure_digest="0" * 64)
    as_first_run(load_game(document))


def earlier_map_save():
    game = GameSession.new(build_party(), crypt(), key="first", seed=3)
    play(game, LeaveAdventure())
    document = save_game(game)
    document["payload"]["run"]["opening"]["engine_version"] = "3.2.0"
    return document


def test_from_game_refuses_a_map_the_engine_no_longer_accepts():
    document = earlier_map_save()
    town = document["payload"]["adventure"]["setting"]["towns"][1]["town"]
    town.update(offered_services=[{"kind": "outfitter", "name": "Shop"}], healing_prices={"raise_dead": 100})
    game = load_game(document)
    refused_first_run(
        game,
        "campaign.ruleset.field_fixed",
        {"fields": ("xp_award_timing",)},
        ruleset=Ruleset(xp_award_timing="immediate"),
    )
    assert "healing_prices" in refused_first_run(game, "session.start.setting_invalid", {})
    with pytest.raises(ContentValidationError, match="healing_prices"):
        Campaign.start("Road", build_party(), id="road", setting=game.adventure.setting)


def test_from_game_leaves_adventure_authoring_checks_to_open():
    document = earlier_map_save()
    document["payload"]["adventure"]["triggers"] = [
        {
            "id": "missing",
            "when": {"pattern_type": "hex_entered", "at": "9999"},
            "consequences": [{"command_type": "set_flag", "key": "x", "value": True}],
        }
    ]
    campaign = as_first_run(load_game(document))
    assert [r.code for r in campaign.check_open("first")] == ["session.start.placement_invalid"]
    campaign.add_adventure(crypt(), key="other")
    assert campaign.open("other", seed=4).mode is SessionMode.TOWN


def test_from_game_checks_arguments_before_refusing_a_game_in_progress():
    game = GameSession.new(build_party(), adventure(), seed=3)
    for call in (Campaign.check_from_game, lambda session, **kw: Campaign.from_game("Road", session, id="road", **kw)):
        with pytest.raises(ValueError, match="invalid adventure key"):
            call(game, key="Bad Key")
        with pytest.raises(TypeError, match="GameSession"):
            call(object())
        with pytest.raises(TypeError, match="Ruleset"):
            call(game, ruleset="wrong")
        with pytest.raises(ValueError, match="referee"):
            call(game, ruleset=Ruleset.model_construct(referee="absent", companion_control="referee"))
    with pytest.raises(ValueError):
        Campaign.from_game("", game, id="road")
    with pytest.raises(ValueError):
        Campaign.from_game("Road", game, id="x" * 201)


def test_from_game_uses_the_replacement_rules_only_for_future_runs():
    game = GameSession.new(build_party(), adventure(), key="first", seed=3, ruleset=Ruleset(deprivation_penalties=True))
    play(game, LeaveAdventure())
    assert as_first_run(game).ruleset == game.ruleset
    rules = game.ruleset.model_copy(update={"winning_town": "any"})
    before = rules.model_dump()
    campaign = as_first_run(game, ruleset=rules)
    assert rules.model_dump() == before
    assert campaign.ruleset == campaign.open("first", seed=4).ruleset == rules


def test_from_game_accepts_a_won_save_without_an_opening():
    path = Path(__file__).parent / "saves" / "barrow_won_2.38.0.json"
    game = load_game(json.loads(path.read_text()))
    assert game.opening is None
    campaign = as_first_run(game)
    assert campaign.runs[0].outcome == "won" and campaign.adventures[0].status == "won"
    assert campaign.runs[0].opening_digest == hashlib.sha256(b"null").hexdigest()

"""Play, save and recover campaigns independently of their open games."""

import json

import pytest

from crawl_fixtures import build_adventure, build_fetch_quest, build_party
from osrlib import persistence
from osrlib.core.effects import ActiveCondition, Condition
from osrlib.core.items import GearTemplate
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.campaign import Campaign
from osrlib.crawl.commands import (
    AdvanceTime,
    CarryOn,
    CompleteQuest,
    DamageMember,
    DropItems,
    EnterDungeon,
    GrantItem,
    LeaveAdventure,
    LeaveBehind,
    MoveParty,
    OpenDoor,
    Rejoin,
    ResumeAdventure,
    SessionMode,
    SetFlag,
    SetHiringIllWill,
    TakeTreasure,
    TravelToTown,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.interpreter import Interpreter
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

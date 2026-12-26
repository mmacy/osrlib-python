"""Play, save and recover campaigns independently of their open games."""

import json

import pytest

from crawl_fixtures import build_adventure, build_fetch_quest, build_party
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.campaign import Campaign
from osrlib.crawl.commands import (
    AdvanceTime,
    CompleteQuest,
    DamageMember,
    LeaveAdventure,
    SessionMode,
    SetFlag,
    SetHiringIllWill,
)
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
    assert campaign.check_open("mines")[0].code == "campaign.adventure.played"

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

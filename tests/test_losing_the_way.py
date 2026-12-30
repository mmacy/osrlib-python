"""A party loses its way on a setting's map and finds it again, and the players learn nothing before it does."""

import json

import pytest

from crawl_fixtures import build_party
from osrlib.core.effects import EffectDefinition
from osrlib.core.ruleset import Ruleset
from osrlib.core.wilderness import TRAVEL_STREAM
from osrlib.crawl.adventure import (
    Adventure,
    AdventurePlacement,
    Setting,
    SettingTown,
    SitePlacement,
    TownSpec,
    validate_adventure,
)
from osrlib.crawl.commands import (
    AdvanceTime,
    CarryOn,
    DamageMember,
    DropItems,
    EndEncounter,
    EndExpedition,
    EngageBattle,
    EnterDungeon,
    EnterTown,
    Evade,
    GrantCoins,
    GrantItem,
    LeaveAdventure,
    LeaveBehind,
    LeaveDungeon,
    MoveParty,
    OpenDoor,
    PlaceParty,
    Rest,
    SessionMode,
    SetFlag,
    SetOut,
    SpawnMonsters,
    TakeTreasure,
    Travel,
    UseStairs,
)
from osrlib.crawl.dungeon import Direction, PartyLocation
from osrlib.crawl.events import BearingsFoundEvent, CourseRolledEvent, HexEnteredEvent, HexReachedEvent
from osrlib.crawl.gates import TimeOfDayCondition
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.region import HexSpec, RegionSpec, RouteSpec, ZoneSpec
from osrlib.crawl.session import GameSession
from osrlib.crawl.states import ChartNote
from osrlib.crawl.triggers import HexEnteredPattern, TriggerSpec
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game
from test_hand_off import LEAD, MAGE, SECOND, THIRD, adventure, codes, play
from test_returning import attach
from test_setting import MAP_FOUND, one_zone
from test_travel import CRYPT, GUIDED, HOUR, cave, follow, survives_a_save_and_a_replay
from world_pairs import player_events, player_view, run_pair, streams

LEFT = 13
"""A seed whose first roll in a forest loses the way to the left, and whose second, after a meal, keeps it."""
FORAGES = 16
"""A seed whose first foraging feeds six."""

NORTH, SOUTH = Travel(direction="north"), Travel(direction="south")
NIGHT = Rest(kind="night")
VAULT = {"vault": SitePlacement(at="1313", charted=False)}
WOLF = SpawnMonsters(
    template_id="normal_wolf", count_fixed=1, distance_feet=300, stance="hostile", party_aware=True, aware=True
)
INN = SettingTown(id="inn", at="0505", town=TownSpec(name="Inn"))


def wood(
    hexes: dict[str, str] | None = None,
    dungeons: dict[str, SitePlacement] | None = None,
    guided_when=(),
    town: SettingTown = INN,
    region: dict | None = None,
    chance: int = 0,
    **fields,
) -> Adventure:
    """An adventure in a forest of 13 by 13 hexes where every hex looks the same, except for what a test puts there.

    Something comes at the party each day in `chance` cases in six, so by default nothing does.
    """
    rows = [["F"] * 13 for _ in range(13)]
    for address, letter in (hexes or {}).items():
        rows[int(address[2:]) - 1][int(address[:2]) - 1] = letter
    legend = {"F": "forest", "H": "hills", "S": "settled", "W": "water"}
    setting = Setting(
        id="wood",
        name="The Wood",
        region=RegionSpec(rows=tuple("".join(row) for row in rows), legend=legend, **(region or {})),
        towns=(town,),
    )
    setting = one_zone(setting, chance)
    placement = AdventurePlacement(town="inn", dungeons=dungeons or VAULT, guided_when=guided_when)
    played = adventure("The wood")
    quests = tuple(quest.model_copy(update={"wins_on": "return"}) for quest in played.quests)
    return played.model_copy(update={"setting": setting, "placement": placement, "quests": quests, **fields})


def start(played: Adventure, seed: int = LEFT) -> GameSession:
    game = GameSession.new(build_party(), played, seed=seed, ruleset=Ruleset(deprivation_penalties=False))
    game.register_listener(Interpreter(game))
    play(game, SetOut())
    return game


def astray(
    played: Adventure, at: str, believed: str, veer: int = 0, *, first=(), pile: str = "", seed: int = LEFT
) -> GameSession:
    """A party on `at` that takes it for `believed`, or one with its bearings when they're the same hex.

    The day's roll has been made, with `veer` for its result. The party has given the orders in `first` by the town,
    and the players know of a pile of coins on the hex `pile`.
    """
    game = start(played, seed)
    play(game, *first)
    document = json.loads(json.dumps(save_game(game)))
    if pile:
        document["payload"]["setting_state"]["regions"]["wood"]["piles"] = {pile: {"coins": {"gp": 5}}}
    journey = document["payload"]["party_state"]["journey"]
    journey |= {"at": at, "day": {"began": 0, "marched": 0, "slept": False, "veer": veer}}
    if at == believed:
        document["payload"]["setting_state"]["regions"]["wood"]["charted"].append(at)
    else:
        journey |= {"reckoned": believed, "notes": [{"reckoned": believed, "at": at, "sites": {}}]}
    game = load_game(document)
    game.register_listener(Interpreter(game))
    return game


def found(events) -> BearingsFoundEvent | None:
    return next((event for event in events if isinstance(event, BearingsFoundEvent)), None)


def entrances(game: GameSession) -> list[str]:
    return [one.dungeon_id for one in game.view("player").travel.entrances]


def charted(game: GameSession) -> list[str]:
    return [one.at for one in game.view("player").travel.chart.hexes]


# ---------------------------------------------------------------------------- losing the way


def test_a_party_veers_to_one_side_all_day_and_finds_out_when_it_sees_a_landmark():
    oak = HexSpec(at="0302", name="The Old Oak", landmark_range=1)
    game = start(wood(region={"places": (oak,)}))
    assert game.view("player").travel.moves[0].can_lose_way
    told: list[dict] = []
    true, steps = [], (NORTH, NORTH, NIGHT, NORTH)
    rolls: list[CourseRolledEvent] = []
    for step in steps:
        result = game.execute(step)
        told += player_events(result)
        true += [event.at for event in result.events if isinstance(event, HexReachedEvent)]
        rolls += [event for event in result.events if isinstance(event, CourseRolledEvent)]
        if step is NIGHT:
            assert charted(game) == ["0503", "0504", "0505"] and game.view("player").travel.at == "0503"
            assert game.party_state.journey.reckoned == "0503"
            hidden = json.dumps([told, player_view(game)])
            assert not any(f'"{address}"' in hidden for address in true)
    assert true == ["0404", "0304", "0303"], "northwest twice, and north on the day that the party kept its course"
    assert [(roll.code, roll.veer) for roll in rolls] == [("travel.course.lost", -1), ("travel.course.kept", 0)]
    assert [event["at"] for event in told if event["event_type"] == "hex_entered"] == ["0504", "0503", "0303"]
    bearings = found(result.events)
    assert (bearings.at, bearings.reckoned, bearings.reason) == ("0303", "0502", "landmark")
    assert charted(game) == ["0303", "0304", "0404", "0505"] and game.view("player").travel.at == "0303"
    assert game.party_state.journey.reckoned is None and game.party_state.journey.notes == []
    survives_a_save_and_a_replay(game)


@pytest.mark.parametrize(
    "fields",
    [
        *(
            {"region": {"routes": (RouteSpec(kind=kind, path=("0505", "0504")),)}}
            for kind in ("road", "trail", "river")
        ),
        {"region": {"places": (HexSpec(at="0502", name="Crow Tor", landmark_range=3),)}},
        {"guided_when": GUIDED},
        {"hexes": {"0505": "S"}},
    ],
    ids=["road", "trail", "river", "landmark", "guide", "settled"],
)
def test_a_safe_step_keeps_its_course_without_a_roll(fields):
    game = start(wood(**fields))
    assert not game.view("player").travel.moves[0].can_lose_way
    events = play(game, NORTH)
    assert game.party_state.journey.at == "0504" and game.party_state.journey.reckoned is None
    assert not any(isinstance(event, CourseRolledEvent) for event in events)
    assert TRAVEL_STREAM not in streams(game)


@pytest.mark.parametrize("other_side, at_risk", [("F", True), ("W", False)])
def test_a_party_that_veers_into_water_takes_the_way_nearest_its_own(other_side, at_risk):
    game = start(wood(hexes={"0404": "W", "0604": other_side}))
    assert game.view("player").travel.moves[0].can_lose_way is at_risk
    events = play(game, NORTH)
    assert "travel.course.lost" in codes(events)
    assert game.party_state.journey.at == "0504" and game.party_state.journey.reckoned is None


# ---------------------------------------------------------------------------- finding it again

ROAD = {"routes": (RouteSpec(kind="road", path=("0906", "1006")),)}
CHAPEL = HexSpec(at="0306", name="The Chapel")


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({}, None),
        ({"hexes": {"0306": "H"}}, None),
        ({"region": {"charted": ("0906",)}}, None),
        ({"hexes": {"0306": "H"}, "region": {"charted": ("0906",)}}, "chart"),
        ({"region": {**ROAD, "charted": ("0906",)}}, "chart"),
        ({"region": {**ROAD, "charted": ("1006",)}}, "chart"),
        ({"region": ROAD}, None),
        ({"hexes": {"0907": "W"}, "region": {"charted": ("1006",)}}, "chart"),
        ({"region": {"places": (CHAPEL,)}}, None),
        ({"region": {"places": (CHAPEL,), "charted": ("0306",)}}, "place"),
        ({"region": {"places": (CHAPEL.model_copy(update={"at": "0906"}),), "charted": ("0906",)}}, "chart"),
        ({"region": {"places": (HexSpec(at="0308", name="Crow Tor", landmark_range=2),)}}, "landmark"),
        (
            {"region": {"places": (HexSpec(at="0908", name="Crow Tor", landmark_range=2),), "charted": ("0908",)}},
            "chart",
        ),
        ({"town": INN.model_copy(update={"at": "0306"})}, "town"),
        ({"dungeons": {"vault": SitePlacement(at="0906")}}, "chart"),
        ({"dungeons": {"vault": SitePlacement(at="0906", shown_when=MAP_FOUND)}}, None),
        ({"dungeons": {"vault": SitePlacement(at="0306")}}, "place"),
        ({"dungeons": {"vault": SitePlacement(at="0306", charted=False)}}, None),
        ({"hexes": {"0307": "W"}, "dungeons": {"vault": SitePlacement(at="0907")}}, "chart"),
        ({"triggers": (TriggerSpec(id="ambush", when=HexEnteredPattern(at="0306")),)}, "arrival"),
        ({"triggers": (TriggerSpec(id="ambush", when=HexEnteredPattern(at="0906")),)}, None),
    ],
)
def test_what_tells_a_lost_party_where_it_is(fields, reason):
    """The party comes to 0306 and believes that it comes to 0906."""
    played = wood(**fields)
    game = astray(played, "0305", "0905")
    events = play(game, SOUTH)
    bearings = found(events)
    assert (bearings.reason if bearings else None) == reason
    here = game.view("player").travel
    drawn = {one.at: one for one in here.chart.hexes}
    assert here.at == next(event.at for event in events if isinstance(event, HexEnteredEvent))
    assert drawn[here.at].terrain == played.setting.region.terrain("0306")
    if reason is None:
        assert here.at == "0906" and "0905" in drawn and "0305" not in drawn
    else:
        assert here.at == "0306" and "0305" in drawn and "0905" not in drawn
    survives_a_save(game)


@pytest.mark.parametrize(("pile", "reason"), [("0306", "place"), ("0906", "chart"), ("0406", None)])
def test_a_pile_tells_a_lost_party_where_it_is(pile, reason):
    """The party comes to 0306 for 0906. It meets a pile that the chart has at 0306, or misses the one at 0906."""
    game = astray(wood(), "0305", "0905", pile=pile)
    assert game.view("player").travel.chart.piles == (pile,)
    bearings = found(play(game, SOUTH))
    assert (bearings.reason if bearings else None) == reason
    view = game.view("player")
    assert view.travel.at == ("0906" if reason is None else "0306") and view.travel.chart.piles == (pile,)
    assert ("pile" in view.piles) == (pile == "0306")


def survives_a_save(game: GameSession) -> None:
    again = load_game(json.loads(json.dumps(save_game(game))))
    assert player_view(again) == player_view(game)


def test_finding_its_bearings_ends_the_days_wrong_turn_without_another_roll():
    oak = HexSpec(at="0404", name="The Old Oak", landmark_range=0)
    game = start(wood(region={"places": (oak,)}), seed=LEFT)
    events = play(game, NORTH)
    assert "travel.course.lost" in codes(events) and found(events).reason == "landmark"
    assert game.party_state.journey.at == "0404"
    before = streams(game)[TRAVEL_STREAM]
    onward = play(game, NORTH)
    assert game.party_state.journey.at == "0403" and game.party_state.journey.reckoned is None
    assert not any(isinstance(event, CourseRolledEvent) for event in onward)
    assert streams(game)[TRAVEL_STREAM] == before
    assert any(isinstance(event, CourseRolledEvent) for event in play(game, NIGHT, NORTH))


def test_the_edge_of_the_map_tells_a_party_where_its_chart_is_blank():
    game = astray(wood(), "0310", "0912")
    bearings = found(play(game, SOUTH))
    assert (bearings.at, bearings.reckoned, bearings.reason) == ("0311", "0913", "chart")


def test_a_party_that_gains_a_guide_puts_the_dungeon_it_found_in_its_true_place():
    vault = SitePlacement(at="0306", charted=False)
    game = astray(wood(dungeons={"vault": vault}, guided_when=(MAP_FOUND,)), "0305", "0905")
    assert game.view("player").travel.moves[3].can_lose_way
    arrival = next(event for event in play(game, SOUTH) if event.event_type == "hex_entered")
    travel = game.view("player").travel
    assert arrival.at == "0906" and arrival.entrances == {"vault": travel.entrances[0].name}
    assert f"an entrance to {travel.entrances[0].name}" in format_message(arrival)
    assert [site.at for site in travel.chart.sites] == ["0906"] and entrances(game) == ["vault"]
    play(game, CRYPT, LeaveDungeon())
    assert game.view("player").travel == travel.model_copy(update={"day": game.view("player").travel.day})
    bearings = found(play(game, SetFlag(key="map_found", value=True)))
    assert (bearings.at, bearings.reckoned, bearings.reason) == ("0306", "0906", "guide")
    travel = game.view("player").travel
    assert [site.at for site in travel.chart.sites] == ["0306"] and travel.at == "0306"
    survives_a_save(game)


def test_a_guide_who_waits_for_night_finds_the_party_in_the_middle_of_a_long_command():
    """The party loses its way at 11 in the morning, and the command ends at dawn, when the guide is gone again."""
    game = start(wood(guided_when=(TimeOfDayCondition(period="night"),)))
    play(game, NORTH)
    assert game.party_state.journey.reckoned == "0504"
    bearings = found(play(game, AdvanceTime(n=19 * HOUR, unit="round")))
    assert (bearings.at, bearings.reckoned, bearings.reason) == ("0404", "0504", "guide")
    survives_a_save_and_a_replay(game)


def test_a_tunnel_tells_a_party_that_has_marched_to_both_its_ends():
    """The party has taken both hexes for 0905, so a note of the far end is no sign that it went in there."""
    caves = (cave("vault", "grotto"), cave("grotto", "vault"))
    sites = {"vault": SitePlacement(at="0305", charted=False), "grotto": SitePlacement(at="0404", charted=False)}
    game = astray(wood(dungeons=sites, quests=(), items=()).model_copy(update={"dungeons": caves}), "0305", "0905")
    game.party_state.journey.notes.append(ChartNote(reckoned="0905", at="0404"))
    play(game, CRYPT, UseStairs())
    survives_a_save(game)
    assert game.view("player").travel.at == "0905" and game.party_state.journey.at == "0404"
    bearings = found(play(game, LeaveDungeon()))
    assert (bearings.at, bearings.reckoned, bearings.reason) == ("0404", "0905", "arrival")


def test_a_party_that_a_referee_moves_knows_where_it_is():
    cell = PartyLocation(kind="dungeon", dungeon_id="vault", level_number=1, position=(0, 0), facing=Direction.EAST)
    road = PartyLocation(kind="wilderness")
    for command, at in (
        (PlaceParty(location=road, hex="0305"), "0305"),
        (PlaceParty(location=road, hex="0707"), "0707"),
        (PlaceParty(location=PartyLocation(kind="town")), "0505"),
        (PlaceParty(location=cell), "1313"),
    ):
        game = astray(wood(), "0305", "0905")
        bearings = found(play(game, command))
        assert (bearings.at, bearings.reckoned) == (at, "0905") and game.view("player").travel.at == at
        survives_a_save(game)
        game = astray(wood(), "0905", "0905")
        assert found(play(game, command)) is None and game.view("player").travel.at == at


def test_a_lost_party_stays_lost_in_its_next_adventure_and_puts_its_chart_right_when_it_leaves_the_map():
    game = astray(wood(dungeons={"vault": SitePlacement(at="0306", charted=False)}), "0305", "0905")
    play(game, SOUTH, LeaveAdventure())
    left = game.hand_off(key="first")
    after = follow(left, wood())
    travel = after.view("player").travel
    assert travel.at == "0906" and [(site.adventure, site.at) for site in travel.chart.sites] == [("first", "0906")]
    assert travel.entrances == ()
    elsewhere = wood()
    elsewhere = elsewhere.model_copy(update={"setting": elsewhere.setting.model_copy(update={"id": "copse"})})
    party = left.party_state.model_copy(update={"expedition": None})
    gone = follow(left.model_copy(update={"party_state": party}), elsewhere)
    region = gone.setting_state.regions["wood"]
    assert region.charted == ["0505", "0305", "0306"] and [site.at for site in region.sites["first"]] == ["0306"]


@pytest.mark.parametrize("kind", ["hex_reached", "course_rolled"])
def test_a_save_cant_show_the_players_an_event_with_the_true_hex(kind):
    game = start(wood())
    play(game, NORTH)
    document = json.loads(json.dumps(save_game(game)))
    event = next(event for event in document["payload"]["run"]["event_log"] if event["event_type"] == kind)
    event["visibility"] = "player"
    with pytest.raises(ContentValidationError, match="visibility"):
        load_game(document)


def test_a_save_with_a_reckoning_that_play_cant_reach_is_refused():
    good = json.dumps(save_game(astray(wood(), "0305", "0905")))
    damaged = {
        "has its bearings, and it has notes": lambda journey: journey.pop("reckoned"),
        "lost in town 'inn'": lambda journey: journey.update(town="inn", at="0505"),
        "reckoning has hexes that aren't on the map: 1414": lambda journey: journey.update(reckoned="1414"),
        "the edge of the map would have told": lambda journey: journey.update(reckoned="0901"),
    }
    for message, damage in damaged.items():
        document = json.loads(good)
        damage(document["payload"]["party_state"]["journey"])
        with pytest.raises(ContentValidationError, match=message):
            load_game(document)


MAGE_WAITS = (EnterTown(), LeaveBehind(character_id=MAGE), SetOut())
FALL = tuple(DamageMember(character_id=who, amount=99) for who in (LEAD, SECOND, THIRD))


def test_the_players_learn_where_a_lost_party_fell_when_another_carries_on():
    game = astray(wood(), "0305", "0905", first=MAGE_WAITS)
    play(game, GrantItem(character_id=LEAD, item_id="silver-key"), SOUTH, *FALL)
    before = game.view("player").travel
    assert (before.at, before.chart.piles) == ("0906", ())
    events = play(game, CarryOn(character_ids=(MAGE,)))
    bearings = found(events)
    assert (bearings.at, bearings.reckoned, bearings.reason) == ("0306", "0906", "fall")
    assert format_message(bearings) == (
        "The fallen party was last above ground on hex 0306. It thought it was on hex 0906."
    )
    kinds = [event.event_type for event in events]
    assert kinds.index("items_dropped") < kinds.index("bearings_found") < kinds.index("member_removed")
    travel = game.view("player").travel
    assert (travel.at, travel.chart.piles, charted(game)) == ("0505", ("0306",), ["0305", "0306", "0505"])
    survives_a_save(game)


def test_the_chart_of_a_lost_party_that_fell_underground_is_put_right():
    vault = SitePlacement(at="0306", charted=False)
    game = astray(wood(dungeons={"vault": vault}), "0305", "0905", first=MAGE_WAITS)
    play(game, SOUTH, CRYPT, *FALL)
    assert [site.at for site in game.view("player").travel.chart.sites] == ["0906"]
    bearings = found(play(game, CarryOn(character_ids=(MAGE,))))
    assert (bearings.at, bearings.reckoned, bearings.reason) == ("0306", "0906", "fall")
    travel = game.view("player").travel
    assert (travel.at, charted(game)) == ("0505", ["0305", "0306", "0505"])
    assert [site.at for site in travel.chart.sites] == ["0306"]
    survives_a_save(game)


# ---------------------------------------------------------------------------- waiting for the party on a hex


def test_a_trigger_waits_on_a_hex_for_the_party_that_truly_comes_there():
    flag = SetFlag(key="ambushed", value=True)
    ambush = TriggerSpec(id="ambush", when=HexEnteredPattern(at="0404"), consequences=(flag,))
    game = start(wood(triggers=(ambush,)))
    events = play(game, NORTH)
    assert game.flags.get("ambushed") is True and found(events).reason == "arrival"
    survives_a_save_and_a_replay(game)


@pytest.mark.parametrize(
    ("at", "bundled", "problem"),
    [
        ("0909", False, "pattern waits on hex 0909, and the adventure has no map"),
        ("1414", True, "off the map: 1414"),
        ("0202", True, "on water: 0202"),
    ],
)
def test_a_pattern_on_a_hex_that_nobody_can_reach_is_refused(at, bundled, problem):
    played = wood(hexes={"0202": "W"}, triggers=(TriggerSpec(id="ambush", when=HexEnteredPattern(at=at)),))
    if not bundled:
        played = played.model_copy(update={"setting": None, "placement": None})
    with pytest.raises(ContentValidationError, match=f"trigger 'ambush': {problem}"):
        validate_adventure(played, load_monsters(), load_equipment())


# ---------------------------------------------------------------------------- foraging


def test_what_the_party_forages_feeds_those_with_nothing_first():
    game = start(wood(guided_when=GUIDED), seed=FORAGES)
    play(game, *(GrantItem(character_id=who, item_id="rations_iron", quantity=2) for who in (LEAD, SECOND)))
    play(game, NORTH, NIGHT, NORTH)
    events = [event for event in game.event_log if event.code.startswith(("travel.foraging", "exploration.provisions"))]
    assert (events[0].code, events[0].people) == ("travel.foraging.found", 6)
    fed = {event.character_id: event.from_id for event in events[1:] if event.kind == "food"}
    assert fed == dict.fromkeys((LEAD, SECOND, THIRD, MAGE)), "nobody ate a ration"
    assert game.party_state.journey.forages == 1, "the second day's food isn't eaten yet"
    play(game, PlaceParty(location=PartyLocation(kind="town")), Rest(kind="day"))
    assert game.party_state.journey.forages == 0, "a party in town eats there"
    survives_a_save_and_a_replay(game)


# ---------------------------------------------------------------------------- the travel view


def test_the_view_offers_the_marches_that_the_game_accepts():
    routes = (RouteSpec(kind="road", path=("0505", "0504")), RouteSpec(kind="river", path=("0504", "0505", "0605")))
    played = wood(hexes={"0506": "W"}, region={"routes": routes}, guided_when=GUIDED)
    game = start(played)
    for march in (Travel(direction="northwest"),) * 3 + (None,):
        travel = load_game(json.loads(json.dumps(save_game(game)))).view("player").travel
        assert travel == game.view("player").travel
        document = json.loads(json.dumps(save_game(game)))
        for move in travel.moves:
            for forced, rejections, arrives in (
                (False, move.rejections, move.arrives_today),
                (True, move.forced_rejections, move.arrives_today_forced),
            ):
                branch = load_game(document)
                result = branch.execute(Travel(direction=move.direction, forced=forced))
                assert result.rejections == rejections
                if forced:
                    assert move.forced_may_owe_rest == ("travel.rest.owed" in codes(result.events))
                ended = next((event for event in result.events if event.code.startswith("travel.march")), None)
                assert arrives == (ended is not None and ended.code == "travel.march.arrived")
                if arrives:
                    assert (ended.rounds, branch.view("player").travel.at) == (move.rounds, move.to)
        if march is not None:
            play(game, march)
    assert game.view("player").travel.day.rounds_left == 0
    first = {move.direction: move for move in start(played).view("player").travel.moves}
    assert [first[way].follows for way in ("north", "southeast", "south")] == ["road", "river", None]
    assert [first[way].rounds for way in ("north", "southeast", "south")] == [2 * HOUR * 2 // 3, 3 * HOUR, None]
    assert (first["south"].open, first["south"].to) == (False, "0506")
    hold = EffectDefinition(kind="held", condition="paralysed", duration_unit="day", duration_amount=1)
    attach(held := start(played), hold, LEAD)
    for move in held.view("player").travel.moves:
        assert codes(move.rejections) == ["exploration.move.cannot_move"] and move.rounds is None


def test_the_view_answers_for_each_order_as_the_game_does():
    game = start(wood(dungeons={"vault": SitePlacement(at="0505")}))

    def accepted() -> list[str]:
        """Check each answer in the view against the game's own, and return the orders that the game accepts."""
        travel = load_game(save_game(game)).view("player").travel
        answers = {
            SetOut(): travel.set_out_rejections,
            EnterTown(): travel.enter_town_rejections,
            LeaveDungeon(): travel.leave_dungeon_rejections,
            NIGHT: travel.rest_rejections,
            **{EnterDungeon(dungeon_id=one.dungeon_id): one.rejections for one in travel.entrances},
        }
        assert {order: game.preview(order) for order in answers} == answers
        return [order.command_type for order in answers if not answers[order]]

    assert accepted() == ["enter_town", "rest", "enter_dungeon"]
    play(game, CRYPT)
    assert accepted() == ["leave_dungeon", "rest"]
    play(game, OpenDoor(direction="east"), MoveParty(direction="east"))
    assert accepted() == ["rest"]
    play(game, PlaceParty(location=PartyLocation(kind="town")))
    assert accepted() == ["rest"], "the trip is still open"
    play(game, EndExpedition())
    assert accepted() == ["set_out", "rest"]
    play(game, SetOut())
    attach(game, EffectDefinition(kind="held", condition="paralysed", duration_unit="turn", duration_amount=1), LEAD)
    assert accepted() == ["rest"]
    play(game, Rest(kind="turn"), *(Travel(direction=way, forced=True) for way in ("north", "south") * 2))
    assert game.view("player").travel.day.forced_rounds_left == 0
    assert not game.view("player").travel.day.can_force
    play(game, SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=240, stance="indifferent"))
    for mode in (SessionMode.ENCOUNTER, SessionMode.BATTLE):
        assert game.mode is mode and accepted() == [] and game.view("player").travel.moves == ()
        if mode is SessionMode.ENCOUNTER:
            play(game, EngageBattle())
    play(game, EndEncounter(outcome="departed"))
    assert accepted() == ["enter_town", "rest", "enter_dungeon"] and len(game.view("player").travel.moves) == 6


def test_the_view_has_the_map_in_town_and_underground_and_none_without_a_map():
    game = start(wood(dungeons={"vault": SitePlacement(at="0505")}))
    on_the_road = game.view("player").travel
    assert (on_the_road.town_id, entrances(game), len(on_the_road.moves)) == ("inn", ["vault"], 6)
    for command in (CRYPT, LeaveDungeon(), EnterTown()):
        play(game, command)
        travel = game.view("player").travel
        assert (travel.chart, travel.at) == (on_the_road.chart, "0505")
        assert bool(travel.moves) == (game.mode is SessionMode.TRAVELING)
    assert game.view("referee").journey == game.party_state.journey
    without_a_map = GameSession.new(build_party(), adventure(), seed=3)
    assert without_a_map.view("player").travel is None
    assert "journey" not in without_a_map.view("referee").model_dump()


# ---------------------------------------------------------------------------- what the players can learn while lost


def got_bearings(first, second) -> bool:
    return any(found(result.events) for result in (first, second))


def same_steps(known: GameSession, lost: GameSession, *steps, meets=got_bearings):
    """Run a party that never lost its way and a lost one that believes it's in the same place, on the same orders.

    `run_pair` asserts that the players see the same after each step until one of them learns where it is.
    """
    assert known.party_state.journey.reckoned is None and lost.party_state.journey.reckoned is not None
    return run_pair(known, lost, steps, meets=meets)


def test_the_edge_of_the_map_comes_too_soon():
    """Until then the two march, camp, and forage alike, past hills that neither can see."""
    played = wood(hexes={"0410": "H", "0209": "H"})
    known, lost = astray(played, "0907", "0907"), astray(played, "0310", "0907")
    run = same_steps(known, lost, SOUTH, SOUTH, NIGHT, SOUTH)
    assert run.stopped_at == "Travel: meet"
    assert [event.code for event in run.results[0].events if event.code.startswith("travel.b")] == []
    assert found(run.results[1].events).reason == "chart"


def test_what_a_party_meets_says_nothing_of_where_it_is():
    """The day's check, and the order that the encounter calls for."""
    known, lost = (astray(wood(chance=6), at, "0707") for at in ("0707", "0407"))
    run = same_steps(known, lost, SOUTH, SOUTH, EndEncounter(outcome="departed"), NIGHT)
    assert (run.compared, run.stopped_at) == (4, None)
    assert len([event for event in lost.event_log if event.code == "travel.encounter.checked"]) == 1


def test_a_crossing_finished_after_camp_uses_the_previous_days_course_in_secret():
    """The check falls three hours out, on the last step. The first risky crossing turns left."""
    lost = start(wood(chance=6), seed=26)
    play(lost, NORTH, EndEncounter(outcome="departed"), NIGHT)
    day = lost.party_state.journey.day
    assert lost.hour == 6 and day.slept and day.veer is None
    assert lost.view("player").travel.crossed_percent == 100
    # In the other game the party already rolled to keep its course on that marching day.
    known = load_game(save_game(lost))
    known.party_state.journey.day.veer = 0
    dawn = lost.clock.rounds
    straight, left = known.execute(NORTH), lost.execute(NORTH)
    assert straight.accepted and left.accepted
    assert not any(isinstance(event, CourseRolledEvent) for event in straight.events)
    assert "travel.course.lost" in codes(left.events)
    assert lost.party_state.journey.day is day and day.veer == -1
    assert (known.party_state.journey.at, lost.party_state.journey.at) == ("0504", "0404")
    assert known.clock.rounds == lost.clock.rounds == dawn
    assert player_events(straight) == player_events(left)
    assert player_view(known) == player_view(lost)


CAUGHT = 151
"""A seed whose wolf chases a party in a forest to the northwest for a day, and catches it to the southwest."""
CHASED = 71
"""A seed whose first check finds nothing at 1 in 6, and whose first evasion after it fails."""


def test_a_chase_says_nothing_of_where_the_party_is():
    """Each day of it, and the refusal once the party is caught. The party believes that it went the way it ran."""
    known, lost = (astray(wood(chance=6), at, "0707", seed=CAUGHT) for at in ("0707", "0407"))
    run = same_steps(known, lost, WOLF, Evade(), Evade(), Evade())
    assert (run.compared, run.stopped_at) == (4, None)
    days = [(event.code, event.direction) for event in lost.event_log if event.event_type == "flight"]
    assert days == [("encounter.flight.pursued", "northwest"), ("encounter.flight.caught", "southwest")]
    journey = lost.party_state.journey
    assert (journey.at, journey.reckoned, known.party_state.journey.at) == ("0207", "0507", "0507")
    assert lost.view("player").encounter.evade_rejections["none"][0].code == "encounter.evade.caught"


def test_the_roll_of_a_check_that_finds_nothing_shifts_no_roll_of_a_chase():
    """A zone where nothing comes makes no roll, so only the stream of the check tells the two parties apart."""
    chances = (("0707", 0), ("0407", 1))
    zones = tuple(ZoneSpec(id=f"at-{at}", hexes=(at,), chance_in_six=chance) for at, chance in chances)
    played = wood()
    drawn = played.setting.region.model_copy(update={"zones": zones})
    played = played.model_copy(update={"setting": played.setting.model_copy(update={"region": drawn})})
    known, lost = (astray(played, at, "0707", seed=CHASED) for at in ("0707", "0407"))
    for step in (NIGHT, WOLF, Evade()):
        results = [game.execute(step) for game in (known, lost)]
        assert player_events(results[0]) == player_events(results[1])
        assert player_view(known) == player_view(lost)
    assert [event.code for event in lost.event_log if event.event_type == "flight"] == ["encounter.flight.pursued"]
    drawn_from = [streams(game) for game in (known, lost)]
    assert [name for name in drawn_from[1] if drawn_from[0].get(name) != drawn_from[1][name]] == ["wilderness"]


def test_two_parties_on_the_edge_are_refused_and_led_alike():
    """A veer that would leave the map takes the same open way in both."""
    known, lost = astray(wood(), "0713", "0713", veer=1), astray(wood(), "0313", "0713", veer=1)
    east = (Travel(direction="southeast"), Travel(direction="northeast"))
    run = same_steps(known, lost, SOUTH, *east, SOUTH, NIGHT, *east, NIGHT, NORTH)
    assert run.stopped_at is None
    assert any(event.code == "travel.course.kept" for event in known.event_log)


def test_two_shores_that_look_the_same():
    lakes = {"0704": "W", "0705": "W", "0304": "W", "0305": "W"}
    played = wood(hexes=lakes)
    known, lost = astray(played, "0706", "0706", veer=1), astray(played, "0306", "0706", veer=1)
    steps = (NORTH, Travel(direction="northwest"), Travel(direction="northeast"), NORTH, NIGHT, NORTH)
    run = same_steps(known, lost, *steps)
    assert run.stopped_at is None
    for game in (known, lost):
        ways = [event.direction for event in game.event_log if isinstance(event, HexReachedEvent)]
        assert ways[:2] == ["northwest", "north"], "the water keeps a party that veers right on its course"


def test_no_two_hexes_on_the_chart_share_an_object():
    """A program in the game's own process could tell by a shared object which charted hex a lost party is on."""
    tracks = tuple(RouteSpec(kind="road", name="Cart Track", path=(f"{at}05", f"{at}04")) for at in ("03", "09"))
    played = wood(region={"routes": tracks, "charted": ("0305",)})
    for game in (astray(played, "0905", "0905"), astray(played, "0305", "0905")):
        first, second = (
            {one.at: one for one in game.view("player").travel.chart.hexes if one.routes} for _ in range(2)
        )
        assert first == second and first.keys() == {"0305", "0905"}
        assert first["0305"].routes[0] == first["0905"].routes[0]
        assert first["0305"].routes[0] is not first["0905"].routes[0]
        assert not any(first[at] is second[at] for at in first), "each view has its own, wherever the hex really is"


@pytest.mark.parametrize("landmark_range", [None, 2])
def test_two_places_with_the_same_name(landmark_range):
    """The players see the Stone from the lost party's hex, and can't tell that it's the one on their chart."""
    stones = tuple(HexSpec(at=at, name="Stone", landmark_range=landmark_range) for at in ("0306", "0906"))
    played = wood(region={"places": stones, "charted": ("0306",)})
    run = same_steps(astray(played, "0905", "0905"), astray(played, "0305", "0905"), SOUTH, NIGHT)
    assert run.stopped_at is None


def test_two_roads_that_look_the_same():
    paths = (("0706", "0805", "0905"), ("0306", "0405", "0505"))
    routes = tuple(RouteSpec(kind="road", path=path) for path in paths)
    played = wood(region={"routes": routes}, town=INN.model_copy(update={"at": "0101"}))
    known, lost = astray(played, "0706", "0706", veer=-1), astray(played, "0306", "0706", veer=-1)
    along, forced = Travel(direction="northeast"), Travel(direction="southeast", forced=True)
    run = same_steps(known, lost, along, along, forced, forced, forced, NIGHT, forced, Rest(kind="day"), SOUTH)
    assert run.stopped_at is None
    marches = [event.rounds for event in lost.event_log if event.code == "travel.march.arrived"]
    assert marches[:3] == [4 * HOUR // 3, 4 * HOUR // 3, 3 * HOUR], "the road is faster than the forest"


def test_goods_left_on_the_ground_while_lost():
    """The chart has the hexes where both parties are, so a pile at its true address would give the lost one away."""
    played = wood(region={"charted": ("0305", "0306", "0905", "0906")})
    known, lost = astray(played, "0905", "0905"), astray(played, "0305", "0905")
    drop, take = DropItems(character_id=LEAD, coins={"gp": 3}), TakeTreasure(feature_id="pile", recipient_id=LEAD)
    grant = GrantCoins(character_id=LEAD, coins={"gp": 9})
    run = same_steps(known, lost, grant, drop, SOUTH, take, drop, NIGHT, take)
    assert run.stopped_at is None
    assert lost.view("player").travel.chart.piles == ("0905",)
    assert list(lost.setting_state.regions["wood"].piles) == ["0305"]
    bearings = found(play(lost, PlaceParty(location=PartyLocation(kind="wilderness"), hex="0707")))
    assert bearings is not None and lost.view("player").travel.chart.piles == ("0305",)


def test_a_dungeon_that_should_be_here():
    played = wood(dungeons={"vault": SitePlacement(at="0908")})
    known, lost = astray(played, "0906", "0906"), astray(played, "0306", "0906")
    run = same_steps(known, lost, CRYPT, SOUTH, CRYPT, SOUTH)
    assert (run.compared, run.stopped_at) == (3, "Travel: meet")
    assert found(run.results[1].events).reason == "chart"


def test_a_dungeon_that_is_here():
    """The lost party stands on a hidden entrance until the players learn how to find it."""
    played = wood(dungeons={"vault": SitePlacement(at="0306", charted=False, shown_when=MAP_FOUND)})
    known, lost = astray(played, "0905", "0905"), astray(played, "0305", "0905")
    reveal = SetFlag(key="map_found", value=True)
    run = same_steps(
        known, lost, SOUTH, CRYPT, NIGHT, reveal, meets=lambda one, other: "session.flag.set" in codes(one.events)
    )
    assert run.stopped_at == "SetFlag: meet"
    assert (entrances(known), entrances(lost)) == ([], ["vault"])


def test_a_dungeon_entered_and_left_while_lost():
    """Each party finds the dungeon where it is, so the documents differ in where that is and in nothing else."""
    known, lost = (
        astray(wood(dungeons={"vault": SitePlacement(at=at, charted=False)}), at, "0905") for at in ("0905", "0305")
    )
    run = same_steps(known, lost, CRYPT, NIGHT, LeaveDungeon(), NIGHT)
    assert run.stopped_at is None
    assert (known.party_state.journey.at, lost.party_state.journey.at) == ("0905", "0305")

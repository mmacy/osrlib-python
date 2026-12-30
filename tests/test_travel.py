"""A party travels on a setting's map: its journeys, its trips, and the towns it stops in."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_party
from osrlib.core.effects import ActiveCondition, Condition, EffectDefinition, ModifierSpec, grant_condition, kill
from osrlib.core.events import DeathEvent
from osrlib.core.items import Coins, MagicItemInstance, MissileRanges, RangeBand, ValuableInstance
from osrlib.core.npc import HighLevelPartyRow
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MemorizedSpell
from osrlib.core.tables import NpcPartyEncounterEntry, ReactionResult
from osrlib.core.wilderness import WILDERNESS_STREAM
from osrlib.crawl import _flight, battle, exploration
from osrlib.crawl._away import _carry_on_options
from osrlib.crawl.adventure import (
    Adventure,
    AdventurePlacement,
    RetainerCandidate,
    Setting,
    SettingTown,
    SitePlacement,
    TownRetainers,
    TownSpec,
)
from osrlib.crawl.battle import preview_battle_round
from osrlib.crawl.commands import (
    ALL_COMMAND_CLASSES,
    AdvanceTime,
    BattleDeclaration,
    CarryOn,
    CastSpell,
    CompleteQuest,
    DamageMember,
    DeclareTacticalRound,
    DropItems,
    EndEncounter,
    EndExpedition,
    EngageBattle,
    EnterDungeon,
    EnterTown,
    EquipItem,
    Evade,
    GrantCoins,
    GrantItem,
    GrantValuable,
    IncrementFlag,
    LeaveAdventure,
    LeaveBehind,
    LeaveDungeon,
    MoveCombatant,
    MoveParty,
    OpenDoor,
    Parley,
    PlaceParty,
    PrepareSpells,
    ReadyItem,
    Rejoin,
    ResolveBattleRound,
    Rest,
    ResumeAdventure,
    RollFlag,
    SeekRetainers,
    SessionMode,
    SetBattlefield,
    SetFlag,
    SetGroupMorale,
    SetOut,
    SetPartyColumns,
    SetRetainer,
    SettleRetainers,
    SpawnMonsters,
    SpawnNpcParty,
    TakeTreasure,
    Travel,
    TravelToTown,
    TurnUndead,
    UseFeature,
    UseItem,
    UseStairs,
    Wait,
)
from osrlib.crawl.dungeon import (
    DescriptionVariant,
    Direction,
    DungeonSpec,
    FeatureSpec,
    FeatureUseSpec,
    LevelSpec,
    PartyLocation,
    TransitionSpec,
    TreasureBundle,
)
from osrlib.crawl.encounter import EncounterGroup, EncounterState, _drop_loot, start_encounter
from osrlib.crawl.events import EncounterCheckEvent, EvasionRolledEvent, FlightEvent, TimeElapsedEvent
from osrlib.crawl.gates import EffectActiveCondition, FlagEqualsCondition, GateSpec, HasItemCondition, MemberCondition
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.region import RegionSpec, RouteSpec
from osrlib.crawl.session import GameSession
from osrlib.crawl.states import Handoff, Journey
from osrlib.crawl.tactical import open_field, preview_tactical_turn
from osrlib.crawl.triggers import (
    DawnDuskPattern,
    FeatureUsedPattern,
    TimeElapsedPattern,
    TownEnteredPattern,
    TriggerSpec,
)
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError, StartRefused
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_session, save_game, session_state
from test_battle import hold_all, prepare_spell, spell_declaration
from test_campaign_names import _spell
from test_commands import sample_command
from test_hand_off import LEAD, MAGE, SECOND, THIRD, adventure, codes, play
from test_returning import attach
from test_setting import ASHVALE, MAP_FOUND, one_zone, region, table

HOUR = 360
TEAM = (LEAD, SECOND, THIRD, MAGE)
RICH = {"gp": 300}
CRYPT = EnterDungeon(dungeon_id="vault")
TO_THE_CRYPT = tuple(Travel(direction=way) for way in ("northeast", "northeast", "southeast", "north"))
"""The way from Alder, at 0103, to Crow Tor, at 0401: eight hours over open country."""
TO_BELL = (Travel(direction="south"), Travel(direction="southeast"))
"""The way from Crow Tor to the other town, at 0503."""


GUIDED = (MemberCondition(alignment="lawful"),)


def crypt(
    name: str = "The mines",
    at: str = "0401",
    home: str = "alder",
    setting: Setting | None = ASHVALE,
    chance: int | None = 0,
    **fields,
) -> Adventure:
    """An adventure that a party wins by bringing its idol home, with its map and its place there.

    Any of its members can guide the party, so it goes where it means to. `test_losing_the_way.py` has the parties
    without a guide. Something comes at the party each day in `chance` cases in six, so by default nothing does. With
    `None`, the map keeps its own chances.
    """
    if setting is not None and chance is not None:
        setting = one_zone(setting, chance)
    base = adventure(name)
    quest = base.quests[0].model_copy(update={"wins_on": "return"})
    placement = AdventurePlacement(town=home, dungeons={"vault": SitePlacement(at=at)}, guided_when=GUIDED)
    return base.model_copy(update={"setting": setting, "placement": placement, "quests": (quest,), **fields})


def start(played: Adventure | None = None, seed: int = 3, **fields) -> GameSession:
    return listening(GameSession.new(build_party(), played or crypt(), seed=seed, **fields))


def listening(game: GameSession) -> GameSession:
    game.register_listener(Interpreter(game))
    return game


def follow(left: Handoff, played: Adventure, **fields) -> GameSession:
    """Start the next game with the party and the towns of a hand-off."""
    return listening(GameSession.new(left.party_state, played, seed=9, setting_state=left.setting_state, **fields))


def refused(game: GameSession, command) -> str:
    """Send a command that the game refuses, check that it changes nothing, and return the code."""
    before = session_state(game)
    (code,) = codes(game.execute(command).rejections)
    assert session_state(game) == before
    return code


def survives_a_save(game: GameSession) -> dict:
    document = json.loads(json.dumps(save_game(game)))
    assert session_state(load_game(document)) == session_state(game)
    return document


def survives_a_save_and_a_replay(game: GameSession) -> None:
    document, state = survives_a_save(game), session_state(game)
    # A replay runs the commands the listeners sent, and doesn't restore what the listeners keep for themselves.
    replayed = session_state(replay_session(document))
    for played in (state, replayed):
        del played["adventure_state"]["listener_state"]
    assert replayed == state
    for viewer in ("player", "referee"):
        game.view(viewer)


def loot(game: GameSession) -> TakeTreasure:
    """The command that takes the idol of the crypt."""
    return TakeTreasure(character_id=LEAD, feature_id=game.view("player").features_here[0])


def place(game: GameSession) -> tuple[str, str | None, int]:
    """Where the party is: its hex, its town, and the round."""
    return game.party_state.journey.at, game.party_state.journey.town, game.clock.rounds


def test_a_journey_to_a_dungeon_and_back():
    game = start()
    play(game, GrantItem(character_id=LEAD, item_id="rations_iron", quantity=20))
    play(game, *(GrantItem(character_id=who, item_id="waterskin") for who in (LEAD, SECOND, THIRD, MAGE)))
    assert game.mode is SessionMode.TOWN and game.view("player").town_name == "Alder"
    assert refused(game, CRYPT) == "travel.map.use_road"
    play(game, SetOut())
    assert game.mode is SessionMode.TRAVELING and place(game) == ("0103", None, 0)
    assert refused(game, CRYPT) == "travel.site.none_here"

    events = play(game, *TO_THE_CRYPT)
    assert place(game) == ("0401", None, 8 * HOUR)
    first = next(event for event in events if event.code == "travel.hex.entered")
    assert format_message(first) == "The party reaches hex 0202, clear."
    assert [(event.at, event.terrain, event.name) for event in events if event.code == "travel.hex.entered"] == [
        ("0202", "clear", ""),
        ("0302", "clear", ""),
        ("0402", "clear", ""),
        ("0401", "hills", "Crow Tor"),
    ]
    play(game, CRYPT)
    play(game, loot(game))
    assert refused(game, TravelToTown()) == "travel.map.use_road"
    play(game, LeaveDungeon())
    assert game.mode is SessionMode.TRAVELING and game.dungeon_state.location == PartyLocation(kind="wilderness")

    # The hill costs three hours to leave, and the plain two hours a hex, so the way home takes nine.
    assert refused(game, Travel(direction="south")) == "travel.day.spent"
    play(game, Rest(kind="night"))
    assert game.clock.rounds == 22 * HOUR and game.hour == 6, "camp lasts until dawn"
    back = [Travel(direction=way) for way in ("south", "northwest", "southwest", "southwest")]
    events = play(game, *back)
    assert (events[-1].code, events[-1].rounds) == ("travel.march.spent", HOUR)
    assert place(game) == ("0202", None, 30 * HOUR)
    play(game, Rest(kind="night"), back[-1])
    events = play(game, EnterTown())
    assert place(game) == ("0103", "alder", 47 * HOUR)
    assert game.mode is SessionMode.VICTORY
    assert next(event for event in events if event.code == "session.xp.adventure_award").treasure_xp == 500
    rations = next(item for item in game.member(LEAD).inventory.items if item.template.id == "rations_iron")
    assert rations.quantity == 16, "the party eats once, at the end of the first day"
    survives_a_save_and_a_replay(game)


def test_a_slow_party_crosses_a_mountain_in_two_days_or_turns_onto_the_road_halfway():
    region = RegionSpec(
        rows=("PMP",),
        legend={"P": "clear", "M": "mountains"},
        routes=(RouteSpec(kind="road", path=("0201", "0301")),),
    )
    alps = Setting(
        id="alps", name="The Alps", region=region, towns=(SettingTown(id="inn", at="0201", town=TownSpec(name="Inn")),)
    )
    placement = AdventurePlacement(town="inn", dungeons={"vault": SitePlacement(at="0101")})
    ends = {}
    for way in ("northwest", "northeast"):
        game = start(
            crypt(setting=alps, placement=placement), ruleset=Ruleset(encumbrance="detailed", winning_town="any")
        )
        play(game, GrantCoins(character_id=LEAD, coins={"gp": 1500}), SetOut())
        assert game.member(LEAD).movement_rate(game.ruleset) == 30
        sheet = game.view("player").party[0]
        assert sheet.movement_rate_feet == sheet.encumbrance.movement_bands[-1].movement_rate_feet == 90
        (event,) = [
            event for event in play(game, Travel(direction="northwest")) if event.code.startswith("travel.march")
        ]
        assert (event.code, event.rounds) == ("travel.march.spent", 8 * HOUR)
        assert game.party_state.journey.crossed * 2 == 518_400, "eight hours of the sixteen"
        survives_a_save_and_a_replay(game)
        play(game, Rest(kind="night"))
        march = next(event for event in play(game, Travel(direction=way)) if event.code == "travel.march.arrived")
        ends[game.party_state.journey.at] = march.rounds
    assert ends == {"0101": 8 * HOUR, "0301": 8 * HOUR // 3}


class TestTheDay:
    def test_a_forced_march_ends_after_twelve_hours_and_the_party_owes_a_days_rest(self):
        game = start()
        play(game, SetOut(), *TO_THE_CRYPT)
        assert refused(game, Travel(direction="south")) == "travel.day.spent"
        assert game.view("player").travel.moves[3].forced_may_owe_rest
        events = play(game, Travel(direction="south", forced=True))
        assert "travel.rest.owed" in codes(events) and game.party_state.journey.overmarched
        assert not game.view("player").travel.moves[0].forced_may_owe_rest
        events = play(game, Travel(direction="north", forced=True))
        assert events[-1].code == "travel.march.spent" and game.clock.rounds == 12 * HOUR
        assert refused(game, Travel(direction="south", forced=True)) == "travel.day.spent"

        def penalty(member) -> list[tuple[str, int]]:
            return [
                (modifier.kind, modifier.value)
                for effect in game.ledger.active_on(member.id)
                if effect.rule == "march"
                for modifier in effect.definition.modifiers
            ]

        once = [("attack_bonus", -1), ("damage_bonus", -1)]
        assert all(penalty(member) == once for member in game.party.members)
        play(game, Rest(kind="night"))
        view = game.view("player")
        assert view.travel.day.days_until_rest == 0
        assert [rest.kind for rest in view.rests if rest.clears_rest_owed] == ["day"]
        assert [rest.rounds for rest in view.rests if rest.kind in ("night", "day")] == [24 * HOUR] * 2
        assert refused(game, Travel(direction="south", forced=True)) == "travel.day.rest_owed"
        play(game, Travel(direction="south"))
        assert all(penalty(member) == once for member in game.party.members)
        survives_a_save_and_a_replay(game)
        assert codes(play(game, Rest(kind="day")))[-2:] == ["travel.rest.taken", "exploration.rest.rested"]
        assert not any(penalty(member) for member in game.party.members)
        play(game, Travel(direction="south", forced=True))

    def test_the_party_owes_a_days_rest_after_six_days_of_marching_and_a_rest_needs_a_dawn_to_begin_a_new_day(self):
        game = start(ruleset=Ruleset(deprivation_penalties=False))
        play(game, SetOut(), Travel(direction="southeast"), Rest(kind="day"))
        assert game.party_state.journey.days_marched == 0, "a full day clears the count"
        there, back = Travel(direction="southeast"), Travel(direction="northwest")
        for day in range(1, 7):
            play(game, back if day % 2 else there)
            owed = "travel.rest.owed" in codes(play(game, Rest(kind="night")))
            assert owed == (day == 6)
            assert game.view("player").travel.day.days_until_rest == 6 - day
        play(game, *(back, there) * 3)
        spent = game.clock.rounds
        assert game.party_state.journey.day.marched == 8 * HOUR
        play(game, Rest(kind="night"))
        assert game.hour == 6 and game.clock.rounds > spent

    def test_a_night_underground_doesnt_begin_a_new_day_before_dawn(self):
        """Two nights' rest fit between one dawn and the next in a dungeon, where a night lasts eight hours."""
        game = start()
        play(game, SetOut(), *TO_THE_CRYPT, CRYPT, Rest(kind="night"), LeaveDungeon())
        assert game.hour == 0 and refused(game, Travel(direction="south")) == "travel.day.spent"
        play(game, Rest(kind="night"), Travel(direction="south"))
        assert game.hour == 11, "camp lasts eight hours, past dawn"


def test_a_death_on_the_march_stops_it_on_its_round():
    game = start()
    play(game, SetOut(), Travel(direction="northeast"))
    poison = EffectDefinition(kind="poison", duration_unit="round", duration_amount=500, expiry="death")
    attach(game, poison, SECOND)
    events = play(game, Travel(direction="northeast"))
    assert (events[-1].code, events[-1].rounds) == ("travel.march.stopped", 500)
    assert place(game) == ("0202", None, 1220)
    assert game.party_state.death_records[SECOND].round == 1220
    march = next(event for event in play(game, Travel(direction="northeast")) if event.code.startswith("travel."))
    assert march.rounds == 220, "the rest of the two hours"


def poisoned(game: GameSession, member_id: str, rounds: int) -> None:
    definition = EffectDefinition(kind="poison", duration_unit="round", duration_amount=rounds, expiry="death")
    attach(game, definition, member_id)


@pytest.mark.parametrize("command", [PrepareSpells(character_id=MAGE), AdvanceTime(n=720, unit="round")])
def test_a_death_on_the_road_has_its_own_round_whatever_passes_the_time(command):
    game = start()
    play(game, SetOut(), Rest(kind="night"))
    began = game.clock.rounds
    poisoned(game, SECOND, 10)
    play(game, command)
    assert game.party_state.death_records[SECOND].round == began + 10
    assert game.clock.rounds >= began + HOUR


def test_what_happens_on_the_road_comes_in_the_order_of_its_rounds():
    game = start(crypt(triggers=(TriggerSpec(id="bell", when=TimeElapsedPattern(turns=1)),)))
    play(game, SetOut())
    poisoned(game, SECOND, 100)
    events = play(game, AdvanceTime(n=720, unit="round"))
    happened = [type(event) for event in events if isinstance(event, DeathEvent | TimeElapsedEvent)]
    assert happened == [TimeElapsedEvent, DeathEvent]


def test_a_party_that_misses_a_meal_on_the_march_slows_down_from_there():
    game = start(ruleset=Ruleset(deprivation_penalties=True))
    play(game, SetOut(), AdvanceTime(n=17_100, unit="round"))
    march = next(event for event in play(game, Travel(direction="northeast")) if event.code.startswith("travel.march"))
    # The meal is due after 180 rounds, a quarter of the way, and the rest takes twice as long.
    assert (march.code, march.rounds) == ("travel.march.arrived", 180 + 2 * 540)


class TestTheMarchsPenalty:
    def penalized(self, game: GameSession) -> list[str]:
        return [effect.target_ref for effect in game.ledger.effects if effect.rule == "march"]

    def test_an_authored_effect_of_the_same_kind_is_another_thing(self):
        bold = EffectDefinition(
            kind="march_fatigue",
            stacking="refresh",
            duration_unit="day",
            duration_amount=5,
            modifiers=(ModifierSpec(kind="attack_bonus", value=1),),
        )
        home = GameSession.new(build_party(), adventure("The mines"), seed=3)
        theirs = attach(home, bold, LEAD)
        assert "travel.rest.taken" not in codes(play(home, Rest(kind="day")))
        assert home.ledger.effects == [theirs]

        game = start()
        play(game, SetOut(), *[Travel(direction="northeast", forced=True)] * 2, Travel(direction="south", forced=True))
        play(game, *[Travel(direction="south", forced=True)] * 2)
        play(game, Travel(direction="southeast", forced=True))
        assert LEAD in self.penalized(game)
        theirs = attach(game, bold, LEAD)
        assert game.ledger.active_on(LEAD, "march_fatigue") == [theirs] and LEAD in self.penalized(game)
        rule, authored = [e for e in game.view("player").effects if e.character_id == LEAD and e.kind == bold.kind]
        assert rule.label == "March fatigue"
        assert [(mod.kind, mod.value) for mod in rule.modifiers] == [("attack_bonus", -1), ("damage_bonus", -1)]
        assert (authored.label, authored.modifiers) == ("", ())
        play(game, LeaveAdventure())
        party = game.hand_off().party_state
        assert [effect.definition.kind for effect in party.ledger.effects if effect.rule] == ["march_fatigue"] * 4
        play(game := follow(game.hand_off(), crypt("The tomb")), Rest(kind="day"))
        assert self.penalized(game) == [] and len(game.ledger.active_on(LEAD, "march_fatigue")) == 1

    def test_nothing_an_author_names_matches_it(self):
        tired = EffectActiveCondition(kind="march_fatigue")
        placement = AdventurePlacement(town="alder", dungeons={"vault": SitePlacement(at="0103", shown_when=tired)})
        cure = _spell("refresh", kind="cure", cures_effect_kinds=("march_fatigue",))
        game = start(crypt(placement=placement, spells=(cure,)))
        play(game, SetOut())
        game.party_state.journey.overmarched = True
        play(game, Travel(direction="north"), PlaceParty(location=PartyLocation(kind="wilderness"), hex="0103"))
        assert LEAD in self.penalized(game)
        assert refused(game, CRYPT) == "travel.site.none_here"
        game.member(MAGE).memorized_spells = (MemorizedSpell(spell_id="refresh"),)
        play(game, CastSpell(character_id=MAGE, spell_id="refresh", mode="cast", targets=(LEAD,)))
        assert LEAD in self.penalized(game)

    def test_it_follows_what_the_party_owes(self):
        game = start()
        play(game, LeaveBehind(character_id=MAGE), SetOut())
        game.party_state.journey.overmarched = True
        play(game, Travel(direction="north"))
        assert self.penalized(game) == [LEAD, SECOND, THIRD]
        play(game, PlaceParty(location=PartyLocation(kind="town"), ends_expedition=False), Rejoin(character_id=MAGE))
        play(game, PlaceParty(location=PartyLocation(kind="wilderness"), hex="0103"))
        assert MAGE not in self.penalized(game)
        play(game, Travel(direction="north"))
        assert set(self.penalized(game)) == {LEAD, SECOND, THIRD, MAGE}
        survives_a_save(game)

    def test_a_dungeons_fatigue_ends_in_the_open(self):
        game = start()
        play(game, SetOut(), *TO_THE_CRYPT, CRYPT, AdvanceTime(n=1, unit="turn"))
        game.advance_turns(6)
        assert len(game.ledger.active_on(LEAD, "fatigue")) == 1
        assert "exploration.fatigue.recovered" in codes(play(game, LeaveDungeon()))
        assert game.ledger.effects == [] and game.turns_since_rest == 0

    def test_the_dungeons_hourly_rest_isnt_owed_on_the_road(self):
        game = start()
        play(game, SetOut())
        assert game.advance_turns(6, field=True) == ([], False)
        assert (game.turns_since_rest, game.wandering_counter, game.ledger.effects) == (0, 0, [])


def attackers(template_id: str, count: int, distance: int) -> SpawnMonsters:
    """Start a fight without surprise or a reaction roll."""
    return SpawnMonsters(
        template_id=template_id,
        count_fixed=count,
        distance_feet=distance,
        stance="attacks",
        party_aware=True,
        aware=True,
    )


BOARS = 8
"""A seed whose first check comes one hour out. Its boars surprise nobody and aren't hostile."""
ROBBER_FLIES = 75
"""A seed whose first check comes nine hours out. Its robber flies attack, and nobody is surprised."""
HORSES = 149
"""A seed whose first check comes two hours out. Its wild horses surprise the party."""
ZOMBIES = 24
"""A seed whose first group is surprised and doesn't surprise the party."""
BASILISKS = 40
"""A seed whose first check comes eleven hours out. Two basilisks surprise the party at 90 feet."""


NORTHEAST = Travel(direction="northeast")
TWO_HOURS = AdvanceTime(n=12, unit="turn")
CALM = SpawnMonsters(
    template_id="normal_wolf", count_fixed=1, distance_feet=300, stance="indifferent", party_aware=True, aware=True
)


def checks(events) -> list[EncounterCheckEvent]:
    return [event for event in events if isinstance(event, EncounterCheckEvent)]


class TestTheDaysCheck:
    def test_something_met_on_the_march_stops_it_and_the_party_marches_on_from_there(self):
        game = start(crypt(chance=6), seed=BOARS)
        play(game, SetOut())
        events = play(game, Travel(direction="northeast"))
        (check,) = checks(events)
        assert (check.at, check.terrain, check.zone, check.chance) == ("0103", "clear", "everywhere", 6)
        assert (events[-1].code, events[-1].rounds) == ("travel.march.stopped", HOUR)
        journey = game.party_state.journey
        assert (journey.crossed * 2, journey.day.marched) == (518_400, HOUR)
        assert game.mode is SessionMode.ENCOUNTER and not game.encounter.campfire
        assert game.encounter.groups[0].distance_feet == 420, "farther than a dungeon's 2d6 times 10 feet"
        survives_a_save_and_a_replay(game)
        play(game, EndEncounter(outcome="departed"))
        march = play(game, Travel(direction="northeast"))
        assert not checks(march), "one check a day"
        assert next(event.rounds for event in march if event.code == "travel.march.arrived") == HOUR

    def test_something_met_on_the_last_step_keeps_the_party_on_its_hex_until_it_is_dealt_with(self):
        game = start(crypt(chance=6), seed=ROBBER_FLIES)
        game.party_state.journey.days_marched = 5
        # The check falls nine hours out, after one hour waiting and eight marching.
        events = play(game, SetOut(), AdvanceTime(n=6, unit="turn"), *TO_THE_CRYPT)
        assert (events[-1].code, events[-1].rounds) == ("travel.march.stopped", 2 * HOUR)
        assert (game.mode, game.party_state.journey.at) == (SessionMode.ENCOUNTER, "0402")
        play(game, EndEncounter(outcome="departed"))
        travel = game.view("player").travel
        assert (travel.crossed_percent, travel.day.rounds_left) == (100, 0)
        south = travel.moves[3]
        assert (south.to, south.rounds, south.arrives_today, south.rejections) == ("0403", 0, True, ())
        assert not south.forced_may_owe_rest
        camp = listening(load_game(survives_a_save(game)))
        now = game.clock.rounds
        march = play(game, Travel(direction="south"))
        assert next(event.rounds for event in march if event.code == "travel.march.arrived") == 0
        assert (game.clock.rounds, game.party_state.journey.at, game.party_state.journey.crossed) == (now, "0403", 0)

        play(camp, Rest(kind="night"), AdvanceTime(n=12 * HOUR, unit="round"))
        travel = camp.view("player").travel
        assert travel.day.rest_owed and not travel.moves[0].forced_rejections
        north = Travel(direction="north", forced=True)
        (waiting,) = checks(play(camp, north))
        assert waiting.at == "0402" and camp.view("player").travel.crossed_percent == 100
        play(camp, EndEncounter(outcome="departed"))
        now = camp.clock.rounds
        play(camp, north)
        assert (camp.clock.rounds, camp.party_state.journey.at) == (now, "0401")
        assert camp.view("player").travel.day.marched_rounds == 0

    def test_a_round_lost_to_surprise_belongs_to_the_encounter_and_not_to_the_march(self):
        game = start(crypt(chance=6), seed=HORSES)
        play(game, SetOut())
        assert play(game, NORTHEAST)[-1].rounds == 2 * HOUR
        assert game.encounter.party_surprised and game.clock.rounds == 2 * HOUR + 1
        journey = game.party_state.journey
        assert (journey.at, journey.day.marched) == ("0103", 2 * HOUR)
        survives_a_save_and_a_replay(game)

    def test_an_encounter_in_camp_has_a_fire_and_ends_a_rest_that_the_party_can_begin_again(self):
        game = start(crypt(chance=6), seed=BOARS)
        assert not any(rest.can_be_interrupted for rest in game.view("player").rests), "in town"
        play(game, SetOut())
        assert all(rest.can_be_interrupted for rest in game.view("player").rests)
        assert play(game, Rest(kind="night"))[-1].code == "exploration.rest.interrupted"
        assert game.encounter.campfire and (game.clock.rounds, game.sleep_count) == (HOUR, 0)
        play(game, EndEncounter(outcome="departed"))
        assert play(game, Rest(kind="night"))[-1].code == "exploration.rest.rested"
        assert (game.hour, game.sleep_count) == (6, 1)

    @pytest.mark.parametrize("order", [Wait(), EngageBattle()])
    def test_a_party_that_sees_its_attackers_gives_the_first_order(self, order):
        game = start(crypt(chance=6), seed=ROBBER_FLIES)
        play(game, SetOut(), Rest(kind="night"))
        assert (game.mode, game.encounter.stance) == (SessionMode.ENCOUNTER, "attacks")
        assert not game.encounter.party_surprised
        play(game, order)
        assert game.mode is SessionMode.BATTLE

    @pytest.mark.parametrize("at, zone, chance", [("0404", "old-wood", 3), ("0402", None, 1)])
    def test_a_zone_sets_its_own_chance(self, at, zone, chance):
        game = start(crypt(chance=None), seed=BOARS)
        play(game, PlaceParty(location=PartyLocation(kind="wilderness"), hex=at))
        (check,) = checks(play(game, Rest(kind="night")))
        assert (check.zone, check.chance) == (zone, chance)

    def test_a_zones_own_table_names_what_comes_and_a_row_can_wait_for_a_flag(self):
        played = crypt(chance=None, setting=one_zone(ASHVALE, 6, table("goblin", requires=MAP_FOUND)))
        shared = played.placement.model_copy(update={"flags": {"told": "map_found"}})
        played = played.model_copy(update={"placement": shared})
        # The setting's flag decides, and an adventure's own flag of the same name is another flag.
        for key, met in (("map_found", False), ("told", True)):
            flags = (SetFlag(key=key, value=True),)
            game = start(played, seed=BOARS)
            play(game, *flags, SetOut())
            (check,) = checks(play(game, Travel(direction="northeast")))
            assert (check.encounter, check.absent_row is None) == (met, met)
            assert (game.mode is SessionMode.ENCOUNTER) == met
        assert game.monsters[game.encounter.groups[0].monster_ids[0]].template.id == "goblin"

    @pytest.mark.parametrize(
        "meanwhile",
        [
            (TWO_HOURS,),
            (AdvanceTime(n=1, unit="turn"), CALM, TWO_HOURS, EndEncounter(outcome="departed")),
        ],
    )
    @pytest.mark.parametrize("order", [NORTHEAST, Rest(kind="night")])
    def test_a_check_that_comes_due_at_another_moment_waits_for_the_next_march_or_rest(self, meanwhile, order):
        game = start(crypt(chance=6), seed=BOARS)
        play(game, SetOut(), Rest(kind="turn"))
        assert game.party_state.journey.check.due == HOUR
        assert not checks(play(game, *meanwhile))
        now = game.clock.rounds
        assert now > HOUR
        events = play(game, order)
        assert len(checks(events)) == 1 and events[-1].code in ("travel.march.stopped", "exploration.rest.interrupted")
        assert (game.mode, game.clock.rounds, game.party_state.journey.day) == (SessionMode.ENCOUNTER, now, None)
        if order == NORTHEAST:
            assert format_message(events[-1]) == "The party's march northeast stops before it begins."
        survives_a_save_and_a_replay(game)

    @pytest.mark.parametrize(
        "meanwhile",
        [
            (EnterTown(), TWO_HOURS, SetOut()),
            (TWO_HOURS, EnterTown(), SetOut()),
            (AdvanceTime(n=22 * 6, unit="turn"),),
        ],
        ids=["due in town", "waiting, then in town", "waiting at dawn"],
    )
    def test_a_check_lapses_in_town_and_at_dawn(self, meanwhile):
        game = start(crypt(chance=6), seed=BOARS)
        play(game, SetOut(), Rest(kind="turn"), *meanwhile)
        assert not checks(play(game, Rest(kind="turn")))

    def test_dawns_roll_replaces_a_check_that_has_not_come(self):
        game = start(seed=BOARS)
        play(game, SetOut(), Rest(kind="turn"))
        assert game.party_state.journey.check.due == HOUR
        game = start(seed=BOARS)
        play(game, AdvanceTime(n=21 * 6, unit="turn"), SetOut(), Rest(kind="turn"))
        check = game.party_state.journey.check
        assert (check.due, check.next_dawn) == (None, 22 * HOUR), "the hour rolled at five in the morning is dawn"
        assert len(checks(play(game, Rest(kind="day")))) == 1

    @pytest.mark.parametrize("order", [Wait(), Parley(character_id=LEAD)])
    def test_attackers_that_are_surprised_lose_one_round(self, order):
        game = start(crypt(chance=None, setting=one_zone(ASHVALE, 6, table("zombie"))), seed=ZOMBIES)
        play(game, SetOut(), Rest(kind="night"))
        assert (game.encounter.stance, game.encounter.monsters_surprised) == ("attacks", True)
        assert not game.encounter.party_surprised and game.mode is SessionMode.ENCOUNTER
        play(game, order)
        assert (game.mode, game.battle.round, game.battle.monsters_hold_rounds) == (SessionMode.BATTLE, 0, 0)

    def test_a_group_has_the_treasure_that_was_generated_with_it(self):
        met, spawned = (
            start(crypt(chance=None, setting=one_zone(ASHVALE, 6, table("goblin"))), seed=BOARS) for _ in range(2)
        )
        play(met, SetOut(), Rest(kind="night"))
        play(spawned, SetOut(), SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=300))
        treasure = [game.encounter.groups[0].member_treasure for game in (met, spawned)]
        assert treasure[0] == treasure[1] != {}
        assert met.streams.get("treasure").export_state() == spawned.streams.get("treasure").export_state()

    def test_a_rest_of_several_days_ends_with_the_day_that_something_comes(self):
        game = start(crypt(chance=6), seed=BOARS)
        play(game, SetOut())
        ended = play(game, Rest(kind="day", days=3))[-1]
        assert (ended.reason, ended.days, game.mode) == ("interrupted", 0, SessionMode.ENCOUNTER)

    def test_the_surprise_gaze_doesnt_triple_its_range_outdoors(self):
        game = start(crypt(chance=6), seed=BASILISKS)
        events = play(game, SetOut(), Rest(kind="night"))
        started = next(event for event in events if event.code == "encounter.started")
        assert started.party_surprised and started.monster_name == "basilisk" and started.distance_feet == 90
        assert game.mode is SessionMode.ENCOUNTER and game.encounter.stance == "indifferent"
        assert not any(event.code.startswith("combat.save.") for event in events)
        assert not game.party_state.fallen
        survives_a_save_and_a_replay(game)


BANDITS = 26
"""A seed whose first check comes three hours out. Its bandits are hostile, and only they are surprised."""
CHASED = 29
"""A seed whose first evasion fails, with a flight to the north that nothing catches, and whose second succeeds."""
CAUGHT = 11
"""A seed whose first evasion fails after a march, with a flight to the south that wolves catch."""
TO_ALDER = 8
"""A seed whose first evasion fails after a march, with a flight to the southwest."""
FROM_BATTLE = 25
"""A seed whose first evasion fails after a march and a round of battle with orcs."""
SURPRISED = 17
"""A seed whose uncertain orcs surprise the party, and turn hostile in the round that it loses."""
AMBUSHED = 15
"""A seed whose orcs surprise the party. A first evasion at 10% fails, with a flight to the southwest."""
DAY = 24 * HOUR


def hostile(template_id: str = "normal_wolf", count: int = 3) -> SpawnMonsters:
    """Meet monsters that mean harm and give the party the first order. Nobody is surprised."""
    return SpawnMonsters(
        template_id=template_id, count_fixed=count, distance_feet=300, stance="hostile", party_aware=True, aware=True
    )


def flights(events) -> list[tuple[str, int, str | None]]:
    days = [event for event in events if isinstance(event, FlightEvent)]
    return [(event.code.removeprefix("encounter.flight."), event.day, event.direction) for event in days]


class TestGettingAway:
    def test_the_view_shows_surprise_until_the_monsters_have_had_their_round(self):
        game = start(crypt(chance=6), seed=BANDITS)
        events = play(game, SetOut(), Rest(kind="night"))
        started = next(event for event in events if event.code == "encounter.started")
        assert (started.party_surprised, started.monsters_surprised) == (False, True)
        game = listening(load_game(survives_a_save(game)))
        met = game.view("player").encounter
        assert (met.party_surprised, met.monsters_surprised) == (started.party_surprised, started.monsters_surprised)
        play(game, Wait())
        assert game.mode is SessionMode.ENCOUNTER and not game.view("player").encounter.monsters_surprised

    def test_monsters_that_are_surprised_never_see_the_party_go(self):
        game = start(crypt(chance=6), seed=BANDITS)
        play(game, SetOut(), Rest(kind="night"))
        met = game.encounter
        assert (met.stance, met.party_surprised, met.monsters_surprised) == ("hostile", False, True)
        (roll,) = [event for event in play(game, Evade()) if isinstance(event, EvasionRolledEvent)]
        assert (roll.chance, roll.roll, roll.escaped) == (100, None, True)
        assert (game.mode, game.party_state.journey.at) == (SessionMode.TRAVELING, "0103")

    @pytest.mark.parametrize("at, chance", [("0103", None), ("0404", 10)])
    def test_a_surprised_party_can_only_run_in_a_forest(self, at, chance):
        game = start(seed=SURPRISED)
        orcs = SpawnMonsters(template_id="orc", count_fixed=6, distance_feet=300, stance="uncertain", aware=True)
        play(game, SetOut(), PlaceParty(location=PartyLocation(kind="wilderness"), hex=at), orcs)
        assert (game.encounter.stance, game.encounter.party_surprised) == ("hostile", True)
        offered = [one.code for one in game.view("player").encounter.evade_rejections["none"]]
        if chance is None:
            assert offered == [refused(game, Evade())] == ["encounter.evade.surprised"]
            play(game, EngageBattle())
            assert game.mode is SessionMode.BATTLE
        else:
            assert not offered
            rolls = [event for event in play(game, Evade()) if isinstance(event, EvasionRolledEvent)]
            assert [roll.chance for roll in rolls] == [chance]

    @pytest.mark.parametrize("order", [Wait(), EngageBattle(), Parley(character_id=LEAD)])
    def test_a_party_surprised_in_a_forest_can_run_before_the_monsters_act(self, order):
        ambush = SpawnMonsters(template_id="orc", count_fixed=2, distance_feet=300, stance="hostile", aware=True)
        there = [PlaceParty(location=PartyLocation(kind="wilderness"), hex=at) for at in ("0103", "0404")]
        game = start(seed=AMBUSHED)
        play(game, SetOut(), there[0], ambush)
        assert (game.mode, game.battle.round) == (SessionMode.BATTLE, 1), "attacked at once in the open"
        game = start(seed=AMBUSHED)
        play(game, SetOut(), there[1], ambush)
        assert (game.mode, game.clock.rounds) == (SessionMode.ENCOUNTER, 0)
        runs = listening(load_game(survives_a_save(game)))
        events = play(runs, Evade())
        assert [event.chance for event in events if isinstance(event, EvasionRolledEvent)] == [10]
        assert flights(events) == [("pursued", 1, "southwest")]
        answered = play(game, order)
        assert (game.mode, game.battle.round) == (SessionMode.BATTLE, 1), "the monsters had their free round"
        assert "encounter.parley.answered" not in codes(answered)
        survives_a_save_and_a_replay(game)

    def test_an_order_that_takes_a_round_comes_too_late_in_an_ambush(self):
        game = start(seed=AMBUSHED, ruleset=Ruleset(readying_takes_action=False))
        play(game, *(GrantItem(character_id=MAGE, item_id=item) for item in ("wand_of_fire_balls", "dagger")), SetOut())
        play(game, PlaceParty(location=PartyLocation(kind="wilderness"), hex="0404"))
        play(game, SpawnMonsters(template_id="orc", count_fixed=1, distance_feet=30, stance="hostile", aware=True))
        wand = next(i for i in game.member(MAGE).inventory.all_instances() if isinstance(i, MagicItemInstance))
        before = session_state(game)
        assert not game.execute(UseItem(character_id=SECOND, item_id=wand.instance_id)).accepted
        assert session_state(game) == before, "a refusal costs nothing"
        commands = game.view("player").encounter.round_commands
        assert "ready_item" not in commands and "use_item" in commands and "engage_battle" in commands
        play(game, ReadyItem(character_id=MAGE, item_id="dagger"))
        assert game.encounter.party_skip_rounds == 1, "readying is free here"
        used = play(game, UseItem(character_id=MAGE, item_id=wand.instance_id, target_id=game.encounter.groups[0].id))
        assert used[0].code == "battle.started" and "items.device.activated" not in codes(used)
        assert (game.mode, game.battle.round) == (SessionMode.BATTLE, 1)
        survives_a_save_and_a_replay(game)

    def test_a_party_that_runs_for_a_day_and_then_escapes(self):
        game = start(crypt(chance=6), seed=CHASED)
        play(game, GrantItem(character_id=LEAD, item_id="rations_iron", quantity=8), SetOut(), hostile())
        events = play(game, Evade())
        assert flights(events) == [("pursued", 1, "north")]
        assert (game.party_state.journey.at, game.clock.rounds) == ("0102", DAY)
        assert "exploration.provisions.consumed" in codes(events) and not checks(events)
        assert not game.party_state.journey.forages and not game.party_state.journey.overmarched
        assert (game.mode, game.sleep_count) == (SessionMode.ENCOUNTER, 0)
        seen = game.view("player").encounter
        assert (seen.flight_days, [group.pursuing for group in seen.groups]) == (1, [True])
        assert {"ready_item", "wait", "drop_items", "give_items", "parley"} <= set(seen.round_commands)
        assert not {"evade", "take_control", "engage_battle"} & set(seen.round_commands)
        assert not seen.evade_rejections["none"]
        assert refused(game, hostile()) == "encounter.spawn.mid_pursuit"
        survives_a_save_and_a_replay(game)
        restored = listening(load_game(survives_a_save(game)))
        assert play(restored, Evade()) == play(game, Evade())
        assert (game.mode, game.party_state.journey.at) == (SessionMode.TRAVELING, "0102")
        assert refused(game, NORTHEAST) == refused(game, NORTHEAST.model_copy(update={"forced": True}))
        assert refused(game, NORTHEAST) == "travel.day.spent", "the party ran for its march"

    @pytest.mark.parametrize("order", [EngageBattle(), Wait()])
    def test_a_party_that_stops_running_fights_at_a_distance(self, order):
        game = start(seed=CHASED)
        play(game, SetOut(), hostile(), Evade(), order)
        assert game.mode is SessionMode.BATTLE and game.encounter.flight.caught
        assert game.encounter.groups[0].distance_feet >= 120

    def test_a_failed_turning_ends_the_chase(self):
        game = start(seed=FROM_BATTLE)
        play(game, SetOut(), GrantItem(character_id=THIRD, item_id="holy_symbol"), hostile("ghoul", 6))
        assert flights(play(game, Evade())) == [("pursued", 1, "south")]
        play(game, TurnUndead(character_id=THIRD))
        assert game.mode is SessionMode.BATTLE and game.encounter.flight.caught
        play(game, SpawnMonsters(template_id="orc", count_fixed=1, distance_feet=300))

    def test_a_party_that_talks_its_pursuers_round_can_leave(self):
        game = start(seed=CHASED)
        play(game, SetOut(), hostile(), Evade(), Parley(character_id=LEAD))
        assert (game.encounter.stance, game.encounter.flight.caught) == ("uncertain", True)
        events = play(game, Evade())
        assert "encounter.evasion.succeeded" in codes(events) and "encounter.evasion.rolled" not in codes(events)

    def test_a_caught_party_can_fight_but_not_run_until_it_does(self):
        game = start(seed=CAUGHT)
        play(game, SetOut(), NORTHEAST, NORTHEAST, hostile())
        assert flights(play(game, Evade())) == [("caught", 1, "south")]
        seen = game.view("player").encounter
        assert [(group.pursuing, group.distance_feet) for group in seen.groups] == [(False, 5)]
        assert [one.code for one in seen.evade_rejections["none"]] == ["encounter.evade.caught"]
        assert refused(game, Evade()) == "encounter.evade.caught"
        play(game, Wait())
        assert game.mode is SessionMode.BATTLE
        survives_a_save_and_a_replay(game)

    def test_a_town_shelters_the_party(self):
        game = start(seed=TO_ALDER)
        play(game, SetOut(), NORTHEAST, hostile())
        events = play(game, Evade())
        assert flights(events) == [("sheltered", 1, "southwest")]
        arrival = next(event for event in events if event.event_type == "hex_entered")
        assert (arrival.town_id, arrival.town_name) == ("alder", "Alder")
        assert "Alder" in format_message(arrival)
        assert next(event.outcome for event in events if event.code == "encounter.ended") == "escaped"
        assert (game.mode, game.encounter) == (SessionMode.TRAVELING, None)
        play(game, EnterTown())

    def test_a_retreat_from_battle_leads_into_the_same_chase(self):
        game = start(seed=FROM_BATTLE)
        play(game, SetOut(), NORTHEAST, hostile("orc", 6), EngageBattle())
        retreat = [BattleDeclaration(character_id=who, action="move", move="retreat") for who in TEAM]
        events = play(game, ResolveBattleRound(declarations=retreat))
        assert flights(events) == [("pursued", 1, "south")]
        assert (game.mode, game.battle, game.encounter.flight.days) == (SessionMode.ENCOUNTER, None, 1)
        survives_a_save_and_a_replay(game)

    def test_the_slain_and_the_helpless_stay_on_the_hex_that_the_party_runs_from(self):
        game = start(seed=CHASED)
        play(game, SetOut(), hostile("orc", 4))
        slain, held, *_ = band = list(game.encounter.groups[0].monster_ids)
        game.encounter.groups[0].member_treasure[slain] = TreasureBundle(coins=Coins(gp=7))
        kill(game.monsters[slain])
        grant_condition(game.monsters[held], Condition.PARALYSED, None)
        play(game, Evade())
        assert game.setting_state.regions["ashvale"].piles["0103"].coins.gp == 7
        assert [group.monster_ids for group in game.encounter.groups] == [[one for one in band if one != held]]
        play(game, EndEncounter(outcome="departed"))
        assert [record.monster_id for record in game.defeated_monsters] == [slain]

    def test_a_pursuer_that_dies_on_the_way_catches_nobody(self):
        game = start(seed=CAUGHT)
        play(game, SetOut(), hostile(count=1), SpawnMonsters(template_id="orc", count_fixed=2, distance_feet=300))
        wolf, orcs = game.encounter.groups
        poisoned(game, wolf.monster_ids[0], 1_000)
        events = play(game, Evade())
        (roll,) = [event for event in events if event.event_type == "flight_rolled"]
        assert (flights(events), roll.catch_up) == ([("pursued", 1, "south")], None), "orcs are no faster"
        assert [group.id for group in game.encounter.groups] == [orcs.id]
        assert [record.monster_id for record in game.defeated_monsters] == wolf.monster_ids

    def test_a_vampire_that_chases_the_party_until_dawn_burns(self):
        game = start(seed=CHASED)
        play(game, SetOut(), AdvanceTime(n=12, unit="turn"), AdvanceTime(n=60, unit="turn"), hostile("vampire_7", 1))
        events = play(game, Evade())
        assert "battle.monster.disintegrated" in codes(events) and not flights(events)
        assert (game.mode, game.hour, game.party_state.journey.at) == (SessionMode.TRAVELING, 6, "0103")
        journey = game.party_state.journey
        assert 10 * HOUR <= journey.day.marched < 10 * HOUR + 60, "the time from eight in the evening"
        assert (journey.day.began, journey.forages) == (12 * HOUR, 1)
        assert not game.preview(NORTHEAST.model_copy(update={"forced": True}))

    def test_a_pursuer_that_dies_at_the_end_of_the_day_ends_the_chase(self):
        game = start(seed=CAUGHT)
        play(game, SetOut(), hostile(count=1))
        poisoned(game, game.encounter.groups[0].monster_ids[0], DAY)
        assert not flights(play(game, Evade()))
        assert (game.mode, game.party_state.journey.at) == (SessionMode.TRAVELING, "0103")
        assert game.party_state.journey.day.marched == 12 * HOUR

    @pytest.mark.parametrize(("statues", "rounds"), [((), 1_000), ((SECOND, THIRD, MAGE), 1_000), ((), DAY)])
    def test_a_party_that_falls_as_it_runs_falls_on_its_hex(self, statues, rounds):
        game = start(seed=CHASED)
        play(game, SetOut(), hostile())
        for who in statues:
            grant_condition(game.member(who), Condition.PETRIFIED, None)
        for who in TEAM:
            if who not in statues:
                poisoned(game, who, rounds)
        assert not flights(play(game, Evade()))
        assert (game.mode, game.clock.rounds, game.encounter) == (SessionMode.GAME_OVER, rounds, None)
        assert game.party_state.fallen == list(TEAM)
        survives_a_save(game)

    def test_a_party_that_can_no_longer_run_is_caught_where_it_is_and_still_has_an_order(self):
        game = start(seed=CHASED)
        play(game, SetOut(), hostile())
        for who in TEAM:
            grant_condition(game.member(who), Condition.PARALYSED, None)
        events = _flight._run_for_a_day(game, list(game.encounter.groups))
        assert flights(events) == [("caught", 1, None)]
        assert refused(game, EngageBattle()) == "encounter.engage.nobody_able_to_act"
        play(game, Wait())
        assert game.mode is not SessionMode.ENCOUNTER


class TestEncountersOnTheRoad:
    def test_a_short_bow_shoots_150_yards_and_the_goblins_purse_lands_on_the_hex(self):
        game = start(ruleset=Ruleset(combat_mode="tactical"))
        play(
            game,
            SetOut(),
            GrantItem(character_id=LEAD, item_id="short_bow"),
            GrantItem(character_id=LEAD, item_id="arrows"),
            EquipItem(character_id=LEAD, item_id="short_bow"),
            SpawnMonsters(
                template_id="goblin",
                count_fixed=1,
                hit_points=(1,),
                distance_feet=450,
                stance="indifferent",
                party_aware=True,
                aware=True,
            ),
        )
        assert game.mode is SessionMode.ENCOUNTER and game.daytime
        assert codes(play(game, sample_command(SetBattlefield))) == ["tactical.field.stored"]
        survives_a_save_and_a_replay(game)
        play(game, EngageBattle())
        assert game.mode is SessionMode.BATTLE and game.battle.grid is None and game.battle.range_scale == 3
        game = listening(load_game(survives_a_save(game)))
        view = game.view("player")
        group = view.encounter.groups[0]
        assert group.lit and group.distance_feet == 450
        archer = view.party[0]
        assert (archer.movement_rate_feet, archer.encounter_rate_feet) == (360, 120)
        bow = archer.inventory["wielded"][0]["template"]["missile_ranges"]
        assert bow == {
            "short": {"min_feet": 5, "max_feet": 150},
            "medium": {"min_feet": 151, "max_feet": 300},
            "long": {"min_feet": 301, "max_feet": 450},
        }
        assert game.view("referee").party.members[0].inventory.wielded[0].template.missile_ranges.long.max_feet == 450
        assert game.member(LEAD).inventory.wielded[0].template.missile_ranges.long.max_feet == 150
        shot = BattleDeclaration(character_id=LEAD, action="attack", target_group_id=group.id)
        assert not preview_battle_round(game, (shot,)).rejections[LEAD]
        coins = game.encounter.groups[0].member_treasure["monster-0001"].coins
        assert coins.total_coins
        events = play(game, ResolveBattleRound(declarations=hold_all(game, extra=(shot,))))
        hit = next(event for event in events if event.code == "combat.attack.hit")
        assert hit.missile and hit.modifier == -1
        assert game.mode is SessionMode.TRAVELING and game.encounter is game.battle is None
        assert game.view("player").piles["pile"].coins == coins
        assert game.setting_state.regions["ashvale"].piles["0103"].coins == coins
        survives_a_save_and_a_replay(game)

    def test_a_tactical_battle_on_a_hex_moves_to_the_grid_at_120_feet(self):
        game = start(ruleset=Ruleset(combat_mode="tactical"))
        play(
            game,
            SetOut(),
            GrantItem(character_id=LEAD, item_id="short_bow"),
            EquipItem(character_id=LEAD, item_id="short_bow"),
            attackers("orc", 1, 420),
        )
        group = game.encounter.groups[0]
        advance = ResolveBattleRound(
            declarations=tuple(
                BattleDeclaration(character_id=who, action="move", move="close", target_group_id=group.id)
                for who in TEAM
            )
        )

        def reach() -> tuple[int, int]:
            archer = game.view("player").party[0]
            return archer.encounter_rate_feet, archer.inventory["wielded"][0]["template"]["missile_ranges"]["long"][
                "max_feet"
            ]

        play(game, advance)
        assert (game.mode, reach()) == (SessionMode.BATTLE, (120, 450))
        assert battle._nearest_member_distance(game, group) == 420 - 120 - 120
        assert game.view("player").encounter.grid_at_feet == 120

        events = codes(play(game, advance))
        assert (game.mode, reach()) == (SessionMode.TACTICAL, (40, 150)), "the numbers of a dungeon"
        opened = events.index("tactical.field.open")
        assert events[opened + 1 :] == ["tactical.combatant.placed"] * 5
        assert "battle.ranks.changed" not in events[opened:]
        assert (game.battle.round, game.battle.grid.opened_after, game.battle.advance_feet) == (2, 2, {})
        seen = game.view("player").encounter
        assert (seen.groups[0].distance_feet, seen.in_battle, seen.tactical.seen) == (120, True, None)
        assert seen.grid_at_feet is None and seen.round_commands == ()
        assert refused(game, advance) == "session.command.wrong_mode"
        survives_a_save_and_a_replay(game)
        opened = play(game, DeclareTacticalRound())[0]
        assert (opened.code, opened.round) == ("tactical.round.opened", 3)
        survives_a_save_and_a_replay(game)

        near = start(ruleset=Ruleset(combat_mode="tactical"))
        assert codes(play(near, SetOut(), attackers("orc", 1, 120)))[-6:] == [
            "tactical.field.open",
            *["tactical.combatant.placed"] * 5,
        ]
        assert (near.mode, near.battle.grid.opened_after) == (SessionMode.TACTICAL, 0)

    def test_a_member_closes_with_a_runner_but_stops_120_feet_from_a_group_that_will_fight(self):
        game = start(ruleset=Ruleset(combat_mode="tactical"))
        play(
            game,
            SetOut(),
            GrantItem(character_id=LEAD, item_id="sword"),
            EquipItem(character_id=LEAD, item_id="sword"),
            attackers("orc", 1, 240),
            SpawnMonsters(template_id="ogre", count_fixed=1, distance_feet=600),
        )
        orc, ogre = game.encounter.groups
        strike = BattleDeclaration(character_id=LEAD, action="attack", move="close", target_group_id=orc.id)
        charge = ResolveBattleRound(declarations=hold_all(game, extra=(strike,)))
        assert refused(game, charge) == "combat.attack.out_of_reach"
        orc.fleeing = True
        orc.distance_feet = 100
        grant_condition(game.combatant(orc.monster_ids[0]), Condition.PARALYSED, None)
        events = play(game, charge)
        assert any(event.event_type == "attack_rolled" and event.attacker_id == LEAD for event in events)
        assert (game.mode, game.battle.advance_feet[LEAD]) == (SessionMode.BATTLE, 95)
        assert ogre.distance_feet > 120 + 95

    def test_a_member_in_reach_of_a_willing_group_still_stops_120_feet_from_it(self):
        def meet(*groups: SpawnMonsters, dead: bool = False) -> tuple[GameSession, dict[str, ResolveBattleRound]]:
            game = start(ruleset=Ruleset(combat_mode="tactical"))
            gear = {"character_id": LEAD, "item_id": "sword"}
            play(game, SetOut(), GrantItem(**gear), EquipItem(**gear), *groups)
            group = game.encounter.groups[0]
            target = {"character_id": LEAD, "move": "close", "target_group_id": group.id}
            if dead:
                target["targets"] = tuple(group.monster_ids)
                kill(game.combatant(group.monster_ids[0]))
            return game, {
                action: ResolveBattleRound(
                    declarations=hold_all(game, extra=(BattleDeclaration(action=action, **target),))
                )
                for action in ("attack", "move")
            }

        game, orders = meet(attackers("orc", 1, 125))
        assert refused(game, orders["attack"]) == "combat.attack.out_of_reach"
        moved = [event for event in play(game, orders["move"]) if event.code == "battle.member.moved"]
        assert [(event.advance_feet, event.distance_feet) for event in moved] == [(5, 120)]

        far = SpawnMonsters(template_id="orc", count_fixed=1, distance_feet=600)
        game, orders = meet(attackers("orc", 1, 125), far, dead=True)
        assert "battle.fallen.struck" in codes(play(game, orders["attack"])), "the dead don't keep a member off"

    def test_a_near_group_that_wont_fight_leaves_the_battle_abstract(self):
        game = start(ruleset=Ruleset(combat_mode="tactical"))
        shy = hostile("orc", 1).model_copy(update={"distance_feet": 60})
        play(game, SetOut(), shy, SpawnMonsters(template_id="orc", count_fixed=1, distance_feet=700))
        play(game, SetGroupMorale(group_id=game.encounter.groups[0].id, score=2))
        events = codes(play(game, EngageBattle()))
        assert events[:4] == ["battle.started", "battle.side.fled", "battle.side.escaped", "battle.ranks.changed"]
        assert (game.mode, game.battle.grid) == (SessionMode.BATTLE, None)

    def test_leaving_the_grid_leads_into_the_same_chase_and_the_day_clears_the_field(self):
        """A group still on its way counts as a pursuer, wherever it is."""

        def leave(*, pursued: bool) -> tuple[GameSession, list[str]]:
            game = start(seed=FROM_BATTLE, ruleset=Ruleset(combat_mode="tactical"))
            play(game, SetOut(), NORTHEAST, hostile("orc", 1), sample_command(SetBattlefield))
            play(game, EngageBattle(), SpawnMonsters(template_id="orc", count_fixed=1, distance_feet=60))
            far, near = game.encounter.groups
            assert game.battle.grid.approaching == {far.id: 300}
            field = open_field()
            play(
                game,
                SetBattlefield(battlefield=field.battlefield, party_anchor=(1, 12), monster_anchor=(30, 12)),
            )
            game.battle.monsters_hold_rounds = 1
            for monster in [*near.monster_ids, *(() if pursued else far.monster_ids)]:
                grant_condition(game.combatant(monster), Condition.PARALYSED, None)
            events = play(game, DeclareTacticalRound())
            while game.mode is SessionMode.TACTICAL:
                who = game.view("player").encounter.tactical.acting[0]
                turn = preview_tactical_turn(game, who)
                way = turn.exits[0]
                events = play(
                    game, MoveCombatant(character_id=who, path=turn.path(way.square, exit=way.exit), exit=way.exit)
                )
            return game, codes(events)

        game, events = leave(pursued=True)
        fled = events.index("battle.ended.fled")
        assert events[fled : fled + 3] == ["battle.ended.fled", "encounter.evasion.rolled", "encounter.evasion.pursuit"]
        assert (game.mode, game.battle, game.encounter.flight.days) == (SessionMode.ENCOUNTER, None, 1)
        assert game.encounter.supplied_field is None
        survives_a_save(game)
        game, events = leave(pursued=False)
        fled = events.index("battle.ended.fled")
        assert events[fled : fled + 2] == ["battle.ended.fled", "encounter.evasion.succeeded"]
        assert game.mode is SessionMode.TRAVELING

    def test_an_authored_bow_can_share_a_boundary_between_bands(self):
        bands = MissileRanges(
            short=RangeBand(min_feet=5, max_feet=40),
            medium=RangeBand(min_feet=40, max_feet=40),
            long=RangeBand(min_feet=41, max_feet=90),
        )
        bow = load_equipment().get("short_bow").model_copy(update={"id": "ash_bow", "missile_ranges": bands})
        site = crypt()
        game = start(site.model_copy(update={"items": (*site.items, bow)}))
        play(game, SetOut(), GrantItem(character_id=LEAD, item_id="ash_bow"))
        shown = game.view("referee").party.members[0].inventory.items[-1].template.missile_ranges
        assert shown.medium == RangeBand(min_feet=120, max_feet=120)
        assert shown.long.min_feet == 121

    def test_the_campfire_lights_thirty_feet_at_night_and_goes_out_when_the_party_leaves(self):
        game = start()
        play(game, SetOut(), AdvanceTime(n=14 * HOUR, unit="round"))
        assert not game.daytime and not game.party_light()[0]
        start_encounter(
            game,
            groups=[("goblin", game.spawn("goblin", 1))],
            kind="wandering",
            distance_feet=30,
            campfire=True,
            party_aware=True,
            pinned_stance=ReactionResult.ATTACKS,
        )
        play(game, SpawnMonsters(template_id="orc", count_fixed=1, distance_feet=31))
        game = load_game(survives_a_save(game))
        assert game.party_light()[0]
        assert game.view("player").party_light == "campfire"
        assert [group.lit for group in game.view("player").encounter.groups] == [True, False]
        play(game, ResolveBattleRound(declarations=hold_all(game)), EndEncounter(outcome="departed"))
        assert game.mode is SessionMode.TRAVELING and not game.party_light()[0]

    def test_on_the_grid_the_campfire_burns_at_the_partys_anchor(self):
        game = start(ruleset=Ruleset(combat_mode="tactical"))
        play(game, SetOut(), AdvanceTime(n=14 * HOUR, unit="round"))
        start_encounter(
            game,
            groups=[("goblin", game.spawn("goblin", 1)), ("orc", game.spawn("orc", 1))],
            kind="wandering",
            distance_feet=20,
            campfire=True,
            party_aware=True,
            monsters_roll_surprise=False,
            pinned_stance=ReactionResult.ATTACKS,
        )
        grid = game.battle.grid
        x, y = grid.party_anchor
        for group, squares in zip(game.encounter.groups, (4, 9), strict=True):
            there = grid.positions[group.monster_ids[0]].model_copy(update={"square": (x + squares, y)})
            grid.positions = {**grid.positions, group.monster_ids[0]: there}
        assert [(group.distance_feet, group.lit) for group in game.view("player").encounter.groups] == [
            (20, True),
            (45, False),
        ]

    @pytest.mark.parametrize(("columns", "width"), [(None, 3), (2, 2)])
    def test_only_the_orcs_facing_the_front_row_and_its_ends_can_strike(self, columns, width):
        game = start()
        for member in game.party.members:
            member.max_hp = member.current_hp = 400
        play(
            game,
            SetOut(),
            SetPartyColumns(columns=columns),
            attackers("orc", 60, 5),
        )
        view = game.view("player")
        assert view.rank_width == len(view.encounter.front_rank) == width
        assert view.encounter.formation_width == width + 4
        play(game, SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=5))
        events = play(game, ResolveBattleRound(declarations=hold_all(game)))
        strikes = [event.attacker_id for event in events if event.event_type == "attack_rolled"]
        assert strikes == game.encounter.groups[0].monster_ids[: width + 4]

    def test_a_shot_at_the_second_group_survives_both_groups_closing_first(self):
        game = listening(GameSession.new(build_party(), crypt(), seed=1))
        for member in game.party.members:
            member.max_hp = member.current_hp = 400
        play(
            game,
            SetOut(),
            GrantItem(character_id=LEAD, item_id="short_bow"),
            GrantItem(character_id=LEAD, item_id="arrows", quantity=2),
            EquipItem(character_id=LEAD, item_id="short_bow"),
            GrantItem(character_id=SECOND, item_id="oil_flask"),
            attackers("orc", 8, 60),
            SpawnMonsters(template_id="bugbear", count_fixed=4, distance_feet=60),
        )
        group = game.encounter.groups[1]
        shot = BattleDeclaration(character_id=LEAD, action="attack", target_group_id=group.id)
        assert not preview_battle_round(game, (shot,)).rejections[LEAD]
        events = play(game, ResolveBattleRound(declarations=hold_all(game, extra=(shot,))))
        initiative = next(event for event in events if event.event_type == "initiative_rolled")
        assert initiative.order[:2] == tuple(band.id for band in game.encounter.groups)
        assert [band.distance_feet for band in game.encounter.groups] == [5, 5]
        assert any(
            event.event_type == "attack_rolled" and event.attacker_id == LEAD and event.defender_id in group.monster_ids
            for event in events
        )
        flask = BattleDeclaration(character_id=SECOND, action="use_item", item_id="oil_flask", target_group_id=group.id)
        strike = BattleDeclaration(character_id=THIRD, action="attack", target_group_id=group.id)
        assert not any(preview_battle_round(game, (shot, flask, strike)).rejections.values())

    def test_sleepers_leave_places_to_strike_and_the_party_can_strike_back(self):
        game = start()
        game.member(LEAD).max_hp = game.member(LEAD).current_hp = 400
        play(
            game,
            SetOut(),
            attackers("goblin", 8, 5),
            SpawnMonsters(template_id="ogre", count_fixed=2, distance_feet=5),
        )
        goblins, ogres = game.encounter.groups
        for monster in goblins.monster_ids:
            grant_condition(game.combatant(monster), Condition.ASLEEP, None)
        events = play(game, ResolveBattleRound(declarations=hold_all(game)))
        assert [event.attacker_id for event in events if event.event_type == "attack_rolled"] == ogres.monster_ids

        game = listening(GameSession.new(build_party(), crypt(), seed=5))
        for member in game.party.members:
            member.max_hp = member.current_hp = 400
        play(game, SetOut(), attackers("orc", 12, 5))
        group = game.encounter.groups[0]
        sleep = BattleDeclaration(
            character_id=prepare_spell(game, "sleep"),
            action="cast",
            spell_id="sleep",
            spell_mode="hd_budget",
            target_group_id=group.id,
        )
        events = play(game, ResolveBattleRound(declarations=hold_all(game, extra=(sleep,))))
        orcs = game.view("player").encounter.groups[0].members
        assert [orc.id for orc in orcs if orc.helpless] == group.monster_ids[:5]
        assert [event.attacker_id for event in events if event.event_type == "attack_rolled"] == group.monster_ids[5:]
        strike = BattleDeclaration(
            character_id=LEAD, action="attack", target_group_id=group.id, targets=(group.monster_ids[-1],)
        )
        assert not preview_battle_round(game, (strike,)).rejections[LEAD]
        events = play(game, ResolveBattleRound(declarations=hold_all(game, extra=(strike,))))
        assert any(
            event.event_type == "attack_rolled"
            and event.attacker_id == LEAD
            and event.defender_id == group.monster_ids[-1]
            for event in events
        )

    def test_only_the_living_fill_the_front_row(self):
        game = start()
        play(game, SetOut(), SetPartyColumns(columns=4))
        for member in game.party.members[1:]:
            kill(member)
        game.member(LEAD).max_hp = game.member(LEAD).current_hp = 400
        play(game, attackers("orc", 8, 5))
        view = game.view("player")
        assert view.rank_width == 1 and view.encounter.formation_width == 5
        events = play(game, ResolveBattleRound(declarations=hold_all(game)))
        assert sum(event.event_type == "attack_rolled" for event in events) == 5

    def test_a_member_who_closes_alone_faces_five(self):
        game = start()
        game.member(LEAD).max_hp = game.member(LEAD).current_hp = 400
        play(game, SetOut(), attackers("orc", 8, 60))
        group = game.encounter.groups[0]
        close = BattleDeclaration(character_id=LEAD, action="move", move="close", target_group_id=group.id)
        events = play(game, ResolveBattleRound(declarations=hold_all(game, extra=(close,))))
        assert game.view("player").encounter.front_rank == (LEAD,)
        assert sum(event.event_type == "attack_rolled" for event in events) == 5

    def test_turning_off_the_frontage_limit_lets_every_orc_strike(self):
        game = start(ruleset=Ruleset(formation_width_limit=False))
        for member in game.party.members:
            member.max_hp = member.current_hp = 400
        play(game, SetOut(), attackers("orc", 8, 5))
        view = game.view("player")
        assert view.rank_width is view.encounter.formation_width is None
        events = play(game, ResolveBattleRound(declarations=hold_all(game)))
        assert sum(event.event_type == "attack_rolled" for event in events) == 8

    @pytest.mark.parametrize(("spell", "distance", "caught"), [("fire_ball", 720, 32), ("lightning_bolt", 540, 6)])
    def test_an_areas_own_width_sets_how_many_orcs_it_catches(self, spell, distance, caught):
        game = start()
        play(
            game,
            SetOut(),
            SetPartyColumns(columns=1),
            SpawnMonsters(
                template_id="orc",
                count_fixed=60,
                hit_points=(35,) * 60,
                distance_feet=distance,
                stance="attacks",
                party_aware=True,
                aware=True,
            ),
        )
        caster = prepare_spell(game, spell, level=5)
        group = game.encounter.groups[0]
        area = BattleDeclaration(
            character_id=caster, action="cast", spell_id=spell, spell_mode="damage", target_group_id=group.id
        )
        assert not preview_battle_round(game, (area,)).rejections[caster]
        events = play(game, ResolveBattleRound(declarations=hold_all(game, extra=(area,))))
        cast = next(event for event in events if event.code == "magic.cast.cast")
        assert cast.target_ids == tuple(group.monster_ids[:caught])
        assert group.distance_feet == distance - 120, "the orcs closed 40 yards"

    def test_magic_missile_is_out_of_range_by_one_foot_until_the_goblin_closes(self):
        game = start()
        play(
            game,
            SetOut(),
            SpawnMonsters(
                template_id="goblin",
                count_fixed=1,
                hit_points=(1,),
                distance_feet=451,
                stance="attacks",
                party_aware=True,
                aware=True,
            ),
        )
        missile = spell_declaration(game, "monster-0001")
        caster = missile.character_id
        game.member(caster).spell_book += ("control_weather", "locate_object_mu", "protection_from_evil_10_radius_mu")
        view = game.view("player")
        assert view.spell_ranges["magic_missile"].feet == 450
        assert view.spell_range_texts["magic_missile"] == "450’"
        assert view.spell_ranges["control_weather"].feet == 720
        assert view.spell_ranges["protection_from_evil_10_radius_mu"].feet == 10
        assert view.spell_range_texts["locate_object_mu"] == "180’ +30’ per level"
        (rejection,) = preview_battle_round(game, (missile,)).rejections[caster]
        assert rejection.params["range_feet"] == 450
        cast = ResolveBattleRound(declarations=hold_all(game, extra=(missile,)))
        assert refused(game, cast) == rejection.code == "magic.cast.out_of_range"
        play(game, ResolveBattleRound(declarations=hold_all(game)))
        assert game.encounter.groups[0].distance_feet == 391
        assert "magic.cast.cast" in codes(play(game, cast))
        assert game.mode is SessionMode.TRAVELING

    def test_a_stationary_silence_stays_at_the_encounter_site(self):
        game = start()
        play(
            game,
            SetOut(),
            SpawnMonsters(
                template_id="gold_dragon",
                count_fixed=1,
                distance_feet=180,
                stance="attacks",
                party_aware=True,
                aware=True,
            ),
        )
        cleric = game.member(THIRD)
        cleric.level = 4
        cleric.memorized_spells = (MemorizedSpell(spell_id="silence_15_radius"),)
        silence = BattleDeclaration(
            character_id=THIRD,
            action="cast",
            spell_id="silence_15_radius",
            spell_mode="creature",
            targets=("monster-0001",),
        )
        missile = spell_declaration(game, "monster-0001")
        events = play(game, ResolveBattleRound(declarations=hold_all(game, extra=(silence,))))
        assert "combat.save.passed" in codes(events)
        game = load_game(survives_a_save(game))
        (refusal,) = preview_battle_round(game, (missile,)).rejections[missile.character_id]
        assert refusal.code == "magic.cast.silenced_area"
        play(game, EndEncounter(outcome="departed"))
        assert not game.ledger.active_on("encounter:group-0001")

    def test_an_authored_giant_can_throw_farther_than_a_thousand_feet(self):
        base = load_monsters().get("stone_giant")
        club, boulder = base.attacks
        attack = boulder.attacks[0].model_copy(update={"range_feet": 1000})
        throw = boulder.model_copy(update={"attacks": (attack,)})
        giant = base.model_copy(update={"id": "great_giant", "attacks": (club, throw)})
        game = start(crypt(monsters=(giant,)))
        play(game, SetOut(), SpawnMonsters(template_id=giant.id, count_fixed=1, distance_feet=720))
        view = game.view("referee")
        assert view.monsters[0].template.attacks[1].attacks[0].range_feet == 3000
        assert type(view).model_validate_json(view.model_dump_json()).monsters == view.monsters
        assert game.combatant("monster-0001").template == giant

    def test_the_sea_dragon_spits_a_hundred_yards(self):
        game = start()
        play(
            game,
            SetOut(),
            SetPartyColumns(columns=1),
            SpawnMonsters(
                template_id="sea_dragon",
                count_fixed=1,
                distance_feet=300,
                stance="attacks",
                party_aware=True,
                aware=True,
            ),
        )
        dragon = game.view("referee").monsters[0]
        breath = dragon.template.ability("breath_weapon").params
        assert (breath["range_feet"], breath["diameter_feet"]) == (300, 20)
        assert not dragon.conditions
        events = play(game, ResolveBattleRound(declarations=hold_all(game)))
        assert [event.target_id for event in events if event.event_type == "saving_throw_rolled"] == [
            LEAD,
            SECOND,
            THIRD,
            MAGE,
        ]
        assert game.combatant(dragon.id).breath_uses_today == 1

    def test_a_group_that_runs_only_escapes_past_120_yards(self):
        game = start()
        play(
            game,
            SetOut(),
            SpawnMonsters(
                template_id="skeleton", count_fixed=1, distance_feet=180, stance="attacks", party_aware=True, aware=True
            ),
        )
        group = game.encounter.groups[0]
        group.fleeing = True
        round_ = ResolveBattleRound(declarations=hold_all(game))
        play(game, round_)
        assert group.distance_feet == 360 and not group.fled
        play(game, round_)
        assert group.fled and game.mode is SessionMode.TRAVELING

    def test_a_high_level_row_brings_its_leader_and_the_followers_its_roles_name(self):
        game = start()
        play(game, SetOut())
        entry = NpcPartyEncounterEntry(party_kind="expert")
        row = HighLevelPartyRow(roll=8, name="High-Level Magic-User", entry=entry, count_fixed=6, role_counts=(1, 2, 3))
        stream = game.streams.get(WILDERNESS_STREAM)
        exploration._meet(game, row, stream, kind="wandering", monsters_roll_surprise=True)
        met = [game.npcs[member_id] for member_id in game.encounter.groups[0].monster_ids]
        assert [member.class_id for member in met] == ["magic_user"] * 3 + ["fighter"] * 3
        assert met[0].level >= 7 and all(member.level < met[0].level for member in met[1:])

    def test_a_referee_can_meet_adventurers_on_the_road(self):
        game = start()
        play(game, SetOut(), SpawnNpcParty(party_kind="basic", count_fixed=2, distance_feet=240))
        assert game.mode is SessionMode.ENCOUNTER
        play(game, EngageBattle())
        assert game.battle.range_scale == 3
        play(game, ResolveBattleRound(declarations=hold_all(game)))
        survives_a_save_and_a_replay(game)
        play(game, EndEncounter(outcome="departed"))
        assert game.mode is SessionMode.TRAVELING


class TestTrips:
    def test_another_town_settles_the_trip_and_wins_only_if_the_ruleset_says_so(self):
        for winning_town, mode in (("home", SessionMode.TOWN), ("any", SessionMode.VICTORY)):
            game = start(ruleset=Ruleset(winning_town=winning_town))
            play(game, SetOut(), *TO_THE_CRYPT, CRYPT)
            play(game, loot(game), LeaveDungeon(), Rest(kind="night"), *TO_BELL)
            events = play(game, EnterTown())
            assert game.party.members[0].xp > 0 and "session.xp.adventure_award" in codes(events)
            assert game.mode is mode and game.party_state.expedition is None
            assert game.view("player").town_name == "Bell"
            assert ("winning_town" in game.ruleset.model_dump()) == (winning_town == "any")
        game = start()
        play(game, SetOut(), *TO_THE_CRYPT, CRYPT)
        play(game, loot(game), LeaveDungeon(), Rest(kind="night"), *TO_BELL, EnterTown(), SetOut())
        play(game, Rest(kind="night"), *[Travel(direction="northwest"), Travel(direction="southwest")] * 2)
        assert game.mode is SessionMode.TRAVELING and play(game, EnterTown())
        assert game.mode is SessionMode.VICTORY, "the party has brought the idol home"

    def test_a_party_leaves_on_the_road_and_goes_on_with_its_trip_in_the_next_adventure(self):
        game = start()
        play(game, SetOut(), *TO_THE_CRYPT[:2], GrantCoins(character_id=LEAD, coins={"gp": 100}), LeaveAdventure())
        left = game.hand_off()
        assert left.party_state.expedition is not None
        with pytest.raises(StartRefused) as elsewhere:
            GameSession.new(left.party_state, adventure("The tomb"), seed=9, setting_state=left.setting_state)
        assert codes(elsewhere.value.rejections) == ["session.start.expedition_open"]
        with pytest.raises(StartRefused) as unknown:
            GameSession.new(left.party_state, crypt("The tomb"), seed=9)
        assert codes(unknown.value.rejections) == ["session.start.expedition_open"]

        tomb = follow(left, crypt("The tomb", at="0302", home="bell"))
        assert tomb.mode is SessionMode.TRAVELING and place(tomb) == ("0302", None, 4 * HOUR)
        assert tomb.party_state.expedition == left.party_state.expedition
        survives_a_save_and_a_replay(tomb)
        play(tomb, CRYPT, LeaveDungeon(), Travel(direction="southeast"), Travel(direction="southeast"))
        events = play(tomb, EnterTown())
        assert place(tomb)[1] == "bell"
        assert next(event for event in events if event.code == "session.xp.adventure_award").treasure_xp == 100

    def test_a_party_that_won_in_a_dungeon_starts_a_trip_and_pays_its_retainers_on_the_road(self):
        base = crypt()
        quest = base.quests[0].model_copy(update={"wins_on": "completion"})
        game = start(base.model_copy(update={"quests": (quest,)}))
        play(game, SetRetainer(member_id=MAGE, employer_id=LEAD), SetOut(), *TO_THE_CRYPT, CRYPT)
        play(game, loot(game))
        assert game.mode is SessionMode.VICTORY
        tomb = follow(game.hand_off(), crypt("The tomb"))
        assert tomb.mode is SessionMode.TRAVELING and place(tomb)[0] == "0401"
        assert tomb.party_state.expedition is not None
        assert refused(tomb, Travel(direction="south")) == "town.retainers.unsettled"
        play(tomb, SettleRetainers(), Rest(kind="night"), Travel(direction="south"))
        survives_a_save_and_a_replay(tomb)

    def test_a_share_of_the_last_adventure_waits_until_the_party_pays_it(self):
        base = crypt()
        quest = base.quests[0].model_copy(update={"wins_on": "completion"})
        game = start(base.model_copy(update={"quests": (quest,)}))
        play(game, SetRetainer(member_id=MAGE, employer_id=LEAD), SetOut(), GrantCoins(character_id=LEAD, coins=RICH))
        play(game, CompleteQuest(quest_id=quest.id))
        assert game.mode is SessionMode.VICTORY and place(game)[0] == "0103"
        share = game.party.retainer_record(MAGE).adventure_share_cp
        assert share > 0

        tomb = follow(game.hand_off(), crypt("The tomb", at="0103"))
        for command in (EnterTown(), Travel(direction="north"), CRYPT):
            assert refused(tomb, command) == "town.retainers.unsettled"
        # Only a referee can end the next trip before the party pays for the last.
        play(tomb, PlaceParty(location=PartyLocation(kind="town"), ends_expedition=True))
        assert tomb.party_state.expedition is None
        assert tomb.party.retainer_record(MAGE).adventure_share_cp == share
        assert refused(tomb, SetOut()) == "town.retainers.unsettled"
        play(tomb, SettleRetainers(), SetOut())
        survives_a_save_and_a_replay(tomb)

    def test_a_party_goes_back_to_an_adventure_where_it_is_on_the_road_or_at_home(self):
        mines = start()
        play(mines, SetOut(), *TO_THE_CRYPT, CRYPT)
        play(mines, loot(mines), LeaveDungeon(), LeaveAdventure())
        first = mines.hand_off()
        tomb = follow(first, crypt("The tomb", at="0502"))
        play(tomb, Rest(kind="night"), Travel(direction="south"), LeaveAdventure())
        latest = tomb.hand_off()
        back = follow(latest, crypt(), adventure_state=first.adventure_state)
        assert back.mode is SessionMode.RETURNING
        survives_a_save_and_a_replay(back)
        play(back, ResumeAdventure())
        assert back.mode is SessionMode.TRAVELING and place(back)[0] == "0402"
        play(back, Travel(direction="northwest"), LeaveAdventure())

        again = back.hand_off()
        home = follow(again, crypt("The tomb", at="0502"), adventure_state=latest.adventure_state)
        play(home, ResumeAdventure(), Travel(direction="southwest"), Rest(kind="night"))
        play(home, Travel(direction="southwest"), EnterTown(), LeaveAdventure())
        won = follow(home.hand_off(), crypt(), adventure_state=again.adventure_state)
        events = play(won, ResumeAdventure())
        assert events[-1].code == "session.adventure.completed" and won.mode is SessionMode.VICTORY
        survives_a_save_and_a_replay(won)


def test_a_hex_pile_is_here_only_on_the_road_on_that_hex():
    game = start(crypt(at="0103"))
    assert refused(game, GrantCoins(coins_dice="1d6")) == "session.grant.no_floor"
    take = TakeTreasure(feature_id="pile", recipient_id=LEAD)
    play(game, GrantItem(character_id=LEAD, item_id="silver-key"), SetOut())
    assert refused(game, take) == "exploration.feature.unknown"
    play(game, DropItems(character_id=LEAD, item_ids=("silver-key",)))
    play(game, GrantCoins(coins={"sp": 7}), GrantValuable(kind="gem", name="Opal", value_gp=5))
    view = game.view("player")
    assert view.piles["pile"].coins.sp == 7
    assert view.item_names["silver-key"] == "Silver key" and view.valuable_names["valuable-0001"] == "Opal"
    assert not game.dungeon_state.piles
    play(game, CRYPT)
    assert refused(game, take) == "exploration.feature.unknown"
    play(game, LeaveDungeon(), Travel(direction="southeast"))
    assert "pile" not in game.view("player").piles
    assert refused(game, take) == "exploration.feature.unknown"
    play(game, Travel(direction="northwest"))
    survives_a_save_and_a_replay(game)
    before = game.clock.rounds
    play(game, take)
    assert game.clock.rounds == before + 60
    assert not game.setting_state.regions["ashvale"].piles
    assert game.member(LEAD).inventory.valuables[0].name == "Opal"


def test_a_key_and_a_scroll_in_a_hex_pile_keep_their_definitions_in_another_adventure():
    game = start()
    play(game, SetOut(), GrantItem(item_id="silver-key"), GrantItem(item_id="spell_scroll_1", spell_ids=("glow",)))
    play(game, LeaveAdventure())
    left = game.hand_off(key="mine")
    region = left.setting_state.regions["ashvale"]
    assert [item.id for item in region.items] == ["@mine/silver-key"]
    assert [spell.id for spell in region.spells] == ["@mine/glow"]
    other = follow(left, crypt("Tomb", at="0103"))
    survives_a_save_and_a_replay(other)
    damaged = save_game(other)
    del damaged["payload"]["setting_state"]["regions"]["ashvale"]["items"]
    with pytest.raises(ContentValidationError, match="undefined item"):
        load_game(damaged)
    play(other, TakeTreasure(feature_id="pile", recipient_id=LEAD))
    assert other.member(LEAD).inventory.magic_item("magic-item-0001").state["spells"] == ("@mine/glow",)
    play(other, CRYPT, OpenDoor(direction="east"), MoveParty(direction="east"))
    assert refused(other, OpenDoor(direction="east")) == "exploration.door.gate_refused"


def test_a_scroll_from_a_plain_party_can_still_be_saved_on_a_hex_when_its_spell_is_unknown():
    party = build_party()
    scroll = MagicItemInstance(
        instance_id="magic-item-0001", template_id="spell_scroll_1", state={"spells": ("unknown",)}
    )
    party.members[0].inventory.items.append(scroll)
    game = GameSession.new(party, crypt(), seed=3)
    play(game, SetOut(), DropItems(character_id=LEAD, item_ids=(scroll.instance_id,)))
    survives_a_save_and_a_replay(game)


def test_a_plain_party_gets_new_ids_for_gear_that_matches_a_hex_pile():
    first = start()
    play(first, SetOut(), GrantItem(item_id="spell_scroll_1", spell_ids=("glow",)))
    play(first, GrantValuable(kind="gem", value_gp=10), LeaveAdventure())
    setting = first.hand_off().setting_state
    pile = setting.regions["ashvale"].piles["0103"]
    party = build_party()
    pack = party.members[0].inventory
    pack.items.append(pile.magic_items[0].model_copy(deep=True))
    pack.valuables.append(pile.valuables[0].model_copy(deep=True))
    assert not GameSession.check_new(party, crypt(), seed=3, setting_state=setting)
    assert pack.magic_item("magic-item-0001") and pack.valuables[0].instance_id == "valuable-0001"
    game = GameSession.new(party, crypt(), seed=3, setting_state=setting)
    assert pack.magic_item("magic-item-0002") and pack.valuables[0].instance_id == "valuable-0002"
    play(game, SetOut(), TakeTreasure(feature_id="pile", recipient_id=LEAD))
    assert pack.magic_item("magic-item-0001") and pack.valuables[1].instance_id == "valuable-0001"
    survives_a_save_and_a_replay(game)


def test_two_adventures_put_keys_in_one_pile_and_only_the_returning_adventures_key_becomes_local():
    first = start()
    play(first, SetOut(), GrantItem(item_id="silver-key"), LeaveAdventure())
    mines = first.hand_off()
    second = follow(mines, crypt("Tomb"))
    play(second, GrantItem(item_id="silver-key"), LeaveAdventure())
    both = second.hand_off()
    back = follow(both, crypt(), adventure_state=mines.adventure_state)
    play(back, ResumeAdventure())
    region = back.setting_state.regions["ashvale"]
    assert [item.id for item in region.items] == ["@tomb/silver-key"]
    assert [item.item_id for item in region.piles["0103"].items] == ["silver-key", "@tomb/silver-key"]
    play(back, TakeTreasure(feature_id="pile", recipient_id=LEAD))
    survives_a_save_and_a_replay(back)


def test_leaving_brought_gold_at_the_gate_does_not_cancel_a_find():
    game = start(adventure())
    play(game, GrantCoins(character_id=LEAD, coins={"gp": 400}), CRYPT, DropItems(character_id=LEAD, coins={"gp": 400}))
    play(game, OpenDoor(direction="east"), MoveParty(direction="east"))
    play(
        game,
        GrantCoins(coins={"gp": 400}),
        TakeTreasure(feature_id="pile"),
        MoveParty(direction="west"),
        TravelToTown(),
    )
    assert game.member(LEAD).xp == 100
    play(game, CRYPT, TakeTreasure(feature_id="pile"), TravelToTown())
    assert game.member(LEAD).xp == 100


def test_a_find_cached_for_a_later_trip_earns_experience_in_another_adventure():
    game = start()
    take = TakeTreasure(feature_id="pile", recipient_id=LEAD)
    play(game, SetOut(), GrantCoins(coins={"gp": 400}), take, DropItems(character_id=LEAD, coins={"gp": 400}))
    play(game, EnterTown(), LeaveAdventure())
    assert game.member(LEAD).xp == 0
    other = follow(game.hand_off(), crypt("The tomb"))
    play(other, SetOut(), take, EnterTown())
    assert other.member(LEAD).xp == 100
    survives_a_save_and_a_replay(other)


def test_the_party_that_carries_on_earns_the_forfeited_award_for_the_idol():
    # Leave the quest open by playing without the interpreter. The adventure still needs its idol.
    game = GameSession.new(build_party(), crypt(at="0103"), seed=3)
    play(game, GrantCoins(character_id=SECOND, coins={"gp": 500}))
    play(game, LeaveBehind(character_id=LEAD), SetOut(), CRYPT)
    play(game, TakeTreasure(feature_id=game.view("player").features_here[0], recipient_id=SECOND), LeaveDungeon())
    play(game, *(DamageMember(character_id=who, amount=99) for who in (SECOND, THIRD, MAGE)))
    play(game, CarryOn(character_ids=(LEAD,)))
    pile = game.setting_state.regions["ashvale"].piles["0103"]
    assert pile.valuables[0].value_gp == 500
    other = follow(game.hand_off(), crypt("The tomb"))
    play(other, SetOut(), TakeTreasure(feature_id="pile"), EnterTown())
    assert other.member(LEAD).xp == 500


@pytest.mark.parametrize("outdoors", [True, False], ids=["hex", "cell"])
@pytest.mark.parametrize("timing", ["immediate", "on_return"])
def test_only_new_treasure_in_a_mixed_pile_earns_experience(outdoors, timing):
    game = start(crypt() if outdoors else adventure(), ruleset=Ruleset(xp_award_timing=timing))
    leave, home = (SetOut(), EnterTown()) if outdoors else (CRYPT, TravelToTown())
    take = TakeTreasure(feature_id="pile", recipient_id=LEAD)
    play(game, GrantCoins(character_id=LEAD, coins={"gp": 8, "sp": 10}))
    play(game, GrantValuable(character_id=LEAD, kind="gem", value_gp=12, weight_coins=1))
    drop = DropItems(character_id=LEAD, coins={"gp": 16, "sp": 10}, item_ids=("valuable-0001",))
    play(game, leave, GrantCoins(coins={"gp": 8}), take, drop, take, home)
    assert game.member(LEAD).xp == 2, "the eight gold pieces earned one award even after dropping and recovering them"
    play(game, leave, drop, home)
    play(game, GrantCoins(character_id=SECOND, coins={"cp": 1590}), leave)
    survives_a_save_and_a_replay(game)

    # The slain goblin adds 44 gp to the old pile. The first carrier has room for just ten coins of weight.
    (goblin,) = game.spawn("goblin", 1)
    goblin.conditions = (ActiveCondition(condition=Condition.DEAD, effect_id=None),)
    gem = ValuableInstance(instance_id=game.allocator.allocate("valuable"), kind="gem", value_gp=16, weight_coins=1)
    spoils = TreasureBundle(coins=Coins(pp=4, gp=4, sp=40), valuables=[gem])
    group = EncounterGroup(
        id="group-0001", label="goblin", monster_ids=[goblin.id], distance_feet=0, group_treasure=spoils
    )
    assert _drop_loot(game, EncounterState(kind="wandering", groups=[group], started_round=game.clock.rounds))
    play(game, TakeTreasure(feature_id="pile", recipient_id=SECOND))
    (remaining,) = game.view("player").piles.values()
    assert remaining.coins == Coins(gp=16, sp=50)
    assert game.member(LEAD).xp == (11 if timing == "immediate" else 2)
    game = load_game(save_game(game))
    play(game, take, home)
    assert game.member(LEAD).xp == 13, "only the goblin's treasure adds another 11 XP per survivor"


# ---------------------------------------------------------------------- several towns


def well(label: str) -> FeatureSpec:
    use = FeatureUseSpec(id="drink", label=label)
    return FeatureSpec(id="well", kind="custom", name="The well", description=f"{label}.", uses=(use,))


def two_towns() -> Adventure:
    """Two towns, each with a well and a Hild for hire, and triggers that tell the towns apart."""
    hild = RetainerCandidate(id="hild", name="Hild", class_id="fighter")
    towns = tuple(
        SettingTown(
            id=town_id,
            at=at,
            town=TownSpec(
                name=town_id.title(),
                features=(well(f"Drink in {town_id}"),),
                retainers=TownRetainers(applicants_dice="1d2", candidates=(hild,)),
            ),
        )
        for town_id, at in (("alder", "0103"), ("bell", "0203"))
    )
    patterns = {
        "home": TownEnteredPattern(),
        "to-bell": TownEnteredPattern(town_id="bell"),
        "alders-well": FeatureUsedPattern(feature_id="well", use_id="drink"),
        "bells-well": FeatureUsedPattern(feature_id="well", use_id="drink", town_id="bell"),
    }
    return crypt(
        setting=ASHVALE.model_copy(update={"towns": towns}),
        town=TownSpec(name="Home", retainers=TownRetainers(candidates=(hild.model_copy(update={"level": 2}),))),
        triggers=tuple(TriggerSpec(id=key, when=pattern) for key, pattern in patterns.items()),
    )


def drink(game: GameSession) -> UseFeature:
    (feature,) = game.view("player").town_features
    return UseFeature(character_id=LEAD, feature_id=feature.id, use_id=feature.uses[0].id)


def test_only_features_from_the_setting_read_its_flags_even_in_the_home_town():
    open_gate = FlagEqualsCondition(key="bells", value=2)
    variant = DescriptionVariant(condition=open_gate, text="Open.")
    use = FeatureUseSpec(id="drink", label="Drink", shown_when=(open_gate,), requires=GateSpec(conditions=(open_gate,)))
    fountain = well("Water").model_copy(
        update={"uses": (use,), "shown_when": (open_gate,), "description_when": (variant,)}
    )
    alder = TownSpec(name="Alder", features=(fountain,), description_when=(variant,))
    towns = (SettingTown(id="alder", at="0103", town=alder),)
    local = fountain.model_copy(update={"id": "gate"})
    game = start(
        crypt(
            setting=ASHVALE.model_copy(update={"towns": towns}),
            placement=AdventurePlacement(town="alder", flags={"rings": "bells"}),
            town=TownSpec(name="Home", features=(local,)),
        )
    )
    play(game, SetFlag(key="bells", value=2))
    assert not game.view("player").town_description
    assert len(game.view("player").town_features) == 1
    play(game, SetFlag(key="bells", value=0), SetFlag(key="rings", value=1), AdvanceTime(n=7, unit="round"))
    play(game, IncrementFlag(key="rings", by=1))
    region = game.setting_state.regions["ashvale"]
    assert region.flags == {"bells": 2} and region.flag_rounds == {"bells": 7}
    view = game.view("player")
    assert view.town_description == view.town_features[0].description == "Open."
    play(game, drink(game), AdvanceTime(n=5, unit="round"), RollFlag(key="rings", expression="1d6"))
    assert region.flags == {"bells": game.flags["rings"]} and region.flag_rounds == {"bells": game.clock.rounds}
    survives_a_save_and_a_replay(game)


def test_each_town_has_its_own_features_people_and_triggers():
    game = start(two_towns())
    in_alder = drink(game)
    (used,) = [event for event in play(game, in_alder) if event.code == "exploration.feature.used"]
    assert used.town_id == "alder"
    play(game, SeekRetainers())
    waiting = game.view("player").town_applicants
    assert [person.level for person in waiting if person.name == "Hild"] == [2], "the adventure's Hild comes first"

    play(game, LeaveBehind(character_id=MAGE), SetOut(), Travel(direction="southeast"), EnterTown())
    view = game.view("player")
    assert view.location == PartyLocation(kind="town", town_id="bell") and view.town_name == "Bell"
    assert view.town_applicants == () and view.town_features[0].uses[0].label == "Drink in bell"
    assert refused(game, in_alder) == "exploration.feature.unknown"
    (waiting_mage,) = view.away
    assert (waiting_mage.id, waiting_mage.town_id, waiting_mage.town_name) == (MAGE, "alder", "Alder")
    assert view.town_rejoin_rejections[MAGE] == game.preview(Rejoin(character_id=MAGE))
    assert refused(game, Rejoin(character_id=MAGE)) == "party.rejoin.other_town"
    play(game, drink(game), SeekRetainers())
    assert [person.level for person in game.view("player").town_applicants if person.name == "Hild"] == [1]
    play(game, SetOut(), Travel(direction="northwest"), EnterTown(), Rejoin(character_id=MAGE))
    fired = [event.trigger_id for event in game.event_log if event.code == "session.trigger.fired"]
    assert fired == ["alders-well", "to-bell", "bells-well", "home"]
    assert game.view("player").town_applicants == waiting
    assert len(set(game.view("referee").feature_handles.values())) == len(game.view("referee").feature_handles)
    survives_a_save_and_a_replay(game)

    play(game, LeaveAdventure())
    left = game.hand_off(key="first")
    ids = {
        town: {person.candidate_id for person in state.applicants} - {None}
        for town, state in left.setting_state.towns.items()
    }
    assert ids == {"ashvale:alder": {"@first/hild"}, "ashvale:bell": {"hild"}}
    assert left.setting_state.regions["ashvale"].sites.keys() == {"first"}


def test_a_new_party_goes_back_for_the_key_on_the_hex_where_the_old_one_fell():
    game = start()
    play(game, LeaveBehind(character_id=MAGE), GrantItem(character_id=LEAD, item_id="silver-key"))
    play(game, GrantItem(character_id=LEAD, item_id="rope"), SetOut())
    play(
        game,
        *(Travel(direction="northeast"), Travel(direction="southwest")) * 2,
        Travel(direction="northeast", forced=True),
    )
    play(game, GrantCoins(coins={"sp": 3}), GrantCoins(character_id=SECOND, coins={"gp": 90}))
    play(game, *(DamageMember(character_id=who, amount=99) for who in (LEAD, SECOND, THIRD)))
    assert game.party_state.journey.overmarched
    play(game, CarryOn(character_ids=(MAGE,)))
    assert game.party_state.journey == Journey(setting="ashvale", at="0103", town="alder")
    pile = game.setting_state.regions["ashvale"].piles["0202"]
    assert [thing.item_id for thing in pile.items] == ["silver-key"] and pile.coins == Coins(sp=3)
    survives_a_save_and_a_replay(game)
    left = game.hand_off()
    back = follow(left, crypt(), adventure_state=left.adventure_state)
    play(back, ResumeAdventure(), SetOut(), Travel(direction="northeast"), TakeTreasure(feature_id="pile"))
    assert back.member(MAGE).inventory.carried_item("silver-key") is not None


def test_a_town_offers_the_people_of_the_adventure_in_play_and_remembers_the_others():
    def recruiting(name: str) -> Adventure:
        people = tuple(RetainerCandidate(id=f"c{n}", name=f"{name} {n}", class_id="fighter") for n in range(61))
        town = TownSpec(name="Home", retainers=TownRetainers(candidates=people))
        return crypt(name, at="0103").model_copy(update={"town": town})

    mines = start(recruiting("The mines"))
    play(mines, SeekRetainers())
    asked = mines.hiring.applicants[0].model_copy(update={"refused": (LEAD,)})
    mines._town_state.applicants = [asked, *mines._town_state.applicants[1:]]
    met = mines.hiring.applicants[:61]
    play(mines, LeaveAdventure())
    first = mines.hand_off()

    tomb = follow(first, recruiting("The tomb"))
    assert [person.candidate_id for person in tomb.hiring.applicants if person.candidate_id] == []
    play(tomb, SeekRetainers())
    named = [person for person in tomb.hiring.applicants if person.candidate_id is not None]
    assert len(named) == 61 and all(person.candidate_id.startswith("@the-tomb/") for person in named)
    assert len(tomb._town_state.met_candidates) == 61
    survives_a_save_and_a_replay(tomb)
    play(tomb, LeaveAdventure())

    back = follow(tomb.hand_off(), recruiting("The mines"), adventure_state=first.adventure_state)
    play(back, ResumeAdventure())
    assert back.hiring.applicants[:61] == met, "each with the sheet, the id, and the refusals they had"
    play(back, SeekRetainers())
    assert back.hiring.applicants[:61] == met
    survives_a_save_and_a_replay(back)


def test_a_party_that_falls_on_the_road_carries_on_in_the_town_where_the_others_stayed():
    game = start(two_towns())
    play(game, DamageMember(character_id=MAGE, amount=99), LeaveBehind(character_id=MAGE))
    play(game, LeaveBehind(character_id=SECOND), SetOut(), Travel(direction="southeast"), EnterTown())
    play(game, LeaveBehind(character_id=THIRD), SetOut())
    play(game, DamageMember(character_id=LEAD, amount=99))
    assert game.mode is SessionMode.GAME_OVER
    game.view("player")
    assert refused(game, CarryOn(character_ids=(SECOND, THIRD))) == "party.carry_on.apart"
    options = _carry_on_options(game)
    assert codes(options) == ["campaign.party.can_carry_on"] * 2
    assert [option.params for option in options] == [
        {"characters": (SECOND,), "town": "alder"},
        {"characters": (THIRD,), "town": "bell"},
    ]
    (rejection,) = game.execute(CarryOn(character_ids=(MAGE,))).rejections
    assert rejection.code == "party.carry_on.nobody_stands"
    assert rejection.params == {"characters": (MAGE,), "town": "alder"}
    play(game, CarryOn(character_ids=(THIRD,)))
    assert place(game)[:2] == ("0203", "bell") and game.mode is SessionMode.GAME_OVER
    survives_a_save_and_a_replay(game)
    follow(game.hand_off(), two_towns())


# ---------------------------------------------------------------------- the referee, and the edges


def test_a_referee_places_the_party_in_a_town_on_a_hex_or_underground():
    game = start()
    road, bell = PartyLocation(kind="wilderness"), PartyLocation(kind="town", town_id="bell")
    assert codes(play(game, PlaceParty(location=road, hex="0304"))) == [
        "exploration.location.entered",
        "travel.hex.reached",
        "travel.hex.entered",
    ]
    assert place(game)[:2] == ("0304", None) and game.party_state.expedition is not None
    play(game, PlaceParty(location=bell))
    assert place(game)[:2] == ("0503", "bell")
    assert refused(game, SetOut()) == "town.expedition.open"
    play(game, EndExpedition(), SetOut(), PlaceParty(location=PartyLocation(kind="town"), ends_expedition=True))
    assert place(game)[:2] == ("0103", "alder") and game.party_state.expedition is None
    cell = PartyLocation(kind="dungeon", dungeon_id="vault", level_number=1, position=(0, 0), facing=Direction.EAST)
    play(game, PlaceParty(location=cell))
    assert game.mode is SessionMode.EXPLORING and place(game)[:2] == ("0401", None), "the dungeon's own hex"
    assert refused(game, PlaceParty(location=road, hex="0909")) == "session.command.out_of_bounds"
    nowhere = PartyLocation(kind="town", town_id="nowhere")
    assert refused(game, PlaceParty(location=nowhere)) == "session.command.unknown_location"
    survives_a_save_and_a_replay(game)
    without_a_map = GameSession.new(build_party(), adventure(), seed=3)
    assert refused(without_a_map, PlaceParty(location=road, hex="0304")) == "session.command.unknown_location"
    for command in (SetOut(), PlaceParty(location=bell)):
        assert refused(without_a_map, command) in ("travel.map.none", "session.command.unknown_location")
    for fields in ({"location": road}, {"location": bell, "hex": "0304"}):
        with pytest.raises(ValidationError):
            PlaceParty(**fields)


def test_the_party_cant_march_off_the_map_or_into_water_or_enter_what_it_cant_see():
    hidden = SitePlacement(at="0103", shown_when=MAP_FOUND)
    region = RegionSpec(rows=("PP", "PW", "PP"), legend={"P": "clear", "W": "water"})
    lake = ASHVALE.model_copy(update={"region": region, "towns": ASHVALE.towns[:1]})
    game = start(crypt(setting=lake, placement=AdventurePlacement(town="alder", dungeons={"vault": hidden})))
    play(game, SetOut())
    assert refused(game, Travel(direction="southwest")) == "travel.direction.off_map"
    assert refused(game, Travel(direction="northeast")) == "travel.direction.water"
    nowhere = game.execute(EnterDungeon(dungeon_id="nowhere"))
    assert refused(game, CRYPT) == "travel.site.none_here" == nowhere.rejections[0].code
    play(game, SetFlag(key="map_found", value=True), CRYPT)
    assert game.view("player").can_travel_to_town is False
    play(game, LeaveDungeon(), EnterTown())


def cave(dungeon_id: str, other: str) -> DungeonSpec:
    """A dungeon of one cell, which has the entrance and the stairs to another dungeon."""
    tunnel = TransitionSpec(
        kind="stairs_down",
        position=(0, 0),
        to_dungeon_id=other,
        to_level_number=1,
        to_position=(0, 0),
        to_facing="north",
    )
    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), transitions=(tunnel,), light="daylight")
    return DungeonSpec(id=dungeon_id, levels=(level,))


def test_a_tunnel_leads_to_the_other_dungeons_hex():
    caves = (cave("vault", "grotto"), cave("grotto", "cellar"), cave("cellar", "vault"))
    sites = {"vault": SitePlacement(at="0202"), "grotto": SitePlacement(at="0402", charted=False)}
    placement = AdventurePlacement(town="alder", dungeons=sites)
    game = start(crypt(dungeons=caves, quests=(), placement=placement, setting=region(places=()), items=()))
    play(game, SetOut(), Travel(direction="northeast"), CRYPT, UseStairs())
    assert place(game)[0] == "0402"
    assert game.view("player").travel.at == "0202", "a tunnel doesn't say where it leads"
    play(game, UseStairs())
    assert place(game)[0] == "0402", "the cellar isn't on the map"
    survives_a_save_and_a_replay(game)
    events = play(game, LeaveDungeon())
    assert place(game)[0] == "0402" == game.view("player").travel.at
    bearings = next(event for event in events if event.code == "travel.bearings.found")
    assert (bearings.at, bearings.reckoned, bearings.reason) == ("0402", "0202", "arrival")


def test_a_game_from_the_constructor_starts_with_the_same_chart_as_a_new_one():
    new = start(crypt())
    party = new.party.model_copy(deep=True)
    direct = GameSession(party=party, adventure=crypt(), ruleset=Ruleset(), streams=RngStreams(3), master_seed=3)
    region = direct.setting_state.regions["ashvale"]
    assert region == new.setting_state.regions["ashvale"] and region.charted == ["0103"]


def test_the_players_learn_of_a_site_that_shows_itself_where_they_are():
    hidden = SitePlacement(at="0103", shown_when=MAP_FOUND, charted=False)
    game = start(crypt(placement=AdventurePlacement(town="alder", dungeons={"vault": hidden})))
    play(game, SetOut())
    (known,) = game.setting_state.regions["ashvale"].sites.values()
    assert known == []
    play(game, SetFlag(key="map_found", value=True), Travel(direction="north"))
    (known,) = game.setting_state.regions["ashvale"].sites.values()
    assert [(site.dungeon_id, site.at) for site in known] == [("vault", "0103")]


def test_a_long_rest_ends_when_the_party_is_moved_to_another_hex():
    move = PlaceParty(location=PartyLocation(kind="wilderness"), hex="0304")
    game = start(crypt(triggers=(TriggerSpec(id="fog", when=DawnDuskPattern(moment="dusk"), consequences=(move,)),)))
    play(game, SetOut())
    ended = play(game, Rest(kind="day", days=2))[-1]
    assert (ended.code, ended.reason, ended.days) == ("exploration.rest.ended", "changed", 1)
    assert place(game) == ("0304", None, 24 * HOUR)


def test_the_party_keeps_what_shows_it_a_dungeon():
    site = SitePlacement(at="0401", shown_when=HasItemCondition(item_id="yew-bow"))
    placement = AdventurePlacement(town="alder", dungeons={"vault": site})
    game = start(crypt(placement=placement))
    play(game, GrantItem(character_id=SECOND, item_id="yew-bow"), LeaveBehind(character_id=SECOND))
    assert any(member.inventory.carried_item("yew-bow") for member in game.party.members)
    play(game, LeaveAdventure())
    assert "@the-mines/yew-bow" in game.hand_off().party_state.needed["the-mines"]


@pytest.mark.parametrize("command_class", [cls for cls in ALL_COMMAND_CLASSES if "traveling" in cls.allowed_modes])
def test_every_command_for_the_road_runs_there(command_class):
    """No command that's legal on the road reads the dungeon cell that the party isn't on."""
    game = start()
    play(game, SetRetainer(member_id=MAGE, employer_id=LEAD), SetOut())
    text = sample_command(command_class).model_dump_json()
    for placeholder, member_id in (("pc-1", LEAD), ("pc-2", SECOND), ("pc-3", THIRD)):
        text = text.replace(f'"{placeholder}"', f'"{member_id}"')
    result = game.execute(command_class.model_validate_json(text))
    assert "session.command.wrong_mode" not in codes(result.rejections)
    survives_a_save_and_a_replay(game)


# ---------------------------------------------------------------------- starting, saving, and older saves


def test_a_game_takes_the_map_it_is_given_and_refuses_one_that_doesnt_fit():
    bare = crypt(setting=None, placement=None)
    placement = crypt().placement
    assert place(start(bare, setting=ASHVALE, placement=placement))[1] == "alder"
    elsewhere = AdventurePlacement(town="bell", dungeons=placement.dungeons)
    assert place(start(crypt(), setting=ASHVALE, placement=elsewhere))[1] == "bell", "not the bundled pair"
    with pytest.raises(ValueError, match="both a setting and a placement"):
        GameSession.new(build_party(), bare, seed=3, setting=ASHVALE)

    def refusal(**fields) -> list[str]:
        return codes(GameSession.check_new(build_party(), bare, seed=3, **fields))

    lost_town = ASHVALE.model_copy(update={"towns": (ASHVALE.towns[0].model_copy(update={"at": "0909"}),)})
    assert refusal(setting=lost_town, placement=placement) == ["session.start.setting_invalid"]
    nowhere = AdventurePlacement(town="nowhere")
    assert refusal(setting=ASHVALE, placement=nowhere) == ["session.start.placement_invalid"]

    game = start()
    play(game, SetOut(), Travel(direction="north"), LeaveAdventure())
    left = game.hand_off()
    small = ASHVALE.model_copy(
        update={
            "region": RegionSpec(rows=("PP", "WP", "PP"), legend={"P": "clear", "W": "water"}),
            "towns": ASHVALE.towns[:1],
        }
    )
    with pytest.raises(StartRefused) as shrunk:
        follow(left, bare, setting=small, placement=AdventurePlacement(town="alder"))
    assert codes(shrunk.value.rejections) == ["session.start.wrong_setting"]


def test_a_town_that_is_gone_from_the_map_refuses_the_party_whose_member_waits_there():
    game = start(crypt(home="bell"))
    play(game, LeaveBehind(character_id=SECOND), SetOut(), PlaceParty(location=PartyLocation(kind="town")))
    play(game, PlaceParty(location=PartyLocation(kind="wilderness"), hex="0103"), EnterTown(), LeaveAdventure())
    left = game.hand_off()
    smaller = ASHVALE.model_copy(update={"towns": ASHVALE.towns[:1]})
    played = crypt("The tomb", setting=smaller)
    kept = left.setting_state.model_copy(update={"towns": {"ashvale:alder": left.setting_state.towns["ashvale:alder"]}})
    for state in (left.setting_state, kept):
        refusals = GameSession.check_new(left.party_state, played, seed=9, setting_state=state)
        assert codes(refusals) == ["session.start.wrong_setting"]
    document = json.loads(json.dumps(save_game(game)))
    del document["payload"]["adventure"]["setting"]["towns"][1]
    document["payload"]["adventure"]["placement"]["town"] = "alder"
    with pytest.raises(ContentValidationError, match="towns that aren't on the map: ashvale:bell"):
        load_game(document)


def test_a_save_loads_every_adventure_that_starts():
    """On a map, the reference of a town's feature has the town's id, so this one collides with nothing."""
    fire = FeatureSpec(id="1:fire", kind="custom", name="Fire", use=FeatureUseSpec(label="Warm up"))
    hearth = fire.model_copy(update={"id": "fire", "cell": (0, 0)})
    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), features=(hearth,))
    base = crypt(town=TownSpec(name="Home", features=(fire,)))
    survives_a_save_and_a_replay(
        start(base.model_copy(update={"dungeons": (*base.dungeons, DungeonSpec(id="town", levels=(level,)))}))
    )


def test_a_save_that_puts_the_party_in_two_places_is_refused():
    game = start()
    play(game, SetOut(), hostile())
    good = json.dumps(save_game(game))
    damaged = {
        "its journey has it in town 'alder'": lambda saved: saved["party_state"]["journey"].update(town="alder"),
        "hex 0909, which isn't dry land": lambda saved: saved["party_state"]["journey"].update(at="0909"),
        "no journey on the adventure's map": lambda saved: saved["party_state"].pop("journey"),
        "journey.crossed: Input should be less": lambda saved: saved["party_state"]["journey"].update(crossed=518_401),
        "no region 'ashvale'": lambda saved: saved["setting_state"].pop("regions"),
        "no towns \\['ashvale:alder'\\]": lambda saved: saved["setting_state"].update(towns={}),
        "mode is 'town', and the party location is on the road": lambda saved: saved["run"].update(mode="town"),
        "no town for adventure_state.key": lambda saved: saved["adventure"].update(setting=None, placement=None),
        "cannot have a pursuit in rounds": lambda saved: saved["run"]["encounter"].update(pursuit={"gap_feet": 60}),
        "days: Input should be greater": lambda saved: saved["run"]["encounter"].update(flight={"days": 0}),
    }
    for message, damage in damaged.items():
        document = json.loads(good)
        damage(document["payload"])
        with pytest.raises(ContentValidationError, match=message):
            load_game(document)


def test_a_save_from_3_1_loads_unchanged_and_replays_with_town_meals():
    """Its party hired a named candidate, used a feature of its town, made two trips, and left a member in town."""
    document = json.loads((Path(__file__).parent / "saves" / "home_3.1.0.json").read_text(encoding="utf-8"))
    assert document["engine_version"] == "3.1.0"
    game = load_game(document)
    assert save_game(game)["payload"] == document["payload"]
    # Replay records that Elara and Sable waited in town and that Elara was a player character before returning.
    # Keep comparing the full event log, with only these facts added to the expected events.
    for event in document["payload"]["run"]["event_log"]:
        if event["event_type"] == "member_removed":
            event["waits_in_town"] = True
        elif event["event_type"] == "member_added" and event.get("returned"):
            event["previous_kind"] = "player_character"
    game = load_game(document)
    # Under 3.1 Brenna ate four rations in town. Today's town provides meals.
    rations = game.member("character-0005").inventory.carried_item("rations_standard")
    assert rations.quantity == 3
    rations.quantity = 7
    survives_a_save_and_a_replay(game)

"""Long commands and what the player view says before one: #907, #919, and #936.

A long command equals the short ones sent one after another. The tests run both on copies of one session and compare
the streams, the saved state, and the events, so nothing here restates what a day of rest or a round of a chase does.
"""

import json

import pytest
from pydantic import ValidationError

from companion_fixtures import GUIDE, people_session
from crawl_fixtures import build_adventure, build_den_adventure, build_party
from osrlib.core.character import party_to_document
from osrlib.core.combat import DamageSource, deal_damage
from osrlib.core.effects import Condition, EffectDefinition, grant_condition, has_condition, kill
from osrlib.core.events import Visibility
from osrlib.core.items import Coins
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.crawl.commands import (
    AdvanceTime,
    Approach,
    CommandKind,
    CommandOrder,
    ConcludeRest,
    DamageMember,
    EndTacticalTurn,
    EnterDungeon,
    Evade,
    GrantCoins,
    GrantItem,
    JoinParty,
    MoveParty,
    PartWays,
    PurchaseEquipment,
    PurchaseHealing,
    RemoveMember,
    Rest,
    SessionMode,
    SetFlag,
    SetRetainer,
    SpawnMonsters,
    UseStairs,
    Wait,
    parse_command,
)
from osrlib.crawl.dungeon import Direction, KeyedEncounter, KeyedMonster
from osrlib.crawl.encounter import PURSUIT_ROUND_CAP
from osrlib.crawl.events import (
    EncounterRoundPassedEvent,
    GameOverEvent,
    HealingPurchasedEvent,
    ItemAcquiredEvent,
    PursuitEvent,
    RestedEvent,
    RestEndedEvent,
)
from osrlib.crawl.exploration import EXHAUSTED_DEFINITION, EXHAUSTED_KIND, FATIGUE_KIND
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.party import CompanionRecord
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import DawnDuskPattern, FlagSetPattern, TimeElapsedPattern, TriggerSpec
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_calm_encounters import den, goblins, in_the_den
from test_command_permission import NO_REFEREE
from test_command_permission import records as companions_in_town
from test_pursuit_distances import corridor_session
from test_tactical_battle import FIGHTER, INDIVIDUAL, finish_round
from test_tactical_confusion import battle, confuse, ordering, saved_battle
from test_tactical_magic import open_round

LEAD, THIEF, CLERIC, MAGE = (f"character-000{number}" for number in range(1, 5))
DAY = 8640
FORTNIGHT = Rest(kind="day", days=14)


def copy(session: GameSession) -> GameSession:
    """A copy of a session from its save, with an interpreter when the original has one."""
    loaded = load_game(json.loads(json.dumps(save_game(session))))
    if session.listeners:
        loaded.register_listener(Interpreter(loaded))
    return loaded


def dumped(events) -> list[dict]:
    return [event.model_dump(mode="json") for event in events]


def without_log(session: GameSession) -> dict:
    """The session's state apart from the command log, which records how the game got where it is."""
    state = dict(session_state(session))
    state["run"].pop("command_log")
    state["run"].pop("event_log", None)
    return state


def assert_equals_short_commands(session: GameSession, long, short, steps: int):
    """Run `long` on one copy and `short` `steps` times on another, and return the long result and both sessions."""
    one, many = copy(session), copy(session)
    result = one.execute(long)
    assert result.accepted
    events = []
    for _ in range(steps):
        part = many.execute(short)
        assert part.accepted
        events.extend(part.events)
    assert dumped(event for event in result.events if not isinstance(event, RestEndedEvent)) == dumped(events)
    assert one.streams.export_states() == many.streams.export_states()
    assert without_log(one) == without_log(many)
    return result, one, many


def refused(session: GameSession, command, code: str) -> None:
    streams, before = session.streams.export_states(), save_game(session)
    result = session.execute(command)
    assert [rejection.code for rejection in result.rejections] == [code]
    assert session.streams.export_states() == streams
    assert save_game(session) == before


def in_town(seed: int = 7) -> GameSession:
    return GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=seed)


def in_dungeon(
    *,
    rations: int = 0,
    water: bool = True,
    wandering: int = 0,
    seed: int = 7,
    ruleset: Ruleset | None = None,
    **updates,
) -> GameSession:
    """The stock party at the way in to the delve, `rations` in the cleric's pack and a waterskin in the thief's."""
    adventure = build_adventure(wandering_chance=wandering).model_copy(update=updates)
    session = GameSession.new(build_party(), adventure, seed=seed, ruleset=ruleset or Ruleset())
    if updates:
        session.register_listener(Interpreter(session))
    if rations:
        assert session.execute(GrantItem(character_id=CLERIC, item_id="rations_iron", quantity=rations)).accepted
    if water:
        assert session.execute(GrantItem(character_id=THIEF, item_id="waterskin")).accepted
    assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
    return session


def hurt(session: GameSession, amount: int = 5) -> None:
    for member in session.party.members:
        deal_damage(member, amount, source=DamageSource())


def attach(session: GameSession, member_id: str, definition: EffectDefinition) -> None:
    session.ledger.attach(
        definition, member_id, clock=session.clock, allocator=session.allocator, registry=session.registry()
    )


TRIGGERS = (
    TriggerSpec(
        id="dawn",
        when=DawnDuskPattern(moment="dawn"),
        repeatable=True,
        chance_in_six=3,
        consequences=(SetFlag(key="cold", value=True),),
    ),
    TriggerSpec(
        id="clock",
        when=TimeElapsedPattern(turns=100, repeats=True),
        repeatable=True,
        consequences=(SetFlag(key="cold", value=False),),
    ),
    TriggerSpec(
        id="flag",
        when=FlagSetPattern(key="cold", value=True),
        repeatable=True,
        consequences=(DamageMember(character_id="@first", amount_dice="1d3"),),
    ),
)
"""Triggers on dawn, on the clock, and on a flag that another trigger sets."""


def assert_replays(session: GameSession, seed: int) -> None:
    """The replay of the session's log gives its events, its state, and its streams."""
    party = party_to_document(build_party().members)
    replayed = replay_game(seed, party, session.adventure, session.ruleset, session.command_log)
    assert dumped(replayed.event_log) == dumped(session.event_log)
    state, original = dict(session_state(replayed)), dict(session_state(session))
    # A replay runs no listeners, so it has none of their state.
    state["adventure_state"].pop("listener_state"), original["adventure_state"].pop("listener_state")
    assert state == original
    assert replayed.streams.export_states() == session.streams.export_states()


def ended(result) -> RestEndedEvent:
    """The one `RestEndedEvent` of a result, which comes last."""
    (event,) = [event for event in result.events if isinstance(event, RestEndedEvent)]
    assert event is result.events[-1]
    return event


class TestALongRest:
    def test_a_fortnight_in_town_equals_fourteen_days(self):
        session = in_town()
        hurt(session)
        result, one, many = assert_equals_short_commands(session, FORTNIGHT, Rest(kind="day"), 14)
        event = ended(result)
        assert (event.reason, event.days, event.days_asked) == ("completed", 14, 14)
        assert event.rounds_total == one.clock.rounds == 14 * DAY
        assert event.visibility is Visibility.PLAYER
        assert many.command_log == [Rest(kind="day")] * 14
        conclusion = ConcludeRest(reason="completed", days=14, days_asked=14, rounds_total=14 * DAY)
        assert one.command_log == [*many.command_log, conclusion]

    def test_it_equals_the_short_rests_from_partway_through_a_turn(self):
        session = in_dungeon(rations=20)
        hurt(session)
        assert session.execute(AdvanceTime(n=61, unit="round")).accepted
        result, _, _ = assert_equals_short_commands(session, Rest(kind="day", days=3), Rest(kind="day"), 3)
        assert ended(result).days == 3

    @pytest.mark.parametrize("seed", range(6))
    def test_a_wandering_encounter_stops_it(self, seed):
        session = in_dungeon(rations=112, wandering=1, seed=seed)
        hurt(session)
        event = ended(copy(session).execute(FORTNIGHT))
        assert event.reason == "interrupted"
        result, one, _ = assert_equals_short_commands(session, FORTNIGHT, Rest(kind="day"), event.days + 1)
        rests = [e.code for e in result.events if isinstance(e, RestedEvent)]
        assert rests == ["exploration.rest.rested"] * event.days + ["exploration.rest.interrupted"]
        assert one.encounter is not None

    @pytest.mark.parametrize(("rations", "days"), [(0, 1), (4, 1), (8, 2), (10, 2), (12, 3)])
    def test_it_stops_before_anyone_goes_hungry(self, rations, days):
        session = in_dungeon(rations=rations)
        result, _, _ = assert_equals_short_commands(session, FORTNIGHT, Rest(kind="day"), days)
        event = ended(result)
        assert (event.reason, event.days) == ("food", days)
        short = [e for e in result.events if e.code == "exploration.provisions.short"]
        assert bool(short) == (rations == 0), "only a party that set out with no food goes short"

    def test_it_stops_when_nobody_carries_water(self):
        session = in_dungeon(rations=112, water=False, ruleset=Ruleset(deprivation_penalties=True))
        result, _, _ = assert_equals_short_commands(session, FORTNIGHT, Rest(kind="day"), 1)
        assert (ended(result).reason, ended(result).days) == ("water", 1)

    def test_the_last_day_asked_for_is_completed_even_when_the_food_is_gone(self):
        result = in_dungeon(rations=8).execute(Rest(kind="day", days=2))
        assert ended(result).reason == "completed"

    def test_each_day_settles_as_a_command_does(self):
        """A trigger acts between the days and a retainer is paid, until a death stops the rest and is recorded."""
        trigger = TriggerSpec(
            id="dawn-chill",
            when=DawnDuskPattern(moment="dawn"),
            repeatable=True,
            consequences=(DamageMember(character_id="@first", amount_dice="1d4"),),
        )
        session = in_dungeon(rations=112, triggers=(trigger,))
        for member in session.party.members[1:]:
            member.max_hp = member.current_hp = 100
        assert session.execute(SetRetainer(member_id=THIEF, employer_id=LEAD, wage_cp_per_day=5)).accepted
        assert session.execute(GrantCoins(character_id=LEAD, coins=Coins(gp=5))).accepted
        days = ended(copy(session).execute(FORTNIGHT)).days
        assert 1 < days < 14
        result, one, many = assert_equals_short_commands(session, FORTNIGHT, Rest(kind="day"), days)
        assert ended(result).reason == "death"
        assert one.death_records[LEAD].round == one.clock.rounds
        assert one.command_log[:-1] == many.command_log and isinstance(one.command_log[-1], ConcludeRest)

    def test_a_trigger_that_opens_an_encounter_stops_it(self):
        spawn = SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=60, stance=ReactionResult.INDIFFERENT)
        trigger = TriggerSpec(id="visitors", when=DawnDuskPattern(moment="dawn"), consequences=(spawn,))
        session = in_dungeon(rations=112, triggers=(trigger,))
        result, one, _ = assert_equals_short_commands(session, FORTNIGHT, Rest(kind="day"), 1)
        assert (ended(result).reason, ended(result).days) == ("changed", 1)
        assert one.mode is SessionMode.ENCOUNTER

    @pytest.mark.parametrize("asked", [2, 14])
    def test_a_lost_party_ends_the_rest_with_the_game(self, asked):
        """`GameOverEvent` closes the result, and neither the log nor the events have an ending for the rest."""
        poison = EffectDefinition(kind="venom", duration_unit="day", duration_amount=2, expiry="death")
        session = in_town()
        for member in session.party.members:
            attach(session, member.id, poison)
        result, one, many = assert_equals_short_commands(session, Rest(kind="day", days=asked), Rest(kind="day"), 2)
        assert one.mode is SessionMode.GAME_OVER
        assert isinstance(result.events[-1], GameOverEvent)
        assert not [event for event in result.events if isinstance(event, RestEndedEvent)]
        assert one.command_log == many.command_log == [Rest(kind="day")] * 2

    @pytest.mark.parametrize("asked", [2, 14])
    def test_a_victory_ends_the_rest_with_the_game(self, asked):
        second = TriggerClause(pattern=TimeElapsedPattern(turns=200))
        last = ObjectiveSpec(id="hold", name="Hold out", when=second)
        quest = QuestSpec(
            id="siege", name="The siege", objectives=(last,), concludes_adventure=True, wins_on="completion"
        )
        session = in_dungeon(rations=112, quests=(quest,))
        result, one, _ = assert_equals_short_commands(session, Rest(kind="day", days=asked), Rest(kind="day"), 2)
        assert one.mode is SessionMode.VICTORY
        assert not [event for event in result.events if isinstance(event, RestEndedEvent)]
        assert not [command for command in one.command_log if isinstance(command, ConcludeRest)]

    @pytest.mark.parametrize(("asked", "reason"), [(28, "death"), (2, "completed")])
    def test_a_death_stops_it_while_the_temple_can_still_help(self, asked, reason):
        session = in_town()
        venom = EffectDefinition(kind="venom", duration_unit="round", duration_amount=DAY + 100, expiry="death")
        attach(session, THIEF, venom)
        result, one, _ = assert_equals_short_commands(session, Rest(kind="day", days=asked), Rest(kind="day"), 2)
        assert (ended(result).reason, ended(result).days) == (reason, 2)
        assert has_condition(one.member(THIEF), Condition.DEAD)
        assert one.execute(GrantCoins(character_id=LEAD, coins=Coins(gp=1500))).accepted
        assert one.execute(PurchaseHealing(character_id=THIEF, service="raise_dead")).accepted

    def test_the_ending_command_only_reports(self):
        session = in_town()
        assert session.execute(FORTNIGHT).accepted
        streams, before = session.streams.export_states(), without_log(session)
        (event,) = session.execute(session.command_log[-1]).events
        assert dumped([event]) == dumped(session.event_log[-1:]) == dumped(session.event_log[-2:-1])
        assert session.streams.export_states() == streams and without_log(session) == before
        with pytest.raises(ValidationError):
            ConcludeRest(reason="completed", days=3, days_asked=2, rounds_total=0)

    def test_a_member_already_dead_doesnt_stop_it(self):
        session = in_town()
        kill(session.member(THIEF))
        assert ended(session.execute(Rest(kind="day", days=3))).reason == "completed"

    @pytest.mark.parametrize(("asked", "reason"), [(28, "changed"), (2, "completed")])
    def test_a_member_who_leaves_stops_it(self, asked, reason):
        class Leaves:
            key = "leaves"

            def __init__(self, session):
                self.session = session

            def handle(self, events, state):
                if self.session.clock.rounds >= 2 * DAY and len(self.session.party.members) == 4:
                    self.session.execute(RemoveMember(character_id=MAGE))
                return [], state

        session = in_town()
        session.register_listener(Leaves(session))
        event = ended(session.execute(Rest(kind="day", days=asked)))
        assert (event.reason, event.days) == (reason, 2)
        assert len(session.party.members) == 3

    @pytest.mark.slow
    @pytest.mark.parametrize("seeds", [range(start, start + 50) for start in range(0, 300, 50)], ids=str)
    def test_a_replay_with_triggers_firing_gives_the_same_events(self, seeds):
        reasons = set()
        for seed in seeds:
            session = in_dungeon(rations=8 + seed % 25, wandering=int(seed % 3 == 0), seed=seed, triggers=TRIGGERS)
            result = session.execute(Rest(kind="day", days=2 + seed % 7))
            reasons |= {event.reason for event in result.events if isinstance(event, RestEndedEvent)}
            assert_replays(session, seed)
        assert len(reasons) >= 3

    def test_a_refused_rest_changes_nothing(self):
        session = in_dungeon()
        spawn = SpawnMonsters(template_id="orc", count_fixed=3, distance_feet=60, stance=ReactionResult.INDIFFERENT)
        assert session.execute(spawn).accepted
        refused(session, FORTNIGHT, "session.command.wrong_mode")

    def test_a_replay_of_the_log_gives_the_same_game(self):
        party = party_to_document(build_party().members)
        session = in_dungeon(rations=112, wandering=1)
        assert session.execute(FORTNIGHT).accepted
        replayed = replay_game(7, party, session.adventure, session.ruleset, session.command_log)
        assert session_state(replayed) == session_state(session)
        assert dumped(replayed.event_log) == dumped(session.event_log)

    def test_a_listeners_error_leaves_a_log_of_the_days_that_passed(self):
        class Fails:
            key = "fails"
            days = 0

            def handle(self, events, state):
                self.days += any(isinstance(event, RestedEvent) for event in events)
                if self.days == 3:
                    raise RuntimeError("a bug in the listener")
                return [], state

        session = in_town()
        session.register_listener(Fails())
        with pytest.raises(RuntimeError, match="a bug"):
            session.execute(FORTNIGHT)
        assert session.command_log == [Rest(kind="day")] * 3
        assert session.clock.rounds == 3 * DAY

    @pytest.mark.parametrize(
        "fields",
        [{"kind": "day", "days": 0}, {"kind": "day", "days": 29}, {"kind": "day", "days": True}]
        + [{"kind": kind, "days": 2} for kind in ("turn", "night")],
    )
    def test_the_fields_limits(self, fields):
        with pytest.raises(ValidationError):
            Rest(**fields)

    def test_a_rest_from_an_older_log_is_one_day_and_emits_no_ending(self):
        command = parse_command({"command_type": "rest", "kind": "day"})
        assert command == Rest(kind="day", days=1)
        assert not [event for event in in_town().execute(command).events if isinstance(event, RestEndedEvent)]

    @pytest.mark.parametrize("reason", ["completed", "interrupted", "food", "water", "changed", "death"])
    def test_every_reason_has_a_line(self, reason):
        line = format_message(RestEndedEvent(reason=reason, days=2, days_asked=5, rounds_total=9))
        assert line.startswith("The party's long rest ends after 2 of 5 days") and line.endswith(".")


def flight(seed: int, passed: int = 0, **updates) -> GameSession | None:
    """The party one round into a flight from three orcs, or `None` when the orcs surprise it and attack first."""
    session = in_dungeon(seed=seed, **updates)
    if passed:
        assert session.execute(AdvanceTime(n=passed, unit="round")).accepted
    spawn = SpawnMonsters(template_id="orc", count_fixed=3, distance_feet=30, stance=ReactionResult.HOSTILE)
    assert session.execute(spawn).accepted
    if session.mode is not SessionMode.ENCOUNTER:
        return None
    assert session.execute(Evade()).accepted
    return session if session.encounter is not None and session.encounter.pursuit is not None else None


def chased() -> GameSession:
    """The party one round into a flight from three orcs, which run at the party's rate."""
    session = flight(7)
    assert session is not None
    return session


RUN = Wait(until_pursuit_ends=True)


class TestALongWait:
    def test_a_chase_to_the_round_limit_equals_twenty_nine_waits(self):
        session = chased()
        result, one, many = assert_equals_short_commands(session, RUN, Wait(), PURSUIT_ROUND_CAP - 1)
        rounds = [event for event in result.events if isinstance(event, PursuitEvent)]
        assert [event.round for event in rounds] == list(range(2, PURSUIT_ROUND_CAP + 1))
        assert rounds[-1].code == "encounter.pursuit.escaped" and one.encounter is None
        assert one.command_log == many.command_log and one.command_log[-29:] == [Wait()] * 29

    def test_a_faster_pursuer_catches_the_party_and_the_command_ends(self):
        session = corridor_session(seed=7)
        wolves = SpawnMonsters(
            template_id="normal_wolf", count_fixed=2, distance_feet=230, stance=ReactionResult.HOSTILE
        )
        assert session.execute(wolves).accepted
        assert session.execute(Evade()).accepted
        single = copy(session)
        waits = 0
        while single.mode is SessionMode.ENCOUNTER:
            assert single.execute(Wait()).accepted
            waits += 1
        assert waits > 1
        result, one, _ = assert_equals_short_commands(session, RUN, Wait(), waits)
        assert [e.code for e in result.events if isinstance(e, PursuitEvent)][-1] == "encounter.pursuit.caught"
        assert one.mode is SessionMode.BATTLE

    @pytest.mark.parametrize("change", ["a web ends", "a sleeper wakes"])
    def test_it_stops_when_the_chase_changes(self, change):
        """The party's rate changes when a *web* on a member ends, and who can act when a sleeper wakes."""
        session = chased()
        condition = Condition.ENTANGLED if change == "a web ends" else Condition.ASLEEP
        session.ledger.attach(
            EffectDefinition(kind="held", condition=condition, duration_unit="round", duration_amount=4),
            LEAD,
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
        )
        for group in session.encounter.groups:
            group.distance_feet = 5000
        result, one, _ = assert_equals_short_commands(session, RUN, Wait(), 4)
        assert one.encounter.pursuit is not None
        assert [e.code for e in result.events if isinstance(e, PursuitEvent)] == ["encounter.pursuit.round"] * 4
        assert one.execute(RUN).accepted, "the players can go on"

    def test_a_pursuer_that_drops_out_doesnt_stop_the_escape(self):
        session = chased()
        for group in session.encounter.groups:
            for monster_id in group.monster_ids:
                grant_condition(session.combatant(monster_id), Condition.ASLEEP, "a-spell")
        result, one, _ = assert_equals_short_commands(session, RUN, Wait(), 1)
        assert one.encounter is None
        assert [e.code for e in result.events if isinstance(e, PursuitEvent)] == ["encounter.pursuit.escaped"]

    def test_a_listeners_commands_between_rounds_keep_the_rounds_apart_in_the_log(self):
        class Counts:
            key = "counts"

            def __init__(self, session):
                self.session = session

            def handle(self, events, state):
                for event in events:
                    if isinstance(event, PursuitEvent) and event.round == 10:
                        self.session.execute(SetFlag(key="winded", value=True))
                return [], state

        session = chased()
        party = party_to_document(build_party().members)
        session.register_listener(Counts(session))
        before = len(session.command_log)
        assert session.execute(RUN).accepted
        run = session.command_log[before:]
        assert run == [Wait()] * 9 + [SetFlag(key="winded", value=True)] + [Wait()] * 20
        replayed = replay_game(7, party, session.adventure, session.ruleset, session.command_log)
        assert replayed.streams.export_states() == session.streams.export_states()
        assert replayed.command_log == session.command_log and replayed.clock == session.clock

    @pytest.mark.parametrize("seeds", [range(start, start + 50) for start in range(0, 200, 50)], ids=str)
    def test_a_replay_with_triggers_firing_gives_the_same_events(self, seeds):
        fired = 0
        for seed in seeds:
            clock = TriggerSpec(
                id="clock",
                when=TimeElapsedPattern(turns=1, repeats=True),
                repeatable=True,
                consequences=(SetFlag(key="cold", value=True),),
            )
            session = flight(seed, 10 + seed % 50, triggers=(clock, TRIGGERS[2]))
            if session is None:
                continue
            before = len(session.command_log)
            assert session.execute(RUN).accepted
            fired += len({type(command) for command in session.command_log[before:]}) > 1
            assert_replays(session, seed)
        assert fired >= 10

    def test_it_is_refused_with_no_pursuit_running(self):
        session = in_dungeon()
        refused(session, RUN, "session.command.wrong_mode")
        spawn = SpawnMonsters(template_id="orc", count_fixed=3, distance_feet=60, stance=ReactionResult.HOSTILE)
        assert session.execute(spawn).accepted
        refused(session, RUN, "encounter.wait.no_pursuit")
        assert session.preview(Wait()) == ()

    def test_it_is_refused_in_front_of_a_calm_wandering_group_that_a_wait_lets_go(self):
        session = in_dungeon(wandering=6)
        assert session.execute(Rest(kind="night")).accepted
        assert session.encounter.kind == "wandering"
        session.encounter.stance = ReactionResult.INDIFFERENT.value
        refused(session, RUN, "encounter.wait.no_pursuit")
        assert session.execute(Wait()).accepted and session.encounter is None

    def test_a_round_of_the_chase_reports_only_the_pursuit(self):
        result = chased().execute(RUN)
        assert not [event for event in result.events if isinstance(event, EncounterRoundPassedEvent)]

    def test_a_replay_of_the_log_gives_the_same_game(self):
        party = party_to_document(build_party().members)
        session = chased()
        assert session.execute(RUN).accepted
        replayed = replay_game(7, party, session.adventure, session.ruleset, session.command_log)
        assert session_state(replayed) == session_state(session)


def with_coins(session: GameSession, **coins: Coins) -> GameSession:
    """Empty every purse, and give each named member of the stock party their coins."""
    ids = {"lead": LEAD, "thief": THIEF, "cleric": CLERIC, "mage": MAGE}
    for member in session.party.members:
        member.inventory.purse = type(member.inventory.purse)()
    for name, purse in coins.items():
        assert session.execute(GrantCoins(character_id=ids[name], coins=purse)).accepted
    return session


class TestAPurchase:
    def test_the_buyer_pays_first_and_then_the_others_in_marching_order(self):
        session = with_coins(in_town(), lead=Coins(gp=30), thief=Coins(gp=10, sp=5), cleric=Coins(gp=40))
        result = session.execute(PurchaseEquipment(character_id=THIEF, item_ids=("plate_mail",)))
        (event,) = result.events
        assert isinstance(event, ItemAcquiredEvent)
        assert (event.payers, event.payments_cp) == ((THIEF, LEAD, CLERIC), (1050, 3000, 1950))
        assert event.payments_gp == ()
        assert [member.inventory.purse.value_cp for member in session.party.members] == [0, 0, 2050, 0]
        assert f"{THIEF} 1050 cp" in format_message(event)

    def test_the_line_names_another_member_who_pays_it_all(self):
        session = with_coins(in_town(), lead=Coins(gp=30))
        event = session.execute(PurchaseEquipment(character_id=THIEF, item_ids=("sword",))).events[0]
        assert (event.payers, event.payments_gp) == ((LEAD,), (10,))
        assert format_message(event) == f"{THIEF} acquires a sword, paid by {LEAD} 10 gp."
        fee = HealingPurchasedEvent(
            character_id=THIEF, service="cure_light_wounds", cost_gp=25, payers=(LEAD,), payments_gp=(25,)
        )
        assert format_message(fee).endswith(f"for 25 gp, paid by {LEAD} 25 gp.")
        assert format_message(fee.model_copy(update={"payers": (THIEF,)})).endswith("for 25 gp.")

    def test_a_dead_members_purse_pays_as_for_a_temple_fee(self):
        session = with_coins(in_town(), lead=Coins(gp=30))
        kill(session.member(LEAD))
        assert session.execute(PurchaseEquipment(character_id=THIEF, item_ids=("sword",))).events[0].payers == (LEAD,)

    def test_a_buyer_who_can_pay_alone_pays_alone(self):
        session = with_coins(in_town(), lead=Coins(gp=30), thief=Coins(gp=30))
        command = PurchaseEquipment(character_id=THIEF, item_ids=("sword", "torch"))
        preview = session.preview_payment(command)
        assert (preview.payers, preview.payments_cp) == ((THIEF,), (1100,))
        event = session.execute(command).events[0]
        assert event.payments_cp == ()
        assert [member.inventory.purse.value_cp for member in session.party.members] == [3000, 1900, 0, 0]
        assert (event.payers, event.payments_gp) == ((), ())
        assert not {"payers", "payments_gp"} & event.model_dump().keys(), "the event 2.36.0 emitted"
        assert "paid by" not in format_message(event)

    def test_the_view_states_the_limit(self):
        session = with_coins(in_town(), lead=Coins(gp=9, sp=5), thief=Coins(sp=5))
        assert session.view(Visibility.PLAYER).town_healing_funds_gp == 10
        command = PurchaseEquipment(character_id=LEAD, item_ids=("sword",))
        before = session_state(session)
        preview = session.preview_payment(command)
        assert session_state(session) == before
        assert not preview.rejections
        assert (preview.payers, preview.payments_cp) == ((LEAD, THIEF), (950, 50))
        (event,) = session.execute(command).events
        assert (event.payers, event.payments_cp) == (preview.payers, preview.payments_cp)
        assert session.spendable_coin_cp == 0
        too_poor = session.preview_payment(command)
        assert too_poor.rejections == session.preview(command)
        assert not (too_poor.payers or too_poor.payments_cp or too_poor.item_ids)
        refused(session, command, "items.purchase.insufficient_funds")

    def test_a_companion_the_referee_controls_never_pays(self):
        session = with_coins(people_session(GUIDE))
        assert session.execute(JoinParty(character_ref="guide")).accepted
        guide = session.party.companions[0].member_id
        assert session.execute(GrantCoins(character_id=guide, coins=Coins(gp=500))).accepted
        buy = PurchaseEquipment(character_id=LEAD, item_ids=("sword",))
        refused(session, buy, "items.purchase.insufficient_funds")
        refused(session, buy.model_copy(update={"character_id": guide}), "items.purchase.insufficient_funds")
        assert session.execute(GrantCoins(character_id=MAGE, coins=Coins(gp=10))).accepted
        held = session.member(guide).inventory.purse.value_cp
        event = session.execute(buy.model_copy(update={"character_id": guide})).events[0]
        assert event.payers == (MAGE,) and session.member(guide).inventory.purse.value_cp == held

    @pytest.mark.parametrize("controller_id", [LEAD, None])
    def test_with_no_referee_every_companion_pays(self, controller_id):
        """No sheet is hidden at such a table, whether or not the companion's record names a controller."""
        companion = CompanionRecord(member_id=CLERIC, controller_id=controller_id)
        session = with_coins(companions_in_town(companions=[companion], ruleset=NO_REFEREE), cleric=Coins(gp=20))
        assert session.party.companions
        assert session.view(Visibility.PLAYER).town_healing_funds_gp == 20
        buy = PurchaseEquipment(character_id=LEAD, item_ids=("sword",))
        assert session.execute(buy).events[0].payers == (CLERIC,)
        assert session.execute(buy.model_copy(update={"character_id": CLERIC})).events[0].payers == ()
        assert session.member(CLERIC).inventory.purse.value_cp == 0

    def test_a_purchase_and_a_temple_fee_charge_the_same_purses(self):
        purses = dict(lead=Coins(gp=10, sp=3), thief=Coins(gp=9), cleric=Coins(gp=80, cp=7))
        shop, temple = with_coins(in_town(), **purses), with_coins(in_town(), **purses)
        deal_damage(temple.member(CLERIC), 2, source=DamageSource())
        bought = shop.execute(PurchaseEquipment(character_id=CLERIC, item_ids=("torch",) * 25)).events[0]
        healed = temple.execute(PurchaseHealing(character_id=CLERIC, service="cure_light_wounds")).events[0]
        assert (healed.payers, healed.payments_gp) == ((CLERIC,), (25,))
        assert (bought.payers, bought.payments_gp) == ((), ()), "the buyer paid alone"
        assert [m.inventory.purse for m in shop.party.members] == [m.inventory.purse for m in temple.party.members]

    def test_a_shared_purchase_and_a_shared_temple_fee_charge_the_same_purses(self):
        purses = dict(lead=Coins(gp=10, sp=3), thief=Coins(gp=9), cleric=Coins(gp=8, cp=7))
        shop, temple = with_coins(in_town(), **purses), with_coins(in_town(), **purses)
        deal_damage(temple.member(CLERIC), 2, source=DamageSource())
        bought = shop.execute(PurchaseEquipment(character_id=CLERIC, item_ids=("torch",) * 25)).events[0]
        command = PurchaseHealing(character_id=CLERIC, service="cure_light_wounds")
        preview = temple.preview_payment(command)
        healed = temple.execute(command).events[0]
        for payment in (preview, bought, healed):
            assert (payment.payers, payment.payments_cp) == ((CLERIC, LEAD, THIEF), (807, 1030, 663))
        assert bought.payments_gp == healed.payments_gp == ()


class TestWhatARestWillDo:
    @pytest.mark.parametrize("passed", [0, 61, 8630])
    def test_each_kind_ends_when_and_does_what_the_view_says(self, passed):
        session = in_dungeon(rations=112)
        hurt(session, 2)
        session.member(MAGE).current_hp = session.member(MAGE).max_hp
        assert session.execute(AdvanceTime(n=passed, unit="round")).accepted
        for rest in session.view(Visibility.PLAYER).rests:
            played = copy(session)
            result = played.execute(Rest(kind=rest.kind))
            assert played.clock.rounds == rest.ends_clock_rounds == session.clock.rounds + rest.rounds
            assert played.hour == rest.ends_hour
            meals = [e for e in result.events if e.code == "exploration.provisions.consumed" and e.kind == "food"]
            assert len(meals) == 4 * rest.feedings
            healed = tuple(e.target_id for e in result.events if e.code == "combat.healing.applied" and e.amount)
            assert healed == rest.heals == ((LEAD, THIEF, CLERIC) if rest.kind == "day" else ())
            assert rest.healing_dice == ("1d3" if rest.heals else None)
            assert (played.sleep_count > session.sleep_count) == rest.counts_as_sleep
            assert rest.can_be_interrupted

    @pytest.mark.parametrize("rested", [0, 2])
    def test_it_says_which_penalties_a_rest_lifts(self, rested):
        session = in_dungeon(rations=112)
        assert not any(r.clears_fatigue or r.clears_exhaustion for r in session.view(Visibility.PLAYER).rests)
        session.advance_turns(6)
        for member in session.party.members:
            session.ledger.attach(
                EXHAUSTED_DEFINITION,
                member.id,
                clock=session.clock,
                allocator=session.allocator,
                registry=session.registry(),
            )
            for effect in session.ledger.active_on(member.id, EXHAUSTED_KIND):
                effect.state["rest_turns"] = rested
        for rest in session.view(Visibility.PLAYER).rests:
            played = copy(session)
            played.execute(Rest(kind=rest.kind))
            assert rest.clears_fatigue and not played.ledger.active_on(LEAD, FATIGUE_KIND)
            assert rest.clears_exhaustion == (not played.ledger.active_on(LEAD, EXHAUSTED_KIND))

    def test_a_slowed_member_is_listed_only_on_the_day_they_heal(self):
        session = in_town()
        hurt(session, 4)
        session.ledger.attach(
            EffectDefinition(kind="curse", params={"healing_rest_days": 3}),
            LEAD,
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
        )
        listed = []
        for _ in range(3):
            day = session.view(Visibility.PLAYER).rests[-1]
            result = session.execute(Rest(kind="day"))
            healed = LEAD in [e.target_id for e in result.events if e.code == "combat.healing.applied"]
            assert (LEAD in day.heals) == healed
            listed.append(healed)
        assert listed == [False, False, True]

    def test_the_view_draws_nothing_and_changes_nothing(self):
        session = in_dungeon(rations=3, wandering=3)
        hurt(session)
        streams, before = session.streams.export_states(), save_game(session)
        assert len(session.view(Visibility.PLAYER).rests) == 3
        assert session.streams.export_states() == streams and save_game(session) == before

    def test_the_view_doesnt_say_how_likely_an_interruption_is(self):
        views = [in_dungeon(wandering=chance).view(Visibility.PLAYER).rests for chance in (0, 1, 6)]
        assert views[0] == views[1] == views[2]
        assert not any(rest.can_be_interrupted for rest in in_town().view(Visibility.PLAYER).rests)

    def test_it_is_empty_when_a_rest_would_be_refused(self):
        assert chased().view(Visibility.PLAYER).rests == ()

    def test_a_hurt_companion_the_referee_controls_isnt_listed(self):
        session = people_session(GUIDE)
        assert session.execute(JoinParty(character_ref="guide")).accepted
        hurt(session, 1)
        guide = session.party.companions[0].member_id
        assert guide not in session.view(Visibility.PLAYER).rests[-1].heals

    def test_with_no_referee_a_hurt_companion_is_listed(self):
        session = people_session(GUIDE, ruleset=NO_REFEREE)
        assert session.execute(JoinParty(character_ref="guide")).accepted
        hurt(session, 1)
        guide = session.party.companions[0].member_id
        assert guide in session.view(Visibility.PLAYER).rests[-1].heals

    def test_the_start_hour(self):
        adventure = build_adventure().model_copy(update={"start_hour": 21})
        session = GameSession.new(build_party(), adventure, seed=7)
        assert session.execute(AdvanceTime(n=30, unit="turn")).accepted
        view = session.view(Visibility.PLAYER)
        assert view.start_hour == 21
        assert view.hour == (view.start_hour + view.clock_rounds // 360) % 24 == 2


def at_the_den(stance: ReactionResult = ReactionResult.HOSTILE) -> GameSession:
    """The party at the way in to a corridor that leads to a den of zombies, which are slower than the party."""
    monsters = KeyedEncounter(monsters=(KeyedMonster(template_id="zombie", count_fixed=2),), stance=stance)
    session = GameSession.new(build_party(), build_den_adventure(monsters), seed=7)
    assert session.execute(EnterDungeon(dungeon_id="den")).accepted
    return session


class TestWhereAFlightEnds:
    def test_a_party_that_stepped_in_goes_back_to_the_cell_the_view_names(self):
        session = at_the_den()
        while session.mode is SessionMode.EXPLORING:
            stood_on = session.dungeon_state.location.position
            assert session.execute(MoveParty(direction=Direction.EAST)).accepted
        streams = session.streams.export_states()
        view = session.view(Visibility.PLAYER)
        assert view.encounter.evade_returns_to == stood_on == (5, 0)
        assert session.streams.export_states() == streams
        assert session.execute(Evade()).accepted
        assert session.encounter is None and session.dungeon_state.location.position == stood_on

    def test_a_party_that_came_by_the_stair_stays(self):
        session = at_the_den()
        assert session.execute(MoveParty(direction=Direction.EAST)).accepted
        assert session.execute(UseStairs()).accepted
        assert session.execute(UseStairs()).accepted
        assert session.view(Visibility.PLAYER).encounter.evade_returns_to is None
        stood_on = session.dungeon_state.location.position
        assert session.execute(Evade()).accepted
        assert session.dungeon_state.location.position == stood_on

    def test_a_spawned_and_a_wandering_encounter_move_nobody(self):
        assert chased().view(Visibility.PLAYER).encounter.evade_returns_to is None
        session = in_dungeon(wandering=6)
        assert session.execute(Rest(kind="night")).accepted
        assert session.encounter.kind == "wandering"
        assert session.view(Visibility.PLAYER).encounter.evade_returns_to is None

    def test_an_encounter_the_party_approached_moves_nobody(self):
        game = in_the_den(den(goblins(ReactionResult.INDIFFERENT)))
        assert game.view(Visibility.PLAYER).encounter.evade_returns_to is not None, "the party stepped in"
        assert game.execute(PartWays()).accepted
        assert game.execute(Approach()).accepted
        assert game.view(Visibility.PLAYER).encounter.evade_returns_to is None
        stood_on = game.dungeon_state.location.position
        assert game.execute(Evade()).accepted
        assert game.encounter is None and game.dungeon_state.location.position == stood_on

    def test_a_flight_through_a_door_isnt_what_the_field_is_about(self):
        session = at_the_den()
        while session.mode is SessionMode.EXPLORING:
            assert session.execute(MoveParty(direction=Direction.EAST)).accepted
        session.encounter.fled_through = Direction.WEST
        assert session.view(Visibility.PLAYER).encounter.evade_returns_to is None


class TestWhoTheSessionPlays:
    @ordering
    def test_a_confused_member_who_fails_the_save_is_listed_for_the_round(self, ruleset):
        session, _ = saved_battle(ruleset, FIGHTER, False, hold=True)
        before = session.streams.export_states()
        assert session.view(Visibility.PLAYER).encounter.tactical.session_played == (FIGHTER,)
        assert session.streams.export_states() == before
        finish_round(session)
        assert session.view(Visibility.PLAYER).encounter.tactical.session_played == ()

    @ordering
    def test_a_member_who_makes_the_save_is_not_listed(self, ruleset):
        session, _ = saved_battle(ruleset, FIGHTER, True, hold=True)
        assert session.view(Visibility.PLAYER).encounter.tactical.session_played == ()

    def test_a_member_stays_listed_after_the_session_takes_their_turn(self):
        # Side initiative plays the confused members after the others, so the list is read before each remaining turn.
        session = battle(INDIVIDUAL, hold=True)
        confuse(session, FIGHTER)
        events = open_round(session)
        while "tactical.turn.ended" not in [e.code for e in events if getattr(e, "combatant_id", None) == FIGHTER]:
            tactical = session.view(Visibility.PLAYER).encounter.tactical
            assert tactical.session_played == (FIGHTER,) and FIGHTER not in tactical.acting
            events.extend(session.execute(EndTacticalTurn(character_id=tactical.acting[0])).events)
        tactical = session.view(Visibility.PLAYER).encounter.tactical
        assert tactical.session_played == ((FIGHTER,) if tactical.round_open else ())


class TestTheCommandKinds:
    def test_a_player_may_not_send_the_ending_of_a_rest(self):
        ending = ConcludeRest(reason="completed", days=2, days_asked=2, rounds_total=2 * DAY)
        permission = in_town().command_permission(ending)
        assert not permission.allowed and permission.members == ()
        assert [rejection.code for rejection in permission.rejections] == ["session.command.referee_only"]
        assert (ConcludeRest.command_kind, ConcludeRest.command_order) == (CommandKind.REFEREE, None)
        assert ConcludeRest.command_order_fields == ()

    @pytest.mark.parametrize("command", [FORTNIGHT, RUN], ids=["rest", "wait"])
    def test_a_long_command_is_the_partys(self, command):
        assert (command.command_kind, command.command_order) == (CommandKind.PLAY, CommandOrder.PARTY)
        permission = in_town().command_permission(command)
        assert (permission.allowed, permission.members) == (True, ())


class TestTheSerializedDefaults:
    def test_short_commands_serialize_as_they_did(self):
        assert "days" not in Rest(kind="day").model_dump()
        assert Rest(kind="day", days=3).model_dump()["days"] == 3
        assert "until_pursuit_ends" not in Wait().model_dump()
        assert Wait(until_pursuit_ends=True).model_dump()["until_pursuit_ends"] is True

    def test_the_schemas_still_describe_the_fields(self):
        assert "days" in Rest.model_json_schema(mode="serialization")["properties"]
        assert "until_pursuit_ends" in Wait.model_json_schema(mode="serialization")["properties"]
        assert "payers" in ItemAcquiredEvent.model_json_schema(mode="serialization")["properties"]

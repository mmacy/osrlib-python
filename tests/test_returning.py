"""A party goes back to an adventure it left: the start with its state, `returning` mode, and `ResumeAdventure`."""

import json

import pytest

from crawl_fixtures import build_party
from osrlib.core.clock import ROUNDS_PER_DAY, ROUNDS_PER_TURN
from osrlib.core.effects import EffectDefinition, regeneration_definition
from osrlib.core.events import Visibility
from osrlib.core.items import ItemInstance
from osrlib.crawl.adventure import Adventure
from osrlib.crawl.commands import (
    ALL_COMMAND_CLASSES,
    AdvanceTime,
    CompleteQuest,
    DropItems,
    EndEncounter,
    GrantItem,
    IncrementFlag,
    LeaveAdventure,
    MoveParty,
    OpenDoor,
    RemoveItem,
    RemoveMember,
    ResumeAdventure,
    SessionMode,
    SetDoorState,
    SetFlag,
    SpawnMonsters,
    TakeTreasure,
    TravelToTown,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import GameSession
from osrlib.crawl.states import Handoff
from osrlib.crawl.triggers import TimeElapsedPattern, TriggerSpec
from osrlib.errors import ContentValidationError, StartRefused
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_session, save_game, session_state
from test_commands import sample_command
from test_hand_off import IN_THE_VAULT, LEAD, SECOND, adventure, codes, hand_over, play

DAY = ROUNDS_PER_DAY


def away(handed: Handoff, *commands) -> Handoff:
    """Play the tomb with the party another adventure handed off, and hand it off again."""
    tomb = GameSession.new(handed.party_state, adventure("The tomb"), seed=9, setting_state=handed.setting_state)
    play(tomb, *commands)
    return hand_over(tomb)


def come_back(left: Handoff, latest: Handoff, played: Adventure | None = None) -> GameSession:
    """Return the party of the latest hand-off to the adventure it left in `left`."""
    return GameSession.new(
        latest.party_state,
        played or adventure(),
        seed=5,
        setting_state=latest.setting_state,
        adventure_state=left.adventure_state,
    )


def copied(game: GameSession) -> dict:
    """The save as a file would give it back."""
    return json.loads(json.dumps(save_game(game)))


class TestTheRoundTrip:
    def test_the_adventure_is_as_the_party_left_it_and_the_days_away_have_passed_there(self):
        barrow = GameSession.new(build_party(), adventure("The barrow"), seed=1)
        play(barrow, GrantItem(character_id=LEAD, item_id="yew-bow"))
        first = hand_over(barrow)
        mines = GameSession.new(first.party_state, adventure(), seed=3, setting_state=first.setting_state)
        play(
            mines,
            IN_THE_VAULT,
            GrantItem(character_id=LEAD, item_id="silver-key"),
            DropItems(character_id=LEAD, item_ids=("@the-barrow/yew-bow",)),
            SpawnMonsters(template_id="troll", count_fixed=1, distance_feet=60),
            EndEncounter(outcome="departed"),
            SetDoorState(dungeon_id="vault", level_number=1, x=1, y=0, direction="west", held_turns=6),
        )
        (troll,) = mines.monsters.values()
        troll.current_hp = 1
        regeneration = regeneration_definition(troll.template.ability("regeneration").params)
        curse = EffectDefinition(kind="curse", duration_unit="day", duration_amount=30)
        light = EffectDefinition(kind="light", duration_unit="day", duration_amount=1)
        effects = [
            mines.ledger.attach(
                definition, target, clock=mines.clock, allocator=mines.allocator, registry=mines.registry()
            )[0]
            for definition, target in ((regeneration, troll.id), (curse, troll.id), (light, "cell:vault:1:0,0"))
        ]
        mines.player_effect_ids = {effects[1].effect_id: mines.allocator.allocate("player-effect")}
        play(mines, TravelToTown())
        left = hand_over(mines)
        latest = away(left, GrantItem(character_id=SECOND, item_id="silver-key"), AdvanceTime(n=3, unit="day"))
        before = [handed.model_dump() for handed in (latest, left)]

        back = come_back(left, latest)
        assert back.mode is SessionMode.RETURNING and back.clock.rounds == latest.party_state.clock.rounds
        assert [item.template.id for item in back.member(LEAD).inventory.items][-1] == "silver-key"
        assert [item.template.id for item in back.member(SECOND).inventory.items][-1] == "@the-tomb/silver-key"
        assert list(back.party_state.needed) == ["the-barrow", "the-tomb"], "the mines' own check covers the mines now"
        assert [handed.model_dump() for handed in (latest, left)] == before, "the start works on copies"

        events = play(back, ResumeAdventure())
        assert format_message(events[0]) == "The party returns to the adventure after 3 day(s) away."
        order = [event.code for event in events]
        settled = ["effects.effect.expired", "exploration.light.expired", "exploration.door.hold_ended"]
        assert [code for code in order if code in settled] == settled
        assert order[-2:] == ["session.time.dusk", "session.time.dawn"]
        (troll,) = back.monsters.values()
        assert troll.current_hp == troll.max_hp
        assert [effect.effect_id for effect in back.ledger.effects] == [effect.effect_id for effect in effects[:2]]
        assert back.ledger.effects[1].expires_round == effects[1].expires_round
        assert back.player_effect_ids == mines.player_effect_ids
        state = back.adventure_state
        assert (state.left_round, state.parked_effects, state.parked_player_effect_ids) == (None, [], {})
        assert back.mode is SessionMode.TOWN
        assert codes(back.execute(ResumeAdventure()).rejections) == ["session.command.wrong_mode"]

        play(
            back,
            IN_THE_VAULT,
            TakeTreasure(feature_id="pile", recipient_id=LEAD),
            OpenDoor(direction=Direction.EAST),
            MoveParty(direction=Direction.EAST),
            OpenDoor(direction=Direction.EAST),
        )
        assert back.member(LEAD).inventory.items[-1].template.id == "@the-barrow/yew-bow"
        saved = copied(back)
        assert session_state(load_game(saved)) == session_state(back)
        assert session_state(replay_session(saved)) == session_state(back)

    def test_going_out_and_coming_back_gives_the_same_state(self):
        mines = GameSession.new(build_party(), adventure(), seed=3)
        play(mines, *(GrantItem(character_id=LEAD, item_id=item) for item in ("yew-bow", "silver-key")))
        left = hand_over(mines)
        back = come_back(left, left)
        play(back, ResumeAdventure())
        for block in ("party_state", "setting_state", "adventure_state"):
            assert getattr(back, block) == getattr(mines, block)
        assert hand_over(back) == left
        # Another name would strand what the party left elsewhere under this one.
        assert codes(back.check_hand_off("lost-mines")) == ["session.hand_off.key_fixed"]

    def test_gear_a_plain_party_brought_keeps_its_ammunition(self):
        party = build_party()
        bow, arrows = adventure().items[:2]
        party.members[0].inventory.items.extend(
            [ItemInstance(template=bow, quantity=1), ItemInstance(template=arrows, quantity=1)]
        )
        plain = adventure().model_copy(update={"items": adventure().items[2:]})
        left = hand_over(GameSession.new(party, plain, seed=3))
        back = come_back(left, away(left, RemoveItem(character_id=LEAD, item_id="@the-mines/yew-arrows")), plain)
        play(back, ResumeAdventure())
        assert [item.id for item in back.adventure_state.items] == ["yew-arrows", "yew-bow"]
        again = hand_over(back)
        assert [item.id for item in again.party_state.items] == ["@the-mines/yew-arrows", "@the-mines/yew-bow"]


class TestMissedMarks:
    def test_a_one_time_and_a_repeating_trigger_on_one_period_each_fire_once(self):
        def every(turns: int, name: str, **fields) -> TriggerSpec:
            pattern = TimeElapsedPattern(turns=turns, **fields)
            return TriggerSpec(id=name, when=pattern, repeatable=True, consequences=(IncrementFlag(key=name),))

        triggers = (
            every(12, "once"),
            every(12, "each", repeats=True),
            every(6, "early"),
            every(6, "since", since_flag="bell"),
        )
        played = adventure().model_copy(update={"triggers": triggers})
        mines = GameSession.new(build_party(), played, seed=3)
        mines.register_listener(Interpreter(mines))
        play(mines, AdvanceTime(n=8, unit="turn"), SetFlag(key="bell", value=True))
        assert mines.flags == {"early": 1, "bell": True}
        left = hand_over(mines)
        # Eight turns had passed, so 32 more put the third of the 12-turn marks in the absence.
        back = come_back(left, away(left, AdvanceTime(n=32, unit="turn")), played)
        back.register_listener(Interpreter(back))
        marks = [event for event in play(back, ResumeAdventure()) if event.code == "session.time.elapsed"]
        assert [(e.rounds_total // ROUNDS_PER_TURN, e.occurrence, e.missed_for, e.since_flag) for e in marks] == [
            (12, 1, "once", None),
            (14, 1, "once", "bell"),
            (36, 3, "repeating", None),
        ]
        assert back.flags == {"early": 1, "bell": True, "since": 1, "once": 1, "each": 1}
        play(back, AdvanceTime(n=8, unit="turn"))
        assert (back.flags["once"], back.flags["each"]) == (1, 2)

        saved = copied(back)
        replayed = session_state(replay_session(saved))
        assert replayed == session_state(back)

    def test_a_long_absence_reports_the_latest_dusk_and_dawn_only(self):
        left = hand_over(GameSession.new(build_party(), adventure(), seed=3))
        back = come_back(left, away(left, AdvanceTime(n=28, unit="day"), AdvanceTime(n=28, unit="day")))
        moments = [event for event in play(back, ResumeAdventure()) if event.code.startswith("session.time.")]
        now = back.clock.rounds
        assert [event.moment for event in moments] == ["dusk", "dawn"]
        assert all(now - DAY < event.rounds_total <= now for event in moments)


class TestReturningMode:
    def test_only_resume_adventure_is_accepted_and_the_views_and_saves_work(self):
        left = hand_over(GameSession.new(build_party(), adventure(), seed=3))
        back = come_back(left, left)
        before = session_state(back)
        for command_class in ALL_COMMAND_CLASSES:
            if command_class is not ResumeAdventure:
                assert command_class.allowed_modes_under(back.ruleset).isdisjoint({SessionMode.RETURNING})
                result = back.execute(sample_command(command_class))
                assert codes(result.rejections) == ["session.command.wrong_mode"], command_class.__name__
        for visibility in Visibility:
            assert back.view(visibility).mode == "returning"
        assert session_state(back) == before
        assert codes(back.check_hand_off()) == ["session.hand_off.still_playing"]
        loaded = load_game(copied(back))
        assert session_state(loaded) == before
        play(loaded, ResumeAdventure())
        play(back, ResumeAdventure())
        assert session_state(loaded) == session_state(back)

    @pytest.mark.parametrize(
        ("mode", "left_round"), [("town", 0), ("returning", None)], ids=["town with a round", "returning without one"]
    )
    def test_a_save_whose_mode_and_left_round_disagree_is_refused(self, mode, left_round):
        saved = save_game(GameSession.new(build_party(), adventure(), seed=3))
        saved["payload"]["run"]["mode"] = mode
        saved["payload"]["adventure_state"]["left_round"] = left_round
        with pytest.raises(ContentValidationError, match="left_round"):
            load_game(saved)


class TestPlayingOn:
    def test_an_adventure_that_was_won_can_be_visited_but_not_won_again(self):
        mines = GameSession.new(build_party(), adventure(), seed=3)
        play(mines, IN_THE_VAULT, CompleteQuest(quest_id="last"))
        left = mines.hand_off()
        back = come_back(left, left)
        play(back, ResumeAdventure(), IN_THE_VAULT, TakeTreasure(feature_id="shrine"), TravelToTown())
        assert back.mode is SessionMode.TOWN and back.adventure_state.won_round == mines.adventure_state.won_round
        play(back, LeaveAdventure())
        assert back.mode is SessionMode.LEFT
        assert back.hand_off().party_state.needed == {}

    def test_what_the_adventure_needs_is_its_own_check_again_until_the_party_leaves(self):
        mines = GameSession.new(build_party(), adventure(), seed=3)
        play(mines, IN_THE_VAULT, TakeTreasure(feature_id="shrine", recipient_id=LEAD), TravelToTown())
        left = hand_over(mines)
        assert left.party_state.needed == {"the-mines": ["@the-mines/idol", "@the-mines/silver-key"]}
        back = come_back(left, left)
        play(back, ResumeAdventure())
        assert back.party_state.needed == {}
        assert codes(back.execute(RemoveMember(character_id=LEAD)).rejections) == ["party.remove.carries_quest_item"]
        assert hand_over(back).party_state.needed == left.party_state.needed


class TestRefusals:
    """`check_new` is empty exactly when `new` accepts, and `new` raises the rejections it returns."""

    @staticmethod
    def refused(party, played: Adventure, state) -> list[str]:
        rejections = GameSession.check_new(party, played, seed=9, adventure_state=state)
        with pytest.raises(StartRefused) as raised:
            GameSession.new(party, played, seed=9, adventure_state=state)
        assert raised.value.rejections == rejections and str(raised.value)
        return codes(rejections)

    def test_a_state_that_fits_no_save_or_that_no_hand_off_made(self):
        mines = GameSession.new(build_party(), adventure(), seed=3)
        left = hand_over(mines)
        party, state = left.party_state, left.adventure_state
        assert GameSession.check_new(party, adventure(), seed=9, adventure_state=state) == ()
        assert self.refused(party, adventure(), mines.adventure_state) == ["session.start.adventure_state_invalid"]
        state.flag_rounds = {"bell": 0}
        assert self.refused(party, adventure(), state) == ["session.start.adventure_state_invalid"]

    def test_a_state_of_another_adventure(self):
        mines = GameSession.new(build_party(), adventure(), seed=3)
        play(mines, IN_THE_VAULT, TravelToTown())
        left = hand_over(mines)
        vault = adventure().dungeons[0]
        elsewhere = adventure().model_copy(
            update={
                "town": adventure().town.model_copy(update={"travel_turns": {"crypt": 0}}),
                "dungeons": (vault.model_copy(update={"id": "crypt"}),),
            }
        )
        for other in (elsewhere, adventure().model_copy(update={"quests": ()})):
            assert self.refused(left.party_state, other, left.adventure_state) == ["session.start.wrong_adventure"]

    def test_a_party_that_was_never_there_or_has_not_got_there_yet(self):
        mines = GameSession.new(build_party(), adventure(), seed=3)
        early = mines.party_state.model_copy(deep=True)
        light = EffectDefinition(kind="light")
        lit, _ = mines.ledger.attach(
            light, "cell:vault:1:0,0", clock=mines.clock, allocator=mines.allocator, registry=mines.registry()
        )
        state = hand_over(mines).adventure_state
        # A plain party, a party that has yet to give out the light's id, and one that has another effect with it.
        assert self.refused(build_party(), adventure(), state) == ["session.start.wrong_party"]
        assert self.refused(early, adventure(), state) == ["session.start.wrong_party"]
        early.ledger.attach(
            light, LEAD, clock=early.clock, allocator=early.allocator, registry={LEAD: mines.member(LEAD)}
        )
        assert early.ledger.effects[0].effect_id == lit.effect_id
        assert self.refused(early, adventure(), state) == ["session.start.wrong_party"]
        play(mines_later := GameSession.new(build_party(), adventure(), seed=3), AdvanceTime(n=1, unit="round"))
        later = hand_over(mines_later).adventure_state
        early.ledger.effects.clear()
        assert self.refused(early, adventure(), later) == ["session.start.wrong_party"]

    def test_effects_that_would_tick_without_end_are_refused(self):
        mines = GameSession.new(build_party(), adventure(), seed=3)
        play(
            mines,
            IN_THE_VAULT,
            SpawnMonsters(template_id="ogre", count_fixed=1, distance_feet=60),
            EndEncounter(outcome="departed"),
            TravelToTown(),
        )
        charm = EffectDefinition(kind="charm_person", tick="charm_resave")
        (ogre,) = mines.monsters
        mines.ledger.attach(charm, ogre, clock=mines.clock, allocator=mines.allocator, registry=mines.registry())
        left = hand_over(mines)
        left.party_state.clock.rounds += 10**12 * DAY
        left.party_state.provisions_day = left.party_state.clock.days
        assert self.refused(left.party_state, adventure(), left.adventure_state) == ["session.start.wrong_party"]

    def test_a_key_that_is_not_the_states_is_a_value_error_from_both(self):
        left = hand_over(GameSession.new(build_party(), adventure(), seed=3))
        for start in (GameSession.new, GameSession.check_new):
            with pytest.raises(ValueError, match="adventure_state has the key 'the-mines'"):
                start(left.party_state, adventure(), seed=9, key="mines", adventure_state=left.adventure_state)

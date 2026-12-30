"""A party goes back to an adventure it left: the start with its state, `returning` mode, and `ResumeAdventure`."""

import json
import tracemalloc

import pytest

from crawl_fixtures import build_party
from osrlib.core.clock import ROUNDS_PER_DAY, ROUNDS_PER_TURN
from osrlib.core.effects import (
    ActiveEffect,
    Condition,
    EffectDefinition,
    ModifierSpec,
    has_condition,
    regeneration_definition,
)
from osrlib.core.events import Visibility
from osrlib.core.items import ItemInstance
from osrlib.crawl.adventure import Adventure
from osrlib.crawl.commands import (
    ALL_COMMAND_CLASSES,
    AdvanceTime,
    BattleDeclaration,
    CompleteQuest,
    DropItems,
    EndEncounter,
    EngageBattle,
    EquipItem,
    GrantItem,
    IncrementFlag,
    LeaveAdventure,
    MoveParty,
    OpenDoor,
    RemoveItem,
    RemoveMember,
    ResolveBattleRound,
    ResumeAdventure,
    SessionMode,
    SetDoorState,
    SetFlag,
    SpawnMonsters,
    TakeTreasure,
    TravelToTown,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.events import player_copy
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import GameSession
from osrlib.crawl.states import Handoff
from osrlib.crawl.triggers import TimeElapsedPattern, TriggerSpec
from osrlib.errors import ContentValidationError, StartRefused
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_session, save_game, session_state
from test_commands import sample_command
from test_hand_off import IN_THE_VAULT, LEAD, SECOND, adventure, codes, hand_over, play
from test_weapon_default_and_device_recheck import declarations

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


def attach(game: GameSession, definition: EffectDefinition, target: str) -> ActiveEffect:
    """Put an effect on a creature or a place, as the referee of a game might through the ledger."""
    effect, _ = game.ledger.attach(
        definition, target, clock=game.clock, allocator=game.allocator, registry=game.registry()
    )
    assert effect is not None
    return effect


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
            attach(mines, definition, target)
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
        play(back, EquipItem(character_id=LEAD, item_id="yew-bow"), IN_THE_VAULT)
        play(back, SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=20), EngageBattle())
        shot = BattleDeclaration(
            character_id=LEAD, action="attack", weapon_id="yew-bow", target_group_id=back.encounter.groups[0].id
        )
        fired = back.execute(ResolveBattleRound(declarations=declarations(back, shot)))
        assert codes(fired.rejections) == ["battle.declaration.no_ammunition"]
        play(back, EndEncounter(outcome="departed"), TravelToTown())
        again = hand_over(back)
        assert [item.id for item in again.party_state.items] == ["@the-mines/yew-arrows", "@the-mines/yew-bow"]


class TestTheTimeAway:
    """Settling an absence follows the rules of time in play, at a cost that depends on the effects and not the days."""

    def test_the_days_away_do_to_a_creature_what_the_same_days_in_play_would(self):
        mines = GameSession.new(build_party(), adventure(), seed=3)
        ogre, troll = (mines.spawn(name, 1)[0] for name in ("ogre", "troll"))
        troll.current_hp = 1
        for target, fields in (
            (ogre.id, {"kind": "stone", "condition": "petrified", "duration_unit": "turn", "duration_amount": 2}),
            (ogre.id, {"kind": "curse", "condition": "afraid", "duration_unit": "turn", "duration_amount": 142}),
            (ogre.id, {"kind": "charm", "condition": "charmed", "tick": "charm_resave", "tick_interval_rounds": 60}),
            (troll.id, {"kind": "regeneration", "tick": "regeneration", "params": {"per_round": 3}}),
            (troll.id, {"kind": "oil", "expiry": "death", "duration_unit": "round", "duration_amount": 5}),
        ):
            attach(mines, EffectDefinition(**fields), target)
        left = hand_over(mines)
        stayed, returned = come_back(left, left), come_back(left, away(left, AdvanceTime(n=1, unit="day")))
        play(stayed, ResumeAdventure(), AdvanceTime(n=1, unit="day"))
        play(returned, ResumeAdventure())
        assert returned.monsters == stayed.monsters and returned.ledger == stayed.ledger
        # The charm broke, the curse waited for the stone to end, and the troll had healed before it died.
        assert [effect.definition.kind for effect in returned.ledger.effects] == ["regeneration"]
        assert has_condition(returned.monsters[troll.id], Condition.DEAD)

    def test_a_hundred_years_with_hundreds_of_effects_take_little_memory(self):
        mines = GameSession.new(build_party(), adventure(), seed=3)
        web = EffectDefinition(kind="web", duration_unit="day", duration_amount=1)
        charm = EffectDefinition(kind="charm_monster", tick="charm_resave", tick_interval_rounds=7 * DAY)
        for _ in range(300):
            attach(mines, web, "cell:vault:1:0,0")
        for ogre in mines.spawn("ogre", 47):
            attach(mines, charm, ogre.id)
        left = hand_over(mines)
        left.party_state.clock.rounds += 36_500 * DAY
        left.party_state.provisions_day = left.party_state.clock.days
        back = come_back(left, left)
        tracemalloc.start()
        try:
            play(back, ResumeAdventure())
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert back.ledger.effects == [], "every web ended, and every charm broke"
        assert peak < 10_000_000

    def test_ticks_that_change_nothing_are_passed_over_for_any_number_of_days(self):
        mines = GameSession.new(build_party(), adventure(), seed=3)
        numb, giant, thrall = mines.spawn("ogre", 3)
        numb.current_hp = giant.current_hp = 1
        giant.max_hp = 10**12
        attach(mines, regeneration_definition({"per_round": 0}), numb.id)
        attach(mines, regeneration_definition({"per_round": 1}), giant.id)
        hopeless = (ModifierSpec(kind="save_bonus", value=-20),)
        attach(mines, EffectDefinition(kind="charm_person", tick="charm_resave", modifiers=hopeless), thrall.id)
        left = hand_over(mines)
        left.party_state.clock.rounds += 10**12 * DAY
        left.party_state.provisions_day = left.party_state.clock.days
        back = load_game(copied(come_back(left, left)))
        events = play(back, ResumeAdventure())
        assert codes(events)[1:3] == ["combat.healing.applied", "combat.state.hit_points"]
        assert [event.target_id for event in events if event.code == "combat.healing.applied"] == [giant.id]
        assert [back.monsters[ogre.id].current_hp for ogre in (numb, giant)] == [1, 10**12]
        assert len(back.ledger.effects) == 3 and len(events) == 5

    def test_the_players_learn_nothing_of_what_happened_there(self):
        """A creature, a door, and a cell that changed while nobody was there, against the same game without effects."""

        def back(*, eventful: bool) -> tuple[list, object]:
            mines = GameSession.new(build_party(), adventure(), seed=3)
            shapeless = mines.effective_monsters.get("ogre").model_copy(update={"appears_as": "goblin"})
            (ogre,) = mines.spawn("ogre", 1)
            ogre.template = shapeless
            if eventful:
                day = {"duration_unit": "day", "duration_amount": 1}
                attach(mines, EffectDefinition(kind="invisibility", condition="invisible", **day), ogre.id)
                attach(mines, EffectDefinition(kind="poison", expiry="death", **day), ogre.id)
                attach(mines, EffectDefinition(kind="light", **day), "cell:vault:1:0,0")
            play(mines, SetDoorState(dungeon_id="vault", level_number=1, x=1, y=0, direction="west", held_turns=6))
            (door,) = mines.dungeon_state.doors.values()
            door.known_held = eventful
            left = hand_over(mines)
            game = come_back(left, away(left, AdvanceTime(n=2, unit="day")))
            events = play(game, ResumeAdventure())
            assert has_condition(game.monsters[ogre.id], Condition.DEAD) == eventful
            assert "exploration.door.hold_ended" in codes(events)
            return [copy for event in events if (copy := player_copy(event)) is not None], game.view(Visibility.PLAYER)

        shown, view = back(eventful=True)
        assert codes(shown) == ["session.adventure.resumed"]
        assert (shown, view) == back(eventful=False)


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
        assert back.view(Visibility.REFEREE).winning_quests == ()
        assert session_state(back) == before
        assert codes(back.check_hand_off()) == ["session.hand_off.still_playing"]
        loaded = load_game(copied(back))
        assert session_state(loaded) == before
        play(loaded, ResumeAdventure())
        play(back, ResumeAdventure())
        assert back.view(Visibility.REFEREE).winning_quests == ("last",)
        assert session_state(loaded) == session_state(back)

    def test_the_clock_stands_still_until_the_party_resumes(self):
        left = hand_over(GameSession.new(build_party(), adventure(), seed=3))
        back = come_back(left, left)
        before = session_state(back)
        for advance in (back.advance_rounds, back.advance_turns):
            with pytest.raises(ValueError, match="hasn't resumed the adventure"):
                advance(1)
        assert session_state(back) == before
        play(back, ResumeAdventure())
        back.advance_rounds(1)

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
        level = vault.levels[0]
        edges = {ref: edge for ref, edge in level.edges.items() if ref != "2,0:west"}
        open_vault = vault.model_copy(update={"levels": (level.model_copy(update={"edges": edges}),)})
        elsewhere = adventure().model_copy(
            update={
                "town": adventure().town.model_copy(update={"travel_turns": {"crypt": 0}}),
                "dungeons": (vault.model_copy(update={"id": "crypt"}),),
            }
        )
        for other in (elsewhere, adventure().model_copy(update={"quests": ()})):
            assert self.refused(left.party_state, other, left.adventure_state) == ["session.start.wrong_adventure"]
        # The tomb needs its silver key, and a cave without the locked door doesn't, so the tomb's key isn't the cave's.
        tomb = away(left)
        cave = adventure().model_copy(update={"dungeons": (open_vault,)})
        caves = hand_over(GameSession.new(build_party(), cave, seed=3)).adventure_state
        caves.key = tomb.adventure_state.key
        assert self.refused(tomb.party_state, cave, caves) == ["session.start.wrong_adventure"]

    def test_a_party_that_was_never_there_or_has_not_got_there_yet(self):
        mines = GameSession.new(build_party(), adventure(), seed=3)
        early = mines.party_state.model_copy(deep=True)
        light = EffectDefinition(kind="light")
        lit = attach(mines, light, "cell:vault:1:0,0")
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

    def test_a_parked_effect_on_a_member_is_refused_by_the_start_and_by_a_load(self):
        mines = GameSession.new(build_party(), adventure(), seed=3)
        attach(mines, EffectDefinition(kind="curse"), mines.spawn("ogre", 1)[0].id)
        left = hand_over(mines)
        saved = copied(come_back(left, left))
        left.adventure_state.parked_effects[0].target_ref = LEAD
        assert self.refused(left.party_state, adventure(), left.adventure_state) == ["session.start.wrong_party"]
        saved["payload"]["adventure_state"]["parked_effects"][0]["target_ref"] = LEAD
        with pytest.raises(ContentValidationError, match="on members of the party"):
            load_game(saved)

    def test_more_effects_on_creatures_than_play_leaves_are_refused(self):
        mines = GameSession.new(build_party(), adventure(), seed=3)
        curse = attach(mines, EffectDefinition(kind="curse"), mines.spawn("ogre", 1)[0].id)
        left = hand_over(mines)
        left.adventure_state.parked_effects = [curse] * 1_001
        assert self.refused(left.party_state, adventure(), left.adventure_state) == [
            "session.start.adventure_state_invalid"
        ]

    def test_a_key_that_is_not_the_states_is_a_value_error_from_both(self):
        left = hand_over(GameSession.new(build_party(), adventure(), seed=3))
        for start in (GameSession.new, GameSession.check_new):
            with pytest.raises(ValueError, match="adventure_state has the key 'the-mines'"):
                start(left.party_state, adventure(), seed=9, key="mines", adventure_state=left.adventure_state)

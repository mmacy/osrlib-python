"""Calm groups: the party parts from them, they stay calm, and it goes up to them again (issues #898 and #918).

The contract these tests pin:

- `PartWays` ends an encounter with an indifferent or friendly group as `departed`, and takes one round. A `Wait` lets
  a calm wandering group go the same way. Any other `Wait` tells the players the round passed, with the stance.
- A keyed group remembers the stance its encounter ended with. A calm one opens no encounter when the party walks in,
  the player view lists it, and `Approach` opens the encounter at that stance, with no surprise and no reaction roll.
- A parley moves the stance one step toward the row it rolls and never takes it below `uncertain`. A fixed stance
  answers with the stance it keeps. A battle, or an attack outside one, leaves the survivors hostile.
- `UseFeature` works in front of calm creatures, and a `keyed_group` condition reads whether an area's group is calm,
  present, or gone.
- A keyed encounter's `description` reaches the players through the event, the encounter's view, and the area's view.
- A refused command draws nothing and changes nothing.

The den is the corridor and three-cell room of `build_den_adventure`, walked into from (5, 0).
"""

import json
from dataclasses import dataclass

import pytest
from pydantic import ValidationError

from crawl_fixtures import DEN_REF, build_den_adventure, build_party
from osrlib.core.character import party_to_document
from osrlib.core.effects import Condition, EffectDefinition, EffectsLedger, has_condition, kill
from osrlib.core.events import Visibility
from osrlib.core.items import CoinPurse, Coins, MagicItemInstance
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import MonsterEncounterEntry, ReactionResult
from osrlib.crawl.adventure import validate_adventure
from osrlib.crawl.commands import (
    AdvanceTime,
    Approach,
    BattleDeclaration,
    EndEncounter,
    EngageBattle,
    EnterDungeon,
    Evade,
    GrantCoins,
    GrantItem,
    LightSource,
    MoveParty,
    Parley,
    PartWays,
    ResolveArea,
    ResolveBattleRound,
    SessionMode,
    SetFlag,
    SpawnMonsters,
    TakeTreasure,
    TimeUnit,
    UseFeature,
    UseItem,
    Wait,
)
from osrlib.crawl.dungeon import (
    DescriptionVariant,
    Direction,
    FeatureSpec,
    FeatureUseSpec,
    KeyedEncounter,
    KeyedGroupState,
    KeyedMonster,
    PriceItemSpec,
    PriceSpec,
    WanderingRow,
    WanderingTable,
)
from osrlib.crawl.encounter import _parleyed_stance
from osrlib.crawl.events import EncounterRoundPassedEvent, EncounterStartedEvent, ParleyAnsweredEvent
from osrlib.crawl.gates import AnyOfCondition, FlagEqualsCondition, GateSpec, KeyedGroupCondition, condition_holds
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.session import ENCOUNTER_STREAM, GameSession
from osrlib.crawl.triggers import FeatureUsedPattern, ParleyAnsweredPattern, TriggerSpec
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game, session_state

EAST, WEST = Direction.EAST, Direction.WEST
SPEAKER = "character-0001"
CALM = [ReactionResult.INDIFFERENT, ReactionResult.FRIENDLY]
NOT_CALM = [ReactionResult.HOSTILE, ReactionResult.UNCERTAIN]


def goblins(stance: ReactionResult | None = ReactionResult.INDIFFERENT, **fields) -> KeyedEncounter:
    fields = {"aware": True, "party_aware": True, **fields}
    return KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=3),), stance=stance, **fields)


def den(
    encounter: KeyedEncounter | None = None, *, features: tuple = (), area: dict | None = None, light=None, **fields
):
    """The den adventure, with `features` added to the den, `area` updating its fields, and `light` on its level."""
    adventure = build_den_adventure(encounter or goblins(), **fields)
    (dungeon,) = adventure.dungeons
    level, below = dungeon.levels
    (room,) = level.areas
    room = room.model_copy(update={"features": (*room.features, *features), **(area or {})})
    level = level.model_copy(update={"areas": (room,), "light": light or level.light})
    return adventure.model_copy(update={"dungeons": (dungeon.model_copy(update={"levels": (level, below)}),)})


def in_the_den(adventure=None, *, seed: int = 7, interpreter: bool = False) -> GameSession:
    """A session whose party has just walked into the den, at (6, 0)."""
    game = GameSession.new(build_party(), adventure or den(), seed=seed)
    if interpreter:
        game.register_listener(Interpreter(game))
    assert game.execute(EnterDungeon(dungeon_id="den")).accepted
    for _ in range(6):
        assert game.execute(MoveParty(direction=EAST)).accepted
    return game


def out_and_back(game: GameSession):
    assert game.execute(MoveParty(direction=WEST)).accepted
    result = game.execute(MoveParty(direction=EAST))
    assert result.accepted
    return result


def spawn(game: GameSession, stance: ReactionResult, **fields):
    fields = {"template_id": "orc", "count_fixed": 2, "distance_feet": 60, "aware": True, "party_aware": True, **fields}
    result = game.execute(SpawnMonsters(stance=stance, **fields))
    assert result.accepted
    return result


def codes(result) -> list[str]:
    return [event.code for event in result.events]


def of_type(result, kind) -> list:
    return [event for event in result.events if isinstance(event, kind)]


def rejected(result) -> list[str]:
    assert not result.accepted and not result.events
    return [rejection.code for rejection in result.rejections]


def frozen(game: GameSession) -> str:
    return json.dumps(session_state(game), sort_keys=True, default=str)


def draws(game: GameSession) -> dict:
    return {key: state.model_dump(mode="json") for key, state in game.streams.export_states().items()}


def reload(game: GameSession) -> GameSession:
    return load_game(json.loads(json.dumps(save_game(game))))


def den_view(game: GameSession):
    level = next(entry for entry in game.view(Visibility.PLAYER).explored if entry.level_number == 1)
    return next(area for area in level.areas if area.id == "den")


class TestPartWays:
    @pytest.mark.parametrize("stance", CALM)
    def test_the_party_leaves_a_calm_keyed_group_where_it_stands(self, stance):
        game = in_the_den(den(goblins(stance)))
        ids = list(game.encounter.groups[0].monster_ids)
        before, started = draws(game), game.encounter.started_round
        result = game.execute(PartWays())
        assert result.accepted
        (ended,) = [event for event in result.events if event.code == "encounter.ended"]
        assert ended.outcome == "departed"
        assert game.mode is SessionMode.EXPLORING and game.encounter is None
        assert game.dungeon_state.location.position == (6, 0)
        assert game.clock.rounds >= started + 60, "an encounter takes at least a turn"
        assert draws(game) == before
        (record,) = game.dungeon_state.keyed_groups[DEN_REF]
        assert (record.monster_ids, record.stance) == (ids, stance)
        assert DEN_REF not in game.dungeon_state.resolved_encounters

    def test_a_calm_wandering_group_is_gone(self):
        game = in_the_den()
        game.execute(PartWays())
        spawn(game, ReactionResult.FRIENDLY)
        assert game.execute(PartWays()).accepted
        assert game.encounter is None
        assert list(game.dungeon_state.keyed_groups) == [DEN_REF]

    @pytest.mark.parametrize("stance", NOT_CALM)
    def test_any_other_stance_refuses_it_and_changes_nothing(self, stance):
        game = in_the_den(den(goblins(stance)))
        before = frozen(game)
        result = game.execute(PartWays())
        assert rejected(result) == ["encounter.part_ways.not_calm"]
        assert result.rejections[0].params == {"stance": stance.value}
        assert frozen(game) == before

    def test_a_pursuit_refuses_it(self):
        game = in_the_den(seed=0)
        game.execute(PartWays())
        spawn(game, ReactionResult.HOSTILE, count_fixed=1)
        assert game.execute(Evade(drop="none")).accepted
        assert game.encounter.pursuit is not None
        before = frozen(game)
        assert rejected(game.execute(PartWays())) == ["encounter.part_ways.mid_pursuit"]
        assert frozen(game) == before

    def test_a_party_with_nobody_able_to_act_is_let_be(self):
        from osrlib.crawl.commands import SetMemberCondition

        game = in_the_den()
        for member in game.party.members:
            assert game.execute(SetMemberCondition(character_id=member.id, condition="paralysed")).accepted
        assert game.execute(PartWays()).accepted
        assert rejected(game.execute(Approach())) == ["encounter.approach.nobody_able_to_act"]


class TestWait:
    @pytest.mark.parametrize("stance", CALM)
    def test_a_calm_wandering_group_goes_its_way(self, stance):
        game = in_the_den(den(wandering_chance=6))
        game.execute(PartWays())
        for _ in range(200):
            if game.encounter is not None and game.encounter.kind == "wandering" and game.mode is SessionMode.ENCOUNTER:
                break
            assert game.encounter is None or game.execute(EndEncounter(outcome="departed")).accepted
            direction = EAST if game.dungeon_state.location.position == (6, 0) else WEST
            game.execute(MoveParty(direction=direction))
        assert game.encounter.kind == "wandering"
        game.encounter.stance = stance.value
        joined = reload(game)
        spawn(joined, ReactionResult.INDIFFERENT)
        for each in (joined, reload(joined)):
            waited = each.execute(Wait())
            assert of_type(waited, EncounterRoundPassedEvent) and len(each.encounter.groups) == 2
            assert each.execute(PartWays()).accepted and each.encounter is None
        result = game.execute(Wait())
        (ended,) = [event for event in result.events if event.code == "encounter.ended"]
        assert ended.outcome == "departed"
        assert of_type(result, EncounterRoundPassedEvent) == []
        assert game.mode is SessionMode.EXPLORING

    @pytest.mark.parametrize("stance", [*CALM, *NOT_CALM])
    def test_any_other_wait_tells_the_players_the_round_passed(self, stance):
        game = in_the_den(den(goblins(stance)))
        ids = tuple(game.encounter.groups[0].monster_ids)
        result = game.execute(Wait())
        (passed,) = of_type(result, EncounterRoundPassedEvent)
        assert passed.visibility is Visibility.PLAYER
        assert (passed.round, passed.stance, passed.monster_ids, passed.area_ref) == (1, stance.value, ids, DEN_REF)
        assert format_message(passed) == f"A round passes, and the monsters stay {stance.value}."
        if stance is ReactionResult.HOSTILE:
            assert codes(result).index("encounter.round.passed") < codes(result).index("battle.started")
        if stance in CALM:
            assert game.mode is SessionMode.ENCOUNTER

    def test_a_wait_in_front_of_surprised_monsters_says_so_too(self):
        game = in_the_den()
        game.encounter.monsters_skip_rounds = 1
        assert of_type(game.execute(Wait()), EncounterRoundPassedEvent)
        assert game.encounter.monsters_skip_rounds == 0


class TestTheGroupRemembers:
    @pytest.mark.parametrize("stance", CALM)
    def test_a_calm_group_opens_no_encounter_on_the_next_visit(self, stance):
        game = in_the_den(den(goblins(stance)))
        game.execute(PartWays())
        before = draws(game)
        result = out_and_back(game)
        assert game.encounter is None and not of_type(result, EncounterStartedEvent)
        assert game.dungeon_state.entry_checked_area == DEN_REF
        assert draws(game) == before

    @pytest.mark.parametrize("stance", NOT_CALM)
    def test_any_other_group_meets_the_party_again(self, stance):
        game = in_the_den(den(goblins(stance)))
        game.execute(EndEncounter(outcome="departed"))
        assert game.dungeon_state.keyed_groups[DEN_REF][0].stance is stance
        assert out_and_back(game).accepted
        assert game.encounter is not None

    def test_an_evasion_from_a_calm_group_leaves_it_calm(self):
        game = in_the_den()
        assert game.execute(Evade(drop="none")).accepted
        assert game.dungeon_state.location.position == (5, 0)
        assert game.execute(MoveParty(direction=EAST)).accepted
        assert game.encounter is None and den_view(game).groups

    def test_a_record_with_no_stance_meets_the_party_again(self):
        """A record from a save made before the field existed."""
        game = in_the_den()
        game.execute(PartWays())
        document = json.loads(json.dumps(save_game(game)))
        text = json.dumps(document)
        assert '"stance": "indifferent"' in text
        for record in document["payload"]["adventure_state"]["dungeon"]["keyed_groups"][DEN_REF]:
            del record["stance"]
        restored = load_game(document)
        assert restored.dungeon_state.keyed_groups[DEN_REF][0].stance is None
        assert den_view(restored).groups == ()
        out_and_back(restored)
        assert restored.encounter is not None

    def test_a_battle_leaves_the_survivors_hostile_whatever_they_were(self):
        game = in_the_den(den(goblins(ReactionResult.FRIENDLY)))
        assert game.execute(EngageBattle()).accepted
        assert game.encounter.fought and game.keyed_group_state(DEN_REF) == "present"
        assert game.execute(EndEncounter(outcome="departed")).accepted
        assert game.dungeon_state.keyed_groups[DEN_REF][0].stance is ReactionResult.HOSTILE
        result = out_and_back(game)
        assert "encounter.reaction.rolled" not in codes(result)
        assert game.encounter.stance == "hostile" and not game.encounter.fought

    def test_a_retreat_from_a_battle_leaves_them_hostile_too(self):
        ended = set()
        for seed in range(20):
            game = in_the_den(den(goblins(ReactionResult.FRIENDLY)), seed=seed)
            assert game.execute(EngageBattle()).accepted
            rounds = 0
            while game.encounter is not None and game.mode is not SessionMode.GAME_OVER and rounds < 60:
                rounds += 1
                if game.mode is SessionMode.BATTLE:
                    if rounds > 3:
                        break
                    retreat = tuple(
                        BattleDeclaration(character_id=member_id, action="move", move="retreat")
                        for member_id in game.view(Visibility.PLAYER).encounter.declarers
                    )
                    assert game.execute(ResolveBattleRound(declarations=retreat)).accepted
                else:
                    assert game.execute(Wait()).accepted
            if game.mode is not SessionMode.EXPLORING or DEN_REF not in game.dungeon_state.keyed_groups:
                continue
            ended.add(next(event.outcome for event in reversed(game.event_log) if event.code == "encounter.ended"))
            assert game.dungeon_state.keyed_groups[DEN_REF][0].stance is ReactionResult.HOSTILE
            assert game.dungeon_state.location.position == (5, 0)
            assert game.execute(MoveParty(direction=EAST)).accepted
            assert game.encounter is not None and game.encounter.stance == "hostile"
            break
        assert ended & {"evaded", "escaped"}

    @pytest.mark.parametrize("fixed", [False, True])
    def test_a_group_left_hostile_reopens_hostile_whatever_the_author_wrote(self, fixed):
        shot = _shoot(ReactionResult.FRIENDLY, stance_fixed=fixed)
        game = shot.game
        game.execute(EndEncounter(outcome="departed"))
        game = reload(game)
        out_and_back(game)
        assert game.encounter.stance == "hostile" and game.encounter.stance_fixed is fixed
        assert rejected(game.execute(PartWays())) == ["encounter.part_ways.not_calm"]
        game.execute(EndEncounter(outcome="departed"))
        assert game.dungeon_state.keyed_groups[DEN_REF][0].stance is ReactionResult.HOSTILE

    def test_a_group_left_attacking_reopens_hostile(self):
        game = in_the_den(den(goblins(ReactionResult.ATTACKS)))
        game.execute(EndEncounter(outcome="departed"))
        assert game.dungeon_state.keyed_groups[DEN_REF][0].stance is ReactionResult.ATTACKS
        out_and_back(game)
        assert game.encounter.stance == "hostile"

    def test_zombies_always_attack_on_sight_on_a_later_visit_too(self):
        zombies = KeyedEncounter(monsters=(KeyedMonster(template_id="zombie", count_fixed=2),), party_aware=True)
        game = in_the_den(den(zombies))
        game.execute(EndEncounter(outcome="departed"))
        out_and_back(game)
        assert game.encounter.stance == "attacks" and game.mode is SessionMode.BATTLE

    def test_an_uncertain_record_takes_the_authors_stance_again(self):
        game = in_the_den()
        game.encounter.stance = "uncertain"
        game.execute(EndEncounter(outcome="departed"))
        out_and_back(game)
        assert game.encounter.stance == "indifferent"

    @pytest.mark.parametrize("fought", [False, True])
    @pytest.mark.parametrize("stance", list(ReactionResult))
    def test_a_parley_the_author_ends_is_a_truce_that_lasts(self, stance, fought):
        game = in_the_den(den(goblins(stance)))
        if fought and game.mode is SessionMode.ENCOUNTER:
            assert game.execute(EngageBattle()).accepted
        assert game.execute(EndEncounter(outcome="parley")).accepted
        kept = ReactionResult.FRIENDLY if stance is ReactionResult.FRIENDLY else ReactionResult.INDIFFERENT
        assert game.dungeon_state.keyed_groups[DEN_REF][0].stance is kept
        out_and_back(game)
        assert game.encounter is None and den_view(game).groups[0].stance == kept.value
        assert game.execute(Approach()).accepted
        assert game.encounter.stance == kept.value
        assert game.execute(PartWays()).accepted

    def test_a_save_in_a_battle_from_before_the_field_loads_as_fought(self):
        game = in_the_den(den(goblins(ReactionResult.FRIENDLY)))
        assert game.execute(EngageBattle()).accepted
        document = json.loads(json.dumps(save_game(game)))
        del document["payload"]["run"]["encounter"]["fought"]
        restored = load_game(document)
        assert restored.encounter.fought and restored.keyed_group_state(DEN_REF) == "present"
        restored.execute(EndEncounter(outcome="departed"))
        assert restored.dungeon_state.keyed_groups[DEN_REF][0].stance is ReactionResult.HOSTILE

    def test_a_save_outside_a_battle_from_before_the_field_loads_as_not_fought(self):
        document = json.loads(json.dumps(save_game(in_the_den())))
        del document["payload"]["run"]["encounter"]["fought"]
        assert not load_game(document).encounter.fought

    def test_calm_goblins_the_referee_has_killed_leave_the_room_empty(self):
        game = in_the_den()
        ids = list(game.encounter.groups[0].monster_ids)
        game.execute(PartWays())
        for monster_id in ids:
            kill(game.combatant(monster_id))
        assert den_view(game).groups == ()
        assert rejected(game.execute(Approach())) == ["encounter.approach.no_calm_group"]
        out_and_back(game)
        assert game.encounter is None and game.keyed_group_state(DEN_REF) == "gone"

    def test_the_stance_survives_a_save_and_the_log_replays_to_the_same_state(self):
        adventure = den(goblins(ReactionResult.FRIENDLY, description="They play dice."))
        game = in_the_den(adventure)
        game.execute(PartWays())
        restored = reload(game)
        assert session_state(restored) == session_state(game)
        for each in (game, restored):
            out_and_back(each)
            assert each.execute(Approach()).accepted
        assert session_state(restored) == session_state(game)
        again = reload(game)
        assert again.encounter.description == "They play dice."
        replayed = replay_game(7, party_to_document(build_party().members), adventure, Ruleset(), game.command_log)
        assert session_state(replayed) == session_state(game)


class TestApproach:
    @pytest.mark.parametrize("stance", CALM)
    def test_it_opens_the_encounter_at_the_recorded_stance_with_no_rolls_but_the_distance(self, stance):
        game = in_the_den(den(goblins(stance, aware=False, party_aware=False)))
        while game.mode is SessionMode.ENCOUNTER and game.encounter.monsters_skip_rounds:
            game.execute(Wait())
        ids = list(game.encounter.groups[0].monster_ids)
        game.execute(PartWays())
        result = game.execute(Approach())
        assert result.accepted and game.mode is SessionMode.ENCOUNTER
        assert game.encounter.stance == stance.value and game.encounter.groups[0].monster_ids == ids
        assert [event.roll for event in result.events if event.code == "encounter.surprise.rolled"] == [None, None]
        assert "encounter.reaction.rolled" not in codes(result)
        assert not game.encounter.party_surprised and not game.encounter.monsters_surprised
        assert game.dungeon_state.keyed_groups[DEN_REF][0].stance is None
        assert game.execute(PartWays()).accepted

    def test_with_an_authored_distance_it_draws_nothing(self):
        game = in_the_den(den(goblins(distance_feet=10)))
        game.execute(PartWays())
        before = draws(game)
        assert game.execute(Approach()).accepted
        assert draws(game) == before

    def test_it_keeps_a_friendly_answer_over_the_authors_first_stance(self):
        game = in_the_den()
        game.encounter.stance = "friendly"
        game.execute(PartWays())
        game.execute(Approach())
        assert game.encounter.stance == "friendly"

    def test_the_wounded_have_healed_for_the_days_since(self):
        game = in_the_den()
        hurt = game.combatant(game.encounter.groups[0].monster_ids[0])
        hurt.max_hp = 8
        hurt.current_hp = 1
        game.execute(PartWays())
        assert game.execute(AdvanceTime(n=2, unit=TimeUnit.DAY)).accepted
        game.execute(Approach())
        assert 3 <= hurt.current_hp <= 7

    def test_no_calm_group_refuses_it_the_same_way_everywhere(self):
        corridor = GameSession.new(build_party(), den(), seed=7)
        corridor.execute(EnterDungeon(dungeon_id="den"))
        hostile = in_the_den(den(goblins(ReactionResult.UNCERTAIN)))
        hostile.execute(EndEncounter(outcome="departed"))
        cleared = in_the_den()
        cleared.execute(PartWays())
        cleared.execute(ResolveArea(dungeon_id="den", level_number=1, area_id="den"))
        for game in (corridor, hostile, cleared):
            before = frozen(game)
            result = game.execute(Approach())
            assert rejected(result) == ["encounter.approach.no_calm_group"]
            assert not result.rejections[0].params
            assert frozen(game) == before

    def test_a_group_that_is_away_cant_be_approached(self):
        home = FlagEqualsCondition(key="away", value=True, negate=True)
        game = in_the_den(den(goblins(requires=home)))
        game.execute(PartWays())
        game.execute(SetFlag(key="away", value=True))
        assert den_view(game).groups, "the group the players see stays for the party's stay"
        out_and_back(game)
        assert game.encounter is None and den_view(game).groups == ()
        assert rejected(game.execute(Approach())) == ["encounter.approach.no_calm_group"]


class TestParley:
    def test_the_stance_moves_one_step_toward_the_row(self):
        order = list(ReactionResult)
        assert [stance.value for stance in order] == ["attacks", "hostile", "uncertain", "indifferent", "friendly"]
        table = {stance.value: [_parleyed_stance(stance.value, rolled) for rolled in order] for stance in order}
        assert table == {
            "attacks": ["attacks", "hostile", "hostile", "hostile", "hostile"],
            "hostile": ["hostile", "hostile", "uncertain", "uncertain", "uncertain"],
            "uncertain": ["uncertain", "uncertain", "uncertain", "indifferent", "indifferent"],
            "indifferent": ["uncertain", "uncertain", "uncertain", "indifferent", "friendly"],
            "friendly": ["indifferent", "indifferent", "indifferent", "indifferent", "friendly"],
        }

    def test_talk_alone_never_starts_a_fight_with_a_group_willing_to_talk(self):
        reached = set()
        for seed in range(60):
            game = in_the_den(den(goblins(None)), seed=seed)
            if game.mode is not SessionMode.ENCOUNTER or game.encounter.stance in ("attacks", "hostile"):
                continue
            for _ in range(8):
                result = game.execute(Parley(character_id=SPEAKER))
                assert result.accepted and game.mode is SessionMode.ENCOUNTER
                reached.add(game.encounter.stance)
        assert reached == {"uncertain", "indifferent", "friendly"}

    def test_an_uncertain_group_rolls_once_in_the_round_it_answers_and_a_wait_rolls_again(self):
        game = in_the_den(den(goblins(ReactionResult.UNCERTAIN)))
        assert codes(game.execute(Parley(character_id=SPEAKER))).count("encounter.reaction.rolled") == 1
        game.encounter.stance = "uncertain"
        assert codes(game.execute(Wait())).count("encounter.reaction.rolled") == 1

    def test_a_hostile_group_talked_round_waits_and_any_other_keeps_its_deadline(self):
        outcomes = set()
        for seed in range(30):
            game = in_the_den(den(goblins(ReactionResult.HOSTILE)), seed=seed)
            assert game.encounter.hostile_deadline == 1
            (answered,) = of_type(game.execute(Parley(character_id=SPEAKER)), ParleyAnsweredEvent)
            outcomes.add((answered.stance, answered.changed, game.mode.value))
        assert outcomes == {("uncertain", True, "encounter"), ("hostile", False, "battle")}

    def test_an_attacking_group_talked_down_to_hostile_has_a_deadline(self):
        """Play opens a battle before a party can parley with an attacking group, so the test sets the stance."""
        for seed in range(30):
            game = in_the_den(seed=seed)
            game.encounter.stance = "attacks"
            result = game.execute(Parley(character_id=SPEAKER))
            if of_type(result, ParleyAnsweredEvent)[0].stance == "hostile":
                assert game.encounter.hostile_deadline == 1 and game.mode is SessionMode.BATTLE
                return
        pytest.fail("no parley talked the goblins down")

    def test_a_parley_doesnt_bring_a_later_deadline_on(self):
        for seed in range(30):
            game = in_the_den(den(goblins(ReactionResult.HOSTILE)), seed=seed)
            game.encounter.hostile_deadline = 3
            game.execute(Parley(character_id=SPEAKER))
            if game.encounter.stance == "hostile":
                assert game.mode is SessionMode.ENCOUNTER and game.encounter.hostile_deadline == 3
                return
        pytest.fail("no parley left the goblins hostile")

    def test_a_fixed_stance_answers_every_parley_and_fires_the_trigger(self):
        heard = TriggerSpec(
            id="heard",
            when=ParleyAnsweredPattern(template_id="goblin", stance="friendly"),
            consequences=(SetFlag(key="heard", value=True),),
        )
        game = in_the_den(den(goblins(ReactionResult.FRIENDLY, stance_fixed=True), triggers=(heard,)), interpreter=True)
        before = game.streams.get(ENCOUNTER_STREAM).export_state()
        result = game.execute(Parley(character_id=SPEAKER))
        (answered,) = of_type(result, ParleyAnsweredEvent)
        assert (answered.stance, answered.changed) == ("friendly", False)
        assert "encounter.parley.unanswered" not in codes(result)
        assert game.streams.get(ENCOUNTER_STREAM).export_state() == before
        assert game.flags["heard"] is True

    def test_a_golden_seed_walks_the_encounter_stream(self):
        """Seed 11: the stance after each of six parleys with goblins met uncertain, one 2d6 on `encounter` each."""
        game = in_the_den(den(goblins(ReactionResult.UNCERTAIN, distance_feet=10)), seed=11)
        others = {key: state for key, state in draws(game).items() if key != ENCOUNTER_STREAM}
        walk = []
        for _ in range(6):
            result = game.execute(Parley(character_id=SPEAKER))
            (rolled,) = [event for event in result.events if event.code == "encounter.reaction.rolled"]
            walk.append((rolled.total, game.encounter.stance))
        assert walk == GOLDEN_WALK, str(walk)
        assert {key: state for key, state in draws(game).items() if key != ENCOUNTER_STREAM} == others


GOLDEN_WALK = [
    (9, "indifferent"),
    (5, "uncertain"),
    (4, "uncertain"),
    (10, "indifferent"),
    (9, "indifferent"),
    (5, "uncertain"),
]


@dataclass
class _Shot:
    game: GameSession
    result: object


def _shoot(stance: ReactionResult, *, wand_id: str = "wand_of_fire_balls", seed: int = 7, **fields) -> _Shot:
    """The magic-user uses a wand on the den's goblins, each with more hit points than a fire ball can deal."""
    game = in_the_den(den(goblins(stance, **fields)), seed=seed)
    return _Shot(game, _use_wand(game, wand_id))


def _use_wand(game: GameSession, wand_id: str):
    """The magic-user uses a new wand on the den's goblins, who get 90 hit points each."""
    for monster_id in game.encounter.groups[0].monster_ids:
        game.combatant(monster_id).max_hp = game.combatant(monster_id).current_hp = 90
    wand = MagicItemInstance(instance_id="magic-item-0901", template_id=wand_id, identified=True, charges_remaining=3)
    shooter = next(member for member in game.party.members if member.class_id == "magic_user")
    shooter.inventory.items.append(wand)
    group = game.encounter.groups[0]
    result = game.execute(UseItem(character_id=shooter.id, item_id=wand.instance_id, target_id=group.id))
    assert result.accepted, result.rejections
    return result


def _agree(game: GameSession) -> None:
    """Outside a battle and a chase, `PartWays` is accepted exactly when the player view shows a calm stance."""
    if game.mode is not SessionMode.ENCOUNTER or game.encounter.pursuit is not None:
        return
    shown = game.view(Visibility.PLAYER).encounter.stance
    assert reload(game).execute(PartWays()).accepted is (shown in ("indifferent", "friendly")), shown


class TestAnAttackForgiven:
    """Surprised monsters lose a round, so the party can talk to a group it attacked before that group strikes back."""

    def _surprised(self, seed: int) -> GameSession:
        shot = _shoot(ReactionResult.FRIENDLY, wand_id="wand_of_paralysation", seed=seed, aware=False, party_aware=True)
        return shot.game

    def _forgiven(self, game: GameSession) -> None:
        stance = game.encounter.stance
        assert not game.encounter.fought and game.keyed_group_state(DEN_REF) == "calm"
        assert reload(game).execute(PartWays()).accepted
        assert game.execute(UseFeature(feature_id="lever")).accepted
        assert game.execute(EndEncounter(outcome="departed")).accepted
        assert game.dungeon_state.keyed_groups[DEN_REF][0].stance == stance
        out_and_back(game)
        assert game.encounter is None

    @pytest.mark.parametrize("cause", ["parley", "reroll"])
    def test_a_group_brought_round_forgives_the_attack(self, cause):
        """One parley makes the group uncertain. A second, or the roll after a `Wait`, can make it calm."""
        for seed in range(80):
            game = in_the_den(
                den(goblins(ReactionResult.FRIENDLY, aware=False, party_aware=True), features=(lever(),)), seed=seed
            )
            _use_wand(game, "wand_of_paralysation")
            if game.mode is not SessionMode.ENCOUNTER:
                continue
            assert game.encounter.fought and game.encounter.stance == "hostile"
            assert game.execute(Parley(character_id=SPEAKER)).accepted
            if game.mode is not SessionMode.ENCOUNTER or game.encounter.stance != "uncertain":
                continue
            assert game.encounter.fought, "an uncertain group hasn't forgiven anything"
            result = game.execute(Parley(character_id=SPEAKER) if cause == "parley" else Wait())
            changes = [event for event in result.events if event.code == "encounter.stance.changed"]
            if [change.cause for change in changes] == [cause] and changes[0].stance in ("indifferent", "friendly"):
                self._forgiven(game)
                return
        pytest.fail("no seed brought the goblins round")

    def test_the_stance_the_players_see_and_part_ways_never_disagree(self):
        """A walk of attacks, talk, and waiting over many seeds."""
        calm_after_attack = 0
        for seed in range(60):
            game = self._surprised(seed)
            for step in range(5):
                _agree(game)
                if game.mode is not SessionMode.ENCOUNTER:
                    break
                calm_after_attack += game.encounter.stance in ("indifferent", "friendly")
                game.execute(Wait() if (seed + step) % 3 == 0 else Parley(character_id=SPEAKER))
        assert calm_after_attack


class TestAnAttackOutsideABattle:
    @pytest.mark.parametrize("fixed", [False, True])
    def test_a_wand_turns_a_calm_group_hostile_and_it_attacks(self, fixed):
        shot = _shoot(ReactionResult.FRIENDLY, stance_fixed=fixed)
        (changed,) = [event for event in shot.result.events if event.code == "encounter.stance.changed"]
        assert (changed.stance, changed.cause) == ("hostile", "attacked")
        assert "battle.started" in codes(shot.result)
        shot.game.execute(EndEncounter(outcome="departed"))
        assert shot.game.dungeon_state.keyed_groups[DEN_REF][0].stance is ReactionResult.HOSTILE

    @pytest.mark.parametrize(
        ("spell_id", "seed", "happened"),
        [
            pytest.param("disintegrate", 7, ["effects.condition.gained", "combat.death.permanent"], id="kill"),
            pytest.param("web", 7, ["effects.condition.gained"], id="condition"),
            pytest.param("death_spell", 8, ["combat.save.passed"], id="save-made"),
            pytest.param("charm_person", 7, ["combat.save.failed"], id="save-failed"),
        ],
    )
    def test_a_scroll_that_deals_no_damage_is_an_attack(self, spell_id, seed, happened):
        game = in_the_den(den(goblins(ReactionResult.FRIENDLY), light="daylight"), seed=seed)
        scroll = MagicItemInstance(
            instance_id="magic-item-0901",
            template_id="spell_scroll_1",
            identified=True,
            state={"spell_list": "magic_user", "spells": (spell_id,)},
        )
        reader = next(member for member in game.party.members if member.class_id == "magic_user")
        reader.inventory.items.append(scroll)
        group = game.encounter.groups[0]
        result = game.execute(
            UseItem(character_id=reader.id, item_id=scroll.instance_id, targets=(group.monster_ids[0],))
        )
        assert result.accepted, result.rejections
        assert "combat.damage.dealt" not in codes(result) and set(happened) <= set(codes(result))
        assert game.encounter.stance == "hostile" and game.encounter.fought
        assert rejected(game.execute(PartWays())) == ["session.command.wrong_mode"], "the survivors opened a battle"
        game.execute(EndEncounter(outcome="departed"))
        assert game.dungeon_state.keyed_groups[DEN_REF][0].stance is ReactionResult.HOSTILE

    @pytest.mark.parametrize("wand_id", ["wand_of_paralysation", "wand_of_fear"])
    def test_a_wand_that_disables_the_goblins_is_an_attack(self, wand_id):
        """Seed 8: one of the three goblins makes its save against either wand."""
        shot = _shoot(ReactionResult.FRIENDLY, wand_id=wand_id, seed=8)
        assert {"combat.save.passed", "combat.save.failed", "effects.condition.gained"} <= set(codes(shot.result))
        assert shot.game.encounter.fought and shot.game.mode is SessionMode.BATTLE

    def test_a_wand_that_touches_nobody_leaves_the_stance_alone(self):
        shot = _shoot(ReactionResult.FRIENDLY, wand_id="wand_of_enemy_detection")
        assert "encounter.stance.changed" not in codes(shot.result)
        assert shot.game.encounter.stance == "friendly" and not shot.game.encounter.fought


def lever(**use) -> FeatureSpec:
    return FeatureSpec(id="lever", kind="custom", cell=(6, 0), use=FeatureUseSpec(label="Pull the lever", **use))


def lever_view(game: GameSession):
    level = next(entry for entry in game.view(Visibility.PLAYER).explored if entry.level_number == 1)
    return next(feature for feature in level.features if feature.use_label)


class TestUseFeature:
    @pytest.mark.parametrize("stance", CALM)
    def test_calm_creatures_let_the_party_act_and_the_trigger_fires(self, stance):
        pulled = TriggerSpec(
            id="pulled",
            when=FeatureUsedPattern(dungeon_id="den", level_number=1, feature_id="lever"),
            consequences=(SetFlag(key="pulled", value=True),),
        )
        game = in_the_den(den(goblins(stance), features=(lever(),), triggers=(pulled,)), interpreter=True)
        rounds, encounter_round = game.clock.rounds, game.encounter.round
        assert lever_view(game).use_rejections == ()
        result = game.execute(UseFeature(feature_id="lever"))
        assert result.accepted
        assert game.flags["pulled"] is True
        assert game.mode is SessionMode.ENCOUNTER and game.encounter.stance == stance.value
        assert (game.clock.rounds, game.encounter.round) == (rounds + 1, encounter_round + 1)

    def test_a_use_with_turns_spends_them_with_no_wandering_check(self):
        game = in_the_den(den(goblins(), features=(lever(turns=2),), wandering_chance=6))
        rounds = game.clock.rounds
        result = game.execute(UseFeature(feature_id="lever"))
        assert game.clock.rounds == rounds + 120
        assert "exploration.wandering.checked" not in codes(result)
        assert game.mode is SessionMode.ENCOUNTER
        assert game.execute(PartWays()).accepted

    def test_the_turns_count_toward_rest_as_they_do_while_exploring(self):
        rests = []
        for stance in (ReactionResult.INDIFFERENT, None):
            game = in_the_den(den(goblins(), features=(lever(turns=3),)))
            if stance is None:
                game.execute(PartWays())
            before, rounds = game.turns_since_rest, game.clock.rounds
            assert game.execute(UseFeature(feature_id="lever")).accepted
            rests.append((game.turns_since_rest - before, game.clock.rounds - rounds))
        assert rests == [(3, 180), (3, 180)]

    def test_turns_past_the_limit_tire_the_party(self):
        game = in_the_den(den(goblins(), features=(lever(turns=6),)))
        assert "exploration.fatigue.gained" in codes(game.execute(UseFeature(feature_id="lever")))
        assert game.mode is SessionMode.ENCOUNTER

    def test_a_torch_burns_out_during_the_turns(self):
        game = in_the_den(den(goblins(), features=(lever(turns=7),)))
        bearer = game.party.members[0].id
        for item_id in ("torch", "tinder_box"):
            assert game.execute(GrantItem(character_id=bearer, item_id=item_id)).accepted
        game.execute(PartWays())
        for _ in range(40):
            if game.party_light()[0]:
                break
            game.execute(LightSource(character_id=bearer, item_id="torch"))
        assert game.party_light()[0] and game.execute(Approach()).accepted
        result = game.execute(UseFeature(feature_id="lever"))
        assert result.accepted and "exploration.light.expired" in codes(result)
        assert not game.party_light()[0] and game.mode is SessionMode.ENCOUNTER

    def test_a_party_that_dies_during_the_turns_stops_there(self):
        game = in_the_den(den(goblins(), features=(lever(turns=3),)))
        poison = EffectDefinition(
            kind="poison",
            condition=Condition.POISONED,
            duration_unit=TimeUnit.ROUND,
            duration_amount=70,
            expiry="death",
        )
        for member in game.party.members:
            game.ledger.attach(poison, member.id, clock=game.clock, allocator=game.allocator, registry=game.registry())
        rounds = game.clock.rounds
        game.execute(UseFeature(feature_id="lever"))
        assert game.mode is SessionMode.GAME_OVER and 70 <= game.clock.rounds - rounds <= 120

    @pytest.mark.parametrize("stance", NOT_CALM)
    def test_any_other_stance_refuses_it_and_the_view_says_so(self, stance):
        game = in_the_den(den(goblins(stance), features=(lever(),)))
        before = frozen(game)
        result = game.execute(UseFeature(feature_id="lever"))
        assert rejected(result) == ["exploration.feature.not_calm"]
        assert result.rejections[0].params == {"stance": stance.value}
        assert result.rejections == lever_view(game).use_rejections
        assert frozen(game) == before

    def test_a_feature_out_of_reach_stays_unknown(self):
        far = lever().model_copy(update={"cell": (8, 0)})
        game = in_the_den(den(goblins(ReactionResult.HOSTILE), features=(far,)))
        assert rejected(game.execute(UseFeature(feature_id="lever"))) == ["exploration.feature.unknown"]

    def test_a_battle_refuses_the_command(self):
        game = in_the_den(den(goblins(), features=(lever(),)))
        game.execute(EngageBattle())
        assert rejected(game.execute(UseFeature(feature_id="lever"))) == ["session.command.wrong_mode"]
        assert lever_view(game).use_rejections == ()


PASSWORD = FlagEqualsCondition(key="password", value=True)
FOUND = FlagEqualsCondition(key="grave", value="found")
FOREMAN = FeatureSpec(
    id="foreman",
    kind="custom",
    description="The foreman of the diggers.",
    uses=(
        FeatureUseSpec(id="ask_mine", label="Ask about the mine", narrative=NarrativeBlock(success="It's deep.")),
        FeatureUseSpec(id="ask_grave", label="Ask about the grave", shown_when=(FOUND,)),
        FeatureUseSpec(
            id="hire",
            label="Hire a digger",
            requires=GateSpec(
                condition=PASSWORD, narrative=NarrativeBlock(success="The foreman nods.", refusal="Who sent you?")
            ),
            price=PriceSpec(value_cp=500, items=(PriceItemSpec(item_id="crowbar"),)),
            narrative=NarrativeBlock(success="A digger joins you.", refusal="Come back with the money."),
        ),
    ),
)


class TestSeveralUsesInAnEncounter:
    """Uses with ids, gates, prices, and `shown_when`, while an encounter is open."""

    def _game(self, stance: ReactionResult = ReactionResult.INDIFFERENT, *, met: bool = True, **use) -> GameSession:
        """A party with no coin and no crowbar, in front of the foreman, and with `met` false, exploring there."""
        hire = FOREMAN.uses[2].model_copy(update=use)
        foreman = FOREMAN.model_copy(update={"uses": (*FOREMAN.uses[:2], hire)})
        hired = TriggerSpec(
            id="hired",
            when=FeatureUsedPattern(dungeon_id="den", level_number=1, feature_id="foreman", use_id="hire"),
            consequences=(SetFlag(key="hired", value=True),),
        )
        game = in_the_den(den(goblins(stance), features=(foreman,), triggers=(hired,)), interpreter=True)
        for member in game.party.members:
            member.inventory.purse = CoinPurse()
            for item in [item for item in member.inventory.items if _catalog_id(item) == "crowbar"]:
                member.inventory.items.remove(item)
        if not met:
            assert game.execute(PartWays()).accepted
        assert (game.mode is SessionMode.ENCOUNTER) is met
        return game

    def _offers(self, game: GameSession) -> dict:
        level = next(entry for entry in game.view(Visibility.PLAYER).explored if entry.level_number == 1)
        (foreman,) = [feature for feature in level.features if feature.kind == "custom"]
        assert foreman.use_label == "" and foreman.use_rejections == ()
        return {use.label: use for use in foreman.uses}

    def _refused(self, game: GameSession, code: str, use_id: str | None):
        """Check that a use is refused and that nothing moves: no coin, item, draw, trigger, or encounter round."""
        before = json.dumps(save_game(game), sort_keys=True, default=str)
        result = game.execute(UseFeature(feature_id="foreman", use_id=use_id))
        assert rejected(result) == [code] and result.events == ()
        assert json.dumps(save_game(game), sort_keys=True, default=str) == before
        return result.rejections[0]

    def _fund(self, game: GameSession) -> None:
        first, second = game.party.members[:2]
        assert game.execute(GrantCoins(character_id=first.id, coins=Coins(gp=2))).accepted
        assert game.execute(GrantCoins(character_id=second.id, coins=Coins(gp=4))).accepted
        assert game.execute(GrantItem(character_id=second.id, item_id="crowbar")).accepted

    @pytest.mark.parametrize("met", [True, False])
    def test_the_gate_the_price_and_the_text_work_as_they_do_while_exploring(self, met):
        game = self._game(met=met)
        for code, refusal in (("gate_refused", "Who sent you?"), ("cannot_pay", "Come back with the money.")):
            hire = self._offers(game)["Hire a digger"]
            assert (hire.price.value_cp, [item.name for item in hire.price.items]) == (500, ["crowbar"])
            refused = self._refused(game, f"exploration.feature.{code}", hire.id)
            (shown,) = hire.rejections
            assert shown.code == refused.code
            assert shown.params["refusal"] == refused.params["refusal"] == refusal
            self._refused(game, f"exploration.feature.{code}", "hire")
            game.execute(SetFlag(key="password", value=True))
        self._fund(game)
        hire = self._offers(game)["Hire a digger"]
        assert hire.rejections == ()
        rounds = game.clock.rounds
        result = game.execute(UseFeature(feature_id="foreman", use_id=hire.id))
        assert result.accepted and game.flags["hired"] is True
        assert codes(result)[:3] == ["session.items.removed"] * 2 + ["exploration.feature.used"]
        assert result.events[2].narrative == "The foreman nods. A digger joins you."
        assert [member.inventory.purse.value_cp for member in game.party.members[:2]] == [0, 100]
        assert game.clock.rounds - rounds == (1 if met else 0), "an act in an encounter takes its round"
        assert self._offers(game)["Hire a digger"].rejections != (), "the crowbar is gone"
        assert (game.mode is SessionMode.ENCOUNTER) is met

    def test_a_priced_use_with_turns_spends_them(self):
        game = self._game(turns=2)
        game.execute(SetFlag(key="password", value=True))
        self._refused(game, "exploration.feature.cannot_pay", "hire")
        self._fund(game)
        rounds = game.clock.rounds
        assert game.execute(UseFeature(feature_id="foreman", use_id="hire")).accepted
        assert game.clock.rounds - rounds == 120 and game.mode is SessionMode.ENCOUNTER

    def test_shown_when_decides_what_is_on_offer(self):
        game = self._game()
        assert list(self._offers(game)) == ["Ask about the mine", "Hire a digger"]
        self._refused(game, "exploration.feature.use_unknown", "ask_grave")
        game.execute(SetFlag(key="grave", value="found"))
        grave = self._offers(game)["Ask about the grave"]
        assert grave.rejections == ()
        assert game.execute(UseFeature(feature_id="foreman", use_id=grave.id)).accepted

    @pytest.mark.parametrize("stance", NOT_CALM)
    def test_a_hidden_use_answers_as_a_missing_one_before_not_calm(self, stance):
        """The stance is checked after the use is found, and before the gate and the price."""
        game = self._game(stance)
        for use_id in ("ask_grave", "nothing"):
            hidden = self._refused(game, "exploration.feature.use_unknown", use_id)
            assert hidden.params == {"feature": "foreman", "use": use_id}
        self._refused(game, "exploration.feature.use_required", None)
        for use in self._offers(game).values():
            by_view = self._refused(game, "exploration.feature.not_calm", use.id)
            assert use.rejections == (by_view,) and by_view.params == {"stance": stance.value}

    def test_a_keyed_group_condition_shows_and_hides_uses_and_features(self):
        calm = group_is("calm")
        either = AnyOfCondition(conditions=(group_is("gone"), PASSWORD))
        gate = GateSpec(conditions=(calm, group_is("present")))
        foreman = FeatureSpec(
            id="foreman",
            kind="custom",
            shown_when=(group_is("present"),),
            uses=(
                FeatureUseSpec(id="chat", label="Chat", shown_when=(calm,)),
                FeatureUseSpec(id="help", label="Help", requires=gate),
                FeatureUseSpec(id="loot", label="Loot", shown_when=(either,)),
            ),
        )
        game = in_the_den(den(goblins(), features=(foreman,)))
        assert list(self._offers(game)) == ["Chat", "Help"]
        assert game.execute(UseFeature(feature_id="foreman", use_id="help")).accepted
        game.execute(SetFlag(key="password", value=True))
        assert list(self._offers(game)) == ["Chat", "Help", "Loot"]
        game.encounter.stance = "uncertain"
        assert list(self._offers(game)) == ["Help", "Loot"]
        self._refused(game, "exploration.feature.use_unknown", "chat")
        game.encounter.stance = "indifferent"
        assert game.execute(PartWays()).accepted
        assert list(self._offers(game)) == ["Chat", "Help", "Loot"]
        assert game.execute(ResolveArea(dungeon_id="den", level_number=1, area_id="den")).accepted
        level = next(entry for entry in game.view(Visibility.PLAYER).explored if entry.level_number == 1)
        assert all(feature.kind != "custom" for feature in level.features)
        self._refused(game, "exploration.feature.unknown", "chat")


def _catalog_id(item) -> str:
    return getattr(item, "template_id", None) or item.template.id


def group_is(state: str, **fields) -> KeyedGroupCondition:
    return KeyedGroupCondition(**{"dungeon_id": "den", "level_number": 1, "area_id": "den", "state": state, **fields})


class TestTheKeyedGroupCondition:
    def answers(self, game: GameSession) -> tuple:
        states = ("calm", "present", "gone")
        assert [game._condition_holds(group_is(state, negate=True)) for state in states] == [
            not game._condition_holds(group_is(state)) for state in states
        ]
        return tuple(game._condition_holds(group_is(state)) for state in states)

    def test_it_follows_the_group(self):
        game = GameSession.new(build_party(), den(), seed=7)
        assert self.answers(game) == (False, True, False), "monsters the party hasn't met are present"
        game = in_the_den()
        assert self.answers(game) == (True, True, False)
        game.encounter.stance = "uncertain"
        assert self.answers(game) == (False, True, False)
        game.encounter.stance = "friendly"
        game.execute(PartWays())
        assert self.answers(game) == (True, True, False)
        assert self.answers(reload(game)) == (True, True, False)
        game.execute(ResolveArea(dungeon_id="den", level_number=1, area_id="den"))
        assert self.answers(game) == (False, False, True)

    def test_an_area_that_holds_no_encounter_reads_as_gone(self):
        game = in_the_den()
        assert game.keyed_group_state("den:1:nowhere") == "gone"
        assert game.keyed_group_state("den:2:den") == "gone"

    def test_a_gate_reads_it(self):
        friends = GateSpec(condition=group_is("calm"))
        game = in_the_den(den(goblins(ReactionResult.UNCERTAIN), features=(lever(requires=friends),)))
        game.execute(EndEncounter(outcome="departed"))
        assert rejected(game.execute(UseFeature(feature_id="lever"))) == ["exploration.feature.gate_refused"]
        game.dungeon_state.keyed_groups[DEN_REF][0].stance = ReactionResult.FRIENDLY
        assert game.execute(UseFeature(feature_id="lever")).accepted

    def test_the_kernel_function_needs_the_reader(self):
        with pytest.raises(ValueError, match="keyed_group_state"):
            condition_holds(group_is("calm"), members=[], flags={}, ledger=EffectsLedger())

    @pytest.mark.parametrize(
        ("condition", "line"),
        [
            (group_is("calm", dungeon_id="crypt"), "unknown 'crypt' level 1"),
            (group_is("calm", level_number=9), "unknown 'den' level 9"),
            (group_is("calm", area_id="hall"), "unknown area 'hall' on 'den' level 1"),
            (group_is("calm", area_id="bare"), "area 'bare' on 'den' level 1, which has no keyed encounter"),
        ],
    )
    def test_validation_reports_a_condition_on_no_keyed_area_at_every_site(self, condition, line):
        variant = DescriptionVariant(condition=condition, text="Quiet.")
        gate = GateSpec(condition=condition)
        either = AnyOfCondition(conditions=(PASSWORD, condition))
        trigger = TriggerSpec(
            id="t",
            when=ParleyAnsweredPattern(),
            conditions=(condition,),
            consequences=(SetFlag(key="x", value=True),),
        )
        adventure = den(
            goblins(requires=condition, description_when=(variant,)),
            features=(
                lever(requires=gate, shown_when=(condition,)).model_copy(
                    update={"description_when": (variant,), "shown_when": (condition,)}
                ),
                FeatureSpec(
                    id="bell",
                    kind="custom",
                    uses=(
                        FeatureUseSpec(id="ring", label="Ring", requires=GateSpec(conditions=(PASSWORD, condition))),
                        FeatureUseSpec(id="look", label="Look", shown_when=(either,)),
                    ),
                ),
            ),
            area={"description_when": (variant,)},
            triggers=(trigger,),
        )
        (dungeon,) = adventure.dungeons
        level, below = dungeon.levels
        bare = level.areas[0].model_copy(
            update={"id": "bare", "cells": ((3, 0),), "encounter": None, "features": (), "description_when": ()}
        )
        stair = level.transitions[0].model_copy(update={"requires": gate})
        row = WanderingRow(
            roll=1,
            name="Rats",
            entry=MonsterEncounterEntry(kind="monster", monster_ids=("giant_rat",)),
            count_fixed=1,
            requires=condition,
        )
        table = WanderingTable(
            id="rats",
            label="Rats",
            min_level=1,
            max_level=1,
            dice="1d2",
            rows=(row, row.model_copy(update={"roll": 2, "requires": None})),
        )
        wandering = level.wandering.model_copy(update={"table": table})
        level = level.model_copy(
            update={"areas": (*level.areas, bare), "transitions": (stair,), "wandering": wandering}
        )
        adventure = adventure.model_copy(
            update={
                "town": adventure.town.model_copy(update={"description_when": (variant,)}),
                "dungeons": (dungeon.model_copy(update={"levels": (level, below)}),),
            }
        )
        with pytest.raises(ContentValidationError) as caught:
            self._validate(adventure)
        lines = [entry for entry in str(caught.value).splitlines() if line in entry]
        # The town, the area, the encounter's text, its requires, the lever's text, its shown_when, its use's gate and
        # shown_when, the bell's list of conditions and its any_of, the stair, the trigger, the wandering row.
        assert len(lines) == 13, "\n".join(lines)

    def _validate(self, adventure) -> None:
        from osrlib.data import load_equipment, load_monsters

        validate_adventure(adventure, load_monsters(), load_equipment())

    def test_a_sound_condition_passes(self):
        variant = DescriptionVariant(condition=group_is("gone"), text="The den stands empty.")
        self._validate(den(area={"description_when": (variant,)}))


class TestTheEncountersText:
    TEXT = "Three goblins are hauling a cart out of the mud."
    LATER = "The goblins have the cart free, and wave."

    def told(self) -> KeyedEncounter:
        later = DescriptionVariant(condition=FlagEqualsCondition(key="met", value=True), text=self.LATER)
        return goblins(description=self.TEXT, description_when=(later,))

    def test_the_event_and_the_view_show_it(self):
        game = in_the_den(den(self.told()))
        (started,) = [event for event in game.event_log if isinstance(event, EncounterStartedEvent)]
        assert started.description == self.TEXT
        assert len(started.group_intros) == 1
        assert format_message(started).endswith(self.TEXT)
        assert game.view(Visibility.PLAYER).encounter.description == self.TEXT

    def test_an_open_encounter_keeps_its_text_and_the_next_reads_the_variant(self):
        game = in_the_den(den(self.told()))
        game.execute(SetFlag(key="met", value=True))
        assert game.view(Visibility.PLAYER).encounter.description == self.TEXT
        game.execute(PartWays())
        assert den_view(game).groups_description == self.LATER
        (started,) = of_type(game.execute(Approach()), EncounterStartedEvent)
        assert started.description == self.LATER

    def test_a_wandering_group_has_none(self):
        game = in_the_den(den(self.told()))
        game.execute(PartWays())
        (started,) = of_type(spawn(game, ReactionResult.UNCERTAIN), EncounterStartedEvent)
        assert started.description == "" and game.view(Visibility.PLAYER).encounter.description == ""

    def test_a_variant_cant_consume(self):
        with pytest.raises(ValidationError, match="consumes"):
            goblins(
                description_when=(
                    {"condition": {"condition_type": "has_item", "item_id": "torch", "consumes": True}, "text": "x"},
                )
            )


class TestTheAreasView:
    def test_it_lists_the_calm_group_only_where_the_party_stands(self):
        game = in_the_den(den(goblins(ReactionResult.FRIENDLY)))
        shown = game.view(Visibility.PLAYER).encounter.groups[0]
        assert den_view(game).groups == (), "the open encounter lists the group"
        game.execute(PartWays())
        (group,) = den_view(game).groups
        assert (group.label, group.label_plural, group.count, group.stance) == ("goblin", "goblins", 3, "friendly")
        assert (group.family_id, group.categories, group.intro) == (shown.family_id, shown.categories, shown.intro)
        game.execute(MoveParty(direction=WEST))
        assert den_view(game).groups == ()

    def test_monsters_the_party_left_uneasy_arent_listed(self):
        game = in_the_den(den(goblins(ReactionResult.UNCERTAIN)))
        game.execute(EndEncounter(outcome="departed"))
        assert den_view(game).groups == ()

    def test_the_cache_a_calm_group_guards_stays_guarded(self):
        game = in_the_den(den(goblins(ReactionResult.FRIENDLY)))
        game.execute(PartWays())
        assert game.execute(MoveParty(direction=EAST)).accepted
        assert rejected(game.execute(TakeTreasure(feature_id="chest"))) == ["exploration.feature.guarded"]
        game.execute(ResolveArea(dungeon_id="den", level_number=1, area_id="den"))
        assert "exploration.feature.guarded" not in [
            rejection.code for rejection in game.execute(TakeTreasure(feature_id="chest")).rejections
        ]


def test_the_record_refuses_a_stance_that_isnt_a_reaction():
    with pytest.raises(ValidationError):
        KeyedGroupState(monster_ids=["monster-0001"], stance="ecstatic")


def test_the_dead_dont_count_in_the_view():
    game = in_the_den()
    ids = list(game.encounter.groups[0].monster_ids)
    game.execute(PartWays())
    kill(game.combatant(ids[0]))
    assert has_condition(game.combatant(ids[0]), Condition.DEAD)
    (group,) = den_view(game).groups
    assert group.count == 2


@pytest.mark.parametrize("combat_mode", ["abstract", "tactical"])
def test_a_fight_the_party_starts_with_a_group_it_approached(combat_mode):
    game = GameSession.new(build_party(), den(), seed=7, ruleset=Ruleset(combat_mode=combat_mode))
    game.execute(EnterDungeon(dungeon_id="den"))
    for _ in range(6):
        game.execute(MoveParty(direction=EAST))
    game.execute(PartWays())
    assert game.execute(Approach()).accepted
    assert game.execute(EngageBattle()).accepted
    assert game.encounter.fought
    game.view(Visibility.PLAYER)
    game.view(Visibility.REFEREE)

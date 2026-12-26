"""Keyed areas: the session keeps their monsters, opens them on entry, sends an evading party back, and guards caches.

Issues #476, #477, and #478. Up to 2.16.0 the session kept one bit about a keyed area, whether it was resolved, and
spawned the whole group again after every arrival on an unresolved area: each step inside the area after a parley, and
each return after the party killed some of the group and left. A party that evaded stayed on the cell where it met the
monsters and could take the area's authored treasure.

The contract these tests pin:

- The first opening spawns the area's monsters and records their groups in `DungeonState.keyed_groups`. A later
  opening reuses the survivors, with their hit points and carried treasure, and spawns nothing. When no survivor is
  left, the area is resolved.
- An encounter opens when the party enters the area, which `DungeonState.entry_checked_area` records, not on a step
  inside it. A stair, a slide, the way in from town, and the first step after a `PlaceParty` count as entering.
- A party that evades or escapes a chase goes back to the cell it stepped in from, with no time and no checks.
- An authored cache in an unresolved keyed area is refused with `exploration.feature.unknown`.
- A survivor heals 1d3 hit points for each full day since the last encounter with it ended, up to its maximum.
"""

import copy
import json
from pathlib import Path

import pytest

from crawl_fixtures import DEN_REF, build_den_adventure, build_party
from osrlib.core.character import party_to_document
from osrlib.core.combat import DamageSource, deal_damage, incapacitated
from osrlib.core.effects import EFFECTS_STREAM, Condition, has_condition, kill
from osrlib.core.events import HealingAppliedEvent, HitPointsReportedEvent, Visibility
from osrlib.core.items import Coins
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.crawl.commands import (
    AddMember,
    AdvanceTime,
    BattleDeclaration,
    EndEncounter,
    EngageBattle,
    EnterDungeon,
    Evade,
    GrantCoins,
    InspectTreasure,
    MoveParty,
    PlaceParty,
    PurchaseHealing,
    RemoveTreasureTrap,
    ResolveBattleRound,
    Rest,
    SessionMode,
    SpawnMonsters,
    TakeTreasure,
    TimeUnit,
    TurnUndead,
    UseStairs,
    Wait,
)
from osrlib.crawl.dungeon import AreaTreasureSpec, Direction, KeyedEncounter, KeyedMonster, PartyLocation
from osrlib.crawl.events import EncounterStartedEvent, PartyMovedEvent
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import AreaEnteredPattern, TriggerSpec
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, replay_game, save_game, session_state
from positions_fixtures import character

EAST, WEST = Direction.EAST, Direction.WEST

SAVES = Path(__file__).parent / "saves"

FARM_SEED = 52
"""A seed on which the front rank slays two of the six goblins in three rounds and the rest stand their ground."""

WIPE_SEED = 9
"""A seed on which three hostile trolls wipe out the party in the den and all three are still standing."""

TURN_SEED = 3
"""A seed on which the cleric's first `TurnUndead` turns both skeletons."""


def goblins(stance: ReactionResult = ReactionResult.UNCERTAIN, count: int = 6) -> KeyedEncounter:
    return KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=count),), stance=stance, aware=True)


def new_game(encounter: KeyedEncounter | None = None, *, seed: int = 7, **adventure_fields) -> GameSession:
    adventure = build_den_adventure(encounter or goblins(), **adventure_fields)
    game = GameSession.new(build_party(), adventure, seed=seed)
    assert game.execute(EnterDungeon(dungeon_id="den")).accepted
    return game


def walk_to(game: GameSession, x: int):
    """Step east or west to column `x`, and return the result of the last step."""
    result = None
    while game.dungeon_state.location.position[0] != x:
        direction = EAST if game.dungeon_state.location.position[0] < x else WEST
        result = game.execute(MoveParty(direction=direction))
        assert result.accepted, result.rejections
    return result


def enter_den(game: GameSession):
    """Walk from the corridor into the den's west cell, (6, 0), and return the step's result."""
    walk_to(game, 5)
    result = game.execute(MoveParty(direction=EAST))
    assert result.accepted
    assert game.encounter is not None and game.encounter.area_ref == DEN_REF
    return result


def step_out_and_back(game: GameSession):
    """From (6, 0), step out of the den to (5, 0) and back in. Returns the result of the step back in."""
    assert game.dungeon_state.location.position == (6, 0)
    assert game.execute(MoveParty(direction=WEST)).accepted
    result = game.execute(MoveParty(direction=EAST))
    assert result.accepted
    return result


def place(game: GameSession, x: int) -> None:
    location = PartyLocation(kind="dungeon", dungeon_id="den", level_number=1, position=(x, 0), facing=EAST)
    assert game.execute(PlaceParty(location=location)).accepted


def monster_ids(game: GameSession) -> list[str]:
    return [monster_id for group in game.encounter.groups for monster_id in group.monster_ids]


def recorded_ids(game: GameSession) -> list[str]:
    return [monster_id for group in game.dungeon_state.keyed_groups[DEN_REF] for monster_id in group.monster_ids]


def started(result) -> bool:
    return any(isinstance(event, EncounterStartedEvent) for event in result.events)


def codes(result) -> list[str]:
    return [event.code for event in result.events]


def stream_states(game: GameSession) -> dict:
    return {key: state.model_dump(mode="json") for key, state in game.streams.export_states().items()}


def chest_handle(game: GameSession) -> str:
    level = next(entry for entry in game.view(Visibility.PLAYER).explored if entry.level_number == 1)
    return next(feature.id for feature in level.features if feature.kind == "treasure_cache")


def treasure_commands(handle: str) -> list:
    return [
        TakeTreasure(feature_id=handle),
        InspectTreasure(character_id="character-0002", feature_id=handle),
        RemoveTreasureTrap(character_id="character-0002", feature_id=handle),
    ]


def fight_round(game: GameSession):
    """Run one battle round: the front rank attacks the first group, closing first when it's out of reach."""
    group = game.encounter.groups[0]
    front = ("character-0001", "character-0002")

    def declarations(action: dict) -> tuple:
        return tuple(
            BattleDeclaration(character_id=member.id, target_group_id=group.id, **action)
            if member.id in front
            else BattleDeclaration(character_id=member.id, action="hold")
            for member in game.party.living_members()
        )

    result = game.execute(ResolveBattleRound(declarations=declarations({"action": "attack"})))
    if not result.accepted:
        result = game.execute(ResolveBattleRound(declarations=declarations({"action": "move", "move": "close"})))
    assert result.accepted, result.rejections
    return result


# ---------------------------------------------------------------------- #476: entering, not stepping


class TestEntering:
    def test_a_step_inside_the_area_after_a_parley_opens_nothing(self):
        game = new_game()
        enter_den(game)
        first = monster_ids(game)
        assert game.execute(EndEncounter(outcome="parley")).accepted
        for x in (7, 8, 7):
            result = walk_to(game, x)
            assert not started(result)
            assert game.mode is SessionMode.EXPLORING
        assert recorded_ids(game) == first
        assert game.dungeon_state.entry_checked_area == DEN_REF

    def test_leaving_and_coming_back_opens_it_again_with_the_same_monsters(self):
        game = new_game()
        enter_den(game)
        first = monster_ids(game)
        assert game.execute(EndEncounter(outcome="departed")).accepted
        result = step_out_and_back(game)
        assert started(result)
        assert monster_ids(game) == first
        assert len(game.monsters) == len(first)

    def test_the_first_step_after_place_party_inside_the_area_opens_it(self):
        game = new_game()
        location = PartyLocation(kind="dungeon", dungeon_id="den", level_number=1, position=(7, 0), facing=EAST)
        placed = game.execute(PlaceParty(location=location))
        assert placed.accepted and not started(placed)
        assert game.dungeon_state.entry_checked_area is None
        result = game.execute(MoveParty(direction=EAST))
        assert started(result)
        assert game.encounter.area_ref == DEN_REF

    def test_a_placement_outside_the_area_lets_the_next_step_in_open_it(self):
        game = new_game()
        enter_den(game)
        first = monster_ids(game)
        assert game.execute(EndEncounter(outcome="departed")).accepted
        place(game, 5)
        assert game.dungeon_state.entry_checked_area is None
        result = game.execute(MoveParty(direction=EAST))
        assert started(result)
        assert monster_ids(game) == first
        assert game.encounter.entered_from == (5, 0)

    def test_a_placement_back_inside_the_same_area_after_an_end_opens_nothing(self):
        game = new_game()
        enter_den(game)
        assert game.execute(EndEncounter(outcome="departed")).accepted
        place(game, 8)
        assert game.dungeon_state.entry_checked_area == DEN_REF
        assert not started(game.execute(MoveParty(direction=WEST)))

    def test_a_placement_in_town_clears_the_record(self):
        game = new_game()
        enter_den(game)
        assert game.execute(EndEncounter(outcome="parley")).accepted
        assert game.execute(PlaceParty(location=PartyLocation(kind="town"))).accepted
        assert game.dungeon_state.entry_checked_area is None

    def test_a_step_inside_after_a_placement_opens_the_area_with_no_cell_to_go_back_to(self):
        game = new_game(goblins(ReactionResult.UNCERTAIN))
        place(game, 7)
        assert started(game.execute(MoveParty(direction=EAST)))
        assert game.encounter.entered_from is None
        assert game.execute(Evade(drop="none")).accepted
        assert game.dungeon_state.location.position == (8, 0)

    def test_stairs_that_land_inside_the_area_open_it(self):
        game = new_game()
        walk_to(game, 1)
        assert game.execute(UseStairs()).accepted
        result = game.execute(UseStairs())
        assert game.dungeon_state.location.position == (7, 0)
        assert started(result)
        assert game.encounter.entered_from is None

    def test_a_wandering_encounter_inside_the_area_leaves_the_keyed_record_alone(self):
        game = new_game(wandering_chance=6)
        enter_den(game)
        assert game.execute(EndEncounter(outcome="parley")).accepted
        recorded, checked = recorded_ids(game), game.dungeon_state.entry_checked_area
        for _ in range(4):
            game.execute(Rest(kind="turn"))
            if game.encounter is not None:
                break
        assert game.encounter is not None and game.encounter.kind == "wandering"
        assert game.execute(EndEncounter(outcome="departed")).accepted
        assert recorded_ids(game) == recorded
        assert game.dungeon_state.entry_checked_area == checked
        result = game.execute(MoveParty(direction=EAST))
        assert result.accepted
        assert game.encounter is None or game.encounter.kind == "wandering"


# ---------------------------------------------------------------------- #477: the session keeps the area's monsters


def leave_after_slaying(game: GameSession, slain: int = 3, wound: int = 0):
    """In the open den encounter, slay the first `slain` goblins and wound the next one, then depart."""
    ids = monster_ids(game)
    for monster_id in ids[:slain]:
        kill(game.combatant(monster_id))
    if wound:
        deal_damage(game.combatant(ids[slain]), wound, source=DamageSource())
    assert game.execute(EndEncounter(outcome="departed")).accepted
    return ids[slain:]


class TestSurvivors:
    def test_the_survivors_come_back_with_their_hit_points_and_treasure(self):
        game = new_game()
        enter_den(game)
        treasure = copy.deepcopy(game.encounter.groups[0].member_treasure)
        survivors = leave_after_slaying(game, slain=3)
        hit_points = {monster_id: game.combatant(monster_id).current_hp for monster_id in survivors}
        result = step_out_and_back(game)
        assert started(result)
        assert monster_ids(game) == survivors
        assert {monster_id: game.combatant(monster_id).current_hp for monster_id in survivors} == hit_points
        assert game.encounter.groups[0].member_treasure == {
            monster_id: treasure[monster_id] for monster_id in survivors
        }
        assert len(game.monsters) == 6
        started_event = next(event for event in result.events if isinstance(event, EncounterStartedEvent))
        assert started_event.count == 3

    def test_a_reopening_rolls_no_count_hit_points_or_treasure(self):
        game = new_game(KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_dice="2d4"),), aware=True))
        enter_den(game)
        game.encounter.stance = "uncertain"  # goblins that part calm would open no encounter
        leave_after_slaying(game, slain=1)
        assert game.execute(MoveParty(direction=WEST)).accepted
        before = stream_states(game)
        assert started(game.execute(MoveParty(direction=EAST)))
        after = stream_states(game)
        for stream in ("wandering", "monster_spawn", "treasure"):
            assert after[stream] == before[stream], stream

    def test_when_no_survivor_is_left_the_area_is_resolved(self):
        game = new_game(goblins(count=2))
        enter_den(game)
        for monster_id in monster_ids(game):
            kill(game.combatant(monster_id))
        assert game.execute(EndEncounter(outcome="departed")).accepted
        assert DEN_REF in game.dungeon_state.resolved_encounters
        assert DEN_REF not in game.dungeon_state.keyed_groups
        assert not started(step_out_and_back(game))

    def test_farming_is_closed(self):
        """Slay some, leave, save and load, come back: the same survivors, no experience or loot twice."""
        game = new_game(goblins(ReactionResult.INDIFFERENT), seed=FARM_SEED)
        enter_den(game)
        assert game.execute(EngageBattle()).accepted
        group = game.encounter.groups[0]
        for _ in range(3):
            fight_round(game)
        slain = [
            monster_id for monster_id in group.monster_ids if has_condition(game.combatant(monster_id), Condition.DEAD)
        ]
        assert len(slain) == 2 and not group.fleeing
        survivors = [monster_id for monster_id in group.monster_ids if monster_id not in slain]
        treasure = {monster_id: group.member_treasure[monster_id] for monster_id in survivors}
        hit_points = {monster_id: game.combatant(monster_id).current_hp for monster_id in survivors}
        assert game.execute(EndEncounter(outcome="departed")).accepted
        assert sorted(record.monster_id for record in game.defeated_monsters) == sorted(slain)
        assert game.execute(TakeTreasure(feature_id="pile")).accepted
        assert game.execute(MoveParty(direction=WEST)).accepted

        game = load_game(json.loads(json.dumps(save_game(game))))
        result = game.execute(MoveParty(direction=EAST))
        assert started(result)
        assert monster_ids(game) == survivors
        assert {monster_id: game.combatant(monster_id).current_hp for monster_id in survivors} == hit_points
        assert game.encounter.groups[0].member_treasure == treasure
        assert len(game.monsters) == 6
        # A second departure pays nothing more for the goblins already slain.
        assert game.execute(EndEncounter(outcome="departed")).accepted
        assert sorted(record.monster_id for record in game.defeated_monsters) == sorted(slain)
        assert game.dungeon_state.piles.get("cell:den:1:6,0") is None

        replayed = replay_game(
            FARM_SEED, party_to_document(build_party().members), game.adventure, Ruleset(), list(game.command_log)
        )
        assert session_state(replayed) == session_state(game)

    def test_a_group_that_joined_the_keyed_encounter_isnt_the_areas(self):
        game = new_game(goblins(count=2))
        enter_den(game)
        keyed = monster_ids(game)
        assert game.execute(SpawnMonsters(template_id="orc", count_fixed=2, distance_feet=60)).accepted
        assert len(game.encounter.groups) == 2
        for monster_id in keyed:
            kill(game.combatant(monster_id))
        assert game.execute(EndEncounter(outcome="departed")).accepted
        # The orcs still stand, but the area's own monsters are all slain.
        assert DEN_REF in game.dungeon_state.resolved_encounters
        assert DEN_REF not in game.dungeon_state.keyed_groups

    def test_survivors_of_a_joined_group_dont_join_the_record(self):
        game = new_game(goblins(count=2))
        enter_den(game)
        keyed = monster_ids(game)
        assert game.execute(SpawnMonsters(template_id="orc", count_fixed=2, distance_feet=60)).accepted
        assert game.execute(EndEncounter(outcome="departed")).accepted
        assert recorded_ids(game) == keyed
        assert started(step_out_and_back(game))
        assert monster_ids(game) == keyed

    def test_effects_on_a_survivor_end_with_the_encounter_and_a_fled_monster_stays_gone(self):
        game = new_game(goblins(count=3))
        enter_den(game)
        group = game.encounter.groups[0]
        asleep = group.monster_ids[0]
        game.ledger.attach(
            _sleep_definition(),
            asleep,
            clock=game.clock,
            allocator=game.allocator,
            registry=game.registry(),
        )
        assert has_condition(game.combatant(asleep), Condition.ASLEEP)
        assert game.execute(EndEncounter(outcome="departed")).accepted
        assert not has_condition(game.combatant(asleep), Condition.ASLEEP)
        assert game.ledger.active_on(asleep) == []
        assert started(step_out_and_back(game))
        assert asleep in monster_ids(game)
        assert not has_condition(game.combatant(asleep), Condition.ASLEEP)

    def test_a_fleeing_group_is_routed_and_doesnt_come_back(self):
        game = new_game(goblins(count=3))
        enter_den(game)
        game.encounter.groups[0].fleeing = True  # the group failed its morale check
        assert game.execute(EndEncounter(outcome="departed")).accepted
        assert DEN_REF in game.dungeon_state.resolved_encounters
        assert not started(step_out_and_back(game))


def _sleep_definition():
    from osrlib.core.effects import EffectDefinition

    return EffectDefinition(kind="test_sleep", condition=Condition.ASLEEP, duration_unit="turn", duration_amount=10)


# ---------------------------------------------------------------------- natural healing between visits


class TestHealing:
    def wounded_and_away(self, wound: int):
        game = new_game(goblins(count=2))
        enter_den(game)
        target = monster_ids(game)[0]
        monster = game.combatant(target)
        deal_damage(monster, min(wound, monster.current_hp - 1), source=DamageSource())
        assert game.execute(EndEncounter(outcome="departed")).accepted
        assert game.execute(MoveParty(direction=WEST)).accepted
        return game, target

    def test_a_survivor_heals_one_to_three_for_each_full_day(self):
        game, target = self.wounded_and_away(wound=1)
        game.combatant(target).current_hp = 1
        game.combatant(target).max_hp = 20
        assert game.execute(AdvanceTime(n=2, unit=TimeUnit.DAY)).accepted
        assert game.execute(AdvanceTime(n=12, unit=TimeUnit.TURN)).accepted  # half a day doesn't count
        before = game.streams.get(EFFECTS_STREAM).export_state()
        result = game.execute(MoveParty(direction=EAST))
        assert started(result)
        healed = game.combatant(target).current_hp - 1
        assert 2 <= healed <= 6
        assert game.streams.get(EFFECTS_STREAM).export_state() != before
        # The players didn't see the wounds close: only the referee's hit point reports go out.
        assert not any(isinstance(event, HealingAppliedEvent) for event in result.events)
        reports = [event for event in result.events if isinstance(event, HitPointsReportedEvent)]
        assert len(reports) == 2 and all(event.visibility is Visibility.REFEREE for event in reports)

    def test_less_than_a_day_heals_nothing_and_draws_nothing(self):
        game, target = self.wounded_and_away(wound=2)
        hit_points = game.combatant(target).current_hp
        assert game.execute(AdvanceTime(n=100, unit=TimeUnit.TURN)).accepted
        before = game.streams.get(EFFECTS_STREAM).export_state()
        assert started(game.execute(MoveParty(direction=EAST)))
        assert game.combatant(target).current_hp == hit_points
        assert game.streams.get(EFFECTS_STREAM).export_state() == before

    def test_a_long_absence_stops_rolling_at_the_maximum(self):
        game, target = self.wounded_and_away(wound=1)
        monster = game.combatant(target)
        monster.max_hp, monster.current_hp = 7, 1
        assert game.execute(AdvanceTime(n=28, unit=TimeUnit.DAY)).accepted
        result = game.execute(MoveParty(direction=EAST))
        assert game.combatant(target).current_hp == 7
        reports = [event for event in result.events if isinstance(event, HitPointsReportedEvent)]
        assert 2 <= len(reports) <= 6


# ---------------------------------------------------------------------- #478: the party that gets away leaves


class TestGettingAway:
    def test_an_evading_party_goes_back_to_the_cell_it_came_from(self):
        game = new_game(goblins(ReactionResult.UNCERTAIN))
        enter_den(game)
        first = monster_ids(game)
        assert game.encounter.entered_from == (5, 0)
        result = game.execute(Evade(drop="none"))
        assert codes(result)[-1] == "exploration.party.moved"
        moved = result.events[-1]
        assert isinstance(moved, PartyMovedEvent) and (moved.x, moved.y, moved.facing) == (5, 0, "west")
        assert game.dungeon_state.location.position == (5, 0)
        assert game.dungeon_state.entry_checked_area is None
        assert game.mode is SessionMode.EXPLORING
        refused = game.execute(TakeTreasure(feature_id="chest"))
        assert not refused.accepted
        result = game.execute(MoveParty(direction=EAST))
        assert started(result)
        assert monster_ids(game) == first

    def test_the_move_back_takes_no_time_and_runs_no_checks(self):
        game = new_game(goblins(ReactionResult.UNCERTAIN))
        enter_den(game)
        reference = copy.deepcopy(game)
        evaded = game.execute(Evade(drop="none"))
        from osrlib.crawl import encounter as encounter_module

        encounter_module.end_encounter(reference, "parley")
        assert game.clock.rounds == reference.clock.rounds
        assert stream_states(game) == stream_states(reference)
        assert [
            code for code in codes(evaded) if code.startswith(("exploration.trap", "treasure.", "encounter.started"))
        ] == []

    def test_a_chase_the_party_escapes_ends_with_the_party_outside(self):
        game = new_game(
            KeyedEncounter(
                monsters=(KeyedMonster(template_id="orc", count_fixed=3),), stance=ReactionResult.HOSTILE, aware=True
            ),
            seed=1,
        )
        enter_den(game)
        assert game.execute(Evade(drop="none")).accepted
        assert game.encounter.pursuit is not None
        while game.mode is SessionMode.ENCOUNTER:
            result = game.execute(Wait())
        assert "encounter.pursuit.escaped" in codes(result)
        assert game.dungeon_state.location.position == (5, 0)
        assert len(recorded_ids(game)) == 3

    def test_a_chase_that_catches_the_party_leaves_it_where_it_was(self):
        game = new_game(
            KeyedEncounter(
                monsters=(KeyedMonster(template_id="normal_wolf", count_fixed=2),),
                stance=ReactionResult.HOSTILE,
                aware=True,
            )
        )
        enter_den(game)
        result = game.execute(Evade(drop="none"))
        assert result.accepted
        while game.mode is SessionMode.ENCOUNTER:
            result = game.execute(Wait())
        assert "encounter.pursuit.caught" in codes(result)
        assert game.mode is SessionMode.BATTLE
        assert game.dungeon_state.location.position == (6, 0)
        assert game.encounter.entered_from == (5, 0)

    def test_a_battle_retreat_that_turns_into_a_chase_ends_outside(self):
        game = new_game(
            KeyedEncounter(
                monsters=(KeyedMonster(template_id="orc", count_fixed=3),), stance=ReactionResult.HOSTILE, aware=True
            ),
            seed=1,
        )
        enter_den(game)
        assert game.execute(EngageBattle()).accepted
        retreat = tuple(
            BattleDeclaration(character_id=member.id, action="move", move="retreat")
            for member in game.party.living_members()
        )
        assert game.execute(ResolveBattleRound(declarations=retreat)).accepted
        assert game.mode is SessionMode.ENCOUNTER and game.encounter.pursuit is not None
        while game.mode is SessionMode.ENCOUNTER:
            result = game.execute(Wait())
        assert "encounter.ended" in codes(result)
        assert game.dungeon_state.location.position == (5, 0)

    def test_a_party_that_came_by_the_stairs_stays_and_the_chest_stays_guarded(self):
        game = new_game(goblins(ReactionResult.UNCERTAIN))
        walk_to(game, 1)
        assert game.execute(UseStairs()).accepted
        assert started(game.execute(UseStairs()))
        assert game.execute(Evade(drop="none")).accepted
        assert game.dungeon_state.location.position == (7, 0)
        for command in treasure_commands(chest_handle(game)):
            assert [rejection.code for rejection in game.execute(command).rejections] == ["exploration.feature.guarded"]


# ---------------------------------------------------------------------- every way an encounter in the area ends


class TestEndings:
    @pytest.mark.parametrize("outcome", ["parley", "departed"])
    def test_a_referee_close_keeps_the_survivors_and_the_party_where_it_is(self, outcome):
        game = new_game()
        enter_den(game)
        ids = monster_ids(game)
        assert game.execute(EndEncounter(outcome=outcome)).accepted
        assert recorded_ids(game) == ids
        assert all(group.ended_round == game.clock.rounds for group in game.dungeon_state.keyed_groups[DEN_REF])
        assert game.dungeon_state.location.position == (6, 0)
        assert DEN_REF not in game.dungeon_state.resolved_encounters

    @pytest.mark.parametrize("outcome", ["parley", "departed"])
    def test_resolve_area_clears_the_record(self, outcome):
        game = new_game()
        enter_den(game)
        assert game.execute(EndEncounter(outcome=outcome, resolve_area=True)).accepted
        assert DEN_REF not in game.dungeon_state.keyed_groups
        assert game.dungeon_state.resolved_encounters == [DEN_REF]
        assert game.dungeon_state.location.position == (6, 0)
        assert not started(step_out_and_back(game))

    def test_victory_resolves_the_area(self):
        game = new_game(goblins(count=2))
        enter_den(game)
        assert game.execute(EngageBattle()).accepted
        for monster_id in monster_ids(game):
            kill(game.combatant(monster_id))
        hold = tuple(BattleDeclaration(character_id=member.id, action="hold") for member in game.party.living_members())
        result = game.execute(ResolveBattleRound(declarations=hold))
        assert "battle.ended.victory" in codes(result)
        assert DEN_REF in game.dungeon_state.resolved_encounters
        assert DEN_REF not in game.dungeon_state.keyed_groups
        assert game.dungeon_state.location.position == (6, 0)

    def test_turning_every_monster_resolves_the_area(self):
        game = new_game(
            KeyedEncounter(
                monsters=(KeyedMonster(template_id="skeleton", count_fixed=2),),
                stance=ReactionResult.INDIFFERENT,
                aware=True,
            ),
            seed=TURN_SEED,
        )
        enter_den(game)
        result = game.execute(TurnUndead(character_id="character-0003"))
        assert "encounter.ended" in codes(result)
        assert DEN_REF in game.dungeon_state.resolved_encounters
        assert DEN_REF not in game.dungeon_state.keyed_groups
        assert game.dungeon_state.location.position == (6, 0)

    def test_a_trigger_that_ends_the_encounter_keeps_the_survivors(self):
        trigger = TriggerSpec(
            id="toll",
            when=AreaEnteredPattern(dungeon_id="den", level_number=1, area_id="den"),
            consequences=(EndEncounter(outcome="parley"),),
        )
        game = GameSession.new(build_party(), build_den_adventure(goblins(), triggers=(trigger,)), seed=7)
        game.register_listener(Interpreter(game))
        assert game.execute(EnterDungeon(dungeon_id="den")).accepted
        walk_to(game, 6)
        assert game.encounter is None
        assert len(recorded_ids(game)) == 6
        assert game.dungeon_state.location.position == (6, 0)
        assert not started(walk_to(game, 8))


# ---------------------------------------------------------------------- the guarded chest


class TestGuardedTreasure:
    @pytest.mark.parametrize("stance", [ReactionResult.INDIFFERENT, ReactionResult.FRIENDLY])
    def test_the_chest_is_refused_while_the_monsters_remain(self, stance):
        game = new_game(goblins(stance))
        enter_den(game)
        assert game.execute(EndEncounter(outcome="parley")).accepted
        walk_to(game, 7)
        handle = chest_handle(game)
        view = game.view(Visibility.PLAYER)
        assert view.features_here == (handle,)
        chest = next(feature for entry in view.explored for feature in entry.features if feature.id == handle)
        assert chest.guarded
        guarded = [rejection.code for rejection in chest.inspect_rejections["character-0002"]]
        assert guarded == ["exploration.feature.guarded"]
        assert [rejection.code for rejection in chest.remove_trap_rejections["character-0002"]] == guarded
        for command in treasure_commands(handle):
            before, streams = session_state(game), stream_states(game)
            result = game.execute(command)
            assert [rejection.code for rejection in result.rejections] == ["exploration.feature.guarded"]
            assert stream_states(game) == streams
            state = session_state(game)
            state["run"].pop("command_log"), before["run"].pop("command_log")
            assert state == before

    def test_the_chest_opens_up_once_the_area_is_resolved(self):
        game = new_game()
        enter_den(game)
        assert game.execute(EndEncounter(outcome="parley", resolve_area=True)).accepted
        walk_to(game, 7)
        handle = chest_handle(game)
        assert game.view(Visibility.PLAYER).features_here == (handle,)
        assert game.execute(TakeTreasure(feature_id=handle)).accepted


class TestRolledAreaTreasure:
    def test_the_areas_rolled_treasure_is_guarded_too(self):
        adventure = build_den_adventure(goblins())
        level = adventure.dungeons[0].levels[0]
        den = level.areas[0].model_copy(update={"treasure": AreaTreasureSpec(letters=("A",))})
        level = level.model_copy(update={"areas": (den,)})
        dungeon = adventure.dungeons[0].model_copy(update={"levels": (level, *adventure.dungeons[0].levels[1:])})
        game = GameSession.new(build_party(), adventure.model_copy(update={"dungeons": (dungeon,)}), seed=7)
        assert game.execute(EnterDungeon(dungeon_id="den")).accepted
        enter_den(game)
        assert any(cache.origin == "area" for cache in game.dungeon_state.generated_caches.values())
        assert game.execute(EndEncounter(outcome="departed")).accepted
        level_view = next(entry for entry in game.view(Visibility.PLAYER).explored if entry.level_number == 1)
        handle = next(feature.id for feature in level_view.features if feature.kind == "generated_cache")
        assert game.view(Visibility.PLAYER).features_here == (handle,)
        refused = game.execute(TakeTreasure(feature_id=handle))
        assert [rejection.code for rejection in refused.rejections] == ["exploration.feature.guarded"]
        assert game.execute(MoveParty(direction=WEST)).accepted
        assert started(game.execute(MoveParty(direction=EAST)))
        assert game.execute(EndEncounter(outcome="parley", resolve_area=True)).accepted
        assert handle in game.view(Visibility.PLAYER).features_here
        assert game.execute(TakeTreasure(feature_id=handle)).accepted


class TestPartyWipedOut:
    def wiped(self) -> GameSession:
        encounter = KeyedEncounter(
            monsters=(KeyedMonster(template_id="troll", count_fixed=3),), stance=ReactionResult.HOSTILE, aware=True
        )
        game = new_game(encounter, seed=WIPE_SEED)
        enter_den(game)
        if game.mode is SessionMode.ENCOUNTER:
            assert game.execute(EngageBattle()).accepted
        for _ in range(40):
            if game.mode is not SessionMode.BATTLE:
                break
            group = game.encounter.groups[0]
            declarations = tuple(
                BattleDeclaration(character_id=member.id, action="attack", target_group_id=group.id)
                for member in game.party.living_members()
                if not incapacitated(member)
            )
            game.execute(ResolveBattleRound(declarations=declarations))
        assert game.mode is SessionMode.GAME_OVER
        return game

    def test_the_survivors_are_recorded_and_their_effects_end(self):
        game = self.wiped()
        groups = game.dungeon_state.keyed_groups[DEN_REF]
        assert [monster_id for group in groups for monster_id in group.monster_ids] == [
            "monster-0001",
            "monster-0002",
            "monster-0003",
        ]
        assert all(group.ended_round == game.clock.rounds for group in groups)
        for monster_id in recorded_ids(game):
            assert game.ledger.active_on(monster_id) == []
        hit_points = {monster_id: game.combatant(monster_id).current_hp for monster_id in recorded_ids(game)}
        assert game.execute(AdvanceTime(n=10, unit=TimeUnit.TURN)).accepted
        assert {monster_id: game.combatant(monster_id).current_hp for monster_id in recorded_ids(game)} == hit_points

    def test_a_referee_who_resumes_play_finds_the_same_trolls(self):
        game = self.wiped()
        survivors = recorded_ids(game)
        # A fallen party goes back only once one of its own has been brought back.
        lead = game.party.members[0].id
        for command in (
            PlaceParty(location=PartyLocation(kind="town")),
            GrantCoins(character_id=lead, coins=Coins(gp=1500)),
            PurchaseHealing(character_id=lead, service="raise_dead"),
            AddMember(character=character("Newt", "fighter", hp=50)),
        ):
            assert game.execute(command).accepted
        place(game, 5)
        result = game.execute(MoveParty(direction=EAST))
        assert started(result)
        assert monster_ids(game) == survivors


# ---------------------------------------------------------------------- what the players see


class TestPlayerView:
    def test_the_player_view_names_no_monster_of_an_area_the_party_left(self):
        game = new_game()
        enter_den(game)
        ids = monster_ids(game)
        assert game.execute(EndEncounter(outcome="departed")).accepted
        walk_to(game, 2)
        text = game.view(Visibility.PLAYER).model_dump_json()
        assert "keyed_groups" not in text and "entry_checked_area" not in text
        assert not any(monster_id in text for monster_id in ids)
        assert "keyed_groups" in game.view(Visibility.REFEREE).model_dump_json()


# ---------------------------------------------------------------------- saves


class TestSaves:
    def test_the_record_survives_a_save_and_load(self):
        game = new_game()
        enter_den(game)
        assert game.execute(EndEncounter(outcome="departed")).accepted
        restored = load_game(json.loads(json.dumps(save_game(game))))
        assert restored.dungeon_state.keyed_groups == game.dungeon_state.keyed_groups
        assert restored.dungeon_state.entry_checked_area == DEN_REF

    @pytest.mark.parametrize(
        ("edit", "message"),
        [
            (
                lambda state: state["keyed_groups"].update({"den:1:nowhere": [{"monster_ids": ["monster-0001"]}]}),
                "keyed_groups key",
            ),
            (lambda state: state["keyed_groups"][DEN_REF][0]["monster_ids"].append("monster-9999"), "monster-9999"),
            (lambda state: state.update({"entry_checked_area": "den:1:nowhere"}), "entry_checked_area"),
        ],
    )
    def test_a_save_whose_record_names_nothing_is_refused(self, edit, message):
        game = new_game()
        enter_den(game)
        assert game.execute(EndEncounter(outcome="departed")).accepted
        document = json.loads(json.dumps(save_game(game)))
        edit(document["payload"]["adventure_state"]["dungeon"])
        with pytest.raises(ContentValidationError, match=message):
            load_game(document)

    def test_a_2_16_0_save_inside_an_unresolved_area_opens_the_encounter_once(self):
        document = json.loads((SAVES / "keyed_area_parleyed_2.16.0.json").read_text())
        assert document["engine_version"] == "2.16.0"
        game = load_game(document)
        assert game.dungeon_state.keyed_groups == {} and game.dungeon_state.entry_checked_area is None
        assert game.dungeon_state.location.position == (6, 0)
        old_ids = set(game.monsters)
        result = game.execute(MoveParty(direction=EAST))
        assert started(result)
        assert set(monster_ids(game)).isdisjoint(old_ids), "a 2.16.0 save has no record, so a new group spawns"
        assert recorded_ids(game) == monster_ids(game)
        assert game.encounter.entered_from is None, "the step that opened it was inside the area"
        assert game.execute(EndEncounter(outcome="parley")).accepted
        assert not started(walk_to(game, 8))

    def test_a_2_16_0_save_in_the_middle_of_the_encounter_ends_sensibly(self):
        document = json.loads((SAVES / "keyed_area_mid_encounter_2.16.0.json").read_text())
        assert document["engine_version"] == "2.16.0"
        game = load_game(document)
        assert game.mode is SessionMode.ENCOUNTER and game.encounter.entered_from is None
        assert game.execute(Evade(drop="none")).accepted
        # With no cell recorded, the party stays, and the session records nothing for the area, as in 2.16.0.
        assert game.dungeon_state.location.position == (6, 0)
        assert DEN_REF not in game.dungeon_state.keyed_groups
        assert game.dungeon_state.entry_checked_area == DEN_REF
        assert not started(walk_to(game, 7))
        assert game.execute(MoveParty(direction=WEST)).accepted
        result = game.execute(MoveParty(direction=WEST))
        assert result.accepted
        result = game.execute(MoveParty(direction=EAST))
        assert started(result)
        assert recorded_ids(game) == monster_ids(game)

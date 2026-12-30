"""The authoring fields of a keyed encounter, and the guards and stances they set.

Issues #483, #484, #488, #495, #553, and #587. Each section names its issue.
"""

from crawl_fixtures import DEN_REF, build_den_adventure, build_party
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import Visibility
from osrlib.core.tables import ReactionResult
from osrlib.core.treasure import TREASURE_STREAM
from osrlib.crawl.commands import (
    BattleDeclaration,
    EndEncounter,
    EnterDungeon,
    MoveParty,
    ResolveBattleRound,
    SessionMode,
)
from osrlib.crawl.dungeon import Direction, KeyedEncounter, KeyedMonster
from osrlib.crawl.gates import FlagEqualsCondition
from osrlib.crawl.session import GameSession

EAST, WEST = Direction.EAST, Direction.WEST


def goblins(**fields) -> KeyedEncounter:
    fields.setdefault("stance", ReactionResult.INDIFFERENT)
    fields.setdefault("aware", True)
    count = fields.pop("count", 6)
    return KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=count),), **fields)


def new_game(encounter: KeyedEncounter | None = None, *, seed: int = 7, **adventure_fields) -> GameSession:
    game = GameSession.new(build_party(), build_den_adventure(encounter or goblins(), **adventure_fields), seed=seed)
    assert game.execute(EnterDungeon(dungeon_id="den")).accepted
    return game


def walk_to(game: GameSession, x: int):
    result = None
    while game.dungeon_state.location.position[0] != x:
        direction = EAST if game.dungeon_state.location.position[0] < x else WEST
        result = game.execute(MoveParty(direction=direction))
        assert result.accepted, result.rejections
    return result


def enter_den(game: GameSession):
    walk_to(game, 5)
    result = game.execute(MoveParty(direction=EAST))
    assert result.accepted
    return result


def stream_state(game: GameSession, key: str):
    return game.streams.get(key).export_state()


# ---------------------------------------------------------------------- #488: carried treasure


class TestCarriedTreasure:
    def test_by_default_the_monsters_carry_what_their_treasure_type_rolls(self):
        game = new_game(goblins(hoard=False))
        enter_den(game)
        assert game.encounter.groups[0].member_treasure

    def test_with_it_off_the_monsters_carry_nothing_and_draw_nothing(self):
        game = new_game(goblins(hoard=False, carried_treasure=False))
        walk_to(game, 5)
        before = stream_state(game, TREASURE_STREAM)
        enter_den(game)
        assert game.encounter is not None
        assert game.encounter.groups[0].member_treasure == {}
        assert game.encounter.groups[0].group_treasure is None
        assert stream_state(game, TREASURE_STREAM) == before

    def test_with_it_off_the_lair_hoard_is_still_rolled(self):
        game = new_game(goblins(carried_treasure=False))
        result = enter_den(game)
        assert "treasure.hoard.generated" in [event.code for event in result.events]

    def test_slain_monsters_with_no_carried_treasure_drop_nothing(self):
        from osrlib.core.effects import kill

        game = new_game(goblins(hoard=False, carried_treasure=False, count=2))
        enter_den(game)
        for monster_id in game.encounter.groups[0].monster_ids:
            kill(game.combatant(monster_id))
        result = game.execute(EndEncounter(outcome="departed"))
        assert "encounter.loot.dropped" not in [event.code for event in result.events]
        assert DEN_REF in game.dungeon_state.resolved_encounters
        assert not game.view(Visibility.PLAYER).piles


# ---------------------------------------------------------------------- #483: a conditional encounter


def flag_is(value: str = "home"):
    from osrlib.crawl.gates import FlagEqualsCondition

    return FlagEqualsCondition(key="den.home", value=value)


def set_flag(game: GameSession, value: str = "home") -> None:
    from osrlib.crawl.commands import SetFlag

    assert game.execute(SetFlag(key="den.home", value=value)).accepted


def chest_handle(game: GameSession) -> str:
    level = next(entry for entry in game.view(Visibility.PLAYER).explored if entry.level_number == 1)
    return next(feature.id for feature in level.features if feature.kind == "treasure_cache")


def all_streams(game: GameSession) -> dict:
    return {key: state.model_dump(mode="json") for key, state in game.streams.export_states().items()}


class TestRequires:
    def test_when_the_condition_fails_nobody_is_home(self):
        game = new_game(goblins(requires=flag_is()))
        walk_to(game, 5)
        before = all_streams(game)
        result = enter_den(game)
        assert game.encounter is None
        assert "encounter.started" not in [event.code for event in result.events]
        assert DEN_REF not in game.dungeon_state.keyed_groups
        assert DEN_REF not in game.dungeon_state.resolved_encounters
        assert game.dungeon_state.entry_checked_area == DEN_REF
        assert all_streams(game) == before
        assert not game.monsters

    def test_with_nobody_home_the_chest_isnt_guarded(self):
        game = new_game(goblins(requires=flag_is()))
        enter_den(game)
        walk_to(game, 7)
        assert game.view(Visibility.PLAYER).features_here == (chest_handle(game),)

    def test_the_monsters_are_met_when_it_holds_on_a_later_entry(self):
        game = new_game(goblins(requires=flag_is()))
        enter_den(game)
        set_flag(game)
        assert game.encounter is None, "the condition is read when the party enters"
        assert game.execute(MoveParty(direction=WEST)).accepted
        result = game.execute(MoveParty(direction=EAST))
        assert "encounter.started" in [event.code for event in result.events]
        assert len(game.encounter.groups[0].monster_ids) == 6

    def test_survivors_are_away_while_it_fails_and_back_when_it_holds(self):
        game = new_game(goblins(requires=flag_is()))
        set_flag(game)
        enter_den(game)
        game.encounter.stance = "uncertain"  # goblins that part calm would open no encounter
        first = list(game.encounter.groups[0].monster_ids)
        assert game.execute(EndEncounter(outcome="departed")).accepted
        set_flag(game, "away")
        assert game.execute(MoveParty(direction=WEST)).accepted
        assert game.execute(MoveParty(direction=EAST)).accepted
        assert game.encounter is None
        assert DEN_REF not in game.dungeon_state.resolved_encounters
        walk_to(game, 7)
        assert game.view(Visibility.PLAYER).features_here == (chest_handle(game),)
        set_flag(game)
        walk_to(game, 5)
        assert game.execute(MoveParty(direction=EAST)).accepted
        assert game.encounter.groups[0].monster_ids == first

    def test_an_item_condition(self):
        from osrlib.crawl.commands import GrantItem
        from osrlib.crawl.gates import HasItemCondition

        game = new_game(goblins(requires=HasItemCondition(item_id="holy_water")))
        enter_den(game)
        assert game.encounter is None
        assert game.execute(MoveParty(direction=WEST)).accepted
        assert game.execute(GrantItem(character_id="character-0001", item_id="holy_water")).accepted
        assert game.execute(MoveParty(direction=EAST)).accepted
        assert game.encounter is not None

    def test_an_effect_condition(self):
        from osrlib.crawl.commands import GrantItem, LightSource
        from osrlib.crawl.gates import EffectActiveCondition

        game = new_game(goblins(requires=EffectActiveCondition(kind="light")))
        enter_den(game)
        assert game.encounter is None
        assert game.execute(MoveParty(direction=WEST)).accepted
        for item_id in ("torch", "tinder_box"):
            assert game.execute(GrantItem(character_id="character-0001", item_id=item_id)).accepted
        lit = game.execute(LightSource(character_id="character-0001", item_id="torch", until_lit=True))
        assert "exploration.light.lit" in [event.code for event in lit.events]
        assert game.execute(MoveParty(direction=EAST)).accepted
        assert game.encounter is not None

    def test_a_condition_that_consumes_is_refused(self):
        import pytest
        from pydantic import ValidationError

        from osrlib.crawl.gates import HasItemCondition

        with pytest.raises(ValidationError, match="consumes"):
            goblins(requires=HasItemCondition(item_id="holy_water", consumes=True))

    def test_an_unknown_item_is_refused_when_the_session_starts(self):
        import pytest

        from osrlib.crawl.gates import HasItemCondition
        from osrlib.errors import ContentValidationError

        adventure = build_den_adventure(goblins(requires=HasItemCondition(item_id="no_such_thing")))
        with pytest.raises(ContentValidationError, match="no_such_thing"):
            GameSession.new(build_party(), adventure, seed=7)


# ---------------------------------------------------------------------- #483: listed hit points


class TestListedHitPoints:
    def test_each_monster_gets_its_listed_hit_points_and_nothing_is_drawn(self):
        from osrlib.core.monsters import MONSTER_SPAWN_STREAM

        line = KeyedMonster(template_id="goblin", count_fixed=4, hit_points=(3, 5, 5, 7))
        game = new_game(KeyedEncounter(monsters=(line,), stance=ReactionResult.INDIFFERENT, aware=True))
        walk_to(game, 5)
        before = stream_state(game, MONSTER_SPAWN_STREAM)
        enter_den(game)
        monsters = [game.combatant(monster_id) for monster_id in game.encounter.groups[0].monster_ids]
        assert [(monster.current_hp, monster.max_hp) for monster in monsters] == [(3, 3), (5, 5), (5, 5), (7, 7)]
        assert stream_state(game, MONSTER_SPAWN_STREAM) == before
        assert len(game.encounter.groups) == 1

    def test_a_value_above_what_the_hit_dice_roll_is_taken_as_printed(self):
        line = KeyedMonster(template_id="goblin", count_fixed=1, hit_points=(15,))
        game = new_game(KeyedEncounter(monsters=(line,), stance=ReactionResult.INDIFFERENT, aware=True))
        enter_den(game)
        assert game.combatant(game.encounter.groups[0].monster_ids[0]).max_hp == 15

    def test_the_line_is_refused_when_it_cant_be_played(self):
        import pytest
        from pydantic import ValidationError

        for fields in (
            dict(count_fixed=3, hit_points=(3, 5)),
            dict(count_dice="1d4", hit_points=(3,)),
            dict(count_fixed=1, hit_points=(0,)),
            dict(count_fixed=1, hit_points=(1000,)),
        ):
            with pytest.raises(ValidationError):
                KeyedMonster(template_id="goblin", **fields)

    def test_the_session_spawn_refuses_a_wrong_number_of_values_at_no_cost(self):
        import pytest

        game = new_game()
        before = all_streams(game)
        with pytest.raises(ValueError, match="hit_points"):
            game.spawn("goblin", 2, hit_points=(3,))
        assert all_streams(game) == before and not game.monsters


# ---------------------------------------------------------------------- #483: ResolveArea


def resolve(game: GameSession, area_id: str = "den", *, dungeon_id: str = "den"):
    from osrlib.crawl.commands import ResolveArea

    return game.execute(ResolveArea(dungeon_id=dungeon_id, level_number=1, area_id=area_id))


def save_text(game: GameSession) -> str:
    import json

    from osrlib.persistence import save_game

    document = save_game(game)
    payload = document["payload"]
    payload["run"].pop("command_log"), payload["run"].pop("event_log")
    return json.dumps(document, sort_keys=True)


class TestResolveArea:
    def test_an_unmet_area_is_resolved_and_nothing_spawns(self):
        from osrlib.crawl.events import AreaResolvedEvent

        game = new_game()
        result = resolve(game)
        assert result.accepted
        assert list(result.events) == [AreaResolvedEvent(area_ref=DEN_REF)]
        assert result.events[0].visibility is Visibility.REFEREE
        assert game.dungeon_state.resolved_encounters == [DEN_REF]
        enter_den(game)
        assert game.encounter is None and not game.monsters
        walk_to(game, 7)
        assert game.view(Visibility.PLAYER).features_here == (chest_handle(game),)

    def test_a_met_area_forgets_its_monsters_which_stay_in_the_session(self):
        game = new_game()
        enter_den(game)
        ids = list(game.encounter.groups[0].monster_ids)
        assert game.execute(EndEncounter(outcome="parley")).accepted
        result = resolve(game)
        assert result.events[0].forgotten_monster_ids == tuple(ids)
        assert DEN_REF not in game.dungeon_state.keyed_groups
        assert set(ids) <= set(game.monsters)
        walk_to(game, 7)
        assert chest_handle(game) in game.view(Visibility.PLAYER).features_here

    def test_resolving_again_is_accepted_and_changes_nothing(self):
        game = new_game()
        assert resolve(game).accepted
        before = save_text(game)
        result = resolve(game)
        assert result.accepted and result.events == ()
        assert save_text(game) == before

    def test_it_is_refused_while_the_areas_encounter_is_open(self):
        game = new_game()
        enter_den(game)
        before = save_text(game)
        result = resolve(game)
        assert [rejection.code for rejection in result.rejections] == ["session.area.encounter_open"]
        assert save_text(game) == before

    def test_an_open_encounter_from_elsewhere_doesnt_stop_it(self):
        from osrlib.crawl.commands import SpawnMonsters

        game = new_game()
        walk_to(game, 3)
        assert game.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=30)).accepted
        assert resolve(game).accepted

    def test_unknown_places_and_an_area_with_no_encounter_are_refused(self):
        game = new_game(goblins())
        before = save_text(game)
        assert resolve(game, dungeon_id="nowhere").rejections[0].code == "session.command.unknown_location"
        assert resolve(game, "nowhere").rejections[0].code == "session.command.unknown_area"
        assert save_text(game) == before

    def test_an_area_with_no_encounter_is_refused(self):
        adventure = build_den_adventure(goblins())
        level = adventure.dungeons[0].levels[0]
        den = level.areas[0].model_copy(update={"encounter": None})
        level = level.model_copy(update={"areas": (den,)})
        dungeon = adventure.dungeons[0].model_copy(update={"levels": (level, *adventure.dungeons[0].levels[1:])})
        game = GameSession.new(build_party(), adventure.model_copy(update={"dungeons": (dungeon,)}), seed=7)
        result = resolve(game)
        assert [rejection.code for rejection in result.rejections] == ["session.area.no_encounter"]

    def test_it_is_legal_in_every_mode_but_returning(self):
        from osrlib.crawl.commands import ResolveArea, SessionMode

        assert ResolveArea.allowed_modes == frozenset(SessionMode) - {SessionMode.RETURNING}

    def test_a_trigger_resolves_the_room_before_the_party_reaches_it(self):
        from osrlib.crawl.commands import ResolveArea, SetFlag
        from osrlib.crawl.interpreter import Interpreter
        from osrlib.crawl.triggers import FlagSetPattern, TriggerSpec

        trigger = TriggerSpec(
            id="freed",
            when=FlagSetPattern(key="den.freed", value=True),
            consequences=(ResolveArea(dungeon_id="den", level_number=1, area_id="den"),),
        )
        game = GameSession.new(build_party(), build_den_adventure(goblins(), triggers=(trigger,)), seed=7)
        game.register_listener(Interpreter(game))
        assert game.execute(EnterDungeon(dungeon_id="den")).accepted
        assert game.execute(SetFlag(key="den.freed", value=True)).accepted
        assert DEN_REF in game.dungeon_state.resolved_encounters
        enter_den(game)
        assert game.encounter is None

    def test_an_authored_consequence_must_name_an_area_with_an_encounter(self):
        import pytest

        from osrlib.crawl.commands import ResolveArea
        from osrlib.crawl.triggers import FlagSetPattern, TriggerSpec
        from osrlib.errors import ContentValidationError

        for dungeon_id, level_number, area_id, named in (
            ("den", 1, "nowhere", "nowhere"),
            ("elsewhere", 1, "den", "elsewhere"),
            ("den", 3, "den", "level 3"),
        ):
            trigger = TriggerSpec(
                id="freed",
                when=FlagSetPattern(key="den.freed", value=True),
                consequences=(ResolveArea(dungeon_id=dungeon_id, level_number=level_number, area_id=area_id),),
            )
            with pytest.raises(ContentValidationError, match=named):
                GameSession.new(build_party(), build_den_adventure(goblins(), triggers=(trigger,)), seed=7)

    def test_the_players_see_no_event(self):
        game = new_game()
        result = resolve(game)
        assert result.events and all(event.visibility is Visibility.REFEREE for event in result.events)


# ---------------------------------------------------------------------- #484: stance, awareness, and a fixed stance


def spawn(game: GameSession, **fields):
    from osrlib.crawl.commands import SpawnMonsters

    fields.setdefault("template_id", "goblin")
    fields.setdefault("count_fixed", 3)
    fields.setdefault("distance_feet", 60)
    return game.execute(SpawnMonsters(**fields))


def surprise_rolls(result) -> dict:
    return {event.side: event.roll for event in result.events if event.code == "encounter.surprise.rolled"}


class TestSpawnedStanceAndAwareness:
    def test_a_spawned_group_takes_the_stance_it_is_given(self):
        for seed in range(1, 6):
            game = new_game(seed=seed)
            walk_to(game, 3)
            result = spawn(game, stance=ReactionResult.INDIFFERENT)
            assert game.encounter.stance == "indifferent"
            assert "encounter.reaction.rolled" not in [event.code for event in result.events]

    def test_aware_monsters_roll_no_surprise(self):
        game = new_game()
        walk_to(game, 3)
        result = spawn(game, stance=ReactionResult.INDIFFERENT, aware=True)
        assert surprise_rolls(result)["monsters"] is None

    def test_an_aware_party_rolls_no_surprise_and_is_not_surprised(self):
        game = new_game()
        walk_to(game, 3)
        result = spawn(game, stance=ReactionResult.HOSTILE, party_aware=True)
        assert surprise_rolls(result)["party"] is None
        assert not game.encounter.party_surprised

    def test_a_keyed_party_aware_room_never_surprises_the_party(self):
        for seed in range(1, 13):
            game = new_game(goblins(stance=ReactionResult.HOSTILE, aware=True, party_aware=True), seed=seed)
            result = enter_den(game)
            assert surprise_rolls(result)["party"] is None
            assert game.mode.value == "encounter", "the players get their decision before a fight"

    def test_stance_fixed_needs_a_stance(self):
        import pytest
        from pydantic import ValidationError

        from osrlib.crawl.commands import SpawnMonsters

        with pytest.raises(ValidationError, match="stance_fixed"):
            KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=1),), stance_fixed=True)
        with pytest.raises(ValidationError, match="stance_fixed"):
            SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=30, stance_fixed=True)


class TestFixedStance:
    def parley(self, game: GameSession):
        from osrlib.crawl.commands import Parley

        return game.execute(Parley(character_id="character-0001"))

    def test_a_parley_is_accepted_rolls_nothing_and_changes_nothing(self):
        from osrlib.crawl.events import ParleyAnsweredEvent
        from osrlib.crawl.session import ENCOUNTER_STREAM

        game = new_game(goblins(stance=ReactionResult.INDIFFERENT, stance_fixed=True))
        enter_den(game)
        before, rounds, encounter_round = stream_state(game, ENCOUNTER_STREAM), game.clock.rounds, game.encounter.round
        result = self.parley(game)
        assert result.accepted
        assert isinstance(result.events[0], ParleyAnsweredEvent)
        assert (result.events[0].stance, result.events[0].changed) == ("indifferent", False)
        assert result.events[0].visibility is Visibility.PLAYER
        assert stream_state(game, ENCOUNTER_STREAM) == before
        assert game.encounter.stance == "indifferent"
        assert game.encounter.round == encounter_round + 1 and game.clock.rounds == rounds + 1

    def test_waiting_on_a_fixed_uncertain_stance_rolls_no_reaction(self):
        from osrlib.crawl.commands import Wait
        from osrlib.crawl.session import ENCOUNTER_STREAM

        game = new_game(goblins(stance=ReactionResult.UNCERTAIN, stance_fixed=True, party_aware=True))
        enter_den(game)
        before = stream_state(game, ENCOUNTER_STREAM)
        result = game.execute(Wait())
        assert result.accepted
        assert all(event.code != "encounter.reaction.rolled" for event in result.events)
        assert game.encounter.stance == "uncertain"
        assert stream_state(game, ENCOUNTER_STREAM) == before

    def test_a_hostile_fixed_stance_still_attacks_at_its_deadline(self):
        game = new_game(goblins(stance=ReactionResult.HOSTILE, stance_fixed=True, party_aware=True))
        enter_den(game)
        for _ in range(3):
            if game.mode.value != "encounter":
                break
            self.parley(game)
        assert game.mode.value == "battle"

    def test_the_view_and_the_rejections_dont_give_it_away(self):
        fixed = new_game(goblins(stance=ReactionResult.INDIFFERENT, stance_fixed=True))
        loose = new_game(goblins(stance=ReactionResult.INDIFFERENT))
        for game in (fixed, loose):
            enter_den(game)
        assert fixed.view(Visibility.PLAYER) == loose.view(Visibility.PLAYER)

    def test_survivors_keep_the_fixed_stance_on_a_return_visit(self):
        game = new_game(goblins(stance=ReactionResult.HOSTILE, stance_fixed=True, party_aware=True))
        enter_den(game)
        assert game.execute(EndEncounter(outcome="departed")).accepted
        assert game.execute(MoveParty(direction=WEST)).accepted
        assert game.execute(MoveParty(direction=EAST)).accepted
        assert game.encounter.stance_fixed and game.encounter.stance == "hostile"

    def test_a_spawned_group_can_fix_its_stance(self):
        game = new_game()
        walk_to(game, 3)
        spawn(game, stance=ReactionResult.FRIENDLY, stance_fixed=True)
        result = self.parley(game)
        assert result.events[0].code == "encounter.parley.answered"
        assert game.encounter.stance == "friendly"

    def test_a_save_from_the_middle_of_a_fixed_encounter_keeps_it(self):
        import json

        from osrlib.persistence import load_game, save_game

        game = new_game(goblins(stance=ReactionResult.INDIFFERENT, stance_fixed=True))
        enter_den(game)
        restored = load_game(json.loads(json.dumps(save_game(game))))
        assert self.parley(restored).events[0].code == "encounter.parley.answered"


# ---------------------------------------------------------------------- #553: monsters that always attack


class TestAlwaysAttacks:
    def test_the_zombie_and_the_minotaur_are_the_built_in_templates_marked(self):
        from osrlib.data import load_monsters

        marked = sorted(template.id for template in load_monsters().monsters if template.always_attacks)
        assert marked == ["minotaur", "zombie"]

    def test_spawned_zombies_attack_at_once_with_no_reaction_roll(self):
        for seed in range(1, 9):
            game = new_game(seed=seed)
            walk_to(game, 3)
            result = spawn(game, template_id="zombie", count_fixed=2, distance_feet=60)
            codes = [event.code for event in result.events]
            assert "encounter.reaction.rolled" not in codes
            assert game.encounter.stance == "attacks" and game.encounter.stance_fixed
            assert game.mode.value in ("battle", "game_over") and "battle.started" in codes

    def test_surprised_zombies_give_the_party_its_free_round(self):
        seen = set()
        for seed in range(1, 40):
            game = new_game(seed=seed)
            walk_to(game, 3)
            spawn(game, template_id="zombie", count_fixed=2, distance_feet=60)
            if game.encounter.monsters_surprised and not game.encounter.party_surprised:
                seen.add("monsters surprised")
                # The surprised zombies hold for the party's free round.
                assert game.battle is not None and game.battle.monsters_hold_rounds == 1
        assert seen

    def test_an_authors_stance_wins(self):
        from osrlib.crawl.commands import Parley

        game = new_game(
            KeyedEncounter(
                monsters=(KeyedMonster(template_id="zombie", count_fixed=2),),
                stance=ReactionResult.INDIFFERENT,
                aware=True,
            )
        )
        enter_den(game)
        assert game.encounter.stance == "indifferent" and not game.encounter.stance_fixed
        result = game.execute(Parley(character_id="character-0001"))
        assert "encounter.reaction.rolled" in [event.code for event in result.events]

    def test_a_mixed_group_rolls_its_reaction(self):
        game = new_game(
            KeyedEncounter(
                monsters=(
                    KeyedMonster(template_id="zombie", count_fixed=2),
                    KeyedMonster(template_id="goblin", count_fixed=1),
                ),
                aware=True,
            )
        )
        result = enter_den(game)
        assert "encounter.reaction.rolled" in [event.code for event in result.events]

    def test_a_template_saved_without_the_marker_loads_without_it(self):
        from osrlib.core.monsters import MonsterTemplate
        from osrlib.data import load_monsters

        document = load_monsters().get("zombie").model_dump(mode="json")
        document.pop("always_attacks")
        assert MonsterTemplate.model_validate(document).always_attacks is False


# ---------------------------------------------------------------------- #495: the distance


def opened_distance(game: GameSession) -> int:
    return game.encounter.groups[0].distance_feet


class TestKeyedDistance:
    def test_a_rolled_distance_is_capped_by_the_room_not_the_corridor(self):
        distances = set()
        for seed in range(1, 40):
            game = new_game(goblins(), seed=seed)
            enter_den(game)
            distances.add(opened_distance(game))
        assert max(distances) == 20, distances

    def test_a_party_that_came_up_the_stairs_into_the_middle_meets_them_within_a_cell(self):
        from osrlib.crawl.commands import UseStairs

        for seed in range(1, 12):
            game = new_game(goblins(), seed=seed)
            walk_to(game, 1)
            assert game.execute(UseStairs()).accepted
            assert game.execute(UseStairs()).accepted
            assert game.encounter is not None and opened_distance(game) == 10

    def test_an_area_that_bends_round_a_corner_reaches_its_far_end(self):
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.dungeon import AreaSpec, DungeonSpec, Edge, EdgeKind, LevelSpec, edge_key

        open_edges = [((0, 0), EAST), ((1, 0), Direction.SOUTH), ((1, 1), Direction.SOUTH), ((1, 2), EAST)]
        open_edges.append(((2, 2), EAST))
        hall = AreaSpec(id="hall", cells=((1, 0), (1, 1), (1, 2), (2, 2), (3, 2)), encounter=goblins())
        level = LevelSpec(
            number=1,
            width=4,
            height=3,
            entrance=(0, 0),
            edges={edge_key(cell, side): Edge(kind=EdgeKind.OPEN) for cell, side in open_edges},
            areas=(hall,),
        )
        adventure = Adventure(
            name="Bend",
            town=TownSpec(name="Town", travel_turns={"bend": 1}),
            dungeons=(DungeonSpec(id="bend", name="Bend", levels=(level,)),),
        )
        distances = set()
        for seed in range(1, 40):
            game = GameSession.new(build_party(), adventure, seed=seed)
            assert game.execute(EnterDungeon(dungeon_id="bend")).accepted
            assert game.execute(MoveParty(direction=EAST)).accepted
            distances.add(opened_distance(game))
        assert max(distances) == 20, distances

    def test_an_author_can_fix_the_distance_and_nothing_is_rolled_for_it(self):
        from osrlib.crawl.session import ENCOUNTER_STREAM

        rolled = new_game(goblins())
        fixed = new_game(goblins(distance_feet=10))
        for game in (rolled, fixed):
            enter_den(game)
        assert opened_distance(fixed) == 10
        draws = {
            name: game.streams.get(ENCOUNTER_STREAM).export_state().model_dump(mode="json")
            for name, game in (("rolled", rolled), ("fixed", fixed))
        }
        assert draws["rolled"] != draws["fixed"]

    def test_an_authored_distance_beyond_the_room_is_capped_at_its_extent(self):
        game = new_game(goblins(distance_feet=60))
        enter_den(game)
        assert opened_distance(game) == 20

    def test_the_fixed_distance_is_bounded(self):
        import pytest
        from pydantic import ValidationError

        for value in (-10, 130):
            with pytest.raises(ValidationError):
                goblins(distance_feet=value)


# ---------------------------------------------------------------------- #587: a guarded cache, and an opt-out


def den_with(encounter: KeyedEncounter | None, *, chest_guarded: bool = True):
    adventure = build_den_adventure(goblins())
    level = adventure.dungeons[0].levels[0]
    den = level.areas[0]
    chest = den.features[0].model_copy(update={"guarded": chest_guarded})
    den = den.model_copy(update={"encounter": encounter, "features": (chest,)})
    level = level.model_copy(update={"areas": (den,)})
    dungeon = adventure.dungeons[0].model_copy(update={"levels": (level, *adventure.dungeons[0].levels[1:])})
    return adventure.model_copy(update={"dungeons": (dungeon,)})


def chest_view(game: GameSession):
    handle = chest_handle(game)
    level = next(entry for entry in game.view(Visibility.PLAYER).explored if entry.level_number == 1)
    return next(feature for feature in level.features if feature.id == handle)


def codes_of(result) -> list[str]:
    return [rejection.code for rejection in result.rejections]


class TestGuardedCache:
    def met_and_parleyed(self, **chest) -> GameSession:
        game = GameSession.new(build_party(), den_with(goblins(), **chest), seed=7)
        assert game.execute(EnterDungeon(dungeon_id="den")).accepted
        enter_den(game)
        assert game.execute(EndEncounter(outcome="parley")).accepted
        walk_to(game, 7)
        return game

    def test_a_cache_the_met_monsters_guard_is_listed_as_guarded_and_refused(self):
        from osrlib.crawl.commands import InspectTreasure, RemoveTreasureTrap, TakeTreasure

        game = self.met_and_parleyed()
        handle = chest_handle(game)
        assert game.view(Visibility.PLAYER).features_here == (handle,)
        chest = chest_view(game)
        assert chest.guarded
        assert codes_of_tuple(chest.inspect_rejections["character-0002"]) == ["exploration.feature.guarded"]
        before = save_text(game)
        for command in (
            TakeTreasure(feature_id=handle),
            InspectTreasure(character_id="character-0002", feature_id=handle),
            RemoveTreasureTrap(character_id="character-0002", feature_id=handle),
        ):
            assert codes_of(game.execute(command)) == ["exploration.feature.guarded"]
        assert save_text(game) == before

    def test_an_author_can_say_a_cache_isnt_the_monsters(self):
        from osrlib.crawl.commands import TakeTreasure

        game = self.met_and_parleyed(chest_guarded=False)
        assert not chest_view(game).guarded
        assert game.execute(TakeTreasure(feature_id=chest_handle(game))).accepted

    def test_the_opt_out_is_refused_where_it_means_nothing(self):
        import pytest
        from pydantic import ValidationError

        from osrlib.crawl.dungeon import FeatureSpec
        from osrlib.errors import ContentValidationError

        with pytest.raises(ValidationError, match="guarded"):
            FeatureSpec(id="statue", kind="custom", guarded=False)
        with pytest.raises(ContentValidationError, match="guarded"):
            GameSession.new(build_party(), den_with(None, chest_guarded=False), seed=7)


def codes_of_tuple(rejections) -> list[str]:
    return [rejection.code for rejection in rejections]


class TestUnmetRoomLooksEmpty:
    """A pair of worlds: the same room with monsters the party hasn't met, and with none, each entered by PlaceParty."""

    def placed(self, encounter: KeyedEncounter | None) -> GameSession:
        from osrlib.crawl.commands import PlaceParty
        from osrlib.crawl.dungeon import PartyLocation

        game = GameSession.new(build_party(), den_with(encounter), seed=7)
        location = PartyLocation(kind="dungeon", dungeon_id="den", level_number=1, position=(7, 0), facing=EAST)
        assert game.execute(PlaceParty(location=location)).accepted
        return game

    def test_the_player_views_are_identical(self):
        with_monsters, without = self.placed(goblins()), self.placed(None)
        assert with_monsters.view(Visibility.PLAYER) == without.view(Visibility.PLAYER)
        assert not chest_view(with_monsters).guarded

    def test_the_commands_answer_the_same(self):
        from osrlib.crawl.commands import InspectTreasure, RemoveTreasureTrap, TakeTreasure

        with_monsters, without = self.placed(goblins()), self.placed(None)
        handle = chest_handle(without)
        assert chest_handle(with_monsters) == handle
        for command in (
            RemoveTreasureTrap(character_id="character-0002", feature_id=handle),
            InspectTreasure(character_id="character-0002", feature_id=handle),
            TakeTreasure(feature_id=handle),
        ):
            first, second = with_monsters.execute(command), without.execute(command)
            assert (first.accepted, first.rejections) == (second.accepted, second.rejections)
            assert first.events == second.events
        assert with_monsters.view(Visibility.PLAYER) == without.view(Visibility.PLAYER)

    def test_the_step_that_opens_the_encounter_is_where_they_part(self):
        with_monsters, without = self.placed(goblins()), self.placed(None)
        assert with_monsters.execute(MoveParty(direction=EAST)).accepted
        assert without.execute(MoveParty(direction=EAST)).accepted
        assert with_monsters.encounter is not None and without.encounter is None


# ---------------------------------------------------------------------- saves from 2.16.0


class TestOldSaves:
    def load(self, name: str) -> GameSession:
        import json
        from pathlib import Path

        from osrlib.persistence import load_game

        document = json.loads((Path(__file__).parent / "saves" / f"keyed_area_{name}_2.16.0.json").read_text())
        assert document["engine_version"] == "2.16.0"
        return load_game(document)

    def test_an_encounter_saved_by_2_16_0_has_no_fixed_stance(self):
        from osrlib.crawl.commands import Parley

        game = self.load("mid_encounter")
        assert not game.encounter.stance_fixed
        result = game.execute(Parley(character_id=game.party.members[0].id))
        assert "encounter.reaction.rolled" in [event.code for event in result.events]

    def test_a_2_16_0_party_inside_a_room_it_has_no_record_of_isnt_kept_from_the_chest(self):
        from osrlib.crawl.commands import TakeTreasure

        game = self.load("parleyed")
        assert DEN_REF not in game.dungeon_state.keyed_groups
        from osrlib.crawl.commands import PlaceParty
        from osrlib.crawl.dungeon import PartyLocation

        location = PartyLocation(kind="dungeon", dungeon_id="den", level_number=1, position=(7, 0), facing=EAST)
        assert game.execute(PlaceParty(location=location)).accepted
        handle = chest_handle(game)
        assert not chest_view(game).guarded
        assert game.execute(TakeTreasure(feature_id=handle)).accepted


# ---------------------------------------------------------------------- requires holds for the party's stay


def requires_game(condition, stance: ReactionResult = ReactionResult.INDIFFERENT) -> GameSession:
    return new_game(goblins(stance=stance, count=2, requires=condition), seed=3)


class TestRequiresHoldsForTheStay:
    def test_a_entered_while_away_then_it_turns_true_inside(self):
        game = requires_game(flag_is())
        walk_to(game, 7)
        assert game.encounter is None
        set_flag(game)
        assert not chest_view(game).guarded
        walk_to(game, 8)
        assert game.encounter is None, "the monsters are away for the rest of the stay"
        walk_to(game, 7)
        from osrlib.crawl.commands import TakeTreasure

        assert game.execute(TakeTreasure(feature_id=chest_handle(game))).accepted

    def test_b_met_left_and_back_while_away_then_it_turns_true_inside(self):
        from osrlib.crawl.commands import Evade, TakeTreasure

        game = requires_game(flag_is(), stance=ReactionResult.UNCERTAIN)
        set_flag(game)
        enter_den(game)
        assert game.execute(Evade(drop="none")).accepted
        set_flag(game, "away")
        walk_to(game, 7)
        assert game.encounter is None and not chest_view(game).guarded
        set_flag(game)
        assert not chest_view(game).guarded, "nobody came home during the stay"
        assert game.execute(TakeTreasure(feature_id=chest_handle(game))).accepted

    def test_c_met_friendly_goblins_and_the_condition_turns_false_inside(self):
        from osrlib.crawl.commands import TakeTreasure

        game = requires_game(flag_is(), stance=ReactionResult.FRIENDLY)
        set_flag(game)
        enter_den(game)
        assert game.execute(EndEncounter(outcome="parley")).accepted
        walk_to(game, 7)
        assert chest_view(game).guarded
        set_flag(game, "away")
        assert chest_view(game).guarded, "the goblins the players just saw are still there"
        result = game.execute(TakeTreasure(feature_id=chest_handle(game)))
        assert [rejection.code for rejection in result.rejections] == ["exploration.feature.guarded"]

    def test_d_dropping_the_item_the_condition_reads_frees_nothing(self):
        from osrlib.crawl.commands import DropItems, GrantItem, TakeTreasure
        from osrlib.crawl.gates import HasItemCondition

        game = requires_game(HasItemCondition(item_id="lantern"), stance=ReactionResult.FRIENDLY)
        member = game.party.members[0].id
        assert game.execute(GrantItem(character_id=member, item_id="lantern")).accepted
        enter_den(game)
        assert game.execute(EndEncounter(outcome="parley")).accepted
        walk_to(game, 7)
        assert game.execute(DropItems(character_id=member, item_ids=("lantern",))).accepted
        assert chest_view(game).guarded
        result = game.execute(TakeTreasure(feature_id=chest_handle(game)))
        assert [rejection.code for rejection in result.rejections] == ["exploration.feature.guarded"]

    def test_the_latch_survives_a_save_and_clears_on_leaving(self):
        import json

        from osrlib.persistence import load_game, save_game

        game = requires_game(flag_is())
        walk_to(game, 7)
        assert game.dungeon_state.entry_found_away == DEN_REF
        restored = load_game(json.loads(json.dumps(save_game(game))))
        assert restored.dungeon_state.entry_found_away == DEN_REF
        set_flag(restored)
        walk_to(restored, 5)
        assert restored.dungeon_state.entry_found_away is None
        assert restored.execute(MoveParty(direction=EAST)).accepted
        assert restored.encounter is not None


class TestListeningAndRequires:
    def listen(self, game: GameSession):
        from osrlib.crawl.commands import ListenAtDoor

        return game.execute(ListenAtDoor(character_id="character-0002", direction=EAST))

    def door_den(self, encounter: KeyedEncounter | None):
        """The den behind a door on (5, 0)'s east side, so the party can listen at it."""
        from osrlib.crawl.dungeon import DoorSpec, Edge, EdgeKind, edge_key

        adventure = den_with(encounter)
        level = adventure.dungeons[0].levels[0]
        edges = dict(level.edges)
        edges[edge_key((5, 0), EAST)] = Edge(kind=EdgeKind.DOOR, door=DoorSpec())
        level = level.model_copy(update={"edges": edges})
        dungeon = adventure.dungeons[0].model_copy(update={"levels": (level, *adventure.dungeons[0].levels[1:])})
        return adventure.model_copy(update={"dungeons": (dungeon,)})

    def lit_game(self, encounter: KeyedEncounter | None, seed: int) -> GameSession:
        from osrlib.crawl.commands import GrantItem, LightSource

        game = GameSession.new(build_party(), self.door_den(encounter), seed=seed)
        assert game.execute(EnterDungeon(dungeon_id="den")).accepted
        for item_id in ("torch", "tinder_box"):
            assert game.execute(GrantItem(character_id="character-0001", item_id=item_id)).accepted
        game.execute(LightSource(character_id="character-0001", item_id="torch", until_lit=True))
        walk_to(game, 5)
        return game

    def results(self, encounter: KeyedEncounter | None, seed: int) -> tuple:
        game = self.lit_game(encounter, seed)
        result = self.listen(game)
        return result.accepted, [event.code for event in result.events], game.view(Visibility.PLAYER)

    def test_monsters_that_are_away_are_as_silent_as_an_empty_room(self):
        away = goblins(count=2, requires=flag_is())
        for seed in range(1, 25):
            assert self.results(away, seed) == self.results(None, seed)

    def test_monsters_that_are_home_can_be_heard(self):
        home = goblins(count=2)
        heard = [self.results(home, seed)[1][-1] for seed in range(1, 25)]
        assert "exploration.listen.heard" in heard

    def test_only_silent_undead_surviving_makes_no_noise(self):
        from osrlib.core.effects import kill

        mixed = KeyedEncounter(
            monsters=(
                KeyedMonster(template_id="goblin", count_fixed=1),
                KeyedMonster(template_id="skeleton", count_fixed=1),
            ),
            stance=ReactionResult.INDIFFERENT,
            aware=True,
        )
        heard = []
        for seed in range(1, 25):
            game = self.lit_game(mixed, seed)
            from osrlib.crawl.commands import OpenDoor

            for _ in range(10):
                game.execute(OpenDoor(direction=EAST))
                if game.execute(MoveParty(direction=EAST)).accepted:
                    break
            assert game.encounter is not None
            goblin = game.encounter.groups[0].monster_ids[0]
            kill(game.combatant(goblin))
            assert game.execute(EndEncounter(outcome="departed")).accepted
            assert game.execute(MoveParty(direction=WEST)).accepted
            from osrlib.crawl.commands import CloseDoor

            game.execute(CloseDoor(direction=EAST))
            heard.append(self.listen(game).events[-1].code)
        assert set(heard) == {"exploration.listen.silent"}


# ---------------------------------------------------------------------- requires with the newer condition types


class TestRequiresWithNegationAndCounts:
    def increment(self, game: GameSession, by: int = 1) -> None:
        from osrlib.crawl.commands import IncrementFlag

        assert game.execute(IncrementFlag(key="den.slain", by=by)).accepted

    def test_a_negated_condition_keeps_the_monsters_home_until_the_flag_is_set(self):
        from osrlib.crawl.gates import FlagEqualsCondition

        game = requires_game(FlagEqualsCondition(key="den.freed", value=True, negate=True))
        enter_den(game)
        assert game.encounter is not None, "an unset flag doesn't equal True, so the negation holds"
        assert game.execute(EndEncounter(outcome="departed")).accepted
        assert game.execute(MoveParty(direction=WEST)).accepted
        from osrlib.crawl.commands import SetFlag

        assert game.execute(SetFlag(key="den.freed", value=True)).accepted
        assert game.execute(MoveParty(direction=EAST)).accepted
        assert game.encounter is None and game.dungeon_state.entry_found_away == DEN_REF

    def test_a_negated_condition_holds_for_the_stay_too(self):
        from osrlib.crawl.commands import SetFlag, TakeTreasure
        from osrlib.crawl.gates import FlagEqualsCondition

        game = requires_game(FlagEqualsCondition(key="den.freed", value=True, negate=True), ReactionResult.FRIENDLY)
        enter_den(game)
        assert game.execute(EndEncounter(outcome="parley")).accepted
        walk_to(game, 7)
        assert game.execute(SetFlag(key="den.freed", value=True)).accepted
        assert chest_view(game).guarded, "the goblins the players can see are still home"
        result = game.execute(TakeTreasure(feature_id=chest_handle(game)))
        assert [rejection.code for rejection in result.rejections] == ["exploration.feature.guarded"]

    def test_a_count_brings_the_monsters_home_once_it_is_reached(self):
        from osrlib.crawl.gates import FlagAtLeastCondition

        game = requires_game(FlagAtLeastCondition(key="den.slain", value=2))
        self.increment(game)
        enter_den(game)
        assert game.encounter is None
        self.increment(game)
        assert game.encounter is None, "the answer holds for the stay"
        assert game.execute(MoveParty(direction=WEST)).accepted
        assert game.execute(MoveParty(direction=EAST)).accepted
        assert game.encounter is not None

    def test_a_negated_count_sends_them_away_once_it_is_reached(self):
        from osrlib.crawl.gates import FlagAtLeastCondition

        game = requires_game(FlagAtLeastCondition(key="den.slain", value=3, negate=True))
        enter_den(game)
        assert game.encounter is not None
        assert game.execute(EndEncounter(outcome="departed")).accepted
        assert game.execute(MoveParty(direction=WEST)).accepted
        self.increment(game, by=3)
        assert game.execute(MoveParty(direction=EAST)).accepted
        assert game.encounter is None
        walk_to(game, 7)
        assert not chest_view(game).guarded

    def test_an_item_named_only_in_requires_doesnt_keep_a_member_in_the_party(self):
        from osrlib.crawl.commands import GrantItem, RemoveMember
        from osrlib.crawl.gates import HasItemCondition

        game = requires_game(HasItemCondition(item_id="holy_water"))
        leaving = game.party.members[1].id
        assert game.execute(GrantItem(character_id=leaving, item_id="holy_water")).accepted
        assert game.execute(RemoveMember(character_id=leaving)).accepted


# ---------------------------------------------------------------------- a retreat from zombies in a keyed area


class TestRetreatFromZombies:
    def test_the_party_outruns_them_and_goes_back_out(self):
        zombies = KeyedEncounter(monsters=(KeyedMonster(template_id="zombie", count_fixed=2),), aware=True)
        outcomes = set()
        for seed in range(1, 30):
            game = new_game(zombies, seed=seed)
            enter_den(game)
            if game.mode is not SessionMode.BATTLE:
                continue
            ids = list(game.encounter.groups[0].monster_ids)
            retreat = tuple(
                BattleDeclaration(character_id=member.id, action="move", move="retreat")
                for member in game.party.living_members()
            )
            result = game.execute(ResolveBattleRound(declarations=retreat))
            if game.mode is not SessionMode.EXPLORING:
                continue
            codes = [event.code for event in result.events]
            ended = [event for event in result.events if event.code == "encounter.ended"]
            assert ended and ended[0].outcome == "evaded", codes
            assert game.dungeon_state.location.position == (5, 0)
            assert game.dungeon_state.entry_checked_area is None
            assert game.dungeon_state.entry_found_away is None
            standing = [
                monster_id for monster_id in ids if not has_condition(game.combatant(monster_id), Condition.DEAD)
            ]
            assert recorded_den_ids(game) == standing
            assert game.execute(MoveParty(direction=EAST)).accepted
            assert game.encounter is not None and game.encounter.groups[0].monster_ids == standing
            outcomes.add("evaded")
        assert outcomes == {"evaded"}


def recorded_den_ids(game: GameSession) -> list[str]:
    return [
        monster_id for group in game.dungeon_state.keyed_groups.get(DEN_REF, ()) for monster_id in group.monster_ids
    ]


# ---------------------------------------------------------------------- every entry decides the latch


def two_rooms(b_encounter: KeyedEncounter | None, a_encounter: KeyedEncounter | None, *, triggers: tuple = ()):
    """Two keyed rooms side by side, entered from the west.

    ```text
        x:  0    1   |2    3  |4    5  |6
            ENT  cor D[B   B*][A   A*] cor
    ```

    B covers (2, 0) and (3, 0) with a chest on (3, 0), and A covers (4, 0) and (5, 0) with a chest on (5, 0). B and A
    share an open edge, so the party can cross straight from one into the other, and a door stands on (1, 0)'s east.
    """
    from osrlib.core.items import Coins
    from osrlib.crawl.adventure import Adventure, TownSpec
    from osrlib.crawl.dungeon import AreaSpec, DoorSpec, DungeonSpec, Edge, EdgeKind, FeatureSpec, LevelSpec, edge_key

    edges = {edge_key((x, 0), EAST): Edge(kind=EdgeKind.OPEN) for x in range(6)}
    edges[edge_key((1, 0), EAST)] = Edge(kind=EdgeKind.DOOR, door=DoorSpec())

    def room(area_id: str, cells, chest_cell, encounter):
        chest = FeatureSpec(id=f"{area_id}chest", kind="treasure_cache", description=area_id, cell=chest_cell)
        chest = chest.model_copy(update={"coins": Coins(gp=10)})
        return AreaSpec(id=area_id, name=area_id, cells=cells, encounter=encounter, features=(chest,))

    level = LevelSpec(
        number=1,
        width=7,
        height=1,
        edges=edges,
        entrance=(0, 0),
        areas=(room("b", ((2, 0), (3, 0)), (3, 0), b_encounter), room("a", ((4, 0), (5, 0)), (5, 0), a_encounter)),
    )
    return Adventure(
        name="Two rooms",
        town=TownSpec(name="Town", travel_turns={"w": 1}),
        dungeons=(DungeonSpec(id="w", name="W", levels=(level,)),),
        triggers=triggers,
    )


def room_chest(game: GameSession, description: str):
    level = next(entry for entry in game.view(Visibility.PLAYER).explored if entry.level_number == 1)
    return next(feature for feature in level.features if feature.description == description)


def two_room_game(adventure, seed: int = 3) -> GameSession:
    game = GameSession.new(build_party(), adventure, seed=seed)
    assert game.execute(EnterDungeon(dungeon_id="w")).accepted
    return game


def through_the_door(game: GameSession) -> None:
    from osrlib.crawl.commands import OpenDoor

    assert game.execute(MoveParty(direction=EAST)).accepted
    for _ in range(10):
        game.execute(OpenDoor(direction=EAST))
        if game.execute(MoveParty(direction=EAST)).accepted:
            return
    raise AssertionError("the door never opened")


class TestEveryEntryDecidesTheLatch:
    def test_an_evasion_back_into_a_room_whose_monsters_are_away_keeps_them_away(self):
        from osrlib.crawl.commands import Evade, SetFlag, TakeTreasure

        home = FlagEqualsCondition(key="b.home", value=True)
        b_goblins = KeyedEncounter(
            monsters=(KeyedMonster(template_id="goblin", count_fixed=2),),
            stance=ReactionResult.FRIENDLY,
            aware=True,
            requires=home,
        )
        a_goblins = goblins(stance=ReactionResult.UNCERTAIN, count=2)
        for seed in range(1, 15):
            game = two_room_game(two_rooms(b_goblins, a_goblins), seed)
            assert game.execute(SetFlag(key="b.home", value=True)).accepted
            through_the_door(game)
            assert game.encounter is not None
            assert game.execute(EndEncounter(outcome="parley")).accepted
            assert game.execute(MoveParty(direction=WEST)).accepted
            assert game.execute(SetFlag(key="b.home", value=False)).accepted
            assert game.execute(MoveParty(direction=EAST)).accepted and game.encounter is None
            assert game.execute(MoveParty(direction=EAST)).accepted
            assert not room_chest(game, "b").guarded
            assert game.execute(MoveParty(direction=EAST)).accepted
            if game.encounter is None:
                continue
            assert game.execute(Evade(drop="none")).accepted
            if game.dungeon_state.location.position != (3, 0):
                continue
            assert game.dungeon_state.entry_found_away == "w:1:b", "the move back decided B's monsters are away"
            assert not room_chest(game, "b").guarded
            assert game.execute(TakeTreasure(feature_id=room_chest(game, "b").id)).accepted
            return
        raise AssertionError("no seed evades from A back into B")

    def test_an_evasion_back_into_a_room_whose_monsters_are_home_meets_them_on_the_next_step(self):
        from osrlib.crawl.commands import Evade

        b_goblins = goblins(stance=ReactionResult.UNCERTAIN, count=2)
        a_goblins = goblins(stance=ReactionResult.UNCERTAIN, count=2)
        adventure = two_rooms(b_goblins, a_goblins)
        from osrlib.crawl.commands import PlaceParty
        from osrlib.crawl.dungeon import PartyLocation

        for seed in range(1, 15):
            game = two_room_game(adventure, seed)
            location = PartyLocation(kind="dungeon", dungeon_id="w", level_number=1, position=(3, 0), facing=EAST)
            assert game.execute(PlaceParty(location=location)).accepted
            assert game.execute(MoveParty(direction=EAST)).accepted and game.encounter.area_ref == "w:1:a"
            assert game.execute(Evade(drop="none")).accepted
            if game.dungeon_state.location.position != (3, 0):
                continue
            # B's monsters are home and unmet. No check runs on the move back, so B is left unrecorded and nothing
            # guards its chest until the party's next step inside meets them.
            assert game.dungeon_state.entry_checked_area is None
            assert not room_chest(game, "b").guarded
            assert game.execute(MoveParty(direction=WEST)).accepted
            assert game.encounter is not None and game.encounter.area_ref == "w:1:b"
            return
        raise AssertionError("no seed evades from A back into B")

    def test_after_a_placement_the_monsters_the_party_met_count_as_home_until_its_first_step(self):
        from osrlib.crawl.commands import DropItems, GrantItem, PlaceParty, TakeTreasure
        from osrlib.crawl.dungeon import PartyLocation
        from osrlib.crawl.gates import HasItemCondition

        b_goblins = KeyedEncounter(
            monsters=(KeyedMonster(template_id="goblin", count_fixed=2),),
            stance=ReactionResult.FRIENDLY,
            aware=True,
            requires=HasItemCondition(item_id="lantern"),
        )
        game = two_room_game(two_rooms(b_goblins, None), 5)
        member = game.party.members[0].id
        assert game.execute(GrantItem(character_id=member, item_id="lantern")).accepted
        through_the_door(game)
        assert game.execute(EndEncounter(outcome="parley")).accepted
        assert game.execute(MoveParty(direction=WEST)).accepted
        location = PartyLocation(kind="dungeon", dungeon_id="w", level_number=1, position=(3, 0), facing=EAST)
        assert game.execute(PlaceParty(location=location)).accepted
        assert game.execute(DropItems(character_id=member, item_ids=("lantern",))).accepted
        assert room_chest(game, "b").guarded
        result = game.execute(TakeTreasure(feature_id=room_chest(game, "b").id))
        assert [rejection.code for rejection in result.rejections] == ["exploration.feature.guarded"]
        assert game.execute(MoveParty(direction=WEST)).accepted
        assert game.encounter is None and game.dungeon_state.entry_found_away == "w:1:b"
        assert not room_chest(game, "b").guarded, "the first step's check found them away"


class TestAnEntryTriggerAndRequires:
    def test_the_check_reads_requires_before_the_entry_trigger_fires(self):
        from osrlib.crawl.commands import SetFlag
        from osrlib.crawl.interpreter import Interpreter
        from osrlib.crawl.triggers import AreaEnteredPattern, TriggerSpec

        trigger = TriggerSpec(
            id="lights-on",
            when=AreaEnteredPattern(dungeon_id="den", level_number=1, area_id="den"),
            consequences=(SetFlag(key="den.home", value="home"),),
        )
        game = GameSession.new(
            build_party(), build_den_adventure(goblins(requires=flag_is()), triggers=(trigger,)), seed=3
        )
        game.register_listener(Interpreter(game))
        assert game.execute(EnterDungeon(dungeon_id="den")).accepted
        enter_den(game)
        assert game.flags.get("den.home") == "home"
        assert game.encounter is None, "the flag the trigger set counts from the next entry"
        assert game.execute(MoveParty(direction=WEST)).accepted
        assert game.execute(MoveParty(direction=EAST)).accepted
        assert game.encounter is not None

    def test_an_entry_trigger_resolves_the_area_when_the_monsters_are_away(self):
        from osrlib.crawl.commands import ResolveArea
        from osrlib.crawl.interpreter import Interpreter
        from osrlib.crawl.triggers import AreaEnteredPattern, TriggerSpec

        trigger = TriggerSpec(
            id="clear",
            when=AreaEnteredPattern(dungeon_id="den", level_number=1, area_id="den"),
            consequences=(ResolveArea(dungeon_id="den", level_number=1, area_id="den"),),
        )
        for encounter, resolved in ((goblins(requires=flag_is()), True), (goblins(), False)):
            game = GameSession.new(build_party(), build_den_adventure(encounter, triggers=(trigger,)), seed=3)
            game.register_listener(Interpreter(game))
            assert game.execute(EnterDungeon(dungeon_id="den")).accepted
            enter_den(game)
            assert (DEN_REF in game.dungeon_state.resolved_encounters) is resolved

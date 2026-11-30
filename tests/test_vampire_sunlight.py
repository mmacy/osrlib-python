"""A vampire in daylight saves versus death each round or is disintegrated (#554).

The OSE SRD's Vampire page: "Sunlight: Save versus death each round or be disintegrated." The compiler takes the
nested bullet out of manual as a `sunlight` ability. Each living vampire in an open encounter or battle on a level lit
by daylight saves once a round, at the end of the round, on the combat stream.
"""

from collections import Counter

import pytest

import positions_fixtures as pf
from osrlib.core.combat import COMBAT_STREAM
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import DeathEvent, SavingThrowRolledEvent, Visibility
from osrlib.core.tables import ReactionResult
from osrlib.crawl.adventure import Adventure
from osrlib.crawl.commands import (
    AdvanceTime,
    EndEncounter,
    EngageBattle,
    Evade,
    SessionMode,
    SpawnMonsters,
    TurnUndead,
    Wait,
)
from osrlib.crawl.events import EncounterEndedEvent, MonsterDefeatedEvent, MonsterDisintegratedEvent
from osrlib.data import load_monsters

ROSTER = (pf.HILD, pf.OSRIC)
VAMPIRES = ("vampire_7", "vampire_8", "vampire_9")


def _adventure(light: str, *, start_hour: int = 12) -> Adventure:
    adventure = pf.corridor()
    dungeon = adventure.dungeons[0]
    levels = tuple(level.model_copy(update={"light": light}) for level in dungeon.levels)
    return adventure.model_copy(
        update={"start_hour": start_hour, "dungeons": (dungeon.model_copy(update={"levels": levels}),)}
    )


def _vampire_ids(game) -> set[str]:
    return {
        monster_id
        for group in game.encounter.groups
        for monster_id in group.monster_ids
        if game.combatant(monster_id).template.id.startswith("vampire")
    }


def _vampire_saves(game, events) -> list[str]:
    vampires = {monster.id for monster in game.monsters.values() if monster.template.id.startswith("vampire")}
    return [
        event.target_id for event in events if isinstance(event, SavingThrowRolledEvent) and event.target_id in vampires
    ]


def test_the_ability_is_compiled_from_the_page():
    for template_id in VAMPIRES:
        ability = load_monsters().get(template_id).ability("sunlight")
        assert ability is not None and not ability.manual
        assert ability.prose == "Save versus death each round or be disintegrated."


@pytest.mark.parametrize(
    ("light", "start_hour", "surprised"),
    [("daylight", 12, False), ("open_sky", 12, False), ("daylight", 23, False), ("daylight", 12, True)],
)
def test_each_living_vampire_saves_once_a_round_in_daylight(light, start_hour, surprised):
    """With `surprised`, the first round is the party's free round, in which the vampires' group takes no turn."""
    rounds = 0
    for seed in range(0, 40):
        game = pf.battle(
            ROSTER,
            template_id="vampire_7",
            count=3,
            distance=30,
            first_seed=seed,
            surprised=surprised,
            adventure=_adventure(light, start_hour=start_hour),
        )
        for _ in range(4):
            if game.mode is not SessionMode.BATTLE:
                break
            ids = _vampire_ids(game)
            events = pf.play(game)
            counts = Counter(_vampire_saves(game, events))
            assert set(counts.values()) <= {1}, seed
            if game.mode is not SessionMode.BATTLE:
                # The battle ended during the round, so its end, where the saves fall, never came.
                continue
            # The round reached its end: every vampire still standing there saved, once.
            gone = {event.monster_id for event in events if isinstance(event, MonsterDisintegratedEvent)}
            fled = {mid for group in game.encounter.groups if group.fled for mid in group.monster_ids}
            standing = {mid for mid in ids if not has_condition(game.combatant(mid), Condition.DEAD)}
            assert set(counts) == (standing | gone) - fled, seed
            rounds += 1
    assert rounds > 40


@pytest.mark.parametrize(("light", "start_hour"), [("dark", 12), ("open_sky", 22)])
def test_no_save_and_no_draw_out_of_daylight(light, start_hour):
    game = pf.battle(
        ROSTER, template_id="vampire_7", count=1, distance=60, adventure=_adventure(light, start_hour=start_hour)
    )
    events = pf.play(game)
    assert not _vampire_saves(game, events)
    assert not [event for event in events if isinstance(event, MonsterDisintegratedEvent)]


def _disintegrated(light: str = "daylight"):
    for seed in range(0, 200):
        game = pf.battle(
            ROSTER, template_id="vampire_7", count=1, distance=60, first_seed=seed, adventure=_adventure(light)
        )
        for _ in range(8):
            events = pf.play(game)
            gone = [event for event in events if isinstance(event, MonsterDisintegratedEvent)]
            if gone:
                return game, events, gone[0]
            if game.mode is not SessionMode.BATTLE:
                break
    raise AssertionError("precondition: no seed disintegrated a vampire")


def test_a_failed_save_destroys_the_vampire_for_good_and_counts_as_slain():
    game, events, gone = _disintegrated()
    assert gone.visibility is Visibility.PLAYER and gone.cause == "sunlight"
    index = events.index(gone)
    save = events[index - 1]
    assert (
        isinstance(save, SavingThrowRolledEvent)
        and save.target_id == gone.monster_id
        and save.code == "combat.save.failed"
    )
    death = next(event for event in events[index:] if isinstance(event, DeathEvent))
    assert death.code == "combat.death.permanent" and death.target_id == gone.monster_id
    assert game.mode is SessionMode.EXPLORING, "the battle ends in victory when the last vampire is destroyed"
    (defeated,) = [event for event in events if isinstance(event, MonsterDefeatedEvent)]
    assert (defeated.monster_id, defeated.outcome) == (gone.monster_id, "slain")
    assert defeated.xp == load_monsters().get("vampire_7").xp
    assert [record.monster_id for record in game.defeated_monsters] == [gone.monster_id]


def test_outside_a_battle_the_vampire_saves_each_encounter_round_and_the_encounter_ends_when_it_falls():
    for seed in range(0, 200):
        game = pf.session(seed, ROSTER, adventure=_adventure("daylight"))
        spawn = game.execute(
            SpawnMonsters(
                template_id="vampire_7",
                count_fixed=1,
                distance_feet=60,
                stance=ReactionResult.INDIFFERENT,
                stance_fixed=True,
            )
        )
        assert spawn.accepted
        if game.mode is not SessionMode.ENCOUNTER:
            continue
        for _ in range(20):
            result = game.execute(Wait())
            assert result.accepted
            assert len(_vampire_saves(game, result.events)) <= 1
            if any(isinstance(event, MonsterDisintegratedEvent) for event in result.events):
                assert game.encounter is None
                assert [event.outcome for event in result.events if isinstance(event, MonsterDefeatedEvent)] == [
                    "slain"
                ]
                return
            if game.mode is not SessionMode.ENCOUNTER:
                break
    raise AssertionError("precondition: no vampire fell in an encounter round")


def _sunlit_encounter(seed: int, roster=ROSTER, *, stance=ReactionResult.INDIFFERENT, light="daylight", **session_args):
    """A session with one `vampire_7` met outside a battle on a level in `light`, or `None` when no encounter opened."""
    game = pf.session(seed, roster, adventure=_adventure(light), **session_args)
    spawn = game.execute(
        SpawnMonsters(template_id="vampire_7", count_fixed=1, distance_feet=120, stance=stance, stance_fixed=True)
    )
    assert spawn.accepted
    return game if game.mode is SessionMode.ENCOUNTER else None


def _victory_after_disintegration(events) -> None:
    """The events of a round in which sunlight destroyed the last monster outside a battle: a victory, no battle."""
    codes = [event.code for event in events]
    assert "battle.monster.disintegrated" in codes
    assert not [code for code in codes if code.startswith("battle.started") or code.startswith("battle.ended")]
    assert not [code for code in codes if code.startswith("encounter.pursuit.")]
    assert [event.outcome for event in events if isinstance(event, EncounterEndedEvent)] == ["victory"]
    assert [event.outcome for event in events if isinstance(event, MonsterDefeatedEvent)] == ["slain"]


def test_a_vampire_destroyed_in_a_chase_ends_the_encounter_in_victory():
    """A pursuit round's end saves too, and the party hasn't escaped a monster that sunlight destroyed."""
    for seed in range(0, 300):
        game = _sunlit_encounter(seed, (pf.HILD, pf.NIM), stance=ReactionResult.HOSTILE)
        if game is None:
            continue
        result = game.execute(Evade())
        for _ in range(30):
            if game.encounter is None or game.encounter.pursuit is None:
                break
            result = game.execute(Wait())
            assert result.accepted
            assert len(_vampire_saves(game, result.events)) <= 1
            if any(isinstance(event, MonsterDisintegratedEvent) for event in result.events):
                _victory_after_disintegration(result.events)
                assert game.encounter is None and game.mode is SessionMode.EXPLORING
                return
    raise AssertionError("precondition: no vampire fell in a pursuit round")


def test_a_vampire_destroyed_after_a_failed_turning_opens_no_battle():
    """A failed turning makes the monsters attack, but sunlight destroying the last one leaves nobody to fight."""
    for seed in range(0, 400):
        game = _sunlit_encounter(seed, (pf.HILD, pf.TAM), levels={"Tam": 1})
        if game is None:
            continue
        result = game.execute(TurnUndead(character_id=game.party.members[1].id))
        assert result.accepted
        if any(isinstance(event, MonsterDisintegratedEvent) for event in result.events):
            assert "magic.turning.failed" in [event.code for event in result.events], "precondition: turning failed"
            _victory_after_disintegration(result.events)
            assert game.encounter is None and game.mode is SessionMode.EXPLORING
            return
    raise AssertionError("precondition: no vampire fell after a failed turning")


def test_referee_time_in_an_open_encounter_saves_each_round_until_the_vampire_falls():
    """Referee time in daylight is rounds passing, so the vampire saves each one, and its fall ends the encounter."""
    fell = 0
    for seed in range(0, 40):
        game = _sunlit_encounter(seed)
        if game is None:
            continue
        start = game.clock.rounds
        result = game.execute(AdvanceTime(n=1, unit="turn"))
        assert result.accepted
        assert game.clock.rounds == start + 60, "the span is exactly the turn, whatever the saves did"
        saves = _vampire_saves(game, result.events)
        gone = [event for event in result.events if isinstance(event, MonsterDisintegratedEvent)]
        if gone:
            fell += 1
            assert saves[-1] == gone[0].monster_id and len(saves) <= 60
            assert game.encounter is None
            assert [event.outcome for event in result.events if isinstance(event, EncounterEndedEvent)] == ["victory"]
            # The encounter is over, so a second span rolls nothing more.
            before = game.streams.get(COMBAT_STREAM).export_state()
            game.execute(AdvanceTime(n=5, unit="round"))
            assert game.streams.get(COMBAT_STREAM).export_state() == before
        else:
            assert len(saves) == 60
            game.execute(EndEncounter(outcome="departed"))
    assert fell > 0


def test_referee_time_in_a_battle_ends_the_battle_when_the_vampire_falls():
    for seed in range(0, 40):
        game = pf.battle(
            ROSTER, template_id="vampire_7", count=1, distance=60, first_seed=seed, adventure=_adventure("daylight")
        )
        result = game.execute(AdvanceTime(n=1, unit="turn"))
        assert result.accepted
        if any(isinstance(event, MonsterDisintegratedEvent) for event in result.events):
            codes = [event.code for event in result.events]
            assert "battle.ended.victory" in codes
            assert game.battle is None and game.encounter is None and game.mode is SessionMode.EXPLORING
            return
    raise AssertionError("precondition: no vampire fell to referee time in a battle")


@pytest.mark.parametrize(("light", "start_hour"), [("dark", 12), ("open_sky", 22)])
def test_referee_time_draws_nothing_out_of_daylight(light, start_hour):
    for seed in range(0, 50):
        game = pf.session(seed, ROSTER, adventure=_adventure(light, start_hour=start_hour))
        game.execute(SpawnMonsters(template_id="vampire_7", count_fixed=1, distance_feet=120))
        if game.encounter is None:
            continue
        before = game.streams.get(COMBAT_STREAM).export_state()
        game.execute(AdvanceTime(n=1, unit="turn"))
        assert game.streams.get(COMBAT_STREAM).export_state() == before
        return
    raise AssertionError("precondition: no encounter opened")


def test_dusk_stops_the_saves_in_a_battle_in_progress():
    """The battle opens one round before dusk on a level open to the sky, so its second round has no save."""
    for seed in range(0, 100):
        game = pf.session(seed, ROSTER, adventure=_adventure("open_sky", start_hour=17))
        assert game.execute(AdvanceTime(n=60 * 6 - 1 - game.clock.rounds % (60 * 6), unit="round")).accepted
        assert game.daytime
        spawn = game.execute(SpawnMonsters(template_id="vampire_7", count_fixed=1, distance_feet=60))
        if game.mode is SessionMode.ENCOUNTER:
            game.execute(EngageBattle())
        if spawn.accepted and game.mode is SessionMode.BATTLE and game.battle.monsters_hold_rounds == 0:
            break
    else:
        raise AssertionError("precondition: no battle opened")
    first = pf.play(game)
    if game.mode is not SessionMode.BATTLE:
        raise AssertionError("precondition: the battle outlived its first round")
    assert _vampire_saves(game, first), "the round that ends at dusk still saves"
    assert not game.daytime
    second = pf.play(game)
    assert not _vampire_saves(game, second)


def test_a_keyed_vampire_destroyed_in_its_sunlit_lair_is_slain_not_a_survivor():
    from crawl_fixtures import DEN_REF, build_den_adventure, build_party
    from osrlib.crawl.commands import EnterDungeon, MoveParty
    from osrlib.crawl.dungeon import Direction, KeyedEncounter, KeyedMonster
    from osrlib.crawl.session import GameSession

    encounter = KeyedEncounter(
        monsters=(KeyedMonster(template_id="vampire_7", count_fixed=1),),
        stance=ReactionResult.INDIFFERENT,
        stance_fixed=True,
        aware=True,
    )
    base = build_den_adventure(encounter)
    dungeon = base.dungeons[0]
    levels = (dungeon.levels[0].model_copy(update={"light": "daylight"}), *dungeon.levels[1:])
    adventure = base.model_copy(update={"dungeons": (dungeon.model_copy(update={"levels": levels}),)})
    for seed in range(60):
        game = GameSession.new(build_party(), adventure, seed=seed)
        assert game.execute(EnterDungeon(dungeon_id="den")).accepted
        while game.encounter is None and game.dungeon_state.location.position[0] < 6:
            assert game.execute(MoveParty(direction=Direction.EAST)).accepted
        if game.mode is not SessionMode.ENCOUNTER:
            continue
        for _ in range(20):
            result = game.execute(Wait())
            if any(isinstance(event, MonsterDisintegratedEvent) for event in result.events):
                assert game.encounter is None
                assert DEN_REF not in game.dungeon_state.keyed_groups
                assert DEN_REF in game.dungeon_state.resolved_encounters
                return
            if game.mode is not SessionMode.ENCOUNTER:
                break
    raise AssertionError("precondition: no keyed vampire fell")

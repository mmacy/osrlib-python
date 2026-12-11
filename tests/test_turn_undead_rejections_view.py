"""Which members the session would let turn undead, in the player view (issue #425).

`EncounterView.turn_undead_rejections` gives, for each member, the rejections a turning by that member would get now:
a `TurnUndead` in the `encounter` mode, and a `turn_undead` declaration in a battle. The view calls the check that the
command's handler or the round's pre-phase calls, so the tests compare the view's answer with what the real command
returns, for every member and a spread of party states. They also pin that the map says nothing about the monsters:
it's the same in front of skeletons as in front of goblins.
"""

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from crawl_fixtures import build_party
from osrlib.core.effects import Condition, grant_condition, kill
from osrlib.core.events import Visibility
from osrlib.core.tables import ReactionResult
from osrlib.core.validation import Rejection
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    BattleDeclaration,
    EngageBattle,
    EnterDungeon,
    Evade,
    ResolveBattleRound,
    SessionMode,
    TurnUndead,
)
from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.session import GameSession
from osrlib.crawl.views import PlayerView
from osrlib.persistence import load_game, save_game, session_state

VIEW_2_15_0 = Path(__file__).parent / "saves" / "view_turn_undead_rejections_player_view_2.15.0.json"
"""A `PlayerView` of the stock party in an encounter with two skeletons, dumped as JSON by osrlib 2.15.0, as a client
might store a feed entry. osrlib 2.15.0 had no `EncounterView.turn_undead_rejections`."""

FIGHTER, THIEF, CLERIC, MAGIC_USER = "character-0001", "character-0002", "character-0003", "character-0004"
"""The stock party's ids, in marching order: Brakk the fighter, Sable the thief, Wynn the cleric, Elara the
magic-user."""

MONSTERS = {"undead": "skeleton", "living": "goblin"}
"""The same battle against undead and against creatures that aren't."""


def corridor() -> Adventure:
    """One level of a dungeon `delve`: a 10' corridor 210' long, with the entrance at its west end.

    From the entrance the party sees 200' down the corridor, so a group spawned at any distance up to 200' appears
    at that distance.
    """
    edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 21)}
    level = LevelSpec(number=1, width=21, height=1, entrance=(0, 0), edges=edges)
    delve = DungeonSpec(id="delve", name="The Delve", levels=(level,))
    return Adventure(name="A", town=TownSpec(name="Startingdale", travel_turns={"delve": 1}), dungeons=(delve,))


def encounter_session(
    *, monster: str = "skeleton", stance: ReactionResult = ReactionResult.INDIFFERENT, distance: int = 40
) -> GameSession:
    """The stock party in a dungeon, facing two monsters of one kind, in the `encounter` mode."""
    game = GameSession.new(build_party(), corridor(), seed=5)
    assert game.execute(EnterDungeon(dungeon_id="delve")).accepted
    assert [member.id for member in game.party.members] == [FIGHTER, THIEF, CLERIC, MAGIC_USER]
    monsters = game.spawn(monster, 2)
    encounter_module.start_encounter(
        game, groups=[(monster, monsters)], kind="spawned", distance_feet=distance, pinned_stance=stance
    )
    assert game.mode is SessionMode.ENCOUNTER
    return game


def battle_session(*, monster: str = "skeleton") -> GameSession:
    game = encounter_session(monster=monster, stance=ReactionResult.HOSTILE)
    assert game.execute(EngageBattle()).accepted
    assert game.mode is SessionMode.BATTLE
    return game


def member(game: GameSession, member_id: str):
    return game.member(member_id)


def condition(member_id: str, held: Condition) -> Callable[[GameSession], object]:
    return lambda game: grant_condition(member(game, member_id), held, None)


STATES: dict[str, Callable[[GameSession], object]] = {
    "everyone_able": lambda game: None,
    "cleric_paralysed": condition(CLERIC, Condition.PARALYSED),
    "cleric_asleep": condition(CLERIC, Condition.ASLEEP),
    "cleric_petrified": condition(CLERIC, Condition.PETRIFIED),
    "cleric_weakened": condition(CLERIC, Condition.WEAKENED),
    "cleric_dead": lambda game: kill(member(game, CLERIC)),
    "fighter_asleep": condition(FIGHTER, Condition.ASLEEP),
    "fighter_dead": lambda game: kill(member(game, FIGHTER)),
}


def not_a_turner(class_id: str, **params: str) -> tuple[Rejection, ...]:
    return (Rejection(code="magic.turning.not_a_turner", params={"class": class_id, **params}),)


def member_incapacitated(member_id: str) -> tuple[Rejection, ...]:
    return (Rejection(code="session.command.member_incapacitated", params={"character": member_id}),)


def caster_incapacitated(held: str, **params: str) -> tuple[Rejection, ...]:
    return (
        Rejection(code="magic.turning.caster_incapacitated", params={"caster": CLERIC, "condition": held, **params}),
    )


ENCOUNTER_BASE: dict[str, tuple[Rejection, ...]] = {
    FIGHTER: not_a_turner("fighter"),
    THIEF: not_a_turner("thief"),
    CLERIC: (),
    MAGIC_USER: not_a_turner("magic_user"),
}

ENCOUNTER_EXPECTED: dict[str, dict[str, tuple[Rejection, ...]]] = {
    "everyone_able": ENCOUNTER_BASE,
    # A cleric who can't act is refused for that before the turning's own check of their state.
    "cleric_paralysed": {**ENCOUNTER_BASE, CLERIC: member_incapacitated(CLERIC)},
    "cleric_asleep": {**ENCOUNTER_BASE, CLERIC: member_incapacitated(CLERIC)},
    "cleric_petrified": {**ENCOUNTER_BASE, CLERIC: member_incapacitated(CLERIC)},
    # A weakened cleric can act, and the turning's check refuses them.
    "cleric_weakened": {**ENCOUNTER_BASE, CLERIC: caster_incapacitated("weakened")},
    "cleric_dead": {**ENCOUNTER_BASE, CLERIC: member_incapacitated(CLERIC)},
    # A class is a permanent fact, so a sleeping fighter can't turn undead either (#516).
    "fighter_asleep": ENCOUNTER_BASE,
    # A dead member's refusal says nothing about their class.
    "fighter_dead": {**ENCOUNTER_BASE, FIGHTER: member_incapacitated(FIGHTER)},
}
"""For each state, the rejections a `TurnUndead` by each member gets in the `encounter` mode."""


def battle_base() -> dict[str, tuple[Rejection, ...]]:
    return {
        FIGHTER: not_a_turner("fighter", character=FIGHTER),
        THIEF: not_a_turner("thief", character=THIEF),
        CLERIC: (),
        MAGIC_USER: not_a_turner("magic_user", character=MAGIC_USER),
    }


def without(answers: dict[str, tuple[Rejection, ...]], member_id: str) -> dict[str, tuple[Rejection, ...]]:
    return {key: value for key, value in answers.items() if key != member_id}


BATTLE_EXPECTED: dict[str, dict[str, tuple[Rejection, ...]]] = {
    "everyone_able": battle_base(),
    # A member who can't act isn't a declarer, so the map has no entry for them.
    "cleric_paralysed": without(battle_base(), CLERIC),
    "cleric_asleep": without(battle_base(), CLERIC),
    "cleric_petrified": without(battle_base(), CLERIC),
    "cleric_weakened": {**battle_base(), CLERIC: caster_incapacitated("weakened", character=CLERIC)},
    "cleric_dead": without(battle_base(), CLERIC),
    "fighter_asleep": without(battle_base(), FIGHTER),
    "fighter_dead": without(battle_base(), FIGHTER),
}
"""For each state, the rejections a round gives a `turn_undead` declaration by each declarer."""


def fingerprint(game: GameSession) -> dict:
    """Everything a refused command or a view build must leave alone."""
    return {
        "state": json.loads(json.dumps(session_state(game))),
        "streams": {key: state.model_dump(mode="json") for key, state in game.streams.export_states().items()},
        "rounds": game.clock.rounds,
        "log": len(game.command_log),
    }


def turn_undead_rejections(game: GameSession) -> dict[str, tuple[Rejection, ...]]:
    view = game.view(Visibility.PLAYER)
    assert view.encounter is not None
    return view.encounter.turn_undead_rejections


def round_with_turning(game: GameSession, turner: str) -> ResolveBattleRound:
    """A round in which `turner` turns undead and every other declarer holds."""
    view = game.view(Visibility.PLAYER)
    assert view.encounter is not None
    return ResolveBattleRound(
        declarations=tuple(
            BattleDeclaration(character_id=declarer, action="turn_undead" if declarer == turner else "hold")
            for declarer in view.encounter.declarers
        )
    )


# ---------------------------------------------------------------------- the view agrees with the command


def test_every_state_has_an_expectation():
    assert set(ENCOUNTER_EXPECTED) == set(STATES)
    assert set(BATTLE_EXPECTED) == set(STATES)


@pytest.mark.parametrize("state", list(STATES))
def test_the_view_agrees_with_the_turn_undead_command(state):
    game = encounter_session()
    STATES[state](game)
    shown = turn_undead_rejections(game)
    assert shown == ENCOUNTER_EXPECTED[state]
    assert list(shown) == [member.id for member in game.party.members], "every member, the dead included, in order"

    for member_id, rejections in shown.items():
        trial = load_game(save_game(game))
        before = fingerprint(trial)
        result = trial.execute(TurnUndead(character_id=member_id))
        assert result.rejections == rejections
        assert result.accepted is (rejections == ())
        if not result.accepted:
            assert result.events == ()
            assert fingerprint(trial) == before, "a refused turning draws nothing, takes no time, and changes nothing"


@pytest.mark.parametrize("state", list(STATES))
def test_the_view_agrees_with_the_turn_undead_declaration(state):
    game = battle_session()
    STATES[state](game)
    view = game.view(Visibility.PLAYER)
    assert view.encounter is not None
    shown = view.encounter.turn_undead_rejections
    assert shown == BATTLE_EXPECTED[state]
    assert list(shown) == list(view.encounter.declarers), "every declarer, in order, and nobody else"

    for member_id, rejections in shown.items():
        trial = load_game(save_game(game))
        before = fingerprint(trial)
        result = trial.execute(round_with_turning(trial, member_id))
        assert result.rejections == rejections
        assert result.accepted is (rejections == ())
        if not result.accepted:
            assert fingerprint(trial) == before


def test_a_member_who_is_not_a_declarer_has_no_entry_because_the_round_refuses_any_declaration_from_them():
    game = battle_session()
    STATES["cleric_paralysed"](game)
    assert CLERIC not in turn_undead_rejections(game)
    result = game.execute(
        ResolveBattleRound(
            declarations=tuple(
                BattleDeclaration(character_id=member_id, action="turn_undead" if member_id == CLERIC else "hold")
                for member_id in (FIGHTER, THIEF, CLERIC, MAGIC_USER)
            )
        )
    )
    assert [rejection.code for rejection in result.rejections] == ["battle.declaration.roster_mismatch"]


def test_every_member_is_refused_while_a_pursuit_runs():
    # Wolves outrun the party, so hostile ones chase it.
    game = encounter_session(monster="normal_wolf", stance=ReactionResult.HOSTILE, distance=200)
    assert game.execute(Evade()).accepted
    assert game.encounter is not None and game.encounter.pursuit is not None, "precondition: a chase is on"
    shown = turn_undead_rejections(game)
    assert shown == dict.fromkeys(
        (FIGHTER, THIEF, CLERIC, MAGIC_USER), (Rejection(code="encounter.turning.mid_pursuit"),)
    )

    before = fingerprint(game)
    for member_id, rejections in shown.items():
        assert game.execute(TurnUndead(character_id=member_id)).rejections == rejections
    assert fingerprint(game) == before


def test_building_the_view_draws_nothing_and_changes_nothing():
    for game in (encounter_session(), battle_session()):
        before = fingerprint(game)
        first = game.view(Visibility.PLAYER)
        assert fingerprint(game) == before
        assert game.view(Visibility.PLAYER) == first


# ---------------------------------------------------------------------- the map says nothing about the monsters


@pytest.mark.parametrize("state", list(STATES))
@pytest.mark.parametrize("build", [encounter_session, battle_session], ids=["encounter", "battle"])
def test_the_map_is_the_same_in_front_of_undead_and_in_front_of_the_living(build, state):
    maps = {}
    for kind, monster in MONSTERS.items():
        game = build(monster=monster)
        STATES[state](game)
        view = game.view(Visibility.PLAYER)
        assert view.encounter is not None
        categories = {category for group in view.encounter.groups for category in group.categories}
        assert ("undead" in categories) is (kind == "undead"), "precondition: only the skeletons are undead"
        maps[kind] = view.encounter.turn_undead_rejections
    assert maps["undead"] == maps["living"]


def test_the_cleric_is_accepted_in_front_of_goblins_and_turns_nothing():
    game = encounter_session(monster="goblin")
    assert turn_undead_rejections(game)[CLERIC] == ()
    assert game.execute(TurnUndead(character_id=CLERIC)).accepted


# ---------------------------------------------------------------------- where the map is empty or absent


def test_there_is_no_encounter_view_outside_an_encounter():
    game = GameSession.new(build_party(), corridor(), seed=5)
    assert game.execute(EnterDungeon(dungeon_id="delve")).accepted
    assert game.view(Visibility.PLAYER).encounter is None
    result = game.execute(TurnUndead(character_id=CLERIC))
    assert [rejection.code for rejection in result.rejections] == ["session.command.wrong_mode"]


@pytest.mark.parametrize("mode", [SessionMode.GAME_OVER, SessionMode.VICTORY])
def test_the_map_is_empty_once_play_has_ended(mode):
    game = encounter_session()
    game.mode = mode
    assert turn_undead_rejections(game) == {}
    assert [rejection.code for rejection in game.execute(TurnUndead(character_id=CLERIC)).rejections] == [
        "session.command.wrong_mode"
    ]


# ---------------------------------------------------------------------- the serialized view


def test_the_map_round_trips_through_json():
    game = encounter_session()
    view = game.view(Visibility.PLAYER)
    document = json.loads(view.model_dump_json())
    assert PlayerView.model_validate(document) == view
    assert document["encounter"]["turn_undead_rejections"][CLERIC] == []
    assert document["encounter"]["turn_undead_rejections"][FIGHTER] == [
        {"code": "magic.turning.not_a_turner", "params": {"class": "fighter"}}
    ]


def test_a_player_view_from_osrlib_2_15_0_validates_with_the_map_empty():
    document = json.loads(VIEW_2_15_0.read_text(encoding="utf-8"))
    assert document["mode"] == "encounter", "precondition: the stored view is of a party in an encounter"
    assert "turn_undead_rejections" not in document["encounter"]
    view = PlayerView.model_validate(document)
    assert view.encounter is not None
    assert view.encounter.turn_undead_rejections == {}
    assert view.encounter.stance == document["encounter"]["stance"]

"""A room trap that springs when the party leaves its area (#489).

The level is one row with a second level below it:

```text
    x0       x1        x2        x3       x4
y0  ENT ---- [hall --- hall] --- corr --- corr
             stairs    passage(south) to level 2
```

The hall covers (1, 0) and (2, 0) and holds the trap a test gives it. The stairs down on (1, 0) and the passage on the
south side of (2, 0) both lead to level 2, a single cell whose stairs come back up to (1, 0).
"""

import json
import random

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_den_adventure, build_party
from osrlib.core.effects import kill
from osrlib.core.events import Visibility
from osrlib.core.tables import ReactionResult
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    EnterDungeon,
    Evade,
    GrantItem,
    LightSource,
    MoveParty,
    PlaceParty,
    Search,
    SetTrapState,
    UseStairs,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DungeonSpec,
    Edge,
    EdgeKind,
    KeyedEncounter,
    KeyedMonster,
    LevelSpec,
    PartyLocation,
    TransitionSpec,
    TrapEffect,
    TrapSpec,
    WanderingSpec,
    edge_key,
)
from osrlib.crawl.events import PartyMovedEvent, TrapEvent, player_copy
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, save_game
from world_pairs import run_pair

EAST, WEST, SOUTH = Direction.EAST, Direction.WEST, Direction.SOUTH
HALL = "keep:1:hall"


def leave_trap(**fields) -> TrapSpec:
    fields.setdefault("effect", TrapEffect(damage_dice="1d2"))
    return TrapSpec(kind="room", trigger="leave", **fields)


def chute_effect(**fields) -> TrapEffect:
    return TrapEffect(
        transition=TransitionSpec(
            kind="chute", position=(1, 0), to_dungeon_id="keep", to_level_number=2, to_position=(0, 0), to_facing=EAST
        ),
        **fields,
    )


def build_keep(trap: TrapSpec | None) -> Adventure:
    edges = {edge_key((x, 0), EAST): Edge(kind=EdgeKind.OPEN) for x in range(4)}
    level_1 = LevelSpec(
        number=1,
        width=5,
        height=2,
        edges=edges,
        areas=(AreaSpec(id="hall", name="Hall", cells=((1, 0), (2, 0)), trap=trap),),
        entrance=(0, 0),
        wandering=WanderingSpec(chance_in_six=0),
        transitions=(
            TransitionSpec(
                kind="stairs_down", position=(1, 0), to_dungeon_id="keep", to_level_number=2, to_position=(0, 0),
                to_facing=EAST,
            ),
            TransitionSpec(
                kind="passage", position=(2, 0), side=SOUTH, to_dungeon_id="keep", to_level_number=2,
                to_position=(0, 0), to_facing=EAST,
            ),
        ),
    )  # fmt: skip
    level_2 = LevelSpec(
        number=2,
        width=1,
        height=1,
        edges={},
        wandering=WanderingSpec(chance_in_six=0),
        transitions=(
            TransitionSpec(
                kind="stairs_up", position=(0, 0), to_dungeon_id="keep", to_level_number=1, to_position=(1, 0),
                to_facing=EAST,
            ),
        ),
    )  # fmt: skip
    return Adventure(
        name="The Keep",
        description="A keep with a hall.",
        town=TownSpec(name="Startingdale", travel_turns={"keep": 1}),
        dungeons=(DungeonSpec(id="keep", name="Keep", levels=(level_1, level_2)),),
    )


def keep_session(trap: TrapSpec | None, seed: int = 1) -> GameSession:
    session = GameSession.new(build_party(), build_keep(trap), seed=seed)
    for item_id in ("torch", "tinder_box"):
        assert session.execute(GrantItem(character_id="character-0001", item_id=item_id, quantity=20)).accepted
    assert session.execute(EnterDungeon(dungeon_id="keep")).accepted
    for _ in range(20):
        lit = session.execute(LightSource(character_id="character-0001", item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            break
    return session


def place(session: GameSession, x: int, level: int = 1) -> None:
    location = PartyLocation(kind="dungeon", dungeon_id="keep", level_number=level, position=(x, 0), facing=EAST)
    assert session.execute(PlaceParty(location=location)).accepted


def spring_rolls(result) -> list:
    return [event for event in result.events if getattr(event, "kind", None) == "trap_spring"]


def sprang(result) -> bool:
    return any(event.code == "exploration.trap.sprung" for event in result.events)


def position(session: GameSession) -> tuple:
    location = session.dungeon_state.location
    return location.level_number, location.position


def hall_trap_state(session: GameSession):
    for level in session.view(Visibility.PLAYER).explored:
        for area in level.areas:
            if area.id == "hall":
                return area.trap_state
    raise AssertionError("the player view lists no hall")


# When it rolls.


def test_a_step_out_of_the_area_rolls_before_the_step_and_a_step_inside_it_does_not():
    session = keep_session(leave_trap(chance_in_six=6))
    stepped_in = session.execute(MoveParty(direction=EAST))
    assert stepped_in.accepted and not spring_rolls(stepped_in)
    inside = session.execute(MoveParty(direction=EAST))
    assert inside.accepted and not spring_rolls(inside)
    out = session.execute(MoveParty(direction=EAST))
    assert out.accepted and sprang(out)
    codes = [event.code for event in out.events]
    assert codes.index("exploration.trap.sprung") < codes.index("exploration.party.moved")
    assert position(session) == (1, (3, 0))
    sprung = next(event for event in out.events if isinstance(event, TrapEvent) and event.code.endswith("sprung"))
    assert sprung.character_id == session.party.members[0].id


def test_a_spring_hits_the_first_living_member_in_marching_order():
    session = keep_session(leave_trap(chance_in_six=6, effect=TrapEffect(damage_dice="1d2")))
    kill(session.party.members[0])
    place(session, 2)
    out = session.execute(MoveParty(direction=EAST))
    sprung = next(event for event in out.events if isinstance(event, TrapEvent) and event.code.endswith("sprung"))
    assert sprung.character_id == session.party.members[1].id


def test_the_roll_uses_the_traps_own_chance_and_stays_with_the_referee():
    session = keep_session(leave_trap(chance_in_six=3))
    place(session, 2)
    out = session.execute(MoveParty(direction=EAST))
    (rolled,) = spring_rolls(out)
    assert rolled.chance == 3 and rolled.visibility is Visibility.REFEREE
    assert player_copy(rolled) is None


def test_a_trap_that_does_not_reset_springs_once_and_one_that_resets_springs_on_every_exit():
    once = keep_session(leave_trap(chance_in_six=6))
    again = keep_session(leave_trap(chance_in_six=6, resets=True))
    for session in (once, again):
        place(session, 2)
        assert sprang(session.execute(MoveParty(direction=EAST)))
        assert session.execute(MoveParty(direction=WEST)).accepted
    assert not spring_rolls(once.execute(MoveParty(direction=EAST)))
    assert sprang(again.execute(MoveParty(direction=EAST)))
    assert hall_trap_state(once) == hall_trap_state(again) == "sprung"


def test_a_walk_through_a_passage_out_of_the_area_rolls():
    session = keep_session(leave_trap(chance_in_six=6))
    place(session, 2)
    crossed = session.execute(MoveParty(direction=SOUTH))
    assert crossed.accepted and sprang(crossed)
    assert position(session) == (2, (0, 0))


def test_a_climb_out_of_the_area_rolls_before_the_climb():
    session = keep_session(leave_trap(chance_in_six=6))
    place(session, 1)
    down = session.execute(UseStairs())
    assert down.accepted and sprang(down)
    codes = [event.code for event in down.events]
    assert codes.index("exploration.trap.sprung") < codes.index("exploration.location.entered")
    assert position(session) == (2, (0, 0))


def test_a_placement_does_not_roll():
    session = keep_session(leave_trap(chance_in_six=6))
    place(session, 1)
    placed = session.execute(
        PlaceParty(
            location=PartyLocation(kind="dungeon", dungeon_id="keep", level_number=1, position=(3, 0), facing=EAST)
        )
    )
    assert placed.accepted and not spring_rolls(placed)


def test_a_chute_cancels_the_climb():
    transition = TransitionSpec(
        kind="chute", position=(1, 0), to_dungeon_id="keep", to_level_number=1, to_position=(3, 0), to_facing=EAST
    )
    session = keep_session(leave_trap(chance_in_six=6, effect=TrapEffect(transition=transition)))
    place(session, 1)
    before = session.clock.rounds
    down = session.execute(UseStairs())
    assert down.accepted and sprang(down)
    assert position(session) == (1, (3, 0))
    assert "exploration.location.entered" not in [event.code for event in down.events]
    assert session.clock.rounds == before


def paralysing_trap() -> TrapSpec:
    effect = TrapEffect(condition="paralysed", condition_duration_amount=3, condition_duration_unit="turn")
    return leave_trap(chance_in_six=6, affects="party", effect=effect)


def test_a_spring_that_paralyses_the_party_cancels_the_step():
    session = keep_session(paralysing_trap())
    place(session, 2)
    out = session.execute(MoveParty(direction=EAST))
    assert out.accepted and sprang(out)
    assert position(session) == (1, (2, 0))
    assert "exploration.party.moved" not in [event.code for event in out.events]
    assert [r.code for r in session.execute(MoveParty(direction=EAST)).rejections] == ["exploration.move.cannot_move"]


def test_a_spring_that_paralyses_the_party_cancels_the_passage():
    session = keep_session(paralysing_trap())
    place(session, 2)
    out = session.execute(MoveParty(direction=SOUTH))
    assert out.accepted and sprang(out)
    assert position(session) == (1, (2, 0))


def test_a_spring_that_paralyses_the_party_cancels_the_climb():
    session = keep_session(paralysing_trap())
    place(session, 1)
    out = session.execute(UseStairs())
    assert out.accepted and sprang(out)
    assert position(session) == (1, (1, 0))


def test_a_slide_out_of_the_area_does_not_roll_the_leave_trap():
    """An enter trap's chute carries the party out of a leave-trapped area by a slide, which isn't a step."""
    chute = TrapSpec(kind="room", trigger="enter", chance_in_six=6, effect=chute_effect())
    adventure = build_keep(leave_trap(chance_in_six=6))
    document = json.loads(adventure.model_dump_json())
    level = document["dungeons"][0]["levels"][0]
    level["areas"].append(json.loads(AreaSpec(id="drop", name="Drop", cells=((4, 0),), trap=chute).model_dump_json()))
    session = GameSession.new(build_party(), Adventure.model_validate(document), seed=1)
    assert session.execute(EnterDungeon(dungeon_id="keep")).accepted
    place(session, 3)
    slid = session.execute(MoveParty(direction=EAST))
    assert [event.code for event in slid.events].count("exploration.trap.sprung") == 1
    assert position(session) == (2, (0, 0))


def test_a_chute_cancels_the_step():
    session = keep_session(leave_trap(chance_in_six=6, affects="party", effect=chute_effect()))
    place(session, 2)
    before = session.clock.rounds
    out = session.execute(MoveParty(direction=EAST))
    assert out.accepted and sprang(out)
    assert position(session) == (2, (0, 0))
    moved = [event for event in out.events if isinstance(event, PartyMovedEvent)]
    assert all((event.x, event.y) != (3, 0) for event in moved)
    assert session.clock.rounds == before


def test_a_spring_that_leaves_no_one_standing_cancels_the_step():
    session = keep_session(leave_trap(chance_in_six=6, affects="party", effect=TrapEffect(kills=True)))
    place(session, 2)
    out = session.execute(MoveParty(direction=EAST))
    assert out.accepted and sprang(out)
    assert not session.party.living_members()
    assert position(session) == (1, (2, 0))
    assert "exploration.party.moved" not in [event.code for event in out.events]


def test_a_spring_that_hurts_one_member_lets_the_step_go_on():
    session = keep_session(leave_trap(chance_in_six=6))
    place(session, 2)
    out = session.execute(MoveParty(direction=EAST))
    assert sprang(out) and position(session) == (1, (3, 0))


# Finding it.


def _search_until_found(trap: TrapSpec, x: int):
    for seed in range(1, 200):
        session = keep_session(trap, seed=seed)
        place(session, x)
        for member in session.party.members:
            result = session.execute(Search(character_id=str(member.id), kind="room_traps"))
            if any(event.code == "exploration.trap.found" for event in result.events):
                return session
    raise AssertionError("no seed found the trap")


def test_a_search_inside_the_area_finds_it_and_a_found_trap_never_springs():
    session = _search_until_found(leave_trap(chance_in_six=6), 2)
    assert hall_trap_state(session) == "found"
    out = session.execute(MoveParty(direction=EAST))
    assert out.accepted and not spring_rolls(out)


def test_a_search_from_the_threshold_does_not_find_it():
    for seed in range(1, 60):
        session = keep_session(leave_trap(chance_in_six=6), seed=seed)
        place(session, 3)
        for member in session.party.members:
            result = session.execute(Search(character_id=str(member.id), kind="room_traps"))
            assert not any(event.code == "exploration.trap.found" for event in result.events)
    assert HALL not in session.dungeon_state.found_traps


def test_the_state_shows_on_the_area_and_on_no_edge():
    session = keep_session(leave_trap(chance_in_six=6))
    place(session, 2)
    assert hall_trap_state(session) is None
    session.execute(MoveParty(direction=EAST))
    assert hall_trap_state(session) == "sprung"
    for level in session.view(Visibility.PLAYER).explored:
        assert all(edge.trap_state is None for edge in level.edges.values())


def test_a_referee_disarm_stops_it():
    session = keep_session(leave_trap(chance_in_six=6))
    assert session.execute(SetTrapState(dungeon_id="keep", level_number=1, area_id="hall", state="disarmed")).accepted
    place(session, 2)
    assert not spring_rolls(session.execute(MoveParty(direction=EAST)))


# The keyed area's move back.


def _den(trap: TrapSpec) -> Adventure:
    encounter = KeyedEncounter(
        monsters=(KeyedMonster(template_id="goblin", count_fixed=6),), stance=ReactionResult.UNCERTAIN, aware=True
    )
    document = json.loads(build_den_adventure(encounter).model_dump_json())
    document["dungeons"][0]["levels"][0]["areas"][0]["trap"] = json.loads(trap.model_dump_json())
    return Adventure.model_validate(document)


def _evade(trap: TrapSpec):
    game = GameSession.new(build_party(), _den(trap), seed=7)
    assert game.execute(EnterDungeon(dungeon_id="den")).accepted
    game.execute(
        PlaceParty(
            location=PartyLocation(kind="dungeon", dungeon_id="den", level_number=1, position=(5, 0), facing=EAST)
        )
    )
    entered = game.execute(MoveParty(direction=EAST))
    assert entered.accepted and game.encounter is not None
    return game, game.execute(Evade(drop="none"))


def test_the_move_back_out_of_a_keyed_area_after_an_evasion_rolls():
    game, evaded = _evade(leave_trap(chance_in_six=6))
    assert evaded.accepted and sprang(evaded)
    codes = [event.code for event in evaded.events]
    assert codes.index("exploration.trap.sprung") < codes.index("exploration.party.moved")
    assert game.dungeon_state.location.position == (5, 0)


def _den_chute(to_position: tuple) -> TrapSpec:
    transition = TransitionSpec(
        kind="chute", position=(6, 0), to_dungeon_id="den", to_level_number=1, to_position=to_position, to_facing=EAST
    )
    return leave_trap(chance_in_six=6, effect=TrapEffect(transition=transition))


def test_a_chute_onto_the_cell_the_party_stands_on_cancels_the_move_back():
    """The chute lands on the party's own cell and facing, so only the spring's report shows that it moved the party."""
    game, evaded = _evade(_den_chute((6, 0)))
    assert evaded.accepted and sprang(evaded)
    assert game.dungeon_state.location.position == (6, 0)
    assert all((event.x, event.y) != (5, 0) for event in evaded.events if isinstance(event, PartyMovedEvent))
    # The chute's arrival met the den's goblins again, and the party is still in the den with them.
    assert "encounter.started" in [event.code for event in evaded.events]
    assert game.mode.value == "encounter" and game.encounter is not None
    load_game(json.loads(json.dumps(save_game(game)))).view(Visibility.PLAYER)


def test_a_chute_to_another_cell_of_the_keyed_area_opens_its_encounter_from_the_move_back():
    game, evaded = _evade(_den_chute((8, 0)))
    assert evaded.accepted and sprang(evaded)
    codes = [event.code for event in evaded.events]
    assert codes.index("encounter.ended") < codes.index("exploration.trap.sprung") < codes.index("encounter.started")
    assert "exploration.party.moved" not in codes
    assert game.dungeon_state.location.position == (8, 0)
    assert game.mode.value == "encounter" and game.encounter is not None
    load_game(json.loads(json.dumps(save_game(game)))).view(Visibility.PLAYER)


def test_a_chute_onto_the_cell_the_party_stands_on_cancels_the_step():
    transition = TransitionSpec(
        kind="chute", position=(2, 0), to_dungeon_id="keep", to_level_number=1, to_position=(2, 0), to_facing=EAST
    )
    session = keep_session(leave_trap(chance_in_six=6, effect=TrapEffect(transition=transition)))
    place(session, 2)
    before = session.clock.rounds
    out = session.execute(MoveParty(direction=EAST))
    assert out.accepted and sprang(out)
    assert position(session) == (1, (2, 0))
    assert all((event.x, event.y) != (3, 0) for event in out.events if isinstance(event, PartyMovedEvent))
    assert session.clock.rounds == before


def test_a_spring_that_paralyses_the_party_cancels_the_move_back():
    effect = TrapEffect(condition="paralysed", condition_duration_amount=3, condition_duration_unit="turn")
    game, evaded = _evade(leave_trap(chance_in_six=6, affects="party", effect=effect))
    assert evaded.accepted and sprang(evaded)
    assert game.dungeon_state.location.position == (6, 0)
    assert "exploration.party.moved" not in [event.code for event in evaded.events]


def test_a_party_wide_kill_on_the_move_back_leaves_the_party_in_the_area():
    game, evaded = _evade(leave_trap(chance_in_six=6, affects="party", effect=TrapEffect(kills=True)))
    assert evaded.accepted and sprang(evaded)
    assert game.dungeon_state.location.position == (6, 0)
    assert "exploration.party.moved" not in [event.code for event in evaded.events]


# Loading.


def test_a_treasure_trap_cannot_spring_on_leave():
    with pytest.raises(ValidationError, match="nothing to enter or leave"):
        TrapSpec(kind="treasure", trigger="leave", effect=TrapEffect(damage_dice="1d4"))


def test_a_save_with_a_leave_trap_round_trips():
    session = keep_session(leave_trap(chance_in_six=6, resets=True))
    place(session, 2)
    session.execute(MoveParty(direction=EAST))
    loaded = load_game(save_game(session))
    assert loaded.execute(MoveParty(direction=WEST)).accepted
    assert sprang(loaded.execute(MoveParty(direction=EAST)))


def test_a_level_without_a_leave_trap_rolls_nothing_on_the_way_out():
    session = keep_session(TrapSpec(kind="room", trigger="enter", chance_in_six=6, effect=TrapEffect()))
    place(session, 2)
    assert not spring_rolls(session.execute(MoveParty(direction=EAST)))


# Pairs of worlds: a hall with a leave trap and one without.


def _met(*results) -> bool:
    """A command met the trap when either world rolled its spring die or reported it."""
    return any(
        isinstance(event, TrapEvent) or getattr(event, "kind", None) == "trap_spring"
        for result in results
        for event in result.events
    )


@pytest.mark.parametrize("trap", [leave_trap(chance_in_six=2), leave_trap(chance_in_six=2, resets=True)])
def test_a_leave_trap_shows_the_players_nothing_until_the_party_meets_it(trap):
    pool = [
        MoveParty(direction=EAST),
        MoveParty(direction=WEST),
        *(Search(character_id=f"character-000{n}", kind="room_traps") for n in range(1, 5)),
    ]
    stops: dict[str, int] = {}
    for seed in range(1, 31):
        first, second = keep_session(trap, seed=seed), keep_session(None, seed=seed)
        rng = random.Random(seed)
        outcome = run_pair(first, second, [rng.choice(pool) for _ in range(16)], meets=_met, check_reload=seed % 6 == 0)
        key = outcome.stopped_at or "identical to the end"
        stops[key] = stops.get(key, 0) + 1
    assert all(key == "identical to the end" or key.startswith("MoveParty") or "Search" in key for key in stops)


def test_a_party_that_cannot_walk_is_refused_at_the_stairs():
    """`UseStairs` refuses a party that `MoveParty` would refuse, and the refusal changes nothing."""
    session = keep_session(paralysing_trap())
    place(session, 2)
    assert sprang(session.execute(MoveParty(direction=EAST)))
    place(session, 1)
    before = json.dumps(save_game(session), sort_keys=True)
    refused = session.execute(UseStairs())
    assert [rejection.code for rejection in refused.rejections] == ["exploration.move.cannot_move"]
    assert json.dumps(save_game(session), sort_keys=True) == before

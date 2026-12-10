"""A derived battlefield's squares are numbered on the level, so they give away nothing the party hasn't seen.

The case is the one from issue 723: a party in a corridor east of a hall it hasn't seen. The flood takes the hall
whole, so the field reaches far to the west. With squares numbered from the field's corner, the player view's squares
and the events' squares would start west of the corridor and tell the players how far the unseen hall runs. Numbered on
the level, they're the same as with a wall where the hall is.
"""

import json

from crawl_fixtures import build_party
from osrlib.core.events import Visibility
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EngageBattle, EnterDungeon, SpawnMonsters, TurnParty
from osrlib.crawl.dungeon import AreaSpec, Direction, DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.events import player_copy
from osrlib.crawl.session import GameSession, SessionMode

TACTICAL = Ruleset(combat_mode="tactical")
HALL = tuple((x, y) for y in range(3) for x in range(7))


def adventure(*, hall: bool) -> Adventure:
    """A corridor along row 1 from cell 7 to cell 19, and, with `hall`, a hall 7 cells wide west of it."""
    edges = {f"{x},1:west": Edge(kind=EdgeKind.OPEN) for x in range(8, 20)}
    areas: tuple[AreaSpec, ...] = ()
    if hall:
        edges["7,1:west"] = Edge(kind=EdgeKind.OPEN)
        for x, y in HALL:
            if x > 0:
                edges[f"{x},{y}:west"] = Edge(kind=EdgeKind.OPEN)
            if y > 0:
                edges[f"{x},{y}:north"] = Edge(kind=EdgeKind.OPEN)
        areas = (AreaSpec(id="hall", name="Hall", cells=HALL),)
    level = LevelSpec(number=1, width=20, height=3, entrance=(12, 1), edges=edges, areas=areas)
    return Adventure(
        name="Hall",
        town=TownSpec(name="Town", travel_turns={"crypt": 1}),
        dungeons=(DungeonSpec(id="crypt", name="Crypt", levels=(level,)),),
    )


def battle(*, hall: bool) -> tuple[GameSession, list[dict]]:
    """Start a tactical battle with goblins east of the party, and return the session and the players' events."""
    session = GameSession.new(build_party(), adventure(hall=hall), seed=5, ruleset=TACTICAL)
    events = []
    for command in (
        EnterDungeon(dungeon_id="crypt"),
        TurnParty(facing=Direction.EAST),
        SpawnMonsters(template_id="goblin", count_fixed=3, distance_feet=40),
    ):
        result = session.execute(command)
        assert result.accepted, result.rejections
        events.extend(result.events)
    if session.mode is SessionMode.ENCOUNTER:
        result = session.execute(EngageBattle())
        assert result.accepted, result.rejections
        events.extend(result.events)
    assert session.mode is SessionMode.TACTICAL
    shown = [copy.model_dump(mode="json") for copy in map(player_copy, events) if copy is not None]
    return session, shown


def test_the_unseen_hall_is_taken_into_the_field():
    session, _ = battle(hall=True)
    field = session.battle.grid.field
    assert field.cell_of(field.battlefield.origin) == (0, 0)
    memory = session.dungeon_state
    remembered = {tuple(cell) for source in (memory.explored, memory.seen) for cell in source.get("crypt:1", ())}
    assert not remembered & set(HALL)


def test_the_players_see_the_same_squares_as_with_a_wall_where_the_hall_is():
    with_hall, hall_events = battle(hall=True)
    walled, wall_events = battle(hall=False)
    assert with_hall.battle.grid.field.battlefield.origin != walled.battle.grid.field.battlefield.origin
    view = json.loads(with_hall.view(Visibility.PLAYER).model_dump_json())["encounter"]["tactical"]
    other = json.loads(walled.view(Visibility.PLAYER).model_dump_json())["encounter"]["tactical"]
    assert view == other
    assert min(square[0] for square in view["seen"]) >= 2 * 7
    assert hall_events == wall_events
    placed = [event["square"] for event in hall_events if event["event_type"] == "combatant_placed"]
    assert placed and all(square[0] >= 2 * 7 for square in placed)

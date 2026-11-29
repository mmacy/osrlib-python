"""The vault layout that the attempt-rejection tests for issue #438 play in.

Level 1 of "vault" is 3 by 3. The party enters on the hall at (1, 1), which has a door on each of three sides and an
open west side:

```
            (1,0) north cell
                 | N: a plain door
(0,1) west --- (1,1) hall --| E: a locked door |-- (2,1) closet
                 | S: a secret door
            (1,2) crypt
```

The hall holds two treasure caches on its cell: a coffer with a needle trap, and an urn with no trap. The west cell is
open corridor, so the party can step off the hall and back.
"""

from crawl_fixtures import build_party
from osrlib.core.items import Coins
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EnterDungeon, GrantItem, LightSource
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    FeatureSpec,
    LevelSpec,
    TrapEffect,
    TrapSpec,
    WanderingSpec,
    edge_key,
)
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession

HALL = (1, 1)
WEST = (0, 1)
NORTH_DOOR = edge_key(HALL, Direction.NORTH)
EAST_DOOR = edge_key(HALL, Direction.EAST)
SECRET_DOOR = edge_key(HALL, Direction.SOUTH)
WEST_EDGE = edge_key(HALL, Direction.WEST)


def vault_adventure(*, secret_door: bool = True, east_door: DoorSpec | None = None) -> Adventure:
    """The vault: the hall with three doors and two caches, and the cells around it.

    Without `secret_door`, the hall's south side is blank wall. `east_door` replaces the east door's spec, a locked
    door.
    """
    needle = TrapSpec(kind="treasure", trigger="open", effect=TrapEffect(manual="A needle pricks the thief."))
    coffer = FeatureSpec(
        id="coffer",
        kind="treasure_cache",
        description="A brass coffer.",
        cell=HALL,
        coins=Coins(gp=50),
        trap=needle,
    )
    urn = FeatureSpec(id="urn", kind="treasure_cache", description="A clay urn.", cell=HALL, coins=Coins(sp=30))
    hall = AreaSpec(id="hall", name="Hall", description="A square hall.", cells=(HALL,), features=(coffer, urn))
    edges = {
        NORTH_DOOR: Edge(kind=EdgeKind.DOOR, door=DoorSpec()),
        EAST_DOOR: Edge(kind=EdgeKind.DOOR, door=east_door or DoorSpec(locked=True)),
        WEST_EDGE: Edge(kind=EdgeKind.OPEN),
    }
    if secret_door:
        edges[SECRET_DOOR] = Edge(kind=EdgeKind.DOOR, door=DoorSpec(kind="secret"))
    level = LevelSpec(
        number=1,
        width=3,
        height=3,
        entrance=HALL,
        areas=(hall,),
        edges=edges,
        wandering=WanderingSpec(chance_in_six=0),
    )
    return Adventure(
        name="The Vault",
        town=TownSpec(name="Startingdale", travel_turns={"vault": 1}),
        dungeons=(DungeonSpec(id="vault", name="Vault", levels=(level,)),),
    )


def vault_session(
    seed: int = 5,
    party: Party | None = None,
    *,
    light: bool = True,
    ruleset: Ruleset | None = None,
    adventure: Adventure | None = None,
) -> GameSession:
    """The party in the vault's hall, with the thief's tools granted and, with `light`, a torch burning.

    The second member of the stock party is the thief. Pass `adventure` to play a variant of the vault.
    """
    session = GameSession.new(party or build_party(), adventure or vault_adventure(), seed=seed, ruleset=ruleset)
    session.execute(GrantItem(character_id="character-0001", item_id="torch", quantity=4))
    session.execute(GrantItem(character_id="character-0001", item_id="tinder_box"))
    session.execute(GrantItem(character_id="character-0002", item_id="thieves_tools"))
    assert session.execute(EnterDungeon(dungeon_id="vault")).accepted
    if not light:
        return session
    for _ in range(20):
        lit = session.execute(LightSource(character_id="character-0001", item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            return session
    raise AssertionError("the torch never lit in twenty tinder attempts")

"""The battle's ground: a lit corridor, a door, and a keyed guardroom with a second door out.

The level is ordinary adventure data. Nothing in it describes a battlefield: when the party walks into the guardroom
and the battle opens, the session builds the grid from this map with
[`derive_field`][osrlib.crawl.tactical.derive_field], so the room, the corridor behind the party, and both doors are
on the field.
"""

from osrlib.core.tables import ReactionResult
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.dungeon import (
    AreaSpec,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    KeyedEncounter,
    KeyedMonster,
    LevelSpec,
    WanderingSpec,
)

# --8<-- [start:level]
_OPEN = Edge(kind=EdgeKind.OPEN)
_DOOR = Edge(kind=EdgeKind.DOOR, door=DoorSpec())

# The guardroom covers cells (3, 1) to (6, 3): 40 feet by 30 feet, or 8 squares by 6.
_ROOM = tuple((x, y) for y in range(1, 4) for x in range(3, 7))


def _edges() -> dict[str, Edge]:
    """Opens the corridor and the room's floor, and hangs the two doors."""
    edges = {"1,2:west": _OPEN, "2,2:west": _OPEN}
    edges |= {f"{x},{y}:west": _OPEN for x, y in _ROOM if x > 3}
    # A short partition wall juts into the room between cells (5, 2) and (5, 3).
    edges |= {f"{x},{y}:north": _OPEN for x, y in _ROOM if y > 1 and (x, y) != (5, 3)}
    # The door from the corridor into the room, and the door out of its north wall.
    edges |= {"3,2:west": _DOOR, "5,1:north": _DOOR}
    # Beyond the north door, a passage runs east.
    edges |= {"6,0:west": _OPEN, "7,0:west": _OPEN}
    return edges


def build_adventure() -> Adventure:
    """Builds the one-level adventure the battle is fought in.

    Returns:
        The adventure, with the town the party starts in and the guardroom's keyed goblins and kobolds.
    """
    level = LevelSpec(
        number=1,
        width=8,
        height=4,
        entrance=(0, 2),
        light="daylight",
        edges=_edges(),
        areas=(
            AreaSpec(
                id="guardroom",
                name="Guardroom",
                description="Straw pallets, a cold brazier, and a door in the far wall.",
                cells=_ROOM,
                encounter=KeyedEncounter(
                    monsters=(
                        KeyedMonster(template_id="goblin", count_fixed=3),
                        KeyedMonster(template_id="kobold", count_fixed=2),
                    ),
                    stance=ReactionResult.HOSTILE,
                    hoard=False,
                    carried_treasure=False,
                ),
            ),
        ),
        wandering=WanderingSpec(chance_in_six=0),
    )
    # --8<-- [end:level]
    return Adventure(
        name="The Guardroom",
        description="A short corridor, a door, and whatever keeps watch behind it.",
        town=TownSpec(name="Startingdale"),
        dungeons=(DungeonSpec(id="keep", name="The Old Keep", levels=(level,)),),
    )

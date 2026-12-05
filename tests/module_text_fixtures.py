"""An adventure with a distinct marker string in every module text field, for the module text tests.

Each referee-only field holds a string that starts with `REFEREE-`, and each new player-read field holds one that
starts with `PLAYER-`. A test can then search any JSON for the markers of one reader.

The crypt has two levels: a corridor whose east half is a vault, with stairs down on the vault's last cell, and a
one-cell cellar below. The tower is a second dungeon the party never has to enter.
"""

from osrlib.crawl.adventure import Adventure, RefereeSection, RosterEntry, TownSpec
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DungeonSpec,
    Edge,
    EdgeKind,
    LevelSpec,
    TransitionSpec,
    WanderingSpec,
)

AREA_NOTES = "REFEREE-area-notes: the bones under the flagstones belong to the last abbot."
CORRIDOR_NOTES = "REFEREE-level-1-notes: every wall on this level is wet limestone."
CELLAR_NOTES = "REFEREE-level-2-notes: the cellar floods at the next full moon."
CRYPT_NOTES = "REFEREE-crypt-notes: the crypt was sealed by the abbey's last monks."
TOWER_NOTES = "REFEREE-tower-notes: the tower's top floor has fallen in."
TOWN_NOTES = "REFEREE-town-notes: the reeve sells the party's secrets to the goblins."
SECTION_TITLES = ("REFEREE-section-title-background", "REFEREE-section-title-running")
SECTION_TEXTS = (
    "REFEREE-section-text-background: the abbey sank into the marsh a century ago.",
    "REFEREE-section-text-running: let the goblins parley before they fight.",
)
ROSTER_NAMES = ("REFEREE-roster-name-anselm", "REFEREE-roster-name-gnaw-tooths")
ROSTER_DESCRIPTIONS = (
    "REFEREE-roster-description-anselm: the last monk, who knows where the bell lies.",
    "REFEREE-roster-description-gnaw-tooths: goblins who want the drains for themselves.",
)

REFEREE_MARKERS = (
    AREA_NOTES,
    CORRIDOR_NOTES,
    CELLAR_NOTES,
    CRYPT_NOTES,
    TOWER_NOTES,
    TOWN_NOTES,
    *SECTION_TITLES,
    *SECTION_TEXTS,
    *ROSTER_NAMES,
    *ROSTER_DESCRIPTIONS,
)
"""Every referee-only marker. None of them may appear in a player view or an event."""

CORRIDOR_NAME = "PLAYER-level-1-name: The Wet Halls"
CORRIDOR_DESCRIPTION = "PLAYER-level-1-description: Water drips from the vaulted ceiling."
CELLAR_NAME = "PLAYER-level-2-name: The Cellar"
CELLAR_DESCRIPTION = "PLAYER-level-2-description: The air is cold and smells of brine."
CRYPT_DESCRIPTION = "PLAYER-crypt-description: A stair of green stone leads down into the hill."
TOWER_DESCRIPTION = "PLAYER-tower-description: A leaning tower of black stone."


def build_module_text_adventure() -> Adventure:
    """Build the crypt and the tower with every module text field set to its marker."""
    stairs = TransitionSpec(
        kind="stairs_down",
        position=(3, 0),
        to_dungeon_id="crypt",
        to_level_number=2,
        to_position=(0, 0),
        to_facing=Direction.NORTH,
    )
    corridor = LevelSpec(
        number=1,
        width=4,
        height=1,
        entrance=(0, 0),
        edges={f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 4)},
        areas=(
            AreaSpec(
                id="vault",
                name="Vault",
                description="A low vault with a flagstone floor.",
                referee_notes=AREA_NOTES,
                cells=((2, 0), (3, 0)),
            ),
        ),
        transitions=(stairs,),
        wandering=WanderingSpec(chance_in_six=0),
        name=CORRIDOR_NAME,
        description=CORRIDOR_DESCRIPTION,
        referee_notes=CORRIDOR_NOTES,
    )
    cellar = LevelSpec(
        number=2,
        width=1,
        height=1,
        wandering=WanderingSpec(chance_in_six=0),
        name=CELLAR_NAME,
        description=CELLAR_DESCRIPTION,
        referee_notes=CELLAR_NOTES,
    )
    tower_floor = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), wandering=WanderingSpec(chance_in_six=0))
    return Adventure(
        name="The sunken abbey",
        town=TownSpec(name="Startingdale", referee_notes=TOWN_NOTES, travel_turns={"crypt": 1, "tower": 1}),
        dungeons=(
            DungeonSpec(
                id="crypt",
                name="The Crypt",
                description=CRYPT_DESCRIPTION,
                referee_notes=CRYPT_NOTES,
                levels=(corridor, cellar),
            ),
            DungeonSpec(
                id="tower",
                name="The Tower",
                description=TOWER_DESCRIPTION,
                referee_notes=TOWER_NOTES,
                levels=(tower_floor,),
            ),
        ),
        referee_sections=(
            RefereeSection(kind="background", title=SECTION_TITLES[0], text=SECTION_TEXTS[0]),
            RefereeSection(kind="running", title=SECTION_TITLES[1], text=SECTION_TEXTS[1]),
        ),
        roster=(
            RosterEntry(id="anselm", name=ROSTER_NAMES[0], description=ROSTER_DESCRIPTIONS[0]),
            RosterEntry(id="gnaw-tooths", name=ROSTER_NAMES[1], kind="faction", description=ROSTER_DESCRIPTIONS[1]),
        ),
    )

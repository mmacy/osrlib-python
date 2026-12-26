"""Marching and encounters on a six-mile hex map, using the SRD's wilderness rules."""

from dataclasses import dataclass

from osrlib.core._arguments import _require_bool, _require_collaborators, _require_enum, _require_int
from osrlib.core._descriptions import _StrEnum
from osrlib.core.clock import ROUNDS_PER_DAY
from osrlib.core.dice import roll
from osrlib.core.frozen import FrozenMap
from osrlib.core.npc import HighLevelPartyRow
from osrlib.core.rng import RngStream, StreamName
from osrlib.core.tables import EncounterTableRow, MonsterEncounterEntry, NpcPartyEncounterEntry
from osrlib.data import load_encounter_tables

__all__ = [
    "HEX_PARTS",
    "TERRAIN_RULES",
    "TRAVEL_STREAM",
    "WILDERNESS_STREAM",
    "Terrain",
    "TerrainRules",
    "crossed_after",
    "evasion_chance",
    "roll_catch_up",
    "roll_encounter_check",
    "roll_encounter_distance",
    "roll_encounter_hour",
    "roll_evasion",
    "roll_flight_direction",
    "roll_foraging",
    "roll_losing_direction",
    "roll_wilderness_encounter",
    "rounds_to_leave",
]

TRAVEL_STREAM = StreamName.TRAVEL
"""The stream key for navigation and foraging."""

WILDERNESS_STREAM = StreamName.WILDERNESS
"""The stream key for wilderness encounters, evasion and pursuit."""


class Terrain(_StrEnum):
    """The terrain of one hex."""

    CLEAR = "clear"
    GRASSLAND = "grassland"
    SETTLED = "settled"
    CITY = "city"
    FOREST = "forest"
    HILLS = "hills"
    BARREN = "barren"
    DESERT = "desert"
    JUNGLE = "jungle"
    SWAMP = "swamp"
    MOUNTAINS = "mountains"
    WATER = "water"


@dataclass(frozen=True, slots=True)
class TerrainRules:
    """Cost and chances in six for the occupied hex, with its printed d8 column."""

    cost: int
    lost_in_six: int
    encounter_in_six: int
    column: str | None
    dense_woodland: bool = False

    @property
    def walkable(self) -> bool:
        """Whether a party on foot may enter this terrain."""
        return self.column is not None


# Wilderness_Adventuring.md (Open Game Content): "Broken lands, desert, forest, hills: 33% slower."
# Losing direction lists "Barren lands, hills, mountains, woods: 2-in-6." Encounter chances use
# "Aerial, barren, desert, forest, hills: 2-in-6." osrlib identifies broken with barren and woods
# with forest. Cities and settled lands have normal speed and no chance of losing direction.
# For Evasion_and_Pursuit.md's "dense woodland", osrlib counts forest and jungle.
TERRAIN_RULES = FrozenMap(
    {
        Terrain.CLEAR: TerrainRules(60, 1, 1, "Clear, Grasslands"),
        Terrain.GRASSLAND: TerrainRules(60, 1, 1, "Clear, Grasslands"),
        Terrain.SETTLED: TerrainRules(60, 0, 1, "Settled"),
        Terrain.CITY: TerrainRules(60, 0, 1, "City"),
        Terrain.FOREST: TerrainRules(90, 2, 2, "Forest", dense_woodland=True),
        Terrain.HILLS: TerrainRules(90, 2, 2, "Barren, Hills, Mountains"),
        Terrain.BARREN: TerrainRules(90, 2, 2, "Barren, Hills, Mountains"),
        Terrain.DESERT: TerrainRules(90, 3, 2, "Desert"),
        Terrain.JUNGLE: TerrainRules(120, 3, 3, "Jungle", dense_woodland=True),
        Terrain.SWAMP: TerrainRules(120, 3, 3, "Swamp"),
        Terrain.MOUNTAINS: TerrainRules(120, 2, 3, "Barren, Hills, Mountains"),
        Terrain.WATER: TerrainRules(0, 0, 0, None),
    }
)
"""Rules for each terrain. Water has no land encounter column and cannot be walked."""

_ROAD_COST = 40
_FOUR_HOURS = ROUNDS_PER_DAY // 6
# Four hours (1,440 rounds) times lcm(40, 60, 90, 120). Keep this unit stable for saved progress.
HEX_PARTS = 518_400
"""Parts per hex. Every integer movement rate covers a whole number of parts per round on any terrain."""


def _land(terrain: Terrain) -> TerrainRules:
    rule = TERRAIN_RULES[_require_enum("terrain", terrain, Terrain)]
    if not rule.walkable:
        raise ValueError("a land party cannot travel on water")
    return rule


def _march(terrain: Terrain, rate: int, road: bool, crossed: int) -> tuple[int, int]:
    rule = _land(terrain)
    _require_int("rate", rate, low=1)
    _require_bool("road", road)
    _require_int("crossed", crossed, 0, HEX_PARTS - 1)
    # A road replaces the terrain. The party covers its rate in cost units every four hours.
    cost = _ROAD_COST if road else rule.cost
    pace = rate * (HEX_PARTS // (_FOUR_HOURS * cost))
    return pace, (HEX_PARTS - crossed + pace - 1) // pace


def rounds_to_leave(terrain: Terrain, rate: int, *, road: bool = False, crossed: int = 0) -> int:
    """Return whole rounds needed to leave this hex, rounding up only the final round.

    Pass the party's positive movement rate and the parts already crossed, even after changing route.
    Water, zero speed and progress outside the current hex raise ValueError.
    """
    _, rounds = _march(terrain, rate, road, crossed)
    return rounds


def crossed_after(terrain: Terrain, rate: int, rounds: int, *, road: bool = False, crossed: int = 0) -> int:
    """Return progress after a march, reaching [`HEX_PARTS`][osrlib.core.wilderness.HEX_PARTS] on arrival.

    A march ends at the hex boundary. Passing more rounds than needed raises ValueError.
    """
    pace, remaining = _march(terrain, rate, road, crossed)
    _require_int("rounds", rounds, 0, remaining)
    return min(HEX_PARTS, crossed + rounds * pace)


def roll_losing_direction(terrain: Terrain, stream: RngStream) -> tuple[int | None, int]:
    """Return the referee's d6 and the error in hex sides, −1 left, 0 on course, or +1 right.

    No die is rolled in cities or settled land.
    """
    _require_collaborators(stream=stream)
    chance = _land(terrain).lost_in_six
    if not chance:
        return None, 0
    die = stream.randbelow(6) + 1
    return die, (-1, 1)[stream.randbelow(2)] if die <= chance else 0


def roll_foraging(stream: RngStream) -> int:
    """Return the number fed today, zero on a failed check."""
    _require_collaborators(stream=stream)
    return stream.randbelow(6) + 1 if stream.randbelow(6) == 0 else 0


def roll_encounter_hour(stream: RngStream) -> int:
    """Return the hours until the day's check, from 1 to 12."""
    _require_collaborators(stream=stream)
    return stream.randbelow(12) + 1


def roll_encounter_check(chance_in_six: int, stream: RngStream) -> tuple[int | None, bool]:
    """Return the d6 and whether an encounter occurs. Zero chance skips the draw."""
    _require_collaborators(stream=stream)
    _require_int("chance_in_six", chance_in_six, 0, 6)
    if not chance_in_six:
        return None, False
    die = stream.randbelow(6) + 1
    return die, die <= chance_in_six


def roll_encounter_distance(*, surprised: bool, stream: RngStream) -> int:
    """Return distance in feet. Pass True if either or both sides are surprised."""
    _require_collaborators(stream=stream)
    _require_bool("surprised", surprised)
    return 30 * roll("1d4" if surprised else "4d6", stream).total


def evasion_chance(
    terrain: Terrain,
    *,
    fleeing: int,
    pursuers: int,
    fleeing_rate: int,
    pursuit_rate: int,
    fleeing_surprised: bool = False,
    pursuers_surprised: bool = False,
) -> int:
    """Return the percent chance of evasion for two groups of positive size and nonnegative speed.

    Surprise on just one side takes precedence. Otherwise, apply speed and woodland modifiers
    to the table chance before enforcing the minimum.
    """
    woods = _land(terrain).dense_woodland
    _require_int("fleeing", fleeing, low=1)
    _require_int("pursuers", pursuers, low=1)
    _require_int("fleeing_rate", fleeing_rate, low=0)
    _require_int("pursuit_rate", pursuit_rate, low=0)
    _require_bool("fleeing_surprised", fleeing_surprised)
    _require_bool("pursuers_surprised", pursuers_surprised)
    if fleeing_surprised != pursuers_surprised:
        return 100 if pursuers_surprised else (10 if woods else 0)
    chance = next(
        band.chance
        for band in reversed(load_encounter_tables().evasion)
        if fleeing >= band.fleeing and pursuers >= band.pursuers
    )
    if fleeing_rate != pursuit_rate:
        if fleeing_rate >= 2 * pursuit_rate:
            chance += 25
        elif pursuit_rate >= 2 * fleeing_rate:
            chance -= 25
    return min(100, max(5, chance + (25 if woods else 0)))


def roll_evasion(chance: int, stream: RngStream) -> bool:
    """Roll the percent chance from [`evasion_chance`][osrlib.core.wilderness.evasion_chance].

    Automatic escape and impossible escape take no draw.
    """
    _require_collaborators(stream=stream)
    _require_int("chance", chance, 0, 100)
    return chance == 100 or (chance > 0 and stream.randbelow(100) < chance)


def roll_catch_up(*, fleeing_rate: int, pursuit_rate: int, stream: RngStream) -> bool:
    """Return whether the pursuers catch up today. Only faster pursuers roll."""
    _require_collaborators(stream=stream)
    _require_int("fleeing_rate", fleeing_rate, low=0)
    _require_int("pursuit_rate", pursuit_rate, low=0)
    return pursuit_rate > fleeing_rate and stream.randbelow(2) == 0


def roll_flight_direction(stream: RngStream) -> int:
    """Return a d6 roll for the direction of a day's flight, from 1 to 6."""
    _require_collaborators(stream=stream)
    return stream.randbelow(6) + 1


def roll_wilderness_encounter(terrain: Terrain, stream: RngStream) -> EncounterTableRow:
    """Roll the terrain d8 and sub-table d12 and return the row for the encountered group.

    Each monster group picks one variant and uses its wilderness count. Use
    [`generate_high_level_party`][osrlib.core.npc.generate_high_level_party] for a
    [`HighLevelPartyRow`][osrlib.core.npc.HighLevelPartyRow]. Its role sizes are already rolled.
    For all other rows, roll the count and select individuals as for a dungeon encounter.
    """
    _require_collaborators(stream=stream)
    label = _land(terrain).column
    assert label is not None
    tables = load_encounter_tables()
    column = tables.wilderness_by_terrain[label][stream.randbelow(8)]
    index = stream.randbelow(12)
    name = tables.wilderness_columns[column].names[index]
    if roles := tables.high_level_parties.get(name):
        counts = tuple(roll(role.count_dice, stream).total if role.count_dice else 1 for role in roles)
        return HighLevelPartyRow(
            roll=index + 1,
            name=name,
            entry=NpcPartyEncounterEntry(party_kind="expert"),
            count_fixed=sum(counts),
            role_counts=counts,
        )
    if name in ("Basic Adventurers", "Expert Adventurers"):
        kind = "basic" if name == "Basic Adventurers" else "expert"
        composition = next(c for c in tables.npc_compositions if c.kind == kind)
        return EncounterTableRow(
            roll=index + 1,
            name=name,
            entry=NpcPartyEncounterEntry(party_kind=kind),
            count_dice=composition.count_dice,
        )
    groups = tables.wilderness_groups[name]
    group = groups[0] if len(groups) == 1 else groups[stream.randbelow(len(groups))]
    return EncounterTableRow(
        roll=index + 1,
        name=name,
        entry=MonsterEncounterEntry(monster_ids=(group.monster_id,)),
        count_fixed=group.count.fixed,
        count_dice=group.count.dice,
    )

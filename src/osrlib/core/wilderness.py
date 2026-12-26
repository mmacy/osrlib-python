"""Travel on foot, wandering encounters, and evasion on a six-mile hex map.

Look up the terrain of the current hex in [`TERRAIN_RULES`][osrlib.core.wilderness.TERRAIN_RULES] for its
travel cost and chances of losing direction and meeting a wandering group. Use
[`rounds_to_leave`][osrlib.core.wilderness.rounds_to_leave] to plan a crossing and
[`crossed_after`][osrlib.core.wilderness.crossed_after] to record a partial march.
Your game tracks time and position. These functions need no map or game state.

Use the stream keys [`TRAVEL_STREAM`][osrlib.core.wilderness.TRAVEL_STREAM] for direction and food and
[`WILDERNESS_STREAM`][osrlib.core.wilderness.WILDERNESS_STREAM] for the daily encounter check. Roll distance,
evasion, and pursuit on [`StreamName.ENCOUNTER`][osrlib.core.rng.StreamName.ENCOUNTER], as the game does, so a
check that the players never see can't change a chase.
Each roll validates its arguments before drawing from the stream.

Typical usage:

```python
from osrlib.core import wilderness as wild
from osrlib.core.rng import RngStreams

terrain = wild.Terrain.JUNGLE
streams = RngStreams(42)
print(wild.rounds_to_leave(terrain, rate=120))
# 1440
stream = streams.get(wild.WILDERNESS_STREAM)
chance = wild.TERRAIN_RULES[terrain].encounter_in_six
die, met = wild.roll_encounter_check(chance, stream)
if met:
    row = wild.roll_wilderness_encounter(terrain, stream)
    assert row.name == "Wyvern"
```
"""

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
"""The stream key for the daily encounter check and the group that it brings."""


class Terrain(_StrEnum):
    """The terrain of one hex, used as a key in [`TERRAIN_RULES`][osrlib.core.wilderness.TERRAIN_RULES].

    Use `WATER` to mark hexes a party on foot can't enter. All other values support land travel.
    """

    CLEAR = "clear"
    """Open ground with normal movement and a 1-in-6 chance of losing direction."""

    GRASSLAND = "grassland"
    """Grasslands use the same rules and encounter table as clear ground."""

    SETTLED = "settled"
    """Settled countryside where the party can always find its way."""

    CITY = "city"
    """Urban terrain with a separate encounter table from settled countryside."""

    FOREST = "forest"
    """Woods slow travel to two-thirds speed and help the party evade pursuit."""

    HILLS = "hills"
    """Hills share a wandering monster table with barren lands and mountains."""

    BARREN = "barren"
    """Broken land with the same travel and encounter rules as hills."""

    DESERT = "desert"
    """Desert slows travel to two-thirds speed, with a 3-in-6 chance of losing direction."""

    JUNGLE = "jungle"
    """Jungle halves travel speed and counts as dense woodland for evasion."""

    SWAMP = "swamp"
    """Marshland halves travel speed. Encounters can include swimmers."""

    MOUNTAINS = "mountains"
    """Mountains halve travel speed, with a 2-in-6 chance of losing direction."""

    WATER = "water"
    """Impassable on foot. Land travel and encounter rolls reject this terrain."""


@dataclass(frozen=True, slots=True)
class TerrainRules:
    """Travel and encounter rules for one terrain in [`TERRAIN_RULES`][osrlib.core.wilderness.TERRAIN_RULES].

    Attributes:
        cost: Movement rate needed to cross a hex in four hours off road. Zero for water.
        lost_in_six: Chance in six of losing direction, or zero for no check.
        encounter_in_six: Chance in six to pass to
            [`roll_encounter_check`][osrlib.core.wilderness.roll_encounter_check].
        column: Key in [`wilderness_by_terrain`][osrlib.core.tables.EncounterTables.wilderness_by_terrain],
            or `None` for water.
        dense_woodland: Whether the terrain helps the fleeing side evade pursuit.
    """

    cost: int
    lost_in_six: int
    encounter_in_six: int
    column: str | None
    dense_woodland: bool = False

    @property
    def walkable(self) -> bool:
        """Return whether a party on foot can enter this terrain."""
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
"""Look up [`TerrainRules`][osrlib.core.wilderness.TerrainRules] by [`Terrain`][osrlib.core.wilderness.Terrain].

Barren terrain includes broken lands. Forest includes woods. Cities and settled lands have
normal speed and no chance of losing direction. Water has no land encounter column."""

_ROAD_COST = 40
_FOUR_HOURS = ROUNDS_PER_DAY // 6
# Four hours (1,440 rounds) times lcm(40, 60, 90, 120). Keep this unit stable for saved progress.
HEX_PARTS = 518_400
"""Number of equal parts in a six-mile hex.

Divide [`crossed_after`][osrlib.core.wilderness.crossed_after]'s result by this value for
the fraction crossed. Every integer movement rate covers a whole number of parts per round."""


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
    # The road cost replaces the terrain cost. Divide first to get whole parts per round per foot of movement.
    cost = _ROAD_COST if road else rule.cost
    pace = rate * (HEX_PARTS // (_FOUR_HOURS * cost))
    return pace, (HEX_PARTS - crossed + pace - 1) // pace


def rounds_to_leave(terrain: Terrain, rate: int, *, road: bool = False, crossed: int = 0) -> int:
    """Return the rounds needed to reach the next hex, rounding up the last round.

    A round lasts ten seconds. For example, a party moving at 120 feet can cross a clear
    hex in two hours, or four clear hexes in eight hours.

    Args:
        terrain: The land terrain of the current hex.
        rate: The slowest member's base movement rate in feet, a positive integer.
        road: Use the road cost of 40 in place of the terrain cost.
        crossed: Parts already covered, from zero up to but excluding
            [`HEX_PARTS`][osrlib.core.wilderness.HEX_PARTS]. Use the result of
            [`crossed_after`][osrlib.core.wilderness.crossed_after] even if the party changes pace.

    Raises:
        ValueError: If the terrain is unknown or water, `rate` or `crossed` is outside its
            integer range, or `road` isn't a boolean.

    Examples:
        ```python
        from osrlib.core import wilderness as wild

        print(wild.rounds_to_leave(wild.Terrain.CLEAR, rate=120))
        # 720
        ```
    """
    _, rounds = _march(terrain, rate, road, crossed)
    return rounds


def crossed_after(terrain: Terrain, rate: int, rounds: int, *, road: bool = False, crossed: int = 0) -> int:
    """Return the total parts of this hex crossed after marching for the given rounds.

    On arrival the result equals [`HEX_PARTS`][osrlib.core.wilderness.HEX_PARTS]. Start the next
    hex at zero. If the party stops earlier, pass the result as `crossed` when it resumes.

    Args:
        terrain: The land terrain of the current hex.
        rate: The slowest member's base movement rate in feet, a positive integer.
        rounds: Whole rounds marched, from zero through the result of
            [`rounds_to_leave`][osrlib.core.wilderness.rounds_to_leave] for the same inputs.
        road: Use the road cost of 40 in place of the terrain cost.
        crossed: Parts already covered, from zero up to but excluding `HEX_PARTS`.

    Raises:
        ValueError: If the terrain is unknown or water, `road` isn't a boolean, or any
            numeric argument falls outside its integer range, including a march past the boundary.

    Examples:
        ```python
        from osrlib.core import wilderness as wild

        terrain = wild.Terrain.MOUNTAINS
        halfway = wild.crossed_after(terrain, rate=30, rounds=8 * 360)
        assert halfway == wild.HEX_PARTS // 2
        print(wild.rounds_to_leave(terrain, rate=30, road=True, crossed=halfway))
        # 960
        ```
    """
    pace, remaining = _march(terrain, rate, road, crossed)
    _require_int("rounds", rounds, 0, remaining)
    return min(HEX_PARTS, crossed + rounds * pace)


def roll_losing_direction(terrain: Terrain, stream: RngStream) -> tuple[int | None, int]:
    """Check whether the party veers off course and choose a side if it does.

    Args:
        terrain: The land terrain of the current hex.
        stream: A stream from [`RngStreams.get`][osrlib.core.rng.RngStreams.get] with the key
            [`TRAVEL_STREAM`][osrlib.core.wilderness.TRAVEL_STREAM].

    Returns:
        A pair of the referee's d6 roll and the turn in hex sides. A turn of `-1` means left,
            `0` means straight ahead, and `1` means right. Cities and settled lands give
            `(None, 0)` without a draw.

    Raises:
        ValueError: If the terrain isn't walkable or the stream lacks a callable `randbelow`.

    Examples:
        ```python
        from osrlib.core import wilderness as wild
        from osrlib.core.rng import RngStreams

        stream = RngStreams(42).get(wild.TRAVEL_STREAM)
        print(wild.roll_losing_direction(wild.Terrain.JUNGLE, stream))
        # (1, -1)
        ```
    """
    _require_collaborators(stream=stream)
    chance = _land(terrain).lost_in_six
    if not chance:
        return None, 0
    die = stream.randbelow(6) + 1
    return die, (-1, 1)[stream.randbelow(2)] if die <= chance else 0


def roll_foraging(stream: RngStream) -> tuple[int, int]:
    """Return the d6 check and how many people the party can feed by foraging today.

    The party has a 1-in-6 chance to feed 1d6 people. A failed check feeds zero.
    Compare the number fed with the party size to work out how many rations to use.

    Args:
        stream: A stream from [`RngStreams.get`][osrlib.core.rng.RngStreams.get] with the key
            [`TRAVEL_STREAM`][osrlib.core.wilderness.TRAVEL_STREAM].

    Raises:
        ValueError: If the stream lacks a callable `randbelow`.

    Examples:
        ```python
        from osrlib.core import wilderness as wild
        from osrlib.core.rng import RngStreams

        stream = RngStreams(42).get(wild.TRAVEL_STREAM)
        die, fed = wild.roll_foraging(stream)
        print(max(0, 4 - fed))
        # 1
        ```
    """
    _require_collaborators(stream=stream)
    die = stream.randbelow(6) + 1
    return die, stream.randbelow(6) + 1 if die == 1 else 0


def roll_encounter_hour(stream: RngStream) -> int:
    """Return a delay of 1 to 12 hours for a wilderness encounter check.

    When that many hours have passed, use
    [`roll_encounter_check`][osrlib.core.wilderness.roll_encounter_check] for the terrain the party occupies then.

    Args:
        stream: A stream from [`RngStreams.get`][osrlib.core.rng.RngStreams.get] with the key
            [`WILDERNESS_STREAM`][osrlib.core.wilderness.WILDERNESS_STREAM].

    Raises:
        ValueError: If the stream lacks a callable `randbelow`.

    Examples:
        ```python
        from osrlib.core import wilderness as wild
        from osrlib.core.rng import RngStreams

        stream = RngStreams(42).get(wild.WILDERNESS_STREAM)
        print(wild.roll_encounter_hour(stream))
        # 4
        ```
    """
    _require_collaborators(stream=stream)
    return stream.randbelow(12) + 1


def roll_encounter_check(chance_in_six: int, stream: RngStream) -> tuple[int | None, bool]:
    """Check whether the party meets a wandering group.

    Args:
        chance_in_six: An integer from 0 to 6. Use `encounter_in_six` from
            [`TERRAIN_RULES`][osrlib.core.wilderness.TERRAIN_RULES] for the terrain's usual chance.
        stream: A stream from [`RngStreams.get`][osrlib.core.rng.RngStreams.get] with the key
            [`WILDERNESS_STREAM`][osrlib.core.wilderness.WILDERNESS_STREAM].

    Returns:
        A pair of the d6 roll and whether it was at most `chance_in_six`. On success, call
            [`roll_wilderness_encounter`][osrlib.core.wilderness.roll_wilderness_encounter].
            Zero chance returns `(None, False)` without a draw. A chance of 6 still rolls.

    Raises:
        ValueError: If the chance isn't an integer from 0 to 6 or the stream lacks a callable `randbelow`.

    Examples:
        ```python
        from osrlib.core import wilderness as wild
        from osrlib.core.rng import RngStreams

        stream = RngStreams(42).get(wild.WILDERNESS_STREAM)
        rules = wild.TERRAIN_RULES[wild.Terrain.SWAMP]
        print(wild.roll_encounter_check(rules.encounter_in_six, stream))
        # (2, True)
        ```
    """
    _require_collaborators(stream=stream)
    _require_int("chance_in_six", chance_in_six, 0, 6)
    if not chance_in_six:
        return None, False
    die = stream.randbelow(6) + 1
    return die, die <= chance_in_six


def roll_encounter_distance(*, surprised: bool, stream: RngStream) -> int:
    """Return the starting distance between the two sides in feet.

    Args:
        surprised: Pass `True` if either or both sides are surprised (1d4 × 30 feet).
            Otherwise the distance is 4d6 × 30 feet.
        stream: A stream from [`RngStreams.get`][osrlib.core.rng.RngStreams.get] with the key
            [`StreamName.ENCOUNTER`][osrlib.core.rng.StreamName.ENCOUNTER].

    Raises:
        ValueError: If `surprised` isn't a boolean or the stream lacks a callable `randbelow`.

    Examples:
        ```python
        from osrlib.core import wilderness as wild
        from osrlib.core.rng import RngStreams, StreamName

        stream = RngStreams(42).get(StreamName.ENCOUNTER)
        print(wild.roll_encounter_distance(surprised=False, stream=stream))
        # 210
        ```
    """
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
    """Return the percentage chance of escape for [`roll_evasion`][osrlib.core.wilderness.roll_evasion].

    If only the pursuers are surprised, escape is automatic. If only the fleeing side is
    surprised, it has a 10% chance in forest or jungle and no chance elsewhere.

    When both or neither are surprised, group sizes set the base chance. Add 25 percentage
    points for forest or jungle. If the fleeing side moves at least twice as fast,
    add 25 points. If the pursuers move at least twice as fast, subtract 25 points.
    Equal rates have no effect. The adjusted chance ranges from 5% to 100%.

    Args:
        terrain: The land terrain of the current hex.
        fleeing: Number trying to escape, at least one.
        pursuers: Number giving chase, at least one.
        fleeing_rate: Movement rate of the fleeing side, zero or more.
        pursuit_rate: Movement rate of the pursuers in the same units, zero or more.
        fleeing_surprised: Whether the pursuers surprised the fleeing side.
        pursuers_surprised: Whether the fleeing side surprised the pursuers.

    Raises:
        ValueError: If the terrain is unknown or water, a size or rate falls outside its
            integer range, or a surprise flag isn't a boolean.

    Examples:
        ```python
        from osrlib.core import wilderness as wild

        chance = wild.evasion_chance(wild.Terrain.CLEAR, fleeing=4, pursuers=3, fleeing_rate=60, pursuit_rate=60)
        print(chance)
        # 70
        ```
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


def roll_evasion(chance: int, stream: RngStream) -> tuple[int | None, bool]:
    """Return the percentile roll and whether the fleeing group escapes.

    Args:
        chance: Percentage from [`evasion_chance`][osrlib.core.wilderness.evasion_chance].
            Zero always fails and 100 always succeeds. Both return `None` for the die without a draw.
        stream: A stream from [`RngStreams.get`][osrlib.core.rng.RngStreams.get] with the key
            [`StreamName.ENCOUNTER`][osrlib.core.rng.StreamName.ENCOUNTER].

    Raises:
        ValueError: If the chance isn't an integer from 0 to 100 or the stream lacks a callable `randbelow`.

    Examples:
        ```python
        from osrlib.core import wilderness as wild
        from osrlib.core.rng import RngStreams, StreamName

        stream = RngStreams(42).get(StreamName.ENCOUNTER)
        print(wild.roll_evasion(70, stream))
        # (16, True)
        ```
    """
    _require_collaborators(stream=stream)
    _require_int("chance", chance, 0, 100)
    if chance in (0, 100):
        return None, chance == 100
    die = stream.randbelow(100) + 1
    return die, die <= chance


def roll_catch_up(*, fleeing_rate: int, pursuit_rate: int, stream: RngStream) -> tuple[int | None, bool]:
    """Return the d2 roll and whether the pursuers catch the fleeing group during a day of pursuit.

    Faster pursuers have a 50% chance and catch up on a 1. If they are no faster,
    the result is `(None, False)` without a draw.

    Args:
        fleeing_rate: Movement rate of the fleeing side, zero or more.
        pursuit_rate: Movement rate of the pursuers in the same units, zero or more.
        stream: A stream from [`RngStreams.get`][osrlib.core.rng.RngStreams.get] with the key
            [`StreamName.ENCOUNTER`][osrlib.core.rng.StreamName.ENCOUNTER].

    Raises:
        ValueError: If a rate isn't a nonnegative integer or the stream lacks a callable `randbelow`.

    Examples:
        ```python
        from osrlib.core import wilderness as wild
        from osrlib.core.rng import RngStreams, StreamName

        stream = RngStreams(42).get(StreamName.ENCOUNTER)
        print(wild.roll_catch_up(fleeing_rate=60, pursuit_rate=120, stream=stream))
        # (1, True)
        ```
    """
    _require_collaborators(stream=stream)
    _require_int("fleeing_rate", fleeing_rate, low=0)
    _require_int("pursuit_rate", pursuit_rate, low=0)
    if pursuit_rate <= fleeing_rate:
        return None, False
    die = stream.randbelow(2) + 1
    return die, die == 1


def roll_flight_direction(stream: RngStream) -> int:
    """Return a d6 roll for the direction of flight after a failed evasion.

    Assign the six neighbouring hexes numbers from 1 to 6 in your map's direction order.

    Args:
        stream: A stream from [`RngStreams.get`][osrlib.core.rng.RngStreams.get] with the key
            [`StreamName.ENCOUNTER`][osrlib.core.rng.StreamName.ENCOUNTER].

    Raises:
        ValueError: If the stream lacks a callable `randbelow`.

    Examples:
        ```python
        from osrlib.core import wilderness as wild
        from osrlib.core.rng import RngStreams, StreamName

        stream = RngStreams(42).get(StreamName.ENCOUNTER)
        directions = ("N", "NE", "SE", "S", "SW", "NW")
        print(directions[wild.roll_flight_direction(stream) - 1])
        # N
        ```
    """
    _require_collaborators(stream=stream)
    return stream.randbelow(6) + 1


def roll_wilderness_encounter(terrain: Terrain, stream: RngStream) -> EncounterTableRow:
    """Roll a wandering group for the terrain, regardless of party level.

    Call this when you know an encounter occurs. To check first, use
    [`roll_encounter_check`][osrlib.core.wilderness.roll_encounter_check].

    Args:
        terrain: The land terrain of the current hex.
        stream: A stream from [`RngStreams.get`][osrlib.core.rng.RngStreams.get] with the key
            [`WILDERNESS_STREAM`][osrlib.core.wilderness.WILDERNESS_STREAM].

    Returns:
        An [`EncounterTableRow`][osrlib.core.tables.EncounterTableRow] with the d12 result
            from the column selected by the terrain d8. For a
            [`HighLevelPartyRow`][osrlib.core.npc.HighLevelPartyRow], pass the entire row to
            [`generate_high_level_party`][osrlib.core.npc.generate_high_level_party].
            Otherwise take `count_fixed` or roll `count_dice`. For basic or expert adventurers,
            pass `row.entry.party_kind` and the count to
            [`generate_npc_party`][osrlib.core.npc.generate_npc_party]. For monsters, use
            `row.entry.monster_ids[0]` for every individual. The roll selects one variant
            with equal probability for the whole group and uses its wilderness count.

    Raises:
        ValueError: If the terrain isn't walkable or the stream lacks a callable `randbelow`.

    Examples:
        ```python
        from osrlib.core import wilderness as wild
        from osrlib.core.rng import RngStreams

        stream = RngStreams(42).get(wild.WILDERNESS_STREAM)
        row = wild.roll_wilderness_encounter(wild.Terrain.FOREST, stream)
        print(row.name, row.count_dice)
        # Lizard, Gecko 1d10
        ```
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

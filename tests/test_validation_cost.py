"""The work of `validate_adventure`, and of what runs after it, grows with the size of the document (#959).

A server validates uploads, so a check that goes through the whole adventure for each trigger lets a document of a few
megabytes hold a request for minutes. Nothing here is timed. The tests count the bytecode instructions that run for
documents of one, two, and three sizes. When the work is linear, each size adds as much as the one before it.
"""

import copy
import gc
import pickle
import sys
import threading
from collections import Counter, deque
from collections.abc import Callable
from pathlib import Path
from types import CodeType

import pytest

import osrlib
import osrlib.crawl.adventure as adventure_module
from crawl_fixtures import build_party
from osrlib.core.ruleset import Ruleset
from osrlib.crawl._adventure_index import _AdventureIndex
from osrlib.crawl._feature_handles import _dungeon_state_reference_problems
from osrlib.crawl._ref_lists import _RefList
from osrlib.crawl.adventure import Adventure, CharacterSpec, TownServiceSpec, TownSpec, validate_adventure
from osrlib.crawl.commands import (
    ApplyHazard,
    EnterDungeon,
    GrantItem,
    HealMember,
    LiftModifier,
    PartyLocation,
    PlaceParty,
    RemoveItem,
    ResolveArea,
    SetDoorState,
    SetFlag,
    SetHiddenState,
    SetTrapState,
    SpawnMonsters,
    TakeTreasure,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    FeatureSpec,
    FeatureUseSpec,
    KeyedEncounter,
    KeyedMonster,
    LastingModifier,
    LevelSpec,
    PriceItemSpec,
    PriceSpec,
    TransitionSpec,
    TrapEffect,
    TrapSpec,
    ValuableSpec,
    WanderingSpec,
    edge_key,
)
from osrlib.crawl.gates import HasItemCondition, KeyedGroupCondition, MemberCondition, TrapStateCondition
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.review import review_adventure
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import (
    AreaEnteredPattern,
    DungeonEnteredPattern,
    FeatureUsedPattern,
    ItemAcquiredPattern,
    LevelEnteredPattern,
    MemberDiedPattern,
    MonsterDefeatedPattern,
    TownEnteredPattern,
    TreasureSoldPattern,
    TriggerSpec,
)
from osrlib.crawl.views import _first_area
from osrlib.data import load_equipment, load_monsters, load_spells
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game

PACKAGE = str(Path(osrlib.__file__).parent)
HOME = TownEnteredPattern()
HERE = {"dungeon_id": "d", "level_number": 1}


def _level(number: int = 1, width: int = 2, **fields) -> LevelSpec:
    fields = {"areas": (AreaSpec(id="hall", cells=((0, 0),)),), "entrance": (0, 0), **fields}
    return LevelSpec(number=number, width=width, height=1, wandering=WanderingSpec(enabled=False), **fields)


def _adventure(*levels: LevelSpec, **fields) -> Adventure:
    dungeons = (DungeonSpec(id="d", levels=levels or (_level(),)),)
    return Adventure(**{"name": "A", "town": TownSpec(name="T"), "dungeons": dungeons, **fields})


def _trigger(index: int, when=HOME, *consequences, **fields) -> TriggerSpec:
    return TriggerSpec(id=f"t{index}", when=when, consequences=consequences, **fields)


def _cache(index: int, **fields) -> FeatureSpec:
    return FeatureSpec(**{"id": f"f{index}", "kind": "treasure_cache", "cell": (0, 0), **fields})


def _lever(index: int, **fields) -> FeatureSpec:
    use = FeatureUseSpec(label="Pull", price=PriceSpec(items=(PriceItemSpec(item_id="torch"),)))
    return FeatureSpec(id=f"f{index}", kind="custom", use=use, **fields)


def _ruby(index: int) -> ValuableSpec:
    return ValuableSpec(id=f"ruby{index}", kind="gem", value_gp=1)


def _stairs(position: tuple[int, int], level: int = 1) -> TransitionSpec:
    return TransitionSpec(
        kind="stairs_down",
        position=position,
        hidden=True,
        to_dungeon_id="d",
        to_level_number=level,
        to_position=(0, 0),
        to_facing=Direction.NORTH,
    )


def _triggers_and_quests(n: int) -> Adventure:
    clause = TriggerClause(pattern=HOME)
    quests = tuple(QuestSpec(id=f"q{i}", name="Q", objectives=(ObjectiveSpec(id="o", when=clause),)) for i in range(n))
    return _adventure(triggers=tuple(_trigger(i, HOME, SetFlag(key="k", value=1)) for i in range(n)), quests=quests)


def _valuables(n: int) -> Adventure:
    triggers = tuple(
        _trigger(
            i,
            ItemAcquiredPattern(item_id=f"ruby{i}"),
            RemoveItem(character_id="@party", item_id=f"ruby{i}"),
            conditions=(HasItemCondition(item_id=f"ruby{i}"),),
        )
        for i in range(n)
    )
    sales = tuple(_trigger(f"s{i}", TreasureSoldPattern(item_id=f"ruby{i}")) for i in range(n))
    town = TownSpec(name="T", offered_services=(TownServiceSpec(kind="treasure_buyer", name="B"),))
    level = _level(features=tuple(_cache(i, valuables=(_ruby(i),)) for i in range(n)))
    return _adventure(level, triggers=(*triggers, *sales), town=town)


def _dungeons(n: int) -> Adventure:
    place = {"kind": "dungeon", "level_number": 1, "position": (0, 0), "facing": Direction.NORTH}
    return _adventure(
        dungeons=tuple(DungeonSpec(id=f"d{i}", levels=(_level(),)) for i in range(n)),
        town=TownSpec(name="T", travel_turns={f"d{i}": 1 for i in range(n)}),
        triggers=tuple(
            _trigger(
                i,
                DungeonEnteredPattern(dungeon_id=f"d{i}"),
                PlaceParty(location=PartyLocation(dungeon_id=f"d{i}", **place)),
            )
            for i in range(n)
        ),
    )


def _levels(n: int) -> Adventure:
    return _adventure(
        *(_level(i + 1, transitions=(_stairs((0, 0), n - i),)) for i in range(n)),
        triggers=tuple(_trigger(i, LevelEnteredPattern(dungeon_id="d", level_number=i + 1)) for i in range(n)),
    )


def _areas(n: int) -> Adventure:
    encounter = KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=1),))
    trap = TrapSpec(kind="room", trigger="enter", effect=TrapEffect(damage_dice="1d4"))
    areas = tuple(AreaSpec(id=f"a{i}", cells=((i, 0),), encounter=encounter, trap=trap) for i in range(n))
    triggers = tuple(
        _trigger(
            i,
            AreaEnteredPattern(area_id=f"a{i}", **HERE),
            ResolveArea(area_id=f"a{i}", **HERE),
            SetTrapState(area_id=f"a{i}", state="armed", **HERE),
            conditions=(
                KeyedGroupCondition(area_id=f"a{i}", state="gone", **HERE),
                TrapStateCondition(area_id=f"a{i}", state="sprung", **HERE),
            ),
        )
        for i in range(n)
    )
    features = tuple(_cache(i, cell=(i, 0)) for i in range(n))
    return _adventure(_level(width=n, areas=areas, features=features), triggers=triggers)


def _features(n: int) -> Adventure:
    trap = TrapSpec(kind="treasure", trigger="open", effect=TrapEffect(damage_dice="1d4"))
    caches = tuple(_cache(f"h{i}", hidden=True, trap=trap) for i in range(n))
    triggers = tuple(
        _trigger(
            i,
            FeatureUsedPattern(feature_id=f"f{i}", **HERE),
            SetHiddenState(feature_id=f"fh{i}", found=True, **HERE),
            SetTrapState(feature_id=f"fh{i}", state="armed", **HERE),
        )
        for i in range(n)
    )
    return _adventure(_level(features=(*(_lever(i, cell=(0, 0)) for i in range(n)), *caches)), triggers=triggers)


def _town_features(n: int) -> Adventure:
    return _adventure(
        town=TownSpec(name="T", features=tuple(_lever(i) for i in range(n))),
        triggers=tuple(_trigger(i, FeatureUsedPattern(feature_id=f"f{i}")) for i in range(n)),
    )


def _cells(n: int) -> Adventure:
    doors = {edge_key((i, 0), Direction.EAST): Edge(kind=EdgeKind.DOOR, door=DoorSpec()) for i in range(n)}
    door = {"direction": Direction.EAST, "open": True}
    return _adventure(
        _level(width=n + 1, edges=doors, transitions=tuple(_stairs((i, 0)) for i in range(n))),
        triggers=tuple(
            _trigger(i, HOME, SetHiddenState(x=i, y=0, found=True, **HERE), SetDoorState(x=i, y=0, **door, **HERE))
            for i in range(n)
        ),
    )


def _characters(n: int) -> Adventure:
    hazard = ApplyHazard(character_ids=tuple(f"c{i}" for i in range(n)), effect=TrapEffect(damage_dice="1d4"))
    triggers = tuple(
        _trigger(
            i,
            MemberDiedPattern(character_ref=f"c{i}"),
            HealMember(character_id=f"c{i}", amount=1),
            conditions=(MemberCondition(character_ref=f"c{i}"),),
        )
        for i in range(n)
    )
    return _adventure(
        characters=tuple(CharacterSpec(id=f"c{i}", name="C", class_id="thief") for i in range(n)),
        triggers=(*triggers, _trigger("h", HOME, hazard)),
    )


def _bundle(n: int) -> Adventure:
    goblin, dagger = load_monsters().get("goblin"), load_equipment().get("dagger")
    spell = load_spells().get("fire_ball")
    scroll = {"character_id": "@party", "item_id": "spell_scroll_1"}
    return _adventure(
        _level(
            width=n,
            areas=tuple(
                AreaSpec(
                    id=f"a{i}",
                    cells=((i, 0),),
                    encounter=KeyedEncounter(monsters=(KeyedMonster(template_id=f"m{i}", count_fixed=1),)),
                )
                for i in range(n)
            ),
            features=(_cache(0, item_ids=tuple(f"i{i}" for i in range(n))),),
        ),
        monsters=tuple(goblin.model_copy(update={"id": f"m{i}", "family_id": f"m{i}"}) for i in range(n)),
        items=tuple(dagger.model_copy(update={"id": f"i{i}"}) for i in range(n)),
        spells=tuple(spell.model_copy(update={"id": f"s{i}"}) for i in range(n)),
        triggers=tuple(
            _trigger(
                i,
                MonsterDefeatedPattern(template_id=f"m{i}"),
                SpawnMonsters(template_id=f"m{i}", count_fixed=1, distance_feet=30),
                GrantItem(character_id="@party", item_id=f"i{i}"),
                GrantItem(spell_ids=(f"s{i}",), **scroll),
            )
            for i in range(n)
        ),
    )


def _hazards(n: int) -> Adventure:
    def lay(index: int) -> ApplyHazard:
        modifiers = ({"kind": "attack_bonus", "value": -1},)
        modifier = LastingModifier(id=f"x{index}", label="Curse", modifiers=modifiers)
        return ApplyHazard(character_ids=("@party",), effect=TrapEffect(modifier=modifier))

    return _adventure(
        triggers=tuple(
            _trigger(i, HOME, lay(i), LiftModifier(character_ids=("@party",), modifier_id=f"x{i}")) for i in range(n)
        )
    )


DOCUMENTS = {
    "triggers and quests": _triggers_and_quests,
    "valuables": _valuables,
    "dungeons": _dungeons,
    "levels": _levels,
    "areas": _areas,
    "features": _features,
    "town features": _town_features,
    "cells": _cells,
    "characters": _characters,
    "bundled entries": _bundle,
    "hazards": _hazards,
}
"""What builds a document of size `n`, by what it has `n` of. Something else in it names each of them."""


def _validate(adventure: Adventure) -> Callable[[], object]:
    return lambda: validate_adventure(adventure, load_monsters(), load_equipment())


def _start(adventure: Adventure) -> Callable[[], object]:
    return lambda: GameSession.new(build_party(), adventure, seed=1)


def _load(adventure: Adventure) -> Callable[[], object]:
    save = save_game(GameSession.new(build_party(), adventure, seed=1))
    return lambda: load_game(save)


def _review(adventure: Adventure) -> Callable[[], object]:
    return lambda: review_adventure(adventure, load_monsters(), load_equipment(), Ruleset(referee="absent"))


def _instructions(call: Callable[[], object]) -> int:
    """Return how many bytecode instructions of osrlib a call runs, in every function it reaches.

    The monitoring sees the whole process. The count leaves out the other threads, such as the one the parallel test
    runner reads its messages on, and the garbage collector, which can run the cleanup of anything an earlier test left.
    """
    monitoring = sys.monitoring
    tool = next(tool for tool in range(6) if monitoring.get_tool(tool) is None)
    thread = threading.get_ident()
    count = 0

    def counted(code: CodeType, offset: int) -> None:
        nonlocal count
        if code.co_filename.startswith(PACKAGE) and threading.get_ident() == thread:
            count += 1

    collecting = gc.isenabled()
    gc.collect()
    gc.disable()
    monitoring.use_tool_id(tool, "test_validation_cost")
    try:
        monitoring.register_callback(tool, monitoring.events.INSTRUCTION, counted)
        monitoring.set_events(tool, monitoring.events.INSTRUCTION)
        call()
    finally:
        monitoring.set_events(tool, 0)
        monitoring.register_callback(tool, monitoring.events.INSTRUCTION, None)
        monitoring.free_tool_id(tool)
        if collecting:
            gc.enable()
    return count


@pytest.mark.parametrize("work", [_validate, _start, _load, _review])
@pytest.mark.parametrize("build", DOCUMENTS.values(), ids=DOCUMENTS)
def test_the_work_grows_with_the_document(build, work):
    size = 8
    work(build(size))()  # The first call also loads the catalogs.
    one, two, three = (_instructions(work(build(size * times))) for times in (1, 2, 3))
    # Work that goes through the document for each of its entries costs `c` instructions for each pair, and the second
    # step then adds 2 * c * size * size more than the first. A lookup of one entry in a list of `size` is several.
    pairs = 2 * size * size
    assert (three - two) - (two - one) < pairs / 2, f"{one}, {two}, and {three} instructions"


def test_each_reference_set_is_collected_once(monkeypatch):
    calls: Counter[str] = Counter()

    def count(name: str) -> None:
        collect = getattr(adventure_module, name)

        def counted(*args):
            calls[name] += 1
            return collect(*args)

        monkeypatch.setattr(adventure_module, name, counted)

    helpers = ("_authored_valuables", "_laid_modifier_ids", "_effective_spells")
    for name in helpers:
        count(name)
    valuables, hazards, bundle = _valuables(30), _hazards(30), _bundle(30)
    parts = (*valuables.triggers, *hazards.triggers, *bundle.triggers)
    triggers = tuple(trigger.model_copy(update={"id": f"t{index}"}) for index, trigger in enumerate(parts))
    level = bundle.dungeons[0].levels[0]
    features = (*level.features, *(_cache(f"v{index}", valuables=(_ruby(index),)) for index in range(30)))
    dungeon = DungeonSpec(id="d", levels=(level.model_copy(update={"features": features}),))
    _validate(bundle.model_copy(update={"triggers": triggers, "dungeons": (dungeon,), "town": valuables.town}))()
    assert calls == dict.fromkeys(helpers, 1)


def test_an_area_is_not_searched_for_each_of_its_features():
    # A search of a tuple runs no bytecode, so the count of instructions can't show this one.
    searches = 0

    class Cells(tuple):
        def __contains__(self, cell: object) -> bool:
            nonlocal searches
            searches += 1
            return super().__contains__(cell)

    features = tuple(_cache(i, cell=(i, 0)) for i in range(30))
    area = AreaSpec(id="a", cells=tuple((x, 0) for x in range(30)), features=features)
    adventure = _adventure(_level(width=30, areas=(area,)))
    # Building or copying a model turns the cells back into a plain tuple, so they go into the finished document.
    placed = adventure.dungeons[0].levels[0].areas[0]
    placed.__dict__["cells"] = Cells(placed.cells)
    _validate(adventure)()
    assert type(placed.cells) is Cells
    assert searches == 0


def test_two_equal_hidden_stairs_on_a_cell_are_two():
    adventure = _adventure(_level(transitions=(_stairs((1, 0)), _stairs((1, 0)))))
    problem = "d level 1: hidden transition at (1, 0) shares its cell with another stairs, trapdoor, or chute"
    with pytest.raises(ContentValidationError) as refusal:
        _validate(adventure)()
    assert str(refusal.value).split("\n").count(problem) == 2


@pytest.mark.parametrize("work", [_validate, _start, _review])
@pytest.mark.parametrize(
    ("fields", "problem"),
    [
        (
            {"characters": (CharacterSpec(id="c", name="C", class_id="thief", item_ids=("",)),)},
            "character 'c' carries unknown item ''",
        ),
        (
            {"triggers": (_trigger(0, HOME, GrantItem(character_id="@party", item_id="")),)},
            "trigger 't0': consequence 0 references unknown item ''",
        ),
        (
            {"triggers": (_trigger(0, HOME, RemoveItem(character_id="@party", item_id="")),)},
            "trigger 't0': consequence 0 references unknown item ''",
        ),
    ],
    ids=["character", "grant", "removal"],
)
def test_an_empty_item_id_is_an_unknown_item(fields, problem, work):
    with pytest.raises(ContentValidationError) as refusal:
        work(_adventure(**fields))()
    assert problem in str(refusal.value).split("\n")


ENCOUNTER = KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=1),))


def _cells_of(n: int) -> dict[str, object]:
    return {"explored": {"d:1": [[x, 0] for x in range(n)]}}


def _corridor(n: int, **fields) -> Adventure:
    """A level with an area on each cell."""
    areas = tuple(AreaSpec(id=f"a{x}", cells=((x, 0),), **fields) for x in range(n))
    return _adventure(_level(width=n, areas=areas))


def _tower(n: int) -> Adventure:
    return _adventure(*(_level(number, entrance=(0, 0) if number == 1 else None) for number in range(1, n + 1)))


def _wells(n: int) -> Adventure:
    return _adventure(dungeons=tuple(DungeonSpec(id=f"d{i}", levels=(_level(),)) for i in range(n)))


def _generated(n: int, origin: str, cell: str = "cell:d:1:{0},0") -> dict[str, object]:
    lair = {"resolved_encounters": [f"d:1:a{i}" for i in range(n)]} if origin == "lair" else {}
    caches = {
        f"cache-{i:04d}": {
            "cell_ref": cell.format(i, i + 1),
            "treasure_types": [],
            "coins": {"gp": 5},
            "origin": origin,
            "lair_area_ref": f"d:1:a{i}" if origin == "lair" else None,
        }
        for i in range(n)
    }
    return {"generated_caches": caches, **lair}


TRAP = TrapSpec(kind="room", trigger="enter", effect=TrapEffect(damage_dice="1d4"))
TOWER_CELLS = "cell:d:{1}:0,0"

STATES = {
    "piles on cells": (_corridor, lambda n: {**_cells_of(n), "piles": {f"cell:d:1:{x},0": {} for x in range(n)}}),
    "piles on levels": (_tower, lambda n: {"piles": {TOWER_CELLS.format(i, i + 1): {} for i in range(n)}}),
    "piles in dungeons": (_wells, lambda n: {"piles": {f"cell:d{i}:1:0,0": {} for i in range(n)}}),
    "explored levels": (_tower, lambda n: {"explored": {f"d:{i + 1}": [[0, 0]] for i in range(n)}}),
    "explored dungeons": (_wells, lambda n: {"explored": {f"d{i}:1": [[0, 0]] for i in range(n)}}),
    "caches on cells": (_corridor, lambda n: {**_cells_of(n), **_generated(n, "legacy")}),
    "caches on levels": (
        _tower,
        lambda n: {"explored": {f"d:{i + 1}": [[0, 0]] for i in range(n)}, **_generated(n, "area", TOWER_CELLS)},
    ),
    "lair caches": (
        lambda n: _corridor(n, encounter=ENCOUNTER),
        lambda n: {**_cells_of(n), **_generated(n, "lair")},
    ),
    "keyed groups": (
        lambda n: _corridor(n, encounter=ENCOUNTER),
        lambda n: {**_cells_of(n), "keyed_groups": {f"d:1:a{i}": [] for i in range(n)}},
    ),
    "features in areas": (
        lambda n: _adventure(
            _level(
                width=n,
                areas=tuple(
                    AreaSpec(id=f"a{x}", cells=((x, 0),), features=(_cache(x, cell=(x, 0)),)) for x in range(n)
                ),
            )
        ),
        _cells_of,
    ),
    "trap doors": (
        lambda n: _corridor(n, trap=TRAP),
        lambda n: {
            **_cells_of(n),
            "found_traps": [f"d:1:a{x}" for x in range(n)],
            "trap_doors": {f"d:1:a{x}": [f"d:1:{edge_key((x, 0), Direction.EAST)}"] for x in range(n)},
        },
    ),
    "found traps": (
        lambda n: _corridor(n, trap=TRAP),
        lambda n: {**_cells_of(n), "found_traps": [f"d:1:a{i}" for i in range(n)]},
    ),
    "caches on a cell of many areas": (
        lambda n: _adventure(
            _level(
                width=n + 1,
                areas=tuple(AreaSpec(id=f"a{x}", cells=((x, 0), (n, 0)), encounter=ENCOUNTER) for x in range(n)),
            )
        ),
        lambda n: {
            **_cells_of(n + 1),
            **_generated(n, "legacy", f"cell:d:1:{n},0"),
            "resolved_encounters": [f"d:1:a{i}" for i in range(n)],
        },
    ),
    "lair caches in one area": (
        lambda n: _adventure(
            _level(width=n, areas=(AreaSpec(id="a0", cells=tuple((x, 0) for x in range(n)), encounter=ENCOUNTER),))
        ),
        lambda n: {
            **_cells_of(n),
            "generated_caches": {
                f"cache-{x:04d}": {"cell_ref": f"cell:d:1:{x},0", "origin": "lair", "lair_area_ref": "d:1:a0"}
                for x in range(n)
            },
            "resolved_encounters": ["d:1:a0"],
        },
    ),
    "trap conditions": (
        lambda n: _adventure(
            _level(
                width=n,
                areas=tuple(AreaSpec(id=f"a{x}", cells=((x, 0),), trap=TRAP) for x in range(n)),
                features=tuple(
                    FeatureSpec(
                        id=f"f{x}",
                        kind="custom",
                        cell=(x, 0),
                        shown_when=(TrapStateCondition(area_id=f"a{x}", state="found", **HERE),),
                    )
                    for x in range(n)
                ),
            )
        ),
        lambda n: {**_cells_of(n), "found_traps": [f"d:1:a{x}" for x in range(n)]},
    ),
}
"""The lists of a save's state that grow with the adventure: how to build the adventure, and what the state has."""


@pytest.mark.parametrize("step", ["load", "player", "referee"])
@pytest.mark.parametrize(("build", "state"), STATES.values(), ids=STATES)
def test_the_work_grows_with_the_state_of_a_save(build, state, step):
    def work(n: int) -> Callable[[], object]:
        save = save_game(GameSession.new(build_party(), build(n), seed=1))
        save["payload"]["dungeon_state"].update(state(n))
        if step == "load":
            return lambda: load_game(save)
        session = load_game(save)
        # The first view builds what the session keeps, the index included, and is the one a server pays for.
        return lambda: session.view(step)

    size = 8
    work(size)()
    one, two, three = (_instructions(work(size * times)) for times in (1, 2, 3))
    assert (three - two) - (two - one) < size * size, f"{one}, {two}, and {three} instructions"


def test_the_index_answers_as_a_search_from_the_start_does():
    hall = AreaSpec(id="1:hall", cells=((0, 0), (1, 0)))
    attic = AreaSpec(id="attic", cells=((1, 0), (2, 0)))
    first = DungeonSpec(id="d", levels=(_level(width=4, areas=(hall, attic)),))
    adventure = _adventure(dungeons=(first, DungeonSpec(id="d:1", levels=(_level(),))))
    index = _AdventureIndex(adventure)
    level = index.level("d", 1)
    assert level is adventure.dungeon("d").level(1)
    for dungeon_id, number in (("d", 2), ("e", 1)):
        with pytest.raises(ValueError, match="unknown level"):
            index.level(dungeon_id, number)
    by_cell = index.areas_by_cell(level)
    assert by_cell[1, 0] == [hall, attic]
    assert [_first_area(by_cell, (x, 0)) for x in range(4)] == [level.area_at((x, 0)) for x in range(4)]
    assert index.area("d:1:attic") == ("d", 1, attic)
    # The first dungeon's "1:hall" and the second one's "hall" have the same reference, so it names neither.
    assert index.area("d:1:1:hall") is None
    assert index.area("d:1:cellar") is None


def _rooms(count: int, first: int = 0) -> Adventure:
    """A level for each number, whose one area is on a cell that the levels before and after it don't use."""
    cells = [((number + first) % 3, 0) for number in range(count)]
    return _adventure(
        *(
            _level(
                number + 1,
                width=3,
                entrance=None if number else (0, 0),
                areas=(AreaSpec(id=f"a{number}", cells=(cell,), features=(_cache(number, cell=cell),)),),
            )
            for number, cell in enumerate(cells)
        )
    )


def _explored(adventure: Adventure) -> GameSession:
    session = GameSession.new(build_party(), adventure, seed=1)
    levels = range(1, len(adventure.dungeons[0].levels) + 1)
    session.dungeon_state.explored.update({f"d:{number}": [(x, 0) for x in range(3)] for number in levels})
    return session


COPIES = {"deepcopy": copy.deepcopy, "pickle": lambda session: pickle.loads(pickle.dumps(session))}


@pytest.mark.parametrize("duplicate", COPIES.values(), ids=COPIES)
@pytest.mark.parametrize("kept", [1, 5])
def test_a_copied_session_shows_the_rooms_of_its_own_levels(duplicate, kept):
    """A server that keeps the last few copies frees older ones, and a new level can get the address of an old one."""
    session = _explored(_rooms(30))
    player, referee = session.view("player"), session.view("referee")
    copies = deque([session], maxlen=kept)
    for _ in range(20):
        session = duplicate(session)
        assert session._adventure_index is None
        copies.append(session)
        assert session.view("player") == player
        assert session.view("referee") == referee


def test_a_shallow_copy_and_its_original_each_follow_their_own_adventure():
    session = _explored(_rooms(3))
    other = _rooms(3, first=1)
    before, after = session.view("player").explored, _explored(other).view("player").explored
    assert before != after
    shallow = copy.copy(session)
    assert shallow.view("player").explored == before
    # The index follows the adventure, which a referee's tool can replace in a session.
    shallow.adventure = other
    assert shallow.view("player").explored == after
    assert session.view("player").explored == before


def _goods(n: int) -> dict[str, object]:
    potion = {"instance_type": "magic_item", "template_id": "potion_of_healing"}
    gem = {"instance_type": "valuable", "kind": "gem", "name": "", "value_gp": 3}
    return {
        "items": [{"item_id": "torch", "quantity": 1}] * n,
        "magic_items": [{**potion, "instance_id": f"magic-item-{i}"} for i in range(n)],
        "valuables": [{**gem, "instance_id": f"valuable-{i}"} for i in range(n)],
    }


HERE_IN_THE_DUNGEON = {
    "features to use": (
        lambda n: tuple(
            FeatureSpec(id=f"f{i}", kind="custom", cell=(0, 0), use=FeatureUseSpec(label="Pull")) for i in range(n)
        ),
        lambda n: {},
        None,
    ),
    "caches": (lambda n: tuple(_cache(i) for i in range(n)), lambda n: {}, None),
    "generated caches": (lambda n: (), lambda n: _generated(n, "legacy", "cell:d:1:0,0"), None),
    "a pile to take": (lambda n: (), lambda n: {"piles": {"cell:d:1:0,0": _goods(n)}}, TakeTreasure(feature_id="pile")),
}
"""What lies on the party's cell: the features, the state, and the command to count, or `None` for the player view."""


@pytest.mark.parametrize("encumbrance", ["none", "basic", "detailed"])
@pytest.mark.parametrize(("features", "state", "command"), HERE_IN_THE_DUNGEON.values(), ids=HERE_IN_THE_DUNGEON)
def test_the_work_grows_with_what_lies_on_the_partys_cell(features, state, command, encumbrance):
    def work(n: int) -> Callable[[], object]:
        session = GameSession.new(
            build_party(), _adventure(_level(features=features(n))), seed=1, ruleset=Ruleset(encumbrance=encumbrance)
        )
        assert session.execute(EnterDungeon(dungeon_id="d")).accepted
        save = save_game(session)
        save["payload"]["dungeon_state"].update(state(n))
        loaded = load_game(save)
        return (lambda: loaded.view("player")) if command is None else (lambda: loaded.execute(command))

    size = 12
    work(size)()
    one, two, three = (_instructions(work(size * times)) for times in (1, 2, 3))
    assert (three - two) - (two - one) < size * size, f"{one}, {two}, and {three} instructions"


# A search of a list or a tuple runs no bytecode, so the counts above can't show one. These tests count the searches.


def test_the_cells_of_a_lairs_area_are_not_searched_for_each_cache():
    searches = 0

    class Cells(tuple):
        def __contains__(self, cell: object) -> bool:
            nonlocal searches
            searches += 1
            return super().__contains__(cell)

    build, state = STATES["lair caches in one area"]
    save = save_game(GameSession.new(build_party(), build(30), seed=1))
    save["payload"]["dungeon_state"].update(state(30))
    session = load_game(save)
    area = session.adventure.dungeons[0].levels[0].areas[0]
    area.__dict__["cells"] = Cells(area.cells)
    assert _dungeon_state_reference_problems(session) == []
    assert len(session.view("player").explored[0].cells) == 30
    assert searches == 0


class _Counted(str):
    """A reference that counts how often it's compared with another."""

    compared = 0

    def __eq__(self, other: object) -> bool:
        _Counted.compared += 1
        return str.__eq__(self, other)

    __hash__ = str.__hash__


REFERENCE_LISTS = [
    "sprung_traps",
    "removed_traps",
    "found_traps",
    "unnoticed_traps",
    "reset_traps",
    "found_tricks",
    "found_caches",
    "found_transitions",
    "emptied_caches",
    "resolved_encounters",
    "generated_lair_hoards",
    "generated_treasure_areas",
]


@pytest.mark.parametrize("name", REFERENCE_LISTS)
def test_the_player_view_does_not_search_a_list_for_each_reference(name):
    size = 60
    areas = tuple(
        AreaSpec(
            id=f"a{x}",
            cells=((x, 0),),
            trap=TRAP,
            encounter=ENCOUNTER,
            features=(
                _cache(x, cell=(x, 0), hidden=True, trap=TrapSpec(kind="treasure", trigger="open", effect=TRAP.effect)),
                FeatureSpec(id=f"trick{x}", kind="construction_trick", cell=(x, 0)),
            ),
        )
        for x in range(size)
    )
    save = save_game(GameSession.new(build_party(), _adventure(_level(width=size, areas=areas)), seed=1))
    ends = ("a", "f", "trick")
    refs = [f"d:1:{end}{x}" for end in ends for x in range(size)] + [f"cell:d:1:{x},0" for x in range(size)]
    save["payload"]["dungeon_state"].update({**_cells_of(size), **_generated(size, "lair"), name: refs})
    session = load_game(save)
    held = getattr(session.dungeon_state, name)
    held[:] = [_Counted(ref) for ref in held]
    _Counted.compared = 0
    session.view("player")
    session.view("referee")
    # A search of the list for each area would compare half of the references for each one.
    assert _Counted.compared < 20 * size


def test_the_items_a_session_depends_on_are_found_without_searching_the_fired_triggers():
    size = 60
    triggers = tuple(_trigger(i, when=ItemAcquiredPattern(item_id="torch")) for i in range(size))
    save = save_game(GameSession.new(build_party(), _adventure(triggers=triggers), seed=1))
    save["payload"]["fired_triggers"] = [f"t{i}" for i in range(size)]
    session = load_game(save)
    session.fired_triggers[:] = [_Counted(trigger_id) for trigger_id in session.fired_triggers]
    _Counted.compared = 0
    session.view("player")
    assert _Counted.compared < 20 * size


def test_the_view_does_not_search_the_placed_valuables_for_each_price():
    def view(n: int) -> Callable[[], object]:
        level = _level(features=tuple(_cache(i, valuables=(_ruby(i),)) for i in range(n)))
        prices = (PriceSpec(items=(PriceItemSpec(item_id=_ruby(i).id),)) for i in range(n))
        asks = tuple(
            FeatureSpec(id=f"ask{i}", kind="custom", use=FeatureUseSpec(label="Pay", price=price))
            for i, price in enumerate(prices)
        )
        session = GameSession.new(build_party(), _adventure(level, town=TownSpec(name="T", features=asks)), seed=1)
        return lambda: session.view("player")

    size = 12
    view(size)()
    one, two, three = (_instructions(view(size * times)) for times in (1, 2, 3))
    assert (three - two) - (two - one) < size * size, f"{one}, {two}, and {three} instructions"


REF_LIST_CHANGES = {
    "append": lambda refs: refs.append("z"),
    "extend": lambda refs: refs.extend(["z", "y"]),
    "insert": lambda refs: refs.insert(0, "z"),
    "remove": lambda refs: refs.remove("a"),
    "pop": lambda refs: refs.pop(),
    "pop first": lambda refs: refs.pop(0),
    "clear": lambda refs: refs.clear(),
    "set one": lambda refs: refs.__setitem__(0, "z"),
    "set a slice": lambda refs: refs.__setitem__(slice(0, 2), ["z", "y", "x"]),
    "delete one": lambda refs: refs.__delitem__(1),
    "delete a slice": lambda refs: refs.__delitem__(slice(0, 2)),
    "add in place": lambda refs: refs.__iadd__(["z"]),
    "repeat in place": lambda refs: refs.__imul__(0),
    "reverse": lambda refs: refs.reverse(),
    "sort": lambda refs: refs.sort(),
}


@pytest.mark.parametrize("change", REF_LIST_CHANGES.values(), ids=REF_LIST_CHANGES)
def test_a_list_of_references_answers_as_a_list_does_after_every_change(change):
    plain, refs = ["a", "b", "a", "c"], _RefList(["a", "b", "a", "c"])
    assert "a" in refs  # The first question collects the entries.
    change(plain)
    change(refs)
    assert refs == plain
    assert [ref in refs for ref in "abcxyz"] == [ref in plain for ref in "abcxyz"]


@pytest.mark.parametrize("duplicate", [copy.copy, copy.deepcopy, lambda refs: pickle.loads(pickle.dumps(refs))])
def test_a_copied_list_of_references_changes_alone(duplicate):
    refs = _RefList(["a"])
    assert "a" in refs
    copied = duplicate(refs)
    copied.append("b")
    assert "b" in copied
    assert "b" not in refs

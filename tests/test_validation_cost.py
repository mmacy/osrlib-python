"""The work of `validate_adventure`, and of what runs after it, grows with the size of the document (#959).

A server validates uploads, so a check that goes through the whole adventure for each trigger lets a document of a few
megabytes hold a request for minutes. Nothing here is timed. The tests count the bytecode instructions that run for
documents of one, two, and three sizes. When the work is linear, each size adds as much as the one before it.
"""

import gc
import sys
import threading
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from types import CodeType

import pytest

import osrlib
import osrlib.crawl.adventure as adventure_module
from crawl_fixtures import build_party
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, CharacterSpec, TownServiceSpec, TownSpec, validate_adventure
from osrlib.crawl.commands import (
    ApplyHazard,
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
from osrlib.data import load_equipment, load_monsters, load_spells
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

    cells = Cells((x, 0) for x in range(30))
    features = tuple(_cache(i, cell=(i, 0)) for i in range(30))
    area = AreaSpec(id="a", cells=tuple(cells), features=features).model_copy(update={"cells": cells})
    level = _level(width=30).model_copy(update={"areas": (area,)})
    adventure = _adventure()
    dungeon = adventure.dungeons[0].model_copy(update={"levels": (level,)})
    _validate(adventure.model_copy(update={"dungeons": (dungeon,)}))()
    assert searches == 0

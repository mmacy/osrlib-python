"""A saved adventure that refers to what play can't find is refused when the save loads (#427).

`load_game` doesn't run the whole of `validate_adventure` on the adventure a save contains. It runs the checks whose
failure would make a command or a view raise: a feature's unknown item, a keyed encounter's unknown monster, a
transition to a level that doesn't exist, and the rest that `_play_reference_problems` lists. A saved adventure that
breaks only an authoring rule that play tolerates, such as an area with no cell of its own, keeps loading.

The sweep builds saves through commands from two adventures (the shared two-level delve, with a fetch quest, a
trigger, and a wandering table, and the keep with its passages), corrupts every reference in the stored adventure,
and checks one of two outcomes: `load_game` refuses the save, or the session walks every cell of every level, takes
each treasure, crosses each transition, rests, and builds both views without raising.

The sweep corrupts a reference once for each kind of list entry that contains it. Every area, dungeon, and quest is
its own kind, and so is every monster template and every kind of feature or transition. The rows of a wandering table
and the levels of a dungeon have no kind, so the sweep corrupts the monsters of the first row but not the monsters of
every row.
"""

import copy
import functools
import re
from collections.abc import Iterator

import pytest

import crawl_fixtures as cf
import positions_fixtures as pf
import sweep_patterns
import test_passages as tp
from osrlib.core.combat import incapacitated
from osrlib.core.events import Visibility
from osrlib.crawl.adventure import Adventure, validate_adventure
from osrlib.crawl.commands import (
    BattleDeclaration,
    Direction,
    EndEncounter,
    EngageBattle,
    EnterDungeon,
    MoveParty,
    OpenDoor,
    PlaceParty,
    ResolveBattleRound,
    Rest,
    SessionMode,
    TakeTreasure,
    TravelToTown,
    UseStairs,
)
from osrlib.crawl.dungeon import PartyLocation
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import DungeonEnteredPattern, TriggerSpec
from osrlib.data import load_encounter_tables, load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game

REFERENCE_KEYS = frozenset(
    {
        "id",
        "template_id",
        "item_id",
        "item_ids",
        "magic_item_ids",
        "monster_ids",
        "dungeon_id",
        "to_dungeon_id",
        "level_number",
        "to_level_number",
        "to_position",
        "position",
        "entrance",
        "cell",
        "cells",
        "area_id",
        "letters",
        "parenthetical",
        "alignment",
        "travel_turns",
        "character_id",
    }
)
"""The fields of an adventure that refer to something: an id, a catalog entry, a level, a cell, or a treasure type."""


def _party() -> Party:
    return Party(members=[pf.character(name, class_id, hp=400) for name, class_id in (pf.HILD, pf.OSRIC, pf.TAM)])


def _delve() -> Adventure:
    adventure = cf.build_adventure(wandering_chance=0)
    table = load_encounter_tables().tables[0]
    levels = tuple(
        level.model_copy(update={"wandering": level.wandering.model_copy(update={"chance_in_six": 2, "table": table})})
        for level in adventure.dungeons[0].levels
    )
    dungeon = adventure.dungeons[0].model_copy(update={"levels": levels})
    cave = load_monsters().get("goblin").model_copy(update={"id": "cave_goblin", "name": "Cave goblin"})
    reward = TriggerSpec(id="welcome", when=DungeonEnteredPattern(dungeon_id="delve"))
    return adventure.model_copy(
        update={"dungeons": (dungeon,), "monsters": (cave,), "quests": (cf.build_fetch_quest(),), "triggers": (reward,)}
    )


BASES = {"delve": _delve, "keep": tp.passage_adventure}


@functools.cache
def _base(name: str) -> dict:
    adventure = BASES[name]()
    validate_adventure(adventure, load_monsters(), load_equipment())
    return save_game(GameSession.new(_party(), adventure, seed=11))


def _views(game: GameSession) -> None:
    game.view(Visibility.PLAYER)
    game.view(Visibility.REFEREE)


def _fight(game: GameSession) -> None:
    """Close and attack the first group for a few rounds, then leave whatever is left."""
    if game.mode is SessionMode.ENCOUNTER:
        game.execute(EngageBattle())
    for index in range(4):
        if game.mode is not SessionMode.BATTLE or game.encounter is None or not game.encounter.groups:
            break
        group = game.encounter.groups[0].id
        able = [member for member in game.party.living_members() if not incapacitated(member)]
        action = {"action": "move", "move": "close"} if index == 0 else {"action": "attack"}
        declared = tuple(BattleDeclaration(character_id=m.id, target_group_id=group, **action) for m in able)
        if not game.execute(ResolveBattleRound(declarations=declared)).accepted:
            hold = tuple(BattleDeclaration(character_id=m.id, action="hold") for m in able)
            game.execute(ResolveBattleRound(declarations=hold))
        _views(game)
    if game.mode in (SessionMode.ENCOUNTER, SessionMode.BATTLE):
        game.execute(EndEncounter(outcome="departed"))


def _walk(game: GameSession) -> None:
    """Enter each dungeon, and on every cell of every level, step each way, open each door, take each treasure, and
    use the stairs. Then rest, go back to town, and save and load."""
    game.register_listener(Interpreter(game))
    _views(game)
    for dungeon in game.adventure.dungeons:
        if game.mode is SessionMode.TOWN:
            game.execute(EnterDungeon(dungeon_id=dungeon.id))
            _fight(game)
        for level in dungeon.levels:
            features = [*level.features, *(feature for area in level.areas for feature in area.features)]
            for y in range(level.height):
                for x in range(level.width):
                    for direction in Direction:
                        _fight(game)
                        if game.mode is not SessionMode.EXPLORING:
                            return
                        location = PartyLocation(
                            kind="dungeon",
                            dungeon_id=dungeon.id,
                            level_number=level.number,
                            position=(x, y),
                            facing=Direction.NORTH,
                        )
                        if not game.execute(PlaceParty(location=location)).accepted:
                            continue
                        game.execute(OpenDoor(direction=direction))
                        game.execute(MoveParty(direction=direction))
                        _views(game)
                    _fight(game)
                    if game.mode is SessionMode.EXPLORING:
                        for feature in features:
                            game.execute(TakeTreasure(feature_id=feature.id, recipient_id=game.party.members[0].id))
                        game.execute(UseStairs())
                        _views(game)
    for _ in range(3):
        _fight(game)
        if game.mode is SessionMode.EXPLORING:
            game.execute(Rest(kind="turn"))
    _fight(game)
    game.execute(TravelToTown())
    _views(game)
    load_game(save_game(game))


def _outcome(document: dict) -> str:
    try:
        game = load_game(document)
    except ContentValidationError:
        return "refused"
    _walk(game)
    return "played"


def _references(node, path=()) -> Iterator[tuple[tuple, object]]:
    """Each value in the adventure under a reference field, with its path."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in REFERENCE_KEYS:
                yield (*path, key), value
            yield from _references(value, (*path, key))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _references(value, (*path, index))


def _corruptions(value) -> Iterator[tuple[str, object]]:
    """The corruptions of one reference, each with a label that identifies the corruption whatever the value is."""
    if isinstance(value, bool):
        return
    if isinstance(value, int):
        yield from (("zero", 0), ("past the end", 99), ("negative", -1))
    elif isinstance(value, str):
        yield from (("unknown", "zz_unknown"), ("empty", ""))
    elif isinstance(value, list) and len(value) == 2 and all(isinstance(v, int) for v in value):
        yield from (("cell past the end", [99, 99]), ("negative cell", [-1, 0]))
    elif isinstance(value, list):
        yield "one unknown more", [*value, "zz_unknown"]
        if value:
            yield "first one dropped", value[1:]
    elif isinstance(value, dict):
        yield "unknown key", {**value, "zz_unknown": 1}


KIND = sweep_patterns.kind_by("template_id", "kind", "id")
"""What a list entry in the adventure is: a monster's template, a feature's or a transition's kind, or, for an area,
a dungeon, a quest, or anything else with an id, the entry itself. A wandering table's row and a level have none."""


def _sweep(name: str) -> Iterator[tuple[tuple, object, dict]]:
    """Each corruption of a reference in the stored adventure, skipping a corruption that repeats an earlier one.

    A corruption repeats another when it's the same corruption of a reference at a path with the same pattern, such
    as the monster ids of another row of a wandering table, or the same reference on another level.
    """
    document = _base(name)
    adventure = document["payload"]["adventure"]
    swept: set[tuple] = set()
    for path, value in _references(adventure):
        pattern = sweep_patterns.pattern(adventure, path, KIND)
        for label, new in _corruptions(value):
            if (pattern, label) in swept:
                continue
            swept.add((pattern, label))
            corrupted = copy.deepcopy(document)
            node = corrupted["payload"]["adventure"]
            for step in path[:-1]:
                node = node[step]
            node[path[-1]] = new
            yield path, new, corrupted


@pytest.mark.parametrize("name", BASES)
def test_the_base_save_walks(name):
    assert _outcome(_base(name)) == "played"


@pytest.mark.slow
@pytest.mark.parametrize("name", BASES)
def test_a_corrupted_saved_adventure_is_refused_when_it_loads_or_plays(name):
    outcomes = {"refused": 0, "played": 0}
    for path, new, document in _sweep(name):
        try:
            outcomes[_outcome(document)] += 1
        except Exception as error:
            raise AssertionError(f"{name}: {new!r} at {'/'.join(map(str, path))} raised {error!r}") from error
    assert outcomes["refused"] and outcomes["played"]


def _level(adventure: dict, number: int = 1) -> dict:
    return adventure["dungeons"][0]["levels"][number - 1]


def _area(adventure: dict, area_id: str) -> dict:
    return next(
        area for level in adventure["dungeons"][0]["levels"] for area in level["areas"] if area["id"] == area_id
    )


REFUSED = [
    ("delve", lambda a: _area(a, "room_a")["features"][0].update(item_ids=["no_such_item"]), "unknown item"),
    ("delve", lambda a: _area(a, "room_a")["features"][0].update(magic_item_ids=["no_such"]), "unknown magic item"),
    ("delve", lambda a: _area(a, "room_a")["encounter"]["monsters"][0].update(template_id="grue"), "unknown monster"),
    ("delve", lambda a: _area(a, "room_a")["encounter"].update(alignment="lawful"), "outside 'goblin''s options"),
    ("delve", lambda a: _area(a, "room_a").update(treasure={"letters": ["Z"]}), "unknown treasure type 'Z'"),
    ("delve", lambda a: a["monsters"][0]["treasure"].update(letters=["Z"]), "unknown treasure type 'Z'"),
    ("delve", lambda a: _level(a)["wandering"]["table"]["rows"][0]["entry"].update(monster_ids=["grue"]), "grue"),
    ("delve", lambda a: _level(a).update(entrance=[9, 9]), "entrance (9, 9) is out of bounds"),
    ("delve", lambda a: _level(a)["transitions"][0].update(to_dungeon_id="nowhere"), "targets unknown 'nowhere'"),
    ("delve", lambda a: _level(a)["transitions"][0].update(to_level_number=9), "targets unknown 'delve' level 9"),
    ("delve", lambda a: _level(a)["transitions"][0].update(to_position=[9, 9]), "target cell (9, 9) out of bounds"),
    ("keep", lambda a: _level(a)["transitions"][1].update(to_level_number=9), "targets unknown 'keep' level 9"),
]
"""Breaks in a saved adventure that make a command raise, each with the line `validate_adventure` gives for it."""


@pytest.mark.parametrize(("name", "edit", "line"), REFUSED)
def test_a_saved_adventure_play_cant_use_is_refused_with_the_validation_line(name, edit, line):
    document = copy.deepcopy(_base(name))
    edit(document["payload"]["adventure"])
    with pytest.raises(ContentValidationError, match=re.escape(line)) as refused:
        load_game(document)
    adventure = Adventure.model_validate(document["payload"]["adventure"])
    with pytest.raises(ContentValidationError) as validated:
        validate_adventure(adventure, load_monsters(), load_equipment())
    refused_lines = set(str(refused.value).splitlines()[1:])
    assert refused_lines and refused_lines <= set(str(validated.value).splitlines()[1:])


def _trap_to(adventure: dict, **target) -> None:
    transition = {
        "kind": "chute",
        "position": [1, 1],
        "to_dungeon_id": "delve",
        "to_level_number": 2,
        "to_position": [0, 0],
        "to_facing": "east",
        **target,
    }
    _area(adventure, "pit_room")["trap"] = {"kind": "room", "trigger": "enter", "effect": {"transition": transition}}


def test_a_trap_that_moves_the_party_to_a_level_that_doesnt_exist_is_refused():
    document = copy.deepcopy(_base("delve"))
    _trap_to(document["payload"]["adventure"], to_dungeon_id="nowhere")
    with pytest.raises(ContentValidationError, match="area 'pit_room' trap transition at"):
        load_game(document)


TOLERATED = [
    ("delve", lambda a: _level(a)["areas"].append({"id": "shadow", "cells": [[1, 1]]})),
    ("delve", lambda a: a["town"]["travel_turns"].update(nowhere=1)),
    ("delve", lambda a: _level(a)["transitions"][0].update(position=[9, 9])),
    ("delve", lambda a: _area(a, "room_a")["cells"].append([9, 9])),
    ("delve", lambda a: _area(a, "room_a")["features"][0].update(cell=[9, 9])),
    ("delve", lambda a: _level(a)["edges"].update({"9,9:west": {"kind": "open"}})),
    (
        "delve",
        lambda a: _level(a)["edges"]["2,1:north"]["door"].update(
            requires={"condition": {"condition_type": "has_item", "item_id": "no_such_item"}}
        ),
    ),
    ("delve", lambda a: _area(a, "pit_room")["trap"].update(trigger="open")),
    ("delve", lambda a: _trap_to(a, kind="passage", side="north")),
    ("delve", lambda a: a["triggers"][0]["when"].update(dungeon_id="nowhere")),
    ("delve", lambda a: a["quests"][0]["objectives"][0]["when"]["pattern"].update(item_id="no_such_item")),
    ("keep", lambda a: _level(a)["edges"].update({"3,1:west": {"kind": "open"}})),
]
"""Breaks of authoring rules that play tolerates: the save loads and plays."""


@pytest.mark.parametrize(("name", "edit"), TOLERATED)
def test_a_saved_adventure_that_breaks_only_an_authoring_rule_still_loads_and_plays(name, edit):
    document = copy.deepcopy(_base(name))
    edit(document["payload"]["adventure"])
    with pytest.raises(ContentValidationError):
        validate_adventure(
            Adventure.model_validate(document["payload"]["adventure"]), load_monsters(), load_equipment()
        )
    assert _outcome(document) == "played"

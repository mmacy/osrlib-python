"""`generate_adventure` returns a validated adventure with a lair on each level and treasure in every hidden room.

The cases cover each size, a spread of top levels, each dungeon setting, lairs on and off, a `trap_examples` limit,
and a room-contents table of the caller's own, each once, plus the combinations that plausibly interact: a deep top
level at each size, and a limit with lairs off. No golden file checks generated output, because the output may change
between osrlib versions.
"""

import os
import subprocess
import sys
from pathlib import Path
from typing import get_args, get_type_hints

import pytest
from pydantic import ValidationError

from osrlib.core.frozen import FrozenMap
from osrlib.core.rng import RngStream
from osrlib.core.treasure import StockingRow, StockingTable, plan_treasure_ref
from osrlib.crawl import generation
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import EnterDungeon, ForceDoor, MoveParty, OpenDoor, PlaceParty, SessionMode
from osrlib.crawl.dungeon import (
    AreaSpec,
    AreaTreasureSpec,
    Direction,
    EdgeKind,
    LevelSpec,
    PartyLocation,
    WanderingSpec,
    edge_ref,
    step,
)
from osrlib.crawl.generation import (
    ADVENTURE_SIZES,
    AdventureSize,
    GeneratedAdventure,
    LayoutSettings,
    generate_adventure,
    generate_dungeon,
)
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.data import load_dungeon_design_tables, load_encounter_tables, load_equipment, load_monsters
from positions_fixtures import character

REPO = Path(__file__).resolve().parent.parent
SETTING_IDS = [row.id for row in load_dungeon_design_tables().settings]
LEVELS = {"small": 1, "medium": 2, "large": 3}
SAFER = ("falling_block", "mist", "pit")


def town(dungeon_id: str = "dungeon") -> TownSpec:
    return TownSpec(name="Hollin", travel_turns={dungeon_id: 1})


def generate(seed: int = 1, **arguments) -> GeneratedAdventure:
    arguments.setdefault("town", town(arguments.get("dungeon_id", "dungeon")))
    return generate_adventure(name="Depths", seed=seed, **arguments)


def map_of(level: LevelSpec) -> tuple:
    """Everything about a level that the layout decides, without the stocked contents."""
    return (
        level.number,
        level.width,
        level.height,
        level.entrance,
        tuple((area.id, area.name, area.cells) for area in level.areas),
        tuple(level.edges.items()),
        level.transitions,
    )


def check(generated: GeneratedAdventure, *, size: str, top_level: int, lairs: bool = True) -> None:
    """The structural promises every generated adventure keeps."""
    adventure = generated.adventure
    validate_adventure(adventure, load_monsters(), load_equipment())
    (dungeon,) = adventure.dungeons
    count = LEVELS[size]
    assert [level.number for level in dungeon.levels] == list(range(top_level, top_level + count))
    assert adventure.party is not None
    assert (adventure.party.min_level, adventure.party.max_level) == (top_level, top_level + count - 1)
    assert (adventure.description, adventure.hooks, adventure.quests) == ("", (), ())
    assert [stocked.level for stocked in generated.levels] == list(dungeon.levels)
    assert len(generated.hidden_room_ids) == len(generated.lair_room_ids) == count
    for stocked, hidden, lair_id in zip(
        generated.levels, generated.hidden_room_ids, generated.lair_room_ids, strict=True
    ):
        level = stocked.level
        assert all(area.description == "" for area in level.areas)
        if lairs:
            assert lair_id == [area.id for area in level.areas if area.id not in hidden][-1]
        else:
            assert lair_id is None
            assert not any(area.encounter is not None and area.encounter.in_lair for area in level.areas)
        for area in level.areas:
            if area.id in hidden:
                assert area.treasure is not None
    triggers = [trigger.id for trigger in adventure.triggers]
    parties = [
        f"npc-party-{stocked.level.number}-{row.area_id}"
        for stocked in generated.levels
        for row in stocked.rooms
        if row.stocked is not None and row.stocked.npc_party is not None
    ]
    assert triggers == parties


@pytest.mark.parametrize(
    ("size", "top_level", "seed"),
    [
        ("small", 1, 0),
        ("small", 1, 1),
        ("small", 2, 2),
        ("small", 3, 3),
        ("small", 12, 4),
        ("medium", 1, 5),
        ("medium", 1, 6),
        ("medium", 4, 7),
        ("medium", 7, 8),
        ("large", 1, 9),
        ("large", 1, 10),
        ("large", 3, 11),
        ("large", 8, 12),
    ],
)
def test_each_size_and_top_level_validates(size: str, top_level: int, seed: int) -> None:
    check(generate(seed, size=size, top_level=top_level), size=size, top_level=top_level)


@pytest.mark.parametrize("setting", SETTING_IDS)
def test_each_setting_validates_and_is_the_one_passed(setting: str) -> None:
    generated = generate(3, setting=setting, size="medium")
    assert generated.setting.id == setting
    check(generated, size="medium", top_level=1)


@pytest.mark.parametrize(
    ("size", "arguments"),
    [
        ("small", {"lairs": False}),
        ("large", {"lairs": False, "top_level": 5}),
        ("medium", {"trap_examples": SAFER}),
        ("large", {"trap_examples": ("slide", "mist")}),
        ("small", {"trap_examples": ("gas",), "lairs": False}),
        ("medium", {"contents_table": "traps only"}),
        ("small", {"dungeon_id": "barrow"}),
    ],
    ids=["lairs off", "lairs off, deep", "safer traps", "slide and mist", "gas, lairs off", "traps only", "dungeon id"],
)
def test_the_other_arguments_validate(size: str, arguments: dict) -> None:
    if arguments.get("contents_table") == "traps only":
        arguments["contents_table"] = traps_only()
    generated = generate(4, size=size, **arguments)
    check(generated, size=size, top_level=arguments.get("top_level", 1), lairs=arguments.get("lairs", True))
    allowed = arguments.get("trap_examples")
    examples = [row.trap_example for stocked in generated.levels for row in stocked.rooms if row.trap_example]
    if allowed is not None:
        assert examples and set(examples) <= set(allowed)
    if "contents_table" in arguments:
        assert {row.stocked.contents for stocked in generated.levels for row in stocked.rooms if row.stocked} == {
            "trap"
        }
    if "dungeon_id" in arguments:
        assert generated.adventure.dungeons[0].id == "barrow"


def traps_only() -> StockingTable:
    return StockingTable(rows=(StockingRow(roll_min=1, roll_max=6, contents="trap", treasure_chance_in_six=2),))


def test_the_bottom_level_never_gets_a_slide_and_the_others_land_on_the_stairs_below() -> None:
    generated = generate(2, size="large", trap_examples=("slide",) + SAFER, contents_table=traps_only())
    levels = generated.adventure.dungeons[0].levels
    slides = 0
    for i, level in enumerate(levels):
        for area in level.areas:
            if area.trap is None or area.trap.effect.transition is None:
                continue
            assert i + 1 < len(levels)
            slides += 1
            chute = area.trap.effect.transition
            up = next(t for t in levels[i + 1].transitions if t.kind == "stairs_up")
            assert (chute.to_level_number, chute.to_position) == (levels[i + 1].number, up.position)
    assert slides > 0


def test_a_slide_springs_in_a_session_and_drops_the_party_on_the_up_stairs_below() -> None:
    """A generated slide, made sure to spring, drops the party onto the level below's up stairs."""
    generated = generate(3, size="medium", trap_examples=("slide", "mist"), contents_table=traps_only())
    dungeon = generated.adventure.dungeons[0]
    top, below = dungeon.levels
    slide = next(area for area in top.areas if area.trap is not None and area.trap.effect.transition is not None)
    sure = slide.model_copy(update={"trap": slide.trap.model_copy(update={"chance_in_six": 6})})
    areas = tuple(sure if area.id == slide.id else area for area in top.areas)
    levels = tuple(
        level.model_copy(update={"wandering": WanderingSpec(enabled=False)})
        for level in (top.model_copy(update={"areas": areas}), below)
    )
    dungeon = dungeon.model_copy(update={"levels": levels})
    adventure = generated.adventure.model_copy(update={"dungeons": (dungeon,)})
    validate_adventure(adventure, load_monsters(), load_equipment())

    outside, direction = doorway(levels[0], sure)
    party = Party(members=[character("Hild", "fighter", level=5), character("Brom", "dwarf", level=5)])
    session = GameSession.new(party, adventure, seed=3)
    assert session.execute(EnterDungeon(dungeon_id="dungeon")).accepted
    location = PartyLocation(kind="dungeon", dungeon_id="dungeon", level_number=1, position=outside, facing=direction)
    assert session.execute(PlaceParty(location=location)).accepted
    edge = levels[0].edge(outside, direction)
    if edge.kind is EdgeKind.DOOR:
        ref = edge_ref("dungeon", 1, outside, direction)
        for _ in range(100):
            if session.dungeon_state.door(ref).open:
                break
            if not session.execute(OpenDoor(direction=direction)).accepted:
                session.execute(ForceDoor(direction=direction, character_id=str(session.party.members[0].id)))
        assert session.dungeon_state.door(ref).open
    result = session.execute(MoveParty(direction=direction))
    assert result.accepted
    assert any(event.code == "exploration.trap.sprung" for event in result.events)
    up = next(t for t in below.transitions if t.kind == "stairs_up")
    location = session.dungeon_state.location
    assert (location.level_number, location.position) == (below.number, up.position)
    assert session.mode is SessionMode.EXPLORING


class TestTheSizes:
    """`ADVENTURE_SIZES` is the table `generate_adventure` reads (#700)."""

    def test_the_numbers(self) -> None:
        assert [(name, entry.size, entry.level_count, entry.layout) for name, entry in ADVENTURE_SIZES.items()] == [
            ("small", "small", 1, LayoutSettings(width=30, height=30, room_count=13)),
            ("medium", "medium", 2, LayoutSettings(width=32, height=32, room_count=17)),
            ("large", "large", 3, LayoutSettings(width=40, height=40, room_count=25)),
        ]

    def test_it_names_exactly_the_sizes_the_function_takes(self) -> None:
        annotation = get_type_hints(generate_adventure)["size"]
        assert get_args(annotation) == tuple(ADVENTURE_SIZES)
        assert get_args(AdventureSize.model_fields["size"].annotation) == tuple(ADVENTURE_SIZES)

    @pytest.mark.parametrize("size", ["small", "medium", "large"])
    def test_an_entry_describes_the_adventure_and_its_layout_draws_the_same_map(self, size) -> None:
        entry = ADVENTURE_SIZES[size]
        generated = generate(12, size=size, top_level=2)
        levels = generated.adventure.dungeons[0].levels
        assert [(level.width, level.height, len(level.areas)) for level in levels] == [
            (entry.layout.width, entry.layout.height, entry.layout.room_count)
        ] * entry.level_count
        # The keys the function makes its layout streams from, so a client can draw the map alone.
        streams = [RngStream.from_seed_material(12, f"generation_layout:{level.number}") for level in levels]
        alone = generate_dungeon(entry.layout, dungeon_id="dungeon", streams=streams, top_level=2, name="Depths")
        assert [map_of(level) for level in alone.dungeon.levels] == [map_of(level) for level in levels]
        assert alone.hidden_room_ids == generated.hidden_room_ids

    def test_the_function_reads_the_table(self, monkeypatch: pytest.MonkeyPatch) -> None:
        tiny = AdventureSize(size="small", level_count=2, layout=LayoutSettings(width=20, height=20, room_count=5))
        monkeypatch.setattr(generation, "ADVENTURE_SIZES", FrozenMap({"small": tiny}))
        assert [len(level.areas) for level in generate(3).adventure.dungeons[0].levels] == [5, 5]
        with pytest.raises(ValueError, match="size must be one of"):
            generate(3, size="large")

    def test_nobody_can_change_it(self) -> None:
        with pytest.raises(TypeError):
            ADVENTURE_SIZES["small"] = ADVENTURE_SIZES["large"]  # type: ignore[index]
        with pytest.raises(ValidationError):
            ADVENTURE_SIZES["small"].level_count = 4  # type: ignore[misc]

    def test_it_round_trips_as_json(self) -> None:
        for entry in ADVENTURE_SIZES.values():
            assert AdventureSize.model_validate_json(entry.model_dump_json()) == entry


class TestDeterminism:
    def test_the_same_arguments_give_the_same_adventure(self) -> None:
        first = generate(9, size="medium", trap_examples=SAFER)
        second = generate(9, size="medium", trap_examples=SAFER)
        assert first == second
        assert first.model_dump_json() == second.model_dump_json()

    @pytest.mark.slow
    def test_two_processes_with_different_hash_seeds_give_the_same_adventure(self) -> None:
        script = (
            "from osrlib.crawl.adventure import TownSpec\n"
            "from osrlib.crawl.generation import generate_adventure\n"
            "g = generate_adventure(name='Depths', town=TownSpec(name='Hollin'), seed=31, size='large')\n"
            "print(g.model_dump_json())\n"
        )
        outputs = []
        for hash_seed in ("0", "4242"):
            environment = {**os.environ, "PYTHONHASHSEED": hash_seed}
            run = subprocess.run(
                [sys.executable, "-c", script], capture_output=True, text=True, check=True, env=environment, cwd=REPO
            )
            outputs.append(run.stdout)
        here = generate_adventure(name="Depths", town=TownSpec(name="Hollin"), seed=31, size="large")
        assert outputs[0] == outputs[1] == here.model_dump_json() + "\n"

    @pytest.mark.parametrize("size", ["small", "large"])
    def test_stocking_arguments_never_change_the_map(self, size: str) -> None:
        plain = generate(5, size=size)
        maps = [map_of(level) for level in plain.adventure.dungeons[0].levels]
        for arguments in ({"lairs": False}, {"trap_examples": ("mist",)}, {"contents_table": traps_only()}):
            changed = generate(5, size=size, **arguments)
            assert [map_of(level) for level in changed.adventure.dungeons[0].levels] == maps, arguments
            assert changed.hidden_room_ids == plain.hidden_room_ids
        assert generate(5, size=size, lairs=False).adventure != plain.adventure

    def test_a_setting_draws_nothing_and_changes_nothing_else(self, monkeypatch: pytest.MonkeyPatch) -> None:
        rolled = generate(6, size="medium")
        keys: list[str] = []
        original = RngStream.from_seed_material.__func__  # type: ignore[attr-defined]

        def recording(cls, master_seed: int, key: str) -> RngStream:
            keys.append(key)
            return original(cls, master_seed, key)

        monkeypatch.setattr(RngStream, "from_seed_material", classmethod(recording))
        passed = generate(6, size="medium", setting=rolled.setting.id)
        assert passed == rolled
        assert keys == ["generation_layout:1", "generation_layout:2", "generation_stocking:1", "generation_stocking:2"]

    def test_one_level_never_changes_another(self) -> None:
        """Level 2 draws its lair from its own stream, whichever level is above it."""
        from_one = generate(7, size="medium", top_level=1)
        from_two = generate(7, size="medium", top_level=2)
        below = from_one.adventure.dungeons[0].levels[1]
        top = from_two.adventure.dungeons[0].levels[0]
        # Level 2 is laid out with a different arrival in the two dungeons, so its map differs. Its stocking stream is
        # the same, and the lair's draws come first on it, so the lair's monsters are the same.
        lair_below = next(a for a in below.areas if a.id == from_one.lair_room_ids[1]).encounter
        lair_top = next(a for a in top.areas if a.id == from_two.lair_room_ids[0]).encounter
        assert lair_below == lair_top


class TestLairs:
    def test_every_compiled_encounter_table_has_rows_a_lair_can_use(self) -> None:
        catalog = load_monsters()
        for table in load_encounter_tables().tables:
            rows = generation._lair_rows(table, catalog)
            assert rows, table.id

    @pytest.mark.parametrize(("size", "top_level"), [("small", 1), ("medium", 3), ("large", 6)])
    def test_the_lair_is_the_last_room_that_isnt_hidden_and_keeps_a_hoard(self, size: str, top_level: int) -> None:
        catalog = load_monsters()
        generated = generate(8, size=size, top_level=top_level)
        for stocked, hidden, lair_id in zip(
            generated.levels, generated.hidden_room_ids, generated.lair_room_ids, strict=True
        ):
            unhidden = [area for area in stocked.level.areas if area.id not in hidden]
            assert lair_id == unhidden[-1].id == str(len(unhidden))
            lair = unhidden[-1]
            assert lair.encounter is not None
            assert (lair.encounter.hoard, lair.encounter.in_lair) == (True, True)
            assert (lair.treasure, lair.trap, lair.features) == (None, None, ())
            for line in lair.encounter.monsters:
                assert plan_treasure_ref(catalog.get(line.template_id).treasure).lair
            table = load_encounter_tables().for_level(stocked.level.number)
            listed = {
                template_id for row in generation._lair_rows(table, catalog) for template_id in row.entry.monster_ids
            }
            assert {line.template_id for line in lair.encounter.monsters} <= listed
            row = next(row for row in stocked.rooms if row.area_id == lair_id)
            assert row.stocked is None

    def test_the_rooms_hold_what_stock_level_rolled_and_hidden_rooms_add_only_treasure(self) -> None:
        for seed in range(6):
            generated = generate(seed, size="large")
            for stocked, hidden, lair_id in zip(
                generated.levels, generated.hidden_room_ids, generated.lair_room_ids, strict=True
            ):
                for area, row in zip(stocked.level.areas, stocked.rooms, strict=True):
                    assert area.id == row.area_id
                    if area.id == lair_id:
                        continue
                    assert row.stocked is not None
                    assert area.encounter == row.stocked.encounter
                    assert (area.trap is not None) == (row.trap_example is not None)
                    if area.id in hidden and row.stocked.treasure is None:
                        assert area.treasure == AreaTreasureSpec(unguarded=True)
                    else:
                        assert area.treasure == row.stocked.treasure


class TestNpcParties:
    @staticmethod
    def with_party() -> tuple[GeneratedAdventure, int, AreaSpec, int]:
        """The first small adventure on level 3, from seed 0 up, that has an NPC party, with its level index and room.

        Level 3's encounter table is the first with NPC party rows.
        """
        for seed in range(400):
            generated = generate(seed, top_level=3, trap_examples=SAFER)
            for i, stocked in enumerate(generated.levels):
                for area, row in zip(stocked.level.areas, stocked.rooms, strict=True):
                    if row.stocked is not None and row.stocked.npc_party is not None:
                        return generated, i, area, seed
        raise AssertionError("precondition: no seed below 400 rolled an NPC party")

    @pytest.mark.slow
    def test_each_npc_party_row_has_a_trigger_that_spawns_it_at_the_far_side_of_the_room(self) -> None:
        found = 0
        for seed in range(40):
            generated = generate(seed, size="large", top_level=2)
            triggers = {trigger.id: trigger for trigger in generated.adventure.triggers}
            for stocked in generated.levels:
                for area, row in zip(stocked.level.areas, stocked.rooms, strict=True):
                    if row.stocked is None or row.stocked.npc_party is None:
                        continue
                    found += 1
                    trigger = triggers[f"npc-party-{stocked.level.number}-{area.id}"]
                    assert trigger.when.model_dump() == {
                        "pattern_type": "area_entered",
                        "dungeon_id": "dungeon",
                        "level_number": stocked.level.number,
                        "area_id": area.id,
                    }
                    (spawn,) = trigger.consequences
                    xs = [x for x, _ in area.cells]
                    ys = [y for _, y in area.cells]
                    span = max(max(xs) - min(xs), max(ys) - min(ys))
                    party = row.stocked.npc_party
                    assert (spawn.party_kind, spawn.count_fixed, spawn.distance_feet) == (
                        party.kind,
                        party.count,
                        10 * span,
                    )
                    assert (trigger.conditions, trigger.repeatable, trigger.chance_in_six, trigger.narrative) == (
                        (),
                        False,
                        None,
                        None,
                    )
                    assert area.encounter is None
        assert found > 0

    def test_the_trigger_spawns_the_party_when_the_party_walks_in(self) -> None:
        generated, index, room, seed = self.with_party()
        adventure = generated.adventure
        quiet = tuple(
            level.model_copy(update={"wandering": WanderingSpec(enabled=False)})
            for level in adventure.dungeons[0].levels
        )
        dungeon = adventure.dungeons[0].model_copy(update={"levels": quiet})
        adventure = adventure.model_copy(update={"dungeons": (dungeon,)})
        level = dungeon.levels[index]
        outside, direction = doorway(level, room)
        party = Party(members=[character("Hild", "fighter", level=5), character("Brom", "dwarf", level=5)])
        session = GameSession.new(party, adventure, seed=seed)
        session.register_listener(Interpreter(session))
        assert session.execute(EnterDungeon(dungeon_id="dungeon")).accepted
        location = PartyLocation(
            kind="dungeon", dungeon_id="dungeon", level_number=level.number, position=outside, facing=direction
        )
        assert session.execute(PlaceParty(location=location)).accepted
        edge = level.edge(outside, direction)
        if edge.kind is EdgeKind.DOOR:
            ref = edge_ref("dungeon", level.number, outside, direction)
            for _ in range(100):
                if session.dungeon_state.door(ref).open:
                    break
                if not session.execute(OpenDoor(direction=direction)).accepted:
                    session.execute(ForceDoor(direction=direction, character_id=str(session.party.members[0].id)))
            assert session.dungeon_state.door(ref).open
        trigger_id = f"npc-party-{level.number}-{room.id}"
        assert trigger_id not in session.fired_triggers
        assert session.execute(MoveParty(direction=direction)).accepted
        assert trigger_id in session.fired_triggers
        assert session.mode in (SessionMode.ENCOUNTER, SessionMode.BATTLE)
        assert session.encounter is not None


def doorway(level: LevelSpec, room: AreaSpec) -> tuple:
    """A cell outside the room and the side of it that opens into the room through an open edge or a plain door."""
    cells = set(room.cells)
    for cell in room.cells:
        for direction in Direction:
            outside = step(cell, direction)
            if outside in cells or not level.in_bounds(outside):
                continue
            edge = level.edge(cell, direction)
            if edge.kind is EdgeKind.OPEN or (
                edge.kind is EdgeKind.DOOR and edge.door.kind == "normal" and not edge.door.locked
            ):
                return outside, direction.opposite
    raise AssertionError(f"precondition: room {room.id} has a plain way in")


class TestRefusals:
    @pytest.mark.parametrize(
        "arguments",
        [
            {"name": 5},
            {"name": None},
            {"seed": -1},
            {"seed": 2**128},
            {"seed": True},
            {"seed": 1.0},
            {"size": "huge"},
            {"top_level": 0},
            {"top_level": True},
            {"setting": "volcano"},
            {"setting": 3},
            {"dungeon_id": ""},
            {"town": TownSpec(name="Hollin", travel_turns={"elsewhere": 1})},
            {"town": TownSpec(name="Hollin", travel_turns={"dungeon": 1, "elsewhere": 1})},
            {"town": "Hollin"},
            {"contents_table": "traps only"},
            {"contents_table": {"monster": 100}},
            {"trap_examples": ()},
            {"trap_examples": ("pit", "rolling_boulder")},
            {"trap_examples": ("slide",)},
            {"trap_examples": ["pit"]},
            {"trap_examples": "pit"},
        ],
        ids=repr,
    )
    def test_a_bad_argument_raises_before_any_work(self, arguments: dict, monkeypatch: pytest.MonkeyPatch) -> None:
        def refuse(*_args, **_kwargs):
            raise AssertionError("the call made a stream or laid out a level")

        monkeypatch.setattr(RngStream, "from_seed_material", refuse)
        monkeypatch.setattr(generation, "generate_dungeon", refuse)
        monkeypatch.setattr(generation, "stock_level", refuse)
        full = {"name": "Depths", "town": town(), "seed": 1, **arguments}
        with pytest.raises(ValueError):
            generate_adventure(**full)

    def test_a_town_with_no_travel_turns_and_a_slide_with_other_examples_are_accepted(self) -> None:
        generated = generate_adventure(
            name="Depths", town=TownSpec(name="Hollin"), seed=1, trap_examples=("slide", "pit")
        )
        assert isinstance(generated.adventure, Adventure)

"""What an adventure document says about itself: credit, license notice, version, cover, and length."""

import json

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_adventure, build_party
from osrlib.core.events import Visibility
from osrlib.crawl.adventure import (
    Adventure,
    AdventureLength,
    TownSpec,
    find_unknown_fields,
    measure_adventure,
    validate_adventure,
)
from osrlib.crawl.dungeon import AreaSpec, DungeonSpec, KeyedEncounter, KeyedMonster, LevelSpec
from osrlib.crawl.generation import ADVENTURE_SIZES, generate_adventure
from osrlib.crawl.session import GameSession
from osrlib.data import load_equipment, load_monsters
from osrlib.persistence import load_game, save_game

NOTICE = "Open Game License v 1.0a Copyright 2000, Wizards of the Coast, Inc.\n" + "A copyright line.\n" * 2000

FILLED = {
    "author": "Written by Orla Finch",
    "based_on": "Based on the author's own campaign",
    "license_notice": NOTICE,
    "document_version": "1.2",
    "cover": "art/cover.png",
}


def adventure(**fields) -> Adventure:
    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
    return Adventure(
        name="The Barrow",
        town=TownSpec(name="Hollin"),
        dungeons=(DungeonSpec(id="barrow", name="The Barrow", levels=(level,)),),
        **fields,
    )


class TestFields:
    def test_they_are_empty_by_default_and_left_out_of_the_document(self):
        plain = adventure()
        assert all(getattr(plain, name) == "" for name in FILLED)
        assert not set(FILLED) & set(plain.model_dump(mode="json"))
        assert not set(FILLED) & set(json.loads(plain.model_dump_json()))

    @pytest.mark.parametrize("name", FILLED)
    def test_each_round_trips_alone(self, name):
        filled = adventure(**{name: FILLED[name]})
        document = json.loads(filled.model_dump_json())
        assert document[name] == FILLED[name]
        assert set(FILLED) & set(document) == {name}
        assert find_unknown_fields(document) == ()
        assert Adventure.model_validate(document) == filled

    def test_a_save_keeps_them_and_the_player_view_leaves_them_out(self):
        filled = build_adventure(0).model_copy(update=FILLED)
        validate_adventure(filled, load_monsters(), load_equipment())
        session = GameSession.new(build_party(), filled, seed=1)
        document = json.loads(json.dumps(save_game(session)))
        restored = load_game(document)
        assert restored.adventure == filled
        assert save_game(restored) == document
        view = session.view(Visibility.PLAYER).model_dump_json()
        assert not any(value in view for value in ("Orla Finch", "own campaign", "art/cover.png", "Wizards"))

    @pytest.mark.parametrize("name", ["author", "based_on", "document_version"])
    @pytest.mark.parametrize(
        "value",
        ["two\nlines", "one\r", "\n", "a\u2028b", "a\0b", "a\x1b[31mb", "a\tb", "a\x7f", "a\x9fb", "x" * 501, None, 3],
    )
    def test_a_credit_is_one_line(self, name, value):
        with pytest.raises(ValidationError):
            adventure(**{name: value})
        assert getattr(adventure(**{name: "x" * 500}), name) == "x" * 500

    @pytest.mark.parametrize(
        "value", ["a\0b", "\x1b[31m", "one\rtwo", "one\n\rtwo", "one\r\r\ntwo", "end\r", "a\x0bb", "a\x9fb"]
    )
    def test_a_license_notice_has_no_control_character_but_newline_and_tab(self, value):
        with pytest.raises(ValidationError, match="control character"):
            adventure(license_notice=value)

    @pytest.mark.parametrize("value", ["one\n\ttwo\n", "one\r\n\ttwo\r\n\r\nthree"])
    def test_a_license_notice_keeps_either_line_ending_as_written(self, value):
        filled = adventure(license_notice=value)
        assert filled.license_notice == value
        assert Adventure.model_validate_json(filled.model_dump_json()).license_notice == value


class TestCover:
    @pytest.mark.parametrize("name", ["cover.png", "art/cover.png", "..cover.png", "Mon château.png", "a b/c-d_1.jpeg"])
    def test_a_relative_name_is_taken(self, name):
        assert adventure(cover=name).cover == name

    @pytest.mark.parametrize(
        "name",
        [
            "/cover.png",
            "//host/cover.png",
            "../cover.png",
            "art/../cover.png",
            "art/..",
            "..",
            ".",
            "./cover.png",
            ".. /cover.png",
            "art//cover.png",
            "art/",
            " ",
            "C:cover.png",
            "C:/cover.png",
            "art\\cover.png",
            "\\\\host\\cover.png",
            "http://example.com/cover.png",
            "https:cover.png",
            "data:image/png;base64,AAAA",
            "cover\n.png",
            "cover\0.png",
            "x" * 256,
        ],
    )
    def test_anything_else_is_refused_when_the_document_is_validated(self, name):
        with pytest.raises(ValidationError, match="cover"):
            Adventure.model_validate(adventure().model_dump(mode="json") | {"cover": name})


def with_areas(*counts: int) -> Adventure:
    """An adventure with one dungeon for each count, its one level having that many one-cell areas."""
    dungeons = []
    for number, count in enumerate(counts):
        areas = tuple(AreaSpec(id=f"a{x}", cells=((x, 0),)) for x in range(count))
        level = LevelSpec(number=1, width=max(1, count), height=1, entrance=(0, 0), areas=areas)
        dungeons.append(DungeonSpec(id=f"d{number}", levels=(level,)))
    return adventure().model_copy(update={"dungeons": tuple(dungeons)})


class TestMeasureAdventure:
    @pytest.mark.parametrize(
        ("counts", "size"),
        [
            ((0,), "small"),
            ((23,), "small"),
            ((24,), "medium"),
            ((54,), "medium"),
            ((55,), "large"),
            ((12, 12), "medium"),
            ((30, 25), "large"),
        ],
    )
    def test_the_bounds(self, counts, size):
        length = measure_adventure(with_areas(*counts))
        assert length == AdventureLength(
            size=size, level_count=len(counts), area_count=sum(counts), keyed_encounter_count=0
        )

    @pytest.mark.parametrize("size", ADVENTURE_SIZES)
    @pytest.mark.parametrize("seed", [1, 2, 3])
    def test_a_generated_adventure_measures_as_the_size_asked_for(self, size, seed):
        generated = generate_adventure(name="Pit", town=TownSpec(name="Hollin"), seed=seed, size=size).adventure
        length = measure_adventure(generated)
        entry = ADVENTURE_SIZES[size]
        assert length.size == size
        assert length.level_count == entry.level_count
        assert length.area_count == entry.level_count * entry.layout.room_count

    def test_the_bounds_are_halfway_between_the_generators_sizes(self):
        rooms = [entry.level_count * entry.layout.room_count for entry in ADVENTURE_SIZES.values()]
        assert rooms == [13, 34, 75]
        for (low, high), bound in zip(zip(rooms, rooms[1:], strict=False), (23, 54), strict=True):
            assert (low + high) // 2 == bound

    def test_only_keyed_encounters_count(self):
        encounter = KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=1),))
        areas = (AreaSpec(id="a", cells=((0, 0),), encounter=encounter), AreaSpec(id="b", cells=((1, 0),)))
        level = LevelSpec(number=1, width=2, height=1, entrance=(0, 0), areas=areas)
        dungeon = DungeonSpec(id="d", levels=(level,))
        length = measure_adventure(adventure().model_copy(update={"dungeons": (dungeon,)}))
        assert (length.level_count, length.area_count, length.keyed_encounter_count) == (1, 2, 1)

    def test_a_value_that_isnt_an_adventure_is_refused(self):
        with pytest.raises(ValueError, match="adventure"):
            measure_adventure({"name": "The Barrow"})

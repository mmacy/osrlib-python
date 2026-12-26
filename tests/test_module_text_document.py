"""The module text fields in the adventure document: defaults, refusals, round trips, and unknown field checks.

The fields are the place fields (`referee_notes` on an area, a content pack entry, a level, a dungeon, and the town; a
level's `name` and `description`; a dungeon's `description`), and the adventure's `referee_sections` and `roster`.
osrlib reads none of them, so these tests check the document alone. The view tests are in
`test_module_text_views.py`.
"""

import json

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_adventure, build_party
from module_text_fixtures import (
    AREA_NOTES,
    CELLAR_DESCRIPTION,
    CELLAR_NAME,
    CELLAR_NOTES,
    CORRIDOR_NOTES,
    CRYPT_DESCRIPTION,
    CRYPT_NOTES,
    ROSTER_NAMES,
    ROSTER_NOTES,
    SECTION_TEXTS,
    SECTION_TITLES,
    TOWN_NOTES,
    build_module_text_adventure,
)
from osrlib.crawl.adventure import (
    Adventure,
    RefereeSection,
    RosterEntry,
    TownSpec,
    find_unknown_fields,
    validate_adventure,
)
from osrlib.crawl.commands import EnterDungeon
from osrlib.crawl.content_pack import ContentPack, ContentPackEntry, PackSection
from osrlib.crawl.dungeon import AreaSpec, DungeonSpec, LevelSpec
from osrlib.crawl.session import GameSession
from osrlib.data import load_equipment, load_monsters
from osrlib.persistence import load_game, save_game
from osrlib.versioning import SCHEMA_VERSION, check_document, stamp_document


def strip_new_keys(payload: dict) -> dict:
    """Remove every module text key from an adventure document, in place, as a document written before them."""
    del payload["referee_sections"], payload["roster"], payload["town"]["referee_notes"]
    for dungeon in payload["dungeons"]:
        del dungeon["description"], dungeon["referee_notes"]
        for level in dungeon["levels"]:
            del level["name"], level["description"], level["referee_notes"]
            for area in level["areas"]:
                del area["referee_notes"]
    return payload


def assert_every_field_is_kept(adventure: Adventure) -> None:
    """The adventure has every marker of the module text fixture in its field."""
    crypt = adventure.dungeon("crypt")
    corridor, cellar = crypt.level(1), crypt.level(2)
    assert adventure.town.referee_notes == TOWN_NOTES
    assert (crypt.description, crypt.referee_notes) == (CRYPT_DESCRIPTION, CRYPT_NOTES)
    assert corridor.referee_notes == CORRIDOR_NOTES
    assert (cellar.name, cellar.description, cellar.referee_notes) == (CELLAR_NAME, CELLAR_DESCRIPTION, CELLAR_NOTES)
    assert corridor.areas[0].referee_notes == AREA_NOTES
    assert [(section.kind, section.title, section.text) for section in adventure.referee_sections] == [
        ("background", SECTION_TITLES[0], SECTION_TEXTS[0]),
        ("running", SECTION_TITLES[1], SECTION_TEXTS[1]),
    ]
    assert [(entry.id, entry.name, entry.kind, entry.referee_notes) for entry in adventure.roster] == [
        ("anselm", ROSTER_NAMES[0], "npc", ROSTER_NOTES[0]),
        ("gnaw-tooths", ROSTER_NAMES[1], "faction", ROSTER_NOTES[1]),
    ]


class TestDefaults:
    def test_place_fields_default_to_empty(self):
        area = AreaSpec(id="hall", cells=((0, 0),))
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), areas=(area,))
        dungeon = DungeonSpec(id="crypt", levels=(level,))
        town = TownSpec(name="Startingdale")
        assert area.referee_notes == ""
        assert (level.name, level.description, level.referee_notes) == ("", "", "")
        assert (dungeon.description, dungeon.referee_notes) == ("", "")
        assert town.referee_notes == ""
        assert ContentPackEntry(id="hall").referee_notes == ""

    def test_adventure_lists_default_to_empty(self):
        adventure = build_adventure()
        assert adventure.referee_sections == ()
        assert adventure.roster == ()

    def test_section_and_entry_defaults(self):
        section = RefereeSection(text="The abbey sank.")
        assert (section.kind, section.title) == ("other", "")
        entry = RosterEntry(id="anselm", name="Brother Anselm")
        assert (entry.kind, entry.referee_notes) == ("npc", "")

    def test_a_schema_five_adventure_still_loads(self):
        adventure = build_module_text_adventure()
        document = stamp_document("adventure", adventure.model_dump(mode="json"))
        assert document["schema_version"] == SCHEMA_VERSION
        document["schema_version"] = 5
        assert Adventure.model_validate(check_document(document, "adventure")) == adventure


class TestRefusals:
    def test_a_section_with_an_unknown_kind_is_refused(self):
        with pytest.raises(ValidationError):
            RefereeSection(kind="rumours", text="The miller's wife saw lights.")  # type: ignore[arg-type]

    def test_a_section_with_empty_text_is_refused(self):
        with pytest.raises(ValidationError):
            RefereeSection(kind="background", title="Background", text="")

    def test_a_section_needs_text(self):
        with pytest.raises(ValidationError):
            RefereeSection.model_validate({"kind": "background"})

    @pytest.mark.parametrize("fields", [{"id": "", "name": "Anselm"}, {"id": "anselm", "name": ""}])
    def test_an_entry_with_an_empty_id_or_name_is_refused(self, fields):
        with pytest.raises(ValidationError):
            RosterEntry(**fields)

    def test_an_entry_with_an_unknown_kind_is_refused(self):
        with pytest.raises(ValidationError):
            RosterEntry(id="anselm", name="Anselm", kind="monster")  # type: ignore[arg-type]

    def test_a_repeated_roster_id_is_refused(self):
        roster = (RosterEntry(id="anselm", name="Brother Anselm"), RosterEntry(id="anselm", name="Abbot Anselm"))
        with pytest.raises(ValidationError, match="roster ids must be unique"):
            Adventure.model_validate({**build_adventure().model_dump(), "roster": roster})

    def test_two_sections_can_share_a_kind(self):
        sections = (RefereeSection(kind="running", text="Parley first."), RefereeSection(kind="running", text="Scale."))
        adventure = Adventure.model_validate({**build_adventure().model_dump(), "referee_sections": sections})
        assert [section.kind for section in adventure.referee_sections] == ["running", "running"]

    def test_the_new_models_are_frozen(self):
        section = RefereeSection(text="The abbey sank.")
        entry = RosterEntry(id="anselm", name="Brother Anselm")
        with pytest.raises(ValidationError):
            section.text = "The abbey rose."  # type: ignore[misc]
        with pytest.raises(ValidationError):
            entry.name = "Abbot Anselm"  # type: ignore[misc]


class TestRoundTrips:
    def test_every_field_round_trips_through_json(self):
        adventure = build_module_text_adventure()
        loaded = Adventure.model_validate_json(adventure.model_dump_json())
        assert loaded == adventure
        assert_every_field_is_kept(loaded)

    def test_every_field_round_trips_through_a_stamped_document(self):
        adventure = build_module_text_adventure()
        document = json.loads(json.dumps(stamp_document("adventure", adventure.model_dump(mode="json"))))
        restored = Adventure.model_validate(check_document(document, "adventure"))
        assert restored == adventure
        assert_every_field_is_kept(restored)

    def test_a_document_without_the_new_keys_loads_with_the_defaults(self):
        payload = strip_new_keys(build_module_text_adventure().model_dump(mode="json"))
        loaded = Adventure.model_validate(payload)
        assert (loaded.referee_sections, loaded.roster, loaded.town.referee_notes) == ((), (), "")
        for dungeon in loaded.dungeons:
            assert (dungeon.description, dungeon.referee_notes) == ("", "")
            for level in dungeon.levels:
                assert (level.name, level.description, level.referee_notes) == ("", "", "")
                assert all(area.referee_notes == "" for area in level.areas)
        assert find_unknown_fields(payload) == ()

    def test_an_older_document_dumps_as_before_apart_from_the_new_keys(self):
        old = strip_new_keys(build_adventure().model_dump(mode="json"))
        dumped = Adventure.model_validate(old).model_dump(mode="json")
        assert (dumped["referee_sections"], dumped["roster"]) == ([], [])
        assert strip_new_keys(dumped) == old

    def test_a_save_keeps_every_field(self):
        session = GameSession.new(build_party(), build_module_text_adventure(), seed=1)
        assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert restored.adventure == session.adventure
        assert_every_field_is_kept(restored.adventure)


class TestUnknownFields:
    def test_none_of_the_new_keys_is_unknown(self):
        document = build_module_text_adventure().model_dump(mode="json")
        assert find_unknown_fields(document) == ()

    @pytest.mark.parametrize(
        ("path", "misspelled", "model"),
        [
            (("town",), "referee_note", "TownSpec"),
            (("dungeons", 0), "descripton", "DungeonSpec"),
            (("dungeons", 0, "levels", 0), "refereenotes", "LevelSpec"),
            (("dungeons", 0, "levels", 0, "areas", 0), "referee_note", "AreaSpec"),
            (("referee_sections", 1), "body", "RefereeSection"),
            (("roster", 0), "refereenotes", "RosterEntry"),
        ],
    )
    def test_a_misspelled_key_is_still_reported(self, path, misspelled, model):
        document = build_module_text_adventure().model_dump(mode="json")
        target = document
        for segment in path:
            target = target[segment]
        target[misspelled] = "text"
        warnings = find_unknown_fields(document)
        assert [(warning.path, warning.model) for warning in warnings] == [((*path, misspelled), model)]

    def test_a_misspelled_top_level_key_is_still_reported(self):
        document = build_module_text_adventure().model_dump(mode="json")
        document["referee_section"] = []
        assert [(warning.path, warning.model) for warning in find_unknown_fields(document)] == [
            (("referee_section",), "Adventure")
        ]


class TestContentPackEntry:
    def test_an_entry_has_every_content_field_an_area_has_under_the_same_name(self):
        # A tool fills an area from an entry by copying the entry's fields by name, so each one has to exist on
        # AreaSpec with the same type, and every field of an area except its cells has to be an entry field.
        for name, field in ContentPackEntry.model_fields.items():
            if name == "id":
                continue
            assert name in AreaSpec.model_fields, name
            assert AreaSpec.model_fields[name].annotation == field.annotation, name
        for name, field in AreaSpec.model_fields.items():
            if name in ("id", "cells"):
                continue
            assert name in ContentPackEntry.model_fields, name
            assert ContentPackEntry.model_fields[name].annotation == field.annotation, name

    def test_referee_notes_round_trip_through_a_pack_document(self):
        entry = ContentPackEntry(id="ossuary", referee_notes=AREA_NOTES)
        pack = ContentPack(name="The abbey", sections=(PackSection(id="level-1", entries=(entry,)),))
        restored = ContentPack.from_document(json.loads(json.dumps(pack.to_document())))
        assert restored.sections[0].entries[0].referee_notes == AREA_NOTES


def test_the_fixture_validates():
    validate_adventure(build_module_text_adventure(), load_monsters(), load_equipment())

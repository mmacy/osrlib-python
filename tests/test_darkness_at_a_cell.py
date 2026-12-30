"""A darkness spell cast at a dungeon cell puts out the party's light within its radius (#558).

The OSE SRD's Light page gives the reverse "a 15’ radius" of darkness, and Continual Light's reverse "a 30’ radius".
A *darkness* cast at a cell stays at that cell. While the party stands within the radius, the party is unlit, as it is
under a darkness cast on a member: searching is refused, the reveal shows nothing, a torch no longer gives the party
away to surprise, and the monsters in a battle stand unlit. A party that walks out of the radius is lit again, and
one that walks in is darkened. The radius counts whole ten-foot cells along the longer axis, as a light's reach does.
"""

from typing import Literal

import pytest
from pydantic import ValidationError

import positions_fixtures as pf
from osrlib.core.effects import EffectDefinition
from osrlib.core.events import Visibility
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import CastSpell, MoveParty, OpenDoor, Search, SpawnMonsters
from osrlib.crawl.dungeon import Direction, DoorSpec, DungeonSpec, Edge, EdgeKind, LevelSpec, cell_ref
from osrlib.crawl.events import SurpriseRolledEvent
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, save_game

LENGTH = 8
"""The corridor's length in cells."""

ROSTER = (pf.HILD, pf.TAM)
"""A fighter and a cleric, so no member has infravision and the cleric casts the reverse at will."""

Light = Literal["dark", "daylight"]


def _adventure(light: Light, *, door: bool) -> Adventure:
    edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, LENGTH)}
    if door:
        edges["2,0:west"] = Edge(kind=EdgeKind.DOOR, door=DoorSpec())
    level = LevelSpec(number=1, width=LENGTH, height=1, entrance=(0, 0), edges=edges, light=light)
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    return Adventure(name="A", town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}), dungeons=(crypt,))


def _session(light: Light, *, spell: str = "light_c", seed: int = 1, door: bool = False) -> GameSession:
    """The party at the west end of the corridor, with a torch lit on a dark level.

    With `door`, a shut door stands between the second and third cells, so sight stops there even in daylight.
    """
    level = 8 if spell == "continual_light_c" else 3
    spells = {"Tam": (spell, spell)}
    adventure = _adventure(light, door=door)
    return pf.session(seed, ROSTER, spells=spells, levels={"Tam": level}, light=light == "dark", adventure=adventure)


def _cell(x: int) -> str:
    return cell_ref("crypt", 1, (x, 0))


def _darken(game: GameSession, x: int, *, spell: str = "light_c") -> None:
    tam = pf.named(game, "Tam")
    cast = game.execute(CastSpell(character_id=tam, spell_id=spell, mode="darken", reversed=True, targets=(_cell(x),)))
    assert cast.accepted, [rejection.code for rejection in cast.rejections]


def _walk(game: GameSession, steps: int, direction: Direction = Direction.EAST) -> None:
    for _ in range(steps):
        assert game.execute(MoveParty(direction=direction)).accepted


def _search_codes(game: GameSession) -> list[str]:
    result = game.execute(Search(character_id=pf.named(game, "Hild"), kind="secret_doors"))
    return [rejection.code for rejection in result.rejections]


def _surprise(events, side: str) -> SurpriseRolledEvent:
    return next(event for event in events if isinstance(event, SurpriseRolledEvent) and event.side == side)


class TestSearching:
    def test_darkness_at_the_partys_cell_refuses_a_search(self):
        for light in ("dark", "daylight"):
            game = _session(light)
            assert _search_codes(game) == [], light
            assert game.view(Visibility.PLAYER).party_light == ("carried" if light == "dark" else "daylight")
            _darken(game, 0)
            assert game.view(Visibility.PLAYER).party_light == "none"
            assert game.party_light() == (False, True), light
            assert _search_codes(game) == ["exploration.action.requires_light"], light

    def test_the_party_walks_out_of_the_radius_and_is_lit_again(self):
        for light in ("dark", "daylight"):
            game = _session(light)
            _darken(game, 0)
            _walk(game, 1)
            assert not game.party_light()[0], f"{light}: 15' reaches the next cell"
            _walk(game, 1)
            assert game.party_light()[0], light
            assert _search_codes(game) == [], light

    def test_the_party_walks_into_the_radius_and_is_darkened(self):
        for light in ("dark", "daylight"):
            game = _session(light)
            _darken(game, 3)
            assert game.party_light()[0], light
            _walk(game, 2)
            assert not game.party_light()[0], light
            assert _search_codes(game) == ["exploration.action.requires_light"], light

    def test_continual_darkness_reaches_three_cells_and_stops_infravision(self):
        for light in ("dark", "daylight"):
            game = _session(light, spell="continual_light_c")
            _darken(game, 0, spell="continual_light_c")
            assert game.party_light() == (False, False), light
            _walk(game, 3)
            assert game.party_light() == (False, False), light
            _walk(game, 1)
            assert game.party_light() == (True, True), light

    def test_the_darkness_outlives_a_save_and_a_load(self):
        for light in ("dark", "daylight"):
            game = _session(light)
            _darken(game, 0)
            loaded = load_game(save_game(game))
            assert save_game(loaded) == save_game(game)
            assert _search_codes(loaded) == ["exploration.action.requires_light"], light
            _walk(loaded, 2)
            assert loaded.party_light()[0], light


class TestTheReveal:
    @staticmethod
    def _seen(game: GameSession) -> set[tuple[int, int]]:
        (level,) = game.view(Visibility.PLAYER).explored
        return {(x, y) for x, y in level.cells}

    def test_the_darkened_party_sees_nothing_through_a_door_it_opens(self):
        for light in ("dark", "daylight"):
            lit, darkened = _session(light, door=True), _session(light, door=True)
            _darken(darkened, 0)
            for game in (lit, darkened):
                _walk(game, 1)
            before = self._seen(darkened)
            for game in (lit, darkened):
                assert game.execute(OpenDoor(direction=Direction.EAST)).accepted
            assert (2, 0) in self._seen(lit), f"{light}: precondition: the lit party sees through the door"
            assert self._seen(darkened) == before, light


class TestSurprise:
    @staticmethod
    def _opened(light: Light, *, darkened: bool):
        game = _session(light)
        if darkened:
            _darken(game, 0)
        result = game.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=60))
        assert result.accepted
        return result.events

    def test_a_torch_under_darkness_no_longer_gives_the_party_away(self):
        assert _surprise(self._opened("dark", darkened=False), "monsters").roll is None
        assert _surprise(self._opened("dark", darkened=True), "monsters").roll is not None

    def test_a_darkened_party_on_a_daylight_level_is_surprised_on_three(self):
        assert _surprise(self._opened("daylight", darkened=False), "party").threshold == 2
        assert _surprise(self._opened("daylight", darkened=True), "party").threshold == 3


class TestBattleSight:
    @staticmethod
    def _group(light: Light, *, darkened: bool):
        for seed in pf.SEEDS:
            game = _session(light, seed=seed)
            if darkened:
                _darken(game, 0)
            spawn = game.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=20))
            if pf._opened(game, spawn, surprised=False, engage=True):
                encounter = game.view(Visibility.PLAYER).encounter
                assert encounter is not None
                (group,) = encounter.groups
                return group
        raise AssertionError("precondition: no seed opened the battle")

    def test_the_monsters_stand_unlit_under_darkness_at_the_partys_cell(self):
        for light in ("dark", "daylight"):
            assert self._group(light, darkened=False).lit, light
            group = self._group(light, darkened=True)
            assert not group.lit, light
            assert group.seen_by == (), light


def test_darkness_at_the_partys_cell_puts_out_a_light_as_bright_as_daylight():
    game = _session("dark", spell="continual_light_c")
    tam = pf.named(game, "Tam")
    cast = game.execute(CastSpell(character_id=tam, spell_id="continual_light_c", mode="illuminate", targets=(tam,)))
    assert cast.accepted
    assert game.bright_light()
    _darken(game, 0, spell="continual_light_c")
    assert not game.bright_light()


def test_a_darkness_radius_that_is_not_a_whole_number_is_refused():
    with pytest.raises(ValidationError):
        EffectDefinition(kind="darkness", params={"radius_feet": "far"})

"""A level lit by daylight (#487).

The OSE SRD writes its light rules for the dark. Hazards and Challenges says "Characters will usually want to bring a
source of light with them on underground expeditions.", ties surprise to "Parties carrying a light in a dark
environment", and raises the wandering chance for "bright light sources in a dark environment". On a level whose
`LevelSpec.light` is `"daylight"`, the party is lit without a torch, sees past a torch's radius, can surprise
monsters while it carries a light, and doesn't raise the wandering chance with light as bright as daylight. A
darkness effect still puts the light out.
"""

import json
from pathlib import Path
from typing import Literal

import positions_fixtures as pf
from osrlib.core.clock import TimeUnit
from osrlib.core.effects import EffectDefinition
from osrlib.core.events import Visibility
from osrlib.crawl import exploration
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    AdvanceTime,
    CastSpell,
    EngageBattle,
    GrantItem,
    LightSource,
    Search,
    SessionMode,
    SpawnMonsters,
)
from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec, WanderingSpec
from osrlib.crawl.events import LightEvent, SurpriseRolledEvent
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game

LENGTH = 8
"""The corridor's length in cells: longer than a torch's 30' reach of three cells."""

ROSTER = (pf.HILD, pf.OSRIC)
"""Two fighters, so no member has infravision."""


Light = Literal["dark", "daylight"]


def _adventure(light: Light, *, chance: int = 0) -> Adventure:
    edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, LENGTH)}
    level = LevelSpec(
        number=1,
        width=LENGTH,
        height=1,
        entrance=(0, 0),
        edges=edges,
        light=light,
        wandering=WanderingSpec(chance_in_six=chance),
    )
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    return Adventure(name="A", town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}), dungeons=(crypt,))


def _session(light: Light = "daylight", *, torch: bool = False, seed: int = 1, chance: int = 0) -> GameSession:
    return pf.session(seed, ROSTER, light=torch, adventure=_adventure(light, chance=chance))


def _darkness(game: GameSession) -> None:
    pf.attach(game, EffectDefinition(kind="darkness", params={"blocks_infravision": True}), game.party.members[0].id)


def _continual_light(game: GameSession) -> None:
    definition = EffectDefinition(kind="continual_light", params={"brightness": "daylight", "radius_feet": 30})
    pf.attach(game, definition, game.party.members[1].id)


def _search(game: GameSession):
    return game.execute(Search(character_id=game.party.members[0].id, kind="secret_doors"))


def _map_cells(game: GameSession) -> set[tuple[int, int]]:
    (level,) = game.view(Visibility.PLAYER).explored
    return {tuple(cell) for cell in level.cells}


def _surprise(events, side: str) -> SurpriseRolledEvent:
    return next(event for event in events if isinstance(event, SurpriseRolledEvent) and event.side == side)


class TestTheField:
    def test_a_level_is_dark_by_default(self):
        assert LevelSpec(number=1, width=1, height=1).light == "dark"

    def test_a_level_written_without_the_field_is_dark(self):
        document = json.loads(LevelSpec(number=1, width=1, height=1).model_dump_json())
        del document["light"]
        assert LevelSpec.model_validate(document).light == "dark"

    def test_another_value_is_refused_when_the_document_loads(self):
        document = json.loads(LevelSpec(number=1, width=1, height=1).model_dump_json())
        document["light"] = "outdoors"
        try:
            LevelSpec.model_validate(document)
        except ValueError:
            return
        raise AssertionError("an unknown light value loaded")

    def test_the_player_view_shows_how_the_level_is_lit(self):
        assert [level.light for level in _session("daylight").view(Visibility.PLAYER).explored] == ["daylight"]
        assert [level.light for level in _session("dark").view(Visibility.PLAYER).explored] == ["dark"]


class TestTheParty:
    def test_an_unlit_party_is_lit_by_daylight(self):
        game = _session("daylight")
        assert game.party_light() == (True, True)
        assert _search(game).accepted

    def test_an_unlit_party_in_the_dark_still_cannot_search(self):
        game = _session("dark")
        assert game.party_light() == (False, True)
        refused = _search(game)
        assert [rejection.code for rejection in refused.rejections] == ["exploration.action.requires_light"]

    def test_darkness_puts_the_daylight_out(self):
        game = _session("daylight")
        _darkness(game)
        assert game.party_light() == (False, False)
        view = game.view(Visibility.PLAYER)
        assert view.party_light == "none"
        assert view.effects[0].light_radius_feet is None
        payload = view.model_dump(mode="json")
        del payload["party_light"], payload["effects"][0]["light_radius_feet"]
        older = type(view).model_validate(payload)
        assert older.party_light is None and older.effects[0].light_radius_feet is None
        assert [rejection.code for rejection in _search(game).rejections] == ["exploration.action.requires_light"]

    def test_a_torch_still_burns_down(self):
        game = _session("daylight", torch=True)
        # A torch burns for six turns from the round it was lit, so a seventh turn passes its last round.
        result = game.execute(AdvanceTime(n=7, unit=TimeUnit.TURN))
        assert [event.code for event in result.events if isinstance(event, LightEvent)] == ["exploration.light.expired"]
        assert game.party_light() == (True, True), "the daylight remains"

    def test_a_torch_can_still_be_lit(self):
        game = _session("daylight")
        member = game.party.members[0].id
        game.execute(GrantItem(character_id=member, item_id="torch"))
        game.execute(GrantItem(character_id=member, item_id="tinder_box"))
        for _ in range(20):
            result = game.execute(LightSource(character_id=member, item_id="torch"))
            assert result.accepted
            if any(event.code == "exploration.light.lit" for event in result.events):
                return
        raise AssertionError("the torch never lit")


class TestSight:
    def test_daylight_shows_the_whole_corridor(self):
        assert _map_cells(_session("daylight")) == {(x, 0) for x in range(LENGTH)}

    def test_a_torch_in_the_dark_shows_three_cells_past_the_party(self):
        assert _map_cells(_session("dark", torch=True)) == {(x, 0) for x in range(4)}


class TestSurprise:
    @staticmethod
    def _opened(light: Light, *, torch: bool):
        game = _session(light, torch=torch)
        result = game.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=60))
        assert result.accepted
        return game, result.events

    def test_a_torch_in_the_dark_gives_the_party_away(self):
        _, events = self._opened("dark", torch=True)
        assert _surprise(events, "monsters").roll is None

    def test_a_torch_in_daylight_gives_nothing_away(self):
        _, events = self._opened("daylight", torch=True)
        assert _surprise(events, "monsters").roll is not None

    def test_an_unlit_party_in_daylight_is_surprised_on_two_not_three(self):
        _, dark = self._opened("dark", torch=False)
        _, daylight = self._opened("daylight", torch=False)
        assert _surprise(dark, "party").threshold == 3
        assert _surprise(daylight, "party").threshold == 2


class TestWandering:
    def test_light_as_bright_as_daylight_raises_the_chance_only_in_the_dark(self):
        chances = {}
        for light in ("dark", "daylight"):
            game = _session(light, chance=1)
            _continual_light(game)
            events, _ = exploration.wandering_check(game)
            chances[light] = events[0].chance
        assert chances == {"dark": 2, "daylight": 1}


class TestBattle:
    def test_every_group_is_lit_in_daylight(self):
        for seed in pf.SEEDS:
            game = _session("daylight", seed=seed)
            result = game.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=70))
            if game.mode is SessionMode.ENCOUNTER:
                game.execute(EngageBattle())
            if game.mode is SessionMode.BATTLE and not game.battle.monsters_hold_rounds:
                break
            assert result.accepted
        else:
            raise AssertionError("no seed opened the battle")
        (group,) = game.view(Visibility.PLAYER).encounter.groups
        assert group.lit
        assert set(group.seen_by) == {member.id for member in game.party.living_members()}


OLD_SAVE = Path(__file__).parent / "saves" / "level_settings_2.16.0.json"
"""A save written by osrlib 2.16.0 on a one-level site, with no torch lit."""


def test_a_2_16_0_save_loads_its_levels_dark():
    session = load_game(json.loads(OLD_SAVE.read_text()))
    assert session.adventure.dungeon("site").level(1).light == "dark"
    assert session.party_light() == (False, True)
    assert [level.light for level in session.view(Visibility.PLAYER).explored] == ["dark"]


class TestHateTheSun:
    """Orcs and goblins: "Hate the sun: -1 to-hit in full daylight." """

    @staticmethod
    def _modifiers(light: Light, template_id: str) -> set[int]:
        game = pf.battle(ROSTER, template_id=template_id, distance=5, adventure=_adventure(light))
        attacks = []
        for _ in range(6):
            attacks.extend(pf.monster_attacks(game, pf.play(game)))
            if attacks or game.mode is not SessionMode.BATTLE:
                break
        assert attacks, "precondition: the monsters attacked"
        return {attack.modifier for attack in attacks}

    def test_orcs_and_goblins_take_the_penalty_in_daylight(self):
        for template_id in ("orc", "goblin"):
            assert self._modifiers("daylight", template_id) == {-1}, template_id
            assert self._modifiers("dark", template_id) == {0}, template_id

    @staticmethod
    def _modifiers_in_spell_light(spell_id: str) -> set[int]:
        name, class_id, level = {
            "continual_light_c": ("Tam", "cleric", 6),
            "continual_light_mu": ("Wren", "magic_user", 5),
        }[spell_id]
        for seed in pf.SEEDS:
            game = pf.session(
                seed,
                (*ROSTER, (name, class_id)),
                spells={name: (spell_id,)},
                levels={name: level},
                adventure=_adventure("dark"),
            )
            caster = pf.named(game, name)
            cast = game.execute(CastSpell(character_id=caster, spell_id=spell_id, mode="illuminate", targets=(caster,)))
            assert cast.accepted, cast.rejections
            spawn = game.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=5))
            if not pf._opened(game, spawn, surprised=False, engage=True):
                continue
            attacks = []
            for _ in range(6):
                attacks.extend(pf.monster_attacks(game, pf.play(game)))
                if attacks or game.mode is not SessionMode.BATTLE:
                    break
            if attacks:
                return {attack.modifier for attack in attacks}
        raise AssertionError("precondition: no seed gave a goblin attack")

    def test_the_clerics_continual_light_gives_the_penalty_in_the_dark(self):
        # "The magical light is as bright as full daylight (creatures that suffer attack penalties in daylight are
        # affected)."
        assert self._modifiers_in_spell_light("continual_light_c") == {-1}

    def test_the_magic_users_continual_light_does_not(self):
        # "The magical light is sufficient for reading, but is not as bright as daylight."
        assert self._modifiers_in_spell_light("continual_light_mu") == {0}

    def test_a_monster_without_the_ability_takes_no_penalty(self):
        assert self._modifiers("daylight", "kobold") == {0}

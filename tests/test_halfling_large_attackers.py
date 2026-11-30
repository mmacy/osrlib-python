"""A halfling's AC bonus against large attackers applies in a played battle (#431).

`Halfling.md`: "Due to their small size, halflings gain a +2 bonus to Armour Class when attacked by large
opponents (greater than human-sized)." The SRD stat blocks have no size row, so each built-in template's
`large` comes from its page's words, curated in `tools/srd_compile/overrides/monsters.json`.
"""

import re
from pathlib import Path

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core.tables import ReactionResult
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.commands import EngageBattle, EnterDungeon, GrantItem, LightSource, ResolveBattleRound
from osrlib.crawl.session import GameSession, SessionMode
from osrlib.data import load_monsters
from test_battle import hold_all

SRD = Path(__file__).resolve().parents[1] / "srd"

_GIGANTIC_REPTILES = "gigantic, carnivorous, winged reptiles"
_LARGE_HYDRA = "Large, dragon-like creatures"

_TRAMPLE = "+4 to-hit human-sized or smaller creatures."

# Every built-in monster whose SRD page gives it a size word, a dimension greater than 6', or Trample, with the page's
# words. Every other built-in template leaves `large` False.
CURATED = {
    "air_elemental_greater": "Huge vortexes of whirling air.",
    "air_elemental_intermediate": "Huge vortexes of whirling air.",
    "air_elemental_lesser": "Huge vortexes of whirling air.",
    "basilisk": "10’ long, serpentine lizards",
    "black_dragon": _GIGANTIC_REPTILES,
    "black_pudding": "Huge (5’–30’ across)",
    "blue_dragon": _GIGANTIC_REPTILES,
    "bugbear": "Large, hairy goblins",
    "bull_shark": "8’ long",
    "caecilia": "Gigantic (30’ long)",
    "carcass_crawler": "9’ long, 3’ high",
    "cave_bear": "15’ tall grizzly bears",
    "cloud_giant": "20’ tall humanoids",
    "cyclops": "20’ tall humanoids",
    "devil_swine": "Corpulent humans who can change into huge swine.",
    "dire_wolf": "Large, savage, semi-intelligent wolves",
    "dragon_turtle": "Gargantuan sea monsters",
    "earth_elemental_greater": "Huge, humanoid figures of earth or stone.",
    "earth_elemental_intermediate": "Huge, humanoid figures of earth or stone.",
    "earth_elemental_lesser": "Huge, humanoid figures of earth or stone.",
    "efreeti_lesser": "Manifest as giant men with demonic faces",
    "elephant": "Massive, tusked animals",
    "fire_elemental_greater": "8’ tall, 8’ across / 12’ tall, 12’ across / 16’ tall, 16’ across",
    "fire_elemental_intermediate": "8’ tall, 8’ across / 12’ tall, 12’ across / 16’ tall, 16’ across",
    "fire_elemental_lesser": "8’ tall, 8’ across / 12’ tall, 12’ across / 16’ tall, 16’ across",
    "fire_giant": "16’ tall humanoids",
    "flame_salamander": "12’–16’ long, intelligent serpents",
    "frost_giant": "18’ tall humanoids",
    "gelatinous_cube": "10’ cubes of transparent jelly",
    "giant_catfish": "15’ long, pale white",
    "giant_crocodile": "More than 50’ long",
    "giant_rattler": "10’ long snakes",
    "giant_roc": "Gigantic birds of prey",
    "giant_sturgeon": "Huge (nearly 30’ long)",
    "gold_dragon": _GIGANTIC_REPTILES,
    "great_white_shark": "30’ long (or bigger!)",
    "green_dragon": _GIGANTIC_REPTILES,
    "griffon": "Large, rapacious predators",
    "grizzly_bear": "Aggressive, 9’ tall",
    "hill_giant": "12’ tall humanoids",
    "horned_chameleon": "7’ long lizards",
    "hydra_10": _LARGE_HYDRA,
    "hydra_11": _LARGE_HYDRA,
    "hydra_12": _LARGE_HYDRA,
    "hydra_5": _LARGE_HYDRA,
    "hydra_6": _LARGE_HYDRA,
    "hydra_7": _LARGE_HYDRA,
    "hydra_8": _LARGE_HYDRA,
    "hydra_9": _LARGE_HYDRA,
    "killer_whale": "25’ long, carnivorous whales",
    "large_crocodile": "20’ or more long",
    "large_herd_animal": "Large Herd Animal",
    "large_roc": "Gigantic birds of prey",
    "mako_shark": "15’ long",
    "mastodon": _TRAMPLE,
    "minotaur": "Large, brutish, bull-headed men",
    "narwhal": "15’ long, intelligent, magical whales",
    "normal_crocodile": "Large reptiles",
    "normal_rhinoceros": _TRAMPLE,
    "ogre": "8–10’ tall",
    "owl_bear": "Huge (8’ tall, 1,500 pounds)",
    "polar_bear": "stand 11’ tall",
    "pteranodon": "Wingspan of up to 50’",
    "pterodactyl": "8–10’ wingspan",
    "purple_worm": "bodies 100’ long",
    "red_dragon": _GIGANTIC_REPTILES,
    "rhagodessa": "Huge, hairy, nocturnal arachnid carnivores",
    "rock_baboon": "Large, ferocious, semi-intelligent baboons",
    "rock_python": "20’ long snakes",
    "sabre_toothed_tiger": "Huge, aggressive cats",
    "scorpion_giant": "Huge arachnids, as big as a small horse",
    "sea_dragon": _GIGANTIC_REPTILES,
    "sea_serpent_lesser": "20’–30’ long, serpent-like sea monsters",
    "small_roc": "Gigantic birds of prey",
    "sperm_whale": "Gargantuan whales up to 60’ long",
    "stegosaurus": _TRAMPLE,
    "stone_giant": "14’ tall humanoids",
    "storm_giant": "22’ tall humanoids",
    "tarantella": "7’ long, hairy hunting spiders",
    "tiger": "Large, solitary hunters",
    "titanothere": "Giant (12’ at the shoulder)",
    "treant": "Giant (18’ tall) humanoids",
    "triceratops": "Massive (12’ to the shoulder, almost 40’ long)",
    "troll": "8’ tall humanoids",
    "tuatara": "8’ long, iguana-like",
    "tyrannosaurus_rex": "Great (over 20’ tall)",
    "warp_beast": "Large, black, six-legged",
    "water_elemental_greater": "Huge waves of water.",
    "water_elemental_intermediate": "Huge waves of water.",
    "water_elemental_lesser": "Huge waves of water.",
    "weasel_giant": "8’ to 9’ long",
    "white_dragon": _GIGANTIC_REPTILES,
    "woolly_rhinoceros": _TRAMPLE,
}


def page_text(page: str) -> str:
    """Return an SRD page's text with each Markdown link reduced to its text."""
    return re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", (SRD / page).read_text(encoding="utf-8"))


def test_the_catalog_carries_exactly_the_curated_sizes():
    catalog = load_monsters()
    for template in catalog.monsters:
        assert template.large is (template.id in CURATED), template.id
        assert ("large" in template.overrides_applied) is (template.id in CURATED), template.id
    assert set(CURATED) <= {template.id for template in catalog.monsters}


@pytest.mark.parametrize("template_id", sorted(CURATED))
def test_each_curated_size_quotes_its_page(template_id):
    assert CURATED[template_id] in page_text(load_monsters().get(template_id).page)


def _halfling_battle(template_id: str, seed: int) -> GameSession:
    party = build_party((("Pip", "halfling"), ("Brakk", "fighter")))
    session = GameSession.new(party, build_adventure(wandering_chance=0), seed=seed)
    session.execute(GrantItem(character_id="character-0001", item_id="torch", quantity=6))
    session.execute(GrantItem(character_id="character-0001", item_id="tinder_box"))
    session.execute(EnterDungeon(dungeon_id="delve"))
    for _ in range(20):
        lit = session.execute(LightSource(character_id="character-0001", item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            break
    instances = session.spawn(template_id, 1)
    encounter_module.start_encounter(
        session,
        groups=[(template_id, instances)],
        kind="spawned",
        distance_feet=5,
        pinned_stance=ReactionResult.HOSTILE,
        party_aware=True,
    )
    session.execute(EngageBattle())
    assert session.mode is SessionMode.BATTLE
    return session


def _halfling_ac_seen(template_id: str) -> set[int]:
    seen: set[int] = set()
    for seed in range(1, 40):
        session = _halfling_battle(template_id, seed)
        halfling = session.member("character-0001")
        for _ in range(4):
            if session.battle is None:
                break
            result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
            assert result.accepted, [rejection.code for rejection in result.rejections]
            seen |= {
                event.defender_ac
                for event in result.events
                if event.event_type == "attack_rolled" and event.defender_id == halfling.id
            }
        if seen:
            return seen
    return seen


def test_a_large_monster_attacks_a_halfling_at_two_better_ac():
    base = _halfling_battle("goblin", 1).member("character-0001").armour_class
    assert _halfling_ac_seen("ogre") == {base - 2}


def test_a_monster_that_isnt_large_attacks_a_halfling_at_the_halflings_ac():
    base = _halfling_battle("goblin", 1).member("character-0001").armour_class
    assert _halfling_ac_seen("goblin") == {base}


def test_a_large_monster_attacks_anyone_else_at_their_ac():
    seen: set[int] = set()
    for seed in range(1, 40):
        session = _halfling_battle("ogre", seed)
        fighter = session.member("character-0002")
        for _ in range(4):
            if session.battle is None:
                break
            result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
            seen |= {
                event.defender_ac
                for event in result.events
                if event.event_type == "attack_rolled" and event.defender_id == fighter.id
            }
        if seen:
            break
    assert seen == {_halfling_battle("goblin", 1).member("character-0002").armour_class}

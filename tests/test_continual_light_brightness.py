"""The cleric's and the magic-user's *continual light* differ in brightness.

The cleric's page says "The magical light is as bright as full daylight (creatures that suffer attack penalties in
daylight are affected)." The magic-user's page says "The magical light is sufficient for reading, but is not as
bright as daylight." So only the cleric's spell adds the bright-light 1 to the wandering-monster chance.
"""

import pytest

import positions_fixtures as pf
from osrlib.crawl import exploration
from osrlib.crawl.commands import CastSpell
from osrlib.crawl.session import GameSession
from osrlib.data import load_spells

CASTERS = {"continual_light_c": ("Tam", "cleric", 6), "continual_light_mu": ("Wren", "magic_user", 5)}
"""Each spell's caster, at the lowest level that has a third-level spell slot."""


def _lit_by(spell_id: str) -> GameSession:
    name, class_id, level = CASTERS[spell_id]
    game = pf.session(1, (pf.HILD, (name, class_id)), spells={name: (spell_id,)}, levels={name: level})
    caster = pf.named(game, name)
    cast = game.execute(CastSpell(character_id=caster, spell_id=spell_id, mode="illuminate", targets=(caster,)))
    assert cast.accepted, cast.rejections
    return game


@pytest.mark.parametrize(
    ("spell_id", "brightness"), [("continual_light_c", "daylight"), ("continual_light_mu", "reading")]
)
def test_each_spell_has_the_brightness_its_page_states(spell_id, brightness):
    mode = next(mode for mode in load_spells().get(spell_id).modes if mode.key == "illuminate")
    assert mode.effect is not None
    assert mode.effect.params["brightness"] == brightness


@pytest.mark.parametrize(("spell_id", "chance"), [("continual_light_c", 2), ("continual_light_mu", 1)])
def test_only_the_clerics_spell_raises_the_wandering_chance(spell_id, chance):
    game = _lit_by(spell_id)
    assert game.party_light()[0]
    assert game.bright_light() is (spell_id == "continual_light_c")
    events, _ = exploration.wandering_check(game)
    assert events[0].chance == chance, "the corridor's printed 1 in 6, plus 1 for daylight-bright light"

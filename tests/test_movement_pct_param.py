"""An effect's `movement_multiplier_pct` that play can't read is refused when the save loads.

*Raise dead*'s weakness carries the param at 50, and the session reads it for every member's movement rate. A value
that isn't a whole number from 1 to 100 is refused with `ContentValidationError` when the save loads, so a view or a
move never raises on it. A spell an adventure bundles is checked the same way, in `test_spell_effect_params.py`.
"""

import json
from pathlib import Path

import pytest

from osrlib.core.events import Visibility
from osrlib.crawl.commands import Direction, MoveParty
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game

SAVE = Path(__file__).parent / "saves" / "lantern_lights_without_lanterns_2.17.0.json"
"""A save that 2.17.0 wrote with a thief weakened by *raise dead*."""


def save_with(value) -> dict:
    document = json.loads(SAVE.read_text())
    weakness = next(
        effect
        for effect in document["payload"]["ledger"]["effects"]
        if effect["definition"]["kind"] == "raise_dead_weakness"
    )
    weakness["definition"]["params"]["movement_multiplier_pct"] = value
    return document


@pytest.mark.parametrize("value", ["abc", True, -50, 0, 101, 2.5])
def test_a_share_play_cant_read_is_refused_at_load(value):
    with pytest.raises(ContentValidationError, match="movement_multiplier_pct"):
        load_game(save_with(value))


@pytest.mark.parametrize("value", [50, "50", 1, 100])
def test_a_whole_share_loads_and_plays(value):
    game = load_game(save_with(value))
    game.view(Visibility.PLAYER)
    game.execute(MoveParty(direction=Direction.NORTH))

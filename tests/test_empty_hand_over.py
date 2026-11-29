"""A give, a take, or a drop that names no item and no coins is refused (#606).

In 2.17.0 each was accepted with an event that named nothing, so the default message read "takes  from", and in an
encounter an empty give or drop passed the round. The refusal comes from the check of what the member carries, which
the three commands share. It's a refusal at execution, not a model check, so a command log that 2.17.0 saved with an
empty give or drop still parses.
"""

import json

import pytest

import positions_fixtures as pf
from osrlib.core.effects import kill
from osrlib.core.events import Visibility
from osrlib.core.items import Coins
from osrlib.core.tables import ReactionResult
from osrlib.crawl.commands import DropItems, GiveItems, GrantItem, SessionMode, TakeItems, parse_command
from osrlib.crawl.encounter import start_encounter
from osrlib.crawl.session import GameSession
from osrlib.persistence import save_game

NOTHING = "exploration.item.nothing_named"


def exploring() -> GameSession:
    game = pf.session(1)
    kill(game.member(pf.named(game, "Wren")))
    return game


def commands(game: GameSession) -> dict[str, object]:
    hild, tam, wren = pf.named(game, "Hild"), pf.named(game, "Tam"), pf.named(game, "Wren")
    return {
        "give": GiveItems(character_id=hild, recipient_id=tam),
        "take": TakeItems(character_id=hild, from_id=wren),
        "drop": DropItems(character_id=hild),
    }


def refused_unchanged(game: GameSession, command) -> list[str]:
    before = json.dumps(save_game(game), sort_keys=True)
    result = game.execute(command)
    assert not result.accepted
    assert json.dumps(save_game(game), sort_keys=True) == before
    return [rejection.code for rejection in result.rejections]


@pytest.mark.parametrize("kind", ["give", "take", "drop"])
def test_an_empty_hand_over_is_refused_and_changes_nothing(kind):
    game = exploring()
    command = commands(game)[kind]
    assert refused_unchanged(game, command) == [NOTHING]
    assert parse_command(json.loads(command.model_dump_json())) == command, "an old log's empty command still parses"


@pytest.mark.parametrize("kind", ["give", "drop"])
def test_an_empty_give_or_drop_in_an_encounter_takes_no_round(kind):
    game = exploring()
    start_encounter(
        game,
        groups=[("goblin", game.spawn("goblin", 2))],
        kind="spawned",
        distance_feet=120,
        pinned_stance=ReactionResult.FRIENDLY,
    )
    assert game.mode is SessionMode.ENCOUNTER
    assert refused_unchanged(game, commands(game)[kind]) == [NOTHING]


def test_the_member_checks_come_first():
    game = exploring()
    hild, wren = pf.named(game, "Hild"), pf.named(game, "Wren")
    assert refused_unchanged(game, GiveItems(character_id=wren, recipient_id=hild)) == [
        "session.command.member_incapacitated"
    ]
    assert refused_unchanged(game, TakeItems(character_id=wren, from_id=hild)) == [
        "session.command.member_incapacitated"
    ]


def test_a_coin_or_an_item_alone_is_enough():
    game = exploring()
    hild, tam = pf.named(game, "Hild"), pf.named(game, "Tam")
    assert game.execute(GrantItem(character_id=hild, item_id="torch")).accepted
    assert game.execute(GiveItems(character_id=hild, recipient_id=tam, item_ids=("torch",))).accepted
    game.member(tam).inventory.purse.cp = 1
    assert game.execute(GiveItems(character_id=tam, recipient_id=hild, coins=Coins(cp=1))).accepted


def test_the_rejection_map_judges_members_not_goods():
    game = exploring()
    hild, wren = pf.named(game, "Hild"), pf.named(game, "Wren")
    assert game.view(Visibility.PLAYER).take_items_rejections[wren][hild] == ()

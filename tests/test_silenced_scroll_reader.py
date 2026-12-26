"""A silenced member can't put a protection scroll to work.

The OSE SRD's Scrolls and Maps page says of the protection scroll: "Reading the script aloud conjures a circle of
protection". In 2.18.0 a silenced member read one and conjured the circle. Now a silenced reader of an identified
protection scroll is refused at no cost, as a silenced reader of an identified spell scroll is, with
`magic.cast.caster_incapacitated`. A silenced reader of an unidentified one is accepted, because a refusal would tell
the players the scroll's kind: the read identifies the scroll, conjures nothing, spends nothing, and reports
`items.scroll.misread`, as a misread spell scroll does. The cursed scroll's curse comes from "looking at the baneful
script" and a treasure map isn't read aloud, so both work for a silenced reader.
"""

import pytest

import positions_fixtures as pf
from osrlib.core.effects import Condition, EffectDefinition
from osrlib.core.items import MagicItemInstance
from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound, UseItem
from osrlib.persistence import save_game
from test_scroll_read_targets import reads
from test_unidentified_scroll_reads import SCROLL

ROSTER = (pf.HILD, pf.WREN, pf.TAM)
SILENCED = EffectDefinition(kind="silenced", condition=Condition.SILENCED, permanent=True)
PROTECTION = ("scroll_of_protection_from_undead", "scroll_of_protection_from_magic")
OTHERS = ("cursed_scroll", "treasure_map_i")


def silenced_reader(game, template_id: str, *, identified: bool) -> str:
    wren = pf.named(game, "Wren")
    game.member(wren).inventory.items.append(
        MagicItemInstance(instance_id=SCROLL, template_id=template_id, identified=identified)
    )
    pf.attach(game, SILENCED, wren)
    return wren


def battle_read(game, wren: str):
    return ResolveBattleRound(
        declarations=tuple(
            BattleDeclaration(character_id=member.id, action="use_item", item_id=SCROLL)
            if member.id == wren
            else BattleDeclaration(character_id=member.id, action="hold")
            for member in game.party.living_members()
        )
    )


@pytest.mark.parametrize("template_id", PROTECTION)
def test_a_silenced_reader_of_an_identified_protection_scroll_is_refused(template_id):
    game = pf.session(1, ROSTER, light=True)
    wren = silenced_reader(game, template_id, identified=True)
    before = pf.state_without_logs(game)

    result = game.execute(UseItem(character_id=wren, item_id=SCROLL))

    assert [(rejection.code, rejection.params) for rejection in result.rejections] == [
        ("magic.cast.caster_incapacitated", {"caster": wren, "condition": "silenced"})
    ]
    assert pf.state_without_logs(game) == before


@pytest.mark.parametrize("template_id", PROTECTION)
def test_a_silenced_reader_of_an_identified_protection_scroll_is_refused_in_a_battle(template_id):
    game = pf.battle(ROSTER, count=2, distance=20, light=True, first_seed=0)
    pf.hold_monsters(game)
    wren = silenced_reader(game, template_id, identified=True)

    refused = pf.refused(game, BattleDeclaration(character_id=wren, action="use_item", item_id=SCROLL))

    assert refused == [
        ("magic.cast.caster_incapacitated", {"caster": wren, "condition": "silenced", "character": wren})
    ]


@pytest.mark.parametrize("in_battle", [False, True])
@pytest.mark.parametrize("template_id", PROTECTION)
def test_a_silenced_reader_of_an_unidentified_protection_scroll_misreads_it(template_id, in_battle):
    if in_battle:
        game = pf.battle(ROSTER, count=2, distance=20, light=True, first_seed=0)
        pf.hold_monsters(game)
    else:
        game = pf.session(1, ROSTER, light=True)
    wren = silenced_reader(game, template_id, identified=False)
    effects = len(game.ledger.active_on(wren))
    draws = save_game(game)["payload"]["run"]["rng_streams"]

    result = game.execute(battle_read(game, wren) if in_battle else UseItem(character_id=wren, item_id=SCROLL))

    assert result.accepted, result.rejections
    assert reads(result, wren) == ["items.scroll.misread"]
    kept = game.member(wren).inventory.magic_item(SCROLL)
    assert kept is not None and kept.identified, "the scroll is identified and not spent"
    assert len(game.ledger.active_on(wren)) == effects, "no circle is conjured"
    if not in_battle:
        assert save_game(game)["payload"]["run"]["rng_streams"] == draws, "the misread draws nothing"


@pytest.mark.parametrize("identified", [False, True])
@pytest.mark.parametrize("template_id", OTHERS)
def test_a_silenced_reader_still_reads_a_cursed_scroll_or_a_map(template_id, identified):
    game = pf.session(1, ROSTER, light=True)
    wren = silenced_reader(game, template_id, identified=identified)

    result = game.execute(UseItem(character_id=wren, item_id=SCROLL))

    assert result.accepted, result.rejections
    assert reads(result, wren) == ["items.scroll.cursed" if template_id == "cursed_scroll" else "items.scroll.read"]
    assert game.member(wren).inventory.magic_item(SCROLL) is None


def test_a_silenced_reader_gets_the_same_answer_for_every_unidentified_scroll():
    """Acceptance and the round's cost don't depend on whether the scroll is read aloud."""
    answers = {}
    for template_id in (*PROTECTION, *OTHERS, "spell_scroll_1"):
        game = pf.session(1, ROSTER, light=True)
        wren = silenced_reader(game, template_id, identified=False)
        if template_id == "spell_scroll_1":
            item = game.member(wren).inventory.magic_item(SCROLL)
            item.state = {"spell_list": "magic_user", "spells": ("sleep",)}
        rounds = game.clock.rounds
        result = game.execute(UseItem(character_id=wren, item_id=SCROLL))
        answers[template_id] = (result.accepted, list(result.rejections), game.clock.rounds - rounds)

    assert len(set(map(repr, answers.values()))) == 1, answers

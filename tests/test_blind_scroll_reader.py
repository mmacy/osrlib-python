"""A blind member can't read a scroll.

The OSE SRD's Scrolls and Maps page says "A scroll can only be used if there is enough light to read by", and a blind
reader sees by no light. In 2.18.0 a blind member read scrolls as a sighted one did, so a blind magic-user cast *magic
missile* from a scroll. Now `UseItem` and a battle's `use_item` declaration refuse the read with
`items.scroll.reader_blind`, at no cost, for every kind of scroll, identified or not. Blindness is a condition the
player view shows, so the players learn nothing about the scroll from the refusal.
"""

import pytest

import positions_fixtures as pf
from osrlib.core.effects import Condition, EffectDefinition
from osrlib.core.items import MagicItemInstance
from osrlib.crawl.battle import MonsterAction
from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound, UseItem
from test_scroll_read_targets import reads
from test_unidentified_scroll_reads import SCROLL, SCROLLS

ROSTER = (pf.HILD, pf.WREN, pf.TAM)
BLIND = EffectDefinition(kind="blinded", condition=Condition.BLIND, permanent=True)


def holding(game, member_id: str, scroll: str, *, identified: bool):
    template_id, state = SCROLLS[scroll]
    game.member(member_id).inventory.items.append(
        MagicItemInstance(instance_id=SCROLL, template_id=template_id, state=state, identified=identified)
    )


@pytest.mark.parametrize("identified", [False, True])
@pytest.mark.parametrize("scroll", list(SCROLLS))
def test_a_blind_member_reads_no_scroll_outside_a_battle(scroll, identified):
    game = pf.session(1, ROSTER, light=True)
    wren = pf.named(game, "Wren")
    holding(game, wren, scroll, identified=identified)
    pf.attach(game, BLIND, wren)
    before = pf.state_without_logs(game)

    result = game.execute(UseItem(character_id=wren, item_id=SCROLL, targets=(pf.named(game, "Hild"),)))

    assert [(rejection.code, rejection.params) for rejection in result.rejections] == [
        ("items.scroll.reader_blind", {"character": wren})
    ]
    assert pf.state_without_logs(game) == before, "a refused read costs nothing"


@pytest.mark.parametrize("identified", [False, True])
@pytest.mark.parametrize("scroll", list(SCROLLS))
def test_a_blind_member_reads_no_scroll_in_a_battle(scroll, identified):
    game = pf.battle(ROSTER, count=2, distance=20, light=True, first_seed=0)
    pf.hold_monsters(game)
    wren = pf.named(game, "Wren")
    holding(game, wren, scroll, identified=identified)
    pf.attach(game, BLIND, wren)
    group = game.encounter.groups[0]

    refused = pf.refused(
        game,
        BattleDeclaration(
            character_id=wren,
            action="use_item",
            item_id=SCROLL,
            target_group_id=group.id,
            targets=(group.monster_ids[0],),
        ),
    )

    assert refused == [("items.scroll.reader_blind", {"character": wren})]


def test_blindness_comes_before_the_light():
    game = pf.session(1, ROSTER)
    wren = pf.named(game, "Wren")
    holding(game, wren, "missile", identified=True)
    pf.attach(game, BLIND, wren)

    result = game.execute(UseItem(character_id=wren, item_id=SCROLL))

    assert [rejection.code for rejection in result.rejections] == ["items.scroll.reader_blind"]


class BlindsTheReader:
    """A test policy: the group holds, and when the monsters' turn comes the reader goes blind."""

    def __init__(self, reader_id: str) -> None:
        self.reader_id = reader_id

    def choose(self, session, group, stream):
        if not any(effect.definition.kind == "blinded" for effect in session.ledger.active_on(self.reader_id)):
            pf.attach(session, BLIND, self.reader_id)
        return [MonsterAction(monster_id=monster_id, kind="hold") for monster_id in group.monster_ids]


@pytest.mark.parametrize("scroll", ["fire_ball_web", "ward", "map"])
def test_a_reader_who_goes_blind_before_an_unidentified_read_comes_up_never_reads_it(scroll):
    for seed in range(40):
        game = pf.battle(ROSTER, count=2, distance=20, light=True, first_seed=seed)
        wren = pf.named(game, "Wren")
        holding(game, wren, scroll, identified=False)
        before = game.member(wren).inventory.magic_item(SCROLL).model_dump(mode="json")
        game.action_policies[game.encounter.groups[0].id] = BlindsTheReader(wren)
        result = game.execute(
            ResolveBattleRound(
                declarations=tuple(
                    BattleDeclaration(character_id=member.id, action="use_item", item_id=SCROLL)
                    if member.id == wren
                    else BattleDeclaration(character_id=member.id, action="hold")
                    for member in game.party.living_members()
                )
            )
        )
        assert result.accepted, result.rejections
        if any(event.code == "items.scroll.fizzled" for event in result.events):
            break
    else:
        pytest.fail("no seed let the monsters act first")

    assert reads(result, wren) == ["items.scroll.fizzled"]
    fizzled = next(event for event in result.events if event.code == "items.scroll.fizzled")
    assert fizzled.reason == "items.scroll.reader_blind"
    assert game.member(wren).inventory.magic_item(SCROLL).model_dump(mode="json") == before

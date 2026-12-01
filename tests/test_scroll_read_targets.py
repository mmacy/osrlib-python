"""A read of an unidentified scroll gives the same answer at every creature, whatever kind of scroll it is.

A battle's `use_item` declaration that reads a scroll the party hasn't identified is judged by what the players know
(see `test_unidentified_scroll_reads.py`). It may name a fallen creature, because some spells can be aimed at a body,
and a creature of a group the members can't see, whether or not that creature is invisible (#602). In the first fix of
#394 the read of a cursed scroll, a protection scroll, or a treasure map then checked those targets again by the
rules outside a battle, refused them, and the battle dropped the refusal: the read did nothing and reported nothing,
where a spell scroll gave an outcome. The players learned the scroll's kind, and which creature of a group they
couldn't see was invisible.

The tests read every kind of unidentified scroll at a living creature the party sees, at a fallen one, and at an
invisible and a visible creature of a group the members can't see, in a battle and in an encounter before one, and
compare what the players get.
"""

import pytest

import positions_fixtures as pf
from osrlib.core.effects import Condition, EffectDefinition, kill
from osrlib.core.items import MagicItemInstance
from osrlib.crawl.battle import MonsterAction
from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound, UseItem
from osrlib.crawl.events import ItemUsedEvent
from pair_worlds import run_pair
from test_unidentified_scroll_reads import SCROLL, SCROLLS, holding

ROSTER = (pf.HILD, pf.WREN, pf.TAM)
INVISIBLE = EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE, permanent=True)
MARKER = EffectDefinition(kind="marker", permanent=True)
"""An effect with no condition, attached in the world without invisibility so both worlds allocate the same ids."""

CASES = {
    "seen": (20, None),
    "fallen": (20, "fallen"),
    "unseen invisible": (50, INVISIBLE),
    "unseen visible": (50, MARKER),
}
"""Where the goblin the read names stands, and what has happened to it. The party's torch lights 30', so the
members can't see a group 50' away."""


def world(scroll: str, reader: str, case: str, *, engage: bool = True):
    """Three goblins held still, the first of them as `case` says, and `reader` holding `scroll`."""
    distance, change = CASES[case]
    game = pf.battle(ROSTER, count=3, distance=distance, light=True, first_seed=0, engage=engage)
    pf.hold_monsters(game)
    goblin = game.encounter.groups[0].monster_ids[0]
    if change == "fallen":
        kill(game.combatant(goblin))
    elif change is not None:
        pf.attach(game, change, goblin)
    holding(game, pf.named(game, reader), scroll)
    return game


def read_in_battle(game, reader: str) -> BattleDeclaration:
    group = game.encounter.groups[0]
    return BattleDeclaration(
        character_id=pf.named(game, reader),
        action="use_item",
        item_id=SCROLL,
        target_group_id=group.id,
        targets=(group.monster_ids[0],),
    )


def battle_round(game, reader: str):
    declared = read_in_battle(game, reader)
    return game.execute(
        ResolveBattleRound(
            declarations=tuple(
                declared
                if member.id == declared.character_id
                else BattleDeclaration(character_id=member.id, action="hold")
                for member in game.party.living_members()
            )
        )
    )


def reads(result, member_id: str) -> list[str]:
    """The codes of the reader's `ItemUsedEvent`s and fizzles in a result."""
    return [
        event.code
        for event in result.events
        if (isinstance(event, ItemUsedEvent) and event.character_id == member_id)
        or (event.code == "items.scroll.fizzled" and event.actor_id == member_id)
    ]


@pytest.mark.parametrize("case", list(CASES))
@pytest.mark.parametrize("reader", ["Wren", "Hild"])
def test_every_kind_of_scroll_read_in_a_battle_gives_an_outcome(case, reader):
    """Each read is accepted and reports the read's outcome: none is dropped, and none fizzles."""
    found = {}
    for scroll in SCROLLS:
        game = world(scroll, reader, case)
        result = battle_round(game, reader)
        assert result.accepted, (scroll, result.rejections)
        found[scroll] = reads(result, pf.named(game, reader))

    assert all(len(codes) == 1 and codes[0] != "items.scroll.fizzled" for codes in found.values()), found


def one_read_then_holds(reader: str):
    """The read in the first round and a hold in the second. A loaded session lets the goblins move, so the two
    worlds are saved and loaded only after the second round."""

    def choose(game, rnd):
        if game.battle is None or game.battle.round > 1:
            return None
        if game.battle.round == 0:
            return ResolveBattleRound(
                declarations=tuple(
                    read_in_battle(game, reader)
                    if member.id == pf.named(game, reader)
                    else BattleDeclaration(character_id=member.id, action="hold")
                    for member in game.party.living_members()
                )
            )
        return ResolveBattleRound(
            declarations=tuple(
                BattleDeclaration(character_id=member.id, action="hold") for member in game.party.living_members()
            )
        )

    return choose


@pytest.mark.parametrize("scroll", list(SCROLLS))
@pytest.mark.parametrize("reader", ["Wren", "Hild"])
def test_a_battle_read_never_tells_which_creature_of_an_unseen_group_is_invisible(scroll, reader):
    run = run_pair(
        lambda: world(scroll, reader, "unseen invisible"),
        lambda: world(scroll, reader, "unseen visible"),
        one_read_then_holds(reader),
        steps=2,
        seed=0,
        reload_every=2,
    )

    assert run.accepted == len(run.commands) >= 1, run.commands
    assert [str(difference) for difference in run.differences] == []


@pytest.mark.parametrize("reader", ["Wren", "Hild"])
def test_outside_a_battle_every_kind_of_scroll_gets_the_same_answer_at_each_creature(reader):
    """In an encounter, before a battle, the view shows every group's conditions, so the read is refused at an
    invisible goblin, and at a fallen one, whatever the scroll is. A read at a living goblin is accepted."""
    answers = {}
    for scroll in SCROLLS:
        for case in CASES:
            game = world(scroll, reader, case, engage=False)
            goblin = game.encounter.groups[0].monster_ids[0]
            result = game.execute(UseItem(character_id=pf.named(game, reader), item_id=SCROLL, targets=(goblin,)))
            answers[scroll, case] = (
                result.accepted,
                [rejection.model_dump(mode="json") for rejection in result.rejections],
                len(reads(result, pf.named(game, reader))),
            )

    goblin = "monster-0001"
    expected = {
        "seen": (True, [], 1),
        "fallen": (False, [{"code": "magic.cast.unknown_target", "params": {"target": goblin}}], 0),
        "unseen invisible": (False, [{"code": "magic.cast.invisible_target", "params": {"target": goblin}}], 0),
        "unseen visible": (True, [], 1),
    }
    assert answers == {(scroll, case): expected[case] for scroll in SCROLLS for case in CASES}


class PutsOutTheLight:
    """A test policy: the group holds, and when the monsters' turn comes the party's lights go out."""

    def choose(self, session, group, stream):
        for member in session.party.members:
            for effect in session.ledger.active_on(member.id, "light"):
                session.ledger.release(effect.effect_id, session.registry())
        return [MonsterAction(monster_id=monster_id, kind="hold") for monster_id in group.monster_ids]


@pytest.mark.parametrize("template_id", ["cursed_scroll", "scroll_of_protection_from_undead", "treasure_map_i"])
def test_an_identified_scroll_without_spells_that_loses_its_light_fizzles(template_id):
    """The read is judged again when it comes up. In 2.18.0 the refusal was dropped, and the round reported nothing."""
    for seed in range(40):
        game = pf.battle(ROSTER, count=2, distance=20, light=True, first_seed=seed)
        wren = pf.named(game, "Wren")
        game.member(wren).inventory.items.append(
            MagicItemInstance(instance_id=SCROLL, template_id=template_id, identified=True)
        )
        before = game.member(wren).inventory.magic_item(SCROLL).model_dump(mode="json")
        game.action_policies[game.encounter.groups[0].id] = PutsOutTheLight()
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
        assert reads(result, wren) != [], "the party acted first, and the read happened"
    else:
        pytest.fail("no seed let the monsters act first")

    fizzled = [event for event in result.events if event.code == "items.scroll.fizzled"]
    assert [(event.actor_id, event.reason) for event in fizzled] == [(wren, "exploration.action.requires_light")]
    assert reads(result, wren) == ["items.scroll.fizzled"]
    assert game.member(wren).inventory.magic_item(SCROLL).model_dump(mode="json") == before

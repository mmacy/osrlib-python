"""A read of an unidentified scroll is refused only for what the players know (#394, #452).

The player view names an unidentified scroll "scroll" and lists none of its spells. In 2.18.0 `UseItem` and a battle's
`use_item` declaration refused a read at no cost with answers that depended on what the scroll held: a spell that
wasn't on it (`items.scroll.no_such_spell`), a mode or a target count its spell didn't take, a spell no class casts,
and a reader of the wrong class (`items.scroll.wrong_caster`) where a cursed or a protection scroll was read. A player
could learn a scroll's kind, its list, and its spells by trying guesses for free.

Now a read of an unidentified scroll is refused only for the reader's sight and light, the reader's ability to act,
and targets that name nothing, and every other read is accepted and takes the read's round. A spell scroll that the
reader's class can't use reports `items.scroll.unusable` and stays unidentified. A read the cast can't accept
reports `items.scroll.misread`, casts nothing, spends nothing, and identifies the scroll.

The tests hold scrolls of every kind and list against each other: for every reader and every command, the refusals
are the same whatever the scroll holds.
"""

import itertools

import pytest

import positions_fixtures as pf
from osrlib.core.events import Visibility
from osrlib.core.items import MagicItemInstance
from osrlib.crawl.battle import BattleCandidate, preview_battle_round
from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound, UseItem
from osrlib.crawl.events import ItemUsedEvent
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game
from pair_worlds import player_view

SCROLL = "magic-item-9001"

SCROLLS = {
    "sleep": ("spell_scroll_1", {"spell_list": "magic_user", "spells": ("sleep",)}),
    "missile": ("spell_scroll_1", {"spell_list": "magic_user", "spells": ("magic_missile",)}),
    "fire_ball_web": ("spell_scroll_2", {"spell_list": "magic_user", "spells": ("fire_ball", "web")}),
    "cure": ("spell_scroll_1", {"spell_list": "cleric", "spells": ("cure_light_wounds",)}),
    "cursed": ("cursed_scroll", {}),
    "ward": ("scroll_of_protection_from_undead", {}),
    "map": ("treasure_map_i", {}),
}
"""Scrolls of every kind, and spell scrolls of both lists and different spells."""

ROSTER = (pf.HILD, pf.WREN, pf.TAM, pf.NIM, pf.AELIN)
LEVELS = {"Nim": 10}
"""A 10th-level thief reads arcane scrolls."""

GUESSES = tuple(
    itertools.product(
        (None, "sleep", "fire_ball", "cure_light_wounds", "no_such_spell"),
        (None, "no_such_mode"),
        ("none", "self", "nobody", "two"),
    )
)
"""Every guess a reader makes: a spell id, a mode, and a choice of targets."""


def holding(game, member_id: str, scroll: str, instance_id: str = SCROLL):
    template_id, state = SCROLLS[scroll]
    game.member(member_id).inventory.items.append(
        MagicItemInstance(instance_id=instance_id, template_id=template_id, state=state)
    )
    return game


def targets(game, member_id: str, choice: str) -> tuple[str, ...]:
    other = next(member.id for member in game.party.members if member.id != member_id)
    return {"none": (), "self": (member_id,), "nobody": ("nobody",), "two": (member_id, other)}[choice]


def refusals(answer) -> list[dict]:
    return [rejection.model_dump(mode="json") for rejection in answer.rejections]


def answers_outside(scroll: str, reader: str) -> list[tuple]:
    """Every guess's acceptance and refusals, and the round it took, for `reader` holding `scroll`."""
    base = pf.session(1, ROSTER, levels=LEVELS, light=True)
    member_id = pf.named(base, reader)
    snapshot = save_game(holding(base, member_id, scroll))
    game = load_game(snapshot)
    found = []
    for spell_id, mode, choice in GUESSES:
        before = game.clock.rounds
        answer = game.execute(
            UseItem(
                character_id=member_id,
                item_id=SCROLL,
                spell_id=spell_id,
                mode=mode,
                targets=targets(game, member_id, choice),
            )
        )
        found.append((spell_id, mode, choice, answer.accepted, refusals(answer), game.clock.rounds - before))
        if answer.accepted:
            game = load_game(snapshot)
    return found


@pytest.mark.parametrize("reader", [name for name, _ in ROSTER])
def test_no_refusal_outside_a_battle_depends_on_what_the_scroll_holds(reader):
    answers = {scroll: answers_outside(scroll, reader) for scroll in SCROLLS}

    first = answers["sleep"]
    assert any(answer[3] for answer in first), "precondition: some reads were accepted"
    for scroll, found in answers.items():
        assert [answer[3:] for answer in found] == [answer[3:] for answer in first], scroll


def battle_answers(scroll: str, reader: str) -> list[tuple]:
    """Every guess's refusals and candidate judgements as a battle's `use_item`, for `reader` holding `scroll`."""
    base = pf.battle(ROSTER, levels=LEVELS, light=True, count=2, distance=20)
    pf.hold_monsters(base)
    member_id = pf.named(base, reader)
    snapshot = save_game(holding(base, member_id, scroll))
    game = load_game(snapshot)
    pf.hold_monsters(game)
    creatures = tuple(game.encounter.groups[0].monster_ids)
    found = []
    for spell_id, mode, choice in GUESSES:
        declared = BattleDeclaration(
            character_id=member_id,
            action="use_item",
            item_id=SCROLL,
            spell_id=spell_id,
            spell_mode=mode,
            targets=targets(game, member_id, choice),
        )
        candidates = preview_battle_round(
            game,
            [],
            [
                BattleCandidate(
                    declaration=declared.model_copy(update={"targets": ()}),
                    target_field="targets",
                    target_ids=(*creatures, *(member.id for member in game.party.members)),
                )
            ],
        )
        answer = game.execute(
            ResolveBattleRound(
                declarations=tuple(
                    declared if member.id == member_id else BattleDeclaration(character_id=member.id, action="hold")
                    for member in game.party.living_members()
                )
            )
        )
        found.append(
            (
                spell_id,
                mode,
                choice,
                answer.accepted,
                refusals(answer),
                [judgement.model_dump(mode="json") for judgement in candidates.candidates],
            )
        )
        if answer.accepted:
            game = load_game(snapshot)
            pf.hold_monsters(game)
    return found


@pytest.mark.parametrize("reader", ["Hild", "Wren", "Tam", "Nim"])
def test_no_refusal_or_candidate_in_a_battle_depends_on_what_the_scroll_holds(reader):
    answers = {scroll: battle_answers(scroll, reader) for scroll in SCROLLS}

    first = answers["sleep"]
    assert any(answer[3] for answer in first), "precondition: some reads were accepted"
    for scroll, found in answers.items():
        assert [answer[3:] for answer in found] == [answer[3:] for answer in first], scroll


def test_the_view_shows_the_same_scroll_whatever_it_holds():
    views = []
    for scroll in SCROLLS:
        game = pf.session(1, ROSTER, levels=LEVELS, light=True)
        views.append(player_view(holding(game, pf.named(game, "Wren"), scroll)))

    assert all(view == views[0] for view in views)


def read(scroll: str, reader: str, **fields):
    game = pf.session(1, ROSTER, levels=LEVELS, light=True)
    member_id = pf.named(game, reader)
    holding(game, member_id, scroll)
    before = save_game(game)["payload"]["run"]["rng_streams"]
    result = game.execute(UseItem(character_id=member_id, item_id=SCROLL, **fields))
    assert result.accepted, result.rejections
    return game, member_id, result, before


def entry(game, member_id):
    view = game.view(Visibility.PLAYER)
    member = next(member for member in view.party if member.id == member_id)
    return next(item for item in member.inventory["items"] if item.get("instance_id") == SCROLL)


def test_a_misread_identifies_the_scroll_and_spends_nothing():
    """Wren names *sleep* on a scroll of *fire ball* and *web*: nothing is cast, and she learns what's on it."""
    game, wren, result, before = read("fire_ball_web", "Wren", spell_id="sleep")

    (used,) = [event for event in result.events if isinstance(event, ItemUsedEvent)]
    assert used.code == "items.scroll.misread"
    assert "items.item.identified" in [event.code for event in result.events]
    assert (entry(game, wren)["identified"], entry(game, wren)["spells"]) == (True, ["fire_ball", "web"])
    assert save_game(game)["payload"]["run"]["rng_streams"] == before, "a misread draws nothing"
    assert format_message(used) == (
        f"{wren} reads the spell scroll with 2 spells and learns what it holds, but casts nothing from it."
    )


def test_an_unusable_read_leaves_the_scroll_masked():
    """Hild, a fighter, looks at an arcane scroll: the OSE SRD's arcane scrolls "are written in magical script that
    can only be read by magic", so she learns that it's a spell scroll she can't use, and no more."""
    game, hild, result, before = read("fire_ball_web", "Hild", spell_id="fire_ball")

    (used,) = [event for event in result.events if isinstance(event, ItemUsedEvent)]
    assert used.code == "items.scroll.unusable"
    assert entry(game, hild) == {
        "instance_type": "magic_item",
        "instance_id": SCROLL,
        "display": "a scroll",
        "quantity": 1,
        "identified": False,
    }
    assert game.view(Visibility.PLAYER).item_names[SCROLL] == "scroll"
    assert format_message(used) == f"{hild} looks over the scroll, but its script is of a kind they can't use."
    assert save_game(game)["payload"]["run"]["rng_streams"] == before


def test_a_read_that_names_the_right_spell_casts_it():
    """A read that names a spell on the scroll, with targets the spell takes, casts it as before."""
    game, wren, result, _ = read("missile", "Wren", spell_id="magic_missile", targets=("character-0001",))

    assert [event.code for event in result.events if isinstance(event, ItemUsedEvent)] == ["items.scroll.read"]
    assert "magic.cast.cast" in [event.code for event in result.events]


def test_an_identified_scroll_keeps_its_free_refusals():
    """Once the view lists a scroll's spells, a guess it can't take is refused for free, as before."""
    game, wren, _, _ = read("fire_ball_web", "Wren", spell_id="sleep")

    again = game.execute(UseItem(character_id=wren, item_id=SCROLL, spell_id="sleep"))
    assert [rejection.code for rejection in again.rejections] == ["items.scroll.no_such_spell"]


def test_a_read_in_the_dark_is_refused_whatever_the_scroll_holds():
    for scroll in SCROLLS:
        game = pf.session(1, ROSTER)
        wren = pf.named(game, "Wren")
        holding(game, wren, scroll)
        refused = game.execute(UseItem(character_id=wren, item_id=SCROLL))
        assert [rejection.code for rejection in refused.rejections] == ["exploration.action.requires_light"], scroll


@pytest.mark.parametrize("scroll", ["fire_ball_web", "cursed", "map"])
def test_a_read_whose_group_left_the_battle_fizzles_and_spends_nothing(scroll):
    """The magic-user aims a scroll at a goblin group that runs out of the battle first. The read never happens."""
    from test_weapon_default_and_device_recheck import MAGIC_USER, SCAN_SEEDS, declarations, monsters_first, wand_battle

    for seed in SCAN_SEEDS:
        session, fleeing, wand, _ = wand_battle(seed)
        session.member(MAGIC_USER).inventory.items.remove(wand)  # the wand has the scroll's instance id
        holding(session, MAGIC_USER, scroll)
        before = session.member(MAGIC_USER).inventory.magic_item(SCROLL).model_dump(mode="json")
        read = BattleDeclaration(
            character_id=MAGIC_USER, action="use_item", item_id=SCROLL, spell_id="fire_ball", target_group_id=fleeing.id
        )
        result = session.execute(ResolveBattleRound(declarations=declarations(session, read)))
        assert result.accepted, result.rejections
        if monsters_first(result, fleeing.id):
            break
    else:
        pytest.fail("no seed let the monsters act first")

    fizzled = [event for event in result.events if event.code == "items.scroll.fizzled"]
    assert [(event.actor_id, event.item_id, event.reason) for event in fizzled] == [
        (MAGIC_USER, SCROLL, "battle.declaration.unknown_group")
    ]
    assert session.member(MAGIC_USER).inventory.magic_item(SCROLL).model_dump(mode="json") == before
    assert not [event for event in result.events if event.event_type in ("spell_disrupted", "item_used")]
    assert format_message(fizzled[0]) == f"{MAGIC_USER} can't read the scroll, and it's unchanged."


HELD = {"Hild": SCROLL, "Tam": "magic-item-9002"}


def guess(game, rnd):
    """A read by the fighter or the cleric of the scroll they hold, with a random guess."""
    name = rnd.choice(("Hild", "Tam"))
    member_id = pf.named(game, name)
    spell_id, mode, choice = rnd.choice(GUESSES)
    return UseItem(
        character_id=member_id,
        item_id=HELD[name],
        spell_id=spell_id,
        mode=mode,
        targets=targets(game, member_id, choice),
    )


def readers_holding(scroll: str):
    """Hild and Tam each hold `scroll`. Neither class can use an arcane scroll, so reading never identifies it."""

    def build():
        game = pf.session(1, ROSTER, levels=LEVELS, light=True)
        for name, instance_id in HELD.items():
            holding(game, pf.named(game, name), scroll, instance_id)
        return game

    return build


@pytest.mark.parametrize("seed", range(6))
def test_reads_a_reader_cant_use_never_tell_two_arcane_scrolls_apart(seed):
    from pair_worlds import run_pair

    run = run_pair(readers_holding("fire_ball_web"), readers_holding("sleep"), guess, steps=25, seed=seed)

    assert run.accepted, "precondition: some reads were accepted"
    assert [str(difference) for difference in run.differences] == []

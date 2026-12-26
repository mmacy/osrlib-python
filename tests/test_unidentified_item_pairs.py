"""A scroll and a ring the party hasn't identified follow one rule, and only an attack or a cast ends invisibility.

A command of an item the party hasn't identified is accepted or refused only on what the player view shows, costs
the round or the member's action, and ends in an event. The first tests play two worlds in which the same members
carry an unidentified scroll and an unidentified ring, and the worlds differ in one of the two items. The readers
are a fighter and a cleric, whose classes can't use an arcane scroll, so no read identifies it, and the rings have
no power a command sets off. The players see the same thing in both worlds.

The last tests hold the rule for invisibility. The OSE SRD's Invisibility page says "If the subject attacks or casts
a spell, the invisibility is broken". A battle's item use ends the member's invisibility when it puts a power of the
item to work, whether the session resolves the power or leaves it to the referee, and a use where nothing happens
leaves it.
"""

import random

import pytest

import positions_fixtures as pf
from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.items import MagicItemInstance
from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound, UseItem
from pair_worlds import run_pair

ROSTER = (pf.HILD, pf.WREN, pf.TAM)
SCROLL = "magic-item-9001"
RING = "magic-item-9002"
CARRIED = {"Hild": (SCROLL, RING), "Tam": ("magic-item-9003", "magic-item-9004")}
"""The ids of the scroll and the ring that each of the two readers carries."""
ARCANE = {
    "sleep": {"spell_list": "magic_user", "spells": ("sleep",)},
    "fire_ball_web": {"spell_list": "magic_user", "spells": ("fire_ball", "web")},
}
TARGETS = ((), ("nobody",))


def carrying(scroll: str, ring: str, *, in_battle: bool):
    """Hild and Tam each carry the arcane scroll `scroll` and the ring `ring`, unidentified."""

    def build():
        if in_battle:
            game = pf.battle(ROSTER, count=2, distance=20, light=True, first_seed=0)
            pf.hold_monsters(game)
        else:
            game = pf.session(1, ROSTER, light=True)
        for name, (scroll_id, ring_id) in CARRIED.items():
            member = game.member(pf.named(game, name))
            member.inventory.items.append(
                MagicItemInstance(instance_id=scroll_id, template_id="spell_scroll_2", state=ARCANE[scroll])
            )
            member.inventory.items.append(MagicItemInstance(instance_id=ring_id, template_id=ring))
        return game

    return build


def use_outside(game, rnd: random.Random):
    name = rnd.choice(("Hild", "Tam"))
    return UseItem(
        character_id=pf.named(game, name),
        item_id=rnd.choice(CARRIED[name]),
        spell_id=rnd.choice((None, "sleep", "fire_ball")),
        targets=rnd.choice(TARGETS),
    )


def use_in_battle(game, rnd: random.Random):
    if game.battle is None:
        return None
    name = rnd.choice(("Hild", "Tam"))
    user = pf.named(game, name)
    declared = BattleDeclaration(
        character_id=user,
        action="use_item",
        item_id=rnd.choice(CARRIED[name]),
        spell_id=rnd.choice((None, "sleep", "fire_ball")),
        targets=rnd.choice(TARGETS),
    )
    return ResolveBattleRound(
        declarations=tuple(
            declared if member.id == user else BattleDeclaration(character_id=member.id, action="hold")
            for member in game.party.living_members()
        )
    )


WORLDS = {
    "the scroll": (("sleep", "ring_of_protection"), ("fire_ball_web", "ring_of_protection")),
    "the ring": (("sleep", "ring_of_protection"), ("sleep", "ring_of_fire_resistance")),
}


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("differs", list(WORLDS))
def test_commands_of_an_unidentified_scroll_and_ring_never_tell_two_worlds_apart(differs, seed):
    (scroll_a, ring_a), (scroll_b, ring_b) = WORLDS[differs]
    run = run_pair(
        carrying(scroll_a, ring_a, in_battle=False),
        carrying(scroll_b, ring_b, in_battle=False),
        use_outside,
        steps=20,
        seed=seed,
    )

    assert run.accepted, "precondition: some commands were accepted"
    assert [str(difference) for difference in run.differences] == []


@pytest.mark.parametrize("differs", list(WORLDS))
def test_battle_uses_of_an_unidentified_scroll_and_ring_never_tell_two_worlds_apart(differs):
    """The goblins hold, and the worlds are saved and loaded only after the last round, which lets them move."""
    (scroll_a, ring_a), (scroll_b, ring_b) = WORLDS[differs]
    for seed in range(3):
        run = run_pair(
            carrying(scroll_a, ring_a, in_battle=True),
            carrying(scroll_b, ring_b, in_battle=True),
            use_in_battle,
            steps=4,
            seed=seed,
            reload_every=4,
        )
        assert run.accepted, "precondition: some rounds were accepted"
        assert [str(difference) for difference in run.differences] == []


INVISIBLE = EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE, permanent=True)

USES = {
    "unidentified map": ("treasure_map_i", {}, False, False),
    "identified map": ("treasure_map_i", {}, True, False),
    "scroll of protection from magic": ("scroll_of_protection_from_magic", {}, False, True),
    "cursed scroll": ("cursed_scroll", {}, False, False),
    "scroll of protection from undead": ("scroll_of_protection_from_undead", {}, False, True),
    "spell scroll cast": ("spell_scroll_1", {"spell_list": "magic_user", "spells": ("magic_missile",)}, True, True),
    "spell scroll misread": ("spell_scroll_1", {"spell_list": "magic_user", "spells": ("web",)}, False, False),
    "ring": ("ring_of_protection", {}, False, False),
    "wand left to the referee": ("wand_of_enemy_detection", {}, True, True),
    "staff used for its other powers": ("staff_of_power", {}, True, True),
}
"""Each use: the template, its state, whether the party has identified it, and whether it ends invisibility."""


@pytest.mark.parametrize("use", list(USES))
def test_a_battle_use_ends_invisibility_only_for_an_attack_or_a_cast(use):
    template_id, state, identified, ends = USES[use]
    game = pf.battle(ROSTER, count=2, distance=20, light=True, first_seed=0)
    pf.hold_monsters(game)
    wren = pf.named(game, "Wren")
    item = MagicItemInstance(instance_id=SCROLL, template_id=template_id, state=state, identified=identified)
    if template_id.startswith(("wand", "staff")):
        item = item.model_copy(update={"charges_remaining": 5})
    game.member(wren).inventory.items.append(item)
    pf.attach(game, INVISIBLE, wren)
    group = game.encounter.groups[0]
    targets = (group.monster_ids[0],) if template_id == "spell_scroll_1" else ()

    result = game.execute(
        ResolveBattleRound(
            declarations=tuple(
                BattleDeclaration(
                    character_id=wren,
                    action="use_item",
                    item_id=SCROLL,
                    spell_id="sleep" if use == "spell scroll misread" else None,
                    # A staff of power used with no group is one of its other powers, which the referee rules on.
                    target_group_id=None if template_id.startswith("staff") else group.id,
                    targets=targets,
                )
                if member.id == wren
                else BattleDeclaration(character_id=member.id, action="hold")
                for member in game.party.living_members()
            )
        )
    )

    assert result.accepted, result.rejections
    assert any(getattr(event, "character_id", None) == wren for event in result.events), "the use ends in an event"
    assert has_condition(game.member(wren), Condition.INVISIBLE) is not ends


CONDITIONS = {
    "confused": (EffectDefinition(kind="confusion", condition=Condition.CONFUSED, permanent=True), False),
    "frightened": (EffectDefinition(kind="cause_fear", condition=Condition.AFRAID, permanent=True), True),
}
"""A condition that keeps a member from being told to act, and whether its test needs an encounter open: a
confused member is refused outside a battle, and a frightened one while an encounter is open."""
KINDS = {
    "sleep": ("spell_scroll_1", {"spell_list": "magic_user", "spells": ("sleep",)}),
    "map": ("treasure_map_i", {}),
}


def reader_who_cant_act(condition: str, kind: str):
    """Wren, whom `condition` keeps from acting, carries an unidentified scroll of `kind` and a ring."""
    effect, in_encounter = CONDITIONS[condition]

    def build():
        if in_encounter:
            game = pf.battle(ROSTER, count=2, distance=20, light=True, first_seed=0, engage=False)
        else:
            game = pf.session(1, ROSTER, light=True)
        wren = game.member(pf.named(game, "Wren"))
        template_id, state = KINDS[kind]
        wren.inventory.items.append(MagicItemInstance(instance_id=SCROLL, template_id=template_id, state=state))
        wren.inventory.items.append(MagicItemInstance(instance_id=RING, template_id="ring_of_protection"))
        pf.attach(game, effect, wren.id)
        return game

    return build


def wren_uses(game, rnd: random.Random):
    return UseItem(
        character_id=pf.named(game, "Wren"),
        item_id=rnd.choice((SCROLL, RING)),
        spell_id=rnd.choice((None, "sleep", "fire_ball")),
        targets=rnd.choice(TARGETS),
    )


@pytest.mark.parametrize("condition", list(CONDITIONS))
def test_a_reader_who_cant_act_is_refused_the_same_for_every_scroll(condition):
    """The member's condition is checked before anything about the item, so every kind of scroll gets one refusal."""
    run = run_pair(
        reader_who_cant_act(condition, "sleep"), reader_who_cant_act(condition, "map"), wren_uses, steps=10, seed=0
    )

    assert run.accepted == 0
    assert [str(difference) for difference in run.differences] == []
    game = reader_who_cant_act(condition, "sleep")()
    refused = game.execute(UseItem(character_id=pf.named(game, "Wren"), item_id=SCROLL))
    expected = "session.command.member_confused" if condition == "confused" else "session.command.member_afraid"
    assert [rejection.code for rejection in refused.rejections] == [expected]

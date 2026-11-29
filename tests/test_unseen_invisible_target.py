"""A creature of a group that no member can see is targeted the same whether or not it's invisible (#602).

The player view shows no conditions for a group no member can see (#594), and the session accepts an attack or a
spell at such a group. In 2.18.0 a declaration that named one of its creatures was refused with
`battle.declaration.invisible_target` when that creature was invisible, so a refusal, a candidate judgement, or the
creature a blow went to told the players which creature of the dark group was invisible. Now invisibility makes no
difference while no member sees the group, and it keeps a creature out once a member can see the group.

The tests play two worlds that differ only in whether one goblin of the dark group is invisible, with the same seed
and the same commands, and compare everything the players get.
"""

import random

import pytest

import positions_fixtures as pf
from osrlib.core.effects import Condition, EffectDefinition
from osrlib.core.events import Visibility
from osrlib.crawl.battle import BattleCandidate, preview_battle_round
from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound
from pair_worlds import run_pair

INVISIBLE = EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE, permanent=True)
MARKER = EffectDefinition(kind="marker", permanent=True)
"""An effect with no condition, attached in the world without invisibility so both worlds allocate the same ids."""

ROSTER = (pf.HILD, pf.OSRIC, pf.WREN)
SPELLS = {"Wren": ("magic_missile", "sleep", "magic_missile", "sleep")}


def world(*, invisible: bool, first_seed: int = 0, light: bool = False, distance: int = 20, which: int = 0):
    """Three goblins 20' away in the dark, held still, with goblin `which` invisible when `invisible` is set."""
    game = pf.battle(ROSTER, spells=SPELLS, count=3, distance=distance, light=light, first_seed=first_seed)
    pf.hold_monsters(game)
    pf.attach(game, INVISIBLE if invisible else MARKER, game.encounter.groups[0].monster_ids[which])
    return game


def _view(game):
    return game.view(Visibility.PLAYER)


def candidates(game):
    """Every candidate judgement a battle screen could ask for, at every creature and group the view lists."""
    view = _view(game)
    if view.encounter is None or not view.encounter.in_battle:
        return None
    creatures = tuple(member.id for group in view.encounter.groups for member in group.members)
    groups = tuple(group.id for group in view.encounter.groups)
    asked = []
    for member_id in view.encounter.declarers:
        asked.append(
            BattleCandidate(
                declaration=BattleDeclaration(character_id=member_id, action="attack", target_group_id=groups[0]),
                target_field="targets",
                target_ids=creatures,
            )
        )
        for spell_id, mode in (("magic_missile", "missiles"), ("sleep", "single")):
            asked.append(
                BattleCandidate(
                    declaration=BattleDeclaration(
                        character_id=member_id, action="cast", spell_id=spell_id, spell_mode=mode
                    ),
                    target_field="targets",
                    target_ids=creatures,
                )
            )
    preview = preview_battle_round(game, [], asked)
    return [judgement.model_dump(mode="json") for judgement in preview.candidates]


def choose(game, rnd: random.Random):
    """A round in which the fighters attack a goblin or the group and the magic-user casts at a goblin or holds.

    The corridor is two wide, so only the fighters can close.
    """
    view = _view(game)
    if view.encounter is None or not view.encounter.in_battle:
        return None
    group = view.encounter.groups[0]
    creatures = [member.id for member in group.members]
    memorized = {member.id: [spell["spell_id"] for spell in member.memorized_spells] for member in view.party}
    declarations = []
    for member_id in view.encounter.declarers:
        roll = rnd.random()
        if memorized.get(member_id) is not None and not any(
            member.id == member_id and member.class_id == "fighter" for member in view.party
        ):
            if roll < 0.5 and memorized[member_id]:
                roll = 0.0
            else:
                declarations.append(BattleDeclaration(character_id=member_id, action="hold"))
                continue
        if roll < 0.3 and memorized.get(member_id):
            spell_id = rnd.choice(memorized[member_id])
            mode = {"magic_missile": "missiles", "sleep": "single"}[spell_id]
            declarations.append(
                BattleDeclaration(
                    character_id=member_id,
                    action="cast",
                    spell_id=spell_id,
                    spell_mode=mode,
                    targets=(rnd.choice(creatures),),
                )
            )
        elif roll < 0.7:
            declarations.append(
                BattleDeclaration(
                    character_id=member_id,
                    action="attack",
                    target_group_id=group.id,
                    targets=(rnd.choice(creatures),),
                    move="close",
                )
            )
        else:
            declarations.append(
                BattleDeclaration(character_id=member_id, action="attack", target_group_id=group.id, move="close")
            )
    return ResolveBattleRound(declarations=tuple(declarations))


@pytest.mark.parametrize("seed", range(12))
def test_the_players_cannot_tell_which_creature_of_a_dark_group_is_invisible(seed):
    which = seed % 3
    run = run_pair(
        lambda: world(invisible=True, first_seed=seed, which=which),
        lambda: world(invisible=False, first_seed=seed, which=which),
        choose,
        steps=8,
        seed=seed,
        probe=candidates,
    )

    assert run.accepted, "precondition: some rounds were played"
    assert [str(difference) for difference in run.differences] == []


def test_a_named_invisible_goblin_in_the_dark_is_attacked():
    game = world(invisible=True)
    goblin = game.encounter.groups[0].monster_ids[0]
    assert _view(game).encounter.groups[0].seen_by == (), "precondition: nobody sees the goblins"
    hild = pf.named(game, "Hild")

    result = game.execute(
        ResolveBattleRound(
            declarations=tuple(
                BattleDeclaration(character_id=member.id, action="hold")
                if member.id != hild
                else BattleDeclaration(
                    character_id=hild, action="attack", target_group_id="group-0001", targets=(goblin,), move="close"
                )
                for member in game.party.members
            )
        )
    )

    assert result.accepted, [rejection.code for rejection in result.rejections]


def test_a_named_invisible_goblin_a_member_can_see_is_still_refused():
    """With a torch reaching the goblins, the view shows the invisible one, and naming it is refused as before."""
    game = world(invisible=True, light=True, distance=20)
    goblin = game.encounter.groups[0].monster_ids[0]
    assert _view(game).encounter.groups[0].visible_conditions == ("invisible",), "precondition: the torch shows it"
    hild = pf.named(game, "Hild")

    preview = preview_battle_round(
        game,
        [],
        [
            BattleCandidate(
                declaration=BattleDeclaration(
                    character_id=hild, action="attack", target_group_id="group-0001", move="close"
                ),
                target_field="targets",
                target_ids=(goblin,),
            )
        ],
    )

    assert [rejection.code for rejection in preview.candidates[0].rejections[goblin]] == [
        "battle.declaration.invisible_target"
    ]

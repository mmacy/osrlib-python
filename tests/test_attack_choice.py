"""Acceptance tests for choosing which monster a member's blow lands on (#498).

The SRD doesn't say which member of a group a blow lands on, and leaves it to the player who declares the attack. An
`attack` or a thrown flask can name one living monster of its group in `targets`. The blow then lands on that monster
when the member can see it and reach it: a melee blow reaches the group's front rank, and a missile reaches any member
of the group at the group's range. A declaration that names nobody strikes the group's first living, visible monster
of the reachable rank, as before. A named monster that died, left, turned invisible, or left the front rank by the
time the blow comes up makes the blow fizzle, as a declared cast at a target that died does. The encounter view says
which monsters the players can see are helpless. In 2.16.0 a living monster in `targets` was refused with the reason
`not_fallen`, and every blow went to the group's first monster, which a *sleep* had usually taken.

The corridor is 10' wide, so each group's front rank is its first two living monsters.
"""

import pytest

from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.events import DeclarationFizzledEvent, Visibility
from osrlib.crawl.battle import BattleCandidate, preview_battle_round
from osrlib.crawl.commands import GrantItem, SpawnMonsters
from positions_fixtures import (
    AELIN,
    HASTE,
    HILD,
    NIM,
    OSRIC,
    WREN,
    attach,
    attacks_by,
    battle,
    declare,
    group_id,
    hold_monsters,
    named,
    plan,
    play,
    refused,
    round_,
)
from test_sleep_on_sleepers import ADVENTURE

INVISIBLE = EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE, permanent=True)


def goblins(*, distance: int = 5, **battle_args):
    game = battle(roster=(HILD, OSRIC, AELIN), count=4, distance=distance, **battle_args)
    hold_monsters(game)
    return game, list(game.encounter.groups[0].monster_ids)


def at(game, name: str, monster_id: str, action: str = "attack", **fields):
    return declare(named(game, name), action, target_group_id=group_id(game), targets=(monster_id,), **fields)


class TestANamedMonster:
    def test_a_melee_blow_lands_on_the_named_monster_in_the_front_rank(self):
        game, (_, second, *_) = goblins()

        (blow,) = attacks_by(play(game, at(game, HILD[0], second)), named(game, HILD[0]))

        assert blow.defender_id == second

    def test_a_declaration_that_names_nobody_strikes_the_first_monster(self):
        game, (first, *_) = goblins()

        (blow,) = attacks_by(
            play(game, declare(named(game, HILD[0]), "attack", target_group_id=group_id(game))), named(game, HILD[0])
        )

        assert blow.defender_id == first

    def test_a_melee_blow_at_a_monster_behind_the_front_rank_is_refused(self):
        game, (_, _, third, _) = goblins()

        assert refused(game, at(game, HILD[0], third)) == [
            (
                "battle.declaration.unknown_target",
                {"character": named(game, HILD[0]), "target": third, "reason": "out_of_reach"},
            )
        ]

    def test_a_shot_reaches_a_monster_behind_the_front_rank(self):
        game, (*_, fourth) = goblins(distance=30)

        (shot,) = attacks_by(play(game, at(game, AELIN[0], fourth, weapon_id="short_bow")), named(game, AELIN[0]))

        assert shot.defender_id == fourth

    def test_an_invisible_monster_is_refused(self):
        game, (_, second, *_) = goblins()
        attach(game, INVISIBLE, second)

        assert refused(game, at(game, HILD[0], second)) == [
            (
                "battle.declaration.unknown_target",
                {"character": named(game, HILD[0]), "target": second, "reason": "invisible"},
            )
        ]

    def test_a_thrown_flask_lands_on_the_named_monster(self):
        game, (*_, fourth) = goblins(distance=20)
        hild = named(game, HILD[0])
        assert game.execute(GrantItem(character_id=hild, item_id="oil_flask", quantity=5)).accepted

        (throw,) = attacks_by(play(game, at(game, HILD[0], fourth, "use_item", item_id="oil_flask")), hild)

        assert throw.defender_id == fourth


class TestCandidateJudgements:
    def test_each_monster_is_judged_as_the_round_would_judge_it(self):
        game, monsters = goblins()
        hild = named(game, HILD[0])
        candidate = BattleCandidate(
            declaration=declare(hild, "attack", target_group_id=group_id(game), weapon_id="sword"),
            target_field="targets",
            target_ids=tuple(monsters),
        )

        (judged,) = preview_battle_round(game, plan(game), candidates=(candidate,)).candidates

        assert [judged.rejections[monster_id] == () for monster_id in monsters] == [True, True, False, False]
        for monster_id in monsters:
            fresh, _ = goblins(first_seed=game.master_seed)
            declaration = candidate.declaration_for(monster_id)
            if judged.rejections[monster_id]:
                assert [(rejection.code, dict(rejection.params)) for rejection in judged.rejections[monster_id]] == (
                    refused(fresh, declaration)
                )
            else:
                assert round_(fresh, declaration).accepted


class TestTheBlowComesUp:
    """The SRD's Combat page says "Other actions need not be declared", so a blow is bound to no monster."""

    def test_a_blow_at_a_monster_killed_earlier_in_the_round_strikes_the_first_monster(self):
        """Hild and Osric both name the second goblin, and Hild, first in marching order, kills it."""
        for first_seed in range(0, 80):
            game, (first, second, *_) = goblins(first_seed=first_seed)
            hild_attack = at(game, HILD[0], second)
            events = play(game, hild_attack, at(game, OSRIC[0], second))
            osric_blows = attacks_by(events, named(game, OSRIC[0]))
            if has_condition(game.combatant(second), Condition.DEAD) and osric_blows[0].defender_id != second:
                break
        else:
            pytest.fail("precondition: Hild's blow killed the goblin first")

        assert [blow.defender_id for blow in osric_blows] == [first]
        assert not [event for event in events if isinstance(event, DeclarationFizzledEvent)]

    def test_a_hasted_second_swing_goes_on_when_the_first_kills_the_named_monster(self):
        for first_seed in range(0, 80):
            game, (first, second, *_) = goblins(first_seed=first_seed)
            hild = named(game, HILD[0])
            attach(game, HASTE, hild)
            blows = attacks_by(play(game, at(game, HILD[0], second)), hild)
            if (
                len(blows) == 2
                and blows[0].defender_id == second
                and has_condition(game.combatant(second), Condition.DEAD)
            ):
                if blows[1].defender_id != second:
                    break
        else:
            pytest.fail("precondition: Hild's first swing killed the goblin")

        assert blows[1].defender_id == first

    def test_a_blow_whose_named_monster_and_group_are_all_gone_fizzles(self):
        """With no monster left to fall back on, the blow fizzles as an unnamed blow does."""
        for first_seed in range(0, 120):
            game = battle(roster=(HILD, OSRIC, AELIN), count=1, distance=5, first_seed=first_seed)
            assert game.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=120)).accepted
            hold_monsters(game)
            (goblin,) = game.encounter.groups[0].monster_ids
            events = play(game, at(game, HILD[0], goblin), at(game, OSRIC[0], goblin))
            if has_condition(game.combatant(goblin), Condition.DEAD) and not attacks_by(events, named(game, OSRIC[0])):
                break
        else:
            pytest.fail("precondition: Hild killed the only goblin first")

        (fizzle,) = [event for event in events if isinstance(event, DeclarationFizzledEvent)]
        assert (fizzle.code, fizzle.actor_id, fizzle.reason) == (
            "battle.melee.fizzled",
            named(game, OSRIC[0]),
            "battle.declaration.no_target",
        )


class TestTheBackStab:
    def test_a_back_stab_in_the_free_round_lands_on_the_named_monster(self):
        game = battle(roster=(NIM, HILD), count=4, distance=5, surprised=True)
        hold_monsters(game)
        second = game.encounter.groups[0].monster_ids[1]

        (stab,) = attacks_by(play(game, at(game, NIM[0], second, back_stab=True)), named(game, NIM[0]))

        assert (stab.defender_id, stab.back_stab) == (second, True)


class TestTheViewSaysWhoIsHelpless:
    def _slept(self, **battle_args):
        game = battle(
            roster=(HILD, WREN),
            template_id="brute",
            count=12,
            distance=20,
            spells={WREN[0]: ("sleep",)},
            adventure=ADVENTURE,
            **battle_args,
        )
        hold_monsters(game)
        play(
            game,
            declare(
                named(game, WREN[0]), "cast", spell_id="sleep", spell_mode="hd_budget", target_group_id=group_id(game)
            ),
        )
        sleepers = {
            monster_id
            for monster_id in game.encounter.groups[0].monster_ids
            if has_condition(game.combatant(monster_id), Condition.ASLEEP)
        }
        assert sleepers and len(sleepers) < 12, "precondition: the sleep took some of the brutes"
        return game, sleepers

    def _helpless(self, game) -> set[str]:
        (group,) = game.view(Visibility.PLAYER).encounter.groups
        return {member.id for member in group.members if member.helpless}

    def test_the_sleepers_are_helpless_when_the_party_can_see_them(self):
        game, sleepers = self._slept(light=True)

        assert self._helpless(game) == sleepers

    def test_an_invisible_sleeper_is_not_shown_helpless(self):
        game, sleepers = self._slept(light=True)
        hidden = sorted(sleepers)[0]
        attach(game, INVISIBLE, hidden)

        assert self._helpless(game) == sleepers - {hidden}

    def test_nobody_is_shown_helpless_in_a_group_the_party_cant_see(self):
        game, _ = self._slept()
        assert game.view(Visibility.PLAYER).encounter.groups[0].seen_by == (), (
            "precondition: the party carries no light"
        )

        assert self._helpless(game) == set()

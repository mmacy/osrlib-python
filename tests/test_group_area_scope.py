"""Acceptance tests for an area spell aimed at a monster group, which covers the creatures its page names (#583).

The OSE SRD's Bless page says "Allies within a 20’ square area who are not yet in melee gain a +1 bonus", and the
Protection from Evil 10' Radius page says it "wards the caster and all allies within 10’". Each built-in area usage has
an `area_scope` from its page. A usage whose scope is `allies` has nobody to help in a monster group, so the session
refuses a cast of it at a group with `battle.declaration.area_for_allies`, which tells a client to centre it on the
party. *Blight*, whose page names "enemies within a 20’ square area", reaches the group's monsters and no member. A
usage whose scope is `all`, such as *fire ball*, is unchanged. In 2.16.0 *bless* aimed at goblins in melee blessed the
goblins and the members fighting them.
"""

from osrlib.core.events import Visibility
from osrlib.core.items import MagicItemInstance
from osrlib.crawl.battle import BattleCandidate, preview_battle_round
from positions_fixtures import (
    HILD,
    OSRIC,
    TAM,
    WREN,
    battle,
    declare,
    group_id,
    hold_monsters,
    named,
    plan,
    play,
    refused,
)

FRONT = (TAM, HILD, OSRIC, WREN)
"""Tam leads, so the cleric stands in the front row, in melee when the goblins are 5' away."""


def cleric_battle(**battle_args):
    game = battle(
        roster=FRONT,
        distance=5,
        spells={TAM[0]: ("bless", "protection_from_evil_10_radius_c")},
        levels={TAM[0]: 8},
        **battle_args,
    )
    hold_monsters(game)
    return game


def at_group(game, spell_id: str, mode: str, **fields):
    return declare(
        named(game, TAM[0]), "cast", spell_id=spell_id, spell_mode=mode, target_group_id=group_id(game), **fields
    )


def affected(game, kind: str) -> set[str]:
    everyone = [member.id for member in game.party.members] + list(game.encounter.groups[0].monster_ids)
    return {creature for creature in everyone if game.ledger.active_on(creature, kind)}


class TestAnAlliesAreaAtAGroup:
    def test_bless_at_a_group_is_refused(self):
        game = cleric_battle()

        assert refused(game, at_group(game, "bless", "battle")) == [
            ("battle.declaration.area_for_allies", {"character": named(game, TAM[0]), "group": group_id(game)})
        ]

    def test_a_ward_at_a_group_is_refused(self):
        game = cleric_battle()

        codes = [code for code, _ in refused(game, at_group(game, "protection_from_evil_10_radius_c", "ward"))]

        assert codes == ["battle.declaration.area_for_allies"]

    def test_a_candidate_judgement_says_so_and_offers_the_party(self):
        game = cleric_battle()
        tam = named(game, TAM[0])
        bless = declare(tam, "cast", spell_id="bless", spell_mode="battle")
        candidates = (
            BattleCandidate(declaration=bless, target_field="target_group_id", target_ids=(group_id(game),)),
            BattleCandidate(declaration=bless, target_field="targets", target_ids=(named(game, WREN[0]),)),
        )

        on_group, on_party = preview_battle_round(game, plan(game), candidates=candidates).candidates

        assert [rejection.code for rejection in on_group.rejections[group_id(game)]] == [
            "battle.declaration.area_for_allies"
        ]
        assert on_party.rejections[named(game, WREN[0])] == ()

    def test_a_scroll_of_bless_at_a_group_is_refused(self):
        game = cleric_battle(light=True)
        tam = game.member(named(game, TAM[0]))
        scroll = MagicItemInstance(
            instance_id="magic-item-9001",
            template_id="spell_scroll_1",
            state={"spell_list": "cleric", "spells": ("bless",)},
            identified=True,
        )
        tam.inventory.items.append(scroll)
        read = declare(
            tam.id,
            "use_item",
            item_id=scroll.instance_id,
            spell_id="bless",
            spell_mode="battle",
            target_group_id=group_id(game),
        )

        assert [code for code, _ in refused(game, read)] == ["battle.declaration.area_for_allies"]


class TestAnEnemiesAreaAtAGroup:
    def test_blight_reaches_the_goblins_and_no_member_in_melee(self):
        game = cleric_battle()

        events = play(game, at_group(game, "bless", "battle", reversed=True))

        cast = next(event for event in events if event.code == "magic.cast.cast")
        assert set(cast.target_ids) == set(game.encounter.groups[0].monster_ids)


class TestAnAllAreaAtAGroupIsUnchanged:
    def test_a_fire_ball_still_catches_the_members_in_melee(self):
        game = battle(roster=(HILD, OSRIC, WREN), distance=5, spells={WREN[0]: ("fire_ball",)}, levels={WREN[0]: 6})
        hold_monsters(game)
        fire_ball = declare(
            named(game, WREN[0]), "cast", spell_id="fire_ball", spell_mode="damage", target_group_id=group_id(game)
        )

        events = play(game, fire_ball)

        cast = next(event for event in events if event.code == "magic.cast.cast")
        assert {named(game, HILD[0]), named(game, OSRIC[0])} <= set(cast.target_ids)


class TestTheView:
    def test_an_allies_area_names_no_group_in_the_view(self):
        """*Bless* and the ward show `target_group` `"none"`, and *blight* and *fire ball* show `"optional"`."""
        game = battle(
            roster=(TAM, WREN), spells={TAM[0]: ("bless",), WREN[0]: ("fire_ball",)}, levels={TAM[0]: 6, WREN[0]: 6}
        )
        view = game.view(Visibility.PLAYER)

        assert view.spell_modes["bless"][0].target_group == "none"
        assert view.reversed_spell_modes["bless"][0].target_group == "optional"
        assert view.spell_modes["fire_ball"][0].target_group == "optional"

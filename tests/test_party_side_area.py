"""Acceptance tests for an area spell centred on the party in a battle (#434).

A `cast` of an area usage that names no `target_group_id` is centred on the party member named in `targets`, or on
the caster when `targets` is empty. The area covers the members whose rows lie within half its extent of the centre's
row, the rows 10' apart as a cell is deep, and under `aoe_friendly_fire` the monsters in melee with a covered member
when they're within that reach too. The OSE SRD's Protection from Evil 10' Radius page says "This spell wards the
caster and all allies within 10' from attacks by creatures of another alignment". In 2.16.0 an area usage always took
its targets from a monster group, so the ward landed on the goblins, and a declaration that named no group was
refused with `battle.declaration.unknown_group`.

The corridor is 10' wide, so the formation is two wide and the six members stand in three rows: Hild and Osric,
Nim and Aelin, then Wren and Tam.
"""

from osrlib.core.ruleset import Ruleset
from osrlib.crawl.battle import BattleCandidate, preview_battle_round
from osrlib.crawl.session import GameSession
from positions_fixtures import (
    AELIN,
    HILD,
    NIM,
    OSRIC,
    TAM,
    WALK,
    WREN,
    advance,
    battle,
    close,
    declare,
    group_id,
    hall,
    hold_monsters,
    named,
    plan,
    play,
    refused,
)

WARD = "protection_from_evil_10_radius_c"
CLERIC_SPELLS = {TAM[0]: (WARD, "resist_cold", "bless")}
LEVELS = {TAM[0]: 8, WREN[0]: 6}


def ward_battle(**battle_args) -> GameSession:
    game = battle(spells=CLERIC_SPELLS, levels=LEVELS, **battle_args)
    hold_monsters(game)
    return game


def ward(game: GameSession, *targets: str):
    return declare(named(game, TAM[0]), "cast", spell_id=WARD, spell_mode="ward", targets=targets)


def warded(game: GameSession, kind: str = WARD) -> set[str]:
    everyone = [member.id for member in game.party.members]
    everyone += [monster_id for group in game.encounter.groups for monster_id in group.monster_ids]
    return {creature_id for creature_id in everyone if game.ledger.active_on(creature_id, kind)}


def ids(game: GameSession, *people) -> set[str]:
    return {named(game, person[0]) for person in people}


class TestAWardCentredOnTheCaster:
    def test_it_covers_the_casters_row_and_the_row_in_front(self):
        """Tam stands in the third row, so the second row is 10' away and the first row 20'."""
        game = ward_battle()

        play(game, ward(game))

        assert warded(game) == ids(game, NIM, AELIN, WREN, TAM)

    def test_no_monster_is_warded_when_nobody_is_in_melee(self):
        game = ward_battle()

        play(game, ward(game))

        assert not warded(game) & set(game.encounter.groups[0].monster_ids)

    def test_in_a_hall_two_rows_cover_the_whole_party(self):
        """The hall is 20' wide, so the formation is four wide, and Tam's row is the second."""
        game = ward_battle(adventure=hall())

        play(game, ward(game))

        assert warded(game) == ids(game, *WALK)

    def test_a_member_who_closed_away_is_not_covered(self):
        """Hild closes 20' in the first round, so in the second she stands 30' and more from the third row."""
        game = ward_battle(distance=60)
        play(game, close(game, named(game, HILD[0])))
        assert advance(game, named(game, HILD[0])) == 20, "precondition: Hild advanced 20'"

        play(game, ward(game))

        assert named(game, HILD[0]) not in warded(game)
        assert named(game, TAM[0]) in warded(game)


class TestTheCentre:
    def test_an_area_is_centred_on_the_member_named_in_targets(self):
        """*Invisibility 10' radius* centred on Nim in the second row reaches the first and third rows."""
        game = battle(spells={WREN[0]: ("invisibility_10_radius",)}, levels=LEVELS)
        hold_monsters(game)
        cast = declare(
            named(game, WREN[0]),
            "cast",
            spell_id="invisibility_10_radius",
            spell_mode="invisibility",
            targets=(named(game, NIM[0]),),
        )

        play(game, cast)

        assert warded(game, "invisibility") == ids(game, *WALK)

    def test_a_ward_around_the_caster_is_refused_on_another_member(self):
        """The ward's page gives its range as "10’ around the caster", so its centre is always the caster."""
        game = ward_battle()
        nim = named(game, NIM[0])

        assert refused(game, ward(game, nim)) == [
            ("battle.declaration.area_around_caster", {"target": nim, "character": named(game, TAM[0])})
        ]

    def test_a_ward_that_names_its_caster_is_centred_on_the_caster(self):
        game = ward_battle()

        play(game, ward(game, named(game, TAM[0])))

        assert warded(game) == ids(game, NIM, AELIN, WREN, TAM)

    def test_a_centre_beyond_the_spells_range_is_refused(self):
        """*Bless* reaches 60'. Hild closes 20' a round, so her fourth close takes her 80' from Tam."""
        game = ward_battle(distance=120)
        hild = named(game, HILD[0])
        for _ in range(3):
            play(game, close(game, hild))
        bless = declare(named(game, TAM[0]), "cast", spell_id="bless", spell_mode="battle", targets=(hild,))

        assert [code for code, _ in refused(game, close(game, hild), bless)] == ["magic.cast.out_of_range"]


FRONT = (TAM, HILD, OSRIC, NIM, AELIN, WREN)
"""Tam leads, so the cleric stands in the front row with Hild, in melee when the goblins are 5' away."""


class TestMonstersInMelee:
    """An area covers the monsters in melee with a covered member only when its page names every creature in it."""

    def test_resist_cold_from_the_front_row_catches_the_goblins_it_fights(self):
        """*Resist cold*'s page says "All creatures within range", so it takes the monsters 5' beyond the front row."""
        game = ward_battle(roster=FRONT, distance=5)

        play(game, declare(named(game, TAM[0]), "cast", spell_id="resist_cold", spell_mode="resist"))

        assert set(_goblins(game)) <= warded(game, "resist_cold")

    def test_a_ward_from_the_front_row_wards_no_goblin(self):
        """The ward's page says "the caster and all allies within 10’", so it covers members only."""
        game = ward_battle(roster=FRONT, distance=5)

        play(game, ward(game))

        assert warded(game) == ids(game, TAM, HILD, OSRIC, NIM)

    def test_bless_leaves_out_the_members_in_melee_and_the_goblins(self):
        """*Bless*'s page says "Allies within a 20’ square area who are not yet in melee"."""
        game = ward_battle(roster=FRONT, distance=5)
        bless = declare(
            named(game, TAM[0]), "cast", spell_id="bless", spell_mode="battle", targets=(named(game, NIM[0]),)
        )

        play(game, bless)

        assert warded(game, "bless") == ids(game, OSRIC, NIM, AELIN, WREN)

    def test_blight_centred_on_the_party_takes_only_the_goblins_in_melee(self):
        """*Blight*'s page says "enemies within a 20’ square area", so it covers no member."""
        game = ward_battle(roster=FRONT, distance=5)
        blight = declare(named(game, TAM[0]), "cast", spell_id="bless", spell_mode="battle", reversed=True)

        events = play(game, blight)

        cast = next(event for event in events if event.code == "magic.cast.cast")
        assert set(cast.target_ids) == set(_goblins(game))

    def test_a_ward_centred_two_rows_back_leaves_the_goblins_out(self):
        """The goblins stand 25' from Tam's row, past the ward's 10'."""
        game = ward_battle(distance=5)

        play(game, ward(game))

        assert not warded(game) & set(_goblins(game))

    def test_with_friendly_fire_off_no_monster_is_caught(self):
        game = ward_battle(roster=FRONT, distance=5, ruleset=Ruleset(aoe_friendly_fire=False))

        play(game, declare(named(game, TAM[0]), "cast", spell_id="resist_cold", spell_mode="resist"))

        assert not warded(game, "resist_cold") & set(_goblins(game))


class TestOtherAreas:
    def test_resist_cold_covers_the_members_within_30_feet(self):
        game = ward_battle()

        play(game, declare(named(game, TAM[0]), "cast", spell_id="resist_cold", spell_mode="resist"))

        assert warded(game, "resist_cold") == ids(game, *WALK)

    def test_bless_centred_on_the_middle_row_covers_the_party(self):
        """*Bless* covers a 20' square, which reaches 10' each way from the centre's row."""
        game = ward_battle()

        play(
            game,
            declare(named(game, TAM[0]), "cast", spell_id="bless", spell_mode="battle", targets=(named(game, NIM[0]),)),
        )

        assert warded(game, "bless") == ids(game, *WALK)

    def test_invisibility_10_radius_turns_the_covered_members_invisible(self):
        game = battle(spells={WREN[0]: ("invisibility_10_radius",)}, levels=LEVELS)
        hold_monsters(game)

        play(game, declare(named(game, WREN[0]), "cast", spell_id="invisibility_10_radius", spell_mode="invisibility"))

        assert warded(game, "invisibility") == ids(game, NIM, AELIN, WREN, TAM)

    def test_a_harmful_area_can_be_centred_on_the_party(self):
        """A *fire ball* centred on its caster burns the party. The rules don't stop a caster aiming at their side."""
        game = battle(spells={WREN[0]: ("fire_ball",)}, levels=LEVELS)
        hold_monsters(game)
        before = {member.id: member.current_hp for member in game.party.members}

        play(game, declare(named(game, WREN[0]), "cast", spell_id="fire_ball", spell_mode="damage"))

        burned = {member.id for member in game.party.members if member.current_hp < before[member.id]}
        assert named(game, WREN[0]) in burned
        assert all(game.combatant(goblin).current_hp == game.combatant(goblin).max_hp for goblin in _goblins(game))

    def test_a_ward_aimed_at_a_group_is_refused(self):
        """The ward's page names allies only, so a monster group holds nobody it can ward (#583)."""
        game = ward_battle(distance=5)
        cast = declare(named(game, TAM[0]), "cast", spell_id=WARD, spell_mode="ward", target_group_id=group_id(game))

        assert [code for code, _ in refused(game, cast)] == ["battle.declaration.area_for_allies"]


def _goblins(game: GameSession) -> list[str]:
    return list(game.encounter.groups[0].monster_ids)


class TestRefusals:
    def test_two_centres_are_refused(self):
        game = ward_battle()

        rejections = refused(game, ward(game, named(game, NIM[0]), named(game, AELIN[0])))

        assert rejections == [
            (
                "magic.cast.target_count",
                {"mode": "ward", "expected": 1, "supplied": 2, "character": named(game, TAM[0])},
            )
        ]

    def test_a_monster_as_the_centre_is_refused(self):
        game = ward_battle()
        goblin = _goblins(game)[0]

        rejections = refused(game, ward(game, goblin))

        assert rejections == [("magic.cast.unknown_target", {"target": goblin, "character": named(game, TAM[0])})]


class TestACandidateJudgementOffersTheParty:
    def test_each_member_and_each_group_is_judged(self):
        """A client judges the ward at member ids in `targets` and at group ids in `target_group_id`."""
        game = ward_battle(distance=60)
        hild = named(game, HILD[0])
        tam = named(game, TAM[0])
        on_members = BattleCandidate(
            declaration=ward(game), target_field="targets", target_ids=(tam, hild, _goblins(game)[0])
        )
        on_groups = BattleCandidate(
            declaration=ward(game), target_field="target_group_id", target_ids=(group_id(game),)
        )
        plan_ = [declaration for declaration in plan(game, close(game, hild)) if declaration.character_id != tam]

        preview = preview_battle_round(game, plan_, candidates=(on_members, on_groups))

        members, groups = preview.candidates
        assert members.rejections[tam] == ()
        assert [rejection.code for rejection in members.rejections[hild]] == ["battle.declaration.area_around_caster"]
        assert [rejection.code for rejection in members.rejections[_goblins(game)[0]]] == ["magic.cast.unknown_target"]
        # The ward's page names allies only, so it can't be aimed at the goblins (#583).
        assert [rejection.code for rejection in groups.rejections[group_id(game)]] == [
            "battle.declaration.area_for_allies"
        ]

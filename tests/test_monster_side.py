"""The monsters' side in a battle: the morale triggers it shares, and each group's place in the round's order."""

import json
from pathlib import Path

import pytest

from crawl_fixtures import build_party
from osrlib.core.effects import kill
from osrlib.core.tables import ReactionResult
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    BattleDeclaration,
    EngageBattle,
    EnterDungeon,
    EquipItem,
    GrantItem,
    ResolveBattleRound,
    SessionMode,
    SpawnMonsters,
)
from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game

FIGHTER = "character-0001"


def _corridor() -> Adventure:
    """One level of a dungeon `delve`: a 10' corridor 210' long, with the entrance at its west end.

    From the entrance the party sees 200' down the corridor, so a group spawned at any distance up to 200' appears
    at that distance.
    """
    edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 21)}
    level = LevelSpec(number=1, width=21, height=1, entrance=(0, 0), edges=edges)
    delve = DungeonSpec(id="delve", name="The Delve", levels=(level,))
    return Adventure(name="A", town=TownSpec(name="Startingdale", travel_turns={"delve": 1}), dungeons=(delve,))


def _battle(groups, *, seed=5, distance=40, ruleset=None) -> GameSession:
    """A battle against one group per `(template_id, count)` pair, all hostile and aware of the party."""
    session = GameSession.new(build_party(), _corridor(), seed=seed, ruleset=ruleset)
    session.execute(GrantItem(character_id=FIGHTER, item_id="sword"))
    session.execute(EquipItem(character_id=FIGHTER, item_id="sword"))
    session.execute(EnterDungeon(dungeon_id="delve"))
    encounter_module.start_encounter(
        session,
        groups=[(template_id, session.spawn(template_id, count)) for template_id, count in groups],
        kind="spawned",
        distance_feet=distance,
        pinned_stance=ReactionResult.HOSTILE,
        party_aware=True,
    )
    if session.mode is SessionMode.ENCOUNTER:
        session.execute(EngageBattle())
    assert session.mode is SessionMode.BATTLE
    session.battle.monsters_hold_rounds = 0
    return session


def _hold_all(session) -> tuple[BattleDeclaration, ...]:
    from osrlib.core.combat import incapacitated

    return tuple(
        BattleDeclaration(character_id=member.id, action="hold")
        for member in session.party.living_members()
        if not incapacitated(member)
    )


def _round(session, declarations=None):
    result = session.execute(ResolveBattleRound(declarations=declarations or _hold_all(session)))
    assert result.accepted, [rejection.code for rejection in result.rejections]
    return result.events


def _morale_subjects(events) -> list[str]:
    return [event.subject for event in events if event.code.startswith("combat.morale.")]


class TestTheSideSharesItsMoraleTriggers:
    """The SRD's triggers are by side: "First death on side: The first time one of their number is killed in battle."
    and "Side half incapacitated: When half the monsters are incapacitated (slain, paralysed, etc)."
    """

    def test_a_death_in_one_group_makes_every_group_check(self):
        session = _battle([("hobgoblin", 1), ("goblin", 4)])
        hobgoblins, goblins = session.encounter.groups
        kill(session.combatant(hobgoblins.monster_ids[0]))

        subjects = _morale_subjects(_round(session))

        # The hobgoblins' group has no one left to check, and the goblins check for the side's first death.
        assert subjects == [goblins.id]
        assert session.battle.morale_acted[goblins.id] == ["first_death"]

    def test_each_group_checks_once_with_its_own_score(self):
        session = _battle([("goblin", 2), ("hobgoblin", 2)])
        goblins, hobgoblins = session.encounter.groups
        kill(session.combatant(goblins.monster_ids[0]))

        events = _round(session)

        checks = [event for event in events if event.code.startswith("combat.morale.")]
        assert [(event.subject, event.score) for event in checks] == [(goblins.id, 7), (hobgoblins.id, 8)]
        assert session.battle.morale_acted == {goblins.id: ["first_death"], hobgoblins.id: ["first_death"]}

    def test_half_the_side_counts_every_group(self):
        session = _battle([("goblin", 2), ("hobgoblin", 2)], seed=1)
        goblins, hobgoblins = session.encounter.groups
        # Both goblins fall: half the goblins' own group, and also half the side of four.
        for monster_id in goblins.monster_ids:
            kill(session.combatant(monster_id))

        _round(session)

        assert session.battle.morale_acted[hobgoblins.id] == ["first_death", "half_incapacitated"]

    def test_one_death_in_a_side_of_four_is_not_half(self):
        session = _battle([("goblin", 2), ("hobgoblin", 2)])
        goblins, hobgoblins = session.encounter.groups
        kill(session.combatant(goblins.monster_ids[0]))

        _round(session)

        # Half the goblins' group is dead, but only a quarter of the side.
        assert "half_incapacitated" not in session.battle.morale_acted.get(goblins.id, [])
        assert "half_incapacitated" not in session.battle.morale_acted.get(hobgoblins.id, [])

    def test_a_group_that_joins_does_not_check_for_what_happened_before_it_came(self):
        session = _battle([("goblin", 2)])
        (goblins,) = session.encounter.groups
        kill(session.combatant(goblins.monster_ids[0]))
        _round(session)
        assert session.battle is not None

        joined = session.execute(SpawnMonsters(template_id="hobgoblin", count_fixed=2, distance_feet=40))
        assert joined.accepted
        newcomers = session.encounter.groups[-1]
        events = _round(session) if session.battle is not None else []

        assert newcomers.id not in _morale_subjects(events)
        assert session.battle is None or "first_death" in session.battle.morale_acted[newcomers.id]

    def test_a_group_that_splits_off_afraid_keeps_the_record_of_its_checks(self):
        from osrlib.core.effects import Condition, grant_condition

        session = _battle([("goblin", 4)], seed=1)
        (goblins,) = session.encounter.groups
        kill(session.combatant(goblins.monster_ids[0]))
        assert _morale_subjects(_round(session)) == [goblins.id]
        held = session.battle.morale.passed[goblins.id]
        grant_condition(session.combatant(goblins.monster_ids[1]), Condition.AFRAID, None)

        events = _round(session)

        runners = session.encounter.groups[-1]
        assert runners.id != goblins.id
        assert session.battle.morale_acted[runners.id] == ["first_death"]
        assert session.battle.morale.passed[runners.id] == held
        assert runners.id not in _morale_subjects(events)

    def test_an_npc_party_checks_for_a_death_among_the_monsters_on_its_side(self):
        from osrlib.crawl.commands import SpawnNpcParty

        session = GameSession.new(build_party(), _corridor(), seed=3)
        session.execute(EnterDungeon(dungeon_id="delve"))
        assert session.execute(SpawnNpcParty(party_kind="basic", count_fixed=2, distance_feet=60)).accepted
        assert session.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=60)).accepted
        session.execute(EngageBattle())
        assert session.mode is SessionMode.BATTLE
        session.battle.monsters_hold_rounds = 0
        npcs, goblins = session.encounter.groups
        kill(session.combatant(goblins.monster_ids[0]))

        events = _round(session)

        checks = [event for event in events if event.code.startswith("combat.morale.")]
        assert [(event.subject, event.score) for event in checks] == [(npcs.id, 9)]


def _initiative(events):
    (rolled,) = [event for event in events if event.code == "combat.initiative.rolled"]
    return rolled


def _fixed(rolled) -> list[tuple[str, str]]:
    return [(entry.key, entry.place) for entry in rolled.fixed]


def _attackers(session, events) -> list[str]:
    """The group id of each monster attack, or `party` for a member's, in the order the attacks were rolled."""
    owner = {monster_id: group.id for group in session.encounter.groups for monster_id in group.monster_ids}
    return [owner.get(event.attacker_id, "party") for event in events if event.code.startswith("combat.attack.")]


def _strike(session, group) -> tuple[BattleDeclaration, ...]:
    swing = BattleDeclaration(character_id=FIGHTER, action="attack", target_group_id=group.id, weapon_id="sword")
    rest = tuple(declaration for declaration in _hold_all(session) if declaration.character_id != FIGHTER)
    return (swing, *rest)


class TestAFixedPlaceInTheRoundsOrder:
    """The zombie: "Initiative: Always lose (no roll)." The pit viper: "Always gains initiative (no roll), due to
    special senses."
    """

    def test_zombies_always_act_after_the_party_and_roll_nothing(self):
        for seed in range(1, 21):
            session = _battle([("zombie", 2)], seed=seed, distance=5)
            (zombies,) = session.encounter.groups

            events = _round(session, _strike(session, zombies))

            rolled = _initiative(events)
            assert [entry.key for entry in rolled.entries] == ["party"]
            assert _fixed(rolled) == [(zombies.id, "last")]
            assert rolled.order[-1] == zombies.id
            attackers = _attackers(session, events)
            assert attackers == sorted(attackers, key=lambda attacker: attacker == zombies.id), seed

    def test_a_pit_viper_always_acts_before_the_party(self):
        for seed in range(1, 11):
            session = _battle([("pit_viper", 1)], seed=seed, distance=5)
            (vipers,) = session.encounter.groups

            events = _round(session, _strike(session, vipers))

            rolled = _initiative(events)
            assert _fixed(rolled) == [(vipers.id, "first")]
            assert rolled.order[0] == vipers.id
            attackers = _attackers(session, events)
            assert attackers == sorted(attackers, key=lambda attacker: attacker != vipers.id), seed

    def test_in_a_mixed_band_the_zombies_go_last_and_the_rest_take_the_sides_roll(self):
        orders = set()
        for seed in range(1, 21):
            session = _battle([("zombie", 2), ("goblin", 2)], seed=seed, distance=5)
            zombies, goblins = session.encounter.groups

            events = _round(session, _strike(session, goblins))

            rolled = _initiative(events)
            assert [entry.key for entry in rolled.entries] == ["party", "monsters"]
            assert _fixed(rolled) == [(zombies.id, "last")]
            attackers = [attacker for attacker in _attackers(session, events)]
            assert attackers == sorted(attackers, key=lambda attacker: attacker == zombies.id), seed
            party_first = rolled.entries[0].total > rolled.entries[1].total
            orders.add(party_first)
            assert rolled.order.index(goblins.id) < rolled.order.index(zombies.id)
        # The goblins act before the party on some seeds and after it on others.
        assert orders == {True, False}

    def test_under_individual_initiative_a_fixed_group_still_rolls_nothing(self):
        from osrlib.core.ruleset import Ruleset

        session = _battle([("zombie", 2), ("pit_viper", 1)], ruleset=Ruleset(individual_initiative=True))
        zombies, vipers = session.encounter.groups

        rolled = _initiative(_round(session))

        assert zombies.id not in [entry.key for entry in rolled.entries]
        assert vipers.id not in [entry.key for entry in rolled.entries]
        assert rolled.order[0] == vipers.id and rolled.order[-1] == zombies.id

    def test_the_partys_surprise_holds_every_group_for_the_one_round(self):
        session = _battle([("pit_viper", 1), ("goblin", 2), ("zombie", 2)], distance=5)
        session.battle.monsters_hold_rounds = 1

        events = _round(session)

        assert set(_attackers(session, events)) <= {"party"}
        assert session.battle.monsters_hold_rounds == 0
        assert _attackers(session, _round(session))


class TestTheGiantShrewAndTheWoodGolem:
    """The shrew: "Always win initiative in the round of their first attack. +1 to initiative in the round of their
    second attack." The wood golem: "-1 penalty due to stiff movement." The Combat page gives a monster a modifier
    only under its optional rule: "The referee may determine an initiative modifier for monsters that are very fast
    or slow".
    """

    def test_the_shrews_win_the_round_of_their_first_attack_and_then_roll(self):
        from osrlib.core.ruleset import Ruleset

        session = _battle([("shrew_giant", 2)], distance=5, ruleset=Ruleset(individual_initiative=True))
        (shrews,) = session.encounter.groups

        first = _round(session)
        assert _fixed(_initiative(first)) == [(shrews.id, "first")]
        assert session.battle.attack_rounds == {shrews.id: 1}

        second = _initiative(_round(session))
        assert second.fixed == ()
        assert [entry.modifier for entry in second.entries if entry.key == shrews.id] == [1]

        if session.battle is not None:
            third = _initiative(_round(session))
            assert [entry.modifier for entry in third.entries if entry.key == shrews.id] == [0]

    def test_shrews_that_have_not_attacked_yet_still_win(self):
        session = _battle([("shrew_giant", 2)], distance=200)
        (shrews,) = session.encounter.groups

        rolled = _initiative(_round(session))

        # The shrews close and don't reach anyone, so the round of their first attack is still to come.
        assert _fixed(rolled) == [(shrews.id, "first")]
        assert shrews.id not in session.battle.attack_rounds

    def test_the_wood_golem_takes_its_penalty_only_under_individual_initiative(self):
        from osrlib.core.ruleset import Ruleset

        individual = _battle([("wood_golem", 1)], ruleset=Ruleset(individual_initiative=True))
        (golem,) = individual.encounter.groups
        rolled = _initiative(_round(individual))
        assert [entry.modifier for entry in rolled.entries if entry.key == golem.id] == [-1]

        side = _battle([("wood_golem", 1)])
        rolled = _initiative(_round(side))
        assert [(entry.key, entry.modifier) for entry in rolled.entries] == [("party", 0), ("monsters", 0)]
        assert rolled.fixed == ()


class TestTheInitiativeData:
    def test_the_four_srd_initiative_lines_compile_to_params(self):
        from osrlib.data import load_monsters

        catalog = load_monsters()
        expected = {
            "zombie": {"place": "last"},
            "pit_viper": {"place": "first"},
            "shrew_giant": {"first_attack_place": "first", "second_attack_modifier": 1},
            "wood_golem": {"modifier": -1},
        }
        for template_id, params in expected.items():
            ability = catalog.get(template_id).ability("initiative")
            assert not ability.manual
            assert dict(ability.params) == params

    def test_an_initiative_place_play_cannot_use_is_refused(self):
        import pytest
        from pydantic import ValidationError

        from osrlib.core.monsters import MonsterAbility

        with pytest.raises(ValidationError):
            MonsterAbility(tag="initiative", name="Initiative", prose="", params={"place": "middle"})
        with pytest.raises(ValidationError):
            MonsterAbility(tag="initiative", name="Initiative", prose="", params={"modifier": "fast"})
        assert MonsterAbility(tag="initiative", name="Initiative", prose="", manual=True, params={"place": "middle"})

    def test_a_fixed_participant_never_joins_a_roll_off(self):
        from osrlib.core.combat import Participant, roll_initiative
        from osrlib.core.ruleset import Ruleset

        class Scripted:
            def __init__(self, values):
                self.values, self.draws = list(values), 0

            def randbelow(self, n):
                self.draws += 1
                return self.values.pop(0) % n

        participants = [
            Participant(key="viper", side="monsters", fixed="first"),
            Participant(key="a", side="party"),
            Participant(key="b", side="party"),
            Participant(key="zombie", side="monsters", fixed="last"),
        ]
        stream = Scripted([3, 3, 0, 5])  # a and b both 4, then the roll-off: a 1, b 6

        result = roll_initiative(participants, ruleset=Ruleset(individual_initiative=True), stream=stream)

        assert stream.draws == 4
        assert result.order == ("viper", "b", "a", "zombie")
        assert [entry.key for entry in result.entries] == ["a", "b"]

    def test_a_fixed_participant_takes_no_draw(self):
        from osrlib.core.combat import COMBAT_STREAM, Participant, roll_initiative
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset

        plain = RngStreams(master_seed=4).get(COMBAT_STREAM)
        roll_initiative([Participant(key="hild", side="party")], ruleset=Ruleset(), stream=plain)
        with_zombie = RngStreams(master_seed=4).get(COMBAT_STREAM)
        roll_initiative(
            [Participant(key="hild", side="party"), Participant(key="zombie", side="zombies", fixed="last")],
            ruleset=Ruleset(),
            stream=with_zombie,
        )
        assert plain.randbelow(1000) == with_zombie.randbelow(1000)


SHREWS_2_16_0 = Path(__file__).parent / "saves" / "monster_side_shrews_2.16.0.json"
"""A save written by osrlib 2.16.0 after the first round of a battle against two giant shrews 5' away."""


class TestASaveFromBeforeTheAttackRounds:
    def test_it_loads_with_no_attack_rounds_and_plays_on(self):
        document = json.loads(SHREWS_2_16_0.read_text())
        assert document["engine_version"] == "2.16.0"

        session = load_game(document)

        assert session.battle is not None
        assert session.battle.attack_rounds == {}
        (shrews,) = session.encounter.groups
        rolled = _initiative(_round(session))
        # Each saved monster carries the template it was spawned from, and 2.16.0 compiled the shrew's initiative as
        # manual, so these shrews keep rolling with the side.
        assert session.combatant(shrews.monster_ids[0]).template.ability("initiative").manual
        assert rolled.fixed == ()
        assert [entry.key for entry in rolled.entries] == ["party", "monsters"]


class TestTheDriverAntsInMelee:
    """The driver ant: "Attack relentlessly, once they are engaged in melee (morale 12)." and "Morale 7 (12 in
    melee)"."""

    def test_ants_within_reach_check_at_12_and_never_break(self):
        session = _battle([("driver_ant", 3)], distance=5)
        (ants,) = session.encounter.groups
        kill(session.combatant(ants.monster_ids[0]))

        events = _round(session)

        checks = [event for event in events if event.code.startswith("combat.morale.")]
        assert [(event.code, event.score) for event in checks][:1] == [("combat.morale.exempt", 12)]

    def test_ants_struck_in_melee_stay_engaged_after_the_party_falls_back(self):
        session = _battle([("driver_ant", 3)], distance=5, seed=2)
        (ants,) = session.encounter.groups
        _round(session, _strike(session, ants))
        assert session.battle is not None
        assert set(session.battle.melee_engagements[FIGHTER]) & set(ants.monster_ids)
        # The ants now stand well out of reach, as after the party falls back.
        ants.distance_feet = 60
        kill(session.combatant(ants.monster_ids[1]))

        checks = [event for event in _round(session) if event.code.startswith("combat.morale.")]

        assert checks and {event.score for event in checks} == {12}

    def test_ants_that_bit_a_member_who_then_fell_back_stay_engaged(self):
        session = _battle([("driver_ant", 3)], distance=5, seed=2)
        (ants,) = session.encounter.groups
        events = _round(session)
        assert any(
            event.code.startswith("combat.attack.") and event.attacker_id in ants.monster_ids for event in events
        )
        assert session.battle is not None and session.battle.melee_engagements == {}
        assert set(session.battle.fought_in_melee) & set(ants.monster_ids)
        # The ants now stand well out of reach, as after the member they bit falls back.
        ants.distance_feet = 60
        kill(session.combatant(ants.monster_ids[0]))

        checks = [event for event in _round(session) if event.code.startswith("combat.morale.")]

        assert checks and {event.score for event in checks} == {12}

    def test_ants_that_have_not_met_the_party_check_at_7(self):
        session = _battle([("driver_ant", 3)], distance=60)
        (ants,) = session.encounter.groups
        kill(session.combatant(ants.monster_ids[0]))

        checks = [event for event in _round(session) if event.code.startswith("combat.morale.")]

        assert checks and checks[0].score == 7


def test_the_initiative_line_names_a_group_that_did_not_roll():
    from osrlib.messages import format_message

    session = _battle([("zombie", 2)])
    (zombies,) = session.encounter.groups
    rolled = _initiative(_round(session))

    line = format_message(rolled)

    assert f"{zombies.id} always last, no roll." in line
    assert line.startswith(f"Initiative (side): party {rolled.entries[0].total}.")


WAND_USER = "character-0004"


def _frighten(session, group) -> tuple[BattleDeclaration, ...]:
    """The fourth member points a wand of fear at `group`, and everyone else holds."""
    wand = next(
        item.instance_id
        for item in session.member(WAND_USER).inventory.items
        if getattr(item, "template_id", None) == "wand_of_fear"
    )
    fear = BattleDeclaration(character_id=WAND_USER, action="use_item", item_id=wand, target_group_id=group.id)
    rest = tuple(declaration for declaration in _hold_all(session) if declaration.character_id != WAND_USER)
    return (fear, *rest)


def _wand_battles(groups, target_index):
    """Yield, for each seed in which the wand splits the target group, the session, the round's events, and the
    group that split off."""
    for seed in range(1, 120):
        session = _battle(groups, seed=seed, distance=5)
        session.execute(GrantItem(character_id=WAND_USER, item_id="wand_of_fear"))
        target = session.encounter.groups[target_index]
        before = {group.id for group in session.encounter.groups}
        events = _round(session, _frighten(session, target))
        new = [group for group in session.encounter.groups if group.id not in before]
        if new and session.battle is not None:
            yield session, events, target, new[0]


class TestAGroupThatSplitsOffMidRound:
    """A group that splits off belongs to its source group's part of the monsters' turn, so no monster acts twice."""

    def test_runners_split_off_after_their_groups_turn_do_not_act_again_in_the_zombies_part(self):
        found = 0
        for session, events, goblins, runners in _wand_battles([("goblin", 6), ("zombie", 1)], 0):
            rolled = _initiative(events)
            if rolled.order.index(goblins.id) > min(rolled.order.index(member) for member in _party_ids(session)):
                continue  # the party acted first
            found += 1
            moves = [event for event in events if event.code == "battle.group.moved" and event.group_id == runners.id]
            assert moves == [] and runners.distance_feet == 5
        assert found

    def test_runners_split_off_before_their_groups_turn_act_in_its_part(self):
        found = 0
        for session, events, goblins, runners in _wand_battles([("goblin", 6), ("zombie", 1)], 0):
            rolled = _initiative(events)
            if rolled.order.index(goblins.id) < min(rolled.order.index(member) for member in _party_ids(session)):
                continue  # the goblins acted first
            found += 1
            (zombies,) = [group for group in session.encounter.groups if group.label == "zombie"]
            codes = [(event.code, getattr(event, "group_id", None)) for event in events]
            moved = codes.index(("battle.group.moved", runners.id))
            zombie_attacks = [
                index
                for index, event in enumerate(events)
                if event.code.startswith("combat.attack.") and event.attacker_id in zombies.monster_ids
            ]
            # The runners move in the goblins' part, before the zombies' part.
            assert all(moved < index for index in zombie_attacks)
        assert found

    def test_pit_vipers_frightened_after_their_turn_do_not_act_again(self):
        found = 0
        for _session, events, _vipers, runners in _wand_battles([("pit_viper", 3), ("goblin", 2)], 0):
            found += 1
            moves = [event for event in events if event.code == "battle.group.moved" and event.group_id == runners.id]
            assert moves == [] and runners.distance_feet == 5
        assert found


def _party_ids(session) -> list[str]:
    return [member.id for member in session.party.members if member.id is not None]


class TestAWolfPack:
    """The wolf: "Morale 6 (8 in larger packs)" and "Strength in numbers: Packs of 4 or more wolves have morale 8. If
    the pack is reduced to less than 50% of its original size, this morale bonus is lost."
    """

    def _first_score(self, count, dead, groups=None):
        session = _battle(groups or [("normal_wolf", count)], distance=60)
        wolves = [monster_id for group in session.encounter.groups for monster_id in group.monster_ids]
        for monster_id in wolves[:dead]:
            kill(session.combatant(monster_id))
        checks = [event for event in _round(session) if event.code.startswith("combat.morale.")]
        assert checks
        return checks[0].score

    def test_a_pack_of_three_checks_at_6(self):
        assert self._first_score(3, 1) == 6

    def test_a_pack_of_four_checks_at_8(self):
        assert self._first_score(4, 1) == 8

    def test_half_the_pack_standing_keeps_the_bonus(self):
        assert self._first_score(4, 2) == 8

    def test_fewer_than_half_standing_loses_the_bonus(self):
        assert self._first_score(5, 3) == 6

    def test_the_pack_counts_every_group_on_the_side(self):
        # Two lines of two wolves are one pack of four.
        assert self._first_score(0, 1, groups=[("normal_wolf", 2), ("normal_wolf", 2)]) == 8


class TestAShotCountsAsAnAttack:
    def test_a_giant_that_only_throws_boulders_has_attacked_but_not_in_melee(self):
        session = _battle([("stone_giant", 1)], distance=120)
        (giants,) = session.encounter.groups

        events = _round(session)

        shots = [
            event
            for event in events
            if event.code.startswith("combat.attack.") and event.attacker_id in giants.monster_ids and event.missile
        ]
        assert shots, "precondition: the giant throws a boulder"
        assert session.battle.attack_rounds == {giants.id: 1}
        # A shot isn't a melee attack, so it doesn't engage a group for an "in melee" morale score.
        assert session.battle.fought_in_melee == []


class TestASpellsMoraleModifierInABattle:
    """#847: a spell's morale modifier reaches the group's morale check through the battle and adds to its score.

    *Bless* gives "a +1 bonus to morale" and *blight* "a -1 penalty to morale checks". The battle reads the change from
    the group's first monster with `morale_modifier` and passes it to the check, so a blessed group of goblins (ML 7)
    holds on a roll of 8, and a blighted one breaks on a roll of 7.
    """

    @staticmethod
    def _goblins_about_to_roll(total: int, *, bonus: int | None):
        """A battle with four goblins, one dead, whose next morale roll on the combat stream is `total`."""
        from osrlib.core.effects import EffectDefinition, ModifierSpec
        from osrlib.core.rng import RngStream

        for seed in range(1, 400):
            session = _battle([("goblin", 4)], seed=seed)
            (goblins,) = session.encounter.groups
            stream = session.streams.get("combat")
            peek = RngStream.restore(stream.export_state())
            if peek.randbelow(6) + 1 + peek.randbelow(6) + 1 != total:
                continue
            kill(session.combatant(goblins.monster_ids[-1]))
            if bonus is not None:
                session.ledger.attach(
                    EffectDefinition(kind="bless", modifiers=(ModifierSpec(kind="morale_bonus", value=bonus),)),
                    goblins.monster_ids[0],
                    clock=session.clock,
                    allocator=session.allocator,
                    registry=session.registry(),
                )
            return session, goblins
        raise AssertionError(f"no seed under 400 puts a morale roll of {total} next")

    @pytest.mark.parametrize(("bonus", "total"), [(1, 8), (-1, 7)], ids=["blessed holds on 8", "blighted breaks on 7"])
    def test_the_modifier_turns_the_outcome(self, bonus, total):
        from osrlib.crawl.battle import _group_morale

        outcomes = {}
        for modifier in (None, bonus):
            session, goblins = self._goblins_about_to_roll(total, bonus=modifier)
            events = _group_morale(session, goblins, set())
            (check,) = [event for event in events if event.code.startswith("combat.morale.")]
            assert (check.score, check.roll, check.modifier) == (7, total, modifier or 0)
            assert goblins.fleeing is not check.held
            outcomes[modifier] = check.held

        # Without the spell the roll goes the other way: 8 breaks against 7, and 7 holds.
        assert outcomes == {None: bonus < 0, bonus: bonus > 0}

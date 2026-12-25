"""Monsters' missile attacks: their range, their supply, the default policy's shot, and its resolution (issue #492).

The OSE SRD gives a missile attack in the stat block of a few built-in monsters: the giants' boulders, the cyclops's
rock, the manticore's tail spikes, the spitting cobra's spit, and the cave locust's spit. Each entry states one limit,
such as "Boulder throwing: Up to 200’", and no short, medium, and long bands. osrlib reads that as an attack possible
up to the limit, with no range bonus or penalty.
"""

import json
import re
from pathlib import Path

import pytest

from osrlib.core.clock import TimeUnit
from osrlib.core.combat import COMBAT_STREAM, AttackContext, attack_roll, validate_attack
from osrlib.core.effects import ActiveCondition, Condition, EffectDefinition, ModifierSpec, has_condition
from osrlib.core.events import AttackRolledEvent, DamageDealtEvent
from osrlib.core.monsters import MissileSupply, MonsterAttack, spawn_monster
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.battle import MonsterAction, group_front_rank
from osrlib.crawl.commands import AdvanceTime, BattleDeclaration, ResolveBattleRound, SessionMode
from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.events import GroupMovedEvent
from osrlib.data import load_monsters
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game
from test_battle import battle_session, hold_all

HIT_CODES = frozenset({"combat.attack.hit", "combat.attack.auto_hit"})

SRD = Path(__file__).resolve().parents[1] / "srd"
SAVE_2_16_0 = Path(__file__).parent / "saves" / "manticore_battle_2.16.0.json"
"""A battle against two manticores at 60', saved by osrlib 2.16.0 before the first round."""

# Template id, routine index, the SRD page, and the line of that page that gives the attack's range.
RANGED = [
    ("cloud_giant", 1, "Giant.md", "## Cloud Giant", r"Boulder throwing:\*\* Up to (\d+)’"),
    ("fire_giant", 1, "Giant.md", "## Fire Giant", r"Boulder throwing:\*\* Up to (\d+)’"),
    ("frost_giant", 1, "Giant.md", "## Frost Giant", r"Boulder throwing:\*\* Up to (\d+)’"),
    ("stone_giant", 1, "Giant.md", "## Stone Giant", r"Boulder throwing:\*\* Up to (\d+)’"),
    ("cyclops", 1, "Cyclops.md", None, r"Rock throwing:\*\* Up to (\d+)’"),
    ("manticore", 1, "Manticore.md", None, r"Tail spikes:\*\* (\d+)’ range"),
    ("spitting_cobra", 0, "Snake.md", "## Spitting Cobra", r"Blinding spit:\*\* Range: (\d+)’"),
    ("cave_locust", 2, "Cave_Locust.md", None, r"Spit:\*\* Used defensively\. (\d+)’ range"),
]


def _srd_range(page: str, heading: str | None, pattern: str) -> int:
    text = (SRD / page).read_text(encoding="utf-8")
    if heading is not None:
        text = text[text.index(heading) :]
        following = re.search(r"(?m)^## ", text[len(heading) :])
        if following is not None:
            text = text[: len(heading) + following.start()]
    match = re.search(pattern, text)
    assert match is not None, f"precondition: {page} gives the range"
    return int(match[1])


class TestTheData:
    @pytest.mark.parametrize(("template_id", "index", "page", "heading", "pattern"), RANGED)
    def test_each_ranged_attack_reaches_as_far_as_its_srd_entry_says(self, template_id, index, page, heading, pattern):
        routine = load_monsters().get(template_id).attacks[index]
        assert [attack.range_feet for attack in routine.attacks] == [_srd_range(page, heading, pattern)]

    def test_no_other_attack_has_a_range(self):
        ranged = {(template_id, index) for template_id, index, *_ in RANGED}
        others = [
            (template.id, index)
            for template in load_monsters().monsters
            for index, routine in enumerate(template.attacks)
            if any(attack.range_feet is not None for attack in routine.attacks) and (template.id, index) not in ranged
        ]
        assert others == []

    # Attacks that look ranged in the SRD and that its entries give no range, so an override records the absence.
    UNRANGED = [
        ("ape_white", "attacks.1.attacks.0.range_feet"),
        ("rock_living_statue", "attacks.0.attacks.0.range_feet"),
        ("freshwater_termite", "attacks.1.attacks.0.range_feet"),
        ("saltwater_termite", "attacks.1.attacks.0.range_feet"),
        ("swamp_termite", "attacks.1.attacks.0.range_feet"),
        ("oil_beetle", "attacks.0.attacks.1.range_feet"),
    ]

    @pytest.mark.parametrize(("template_id", "path"), UNRANGED)
    def test_an_attack_that_looks_ranged_without_a_stated_range_records_why(self, template_id, path):
        template = load_monsters().get(template_id)
        _, routine, _, attack, _ = path.split(".")
        assert template.attacks[int(routine)].attacks[int(attack)].range_feet is None
        assert path in template.overrides_applied, "an override's reason explains the missing range"

    def test_the_white_apes_thrown_rock_has_no_range_because_its_entry_gives_none(self):
        ape = load_monsters().get("ape_white")
        assert ape.attacks[1].attacks[0].name == "thrown rock"
        assert ape.attacks[1].attacks[0].range_feet is None
        assert "range" not in (SRD / "Ape%2C_White.md").read_text(encoding="utf-8").lower()

    def test_only_the_manticores_spikes_are_small_missiles(self):
        small = [
            (template.id, attack.name)
            for template in load_monsters().monsters
            for routine in template.attacks
            for attack in routine.attacks
            if attack.small_missile
        ]
        assert small == [("manticore", "tail spike")]

    def test_a_range_is_bounded(self):
        with pytest.raises(ValueError):
            MonsterAttack(name="rock", damage="1d6", range_feet=0)
        with pytest.raises(ValueError):
            MonsterAttack(name="rock", damage="1d6", range_feet=1001)

    def test_a_small_missile_needs_a_range(self):
        with pytest.raises(ValueError):
            MonsterAttack(name="spike", damage="1d6", small_missile=True)


class TestTheSupply:
    def test_the_manticores_spikes_have_the_supply_its_entry_gives(self):
        text = (SRD / "Manticore.md").read_text(encoding="utf-8")
        match = re.search(r"(\d+) in total; (\d+) regrow each day", text)
        assert match is not None
        supply = load_monsters().get("manticore").attacks[1].attacks[0].supply
        assert supply == MissileSupply(total=int(match[1]), regrows_per_day=int(match[2]))

    def test_no_other_attack_has_a_supply(self):
        supplied = [
            template.id
            for template in load_monsters().monsters
            for routine in template.attacks
            for attack in routine.attacks
            if attack.supply is not None
        ]
        assert supplied == ["manticore"]

    def test_a_supply_needs_a_range(self):
        with pytest.raises(ValueError):
            MonsterAttack(name="spike", damage="1d6", supply=MissileSupply(total=4))

    def test_a_template_gives_a_supply_to_one_attack_at_most(self):
        manticore = load_monsters().get("manticore")
        spikes = manticore.attacks[1]
        with pytest.raises(ValueError):
            manticore.model_validate({**manticore.model_dump(), "attacks": [spikes.model_dump(), spikes.model_dump()]})

    def test_a_spawned_manticore_has_spent_nothing(self):
        manticore = spawn_monster(load_monsters().get("manticore"), id="m-1", stream=RngStreams(1).get("spawn"))
        assert (manticore.missiles_spent, manticore.missiles_day) == (0, 0)

    def test_spending_more_than_the_supply_is_refused(self):
        manticore = spawn_monster(load_monsters().get("manticore"), id="m-1", stream=RngStreams(1).get("spawn"))
        with pytest.raises(ValueError):
            manticore.missiles_spent = 25
        goblin = spawn_monster(load_monsters().get("goblin"), id="g-1", stream=RngStreams(1).get("spawn"))
        with pytest.raises(ValueError):
            goblin.missiles_spent = 1

    def test_a_save_from_2_16_0_loads_with_nothing_spent(self):
        game = load_game(json.loads(SAVE_2_16_0.read_text(encoding="utf-8")))
        manticores = [monster for monster in game.monsters.values() if monster.template.id == "manticore"]
        assert manticores
        for manticore in manticores:
            assert (manticore.missiles_spent, manticore.missiles_day) == (0, 0)
            # The save carries the template it was spawned from, so the 2.16.0 manticore keeps its spikes unranged.
            assert manticore.template.attacks[1].attacks[0].range_feet is None


# ---------------------------------------------------------------------- resolution


class ShootPolicy:
    """A game's own policy: every living monster shoots one routine at one member."""

    def __init__(self, routine: int, target_index: int = 0) -> None:
        self.routine = routine
        self.target_index = target_index

    def choose(self, session, group, stream):
        target = session.party.living_members()[self.target_index]
        return [
            MonsterAction(monster_id=monster_id, kind="shoot", target_id=target.id, routine=self.routine)
            for monster_id in group.monster_ids
            if not has_condition(session.combatant(monster_id), Condition.DEAD)
        ]


class MeleePolicy:
    """A game's own policy: every living monster melees the first member with one routine."""

    def __init__(self, routine: int) -> None:
        self.routine = routine

    def choose(self, session, group, stream):
        target = session.party.living_members()[0]
        return [
            MonsterAction(monster_id=monster_id, kind="melee", target_id=target.id, routine=self.routine)
            for monster_id in group.monster_ids
            if not has_condition(session.combatant(monster_id), Condition.DEAD)
        ]


class HoldPolicy:
    """A game's own policy: every monster holds."""

    def choose(self, session, group, stream):
        return [MonsterAction(monster_id=monster_id, kind="hold") for monster_id in group.monster_ids]


def _far_delve() -> Adventure:
    """One level of a dungeon `delve`: a 10' corridor 260' long, with the entrance at its west end.

    From the entrance the party sees 250' down the corridor, past the cyclops's 200' rock, so a group spawned at any
    distance up to 250' opens there, and the formation is two wide, as in `battle_session`'s default corridor.
    """
    edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 26)}
    level = LevelSpec(number=1, width=26, height=1, entrance=(0, 0), edges=edges)
    delve = DungeonSpec(id="delve", name="The Delve", levels=(level,))
    return Adventure(name="A", town=TownSpec(name="Startingdale", travel_turns={"delve": 1}), dungeons=(delve,))


def _shooting(template_id: str, *, count: int = 1, distance: int = 60, seed: int = 5, routine: int = 1, target=0):
    session = battle_session(template_id, count=count, distance=distance, seed=seed, adventure=_far_delve())
    assert session.mode is SessionMode.BATTLE
    for member in session.party.members:
        # Enough hit points to take a whole volley, so the attacks don't stop at the target's death.
        member.max_hp = member.current_hp = 400
    session.action_policies[session.encounter.groups[0].id] = ShootPolicy(routine, target)
    return session


def _group_monsters(session) -> list:
    return [session.monsters[monster_id] for monster_id in session.encounter.groups[0].monster_ids]


def _hold(session) -> list:
    result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
    assert result.accepted
    return list(result.events)


def _monster_rolls(session, events) -> list[AttackRolledEvent]:
    return [event for event in events if isinstance(event, AttackRolledEvent) and event.attacker_id in session.monsters]


def _attach(session, target_id: str, definition: EffectDefinition) -> None:
    effect, _ = session.ledger.attach(
        definition, target_id, clock=session.clock, allocator=session.allocator, registry=session.registry()
    )
    assert effect is not None


class TestAShot:
    def test_a_manticore_throws_six_spikes_from_60_feet_with_no_range_modifier(self):
        session = _shooting("manticore")
        manticore = _group_monsters(session)[0]

        rolls = _monster_rolls(session, _hold(session))

        assert [event.attack_name for event in rolls] == ["tail spike"] * 6
        assert all(event.modifier == 0 for event in rolls if event.roll is not None)
        assert manticore.missiles_spent == 6
        assert session.encounter.groups[0].distance_feet == 60, "the group shoots from where it stands"

    def test_the_spikes_run_out_after_24_and_regrow_2_each_day(self):
        session = _shooting("manticore", distance=120)
        manticore = _group_monsters(session)[0]
        for _ in range(4):
            assert len(_monster_rolls(session, _hold(session))) == 6
        assert manticore.missiles_spent == 24

        assert _monster_rolls(session, _hold(session)) == [], "a manticore with no spikes left makes no shot"

        assert session.execute(AdvanceTime(n=1, unit=TimeUnit.DAY)).accepted
        assert [event.attack_name for event in _monster_rolls(session, _hold(session))] == ["tail spike"] * 2
        assert manticore.missiles_spent == 24

    def test_a_skipped_shot_draws_nothing(self):
        """A blind giant's shot is skipped, and the round draws what it would if the giant had held."""
        outcomes = []
        for policy in (ShootPolicy(1), HoldPolicy()):
            session = _shooting("stone_giant", distance=120)
            session.action_policies[session.encounter.groups[0].id] = policy
            giant = _group_monsters(session)[0]
            _attach(session, giant.id, EffectDefinition(kind="test_blind", condition=Condition.BLIND))
            events = _hold(session)
            assert _monster_rolls(session, events) == []
            outcomes.append(
                (
                    [event.model_dump(mode="json") for event in events],
                    save_game(session)["payload"]["run"]["rng_streams"],
                )
            )
        assert outcomes[0] == outcomes[1]

    @pytest.mark.parametrize(("template_id", "routine", "distance"), [("cyclops", 1, 210), ("spitting_cobra", 0, 10)])
    def test_no_shot_past_the_range(self, template_id, routine, distance):
        session = _shooting(template_id, distance=distance, routine=routine)
        session.action_policies[session.encounter.groups[0].id] = ShootPolicy(routine)

        assert _monster_rolls(session, _hold(session)) == []

    def test_no_shot_at_an_invisible_member(self):
        session = _shooting("cyclops", distance=60)
        member = session.party.living_members()[0]
        _attach(session, member.id, EffectDefinition(kind="test_invisible", condition=Condition.INVISIBLE))

        assert _monster_rolls(session, _hold(session)) == []

    def test_a_weakened_giant_throws_no_boulder(self):
        session = _shooting("frost_giant", distance=60)
        giant = _group_monsters(session)[0]
        _attach(session, giant.id, EffectDefinition(kind="test_weak", condition=Condition.WEAKENED))

        assert _monster_rolls(session, _hold(session)) == []

    def test_a_melee_routine_is_no_shot(self):
        session = _shooting("cyclops", distance=60, routine=0)

        assert _monster_rolls(session, _hold(session)) == []

    def test_every_giant_of_the_group_throws_not_only_the_front_rank(self):
        session = _shooting("hill_giant", count=1)  # a template with no ranged routine shoots nothing
        assert _monster_rolls(session, _hold(session)) == []

        session = _shooting("cloud_giant", count=4, distance=100)
        rolls = _monster_rolls(session, _hold(session))
        assert len({event.attacker_id for event in rolls}) == 4
        front = group_front_rank(session, session.encounter.groups[0].id)
        assert len(front) < 4, "precondition: the corridor fits fewer than four giants abreast"

    def test_protection_from_normal_missiles_stops_spikes_but_not_boulders(self):
        ward = EffectDefinition(kind="test_ward", modifiers=(ModifierSpec(kind="missile_immunity_nonmagical"),))
        for template_id, blocked in (("manticore", True), ("stone_giant", False)):
            for seed in range(20):
                session = _shooting(template_id, seed=seed)
                member = session.party.living_members()[0]
                _attach(session, member.id, ward)
                events = _hold(session)
                if any(event.code in HIT_CODES for event in _monster_rolls(session, events)):
                    break
            else:
                pytest.fail(f"precondition: no {template_id} hit in 20 seeds")
            damage = [event for event in events if isinstance(event, DamageDealtEvent) and event.target_id == member.id]
            assert bool(damage) is not blocked

    def test_a_boulder_rolls_against_a_sleeping_member(self):
        session = _shooting("stone_giant")
        member = session.party.living_members()[0]
        _attach(session, member.id, EffectDefinition(kind="test_asleep", condition=Condition.ASLEEP))

        rolls = _monster_rolls(session, _hold(session))

        assert [event.code for event in rolls] != ["combat.attack.auto_hit"]
        assert all(event.roll is not None for event in rolls), "only melee hits a helpless member automatically"


class TestAnOldSave:
    def test_a_manticore_from_a_2_16_0_save_throws_no_spikes(self):
        game = load_game(json.loads(SAVE_2_16_0.read_text(encoding="utf-8")))
        group = game.encounter.groups[0]
        game.action_policies[group.id] = ShootPolicy(1)

        assert _monster_rolls(game, _hold(game)) == [], "its template has no range, so it throws nothing from 60'"


class TestTheKernel:
    """`validate_attack` and `attack_roll` read a monster attack's `range_feet` as one limit with no bands."""

    @staticmethod
    def _giant_and_boulder():
        giant = spawn_monster(load_monsters().get("stone_giant"), id="giant-1", stream=RngStreams(2).get("spawn"))
        orc = spawn_monster(load_monsters().get("orc"), id="orc-1", stream=RngStreams(2).get("spawn"))
        return giant, orc, giant.template.attacks[1].attacks[0]

    @pytest.mark.parametrize("distance", [5, 30, 150, 300])
    def test_a_boulder_is_allowed_up_to_its_range(self, distance):
        giant, orc, boulder = self._giant_and_boulder()
        assert validate_attack(giant, orc, boulder, AttackContext(distance_feet=distance), ruleset=Ruleset()) == []

    def test_a_boulder_past_its_range_is_out_of_range(self):
        giant, orc, boulder = self._giant_and_boulder()
        rejections = validate_attack(giant, orc, boulder, AttackContext(distance_feet=310), ruleset=Ruleset())
        assert [rejection.code for rejection in rejections] == ["combat.attack.out_of_range"]

    def test_a_melee_attack_past_5_feet_is_still_out_of_reach(self):
        giant, orc, _ = self._giant_and_boulder()
        weapon = giant.template.attacks[0].attacks[0]
        rejections = validate_attack(giant, orc, weapon, AttackContext(distance_feet=30), ruleset=Ruleset())
        assert [rejection.code for rejection in rejections] == ["combat.attack.out_of_reach"]

    @pytest.mark.parametrize("distance", [10, 290])
    def test_a_boulder_takes_no_range_modifier(self, distance):
        giant, orc, boulder = self._giant_and_boulder()
        rolled = attack_roll(
            giant,
            orc,
            boulder,
            context=AttackContext(distance_feet=distance),
            ruleset=Ruleset(),
            stream=RngStreams(4).get(COMBAT_STREAM),
        )
        assert rolled.modifier == 0


# ---------------------------------------------------------------------- the default policy


def _default(template_id: str, *, count: int = 1, distance: int = 60, seed: int = 5):
    session = battle_session(template_id, count=count, distance=distance, seed=seed, adventure=_far_delve())
    assert session.mode is SessionMode.BATTLE
    for member in session.party.members:
        member.max_hp = member.current_hp = 400
    return session


def _moves(events) -> list[GroupMovedEvent]:
    return [event for event in events if isinstance(event, GroupMovedEvent)]


class TestTheDefaultPolicyShoots:
    @pytest.mark.parametrize(
        ("template_id", "names"),
        [
            ("cloud_giant", ["boulder"]),
            ("fire_giant", ["boulder"]),
            ("frost_giant", ["boulder"]),
            ("stone_giant", ["boulder"]),
            ("cyclops", ["rock"]),
            ("manticore", ["tail spike"] * 6),
        ],
    )
    def test_a_monster_with_a_ranged_routine_shoots_from_where_it_stands(self, template_id, names):
        session = _default(template_id)

        events = _hold(session)

        assert [event.attack_name for event in _monster_rolls(session, events)] == names
        assert _moves(events) == []
        assert session.encounter.groups[0].distance_feet == 60

    def test_every_monster_of_the_group_shoots_at_the_first_row(self):
        session = _default("frost_giant", count=4, distance=100)
        front = {member.id for member in session.party.members[:2]}

        rolls = _monster_rolls(session, _hold(session))

        assert len({event.attacker_id for event in rolls}) == 4
        assert {event.defender_id for event in rolls} <= front, "the members in front screen the members behind"

    def test_an_invisible_first_row_member_is_passed_over(self):
        session = _default("stone_giant", count=4, distance=100)
        first, second = session.party.members[:2]
        _attach(session, first.id, EffectDefinition(kind="test_invisible", condition=Condition.INVISIBLE))

        rolls = _monster_rolls(session, _hold(session))

        assert rolls and {event.defender_id for event in rolls} == {second.id}

    def test_a_giant_within_reach_swings_its_weapon(self):
        session = _default("stone_giant", distance=5)

        names = {event.attack_name for event in _monster_rolls(session, _hold(session))}

        assert names == {"weapon"}

    def test_a_group_out_of_range_closes(self):
        session = _default("cyclops", distance=240)

        events = _hold(session)

        assert _monster_rolls(session, events) == []
        assert _moves(events), "the cyclops closes"

    def test_a_manticore_out_of_spikes_closes(self):
        session = _default("manticore", distance=120)
        for _ in range(4):
            assert len(_monster_rolls(session, _hold(session))) == 6

        events = _hold(session)

        assert _monster_rolls(session, events) == []
        assert _moves(events), "the manticore closes"

    def test_a_blind_giant_closes(self):
        session = _default("cloud_giant")
        giant = _group_monsters(session)[0]
        _attach(session, giant.id, EffectDefinition(kind="test_blind", condition=Condition.BLIND))

        assert _moves(_hold(session))

    def test_the_cobra_closes_from_10_feet(self):
        cobra = _default("spitting_cobra", distance=10)
        events = _hold(cobra)
        assert _moves(events), "the cobra's spit reaches 6', so it closes from 10'"

    def test_a_manticore_from_a_2_16_0_save_closes(self):
        game = load_game(json.loads(SAVE_2_16_0.read_text(encoding="utf-8")))

        events = _hold(game)

        assert _moves(events), "its template has no range, so it closes as it did in 2.16.0"

    def test_the_draws_come_from_the_monster_action_stream_and_replay(self):
        def play():
            session = _default("frost_giant", count=3, distance=100, seed=9)
            return [event.model_dump(mode="json") for _ in range(3) for event in _hold(session)]

        assert play() == play()


# ---------------------------------------------------------------------- the attack event


class TestTheAttackEventSaysMissile:
    def test_a_monsters_shot_is_a_missile_and_its_line_says_so(self):
        session = _default("stone_giant")

        rolls = _monster_rolls(session, _hold(session))

        assert [(event.attack_name, event.missile) for event in rolls] == [("boulder", True)]
        assert " at range with boulder" in format_message(rolls[0])

    def test_a_monsters_blow_is_not(self):
        session = _default("stone_giant", distance=5)

        rolls = _monster_rolls(session, _hold(session))

        assert rolls and all(not event.missile for event in rolls)
        assert all(" at range " not in format_message(event) for event in rolls)

    @pytest.mark.parametrize(
        ("member_id", "distance", "expected"),
        [("character-0002", 40, ("Crossbow", True)), ("character-0001", 5, ("Sword", False))],
    )
    def test_a_members_shot_is_a_missile_and_a_blow_is_not(self, member_id, distance, expected):
        session = battle_session("goblin", count=2, distance=distance, seed=3)
        group = session.encounter.groups[0].id
        attack = BattleDeclaration(character_id=member_id, action="attack", target_group_id=group)
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(attack,))))
        assert result.accepted, [rejection.code for rejection in result.rejections]

        rolls = [
            event for event in result.events if isinstance(event, AttackRolledEvent) and event.attacker_id == member_id
        ]
        assert rolls and all((event.attack_name, event.missile) == expected for event in rolls)


class TestWithin5FeetARangedAttackIsABlow:
    """Missile attacks "Are possible when opponents are more than 5’ from one another", so within 5' a ranged
    attack is a blow in melee, as a thrown dagger is."""

    def test_the_cobras_spit_at_5_feet_hits_a_sleeping_member_automatically(self):
        session = _default("spitting_cobra", distance=5)
        session.action_policies[session.encounter.groups[0].id] = MeleePolicy(0)
        member = session.party.living_members()[0]
        _attach(session, member.id, EffectDefinition(kind="test_asleep", condition=Condition.ASLEEP))

        rolls = _monster_rolls(session, _hold(session))

        assert [(event.attack_name, event.code, event.missile) for event in rolls] == [
            ("spit", "combat.attack.auto_hit", False)
        ]

    def test_a_spit_at_5_feet_reads_as_a_blow(self):
        session = _default("spitting_cobra", distance=5, seed=2)
        session.action_policies[session.encounter.groups[0].id] = MeleePolicy(0)

        rolls = _monster_rolls(session, _hold(session))

        assert rolls and all(not event.missile and " at range " not in format_message(event) for event in rolls)

    def test_a_shoot_at_5_feet_is_skipped(self):
        session = _shooting("stone_giant", distance=5)

        assert _monster_rolls(session, _hold(session)) == []

    def test_spikes_thrown_in_melee_are_no_small_missiles(self):
        ward = EffectDefinition(kind="test_ward", modifiers=(ModifierSpec(kind="missile_immunity_nonmagical"),))
        for seed in range(20):
            session = _default("manticore", distance=5, seed=seed)
            session.action_policies[session.encounter.groups[0].id] = MeleePolicy(1)
            member = session.party.living_members()[0]
            _attach(session, member.id, ward)
            events = _hold(session)
            if any(event.code in HIT_CODES for event in _monster_rolls(session, events)):
                break
        else:
            pytest.fail("precondition: no spike hit in 20 seeds")
        assert [event for event in events if isinstance(event, DamageDealtEvent) and event.target_id == member.id]

    def test_the_kernel_reads_a_boulder_at_5_feet_as_melee(self):
        giant, orc, boulder = TestTheKernel._giant_and_boulder()
        orc.conditions = (*orc.conditions, ActiveCondition(condition=Condition.ASLEEP, effect_id="effect-9901"))
        rolled = attack_roll(
            giant,
            orc,
            boulder,
            context=AttackContext(distance_feet=5),
            ruleset=Ruleset(),
            stream=RngStreams(4).get(COMBAT_STREAM),
        )
        assert rolled.auto and not rolled.events[0].missile


class TestAMonsterThatCanReachAMemberThisRoundClosesAndSwings:
    """The default policy shoots when its close can't reach a member this round, or when the ranged routine's
    average damage is at least the melee routine's."""

    # Template, a distance inside one move, what it does there, a distance outside one move, what it does there.
    CASES = [
        ("cloud_giant", 40, ["weapon"], 60, ["boulder"]),
        ("fire_giant", 40, ["weapon"], 60, ["boulder"]),
        ("frost_giant", 40, ["weapon"], 60, ["boulder"]),
        ("stone_giant", 40, ["boulder"], 60, ["boulder"]),
        ("cyclops", 30, ["club"], 50, ["rock"]),
        ("manticore", 40, ["tail spike"] * 6, 60, ["tail spike"] * 6),
    ]

    @pytest.mark.parametrize(("template_id", "inside", "near", "outside", "far"), CASES)
    def test_inside_and_outside_one_move(self, template_id, inside, near, outside, far):
        for distance, names in ((inside, near), (outside, far)):
            session = _default(template_id, distance=distance)
            events = _hold(session)
            assert [event.attack_name for event in _monster_rolls(session, events)] == names, distance
            closed = names[0] in ("weapon", "club")
            assert bool(_moves(events)) is closed, "a monster that swings closed first, and one that shoots didn't"

    @pytest.mark.parametrize("distance", [10, 20])
    def test_the_cave_locust_closes_and_bites_rather_than_spitting(self, distance):
        session = _default("cave_locust", distance=distance)

        events = _hold(session)

        assert _moves(events)
        assert "spit" not in [event.attack_name for event in _monster_rolls(session, events)]

    def test_the_comparison_draws_nothing(self):
        """A giant that closes draws what a giant with no boulder would: the target pick and nothing else."""

        def play(template):
            session = _default("fire_giant", distance=40, seed=8)
            if template is not None:
                giant = _group_monsters(session)[0]
                object.__setattr__(giant, "template", template)
            events = _hold(session)
            return [event.model_dump(mode="json") for event in events], save_game(session)["payload"]["run"][
                "rng_streams"
            ]

        fire = load_monsters().get("fire_giant")
        no_boulder = fire.model_copy(update={"attacks": fire.attacks[:1]})
        assert play(None) == play(no_boulder)


class TestTheLocustsSpitIsRolledAgainstAC9:
    """The cave locust's page: "Target treated as AC 9 [10]" (#574)."""

    def test_the_data_sets_the_armour_class_from_the_page(self):
        text = (SRD / "Cave_Locust.md").read_text(encoding="utf-8")
        match = re.search(r"Target treated as AC (\d+) \[(\d+)\]", text)
        assert match is not None
        spit = load_monsters().get("cave_locust").attacks[2].attacks[0]
        assert spit.name == "spit"
        assert spit.target_ac == int(match[1]) == 19 - int(match[2])
        others = [
            template.id
            for template in load_monsters().monsters
            for routine in template.attacks
            for attack in routine.attacks
            if attack.target_ac is not None and template.id != "cave_locust"
        ]
        assert others == []

    def test_a_spit_at_a_shielded_member_rolls_against_ac_9_and_a_bite_against_the_shield(self):
        shield = EffectDefinition(kind="test_shield", modifiers=(ModifierSpec(kind="ac_set", value=2),))
        session = _shooting("cave_locust", distance=10, routine=2)
        member = session.party.living_members()[0]
        _attach(session, member.id, shield)

        spits = [event for event in _monster_rolls(session, _hold(session)) if event.roll is not None]

        assert spits and all(event.attack_name == "spit" and event.defender_ac == 9 for event in spits)

        bite = _default("cave_locust", distance=5)
        member = bite.party.living_members()[0]
        _attach(bite, member.id, shield)
        bite.action_policies[bite.encounter.groups[0].id] = MeleePolicy(0)
        bites = [event for event in _monster_rolls(bite, _hold(bite)) if event.roll is not None]
        assert bites and all(event.attack_name == "bite" and event.defender_ac <= 2 for event in bites)

    @pytest.mark.parametrize("value", [-11, 10])
    def test_an_armour_class_out_of_bounds_is_refused_at_load(self, value):
        with pytest.raises(ValueError):
            MonsterAttack(name="spit", target_ac=value)
        locust = load_monsters().get("cave_locust")
        data = locust.model_dump()
        data["attacks"][2]["attacks"][0]["target_ac"] = value
        with pytest.raises(ValueError):
            locust.model_validate(data)


SAVE_CYCLOPS_2_16_0 = Path(__file__).parent / "saves" / "cyclops_battle_2.16.0.json"
"""A battle against a cyclops at 5', saved by osrlib 2.16.0 before the first round."""


class TestTheCyclopssAttackPenalty:
    """The cyclops's page: "-2 penalty on all hit rolls, due to limited depth perception" (#575)."""

    def test_the_data_gives_the_penalty_from_the_page(self):
        text = (SRD / "Cyclops.md").read_text(encoding="utf-8")
        match = re.search(r"Attack penalty:\*\* (-\d+) penalty on all hit rolls", text)
        assert match is not None
        ability = load_monsters().get("cyclops").ability("attack_penalty")
        assert ability is not None and not ability.manual
        assert ability.params == {"attack_bonus": int(match[1])}

    @pytest.mark.parametrize(("distance", "routine", "name"), [(5, 0, "club"), (60, 1, "rock")])
    def test_every_attack_roll_takes_the_penalty(self, distance, routine, name):
        session = _default("cyclops", distance=distance)
        policy = MeleePolicy(routine) if distance == 5 else ShootPolicy(routine)
        session.action_policies[session.encounter.groups[0].id] = policy

        rolls = [event for event in _monster_rolls(session, _hold(session)) if event.roll is not None]

        assert rolls and all((event.attack_name, event.modifier) == (name, -2) for event in rolls)

    def test_a_cyclops_from_a_2_16_0_save_keeps_its_manual_penalty(self):
        game = load_game(json.loads(SAVE_CYCLOPS_2_16_0.read_text(encoding="utf-8")))
        cyclops = game.monsters[game.encounter.groups[0].monster_ids[0]]
        assert cyclops.template.ability("attack_penalty").manual

        rolls = [event for event in _monster_rolls(game, _hold(game)) if event.roll is not None]

        assert rolls and all(event.modifier == 0 for event in rolls), "the saved template leaves it to the referee"

    @pytest.mark.parametrize("value", [21, "two"])
    def test_a_penalty_that_play_cant_use_is_refused_at_load(self, value):
        cyclops = load_monsters().get("cyclops")
        data = cyclops.model_dump()
        data["abilities"][0]["params"] = {"attack_bonus": value}
        with pytest.raises(ValueError):
            cyclops.model_validate(data)

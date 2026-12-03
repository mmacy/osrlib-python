"""One action for each monster in a battle round, whatever its policy returns (issue #576).

The session resolves the first action other than a `close` that it carries out for a monster in a round, and skips
every later one by the same monster, drawing nothing. A `close` before a `melee` stays allowed, one action still rolls
every attack of the monster's routine, and *haste* on a monster doubles its attacks as the OSE SRD's Haste page says:
"Subjects may make double the normal number of attacks per round".
"""

from osrlib.core.effects import ActiveCondition, Condition, EffectDefinition, ModifierSpec, has_condition
from osrlib.core.events import AttackRolledEvent
from osrlib.crawl.battle import MonsterAction
from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound, SpawnMonsters
from osrlib.persistence import save_game
from test_battle import battle_session, hold_all, npc_battle_session, prepare_spell


class _Fixed:
    """A policy that returns the same actions every round."""

    def __init__(self, build):
        self.build = build

    def choose(self, session, group, stream):
        return self.build(session, group)


def _tough(session):
    for member in session.party.members:
        member.max_hp = member.current_hp = 900


def _attacks_by(events, monster_id):
    return [event for event in events if isinstance(event, AttackRolledEvent) and event.attacker_id == monster_id]


def _round(session):
    result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
    assert result.accepted, [rejection.code for rejection in result.rejections]
    return result


class TestRepeatedActions:
    def test_a_repeated_melee_resolves_once(self):
        session = battle_session("ogre", count=1, distance=5, seed=11)
        _tough(session)
        group = session.encounter.groups[0]
        ogre = group.monster_ids[0]
        target = session.party.members[0].id
        session.action_policies[group.id] = _Fixed(
            lambda s, g: [MonsterAction(monster_id=ogre, kind="melee", target_id=target)] * 3
        )
        assert len(_attacks_by(_round(session).events, ogre)) == 1

    def test_a_repeated_shoot_throws_one_volley(self):
        session = battle_session("manticore", count=1, distance=60, seed=11)
        _tough(session)
        group = session.encounter.groups[0]
        manticore = group.monster_ids[0]
        target = session.party.members[0].id
        session.action_policies[group.id] = _Fixed(
            lambda s, g: [MonsterAction(monster_id=manticore, kind="shoot", target_id=target, routine=1)] * 3
        )
        events = _round(session).events
        assert len(_attacks_by(events, manticore)) == 6
        assert session.combatant(manticore).missiles_spent == 6

    def test_one_action_rolls_every_attack_of_the_routine(self):
        session = battle_session("owl_bear", count=1, distance=5, seed=3)
        _tough(session)
        group = session.encounter.groups[0]
        bear = group.monster_ids[0]
        target = session.party.members[0].id
        session.action_policies[group.id] = _Fixed(
            lambda s, g: [MonsterAction(monster_id=bear, kind="melee", target_id=target)] * 2
        )
        routine = session.combatant(bear).template.attacks[0]
        assert len(_attacks_by(_round(session).events, bear)) == sum(attack.count for attack in routine.attacks) > 1

    def test_a_hold_spends_the_action(self):
        session = battle_session("ogre", count=1, distance=5, seed=11)
        _tough(session)
        group = session.encounter.groups[0]
        ogre = group.monster_ids[0]
        target = session.party.members[0].id
        session.action_policies[group.id] = _Fixed(
            lambda s, g: [
                MonsterAction(monster_id=ogre, kind="hold"),
                MonsterAction(monster_id=ogre, kind="melee", target_id=target),
            ]
        )
        assert _attacks_by(_round(session).events, ogre) == []

    def test_a_skipped_action_spends_nothing(self):
        session = battle_session("ogre", count=1, distance=5, seed=11)
        _tough(session)
        group = session.encounter.groups[0]
        ogre = group.monster_ids[0]
        target = session.party.members[0].id
        session.action_policies[group.id] = _Fixed(
            lambda s, g: [
                MonsterAction(monster_id=ogre, kind="breath"),  # an ogre has no breath weapon
                MonsterAction(monster_id=ogre, kind="melee", target_id=target),
            ]
        )
        assert len(_attacks_by(_round(session).events, ogre)) == 1

    def test_a_close_and_then_a_melee_both_resolve(self):
        session = battle_session("ogre", count=1, distance=20, seed=11)
        _tough(session)
        group = session.encounter.groups[0]
        ogre = group.monster_ids[0]
        target = session.party.members[0].id
        session.action_policies[group.id] = _Fixed(
            lambda s, g: [
                MonsterAction(monster_id=ogre, kind="close"),
                MonsterAction(monster_id=ogre, kind="melee", target_id=target),
                MonsterAction(monster_id=ogre, kind="melee", target_id=target),
            ]
        )
        events = _round(session).events
        assert group.distance_feet <= 5
        assert len(_attacks_by(events, ogre)) == 1

    def test_each_monster_of_the_group_keeps_its_own_action(self):
        session = battle_session("goblin", count=2, distance=5, seed=11)
        _tough(session)
        group = session.encounter.groups[0]
        target = session.party.members[0].id
        session.action_policies[group.id] = _Fixed(
            lambda s, g: [MonsterAction(monster_id=m, kind="melee", target_id=target) for m in g.monster_ids] * 2
        )
        events = _round(session).events
        assert [len(_attacks_by(events, monster_id)) for monster_id in group.monster_ids] == [1, 1]

    def test_the_monster_acts_again_next_round(self):
        session = battle_session("ogre", count=1, distance=5, seed=11)
        _tough(session)
        group = session.encounter.groups[0]
        ogre = group.monster_ids[0]
        target = session.party.members[0].id
        session.action_policies[group.id] = _Fixed(
            lambda s, g: [MonsterAction(monster_id=ogre, kind="melee", target_id=target)] * 2
        )
        assert len(_attacks_by(_round(session).events, ogre)) == 1
        assert len(_attacks_by(_round(session).events, ogre)) == 1

    def test_a_skipped_repeat_draws_nothing(self):
        def play(times):
            session = battle_session("ogre", count=1, distance=5, seed=11)
            _tough(session)
            group = session.encounter.groups[0]
            ogre = group.monster_ids[0]
            target = session.party.members[0].id
            session.action_policies[group.id] = _Fixed(
                lambda s, g: [MonsterAction(monster_id=ogre, kind="melee", target_id=target)] * times
            )
            _round(session)
            return save_game(session)

        assert play(1) == play(4)


class TestTheRoundsParts:
    def test_groups_that_act_in_different_parts_each_act_once(self):
        # Zombies always act last, so their turn is a part of its own after the goblins'.
        session = battle_session("zombie", count=1, distance=5, seed=11)
        _tough(session)
        assert session.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=5)).accepted
        assert len(session.encounter.groups) == 2
        target = session.party.members[0].id
        for group in session.encounter.groups:
            session.action_policies[group.id] = _Fixed(
                lambda s, g: [MonsterAction(monster_id=m, kind="melee", target_id=target) for m in g.monster_ids] * 2
            )
        events = _round(session).events
        for group in session.encounter.groups:
            for monster_id in group.monster_ids:
                assert len(_attacks_by(events, monster_id)) == 1


class TestHaste:
    def _hasted_ogre(self):
        session = battle_session("ogre", count=1, distance=60, seed=11)
        _tough(session)
        group = session.encounter.groups[0]
        ogre = group.monster_ids[0]
        caster = prepare_spell(session, "haste", level=5)
        cast = BattleDeclaration(
            character_id=caster, action="cast", spell_id="haste", spell_mode="haste", targets=(ogre,)
        )
        session.action_policies[group.id] = _Fixed(lambda s, g: [MonsterAction(monster_id=ogre, kind="hold")])
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(cast,))))
        assert result.accepted
        assert [effect.definition.kind for effect in session.ledger.active_on(ogre)] == ["haste"]
        group.distance_feet = 5
        return session, group, ogre

    def test_a_hasted_monster_makes_its_routine_twice(self):
        session, group, ogre = self._hasted_ogre()
        target = session.party.members[0].id
        session.action_policies[group.id] = _Fixed(
            lambda s, g: [MonsterAction(monster_id=ogre, kind="melee", target_id=target)] * 3
        )
        assert len(_attacks_by(_round(session).events, ogre)) == 2

    def test_a_hasted_manticore_throws_two_volleys(self):
        session = battle_session("manticore", count=1, distance=60, seed=11)
        _tough(session)
        group = session.encounter.groups[0]
        manticore = group.monster_ids[0]
        caster = prepare_spell(session, "haste", level=5)
        cast = BattleDeclaration(
            character_id=caster, action="cast", spell_id="haste", spell_mode="haste", targets=(manticore,)
        )
        session.action_policies[group.id] = _Fixed(lambda s, g: [MonsterAction(monster_id=manticore, kind="hold")])
        assert session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(cast,)))).accepted
        target = session.party.members[0].id
        session.action_policies[group.id] = _Fixed(
            lambda s, g: [MonsterAction(monster_id=manticore, kind="shoot", target_id=target, routine=1)]
        )
        events = _round(session).events
        assert len(_attacks_by(events, manticore)) == 12
        assert session.combatant(manticore).missiles_spent == 12

    @staticmethod
    def _hasted(template_id, distance, seed=11, npc=False):
        """A battle in which the party's *haste* is on the first monster or NPC, which is `distance` feet away."""
        if npc:
            session = npc_battle_session(distance=60)
            session.battle.monsters_hold_rounds = 0
        else:
            session = battle_session(template_id, count=1, distance=60, seed=seed)
        _tough(session)
        group = session.encounter.groups[-1]
        attacker = group.monster_ids[0]
        caster = prepare_spell(session, "haste", level=5)
        cast = BattleDeclaration(
            character_id=caster, action="cast", spell_id="haste", spell_mode="haste", targets=(attacker,)
        )
        session.action_policies[group.id] = _Fixed(lambda s, g: [MonsterAction(monster_id=attacker, kind="hold")])
        assert session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(cast,)))).accepted
        group.distance_feet = distance
        return session, group, attacker

    @staticmethod
    def _first_attack_fells(build, limit=20):
        """Find the round in which the attacker's first attack fells a target on 1 hit point.

        `build` returns a fresh `(session, attacker_id, target)`. Each try plays one more round with the target at
        full hit points first, so the dice differ, and then a round with the target on 1 hit point. It returns the
        session and the attacker's attacks of the first round in which its first attack hit the target and felled it.
        """
        for rounds_first in range(limit):
            session, attacker, target = build()
            for _ in range(rounds_first):
                _round(session)
            target.current_hp = 1
            attacks = _attacks_by(_round(session).events, attacker)
            first = attacks[0] if attacks else None
            if (
                first is not None
                and target.current_hp <= 0
                and (first.defender_id, first.code)
                == (
                    target.id,
                    "combat.attack.hit",
                )
            ):
                return session, attacks
        raise AssertionError("the first attack never felled the target")

    def _melee_build(self, *, listed_fallback=False, others_unseen=False):
        def build():
            session, group, ogre = self._hasted("ogre", distance=5)
            first, second = session.party.members[0], session.party.members[1]
            actions = [MonsterAction(monster_id=ogre, kind="melee", target_id=first.id)]
            if listed_fallback:
                actions.append(MonsterAction(monster_id=ogre, kind="melee", target_id=second.id))
            if others_unseen:
                for member in session.party.members[1:]:
                    member.conditions = (ActiveCondition(condition=Condition.INVISIBLE, effect_id="effect-9999"),)
            session.action_policies[group.id] = _Fixed(lambda s, g: actions)
            return session, ogre, first

        return build

    def test_a_second_melee_goes_to_the_next_member_in_reach(self):
        session, attacks = self._first_attack_fells(self._melee_build())
        members = session.party.members
        assert [attack.defender_id for attack in attacks] == [members[0].id, members[1].id]

    def test_a_listed_fallback_still_counts_as_spent(self):
        # The second attack is the session's to place, as a party member's is, and a later `melee` stays skipped.
        session, attacks = self._first_attack_fells(self._melee_build(listed_fallback=True))
        members = session.party.members
        assert [attack.defender_id for attack in attacks] == [members[0].id, members[1].id]

    def test_a_second_melee_finds_nobody_when_no_one_else_can_be_seen(self):
        session, attacks = self._first_attack_fells(self._melee_build(others_unseen=True))
        assert [attack.defender_id for attack in attacks] == [session.party.members[0].id]

    def test_a_second_volley_goes_to_the_next_member_of_the_first_row(self):
        def build():
            session, group, manticore = self._hasted("manticore", distance=60)
            first = session.party.members[0]
            session.action_policies[group.id] = _Fixed(
                lambda s, g: [MonsterAction(monster_id=manticore, kind="shoot", target_id=first.id, routine=1)]
            )
            return session, manticore, first

        session, attacks = self._first_attack_fells(build)
        members = session.party.members
        # The first volley stops at the spike that fells its target, and the second volley throws all six.
        assert [attack.defender_id for attack in attacks] == [members[0].id] + [members[1].id] * 6

    def test_a_hasted_npcs_second_shot_goes_to_the_next_member_of_the_first_row(self):
        def build():
            session, group, npc = self._hasted(None, distance=40, npc=True)
            first = session.party.members[0]
            session.action_policies[group.id] = _Fixed(
                lambda s, g: [MonsterAction(monster_id=npc, kind="npc_shoot", target_id=first.id)]
            )
            return session, npc, first

        session, attacks = self._first_attack_fells(build)
        members = session.party.members
        assert [attack.defender_id for attack in attacks] == [members[0].id, members[1].id]

    def test_the_retarget_changes_nothing_while_the_first_target_stands(self):
        # With the named target still standing, the second attack goes to it, as before the retarget rule.
        session, group, ogre = self._hasted("ogre", distance=5)
        first = session.party.members[0]
        session.action_policies[group.id] = _Fixed(
            lambda s, g: [MonsterAction(monster_id=ogre, kind="melee", target_id=first.id)]
        )
        attacks = _attacks_by(_round(session).events, ogre)
        assert [attack.defender_id for attack in attacks] == [first.id, first.id]

    def _second_routine_after(self, template_id, seed, condition):
        """Play a hasted monster's melee at the first member until a round leaves that member with `condition`.

        Every other member passes every save, so the condition stays on the first. Returns the member, and the
        monster's attacks of that round split into its first routine and the rest.
        """
        session, group, monster = self._hasted(template_id, distance=5, seed=seed)
        first = session.party.members[0]
        steady = EffectDefinition(kind="test_save_ward", modifiers=(ModifierSpec(kind="save_bonus", value=20),))
        for member in session.party.members[1:]:
            session.ledger.attach(
                steady, member.id, clock=session.clock, allocator=session.allocator, registry=session.registry()
            )
        session.action_policies[group.id] = _Fixed(
            lambda s, g: [MonsterAction(monster_id=monster, kind="melee", target_id=first.id)]
        )
        routine = sum(attack.count for attack in session.combatant(monster).template.attacks[0].attacks)
        for _ in range(6):
            attacks = _attacks_by(_round(session).events, monster)
            if has_condition(first, condition):
                return first, attacks[:routine], attacks[routine:]
        raise AssertionError("precondition: the first member gets the condition")

    def test_a_hasted_ghouls_second_routine_turns_from_the_member_it_paralysed(self):
        # The Ghoul page: "After paralysing a target, ghouls will attack others".
        # The first routine turns too, from the attack after the paralysing hit (#629).
        first, routine, rest = self._second_routine_after("ghoul", 1, Condition.PARALYSED)
        on_first = [attack.defender_id == first.id for attack in routine]
        assert on_first[0] and on_first == sorted(on_first, reverse=True), "the first routine turns once, if at all"
        assert rest and all(attack.defender_id != first.id for attack in rest)

    def test_a_hasted_petrifiers_second_attack_turns_from_the_member_it_turned_to_stone(self):
        first, routine, rest = self._second_routine_after("cockatrice", 3, Condition.PETRIFIED)
        assert [attack.defender_id for attack in routine] == [first.id]
        assert rest and all(attack.defender_id != first.id for attack in rest)

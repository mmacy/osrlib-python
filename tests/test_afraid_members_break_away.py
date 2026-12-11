"""Acceptance tests for issue 378: an afraid member of a group that isn't wholly afraid breaks away and runs.

The SRD's wand of fear says creatures in the cone "will flee from the wielder of the wand at maximum speed for 30
rounds", and the reversed *remove fear* "Causes a target within 120’ to flee for the duration". When a fear effect
catches only some of a group, the afraid members leave it as a new group, as turned members of a partly turned group
do (#168). The new group's living members are all shaken, so it retreats as a whole: it attacks no one, it moves away
in the monster block, a pursuit doesn't count it as a pursuer, and it ends the encounter routed. The members who fight
on keep the original group.
"""

import pytest

from osrlib.core.effects import ActiveCondition, Condition, has_condition
from osrlib.core.events import AttackRolledEvent, ConditionGainedEvent, SpellCastEvent, Visibility
from osrlib.core.items import MagicItemInstance
from osrlib.core.spells import MemorizedSpell, memorize_spells
from osrlib.core.tables import ReactionResult
from osrlib.crawl.commands import BattleDeclaration, EndEncounter, Evade, ResolveBattleRound, UseItem, Wait
from osrlib.crawl.encounter import EncounterGroup
from osrlib.crawl.events import (
    GroupMovedEvent,
    MonsterDefeatedEvent,
    MonsterFledEvent,
    MonstersLeftBehindEvent,
    PursuitEvent,
    SpellDeclaredEvent,
)
from osrlib.crawl.session import GameSession, SessionMode
from osrlib.persistence import load_game, save_game
from test_battle import battle_session, hold_all
from test_encounter import start
from test_pursuit_distances import corridor_session

CLERIC = "character-0003"
MAGIC_USER = "character-0004"
WAND_ID = "magic-item-9001"
PARTY_RATE = 120


def give_wand(session: GameSession, template_id: str = "wand_of_fear") -> None:
    session.member(MAGIC_USER).inventory.items.append(
        MagicItemInstance(instance_id=WAND_ID, template_id=template_id, identified=True, charges_remaining=5)
    )


def use_wand(group: EncounterGroup) -> BattleDeclaration:
    return BattleDeclaration(character_id=MAGIC_USER, action="use_item", item_id=WAND_ID, target_group_id=group.id)


def play(session: GameSession, *extra: BattleDeclaration) -> list:
    result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=extra)))
    assert result.accepted, result.rejections
    return list(result.events)


def afraid(session: GameSession) -> list[str]:
    return [
        monster_id
        for group in session.encounter.groups
        for monster_id in group.monster_ids
        if has_condition(session.combatant(monster_id), Condition.AFRAID)
    ]


def rosters(session: GameSession) -> list[list[str]]:
    return [group.monster_ids for group in session.encounter.groups]


def attacks_by(events, attacker_ids) -> list[AttackRolledEvent]:
    return [event for event in events if isinstance(event, AttackRolledEvent) and event.attacker_id in attacker_ids]


def frightened(events) -> list[str]:
    """The monsters and NPC adventurers that became afraid. A cone at 5' can catch a party member too."""
    return [
        event.target_id
        for event in events
        if isinstance(event, ConditionGainedEvent)
        and event.condition == "afraid"
        and not event.target_id.startswith("character-")
    ]


class TestInABattle:
    def test_the_issues_repro_the_afraid_goblin_runs_and_wounds_nobody(self):
        """Seed 6: the wand of fear frightens one of two goblins 30' away in round 1."""
        session = battle_session(count=2, distance=30, seed=6)
        give_wand(session)
        original = session.encounter.groups[0]

        events = play(session, use_wand(original))

        (goblin_id,) = frightened(events)
        assert len(session.encounter.groups) == 2
        runners = session.encounter.groups[1]
        assert rosters(session) == [[m for m in original.monster_ids if m != goblin_id], [goblin_id]]
        assert [event.group_id for event in events if isinstance(event, MonsterFledEvent)] == [runners.id]
        assert (runners.label, runners.label_plural) == (original.label, original.label_plural)
        assert not (runners.fleeing or runners.fled), "the group runs because it's afraid, not from morale"
        later = []
        for _ in range(4):
            if session.mode is not SessionMode.BATTLE:
                break
            later.extend(play(session))
        assert attacks_by(later, {goblin_id}) == [], "the afraid goblin wounds nobody"
        assert any(isinstance(event, GroupMovedEvent) and event.group_id == runners.id for event in later)

    def test_a_goblin_frightened_in_the_partys_magic_phase_doesnt_strike_later_that_round(self):
        """Seed 6, at 5': the party acts first, and the goblin that the wand frightens makes no attack that round."""
        session = battle_session(count=2, distance=5, seed=6)
        give_wand(session)
        original = session.encounter.groups[0]

        events = play(session, use_wand(original))

        (goblin_id,) = frightened(events)
        (other_id,) = [m for m in original.monster_ids if m != goblin_id]
        fear_at = next(
            i
            for i, event in enumerate(events)
            if isinstance(event, ConditionGainedEvent) and event.target_id == goblin_id
        )
        assert attacks_by(events[:fear_at], {goblin_id, other_id}) == [], "precondition: the party acted first"
        assert attacks_by(events[fear_at:], {other_id}), "precondition: the monster block ran after the wand"
        assert attacks_by(events, {goblin_id}) == []

    def test_cause_fear_on_one_goblin_splits_it_off(self):
        """Seed 1: a 2nd-level cleric casts *cause fear* at one of two goblins 30' away, and it fails its save."""
        session = battle_session(count=2, distance=30, seed=1)
        cleric = session.member(CLERIC)
        cleric.level = 2
        assert memorize_spells(
            cleric, cleric.definition, session.effective_spells, [MemorizedSpell(spell_id="remove_fear")]
        ).accepted
        goblin_id, other_id = session.encounter.groups[0].monster_ids
        cast = BattleDeclaration(
            character_id=CLERIC,
            action="cast",
            spell_id="remove_fear",
            spell_mode="frighten",
            reversed=True,
            targets=(goblin_id,),
        )

        events = play(session, cast)

        assert frightened(events) == [goblin_id]
        assert rosters(session) == [[other_id], [goblin_id]]
        assert attacks_by(events, {goblin_id}) == []

    def test_a_group_the_wand_frightens_whole_doesnt_split(self):
        """Seed 1: the wand frightens both goblins, so the group runs as a whole, as before."""
        session = battle_session(count=2, distance=30, seed=1)
        give_wand(session)
        group = session.encounter.groups[0]

        events = play(session, use_wand(group))

        assert frightened(events) == group.monster_ids
        assert rosters(session) == [group.monster_ids]
        assert not any(isinstance(event, MonsterFledEvent) for event in events)

    def test_turned_and_afraid_members_beside_one_that_fights_break_away_together(self):
        """Three goblins: one turned, one afraid, one neither. The two shaken goblins leave as one group."""
        session = battle_session(count=3, distance=60, seed=5)
        turned_id, afraid_id, steady_id = session.encounter.groups[0].monster_ids
        session.combatant(turned_id).conditions = (
            ActiveCondition(condition=Condition.TURNED, effect_id="effect-9998"),
        )
        session.combatant(afraid_id).conditions = (
            ActiveCondition(condition=Condition.AFRAID, effect_id="effect-9999"),
        )

        play(session)

        assert rosters(session) == [[steady_id], [turned_id, afraid_id]]

    def test_an_afraid_goblin_that_cant_move_breaks_away_and_lies_where_it_is(self):
        """Four goblins 40' away (seed 6): a wand of paralysation in round 1, then a wand of fear in round 2.

        The fear catches three goblins, one of them paralysed, and all three break away. The next round the two who
        can move run, and the paralysed goblin lies where it is, in a group of its own.
        """
        session = battle_session(count=4, distance=40, seed=6)
        give_wand(session, "wand_of_paralysation")
        session.member(MAGIC_USER).inventory.items.append(
            MagicItemInstance(
                instance_id="magic-item-9002", template_id="wand_of_fear", identified=True, charges_remaining=5
            )
        )
        original = session.encounter.groups[0]
        play(session, use_wand(original))
        fear = BattleDeclaration(
            character_id=MAGIC_USER, action="use_item", item_id="magic-item-9002", target_group_id=original.id
        )
        play(session, fear)
        stuck_id = "monster-0003"
        assert has_condition(session.combatant(stuck_id), Condition.PARALYSED), "precondition: paralysed in round 1"
        assert rosters(session) == [["monster-0002"], ["monster-0001", stuck_id, "monster-0004"]]
        assert not original.fleeing, "precondition: the goblin who isn't afraid stands its ground"
        runners = session.encounter.groups[1]
        at = runners.distance_feet

        # The cone caught the party's front rank too, and a frightened member can only retreat (#407).
        frightened = tuple(
            BattleDeclaration(character_id=member.id, action="move", move="retreat")
            for member in session.party.living_members()
            if has_condition(member, Condition.AFRAID)
        )
        events = play(session, *frightened)

        assert [event.source_group_id for event in events if isinstance(event, MonstersLeftBehindEvent)] == [runners.id]
        stuck = next(group for group in session.encounter.groups if group.monster_ids == [stuck_id])
        assert stuck.distance_feet == at
        assert runners.monster_ids == ["monster-0001", "monster-0004"] and runners.distance_feet > at

    def test_afraid_npc_adventurers_break_away_from_their_party(self):
        """Seed 3: four NPC adventurers 40' away, and the wand frightens three. Only the fourth fights on."""
        session = battle_session(npc=True, count=4, distance=40, seed=3)
        give_wand(session)
        party = session.encounter.groups[0]

        events = play(session, use_wand(party))

        shaken = frightened(events)
        steady = [npc_id for npc_id in party.monster_ids if npc_id not in shaken]
        assert shaken and steady, "precondition: the wand frightens some of the NPCs"
        assert rosters(session) == [steady, shaken]
        assert session.encounter.groups[1].label == party.label
        later = list(events[next(i for i, e in enumerate(events) if isinstance(e, MonsterFledEvent)) :])
        for _ in range(2):
            if session.mode is not SessionMode.BATTLE:
                break
            later.extend(play(session))
        assert attacks_by(later, set(shaken)) == []

    def test_the_player_view_shows_the_new_group_and_what_the_party_saw(self):
        """Seed 6: the view lists the new group with its member and its distance, and no more."""
        session = battle_session(count=2, distance=30, seed=6)
        give_wand(session)

        events = play(session, use_wand(session.encounter.groups[0]))

        (goblin_id,) = frightened(events)
        view = session.view(Visibility.PLAYER).encounter
        first, runners = view.groups
        assert [member.id for member in runners.members] == [goblin_id]
        assert (runners.count, runners.fleeing, runners.fled) == (1, False, False)
        # The goblin ran out of the light, so nobody sees it now, and the view shows no condition (#594).
        assert runners.seen_by == ()
        assert runners.visible_conditions == ()
        assert runners.distance_feet == session.encounter.groups[1].distance_feet
        assert goblin_id not in [member.id for member in first.members]
        assert "afraid" not in first.visible_conditions
        restored = load_game(save_game(session))
        assert [group.monster_ids for group in restored.encounter.groups] == rosters(session)

    def test_when_the_fear_ends_the_goblin_fights_on_as_a_group_of_its_own(self):
        """Seed 6: the goblin's fear ends before it gets away. It doesn't rejoin its old group, and it attacks again."""
        session = battle_session(count=2, distance=30, seed=6)
        give_wand(session)
        play(session, use_wand(session.encounter.groups[0]))
        (goblin_id,) = afraid(session)
        for effect in list(session.ledger.active_on(goblin_id)):
            session.ledger.release(effect.effect_id, session.registry())
        assert not has_condition(session.combatant(goblin_id), Condition.AFRAID), "precondition: the fear has ended"

        later = []
        for _ in range(6):
            if session.mode is not SessionMode.BATTLE:
                break
            later.extend(play(session))
            assert [goblin_id] in rosters(session), "the goblin stays in its own group"

        assert attacks_by(later, {goblin_id}), "the goblin closes and attacks as a group of its own"


class TestOutsideABattle:
    def test_an_afraid_orc_drops_out_of_the_chase_and_falls_behind(self):
        """Two orcs chase the party at 40' (seed 6), and the wand frightens one of them in the chase's second round.

        The party stands at the west end of a long corridor, so the orcs open 40' away.
        """
        session = corridor_session(seed=6)
        start(session, template_id="orc", count=2, distance=40, pinned_stance=ReactionResult.HOSTILE)
        give_wand(session)
        assert session.execute(Evade()).accepted and session.encounter.pursuit is not None
        orcs = session.encounter.groups[0]

        result = session.execute(UseItem(character_id=MAGIC_USER, item_id=WAND_ID, target_id=orcs.id))

        assert result.accepted
        (orc_id,) = frightened(result.events)
        (other_id,) = [m for m in orcs.monster_ids if m != orc_id]
        assert rosters(session) == [[other_id], [orc_id]]
        (step,) = [event for event in result.events if isinstance(event, PursuitEvent)]
        assert (step.code, step.gap_feet) == ("encounter.pursuit.round", 40), "the other orc keeps up the chase"
        assert [group.distance_feet for group in session.encounter.groups] == [40, 40 + PARTY_RATE]

        session.execute(Wait())

        assert [group.distance_feet for group in session.encounter.groups] == [40, 40 + 2 * PARTY_RATE]


def test_a_wholly_afraid_npc_party_declares_no_spell():
    """Seed 10: the wand frightens the lone NPC, a magic-user 50' away who would otherwise declare *magic missile*.

    A running side never acts on its declarations, so it declares nothing and posts no `SpellDeclaredEvent`.
    """
    session = battle_session(npc=True, count=1, distance=50, seed=10)
    give_wand(session)
    party = session.encounter.groups[0]
    assert frightened(play(session, use_wand(party))) == party.monster_ids, "precondition: the NPC is afraid"
    assert session.mode is SessionMode.BATTLE

    events = play(session)

    assert not any(isinstance(event, SpellDeclaredEvent) for event in events)
    assert not any(isinstance(event, SpellCastEvent) for event in events)


def test_an_npc_still_afraid_beside_its_party_declares_no_spell():
    """Seed 13: two NPCs 20' away, one afraid but still in its party's group, as in a battle saved before this rule.

    The afraid magic-user would declare a spell at the top of the round, before the monster block splits it off. It
    declares nothing, because an afraid NPC never acts on what its party's policy chooses for it.
    """
    session = battle_session(npc=True, count=2, distance=20, seed=13)
    party = session.encounter.groups[0]
    frightened_id = party.monster_ids[1]
    session.combatant(frightened_id).conditions = (
        ActiveCondition(condition=Condition.AFRAID, effect_id="effect-9998"),
    )

    events = play(session)

    assert [event.caster_id for event in events if isinstance(event, SpellDeclaredEvent)] == []
    assert [frightened_id] in rosters(session), "the monster block splits the afraid NPC off"


@pytest.mark.parametrize(
    ("afraid_count", "fled_groups", "routed"),
    [
        pytest.param(1, 1, 1, id="partly_afraid"),
        pytest.param(2, 0, 2, id="wholly_afraid"),
        pytest.param(0, 0, 0, id="nobody_afraid"),
    ],
)
def test_end_encounter_splits_off_afraid_members_it_finds_in_a_group(afraid_count, fled_groups, routed):
    """Two goblins in an encounter, with the first `afraid_count` afraid but not split off, as in an older save.

    `EndEncounter` splits a partly afraid group before it decides the outcomes, so the afraid goblin is routed. A
    group that's wholly afraid, or has nobody afraid, isn't split and gets no `MonsterFledEvent`.
    """
    session = corridor_session(seed=6)
    start(session, count=2, distance=30, pinned_stance=ReactionResult.INDIFFERENT)
    goblin_ids = session.encounter.groups[0].monster_ids
    for monster_id in goblin_ids[:afraid_count]:
        session.combatant(monster_id).conditions = (
            ActiveCondition(condition=Condition.AFRAID, effect_id="effect-9998"),
        )

    result = session.execute(EndEncounter(outcome="departed"))

    assert result.accepted
    kinds = [event.event_type for event in result.events if event.event_type in ("monster_fled", "monster_defeated")]
    assert kinds == ["monster_fled"] * fled_groups + ["monster_defeated"] * routed
    defeated = [event.monster_id for event in result.events if isinstance(event, MonsterDefeatedEvent)]
    assert defeated == goblin_ids[:afraid_count]

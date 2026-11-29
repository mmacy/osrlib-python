"""The monsters' side in a battle: the morale triggers it shares, and each group's place in the round's order."""

from crawl_fixtures import build_adventure, build_party
from osrlib.core.effects import kill
from osrlib.core.tables import ReactionResult
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.commands import (
    BattleDeclaration,
    EngageBattle,
    EnterDungeon,
    ResolveBattleRound,
    SessionMode,
    SpawnMonsters,
)
from osrlib.crawl.session import GameSession


def _battle(groups, *, seed=5, distance=40, ruleset=None) -> GameSession:
    """A battle against one group per `(template_id, count)` pair, all hostile and aware of the party."""
    session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=seed, ruleset=ruleset)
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


def _round(session):
    result = session.execute(ResolveBattleRound(declarations=_hold_all(session)))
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

        session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=3)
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

"""A monster's hit whose effect battle doesn't apply tells the referee (issue #500).

Battle applies six kinds of attack effect when a monster hits, and leaves the rest to the referee. A hit that carries
one of the rest emits a referee-visibility `HitEffectDueEvent` that names the monster, the target, the attack, and the
effect's tag, so the referee knows a ruling is due. The event draws nothing, and the player copy of the round leaves it
out, because naming `charm` or `curse` would tell the players what the hit does before the referee rules.
"""

import pytest

from osrlib.core.events import AttackRolledEvent, SavingThrowRolledEvent
from osrlib.crawl.battle import MonsterAction, group_front_rank
from osrlib.crawl.commands import ResolveBattleRound, SessionMode
from osrlib.crawl.events import HitEffectDueEvent, player_copy
from osrlib.data import load_monsters
from osrlib.messages import format_message
from test_battle import battle_session, hold_all

HIT_CODES = frozenset({"combat.attack.hit", "combat.attack.auto_hit"})


def _rounds_until(session, predicate, *, max_rounds: int = 12) -> list:
    """Resolve rounds in which the party holds until one round's events satisfy `predicate`, and return them."""
    for _ in range(max_rounds):
        assert session.mode is SessionMode.BATTLE, "precondition: the battle is still running"
        result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
        assert result.accepted
        events = list(result.events)
        if predicate(events):
            return events
    pytest.fail(f"precondition: no round met the condition in {max_rounds} rounds")


def _monster_hits(session, events) -> list[AttackRolledEvent]:
    return [
        event
        for event in events
        if isinstance(event, AttackRolledEvent) and event.code in HIT_CODES and event.attacker_id in session.monsters
    ]


class _SpellAttacks:
    """A policy of a game's own that has each sprite attack with its `spell` routine, as the default policy did
    before the sprites cursed together (#500)."""

    def choose(self, session, group, stream):
        front = group_front_rank(session, group.id)
        if not front:
            return []
        return [
            MonsterAction(monster_id=monster_id, kind="melee", target_id=front[0]) for monster_id in group.monster_ids
        ]


def _attacking_sprites(count: int):
    session = battle_session("sprite", count=count, distance=5, seed=2)
    session.action_policies[session.encounter.groups[0].id] = _SpellAttacks()
    return session


def _due(events) -> list[HitEffectDueEvent]:
    return [event for event in events if isinstance(event, HitEffectDueEvent)]


class TestAnEffectTheBattleLeavesToTheReferee:
    def test_each_sprite_hit_names_the_curse_the_referee_rules_on(self):
        session = _attacking_sprites(5)
        events = _rounds_until(session, lambda events: _monster_hits(session, events))

        hits = _monster_hits(session, events)
        due = _due(events)
        assert [(event.monster_id, event.target_id, event.attack_name, event.effect) for event in due] == [
            (hit.attacker_id, hit.defender_id, "spell", "curse") for hit in hits
        ]
        assert all(event.visibility == "referee" for event in due)
        # Each event follows the hit it belongs to.
        for hit, event in zip(hits, due, strict=True):
            assert events.index(event) > events.index(hit)

    def test_a_miss_names_no_effect(self):
        session = _attacking_sprites(1)
        events = _rounds_until(
            session,
            lambda events: (
                any(isinstance(event, AttackRolledEvent) and event.code == "combat.attack.missed" for event in events)
                and not _monster_hits(session, events)
            ),
        )
        assert not _due(events)

    @pytest.mark.parametrize(
        ("template_id", "effect"),
        [("rust_monster", "rusting"), ("giant_rat", "disease"), ("centipede_giant", "poison")],
    )
    def test_an_unapplied_kind_or_a_manual_ability_is_named(self, template_id, effect):
        """The rust monster's `rusting` is outside the six kinds, and the rat's disease and the centipede's poison
        abilities are `manual`, so battle applies none of them and names each one."""
        session = battle_session(template_id, count=1, distance=5, seed=3)
        events = _rounds_until(session, lambda events: _monster_hits(session, events))

        hits = _monster_hits(session, events)
        assert [event.effect for event in _due(events)] == [effect] * len(hits)
        assert not [
            event
            for event in events
            if isinstance(event, SavingThrowRolledEvent) and event.target_id in {hit.defender_id for hit in hits}
        ], "the session rolls no save for an effect it leaves to the referee"

    def test_an_effect_the_battle_applies_names_nothing(self):
        session = battle_session("ghoul", count=1, distance=5, seed=3)
        events = _rounds_until(session, lambda events: _monster_hits(session, events))
        assert not _due(events)

    def test_the_player_copy_leaves_the_event_out_and_the_referee_line_names_the_effect(self):
        session = _attacking_sprites(5)
        events = _rounds_until(session, lambda events: _due(events))
        event = _due(events)[0]

        assert player_copy(event) is None
        line = format_message(event)
        assert event.monster_id in line and event.target_id in line and "curse" in line
        assert not [copy for copy in map(player_copy, events) if copy is not None and "curse" in format_message(copy)]


class TestHullDamageIsNoRulingOnACreature:
    def test_a_giant_squid_names_its_constriction_and_not_its_hull_damage(self):
        session = battle_session("squid_giant", count=1, distance=5, seed=3)
        for member in session.party.members:
            member.max_hp = member.current_hp = 400
        events = _rounds_until(
            session,
            lambda events: any(hit.attack_name in ("large tentacle", "beak") for hit in _monster_hits(session, events)),
        )

        effects = {event.effect for event in _due(events)}
        assert "constriction" in effects
        assert not [effect for effect in effects if effect.endswith("_hull_damage")]

    def test_every_hull_tag_in_the_catalog_has_the_ending_the_rule_reads(self):
        tags = {
            kind
            for template in load_monsters().monsters
            for routine in template.attacks
            for attack in routine.attacks
            for kind in attack.effects
            if "hull" in kind
        }
        assert tags == {"1d10_hull_damage", "2_hull_damage", "6d6_hull_damage"}

"""An NPC adventurer casts the spells its policy picks, and a cast the rules refuse fizzles (issue 448).

`NpcPartyPolicy` picks a spell only when `validate_cast` accepts it with the targets and the distance the cast
resolves with. *Magic missile* takes one target per missile, and the OSE SRD's Magic Missile page says "Multiple
missiles may be directed at a single target", so an NPC aims every missile at the member it picked. An NPC
magic-user of 6th level or higher shoots three. A cast that a policy of your own declares and the rules refuse when
the round starts isn't declared, and the NPC keeps the copy (issue 468).
"""

import pytest

import positions_fixtures as pf
from osrlib.core.events import SpellCastEvent, SpellDisruptedEvent
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.battle import MonsterAction, NpcPartyPolicy
from osrlib.crawl.commands import EngageBattle, SessionMode, SpawnNpcParty
from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.events import SpellDeclaredEvent

DAMAGE_SPELLS = {"magic_missile", "fire_ball", "lightning_bolt"}
"""The built-in spells with an automated damage usage, the ones the policy casts at the party."""


class Logged:
    """A policy that remembers every action the default policy chose."""

    def __init__(self) -> None:
        self.default = NpcPartyPolicy()
        self.chosen: list[MonsterAction] = []

    def choose(self, session, group, stream):
        actions = self.default.choose(session, group, stream)
        self.chosen.extend(actions)
        return actions


def _long_corridor() -> Adventure:
    """The fixtures' corridor run out to 210', so from its west end, where the party enters, the party sees 200'."""
    edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 21)}
    level = LevelSpec(number=1, width=21, height=1, entrance=(0, 0), edges=edges)
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    return Adventure(name="A", town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}), dungeons=(crypt,))


def _npc_battle(seed: int, kind: str, distance: int):
    """A battle against an NPC party of `kind` at `distance`, or None when the seed doesn't open one."""
    game = pf.session(seed, adventure=_long_corridor())
    game.execute(SpawnNpcParty(party_kind=kind, distance_feet=distance))
    if game.mode is SessionMode.ENCOUNTER:
        game.execute(EngageBattle())
    if game.mode is not SessionMode.BATTLE or game.encounter.groups[0].distance_feet != distance:
        return None
    return game


def _missile_caster(distance: int):
    """A battle with an expert NPC of 6th level or higher whose only damage spell is *magic missile*."""
    for seed in pf.SEEDS:
        game = _npc_battle(seed, "expert", distance)
        if game is None:
            continue
        for npc_id in game.encounter.groups[0].monster_ids:
            npc = game.combatant(npc_id)
            damage = {copy.spell_id for copy in npc.memorized_spells} & DAMAGE_SPELLS
            if npc.level >= 6 and damage == {"magic_missile"}:
                return game, npc
    raise AssertionError("precondition: no seed fielded a magic-user of 6th level with magic missile")


def _copies(npc, spell_id: str) -> int:
    return sum(copy.spell_id == spell_id for copy in npc.memorized_spells)


def test_an_npc_of_6th_level_shoots_three_missiles_at_the_member_it_picked():
    game, npc = _missile_caster(30)
    before = _copies(npc, "magic_missile")

    events = pf.play(game)

    casts = [e for e in events if isinstance(e, SpellCastEvent) and e.caster_id == npc.id]
    assert len(casts) == 1
    assert casts[0].spell_id == "magic_missile"
    assert len(casts[0].target_ids) == 3
    assert len(set(casts[0].target_ids)) == 1
    assert _copies(npc, "magic_missile") == before - 1


def test_an_npc_out_of_range_of_its_only_spell_doesnt_declare_it():
    game, npc = _missile_caster(200)  # magic missile reaches 150'
    policy = Logged()
    game.action_policies[pf.group_id(game)] = policy

    events = pf.play(game)

    assert [e for e in events if isinstance(e, SpellDeclaredEvent) and e.caster_id == npc.id] == []
    assert [action.kind for action in policy.chosen if action.monster_id == npc.id] != ["npc_cast"]
    assert _copies(npc, "magic_missile") >= 1


def test_a_cast_past_range_when_the_round_starts_isnt_declared_and_keeps_the_copy():
    """A policy of your own that declares a cast `validate_cast` refuses when the round starts gets no declaration."""
    game, npc = _missile_caster(200)
    target = game.party.members[0].id
    before = _copies(npc, "magic_missile")

    class CastsPastRange:
        def choose(self, session, group, stream):
            return [
                MonsterAction(
                    monster_id=npc.id,
                    kind="npc_cast",
                    target_id=target,
                    spell_id="magic_missile",
                    spell_mode="missiles",
                )
            ]

    game.action_policies[pf.group_id(game)] = CastsPastRange()

    events = pf.play(game)

    assert not any(isinstance(e, SpellDeclaredEvent) and e.caster_id == npc.id for e in events)
    assert not any(isinstance(e, (SpellCastEvent, SpellDisruptedEvent)) and e.caster_id == npc.id for e in events)
    assert _copies(npc, "magic_missile") == before


@pytest.mark.parametrize(("kind", "distance"), [("basic", 30), ("expert", 30), ("expert", 200)])
def test_every_cast_the_default_policy_declares_resolves(kind, distance):
    """Over a few rounds against each party kind, every NPC cast the default policy chooses is declared and settles.

    A declared cast settles when the NPC casts it or the round disrupts or fizzles it. The party holds, so only the
    NPCs' own actions can change a check between the declaration and the cast. A fizzle can then only be at a target
    that died earlier in the round, with `magic.cast.unknown_target`. None of these seeds produces one, and
    `test_npc_stale_targets.py` covers that case.
    """
    played = 0
    for seed in pf.SEEDS:
        game = _npc_battle(seed, kind, distance)
        if game is None:
            continue
        played += 1
        policy = Logged()
        game.action_policies[pf.group_id(game)] = policy
        for _ in range(3):
            if game.mode is not SessionMode.BATTLE or not pf.able(game):
                break
            policy.chosen.clear()
            events = pf.play(game)
            declared = {e.caster_id for e in events if isinstance(e, SpellDeclaredEvent)}
            settled = {e.caster_id for e in events if isinstance(e, (SpellCastEvent, SpellDisruptedEvent))}
            fizzled = [e for e in events if isinstance(e, SpellDisruptedEvent) and e.code == "magic.cast.fizzled"]
            assert {e.reason for e in fizzled} <= {"magic.cast.unknown_target"}, (seed, fizzled)
            for action in policy.chosen:
                if action.kind == "npc_cast":
                    assert action.monster_id in declared and action.monster_id in settled, (seed, action)
        if played == 4:
            return
    raise AssertionError(f"precondition: only {played} seeds opened a battle")


def _cleric_and_wounded():
    """A basic NPC party with a cleric who has a cure memorized, and another NPC below half HP with a potion."""
    from osrlib.core.items import MagicItemInstance

    for seed in pf.SEEDS:
        game = _npc_battle(seed, "basic", 60)
        if game is None:
            continue
        npcs = [game.combatant(npc_id) for npc_id in game.encounter.groups[0].monster_ids]
        clerics = [n for n in npcs if any(copy.spell_id.startswith("cure_") for copy in n.memorized_spells)]
        others = [n for n in npcs if n.class_id != "cleric" and n.max_hp >= 4]
        if len(clerics) == 1 and others:
            wounded = others[0]
            wounded.current_hp = 1
            wounded.inventory.items.append(
                MagicItemInstance(instance_id="magic-item-9001", template_id="potion_of_healing")
            )
            return game, clerics[0], wounded
    raise AssertionError("precondition: no seed fielded a cleric with a cure and another member")


@pytest.mark.parametrize("condition", ["silenced", "confused"])
def test_a_wounded_npc_drinks_when_its_only_cleric_cant_cast_the_cure(condition):
    from osrlib.core.effects import Condition, grant_condition

    game, cleric, wounded = _cleric_and_wounded()
    grant_condition(cleric, Condition(condition), None)
    policy = Logged()
    game.action_policies[pf.group_id(game)] = policy

    pf.play(game)

    assert ("npc_drink", "magic-item-9001") in [
        (action.kind, action.item_id) for action in policy.chosen if action.monster_id == wounded.id
    ]
    assert not any(action.kind == "npc_cast" and action.monster_id == cleric.id for action in policy.chosen)


def test_a_wounded_npc_leaves_its_potion_while_the_cleric_cures():
    game, cleric, wounded = _cleric_and_wounded()
    policy = Logged()
    game.action_policies[pf.group_id(game)] = policy

    pf.play(game)

    assert [(a.kind, a.target_id) for a in policy.chosen if a.monster_id == cleric.id] == [("npc_cast", wounded.id)]
    assert not any(action.kind == "npc_drink" for action in policy.chosen)

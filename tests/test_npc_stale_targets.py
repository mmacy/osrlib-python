"""An NPC adventurer's action whose target died earlier in the round (issue 467).

NPC adventurers choose their actions when the round starts, and the target can change before the action comes up. A
declared cast whose target has died fizzles with a `SpellDisruptedEvent` at `magic.cast.fizzled`, with
`magic.cast.unknown_target` as its reason, and the NPC loses the memorized copy, as a party member's cast at a dead
monster does.
"""

import pytest

import positions_fixtures as pf
from osrlib.core.events import SpellCastEvent, SpellDisruptedEvent
from osrlib.core.spells import MemorizedSpell, memorize_spells
from osrlib.crawl.battle import MonsterAction
from osrlib.crawl.commands import EngageBattle, SessionMode, SpawnNpcParty
from osrlib.crawl.events import SpellDeclaredEvent
from osrlib.data import load_classes, load_spells


class Fixed:
    """A policy that takes the same actions every round."""

    def __init__(self, *actions: MonsterAction) -> None:
        self.actions = list(actions)

    def choose(self, session, group, stream):
        return list(self.actions)


def _cast(npc_id: str, target_id: str, spell_id: str = "magic_missile", mode: str = "missiles") -> MonsterAction:
    return MonsterAction(monster_id=npc_id, kind="npc_cast", target_id=target_id, spell_id=spell_id, spell_mode=mode)


def _memorize(npc, *spell_ids: str) -> None:
    """Give an arcane NPC these spells in its book and in memory, replacing what it had memorized."""
    npc.spell_book = tuple(dict.fromkeys([*npc.spell_book, *spell_ids]))
    memorize_spells(
        npc,
        load_classes().get(npc.class_id),
        load_spells(),
        [MemorizedSpell(spell_id=spell_id) for spell_id in spell_ids],
    )


def _copies(npc, spell_id: str = "magic_missile") -> int:
    return sum(copy.spell_id == spell_id for copy in npc.memorized_spells)


def _fizzles(events, caster_id: str) -> list[tuple[str, str, str | None]]:
    return [
        (event.code, event.spell_id, event.reason)
        for event in events
        if isinstance(event, SpellDisruptedEvent) and event.caster_id == caster_id
    ]


def _casts(events, caster_id: str) -> list[SpellCastEvent]:
    return [event for event in events if isinstance(event, SpellCastEvent) and event.caster_id == caster_id]


def _arcane_pair(kind: str, *, second_level: int, seed: int):
    """A battle at 60' against an NPC party of `kind` from `seed` on, and two arcane NPCs in it, or None.

    The second NPC is of `second_level` or higher. Each has one memorized *magic missile*.
    """
    game = pf.session(seed, roster=(pf.HILD, pf.WREN))
    game.execute(SpawnNpcParty(party_kind=kind, distance_feet=60))
    if game.mode is SessionMode.ENCOUNTER:
        game.execute(EngageBattle())
    if game.mode is not SessionMode.BATTLE or game.encounter.groups[0].distance_feet != 60:
        return None
    npcs = [game.combatant(npc_id) for npc_id in game.encounter.groups[0].monster_ids]
    arcane = [npc for npc in npcs if npc.class_id in ("magic_user", "elf")]
    second = next((npc for npc in arcane if npc.level >= second_level), None)
    first = next((npc for npc in arcane if npc is not second), None)
    if first is None or second is None:
        return None
    _memorize(first, "magic_missile")
    _memorize(second, "magic_missile")
    return game, first, second


def _stale_cast(kind: str, *, second_level: int, second_casts: bool):
    """Two NPCs aim *magic missile* at a member with 1 hit point, and the first one's missile kills them."""
    for seed in pf.SEEDS:
        built = _arcane_pair(kind, second_level=second_level, seed=seed)
        if built is None:
            continue
        game, first, second = built
        hild = game.party.members[0]
        hild.current_hp = 1
        actions = [_cast(first.id, hild.id)]
        if second_casts:
            actions.append(_cast(second.id, hild.id))
        game.action_policies[pf.group_id(game)] = Fixed(*actions)
        return game, first, second, hild
    raise AssertionError(f"precondition: no seed fielded two arcane NPCs in a {kind} party")


@pytest.mark.parametrize(
    ("kind", "level", "missiles"), [("basic", 1, 1), ("expert", 6, 3)], ids=["one_missile", "three_missiles"]
)
def test_a_declared_cast_at_a_member_who_died_first_fizzles_and_spends_the_copy(kind, level, missiles):
    game, first, second, hild = _stale_cast(kind, second_level=level, second_casts=True)
    assert second.level >= level

    events = pf.play(game)

    assert hild.current_hp <= 0, "precondition: the first missile killed the member"
    declared = [event.caster_id for event in events if isinstance(event, SpellDeclaredEvent)]
    assert declared == [first.id, second.id]
    assert len(_casts(events, first.id)) == 1
    assert _casts(events, second.id) == []
    assert _fizzles(events, second.id) == [("magic.cast.fizzled", "magic_missile", "magic.cast.unknown_target")]
    assert _copies(second) == 0


def test_the_fizzle_at_a_dead_member_takes_no_draw():
    """The battle where the second NPC holds draws exactly what the battle where its cast fizzles draws."""
    fizzled, _, second, _ = _stale_cast("basic", second_level=1, second_casts=True)
    held, *_ = _stale_cast("basic", second_level=1, second_casts=False)
    assert fizzled.master_seed == held.master_seed

    pf.play(fizzled)
    pf.play(held)

    assert pf.state_without_logs(fizzled)["rng_streams"] == pf.state_without_logs(held)["rng_streams"]
    assert _copies(second) == 0


def _cure_at_a_dying_npc():
    """A battle where Wren's *magic missile* kills a wounded NPC before the NPC cleric's declared cure on it.

    The NPCs use the default policy, so the cleric declares the cure at the most wounded NPC, who has 1 hit point.
    The party has to win initiative, so this takes the first seed where it does.
    """
    for seed in pf.SEEDS:
        game = pf.session(seed, roster=(pf.HILD, pf.WREN), spells={"Wren": ("magic_missile",)})
        game.execute(SpawnNpcParty(party_kind="basic", distance_feet=60))
        if game.mode is SessionMode.ENCOUNTER:
            game.execute(EngageBattle())
        if game.mode is not SessionMode.BATTLE or game.encounter.groups[0].distance_feet != 60:
            continue
        npcs = [game.combatant(npc_id) for npc_id in game.encounter.groups[0].monster_ids]
        clerics = [npc for npc in npcs if any(copy.spell_id == "cure_light_wounds" for copy in npc.memorized_spells)]
        others = [npc for npc in npcs if npc.class_id != "cleric" and npc.max_hp >= 4]
        if len(clerics) != 1 or not others:
            continue
        wounded = others[0]
        wounded.current_hp = 1
        wren = pf.named(game, "Wren")
        events = pf.play(
            game, pf.declare(wren, "cast", spell_id="magic_missile", spell_mode="missiles", targets=(wounded.id,))
        )
        if pf.monsters_first(game, events):
            continue
        return events, clerics[0], wounded
    raise AssertionError("precondition: no seed had the party win initiative against a cleric with a cure")


def test_a_cure_declared_at_an_npc_the_party_kills_first_fizzles():
    events, cleric, wounded = _cure_at_a_dying_npc()

    assert wounded.current_hp <= 0
    assert cleric.id in [event.caster_id for event in events if isinstance(event, SpellDeclaredEvent)]
    assert _casts(events, cleric.id) == []
    assert _fizzles(events, cleric.id) == [("magic.cast.fizzled", "cure_light_wounds", "magic.cast.unknown_target")]
    assert _copies(cleric, "cure_light_wounds") == 0

"""An NPC adventurer's action whose target died or turned invisible earlier in the round (issues 467 and 469).

NPC adventurers choose their actions when the round starts, and the target can change before the action comes up. A
declared cast whose target has died fizzles with a `SpellDisruptedEvent` at `magic.cast.fizzled`, with
`magic.cast.unknown_target` as its reason, and the NPC loses the memorized copy, as a party member's cast at a dead
monster does. The OSE SRD's Combat page says "the intended target (a specific monster, character, object, or area of
effect) must be visible to the caster", so a cast at a member who turned invisible fizzles with
`battle.declaration.invisible_target`, the code a party member's cast at an invisible target fizzles with. A shot or
a melee attack at an invisible member isn't made, by an NPC adventurer or by a monster, and takes no draw.
"""

import pytest

import positions_fixtures as pf
from osrlib.core.events import AttackRolledEvent, SpellCastEvent, SpellDisruptedEvent
from osrlib.core.spells import MemorizedSpell, memorize_spells
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.battle import MonsterAction
from osrlib.crawl.commands import EngageBattle, SessionMode, SpawnNpcParty
from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec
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

    assert pf.state_without_logs(fizzled)["run"]["rng_streams"] == pf.state_without_logs(held)["run"]["rng_streams"]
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


def _npc_kind(game, kind: str):
    """The first NPC of the group that can take an action of `kind` at Hild: a shooter or one in melee reach."""
    npcs = [game.combatant(npc_id) for npc_id in game.encounter.groups[0].monster_ids]
    if kind == "npc_cast":
        npc = next(npc for npc in npcs if npc.class_id in ("magic_user", "elf"))
        _memorize(npc, "magic_missile")
        return npc
    if kind == "npc_shoot":
        return next(
            npc
            for npc in npcs
            if any("bow" in w.template.id or w.template.id == "sling" for w in npc.inventory.wielded)
        )
    return npcs[0]


def _invisible_round(kind: str, *, invisible: bool):
    """A round in which one NPC acts at Hild, and Wren first casts *invisibility* on Hild when `invisible` is set.

    The party has to act first, so this takes the first seed where it wins initiative. With `invisible` off, Wren
    holds, and the round is the control. A shot or a cast comes from 60', and a melee attack from 5'.
    """
    distance = 5 if kind == "melee" else 60
    for seed in pf.SEEDS:
        game = pf.session(seed, roster=(pf.HILD, pf.WREN), spells={"Wren": ("invisibility",)})
        game.execute(SpawnNpcParty(party_kind="basic", distance_feet=distance))
        if game.mode is SessionMode.ENCOUNTER:
            game.execute(EngageBattle())
        if game.mode is not SessionMode.BATTLE or game.encounter.groups[0].distance_feet != distance:
            continue
        try:
            npc = _npc_kind(game, kind)
        except StopIteration:
            continue
        hild, wren = pf.named(game, "Hild"), pf.named(game, "Wren")
        action = (
            _cast(npc.id, hild) if kind == "npc_cast" else MonsterAction(monster_id=npc.id, kind=kind, target_id=hild)
        )
        game.action_policies[pf.group_id(game)] = Fixed(action)
        declared = (
            (pf.declare(wren, "cast", spell_id="invisibility", spell_mode="invisibility", targets=(hild,)),)
            if invisible
            else ()
        )
        events = pf.play(game, *declared)
        if pf.monsters_first(game, events):
            continue
        return game, npc, events
    raise AssertionError(f"precondition: no seed had the party win initiative for a {kind}")


@pytest.mark.parametrize("kind", ["npc_cast", "npc_shoot", "melee"])
def test_the_control_round_has_the_npc_act_at_a_visible_member(kind):
    game, npc, events = _invisible_round(kind, invisible=False)

    if kind == "npc_cast":
        assert len(_casts(events, npc.id)) == 1
    else:
        assert pf.attacks_by(events, npc.id)


def test_a_cast_at_a_member_who_turned_invisible_fizzles_and_spends_the_copy():
    game, npc, events = _invisible_round("npc_cast", invisible=True)

    assert _casts(events, npc.id) == []
    assert _fizzles(events, npc.id) == [("magic.cast.fizzled", "magic_missile", "battle.declaration.invisible_target")]
    assert _copies(npc) == 0


@pytest.mark.parametrize("kind", ["npc_shoot", "melee"])
def test_a_shot_or_blow_at_a_member_who_turned_invisible_isnt_made(kind):
    game, npc, events = _invisible_round(kind, invisible=True)

    assert pf.attacks_by(events, npc.id) == []
    assert not any(
        isinstance(event, AttackRolledEvent) and event.defender_id == pf.named(game, "Hild") for event in events
    )


@pytest.mark.parametrize("kind", ["npc_shoot", "melee"])
def test_a_skipped_shot_or_blow_takes_no_draw(kind):
    """The round with the skipped action draws what the same round draws when the NPC holds instead."""
    skipped, npc, _ = _invisible_round(kind, invisible=True)
    held = pf.session(skipped.master_seed, roster=(pf.HILD, pf.WREN), spells={"Wren": ("invisibility",)})
    held.execute(SpawnNpcParty(party_kind="basic", distance_feet=skipped.encounter.groups[0].distance_feet))
    if held.mode is SessionMode.ENCOUNTER:
        held.execute(EngageBattle())
    hild, wren = pf.named(held, "Hild"), pf.named(held, "Wren")
    held.action_policies[pf.group_id(held)] = Fixed(MonsterAction(monster_id=npc.id, kind="hold"))
    pf.play(held, pf.declare(wren, "cast", spell_id="invisibility", spell_mode="invisibility", targets=(hild,)))

    assert pf.state_without_logs(skipped)["run"]["rng_streams"] == pf.state_without_logs(held)["run"]["rng_streams"]


def test_a_goblin_whose_policy_names_an_invisible_member_doesnt_attack():
    """A policy of your own that aims a goblin's melee at an invisible member gets no attack."""
    game = pf.battle(roster=(pf.HILD, pf.WREN), distance=5, spells={"Wren": ("invisibility",)})
    hild, wren = pf.named(game, "Hild"), pf.named(game, "Wren")
    pf.hold_monsters(game)
    pf.play(game, pf.declare(wren, "cast", spell_id="invisibility", spell_mode="invisibility", targets=(hild,)))
    goblins = game.encounter.groups[0].monster_ids
    game.action_policies[pf.group_id(game)] = Fixed(
        *(MonsterAction(monster_id=goblin, kind="melee", target_id=hild) for goblin in goblins)
    )

    events = pf.play(game)

    assert pf.monster_attacks(game, events) == []


def test_an_npc_cleric_doesnt_cure_an_invisible_npc():
    """The default policy's cure passes over a wounded NPC who is invisible, and the NPC drinks its potion."""
    from osrlib.core.effects import Condition, grant_condition
    from test_npc_spell_picks import Logged, _cleric_and_wounded

    game, cleric, wounded = _cleric_and_wounded()
    grant_condition(wounded, Condition.INVISIBLE, None)
    policy = Logged()
    game.action_policies[pf.group_id(game)] = policy

    pf.play(game)

    assert not any(action.kind == "npc_cast" and action.target_id == wounded.id for action in policy.chosen)
    assert ("npc_drink", "magic-item-9001") in [
        (action.kind, action.item_id) for action in policy.chosen if action.monster_id == wounded.id
    ]


def _one_caster(*, seed_from: int = 0):
    """A battle at 60' against a basic NPC party with one arcane NPC who has one memorized *magic missile*."""
    for seed in range(seed_from, pf.SEEDS.stop):
        built = _arcane_pair("basic", second_level=1, seed=seed)
        if built is not None:
            game, caster, _ = built
            return game, caster
    raise AssertionError("precondition: no seed fielded an arcane NPC")


@pytest.mark.parametrize(
    ("condition", "on_caster"),
    [("dead", False), ("invisible", False), ("weakened", True), ("silenced", True)],
    ids=["target_dead", "target_invisible", "caster_weakened", "caster_silenced"],
)
def test_a_cast_the_rules_refuse_when_the_round_starts_isnt_declared(condition, on_caster):
    """A policy of your own that declares such a cast gets no declaration, no fizzle, and no draw, and the copy stays.

    A party member's cast in the same state is refused before the round, and the member keeps the spell (#468).
    """
    from osrlib.core.effects import Condition, grant_condition

    def build(cast: bool):
        game, caster = _one_caster()
        hild = game.party.members[0]
        if condition == "dead":
            hild.current_hp = 0
        grant_condition(caster if on_caster else hild, Condition(condition), None)
        action = _cast(caster.id, hild.id) if cast else MonsterAction(monster_id=caster.id, kind="hold")
        game.action_policies[pf.group_id(game)] = Fixed(action)
        return game, caster

    game, caster = build(cast=True)
    control, _ = build(cast=False)

    events = pf.play(game)
    pf.play(control)

    assert [event for event in events if isinstance(event, SpellDeclaredEvent)] == []
    assert _fizzles(events, caster.id) == []
    assert _casts(events, caster.id) == []
    assert _copies(caster) == 1
    assert pf.state_without_logs(game)["run"]["rng_streams"] == pf.state_without_logs(control)["run"]["rng_streams"]


def _cleric_and_two_wounded():
    """A basic NPC party with one cleric who has a cure memorized, and two other NPCs that can be wounded.

    Each of the two gets 1 hit point and a potion of healing. The first is the more wounded of the two.
    """
    from osrlib.core.items import MagicItemInstance

    for seed in pf.SEEDS:
        game = pf.session(seed, roster=(pf.HILD, pf.WREN))
        game.execute(SpawnNpcParty(party_kind="basic", distance_feet=60))
        if game.mode is SessionMode.ENCOUNTER:
            game.execute(EngageBattle())
        if game.mode is not SessionMode.BATTLE or game.encounter.groups[0].distance_feet != 60:
            continue
        npcs = [game.combatant(npc_id) for npc_id in game.encounter.groups[0].monster_ids]
        clerics = [npc for npc in npcs if any(copy.spell_id == "cure_light_wounds" for copy in npc.memorized_spells)]
        others = sorted((npc for npc in npcs if npc.class_id != "cleric" and npc.max_hp >= 4), key=lambda n: -n.max_hp)
        if len(clerics) != 1 or len(others) < 2 or others[0].max_hp == others[1].max_hp:
            continue
        worse, better = others[0], others[1]
        for number, npc in enumerate((worse, better)):
            npc.current_hp = 1
            npc.inventory.items.append(
                MagicItemInstance(instance_id=f"magic-item-900{number}", template_id="potion_of_healing")
            )
        return game, clerics[0], worse, better
    raise AssertionError("precondition: no seed fielded a cleric with a cure and two other NPCs")


def test_the_cleric_cures_the_most_wounded_npc_it_can_see():
    """When the most wounded NPC is invisible, the cleric cures the most wounded one it can see.

    A cure is cast in the group that round, so neither wounded NPC drinks its potion.
    """
    from osrlib.core.effects import Condition, grant_condition
    from test_npc_spell_picks import Logged

    game, cleric, worse, better = _cleric_and_two_wounded()
    grant_condition(worse, Condition.INVISIBLE, None)
    policy = Logged()
    game.action_policies[pf.group_id(game)] = policy

    pf.play(game)

    chosen = [(action.monster_id, action.kind, action.target_id or action.item_id) for action in policy.chosen]
    assert (cleric.id, "npc_cast", better.id) in chosen
    assert not any(target == worse.id for _, _, target in chosen)
    assert not any(kind == "npc_drink" for _, kind, _ in chosen)


def test_an_invisible_wounded_cleric_cures_itself():
    """An invisible caster can name itself (#523), so the wounded cleric casts its cure on itself and doesn't drink."""
    from osrlib.core.effects import Condition, grant_condition
    from osrlib.core.items import MagicItemInstance
    from test_npc_spell_picks import Logged, _cleric_and_wounded

    game, cleric, other = _cleric_and_wounded()
    other.current_hp = other.max_hp
    cleric.current_hp = 1
    cleric.inventory.items.append(MagicItemInstance(instance_id="magic-item-9002", template_id="potion_of_healing"))
    grant_condition(cleric, Condition.INVISIBLE, None)
    policy = Logged()
    game.action_policies[pf.group_id(game)] = policy

    events = pf.play(game)

    assert [(action.kind, action.target_id) for action in policy.chosen if action.monster_id == cleric.id] == [
        ("npc_cast", cleric.id)
    ]
    assert [event.target_ids for event in _casts(events, cleric.id)] == [(cleric.id,)]
    assert cleric.current_hp > 1


def test_an_npc_cure_on_itself_resolves_after_the_party_makes_it_invisible():
    """The re-check accepts the NPC as its own target after Wren's *invisibility* on it earlier in the round."""
    from osrlib.core.effects import Condition, has_condition

    for seed in pf.SEEDS:
        game = pf.session(seed, roster=(pf.HILD, pf.WREN), spells={"Wren": ("invisibility",)})
        game.execute(SpawnNpcParty(party_kind="basic", distance_feet=60))
        if game.mode is SessionMode.ENCOUNTER:
            game.execute(EngageBattle())
        if game.mode is not SessionMode.BATTLE or game.encounter.groups[0].distance_feet != 60:
            continue
        npcs = [game.combatant(npc_id) for npc_id in game.encounter.groups[0].monster_ids]
        cleric = next((n for n in npcs if any(c.spell_id == "cure_light_wounds" for c in n.memorized_spells)), None)
        if cleric is None or cleric.max_hp < 4:
            continue
        cleric.current_hp = 1
        game.action_policies[pf.group_id(game)] = Fixed(_cast(cleric.id, cleric.id, "cure_light_wounds", "heal"))
        wren = pf.named(game, "Wren")
        invisibility = pf.declare(
            wren, "cast", spell_id="invisibility", spell_mode="invisibility", targets=(cleric.id,)
        )
        events = pf.play(game, invisibility)
        if pf.monsters_first(game, events):
            continue
        assert _fizzles(events, cleric.id) == []
        assert [event.target_ids for event in _casts(events, cleric.id)] == [(cleric.id,)]
        assert not has_condition(cleric, Condition.INVISIBLE)
        return
    raise AssertionError("precondition: no seed had the party act first against a cleric with a cure")


def _long_corridor() -> Adventure:
    """The fixtures' corridor run out to 150', so from its west end, where the party enters, the party sees 140'."""
    edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 15)}
    level = LevelSpec(number=1, width=15, height=1, entrance=(0, 0), edges=edges)
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    return Adventure(name="A", town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}), dungeons=(crypt,))


def test_a_cast_at_a_member_who_steps_out_of_range_after_the_declaration_fizzles():
    """A cast that was legal when it was declared and that the target's retreat takes out of range fizzles."""
    for seed in pf.SEEDS:
        game = pf.session(seed, roster=(pf.HILD, pf.WREN), adventure=_long_corridor())
        game.execute(SpawnNpcParty(party_kind="basic", distance_feet=140))
        if game.mode is SessionMode.ENCOUNTER:
            game.execute(EngageBattle())
        if game.mode is not SessionMode.BATTLE or game.encounter.groups[0].distance_feet != 140:
            continue
        npcs = [game.combatant(npc_id) for npc_id in game.encounter.groups[0].monster_ids]
        caster = next((npc for npc in npcs if npc.class_id in ("magic_user", "elf")), None)
        if caster is None:
            continue
        _memorize(caster, "magic_missile")  # 150' range
        hild = pf.named(game, "Hild")
        game.action_policies[pf.group_id(game)] = Fixed(_cast(caster.id, hild))
        events = pf.play(game, pf.declare(hild, "move", move="retreat"))
        if pf.monsters_first(game, events):
            continue
        assert caster.id in [event.caster_id for event in events if isinstance(event, SpellDeclaredEvent)]
        assert _casts(events, caster.id) == []
        assert _fizzles(events, caster.id) == [("magic.cast.fizzled", "magic_missile", "magic.cast.out_of_range")]
        assert _copies(caster) == 0
        return
    raise AssertionError("precondition: no seed had the party act first")

"""Acceptance tests for an NPC adventurer's area spell centred on its own group (#538).

This is the mirror of a party member's area spell that names no group (#434). When an `npc_cast` action names an NPC
of the caster's own group as its `target_id`, and the area usage helps its targets, the spell covers the group's
living NPCs and no party member. *Resist cold* says "All creatures within range", *bless* names "Allies", and
*protection from evil 10' radius* "wards the caster and all allies within 10'". An area usage that harms its targets,
such as *fire ball*, covers the party's ranks toward the group as before, and so does an action that names no target or
names a party member. `NpcPartyPolicy` never picks such a spell, so default play is unchanged.
"""

import pytest

import positions_fixtures as pf
from osrlib.core.events import DamageDealtEvent, SpellDisruptedEvent
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MemorizedSpell, memorize_spells
from osrlib.crawl.battle import MonsterAction, _group_front_rank
from osrlib.crawl.commands import EngageBattle, SessionMode, SetGroupMorale, SpawnNpcParty
from osrlib.crawl.events import SpellDeclaredEvent
from osrlib.crawl.session import GameSession
from osrlib.data import load_classes, load_spells


class Fixed:
    """A policy that takes the same actions every round."""

    def __init__(self, *actions: MonsterAction) -> None:
        self.actions = list(actions)

    def choose(self, session, group, stream):
        return list(self.actions)


def _memorize(npc, *spell_ids: str) -> None:
    """Give an NPC these spells in memory, and in its book when it's arcane, replacing what it had memorized."""
    if npc.class_id in ("magic_user", "elf"):
        npc.spell_book = tuple(dict.fromkeys([*npc.spell_book, *spell_ids]))
    memorize_spells(
        npc,
        load_classes().get(npc.class_id),
        load_spells(),
        [MemorizedSpell(spell_id=spell_id) for spell_id in spell_ids],
    )


def _caster_battle(
    kind: str,
    class_ids: tuple[str, ...],
    level: int,
    *spell_ids: str,
    distance: int = 20,
    seeds: range = pf.SEEDS,
    **session_args,
):
    """A battle at `distance` against an NPC party of `kind` with a caster of `class_ids` and `level` or more.

    `session_args` go to `positions_fixtures.session`, with Hild and Osric as the roster unless they name another.
    """
    session_args.setdefault("roster", (pf.HILD, pf.OSRIC))
    for seed in seeds:
        game = pf.session(seed, **session_args)
        game.execute(SpawnNpcParty(party_kind=kind, distance_feet=distance))
        if game.mode is SessionMode.ENCOUNTER:
            game.execute(EngageBattle())
        if game.mode is not SessionMode.BATTLE or game.encounter.groups[0].distance_feet != distance:
            continue
        npcs = [game.combatant(npc_id) for npc_id in game.encounter.groups[0].monster_ids]
        caster = next((npc for npc in npcs if npc.class_id in class_ids and npc.level >= level), None)
        if caster is None:
            continue
        try:
            _memorize(caster, *spell_ids)
        except AssertionError:
            continue  # the caster's slots don't hold the spell
        others = [npc for npc in npcs if npc is not caster]
        game.action_policies[pf.group_id(game)] = Fixed(
            *(MonsterAction(monster_id=npc.id, kind="hold") for npc in others)
        )
        return game, caster, seed
    raise AssertionError(f"precondition: no seed fielded a level {level} caster in a {kind} party")


def _cast(game: GameSession, caster, spell_id: str, mode: str, target_id: str | None) -> list:
    game.action_policies[pf.group_id(game)].actions.append(
        MonsterAction(monster_id=caster.id, kind="npc_cast", target_id=target_id, spell_id=spell_id, spell_mode=mode)
    )
    return pf.play(game)


def _covered(game: GameSession, kind: str) -> tuple[set[str], set[str]]:
    """The party members and the NPCs with an effect of `kind` on them."""
    members = {member.id for member in game.party.members if game.ledger.active_on(member.id, kind)}
    npcs = {npc_id for npc_id in game.encounter.groups[0].monster_ids if game.ledger.active_on(npc_id, kind)}
    return members, npcs


def _living_npcs(game: GameSession) -> set[str]:
    return {npc_id for npc_id in game.encounter.groups[0].monster_ids if game.combatant(npc_id).current_hp > 0}


class TestAHelpfulAreaOnTheGroup:
    def test_resist_cold_named_at_the_caster_covers_the_group(self):
        """The issue's case: the ward lands on the NPCs and on no party member."""
        game, cleric, _ = _caster_battle("basic", ("cleric",), 2, "resist_cold")

        _cast(game, cleric, "resist_cold", "resist", cleric.id)

        members, npcs = _covered(game, "resist_cold")
        assert members == set()
        assert npcs == _living_npcs(game)

    def test_named_at_another_npc_of_the_group(self):
        game, cleric, _ = _caster_battle("basic", ("cleric",), 2, "resist_cold")
        other = next(npc_id for npc_id in game.encounter.groups[0].monster_ids if npc_id != cleric.id)

        _cast(game, cleric, "resist_cold", "resist", other)

        members, npcs = _covered(game, "resist_cold")
        assert members == set() and npcs == _living_npcs(game)

    def test_bless_covers_the_group_when_it_is_not_in_melee(self):
        game, cleric, _ = _caster_battle("expert", ("cleric",), 4, "bless")

        _cast(game, cleric, "bless", "battle", cleric.id)

        members, npcs = _covered(game, "bless")
        assert members == set() and npcs == _living_npcs(game)

    def test_bless_leaves_out_the_npcs_in_melee(self):
        """*Bless* names "Allies ... who are not yet in melee", so with the party 5' away the front rank is left out."""
        game, cleric, _ = _caster_battle("expert", ("cleric",), 4, "bless", distance=5)
        front = {npc.id for npc in _group_front_rank(game, game.encounter.groups[0])}
        assert front and front != _living_npcs(game), "precondition: some NPCs stand behind the front rank"

        _cast(game, cleric, "bless", "battle", cleric.id)

        members, npcs = _covered(game, "bless")
        assert members == set() and npcs == _living_npcs(game) - front

    def test_a_ward_covers_the_group(self):
        game, cleric, _ = _caster_battle("expert", ("cleric",), 6, "protection_from_evil_10_radius_c")

        _cast(game, cleric, "protection_from_evil_10_radius_c", "ward", cleric.id)

        members, npcs = _covered(game, "protection_from_evil_10_radius_c")
        assert members == set() and npcs == _living_npcs(game)


class TestEverythingElseCoversTheParty:
    @pytest.mark.parametrize("named", ["none", "member"])
    def test_resist_cold_that_names_no_npc_covers_the_party(self, named):
        game, cleric, _ = _caster_battle("basic", ("cleric",), 2, "resist_cold")
        target = None if named == "none" else game.party.members[0].id

        _cast(game, cleric, "resist_cold", "resist", target)

        members, npcs = _covered(game, "resist_cold")
        assert members == {member.id for member in game.party.members}
        assert npcs == set()

    def test_a_harmful_area_named_at_the_caster_covers_the_party(self):
        """A *fire ball* deals damage, so naming the caster doesn't turn it on the group."""
        game, mage, _ = _caster_battle("expert", ("magic_user", "elf"), 5, "fire_ball")

        events = _cast(game, mage, "fire_ball", "damage", mage.id)

        burned = {event.target_id for event in events if isinstance(event, DamageDealtEvent)}
        assert burned & {member.id for member in game.party.members}
        assert not burned & set(game.encounter.groups[0].monster_ids)


class TestFriendlyFireMirrorsTheParty:
    """An area whose page names every creature also covers the members in melee with the group, as on the party side."""

    def test_resist_cold_covers_the_members_in_melee_under_friendly_fire(self):
        game, cleric, _ = _caster_battle("basic", ("cleric",), 2, "resist_cold", distance=5)
        assert game.ruleset.aoe_friendly_fire, "precondition: the default ruleset has friendly fire on"

        _cast(game, cleric, "resist_cold", "resist", cleric.id)

        members, npcs = _covered(game, "resist_cold")
        assert members == {member.id for member in game.party.members}, "both fighters stand 5' from the group"
        assert npcs == _living_npcs(game)

    def test_without_friendly_fire_it_covers_only_the_npcs(self):
        ruleset = Ruleset(aoe_friendly_fire=False)
        game, cleric, _ = _caster_battle("basic", ("cleric",), 2, "resist_cold", distance=5, ruleset=ruleset)

        _cast(game, cleric, "resist_cold", "resist", cleric.id)

        members, npcs = _covered(game, "resist_cold")
        assert members == set() and npcs == _living_npcs(game)

    def test_a_usage_that_names_allies_covers_only_the_npcs(self):
        game, cleric, _ = _caster_battle("expert", ("cleric",), 6, "protection_from_evil_10_radius_c", distance=5)

        _cast(game, cleric, "protection_from_evil_10_radius_c", "ward", cleric.id)

        members, npcs = _covered(game, "protection_from_evil_10_radius_c")
        assert members == set() and npcs == _living_npcs(game)


class TestACentreThatDies:
    def test_the_cast_fizzles_and_spends_the_copy(self):
        """Wren's *magic missile* kills the NPC at the centre before the cleric's *resist cold* comes up."""
        seeds = pf.SEEDS
        while True:
            game, cleric, seed = _caster_battle(
                "basic",
                ("cleric",),
                2,
                "resist_cold",
                seeds=seeds,
                roster=(pf.HILD, pf.OSRIC, pf.WREN),
                spells={pf.WREN[0]: ("magic_missile",)},
            )
            centre = next(npc_id for npc_id in game.encounter.groups[0].monster_ids if npc_id != cleric.id)
            game.combatant(centre).current_hp = 1
            # Morale 12 never breaks, so the group stays to cast after the centre dies.
            assert game.execute(SetGroupMorale(group_id=pf.group_id(game), score=12)).accepted
            missile = pf.declare(
                pf.named(game, pf.WREN[0]), "cast", spell_id="magic_missile", spell_mode="missiles", targets=(centre,)
            )
            game.action_policies[pf.group_id(game)].actions.append(
                MonsterAction(
                    monster_id=cleric.id,
                    kind="npc_cast",
                    target_id=centre,
                    spell_id="resist_cold",
                    spell_mode="resist",
                )
            )
            events = pf.play(game, missile)
            codes = [event.code for event in events]
            died = next(
                (
                    index
                    for index, event in enumerate(events)
                    if event.code == "combat.death.died" and getattr(event, "target_id", None) == centre
                ),
                None,
            )
            declared = [event for event in events if isinstance(event, SpellDeclaredEvent)]
            if died is not None and any(event.caster_id == cleric.id for event in declared):
                break
            assert seed + 1 < pf.SEEDS.stop, "precondition: in some seed the missile killed the centre first"
            seeds = range(seed + 1, pf.SEEDS.stop)

        fizzles = [
            (event.code, event.reason)
            for event in events
            if isinstance(event, SpellDisruptedEvent) and event.caster_id == cleric.id
        ]
        assert fizzles == [("magic.cast.fizzled", "magic.cast.unknown_target")], codes
        assert not any(cleric.memorized_spells), "the fizzled cast spends the copy"
        assert _covered(game, "resist_cold") == (set(), set())

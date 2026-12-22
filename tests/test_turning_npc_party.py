"""A cleric can turn undead while NPC adventurers are among the foes, in an encounter, a battle, and on the grid.

The turning reaches every living creature of every group that hasn't fled, and an NPC adventurer is a `Character`, with
no monster template to look up on the turning table. So the kernel takes a character as a candidate and passes over it:
an NPC party alone makes a failed attempt that costs the 2d6 roll, and undead who stand with NPCs are turned as though
the NPCs weren't there.
"""

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core.character import Character
from osrlib.core.combat import ReactionResult
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import UndeadTurnedEvent
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MAGIC_STREAM
from osrlib.core.tactical import Battlefield
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl._treasure import _field_npc_party
from osrlib.crawl.commands import (
    BattleDeclaration,
    EngageBattle,
    EnterDungeon,
    GrantItem,
    LightSource,
    ResolveBattleRound,
    SessionMode,
    SetBattlefield,
    TurnUndead,
)
from osrlib.crawl.session import GameSession
from osrlib.messages import format_message
from test_tactical_magic import act, open_round, until_acting

CLERIC = "character-0003"
SEEDS = range(12)
"""Enough seeds for the mixed encounter to roll both a turning and a failure."""

PATHS = ("encounter", "abstract battle", "tactical battle")


def facing(path: str, seed: int, *, skeletons: int) -> GameSession:
    """The stock party, lit and unsurprised, facing three NPC adventurers and then a group of `skeletons`."""
    ruleset = Ruleset(combat_mode="tactical" if path == "tactical battle" else "abstract")
    session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=seed, ruleset=ruleset)
    session.execute(GrantItem(character_id="character-0001", item_id="torch", quantity=6))
    session.execute(GrantItem(character_id="character-0001", item_id="tinder_box"))
    session.execute(EnterDungeon(dungeon_id="delve"))
    for _ in range(20):
        lit = session.execute(LightSource(character_id="character-0001", item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            break
    band, _, _ = _field_npc_party(session, "basic", 3)
    groups = [("adventurers", list(band.members))]
    if skeletons:
        groups.append(("skeleton", session.spawn("skeleton", skeletons)))
    encounter_module.start_encounter(
        session,
        groups=groups,
        kind="spawned",
        distance_feet=40,
        pinned_stance=ReactionResult.HOSTILE,
        party_aware=True,
        monsters_roll_surprise=False,
    )
    if path == "encounter":
        return session
    if path == "tactical battle":
        field = SetBattlefield(battlefield=Battlefield(width=12, height=4), party_anchor=(2, 1), monster_anchor=(9, 1))
        assert session.execute(field).accepted
    assert session.execute(EngageBattle()).accepted
    session.battle.monsters_hold_rounds = 1
    return session


def turn(path: str, session: GameSession) -> tuple[UndeadTurnedEvent, dict]:
    """Have the cleric turn undead on this path. Returns the turning's event and the magic stream's state after it."""
    if path == "encounter":
        result = session.execute(TurnUndead(character_id=CLERIC))
    elif path == "abstract battle":
        declarations = tuple(
            BattleDeclaration(character_id=member.id, action="turn_undead" if member.id == CLERIC else "hold")
            for member in session.party.members
        )
        result = session.execute(ResolveBattleRound(declarations=declarations))
    else:
        assert session.mode is SessionMode.TACTICAL
        open_round(session)
        until_acting(session, CLERIC)
        result = act(session, CLERIC, "turn_undead")
    assert result.accepted, result.rejections
    [event] = [event for event in result.events if isinstance(event, UndeadTurnedEvent)]
    return event, session.streams.get(MAGIC_STREAM).export_state()


def expected_dice(seed: int, rolls: int) -> tuple[list[int], dict]:
    """The first `rolls` 2d6 of the magic stream of a session with this seed, and the stream's state after them."""
    stream = RngStreams(master_seed=seed).get(MAGIC_STREAM)
    totals = [stream.randbelow(6) + 1 + stream.randbelow(6) + 1 for _ in range(rolls)]
    return totals, stream.export_state()


@pytest.mark.parametrize("path", PATHS)
def test_turning_at_an_npc_party_fails_after_one_roll(path):
    session = facing(path, 3, skeletons=0)
    npcs = [session.combatant(npc_id) for npc_id in session.encounter.groups[0].monster_ids]
    assert all(isinstance(npc, Character) for npc in npcs)

    event, state = turn(path, session)

    [roll], after = expected_dice(3, 1)
    assert (event.code, event.roll, event.hd_pool) == ("magic.turning.failed", roll, None)
    assert (event.types, event.affected_ids) == ((), ())
    assert state == after, "the turning drew something other than its one 2d6"
    assert format_message(event)
    assert not any(has_condition(npc, Condition.TURNED) for npc in npcs)


@pytest.mark.parametrize("path", PATHS)
def test_undead_beside_an_npc_party_are_turned_and_the_npcs_are_not(path):
    codes = set()
    for seed in SEEDS:
        session = facing(path, seed, skeletons=2)
        npc_ids, skeleton_ids = (tuple(group.monster_ids) for group in session.encounter.groups)
        skeleton_group = session.encounter.groups[1].id

        event, state = turn(path, session)

        turned = event.code == "magic.turning.turned"
        dice, after = expected_dice(seed, 2 if turned else 1)
        assert [event.roll, event.hd_pool][: len(dice)] == dice
        assert state == after
        assert [(kind.template_id, kind.group_ids) for kind in event.types] == [("skeleton", (skeleton_group,))]
        assert event.affected_ids == (skeleton_ids[: event.hd_pool] if turned else ())
        assert not any(has_condition(session.combatant(npc_id), Condition.TURNED) for npc_id in npc_ids)
        codes.add(event.code)
    assert codes == {"magic.turning.turned", "magic.turning.failed"}, "the seeds roll both results"

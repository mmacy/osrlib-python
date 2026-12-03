"""An encounter ends when play outside a battle kills its last monster (#617).

A wand, a spell read from a scroll, or an effect that runs out while the referee moves the clock can kill the last
monster of an open encounter before any battle starts. The encounter then ends with the outcome `"victory"`, as a won
battle ends it: each slain monster gets its experience record, and a keyed area is marked resolved.
"""

from osrlib.core.clock import TimeUnit
from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.items import MagicItemInstance
from osrlib.core.tables import ReactionResult
from osrlib.crawl.commands import AdvanceTime, MoveParty, PlaceParty, UseItem
from osrlib.crawl.dungeon import Direction, PartyLocation
from osrlib.crawl.events import EncounterEndedEvent
from osrlib.crawl.session import GameSession, SessionMode
from test_encounter import quiet_session, start

MAGIC_USER = "character-0004"
ITEM_ID = "magic-item-9001"
GOBLIN_XP = 5


def _goblins(count: int = 1, seed: int = 1) -> GameSession:
    session = quiet_session(seed=seed)
    start(session, template_id="goblin", count=count, distance=30, pinned_stance=ReactionResult.INDIFFERENT)
    assert session.mode is SessionMode.ENCOUNTER
    return session


def _wand(session: GameSession, template_id: str = "wand_of_fire_balls") -> None:
    session.member(MAGIC_USER).inventory.items.append(
        MagicItemInstance(instance_id=ITEM_ID, template_id=template_id, identified=True, charges_remaining=5)
    )


def _scroll(session: GameSession, spell_id: str) -> None:
    session.member(MAGIC_USER).inventory.items.append(
        MagicItemInstance(
            instance_id=ITEM_ID,
            template_id="spell_scroll_1",
            identified=True,
            state={"spell_list": "magic_user", "spells": (spell_id,)},
        )
    )


def _all_dead(session: GameSession, monster_ids: list[str]) -> bool:
    return all(has_condition(session.combatant(monster_id), Condition.DEAD) for monster_id in monster_ids)


def _ended_in_victory(session: GameSession, result, monster_ids: list[str]) -> None:
    assert result.accepted, result.rejections
    assert _all_dead(session, monster_ids)
    assert session.encounter is None
    assert session.mode is SessionMode.EXPLORING
    (ended,) = [event for event in result.events if isinstance(event, EncounterEndedEvent)]
    assert ended.outcome == "victory"
    assert [(record.monster_id, record.outcome, record.xp) for record in session.defeated_monsters] == [
        (monster_id, "slain", GOBLIN_XP) for monster_id in monster_ids
    ]


def test_a_wand_that_kills_the_last_monster_ends_the_encounter():
    session = _goblins()
    _wand(session)
    group = session.encounter.groups[0]

    result = session.execute(UseItem(character_id=MAGIC_USER, item_id=ITEM_ID, target_id=group.id))

    _ended_in_victory(session, result, list(group.monster_ids))


def test_a_scrolls_spell_that_kills_the_last_monster_ends_the_encounter():
    session = _goblins()
    _scroll(session, "magic_missile")
    group = session.encounter.groups[0]

    result = session.execute(UseItem(character_id=MAGIC_USER, item_id=ITEM_ID, targets=tuple(group.monster_ids)))

    _ended_in_victory(session, result, list(group.monster_ids))


def test_an_effect_that_kills_the_last_monster_as_the_referee_moves_the_clock_ends_the_encounter():
    """A flask's splash still pending when a battle turns into a chase deals its second die as a round passes."""
    session = _goblins()
    group = session.encounter.groups[0]
    (goblin_id,) = group.monster_ids
    splash = EffectDefinition(
        kind="oil_splash",
        duration_unit=TimeUnit.ROUND,
        duration_amount=1,
        expiry="splash_damage",
        params={"dice": "6d6+20", "element": "fire", "keys": ("fire",)},
    )
    session.ledger.attach(
        splash, goblin_id, clock=session.clock, allocator=session.allocator, registry=session.registry()
    )

    result = session.execute(AdvanceTime(n=1, unit=TimeUnit.ROUND))

    _ended_in_victory(session, result, [goblin_id])


def test_a_kill_that_leaves_a_monster_alive_keeps_the_encounter_open():
    session = _goblins(count=2)
    _scroll(session, "magic_missile")
    group = session.encounter.groups[0]
    first, second = group.monster_ids

    result = session.execute(UseItem(character_id=MAGIC_USER, item_id=ITEM_ID, targets=(first,)))

    assert result.accepted, result.rejections
    assert _all_dead(session, [first]) and not _all_dead(session, [second])
    assert session.mode is SessionMode.ENCOUNTER and session.encounter is not None
    assert not any(isinstance(event, EncounterEndedEvent) for event in result.events)
    assert session.defeated_monsters == []


def test_a_wand_that_clears_a_keyed_area_marks_it_resolved():
    session = quiet_session(seed=41)
    location = PartyLocation(
        kind="dungeon", dungeon_id="delve", level_number=1, position=(2, 0), facing=Direction.SOUTH
    )
    assert session.execute(PlaceParty(location=location)).accepted
    session.dungeon_state.door("delve:1:2,1:north").open = True
    assert session.execute(MoveParty(direction=Direction.SOUTH)).accepted
    assert session.mode is SessionMode.ENCOUNTER and session.encounter.kind == "keyed", "precondition: no battle yet"
    _wand(session)
    group = session.encounter.groups[0]
    area_ref = session.encounter.area_ref
    assert area_ref is not None and area_ref not in session.dungeon_state.resolved_encounters

    result = session.execute(UseItem(character_id=MAGIC_USER, item_id=ITEM_ID, target_id=group.id))

    _ended_in_victory(session, result, list(group.monster_ids))
    assert area_ref in session.dungeon_state.resolved_encounters

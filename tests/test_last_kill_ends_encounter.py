"""An encounter ends when play outside a battle kills its last monster (#617).

A wand, a spell read from a scroll, or an effect that runs out while the referee moves the clock can kill the last
monster of an open encounter before any battle starts. The encounter then ends with the outcome `"victory"`, as a won
battle ends it: each slain monster gets its experience record, and a keyed area is marked resolved.
"""

from crawl_fixtures import build_party
from osrlib.core.clock import TimeUnit
from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.events import ReactionRolledEvent
from osrlib.core.items import MagicItemInstance
from osrlib.core.tables import ReactionResult
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    AdvanceTime,
    EnterDungeon,
    Evade,
    GrantItem,
    LightSource,
    MoveParty,
    PlaceParty,
    UseItem,
    Wait,
)
from osrlib.crawl.dungeon import Direction, DungeonSpec, Edge, EdgeKind, LevelSpec, PartyLocation
from osrlib.crawl.events import BattleStartedEvent, EncounterEndedEvent
from osrlib.crawl.session import GameSession, SessionMode
from test_encounter import quiet_session, start

MEMBERS = ("character-0001", "character-0002", "character-0003", "character-0004")

MAGIC_USER = "character-0004"
ITEM_ID = "magic-item-9001"
GOBLIN_XP = 5


def _corridor_session(seed: int) -> GameSession:
    """The stock party with a lit torch at the west end of a 10' corridor 130' long, as `quiet_session` lights it.

    The party sees 120' down the corridor, so a group started at any distance up to 120' opens at that distance.
    """
    edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 13)}
    level = LevelSpec(number=1, width=13, height=1, entrance=(0, 0), edges=edges)
    delve = DungeonSpec(id="delve", name="The Delve", levels=(level,))
    adventure = Adventure(name="A", town=TownSpec(name="Startingdale", travel_turns={"delve": 1}), dungeons=(delve,))
    session = GameSession.new(build_party(), adventure, seed=seed)
    assert session.execute(GrantItem(character_id=MEMBERS[0], item_id="torch", quantity=6)).accepted
    assert session.execute(GrantItem(character_id=MEMBERS[0], item_id="tinder_box")).accepted
    assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
    for _ in range(20):
        lit = session.execute(LightSource(character_id=MEMBERS[0], item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            break
    return session


def _goblins(count: int = 1, seed: int = 1) -> GameSession:
    session = _corridor_session(seed)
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


def _splash(session: GameSession, monster_id: str) -> None:
    """A flask's splash still pending when a battle turns into a chase, which deals its second die as a round passes."""
    splash = EffectDefinition(
        kind="oil_splash",
        duration_unit=TimeUnit.ROUND,
        duration_amount=1,
        expiry="splash_damage",
        params={"dice": "6d6+20", "element": "fire", "keys": ("fire",)},
    )
    session.ledger.attach(
        splash, monster_id, clock=session.clock, allocator=session.allocator, registry=session.registry()
    )


def test_an_effect_that_kills_the_last_monster_as_the_referee_moves_the_clock_ends_the_encounter():
    session = _goblins()
    (goblin_id,) = session.encounter.groups[0].monster_ids
    _splash(session, goblin_id)

    result = session.execute(AdvanceTime(n=1, unit=TimeUnit.ROUND))

    _ended_in_victory(session, result, [goblin_id])


def test_an_effect_that_kills_the_last_monster_in_an_encounter_round_ends_the_encounter():
    session = _goblins()
    (goblin_id,) = session.encounter.groups[0].monster_ids
    _splash(session, goblin_id)

    result = session.execute(Wait())

    _ended_in_victory(session, result, [goblin_id])
    assert not any(isinstance(event, ReactionRolledEvent) for event in result.events)


def test_a_wand_that_kills_the_last_pursuer_ends_the_chase_in_victory():
    """Seed 1: a hostile dire wolf 60' away chases the party when it runs."""
    session = _corridor_session(1)
    start(session, template_id="dire_wolf", count=1, distance=60, pinned_stance=ReactionResult.HOSTILE)
    assert session.execute(Evade(drop="none")).accepted
    assert session.encounter is not None and session.encounter.pursuit is not None, "precondition: the wolf gives chase"
    _wand(session)
    group = session.encounter.groups[0]
    (wolf_id,) = group.monster_ids
    session.combatant(wolf_id).current_hp = 1

    result = session.execute(UseItem(character_id=MAGIC_USER, item_id=ITEM_ID, target_id=group.id))

    assert result.accepted, result.rejections
    assert session.encounter is None and session.mode is SessionMode.EXPLORING
    assert [event.outcome for event in result.events if isinstance(event, EncounterEndedEvent)] == ["victory"]
    assert "encounter.pursuit.escaped" not in [event.code for event in result.events]
    assert [(record.monster_id, record.outcome) for record in session.defeated_monsters] == [(wolf_id, "slain")]


def test_a_dead_group_rolls_no_reaction_after_the_kill():
    session = _goblins()
    session.encounter.stance = ReactionResult.UNCERTAIN.value
    _wand(session)
    group = session.encounter.groups[0]

    result = session.execute(UseItem(character_id=MAGIC_USER, item_id=ITEM_ID, target_id=group.id))

    _ended_in_victory(session, result, list(group.monster_ids))
    assert not any(isinstance(event, ReactionRolledEvent) for event in result.events)


def test_a_hostile_group_killed_at_its_deadline_opens_no_battle():
    session = _corridor_session(1)
    start(session, template_id="goblin", count=1, distance=30, pinned_stance=ReactionResult.HOSTILE)
    assert session.mode is SessionMode.ENCOUNTER
    _wand(session)
    group = session.encounter.groups[0]

    result = session.execute(UseItem(character_id=MAGIC_USER, item_id=ITEM_ID, target_id=group.id))

    _ended_in_victory(session, result, list(group.monster_ids))
    assert not any(isinstance(event, BattleStartedEvent) for event in result.events)


def _poison(session: GameSession, member_ids) -> None:
    """A poison that kills when it runs out in 10 rounds, inside the turn the encounter's close advances the clock."""
    poison = EffectDefinition(
        kind="poison", condition=Condition.POISONED, duration_unit=TimeUnit.ROUND, duration_amount=10, expiry="death"
    )
    for member_id in member_ids:
        session.ledger.attach(
            poison, member_id, clock=session.clock, allocator=session.allocator, registry=session.registry()
        )


def test_a_poison_that_fells_a_member_in_the_closing_advance_records_the_death():
    session = _goblins()
    _poison(session, MEMBERS[:1])
    _wand(session)

    session.execute(UseItem(character_id=MAGIC_USER, item_id=ITEM_ID, target_id=session.encounter.groups[0].id))

    assert session.mode is SessionMode.EXPLORING
    assert sorted(session.death_records) == [MEMBERS[0]]


def test_a_poison_that_fells_the_party_in_the_closing_advance_ends_the_game():
    session = _goblins()
    _poison(session, MEMBERS)
    _wand(session)

    result = session.execute(
        UseItem(character_id=MAGIC_USER, item_id=ITEM_ID, target_id=session.encounter.groups[0].id)
    )

    assert session.mode is SessionMode.GAME_OVER
    assert [event.code for event in result.events][-1] == "session.game_over"
    assert sorted(session.death_records) == list(MEMBERS)


def test_a_kill_that_leaves_a_monster_alive_keeps_the_encounter_open_and_the_survivor_fights():
    """The survivor turns hostile at the attack (issue #898), so its deadline opens a battle as the round ends."""
    session = _goblins(count=2)
    _scroll(session, "magic_missile")
    group = session.encounter.groups[0]
    first, second = group.monster_ids

    result = session.execute(UseItem(character_id=MAGIC_USER, item_id=ITEM_ID, targets=(first,)))

    assert result.accepted, result.rejections
    assert _all_dead(session, [first]) and not _all_dead(session, [second])
    assert session.encounter is not None and session.encounter.stance == "hostile"
    assert session.mode is SessionMode.BATTLE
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


def test_a_poison_that_fells_the_party_after_the_referee_moves_the_clock_ends_the_game():
    """The referee's time kills the last goblin, and the encounter's close advances the clock into the poison."""
    session = _goblins()
    (goblin_id,) = session.encounter.groups[0].monster_ids
    _splash(session, goblin_id)
    _poison(session, MEMBERS)

    result = session.execute(AdvanceTime(n=1, unit=TimeUnit.ROUND))

    assert [event.outcome for event in result.events if isinstance(event, EncounterEndedEvent)] == ["victory"]
    assert session.mode is SessionMode.GAME_OVER
    assert sorted(session.death_records) == list(MEMBERS)


def test_an_uncertain_group_killed_in_an_encounter_round_rolls_no_reaction():
    session = _corridor_session(1)
    start(session, template_id="goblin", count=1, distance=30, pinned_stance=ReactionResult.UNCERTAIN)
    (goblin_id,) = session.encounter.groups[0].monster_ids
    _splash(session, goblin_id)

    result = session.execute(Wait())

    _ended_in_victory(session, result, [goblin_id])
    assert not any(isinstance(event, ReactionRolledEvent) for event in result.events)


def test_a_hostile_group_killed_in_the_round_of_its_deadline_opens_no_battle():
    session = _corridor_session(1)
    start(session, template_id="goblin", count=1, distance=30, pinned_stance=ReactionResult.HOSTILE)
    session.encounter.hostile_deadline = session.encounter.round + 1
    (goblin_id,) = session.encounter.groups[0].monster_ids
    _splash(session, goblin_id)

    result = session.execute(Wait())

    _ended_in_victory(session, result, [goblin_id])
    assert not any(isinstance(event, BattleStartedEvent) for event in result.events)

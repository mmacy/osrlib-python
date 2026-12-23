"""Monsters frightened outside a battle leave the encounter, and an encounter with nobody left ends (#664).

The OSE SRD's wand of fear says creatures in the cone "will flee from the wielder of the wand at maximum speed for 30
rounds". In a battle, a group whose living members are all afraid runs and is gone past `FLEE_EXIT_FEET`. Outside a
battle, such a group gets away as the encounter round closes. An encounter whose monsters are all slain or gone ends
in victory through `end_encounter`, which records each routed monster's experience as it does after a battle.

The wand is an attack, so the monsters that don't run turn hostile and open a battle as the round ends
(`test_calm_encounters.py`). `_hold_the_attack` keeps the encounter outside a battle where a test needs one to go on.
"""

from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.events import Visibility
from osrlib.core.items import MagicItemInstance
from osrlib.core.tables import ReactionResult
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.commands import UseItem, Wait
from osrlib.crawl.events import (
    BattleStartedEvent,
    EncounterEndedEvent,
    MonsterEscapedEvent,
    MonsterFledEvent,
    MonstersLeftBehindEvent,
)
from osrlib.crawl.session import GameSession, SessionMode
from osrlib.persistence import load_game, save_game
from test_encounter import quiet_session, start

MAGIC_USER = "character-0004"
FEAR = "magic-item-9001"
FIRE = "magic-item-9002"
GOBLIN_XP = 5


def _wand(session: GameSession, instance_id: str, template_id: str) -> None:
    session.member(MAGIC_USER).inventory.items.append(
        MagicItemInstance(instance_id=instance_id, template_id=template_id, identified=True, charges_remaining=5)
    )


def _goblins(count: int, seed: int, stance: ReactionResult = ReactionResult.INDIFFERENT) -> GameSession:
    session = quiet_session(seed=seed)
    start(session, template_id="goblin", count=count, distance=30, pinned_stance=stance)
    assert session.mode is SessionMode.ENCOUNTER
    _wand(session, FEAR, "wand_of_fear")
    return session


def _hold_the_attack(session: GameSession) -> None:
    """Keep hostile monsters from attacking at their deadline, as `EncounterState.evading` does."""
    session.encounter.evading = True


def _frighten(session: GameSession, group_id: str):
    result = session.execute(UseItem(character_id=MAGIC_USER, item_id=FEAR, target_id=group_id))
    assert result.accepted, result.rejections
    return result


def _afraid(session: GameSession, monster_id: str) -> bool:
    return has_condition(session.combatant(monster_id), Condition.AFRAID)


def _ended(result) -> str | None:
    outcomes = [event.outcome for event in result.events if isinstance(event, EncounterEndedEvent)]
    return outcomes[0] if outcomes else None


def test_the_issues_repro_a_frightened_goblin_leaves_and_the_encounter_ends_in_victory():
    session = _goblins(1, seed=1)
    group = session.encounter.groups[0]
    (goblin_id,) = group.monster_ids

    result = _frighten(session, group.id)

    assert any(
        getattr(event, "condition", None) == "afraid" and event.target_id == goblin_id for event in result.events
    ), "precondition: the goblin fails its save"
    assert [event.group_id for event in result.events if isinstance(event, MonsterEscapedEvent)] == [group.id]
    assert _ended(result) == "victory"
    assert not any(isinstance(event, BattleStartedEvent) for event in result.events)
    assert session.encounter is None and session.mode is SessionMode.EXPLORING
    assert [(record.monster_id, record.outcome, record.xp) for record in session.defeated_monsters] == [
        (goblin_id, "routed", GOBLIN_XP)
    ]


def test_the_frightened_half_of_a_group_leaves_and_the_rest_stay_until_slain():
    """Seed 6: the wand frightens one of two goblins. It breaks away and gets away, and the other goblin stays."""
    session = _goblins(2, seed=6)
    _hold_the_attack(session)
    original = session.encounter.groups[0]
    goblin_ids = list(original.monster_ids)

    result = _frighten(session, original.id)

    (runner_id,) = [monster_id for monster_id in goblin_ids if _afraid(session, monster_id)]
    (stayer_id,) = [monster_id for monster_id in goblin_ids if monster_id != runner_id]
    (fled,) = [event for event in result.events if isinstance(event, MonsterFledEvent)]
    (escaped,) = [event for event in result.events if isinstance(event, MonsterEscapedEvent)]
    assert escaped.group_id == fled.group_id != original.id
    assert _ended(result) is None and session.mode is SessionMode.ENCOUNTER
    assert original.monster_ids == [stayer_id] and not original.fled

    for _ in range(3):
        assert session.execute(Wait()).accepted
    assert session.mode is SessionMode.ENCOUNTER, "the goblin that isn't afraid keeps the encounter open"

    _wand(session, FIRE, "wand_of_fire_balls")
    killed = session.execute(UseItem(character_id=MAGIC_USER, item_id=FIRE, target_id=original.id))

    assert _ended(killed) == "victory"
    assert sorted((record.monster_id, record.outcome, record.xp) for record in session.defeated_monsters) == sorted(
        [(runner_id, "routed", GOBLIN_XP), (stayer_id, "slain", GOBLIN_XP)]
    )


def test_one_group_leaves_and_the_encounter_goes_on_with_the_other():
    """The wand frightens the goblins whole (seed 1), and the orcs it isn't aimed at stay in the encounter."""
    session = quiet_session(seed=1)
    goblins = session.spawn("goblin", 2)
    orcs = session.spawn("orc", 2)
    encounter_module.start_encounter(
        session,
        groups=[("goblin", goblins), ("orc", orcs)],
        kind="spawned",
        distance_feet=30,
        pinned_stance=ReactionResult.INDIFFERENT,
    )
    _hold_the_attack(session)
    _wand(session, FEAR, "wand_of_fear")
    goblin_group, orc_group = session.encounter.groups
    goblin_ids = list(goblin_group.monster_ids)

    result = _frighten(session, goblin_group.id)

    assert all(_afraid(session, monster_id) for monster_id in goblin_ids), "precondition: the goblins fail their saves"
    assert not any(_afraid(session, monster_id) for monster_id in orc_group.monster_ids)
    assert [event.group_id for event in result.events if isinstance(event, MonsterEscapedEvent)] == [goblin_group.id]
    assert _ended(result) is None and session.mode is SessionMode.ENCOUNTER
    assert goblin_group.fled and not orc_group.fled

    restored = load_game(save_game(session))
    assert [group.fled for group in restored.encounter.groups] == [True, False]


def _goblins_and_orcs(stance: ReactionResult) -> GameSession:
    session = quiet_session(seed=1)
    goblins = session.spawn("goblin", 2)
    orcs = session.spawn("orc", 2)
    encounter_module.start_encounter(
        session,
        groups=[("goblin", goblins), ("orc", orcs)],
        kind="spawned",
        distance_feet=30,
        pinned_stance=stance,
    )
    _wand(session, FEAR, "wand_of_fear")
    return session


def test_a_group_that_got_away_stays_out_of_the_battle_the_others_open():
    """Hostile orcs open a battle at their deadline, and the goblins that got away aren't in it."""
    session = _goblins_and_orcs(ReactionResult.HOSTILE)
    goblin_group, orc_group = session.encounter.groups

    _frighten(session, goblin_group.id)
    for _ in range(3):
        if session.battle is not None:
            break
        assert session.execute(Wait()).accepted

    assert session.battle is not None and goblin_group.fled and not orc_group.fled
    view = session.view(Visibility.PLAYER)
    assert [group.fled for group in view.encounter.groups] == [True, False]


def test_a_frightened_goblin_that_cant_move_stays_until_it_can():
    """A goblin caught in a web can't run, so it stays in the encounter afraid, and leaves once the web is gone."""
    session = _goblins(1, seed=1)
    _hold_the_attack(session)
    group = session.encounter.groups[0]
    (goblin_id,) = group.monster_ids
    web = EffectDefinition(kind="web", condition=Condition.ENTANGLED)
    attachment, _ = session.ledger.attach(
        web, goblin_id, clock=session.clock, allocator=session.allocator, registry=session.registry()
    )

    result = _frighten(session, group.id)

    assert _afraid(session, goblin_id)
    assert not any(isinstance(event, MonsterEscapedEvent) for event in result.events)
    assert session.mode is SessionMode.ENCOUNTER and not group.fled

    session.ledger.release(attachment.effect_id, registry=session.registry())
    waited = session.execute(Wait())

    assert [event.group_id for event in waited.events if isinstance(event, MonsterEscapedEvent)] == [group.id]
    assert _ended(waited) == "victory"


def test_a_webbed_goblin_is_left_behind_by_the_frightened_goblin_beside_it():
    """Seed 1 frightens both goblins. The one in a web stays behind as its own group, and the other gets away."""
    session = _goblins(2, seed=1)
    _hold_the_attack(session)
    group = session.encounter.groups[0]
    stuck_id, runner_id = group.monster_ids
    web = EffectDefinition(kind="web", condition=Condition.ENTANGLED)
    session.ledger.attach(web, stuck_id, clock=session.clock, allocator=session.allocator, registry=session.registry())

    result = _frighten(session, group.id)

    assert _afraid(session, stuck_id) and _afraid(session, runner_id)
    (left,) = [event for event in result.events if isinstance(event, MonstersLeftBehindEvent)]
    assert left.monster_ids == (stuck_id,)
    assert [event.group_id for event in result.events if isinstance(event, MonsterEscapedEvent)] == [group.id]
    assert group.monster_ids == [runner_id] and group.fled
    assert session.mode is SessionMode.ENCOUNTER, "the webbed goblin is still there to meet"


def test_leaving_draws_nothing():
    """The round in which a frightened goblin gets away and the encounter ends takes no draw from any stream."""
    session = _goblins(1, seed=1)
    _hold_the_attack(session)
    group = session.encounter.groups[0]
    (goblin_id,) = group.monster_ids
    web = EffectDefinition(kind="web", condition=Condition.ENTANGLED)
    attachment, _ = session.ledger.attach(
        web, goblin_id, clock=session.clock, allocator=session.allocator, registry=session.registry()
    )
    _frighten(session, group.id)
    session.ledger.release(attachment.effect_id, registry=session.registry())
    before = session.streams.export_states()

    waited = session.execute(Wait())

    assert _ended(waited) == "victory"
    assert session.streams.export_states() == before

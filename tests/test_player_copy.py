"""The player's copy of an event leaves out the authored ids the player view hides (#511, #441, #322, #513).

A player-visibility event can contain an id an adventure's author wrote for something the players haven't been shown:
the area behind a door, a cache the view lists only under its `feature:` handle, or the true template of a creature
they saw as another. `player_copy` returns the event with those fields blank, and the events carry opaque handles and
family ids beside them so a client can still join each event to the view. The tests first reproduce each leak of the
audit in #511 through play, then pin the function's contract: `None` exactly for a referee event, the same class and
code otherwise, a copy that validates, a stored event left as it was, and a `format_message` line with nothing
authored in it. The last test checks that every text field of every player event class is either withheld or on an
allowlist with a reason, so a new field can't leak unnoticed.
"""

import json
import typing

import pytest
from pydantic import BaseModel, TypeAdapter

from crawl_fixtures import build_party
from osrlib.core.events import TurningTypeOutcome, UndeadTurnedEvent, Visibility
from osrlib.core.items import Coins
from osrlib.core.monsters import MonsterTemplate
from osrlib.crawl import events as crawl_events
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    BattleDeclaration,
    EngageBattle,
    EnterDungeon,
    GrantItem,
    InspectTreasure,
    LightSource,
    MoveParty,
    OpenDoor,
    ResolveBattleRound,
    Search,
    SessionMode,
    SpawnMonsters,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    FeatureSpec,
    LevelSpec,
    TrapEffect,
    TrapSpec,
    WanderingSpec,
    edge_key,
)
from osrlib.crawl.events import (
    ALL_EVENT_CLASSES,
    AnyEvent,
    MonsterDefeatedEvent,
    SearchCompletedEvent,
    TrapEvent,
    parse_any_event,
    player_copy,
)
from osrlib.crawl.session import GameSession
from osrlib.data import load_monsters
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game
from test_battle import hold_all
from test_events_kernel import all_shipped_events, sample_event

ROSTER = (("Brakk", "fighter"), ("Sable", "thief"), ("Wynn", "cleric"), ("Durin", "dwarf"))
MEMBERS = ("character-0001", "character-0002", "character-0003", "character-0004")
CLERIC = "character-0003"
SEEDS = range(1, 300)
WYRM = "hall_of_the_sleeping_wyrm"


def lit_session(adventure: Adventure, seed: int) -> GameSession:
    """A fighter, a thief, a cleric, and a dwarf in the dungeon with a torch burning."""
    session = GameSession.new(build_party(ROSTER), adventure, seed=seed)
    session.execute(GrantItem(character_id="character-0001", item_id="torch", quantity=4))
    session.execute(GrantItem(character_id="character-0001", item_id="tinder_box"))
    session.execute(GrantItem(character_id="character-0002", item_id="thieves_tools"))
    assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
    for _ in range(20):
        lit = session.execute(LightSource(character_id="character-0001", item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            return session
    raise AssertionError("the torch never lit in twenty tinder attempts")


def adventure_of(level: LevelSpec, monsters: tuple[MonsterTemplate, ...] = ()) -> Adventure:
    return Adventure(
        name="Player copy",
        town=TownSpec(name="Threshold"),
        dungeons=(DungeonSpec(id="crypt", name="Crypt", levels=(level,)),),
        monsters=monsters,
    )


def wyrm_adventure() -> Adventure:
    """A corridor cell at (0, 0) and, through a door on its east side, a hall whose door is trapped."""
    hall = AreaSpec(
        id=WYRM,
        name="Hall",
        cells=((1, 0),),
        trap=TrapSpec(kind="room", trigger="open", effect=TrapEffect(manual="A blade drops.")),
    )
    level = LevelSpec(
        number=1,
        width=2,
        height=1,
        entrance=(0, 0),
        areas=(hall,),
        edges={edge_key((0, 0), Direction.EAST): Edge(kind=EdgeKind.DOOR, door=DoorSpec())},
        wandering=WanderingSpec(chance_in_six=0),
    )
    return adventure_of(level)


def vault_adventure(area_id: str = "vault") -> Adventure:
    """A one-cell vault with a room trap, a trapped strongbox, and a construction trick."""
    needle = TrapSpec(kind="treasure", trigger="open", effect=TrapEffect(manual="A needle pricks the hand."))
    vault = AreaSpec(
        id=area_id,
        name="Vault",
        cells=((0, 0),),
        trap=TrapSpec(kind="room", trigger="enter", effect=TrapEffect(manual="Dust falls.")),
        features=(
            FeatureSpec(id="poisoned_strongbox", kind="treasure_cache", cell=(0, 0), coins=Coins(gp=5), trap=needle),
            FeatureSpec(id="hidden_lever_wall", kind="construction_trick"),
        ),
    )
    level = LevelSpec(
        number=1, width=1, height=1, entrance=(0, 0), areas=(vault,), wandering=WanderingSpec(chance_in_six=0)
    )
    return adventure_of(level)


def disguised(base_id: str, template_id: str, family_id: str) -> MonsterTemplate:
    """A copy of a catalog template under another id that the players see as `family_id`."""
    base = load_monsters().get(base_id)
    data = base.model_dump()
    data.update(id=template_id, family_id=family_id)
    return MonsterTemplate.model_validate(data)


def search_until(session: GameSession, kind: str) -> tuple[list[TrapEvent], SearchCompletedEvent] | None:
    """Each member searches for `kind` until one finds something, and returns the result's trap events and search."""
    for member in MEMBERS:
        result = session.execute(Search(character_id=member, kind=kind))
        (completed,) = [event for event in result.events if isinstance(event, SearchCompletedEvent)]
        if completed.found:
            return [event for event in result.events if isinstance(event, TrapEvent)], completed
    return None


def player_text(event) -> str:
    """Everything a player's browser would receive for the event: its JSON and its line."""
    copy = player_copy(event)
    assert copy is not None
    return json.dumps(copy.model_dump(mode="json")) + format_message(copy)


def areas(session: GameSession) -> dict[str, str]:
    """The player view's entered areas, by handle, mapped to their authored id."""
    (level,) = session.view(Visibility.PLAYER).explored
    return {area.handle: area.id for area in level.areas}


# The audit's rows, reproduced through play.


def test_a_room_trap_found_through_a_door_names_the_room_only_by_its_handle():
    for seed in SEEDS:
        session = lit_session(wyrm_adventure(), seed)
        found = search_until(session, "room_traps")
        if found is None:
            continue
        (trap,), completed = found
        assert trap.trap_ref == f"crypt:1:{WYRM}", "the stored event keeps the authored id"
        assert completed.found == (f"room_trap:{WYRM}:east",)
        assert areas(session) == {}, "precondition: the party hasn't entered the hall"
        assert trap.area_handle is not None and trap.area_handle.startswith("area:")
        assert completed.found_handles == (f"room_trap:{trap.area_handle}:east",)
        for event in (trap, completed):
            assert WYRM not in player_text(event)
        assert format_message(player_copy(trap)) == f"{trap.character_id} finds a trap beyond the east door."
        assert format_message(player_copy(completed)) == (
            f"{completed.character_id} searches (room_traps) and finds: room_trap:east."
        )
        assert session.execute(OpenDoor(direction=Direction.EAST)).accepted
        assert session.execute(MoveParty(direction=Direction.EAST)).accepted
        assert areas(session) == {trap.area_handle: WYRM}, "the handle joins to the view once the party is inside"
        return
    raise AssertionError("no seed let the party find the trap")


def test_a_room_trap_sprung_by_opening_a_door_carries_the_door_and_the_handle():
    for seed in SEEDS:
        session = lit_session(wyrm_adventure(), seed)
        result = session.execute(OpenDoor(direction=Direction.EAST))
        sprung = [event for event in result.events if event.code == "exploration.trap.sprung"]
        if not sprung:
            continue
        (trap,) = sprung
        assert trap.trap_ref == f"crypt:1:{WYRM}"
        assert trap.direction == "east"
        assert areas(session) == {}
        assert WYRM not in player_text(trap)
        assert format_message(player_copy(trap)) == f"A trap springs on {trap.character_id}!"
        assert session.execute(MoveParty(direction=Direction.EAST)).accepted
        assert areas(session) == {trap.area_handle: WYRM}
        return
    raise AssertionError("no seed sprang the trap on the door")


def test_a_room_trap_found_inside_its_area_has_no_door_and_the_area_s_handle():
    for seed in SEEDS:
        session = lit_session(vault_adventure(), seed)
        found = search_until(session, "room_traps")
        if found is None:
            continue
        (trap,), completed = found
        assert trap.direction is None
        assert areas(session) == {trap.area_handle: "vault"}
        assert completed.found_handles == (f"room_trap:{trap.area_handle}",)
        assert "vault" not in player_text(completed)
        return
    raise AssertionError("no seed let the party find the trap")


def test_an_area_id_that_ends_in_a_direction_is_not_read_as_a_door():
    """#513: in `found`, `room_trap:hall:north` could be either form. `found_handles` has three parts, so no door."""
    for seed in SEEDS:
        session = lit_session(vault_adventure("hall:north"), seed)
        found = search_until(session, "room_traps")
        if found is None:
            continue
        (trap,), completed = found
        assert completed.found == ("room_trap:hall:north",)
        (entry,) = completed.found_handles
        assert entry.split(":") == ["room_trap", "area", trap.area_handle.removeprefix("area:")]
        assert format_message(player_copy(completed)).endswith("finds: room_trap.")
        return
    raise AssertionError("no seed let the party find the trap")


def test_a_treasure_trap_names_the_cache_only_by_its_handle():
    for seed in SEEDS:
        session = lit_session(vault_adventure(), seed)
        (level,) = session.view(Visibility.PLAYER).explored
        (cache,) = [feature for feature in level.features if feature.kind == "treasure_cache"]
        result = session.execute(InspectTreasure(character_id="character-0002", feature_id=cache.id))
        found = [event for event in result.events if isinstance(event, TrapEvent)]
        if not found:
            continue
        assert found[0].trap_ref == "crypt:1:poisoned_strongbox"
        copy = player_copy(found[0])
        assert (copy.trap_ref, copy.feature_id, copy.area_handle) == ("", cache.id, None)
        assert "poisoned_strongbox" not in player_text(found[0])
        return
    raise AssertionError("no seed let the thief find the trap")


def test_a_construction_trick_names_the_feature_only_by_its_handle():
    for seed in SEEDS:
        session = lit_session(vault_adventure(), seed)
        found = search_until(session, "construction")
        if found is None:
            continue
        _, completed = found
        (handle,) = completed.feature_ids
        assert completed.found == ("construction:hidden_lever_wall",)
        assert completed.found_handles == (f"construction:{handle}",)
        assert "hidden_lever_wall" not in player_text(completed)
        assert format_message(player_copy(completed)).endswith("finds: construction.")
        return
    raise AssertionError("no seed let a member find the trick")


def test_a_slain_disguised_monster_is_named_by_the_family_the_players_saw():
    """#441 and #511: a creature the players see as a goblin is slain, and the copy doesn't say what it was."""
    shapechanger = disguised("goblin", "shapechanger", "goblin")
    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), wandering=WanderingSpec(chance_in_six=0))
    session = GameSession.new(build_party(), adventure_of(level, (shapechanger,)), seed=3)
    assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
    assert session.execute(SpawnMonsters(template_id="shapechanger", count_fixed=1, distance_feet=0)).accepted
    if session.mode is SessionMode.ENCOUNTER:
        assert session.execute(EngageBattle()).accepted
    assert [group.family_id for group in session.view(Visibility.PLAYER).encounter.groups] == ["goblin"]
    for _ in range(20):
        (group,) = session.encounter.groups
        attackers = session.party.living_members()[:2]
        declarations = tuple(
            BattleDeclaration(character_id=member.id, action="attack", target_group_id=group.id) for member in attackers
        )
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=declarations)))
        defeated = [event for event in result.events if isinstance(event, MonsterDefeatedEvent)]
        if defeated:
            break
    else:
        raise AssertionError("the party never slew the goblin")
    (event,) = defeated
    assert (event.template_id, event.family_id, event.visibility) == ("shapechanger", "goblin", Visibility.PLAYER)
    copy = player_copy(event)
    assert (copy.template_id, copy.xp, copy.family_id) == ("", 0, "goblin")
    assert "shapechanger" not in player_text(event)
    assert format_message(copy) == f"{event.monster_id} (goblin) is slain."
    assert format_message(event) == f"{event.monster_id} (shapechanger) is slain.", "the referee's line is unchanged"


def test_a_turning_outcome_is_named_by_the_family_the_players_see():
    """#441 and #511: turning a kind of undead the players see as skeletons doesn't name its template or column."""
    hollow = disguised("zombie", "hollow_knight", "skeleton")
    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), wandering=WanderingSpec(chance_in_six=0))
    session = GameSession.new(build_party(), adventure_of(level, (hollow,)), seed=5)
    assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
    assert session.execute(SpawnMonsters(template_id="hollow_knight", count_fixed=2, distance_feet=60)).accepted
    if session.mode is SessionMode.ENCOUNTER:
        assert session.execute(EngageBattle()).accepted
    turning = BattleDeclaration(character_id=CLERIC, action="turn_undead")
    result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(turning,))))
    assert result.accepted, result.rejections
    (event,) = [event for event in result.events if isinstance(event, UndeadTurnedEvent)]
    (kind,) = event.types
    assert (kind.template_id, kind.family_id) == ("hollow_knight", "skeleton")
    assert kind.column is not None
    (copied,) = player_copy(event).types
    assert (copied.template_id, copied.column, copied.threshold) == ("", None, None)
    assert (copied.family_id, copied.outcome) == ("skeleton", kind.outcome)
    assert "hollow_knight" not in player_text(event)


# The contract.


def every_event():
    """One sample of every event class and code, as `tests/test_events_kernel.py` builds them."""
    return [sample_event(event_class, code) for event_class, code in all_shipped_events()]


@pytest.mark.parametrize("event", every_event(), ids=lambda event: event.code)
def test_none_exactly_for_a_referee_event_and_a_valid_copy_of_the_same_class_otherwise(event):
    before = event.model_dump(mode="json")
    copy = player_copy(event)
    assert event.model_dump(mode="json") == before, "the stored event is not changed"
    if event.visibility is Visibility.REFEREE:
        assert copy is None
        return
    assert type(copy) is type(event)
    assert (copy.code, copy.visibility) == (event.code, event.visibility)
    payload = copy.model_dump(mode="json")
    assert TypeAdapter(AnyEvent).validate_python(payload) == copy
    assert parse_any_event(payload) == copy
    assert format_message(copy)
    assert player_copy(copy) == copy, "a copy has nothing left to blank"


def full_events():
    """Events with every withheld field set to an authored value."""
    return [
        TrapEvent(code="exploration.trap.sprung", trap_ref="crypt:1:lich_crypt", area_handle="area:00", direction="n"),
        SearchCompletedEvent(
            code="exploration.search.found",
            character_id="character-0001",
            kind="construction",
            found=("construction:cursed_idol",),
            feature_ids=("feature:00",),
            found_handles=("construction:feature:00",),
        ),
        MonsterDefeatedEvent(
            monster_id="monster-0001", template_id="doppelganger", outcome="slain", xp=125, family_id="goblin"
        ),
        UndeadTurnedEvent(
            code="magic.turning.turned",
            caster_id="character-0003",
            roll=9,
            hd_pool=7,
            types=(
                TurningTypeOutcome(template_id="wight", column="3HD", outcome="turn", threshold=9, family_id="wight"),
                TurningTypeOutcome(template_id="shapechanger", outcome="unaffected", family_id="goblin"),
            ),
            affected_ids=("monster-0001",),
        ),
    ]


@pytest.mark.parametrize("event", full_events(), ids=lambda event: event.code)
def test_every_withheld_field_is_blank_in_the_copy_and_kept_in_the_event(event):
    stored = event.model_dump(mode="json")
    copy = player_copy(event)
    assert copy is not None
    assert TypeAdapter(AnyEvent).validate_python(copy.model_dump(mode="json")) == copy
    for path, blank in crawl_events._WITHHELD_FROM_PLAYERS[type(event)].items():
        assert values_at(copy.model_dump(), path) and all(
            value == blank for value in values_at(copy.model_dump(), path)
        )
        assert any(value != blank for value in values_at(event.model_dump(), path)), "the fixture sets every field"
    assert event.model_dump(mode="json") == stored
    for authored in ("lich_crypt", "cursed_idol", "doppelganger", "shapechanger", "3HD"):
        assert authored not in json.dumps(copy.model_dump(mode="json")) + format_message(copy)


def values_at(data: dict, path: str) -> list:
    name, _, rest = path.partition(".")
    if not rest:
        return [data[name]]
    return [value for entry in data[name] for value in values_at(entry, rest)]


def test_an_event_recorded_by_osrlib_2_14_1_validates_and_copies():
    trap = TrapEvent.model_validate({"event_type": "trap", "code": "exploration.trap.found", "trap_ref": "crypt:1:x"})
    search = SearchCompletedEvent.model_validate(
        {
            "event_type": "search_completed",
            "code": "exploration.search.found",
            "character_id": "character-0001",
            "kind": "room_traps",
            "found": ["room_trap:x"],
        }
    )
    defeated = MonsterDefeatedEvent.model_validate(
        {"event_type": "monster_defeated", "monster_id": "monster-0001", "template_id": "goblin", "outcome": "slain"}
        | {"xp": 5}
    )
    assert (trap.area_handle, search.found_handles, defeated.family_id) == (None, (), None)
    assert format_message(player_copy(trap)) == "The party finds a trap."
    assert format_message(player_copy(search)) == "character-0001 searches (room_traps) and finds something."
    assert format_message(player_copy(defeated)) == "monster-0001 is slain."


def test_a_record_osrlib_has_no_class_for_keeps_only_its_type_code_and_visibility():
    record = {"event_type": "teleported", "code": "exploration.party.teleported", "visibility": "player", "to": "x"}
    copy = player_copy(record)
    assert copy == {"event_type": "teleported", "code": "exploration.party.teleported", "visibility": "player"}
    assert record["to"] == "x", "the stored record is not changed"
    assert player_copy({**record, "visibility": "referee"}) is None
    assert player_copy({"event_type": "teleported", "code": "exploration.party.teleported"}) is None


def test_every_entry_of_a_loaded_event_log_has_a_copy_or_none():
    document = json.loads(json.dumps(save_game(lit_session(wyrm_adventure(), 1))))
    document["payload"]["event_log"].append(
        {"event_type": "teleported", "code": "x.y", "visibility": "player", "to": "x"}
    )
    restored = load_game(document)
    assert isinstance(restored.event_log[-1], dict), "precondition: the log keeps the unknown record as a dict"
    copies = [player_copy(entry) for entry in restored.event_log]
    players = [
        entry
        for entry in restored.event_log
        if (entry.get("visibility") if isinstance(entry, dict) else entry.visibility) == "player"
    ]
    assert len([copy for copy in copies if copy is not None]) == len(players)
    assert copies[-1] == {"event_type": "teleported", "code": "x.y", "visibility": "player"}


def test_anything_else_is_refused():
    with pytest.raises(TypeError):
        player_copy(["not", "an", "event"])  # type: ignore[call-overload]


# No new field can leak unnoticed.

ALLOWED: dict[str, str] = {}
"""The text fields of player events that the copy keeps, as `"Class.field"`, each with the reason it is safe."""


def _allow(reason: str, *fields: str) -> None:
    for field in fields:
        ALLOWED[field] = reason


_allow(
    "a session-minted id or a party member's id, never authored",
    "InitiativeRolledEvent.entries.key",
    "InitiativeRolledEvent.order",
    "AttackRolledEvent.attacker_id",
    "AttackRolledEvent.defender_id",
    "DamageDealtEvent.target_id",
    "DamageDealtEvent.attacker_id",
    "DamageAbsorbedEvent.target_id",
    "DamageAbsorbedEvent.attacker_id",
    "SavingThrowRolledEvent.target_id",
    "ConditionGainedEvent.target_id",
    "ConditionGainedEvent.effect_id",
    "ConditionRemovedEvent.target_id",
    "ConditionRemovedEvent.effect_id",
    "HealingAppliedEvent.target_id",
    "DeathEvent.target_id",
    "EquipmentDestroyedEvent.target_id",
    "LevelDrainedEvent.target_id",
    "MonsterRevivedEvent.target_id",
    "SpellsMemorizedEvent.caster_id",
    "SpellCastEvent.caster_id",
    "SpellCastEvent.target_ids",
    "SpellDisruptedEvent.caster_id",
    "DeclarationFizzledEvent.actor_id",
    "DeclarationFizzledEvent.target_id",
    "DeclarationFizzledEvent.group_id",
    "SpellForgottenEvent.caster_id",
    "SpellBookUpdatedEvent.caster_id",
    "UndeadTurnedEvent.caster_id",
    "UndeadTurnedEvent.affected_ids",
    "MagicDispelledEvent.caster_id",
    "MagicDispelledEvent.released_effect_ids",
    "MagicDispelledEvent.surviving_effect_ids",
    "PartyReorderedEvent.order",
    "DoorEvent.character_id",
    "ListenedEvent.character_id",
    "SearchCompletedEvent.character_id",
    "TrapEvent.character_id",
    "ItemAcquiredEvent.character_id",
    "ItemConsumedEvent.character_id",
    "ItemsDroppedEvent.character_id",
    "ItemsGivenEvent.character_id",
    "ItemsGivenEvent.recipient_id",
    "LightEvent.character_id",
    "ProvisionsEvent.character_id",
    "EncounterGroupJoinedEvent.group_id",
    "SpellDeclaredEvent.caster_id",
    "GroupMovedEvent.group_id",
    "MemberMovedEvent.character_id",
    "MemberMovedEvent.group_id",
    "MemberWithdrewEvent.character_id",
    "MemberWithdrewEvent.replacement_id",
    "HideAttemptedEvent.character_id",
    "MonsterFledEvent.group_id",
    "MonsterEscapedEvent.group_id",
    "MonstersLeftBehindEvent.group_id",
    "MonstersLeftBehindEvent.source_group_id",
    "MonsterDefeatedEvent.monster_id",
    "ItemUsedEvent.character_id",
    "ItemUsedEvent.instance_id",
    "ItemUsedEvent.target_id",
    "ItemIdentifiedEvent.instance_id",
    "CurseRevealedEvent.character_id",
    "CurseRevealedEvent.instance_id",
    "AdventureXpAwardEvent.survivors",
    "TreasureSoldEvent.character_id",
    "TreasureSoldEvent.instance_ids",
    "HealingPurchasedEvent.character_id",
    "HealingPurchasedEvent.payers",
    "XpAwardedEvent.character_id",
    "CharacterLeveledUpEvent.character_id",
    "ItemsRemovedEvent.character_id",
    "MemberAddedEvent.character_id",
    "MemberRemovedEvent.character_id",
    "MemberRemovedEvent.given_to",
)
_allow(
    "a value from a fixed set that osrlib defines, like a direction, a kind, or an outcome",
    "DamageDealtEvent.keys",
    "DamageAbsorbedEvent.keys",
    "SavingThrowRolledEvent.category",
    "ConditionGainedEvent.condition",
    "ConditionRemovedEvent.condition",
    "HealingAppliedEvent.source",
    "SpellCastEvent.mode",
    "SpellDisruptedEvent.reason",
    "DeclarationFizzledEvent.reason",
    "UndeadTurnedEvent.types.outcome",
    "PartyMovedEvent.facing",
    "LocationEnteredEvent.location_kind",
    "LocationEnteredEvent.via",
    "DoorEvent.direction",
    "ListenedEvent.direction",
    "SearchCompletedEvent.kind",
    "TrapEvent.direction",
    "ItemAcquiredEvent.origin",
    "LightEvent.source",
    "RestedEvent.kind",
    "ProvisionsEvent.kind",
    "StanceChangedEvent.stance",
    "EncounterEndedEvent.outcome",
    "MemberMovedEvent.move",
    "MonsterDefeatedEvent.outcome",
    "HealingPurchasedEvent.service",
    "GameOverEvent.reason",
)
_allow(
    "an opaque handle or a family id, which the player view shows",
    "SearchCompletedEvent.feature_ids",
    "SearchCompletedEvent.found_handles",
    "TrapEvent.feature_id",
    "TrapEvent.area_handle",
    "UndeadTurnedEvent.types.family_id",
    "MonsterDefeatedEvent.family_id",
)
_allow(
    "a catalog id of the players' own gear or spells, or an instance id for a valuable or magic item",
    "EquipmentDestroyedEvent.saved_items",
    "SpellsMemorizedEvent.prepared.spell_id",
    "SpellCastEvent.spell_id",
    "SpellDisruptedEvent.spell_id",
    "DeclarationFizzledEvent.item_id",
    "SpellForgottenEvent.spell_id",
    "SpellBookUpdatedEvent.spell_id",
    "SpellDeclaredEvent.spell_id",
    "ItemAcquiredEvent.item_ids",
    "ItemConsumedEvent.item_id",
    "ItemsDroppedEvent.item_ids",
    "ItemsLeftBehindEvent.item_ids",
    "ItemsGivenEvent.item_ids",
    "LootDroppedEvent.item_ids",
    "ItemsRemovedEvent.item_ids",
    "MemberAddedEvent.class_id",
)
_allow(
    "a name as the players see it: an item's or a group's label, which keeps an unidentified item unidentified",
    "EquipmentDestroyedEvent.item_names",
    "EquipmentDestroyedEvent.saved_item_names",
    "EquipmentDestroyedEvent.saved_item_names_plural",
    "SpellCastEvent.mode_display_name",
    "DeclarationFizzledEvent.item_names",
    "DeclarationFizzledEvent.item_names_plural",
    "ItemAcquiredEvent.item_names",
    "ItemAcquiredEvent.item_names_plural",
    "ItemConsumedEvent.item_names",
    "ItemConsumedEvent.item_names_plural",
    "ItemsDroppedEvent.item_names",
    "ItemsDroppedEvent.item_names_plural",
    "ItemsLeftBehindEvent.item_names",
    "ItemsLeftBehindEvent.item_names_plural",
    "ItemsGivenEvent.item_names",
    "ItemsGivenEvent.item_names_plural",
    "EncounterStartedEvent.monster_name",
    "EncounterStartedEvent.monster_name_plural",
    "EncounterStartedEvent.group_labels",
    "EncounterStartedEvent.group_labels_plural",
    "EncounterGroupJoinedEvent.label",
    "EncounterGroupJoinedEvent.label_plural",
    "LootDroppedEvent.item_names",
    "LootDroppedEvent.item_names_plural",
    "ItemUsedEvent.item_names",
    "ItemUsedEvent.item_names_plural",
    "CurseRevealedEvent.item_names",
    "CurseRevealedEvent.item_names_plural",
    "TreasureSoldEvent.item_names",
    "TreasureSoldEvent.item_names_plural",
    "ItemsRemovedEvent.item_names",
    "ItemsRemovedEvent.item_names_plural",
    "MemberAddedEvent.name",
    "MemberRemovedEvent.name",
    "CharacterLeveledUpEvent.title",
)
_allow(
    "what the players see happen: the attack the attacker makes, or what the rules say befalls a slain member",
    "AttackRolledEvent.attack_name",
    "LevelDrainedEvent.spawn_consequence",
)
_allow(
    "the identity the event reveals to the players at that moment, as identifying the item or springing its curse does",
    "ItemIdentifiedEvent.template_id",
    "ItemIdentifiedEvent.display_name",
    "ItemIdentifiedEvent.display_name_plural",
    "CurseRevealedEvent.template_id",
    "ItemUsedEvent.manual",
)
_allow(
    "the place the party enters, which the player view lists from then on",
    "LocationEnteredEvent.location_id",
    "LocationEnteredEvent.display_name",
    "LocationEnteredEvent.dungeon_id",
    "LocationEnteredEvent.transition_ref",
)
_allow(
    "text the adventure's author wrote for the players to read at that moment",
    "PartyMovedEvent.narrative",
    "LocationEnteredEvent.narrative",
    "DoorEvent.narrative",
    "JournalEntryAddedEvent.text",
    "QuestActivatedEvent.quest_id",
    "QuestActivatedEvent.name",
    "QuestActivatedEvent.narrative",
    "ObjectiveRevealedEvent.quest_id",
    "ObjectiveRevealedEvent.quest_name",
    "ObjectiveRevealedEvent.objective_id",
    "ObjectiveRevealedEvent.name",
    "ObjectiveRevealedEvent.narrative",
    "ObjectiveCompletedEvent.quest_id",
    "ObjectiveCompletedEvent.quest_name",
    "ObjectiveCompletedEvent.objective_id",
    "ObjectiveCompletedEvent.name",
    "ObjectiveCompletedEvent.narrative",
    "QuestCompletedEvent.quest_id",
    "QuestCompletedEvent.name",
    "QuestCompletedEvent.narrative",
    "AdventureCompletedEvent.quest_id",
    "AdventureCompletedEvent.name",
    "AdventureCompletedEvent.narrative",
)

BASE_FIELDS = ("event_type", "code", "visibility")
"""Every event's own fields: the class's fixed type, the message code, and who may see it."""


def _inner(annotation) -> list:
    """The `str` and model types an annotation contains, at any depth of unions, tuples, and mappings."""
    if annotation is str:
        return [str]
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    return [inner for arg in typing.get_args(annotation) for inner in _inner(arg)]


def _text_fields(model: type[BaseModel], prefix: str = "") -> list[str]:
    fields = []
    for name, field in model.model_fields.items():
        inner = _inner(field.annotation)
        if str in inner:
            fields.append(prefix + name)
        for nested in inner:
            if nested is not str:
                fields.extend(_text_fields(nested, f"{prefix}{name}."))
    return fields


def test_every_text_field_of_a_player_event_is_withheld_or_allowed_with_a_reason():
    unaccounted = []
    seen = set()
    for event_class in ALL_EVENT_CLASSES:
        if event_class.model_fields["visibility"].default is not Visibility.PLAYER:
            continue
        withheld = crawl_events._WITHHELD_FROM_PLAYERS.get(event_class, {})
        for field in _text_fields(event_class):
            if field in BASE_FIELDS:
                continue
            key = f"{event_class.__name__}.{field}"
            seen.add(key)
            if field in withheld:
                assert key not in ALLOWED, f"{key} is both withheld and allowed"
            elif key not in ALLOWED:
                unaccounted.append(key)
    assert unaccounted == [], (
        f"declare each of these withheld in _WITHHELD_FROM_PLAYERS or allow it here: {unaccounted}"
    )
    assert set(ALLOWED) <= seen, f"allowed fields that no player event has: {sorted(set(ALLOWED) - seen)}"

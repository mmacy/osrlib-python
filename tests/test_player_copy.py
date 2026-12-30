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

import collections.abc
import enum
import json
import types
import typing

import pytest
from pydantic import BaseModel, TypeAdapter

from crawl_fixtures import build_party
from osrlib.core.effects import ModifierSpec
from osrlib.core.events import (
    HitPointsReportedEvent,
    LevelDrainedEvent,
    TurningTypeOutcome,
    UndeadTurnedEvent,
    Visibility,
)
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
    FeatureUsedEvent,
    LastingModifierEvent,
    MonsterDefeatedEvent,
    SearchCompletedEvent,
    SearchFind,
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
        town=TownSpec(name="Startingdale"),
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


def threshold_adventure() -> Adventure:
    """A corridor cell at (0, 0) and, across an open side on its east, a hall with a room trap that springs on entry."""
    hall = AreaSpec(
        id=WYRM,
        name="Hall",
        cells=((1, 0),),
        trap=TrapSpec(kind="room", trigger="enter", effect=TrapEffect(manual="A blade drops.")),
    )
    level = LevelSpec(
        number=1,
        width=2,
        height=1,
        entrance=(0, 0),
        areas=(hall,),
        edges={edge_key((0, 0), Direction.EAST): Edge(kind=EdgeKind.OPEN)},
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


def disguised(base_id: str, template_id: str, family_id: str, display: str | None = None) -> MonsterTemplate:
    """A copy of a catalog template under another id that the players see as `family_id`, named `display`."""
    base = load_monsters().get(base_id)
    data = base.model_dump()
    data.update(id=template_id, family_id=family_id)
    if display is not None:
        data.update(display_name=display, display_name_plural=display + "s")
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


def test_a_room_trap_found_across_an_open_side_is_worded_as_a_side_not_a_door():
    for seed in SEEDS:
        session = lit_session(threshold_adventure(), seed)
        found = search_until(session, "room_traps")
        if found is None:
            continue
        (trap,), _ = found
        assert trap.direction == "east"
        assert format_message(player_copy(trap)) == f"{trap.character_id} finds a trap beyond the east side."
        return
    raise AssertionError("no seed let the party find the trap")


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
        assert completed.finds == (SearchFind(kind="room_trap", direction="east", area_handle=trap.area_handle),)
        for event in (trap, completed):
            assert WYRM not in player_text(event)
        assert format_message(player_copy(trap)) == f"{trap.character_id} finds a trap beyond the east side."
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
        assert completed.finds == (SearchFind(kind="room_trap", area_handle=trap.area_handle),)
        assert "vault" not in player_text(completed)
        return
    raise AssertionError("no seed let the party find the trap")


def test_an_area_id_that_ends_in_a_direction_is_not_read_as_a_door():
    """#513: in `found`, `room_trap:hall:north` could be either form. The structured find has no direction."""
    for seed in SEEDS:
        session = lit_session(vault_adventure("hall:north"), seed)
        found = search_until(session, "room_traps")
        if found is None:
            continue
        (trap,), completed = found
        assert completed.found == ("room_trap:hall:north",)
        (find,) = completed.finds
        assert (find.kind, find.direction, find.area_handle) == ("room_trap", None, trap.area_handle)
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
        assert completed.finds == (SearchFind(kind="construction", feature_id=handle),)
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
    assert event.group_id == group.id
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
    assert kind.group_ids == tuple(group.id for group in session.encounter.groups)
    assert kind.column is not None
    (copied,) = player_copy(event).types
    assert (copied.template_id, copied.column, copied.threshold) == ("", None, None)
    assert (copied.family_id, copied.outcome) == ("skeleton", kind.outcome)
    assert "hollow_knight" not in player_text(event)


def test_a_member_slain_by_a_disguised_undead_s_drain_isn_t_told_what_it_was():
    """A wight the players see as a skeleton drains a member to death, and the copy doesn't name the wight."""
    hollow = disguised("wight", "hollow_lord", "skeleton", display="skeleton")
    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), wandering=WanderingSpec(chance_in_six=0))
    for seed in range(1, 40):
        session = GameSession.new(build_party(), adventure_of(level, (hollow,)), seed=seed)
        assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
        assert session.execute(SpawnMonsters(template_id="hollow_lord", count_fixed=1, distance_feet=0)).accepted
        if session.mode is SessionMode.ENCOUNTER:
            assert session.execute(EngageBattle()).accepted
        for _ in range(10):
            if session.mode is not SessionMode.BATTLE:
                break
            result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
            slain = [event for event in result.events if event.code == "combat.drain.slain"]
            if slain and slain[0].spawn_consequence:
                (event,) = slain[:1]
                assert "wight" in event.spawn_consequence, "precondition: the stored event contains the wight's name"
                assert player_copy(event).spawn_consequence is None
                assert "wight" not in player_text(event)
                return
    raise AssertionError("no seed let the wight drain a member to death")


def test_a_path_that_reaches_into_a_mapping_is_refused():
    with pytest.raises(TypeError, match="reaches into dict"):
        crawl_events._blank({"names": {"a": "b"}}, "names.a", "")


# The family the copy names is the family the view shows.


def group_scenarios():
    """Named groups of templates for one encounter, each `(label, [(template id, count), ...])`."""
    return {
        "a disguised goblin among goblins": [("goblin", [("shapechanger", 1), ("goblin", 2)])],
        "a disguised undead among skeletons": [("skeleton", [("hollow_knight", 1), ("skeleton", 2)])],
        "a group of two families under one label": [("dead things", [("skeleton", 2), ("zombie", 1)])],
        "a disguised undead in a group of its own": [
            ("skeleton", [("hollow_knight", 2)]),
            ("skeleton", [("skeleton", 2)]),
        ],
    }


def families_shown(session: GameSession, known: dict[str, str | None]) -> None:
    view = session.view(Visibility.PLAYER)
    if view.encounter is not None:
        known.update({group.id: group.family_id for group in view.encounter.groups})


def fight_a_round(session: GameSession, *, turn: bool):
    """Resolve one round in which every member who can attacks the first group standing, and the cleric turns undead.

    A declaration the session refuses becomes a hold, so the round always resolves.
    """
    from osrlib.core.effects import Condition, has_condition

    targets = [
        group
        for group in session.encounter.groups
        if not group.fled
        and any(not has_condition(session.combatant(monster_id), Condition.DEAD) for monster_id in group.monster_ids)
    ]
    declarations = {}
    for member in session.party.living_members():
        if member.id == CLERIC and turn:
            declarations[member.id] = BattleDeclaration(character_id=member.id, action="turn_undead")
        elif targets:
            declarations[member.id] = BattleDeclaration(
                character_id=member.id, action="attack", target_group_id=targets[0].id
            )
    for _ in range(4):
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=tuple(declarations.values()))))
        if result.accepted:
            return result
        refused = {rejection.params.get("character") for rejection in result.rejections}
        if not refused & set(declarations):
            break
        for character_id in refused & set(declarations):
            del declarations[character_id]
    raise AssertionError(result.rejections)


@pytest.mark.parametrize("scenario", list(group_scenarios()))
def test_every_copy_names_the_family_the_view_showed_for_the_group(scenario):
    """Over battles with disguised and relabelled creatures, each copy's family is the view's, or `None`.

    The test also checks that no event is looser than its class: an instance may be referee where its class is
    player, as the `DoorEvent` of a referee's `SetDoorState` is, and never player where its class is referee. The leak
    test below relies on that. The classes in `SHOWN_BY_THE_SESSION` are the exception, and the leak test reads their
    fields too: a `HitPointsReportedEvent` is a player event when it's about a party member, and only then (#787).
    """
    from osrlib.crawl.encounter import start_encounter

    templates = (disguised("goblin", "shapechanger", "goblin"), disguised("zombie", "hollow_knight", "skeleton"))
    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), wandering=WanderingSpec(chance_in_six=0))
    seen = {"defeats": 0, "turnings": 0}
    for seed in range(1, 5):
        session = GameSession.new(build_party(), adventure_of(level, templates), seed=seed)
        assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
        groups = [
            (label, [monster for template_id, count in members for monster in session.spawn(template_id, count)])
            for label, members in group_scenarios()[scenario]
        ]
        start_encounter(session, groups=groups, kind="spawned", distance_feet=0, party_aware=True)
        known: dict[str, str | None] = {}
        families_shown(session, known)
        if session.mode is SessionMode.ENCOUNTER:
            assert session.execute(EngageBattle()).accepted
        for round_number in range(12):
            if session.mode is not SessionMode.BATTLE:
                break
            families_shown(session, known)
            result = fight_a_round(session, turn=round_number % 3 == 0)
            for event in result.events:
                default = type(event).model_fields["visibility"].default
                if isinstance(event, SHOWN_BY_THE_SESSION):
                    about_a_member = event.target_id in {member.id for member in session.party.members}
                    assert (event.visibility is Visibility.PLAYER) == about_a_member, event
                else:
                    assert not (default is Visibility.REFEREE and event.visibility is Visibility.PLAYER), event
                copy = player_copy(event)
                if isinstance(copy, MonsterDefeatedEvent):
                    seen["defeats"] += 1
                    assert copy.family_id == known[copy.group_id], (scenario, copy)
                if isinstance(copy, UndeadTurnedEvent):
                    for outcome in copy.types:
                        seen["turnings"] += 1
                        shown = {known[group_id] for group_id in outcome.group_ids}
                        assert outcome.group_ids, outcome
                        assert outcome.family_id == (shown.pop() if len(shown) == 1 else None), (scenario, outcome)
    assert seen["defeats"] and seen["turnings"], seen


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
        FeatureUsedEvent(
            feature_id="cursed_idol",
            feature_handle="feature:00",
            use_id="free_the_demon",
            use_handle="use:00",
            dungeon_id="crypt",
            level_number=1,
            label="Turn the idol",
            character_id="character-0001",
        ),
        LastingModifierEvent(
            code="party.modifier.laid",
            character_id="character-0001",
            modifier_id="demon_curse",
            modifier_handle="modifier:00",
            label="The idol's curse",
            modifiers=(ModifierSpec(kind="attack_bonus", value=-2),),
        ),
        SearchCompletedEvent(
            code="exploration.search.found",
            character_id="character-0001",
            kind="construction",
            found=("construction:cursed_idol",),
            feature_ids=("feature:00",),
            finds=(SearchFind(kind="construction", feature_id="feature:00"),),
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
        LevelDrainedEvent(
            code="combat.drain.slain",
            target_id="character-0001",
            levels_lost=1,
            new_level=0,
            hp_lost=4,
            spawn_consequence="A person drained of all levels becomes a lich_crypt wight in 1d4 days.",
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
    for authored in ("lich_crypt", "cursed_idol", "doppelganger", "shapechanger", "3HD", "demon_curse"):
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
    assert (trap.area_handle, search.finds, defeated.family_id, defeated.group_id) == (None, (), None, None)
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
    document["payload"]["run"]["event_log"].append(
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

SHOWN_BY_THE_SESSION = (HitPointsReportedEvent,)
"""The classes whose default visibility is referee and whose events a session can show the players (#787)."""

ALLOWED: dict[str, str] = {}
"""The text fields of player events that the copy keeps, as `"Class.field"`, each with the reason it is safe."""


def _allow(reason: str, *fields: str) -> None:
    for field in fields:
        ALLOWED[field] = reason


_allow(
    "an effect id, which the copy replaces with the player id that counts only the effects the players were shown",
    "ConditionGainedEvent.effect_id",
    "ConditionRemovedEvent.effect_id",
    "MagicDispelledEvent.released_effect_ids",
    "MagicDispelledEvent.surviving_effect_ids",
)
_allow(
    "a player effect id, which the copy moves into the effect id field and empties here",
    "ConditionGainedEvent.player_effect_id",
    "ConditionRemovedEvent.player_effect_id",
    "MagicDispelledEvent.released_player_effect_ids",
    "MagicDispelledEvent.surviving_player_effect_ids",
)
_allow(
    "a session-minted id or a party member's id, never authored",
    "InitiativeRolledEvent.entries.key",
    "InitiativeRolledEvent.order",
    "InitiativeRolledEvent.fixed.key",
    "TacticalInitiativeRolledEvent.entries.key",
    "TacticalInitiativeRolledEvent.order",
    "TacticalInitiativeRolledEvent.fixed.key",
    "TacticalInitiativeRolledEvent.unseen",
    "AttackRolledEvent.attacker_id",
    "AttackRolledEvent.defender_id",
    "DamageDealtEvent.target_id",
    "DamageDealtEvent.attacker_id",
    "DamageAbsorbedEvent.target_id",
    "DamageAbsorbedEvent.attacker_id",
    "SavingThrowRolledEvent.target_id",
    "ConditionGainedEvent.target_id",
    "ConditionRemovedEvent.target_id",
    "HealingAppliedEvent.target_id",
    "HitPointsReportedEvent.target_id",
    "DeathEvent.target_id",
    "EquipmentDestroyedEvent.target_id",
    "LevelDrainedEvent.target_id",
    "MonsterRevivedEvent.target_id",
    "MirrorImageDestroyedEvent.target_id",
    "MirrorImageDestroyedEvent.attacker_id",
    "SpellsMemorizedEvent.caster_id",
    "SpellCastEvent.caster_id",
    "SpellCastEvent.target_ids",
    "SpellDisruptedEvent.caster_id",
    "DeclarationFizzledEvent.actor_id",
    "DeclarationFizzledEvent.target_id",
    "DeclarationFizzledEvent.group_id",
    "FallenStruckEvent.character_id",
    "FallenStruckEvent.target_id",
    "FallenStruckEvent.group_id",
    "SpellForgottenEvent.caster_id",
    "SpellBookUpdatedEvent.caster_id",
    "UndeadTurnedEvent.caster_id",
    "UndeadTurnedEvent.affected_ids",
    "MagicDispelledEvent.caster_id",
    "PartyReorderedEvent.order",
    "DoorEvent.character_id",
    "ListenedEvent.character_id",
    "SearchCompletedEvent.character_id",
    "TrapEvent.character_id",
    "FeatureUsedEvent.character_id",
    "HazardAppliedEvent.character_ids",
    "LastingModifierEvent.character_id",
    "ItemAcquiredEvent.character_id",
    "ItemAcquiredEvent.payers",
    "ItemConsumedEvent.character_id",
    "ItemsDroppedEvent.character_id",
    "ItemsGivenEvent.character_id",
    "ItemsGivenEvent.recipient_id",
    "ItemReadiedEvent.character_id",
    "LightEvent.character_id",
    "ProvisionsEvent.character_id",
    "ProvisionsEvent.from_id",
    "EncounterGroupJoinedEvent.group_id",
    "SpellDeclaredEvent.caster_id",
    "DeclarationDroppedEvent.character_id",
    "GroupMovedEvent.group_id",
    "GroupApproachedEvent.group_id",
    "MemberMovedEvent.character_id",
    "MemberMovedEvent.group_id",
    "MemberWithdrewEvent.character_id",
    "MemberWithdrewEvent.replacement_id",
    "HideAttemptedEvent.character_id",
    "MonsterFledEvent.group_id",
    "MonsterEscapedEvent.group_id",
    "JointSpellEvent.group_id",
    "MonsterDisintegratedEvent.monster_id",
    "MonsterDisintegratedEvent.group_id",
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
    "CoinsExchangedEvent.character_id",
    "CarryingTreasureSetEvent.character_id",
    "MemberRemovedEvent.character_id",
    "MemberRemovedEvent.given_to",
    "MemberRemovedEvent.removed_with",
    "MemberAddedEvent.controller_id",
    "ControlChangedEvent.character_id",
    "ControlChangedEvent.controller_id",
    "ControlChangedEvent.previous_controller_id",
    "MemberKindChangedEvent.character_id",
    "MemberKindChangedEvent.employer_id",
    "RetainerSetEvent.character_id",
    "RetainerSetEvent.employer_id",
)
_allow(
    "a combatant's id, which is a party member's id or a monster id the session's allocator mints, or its group's id,"
    " on the grid of a tactical battle, never authored, or a map from party members' ids to the move each declared",
    "TacticalRoundEvent.moves",
    "TacticalTurnEvent.combatant_id",
    "TacticalTurnEvent.group_id",
    "CombatantMovedEvent.combatant_id",
    "CombatantMovedEvent.group_id",
    "CombatantPlacedEvent.combatant_id",
    "CombatantPlacedEvent.group_id",
    "CombatantLeftEvent.combatant_id",
    "CombatantLeftEvent.group_id",
    "CombatantBlockedEvent.combatant_id",
    "CombatantBlockedEvent.group_id",
    "CombatantFacedEvent.combatant_id",
    "CombatantFacedEvent.group_id",
    "CombatantFacedEvent.toward_id",
)
_allow(
    "an edge key of the battlefield, built from square coordinates and a side, which the player view's battlefield"
    " lists among its exits",
    "CombatantLeftEvent.exit",
)
_allow(
    "party member ids, group ids, and monster ids that the session's allocator mints, or a party member's id, as keys,"
    " values, or rows of the battle's positions and ranks, never authored",
    "BattleStartedEvent.advance_feet",
    "BattleStartedEvent.group_distance_feet",
    "BattleStartedEvent.group_member_ids",
    "GroupMovedEvent.ranks",
    "GroupMovedEvent.front_rank",
    "GroupMovedEvent.group_front_ranks",
    "MemberMovedEvent.ranks",
    "MemberMovedEvent.front_rank",
    "MemberMovedEvent.group_front_ranks",
    "MemberWithdrewEvent.ranks",
    "MemberWithdrewEvent.front_rank",
    "MemberWithdrewEvent.group_front_ranks",
    "PartyLineMovedEvent.advance_feet",
    "PartyLineMovedEvent.group_distance_feet",
    "PartyRanksChangedEvent.ranks",
    "PartyRanksChangedEvent.front_rank",
    "PartyRanksChangedEvent.group_front_ranks",
    "MonsterFledEvent.source_group_id",
    "MonsterFledEvent.monster_ids",
    "MonstersLeftBehindEvent.monster_ids",
    "EncounterGroupJoinedEvent.monster_ids",
)
_allow(
    "a value from a fixed set that osrlib defines, like a direction, a kind, or an outcome",
    "DamageDealtEvent.keys",
    "LastingModifierEvent.modifiers.kind",
    "LastingModifierEvent.modifiers.dice",
    "LastingModifierEvent.modifiers.element",
    "LastingModifierEvent.modifiers.save_categories",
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
    "SearchCompletedEvent.finds.kind",
    "SearchCompletedEvent.finds.direction",
    "SearchCompletedEvent.finds.transition_kind",
    "TrapEvent.direction",
    "ItemAcquiredEvent.origin",
    "LightEvent.source",
    "RestedEvent.kind",
    "ProvisionsEvent.kind",
    "StanceChangedEvent.stance",
    "ParleyAnsweredEvent.stance",
    "EncounterRoundPassedEvent.stance",
    "EncounterEndedEvent.outcome",
    "MemberMovedEvent.move",
    "CombatantMovedEvent.move",
    "CombatantMovedEvent.facing",
    "CombatantPlacedEvent.facing",
    "CombatantFacedEvent.facing",
    "CombatantBlockedEvent.problem",
    "MonsterDefeatedEvent.outcome",
    "HealingPurchasedEvent.service",
)
_allow(
    "an opaque handle, a group id, or a family id, which the player view shows",
    "SearchCompletedEvent.feature_ids",
    "SearchCompletedEvent.finds.area_handle",
    "SearchCompletedEvent.finds.feature_id",
    "UndeadTurnedEvent.types.group_ids",
    "MonsterDefeatedEvent.group_id",
    "TrapEvent.feature_id",
    "TrapEvent.area_handle",
    "FeatureUsedEvent.feature_handle",
    "FeatureUsedEvent.use_handle",
    "LastingModifierEvent.modifier_handle",
    "UndeadTurnedEvent.types.family_id",
    "MonsterDefeatedEvent.family_id",
)
_allow(
    "a catalog id of the players' own gear or spells, or an instance id for a valuable or magic item",
    "EquipmentDestroyedEvent.saved_items",
    "EquipmentDestroyedEvent.destroyed_item_ids",
    "SpellsMemorizedEvent.prepared.spell_id",
    "SpellCastEvent.spell_id",
    "SpellDisruptedEvent.spell_id",
    "DeclarationFizzledEvent.item_id",
    "FallenStruckEvent.item_id",
    "SpellForgottenEvent.spell_id",
    "SpellBookUpdatedEvent.spell_id",
    "SpellDeclaredEvent.spell_id",
    "DeclarationDroppedEvent.spell_id",
    "ItemAcquiredEvent.item_ids",
    "ItemAcquiredEvent.item_quantities",
    "ItemConsumedEvent.item_id",
    "ItemsDroppedEvent.item_ids",
    "ItemsLeftBehindEvent.item_ids",
    "ItemsGivenEvent.item_ids",
    "ItemReadiedEvent.item_id",
    "ItemReadiedEvent.put_away_ids",
    "LootDroppedEvent.item_ids",
    "ItemsRemovedEvent.item_ids",
    "MemberAddedEvent.class_id",
)
_allow(
    "the class the players see of a companion the referee controls, which the copy moves into `class_id` and clears",
    "MemberAddedEvent.shown_class_id",
)
_allow(
    "a name as the players see it: an item's or a group's label, which keeps an unidentified item unidentified",
    "EquipmentDestroyedEvent.item_names",
    "EquipmentDestroyedEvent.saved_item_names",
    "EquipmentDestroyedEvent.saved_item_names_plural",
    "EquipmentDestroyedEvent.destroyed_item_names",
    "EquipmentDestroyedEvent.destroyed_item_names_plural",
    "SpellCastEvent.mode_display_name",
    "DeclarationFizzledEvent.item_names",
    "DeclarationFizzledEvent.item_names_plural",
    "FallenStruckEvent.item_names",
    "FallenStruckEvent.item_names_plural",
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
    "ItemReadiedEvent.item_names",
    "ItemReadiedEvent.item_names_plural",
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
    "a group's label as the player view shows it, from the function the view's EncounterGroupView reads, so a disguised"
    " creature keeps its disguise (issue #562)",
    "GroupMovedEvent.label",
    "GroupMovedEvent.label_plural",
    "GroupApproachedEvent.label",
    "GroupApproachedEvent.label_plural",
    "MemberMovedEvent.group_label",
    "MemberMovedEvent.group_label_plural",
    "FallenStruckEvent.group_label",
    "FallenStruckEvent.group_label_plural",
    "MonsterFledEvent.label",
    "MonsterFledEvent.label_plural",
    "MonsterEscapedEvent.label",
    "MonsterEscapedEvent.label_plural",
    "JointSpellEvent.label",
    "JointSpellEvent.label_plural",
    "MonstersLeftBehindEvent.label",
    "MonstersLeftBehindEvent.label_plural",
    "TacticalTurnEvent.label",
    "CombatantMovedEvent.label",
    "CombatantPlacedEvent.label",
    "CombatantLeftEvent.label",
    "CombatantBlockedEvent.label",
    "CombatantFacedEvent.label",
    "MonsterDefeatedEvent.group_label",
    "MonsterDefeatedEvent.group_label_plural",
    "DeclarationFizzledEvent.group_label",
    "DeclarationFizzledEvent.group_label_plural",
)
_allow(
    "a valuable's own name, only for a piece the view before or after the event names: one a member carries, or one in"
    " the pile on the party's cell; a piece in an unopened cache is in no item event (issue #419)",
    "ItemAcquiredEvent.valuable_names",
    "ItemAcquiredEvent.valuable_phrases",
    "ItemsDroppedEvent.valuable_names",
    "ItemsDroppedEvent.valuable_phrases",
    "ItemsLeftBehindEvent.valuable_names",
    "ItemsLeftBehindEvent.valuable_phrases",
    "ItemsGivenEvent.valuable_names",
    "ItemsGivenEvent.valuable_phrases",
    "LootDroppedEvent.valuable_names",
    "LootDroppedEvent.valuable_phrases",
    "TreasureSoldEvent.valuable_names",
    "TreasureSoldEvent.valuable_phrases",
    "ItemsRemovedEvent.valuable_names",
    "ItemsRemovedEvent.valuable_phrases",
    "ItemConsumedEvent.valuable_names",
    "ItemConsumedEvent.valuable_phrases",
    "DeclarationFizzledEvent.valuable_names",
    "DeclarationFizzledEvent.valuable_phrases",
)
_allow(
    "the authored id of a valuable the member just took, which the player view's inventory shows with the piece"
    " (issue #795)",
    "ItemAcquiredEvent.valuable_authored_ids",
)
_allow(
    "the authored id of a valuable the member just sold, which the players have from the inventory of a member they see"
    " or from the ItemAcquiredEvent of a referee-controlled companion who took it (issue #802)",
    "TreasureSoldEvent.valuable_authored_ids",
)
_allow("the price of each piece sold, by its instance id (issue #802)", "TreasureSoldEvent.valuable_values_gp")
_allow(
    "what the players see happen: the attack the attacker makes",
    "AttackRolledEvent.attack_name",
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
    "LocationEnteredEvent.area_name",
    "LocationEnteredEvent.dungeon_id",
    "LocationEnteredEvent.transition_ref",
)
_allow(
    "the dungeon of a door whose hold the party cast, which the player view lists among its explored levels",
    "DoorEvent.dungeon_id",
)
_allow(
    "the dungeon and the area the party stands in as it works a feature there, which the player view lists, as"
    " LocationEnteredEvent names them (issue #793)",
    "FeatureUsedEvent.dungeon_id",
    "FeatureUsedEvent.area_id",
)
_allow(
    "the town of the map that the party works a feature in, as LocationEnteredEvent.location_id names it on arrival",
    "FeatureUsedEvent.town_id",
)
_allow(
    "the address where the party believes it is, and the terrain and name of the hex that it sees",
    "HexEnteredEvent.at",
    "HexEnteredEvent.terrain",
    "HexEnteredEvent.name",
)
_allow(
    "the town and visible entrances on the travel menu at that same believed address",
    "HexEnteredEvent.town_id",
    "HexEnteredEvent.town_name",
    "HexEnteredEvent.entrances",
)
_allow(
    "where a lost party finds out that it is, once something it can see has told it, and where it thought it was",
    "BearingsFoundEvent.at",
    "BearingsFoundEvent.reckoned",
)
_allow(
    "the way the party ran from its pursuers, which it knows even when it doesn't know which hex it ran from",
    "FlightEvent.direction",
)
_allow(
    "the direction the party chose for its march",
    "MarchEndedEvent.direction",
)
_allow(
    "the label of the act and the gate's success text, which the adventure's author wrote for the players to read,"
    " the label as the player view's MapFeatureView.use_label shows it (issue #793)",
    "FeatureUsedEvent.label",
    "FeatureUsedEvent.narrative",
)
_allow(
    "text the adventure's author wrote for the players to read at that moment",
    "PartyMovedEvent.narrative",
    "TrapEvent.narrative",
    "HazardAppliedEvent.narrative",
    "LastingModifierEvent.label",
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
    "QuestFailedEvent.quest_id",
    "QuestFailedEvent.name",
    "QuestFailedEvent.narrative",
    "AdventureCompletedEvent.quest_id",
    "AdventureCompletedEvent.name",
    "AdventureCompletedEvent.narrative",
)
_allow("a party member's id, never authored", "ItemsTakenEvent.character_id", "ItemsTakenEvent.from_id")
_allow(
    "a party member's id, or the id the session's allocator mints for a person for hire, never authored: a named"
    " candidate's authored id stays in the referee's hiring state",
    "ApplicantsFoundEvent.applicants.applicant_id",
    "ApplicantsFoundEvent.new_applicant_ids",
    "ApplicantsFoundEvent.payers",
    "OfferAnsweredEvent.character_id",
    "OfferAnsweredEvent.applicant_id",
    "OfferAnsweredEvent.member_id",
    "RetainerHiredEvent.character_id",
    "RetainerHiredEvent.employer_id",
    "ReputationChangedEvent.character_id",
)
_allow(
    "a party member's id, never authored: the retainer paid or settled with, their employer, and the members whose"
    " purses paid",
    "WagePaidEvent.character_id",
    "WagePaidEvent.employer_id",
    "WagePaidEvent.payers",
    "TreasureShareDueEvent.character_id",
    "TreasureShareDueEvent.employer_id",
    "RetainerPaidEvent.character_id",
    "RetainerPaidEvent.employer_id",
    "RetainerPaidEvent.payers",
    "RetainersSettledEvent.character_ids",
)
_allow(
    "the class of a person for hire, which the player view's list of applicants shows",
    "ApplicantsFoundEvent.applicants.class_id",
)
_allow(
    "a party member's id, and the built-in class ids of the member's sheet, which the player view shows",
    "ClassChosenEvent.character_id",
    "ClassChosenEvent.class_id",
    "ClassChosenEvent.previous_class_id",
)
_allow(
    "a catalog id of the member's own gear, or the instance id the session gave a magic item they carry",
    "ClassChosenEvent.unequipped_item_ids",
)
_allow(
    "the name of a person for hire, which the player view's list of applicants shows: a name the session drew, or"
    " one the adventure's author wrote for the players to read",
    "ApplicantsFoundEvent.applicants.name",
    "OfferAnsweredEvent.name",
)
_allow(
    "a catalog id of the players' own gear, or an instance id for a valuable or magic item",
    "ItemsTakenEvent.item_ids",
)
_allow(
    "the catalog id of a torch or a lantern that changed hands in the party, which burned in the players' sight",
    "ItemsTakenEvent.lit_item_ids",
    "ItemsGivenEvent.lit_item_ids",
)
_allow(
    "a name as the players see it, which keeps an unidentified item unidentified",
    "ItemsTakenEvent.item_names",
    "ItemsTakenEvent.item_names_plural",
)
_allow(
    "a valuable's own name, for a piece a member carries, as for ItemsGivenEvent (issue #419)",
    "ItemsTakenEvent.valuable_names",
    "ItemsTakenEvent.valuable_phrases",
)
_allow(
    "the name the adventure's author attributes the text to, which the author wrote for the players to read beside it",
    "JournalEntryAddedEvent.speaker",
    "QuestActivatedEvent.speaker",
    "ObjectiveRevealedEvent.speaker",
    "ObjectiveCompletedEvent.speaker",
    "QuestCompletedEvent.speaker",
    "QuestFailedEvent.speaker",
    "AdventureCompletedEvent.speaker",
)
_allow(
    "the id of the party member who spoke, never authored (issues #484 and #791)",
    "ParleyUnansweredEvent.character_id",
    "ParleyAnsweredEvent.character_id",
)
_allow(
    "the session ids of the creatures of the encounter, never authored, the ids the player view lists in each group's"
    " members (issue #791)",
    "EncounterStartedEvent.monster_ids",
    "StanceChangedEvent.monster_ids",
    "ParleyAnsweredEvent.monster_ids",
    "EncounterRoundPassedEvent.monster_ids",
    "EncounterEndedEvent.monster_ids",
)
_allow(
    "the keyed area the party stands in as the encounter opens, which the player view lists from then on, as"
    " LocationEnteredEvent.location_id names it (issue #791)",
    "EncounterStartedEvent.area_ref",
    "StanceChangedEvent.area_ref",
    "ParleyAnsweredEvent.area_ref",
    "EncounterRoundPassedEvent.area_ref",
    "EncounterEndedEvent.area_ref",
)
_allow(
    "the author's text for the players about what the creatures are doing, which the player view gives the encounter"
    " (issue #918)",
    "EncounterStartedEvent.description",
)
_allow(
    "the description of the template the players are shown for a group, never a disguised creature's own, the text"
    " the player view gives each group (issue #797)",
    "EncounterStartedEvent.group_intros",
    "EncounterGroupJoinedEvent.intro",
)
_allow(
    "session-assigned ids of the monsters the party sees work a spell together and of the member it is aimed at, "
    "never authored "
    "(issue #500)",
    "JointSpellEvent.caster_ids",
    "JointSpellEvent.target_id",
)
_allow(
    "party member ids; a monster's or an NPC's waking is referee visibility, so a player event never names a "
    "creature the party can't see (issue #566)",
    "SleeperWokenEvent.waker_id",
    "SleeperWokenEvent.sleeper_id",
)
_allow(
    "what a disguised creature is, which the players see once it dies and reverts, as the player view shows it from "
    "then on (issue #302)",
    "MonsterRevealedEvent.family_id",
    "MonsterRevealedEvent.display_name",
    "MonsterRevealedEvent.display_name_plural",
    "MonsterRevealedEvent.categories",
)
_allow(
    "the family the creature showed the players until it died, the one the player view showed (issue #302)",
    "MonsterRevealedEvent.apparent_family_id",
)
_allow(
    "session ids that count up, never authored",
    "MonsterRevealedEvent.monster_id",
    "MonsterRevealedEvent.group_id",
)

BASE_FIELDS = ("event_type", "code", "visibility")
"""Every event's own fields: the class's fixed type, the message code, and who may see it."""


_PLAIN = (int, float, bool, type(None))
"""Types whose values contain no text: numbers, flags, and `None`."""

_CONTAINERS = (typing.Union, types.UnionType, tuple, list, dict, collections.abc.Mapping)
"""Generic types whose arguments `_inner` reads: unions, tuples, lists, and mappings."""


def _inner(annotation) -> list:
    """The `str` and model types an annotation contains, at any depth of unions, tuples, and mappings.

    A number, a flag, an enum, and a `Literal` hold no authored text, so they contribute nothing. Any annotation the
    function can't classify, such as `object`, `Any`, or a bare `tuple` or `dict`, raises `TypeError`, so a new field
    of such a type has to be classified here before the test passes.
    """
    if annotation is str:
        return [str]
    if annotation in _PLAIN:
        return []
    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        return []
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    origin = typing.get_origin(annotation)
    if origin is typing.Annotated:
        return _inner(typing.get_args(annotation)[0])
    if origin is typing.Literal:
        return []
    arguments = [argument for argument in typing.get_args(annotation) if argument is not Ellipsis]
    if origin in _CONTAINERS and arguments:
        return [inner for argument in arguments for inner in _inner(argument)]
    raise TypeError(f"the leak test can't classify the annotation {annotation!r}")


@pytest.mark.parametrize("annotation", [object, typing.Any, tuple, dict, list])
def test_an_annotation_the_leak_test_cannot_classify_fails_it(annotation):
    with pytest.raises(TypeError):
        _inner(annotation)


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
    """Each text field of a class whose default visibility is player is withheld or allowed, and no field is both.

    The test reads each class's default visibility. An instance can be stricter than its class, as the referee-only
    `DoorEvent` of a `SetDoorState` is, and that's harmless. The test relies on no instance being looser, which the
    play-throughs of `test_every_copy_names_the_family_the_view_showed_for_the_group` check on every event. A class in
    `SHOWN_BY_THE_SESSION` is referee by default and can be looser, so the test reads its fields as a player event's.
    """
    unaccounted = []
    seen = set()
    for event_class in ALL_EVENT_CLASSES:
        shown = event_class in SHOWN_BY_THE_SESSION
        if event_class.model_fields["visibility"].default is not Visibility.PLAYER and not shown:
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


def test_a_granted_valuables_name_and_phrase_are_authored_text_the_players_read():
    """`GrantValuable.name` and `phrase` are for the players, as `ValuableSpec`'s are, so the copy keeps them."""
    from osrlib.crawl.commands import GrantValuable

    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
    adventure = Adventure(name="A", town=TownSpec(name="T"), dungeons=(DungeonSpec(id="d", name="D", levels=(level,)),))
    session = GameSession.new(build_party(), adventure, seed=1)
    member = session.party.members[0].id
    result = session.execute(
        GrantValuable(character_id=member, kind="gem", name="Black pearl", phrase="the hermit's pearl", value_gp=100)
    )
    (event,) = result.events
    text = player_text(event)
    assert "Black pearl" in text and "the hermit's pearl" in text

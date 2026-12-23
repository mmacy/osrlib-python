"""Each player event that names a group by id contains the group's label and living count (#562).

A client that words an event from a stored log has no player view to read, so the events state what the view's
`EncounterGroupView` would show at that moment. The tests replay seeded battles and keep the bookkeeping a client
would otherwise keep: the counts from the view before each command, minus each death and plus each revival in event
order, moved between groups at each split. Every count an event states must match that bookkeeping, and once the
command is done the bookkeeping must match the view. A pair of worlds that differ only in a disguised creature's
true template, lit and in the dark, shows the new fields reveal nothing the view hides.
"""

import json
import random

import pytest

from crawl_fixtures import build_party
from osrlib.core.events import ConditionGainedEvent, ConditionRemovedEvent, DeclarationFizzledEvent, Visibility
from osrlib.core.monsters import MonsterTemplate
from osrlib.core.tables import ReactionResult
from osrlib.crawl.commands import (
    BattleDeclaration,
    EngageBattle,
    EnterDungeon,
    GrantItem,
    LightSource,
    ResolveBattleRound,
    SessionMode,
    SpawnMonsters,
)
from osrlib.crawl.dungeon import LevelSpec, WanderingSpec
from osrlib.crawl.events import (
    FallenStruckEvent,
    GroupMovedEvent,
    MemberMovedEvent,
    MonsterDefeatedEvent,
    MonsterEscapedEvent,
    MonsterFledEvent,
    MonstersLeftBehindEvent,
    player_copy,
)
from osrlib.crawl.session import GameSession
from osrlib.data import load_monsters
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game
from test_battle import hold_all, prepare_spell
from test_player_copy import adventure_of

LEVEL = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), wandering=WanderingSpec(chance_in_six=0))

SUBJECT = (GroupMovedEvent, MonsterFledEvent, MonsterEscapedEvent)
"""Events whose subject is the group, with `label`, `label_plural`, and `count`."""

NAMED = (MemberMovedEvent, FallenStruckEvent, MonsterDefeatedEvent, DeclarationFizzledEvent)
"""Events that name a group beside their own subject, with `group_label`, `group_label_plural`, and `group_count`."""


def lookalike(base_id: str, template_id: str) -> MonsterTemplate:
    """A copy of a catalog template under another id, with the same family, name, and statistics."""
    data = load_monsters().get(base_id).model_dump()
    data.update(id=template_id, family_id=load_monsters().get(base_id).family_id)
    return MonsterTemplate.model_validate(data)


def new_session(seed: int, *, lit: bool = True, templates: tuple[MonsterTemplate, ...] = ()) -> GameSession:
    session = GameSession.new(build_party(), adventure_of(LEVEL, templates), seed=seed)
    session.execute(GrantItem(character_id="character-0001", item_id="sword"))
    session.execute(GrantItem(character_id="character-0002", item_id="sling"))
    session.execute(GrantItem(character_id="character-0002", item_id="sling_stones"))
    session.execute(GrantItem(character_id="character-0001", item_id="torch", quantity=2))
    session.execute(GrantItem(character_id="character-0001", item_id="tinder_box"))
    assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
    if lit:
        for _ in range(20):
            if session.execute(LightSource(character_id="character-0001", item_id="torch", until_lit=True)).accepted:
                break
    return session


def spawn(session: GameSession, template_id: str, count: int, distance: int) -> None:
    result = session.execute(
        SpawnMonsters(
            template_id=template_id,
            count_fixed=count,
            distance_feet=distance,
            stance=ReactionResult.HOSTILE,
            party_aware=True,
        )
    )
    assert result.accepted, result.rejections
    if session.mode is SessionMode.ENCOUNTER:
        assert session.execute(EngageBattle()).accepted


def random_round(session: GameSession, rng: random.Random, *, sleeper: str | None = None):
    """Resolve one round of random declarations, dropping each one the session refuses until the round resolves."""
    groups = [group.id for group in session.encounter.groups if not group.fled]
    bodies = [
        (group.id, member.id)
        for group in session.view(Visibility.PLAYER).encounter.groups
        if not group.fled
        for member in group.members
        if member.status == "defeated"
    ]
    declarations: dict[str, BattleDeclaration] = {}
    for member in session.party.living_members():
        roll = rng.random()
        if member.id == sleeper and groups:
            declarations[member.id] = BattleDeclaration(
                character_id=member.id,
                action="cast",
                spell_id="sleep",
                spell_mode="hd_budget",
                target_group_id=groups[0],
            )
        elif member.id == "character-0003" and roll < 0.3:
            declarations[member.id] = BattleDeclaration(character_id=member.id, action="turn_undead")
        elif bodies and roll < 0.45:
            group_id, body = rng.choice(bodies)
            declarations[member.id] = BattleDeclaration(
                character_id=member.id, action="attack", target_group_id=group_id, targets=(body,), move="close"
            )
        elif groups and roll < 0.75:
            declarations[member.id] = BattleDeclaration(
                character_id=member.id, action="attack", target_group_id=rng.choice(groups), move="close"
            )
        elif groups and roll < 0.85:
            declarations[member.id] = BattleDeclaration(
                character_id=member.id, action="move", move="fighting_withdrawal"
            )
    for _ in range(6):
        result = session.execute(ResolveBattleRound(declarations=hold_all(session, extra=tuple(declarations.values()))))
        if result.accepted:
            return result
        refused = {rejection.params.get("character") for rejection in result.rejections} & set(declarations)
        if not refused:
            refused = set(list(declarations)[:1])
        for character_id in refused:
            del declarations[character_id]
    raise AssertionError(result.rejections)


class Books:
    """A client's bookkeeping of each group's label and living count, kept from the view and the events."""

    def __init__(self, session: GameSession) -> None:
        self.counts: dict[str, int] = {}
        self.labels: dict[str, tuple[str, str]] = {}
        self.owner: dict[str, str] = {}
        self.read_view(session)

    def read_view(self, session: GameSession) -> None:
        encounter = session.view(Visibility.PLAYER).encounter
        if encounter is None:
            return
        for group in encounter.groups:
            self.counts[group.id] = group.count
            self.labels[group.id] = (group.label, group.label_plural)
            self.owner.update({member.id: group.id for member in group.members})

    def split(self, source: str, new: str, monster_ids: tuple[str, ...]) -> None:
        self.counts[new] = len(monster_ids)
        self.counts[source] -= len(monster_ids)
        self.labels[new] = self.labels[source]
        self.owner.update({monster_id: new for monster_id in monster_ids})

    def apply(self, event, seen: dict[str, int]) -> None:
        """Move the books on by one event, then check the event's group fields against them."""
        if isinstance(event, (ConditionGainedEvent, ConditionRemovedEvent)) and event.condition == "dead":
            group = self.owner.get(event.target_id)
            if group is not None:
                self.counts[group] += -1 if isinstance(event, ConditionGainedEvent) else 1
        if isinstance(event, MonsterFledEvent) and event.source_group_id is not None:
            self.split(event.source_group_id, event.group_id, event.monster_ids)
            assert event.source_count == self.counts[event.source_group_id], event
            seen["split"] += 1
        if isinstance(event, MonstersLeftBehindEvent):
            self.split(event.source_group_id, event.group_id, event.monster_ids)
            assert (event.label, event.label_plural) == self.labels[event.group_id], event
            assert event.count == self.counts[event.group_id], event
            assert event.source_count == self.counts[event.source_group_id], event
            seen["left_behind"] += 1
        if isinstance(event, SUBJECT):
            assert (event.label, event.label_plural, event.count) == (
                *self.labels[event.group_id],
                self.counts[event.group_id],
            ), event
            seen[type(event).__name__] += 1
        if isinstance(event, NAMED) and event.group_id is not None:
            assert (event.group_label, event.group_label_plural, event.group_count) == (
                *self.labels[event.group_id],
                self.counts[event.group_id],
            ), event
            seen[type(event).__name__] += 1
            if isinstance(event, MonsterDefeatedEvent) and event.group_count == 0:
                seen["defeated_wiped"] += 1
        if isinstance(event, DeclarationFizzledEvent) and event.group_id is None:
            assert (event.group_label, event.group_label_plural, event.group_count) == ("", "", None), event

    def check_view(self, session: GameSession) -> None:
        encounter = session.view(Visibility.PLAYER).encounter
        if encounter is None:
            return
        assert {group.id: group.count for group in encounter.groups} == {
            group_id: count for group_id, count in self.counts.items() if group_id in {g.id for g in encounter.groups}
        }


def play(session: GameSession, seed: int, seen: dict[str, int], *, rounds: int = 14, sleeper: str | None = None):
    rng = random.Random(seed)
    for round_number in range(rounds):
        if session.mode is not SessionMode.BATTLE:
            return
        books = Books(session)
        result = random_round(session, rng, sleeper=sleeper if round_number == 0 else None)
        for event in result.events:
            books.apply(event, seen)
            if player_copy(event) is not None:
                assert format_message(player_copy(event))
        books.check_view(session)


def new_seen() -> dict[str, int]:
    return dict.fromkeys(["split", "left_behind", "defeated_wiped", *(cls.__name__ for cls in SUBJECT + NAMED)], 0)


def goblins_in_the_light(seed: int, seen: dict[str, int]) -> None:
    session = new_session(seed)
    spawn(session, "goblin", 6, 40)
    play(session, seed, seen)


def skeletons_turned_in_part(seed: int, seen: dict[str, int]) -> None:
    session = new_session(seed)
    spawn(session, "skeleton", 5, 20)
    play(session, seed, seen)


def slept_goblins(seed: int, seen: dict[str, int]) -> None:
    session = new_session(seed)
    spawn(session, "goblin", 8, 10)
    play(session, seed, seen, sleeper=prepare_spell(session, "sleep"))


def goblins_in_the_dark(seed: int, seen: dict[str, int]) -> None:
    session = new_session(seed, lit=False)
    spawn(session, "goblin", 4, 20)
    assert all(not group.seen_by for group in session.view(Visibility.PLAYER).encounter.groups)
    play(session, seed, seen)


def an_invisible_goblin(seed: int, seen: dict[str, int]) -> None:
    """One goblin of four is invisible. The view counts it among the living, and so do the events."""
    from osrlib.core.effects import Condition, EffectDefinition
    from positions_fixtures import attach

    session = new_session(seed)
    spawn(session, "goblin", 4, 20)
    hidden = session.encounter.groups[0].monster_ids[0]
    attach(session, EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE, permanent=True), hidden)
    assert session.view(Visibility.PLAYER).encounter.groups[0].count == 4
    play(session, seed, seen)


SCENARIOS = {
    "goblins in the light": (goblins_in_the_light, range(1, 9)),
    "skeletons turned in part split off": (skeletons_turned_in_part, range(1, 9)),
    "slept goblins are left behind": (slept_goblins, range(1, 13)),
    "goblins no member can see": (goblins_in_the_dark, range(1, 5)),
    "a group with an invisible goblin": (an_invisible_goblin, range(1, 5)),
}


@pytest.mark.parametrize("scenario", list(SCENARIOS))
def test_every_group_count_matches_a_client_s_bookkeeping(scenario):
    run, seeds = SCENARIOS[scenario]
    for seed in seeds:
        run(seed, new_seen())


@pytest.mark.slow
def test_the_scenarios_reach_every_kind_of_group_event():
    seen = new_seen()
    for run, seeds in SCENARIOS.values():
        for seed in seeds:
            run(seed, seen)
    assert all(seen.values()), seen


def test_a_group_that_never_fights_flees_and_escapes_with_its_count():
    """A morale-2 group runs as the battle opens, and both of its events give its full count."""
    for seed in range(1, 30):
        session = new_session(seed)
        template = lookalike("goblin", "craven")
        data = template.model_dump()
        data.update(morale=2)
        session = new_session(seed, templates=(MonsterTemplate.model_validate(data),))
        result = session.execute(
            SpawnMonsters(template_id="craven", count_fixed=3, distance_feet=40, stance=ReactionResult.HOSTILE)
        )
        if session.mode is SessionMode.ENCOUNTER:
            result = session.execute(EngageBattle())
        fled = [event for event in result.events if isinstance(event, (MonsterFledEvent, MonsterEscapedEvent))]
        if fled:
            assert [(event.label, event.label_plural, event.count) for event in fled] == [("goblin", "goblins", 3)] * 2
            assert [format_message(event) for event in fled] == [
                f"The 3 goblins ({fled[0].group_id}) break and run!",
                f"The 3 goblins ({fled[0].group_id}) get away.",
            ]
            return
    raise AssertionError("no seed brought the craven goblins into a battle")


def test_an_event_from_an_older_log_parses_with_the_fields_empty():
    from osrlib.crawl.events import parse_any_event

    old = {"event_type": "group_moved", "code": "battle.group.moved", "visibility": "player", "group_id": "group-0001"}
    event = parse_any_event({**old, "distance_feet": 40})
    assert (event.label, event.label_plural, event.count) == ("", "", None)
    assert format_message(event) == "group-0001 is now 40' away."
    defeated = parse_any_event(
        {
            "event_type": "monster_defeated",
            "code": "battle.monster.defeated",
            "visibility": "player",
            "monster_id": "monster-0001",
            "template_id": "goblin",
            "outcome": "slain",
            "xp": 5,
        }
    )
    assert (defeated.group_label, defeated.group_label_plural, defeated.group_count) == ("", "", None)


@pytest.mark.parametrize(
    ("count", "moved", "fled", "escaped"),
    [
        (1, "The goblin (group-0001) is now 40' away.", "The goblin (group-0001) breaks and runs!", "gets away."),
        (3, "The 3 goblins (group-0001) are now 40' away.", "The 3 goblins (group-0001) break and run!", "get away."),
    ],
)
def test_the_lines_read_for_one_and_for_several(count, moved, fled, escaped):
    fields = {"group_id": "group-0001", "label": "goblin", "label_plural": "goblins", "count": count}
    assert format_message(GroupMovedEvent(distance_feet=40, **fields)) == moved
    assert format_message(MonsterFledEvent(code="battle.side.fled", **fields)) == fled
    assert format_message(MonsterEscapedEvent(**fields)).endswith(escaped)
    named = {"group_id": "group-0001", "group_label": "goblin", "group_label_plural": "goblins", "group_count": count}
    group = moved.split(" is now")[0].split(" are now")[0]
    member = MemberMovedEvent(character_id="character-0001", move="close", advance_feet=30, distance_feet=5, **named)
    assert format_message(member) == f"character-0001 closes to 5' from {group[0].lower()}{group[1:]}."
    fizzled = DeclarationFizzledEvent(
        code="battle.melee.fizzled", actor_id="character-0001", reason="combat.attack.out_of_reach", **named
    )
    assert format_message(fizzled) == f"character-0001 can't reach {group[0].lower()}{group[1:]}, and makes no attack."


def test_the_split_and_left_behind_lines_name_both_groups():
    split = MonsterFledEvent(
        code="battle.side.fled",
        group_id="group-0002",
        label="wolf",
        label_plural="wolves",
        count=2,
        source_group_id="group-0001",
        source_count=1,
        monster_ids=("monster-0002", "monster-0003"),
    )
    assert format_message(split) == "The 2 wolves (group-0002) break away from group-0001 and run!"
    for count, source_count, line in (
        (2, 1, "The goblin (group-0001) runs and leaves 2 helpless goblins behind as group-0003."),
        (1, 3, "The 3 goblins (group-0001) run and leave 1 helpless goblin behind as group-0003."),
    ):
        event = MonstersLeftBehindEvent(
            group_id="group-0003",
            source_group_id="group-0001",
            label="goblin",
            label_plural="goblins",
            count=count,
            source_count=source_count,
        )
        assert format_message(event) == line
    struck = FallenStruckEvent(
        character_id="character-0001", target_id="monster-0002", group_id="group-0001", group_label="troll"
    )
    assert format_message(struck) == "character-0001 strikes the fallen troll monster-0002."


# A pair of worlds: the true template of a creature the players see as a goblin.


def world(seed: int, template_id: str, *, lit: bool) -> GameSession:
    session = new_session(seed, lit=lit, templates=(lookalike("goblin", "shapechanger"),))
    spawn(session, template_id, 5, 20)
    return session


def player_side(session: GameSession, result) -> str:
    """Everything the players get from a command: the view, each event's copy and line, and the rejections."""
    copies = [player_copy(event) for event in result.events]
    return json.dumps(
        {
            "view": session.view(Visibility.PLAYER).model_dump(mode="json"),
            "events": [[copy.model_dump(mode="json"), format_message(copy)] for copy in copies if copy is not None],
            "rejections": [rejection.model_dump(mode="json") for rejection in result.rejections],
        },
        sort_keys=True,
    )


@pytest.mark.parametrize("lit", [True, False], ids=["lit", "dark"])
@pytest.mark.parametrize("seed", range(1, 7))
def test_a_disguised_goblin_s_group_events_match_a_real_goblin_s(seed, lit):
    real, disguised = world(seed, "goblin", lit=lit), world(seed, "shapechanger", lit=lit)
    assert real.view(Visibility.PLAYER) == disguised.view(Visibility.PLAYER)
    rng_real, rng_disguised = random.Random(seed), random.Random(seed)
    for _ in range(12):
        if real.mode is not SessionMode.BATTLE:
            break
        first = random_round(real, rng_real)
        second = random_round(disguised, rng_disguised)
        assert player_side(real, first) == player_side(disguised, second)
    assert player_side(load_game(save_game(real)), first) == player_side(load_game(save_game(disguised)), second)
    assert real.mode == disguised.mode

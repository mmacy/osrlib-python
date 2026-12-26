"""Triggers and quest clauses that react to a meeting with monsters (issues #791 and #797).

The contract these tests hold:

- `EncounterStartedPattern`, `ParleyAnsweredPattern`, `StanceChangedPattern`, and `EncounterEndedPattern` match the
  encounter events. Each `None` field matches anything, and each set field narrows the match.
- A `template_id` matches when the event's `monster_ids` hold a creature of that template, resolved through the
  session: a monster by its own template, a disguise notwithstanding, and an NPC adventurer as `npc:<class_id>`.
- The interpreter reads a command's events after the command is done, so a matcher reads the events and never
  `session.encounter`. An encounter that closes and another that opens in one command match against their own
  creatures.
- `Parley` emits a `ParleyAnsweredEvent` for every parley, before the `StanceChangedEvent` that
  follows when the stance changed.
- A trigger acts after everything its command did. Its `EndEncounter` ends a battle that the parley or its round
  opened with the trigger's outcome, and is dropped with a note when the round already closed the encounter or the
  party is dead.
- `EncounterStartedEvent.group_intros`, `EncounterGroupJoinedEvent.intro`, and `EncounterGroupView.intro` give the
  text for the players of the template they are shown (`test_player_intro.py` covers which text that is).
- A save written before these fields loads with their defaults.

The burrow is a corridor four cells long, entered at (0, 0). Two gnomes keep the den at (2, 0). They expect the party,
the party expects them, and the author fixes their opening stance, so walking in always opens an encounter with no
surprise roll and no reaction roll, and the first `Parley` is the first reaction roll. The level has no wandering
monsters unless a test gives it some.
"""

import copy
import json
import typing
from pathlib import Path

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_party
from osrlib.core.character import party_to_document
from osrlib.core.events import Visibility
from osrlib.core.items import GearTemplate
from osrlib.core.monsters import MonsterTemplate
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import (
    DamageMember,
    EndEncounter,
    EnterDungeon,
    Evade,
    GrantItem,
    IncrementFlag,
    MoveParty,
    OpenDoor,
    Parley,
    Rest,
    SessionMode,
    SetFlag,
    SpawnMonsters,
    SpawnNpcParty,
    TurnUndead,
    Wait,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    KeyedEncounter,
    KeyedMonster,
    LevelSpec,
    WanderingSpec,
    edge_key,
)
from osrlib.crawl.events import (
    EncounterEndedEvent,
    EncounterGroupJoinedEvent,
    EncounterStartedEvent,
    ParleyAnsweredEvent,
    StanceChangedEvent,
    player_copy,
)
from osrlib.crawl.interpreter import Interpreter, _matches
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import (
    EncounterEndedPattern,
    EncounterStartedPattern,
    FlagSetPattern,
    ParleyAnsweredPattern,
    StanceChangedPattern,
    TriggerPattern,
    TriggerSpec,
)
from osrlib.crawl.views import EncounterGroupView
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game

MONSTERS = load_monsters()

FRIENDLY_SEED = 32
"""A seed on which the first `Parley` in the den, by `character-0001`, rolls `friendly`."""

DEN_REF = "burrow:1:den"
"""The den's area reference, as `EncounterState.area_ref` and `resolved_encounters` spell it."""

SPEAKER = "character-0001"
"""Brakk, the stock party's fighter, who does the talking."""

BRASS_KEY = GearTemplate(id="brass_key", name="Brass key", cost_gp=0)


def saved(game: GameSession) -> dict:
    """The save without the listener entries, which a replay that registers no listener doesn't have."""
    payload = save_game(game, include_event_log=False)["payload"]
    payload["adventure_state"].pop("listener_state")
    return payload


def befriended(**fields) -> TriggerSpec:
    """The exchange from #791: a friendly answer gives the party a key, records the meeting, and ends it."""
    return TriggerSpec(
        id="gnomes-befriended",
        when=ParleyAnsweredPattern(template_id="gnome", stance="friendly"),
        consequences=(
            GrantItem(character_id="@first", item_id="brass_key"),
            SetFlag(key="gnomes.befriended", value=True),
            EndEncounter(outcome="parley", resolve_area=True),
        ),
        narrative=NarrativeBlock(journal="The gnomes press a brass key into your hand."),
        **fields,
    )


def flagging(trigger_id: str, pattern: TriggerPattern, *, repeatable: bool = False) -> TriggerSpec:
    """A trigger that records each of its firings in a flag named for it."""
    return TriggerSpec(
        id=trigger_id, when=pattern, repeatable=repeatable, consequences=(SetFlag(key=trigger_id, value=True),)
    )


def burrow(
    stance: ReactionResult = ReactionResult.INDIFFERENT,
    *,
    triggers: tuple = (),
    light: str = "dark",
    wandering: int = 0,
    monsters: tuple = (),
) -> Adventure:
    """The burrow, with `triggers`, lit by `light`, with a `wandering` chance in 6, and bundling `monsters`."""
    edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 4)}
    den = AreaSpec(
        id="den",
        name="Den",
        cells=((2, 0),),
        encounter=KeyedEncounter(
            monsters=(KeyedMonster(template_id="gnome", count_fixed=2),),
            aware=True,
            party_aware=True,
            stance=stance,
            hoard=False,
        ),
    )
    level = LevelSpec(
        number=1,
        width=4,
        height=1,
        entrance=(0, 0),
        edges=edges,
        areas=(den,),
        light=light,
        wandering=WanderingSpec(chance_in_six=wandering),
    )
    return Adventure(
        name="The Burrow",
        town=TownSpec(name="Startingdale", travel_turns={"burrow": 1}),
        dungeons=(DungeonSpec(id="burrow", name="Burrow", levels=(level,)),),
        items=(BRASS_KEY,),
        monsters=monsters,
        triggers=triggers,
    )


def new_game(adventure: Adventure, *, seed: int = FRIENDLY_SEED, interpreter: bool = True) -> GameSession:
    game = GameSession.new(build_party(), adventure, seed=seed)
    if interpreter:
        game.register_listener(Interpreter(game))
    assert game.execute(EnterDungeon(dungeon_id="burrow")).accepted
    return game


def walk_into_den(game: GameSession):
    assert game.execute(MoveParty(direction=Direction.EAST)).accepted
    result = game.execute(MoveParty(direction=Direction.EAST))
    assert result.accepted
    assert game.mode is SessionMode.ENCOUNTER
    assert game.encounter.area_ref == DEN_REF
    return result


def of_type(result, event_class) -> list:
    return [event for event in result.events if isinstance(event, event_class)]


def gnome_ids(game: GameSession) -> tuple[str, ...]:
    return tuple(monster_id for group in game.encounter.groups for monster_id in group.monster_ids)


# ---------------------------------------------------------------------- the events


class TestTheEvents:
    def test_walking_in_states_the_creatures_and_the_area(self):
        game = new_game(burrow(), interpreter=False)
        result = walk_into_den(game)
        (started,) = of_type(result, EncounterStartedEvent)
        (stance,) = of_type(result, StanceChangedEvent)
        ids = gnome_ids(game)
        assert len(ids) == 2
        assert started.monster_ids == ids
        assert started.area_ref == DEN_REF
        assert started.group_intros == (MONSTERS.get("gnome").player_intro,)
        assert stance.cause == "opened"
        assert stance.monster_ids == ids
        assert stance.area_ref == DEN_REF

    def test_a_parley_reports_its_answer_before_the_stance_change(self):
        game = new_game(burrow(), interpreter=False)
        walk_into_den(game)
        ids = gnome_ids(game)
        result = game.execute(Parley(character_id=SPEAKER))
        kinds = [type(event).__name__ for event in result.events]
        assert kinds[:3] == ["ReactionRolledEvent", "ParleyAnsweredEvent", "StanceChangedEvent"]
        (answered,) = of_type(result, ParleyAnsweredEvent)
        assert (answered.character_id, answered.stance, answered.changed) == (SPEAKER, "friendly", True)
        assert answered.monster_ids == ids
        assert answered.area_ref == DEN_REF
        assert answered.visibility is Visibility.PLAYER
        (changed,) = of_type(result, StanceChangedEvent)
        assert (changed.stance, changed.cause) == ("friendly", "parley")
        assert format_message(answered) == f"{SPEAKER} speaks, and the monsters answer: friendly."

    def test_a_parley_that_keeps_the_stance_reports_its_answer_and_no_change(self):
        game = new_game(burrow(ReactionResult.FRIENDLY), interpreter=False)
        walk_into_den(game)
        result = game.execute(Parley(character_id=SPEAKER))
        (answered,) = of_type(result, ParleyAnsweredEvent)
        assert (answered.stance, answered.changed) == ("friendly", False)
        assert of_type(result, StanceChangedEvent) == []
        assert format_message(answered) == f"{SPEAKER} speaks, and the monsters answer: friendly, as before."

    def test_a_fixed_stance_answers_with_the_stance_it_keeps(self):
        adventure = burrow()
        den = adventure.dungeons[0].levels[0].areas[0]
        fixed = den.encounter.model_copy(update={"stance_fixed": True})
        level = (
            adventure.dungeons[0].levels[0].model_copy(update={"areas": (den.model_copy(update={"encounter": fixed}),)})
        )
        adventure = adventure.model_copy(
            update={"dungeons": (adventure.dungeons[0].model_copy(update={"levels": (level,)}),)}
        )
        game = new_game(adventure, interpreter=False)
        walk_into_den(game)
        result = game.execute(Parley(character_id=SPEAKER))
        (answered,) = of_type(result, ParleyAnsweredEvent)
        assert (answered.stance, answered.changed) == ("indifferent", False)
        assert of_type(result, StanceChangedEvent) == []

    def test_the_end_states_every_creature_the_encounter_held(self):
        game = new_game(burrow(), interpreter=False)
        walk_into_den(game)
        ids = gnome_ids(game)
        result = game.execute(EndEncounter(outcome="departed"))
        (ended,) = of_type(result, EncounterEndedEvent)
        assert (ended.outcome, ended.monster_ids, ended.area_ref) == ("departed", ids, DEN_REF)

    def test_an_uncertain_stance_rolled_again_says_so(self):
        game = new_game(burrow(ReactionResult.UNCERTAIN), seed=1, interpreter=False)
        walk_into_den(game)
        for _ in range(30):
            result = game.execute(Wait())
            changed = of_type(result, StanceChangedEvent)
            if changed:
                assert [event.cause for event in changed] == ["reroll"]
                assert changed[0].monster_ids
                return
        pytest.fail("no stance changed in 30 rounds")

    def test_undead_that_are_not_turned_attack_with_a_cause(self):
        game = GameSession.new(build_party(), burrow(), seed=3)
        assert game.execute(EnterDungeon(dungeon_id="burrow")).accepted
        # A wight's 3 Hit Dice are beyond a 1st-level cleric's turning.
        spawned = game.execute(
            SpawnMonsters(template_id="wight", count_fixed=1, distance_feet=30, stance=ReactionResult.INDIFFERENT)
        )
        assert spawned.accepted
        result = game.execute(TurnUndead(character_id="character-0003"))
        assert result.accepted, result.rejections
        (changed,) = of_type(result, StanceChangedEvent)
        assert (changed.stance, changed.cause, changed.area_ref) == ("attacks", "turn_failed", None)
        assert len(changed.monster_ids) == 1

    def test_a_group_tuple_of_intros_of_another_length_is_refused(self):
        fields = dict(
            monster_name="goblin",
            count=2,
            distance_feet=30,
            group_labels=("goblin",),
            group_labels_plural=("goblins",),
            group_counts=(2,),
        )
        assert EncounterStartedEvent(**fields).group_intros == ()
        assert EncounterStartedEvent(**fields, group_intros=("Small.",)).group_intros == ("Small.",)
        with pytest.raises(ValidationError, match="group_intros"):
            EncounterStartedEvent(**fields, group_intros=("Small.", "Large."))


# ---------------------------------------------------------------------- the exchange from #791


class TestTalkingPastTheGnomes:
    def test_a_friendly_answer_grants_records_and_ends_the_meeting_with_no_referee(self):
        game = new_game(burrow(triggers=(befriended(),)))
        walk_into_den(game)
        ids = gnome_ids(game)
        result = game.execute(Parley(character_id=SPEAKER))
        assert result.accepted
        codes = [event.code for event in result.events]
        assert codes.index("encounter.parley.answered") < codes.index("session.trigger.fired")
        (ended,) = of_type(result, EncounterEndedEvent)
        assert (ended.outcome, ended.monster_ids) == ("parley", ids)
        assert game.fired_triggers == ["gnomes-befriended"]
        assert game.encounter is None
        assert game.mode is SessionMode.EXPLORING
        assert game.flags["gnomes.befriended"] is True
        assert game.member(SPEAKER).inventory.carried_item("brass_key") is not None
        assert DEN_REF in game.dungeon_state.resolved_encounters
        assert game.journal[-1].text == "The gnomes press a brass key into your hand."

        # The den is resolved, so the party walks through it and back with no encounter.
        for direction in (Direction.EAST, Direction.WEST, Direction.WEST, Direction.EAST):
            step = game.execute(MoveParty(direction=direction))
            assert step.accepted
            assert game.mode is SessionMode.EXPLORING
            assert not of_type(step, EncounterStartedEvent)

    def test_a_replay_of_the_command_log_rebuilds_the_same_game(self):
        party = build_party()
        starting = copy.deepcopy(party_to_document(party.members))
        adventure = burrow(triggers=(befriended(),))
        game = GameSession.new(party, adventure, seed=FRIENDLY_SEED)
        game.register_listener(Interpreter(game))
        assert game.execute(EnterDungeon(dungeon_id="burrow")).accepted
        walk_into_den(game)
        game.execute(Parley(character_id=SPEAKER))
        assert game.fired_triggers == ["gnomes-befriended"]
        assert {command.source for command in game.command_log if command.source} == {"trigger:gnomes-befriended"}
        replayed = replay_game(FRIENDLY_SEED, starting, adventure, game.ruleset, list(game.command_log))
        assert replayed.fired_triggers == ["gnomes-befriended"]
        assert saved(replayed) == saved(game)

    def test_a_group_met_friendly_and_parleyed_friendly_again_fires_the_answer_trigger(self):
        changed = flagging("stance-changed-by-parley", StanceChangedPattern(cause="parley"))
        game = new_game(burrow(ReactionResult.FRIENDLY, triggers=(befriended(), changed)))
        walk_into_den(game)
        result = game.execute(Parley(character_id=SPEAKER))
        assert of_type(result, StanceChangedEvent) == []
        assert game.fired_triggers == ["gnomes-befriended"]
        assert game.encounter is None
        assert "stance-changed-by-parley" not in game.flags

    def test_an_end_the_session_refuses_is_dropped_with_a_note(self):
        """An `EndEncounter` that finds the encounter already closed is dropped with a note, as the pattern says."""
        twice = TriggerSpec(
            id="twice",
            when=ParleyAnsweredPattern(),
            consequences=(EndEncounter(outcome="parley"), EndEncounter(outcome="departed")),
        )
        game = new_game(burrow(triggers=(twice,)))
        walk_into_den(game)
        result = game.execute(Parley(character_id=SPEAKER))
        assert [event.outcome for event in of_type(result, EncounterEndedEvent)] == ["parley"]
        notes = [event for event in result.events if event.code == "session.note.recorded"]
        assert len(notes) == 1
        assert "end_encounter" in notes[0].text

    def test_the_opening_stance_matches_unless_the_cause_narrows_it(self):
        any_cause = flagging("any-cause", StanceChangedPattern(template_id="gnome", stance="indifferent"))
        opened = flagging("opened", StanceChangedPattern(cause="opened"))
        parleyed = flagging("parleyed", StanceChangedPattern(cause="parley"))
        game = new_game(burrow(triggers=(any_cause, opened, parleyed)))
        walk_into_den(game)
        assert game.fired_triggers == ["any-cause", "opened"]
        game.execute(Parley(character_id=SPEAKER))
        assert game.fired_triggers == ["any-cause", "opened", "parleyed"]


# ---------------------------------------------------------------------- matching, filter by filter


@pytest.fixture(scope="module")
def parleyed() -> tuple[GameSession, list]:
    """The den's gnomes met and parleyed friendly, then the meeting ended, and every event of the three commands."""
    game = new_game(burrow(), interpreter=False)
    events = list(walk_into_den(game).events)
    events.extend(game.execute(Parley(character_id=SPEAKER)).events)
    events.extend(game.execute(EndEncounter(outcome="parley")).events)
    assert game.encounter is None
    return game, events


def matched(game: GameSession, events: list, pattern) -> list[str]:
    """The `event_type` of each event the pattern matches, read after the encounter closed."""
    return [event.event_type for event in events if _matches(pattern, event, game)]


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        (EncounterStartedPattern(), ["encounter_started"]),
        (EncounterStartedPattern(template_id="gnome"), ["encounter_started"]),
        (EncounterStartedPattern(template_id="goblin"), []),
        (ParleyAnsweredPattern(), ["parley_answered"]),
        (ParleyAnsweredPattern(template_id="gnome", stance="friendly"), ["parley_answered"]),
        (ParleyAnsweredPattern(stance="friendly"), ["parley_answered"]),
        (ParleyAnsweredPattern(stance="hostile"), []),
        (ParleyAnsweredPattern(template_id="goblin"), []),
        (StanceChangedPattern(), ["stance_changed", "stance_changed"]),
        (StanceChangedPattern(template_id="gnome"), ["stance_changed", "stance_changed"]),
        (StanceChangedPattern(stance="friendly"), ["stance_changed"]),
        (StanceChangedPattern(stance="indifferent", cause="opened"), ["stance_changed"]),
        (StanceChangedPattern(cause="parley"), ["stance_changed"]),
        (StanceChangedPattern(cause="reroll"), []),
        (StanceChangedPattern(stance="hostile"), []),
        (StanceChangedPattern(template_id="goblin"), []),
        (EncounterEndedPattern(), ["encounter_ended"]),
        (EncounterEndedPattern(template_id="gnome", outcome="parley"), ["encounter_ended"]),
        (EncounterEndedPattern(outcome="victory"), []),
        (EncounterEndedPattern(template_id="goblin"), []),
    ],
    ids=lambda value: value.model_dump_json(exclude_none=True) if hasattr(value, "model_dump_json") else None,
)
def test_each_filter_narrows_the_match(parleyed, pattern, expected):
    game, events = parleyed
    assert matched(game, events, pattern) == expected


def test_an_id_that_no_longer_resolves_matches_no_template():
    game, events = new_game(burrow(), interpreter=False), []
    events.extend(walk_into_den(game).events)
    (started,) = [event for event in events if isinstance(event, EncounterStartedEvent)]
    stranger = started.model_copy(update={"monster_ids": ("monster-9999",)})
    assert not _matches(EncounterStartedPattern(template_id="gnome"), stranger, game)
    assert _matches(EncounterStartedPattern(), stranger, game)


def test_an_npc_party_matches_by_its_class():
    game = new_game(burrow(), seed=5, interpreter=False)
    result = game.execute(SpawnNpcParty(party_kind="basic", count_fixed=3, distance_feet=30))
    assert result.accepted
    (started,) = of_type(result, EncounterStartedEvent)
    classes = {game.combatant(monster_id).class_id for monster_id in started.monster_ids}
    assert started.group_intros == ("",)
    for class_id in classes:
        assert _matches(EncounterStartedPattern(template_id=f"npc:{class_id}"), started, game)
    missing = next(
        class_id
        for class_id in ("cleric", "dwarf", "elf", "fighter", "halfling", "magic_user", "thief")
        if class_id not in classes
    )
    assert not _matches(EncounterStartedPattern(template_id=f"npc:{missing}"), started, game)
    assert not _matches(EncounterStartedPattern(template_id="gnome"), started, game)
    opening = of_type(result, StanceChangedEvent)[0]
    assert _matches(StanceChangedPattern(template_id=f"npc:{sorted(classes)[0]}", cause="opened"), opening, game)
    assert game.encounter is not None
    ended = game.execute(EndEncounter(outcome="departed"))
    (event,) = of_type(ended, EncounterEndedEvent)
    some = sorted(classes)[0]
    assert _matches(EncounterEndedPattern(template_id=f"npc:{some}", outcome="departed"), event, game)


def test_every_member_of_the_union_has_a_matcher_and_nothing_else_matches(parleyed):
    game, events = parleyed
    for member in typing.get_args(typing.get_args(TriggerPattern)[0]):
        for event in events:
            # A pattern built with no fields reaches its own branch, which may read a field it lacks. Only a member
            # with no branch falls through to the `TypeError`.
            try:
                _matches(member.model_construct(), event, game)
            except AttributeError:
                pass
    with pytest.raises(TypeError, match="no matcher"):
        _matches(object(), events[0], game)


# ---------------------------------------------------------------------- an encounter that closes and reopens


LAIR_REF = "hall:1:lair"


def hall(triggers: tuple = ()) -> Adventure:
    """A corridor from (0, 0) to (3, 0), and a door on (3, 0)'s east side into the lair at (4, 0) and (5, 0).

    Two hobgoblins keep the lair, aware and expected and indifferent, so the party that comes through the door meets
    them with no roll.
    """
    edges: dict[str, Edge] = {}
    for x in (0, 1, 2, 4):
        edges[edge_key((x, 0), Direction.EAST)] = Edge(kind=EdgeKind.OPEN)
    edges[edge_key((3, 0), Direction.EAST)] = Edge(kind=EdgeKind.DOOR, door=DoorSpec())
    lair = AreaSpec(
        id="lair",
        name="Lair",
        cells=((4, 0), (5, 0)),
        encounter=KeyedEncounter(
            monsters=(KeyedMonster(template_id="hobgoblin", count_fixed=2),),
            aware=True,
            party_aware=True,
            stance=ReactionResult.INDIFFERENT,
            hoard=False,
        ),
    )
    level = LevelSpec(
        number=1,
        width=6,
        height=1,
        entrance=(0, 0),
        edges=edges,
        areas=(lair,),
        wandering=WanderingSpec(chance_in_six=0),
    )
    return Adventure(
        name="Doors",
        town=TownSpec(name="Startingdale", travel_turns={"hall": 1}),
        dungeons=(DungeonSpec(id="hall", name="Hall", levels=(level,)),),
        triggers=triggers,
    )


def test_an_encounter_that_closes_and_one_that_opens_in_one_command_match_their_own_creatures():
    triggers = (
        flagging("goblins-left", EncounterEndedPattern(template_id="goblin", outcome="evaded")),
        flagging("hobgoblins-ended", EncounterEndedPattern(template_id="hobgoblin")),
        flagging("hobgoblins-met", EncounterStartedPattern(template_id="hobgoblin")),
        flagging("hobgoblins-opened", StanceChangedPattern(template_id="hobgoblin", cause="opened")),
        flagging("goblins-opened", StanceChangedPattern(template_id="goblin", cause="opened"), repeatable=True),
    )
    game = GameSession.new(build_party(), hall(triggers), seed=7)
    game.register_listener(Interpreter(game))
    assert game.execute(EnterDungeon(dungeon_id="hall")).accepted
    for _ in range(3):
        assert game.execute(MoveParty(direction=Direction.EAST)).accepted
    assert game.execute(OpenDoor(direction=Direction.EAST)).accepted
    spawned = game.execute(
        SpawnMonsters(
            template_id="goblin",
            count_fixed=2,
            distance_feet=30,
            stance=ReactionResult.INDIFFERENT,
            aware=True,
            party_aware=True,
        )
    )
    assert spawned.accepted
    assert game.fired_triggers == ["goblins-opened"]
    goblins = gnome_ids(game)

    result = game.execute(Evade(through=Direction.EAST))
    assert result.accepted
    assert game.encounter is not None and game.encounter.area_ref == LAIR_REF
    hobgoblins = gnome_ids(game)
    (ended,) = of_type(result, EncounterEndedEvent)
    (started,) = of_type(result, EncounterStartedEvent)
    assert (ended.outcome, ended.monster_ids, ended.area_ref) == ("evaded", goblins, None)
    assert (started.monster_ids, started.area_ref) == (hobgoblins, LAIR_REF)
    assert game.fired_triggers == ["goblins-opened", "goblins-left", "hobgoblins-met", "hobgoblins-opened"]
    assert "hobgoblins-ended" not in game.flags


# ---------------------------------------------------------------------- a disguised creature


DOPPELGANGER = MonsterTemplate.model_validate(
    {**MONSTERS.get("doppelganger").model_dump(), "id": "goblin_doppelganger", "appears_as": "goblin"}
)
"""A doppelganger the players see as a goblin."""


def test_a_disguised_creature_shows_the_intro_it_appears_with_and_matches_by_its_own_template():
    adventure = burrow().model_copy(update={"monsters": (DOPPELGANGER,)})
    adventure = Adventure.model_validate(adventure.model_dump())
    game = new_game(adventure, interpreter=False)
    result = game.execute(
        SpawnMonsters(template_id="goblin_doppelganger", count_fixed=1, distance_feet=20, aware=True, party_aware=True)
    )
    assert result.accepted
    (started,) = of_type(result, EncounterStartedEvent)
    goblin_intro = MONSTERS.get("goblin").player_intro
    assert goblin_intro and goblin_intro != DOPPELGANGER.intro
    assert started.group_intros == (goblin_intro,)
    assert player_copy(started).group_intros == (goblin_intro,)
    assert DOPPELGANGER.intro not in started.model_dump_json()
    (group,) = game.view(Visibility.PLAYER).encounter.groups
    assert group.intro == goblin_intro
    assert _matches(EncounterStartedPattern(template_id="goblin_doppelganger"), started, game)
    assert not _matches(EncounterStartedPattern(template_id="goblin"), started, game)


def test_the_view_gives_each_group_its_intro():
    game = new_game(burrow(), interpreter=False)
    walk_into_den(game)
    (group,) = game.view(Visibility.PLAYER).encounter.groups
    assert group.intro == MONSTERS.get("gnome").player_intro


# ---------------------------------------------------------------------- validation


@pytest.mark.parametrize(
    "pattern_class", [EncounterStartedPattern, ParleyAnsweredPattern, StanceChangedPattern, EncounterEndedPattern]
)
def test_a_template_id_resolves_to_a_monster_or_an_npc_class(pattern_class):
    def check(template_id: str) -> None:
        trigger = flagging("t", pattern_class(template_id=template_id))
        validate_adventure(burrow(triggers=(trigger,)), load_monsters(), load_equipment())

    check("gnome")
    check("npc:fighter")
    for unknown in ("grue", "npc:wizard"):
        with pytest.raises(ContentValidationError, match=f"pattern references unknown monster '{unknown}'"):
            check(unknown)


def test_a_pattern_round_trips_through_a_document():
    trigger = befriended(conditions=())
    adventure = burrow(triggers=(trigger, flagging("t", StanceChangedPattern(stance="hostile", cause="reroll"))))
    loaded = Adventure.model_validate_json(adventure.model_dump_json())
    assert loaded.triggers == adventure.triggers
    assert loaded.triggers[1].when.model_dump(mode="json") == {
        "pattern_type": "stance_changed",
        "template_id": None,
        "stance": "hostile",
        "cause": "reroll",
    }
    with pytest.raises(ValidationError):
        ParleyAnsweredPattern(stance="ecstatic")
    with pytest.raises(ValidationError):
        EncounterEndedPattern(outcome="won")


def test_a_flag_pattern_still_matches_only_its_flag(parleyed):
    game, events = parleyed
    assert matched(game, events, FlagSetPattern(key="anything")) == []


# ---------------------------------------------------------------------- saves from before the fields


SAVE_2_16_0 = Path(__file__).parent / "saves" / "keyed_area_parleyed_2.16.0.json"
"""A keyed encounter opened and ended by parley, saved by osrlib 2.16.0, whose events have none of the new fields."""


def test_a_save_written_before_the_fields_loads_with_their_defaults():
    game = load_game(json.loads(SAVE_2_16_0.read_text(encoding="utf-8")))
    started = [event for event in game.event_log if isinstance(event, EncounterStartedEvent)]
    stances = [event for event in game.event_log if isinstance(event, StanceChangedEvent)]
    ended = [event for event in game.event_log if isinstance(event, EncounterEndedEvent)]
    assert started and stances and ended
    assert all(event.group_intros == () and event.monster_ids == () and event.area_ref is None for event in started)
    assert all(event.cause is None and event.monster_ids == () and event.area_ref is None for event in stances)
    assert all(event.monster_ids == () and event.area_ref is None for event in ended)
    # An old event matches a pattern with no filters, and no pattern that names a template, a cause, or a stance it
    # doesn't state.
    assert _matches(StanceChangedPattern(), stances[0], game)
    assert not _matches(StanceChangedPattern(cause="opened"), stances[0], game)
    assert not _matches(EncounterEndedPattern(template_id="kobold"), ended[0], game)
    # The game saves again with the fields, and loads.
    assert load_game(save_game(game)) is not None


def test_a_view_written_before_the_field_validates_with_no_intro():
    group = EncounterGroupView(id="group-0001", label="goblin", count=1, distance_feet=30, visible_conditions=())
    assert group.intro == ""


# ---------------------------------------------------------------------- a group that joins


def test_a_group_that_joins_gives_the_intro_the_players_are_shown():
    adventure = Adventure.model_validate(burrow(monsters=(DOPPELGANGER,)).model_dump())
    game = new_game(adventure, interpreter=False)
    walk_into_den(game)
    goblins = game.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=60))
    disguised = game.execute(SpawnMonsters(template_id="goblin_doppelganger", count_fixed=1, distance_feet=60))
    (goblins_joined,) = of_type(goblins, EncounterGroupJoinedEvent)
    (disguised_joined,) = of_type(disguised, EncounterGroupJoinedEvent)
    goblin_intro = MONSTERS.get("goblin").player_intro
    assert goblins_joined.intro == disguised_joined.intro == goblin_intro
    assert player_copy(disguised_joined).intro == goblin_intro
    assert DOPPELGANGER.intro not in disguised_joined.model_dump_json()
    views = {group.id: group.intro for group in game.view(Visibility.PLAYER).encounter.groups}
    for joined in (goblins_joined, disguised_joined):
        assert views[joined.group_id] == joined.intro


def test_a_joined_group_written_before_the_field_validates_with_no_intro():
    joined = EncounterGroupJoinedEvent(group_id="group-0002", label="goblin", count=1, distance_feet=30)
    assert joined.intro == ""


# ---------------------------------------------------------------------- when the round or a battle gets there first


VAMPIRE_SEED = 4
"""A seed on which sunlight destroys the vampire at the end of the round in which the party parleys with it."""


def test_an_end_the_round_already_made_is_dropped_with_a_note_and_the_rest_still_runs():
    """The vampire answers, and the daylight destroys it as the round ends, which ends the encounter in victory.

    The trigger's `EndEncounter` finds no encounter and is dropped with a note. Its `SetFlag` still runs.
    """
    talk = TriggerSpec(
        id="talk",
        when=ParleyAnsweredPattern(template_id="vampire_7"),
        consequences=(EndEncounter(outcome="parley"), SetFlag(key="talked", value=True)),
    )
    won = flagging("won", EncounterEndedPattern(template_id="vampire_7", outcome="victory"))
    game = new_game(burrow(triggers=(talk, won), light="daylight"), seed=VAMPIRE_SEED)
    spawned = game.execute(
        SpawnMonsters(template_id="vampire_7", count_fixed=1, distance_feet=120, stance=ReactionResult.INDIFFERENT)
    )
    assert spawned.accepted
    result = game.execute(Parley(character_id=SPEAKER))
    assert result.accepted
    codes = [event.code for event in result.events]
    assert (
        codes.index("encounter.parley.answered") < codes.index("encounter.ended") < codes.index("session.trigger.fired")
    )
    assert [event.outcome for event in of_type(result, EncounterEndedEvent)] == ["victory"]
    assert game.encounter is None
    notes = [event.text for event in result.events if event.code == "session.note.recorded"]
    assert len(notes) == 1
    assert "end_encounter" in notes[0] and "session.command.wrong_mode" in notes[0]
    assert game.flags["talked"] is True
    assert game.flags["won"] is True


def test_an_end_after_the_party_dies_in_the_same_firing_is_dropped_with_a_note():
    doom = TriggerSpec(
        id="doom",
        when=ParleyAnsweredPattern(),
        consequences=(
            DamageMember(character_id="@party", amount=999),
            EndEncounter(outcome="parley"),
            SetFlag(key="after", value=True),
        ),
    )
    game = new_game(burrow(triggers=(doom,)))
    walk_into_den(game)
    result = game.execute(Parley(character_id=SPEAKER))
    assert result.accepted
    assert not game.party.living_members()
    assert game.mode is SessionMode.GAME_OVER
    assert of_type(result, EncounterEndedEvent) == []
    notes = [event.text for event in result.events if event.code == "session.note.recorded"]
    assert any("end_encounter" in note for note in notes)
    game.view(Visibility.PLAYER)
    game.view(Visibility.REFEREE)


def test_an_end_on_an_answer_that_opened_a_battle_calls_the_battle_off():
    """Hostile goblins that the parley leaves hostile (seed 2) reach their deadline as its round ends.

    The round opens a battle before the trigger fires, and no parley opens one any other way. A `Wait` does, as the
    next test shows.
    """
    calm = TriggerSpec(
        id="calm",
        when=ParleyAnsweredPattern(template_id="goblin", stance="hostile"),
        consequences=(EndEncounter(outcome="parley"),),
    )
    ended = flagging("ended-by-parley", EncounterEndedPattern(template_id="goblin", outcome="parley"))
    game = new_game(burrow(triggers=(calm, ended)), seed=2)
    assert game.execute(
        SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=120, stance=ReactionResult.HOSTILE)
    ).accepted
    assert game.mode is SessionMode.ENCOUNTER
    result = game.execute(Parley(character_id=SPEAKER))
    assert result.accepted
    (answered,) = of_type(result, ParleyAnsweredEvent)
    assert (answered.stance, answered.changed) == ("hostile", False)
    assert of_type(result, StanceChangedEvent) == []
    codes = [event.code for event in result.events]
    assert codes.index("battle.started") < codes.index("session.trigger.fired") < codes.index("encounter.ended")
    assert [event.outcome for event in of_type(result, EncounterEndedEvent)] == ["parley"]
    assert game.mode is SessionMode.EXPLORING
    assert game.battle is None and game.encounter is None
    assert game.fired_triggers == ["calm", "ended-by-parley"]


def test_an_end_on_a_wait_that_rerolled_to_attacks_calls_the_battle_off():
    """An uncertain group rolls again as the party waits, and one that comes up attacking opens a battle at once."""
    calm = TriggerSpec(
        id="calm",
        when=StanceChangedPattern(template_id="goblin", stance="attacks", cause="reroll"),
        consequences=(EndEncounter(outcome="parley"),),
    )
    for seed in range(200):
        game = new_game(burrow(triggers=(calm,)), seed=seed)
        assert game.execute(
            SpawnMonsters(
                template_id="goblin",
                count_fixed=2,
                distance_feet=120,
                stance=ReactionResult.UNCERTAIN,
                aware=True,
                party_aware=True,
            )
        ).accepted
        result = game.execute(Wait())
        if any(event.stance == "attacks" for event in of_type(result, StanceChangedEvent)):
            break
    else:
        pytest.fail("no seed rerolled the goblins to attacks")
    codes = [event.code for event in result.events]
    assert codes.index("battle.started") < codes.index("session.trigger.fired") < codes.index("encounter.ended")
    assert [event.outcome for event in of_type(result, EncounterEndedEvent)] == ["parley"]
    assert game.mode is SessionMode.EXPLORING
    assert game.battle is None and game.encounter is None
    assert game.fired_triggers == ["calm"]


@pytest.mark.parametrize("combat_mode", ["abstract", "tactical"])
def test_a_trigger_ends_a_battle_and_the_end_matches(combat_mode):
    stop = TriggerSpec(
        id="stop",
        when=StanceChangedPattern(template_id="goblin", stance="attacks"),
        consequences=(EndEncounter(outcome="departed"),),
    )
    ended = flagging("ended", EncounterEndedPattern(template_id="goblin", outcome="departed"))
    game = GameSession.new(
        build_party(), burrow(triggers=(stop, ended)), seed=3, ruleset=Ruleset(combat_mode=combat_mode)
    )
    game.register_listener(Interpreter(game))
    assert game.execute(EnterDungeon(dungeon_id="burrow")).accepted
    result = game.execute(
        SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30, stance=ReactionResult.ATTACKS)
    )
    assert result.accepted
    codes = [event.code for event in result.events]
    assert codes.index("battle.started") < codes.index("session.trigger.fired") < codes.index("encounter.ended")
    (event,) = of_type(result, EncounterEndedEvent)
    assert event.outcome == "departed"
    assert game.fired_triggers == ["stop", "ended"]
    assert game.mode is SessionMode.EXPLORING
    assert game.battle is None and game.encounter is None
    game.view(Visibility.PLAYER)
    game.view(Visibility.REFEREE)


# ---------------------------------------------------------------------- the other ways in and out


def test_the_undead_a_cleric_turns_end_the_encounter_turned():
    turned = flagging("turned", EncounterEndedPattern(template_id="skeleton", outcome="turned"))
    game = new_game(burrow(triggers=(turned,)), seed=3)
    assert game.execute(
        SpawnMonsters(
            template_id="skeleton",
            count_fixed=2,
            distance_feet=30,
            stance=ReactionResult.INDIFFERENT,
            aware=True,
            party_aware=True,
        )
    ).accepted
    ids = gnome_ids(game)
    result = game.execute(TurnUndead(character_id="character-0003"))
    assert result.accepted
    (ended,) = of_type(result, EncounterEndedEvent)
    assert (ended.outcome, ended.monster_ids) == ("turned", ids)
    assert game.fired_triggers == ["turned"]


def test_a_party_that_outlasts_a_chase_ends_the_encounter_escaped():
    """The party evades orcs, who chase it at its own pace (seed 0) until the chase ends at its round cap."""
    escaped = flagging("escaped", EncounterEndedPattern(template_id="orc", outcome="escaped"))
    game = new_game(burrow(triggers=(escaped,)), seed=0)
    assert game.execute(
        SpawnMonsters(template_id="orc", count_fixed=1, distance_feet=60, stance=ReactionResult.HOSTILE)
    ).accepted
    ids = gnome_ids(game)
    assert game.execute(Evade()).accepted
    assert game.encounter.pursuit is not None
    while game.mode is SessionMode.ENCOUNTER:
        assert game.execute(Wait()).accepted
    ended = [event for event in game.event_log if isinstance(event, EncounterEndedEvent)]
    assert [(event.outcome, event.monster_ids) for event in ended] == [("escaped", ids)]
    assert game.fired_triggers == ["escaped"]


def test_a_wandering_encounter_matches_the_start():
    met = flagging("met", EncounterStartedPattern(), repeatable=True)
    game = new_game(burrow(triggers=(met,), wandering=6), seed=1)
    for _ in range(10):
        result = game.execute(Rest(kind="turn"))
        assert result.accepted
        if game.mode is SessionMode.ENCOUNTER:
            break
    (started,) = of_type(result, EncounterStartedEvent)
    assert started.area_ref is None
    assert started.monster_ids == gnome_ids(game)
    assert game.encounter.kind == "wandering"
    assert game.fired_triggers == ["met"]
    assert _matches(
        EncounterStartedPattern(template_id=game.combatant(started.monster_ids[0]).template.id), started, game
    )


def test_a_game_saved_mid_encounter_matches_after_it_loads():
    friendly = flagging("friendly", ParleyAnsweredPattern(template_id="gnome", stance="friendly"))
    ended = flagging("ended", EncounterEndedPattern(template_id="gnome", outcome="parley"))
    game = new_game(burrow(triggers=(friendly, ended)))
    walk_into_den(game)
    ids = gnome_ids(game)
    restored = load_game(json.loads(json.dumps(save_game(game))))
    restored.register_listener(Interpreter(restored))
    assert restored.encounter is not None and gnome_ids(restored) == ids
    answered = restored.execute(Parley(character_id=SPEAKER))
    (event,) = of_type(answered, ParleyAnsweredEvent)
    assert (event.stance, event.monster_ids, event.area_ref) == ("friendly", ids, DEN_REF)
    result = restored.execute(EndEncounter(outcome="parley"))
    (event,) = of_type(result, EncounterEndedEvent)
    assert (event.monster_ids, event.area_ref) == (ids, DEN_REF)
    assert restored.fired_triggers == ["friendly", "ended"]


# ---------------------------------------------------------------------- the interpreter's limits


def test_a_cycle_through_the_encounter_events_stops_at_the_depth_limit():
    """Each encounter that opens is ended, and each that ends spawns another, until the depth limit stops the chain."""
    triggers = (
        TriggerSpec(
            id="end-it",
            when=EncounterStartedPattern(),
            repeatable=True,
            consequences=(EndEncounter(outcome="departed"),),
        ),
        TriggerSpec(
            id="spawn-again",
            when=EncounterEndedPattern(),
            repeatable=True,
            consequences=(
                SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=60, stance=ReactionResult.FRIENDLY),
            ),
        ),
    )
    game = new_game(burrow(triggers=triggers), seed=1)
    result = game.execute(
        SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=60, stance=ReactionResult.FRIENDLY)
    )
    assert result.accepted
    notes = [event.text for event in game.event_log if event.code == "session.note.recorded"]
    assert notes == ["trigger spawn-again: not fired, the cascade reached depth 5 past the limit of 4"]
    assert len(of_type(result, EncounterStartedEvent)) == len(of_type(result, EncounterEndedEvent)) == 3
    assert game.mode is SessionMode.EXPLORING
    game.view(Visibility.PLAYER)
    game.view(Visibility.REFEREE)


def test_a_flood_of_consequences_on_an_encounter_stops_at_the_command_limit():
    triggers = tuple(
        TriggerSpec(
            id=f"count-{index}",
            when=EncounterStartedPattern(template_id="goblin"),
            consequences=tuple(IncrementFlag(key=f"count-{index}") for _ in range(50)),
        )
        for index in range(25)
    )
    game = new_game(burrow(triggers=triggers), seed=1)
    result = game.execute(
        SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=60, stance=ReactionResult.FRIENDLY)
    )
    assert result.accepted
    notes = [event.text for event in game.event_log if event.code == "session.note.recorded"]
    assert len(notes) == 1
    assert notes[0].endswith("the interpreter issued 1000 commands for one command, the limit")
    game.view(Visibility.PLAYER)
    game.view(Visibility.REFEREE)

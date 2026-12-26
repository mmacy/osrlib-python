"""Caches and transitions that an author hides until the party finds them (#486, #547).

The OSE SRD's Dungeon Adventuring page: "Some doors are hidden or concealed. Adventurers may choose to search a
10' × 10' area for secret doors.", "The referee should always roll for the character searching, so that the player
does not know if the roll failed or if there are simply no hidden features present.", and "Each character can only
make one attempt to search a specific area or item."

Every claim that the players learn nothing about a hidden thing they haven't found is tested as a pair of worlds:
two adventures that differ only in the hidden thing, the same seed and the same commands on both, and the whole
player view and the player copy of every event compared after every command and across a save and a load.
"""

import json
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from crawl_fixtures import build_party
from osrlib.core.events import Visibility
from osrlib.core.items import Coins
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import (
    Command,
    EndEncounter,
    EnterDungeon,
    GrantItem,
    InspectTreasure,
    LightSource,
    MoveParty,
    PlaceParty,
    RemoveTreasureTrap,
    Search,
    SetDoorState,
    SetFlag,
    SetHiddenState,
    TakeTreasure,
    UseStairs,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    FeatureSpec,
    KeyedEncounter,
    KeyedMonster,
    LevelSpec,
    PartyLocation,
    TransitionSpec,
    TrapEffect,
    TrapSpec,
    WanderingSpec,
    edge_key,
)
from osrlib.crawl.events import SearchCompletedEvent, player_copy
from osrlib.crawl.gates import FlagEqualsCondition, GateSpec
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import FlagSetPattern, TriggerSpec
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game, session_state

EAST, WEST, NORTH, SOUTH = Direction.EAST, Direction.WEST, Direction.NORTH, Direction.SOUTH

REFEREE_COMMANDS = (SetHiddenState, PlaceParty, GrantItem, SetFlag, SetDoorState, EndEncounter)
"""The commands a pair of worlds may answer differently, because only the referee sees their rejections."""

OLD_SAVE = Path(__file__).parent / "saves" / "hidden_features_2.16.0.json"
"""A save written by osrlib 2.16.0 on a level with a cache, stairs, and a passage, after a search by the cache."""


# ---------------------------------------------------------------------------------------------- building worlds


def needle() -> TrapSpec:
    return TrapSpec(kind="treasure", trigger="open", effect=TrapEffect(damage_dice="1d2"))


def flagstone(**fields) -> FeatureSpec:
    """A cache under a loose flagstone on (1, 0), with a trap, hidden unless `fields` say otherwise."""
    values = dict(
        id="flagstone",
        kind="treasure_cache",
        description="A loose flagstone.",
        cell=(1, 0),
        coins=Coins(gp=50),
        trap=needle(),
        hidden=True,
    )
    values.update(fields)
    return FeatureSpec(**values)


def stairs(position, to_level, to_position, *, kind="stairs_down", **fields) -> TransitionSpec:
    return TransitionSpec(
        kind=kind,
        position=position,
        to_dungeon_id="site",
        to_level_number=to_level,
        to_position=to_position,
        to_facing=EAST,
        **fields,
    )


def row_level(
    number: int = 1,
    *,
    width: int = 3,
    features=(),
    areas=(),
    transitions=(),
    edges=None,
    entrance=(0, 0),
    open_to: int | None = None,
) -> LevelSpec:
    """A row of cells joined by open sides from (0, 0) up to `open_to` (the last cell by default)."""
    last = width - 1 if open_to is None else open_to
    joined = {edge_key((x, 0), EAST): Edge(kind=EdgeKind.OPEN) for x in range(last)}
    joined.update(edges or {})
    return LevelSpec(
        number=number,
        width=width,
        height=1,
        edges=joined,
        features=tuple(features),
        areas=tuple(areas),
        transitions=tuple(transitions),
        entrance=entrance,
        wandering=WanderingSpec(enabled=False),
    )


def site(*levels: LevelSpec, triggers=()) -> Adventure:
    adventure = Adventure(
        name="Hidden things",
        town=TownSpec(name="Startingdale", travel_turns={"site": 1}),
        dungeons=(DungeonSpec(id="site", name="The Site", levels=levels),),
        triggers=tuple(triggers),
    )
    validate_adventure(adventure, load_monsters(), load_equipment())
    return adventure


def start(adventure: Adventure, seed: int = 1) -> GameSession:
    """A stock party in the site's entrance with a lit torch, and the interpreter that runs the triggers."""
    session = GameSession.new(build_party(), adventure, seed=seed)
    session.register_listener(Interpreter(session))
    torchbearer = session.party.members[0].id
    for item_id in ("torch", "tinder_box"):
        assert session.execute(GrantItem(character_id=torchbearer, item_id=item_id)).accepted
    assert session.execute(EnterDungeon(dungeon_id="site")).accepted
    assert session.execute(LightSource(character_id=torchbearer, item_id="torch", until_lit=True)).accepted
    assert session.party_light()[0]
    return session


def member_ids(session: GameSession) -> list[str]:
    return [member.id for member in session.party.members]


def place(x: int, y: int = 0, level: int = 1) -> PlaceParty:
    return PlaceParty(
        location=PartyLocation(kind="dungeon", dungeon_id="site", level_number=level, position=(x, y), facing=EAST)
    )


def searches(session: GameSession, kind: str = "secret_doors") -> list[Search]:
    return [Search(character_id=member_id, kind=kind) for member_id in member_ids(session)]


def completed(result) -> SearchCompletedEvent:
    (event,) = [event for event in result.events if isinstance(event, SearchCompletedEvent)]
    return event


def search_until_found(session: GameSession, kind: str = "secret_doors") -> SearchCompletedEvent | None:
    for command in searches(session, kind):
        result = session.execute(command)
        assert result.accepted, result.rejections
        if completed(result).found:
            return completed(result)
    return None


# ------------------------------------------------------------------------------------------- the pair of worlds


def player_view(session: GameSession) -> dict:
    return json.loads(session.view(Visibility.PLAYER).model_dump_json())


def player_events(result) -> list[dict]:
    return [copy.model_dump(mode="json") for event in result.events if (copy := player_copy(event)) is not None]


def round_trip(session: GameSession) -> GameSession:
    restored = load_game(json.loads(json.dumps(save_game(session))))
    restored.register_listener(Interpreter(restored))
    return restored


def state(session: GameSession) -> dict:
    """Every state block of the session but its two logs, for checking that a command changed nothing."""
    blocks = session_state(session)
    blocks["run"].pop("command_log")
    blocks["run"].pop("event_log")
    return blocks


Step = Command | Callable[[GameSession], Command]
"""A command, or a function that builds one from the session, like a search by the session's second member."""


def compare_worlds(world_a: Adventure, world_b: Adventure, script: Sequence[Step], *, seed: int) -> None:
    """Play `script` on both worlds from the same seed, and assert that the players can't tell them apart.

    After every command, the player copies of the two results' events are equal, a play command's rejections are
    equal, and the two player views are equal, both live and after a save and a load. Halfway through, both sessions
    are replaced by their loaded copies, so the rest of the script runs on restored state.
    """
    a, b = start(world_a, seed), start(world_b, seed)
    assert player_view(a) == player_view(b)
    for index, step in enumerate(script):
        if index == len(script) // 2:
            a, b = round_trip(a), round_trip(b)
        command_a = step(a) if callable(step) else step
        command_b = step(b) if callable(step) else step
        result_a, result_b = a.execute(command_a), b.execute(command_b)
        label = f"step {index} {type(command_a).__name__}"
        if not isinstance(command_a, REFEREE_COMMANDS):
            assert result_a.accepted == result_b.accepted, label
            assert result_a.rejections == result_b.rejections, label
        assert player_events(result_a) == player_events(result_b), label
        assert player_view(a) == player_view(b), label
        assert player_view(round_trip(a)) == player_view(round_trip(b)), label


def seed_where_nothing_is_found(world: Adventure, script: Sequence[Step]) -> int:
    """The first seed on which no search of `script` finds anything in `world`, so the worlds may be compared."""
    for seed in range(200):
        session = start(world, seed)
        found = False
        for step in script:
            result = session.execute(step(session) if callable(step) else step)
            found = found or any(isinstance(event, SearchCompletedEvent) and event.found for event in result.events)
        if not found:
            return seed
    raise AssertionError("no seed on which every search fails")


def by_member(index: int, kind: str = "secret_doors") -> Callable[[GameSession], Command]:
    return lambda session: Search(character_id=member_ids(session)[index], kind=kind)


def thief(command_class, **fields) -> Callable[[GameSession], Command]:
    return lambda session: command_class(character_id=member_ids(session)[1], **fields)


def every_search() -> list[Step]:
    """Each member searches for each kind, then the first member tries a second secret-door search."""
    steps: list[Step] = [by_member(index, kind) for kind in ("room_traps", "construction") for index in range(4)]
    steps.extend(by_member(index) for index in range(4))
    steps.append(by_member(0))
    return steps


# ---------------------------------------------------------------------------------------------- #486 the model


class TestTheCacheField:
    def test_only_a_treasure_cache_can_be_hidden(self):
        with pytest.raises(ValueError, match="only a treasure_cache can be hidden"):
            FeatureSpec(id="statue", kind="custom", cell=(0, 0), hidden=True)
        with pytest.raises(ValueError, match="only a treasure_cache can be hidden"):
            FeatureSpec(id="wall", kind="construction_trick", cell=(0, 0), hidden=True)
        assert FeatureSpec(id="chest", kind="treasure_cache", cell=(0, 0)).hidden is False

    def test_a_document_with_a_hidden_custom_feature_is_refused_when_it_loads(self):
        document = json.loads(site(row_level(features=(flagstone(),))).model_dump_json())
        document["dungeons"][0]["levels"][0]["features"][0]["kind"] = "custom"
        with pytest.raises(ValueError, match="only a treasure_cache can be hidden"):
            Adventure.model_validate(document)


# ----------------------------------------------------------------------------------- #486 the players' side of it


def cache_world(**cache_fields) -> Adventure:
    return site(row_level(features=(flagstone(**cache_fields),)))


EMPTY_WORLD = site(row_level())


class TestAHiddenCacheShowsNothing:
    def cache_script(self) -> list[Step]:
        return [
            MoveParty(direction=EAST),
            TakeTreasure(feature_id="flagstone"),
            TakeTreasure(feature_id="feature:" + "0" * 64),
            thief(InspectTreasure, feature_id="flagstone"),
            thief(RemoveTreasureTrap, feature_id="flagstone"),
            *every_search(),
            TakeTreasure(feature_id="flagstone"),
            SetHiddenState(dungeon_id="site", level_number=1, feature_id="flagstone", found=False),
            MoveParty(direction=EAST),
            MoveParty(direction=WEST),
            thief(InspectTreasure, feature_id="flagstone"),
        ]

    def test_against_a_level_with_no_cache(self):
        """The players can't tell a hidden cache from none, through any feature command or search."""
        script = self.cache_script()
        compare_worlds(cache_world(), EMPTY_WORLD, script, seed=seed_where_nothing_is_found(cache_world(), script))

    def test_the_handle_the_referee_view_gives_is_refused_too(self):
        world = cache_world()
        session = start(world, 1)
        handle = session.view(Visibility.REFEREE).feature_handles["site:1:flagstone"]
        assert session.execute(MoveParty(direction=EAST)).accepted
        before = save_game(session)
        result = session.execute(TakeTreasure(feature_id=handle))
        assert [rejection.code for rejection in result.rejections] == ["exploration.feature.unknown"]
        assert save_game(session) == before

    def test_a_cache_bound_to_its_area_against_none(self):
        """A hidden cache with no cell is in every cell of its area, and shows nothing from any of them."""
        hall = lambda *features: AreaSpec(id="hall", name="Hall", cells=((1, 0), (2, 0)), features=features)  # noqa: E731
        hidden = site(row_level(areas=(hall(flagstone(cell=None)),)))
        plain = site(row_level(areas=(hall(),)))
        script = [MoveParty(direction=EAST), *every_search(), MoveParty(direction=EAST), *every_search()]
        compare_worlds(hidden, plain, script, seed=seed_where_nothing_is_found(hidden, script))

    def test_in_a_guarded_area_against_none(self):
        """Hidden wins over the guard of a keyed area's monsters the party has met, until the party finds the cache.

        The script meets the goblins first, so the guard is in force, and the unfound cache gets neither
        `exploration.feature.guarded` nor a place in `features_here`, either of which would say it exists.
        """
        goblins = KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=2),), aware=True)

        def world(*features):
            den = AreaSpec(id="den", name="Den", cells=((1, 0), (2, 0)), encounter=goblins, features=features)
            return site(row_level(areas=(den,)))

        script = [
            MoveParty(direction=EAST),
            EndEncounter(outcome="departed"),
            TakeTreasure(feature_id="flagstone"),
            *every_search(),
            TakeTreasure(feature_id="flagstone"),
        ]
        compare_worlds(
            world(flagstone()), world(), script, seed=seed_where_nothing_is_found(world(flagstone()), script)
        )

    def test_a_found_cache_shows_what_a_plain_cache_shows(self):
        """Once found, the players see the cache as they would see one that was never hidden."""
        script = [MoveParty(direction=EAST), *(by_member(index) for index in range(4))]
        for seed in range(200):
            hidden, plain = start(cache_world(), seed), start(cache_world(hidden=False), seed)
            found = False
            for step in script:
                result = hidden.execute(step(hidden) if callable(step) else step)
                plain.execute(step(plain) if callable(step) else step)
                found = any(isinstance(event, SearchCompletedEvent) and event.found for event in result.events)
                if found:
                    break
            if found:
                break
        else:
            raise AssertionError("no seed on which a member finds the cache")
        assert player_view(hidden) == player_view(plain)
        assert player_view(round_trip(hidden)) == player_view(round_trip(plain))
        for command in (thief(InspectTreasure, feature_id="flagstone"), TakeTreasure(feature_id="flagstone")):
            result_hidden = hidden.execute(command(hidden) if callable(command) else command)
            result_plain = plain.execute(command(plain) if callable(command) else command)
            assert player_events(result_hidden) == player_events(result_plain)
            assert player_view(hidden) == player_view(plain)


class TestSearchingForACache:
    def find(self, world: Adventure) -> tuple[GameSession, SearchCompletedEvent]:
        for seed in range(200):
            session = start(world, seed)
            assert session.execute(MoveParty(direction=EAST)).accepted
            event = search_until_found(session)
            if event is not None:
                return session, event
        raise AssertionError("no seed on which a member finds the cache")

    def test_a_secret_door_search_finds_it_and_then_it_is_an_ordinary_cache(self):
        session, event = self.find(cache_world())
        view = session.view(Visibility.PLAYER)
        (listed,) = view.explored[0].features
        assert event.code == "exploration.search.found"
        assert event.found == ("treasure_cache:flagstone",)
        assert [(find.kind, find.feature_id) for find in event.finds] == [("treasure_cache", listed.id)]
        assert event.feature_ids == ()
        assert view.features_here == (listed.id,)
        assert session.dungeon_state.found_caches == ["site:1:flagstone"]
        copy = player_copy(event)
        assert copy.found == () and "flagstone" not in format_message(copy)
        assert format_message(copy).endswith("finds: treasure_cache.")
        result = session.execute(TakeTreasure(feature_id=listed.id))
        assert result.accepted, result.rejections

    def test_a_find_survives_a_save_and_a_load(self):
        session, _ = self.find(cache_world())
        loaded = round_trip(session)
        assert loaded.dungeon_state.found_caches == ["site:1:flagstone"]
        assert player_view(loaded) == player_view(session)

    def test_one_roll_finds_a_cache_and_a_secret_door_on_the_same_cell(self):
        """As one roll finds every secret door on a cell's sides and one roll every construction trick there."""
        door = {edge_key((1, 0), SOUTH): Edge(kind=EdgeKind.DOOR, door=DoorSpec(kind="secret"))}
        level = LevelSpec(
            number=1,
            width=3,
            height=2,
            edges={**{edge_key((x, 0), EAST): Edge(kind=EdgeKind.OPEN) for x in range(2)}, **door},
            features=(flagstone(),),
            entrance=(0, 0),
            wandering=WanderingSpec(enabled=False),
        )
        session, event = self.find(site(level))
        assert event.found == ("secret_door:south", "treasure_cache:flagstone")
        assert [find.kind for find in event.finds] == ["secret_door", "treasure_cache"]

    def test_a_cache_search_spends_the_secret_door_attempt(self):
        session = start(cache_world(), 1)
        assert session.execute(MoveParty(direction=EAST)).accepted
        first = member_ids(session)[0]
        assert session.execute(Search(character_id=first, kind="secret_doors")).accepted
        result = session.execute(Search(character_id=first, kind="secret_doors"))
        assert [rejection.code for rejection in result.rejections] == ["exploration.search.already_tried"]

    def test_a_found_cache_in_a_guarded_area_is_guarded(self):
        goblins = KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=2),), aware=True)
        den = AreaSpec(id="den", name="Den", cells=((1, 0), (2, 0)), encounter=goblins, features=(flagstone(),))
        world = site(row_level(areas=(den,)))
        for seed in range(200):
            session = start(world, seed)
            assert session.execute(MoveParty(direction=EAST)).accepted
            assert session.execute(EndEncounter(outcome="departed")).accepted
            if search_until_found(session) is not None:
                break
        else:
            raise AssertionError("no seed on which a member finds the cache")
        view = session.view(Visibility.PLAYER)
        assert [feature.kind for feature in view.explored[0].features] == ["treasure_cache"]
        # The party has met the goblins, so once found the cache is guarded like any other cache in their den.
        cache = view.explored[0].features[0]
        assert view.features_here == (cache.id,) and cache.guarded
        result = session.execute(TakeTreasure(feature_id=cache.id))
        assert [rejection.code for rejection in result.rejections] == ["exploration.feature.guarded"]


# ---------------------------------------------------------------------------------------------- the referee side


class TestSetHiddenStateOnACache:
    def test_found_shows_the_cache_and_hidden_again_gives_the_searches_back(self):
        session = start(cache_world(), 1)
        assert session.execute(MoveParty(direction=EAST)).accepted
        first = member_ids(session)[0]
        assert session.execute(Search(character_id=first, kind="secret_doors")).accepted
        if session.dungeon_state.found_caches:
            raise AssertionError("precondition: the first search finds nothing")
        reveal = SetHiddenState(dungeon_id="site", level_number=1, feature_id="flagstone", found=True)
        result = session.execute(reveal)
        assert result.accepted
        assert [(event.ref, event.kind, event.found, event.visibility) for event in result.events] == [
            ("site:1:flagstone", "treasure_cache", True, Visibility.REFEREE)
        ]
        assert len(session.view(Visibility.PLAYER).features_here) == 1
        assert session.view(Visibility.PLAYER).search_rejections[first]["secret_doors"]
        assert session.execute(reveal).events == ()
        hide = SetHiddenState(dungeon_id="site", level_number=1, feature_id="flagstone", found=False)
        result = session.execute(hide)
        assert [event.found for event in result.events] == [False]
        view = session.view(Visibility.PLAYER)
        assert view.features_here == () and view.explored[0].features == ()
        assert view.search_rejections[first]["secret_doors"] == ()
        assert session.execute(hide).events == ()

    def test_hiding_a_cache_the_party_never_found_gives_nothing_back(self):
        session = start(cache_world(), 1)
        assert session.execute(MoveParty(direction=EAST)).accepted
        first = member_ids(session)[0]
        assert session.execute(Search(character_id=first, kind="secret_doors")).accepted
        if session.dungeon_state.found_caches:
            raise AssertionError("precondition: the first search finds nothing")
        before = state(session)
        result = session.execute(SetHiddenState(dungeon_id="site", level_number=1, feature_id="flagstone", found=False))
        assert result.accepted and result.events == ()
        assert state(session) == before

    @pytest.mark.parametrize(
        ("fields", "code"),
        [
            (dict(dungeon_id="nowhere", level_number=1, feature_id="flagstone"), "session.command.unknown_location"),
            (dict(dungeon_id="site", level_number=3, feature_id="flagstone"), "session.command.unknown_location"),
            (dict(dungeon_id="site", level_number=1, feature_id="chest"), "session.command.unknown_feature"),
            (dict(dungeon_id="site", level_number=1, feature_id="urn"), "session.command.not_hidden"),
            (dict(dungeon_id="site", level_number=1, x=0, y=0), "session.command.no_transition"),
            (dict(dungeon_id="site", level_number=1, x=2, y=0), "session.command.not_hidden"),
            (dict(dungeon_id="site", level_number=1, x=2, y=0, side="east"), "session.command.no_transition"),
            (dict(dungeon_id="site", level_number=1, x=9, y=9), "session.command.no_transition"),
        ],
    )
    def test_a_refusal_changes_nothing(self, fields, code):
        urn = FeatureSpec(id="urn", kind="treasure_cache", cell=(2, 0))
        world = site(
            row_level(features=(flagstone(), urn), transitions=(stairs((2, 0), 2, (0, 0)),)), row_level(2, width=1)
        )
        session = start(world, 1)
        before = save_game(session)
        result = session.execute(SetHiddenState(found=True, **fields))
        assert [rejection.code for rejection in result.rejections] == [code]
        assert save_game(session) == before

    @pytest.mark.parametrize(
        "fields",
        [dict(), dict(x=1), dict(feature_id="flagstone", x=1, y=0), dict(feature_id="flagstone", side="east")],
    )
    def test_the_command_names_a_cache_or_a_cell(self, fields):
        with pytest.raises(ValueError, match="name a cache"):
            SetHiddenState(dungeon_id="site", level_number=1, found=True, **fields)

    def test_a_trigger_reveals_the_cache(self):
        """A gnome shows the party the loose flagstone: a flag, and a trigger with the command as its consequence."""
        trigger = TriggerSpec(
            id="gnome",
            when=FlagSetPattern(key="gnome_helped"),
            consequences=(SetHiddenState(dungeon_id="site", level_number=1, feature_id="flagstone", found=True),),
        )
        session = start(site(row_level(features=(flagstone(),)), triggers=(trigger,)), 1)
        assert session.execute(MoveParty(direction=EAST)).accepted
        assert session.view(Visibility.PLAYER).features_here == ()
        assert session.execute(SetFlag(key="gnome_helped", value=True)).accepted
        assert len(session.view(Visibility.PLAYER).features_here) == 1

    @pytest.mark.parametrize(
        ("consequence", "line"),
        [
            (dict(feature_id="chest"), "references unknown feature 'chest'"),
            (dict(feature_id="urn"), "names feature 'urn', which isn't hidden"),
            (dict(x=0, y=0), "names no transition at (0, 0)"),
            (dict(x=2, y=0), "names the transition at (2, 0), which isn't hidden"),
            (dict(x=2, y=0, side="east"), "names no transition at (2, 0) east"),
        ],
    )
    def test_an_authored_consequence_that_names_nothing_hidden_is_refused(self, consequence, line):
        urn = FeatureSpec(id="urn", kind="treasure_cache", cell=(2, 0))
        trigger = TriggerSpec(
            id="t",
            when=FlagSetPattern(key="k"),
            consequences=(SetHiddenState(dungeon_id="site", level_number=1, found=True, **consequence),),
        )
        with pytest.raises(ContentValidationError, match=line.replace("(", r"\(").replace(")", r"\)")):
            site(
                row_level(features=(flagstone(), urn), transitions=(stairs((2, 0), 2, (0, 0)),)),
                row_level(2, width=1),
                triggers=(trigger,),
            )


# --------------------------------------------------------------------------------------------- #547 transitions


def two_levels(*, down: TransitionSpec | None = None, up: TransitionSpec | None = None, width: int = 3, **fields):
    return site(
        row_level(width=width, transitions=() if down is None else (down,), **fields),
        row_level(2, width=1, transitions=() if up is None else (up,)),
    )


class TestTheTransitionField:
    def test_a_trap_transition_is_never_hidden(self):
        with pytest.raises(ValueError, match="never hidden"):
            TrapEffect(transition=stairs((0, 0), 2, (0, 0), kind="chute", hidden=True))

    def test_a_hidden_stairs_shares_its_cell_with_no_other_stairs(self):
        with pytest.raises(ContentValidationError, match=r"hidden transition at \(2, 0\) shares its cell"):
            site(
                row_level(transitions=(stairs((2, 0), 2, (0, 0), hidden=True), stairs((2, 0), 2, (0, 0)))),
                row_level(2, width=1),
            )

    def test_a_save_whose_adventure_shares_a_hidden_stairs_cell_is_refused_when_it_loads(self):
        session = start(two_levels(down=stairs((2, 0), 2, (0, 0))), 1)
        document = json.loads(json.dumps(save_game(session)))
        transitions = document["payload"]["adventure"]["dungeons"][0]["levels"][0]["transitions"]
        transitions.append({**transitions[0], "kind": "trapdoor", "hidden": True})
        with pytest.raises(ContentValidationError, match=r"hidden transition at \(2, 0\) shares its cell"):
            load_game(document)

    def test_a_session_on_such_an_adventure_is_refused_when_it_starts(self):
        level = row_level(transitions=(stairs((2, 0), 2, (0, 0), hidden=True), stairs((2, 0), 2, (0, 0))))
        adventure = Adventure(
            name="Hidden things",
            town=TownSpec(name="Startingdale", travel_turns={"site": 1}),
            dungeons=(DungeonSpec(id="site", name="The Site", levels=(level, row_level(2, width=1))),),
        )
        with pytest.raises(ContentValidationError, match=r"hidden transition at \(2, 0\) shares its cell"):
            GameSession.new(build_party(), adventure, seed=1)

    def test_a_hidden_passage_and_stairs_may_share_a_cell(self):
        passage = TransitionSpec(
            kind="passage", position=(2, 0), side=EAST, to_dungeon_id="site", to_level_number=2,
            to_position=(0, 0), to_facing=EAST, hidden=True,
        )  # fmt: skip
        site(row_level(width=4, open_to=2, transitions=(passage, stairs((2, 0), 2, (0, 0)))), row_level(2, width=1))


GATE = GateSpec(
    condition=FlagEqualsCondition(key="statue_turned", value=True),
    narrative=NarrativeBlock(refusal="The floor is solid here."),
)


class TestAHiddenTransitionShowsNothing:
    def stairs_script(self) -> list[Step]:
        return [
            MoveParty(direction=EAST),
            MoveParty(direction=EAST),
            UseStairs(),
            MoveParty(direction=EAST),
            *every_search(),
            UseStairs(),
            SetHiddenState(dungeon_id="site", level_number=1, x=2, y=0, found=False),
            UseStairs(),
            MoveParty(direction=WEST),
            MoveParty(direction=EAST),
        ]

    @pytest.mark.parametrize("gate", [None, GATE], ids=["open", "gated"])
    @pytest.mark.parametrize("kind", ["stairs_down", "trapdoor", "chute"])
    def test_stairs_against_none(self, kind, gate):
        hidden = two_levels(down=stairs((2, 0), 2, (0, 0), kind=kind, hidden=True, requires=gate))
        script = self.stairs_script()
        compare_worlds(hidden, two_levels(), script, seed=seed_where_nothing_is_found(hidden, script))

    def test_a_passage_against_a_wall(self):
        passage = TransitionSpec(
            kind="passage", position=(2, 0), side=EAST, to_dungeon_id="site", to_level_number=2,
            to_position=(0, 0), to_facing=EAST, hidden=True,
        )  # fmt: skip
        hidden = two_levels(down=passage, width=4, open_to=2)
        plain = two_levels(width=4, open_to=2)
        script = self.stairs_script()
        compare_worlds(hidden, plain, script, seed=seed_where_nothing_is_found(hidden, script))

    def test_a_hidden_trapdoor_on_the_entrance_against_none(self):
        hidden = two_levels(down=stairs((0, 0), 2, (0, 0), kind="trapdoor", hidden=True))
        script: list[Step] = [UseStairs(), *every_search(), UseStairs()]
        compare_worlds(hidden, two_levels(), script, seed=seed_where_nothing_is_found(hidden, script))

    def test_a_slide_that_lands_on_a_hidden_trapdoor_against_none(self):
        """A trap's slide puts the party on the cell, which isn't using the trapdoor, so it stays hidden."""
        slide = TrapSpec(
            kind="room", trigger="enter", effect=TrapEffect(transition=stairs((1, 0), 2, (0, 0), kind="chute"))
        )
        pit = AreaSpec(id="pit", name="Pit", cells=((1, 0),), trap=slide)

        def world(*below):
            return site(row_level(areas=(pit,)), row_level(2, width=1, transitions=below))

        hidden = world(stairs((0, 0), 1, (2, 0), kind="trapdoor", hidden=True))
        script: list[Step] = [MoveParty(direction=EAST), UseStairs(), *every_search(), UseStairs()]
        for seed in range(200):
            session = start(hidden, seed)
            session.execute(MoveParty(direction=EAST))
            if session.dungeon_state.location.level_number == 2:
                break
        else:
            raise AssertionError("no seed on which the slide springs")
        compare_worlds(hidden, world(), script[:2], seed=seed)

    def test_a_placement_on_a_hidden_far_end_against_none(self):
        """A referee who places the party on the far end doesn't find it for them."""
        hidden = two_levels(down=stairs((2, 0), 2, (0, 0)), up=stairs((0, 0), 1, (2, 0), kind="stairs_up", hidden=True))
        plain = two_levels(down=stairs((2, 0), 2, (0, 0)))
        script: list[Step] = [place(0, level=2), UseStairs(), *every_search(), UseStairs()]
        compare_worlds(hidden, plain, script, seed=seed_where_nothing_is_found(hidden, script))


class TestFindingATransition:
    def find(self, world: Adventure, steps: int = 2) -> tuple[GameSession, SearchCompletedEvent]:
        for seed in range(200):
            session = start(world, seed)
            for _ in range(steps):
                assert session.execute(MoveParty(direction=EAST)).accepted
            event = search_until_found(session)
            if event is not None:
                return session, event
        raise AssertionError("no seed on which a member finds the transition")

    def test_a_search_finds_hidden_stairs_and_the_party_takes_them(self):
        session, event = self.find(two_levels(down=stairs((2, 0), 2, (0, 0), kind="trapdoor", hidden=True)))
        assert event.found == ("transition:trapdoor",)
        assert [(find.kind, find.transition_kind, find.direction) for find in event.finds] == [
            ("transition", "trapdoor", None)
        ]
        assert format_message(player_copy(event)).endswith("finds: trapdoor.")
        assert session.dungeon_state.found_transitions == ["cell:site:1:2,0"]
        (shown,) = session.view(Visibility.PLAYER).explored[0].transitions
        assert (shown.position, shown.kind) == ((2, 0), "trapdoor")
        result = session.execute(UseStairs())
        assert result.accepted
        assert session.dungeon_state.location.level_number == 2

    def test_a_found_gated_transition_keeps_its_gate(self):
        session, _ = self.find(two_levels(down=stairs((2, 0), 2, (0, 0), hidden=True, requires=GATE)))
        result = session.execute(UseStairs())
        assert [(rejection.code, rejection.params) for rejection in result.rejections] == [
            ("exploration.transition.gate_refused", {"refusal": "The floor is solid here."})
        ]

    def test_a_search_finds_a_hidden_passage_and_its_side_opens(self):
        passage = TransitionSpec(
            kind="passage", position=(2, 0), side=EAST, to_dungeon_id="site", to_level_number=2,
            to_position=(0, 0), to_facing=EAST, hidden=True,
        )  # fmt: skip
        world = two_levels(down=passage, width=4, open_to=2)
        session = start(world, 1)
        for _ in range(2):
            assert session.execute(MoveParty(direction=EAST)).accepted
        level = session.view(Visibility.PLAYER).explored[0]
        assert level.edges[edge_key((2, 0), EAST)].kind == "wall" and level.transitions == ()
        session, event = self.find(world)
        assert event.found == ("transition:passage:east",)
        assert [(find.transition_kind, find.direction) for find in event.finds] == [("passage", "east")]
        assert session.dungeon_state.found_transitions == ["cell:site:1:2,0:east"]
        level = session.view(Visibility.PLAYER).explored[0]
        assert level.edges[edge_key((2, 0), EAST)].kind == "open"
        assert session.execute(MoveParty(direction=EAST)).accepted
        assert session.dungeon_state.location.level_number == 2

    def test_a_trigger_reveals_the_stairs_when_the_statue_turns(self):
        trigger = TriggerSpec(
            id="statue",
            when=FlagSetPattern(key="statue_turned"),
            consequences=(SetHiddenState(dungeon_id="site", level_number=1, x=2, y=0, found=True),),
        )
        world = site(
            row_level(transitions=(stairs((2, 0), 2, (0, 0), hidden=True),)), row_level(2, width=1), triggers=(trigger,)
        )
        session = start(world, 1)
        for _ in range(2):
            assert session.execute(MoveParty(direction=EAST)).accepted
        assert [rejection.code for rejection in session.execute(UseStairs()).rejections] == ["exploration.stairs.none"]
        assert session.execute(SetFlag(key="statue_turned", value=True)).accepted
        assert len(session.view(Visibility.PLAYER).explored[0].transitions) == 1
        assert session.execute(UseStairs()).accepted

    def test_hiding_found_stairs_again_gives_the_searches_back(self):
        world = two_levels(down=stairs((2, 0), 2, (0, 0), hidden=True))
        session = start(world, 1)
        for _ in range(2):
            assert session.execute(MoveParty(direction=EAST)).accepted
        first = member_ids(session)[0]
        assert session.execute(Search(character_id=first, kind="secret_doors")).accepted
        assert session.execute(SetHiddenState(dungeon_id="site", level_number=1, x=2, y=0, found=True)).accepted
        assert session.view(Visibility.PLAYER).search_rejections[first]["secret_doors"]
        result = session.execute(SetHiddenState(dungeon_id="site", level_number=1, x=2, y=0, found=False))
        assert [(event.ref, event.kind, event.found) for event in result.events] == [
            ("cell:site:1:2,0", "transition", False)
        ]
        view = session.view(Visibility.PLAYER)
        assert view.explored[0].transitions == ()
        assert view.search_rejections[first]["secret_doors"] == ()


class TestArrivingByTheFarEnd:
    def test_a_party_that_comes_up_a_hidden_way_finds_its_top(self):
        """The bottom of the stairs is plain and the top is hidden: climbing them finds the top."""
        world = site(
            row_level(transitions=(stairs((2, 0), 2, (0, 0), kind="trapdoor", hidden=True),)),
            row_level(2, width=1, transitions=(stairs((0, 0), 1, (2, 0), kind="stairs_up"),)),
        )
        session = start(world, 1)
        assert session.execute(place(0, level=2)).accepted
        assert session.execute(UseStairs()).accepted
        assert session.dungeon_state.found_transitions == ["cell:site:1:2,0"]
        (shown,) = session.view(Visibility.PLAYER).explored[0].transitions
        assert shown.kind == "trapdoor"

    def test_a_hidden_bottom_shows_what_a_plain_bottom_shows_on_arrival(self):
        """Going down by plain stairs to a hidden way back up: the players see the way back, as if it weren't hidden."""
        hidden = two_levels(down=stairs((2, 0), 2, (0, 0)), up=stairs((0, 0), 1, (2, 0), kind="stairs_up", hidden=True))
        plain = two_levels(down=stairs((2, 0), 2, (0, 0)), up=stairs((0, 0), 1, (2, 0), kind="stairs_up"))
        script: list[Step] = [MoveParty(direction=EAST), MoveParty(direction=EAST), UseStairs(), UseStairs()]
        compare_worlds(hidden, plain, script, seed=1)

    def test_a_hidden_transition_on_the_arrival_cell_that_leads_elsewhere_stays_hidden(self):
        world = site(
            row_level(transitions=(stairs((2, 0), 2, (0, 0)),)),
            row_level(2, width=2, transitions=(stairs((0, 0), 1, (1, 0), kind="stairs_up", hidden=True),)),
        )
        session = start(world, 1)
        assert session.execute(place(2)).accepted
        assert session.execute(UseStairs()).accepted
        assert session.dungeon_state.found_transitions == []
        assert [rejection.code for rejection in session.execute(UseStairs()).rejections] == ["exploration.stairs.none"]


# ------------------------------------------------------------------------------------------------- old saves


def test_a_2_16_0_save_loads_with_nothing_found():
    session = load_game(json.loads(OLD_SAVE.read_text()))
    assert session.dungeon_state.found_caches == []
    assert session.dungeon_state.found_transitions == []
    view = session.view(Visibility.PLAYER)
    assert len(view.features_here) == 1
    assert [transition.kind for transition in view.explored[0].transitions] == ["stairs_down", "passage"]

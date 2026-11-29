"""The party's own formation width: `SetPartyColumns` and `Party.columns` (#496).

In an open room the party stood as many abreast as the room allowed, so a first-level party of six stood in one rank
and lost its weak members in the first round. The SRD makes the formation the players' choice: "players may decide to
move in a two-column formation, with well-armoured characters in front, weaker characters in the middle, and a rear
guard." A party that sets `columns` stands at most that many abreast. The monsters' front rank and an area's footprint
keep the space's width.

The battles are built by command from the positions fixtures' walk-through party, in a room three cells square, which
gives a formation six wide.
"""

import json
from pathlib import Path

import pytest

from osrlib.core.effects import ActiveCondition, Condition
from osrlib.core.events import AttackRolledEvent, SavingThrowRolledEvent, Visibility
from osrlib.core.validation import Rejection
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    EndEncounter,
    EngageBattle,
    MoveParty,
    RemoveMember,
    ReorderParty,
    SessionMode,
    SetPartyColumns,
    SpawnMonsters,
    TravelToTown,
)
from osrlib.crawl.dungeon import AreaSpec, Direction, DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.events import BattleStartedEvent, PartyColumnsSetEvent, PartyRanksChangedEvent, parse_any_event
from osrlib.crawl.party import Party
from osrlib.crawl.views import EncounterView, PlayerView
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game
from positions_fixtures import (
    SEEDS,
    WALK,
    _opened,
    close,
    corridor,
    declare,
    group_id,
    hold_monsters,
    monster_attacks,
    named,
    play,
    round_,
    session,
    state_without_logs,
)
from test_battle_ranks import Board, as_board, as_view, built_from, withdraw

SAVE_2_16_0 = Path(__file__).parent / "saves" / "party_columns_save_2.16.0.json"
"""Two fighters exploring a one-cell level, saved by osrlib 2.16.0, which had no `Party.columns`."""


def room() -> Adventure:
    """One level: a room three cells square, so the space is six wide."""
    edges = {}
    for x in range(3):
        for y in range(3):
            if x > 0:
                edges[f"{x},{y}:west"] = Edge(kind=EdgeKind.OPEN)
            if y > 0:
                edges[f"{x},{y}:north"] = Edge(kind=EdgeKind.OPEN)
    cells = tuple((x, y) for x in range(3) for y in range(3))
    level = LevelSpec(
        number=1, width=3, height=3, entrance=(1, 1), edges=edges, areas=(AreaSpec(id="r", name="R", cells=cells),)
    )
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    return Adventure(name="A", town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}), dungeons=(crypt,))


def fight(columns: int | None, *, count: int = 6, distance: int = 10, engage: bool = True, **session_args):
    """A battle in the room against goblins, with the party's `columns` set by command before the spawn.

    It takes the first seed that opens the battle with neither side surprised, as `positions_fixtures.battle` does.
    """
    for seed in SEEDS:
        game = session(seed, adventure=session_args.pop("adventure", room()), **session_args)
        assert game.execute(SetPartyColumns(columns=columns)).accepted
        spawn = SpawnMonsters(template_id="goblin", count_fixed=count, distance_feet=distance)
        if _opened(game, game.execute(spawn), surprised=False, engage=engage):
            return game
    raise AssertionError("precondition: no seed opened the battle")


def encounter(game) -> EncounterView:
    view = game.view(Visibility.PLAYER).encounter
    assert view is not None
    return view


def player(game) -> PlayerView:
    return game.view(Visibility.PLAYER)


def ids(game, *names: str) -> tuple[str, ...]:
    return tuple(named(game, name) for name in names)


NAMES = tuple(name for name, _ in WALK)


class TestTheLineThePartyChooses:
    def test_without_columns_an_open_room_puts_every_member_in_front(self):
        game = fight(None)

        view = encounter(game)

        assert view.formation_width == 6
        assert view.ranks == (ids(game, *NAMES),)

    def test_two_columns_keep_two_abreast_in_the_open_room(self):
        game = fight(2)
        hild, osric, nim, aelin, wren, tam = ids(game, *NAMES)

        view = encounter(game)

        assert view.formation_width == 6, "the space's width doesn't change"
        assert view.ranks == ((hild, osric), (nim, aelin), (wren, tam))
        assert view.front_rank == (hild, osric)
        assert player(game).rank_width == 2

    def test_the_space_still_caps_a_wider_choice(self):
        """Four columns in a 10' corridor give two abreast, because the corridor fits only two."""
        game = fight(4, adventure=corridor())
        hild, osric, nim, aelin, wren, tam = ids(game, *NAMES)

        assert encounter(game).ranks == ((hild, osric), (nim, aelin), (wren, tam))
        assert player(game).rank_width == 2

    def test_the_encounter_before_the_battle_shows_the_same_ranks(self):
        game = fight(3, engage=False)
        hild, osric, nim, aelin, wren, tam = ids(game, *NAMES)

        view = encounter(game)

        assert not view.in_battle
        assert view.ranks == ((hild, osric, nim), (aelin, wren, tam))

    def test_a_member_in_the_second_rank_can_shoot(self):
        game = fight(2, distance=30)
        hold_monsters(game)
        aelin = named(game, "Aelin")
        assert aelin not in encounter(game).front_rank, "precondition: Aelin stands in the second rank"

        events = play(game, declare(aelin, "attack", target_group_id=group_id(game)))

        assert any(isinstance(event, AttackRolledEvent) and event.attacker_id == aelin for event in events), (
            "Aelin, in the second rank, shoots"
        )

    def test_a_second_rank_member_within_reach_cant_strike(self):
        game = fight(2, distance=5)
        nim = named(game, "Nim")

        result = round_(game, declare(nim, "attack", target_group_id=group_id(game), weapon_id="dagger"))

        assert not result.accepted
        assert [rejection.code for rejection in result.rejections] == ["battle.declaration.not_in_front_rank"]

    def test_every_goblin_in_the_room_can_reach_the_two_in_front(self):
        """The monsters' front rank keeps the room's width: six goblins in front, and they reach only Hild and Osric."""
        game = fight(2, distance=5)
        hild, osric = ids(game, "Hild", "Osric")
        attackers: set[str] = set()
        for _ in range(6):
            attacks = monster_attacks(game, play(game))
            assert {attack.defender_id for attack in attacks} <= {hild, osric}
            attackers |= {attack.attacker_id for attack in attacks}
        assert len(attackers) > 2, "more goblins attack than the two members in front"

    def test_an_area_on_the_monsters_keeps_the_rooms_width(self):
        """A *fire ball* spans 40', four ranks of the room's six: it catches all twelve goblins, as it does with the
        party standing six abreast. With the party's two columns as its width it would catch eight."""
        game = fight(2, count=12, distance=60, spells={"Wren": ("fire_ball",)}, levels={"Wren": 5})
        hold_monsters(game)
        wren = named(game, "Wren")
        assert game.encounter is not None
        group = game.encounter.groups[0]

        events = play(game, declare(wren, "cast", spell_id="fire_ball", spell_mode="damage", target_group_id=group.id))

        saved = {event.target_id for event in events if isinstance(event, SavingThrowRolledEvent)}
        assert saved == set(group.monster_ids)


def opening_ranks(events) -> PartyRanksChangedEvent:
    """The ranks event that follows the battle's start, which states the opening ranks."""
    start = next(index for index, event in enumerate(events) if isinstance(event, BattleStartedEvent))
    stated = events[start + 1]
    assert isinstance(stated, PartyRanksChangedEvent), "the ranks follow the battle's start"
    return stated


class TestTheCommand:
    def test_it_sets_the_party_and_states_the_setting(self):
        game = session(0, adventure=room())

        result = game.execute(SetPartyColumns(columns=2))

        assert result.accepted
        assert list(result.events) == [PartyColumnsSetEvent(columns=2)]
        assert game.party.columns == 2
        assert player(game).party_columns == 2
        assert player(game).rank_width == 2

    def test_none_stands_as_wide_as_the_space_again(self):
        game = session(0, adventure=room())
        assert game.execute(SetPartyColumns(columns=2)).accepted

        assert game.execute(SetPartyColumns(columns=None)).accepted

        assert game.party.columns is None
        assert player(game).rank_width is None, "outside an encounter the view states only the setting"

    def test_it_works_in_town(self):
        game = session(0, adventure=room())
        assert game.execute(TravelToTown()).accepted

        assert game.execute(SetPartyColumns(columns=3)).accepted

        view = player(game)
        assert view.mode == "town"
        assert view.party_columns == 3 and view.rank_width == 3

    @pytest.mark.parametrize("columns", [0, -1, 7, 40])
    def test_a_number_play_cant_use_is_refused_and_costs_nothing(self, columns):
        game = session(0, adventure=room())
        before = json.dumps(save_game(game))

        result = game.execute(SetPartyColumns(columns=columns))

        assert not result.accepted and result.events == ()
        assert list(result.rejections) == [
            Rejection(code="exploration.party.bad_columns", params={"columns": columns, "max_columns": 6})
        ]
        assert json.dumps(save_game(game)) == before

    @pytest.mark.parametrize("engage", [False, True], ids=["encounter", "battle"])
    def test_it_is_refused_once_an_encounter_has_begun(self, engage):
        game = fight(2, engage=engage)
        before = state_without_logs(game)

        result = game.execute(SetPartyColumns(columns=3))

        mode = "battle" if engage else "encounter"
        assert list(result.rejections) == [
            Rejection(code="session.command.wrong_mode", params={"command": "set_party_columns", "mode": mode})
        ]
        assert state_without_logs(game) == before

    def test_the_rejection_map_matches_the_command(self):
        exploring = session(0, adventure=room())
        offers = player(exploring).party_columns_rejections
        assert list(offers) == ["none", "1", "2", "3", "4", "5", "6"]
        assert all(value == () for value in offers.values())

        fighting = fight(2)
        offers = player(fighting).party_columns_rejections
        for key, value in offers.items():
            columns = None if key == "none" else int(key)
            assert value == fighting.execute(SetPartyColumns(columns=columns)).rejections
            assert value and value[0].code == "session.command.wrong_mode"

    def test_the_setting_lasts_through_a_reorder(self):
        game = session(0, adventure=room())
        assert game.execute(SetPartyColumns(columns=2)).accepted
        order = tuple(reversed([named(game, name) for name in NAMES]))

        assert game.execute(ReorderParty(order=order)).accepted

        assert game.party.columns == 2
        assert [[member.id for member in rank] for rank in game.party.ranks(6)] == [
            list(order[:2]),
            list(order[2:4]),
            list(order[4:]),
        ]

    def test_the_event_parses_and_has_a_message(self):
        for columns, line in (
            (2, "The party now stands at most 2 abreast."),
            (None, "The party now stands as many abreast as the space allows."),
        ):
            event = PartyColumnsSetEvent(columns=columns)
            assert parse_any_event(event.model_dump(mode="json")) == event
            assert event.visibility is Visibility.PLAYER
            assert format_message(event) == line


class TestSaves:
    def test_a_save_from_2_16_0_loads_with_the_setting_unset(self):
        game = load_game(json.loads(SAVE_2_16_0.read_text()))

        assert game.party.columns is None
        view = player(game)
        assert view.party_columns is None and view.rank_width is None

    def test_the_setting_survives_a_save_and_a_replay(self):
        game = session(0, adventure=room())
        assert game.execute(SetPartyColumns(columns=2)).accepted

        loaded = load_game(save_game(game))

        assert loaded.party.columns == 2

    def test_a_party_rejects_a_setting_below_one(self):
        with pytest.raises(ValueError):
            Party(members=session(0).party.members, columns=0)

    def test_a_player_view_from_2_16_0_validates_with_the_fields_unset(self):
        document = player(session(0, adventure=room())).model_dump(mode="json")
        for field in ("party_columns", "party_columns_rejections", "rank_width"):
            document.pop(field)

        view = PlayerView.model_validate(document)

        assert view.party_columns is None and view.party_columns_rejections == {} and view.rank_width is None


class TestPlayback:
    """A board built from the events equals the view when the party has chosen its columns."""

    def test_a_battle_opened_with_columns_set_is_drawn_from_its_events(self):
        for seed in SEEDS:
            game = session(seed, adventure=room())
            assert game.execute(SetPartyColumns(columns=2)).accepted
            result = game.execute(SpawnMonsters(template_id="goblin", count_fixed=4, distance_feet=20))
            events = list(result.events)
            if game.mode is SessionMode.ENCOUNTER:
                events.extend(game.execute(EngageBattle()).events)
            if game.mode is SessionMode.BATTLE:
                break
        else:
            raise AssertionError("precondition: a battle opened")
        assert len(opening_ranks(events).ranks[0]) == 2, "the opening ranks are two wide"

        assert as_board(built_from(events)) == as_view(encounter(game))

    def test_a_round_with_moves_is_played_back(self):
        game = fight(2, distance=30)
        hold_monsters(game)
        hild, osric, nim, aelin, wren, tam = ids(game, *NAMES)
        board = Board(encounter(game))

        events = play(game, close(game, nim), withdraw(hild, replacement_id=wren))
        for event in events:
            board.apply(event)

        view = encounter(game)
        assert view.ranks == ((nim,), (wren, osric), (aelin, tam), (hild,))
        assert as_board(board) == as_view(view)

    def test_a_change_between_battles_sets_the_next_battles_ranks(self):
        game = fight(2)
        assert encounter(game).ranks[0] == ids(game, "Hild", "Osric")
        assert game.execute(EndEncounter(outcome="parley")).accepted
        assert game.mode is SessionMode.EXPLORING

        assert game.execute(SetPartyColumns(columns=3)).accepted
        result = game.execute(SpawnMonsters(template_id="goblin", count_fixed=3, distance_feet=20))
        events = list(result.events)
        if game.mode is SessionMode.ENCOUNTER:
            events.extend(game.execute(EngageBattle()).events)

        assert game.mode is SessionMode.BATTLE, "precondition: the second battle opened"
        hild, osric, nim, aelin, wren, tam = ids(game, *NAMES)
        assert opening_ranks(events).ranks == ((hild, osric, nim), (aelin, wren, tam)), (
            "the opening ranks are three wide"
        )
        assert as_board(built_from(events)) == as_view(encounter(game))


def corridor_then_room(width: int, height: int, *, cut: tuple[int, int] | None = None) -> Adventure:
    """A one-cell corridor three cells long running west from the corner of a room, every inner edge open.

    The party enters at the corridor's west end. With `cut`, that cell of the room is keyed as an area of its own.
    """
    corridor_length = 3
    edges = {f"{x + 1},0:west": Edge(kind=EdgeKind.OPEN) for x in range(corridor_length)}
    for x in range(width):
        for y in range(height):
            if x > 0:
                edges[f"{x + corridor_length},{y}:west"] = Edge(kind=EdgeKind.OPEN)
            if y > 0:
                edges[f"{x + corridor_length},{y}:north"] = Edge(kind=EdgeKind.OPEN)
    cells = [(x + corridor_length, y) for x in range(width) for y in range(height)]
    areas = [AreaSpec(id="hall", name="Hall", cells=tuple(cell for cell in cells if cell != cut))]
    if cut is not None:
        areas.append(AreaSpec(id="pit", name="Pit", cells=(cut,)))
    level = LevelSpec(
        number=1, width=width + corridor_length, height=height, entrance=(0, 0), edges=edges, areas=tuple(areas)
    )
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    return Adventure(name="A", town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}), dungeons=(crypt,))


class TestTheExploringViewShowsNoUnseenSpace:
    """While exploring, `rank_width` is the setting, so it never tells the players about cells they haven't seen."""

    @pytest.mark.parametrize("columns", [None, 2])
    def test_the_view_is_the_same_whatever_the_unexplored_room(self, columns):
        rooms = {
            "a 6x6 hall": corridor_then_room(6, 6),
            "a 2x2 room": corridor_then_room(2, 2),
            "a 5x5 room": corridor_then_room(5, 5),
            "a 5x5 room with a cell keyed apart": corridor_then_room(5, 5, cut=(5, 2)),
        }
        widths = {}
        for label, adventure in rooms.items():
            game = session(1, adventure=adventure)
            assert game.execute(SetPartyColumns(columns=columns)).accepted
            widths[(label, "corridor")] = player(game).rank_width
            for _ in range(3):
                assert game.execute(MoveParty(direction=Direction.EAST)).accepted
            assert game.mode is SessionMode.EXPLORING, "precondition: nothing waits in the room"
            widths[(label, "room's corner")] = player(game).rank_width

        assert set(widths.values()) == {columns}


class TestRanksWithNoWidth:
    def test_none_puts_every_living_member_in_one_rank(self):
        party = Party(members=session(0).party.members)

        assert [[member.name for member in rank] for rank in party.ranks(None)] == [list(NAMES)]

    def test_none_is_capped_by_the_columns(self):
        game = session(0, adventure=room())
        assert game.execute(SetPartyColumns(columns=4)).accepted

        assert [[member.name for member in rank] for rank in game.party.ranks(None)] == [
            list(NAMES[:4]),
            list(NAMES[4:]),
        ]

    def test_the_views_width_can_be_passed_as_it_is(self):
        game = session(0, adventure=room())
        view = player(game)
        assert view.rank_width is None, "precondition: no setting"

        assert len(game.party.ranks(view.rank_width)) == 1


class TestTheBoundIsTheWholeParty:
    """A dead member stays in the party and can be raised, so the bound counts every member, living or dead."""

    def kill_one(self, game) -> None:
        game.party.members[5].conditions = (ActiveCondition(condition=Condition.DEAD, effect_id="effect-9901"),)

    def test_the_current_setting_stays_sendable_after_a_death(self):
        game = session(0, adventure=room())
        assert game.execute(SetPartyColumns(columns=6)).accepted
        self.kill_one(game)

        offers = player(game).party_columns_rejections

        assert list(offers) == ["none", "1", "2", "3", "4", "5", "6"]
        assert offers["6"] == ()
        assert game.execute(SetPartyColumns(columns=6)).accepted

    def test_the_current_setting_stays_sendable_after_a_member_leaves(self):
        game = session(0, adventure=room())
        assert game.execute(SetPartyColumns(columns=6)).accepted
        assert game.execute(RemoveMember(character_id=named(game, "Tam"))).accepted

        offers = player(game).party_columns_rejections

        assert list(offers) == ["none", "1", "2", "3", "4", "5", "6"], "the setting in force keeps its key"
        assert game.execute(SetPartyColumns(columns=6)).accepted
        assert game.execute(SetPartyColumns(columns=5)).accepted
        refused = game.execute(SetPartyColumns(columns=6))
        assert [(r.code, dict(r.params)) for r in refused.rejections] == [
            ("exploration.party.bad_columns", {"columns": 6, "max_columns": 5})
        ]

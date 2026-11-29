"""Acceptance tests for the party's ranks in the player view (#440) and on the movement events (#439).

bxvtt plays a battle round back event by event on a board, and draws only what the engine states. #440 asks for every
row of the party's ranks in `EncounterView.ranks` and `BattleRoundPreview.ranks`. #439 asks for the ranks on each
movement event, and for an event when the party line moves back, so a client that starts from the view before a round
and applies the round's events arrives at the view after it.

The battles are the positions fixtures' walk-through battles, built by command. A hall two cells square gives a
formation four wide, so the six members stand in two rows before anyone moves.
"""

from pathlib import Path

import pytest

from osrlib.core.effects import ActiveCondition, Condition, EffectDefinition
from osrlib.core.events import Visibility
from osrlib.core.items import MagicItemInstance
from osrlib.core.ruleset import Ruleset
from osrlib.crawl import battle as battle_module
from osrlib.crawl.battle import BattleRoundPreview, preview_battle_round
from osrlib.crawl.commands import (
    EngageBattle,
    EnterDungeon,
    EquipItem,
    GrantItem,
    ResolveBattleRound,
    SessionMode,
    SpawnMonsters,
    UseItem,
)
from osrlib.crawl.events import (
    BattleStartedEvent,
    EncounterGroupJoinedEvent,
    GroupMovedEvent,
    MemberMovedEvent,
    MemberWithdrewEvent,
    MonsterEscapedEvent,
    MonsterFledEvent,
    MonstersLeftBehindEvent,
    PartyLineMovedEvent,
    PartyRanksChangedEvent,
    parse_any_event,
)
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.views import EncounterView, PlayerView
from osrlib.messages import format_message
from positions_fixtures import (
    HILD,
    NIM,
    OSRIC,
    WREN,
    HoldPolicy,
    able,
    attach,
    battle,
    character,
    close,
    corridor,
    declare,
    group_id,
    hall,
    hold_monsters,
    named,
    play,
)

VIEW_2_14_1 = Path(__file__).parent / "saves" / "view_battle_ranks_player_view_2.14.1.json"
"""The player view of a battle in the hall after Hild closed on two goblins, dumped as JSON by osrlib 2.14.1, which
had no `ranks` field."""

INVISIBLE = EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE, permanent=True)


def encounter(game) -> EncounterView:
    view = game.view(Visibility.PLAYER).encounter
    assert view is not None
    return view


def ids(game, *names: str) -> tuple[str, ...]:
    return tuple(named(game, name) for name in names)


def withdraw(member_id: str, move: str = "fighting_withdrawal", replacement_id: str | None = None):
    return declare(member_id, "move", move=move, replacement_id=replacement_id)


def in_hall(**battle_args):
    game = battle(adventure=hall(), **battle_args)
    assert encounter(game).formation_width == 4, "precondition: the hall's formation is four wide"
    return game


# ---------------------------------------------------------------------- #440: the ranks in the view


class TestTheRanksInTheView:
    def test_before_anyone_moves_the_rows_are_the_marching_order_ranks(self):
        game = in_hall()
        hild, osric, nim, aelin, wren, tam = ids(game, "Hild", "Osric", "Nim", "Aelin", "Wren", "Tam")

        view = encounter(game)

        assert view.ranks == ((hild, osric, nim, aelin), (wren, tam))
        assert view.front_rank == view.ranks[0]

    def test_a_member_who_closes_alone_has_a_row_of_their_own(self):
        game = in_hall()
        hold_monsters(game)
        hild, osric, nim, aelin, wren, tam = ids(game, "Hild", "Osric", "Nim", "Aelin", "Wren", "Tam")

        play(game, close(game, nim))

        view = encounter(game)
        assert view.ranks == ((nim,), (hild, osric, aelin, wren), (tam,))
        assert view.front_rank == (nim,)

    def test_a_member_who_withdraws_stands_in_a_row_behind(self):
        game = in_hall()
        hold_monsters(game)
        hild, osric, nim, aelin, wren, tam = ids(game, "Hild", "Osric", "Nim", "Aelin", "Wren", "Tam")

        play(game, withdraw(hild))

        assert encounter(game).ranks == ((osric, nim, aelin, wren), (tam,), (hild,))

    def test_a_dead_member_has_no_row_and_a_statue_keeps_theirs(self):
        game = in_hall()
        hild, osric, nim, aelin, wren, tam = ids(game, "Hild", "Osric", "Nim", "Aelin", "Wren", "Tam")
        game.member(osric).conditions = (ActiveCondition(condition=Condition.DEAD, effect_id="effect-9901"),)
        game.member(nim).conditions = (ActiveCondition(condition=Condition.PETRIFIED, effect_id="effect-9902"),)

        view = encounter(game)

        assert view.ranks == ((hild, nim, aelin, wren), (tam,))
        assert view.front_rank == view.ranks[0]

    def test_an_invisible_member_keeps_their_row(self):
        game = in_hall()
        hild, osric, nim, aelin, wren, tam = ids(game, "Hild", "Osric", "Nim", "Aelin", "Wren", "Tam")
        attach(game, INVISIBLE, osric)

        assert encounter(game).ranks == ((hild, osric, nim, aelin), (wren, tam))

    def test_outside_a_battle_the_rows_are_the_marching_order_ranks(self):
        game = in_hall(engage=False)
        hild, osric, nim, aelin, wren, tam = ids(game, "Hild", "Osric", "Nim", "Aelin", "Wren", "Tam")

        view = encounter(game)

        assert not view.in_battle
        assert view.ranks == ((hild, osric, nim, aelin), (wren, tam))
        assert view.front_rank == view.ranks[0]

    def test_with_no_width_limit_each_distance_is_one_row(self):
        game = battle(adventure=hall(), ruleset=Ruleset(formation_width_limit=False))
        assert encounter(game).formation_width is None, "precondition: no width limit"
        hold_monsters(game)
        hild, osric, nim, aelin, wren, tam = ids(game, "Hild", "Osric", "Nim", "Aelin", "Wren", "Tam")

        assert encounter(game).ranks == ((hild, osric, nim, aelin, wren, tam),)
        play(game, close(game, nim), withdraw(tam))

        assert encounter(game).ranks == ((nim,), (hild, osric, aelin, wren), (tam,))

    def test_the_rows_measure_toward_the_nearest_group(self):
        """Hild closes on the far group alone. The near group stays nearest, so the rows are the rows toward it."""
        game = in_hall(distance=30)
        assert game.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=40)).accepted
        assert len(game.encounter.groups) == 2, "precondition: the far group joined the battle"
        hold_monsters(game)
        hild, osric, nim, aelin, wren, tam = ids(game, "Hild", "Osric", "Nim", "Aelin", "Wren", "Tam")

        play(game, close(game, hild, group=group_id(game, 1)))

        view = encounter(game)
        assert view.advance_feet[hild] == 20, "precondition: Hild stopped short of the near group"
        assert view.ranks == ((hild,), (osric, nim, aelin, wren), (tam,))
        near, far = view.groups
        assert near.front_rank == () and far.front_rank == ()

    def test_a_view_from_2_14_1_validates_with_the_rows_empty(self):
        view = PlayerView.model_validate_json(VIEW_2_14_1.read_text())

        assert view.encounter is not None and view.encounter.front_rank, (
            "precondition: the 2.14.1 view has a front rank"
        )
        assert view.encounter.ranks == ()


class TestTheRanksInThePreview:
    def test_a_plan_with_no_move_gives_the_views_rows(self):
        game = in_hall()

        preview = preview_battle_round(game, [declare(named(game, "Hild"))])

        assert preview.ranks == encounter(game).ranks

    def test_the_rows_follow_the_planned_moves(self):
        game = in_hall()
        hold_monsters(game)
        hild, osric, nim, aelin, wren, tam = ids(game, "Hild", "Osric", "Nim", "Aelin", "Wren", "Tam")
        plan = [close(game, nim), withdraw(hild)]

        preview = preview_battle_round(game, plan)
        play(game, *plan)

        assert preview.ranks == ((nim,), (osric, aelin, wren, tam), (hild,))
        assert preview.ranks == encounter(game).ranks

    def test_a_trade_shows_in_the_order_within_a_row(self):
        game = in_hall()
        hild, osric, nim, aelin, wren, tam = ids(game, "Hild", "Osric", "Nim", "Aelin", "Wren", "Tam")

        preview = preview_battle_round(game, [withdraw(osric, replacement_id=wren)])

        assert preview.ranks == ((hild, wren, nim, aelin), (tam,), (osric,))

    def test_a_preview_from_2_14_1_parses_with_the_rows_empty(self):
        game = in_hall()
        document = preview_battle_round(game, []).model_dump(mode="json")
        document.pop("ranks")

        assert BattleRoundPreview.model_validate(document).ranks == ()


# ---------------------------------------------------------------------- #439: the ranks on the movement events


class Board:
    """What a playback client knows: the positions and ranks it read from the view, updated from events alone.

    It reads the view once, before the round, and from then on changes only what an event states.
    """

    def __init__(self, view: EncounterView | None = None):
        """Read the view before a round, or start empty to build the board from a `BattleStartedEvent`."""
        groups = view.groups if view is not None else ()
        self.advance_feet = dict(view.advance_feet) if view is not None else {}
        self.distance_feet = {group.id: group.distance_feet for group in groups}
        self.ranks = view.ranks if view is not None else ()
        self.front_rank = view.front_rank if view is not None else ()
        self.group_front_rank = {group.id: group.front_rank for group in groups}
        self.members = {group.id: tuple(member.id for member in group.members) for group in groups}

    def apply(self, event) -> None:
        if isinstance(event, BattleStartedEvent):
            self.advance_feet = dict(event.advance_feet)
            self.distance_feet = dict(event.group_distance_feet)
            self.members = {group: tuple(ids) for group, ids in event.group_member_ids.items()}
            self.ranks, self.front_rank, self.group_front_rank = (), (), {}
            return
        if isinstance(event, EncounterGroupJoinedEvent):
            self.members[event.group_id] = tuple(event.monster_ids)
            self.distance_feet[event.group_id] = event.distance_feet
            return
        split = isinstance(event, MonstersLeftBehindEvent) or (
            isinstance(event, MonsterFledEvent) and event.source_group_id is not None
        )
        if split:
            moved = set(event.monster_ids)
            source = event.source_group_id
            self.members[source] = tuple(member for member in self.members[source] if member not in moved)
            self.members[event.group_id] = tuple(event.monster_ids)
            self.distance_feet[event.group_id] = event.distance_feet
            return
        if isinstance(event, PartyLineMovedEvent):
            self.advance_feet.update(event.advance_feet)
            self.distance_feet.update(event.group_distance_feet)
            return
        if isinstance(event, MemberMovedEvent):
            self.advance_feet[event.character_id] = event.advance_feet
        elif isinstance(event, GroupMovedEvent):
            self.distance_feet[event.group_id] = event.distance_feet
        elif not isinstance(event, (MemberWithdrewEvent, PartyRanksChangedEvent)):
            return
        self.ranks = event.ranks
        self.front_rank = event.front_rank
        self.group_front_rank.update(event.group_front_ranks)
        # Every living member stands in a row, so a member who has left the rows has died.
        standing = {member_id for row in self.ranks for member_id in row}
        self.advance_feet = {member_id: feet for member_id, feet in self.advance_feet.items() if member_id in standing}

    def member_distance_feet(self) -> dict[str, dict[str, int]]:
        return {
            group: {member: distance - advance for member, advance in self.advance_feet.items()}
            for group, distance in self.distance_feet.items()
        }


def as_view(view: EncounterView) -> dict:
    """The parts of the view a board draws."""
    return {
        "advance_feet": dict(view.advance_feet),
        "distance_feet": {group.id: group.distance_feet for group in view.groups},
        "ranks": view.ranks,
        "front_rank": view.front_rank,
        "group_front_rank": {group.id: group.front_rank for group in view.groups},
        "member_distance_feet": {group.id: dict(group.member_distance_feet) for group in view.groups},
        "members": {group.id: tuple(member.id for member in group.members) for group in view.groups},
    }


def as_board(board: Board) -> dict:
    return {
        "advance_feet": board.advance_feet,
        "distance_feet": board.distance_feet,
        "ranks": board.ranks,
        "front_rank": board.front_rank,
        "group_front_rank": board.group_front_rank,
        "member_distance_feet": board.member_distance_feet(),
        "members": board.members,
    }


def two_groups(seed_from: int = 0):
    """The hall battle with goblins at 30' and a second, frightened group of goblins at 40' that runs."""
    game = in_hall(distance=30, first_seed=seed_from)
    assert game.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=40)).accepted
    assert len(game.encounter.groups) == 2, "precondition: the second group joined the battle"
    for index, monster_id in enumerate(game.encounter.groups[1].monster_ids):
        game.combatant(monster_id).conditions = (
            ActiveCondition(condition=Condition.AFRAID, effect_id=f"effect-990{index}"),
        )
    return game


class TestPlayingARoundBackFromItsEvents:
    def test_the_events_take_the_view_before_the_round_to_the_view_after_it(self):
        """One round with every kind of move, applied to the earlier view's ranks and distances.

        Nim and Wren are invisible. Nim closes on the near goblins, and Wren holds on the line. Every other member
        falls back alone, and Osric names Wren to take his place, so the members the monsters can see all stand behind
        the line and it moves back. The near goblins close, and the frightened goblins run.
        """
        game = two_groups()
        hild, osric, nim, aelin, wren, tam = ids(game, "Hild", "Osric", "Nim", "Aelin", "Wren", "Tam")
        attach(game, INVISIBLE, nim)
        attach(game, INVISIBLE, wren)
        before = encounter(game)
        near, far = (group.id for group in before.groups)

        events = play(
            game,
            close(game, nim, group=near),
            withdraw(hild),
            withdraw(osric, replacement_id=wren),
            withdraw(aelin),
            withdraw(tam),
        )

        kinds = [type(event).__name__ for event in events]
        assert "MemberMovedEvent" in kinds and "MemberWithdrewEvent" in kinds and "PartyLineMovedEvent" in kinds
        closes = [event for event in events if isinstance(event, MemberMovedEvent) and event.move == "close"]
        assert [event.character_id for event in closes] == [nim], "precondition: Nim closed in"
        group_moves = {event.group_id: event.distance_feet for event in events if isinstance(event, GroupMovedEvent)}
        assert set(group_moves) == {near, far}, "precondition: both groups moved"
        line = next(event for event in events if isinstance(event, PartyLineMovedEvent))
        assert line.feet == 10, "the line moved back to the foremost visible members, 10' behind it"

        board = Board(before)
        for event in events:
            board.apply(event)

        after = encounter(game)
        assert after.ranks != before.ranks, "precondition: the ranks changed"
        distances = {group.id: group.distance_feet for group in after.groups}
        assert distances[near] < 30 + line.feet, "precondition: the near goblins closed"
        assert distances[far] > 40 + line.feet, "precondition: the frightened goblins ran"
        assert as_board(board) == as_view(after)

    def test_a_group_that_closes_behind_the_line_moves_it_first(self):
        """The goblins stand 10' from the line and passed Nim while Nim was invisible, so Nim stands 60' forward of the
        line and holds it there. Hild stands 25' behind it and is the nearest member they can see. The goblins' close
        toward Hild would end behind the line, so the line moves back first, and its event comes right before the
        goblins' move.
        The positions are set on the battle state, as `test_monster_reach.py` sets them for the same case."""
        game = battle((HILD, NIM), distance=10)
        hild, nim = ids(game, "Hild", "Nim")
        game.battle.advance_feet.update({nim: 60, hild: -25})
        before = encounter(game)

        events = play(game)

        line = next(index for index, event in enumerate(events) if isinstance(event, PartyLineMovedEvent))
        assert events[line].feet == 10, "the goblins' 20' close from 10' ends 10' behind the line"
        assert isinstance(events[line + 1], GroupMovedEvent), "the group's move follows the line's"
        board = Board(before)
        for event in events:
            board.apply(event)
        assert as_board(board) == as_view(encounter(game))

    def test_a_round_with_no_movement_event_leaves_the_ranks_alone(self):
        game = in_hall()
        hold_monsters(game)
        before = encounter(game)

        events = play(game)

        assert not [event for event in events if isinstance(event, (MemberMovedEvent, GroupMovedEvent))]
        assert encounter(game).ranks == before.ranks


class TestTheFieldsOnTheEvents:
    def test_each_movement_event_gives_who_is_in_melee_after_the_move(self):
        """Hild closes on goblins 25' away and joins the melee, which the view before the round can't say."""
        game = in_hall(distance=25)
        hold_monsters(game)
        hild, osric, nim, aelin, wren, tam = ids(game, "Hild", "Osric", "Nim", "Aelin", "Wren", "Tam")

        (move,) = [event for event in play(game, close(game, hild)) if isinstance(event, MemberMovedEvent)]

        assert move.group_front_ranks == {group_id(game): (hild,)}
        assert move.front_rank == (hild,)
        assert move.ranks == ((hild,), (osric, nim, aelin, wren), (tam,))

    def test_a_trade_gives_the_ranks_after_the_trade(self):
        game = in_hall()
        hold_monsters(game)
        hild, osric, nim, aelin, wren, tam = ids(game, "Hild", "Osric", "Nim", "Aelin", "Wren", "Tam")

        events = play(game, withdraw(osric, replacement_id=wren))

        (moved,) = [event for event in events if isinstance(event, MemberMovedEvent)]
        (trade,) = [event for event in events if isinstance(event, MemberWithdrewEvent)]
        assert moved.ranks == ((hild, nim, aelin, wren), (tam,), (osric,)), "before the trade, in marching order"
        assert trade.ranks == ((hild, wren, nim, aelin), (tam,), (osric,)), "after the trade"

    def test_an_invisible_member_is_listed_as_the_view_lists_them(self):
        """The fields name party members and the groups the view lists. An invisible member is in the view's rows,
        so the events name them in the same place, and no monster id appears."""
        game = in_hall(distance=25)
        hold_monsters(game)
        hild = named(game, "Hild")
        attach(game, INVISIBLE, hild)

        (move,) = [event for event in play(game, close(game, hild)) if isinstance(event, MemberMovedEvent)]

        view = encounter(game)
        assert move.ranks == view.ranks and move.front_rank == view.front_rank
        assert dict(move.group_front_ranks) == {group.id: group.front_rank for group in view.groups}
        party = {member.id for member in game.party.members}
        named_ids = {member_id for row in move.ranks for member_id in row}
        named_ids |= {member_id for row in move.group_front_ranks.values() for member_id in row}
        assert named_ids <= party
        assert set(move.group_front_ranks) == {group.id for group in view.groups}

    def test_a_formation_move_gives_the_ranks_on_each_group_move(self):
        game = in_hall()
        hold_monsters(game)

        events = play(game, *(withdraw(member.id) for member in game.party.members))

        (move,) = [event for event in events if isinstance(event, GroupMovedEvent)]
        assert move.ranks == encounter(game).ranks
        assert move.group_front_ranks == {group_id(game): ()}

    def test_the_line_event_parses_and_has_a_message(self):
        event = PartyLineMovedEvent(feet=10, advance_feet={"pc-1": 0}, group_distance_feet={"group-1": 40})

        assert parse_any_event(event.model_dump(mode="json")) == event
        assert event.visibility is Visibility.PLAYER
        assert format_message(event) == "The party gives ground, and its line moves 10' back."

    @pytest.mark.parametrize(
        "record",
        [
            {"event_type": "group_moved", "code": "battle.group.moved", "group_id": "group-1", "distance_feet": 30},
            {
                "event_type": "member_moved",
                "code": "battle.member.moved",
                "character_id": "pc-1",
                "move": "close",
                "advance_feet": 10,
                "group_id": "group-1",
                "distance_feet": 5,
            },
            {
                "event_type": "member_withdrew",
                "code": "battle.member.withdrew",
                "character_id": "pc-1",
                "replacement_id": "pc-2",
            },
        ],
        ids=["group_moved", "member_moved", "member_withdrew"],
    )
    def test_an_event_from_2_14_1_parses_with_the_ranks_empty(self, record):
        event = parse_any_event({**record, "visibility": "player"})

        assert event.ranks == () and event.front_rank == () and event.group_front_ranks == {}


# ---------------------------------------------------------------------- changes of rank that no move states


def replayed(game, *declared) -> tuple[list, Board]:
    """Play one round and apply its events to a board read from the view before the round."""
    board = Board(encounter(game))
    events = play(game, *declared)
    for event in events:
        board.apply(event)
    return events, board


def after(events, kind, *, after_index: int) -> list:
    return [event for event in events[after_index + 1 :] if isinstance(event, kind)]


def passed_by_the_near_group(game) -> tuple[str, str]:
    """Goblins 5' from the line, and more goblins 60' away. Nim stands 40' forward, past the near goblins.

    Nim is 35' from the near goblins and 20' from the far ones, so the rows toward the two groups differ. The
    positions are set on the battle state, as `test_monster_reach.py` sets a passed member.
    """
    assert game.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=60)).accepted
    near, far = (group.id for group in game.encounter.groups)
    game.battle.advance_feet[named(game, "Nim")] = 40
    return near, far


class TestChangesOfRankThatNoMoveStates:
    def test_a_front_rank_member_who_dies_leaves_the_rows_and_the_event_says_so(self):
        game = battle(distance=5)
        hild, osric, nim = ids(game, "Hild", "Osric", "Nim")
        game.member(hild).current_hp = 1
        for _ in range(12):
            events, board = replayed(game)
            deaths = [index for index, event in enumerate(events) if getattr(event, "event_type", "") == "death"]
            if deaths:
                break
        else:
            raise AssertionError("precondition: the goblins killed Hild")
        assert events[deaths[0]].target_id == hild
        (changed,) = after(events, PartyRanksChangedEvent, after_index=deaths[0])
        assert changed.front_rank == (osric, nim), "Nim steps into Hild's place"
        assert game.battle is not None, "precondition: the battle goes on"
        assert as_board(board) == as_view(encounter(game))

    def test_a_group_wiped_out_makes_another_group_the_nearest(self):
        game = battle(distance=5)
        hold_monsters(game)
        hild, osric, nim = ids(game, "Hild", "Osric", "Nim")
        near, far = passed_by_the_near_group(game)
        hold_monsters(game)
        assert encounter(game).ranks[-1] == (nim,), "precondition: toward the near goblins, Nim is in the last row"
        for monster_id in game.encounter.groups[0].monster_ids:
            game.combatant(monster_id).current_hp = 1
        for _ in range(12):
            events, board = replayed(
                game, *(declare(member_id, "attack", target_group_id=near) for member_id in (hild, osric))
            )
            changed = [event for event in events if isinstance(event, PartyRanksChangedEvent)]
            if changed:
                break
        else:
            raise AssertionError("precondition: the party killed the near goblins")
        assert changed[-1].front_rank == (nim,), "Nim is the nearest member to the far goblins"
        assert as_board(board) == as_view(encounter(game))

    def test_a_group_that_escapes_leaves_the_board_as_the_view_shows_it(self):
        """The near goblins run and get away. The rows toward them and toward the far goblins agree by then, so the
        escape itself needs no event, and the board still matches the view in every round."""
        game = battle(distance=5)
        near, far = passed_by_the_near_group(game)
        game.action_policies[far] = HoldPolicy()
        for index, monster_id in enumerate(game.encounter.groups[0].monster_ids):
            game.combatant(monster_id).conditions = (
                ActiveCondition(condition=Condition.AFRAID, effect_id=f"effect-990{index}"),
            )
        escaped = False
        for _ in range(12):
            events, board = replayed(game)
            assert as_board(board) == as_view(encounter(game))
            if any(isinstance(event, MonsterEscapedEvent) for event in events):
                escaped = True
                break
        assert escaped, "precondition: the near goblins got away"
        assert encounter(game).groups[0].fled


class TestASplitIsStatedInFull:
    def test_a_group_that_splits_is_drawn_from_the_events(self):
        """One goblin of two is afraid, so it splits off as a new group that runs. The split event states who left,
        and where the new group stands, and a ranks event lists the new group's front rank."""
        game = battle(distance=5)
        hold_monsters(game)
        group = game.encounter.groups[0]
        scared = group.monster_ids[0]
        game.combatant(scared).conditions = (ActiveCondition(condition=Condition.AFRAID, effect_id="effect-9901"),)

        events, board = replayed(game)

        (fled,) = [event for event in events if isinstance(event, MonsterFledEvent)]
        assert (fled.source_group_id, fled.monster_ids, fled.distance_feet) == (group.id, (scared,), 5)
        index = events.index(fled)
        changed = after(events, PartyRanksChangedEvent, after_index=index)
        assert changed and fled.group_id in changed[0].group_front_ranks
        assert as_board(board) == as_view(encounter(game))

    def test_a_group_that_leaves_its_helpless_behind_is_drawn_from_the_events(self):
        """Both goblins are afraid and one is asleep, so the group runs and leaves the sleeper as a new group."""
        game = battle(distance=5)
        group = game.encounter.groups[0]
        runner, sleeper = group.monster_ids
        game.combatant(runner).conditions = (ActiveCondition(condition=Condition.AFRAID, effect_id="effect-9901"),)
        game.combatant(sleeper).conditions = (
            ActiveCondition(condition=Condition.AFRAID, effect_id="effect-9902"),
            ActiveCondition(condition=Condition.ASLEEP, effect_id="effect-9903"),
        )

        events, board = replayed(game)

        (left,) = [event for event in events if isinstance(event, MonstersLeftBehindEvent)]
        assert (left.source_group_id, left.monster_ids, left.distance_feet) == (group.id, (sleeper,), 5)
        assert as_board(board) == as_view(encounter(game))

    @pytest.mark.parametrize(
        "record",
        [
            {"event_type": "monster_fled", "code": "battle.side.fled", "group_id": "group-2"},
            {
                "event_type": "monsters_left_behind",
                "code": "battle.group.left_behind",
                "group_id": "group-2",
                "source_group_id": "group-1",
                "count": 1,
            },
        ],
        ids=["monster_fled", "monsters_left_behind"],
    )
    def test_an_event_from_2_14_1_parses_with_the_split_fields_empty(self, record):
        event = parse_any_event({**record, "visibility": "player"})

        assert event.monster_ids == () and event.distance_feet is None


SWEEP_SEEDS = range(24)
"""The seeds of the sweep's battles. Each battle plays up to `SWEEP_ROUNDS` rounds."""

SWEEP_ROUNDS = 4


def sweep_battle(seed: int):
    """Four members with few hit points against goblins, in the hall or the corridor, and the opening's events.

    The spawn opens the encounter, and when the monsters don't attack at once, an `EngageBattle` starts the battle.
    Returns None when no battle opens.
    """
    members = [character(name, class_id, level=1, hp=3 + seed % 4) for name, class_id in (HILD, OSRIC, NIM, WREN)]
    game = GameSession.new(Party(members=members), hall() if seed % 2 else corridor(), seed=seed)
    # Hild wields a flaming sword and Osric a sword +1, light, whose commands light the battle (#556). Every third
    # seed has Hild's lit before the battle.
    for member, sword in ((members[0], "sword_plus_1_flaming"), (members[1], "sword_plus_1_light")):
        assert game.execute(GrantItem(character_id=member.id, item_id=sword)).accepted
        assert game.execute(EquipItem(character_id=member.id, item_id=_sword_id(member))).accepted
    assert game.execute(EnterDungeon(dungeon_id="crypt")).accepted
    if seed % 3 == 0:
        assert game.execute(UseItem(character_id=members[0].id, item_id=_sword_id(members[0]))).accepted
    result = game.execute(
        SpawnMonsters(template_id="goblin", count_fixed=2 + seed % 3, distance_feet=5 + seed % 4 * 10)
    )
    if not result.accepted:
        return None
    events = list(result.events)
    if game.mode is SessionMode.ENCOUNTER:
        events.extend(game.execute(EngageBattle()).events)
    return (game, events) if game.mode is SessionMode.BATTLE else None


def _sword_id(member) -> str | None:
    """The instance id of the magic sword a member carries, or None."""
    return next(
        (item.instance_id for item in member.inventory.all_instances() if isinstance(item, MagicItemInstance)), None
    )


def built_from(events) -> Board:
    """A board built from a command's events alone, starting at its `BattleStartedEvent`."""
    start = next(index for index, event in enumerate(events) if isinstance(event, BattleStartedEvent))
    board = Board()
    for event in events[start:]:
        board.apply(event)
    return board


def sweep_plan(game, seed: int, round_number: int) -> list:
    """A mix of declarations that changes with the seed and the round: holds, closes, attacks, withdrawals, and a
    sword's command, which lights it or puts it out."""
    target = next(group.id for group in game.encounter.groups if not group.fled)
    plan = []
    for index, member_id in enumerate(able(game)):
        choice = (seed + round_number + index) % 5
        sword = _sword_id(game.member(member_id))
        if choice == 4 and sword is not None:
            plan.append(declare(member_id, "use_item", item_id=sword))
        elif choice == 1:
            plan.append(declare(member_id, "attack", target_group_id=target, move="close"))
        elif choice == 2:
            plan.append(declare(member_id, "move", move="close", target_group_id=target))
        elif choice == 3:
            plan.append(withdraw(member_id))
        else:
            plan.append(declare(member_id))
    return plan


def opening(kind: str):
    """The first sweep battle whose opening is `kind`: the monsters' free round inside the spawn, the party's free
    round after an `EngageBattle`, or a plain `EngageBattle`."""
    for seed in range(200):
        opened = sweep_battle(seed)
        if opened is None:
            continue
        game, events = opened
        free_round = game.battle.round == 1
        held = game.battle.monsters_hold_rounds > 0
        if (kind, free_round, held) in (("monsters", True, False), ("party", False, True), ("plain", False, False)):
            return game, events
    raise AssertionError(f"precondition: no seed opened a battle with the {kind} opening")


class TestABattleIsPlayedBackFromItsOpening:
    @pytest.mark.parametrize("kind", ["monsters", "party", "plain"])
    def test_a_board_built_from_the_opening_commands_events_equals_the_view(self, kind):
        game, events = opening(kind)

        board = built_from(events)

        start = next(index for index, event in enumerate(events) if isinstance(event, BattleStartedEvent))
        assert isinstance(events[start + 1], PartyRanksChangedEvent), "the ranks follow the battle's start"
        assert as_board(board) == as_view(encounter(game))

    def test_a_battle_start_from_2_15_0_parses_with_the_positions_empty(self):
        event = parse_any_event({"event_type": "battle_started", "code": "battle.started", "visibility": "player"})

        assert event.advance_feet == {} and event.group_distance_feet == {} and event.group_member_ids == {}


class TestTheEventsStateEveryChangeOfRankAndDistance:
    def test_a_board_built_from_each_rounds_events_equals_the_view_after_it(self, monkeypatch):
        """Default-policy battles with deaths on both sides: from the opening, and after every round, the board built
        from the events matches the view.

        Every rank check also records the fingerprint it compared and the rank fields of the battle at that moment.
        Two checks with the same fingerprint must find the same rank fields, so the fingerprint covers everything the
        fields read."""
        seen: dict = {}

        def checked(session):
            fingerprint = battle_module._rank_fingerprint(session) if session.battle is not None else None
            if fingerprint is not None:
                fields = battle_module._current_rank_fields(session)
                assert seen.setdefault(fingerprint, fields) == fields, "equal fingerprints with different rank fields"
            return real_check(session)

        real_check = battle_module._ranks_check
        monkeypatch.setattr(battle_module, "_ranks_check", checked)
        rounds = 0
        changes = 0
        openings = 0
        commands = 0
        for seed in SWEEP_SEEDS:
            opened = sweep_battle(seed)
            if opened is None:
                continue
            game, opening = opened
            if game.battle is not None:
                assert as_board(built_from(opening)) == as_view(encounter(game)), (seed, "opening")
                openings += 1
            for round_number in range(SWEEP_ROUNDS):
                if game.battle is None:
                    break
                board = Board(encounter(game))
                result = game.execute(ResolveBattleRound(declarations=tuple(sweep_plan(game, seed, round_number))))
                if not result.accepted:
                    result = game.execute(ResolveBattleRound(declarations=tuple(declare(m) for m in able(game))))
                assert result.accepted, [rejection.code for rejection in result.rejections]
                if game.battle is None:
                    break
                for event in result.events:
                    board.apply(event)
                changes += sum(isinstance(event, PartyRanksChangedEvent) for event in result.events)
                commands += sum(event.code.startswith("exploration.light.") for event in result.events)
                assert as_board(board) == as_view(encounter(game)), (seed, round_number)
                rounds += 1
        assert rounds >= 40 and openings >= 20, "precondition: the sweep played enough battles and rounds"
        assert changes > 0, "precondition: some rounds changed the ranks without a move"
        assert commands > 0, "precondition: some rounds lit a sword or put one out"
        assert len(seen) > 100, "precondition: the checks saw many arrangements"

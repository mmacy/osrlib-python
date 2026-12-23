"""A session plays generated adventures without an exception.

Each adventure comes from `generate_adventure` unchanged, with its wandering monsters, traps, lairs, and NPC party
triggers, and the session registers an `Interpreter` so the triggers play. A strong party enters the dungeon and, on
each level, walks to every room that isn't hidden, opening and forcing the doors on its way. It fights every
encounter it meets, except that on odd seeds it evades each encounter the first time it opens and comes back to fight.
Then it finds the secret door of each hidden room, by searching or, when every search fails, with the referee's
`SetDoorState`, walks in, and takes the treasure. Last, it takes the stairs down, back up, and down again. A slide
drops it a level, and it climbs back up the stairs it lands on.

The party is strong, and the referee keeps it walking: it calls a fight off as soon as a member falls or can't move,
and replaces each such member with a fresh one. A party wiped out in one stroke, such as by the gas trap, ends its walk
early, which is play, not a failure.

A generated adventure that validates and then makes a session raise is a crash, so this file walks more seeds than the
other generation tests.
"""

from collections import deque

import pytest

from osrlib.core.combat import cannot_move, incapacitated
from osrlib.core.events import Visibility
from osrlib.crawl.adventure import TownSpec
from osrlib.crawl.commands import (
    AddMember,
    Approach,
    BattleDeclaration,
    EndEncounter,
    EngageBattle,
    EnterDungeon,
    Evade,
    ForceDoor,
    MoveParty,
    OpenDoor,
    RemoveMember,
    ResolveBattleRound,
    Search,
    SessionMode,
    SetDoorState,
    TakeTreasure,
    UseStairs,
    Wait,
)
from osrlib.crawl.dungeon import AreaSpec, Direction, DungeonSpec, EdgeKind, LevelSpec, Position, edge_ref, step
from osrlib.crawl.generation import GeneratedAdventure, generate_adventure
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from positions_fixtures import character

ENDED = (SessionMode.GAME_OVER, SessionMode.VICTORY)
STATS = ("opened", "forced", "sprung", "fought", "fled", "lair", "treasure", "stairs")


class PartyDied(Exception):
    """The party was wiped out, which ends the walk."""


class Walker:
    def __init__(self, generated: GeneratedAdventure, seed: int) -> None:
        self.generated = generated
        self.dungeon: DungeonSpec = generated.adventure.dungeons[0]
        # Dwarves, an elf, and a halfling save well against the poison and the gas that end most walks.
        members = [
            character("Brom", "dwarf", level=10),
            character("Gimra", "dwarf", level=10),
            character("Elva", "elf", level=10),
            character("Pip", "halfling", level=8),
        ]
        self.session = GameSession.new(Party(members=members), generated.adventure, seed=seed)
        self.session.register_listener(Interpreter(self.session))
        self.flee_first = seed % 2 == 1
        self.encounters_at_goal = 0
        self.stats = dict.fromkeys(STATS, 0)
        self.recruits = 0

    # Commands

    def execute(self, command):
        result = self.session.execute(command)
        self.stats["sprung"] += sum(event.code == "exploration.trap.sprung" for event in result.events)
        if self.session.mode in ENDED:
            raise PartyDied
        return result

    def run(self, command) -> None:
        result = self.execute(command)
        assert result.accepted, (command, [(r.code, dict(r.params)) for r in result.rejections])
        self.settle()

    def able(self) -> list[str]:
        return [str(m.id) for m in self.session.party.living_members() if not incapacitated(m)]

    def settle(self) -> None:
        """Play out an open encounter: evade it the first time when fleeing, else fight it to the end."""
        session = self.session
        if session.mode in (SessionMode.ENCOUNTER, SessionMode.BATTLE):
            self.encounters_at_goal += 1
            self.stats["lair"] += self.in_lair()
        if session.mode is SessionMode.ENCOUNTER:
            if self.flee_first and self.encounters_at_goal == 1 and self.execute(Evade()).accepted:
                self.stats["fled"] += 1
                for _ in range(40):
                    if session.mode is not SessionMode.ENCOUNTER or not self.execute(Wait()).accepted:
                        break
            if session.mode is SessionMode.ENCOUNTER and not self.execute(EngageBattle()).accepted:
                assert self.execute(EndEncounter(outcome="departed")).accepted
        if session.mode is SessionMode.BATTLE:
            self.stats["fought"] += 1
            for _ in range(30):
                if session.mode is not SessionMode.BATTLE or self.hurt():
                    break
                self.battle_round()
            if session.mode is SessionMode.BATTLE:
                assert self.execute(EndEncounter(outcome="departed", resolve_area=True)).accepted
        if session.mode is SessionMode.ENCOUNTER:
            assert self.execute(EndEncounter(outcome="departed")).accepted
        assert session.mode is SessionMode.EXPLORING, session.mode
        self.recover()

    def hurt(self) -> bool:
        """Whether a member is dead or can't move, when the referee calls the fight off before it wipes the party."""
        return any(cannot_move(member) for member in self.session.party.members)

    def in_lair(self) -> bool:
        level, here = self.where
        index = [lvl.number for lvl in self.dungeon.levels].index(level.number)
        lair = next(area for area in level.areas if area.id == self.generated.lair_room_ids[index])
        return here in lair.cells

    def recover(self) -> None:
        """Replace each member who is dead or can't move with a fresh one, so the walk goes on.

        The party is strong but not immortal: poison, paralysis, and the gas trap stop members. The referee's
        `RemoveMember` and `AddMember` keep a party of four walking.
        """
        for member in [m for m in self.session.party.members if cannot_move(m)]:
            if self.execute(RemoveMember(character_id=str(member.id))).accepted:
                self.recruits += 1
                fresh = character(f"Recruit {self.recruits}", "dwarf", level=10)
                assert self.execute(AddMember(character=fresh)).accepted

    def battle_round(self) -> None:
        encounter = self.session.encounter
        groups = [group.id for group in encounter.groups] if encounter is not None else []
        able = self.able()
        tries = []
        if groups:
            tries.append(
                tuple(BattleDeclaration(character_id=m, action="attack", target_group_id=groups[0]) for m in able)
            )
            tries.append(
                tuple(
                    BattleDeclaration(character_id=m, action="move", move="close", target_group_id=groups[0])
                    for m in able
                )
            )
        tries.append(tuple(BattleDeclaration(character_id=m, action="hold") for m in able))
        for declarations in tries:
            if self.execute(ResolveBattleRound(declarations=declarations)).accepted:
                return
        raise AssertionError(f"every battle round was refused: {self.session.mode}")

    # Movement

    @property
    def where(self) -> tuple[LevelSpec, Position]:
        location = self.session.dungeon_state.location
        return self.dungeon.level(location.level_number), location.position

    def passable(self, level: LevelSpec, cell: Position, direction: Direction) -> bool:
        edge = level.edge(cell, direction)
        if edge.kind is EdgeKind.OPEN:
            return True
        if edge.kind is not EdgeKind.DOOR or edge.door.locked:
            return False
        if edge.door.kind == "normal":
            return True
        state = self.session.dungeon_state.door(edge_ref(self.dungeon.id, level.number, cell, direction))
        return state.discovered

    def route(self, level: LevelSpec, start: Position, goal: Position) -> list[Direction] | None:
        back: dict[Position, tuple[Position, Direction] | None] = {start: None}
        queue = deque([start])
        while queue:
            cell = queue.popleft()
            if cell == goal:
                break
            for direction in Direction:
                nxt = step(cell, direction)
                if nxt not in back and level.in_bounds(nxt) and self.passable(level, cell, direction):
                    back[nxt] = (cell, direction)
                    queue.append(nxt)
        if goal not in back:
            return None
        steps = []
        cell = goal
        while back[cell] is not None:
            cell, direction = back[cell]
            steps.append(direction)
        return steps[::-1]

    def open_door(self, level: LevelSpec, here: Position, direction: Direction) -> None:
        ref = edge_ref(self.dungeon.id, level.number, here, direction)
        door = self.session.dungeon_state.door
        if door(ref).open:
            return
        stuck = level.edge(here, direction).door.stuck
        for _ in range(100):
            if door(ref).open:
                break
            if stuck:
                result = self.execute(ForceDoor(direction=direction, character_id=self.able()[0]))
            else:
                result = self.execute(OpenDoor(direction=direction))
            assert result.accepted, [(r.code, dict(r.params)) for r in result.rejections]
            self.settle()
        assert door(ref).open
        self.stats["forced" if stuck else "opened"] += 1

    def climb_back(self, number: int) -> None:
        """Climb back to level `number` after a slide dropped the party onto the up stairs below it."""
        while self.where[0].number > number:
            level, here = self.where
            transition = level.transition_at(here)
            assert transition is not None and transition.kind == "stairs_up", (level.number, here)
            self.run(UseStairs())

    def go(self, number: int, goal: Position) -> None:
        """Walk to `goal` on level `number`, fighting what the party meets."""
        self.encounters_at_goal = 0
        for _ in range(2000):
            self.climb_back(number)
            level, here = self.where
            if here == goal:
                return
            steps = self.route(level, here, goal)
            assert steps, (level.number, here, goal)
            direction = steps[0]
            if level.edge(here, direction).kind is EdgeKind.DOOR:
                self.open_door(level, here, direction)
                if self.where != (level, here):
                    continue
            self.run(MoveParty(direction=direction))
        raise AssertionError(f"the walk never reached {goal}")

    # The hidden rooms

    def secret_door(self, level: LevelSpec, room: AreaSpec) -> tuple[Position, Direction]:
        cells = set(room.cells)
        for cell in room.cells:
            for direction in Direction:
                outside = step(cell, direction)
                if outside not in cells and level.in_bounds(outside):
                    edge = level.edge(cell, direction)
                    if edge.kind is EdgeKind.DOOR:
                        assert edge.door.kind == "secret"
                        return outside, direction.opposite
        raise AssertionError(f"hidden room {room.id} has no door")

    def enter_hidden_room(self, level: LevelSpec, room: AreaSpec) -> None:
        outside, direction = self.secret_door(level, room)
        self.go(level.number, outside)
        ref = edge_ref(self.dungeon.id, level.number, outside, direction)
        if not self.session.dungeon_state.door(ref).discovered:
            for member in self.able():
                self.execute(Search(character_id=member, kind="secret_doors"))
                self.settle()
            if not self.session.dungeon_state.door(ref).discovered:
                x, y = outside
                self.run(
                    SetDoorState(
                        dungeon_id=self.dungeon.id,
                        level_number=level.number,
                        x=x,
                        y=y,
                        direction=direction,
                        discovered=True,
                    )
                )
        self.go(level.number, room.cells[0])

    def take_treasure(self, level: LevelSpec, room: AreaSpec) -> None:
        cells = set(room.cells)
        view = self.session.view(Visibility.PLAYER)
        caches = [
            (feature.id, feature.cell)
            for explored in view.explored
            if explored.level_number == level.number
            for feature in explored.features
            if feature.kind in ("treasure_cache", "generated_cache") and feature.cell in cells
        ]
        assert caches, f"hidden room {room.id} on level {level.number} shows no treasure"
        for handle, cell in caches:
            assert cell is not None
            self.go(level.number, cell)
            explored = self.session.view(Visibility.PLAYER).explored
            if any(area.groups for entry in explored for area in entry.areas):
                # The party fled from a calm group, which stays calm and guards the room's treasure.
                assert self.execute(Approach()).accepted
                self.execute(EngageBattle())
                self.settle()
            self.run(TakeTreasure(feature_id=handle))
            self.stats["treasure"] += 1

    # The walk

    def stairs(self, kind: str) -> None:
        level, here = self.where
        transition = level.transition_at(here)
        assert transition is not None and transition.kind == kind
        self.run(UseStairs())
        self.stats["stairs"] += 1
        assert self.where[0].number == transition.to_level_number
        assert self.where[1] == transition.to_position

    def walk(self) -> None:
        self.run(EnterDungeon(dungeon_id=self.dungeon.id))
        for i, level in enumerate(self.dungeon.levels):
            hidden = self.generated.hidden_room_ids[i]
            for area in level.areas:
                if area.id not in hidden:
                    self.go(level.number, area.cells[0])
            for area in level.areas:
                if area.id in hidden:
                    self.enter_hidden_room(level, area)
                    self.take_treasure(level, area)
            down = next((t for t in level.transitions if t.kind == "stairs_down"), None)
            if down is not None:
                self.go(level.number, down.position)
                self.stairs("stairs_down")
                self.stairs("stairs_up")
                self.stairs("stairs_down")


SAFER = ("falling_block", "mist", "pit", "scything_blade", "slide")


@pytest.mark.slow
@pytest.mark.parametrize(
    ("size", "top_level", "seeds"),
    [
        pytest.param("small", 1, range(0, 6), id="small, seeds 0 to 5"),
        pytest.param("small", 1, range(6, 12), id="small, seeds 6 to 11"),
        pytest.param("small", 3, range(12, 16), id="small, top level 3"),
        pytest.param("medium", 1, range(0, 4), id="medium, seeds 0 to 3"),
        pytest.param("medium", 1, range(4, 8), id="medium, seeds 4 to 7"),
        pytest.param("large", 1, range(0, 2), id="large, seeds 0 and 1"),
        pytest.param("large", 1, range(2, 4), id="large, seeds 2 and 3"),
        pytest.param("large", 2, range(4, 6), id="large, top level 2"),
    ],
)
def test_a_session_plays_generated_adventures(size: str, top_level: int, seeds: range) -> None:
    totals = dict.fromkeys(STATS, 0)
    finished = 0
    for seed in seeds:
        # Even seeds allow every example room trap. Odd seeds leave out the gas, so more walks reach the bottom.
        trap_examples = None if seed % 2 == 0 else SAFER
        generated = generate_adventure(
            name="Depths",
            town=TownSpec(name="Hollin", travel_turns={"dungeon": 1}),
            seed=seed,
            size=size,
            top_level=top_level,
            trap_examples=trap_examples,
        )
        walker = Walker(generated, seed)
        try:
            walker.walk()
            finished += 1
        except PartyDied:
            pass
        for key, value in walker.stats.items():
            totals[key] += value
    assert finished > 0
    # Each seed range has an odd seed, so it evades, and every walk visits each level's lair.
    for key in ("opened", "forced", "sprung", "fought", "fled", "lair", "treasure"):
        assert totals[key] > 0, (key, totals)
    if size != "small":
        assert totals["stairs"] > 0

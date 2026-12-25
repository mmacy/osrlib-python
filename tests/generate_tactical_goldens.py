"""Generate the tactical goldens: scripted battles on the grid, under each ordering of turns.

Each scenario is played three times: under side initiative with `tactical_side_turns` set to `"phases"`, then to
`"combatants"`, and under individual initiative, and each run has a golden file of its own. A script plays the battle
through `GameSession.execute` alone, reading the session between commands and choosing each command from
[`preview_tactical_turn`][osrlib.crawl.tactical.preview_tactical_turn] where it can. So the command log is the whole
record, and `replay_game` rebuilds the battle from the seed and the log.

A scenario lists its moments as beats over the golden: the events that show the battle reached each rule the scenario is
there for. The generator refuses to write a golden that misses a beat, and the test checks the beats again, so a golden
can't drift into a script where a moment no longer happens. A moment that needs the battlefield, such as which creatures
a *fire ball* covered, is recorded as a probe: how many commands the log held when the script measured it, and what the
script measured. The test replays that much of the log and measures again.

Each run names its seed in a constant, with a comment that says what the seed gives. `uv run python
tests/generate_tactical_goldens.py --search NAME [START]` scans seeds for the run called NAME and prints the first that
reaches every beat. Run `uv run python tests/generate_tactical_goldens.py` to write every file, or pass golden file
stems, like `phase20_tactical_milestone_phases`, to write only those. Explain any golden change in the commit message.
"""

import hashlib
import json
import sys
from collections.abc import Callable
from pathlib import Path

from generate_phase20_goldens import final_party
from osrlib.core import tactical as kernel
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import Event, Visibility
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    DeclareTacticalRound,
    EndEncounter,
    EndTacticalTurn,
    EngageBattle,
    MoveCombatant,
    ReorderParty,
    SessionMode,
    SetGroupMorale,
    SetPartyColumns,
    SpawnMonsters,
    SpawnNpcParty,
    TacticalAction,
    TacticalDeclaration,
    TakeTacticalAction,
    TurnParty,
    Wait,
)
from osrlib.crawl.dungeon import AreaSpec, Direction, DoorSpec, DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.events import player_copy
from osrlib.crawl.tactical import preview_tactical_turn
from osrlib.messages import format_message
from osrlib.persistence import session_state
from phase20_fixtures import Beat, Member, Run, Scenario, ScenarioFailed, events_of, missing_beats, serialize_events

GOLDEN_DIR = Path(__file__).parent / "goldens"

MAX_COMMANDS = 400
"""The most commands a script may send before the scenario counts as stuck."""

PHASES = Ruleset(combat_mode="tactical", tactical_side_turns="phases")
COMBATANTS = Ruleset(combat_mode="tactical", tactical_side_turns="combatants")
INDIVIDUAL = Ruleset(combat_mode="tactical", individual_initiative=True)
ORDERINGS = (("phases", PHASES), ("combatants", COMBATANTS), ("individual", INDIVIDUAL))
"""Each ordering of turns a scenario is played under, by the name its run carries."""


# ---------------------------------------------------------------------- the tactical run


class TacticalRun(Run):
    """A scenario in play on the grid, with the probes its script recorded for the test to measure again."""

    def __init__(self, scenario: Scenario, seed: int) -> None:
        super().__init__(scenario, seed)
        self.probes: dict[str, dict] = {}
        self.sent = 0
        self.after: Callable[[], None] | None = None

    def x(self, command):
        """Execute `command`, fail the scenario if the session refuses it, and let the script look at the result."""
        self.sent += 1
        if self.sent > MAX_COMMANDS:
            raise ScenarioFailed("the script sent too many commands")
        result = super().x(command)
        if self.after is not None:
            self.after()
        return result

    # -------------------------------------------------------------------------------- reading the grid

    @property
    def grid(self):
        return self.session.battle.grid

    def tactical(self) -> bool:
        return self.session.mode is SessionMode.TACTICAL

    def square(self, combatant_id: str):
        place = self.grid.positions.get(combatant_id)
        return None if place is None else place.square

    def acting(self) -> tuple[str, ...]:
        """The members who may act now, or none when the battle is over."""
        if not self.tactical():
            return ()
        return self.session.view(Visibility.PLAYER).encounter.tactical.acting

    def foes(self, group_id: str | None = None) -> list[str]:
        """The ids of the living monsters on the field, of one group or of all, in the groups' order."""
        found = []
        for group in self.session.encounter.groups:
            if group_id is not None and group.id != group_id:
                continue
            for monster_id in group.monster_ids:
                creature = self.session.combatant(monster_id)
                if monster_id in self.grid.positions and not has_condition(creature, Condition.DEAD):
                    found.append(monster_id)
        return found

    def members_on_field(self) -> list[str]:
        return [member.id for member in self.session.party.living_members() if member.id in self.grid.positions]

    def next_to(self, a: str, b: str) -> bool:
        here, there = self.square(a), self.square(b)
        return here is not None and there is not None and kernel.adjacent(self.grid.battlefield, here, there)

    def foes_next_to(self, member_id: str) -> list[str]:
        return [foe for foe in self.foes() if self.next_to(member_id, foe)]

    # -------------------------------------------------------------------------------- planning moves

    def plans(self, member_id: str) -> dict:
        """Each square the member may move to now, with the planned path's cost and its squares.

        The preview gives each square the one before it on the path, and a path through a fellow member's square
        goes on through the preview's `pass_through`.
        """
        preview = preview_tactical_turn(self.session, member_id)
        before = {option.square: option.via for option in preview.moves}
        before.update({square: via for square, via in preview.pass_through})
        start = self.square(member_id)
        found = {}
        for option in preview.moves:
            steps = [option.square]
            while steps[-1] != start:
                steps.append(before[steps[-1]])
            found[option.square] = (option.cost, tuple(reversed(steps)))
        return found

    def path(self, member_id: str, goal) -> tuple | None:
        """The planned path from the member's square to `goal`, or `None`."""
        plan = self.plans(member_id).get(goal)
        return None if plan is None else plan[1]

    def reachable(self, member_id: str) -> dict:
        """The squares the member may move to now, each with its cost."""
        return {square: plan[0] for square, plan in self.plans(member_id).items()}

    def move_toward(self, member_id: str, goals) -> bool:
        """Move the member to the cheapest of `goals` it can reach, or as near the nearest goal as it can get."""
        goals = list(goals)
        if not goals:
            return False
        options = self.reachable(member_id)
        reachable = [goal for goal in goals if goal in options]
        if reachable:
            target = min(reachable, key=lambda square: (options[square], square[1], square[0]))
        elif options:
            target = min(
                options,
                key=lambda square: (
                    min(kernel.distance_points(square, goal) for goal in goals),
                    options[square],
                    square[1],
                    square[0],
                ),
            )
            here = self.square(member_id)
            if min(kernel.distance_points(target, goal) for goal in goals) >= min(
                kernel.distance_points(here, goal) for goal in goals
            ):
                return False
        else:
            return False
        path = self.path(member_id, target)
        if path is None or len(path) < 2:
            return False
        self.x(MoveCombatant(character_id=member_id, path=path))
        return True

    def free_squares_next_to(self, combatant_id: str) -> list:
        there = self.square(combatant_id)
        taken = {place.square for place in self.grid.positions.values()}
        field = self.grid.battlefield
        found = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                square = (there[0] + dx, there[1] + dy)
                if square == there or square in taken or not field.in_bounds(square):
                    continue
                if square in set(field.blocked) or not kernel.adjacent(field, there, square):
                    continue
                found.append(square)
        return found

    # -------------------------------------------------------------------------------- actions

    def declare(self, declarations: list[TacticalDeclaration]):
        """Open a round with `declarations`, leaving out any the session turns down for its member.

        A member the script thought could declare may not, by the session's reckoning: one it thought was in melee
        may not be, and one turned to stone can't declare at all. Before it sends the command, the script asks
        `GameSession.preview` whether the session would accept it, and drops the declarations of the members the
        session names.
        """
        declarations = list(declarations)
        for _ in range(len(declarations) + 1):
            command = DeclareTacticalRound(declarations=tuple(declarations))
            rejections = self.session.preview(command)
            if not rejections:
                return self.x(command)
            refused = {rejection.params.get("character") for rejection in rejections}
            kept = [declaration for declaration in declarations if declaration.character_id not in refused]
            if len(kept) == len(declarations):
                break
            declarations = kept
        raise ScenarioFailed("the round's declarations were refused")

    def act(self, member_id: str, action: str, **fields):
        return self.x(TakeTacticalAction(action=TacticalAction(character_id=member_id, action=action, **fields)))

    def end(self, member_id: str | None = None, *, delay: bool = False):
        return self.x(EndTacticalTurn(character_id=member_id, delay=delay))

    def melee(self, member_id: str, *, back_stab: bool = False, prefer: list[str] | None = None) -> bool:
        """Strike a foe next to the member, a back-stab when the preview offers one and `back_stab` is set.

        With `prefer`, the member strikes only one of those foes.
        """
        attacks = [
            option
            for option in preview_tactical_turn(self.session, member_id).attacks
            if option.kind == "melee" and (prefer is None or option.target_id in prefer)
        ]
        if back_stab:
            attacks = [option for option in attacks if option.back_stab == "engaged"]
        if not attacks:
            return False
        option = attacks[0]
        self.act(member_id, "attack", targets=(option.target_id,), weapon_id=option.weapon_id, back_stab=back_stab)
        return True


def players_copies(event_log) -> list[dict]:
    """The players' copy of each event of the log, leaving out the events the players don't get."""
    copies = []
    for entry in event_log:
        copy = player_copy(entry)
        if copy is not None:
            copies.append(copy.model_dump(mode="json") if isinstance(copy, Event) else copy)
    return copies


# ---------------------------------------------------------------------- the milestone: goblins off a corridor


def guardroom() -> Adventure:
    """A corridor running east and west, a guard room off its south side, and a door at the corridor's west end.

    The party stands in the corridor at cell (5, 0), facing the room's wide archway south of cells (5, 0) to (7, 0).
    The wall south of cell (4, 0) stands between the corridor's west part and the room. The room is cells (4, 1) to
    (7, 3), and a passage leaves its east side along row 2, past the field's edge, so the field has an exit there.
    The corridor's west end is a shut door on the west side of cell (4, 0), so the field has a door exit there, and
    the corridor goes on beyond it, where the party flees.
    """
    edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 10) if x != 4}
    edges["4,0:west"] = Edge(kind=EdgeKind.DOOR, door=DoorSpec())
    cells = []
    for x in range(4, 8):
        for y in range(1, 4):
            cells.append((x, y))
            if x > 4:
                edges[f"{x},{y}:west"] = Edge(kind=EdgeKind.OPEN)
            if y > 1:
                edges[f"{x},{y}:north"] = Edge(kind=EdgeKind.OPEN)
    for x in (5, 6, 7):
        edges[f"{x},1:north"] = Edge(kind=EdgeKind.OPEN)
    for x in range(8, 20):
        edges[f"{x},2:west"] = Edge(kind=EdgeKind.OPEN)
    room = AreaSpec(id="guardroom", name="Guard room", cells=tuple(cells))
    level = LevelSpec(number=1, width=20, height=4, entrance=(5, 0), edges=edges, areas=(room,))
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    return Adventure(
        name="Proving ground", town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}), dungeons=(crypt,)
    )


MILESTONE_ROSTER = (
    Member("Hild", "fighter", armour="plate_mail", weapons=("sword",)),
    Member("Wren", "thief", armour="leather", weapons=("dagger",)),
    Member("Odo", "cleric", level=5, armour="chainmail", weapons=("mace",), spells=("cure_light_wounds",) * 2),
    Member("Mabel", "magic_user", level=5, weapons=("dagger",), spells=("fire_ball",)),
)
"""The milestone's party. The fighter's plate makes the party as slow as a goblin, so the goblins can give chase."""

CORRIDOR_ROWS = (0, 1)
"""The rows of squares of the corridor on the guard room's field."""

GOBLIN_REACH_FEET = 25
"""How far a goblin can be from a member and still reach it in a round: a 20' move and a 5' blow."""

FIRE_BALL_AREA = {"radius_feet": 20}
"""The *fire ball*'s sphere, from its page."""


class Milestone:
    """The milestone's script, which keeps what the battle has shown so far."""

    def __init__(self, run: TacticalRun, ordering: str) -> None:
        self.run = run
        self.ordering = ordering
        self.fighter, self.thief, self.cleric, self.mage = (run.id(name) for name in ("Hild", "Wren", "Odo", "Mabel"))
        self.first_group = ""
        self.second_group: str | None = None
        self.fire_ball_cast = False
        self.disrupted = False
        self.delayed = False
        self.refused = False
        self.door: list = []

    # -------------------------------------------------------------------------------- what the log shows

    def seen(self, **fields) -> bool:
        return bool(events_of(serialize_events(self.run.session.event_log), **fields))

    def broke(self) -> bool:
        return self.seen(code="combat.morale.broke", subject=self.first_group)

    def first_group_left(self) -> bool:
        group = next(group for group in self.run.session.encounter.groups if group.id == self.first_group)
        return any(
            self.seen(code="tactical.combatant.left", combatant_id=monster_id) for monster_id in group.monster_ids
        )

    def fleeing(self) -> bool:
        return self.second_group is not None and self.first_group_left()

    # -------------------------------------------------------------------------------- the play

    def play(self) -> None:
        run = self.run
        run.outfit(light=True)
        # The fighter and the cleric stand in front, two abreast, and the thief and the magic-user behind them.
        run.x(ReorderParty(order=(self.fighter, self.cleric, self.thief, self.mage)))
        run.x(SetPartyColumns(columns=2))
        run.x(TurnParty(facing=Direction.SOUTH))
        run.spawn("goblin", 6, 30)
        self.first_group = run.group(0)
        self.door_squares()
        run.after = self.after_command
        run.checkpoint("opened")
        while run.tactical():
            if run.grid.round is None:
                self.declare()
                continue
            acting = [member for member in run.acting() if member in run.members_on_field()]
            if not acting:
                run.end()
                continue
            if self.ordering == "phases":
                self.side_turn(acting)
            else:
                self.turn(acting[0])
        run.checkpoint("fled")
        while run.session.mode is SessionMode.ENCOUNTER and run.session.encounter.pursuit is not None:
            # The goblins give chase, and the party keeps running until the chase ends.
            run.x(Wait())

    def after_command(self) -> None:
        run = self.run
        if self.second_group is None and run.tactical() and self.broke():
            # The first group broke, so a second band of goblins comes up, the band the party flees from.
            self.second_group = ""
            run.x(SpawnMonsters(template_id="goblin", count_fixed=3, distance_feet=30, aware=True, party_aware=True))
            self.second_group = run.session.encounter.groups[-1].id
            run.checkpoint("second_band")

    def declare(self) -> None:
        run = self.run
        declarations = []
        if not self.fire_ball_cast and run.foes() and not self.fleeing():
            declarations.append(TacticalDeclaration(character_id=self.mage, spell_id="fire_ball"))
        cleric = run.session.member(self.cleric)
        holds_cure = any(copy.spell_id == "cure_light_wounds" for copy in cleric.memorized_spells)
        if not self.disrupted and holds_cure and not self.fleeing() and self.near(self.cleric):
            # The cleric starts a spell with goblins close enough to reach him first, until one does.
            declarations.append(TacticalDeclaration(character_id=self.cleric, spell_id="cure_light_wounds"))
        if self.fleeing():
            # A member next to a goblin turns and runs, the only way to break off from it.
            for member in run.members_on_field():
                if run.foes_next_to(member):
                    declarations.append(TacticalDeclaration(character_id=member, move="retreat"))
        run.declare(declarations)
        run.checkpoints.setdefault("first_round", len(run.session.command_log))

    # -------------------------------------------------------------------------------- side turns by phases

    def side_turn(self, acting: list[str]) -> None:
        """The party's turn under `"phases"`: every move, then the spells, then the blows, then the turns' ends."""
        run = self.run
        if self.fleeing():
            self.flee_side(acting)
            return
        for member in acting:
            self.move_step(member)
        for member in acting:
            if member in run.acting():
                self.spell_step(member)
        spare = self.spare_step(acting)
        for member in (self.fighter, self.thief, self.cleric):
            if member in acting and member in run.acting():
                struck = self.blow_step(member)
                if struck and spare is not None and not self.refused:
                    # After the side's first attack the movement phase is over, so a move is refused at no cost.
                    run.refuse(MoveCombatant(character_id=spare[0], path=spare[1]))
                    self.refused = True
        if run.tactical() and run.grid.round is not None:
            for member in run.acting():
                if run.tactical() and run.grid.round is not None and member in run.acting():
                    run.end(member)

    def spare_step(self, acting: list[str]):
        """A one-step move some member could still make now, for the refusal after the side's first attack."""
        run = self.run
        for member in acting:
            options = run.reachable(member)
            here = run.square(member)
            for square in sorted(options, key=lambda found: (options[found], found[1], found[0])):
                if kernel.distance_points(here, square) <= kernel.STRAIGHT_STEP_COST:
                    return member, (here, square)
        return None

    def flee_side(self, acting: list[str]) -> None:
        run = self.run
        for member in self.flee_order(acting):
            if run.tactical() and run.grid.round is not None and member in run.acting():
                self.flee_step(member)
        if run.tactical() and run.grid.round is not None:
            for member in run.acting():
                if run.tactical() and run.grid.round is not None and member in run.acting():
                    run.end(member)

    # -------------------------------------------------------------------------------- one member's turn

    def turn(self, member: str) -> None:
        run = self.run
        if self.ordering == "individual" and not self.delayed and member == self.cleric:
            # Under individual initiative the cleric waits for the others once, so the goblins come at him first.
            run.end(member, delay=True)
            self.delayed = True
            return
        if self.ordering == "combatants" and not self.refused:
            self.refuse_out_of_turn(member)
        if self.fleeing():
            self.flee_step(member)
        else:
            self.move_step(member)
            if member in run.acting():
                self.spell_step(member)
            if member in run.acting():
                self.blow_step(member)
        if run.tactical() and run.grid.round is not None and member in run.acting():
            run.end(member)

    def refuse_out_of_turn(self, member: str) -> None:
        """Under `"combatants"`, another member can't start while this member's turn is under way."""
        run = self.run
        if not self.stepped(member):
            return
        for other in run.members_on_field():
            if other == member or other in run.grid.round.finished:
                continue
            here = run.square(other)
            free = run.free_squares_next_to(other)
            if free:
                run.refuse(MoveCombatant(character_id=other, path=(here, free[0])))
                self.refused = True
                return

    def stepped(self, member: str) -> bool:
        """Take the member's move now, so its turn is under way, and say whether it moved."""
        before = self.run.square(member)
        self.move_step(member)
        return self.run.square(member) != before

    def move_step(self, member: str) -> None:
        run = self.run
        if member not in run.acting() or run.grid.round is None:
            return
        declaration = run.grid.round.declarations.get(member)
        if declaration is not None and declaration.spell_id is not None:
            return  # a caster stands still to cast
        if run.foes_next_to(member) and member != self.thief:
            return
        if member == self.mage:
            return  # the magic-user keeps back
        foes = [foe for foe in run.foes(self.first_group) if not self.running(foe)] or run.foes()
        if member == self.thief:
            goals = self.rear_squares(foes)
            if goals:
                run.move_toward(member, goals)
            return
        # The fighter and the cleric hold the corridor at the archway, so the way to the door stays short.
        goals = [square for foe in foes for square in run.free_squares_next_to(foe) if square[1] in CORRIDOR_ROWS]
        run.move_toward(member, goals)

    def near(self, member: str) -> bool:
        """Whether a goblin that stands its ground is within a round's move of the member."""
        run = self.run
        here = run.square(member)
        if here is None:
            return False
        return any(
            kernel.distance_feet(here, run.square(foe)) <= GOBLIN_REACH_FEET
            for foe in run.foes()
            if not self.running(foe)
        )

    def running(self, monster_id: str) -> bool:
        group = next(group for group in self.run.session.encounter.groups if monster_id in group.monster_ids)
        return group.fleeing

    def rear_squares(self, foes: list[str]) -> list:
        """The free squares in the rear arc of each foe that the fighter or the cleric stands next to."""
        run = self.run
        found = []
        for foe in foes:
            if not (run.next_to(foe, self.fighter) or run.next_to(foe, self.cleric)):
                continue
            place = run.grid.positions[foe]
            for square in run.free_squares_next_to(foe):
                if kernel.in_rear_arc(place.square, place.facing, square):
                    found.append(square)
        return found

    def spell_step(self, member: str) -> None:
        run = self.run
        declaration = run.grid.round.declarations.get(member)
        if declaration is None or declaration.spell_id is None or member in run.grid.round.disrupted:
            if member in run.grid.round.disrupted:
                self.disrupted = True
            return
        if declaration.spell_id == "cure_light_wounds":
            # The cleric casts only on a wound. Unhurt, he lets the turn pass with the spell still in hand.
            cleric = run.session.member(member)
            if cleric.current_hp < cleric.max_hp:
                run.act(member, "cast", spell_id="cure_light_wounds", spell_mode="heal", targets=(member,))
            return
        aim = self.fire_ball_aim()
        if aim is None:
            return
        index = len(run.session.command_log)
        covered, caught, spared = aim
        run.act(member, "cast", spell_id="fire_ball", spell_mode="damage", aim=covered[0])
        self.fire_ball_cast = True
        run.probes["fire_ball"] = {
            "replay_to": index,
            "caster": member,
            "aim": list(covered[0]),
            "caught": sorted(caught),
            "spared": sorted(spared),
        }

    def fire_ball_aim(self):
        """The best aim for the *fire ball*: the most goblins, no member, and a goblin on the field left out.

        The aim is any open square the magic-user has a line of sight to, and the area is the kernel's sphere, so a
        wall shields what lies behind it. Returns the aim with its area first, the ids it catches, and the goblins it
        spares, or `None` when no aim catches two goblins and spares one.
        """
        run = self.run
        field = run.grid.battlefield
        here = run.square(self.mage)
        best = None
        blocked = set(field.blocked)
        squares = [
            (x, y)
            for x in range(field.origin[0], field.origin[0] + field.width)
            for y in range(field.origin[1], field.origin[1] + field.height)
            if (x, y) not in blocked
        ]
        for aim in squares:
            if not kernel.has_line_of_sight(field, here, aim):
                continue
            covered = set(kernel.area_squares(field, "sphere", FIRE_BALL_AREA, aim))
            caught = {key for key, place in run.grid.positions.items() if place.square in covered}
            caught = {key for key in caught if not has_condition(run.session.combatant(key), Condition.DEAD)}
            if any(run.session.member(key) is not None for key in caught if key.startswith("character-")):
                continue
            spared = [other for other in run.foes() if other not in caught]
            if len(caught) < 2 or not spared:
                continue
            key = (-len(caught), aim[1], aim[0])
            if best is None or key < best[0]:
                best = (key, ([aim, *sorted(covered - {aim})], caught, spared))
        return None if best is None else best[1]

    def blow_step(self, member: str) -> bool:
        run = self.run
        if member == self.mage or member not in run.acting():
            return False
        declaration = run.grid.round.declarations.get(member)
        if declaration is not None and declaration.spell_id is not None:
            return False
        # Nobody strikes a goblin that runs, so the ones that broke get away by the exit.
        standing = [foe for foe in run.foes() if not self.running(foe)]
        if member == self.thief:
            return run.melee(member, back_stab=True, prefer=standing) or run.melee(member, prefer=standing)
        # The fighter goes first for the goblin the thief stands behind, so the thief's blow is a back-stab.
        stalked = [foe for foe in self.stalked() if foe in standing]
        return run.melee(member, prefer=stalked) or run.melee(member, prefer=standing)

    def stalked(self) -> list[str]:
        """The goblins next to the thief with the thief in their rear arc."""
        run = self.run
        here = run.square(self.thief)
        found = []
        for foe in run.foes_next_to(self.thief):
            place = run.grid.positions[foe]
            if here is not None and kernel.in_rear_arc(place.square, place.facing, here):
                found.append(foe)
        return found

    # -------------------------------------------------------------------------------- the flight

    def door_squares(self) -> list:
        """The squares inside the door at the corridor's west end, read when the field is built."""
        if not self.door:
            door = self.run.grid.field.door_exits[0]
            self.door = [(int(ref.split(",")[0]), int(ref.split(",")[1].split(":")[0])) for ref in door.square_edges]
        return self.door

    def flee_order(self, acting: list[str]) -> list[str]:
        """The member who opens the door first, then the rest."""
        opener = self.opener(acting)
        return [opener, *(member for member in acting if member != opener)] if opener else acting

    def opener(self, acting: list[str]) -> str | None:
        for member in acting:
            options = preview_tactical_turn(self.run.session, member).doors
            if any(option.action == "open_door" for option in options):
                return member
        return None

    def flee_step(self, member: str) -> None:
        run = self.run
        preview = preview_tactical_turn(run.session, member)
        opening = [option for option in preview.doors if option.action == "open_door"]
        if opening:
            run.act(member, "open_door", door_side=opening[0].door_side)
            return
        if preview.exits:
            option = preview.exits[0]
            path = run.path(member, option.square) if option.square != run.square(member) else (option.square,)
            if path is not None:
                run.x(MoveCombatant(character_id=member, path=path, exit=option.exit))
                return
        run.move_toward(member, self.door_squares())


def milestone_beats(ordering: str) -> dict[str, Beat]:
    """The moments the milestone asserts from the golden's events, with the ordering's own."""
    beats: dict[str, Beat] = {
        "the field is built from the map": lambda golden: bool(
            events_of(golden["event_log"], code="tactical.field.derived")
        ),
        "the fighter strikes": lambda golden: bool(
            events_of(golden["event_log"], event_type="attack_rolled", attacker_id="character-0001")
        ),
        "the thief back-stabs from the rear arc": lambda golden: bool(
            events_of(golden["event_log"], event_type="attack_rolled", attacker_id="character-0002", back_stab=True)
        ),
        "a fire ball catches by geometry and spares a goblin": fire_ball_beat,
        "a declared caster who is hit loses the spell": lambda golden: bool(
            events_of(golden["event_log"], code="magic.cast.disrupted", caster_id="character-0003")
        ),
        "a group fails morale": lambda golden: bool(events_of(golden["event_log"], code="combat.morale.broke")),
        "a goblin that broke leaves by an exit": goblin_left_beat,
        "a member opens the door": lambda golden: (
            any(
                entry["command_type"] == "take_tactical_action" and entry["action"]["action"] == "open_door"
                for entry in golden["command_log"]
            )
            and bool(events_of(golden["event_log"], code="exploration.door.opened"))
        ),
        "the party flees into a pursuit": lambda golden: (
            bool(events_of(golden["event_log"], code="battle.ended.fled"))
            and bool(events_of(golden["event_log"], code="encounter.pursuit.round"))
        ),
    }
    if ordering == "phases":
        beats["a move after the side's first attack is refused"] = refused_beat("tactical.phase.passed")
    if ordering == "combatants":
        beats["a second member can't start during the first member's turn"] = refused_beat("tactical.turn.not_yours")
    if ordering == "individual":
        beats["a member delays"] = lambda golden: bool(events_of(golden["event_log"], code="tactical.turn.delayed"))
    return beats


def fire_ball_beat(golden: dict) -> bool:
    """The *fire ball* made a save for each creature on its squares and none for a goblin it spared."""
    probe = golden["probes"].get("fire_ball")
    if probe is None:
        return False
    saves = {event["target_id"] for event in events_of(golden["event_log"], event_type="saving_throw_rolled")}
    return set(probe["caught"]) <= saves and bool(probe["spared"]) and len(probe["caught"]) >= 2


def goblin_left_beat(golden: dict) -> bool:
    broke = events_of(golden["event_log"], code="combat.morale.broke")
    left = {event.get("combatant_id") for event in events_of(golden["event_log"], code="tactical.combatant.left")}
    return bool(broke) and any(monster_id.startswith("monster-") for monster_id in left if monster_id)


def refused_beat(code_name: str) -> Beat:
    return lambda golden: any(
        rejection["code"] == code_name for refusal in golden["refusals"] for rejection in refusal["rejections"]
    )


MILESTONE_SEEDS = {"phases": 22, "combatants": 22, "individual": 22}
"""The seed of each ordering's milestone run. Seed 22 is the first that reaches every beat under each ordering. Under
seeds 0 to 21 the goblins most often never hit the cleric while he holds his spell, and next most often no goblin
stands with its back to the thief after the fighter's blow."""


def milestone(ordering: str, ruleset: Ruleset) -> Scenario:
    return Scenario(
        name=f"milestone_{ordering}",
        seed=MILESTONE_SEEDS[ordering],
        roster=MILESTONE_ROSTER,
        play=lambda run: Milestone(run, ordering).play(),
        beats=milestone_beats(ordering),
        adventure=guardroom,
        ruleset=ruleset,
    )


# ---------------------------------------------------------------------- the monsters: breath, gaze, NPCs, and a troll


def arena() -> Adventure:
    """One level: a room six cells wide and three deep, which the party enters at its west end."""
    cells = [(x, y) for x in range(6) for y in range(3)]
    edges = {}
    for x, y in cells:
        if x > 0:
            edges[f"{x},{y}:west"] = Edge(kind=EdgeKind.OPEN)
        if y > 0:
            edges[f"{x},{y}:north"] = Edge(kind=EdgeKind.OPEN)
    room = AreaSpec(id="arena", name="Arena", cells=tuple(cells))
    level = LevelSpec(number=1, width=6, height=3, entrance=(0, 1), edges=edges, areas=(room,))
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    return Adventure(
        name="Proving ground", town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}), dungeons=(crypt,)
    )


MONSTERS_ROSTER = (
    Member("Hild", "fighter", level=10, hp=150, armour="plate_mail", weapons=("sword",)),
    Member("Osric", "fighter", level=10, hp=150, armour="plate_mail", weapons=("sword",), carried=(("mirror", 1),)),
    Member("Brakk", "fighter", level=10, hp=150, armour="plate_mail", weapons=("sword",)),
    Member("Tam", "cleric", level=10, hp=150, armour="plate_mail", weapons=("mace",)),
)
"""The party that meets the monsters: four 10th-level members, tough enough to live through every battle. Hild
carries the lit torch that burns the troll, and Osric carries a mirror against the basilisk."""


class Monsters:
    """The monsters' script: four battles in one room, each ended once it has shown its rule."""

    def __init__(self, run: TacticalRun, ordering: str) -> None:
        self.run = run
        self.ordering = ordering
        self.hild, self.osric, self.brakk, self.tam = (run.id(name) for name in ("Hild", "Osric", "Brakk", "Tam"))
        self.defenses: dict[str, str] = {}
        self.burned = False

    def play(self) -> None:
        run = self.run
        run.outfit(light=True)
        run.x(TurnParty(facing=Direction.EAST))
        run.after = self.after_command
        self.npcs()
        self.dragon()
        self.trolls()
        self.basilisk()

    # -------------------------------------------------------------------------------- the battles

    def npcs(self) -> None:
        """An expert NPC band that won't break, until one of its casters has declared a spell and cast it."""
        run = self.run
        run.x(SpawnNpcParty(party_kind="expert", count_fixed=6, distance_feet=50))
        run.x(SetGroupMorale(group_id=run.group(), score=12))
        if run.session.mode is SessionMode.ENCOUNTER:
            run.x(EngageBattle())
        run.checkpoint("npcs")
        self.fight(lambda: self.seen_npc_cast(), hold=True)
        self.close()

    def dragon(self) -> None:
        """A black dragon, whose acid runs in a line, until it has breathed."""
        run = self.run
        run.spawn("black_dragon", 1, 40)
        run.x(SetGroupMorale(group_id=run.group(), score=12))
        run.checkpoint("dragon")
        self.fight(lambda: "breath" in run.probes, hold=True)
        self.close()

    def trolls(self) -> None:
        """Two trolls, until one has fallen and Hild has burned its body with her torch."""
        run = self.run
        run.spawn("troll", 2, 10)
        run.x(SetGroupMorale(group_id=run.group(), score=12))
        run.checkpoint("trolls")
        self.fight(lambda: self.burned)
        self.close()

    def basilisk(self) -> None:
        """A basilisk next to the party: Hild averts her eyes, Osric fights by his mirror, and Brakk meets it."""
        run = self.run
        self.defenses = {self.hild: "avert_eyes", self.osric: "mirror"}
        run.spawn("basilisk", 1, 5)
        run.x(SetGroupMorale(group_id=run.group(), score=12))
        run.checkpoint("basilisk")
        self.fight(lambda: self.seen_gaze(), rounds_after=1)
        self.close()

    def close(self) -> None:
        if self.run.tactical():
            self.run.x(EndEncounter(outcome="departed"))

    # -------------------------------------------------------------------------------- what the log shows

    def seen_npc_cast(self) -> bool:
        log = serialize_events(self.run.session.event_log)
        declared = {event["caster_id"] for event in events_of(log, code="battle.spell.declared")}
        return any(
            event["caster_id"] in declared and event["caster_id"].startswith("npc-")
            for event in events_of(log, code="magic.cast.cast")
        )

    def seen_gaze(self) -> bool:
        return bool(gaze_saves(serialize_events(self.run.session.event_log)))

    def after_command(self) -> None:
        """Record the dragon's breath, the first time it comes, as a probe the test measures again."""
        run = self.run
        if "breath" in run.probes or not run.tactical():
            return
        events = serialize_events(run.session.event_log)
        saved = {
            event["target_id"]
            for event in events_of(events, event_type="saving_throw_rolled")
            if event.get("category") == "breath"
        }
        if not saved:
            return
        dragon = next(
            monster_id
            for group in run.session.encounter.groups
            for monster_id in group.monster_ids
            if run.session.combatant(monster_id).template.ability("breath_weapon") is not None
        )
        params = dict(run.session.combatant(dragon).template.ability("breath_weapon").params)
        here = run.square(dragon)
        for member in run.members_on_field():
            aim = run.square(member)
            covered = set(kernel.area_squares(run.grid.battlefield, params["shape"], params, here, aim)) - {here}
            caught = {key for key, place in run.grid.positions.items() if place.square in covered}
            if caught == saved:
                run.probes["breath"] = {
                    "replay_to": len(run.session.command_log),
                    "breather": dragon,
                    "from": list(here),
                    "aim": list(aim),
                    "caught": sorted(caught),
                    "left_out": sorted(set(run.members_on_field()) - caught),
                }
                return
        raise ScenarioFailed("no aim at a member reproduces the creatures the breath caught")

    # -------------------------------------------------------------------------------- the fighting

    def fight(self, done: Callable[[], bool], *, hold: bool = False, rounds_after: int = 0) -> None:
        """Fight round after round until `done` says the battle has shown its rule, then `rounds_after` more.

        With `hold`, the members stand where they are and strike only what comes to them, so the NPCs and the dragon
        use what they have from a distance.
        """
        run = self.run
        rounds = 0
        while run.tactical():
            if done():
                if rounds_after == 0:
                    return
                rounds_after -= 1
            if rounds > 30:
                raise ScenarioFailed("the battle went on too long")
            rounds += 1
            self.declare()
            while run.tactical() and run.grid.round is not None:
                acting = [member for member in run.acting() if member in run.members_on_field()]
                if not acting:
                    run.end()
                    continue
                if self.ordering == "phases":
                    for member in acting:
                        self.step(member, hold=hold)
                    for member in acting:
                        if member in run.acting():
                            self.strike(member)
                    for member in acting:
                        if member in run.acting():
                            run.end(member)
                else:
                    member = acting[0]
                    self.step(member, hold=hold)
                    if member in run.acting():
                        self.strike(member)
                    if member in run.acting():
                        run.end(member)

    def declare(self) -> None:
        run = self.run
        run.declare(
            [
                TacticalDeclaration(character_id=member, gaze_defense=defense)
                for member, defense in self.defenses.items()
                if member in run.members_on_field()
            ]
        )

    def bodies(self) -> dict[str, tuple[int, int]]:
        view = self.run.session.view(Visibility.PLAYER).encounter.tactical
        return {body.id: body.square for body in view.bodies}

    def standing(self) -> list[str]:
        bodies = self.bodies()
        return [foe for foe in self.run.foes() if foe not in bodies]

    def step(self, member: str, *, hold: bool) -> None:
        run = self.run
        if member not in run.acting():
            return
        bodies = self.bodies()
        if member == self.hild and bodies and not self.burned:
            body = next(iter(bodies.values()))
            here = run.square(member)
            if not kernel.adjacent(run.grid.battlefield, here, body):
                taken = {place.square for key, place in run.grid.positions.items() if key not in bodies}
                goals = [
                    (body[0] + dx, body[1] + dy)
                    for dx in (-1, 0, 1)
                    for dy in (-1, 0, 1)
                    if (dx, dy) != (0, 0) and (body[0] + dx, body[1] + dy) not in taken
                ]
                run.move_toward(member, goals)
            return
        if hold or any(foe in self.standing() for foe in run.foes_next_to(member)):
            return
        goals = [square for foe in self.standing() for square in run.free_squares_next_to(foe)]
        run.move_toward(member, goals)

    def strike(self, member: str) -> None:
        run = self.run
        bodies = self.bodies()
        if member == self.hild and bodies and not self.burned:
            for body, square in bodies.items():
                if kernel.adjacent(run.grid.battlefield, run.square(member), square):
                    # Fire keeps a fallen troll from rising, so Hild puts her torch to its body.
                    run.act(member, "attack", targets=(body,), weapon_id="torch")
                    self.burned = True
                    return
        run.melee(member, prefer=self.standing())


def monsters_beats(ordering: str) -> dict[str, Beat]:
    """The moments the monsters' scenario asserts from the golden's events."""
    return {
        "an NPC adventurer declares a spell and casts it": npc_cast_beat,
        "a breath is placed by geometry": breath_beat,
        "a fallen troll's body is burned": lambda golden: (
            any(
                event["character_id"] == "character-0001"
                for event in events_of(golden["event_log"], code="battle.fallen.struck")
            )
            and any(
                "fire" in event["keys"] and event["non_regenerable"]
                for event in events_of(golden["event_log"], event_type="damage_dealt")
                if event["attacker_id"] == "character-0001"
            )
        ),
        "a gaze is met with a declared defense": gaze_beat,
    }


def npc_cast_beat(golden: dict) -> bool:
    declared = {
        event["caster_id"]
        for event in events_of(golden["event_log"], code="battle.spell.declared")
        if event["caster_id"].startswith("npc-")
    }
    return any(event["caster_id"] in declared for event in events_of(golden["event_log"], code="magic.cast.cast"))


def breath_beat(golden: dict) -> bool:
    probe = golden["probes"].get("breath")
    return probe is not None and bool(probe["caught"]) and bool(probe["left_out"])


def gaze_saves(event_log: list[dict]) -> set[str]:
    """The members who saved against a gaze: the saves versus paralysis at the start of a monster's turn, before it
    moves or attacks, which is when the gazer's eyes reach the members next to it."""
    saved: set[str] = set()
    turn_start = False
    for event in event_log:
        if event.get("code") == "tactical.turn.started":
            turn_start = str(event.get("combatant_id", "")).startswith("monster-")
            continue
        if event.get("event_type") == "saving_throw_rolled":
            if turn_start and event.get("category") == "paralysis":
                saved.add(event["target_id"])
            continue
        if event.get("event_type") in {"attack_rolled", "combatant_moved"}:
            turn_start = False
    return saved


def gaze_beat(golden: dict) -> bool:
    """The gaze reached a member who met it, and passed by Hild, who averted her eyes, and Osric, with his mirror.

    Hild's averted eyes cost her 4 on her attack, so a blow of hers at that penalty shows the defense in force.
    """
    met = gaze_saves(golden["event_log"])
    averted = [
        event
        for event in events_of(golden["event_log"], event_type="attack_rolled", attacker_id="character-0001")
        if event["modifier"] == -4
    ]
    return bool(met) and not met & {"character-0001", "character-0002"} and bool(averted)


MONSTERS_SEEDS = {"phases": 0, "combatants": 0, "individual": 2}
"""The seed of each ordering's run of the monsters' scenario, the first that reaches every beat: an NPC cleric
declares a cure and casts it, the dragon's line of acid catches Hild alone, a troll falls while the other still
fights, and the basilisk's gaze meets Brakk while Hild averts her eyes. Under the individual ordering, seed 0 leaves
the fallen troll's body unburned."""


def monsters(ordering: str, ruleset: Ruleset) -> Scenario:
    return Scenario(
        name=f"monsters_{ordering}",
        seed=MONSTERS_SEEDS[ordering],
        roster=MONSTERS_ROSTER,
        play=lambda run: Monsters(run, ordering).play(),
        beats=monsters_beats(ordering),
        adventure=arena,
        ruleset=ruleset,
    )


# ---------------------------------------------------------------------- writing the goldens


THEMES: dict[str, tuple[Scenario, ...]] = {
    **{f"phase20_tactical_milestone_{name}": (milestone(name, ruleset),) for name, ruleset in ORDERINGS},
    **{f"phase20_tactical_monsters_{name}": (monsters(name, ruleset),) for name, ruleset in ORDERINGS},
}
"""Each golden file's stem and the run it holds. Each run has a file of its own, so that no file grows past the size
of the largest golden of an abstract battle."""


def run_scenario(scenario: Scenario, seed: int | None = None) -> tuple[TacticalRun, dict]:
    """Play `scenario` from its seed, or from `seed`, check that it reached every beat, and return its golden entry.

    Raises:
        ScenarioFailed: If the script can't go on from the state the dice made, or a beat is missing.
    """
    run = TacticalRun(scenario, scenario.seed if seed is None else seed)
    scenario.play(run)
    if run.tactical():
        raise ScenarioFailed("the script ended with the battle still running")
    run.checkpoint("end")
    session = run.session
    golden = {
        "master_seed": session.master_seed,
        "adventure": scenario.adventure.__name__,
        "ruleset": scenario.ruleset.model_dump(mode="json"),
        "beats": sorted(scenario.beats),
        "party_document": run.party_document,
        "checkpoints": run.checkpoints,
        "refusals": run.refusals,
        "probes": run.probes,
        "command_log": [command.model_dump(mode="json") for command in session.command_log],
        "event_log": serialize_events(session.event_log),
        "player_event_log": players_copies(session.event_log),
        "transcript": [format_message(entry) for entry in session.event_log if isinstance(entry, Event)],
        "final_stream_states": {
            key: state.model_dump(mode="json") for key, state in session.streams.export_states().items()
        },
        "final_clock_rounds": session.clock.rounds,
        "final_mode": session.mode.value,
        "final_party": final_party(session),
        "final_state_sha256": state_hash(session),
    }
    missing = missing_beats(scenario.beats, golden)
    if missing:
        raise ScenarioFailed(f"missing beats: {missing}")
    return run, golden


def state_hash(session) -> str:
    """The SHA-256 of the session's whole state without its event log, which the golden stores in full already."""
    state = session_state(session, include_event_log=False)
    del state["run"]["opening"]  # It names the engine that took it, which a golden leaves out.
    state = json.dumps(state, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(state.encode("utf-8")).hexdigest()


def golden_path(theme: str) -> Path:
    return GOLDEN_DIR / f"{theme}.json"


def search(name: str, start: int = 0, stop: int = 500) -> int:
    """The first seed from `start` at which the run called `name` reaches every beat."""
    scenario = next(scenario for scenarios in THEMES.values() for scenario in scenarios if scenario.name == name)
    for seed in range(start, stop):
        try:
            run_scenario(scenario, seed)
        except Exception as reason:  # noqa: BLE001 - a search reports every way a seed fails and goes on
            print(f"seed {seed}: {type(reason).__name__}: {reason}")
            continue
        return seed
    raise SystemExit(f"no seed in [{start}, {stop}) reached every beat of {name}")


def main(argv: list[str]) -> None:
    if argv[:1] == ["--search"]:
        start = int(argv[2]) if len(argv) > 2 else 0
        print(f"seed {search(argv[1], start)} reaches every beat of {argv[1]}")
        return
    for theme in argv or list(THEMES):
        golden = {"scenarios": {scenario.name: run_scenario(scenario)[1] for scenario in THEMES[theme]}}
        path = golden_path(theme)
        path.write_text(json.dumps(golden, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"wrote {path} ({len(golden['scenarios'])} runs)")


if __name__ == "__main__":
    main(sys.argv[1:])

"""Shared setup for the phase 20 goldens, the characterization of the abstract battle.

A `Scenario` is one whole battle: the roster, the adventure, the ruleset, the master seed, the script that plays
it, and the beats that show it reached the rule it is there for. A `Run` is a scenario in play. Its helpers outfit
the party by command, spawn monsters, and resolve rounds, so everything a script does lands in the session's
command log, and `replay_game` can rebuild the battle from the seed and that log alone.

`generate_phase20_goldens.py` holds the scenarios and writes the golden files, and `test_phase20_goldens.py`
replays them.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from osrlib.core.abilities import AbilityScore
from osrlib.core.character import Character, party_to_document
from osrlib.core.combat import incapacitated
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import Visibility
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MemorizedSpell, SpellCatalog, SpellTemplate, memorize_spells
from osrlib.core.tables import ReactionResult
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.battle import MELEE_RANGE_FEET, BattleCandidate, preview_battle_round
from osrlib.crawl.commands import (
    BattleDeclaration,
    Command,
    CommandResult,
    EngageBattle,
    EnterDungeon,
    EquipItem,
    GrantItem,
    LightSource,
    ResolveBattleRound,
    SessionMode,
    SpawnMonsters,
)
from osrlib.crawl.dungeon import AreaSpec, DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.data import load_classes, load_spells

MAX_ROUNDS = 30
"""The most rounds a scenario's battle may run before the scenario counts as stuck."""


class ScenarioFailed(Exception):
    """A scenario's script found the session in a state it doesn't handle, usually because of the seed."""


# ---------------------------------------------------------------------- the world


def corridor(light: str = "dark") -> Adventure:
    """One level: a 10' corridor 150' long, so the formation is two wide. `light` is the level's light.

    The party enters at the west end, where it sees 140' down the corridor, so a group spawned at any distance up to
    140' opens there.
    """
    edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 15)}
    level = LevelSpec(number=1, width=15, height=1, entrance=(0, 0), edges=edges, light=light)
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    return Adventure(
        name="Proving ground", town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}), dungeons=(crypt,)
    )


def hall() -> Adventure:
    """One level: a room two cells deep and 150' long, so the formation is four wide.

    The party enters at the room's west end, where it sees 140' down the room, so a group spawned at any distance up
    to 140' opens there.
    """
    edges = {f"{x},{y}:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 15) for y in (0, 1)}
    edges.update({f"{x},1:north": Edge(kind=EdgeKind.OPEN) for x in range(15)})
    room = AreaSpec(id="hall", name="Hall", cells=tuple((x, y) for y in (0, 1) for x in range(15)))
    level = LevelSpec(number=1, width=15, height=2, entrance=(0, 0), edges=edges, areas=(room,))
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    return Adventure(
        name="Proving ground", town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}), dungeons=(crypt,)
    )


# ---------------------------------------------------------------------- the party


@dataclass(frozen=True)
class Member:
    """One party member as a scenario wants them: class, level, hit points, gear, and memorized spells.

    Every ability score is 10, so no score modifier touches a roll, unless `scores` names one.
    """

    name: str
    class_id: str
    level: int = 3
    hp: int = 60
    armour: str | None = None
    weapons: tuple[str, ...] = ()
    carried: tuple[tuple[str, int], ...] = ()
    spells: tuple[str, ...] = ()
    scores: tuple[tuple[str, int], ...] = ()


def build_members(roster: Iterable[Member], bundled: tuple[SpellTemplate, ...] = ()) -> list[Character]:
    """The roster as characters, with each member's spells memorized before the session opens.

    A member can memorize a spell from the built-in catalog or one of the `bundled` spells an adventure carries.
    """
    catalog = SpellCatalog(spells=(*load_spells().spells, *bundled)) if bundled else load_spells()
    characters = []
    for spec in roster:
        definition = load_classes().get(spec.class_id)
        scores = {ability: 10 for ability in AbilityScore}
        for ability, value in spec.scores:
            scores[AbilityScore(ability)] = value
        character = Character(
            name=spec.name,
            class_id=spec.class_id,
            race=definition.race,
            level=spec.level,
            xp=definition.row(spec.level).xp,
            scores=scores,
            alignment="lawful",
            max_hp=spec.hp,
            current_hp=spec.hp,
        )
        if spec.spells:
            if definition.id in ("magic_user", "elf"):
                character.spell_book = tuple(dict.fromkeys(spec.spells))
            prepared = [MemorizedSpell(spell_id=spell_id) for spell_id in spec.spells]
            if not memorize_spells(character, definition, catalog, prepared).accepted:
                raise ValueError(f"{spec.name} can't memorize {spec.spells}")
        characters.append(character)
    return characters


# ---------------------------------------------------------------------- beats


def events_of(events: list[dict], **fields) -> list[dict]:
    """The event dicts whose fields equal every one of `fields`."""
    return [event for event in events if all(event.get(key) == value for key, value in fields.items())]


Beat = Callable[[dict], bool]
"""A check over a scenario's golden entry, true when the scenario reached what the beat names.

The entry has the `event_log` and `command_log` as JSON dicts, the `final_party` as the members' dumps, and the
`refusals` and `previews` that `Run.refuse` and `Run.preview` recorded.
"""


def has(**fields) -> Beat:
    """A beat: some event has every one of `fields`."""
    return lambda golden: bool(events_of(golden["event_log"], **fields))


def code(name: str) -> Beat:
    """A beat: some event has the code `name`."""
    return has(code=name)


def serialize_events(event_log) -> list[dict]:
    return [entry if isinstance(entry, dict) else entry.model_dump(mode="json") for entry in event_log]


def missing_beats(beats: dict[str, Beat], golden: dict) -> list[str]:
    """The names of the beats that `golden`, a scenario's golden entry, doesn't reach."""
    return [name for name, check in beats.items() if not check(golden)]


# ---------------------------------------------------------------------- the run


@dataclass(frozen=True)
class Scenario:
    """One whole battle: who fights, where, under which ruleset, from which seed, and the script that plays it.

    `play` drives the session through a `Run`. `beats` maps each beat's name to a check over the golden's event
    dicts, and every check must pass for the scenario to count.
    """

    name: str
    seed: int
    roster: tuple[Member, ...]
    play: Callable[[Run], None]
    beats: dict[str, Beat]
    adventure: Callable[[], Adventure] = corridor
    ruleset: Ruleset = field(default_factory=Ruleset)


class Run:
    """A scenario in play: the session, its party document, and the checkpoints the script marked."""

    def __init__(self, scenario: Scenario, seed: int) -> None:
        self.scenario = scenario
        adventure = scenario.adventure()
        members = build_members(scenario.roster, adventure.spells)
        self.party_document = party_to_document(members)
        self.session = GameSession.new(Party(members=members), adventure, seed=seed, ruleset=scenario.ruleset)
        self.checkpoints: dict[str, int] = {}
        self.refusals: list[dict] = []
        self.previews: list[dict] = []

    # -------------------------------------------------------------------------------- commands

    def x(self, command: Command) -> CommandResult:
        """Execute `command` and fail the scenario if the session refuses it."""
        result = self.session.execute(command)
        if not result.accepted:
            codes = [(rejection.code, dict(rejection.params)) for rejection in result.rejections]
            raise ScenarioFailed(f"{command.command_type} refused: {codes}")
        return result

    def refuse(self, command: Command) -> list[str]:
        """Execute a command the session must refuse, record the refusal, and return its rejection codes.

        The record holds the command log's length at the time, the command, and the rejections, so the test can
        send the same command at the same point of the replay and expect the same answer.
        """
        streams = self.session.streams.export_states()
        result = self.session.execute(command)
        if result.accepted:
            raise ScenarioFailed(f"{command.command_type} was accepted, not refused")
        if self.session.streams.export_states() != streams:
            raise ScenarioFailed(f"the refused {command.command_type} drew from a stream")
        rejections = [rejection.model_dump(mode="json") for rejection in result.rejections]
        self.refusals.append(
            {"at": len(self.session.command_log), "command": command.model_dump(mode="json"), "rejections": rejections}
        )
        return [rejection.code for rejection in result.rejections]

    def preview(self, declarations: Iterable[BattleDeclaration], candidates: Iterable[BattleCandidate] = ()):
        """Preview a round, record the preview beside the command log's length, and return it.

        A preview takes no draw, so the scenario fails if any stream moved.
        """
        declarations, candidates = tuple(declarations), tuple(candidates)
        streams = self.session.streams.export_states()
        result = preview_battle_round(self.session, declarations, candidates)
        if self.session.streams.export_states() != streams:
            raise ScenarioFailed("the preview drew from a stream")
        self.previews.append(
            {
                "at": len(self.session.command_log),
                "declarations": [declaration.model_dump(mode="json") for declaration in declarations],
                "candidates": [candidate.model_dump(mode="json") for candidate in candidates],
                "result": result.model_dump(mode="json"),
            }
        )
        return result

    def checkpoint(self, name: str) -> None:
        """Mark the current length of the command log as a checkpoint for the save and load check."""
        self.checkpoints[name] = len(self.session.command_log)

    def id(self, name: str) -> str:
        """The id of the party member called `name`."""
        return next(member.id for member in self.session.party.members if member.name == name)

    def group(self, index: int = 0) -> str:
        return self.session.encounter.groups[index].id

    def encounter(self):
        """The player view of the encounter."""
        return self.session.view(Visibility.PLAYER).encounter

    def grant(self, name: str, item_id: str, quantity: int = 1, spell_ids: tuple[str, ...] = ()) -> str:
        """Grant an item to the member called `name`, and return the id a declaration names it by.

        That's the new magic item's instance id, or the catalog id of a mundane item.
        """
        member = self.session.member(self.id(name))
        before = {getattr(item, "instance_id", None) for item in member.inventory.items}
        self.x(GrantItem(character_id=member.id, item_id=item_id, quantity=quantity, spell_ids=spell_ids))
        added = [
            item.instance_id
            for item in member.inventory.items
            if getattr(item, "instance_id", None) not in before and getattr(item, "template_id", None) == item_id
        ]
        return added[0] if added else item_id

    def outfit(self, *, light: bool = False) -> None:
        """Grant and equip each member's armour and weapons, grant what they carry, and enter the dungeon."""
        for spec, member in zip(self.scenario.roster, self.session.party.members, strict=True):
            for item_id in (*((spec.armour,) if spec.armour else ()), *spec.weapons):
                self.x(GrantItem(character_id=member.id, item_id=item_id))
                instance_id = next(
                    (
                        item.instance_id
                        for item in member.inventory.items
                        if getattr(item, "template_id", None) == item_id
                    ),
                    item_id,
                )
                self.x(EquipItem(character_id=member.id, item_id=instance_id))
            for item_id, quantity in spec.carried:
                self.x(GrantItem(character_id=member.id, item_id=item_id, quantity=quantity))
        if light:
            first = self.session.party.members[0].id
            self.x(GrantItem(character_id=first, item_id="torch", quantity=6))
            self.x(GrantItem(character_id=first, item_id="tinder_box"))
        self.x(EnterDungeon(dungeon_id="crypt"))
        if light:
            for _ in range(20):
                lit = self.x(LightSource(character_id=first, item_id="torch"))
                if any(event.code == "exploration.light.lit" for event in lit.events):
                    break
            else:
                raise ScenarioFailed("the torch never lit")

    def spawn(
        self,
        template_id: str,
        count: int,
        distance: int,
        *,
        engage: bool = True,
        stance: ReactionResult | None = ReactionResult.HOSTILE,
        aware: bool = True,
        party_aware: bool = True,
    ) -> CommandResult:
        """Spawn a group and, with `engage`, open the battle on it.

        By default the monsters are hostile and nobody is surprised, so the battle opens at round 0 with neither
        side holding a free round.
        """
        result = self.x(
            SpawnMonsters(
                template_id=template_id,
                count_fixed=count,
                distance_feet=distance,
                stance=stance,
                stance_fixed=stance is not None,
                aware=aware,
                party_aware=party_aware,
            )
        )
        if engage and self.session.mode is SessionMode.ENCOUNTER:
            self.x(EngageBattle())
        return result

    # -------------------------------------------------------------------------------- rounds

    def declarers(self) -> tuple[str, ...]:
        return self.session.view(Visibility.PLAYER).encounter.declarers

    def round(self, *declared: BattleDeclaration, default: str = "hold") -> CommandResult:
        """Resolve one round: the declarations given, and for every other declarer a hold or `auto` plan.

        With `default="auto"`, every declarer not named fights as `auto_declaration` plans.
        """
        by_id = {declaration.character_id: declaration for declaration in declared}
        planned: list[BattleDeclaration] = []
        for member_id in self.declarers():
            if member_id in by_id:
                planned.append(by_id.pop(member_id))
            elif default == "auto":
                planned.append(self.auto_declaration(member_id, planned))
            else:
                planned.append(BattleDeclaration(character_id=member_id, action="hold"))
        if by_id:
            raise ScenarioFailed(f"declared for members who can't declare: {sorted(by_id)}")
        result = self.x(ResolveBattleRound(declarations=tuple(planned)))
        self.checkpoints.setdefault("mid_battle", len(self.session.command_log))
        return result

    def in_battle(self) -> bool:
        return self.session.mode is SessionMode.BATTLE

    def fight_on(self, *, limit: int = MAX_ROUNDS) -> None:
        """Play `auto` rounds until the battle ends."""
        rounds = 0
        while self.in_battle():
            rounds += 1
            if rounds > limit:
                raise ScenarioFailed("the battle ran too long")
            self.round(default="auto")

    def target_group(self):
        """The view of the living group nearest any member, or `None` when none is left."""
        encounter = self.session.view(Visibility.PLAYER).encounter
        groups = [group for group in encounter.groups if group.count and not group.fled]
        if not groups:
            return None
        return min(groups, key=lambda group: min(group.member_distance_feet.values() or (0,)))

    def auto_declaration(self, member_id: str, planned: list[BattleDeclaration]) -> BattleDeclaration:
        """A plain plan for a member: fight the nearest group, closing first when needed, else hold.

        The member attacks where they stand when the round preview accepts that, which covers a member in the
        group's front rank and a member with a missile weapon in range. Otherwise the member closes and attacks,
        or only closes. A member who can do none of these holds.
        """
        target = self.target_group()
        hold = BattleDeclaration(character_id=member_id, action="hold")
        if target is None:
            return hold
        attack = BattleDeclaration(character_id=member_id, action="attack", target_group_id=target.id)
        candidates = [attack, attack.model_copy(update={"move": "close"})]
        if target.member_distance_feet.get(member_id, 0) > MELEE_RANGE_FEET:
            candidates.append(
                BattleDeclaration(character_id=member_id, action="move", move="close", target_group_id=target.id)
            )
        for candidate in candidates:
            if not preview_battle_round(self.session, [*planned, candidate]).rejections[member_id]:
                return candidate
        return hold

    # -------------------------------------------------------------------------------- reading state

    def living(self, group_id: str) -> list[str]:
        """The ids of the group's living members, from the player view, in the group's order."""
        view = self.session.view(Visibility.PLAYER).encounter
        group = next(group for group in view.groups if group.id == group_id)
        return [entry.id for entry in group.members if entry.status == "alive"]

    def alive(self, name: str) -> bool:
        member = self.session.member(self.id(name))
        return not has_condition(member, Condition.DEAD) and not has_condition(member, Condition.PETRIFIED)

    def able(self, name: str) -> bool:
        return not incapacitated(self.session.member(self.id(name)))

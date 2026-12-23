"""The limit on how much an adventure's own commands create while one command of the players or the referee runs.

A trigger that creates 100 monsters takes about 100 characters of a document, and triggers that feed each other take
less, so without a limit a document of a few kilobytes fills all the memory there is.
"""

from collections.abc import Callable

from osrlib.core.dice import _highest_total, parse
from osrlib.core.tables import _SPAWN_LIMIT
from osrlib.crawl.commands import (
    ApplyHazard,
    Command,
    CommandResult,
    GrantItem,
    HoldUntilEncounterEnds,
    JoinParty,
    RecordNote,
    SpawnMonsters,
    SpawnNpcParty,
)

_MAX_MONSTERS = 1_000
"""The most monsters and NPC adventurers that authored commands create for one command.

A replay runs no interpreter, and the commands that the budget held back aren't in the log, so a replay creates the
same monsters."""

_MAX_ITEMS = 10_000
"""The most units of items that authored commands grant for one command."""


class _CreationBudget:
    """What authored commands can still create for one command of the players or the referee.

    A command counts for the most it can create, so the budget holds one back before it draws or changes anything, and
    whole. After the first that doesn't fit, it holds back every later one that creates the same thing, so that what
    the adventure created is what came first.
    """

    def __init__(self) -> None:
        self._left = {"monsters": _MAX_MONSTERS, "items": _MAX_ITEMS}
        self._closed: set[str] = set()

    def issue(
        self,
        session,
        command: Command,
        label: str,
        issue: Callable[[Command], CommandResult],
        note: Callable[[RecordNote], object],
    ) -> CommandResult:
        """Issue an authored command through `issue`, or hold it back and record the first one of its kind with `note`.

        A command it held back counts as accepted, with no events, so nobody records it as dropped.
        """
        what, most = _creates(session, command)
        if not most:
            return issue(command)
        if what in self._closed or most > self._left[what]:
            if what not in self._closed:
                self._closed.add(what)
                limit = _MAX_MONSTERS if what == "monsters" else _MAX_ITEMS
                note(
                    RecordNote(
                        text=f"{label}: {command.command_type} not issued, it could take the {what} that the adventure "
                        f"creates for one command past {limit}, the limit"
                    )
                )
            return CommandResult(accepted=True)
        # The commands that this one sets off spend from what it leaves, so it's counted before it runs.
        self._left[what] -= most
        result = issue(command)
        if not result.accepted:
            self._left[what] += most
        return result


def _creates(session, command: Command) -> tuple[str, int]:
    """Return what an authored command creates, `"monsters"` or `"items"`, and the most of it."""
    if isinstance(command, HoldUntilEncounterEnds):
        # The command it holds runs when the encounter closes, with no interpreter to count it.
        command = command.command
    match command:
        case SpawnMonsters() | SpawnNpcParty():
            return "monsters", _highest_count(command)
        case ApplyHazard() if command.effect.transition is not None:
            # A chute can land the party in a room whose keyed encounter opens.
            return "monsters", _SPAWN_LIMIT
        case GrantItem():
            return "items", command.quantity
        case JoinParty():
            spec = next((spec for spec in session.adventure.characters if spec.id == command.character_ref), None)
            return "items", len(spec.item_ids or ()) if spec is not None else 0
    return "items", 0


def _highest_count(command: SpawnMonsters | SpawnNpcParty) -> int:
    """Return the most creatures that a spawn can create."""
    if command.count_fixed is not None:
        return command.count_fixed
    dice = command.count_dice
    if dice is None:
        from osrlib.data import load_encounter_tables

        assert isinstance(command, SpawnNpcParty), "a monster spawn has one of the two counts"
        compositions = load_encounter_tables().npc_compositions
        dice = next(composition.count_dice for composition in compositions if composition.kind == command.party_kind)
    return max(1, _highest_total(parse(dice)))

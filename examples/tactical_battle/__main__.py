"""The battle's loop: set the scene, then read a line, send a command, and print what happened.

Run it with `uv run python -m examples.tactical_battle`. `--seed N --script FILE` plays a file of typed commands
instead of reading the keyboard.
"""

import argparse
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

from examples.tui_crawler.create import prebuilt_party
from osrlib.core.character import CHARACTER_CREATION_STREAM
from osrlib.core.events import Visibility
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MemorizedSpell
from osrlib.crawl.commands import (
    EngageBattle,
    EnterDungeon,
    MoveParty,
    OpenDoor,
    PrepareSpells,
    Rest,
    SessionMode,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.events import BattleEndedEvent
from osrlib.crawl.session import GameSession

from .content import build_adventure
from .play import HELP, Battle, Refusal, run


# --8<-- [start:setup]
def walk_in(session: GameSession) -> None:
    """Takes the party from town to the guardroom with ordinary commands, until the battle opens.

    The magic-user sleeps and memorizes *sleep* in town, the party walks the corridor and opens the door, and the
    step into the guardroom meets the goblins and kobolds there. A battle in a dungeon is fought on the grid, because
    the ruleset's `combat_mode` is `"tactical"`.
    """
    magic_user = session.view(Visibility.PLAYER).party[3]
    run(session, Rest(kind="night"))
    run(session, PrepareSpells(character_id=magic_user.id, selections=(MemorizedSpell(spell_id="sleep"),)))
    run(session, EnterDungeon(dungeon_id="keep"))
    run(session, MoveParty(direction=Direction.EAST))
    run(session, MoveParty(direction=Direction.EAST))
    run(session, OpenDoor(direction=Direction.EAST))
    run(session, MoveParty(direction=Direction.EAST))
    if session.mode is SessionMode.ENCOUNTER:
        run(session, EngageBattle())


# --8<-- [end:setup]


# --8<-- [start:loop]
def play(session: GameSession, read: Callable[[str], str]) -> str | None:
    """Plays the battle from typed lines until it ends or the player quits.

    The end of the input, at the prompt or at a confirmation, ends the battle as `quit` does.

    Returns:
        How the battle ended, such as `victory`, or `None` when the player quit first.
    """
    battle = Battle(session, read)
    battle.show_map()
    battle.show_status()
    while session.mode is SessionMode.TACTICAL:
        try:
            line = read("> ")
        except EOFError:
            return None
        words = line.split()
        if not words or words[0].startswith("#"):
            continue
        verb, args = words[0].lower(), words[1:]
        if verb == "quit":
            return None
        try:
            if verb == "help":
                print(HELP)
            elif verb == "map":
                battle.show_map()
            elif verb == "opts":
                tactical = battle.tactical()
                members = [battle.member(args[0])] if args else list(tactical.acting or tactical.movement_left)
                for member_id in members:
                    battle.show_options(member_id)
            else:
                command = battle.parse(verb, args)
                result = run(session, command) if command is not None else None
                for event in result.events if result else ():
                    if isinstance(event, BattleEndedEvent):
                        return event.code.rsplit(".", 1)[1]
                if result and result.accepted and verb == "round":
                    battle.show_map()
            if session.mode is SessionMode.TACTICAL:
                battle.show_status()
        except Refusal as refusal:
            print(f"  ({refusal})")
        except EOFError:
            return None


# --8<-- [end:loop]


def _keyboard_reader(prompt: str) -> str:
    """Reads a line from the keyboard, ending the prompt's line when the input ends."""
    try:
        return input(prompt)
    except EOFError:
        print()
        raise


def _script_reader(path: Path) -> Callable[[str], str]:
    """Returns a reader that plays the lines of a file, echoing each after its prompt."""
    lines: Iterator[str] = iter(path.read_text(encoding="utf-8").splitlines())

    def read(prompt: str) -> str:
        line = next(lines, None)
        if line is None:
            raise EOFError
        print(prompt + line)
        return line

    return read


def main(argv: list[str] | None = None) -> int:
    """Runs the battle; returns the process exit code."""
    parser = argparse.ArgumentParser(description="A tactical battle on osrlib's grid, played at the terminal.")
    parser.add_argument("--seed", type=int, default=1, help="the master seed")
    parser.add_argument("--script", type=Path, default=None, help="a file of commands to play instead of the keyboard")
    parser.add_argument(
        "--side-turns",
        choices=("phases", "combatants"),
        default=Ruleset().tactical_side_turns,
        help="how the party's members share the party's turn",
    )
    parser.add_argument("--individual-initiative", action="store_true", help="roll initiative for each combatant")
    arguments = parser.parse_args(argv)

    # --8<-- [start:ruleset]
    ruleset = Ruleset(
        combat_mode="tactical",
        tactical_side_turns=arguments.side_turns,
        individual_initiative=arguments.individual_initiative,
    )
    # --8<-- [end:ruleset]
    streams = RngStreams(master_seed=arguments.seed)
    try:
        party = prebuilt_party(streams.get(CHARACTER_CREATION_STREAM), ruleset)
    except ValueError as error:
        print(f"Seed {arguments.seed} rolls a party that can't buy its kit ({error}); try another seed.")
        return 1
    session = GameSession.new(party, build_adventure(), seed=arguments.seed, ruleset=ruleset)
    session.streams.restore_states(streams.export_states())
    read = _keyboard_reader if arguments.script is None else _script_reader(arguments.script)

    print("== The Guardroom ==  (type help for the commands)")
    walk_in(session)
    outcome = play(session, read) if session.mode is SessionMode.TACTICAL else None
    view = session.view(Visibility.PLAYER)
    print(f"Outcome: {outcome or 'the battle is not over'} (the session is in {view.mode} mode).")
    for member in view.party:
        print(f"  {member.name} ({member.class_id}) {member.current_hp}/{member.max_hp} hp")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""The tactical battle example, played through its real terminal loop.

The scripted battles run as subprocesses of `python -m examples.tactical_battle`, as a person would run them, and the
assertions read what the app printed: the drawn map, the players' copies of the events, and the outcome.
"""

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "examples" / "tactical_battle" / "scripts"
SEED = 39


def run_battle(*arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "examples.tactical_battle", "--seed", str(SEED), *arguments],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


class TestScriptedBattle:
    def test_the_battle_plays_to_victory(self):
        result = run_battle("--script", str(SCRIPTS / "battle.txt"))
        assert result.returncode == 0, result.stderr
        out = result.stdout
        assert "Outcome: victory (the session is in exploring mode)." in out
        assert "The battle is won." in out
        assert "(refused" not in out
        assert "(no such" not in out
        assert "isn't" not in out

    def test_the_map_is_drawn_with_its_legend(self):
        out = run_battle("--script", str(SCRIPTS / "battle.txt")).stdout
        lines = out.splitlines()
        # The header numbers the columns, and the rows show the corridor between its end walls, the open door, and
        # the members. The squares the party hasn't seen are blank.
        assert "    -1  0  1  2  3  4  5  6  7  8  9 10 11 12 13 14" in lines
        assert "  4    |.  .  .  .  .  . '.  1  .  .  .  .  .  . |" in lines
        # The closed door in the room's north wall, and the partition wall beside the corridor's south wall, lie on
        # rows of edges.
        assert "                          -- -- -- -- ++ ++ -- --" in lines
        assert "        -- -- -- -- -- --             -- --" in lines
        assert "  1 Brakka, fighter, 9/9 hp (character-0001) at 7,4 facing E" in lines
        assert "  a goblin (monster-0001) at 12,2 facing W" in lines
        assert any(line.startswith("  % body of d kobold (monster-0004)") for line in lines)

    def test_each_kind_of_action_happens(self):
        out = run_battle("--script", str(SCRIPTS / "battle.txt")).stdout
        assert "character-0004 begins casting sleep." in out  # a declaration
        assert "character-0003 moves to (11, 4), facing east." in out  # a move
        assert "sleep would take: a b c" in out  # the area preview before the cast
        assert "character-0004 casts sleep [Put creatures of 4 Hit Dice or lower to sleep]" in out  # a targeted spell
        assert "character-0003 back-stabs monster-0004 with Sword" in out  # a back-stab
        assert "character-0001 strikes the helpless monster-0002 with Sword." in out  # a melee attack on a sleeper
        assert "character-0004 hits the retreating monster-0005 at range with Dagger" in out  # a missile
        assert "The door north of (5, 1) closes." in out  # a door action
        assert "The kobold monster-0005 moves to (11, 2), facing west." in out  # the monsters' turns

    def test_the_combatants_side_turns_play_to_victory(self):
        result = run_battle("--side-turns", "combatants", "--script", str(SCRIPTS / "combatants.txt"))
        assert result.returncode == 0, result.stderr
        assert "Outcome: victory (the session is in exploring mode)." in result.stdout
        assert "(refused" not in result.stdout
        assert "phase" not in result.stdout
        # With no phases, the fighter strikes before the magic-user's sleep, so his blow is rolled.
        assert "character-0001 hits monster-0002 with Sword: rolled" in result.stdout

    @pytest.mark.slow
    def test_the_run_is_deterministic(self):
        first = run_battle("--script", str(SCRIPTS / "battle.txt"))
        second = run_battle("--script", str(SCRIPTS / "battle.txt"))
        assert first.stdout == second.stdout


class TestInput:
    def test_illegal_input_is_refused_without_a_crash(self, tmp_path):
        script = tmp_path / "bad.txt"
        lines = (
            "declare 4 sleep",
            "round",
            "move 3 11,4",
            "move 1 10,3",
            "frobnicate 1",
            "move 1 x",
            "attack 9 a",
            "attack 3 z",
            "move 3 40,40",
        )
        script.write_text("\n".join(lines) + "\n", encoding="utf-8")
        result = run_battle("--side-turns", "combatants", "--script", str(script))
        assert result.returncode == 0, result.stderr
        out = result.stdout
        # The thief's turn has started, so the fighter's move is refused with the session's code.
        assert "> move 1 10,3\n  (refused: tactical.turn.not_yours)" in out
        assert "> frobnicate 1\n  (unknown command (type help))" in out
        assert "> move 1 x\n  ('x' isn't a square; type it as X,Y)" in out
        assert "> attack 9 a\n  (no member '9')" in out
        assert "> attack 3 z\n  (no creature 'z' in sight)" in out
        assert "> move 3 40,40\n  (40,40 isn't a square this member can move to now (try opts))" in out
        assert "Outcome: the battle is not over (the session is in tactical mode)." in out

    @pytest.mark.slow
    def test_the_end_of_input_at_a_confirmation_ends_the_battle(self, tmp_path):
        lines = "declare 4 sleep\nround\ncast 4 hd_budget a\n"
        script = tmp_path / "eof.txt"
        script.write_text(lines, encoding="utf-8")
        for result in (
            run_battle("--script", str(script)),
            subprocess.run(
                [sys.executable, "-m", "examples.tactical_battle", "--seed", str(SEED)],
                cwd=REPO_ROOT,
                input=lines,
                capture_output=True,
                text=True,
                check=False,
            ),
        ):
            assert result.returncode == 0, result.stderr
            assert "Traceback" not in result.stderr
            assert "sleep would take: a b c" in result.stdout
            assert "Outcome: the battle is not over (the session is in tactical mode)." in result.stdout

    def test_a_spell_with_several_usages_needs_one_named(self, tmp_path):
        script = tmp_path / "usage.txt"
        script.write_text("declare 4 sleep\nround\ncast 4 a\n", encoding="utf-8")
        out = run_battle("--script", str(script)).stdout
        assert "> cast 4 a\n  (sleep has more than one usage: single_4_plus, hd_budget; name one)" in out
        assert "casts sleep" not in out

    def test_an_aimed_area_is_previewed_before_it_is_sent(self, capsys):
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        from examples.tactical_battle.__main__ import walk_in
        from examples.tactical_battle.content import build_adventure
        from examples.tactical_battle.play import Battle
        from examples.tui_crawler.create import prebuilt_party

        from osrlib.core.character import CHARACTER_CREATION_STREAM
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.spells import MemorizedSpell
        from osrlib.crawl.session import GameSession

        ruleset = Ruleset(combat_mode="tactical")
        party = prebuilt_party(RngStreams(master_seed=SEED).get(CHARACTER_CREATION_STREAM), ruleset)
        session = GameSession.new(party, build_adventure(), seed=SEED, ruleset=ruleset)
        walk_in(session)
        # The prebuilt party knows no area spell, so the test hands the magic-user a fire ball.
        session.party.members[3].memorized_spells = [MemorizedSpell(spell_id="fire_ball")]
        answers = iter(["n"])
        battle = Battle(session, lambda prompt: next(answers))
        assert battle.parse("declare", ["4", "fire_ball"]) is None
        assert session.execute(battle.parse("round", [])).accepted
        capsys.readouterr()
        assert battle.parse("cast", ["4", "12,3"]) is None  # the player declines at the prompt
        out = capsys.readouterr().out
        assert " *  *  *" in out
        assert "fire_ball would cover the squares marked * and take: a b c d e" in out
        assert "(not sent)" in out

    def test_a_reversible_spell_is_declared_in_the_form_named(self, capsys):
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        from examples.tactical_battle.__main__ import walk_in
        from examples.tactical_battle.content import build_adventure
        from examples.tactical_battle.play import Battle
        from examples.tui_crawler.create import prebuilt_party

        from osrlib.core.character import CHARACTER_CREATION_STREAM
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.spells import MemorizedSpell
        from osrlib.crawl.session import GameSession

        ruleset = Ruleset(combat_mode="tactical")
        party = prebuilt_party(RngStreams(master_seed=SEED).get(CHARACTER_CREATION_STREAM), ruleset)
        session = GameSession.new(party, build_adventure(), seed=SEED, ruleset=ruleset)
        walk_in(session)
        # A first-level cleric has no spells, so the test hands the cleric a cure light wounds.
        cleric = session.party.members[1]
        cleric.memorized_spells = [MemorizedSpell(spell_id="cure_light_wounds")]
        battle = Battle(session, input)
        capsys.readouterr()
        battle.show_options(cleric.id)
        assert "2 may declare: cure_light_wounds, cure_light_wounds reversed, avert" in capsys.readouterr().out
        battle.parse("declare", ["2", "cure_light_wounds"])
        assert battle.declarations[cleric.id].reversed is False
        battle.parse("declare", ["2", "cure_light_wounds", "reversed"])
        assert battle.declarations[cleric.id].reversed is True
        assert battle.declarations[cleric.id].spell_id == "cure_light_wounds"

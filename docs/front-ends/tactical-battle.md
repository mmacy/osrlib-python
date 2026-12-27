# The tactical battle

[`examples/tactical_battle`](https://github.com/mmacy/osrlib-python/tree/main/examples/tactical_battle) is a playable terminal app that fights one [tactical battle](../guides/tactical-combat.md) on osrlib's grid of 5-foot squares, with `input()` and `print()` and no other dependency. A prebuilt party of four walks into a guardroom held by goblins and kobolds, and the app draws the battlefield as text. The player then commands every member's move and action by typing commands, and the monsters take their own turns. The `--script` option only replays a file of the same typed commands, so a scripted run plays the battle exactly as a person at the keyboard would.

[The complete program](../guides/tactical-combat.md#the-complete-program) in the guide plays a battle with a policy in place of a player, and draws nothing. This page covers what that program leaves out: drawing the field from [`TacticalView`][osrlib.crawl.views.TacticalView], offering the player only what the previews allow, and turning typed input into commands.

From a clone of the [osrlib repository](https://github.com/mmacy/osrlib-python), start a battle with `uv`:

```sh
uv run python -m examples.tactical_battle
```

Or replay the battle script that wins the fight with seed 39:

```sh
uv run python -m examples.tactical_battle --seed 39 --script examples/tactical_battle/scripts/battle.txt
```

`--side-turns combatants` plays under the other setting of [`tactical_side_turns`][osrlib.core.ruleset.Ruleset.tactical_side_turns], and `examples/tactical_battle/scripts/combatants.txt` wins the same battle that way. Every code block on this page is included from `examples/tactical_battle/`. The [README on GitHub](https://github.com/mmacy/osrlib-python/tree/main/examples/tactical_battle) lists the commands.

## Walk into the battle

The app builds the party with `prebuilt_party` from the [TUI crawler](tui-crawler.md), and sets [`combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] so that a battle in a dungeon is fought on the grid:

```{.python .no-run}
--8<-- "examples/tactical_battle/__main__.py:ruleset"
```

The dungeon is an ordinary level. A corridor runs east from the entrance to a door, and the door opens into a keyed room with a second door in its north wall and a short partition wall that juts into the room from its south side:

```{.python .no-run}
--8<-- "examples/tactical_battle/content.py:level"
```

Nothing in the level describes a battlefield. The app walks the party in with the commands any crawler sends, and when the step into the guardroom opens the encounter, [`EngageBattle`][osrlib.crawl.commands.EngageBattle] puts the session in `tactical` mode. The session builds the battlefield from the map with [`derive_field`][osrlib.crawl.tactical.derive_field]: the room whole, the corridor behind the party, and both doors.

If you adapt the app for a [wilderness encounter](../guides/overland-travel.md#close-with-an-orc-on-the-road), check `view.mode` after every command. The fight can start in `battle`. Start this app's [turn loop](#run-the-turn-loop) when the mode becomes `tactical`, even if several rounds have already passed.

```{.python .no-run}
--8<-- "examples/tactical_battle/__main__.py:setup"
```

## Draw the field from the player view

If you add [overland travel](../guides/overland-travel.md#fight-in-the-open), open the grid only when `view.mode == "tactical"`. On a hex, even a game with tactical combat enabled uses `"battle"`. Show groups and distances in feet and submit one [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] for the whole party. `view.encounter.tactical` is then `None`.

Members and monsters need short names a player can type. A member goes by a number in marching order, and a monster by a letter taken from its id, which the session numbers in the order it spawns monsters, so the letter never changes during the battle:

```{.python .no-run}
--8<-- "examples/tactical_battle/draw.py:handles"
```

`draw` reads only the player view: the [`EncounterView`][osrlib.crawl.views.EncounterView], the [`TacticalView`][osrlib.crawl.views.TacticalView] in it, and the members, so the drawing shows what the party knows. A battlefield built from the map gives no width or height, so the drawing is sized from `seen`, with a border around it. Redraw from each view's own `seen`, because the list can lose squares as well as gain them: it holds the squares along each open line of sight from a member to a monster or a body, and those go dark again when the line closes.

On an [open field](../guides/tactical-combat.md#fight-on-an-open-field), `seen` is `None`. Size the drawing from `width` and `height` and draw every square from `origin`. Show [approaching groups](../guides/views-and-visibility.md#distances-on-a-hex) beside the map until they enter.

Three lists draw the edge of the seen ground. Where a side of a seen square is in `walls`, draw a wall. Where it's in `exits`, draw an exit. Where it's in neither and the square past it isn't in `seen`, draw nothing: that's ground the party hasn't seen yet. On a battlefield built from the map, `walls` lists each side of a seen square where the ground ends in solid rock or at the end of the battlefield, so the drawing never guesses which of the squares outside `seen` are rock. `draw` leaves every square outside `seen` blank, and `#` marks a square in `blocked`.

Each square is two characters wide, with a one-character edge between squares where a wall, a door, or an exit goes. Walls and exits come as edge keys such as `"10,2:north"`, each naming the north or west side of a square, and each door as the squares it touches with the side of each, so the function folds every edge onto the west or north side of a square before it draws. It draws exits after walls, because an exit inside the battlefield is in both lists:

```{.python .no-run}
--8<-- "examples/tactical_battle/draw.py:draw"
```

With seed 39, the battle opens with this drawing. The party stands in the room's west end, inside the open door from the corridor. The walls around the corridor and the room are the sides where the ground ends, and the closed door in the room's north wall and the partition wall under row 5 lie on the same rows of edges:

```text
    -1  0  1  2  3  4  5  6  7  8  9 10 11 12 13 14
  1
                          -- -- -- -- ++ ++ -- --
  2                      |.  .  .  .  .  b  a  c |
  3                      |.  3  .  .  .  .  d  e |
        -- -- -- -- -- --
  4    |.  .  .  .  .  . '.  1  .  .  .  .  .  . |
  5    |.  .  .  .  .  . '.  2  .  .  .  .  .  . |
        -- -- -- -- -- --             -- --
  6                      |.  4  .  .  .  .  .  . |
  7                      |.  .  .  .  .  .  .  . |
                          -- -- -- -- -- -- -- --
  8
  1 Brakka, fighter, 9/9 hp (character-0001) at 7,4 facing E
  2 Wynn, cleric, 6/6 hp (character-0002) at 7,5 facing NE
  3 Sable, thief, 4/4 hp (character-0003) at 7,3 facing E
  4 Elandril, magic_user, 4/4 hp (character-0004) at 7,6 facing NE
  a goblin (monster-0001) at 12,2 facing W
  b goblin (monster-0002) at 11,2 facing SW
  c goblin (monster-0003) at 13,2 facing W
  d kobold (monster-0004) at 12,3 facing W
  e kobold (monster-0005) at 13,3 facing W
  . floor  # blocked  | - wall  + closed door  ' open door  = exit  " web  ~ burning oil  * area
```

The legend names each combatant with its id, because the events name combatants by id. A member's hit points come from the player view's members. A monster's never appear, and an invisible monster isn't in `combatants`, so it isn't drawn.

## Run the turn loop

The loop follows the four steps in [Build a turn loop from the previews](../guides/tactical-combat.md#build-a-turn-loop-from-the-previews). It reads a line, turns it into a command, sends it, and prints the result, until the session leaves `tactical` or a [`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent] says how the battle ended:

```{.python .no-run}
--8<-- "examples/tactical_battle/__main__.py:loop"
```

`run` prints the players' copy of every event a command returns, through [`player_copy`][osrlib.crawl.events.player_copy] and [`format_message`][osrlib.messages.format_message]. The monsters' turns run inside the party's commands, so the monsters' moves and attacks come back in the same result:

```{.python .no-run}
--8<-- "examples/tactical_battle/play.py:run"
```

After each command, the status line shows where the round stands from [`TacticalView.round_open`][osrlib.crawl.views.TacticalView.round_open], [`acting`][osrlib.crawl.views.TacticalView.acting], [`movement_left`][osrlib.crawl.views.TacticalView.movement_left], and [`phase`][osrlib.crawl.views.TacticalView.phase]:

```{.python .no-run}
--8<-- "examples/tactical_battle/play.py:status"
```

## Turn typed commands into tactical commands

`parse` maps each verb to a method that builds the command from a preview's option. When the option isn't there, the method raises `Refusal` with a reason, and the loop prints it and reads the next line. Every refusal of a choice comes from a preview or from the session. The parser refuses only text it can't read, such as an unknown handle or a malformed square:

```{.python .no-run}
--8<-- "examples/tactical_battle/play.py:parse"
```

Between rounds, `declare` checks a word against what [`preview_tactical_declaration`][osrlib.crawl.tactical.preview_tactical_declaration] offers the member, and `round` sends the declarations in one [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound]:

```{.python .no-run}
--8<-- "examples/tactical_battle/play.py:declare"
```

During a round, a move sends the path that [`TacticalTurnPreview.path`][osrlib.crawl.tactical.TacticalTurnPreview.path] planned to the square the player typed, and leaving sends the path to the square beside the exit with the exit's key:

```{.python .no-run}
--8<-- "examples/tactical_battle/play.py:move"
```

An attack sends exactly what the option names, the weapon and the ammunition included, and a back-stab only where the option's `back_stab` is set. The same verb strikes a fallen monster's body from [`TacticalTurnPreview.body_attacks`][osrlib.crawl.tactical.TacticalTurnPreview.body_attacks]:

```{.python .no-run}
--8<-- "examples/tactical_battle/play.py:attack"
```

Casting, using an item, turning undead, handing over an item, and waking a sleeper all go through one method, because each is a [`TacticalMagicOption`][osrlib.crawl.tactical.TacticalMagicOption]. A spell with more than one usage, such as *sleep*, needs the usage named, and the method lists the usages when the player names none. Before a cast or an item's use that names a creature or aims an area is sent, the method asks [`preview_tactical_area`][osrlib.crawl.tactical.preview_tactical_area] what the action would take, draws the squares of an area on the map, and waits for the player to confirm. A hand-over and a wake are sent without the preview:

```{.python .no-run}
--8<-- "examples/tactical_battle/play.py:magic"
```

## Play the scripted battle

With seed 39 the goblins and kobolds are surprised, so the first round is the party's free round. Under the default `"phases"`, the party moves first, then casts, then strikes. The thief stops beside a kobold, the fighter beside a goblin, and the magic-user's *sleep* takes the three goblins. The preview names them before the cast is sent, and the thief then back-stabs the kobold while the fighter kills a sleeping goblin:

```text
> move 3 11,4
  character-0003 moves to (11, 4), facing east.
[round 1, phase movement] may act: 1 (8 move), 2 (8 move), 3 (3 move), 4 (16 move)
> move 1 10,3
  character-0001 moves to (10, 3), facing northeast.
[round 1, phase movement] may act: 1 (1 move), 2 (8 move), 3 (3 move), 4 (16 move)
> move 2 11,5
  character-0002 moves to (11, 5), facing east.
[round 1, phase movement] may act: 1 (1 move), 2 (0 move), 3 (3 move), 4 (16 move)
> cast 4 hd_budget a
  sleep would take: a b c
confirm? [y/n] y
  character-0004 casts sleep [Put creatures of 4 Hit Dice or lower to sleep] at monster-0001, monster-0002, and monster-0003.
  monster-0001 is asleep.
  monster-0002 is asleep.
  monster-0003 is asleep.
  character-0004 is done for the round.
[round 1, phase spells] may act: 1 (1 move), 2 (0 move), 3 (3 move)
> stab 3 d
  character-0003 turns to face northeast.
  character-0003 back-stabs monster-0004 with Sword: rolled 19+5 = 24, needing 12.
  monster-0004 takes 4 damage from character-0003.
  monster-0004 is dead.
  monster-0004 is killed.
  character-0003 is done for the round.
```

In the second round, the last kobold's morale fails, and it runs and opens the north door, which the next drawing shows as an exit. The thief steps up and shuts the door, and the magic-user's thrown dagger kills the kobold. In the third round, the fighter and the thief kill the two sleeping goblins with their swords, because a mace's blow doesn't kill a sleeper outright, and the battle ends:

```text
  The battle is won.
  monster-0001 (goblin) is slain.
  monster-0002 (goblin) is slain.
  monster-0003 (goblin) is slain.
  monster-0004 (kobold) is slain.
  monster-0005 (kobold) is slain.
  The encounter ends (victory).
Outcome: victory (the session is in exploring mode).
  Brakka (fighter) 9/9 hp
  Wynn (cleric) 6/6 hp
  Sable (thief) 4/4 hp
  Elandril (magic_user) 4/4 hp
```

## What the example leaves out

The app offers every kind of option the previews give, and takes the first option that matches what the player typed. It doesn't send a hand-drawn path that the turn preview didn't plan, which a front end can judge with [`GameSession.preview`][osrlib.crawl.session.GameSession.preview], and it doesn't let the player choose among several stacks of ammunition for one weapon. The prebuilt party carries no area spell or device, so neither script aims an area. `tests/test_example_tactical.py` gives the magic-user a *fire ball* to show the aimed preview.

## Where next

- [Tactical combat](../guides/tactical-combat.md) - the rules of the grid, the round, and the previews this app is built on.
- [Carrying a party between adventures](../guides/carrying-a-party.md) - continuing with the same party after the adventure ends.
- [Views and visibility](../guides/views-and-visibility.md) - the player view and the players' copies of events.
- [The TUI crawler](tui-crawler.md) - a whole adventure in the terminal, from character creation to leveling up.

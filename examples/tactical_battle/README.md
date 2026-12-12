# The guardroom battle

This example is a playable terminal app that fights one tactical battle on osrlib's grid of 5-foot squares, with no dependencies beyond osrlib and the standard library. A prebuilt party of four walks down a corridor, opens a door, and meets the goblins and kobolds keeping watch in the guardroom behind it. The app then draws the battlefield as text and hands the fight to you: you command every member's move and action, and the monsters take their own turns.

## Running it

```sh
uv run python -m examples.tactical_battle
```

The options are:

- `--seed N` sets the master seed. The default is 1. Seed 39 gives the party a free round, because the monsters are surprised. A few seeds roll a party that can't afford its kit, and the app says so and exits.
- `--side-turns phases|combatants` chooses how the party's members share the party's turn, as `Ruleset.tactical_side_turns` does. Under `phases`, the default, every member may act in any order, but the party moves through movement, missiles, spells, and melee in that order. Under `combatants`, each member takes a whole turn before the next starts.
- `--individual-initiative` rolls initiative for each combatant instead of each side.
- `--script FILE` plays the commands in a file instead of reading the keyboard. It only replays typed commands, the same ones you would type, and echoes each after its prompt.

Two scripts play the battle to a victory with seed 39:

```sh
uv run python -m examples.tactical_battle --seed 39 --script examples/tactical_battle/scripts/battle.txt
uv run python -m examples.tactical_battle --seed 39 --side-turns combatants --script examples/tactical_battle/scripts/combatants.txt
```

`tests/test_example_tactical.py` runs both as its integration tests.

## Commands

Members go by their number in marching order, `1` to `4`, and monsters by the letter the map shows, `a` for `monster-0001` and so on. A square is typed as `X,Y`, as the map's rows and columns number them.

```text
map                     draw the battlefield again
opts [N]                list what N, or everyone, may declare or do now
declare N WHAT          before a round: a spell (add reversed for its reversed form), a scroll, a slow weapon,
                        withdraw, retreat, avert, or mirror
round                   open the round with the declarations made
move N X,Y              move N to a square
attack N T [WEAPON]     attack a monster, or strike or shoot at a body
stab N T                back-stab a monster
open N [SIDE]           open the door on that side of N's square (n, e, s, or w)
close N [SIDE]          close it
leave N EXIT            leave the battle by an exit, such as 10,2:north
hide N                  hide in shadows
cast N [USAGE] [T | X,Y [X,Y]]
                        cast the declared spell at a creature, or aim it at a square; name the usage
                        when the spell has more than one, such as hd_budget for sleep
use N ITEM [T | X,Y]    use a magic item, scroll, or flask
turn N                  turn undead
give N ITEM M           hand an item to member M
wake N M                wake member M
end [N]                 end N's turn, or the turn of everyone who may act
delay N                 delay N's turn (individual initiative only)
quit                    stop playing
```

A spell with more than one usage takes the usage's name before its target, such as `cast 4 hd_budget a` for the *sleep* that takes a group of weak creatures. Without the name, the app lists the usages and sends nothing. To declare a spell's reversed form, add `reversed`, as in `declare 2 cure_light_wounds reversed`. Before a cast or an item's use that names a creature or aims an area is sent, the app shows the creatures it would take, with an area's squares marked `*` on the map, and asks you to confirm.

## What it demonstrates

- **A battlefield built from the map.** `content.py` is an ordinary lit dungeon level with a corridor, a door, and a keyed room. Nothing in it describes a battlefield: the session builds one from the map when the battle opens, with the room whole, the corridor behind the party, and both doors on it.
- **Drawing from the player view.** `draw.py` reads only the player view: the encounter, its tactical view, and the members. It draws the seen squares, which also size the drawing, the walls, doors, and exits between squares, the members and the monsters the party sees, their facing, the bodies, and any web or burning oil. It leaves the squares the party hasn't seen blank. Monster hit points and unseen monsters never appear.
- **A turn loop built from the previews.** `play.py` offers the declarations that `preview_tactical_declaration` gives between rounds, and the moves, exits, attacks, doors, magic, and hiding that `preview_tactical_turn` gives during a round, and it builds every command from one of those options. Paths come from `TacticalTurnPreview.path`. The app never judges legality itself: a choice the preview doesn't offer gets a reason and a suggestion to run `opts`, and a command the session refuses prints its rejection codes.
- **The players' copies of events.** Every command's events, the monsters' turns that ran inside it included, are printed through `player_copy` and `format_message`.

The app offers every kind of option the previews give, and takes the first option that matches what you typed. It doesn't offer a hand-drawn path that the preview didn't plan, or a choice between several stacks of ammunition for one weapon.

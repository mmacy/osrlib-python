# Phase 24 plan: tactical battles on a hex

**Proposed for osrlib 3.3.** With `Ruleset.combat_mode="tactical"`, a battle on a wilderness hex starts as an abstract battle while the sides are far apart. When they come within 120 feet, the same battle moves onto a small, empty grid of 5-foot squares and plays like a tactical battle in a dungeon.

The baseline is osrlib 3.2.0 (`f8cf0343`), where a battle on a hex is abstract from start to finish, whatever the ruleset says.

## The design in brief

- **Distance decides when the grid opens.** The battle moves to the grid when a group is within 120 feet of a member. A battle that starts that close starts on the grid.
- **The battle never moves back.** Once it's on the grid, it stays there until it ends.
- **The grid uses dungeon numbers.** A square is 5 feet, as it is everywhere in osrlib. Movement and ranges are no longer tripled.
- **osrlib builds the field.** It's 37 by 25 squares with no walls. Building it takes no random draw and needs no referee.
- **Groups farther away arrive later.** They wait off the field, where they can't attack or be attacked, until they come within 120 feet.
- **Every edge of the field is an exit.** When the party leaves, it goes through the wilderness evasion roll and day of flight that follow a retreat in 3.2.
- **`"tactical"` covers every battle.** There's no new ruleset field and no new command. Saves stay on schema 6.

## Words

| Word | Meaning here |
| --- | --- |
| Abstract phase | The part of a hex battle before the grid opens, played with `ResolveBattleRound` in `battle` mode. |
| Grid phase | The part after the grid opens, played with the tactical commands in `tactical` mode. |
| Switch | The move from the abstract phase to the grid phase. |
| Open field | The empty battlefield that osrlib builds for the grid phase. |
| Supplied field | A battlefield that a referee sends with `SetBattlefield`. |
| Party line | In an abstract battle, where the party stood when the encounter opened. Each group's `distance_feet` and each member's advance are measured from it. |
| Anchor | The square where waiting members or monsters enter the field. |
| Range scale | `BattleState.range_scale`, which multiplies movement rates and ranges: 3 on a hex and 1 in a dungeon. |

## The switch

### When it happens

The battle moves to the grid when at least one group meets all these conditions:

- It has a living monster and hasn't fled.
- It isn't running away.
- It's 120 feet or less from the nearest living member.

osrlib checks at three points:

1. When the battle opens, in `start_battle`. If the monsters get a free round in the abstract phase, it checks again after that round.
2. At the end of each round of the abstract phase, if the battle is still going.
3. When a group joins the battle, such as from `SpawnMonsters`.

The distance comes from the SRD. Dungeon Adventuring puts wandering monsters "2d6 × 10 feet away", so 120 feet is the greatest distance at which a dungeon encounter starts. Wilderness Adventuring uses "4d6 × 10 yards", or "1d4 × 10 yards" if either side is surprised, so 120 feet is also the greatest distance with surprise and the least without it. A battle that opens at a distance rolled with surprise therefore starts on the grid.

### Nobody closes past 120 feet in the abstract phase

A member at 120'(40') and a group with the same rate can together close 240 feet in a round of the abstract phase. Without a limit, they could reach melee before the grid opened.

In the abstract phase of a tactical game, a move to close therefore stops 120 feet from the other side instead of 5. `_close_advance` and `_closing_distance` in `crawl/battle.py` make that calculation for members and groups. The grid then opens with the sides 120 feet apart, however fast they are.

A declaration to close and attack in melee is refused with `combat.attack.out_of_reach`, as it is today when the member can't get there. Missile attacks, spells, and retreats work as in 3.2.

The limit applies only between a member and a group that can cause the switch. A member can still close to 5 feet with a group that's running away and attack it in melee, as in 3.2, because that group doesn't open the grid.

### What the client receives

The command that causes the switch returns these events after the round's other events:

1. `BattlefieldSetEvent`, with the new code `tactical.field.open` or, on a supplied field, `tactical.field.supplied`.
2. One `CombatantPlacedEvent` for each combatant on the field.

`GameSession.mode` changes from `battle` to `tactical`. The client then reads `EncounterView.tactical` and sends `DeclareTacticalRound`.

A loop that sends `ResolveBattleRound` while the mode is `battle` stops at the switch. In a tactical game on a hex, the end of `battle` mode doesn't mean the end of the battle. `EncounterView.in_battle` stays true through both phases.

## What carries over

The switch happens between rounds, so no declaration or spell is in progress. The battle keeps its `BattleState`, with these results:

| State | After the switch |
| --- | --- |
| Round counter | Continues. If the abstract phase had three rounds, the first round on the grid is round 4. |
| Morale checks made and triggers used | Kept. |
| Unused free rounds, in `monsters_hold_rounds` | Kept, and used on the grid. |
| Concentration, hiding, weapons being reloaded, melee history, retainers' checks | Kept. |
| Effects and conditions | Kept. |
| `range_scale` | Set to 1. |
| `advance_feet` and `arrived_round` | Cleared. The grid replaces them. |

`_range_scale` in `crawl/_party_location.py` already reads the scale from the open battle. When it becomes 1, every rate and range in the rules, views, and previews changes with it.

### From distances to squares

The abstract phase measures everyone along one line. The grid places that line on row 12 of the open field, from west to east, at 5 feet per square. Placement takes no draw:

1. **The start of the line.** Column 6 is where the rearmost living member stands. If that member is more than 120 feet from the nearest group, column 6 is instead the point 120 feet from the group.
2. **Members.** Each member's advance gives a column. A member too far back for the field stands at the west edge, 30 feet behind column 6. A member who had passed a group that joined later is placed in front of it.
3. **Ranks.** Members at the same distance form ranks behind that column, as wide as the party's chosen columns. Members farther forward are placed first, then those who arrived in an earlier round, then in marching order.
4. **Groups.** Each group within 120 feet of column 6 is placed around the column for its distance, in encounter order.
5. **Facing.** Members face the nearest group, and monsters face the foremost members.

This needs one new function in `crawl/tactical.py`. It uses `_ranks` and `_spiral`, the functions `place_combatants` uses to order the squares around an anchor. A battle that opens on the grid is placed the same way, with every member on the party line, which is column 6.

The field runs west to east whichever way the party was marching. Otherwise, its orientation could show a lost party that it's off course.

## The open field

The field is the same in every battle: 37 squares wide and 25 high, with no walls or blocked squares. The party's anchor is `(6, 12)` and the monsters' anchor is `(30, 12)`. All 124 boundary edges are exits.

The dimensions come from the rules of the game:

| Part | Squares | Reason |
| --- | --- | --- |
| Between the anchors | 24 | The 120 feet at which the grid opens. |
| Behind each anchor | 6 | The 30 feet in `CORRIDOR_MARGIN_FEET`, which a map-derived field also leaves behind each side. A member with a rate of 120'(40') can withdraw that far in one round, and a party of six fits in it even in single file. |
| To each side of the center row | 12 | 60 feet, half the distance between the sides, which leaves room to go around a line of enemies. |

The field has 925 squares. For comparison, a battle at 120 feet on a dungeon level with no walls gets a field of 62 by 62 squares, and a 10-foot corridor gives one that's two squares wide. Two groups of 100 goblins at 30 and 60 feet all fit on the open field.

The grid is stored as a `TacticalBattle` whose `field` is `None`, as it is on a supplied field, because there are no dungeon cells under it. Turns, movement, attacks, morale, previews, and saves run through the code that already handles a supplied field.

## Numbers in each phase

The abstract phase keeps the numbers from 3.2. The grid phase uses dungeon numbers.

| Measure | Abstract phase | Grid phase |
| --- | --- | --- |
| Movement at 120'(40') | 120 feet per round | 40 feet (8 squares) per round |
| Short bow, long range | 450 feet | 150 feet |
| *Fire ball* range | 720 feet | 240 feet |
| *Fire ball* radius | 20 feet | 20 feet |
| Melee reach | 5 feet | Adjacent squares |
| A routed group escapes | Beyond 360 feet | At the edge of the field |

The grid phase departs from the SRD, which says of the wilderness that "ranges and movement rates are tripled". With tripled movement, a member could cross all 24 squares between the sides in one round, and most combatants could reach any other or leave the field on their first turn. At dungeon rates, the same member needs three rounds. The front rank and the choice of when to withdraw then matter as they do in a dungeon.

No measure on the grid needs to stay tripled. The greatest distance between the sides is one that a dungeon encounter can have.

A shot can change range band at the switch. A short bow has a target 125 feet away at short range in the abstract phase, and one 120 feet away at long range on the grid. Both sides are affected alike.

A square is 5 feet on every battlefield in osrlib, so `TacticalView` and the previews need no field for the scale. A client that already assumes 5-foot squares is correct on a hex.

## Groups that are still far away

A group more than 120 feet from column 6 at the switch waits off the field, in `TacticalBattle.waiting`. While it's there:

- It can't attack or cast, and nobody can target it. Neither side can shoot the other without reply.
- It approaches at the start of each round, before anyone waiting enters. It moves at its outdoor rate, three times the encounter rate of its slowest living monster, because it's still at outdoor distances. A `GroupMovedEvent` reports the new distance.
- `EncounterGroupView.distance_feet` shows that distance.

When the group is within 120 feet, its monsters enter around the monsters' anchor with `tactical.combatant.entered`, as reinforcements do in 3.2. At most nine enter per round, one for each square at and around the anchor.

If no monster is left on the field at the start of a round, the nearest waiting group comes to 120 feet at once. The party never waits for an empty field to fill, and a group that can't move can't keep a battle open.

A group that's running away and is more than 120 feet away at the switch has escaped, and emits `MonsterEscapedEvent`. One that's nearer is placed on the field and runs for an edge.

The distances are stored in `EncounterGroup.distance_feet`, so waiting groups need no new saved field.

### Reinforcements, NPC parties, and surprise

- **`SpawnMonsters` during the abstract phase** can cause the switch if the new group is close enough. During the grid phase, the new group joins the queue, and approaches first if it's more than 120 feet away.
- **NPC parties** use `NpcPartyPolicy` in both phases. A policy registered for another group applies only in the abstract phase, because the grid ignores registered policies.
- **Free rounds** on the grid follow the dungeon rules.
- **Combatants without a square** wait and enter at their side's anchor. This is rare on an open field, but a supplied field can be small.

osrlib doesn't model encirclement in either phase.

## A field from the referee

A referee can send `SetBattlefield` on a hex, and no battle waits for one.

| When | What it does |
| --- | --- |
| In `encounter` mode | Stores the field for the grid phase. The abstract phase, if there is one, is unchanged. |
| In `battle` mode, before the switch | Stores the field, as above. This mode is new for the command. |
| In `tactical` mode, before the first round on the grid is declared and before any free round for the monsters | Replaces the field and places everyone again. Groups still far away keep waiting. |
| In `tactical` mode, after that | Refused with `tactical.field.round_declared`. |

A supplied field uses its own anchors, so members' advances don't affect where they stand on it. It has only the exits the referee gives it.

In 3.2, the command refuses a field in `tactical` mode once `battle.round` is above 0. After an abstract phase, that check would always refuse the field, because the battle has already counted rounds. A new optional field, `TacticalBattle.opened_after`, records how many rounds the battle had when the grid opened, and the command compares `battle.round` with it. It's omitted from saves when it's 0, so dungeon saves don't change.

A day of flight takes the encounter to another place, where a stored field no longer fits. `_run_for_a_day` in `crawl/_flight.py` clears `EncounterState.supplied_field` where it clears `campfire`.

## Leaving the field

A member leaves the field only when `MoveCombatant.exit` contains the key of an exit beside the last square of the path. A path that continues past the boundary gets `tactical.move.illegal_step` with the problem `out_of_bounds`, and an exit that isn't beside the last square gets `tactical.move.no_exit`.

A member who has left is out of the battle while others are still fighting, and rejoins the party if the battle ends another way. When the last member who can move leaves, the party has fled, and members who can't move are carried. The outcome is that of a formation retreat from an abstract hex battle:

1. `battle.ended.fled` ends the battle. The monsters count as attackers, and surprise no longer applies.
2. `encounter.evasion.rolled` reports the wilderness evasion roll.
3. On a success, `encounter.evasion.succeeded` ends the encounter.
4. On a failure, `encounter.evasion.pursuit` starts a day of flight, which ends with `encounter.flight.caught`, `encounter.flight.pursued`, or `encounter.flight.sheltered`.

The party runs in a random direction, whichever edge it crossed. Evasion and Pursuit says "The fleeing side moves in a random direction". If the pursuers catch the party, the next battle starts at 5 feet, so it starts on the grid.

A monster that's routed or turned runs to the nearest exit it can reach. Its group has fled when every living monster in it has left the field. That replaces the 360-foot rule of the abstract phase.

## What the players see

The player view of an open field shows all of it: `width`, `height`, and `origin` have values, `seen` is `None`, and `exits` lists the whole boundary. The player's copy of `tactical.field.open` includes the width and height. A map-derived field hides its size because the size could reveal unexplored rooms. The open field is the same in every battle, so its size reveals nothing.

The distances of waiting groups reveal nothing new either, because the player view shows every group's distance in the abstract phase. The previews leave out monsters the party can't see, as in a dungeon.

Sight on the grid follows the existing rule: the party sees every monster on the field that isn't invisible, in the light or not. Light decides only `EncounterGroupView.lit`:

| Light | Groups it lights on the grid |
| --- | --- |
| Daylight | All of them. |
| Campfire at night | Those with a monster within 30 feet of the party's anchor, where osrlib places the fire. |
| Torch or lantern | Those with a monster within the light's radius of the member who carries it. |
| None at night | None. |

`_group_lit` in `crawl/battle.py` checks the campfire only in an abstract battle, so it needs the rule for the grid.

A stationary *silence* covers the whole encounter in both phases. `_silenced` in `crawl/_tactical_magic.py` looks for it on a dungeon cell and raises `ValueError` on a hex, so it must call `_in_stationary_silence` from `crawl/_spells.py` when the grid has no cells. *Web* and burning oil leave nothing on the squares, and a door action gets `tactical.door.supplied_field`, as on a supplied field.

A dungeon level with `light="open_sky"` is still a dungeon level. Its battles start on a map-derived field at any distance.

## What changes in the API

| Member | Change |
| --- | --- |
| `BattlefieldSetEvent`, code `tactical.field.open` | New. The battle moved to, or started on, an open field. It needs a template in `messages.py`. |
| `TacticalBattle.opened_after` | New and optional. The number of rounds before the grid opened. |
| `Ruleset.combat_mode` | `"tactical"` also applies on a hex when the sides are within 120 feet. |
| `SessionMode.TACTICAL`, `BattleState.grid` | Possible on a hex, and can start during a battle. |
| `BattleState.range_scale` | 3 on a hex only until the grid opens. |
| `BattleState.round` | Can be above 0 when a tactical battle opens. |
| `SetBattlefield` | Allowed in `battle` mode. |
| `EncounterState.supplied_field` | Allowed on a hex. A day of flight clears it. |
| `TacticalBattle.waiting` | Can include groups that are still approaching. |
| `GroupMovedEvent` | Also reports a waiting group's approach. |
| `EncounterGroupView.distance_feet` | On the grid, a waiting group on a hex shows its distance instead of `None`. |
| `tactical.field.abstract` | Means only that `combat_mode` is `"abstract"`. `SetBattlefield` also gets it in `battle` mode under that ruleset, where it got `session.command.wrong_mode` before. |
| `tactical.field.round_declared` | Counts rounds from when the grid opened. |
| `tactical.door.supplied_field` | Also applies on an open field. |
| `combat.attack.out_of_reach` | In a tactical game, melee is refused throughout the abstract phase because nobody can close to 5 feet. |

`DeclareTacticalRound`, `MoveCombatant`, `TakeTacticalAction`, `EndTacticalTurn`, and the three `preview_tactical_*` functions work on a hex as they do in a dungeon.

`"tactical"` covers every battle without a second ruleset field. A save stores the mode and the grid, so it always shows which phase a battle is in. A game that wants abstract battles throughout uses `"abstract"`.

## Saves and replay

`SCHEMA_VERSION` stays 6. The guide to saves says that new optional fields can use the same version, and that renaming a field, removing one, or changing its meaning requires a new one. This design adds one optional field, and every existing field keeps its meaning.

`_open_state_problems` in `persistence.py` must accept `tactical` mode and `supplied_field` on a hex. It must require a range scale of 3 on a hex without a grid, and 1 everywhere else.

### Saves from 3.2.0

A 3.2.0 save in `battle` mode on a hex under a tactical ruleset is the same as one from the abstract phase. It loads, and the battle moves to the grid at the end of the first round that leaves the sides within 120 feet. That includes a save with the sides already in melee: the next round is abstract, and then the grid opens with them next to each other. osrlib doesn't treat such a save as a special case, and the battle keeps its state either way.

### Logs from 3.2.0

`replay_session` runs a log with the rules of the installed version. For a 3.2.0 log with a hex battle under a tactical ruleset, the result depends on how close the sides came:

- **Never within 120 feet:** The replay is the same as in 3.2.0.
- **Within 120 feet:** The replay opens the grid at that point. The next `resolve_battle_round` in the log is rejected with `session.command.wrong_mode`, and `replay_session` raises `ContentValidationError`. A log that ends before that command replays, but the session ends in `tactical` mode.
- **Closed from beyond 120 feet to melee in one round:** The replay can also fail earlier, with `combat.attack.out_of_reach`, because closing now stops at 120 feet.

Other 3.2.0 logs aren't affected. The determinism guide already says to use the same osrlib version for an exact replay. `replay_game` with `recorded_engine_version` raises `ReplayVersionError` before it runs a log from another version. A save whose log can't be replayed still loads and plays.

osrlib 3.2.0 refuses a save made in the grid phase of a hex battle, as 3.1 refuses a save from a game on a map.

## Release

Release this as **3.3.0**, a minor version. The API only gains members, the schema doesn't change, and earlier minor releases also changed play. The changelog needs an entry under `Changed`, because a tactical game with a map must now handle the switch.

## Tests

Extend the existing files. No golden file changes, and the suite needs no new sweep or fuzz test.

| Where | What to check |
| --- | --- |
| `test_tactical_field.py` | The open field's size, anchors, and exits. Placement of members and groups at different distances, a member far behind the others, and two groups. |
| `test_travel.py`, a new test named `test_a_tactical_battle_on_a_hex_moves_to_the_grid_at_120_feet` | A battle at 420 feet stays abstract with tripled numbers, closing stops at 120 feet, and the grid opens at the end of that round with dungeon rates and ranges. The round counter continues, and the battle survives a save and a replay. A battle at 120 feet starts on the grid. |
| `test_travel.py`, the short bow test | `SetBattlefield` is accepted before the battle. The other assertions stay, because a battle at 450 feet is still abstract. |
| `test_travel.py` | The last member leaves by an edge, and the evasion roll and day of flight follow. The flight clears a supplied field. |
| `test_travel.py`, the campfire test | On the grid, the fire lights a group at 20 feet but not one at 45. |
| `test_tactical_battle.py` | A far group approaches, shows its distance, and enters. It comes to 120 feet at once when the field is empty. `SetBattlefield` works before and after the switch and is refused once a round on the grid is declared. The player's copy of `tactical.field.open` has the width and height. |
| `test_tactical_magic.py` | A stationary *silence* stops a cast on a hex. |
| `test_persistence.py`, with one new file in `tests/saves` | A 3.2.0 save in the middle of a hex battle under a tactical ruleset loads, plays an abstract round, and moves to the grid. |

## Work

Use one pull request per item.

1. **Build the field and place the combatants.** Add the open field and the placement function to `crawl/tactical.py`, with their tests. This needs nothing else.
2. **Add the switch.** Add the 120-foot check, the limit on closing, the change of phase, the event code and message, `opened_after`, `SetBattlefield` in `battle` mode, the save checks, and the *silence* lookup. Update the docstrings that say hex battles are abstract. This needs item 1.
3. **Bring in the groups that are far away.** Add the approach, the entry, and the distance in the view, in `crawl/_tactical_battle.py`. This needs item 2.
4. **Finish light and flight.** Add the campfire rule in `crawl/battle.py` and clear the supplied field in `crawl/_flight.py`. This needs item 2.
5. **Update the guides and the register.** Revise the tactical combat, overland travel, sessions and commands, views and visibility, ruleset options, and LLM referees guides. Add the register entry below and revise the entries listed after it. This needs items 2 through 4.
6. **Release 3.3.0.** This needs items 1 through 5.

Items 3 and 4 can be built at the same time, because they change different modules. Item 5 can be drafted from this plan at any time and checked against the code when items 2 through 4 are merged.

## Entry for the adaptations register

Add this entry after "Areas, reach and sight in the open":

> ### Close combat on a hex uses dungeon distances
>
> Wilderness Adventuring triples distances outdoors.
>
> > **Ranges and movement rates:** Are measured in yards, instead of feet. This means that ranges and movement rates are tripled.
>
> Under `combat_mode="tactical"`, osrlib applies that rule only while the sides are more than 120 feet apart. The battle is abstract until then, with tripled rates and ranges. When a group is within 120 feet of a member, the battle moves to a grid of 5-foot squares and uses the rates and ranges of a dungeon. A member who moves 120 feet per round before the switch moves 40 feet, or 8 squares, after it. Groups that are still farther away stay off the grid and approach at the tripled rate. The battle doesn't move back.
>
> Three more rulings keep every melee on the grid and every battle moving. Before the grid opens, a move to close stops 120 feet from the other side, so nobody reaches melee in the abstract battle. A group that's still off the grid can't attack or be attacked. When no monster is left on the grid, the nearest group off it comes to 120 feet at once.
>
> A wilderness encounter can start 240 yards away, which is 144 squares of 5 feet. A battlefield that large is unusable on a client with a small viewport, such as a phone. Starting the grid at 120 feet keeps it to the distances of a dungeon encounter, which Dungeon Adventuring puts at "2d6 × 10 feet away".
>
> Running the Game gives a tabletop scale of "5 yards for outdoor encounters". osrlib keeps 5-foot squares outdoors because areas and melee reach are still measured in feet.
>
> Under `combat_mode="abstract"`, the tripled numbers apply to the whole battle.
>
> Locked by `test_travel.py::TestEncountersOnTheRoad::test_a_tactical_battle_on_a_hex_moves_to_the_grid_at_120_feet`.

Revise these entries:

- **`combat_mode`.** State when a hex battle uses the grid, and remove the statement that it never does.
- **Yards in a wilderness encounter.** Limit it to abstract battles and the abstract phase, and link to the new entry.
- **How many enemies can reach the party in the open.** Limit it to abstract battles. On the grid, the squares around each member decide.
- **Campfire light.** Add that the fire is at the party's anchor on the grid.
- **Retreat from a wilderness battle.** Add that leaving by the edge of the grid has the same result.
- **What the players are shown.** Add that the players see all of an open field and the distances of waiting groups.

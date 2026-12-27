# Phase 24 plan: tactical battles on a hex

In osrlib 4.0.0, `Ruleset(combat_mode="tactical")` lets a battle on a wilderness hex start on a grid of 5-foot squares or move there after one or more abstract rounds.

## The design in brief

- **Distance decides when the grid opens.** The battle moves to the grid when a group that's willing to fight is within 120 feet of a member. A battle that starts that close starts on the grid.
- **The battle never moves back.** Once it's on the grid, it stays there until it ends.
- **The grid uses dungeon numbers.** A square is 5 feet, as it is everywhere in osrlib. Movement and ranges are no longer tripled.
- **osrlib builds the field.** It's 37 by 25 squares with no walls. Building it takes no random draw and needs no referee.
- **Groups farther away arrive later.** Track them [off the field](#groups-that-are-still-far-away) while the other groups fight on the grid.
- **Every boundary edge of the open field is an exit.** A party that [flees the grid](#leaving-the-field) uses wilderness evasion.
- **The default is abstract combat.** With `combat_mode="abstract"`, the entire battle stays abstract.

## Words

| Word | Meaning here |
| --- | --- |
| Abstract phase | The part of a hex battle before the grid opens, played with `ResolveBattleRound` in `battle` mode. |
| Grid phase | The part after the grid opens, played with the tactical commands in `tactical` mode. |
| Switch | The move from the abstract phase to the grid phase. |
| Open field | The empty battlefield that osrlib builds for the grid phase. |
| Supplied field | A battlefield that a referee sends with `SetBattlefield`. |
| Gap | A group's distance in feet from the nearest living member, as `_nearest_member_distance` in `crawl/battle.py` measures it. |
| Runner | A group that runs from the party, as `_group_runs` in `crawl/battle.py` decides: it failed morale, or its living monsters are all turned or afraid. |
| Opening group | A group that can cause the switch: it has a living monster, it hasn't fled, it isn't a runner, and its gap is 120 feet or less. |
| Approaching group | A group still off the field in `TacticalBattle.approaching`, including one that has reached 120 feet and awaits entry. |
| Anchor | The square a side forms up around and where its waiting combatants enter the field. |
| Range scale | `BattleState.range_scale`, which multiplies movement rates and ranges. |

## The switch

### When it happens

The battle moves to the grid when the ruleset's `combat_mode` is `"tactical"`, the party is on a hex, and at least one opening group exists. osrlib checks at three points, each time after the steps that can take a group out of the fight:

1. **When the battle opens.** On a hex, `start_battle` first runs `_flee_if_unwilling` for each group, `_split_off_shaken`, and `_check_ends`. If the battle hasn't ended, it checks for an opening group. A group that won't fight therefore never opens the grid, and a battle that ends as it opens never has one. The ranks events that open an abstract battle are sent only if the battle stays abstract, after those steps. Under an abstract ruleset, `start_battle` reports the opening ranks before checking which groups leave.
2. **At the end of each round of the abstract phase.** The check comes after the round's last `_check_ends`, so it uses the positions and morale the round ended with. A group whose morale breaks in the round it reaches 120 feet is a runner and doesn't open the grid.
3. **When a group joins the battle,** such as from `SpawnMonsters`. The check comes after the join has run `_flee_if_unwilling` for the new group.

The 120 feet comes from the SRD. Dungeon Adventuring puts wandering monsters "2d6 × 10 feet away", so 120 feet is the greatest distance a dungeon encounter rolls. Wilderness Adventuring uses "4d6 × 10 yards", or "1d4 × 10 yards" if either side is surprised, so 120 feet is also the greatest distance rolled with surprise and the least rolled without it. A battle that opens at a distance rolled with surprise therefore starts on the grid.

### Free rounds

A free round is played once, in the phase the battle is in when the round comes.

- **A battle that starts on the grid** handles free rounds as a dungeon battle does.
- **A battle that starts in the abstract phase** plays a free round for the monsters as an abstract round and checks for the switch after it. A free round for the party that's still unused at the switch, in `monsters_hold_rounds`, is used on the grid.

### Closing stops at 120 feet in the abstract phase

A member at 120'(40') and a group with the same rate can together close 240 feet in a round of the abstract phase. Without a limit, they could reach melee before the grid opened.

During the abstract phase, the session limits how far each side can close so the sides meet on the grid.

- **Each group has its own limit.** The stop is 120 feet between a member and a group that has a living monster, hasn't fled, and isn't a runner. Against a runner, or a group with no living monster, the stop is 5 feet, so a member can still strike a fallen monster that could rise. `_close_advance` limits a member's move against the target and against each other living group that stands between the member and the target, and uses the stop that fits each. A group the member has already passed doesn't hold the member back. `_closing_distance` applies the same stop to a group's move.
- **Nobody is moved back.** A member or group already nearer than its stop stays where it is.
- **The declaration check and the round use the same calculation.** A refused declaration takes no draw and changes nothing.
- **A melee attack on a group that's out of reach is refused** with `combat.attack.out_of_reach`. A member can still close with a runner and attack it in melee. An attack with a weapon that can be thrown is a missile attack beyond 5 feet and follows the missile rules, including `combat.attack.out_of_range`.
- **A move that only closes stays legal** and stops at the limit.

The limit applies only to closing. A group closes on the nearest member it can see, but the switch counts every living member. The grid can therefore open with a gap under 120 feet.

### What the client receives

The command that causes the switch returns these events after the events of the round, spawn, or opening that caused it:

1. For each distant runner that escapes, `MonstersLeftBehindEvent` if the group splits, then `MonsterEscapedEvent`.
2. `BattlefieldSetEvent`, with the code `tactical.field.open` or, on a supplied field, `tactical.field.supplied`.
3. One `CombatantPlacedEvent` for each living combatant on the field. The fallen get none, as `TacticalView.combatants` lists no fallen member. A client reads fallen monsters from `TacticalView.bodies`.
4. One `GroupApproachedEvent` for each approaching group with a living monster. The last abstract event measured the group from the party line, and this one gives the distance the grid phase starts from.

If the monsters surprise the party and the battle starts on the grid, their free round follows these events.

When `GameSession.mode` becomes `tactical`, the client reads `EncounterView.tactical` and refreshes rates, ranges and distances. The next round starts with `DeclareTacticalRound`.

A loop that sends `ResolveBattleRound` while the mode is `battle` stops at the switch. In a tactical game on a hex, the end of `battle` mode doesn't mean the end of the battle. `EncounterView.in_battle` stays true through both phases.

No `PartyRanksChangedEvent` follows the switch. The ranks events of the abstract round that caused it come before it. `GameSession._between_rounds` skips the ranks event when `battle.grid` is set, including for a `SpawnMonsters` that caused the switch, and still runs `_note_damage`.

## What carries over

The switch happens between rounds, so no declaration or spell is in progress. The battle keeps its `BattleState`, with these results:

| State | After the switch |
| --- | --- |
| Round counter | Continues. If the abstract phase had three rounds, the first round on the grid is round 4. |
| Morale checks made and triggers used | Kept. |
| An unused free round for the party, in `monsters_hold_rounds` | Kept, and used on the grid. |
| Concentration, hiding, weapons being reloaded, melee history, retainers' checks | Kept. |
| Effects and conditions | Kept. |
| `range_scale` | Set to 1. |
| `advance_feet` and `arrived_round` | Cleared. The grid replaces them. |
| `EncounterGroup.distance_feet` | Stays at the distance the group had when the grid opened or when it joined the battle later. |
| Each group's gap | Decides where the group goes, as [From gaps to squares](#from-gaps-to-squares) describes. |

`_range_scale` in `crawl/_party_location.py` reads the scale from the open battle. When it becomes 1, every rate and range in the rules, views, and previews changes with it.

### From gaps to squares

osrlib takes each group's gap before it clears the advances. The gap decides what happens to the group:

| Group | What happens |
| --- | --- |
| Already fled | Nothing. It's out of the battle. |
| Gap of 120 feet or less | It's placed on the field, whether or not it's a runner. A runner on the field runs for an edge. |
| Gap over 120 feet, a runner with a positive running rate and a monster that can move | The group escapes. `_leave_helpless_behind` first splits off any monsters that can't move. They become an approaching group at the same distance. |
| Gap over 120 feet, any other group | The group approaches from that distance. This includes runners unable to move and groups with no living monsters, since fallen monsters can rise again. |

Placement on the open field takes no draw:

1. **The party** forms up at its anchor, `(6, 12)`, facing east, in ranks as wide as the party's chosen columns. Members who had advanced farther stand in front, then those who arrived in an earlier round, then marching order. The ranks extend west of the anchor, as `place_combatants` forms them on any field.
2. **Each group on the field** forms up around the square on row 12 that's its gap east of the party's anchor, at 5 feet per square and rounded up. A group is never placed nearer than one square, so its column runs from 7 to 30. Groups are placed in order of gap and then encounter order, each taking the nearest free squares among those nearer its own square than the party's anchor. A combatant with no free square left is returned in `Placement.unplaced` and joins `waiting` once.
3. **Facing.** Members face east, and monsters face the party's anchor.
4. **The fallen.** A fallen member lies at the party's anchor, and a fallen monster of a group on the field lies at its group's square. A body fills no square, as on any grid, so the living stand where placement puts them. This keeps a monster that can rise again, and a member who can be raised, on the field. A body placed during a command counts as fallen before that command, so a monster that rises later in the same command stands on a free square, as `_stand_risen` moves one that fell on the grid.

The party forms up again at the switch, so a member who stayed far behind the others stands in a rear rank, and a member who had passed a group stands in front of it again. The abstract phase measures along one line and has no positions to carry beyond the order of the ranks and each group's gap.

The field runs west to east whichever way the party was marching. Otherwise, its orientation could show a lost party that it's off course.

A battle that opens on the grid is placed the same way, with each group's gap equal to its encounter distance.

## The open field

The field is the same in every battle: 37 squares wide and 25 high, with no walls or blocked squares. The party's anchor is `(6, 12)` and the monsters' anchor is `(36, 12)`, on the east edge. All 124 boundary edges are exits.

Placement at the switch doesn't use the monsters' anchor, because each group forms up around the square for its gap. The anchor is where monsters enter after the grid opens. By then the party is often fighting near column 30, so an anchor there would put new arrivals among the party. At the edge, they come on behind the monsters already there.

The dimensions come from the rules of the game:

| Part | Squares | Reason |
| --- | --- | --- |
| East of the party's anchor, to column 30 | 24 | The 120 feet at which the grid opens. |
| West of the party's anchor | 6 | The 30 feet in `CORRIDOR_MARGIN_FEET`, the margin a map-derived field leaves. A party of seven fits there in single file. |
| East of column 30 | 6 | The same margin. Rear ranks of a group at 120 feet stand there, and later groups come on there. |
| To each side of the center row | 12 | 60 feet, half the distance at which the grid opens, which leaves room to go around a line of enemies. |

The field has 925 squares. Two groups of 100 goblins at 30 and 60 feet all fit on it.

The grid is stored as a `TacticalBattle` whose `field` is `None`, as it is on a supplied field, because there are no dungeon cells under it. Turns, movement, attacks, morale, previews, and saves run through the code that already handles a supplied field.

## Numbers in each phase

The abstract phase uses wilderness rates and ranges. The grid phase uses dungeon rates and ranges.

| Measure | Abstract phase | Grid phase |
| --- | --- | --- |
| Movement at 120'(40') | 120 feet per round | 40 feet (8 squares) per round |
| Short bow, long range | 450 feet | 150 feet |
| *Fire ball* range | 720 feet | 240 feet |
| *Fire ball* radius | 20 feet | 20 feet |
| Melee reach | 5 feet | Adjacent squares |
| A routed group escapes | Beyond 360 feet | At the edge of the field |

The grid phase departs from the SRD, which says of the wilderness that "ranges and movement rates are tripled". With tripled movement, a member could cross the 24 squares between the party and a group at 120 feet in one round, and most combatants could reach any other or leave the field on their first turn. At dungeon rates, the same member needs three rounds. The front rank and the choice of when to withdraw then matter as they do in a dungeon.

No measure on the grid stays tripled. The greatest distance at which a group forms up is one that a dungeon encounter can roll.

A shot can change range band at the switch. A short bow has a target 125 feet away at short range in the abstract phase, and one 120 feet away at long range on the grid. Both sides are affected alike.

A square is 5 feet on every battlefield in osrlib, so `TacticalView` and the previews need no field for the scale. A client that already assumes 5-foot squares is correct on a hex.

## Groups that are still far away

`TacticalBattle.approaching` maps each approaching group's ID to its distance in feet from the party's anchor. The session omits this field from a save when it's empty.

- An approaching group can't attack or cast, and nobody can target it.
- In the player view, `EncounterGroupView.approaching` is true. `EncounterGroupView.distance_feet` shows the group's distance while it has a living monster and `None` otherwise. The referee reads `TacticalBattle.approaching`.
- Players can track even a group of invisible monsters, just as they can in the abstract phase. Only the referee sees an invisible monster's entry event.
- The party can't win while a living monster is still approaching.

`approaching` holds only groups that haven't fled. Whatever marks a group fled removes it, such as `SetGroupMorale` with a score of 2. A group that splits off an approaching group, through `_split_off_shaken` or `_leave_helpless_behind`, joins `approaching` at the same distance. The event that reports the split gives that distance.

### Approach and arrival

At each `DeclareTacticalRound`, before initiative, the session tries to place waiting combatants first, then groups that reached 120 feet in an earlier round. Entry still happens when surprise holds the monsters, but they can't act or approach that round. A free round for the monsters skips both entry and approach.

Approach takes no random draw.

1. **Check runners.** A runner still approaching escapes if its running rate is positive and at least one living monster can move. `_leave_helpless_behind` splits off the monsters that can't move before the session emits `MonsterEscapedEvent`.
2. **Move the remaining groups.** Each advances at three times the encounter rate of its slowest living monster able to move. Double that speed if every living monster in the group is hasted. A group with no mobile monsters stays put. Movement stops at 120 feet.
3. **Check for an empty field.** If no living monster is on the field or waiting to enter and no group is at 120 feet, the nearest group with a living monster arrives at 120 feet regardless of speed. The session compares distances after movement and breaks ties in encounter order. Monsters whose group fled have already left the queue.
4. **Report changed distances.** The players get one `GroupApproachedEvent` (`tactical.group.approached`) per group whose distance changed.

Loading a save between arrival and entry restores `approaching=True` and `distance_feet=120` in the player view for a group with a living monster.

If the last monster dies more than 120 feet away, its group stays in `approaching` until a monster rises. If the last monster dies at 120 feet, the session removes the group from `approaching` at the next declaration and places its bodies at the monsters' anchor.

### Entering a crowded field

An approaching group gives the party at least one round of warning when it reaches 120 feet. On a full supplied field, the wait can last several rounds. The group stays at 120 feet until a square opens. When the first monster enters, the group leaves `approaching`, its dead lie at the monsters' anchor, and any survivors that don't fit join `waiting`. Each monster that enters gets a `tactical.combatant.entered` event.

1. On the open field, a monster tries the 25 squares of the east edge first. It takes the free square in column 36 nearest the monsters' anchor, preferring the northern square in a tie. The edge is 150 feet from the party's starting position, so the group's distance can increase on entry. This step applies only when the encounter has no supplied field and the battlefield and both anchors match `open_field()`.
2. For any other entry, or if the east edge is full, the combatant tries its side's anchor and the squares next to it. If they're taken, it takes the free square nearest the anchor anywhere on the field. A combatant that finds no free square waits.

### Reinforcements and NPC parties

`SpawnMonsters` takes one of four paths, and each monster is placed or queued once. A monster that's dead, fled, or already queued isn't queued again.

| Phase | Distance | What happens |
| --- | --- | --- |
| Abstract | Leaves an opening group | The group joins, and the switch follows in the same command. |
| Abstract | Leaves no opening group | The group joins the abstract battle. |
| Grid | 120 feet or less | The monsters join `waiting` directly and [try to enter](#entering-a-crowded-field) at the next declaration. |
| Grid | More than 120 feet | The group joins `approaching` at that distance. |

During the abstract phase, the session uses the `ActionPolicy` registered for a group. For an NPC party without a registered policy, it uses `NpcPartyPolicy`. On the grid, monsters and NPC parties use the same built-in behavior as in a dungeon's tactical battle. The session stops calling registered policies.

osrlib doesn't model encirclement in either phase.

## A field from the referee

With `combat_mode="tactical"`, a referee can send `SetBattlefield` on a hex. The battle never waits for the referee.

| When | What it does |
| --- | --- |
| In `encounter` or `battle` mode | Stores the field for the grid phase without affecting the abstract rounds. |
| In `tactical` mode, before the first round on the grid is declared and before any free round for the monsters on the grid | Replaces the field and places everyone on it again. |
| In `tactical` mode, after that | Refused with `tactical.field.round_declared`. |

A supplied field uses `place_combatants` and only the exits the referee gives it. Groups on the field form up around the monsters' anchor. The fallen lie at their side's anchor. Approaching groups [enter when there's room](#entering-a-crowded-field).

`TacticalBattle.opened_after` records how many rounds the battle had completed when the grid opened. The session omits it from saves when it's zero. On the grid, `SetBattlefield` allows a replacement only while `battle.round` equals `opened_after` and no round is in progress. Replacing the field preserves `opened_after` and `approaching`.

A free round for the monsters in the abstract phase counts as a round before the grid opened, so the referee can still replace the field after it. A free round for the monsters on the grid ends the time for replacing it, as in a dungeon.

When a day of flight starts, `_run_for_a_day` in `crawl/_flight.py` clears `EncounterState.supplied_field` and `campfire` even if the party stays on the same hex.

## Leaving the field

A member leaves the field only when `MoveCombatant.exit` contains the key of an exit beside the last square of the path. A path that continues past the boundary gets `tactical.move.illegal_step` with the problem `out_of_bounds`, and an exit that isn't beside the last square gets `tactical.move.no_exit`.

A member who leaves the field rejoins the party if the battle ends another way. If neither side has won, `_settle` in `crawl/_tactical_turns.py` checks for flight with `_party_fled` in `crawl/_tactical_battle.py`. The party has fled if at least one member has left and nobody who can move remains on the field. The party carries members who can't move.

`_flee` uses the last member's exit and calls `_start_flight` in `crawl/encounter.py` to start flight. On a hex, `_flight._run` resolves the same wilderness evasion as a formation retreat.

1. `battle.ended.fled` ends the battle. The monsters count as attackers, which can add `encounter.stance.changed`, and surprise no longer applies.
2. If no group pursues, `encounter.evasion.succeeded` ends the encounter with no roll.
3. Otherwise, `encounter.evasion.rolled` reports the wilderness evasion roll to the referee. On a success, `encounter.evasion.succeeded` ends the encounter.
4. On failure, `encounter.evasion.pursuit` starts a day of flight. If the party falls or no pursuer remains, flight ends without a heading or a catch-up roll.
5. Otherwise, `encounter.flight.rolled` reports the random heading to the referee. The referee gets the heading without a catch-up roll if the party reaches shelter in a town, can no longer run or has no faster pursuer. Otherwise the event includes the roll. The players see `encounter.flight.caught`, `encounter.flight.pursued` or `encounter.flight.sheltered`.

Groups on the field, waiting to enter or still approaching can all pursue. The exit doesn't determine the party's heading. Evasion and Pursuit says "The fleeing side moves in a random direction". If the pursuers catch the party, the gap is 5 feet, so a battle that follows starts on the grid.

A monster that's routed or turned runs to the nearest exit it can reach. Its group has fled when every living monster in it has left the field. That replaces the 360-foot rule of the abstract phase.

## What the players see

The player view of an open field shows all of it: `width`, `height`, and `origin` have values, `seen` is `None`, and `exits` lists the whole boundary. The player's copy of `tactical.field.open` includes the width and height. A map-derived field hides its size because the size could reveal unexplored rooms. The open field is the same in every battle, so its size reveals nothing.

The distances of approaching groups reveal nothing new either, because the player view shows every group's count and distance in the abstract phase, invisible groups included. The previews leave out monsters the party can't see, as in a dungeon.

The party sees every monster on the field that isn't invisible. `EncounterGroupView.lit` comes from `_group_lit`, which checks light in both phases. Daylight lights every group unless magical darkness puts the light out. A campfire reaches 30 feet from the party line in the abstract phase and from the party's anchor on the grid.

A stationary *silence* at the encounter site prevents party members from casting in both phases. NPC adventurers ignore it in the abstract phase. On the grid, it also prevents NPC adventurers from casting. Both `_silenced` in `crawl/_tactical_magic.py` and `_hex_silence` in `crawl/_tactical_monsters.py` call `_in_stationary_silence` in `crawl/_spells.py`.

*Web* and burning oil leave nothing on the squares, and a door action gets `tactical.door.supplied_field`, as on a supplied field.

A dungeon level with `light="open_sky"` is still a dungeon level. Its battles start on the grid at any distance, on a map-derived or supplied field.

## What changes in the API

| Member | Behavior on a hex |
| --- | --- |
| `BattlefieldSetEvent`, code `tactical.field.open` | The battle starts on or moves to an open field. |
| `GroupApproachedEvent`, code `tactical.group.approached` | Players see the group's ID, the same naming fields as in `GroupMovedEvent` and `distance_feet` from the party's anchor at the switch and after each approach. |
| `EncounterGroupView.approaching` | True while the group is approaching. |
| `MonstersLeftBehindEvent.distance_feet`, `MonsterFledEvent.distance_feet` | For a group that splits off an approaching group, the approach distance. |
| `TacticalBattle.opened_after` | Optional. The number of rounds before the grid opened. |
| `TacticalBattle.approaching` | Optional. Each approaching group's distance in feet from the party's anchor. |
| `Ruleset.combat_mode` | `"tactical"` also applies on a hex when a group that's willing to fight is within 120 feet. |
| `SessionMode.TACTICAL`, `BattleState.grid` | The session enters `tactical` and sets `grid` when an opening group brings the battle to the grid. |
| `BattleState.range_scale` | The multiplier is 3 until the grid opens and 1 after. |
| `BattleState.round` | Can be above 0 when a tactical battle opens. |
| `SetBattlefield` | With a tactical ruleset, `allowed_modes_under` includes `battle` as well as `encounter` and `tactical`. |
| `EncounterState.supplied_field` | Allowed on a hex. A day of flight clears it. |
| `EncounterGroupView.distance_feet` | See [distances for approaching groups](#groups-that-are-still-far-away). |
| `SpawnMonsters` | On a hex grid, [the group's distance determines whether it queues or approaches](#reinforcements-and-npc-parties). |
| `tactical.field.abstract` | Means only that `combat_mode` is `"abstract"`, in `encounter` mode. In `battle` mode under that ruleset, `SetBattlefield` still gets `session.command.wrong_mode`. |
| `tactical.field.round_declared` | Counts rounds from when the grid opened. |
| `tactical.door.supplied_field` | Also applies on an open field. |
| `combat.attack.out_of_reach` | In the abstract phase, also refuses a melee attack on a group the member can't close with because of the 120-foot limit. |
| `PartyRanksChangedEvent` | Not emitted once the grid is open. |
| `EncounterGroup.distance_feet` | For current distances on the grid, read [the player or referee view](#groups-that-are-still-far-away). |

`DeclareTacticalRound`, `MoveCombatant`, `TakeTacticalAction`, `EndTacticalTurn`, and the three `preview_tactical_*` functions work on a hex as they do in a dungeon.

`"tactical"` covers every battle without a second ruleset field. A save stores the mode and the grid, so it always shows which phase a battle is in. A game that wants abstract battles throughout uses `"abstract"`.

## Saves and replay

osrlib 4.0 writes schema 7 saves. The grid has two optional fields, `opened_after` and `approaching`. `range_scale` records the current multiplier, and `EncounterGroup.distance_feet` records the group's distance when the grid opened or when the group joined later.

When loading a save, `_open_state_problems` and the grid checks in `persistence.py` enforce these rules.

- `tactical` mode is allowed on a hex when the ruleset's `combat_mode` is `"tactical"` and the grid's `field` is `None`.
- `supplied_field` is allowed on a wilderness encounter.
- The range scale must be 3 on a hex without a grid and 1 everywhere else.
- `opened_after` must be from 0 to `battle.round`, 0 in a dungeon, and below `battle.round` while a round on the grid is open.
- Each key of `approaching` must be a group of the encounter that hasn't fled, at a distance of at least 120 feet, and none of its monsters may be in `positions`, `waiting`, or `left`. `approaching` must be empty in a dungeon.
- No ID may appear twice in `waiting`, or in both `waiting` and `positions`.
- On a hex, each monster of a group that hasn't fled, living or fallen, must be on the field, waiting, gone by an exit, or in an approaching group. A fallen monster can rise again and needs a place to stand.

### Saves from 3.2.0

A 3.2.0 save in `battle` mode on a hex under a tactical ruleset is the same as one from the abstract phase. It loads, and the battle moves to the grid at the next check that finds an opening group: the end of its next round, or a spawn before that. A battle that ends in that round, or whose near groups are all runners, has no switch. A save with the sides already in melee plays its next round as an abstract round, with the melee attacks the save's positions allow, and then the grid opens with the sides one square apart. osrlib doesn't treat such a save as a special case.

osrlib 3.2.0 reads up to schema 6. It raises `SaveVersionError` for every save written by 4.0, including saves of games that use only abstract combat.

### Logs from 3.2.0

`replay_session` runs a log with the rules of the installed version and stops at the first command the session refuses. It doesn't compare the result with the saved state. A 3.2.0 log in which a tactical game fought on a hex isn't guaranteed to replay as it played:

- **No group came within 120 feet of a member, and nobody closed that far:** The replay is the same as in 3.2.0.
- **A check found an opening group:** The replay opens the grid. If the log then holds a `resolve_battle_round` for that battle, it's refused with `session.command.wrong_mode`, and `replay_session` raises `ContentValidationError`.
- **A side closed past 120 feet:** The closing limit changes the round. The replay can refuse a melee attack with `combat.attack.out_of_reach`, or accept every command and end in a different state.

For an exact replay, use the version that recorded the log. `replay_game` with `recorded_engine_version` raises `ReplayVersionError` before it runs a log from another version. A save whose log can't be replayed can still load and play.

## Tests

- `test_tactical_field.py` checks the open field's dimensions, anchors, exits, placement and facing.
- `test_travel.py` checks the switch at 120 feet, closing, groups that won't fight, campfire light and wilderness flight. In `test_a_tactical_battle_on_a_hex_moves_to_the_grid_at_120_feet`, the gap closes from 420 to 180 to 120 feet in two rounds.
- `test_commands.py` and `test_tactical_battle.py` cover when the referee can supply or replace a battlefield. The battle tests also cover approach, entry, crowded fields and placement events.
- `test_tactical_magic.py` checks stationary *silence* on the grid. `test_persistence.py` checks that a 3.2.0 save can resume in the abstract phase and move to the grid.

## Work

- [#1062](https://github.com/mmacy/osrlib-python/pull/1062) defines `OPEN_FIELD_FEET`, `open_field`, `open_field_square` and `place_on_open_field` in `crawl/tactical.py` and tests the field and placement rules.
- [#1067](https://github.com/mmacy/osrlib-python/pull/1067) implements the switch, closing limit, approach and entry, referee fields, flight, events and save checks.
- [#1075](https://github.com/mmacy/osrlib-python/pull/1075) documents [how to upgrade a client](guides/upgrading-to-4.md), [how to run the battle](guides/tactical-combat.md#switch-to-the-grid-on-a-hex) and [why close combat on a hex uses dungeon distances](adaptations.md#close-combat-on-a-hex-uses-dungeon-distances).

# Phase 24 plan: tactical battles on a hex

**Proposed for osrlib 4.0.** With `Ruleset.combat_mode="tactical"`, a battle on a wilderness hex starts as an abstract battle while the sides are far apart. When they come within 120 feet, the same battle moves onto a small, empty grid of 5-foot squares and plays like a tactical battle in a dungeon.

The baseline is osrlib 3.2.0 (`f8cf0343`), where a battle on a hex is abstract from start to finish, whatever the ruleset says.

## The design in brief

- **Distance decides when the grid opens.** The battle moves to the grid when a group that's willing to fight is within 120 feet of a member. A battle that starts that close starts on the grid.
- **The battle never moves back.** Once it's on the grid, it stays there until it ends.
- **The grid uses dungeon numbers.** A square is 5 feet, as it is everywhere in osrlib. Movement and ranges are no longer tripled.
- **osrlib builds the field.** It's 37 by 25 squares with no walls. Building it takes no random draw and needs no referee.
- **Groups farther away arrive later.** They approach off the field, where they can't attack or be attacked, until they come within 120 feet. They enter in the round after that, at the edge of the field.
- **Every edge of the field is an exit.** When the party leaves, it goes through the wilderness evasion roll and day of flight that follow a retreat in 3.2.
- **`"tactical"` covers every battle.** There's no new ruleset field and no new command. This design needs no schema change.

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
| Approaching group | A group that's off the field in the grid phase because it's more than 120 feet away. |
| Anchor | The square a side forms up around and where its waiting combatants enter the field. |
| Range scale | `BattleState.range_scale`, which multiplies movement rates and ranges. |

## The switch

### When it happens

The battle moves to the grid when the ruleset's `combat_mode` is `"tactical"`, the party is on a hex, and at least one opening group exists. osrlib checks at three points, each time after the steps that can take a group out of the fight:

1. **When the battle opens.** On a hex, `start_battle` first runs `_flee_if_unwilling` for each group, `_split_off_shaken`, and `_check_ends`. If the battle hasn't ended, it checks for an opening group. A group that won't fight therefore never opens the grid, and a battle that ends as it opens never has one. The ranks events that open an abstract battle are sent only if the battle stays abstract, after those steps. Under an abstract ruleset, `start_battle` is unchanged.
2. **At the end of each round of the abstract phase.** The check comes after the round's last `_check_ends`, so it uses the positions and morale the round ended with. A group whose morale breaks in the round it reaches 120 feet is a runner and doesn't open the grid.
3. **When a group joins the battle,** such as from `SpawnMonsters`. The check comes after the join has run `_flee_if_unwilling` for the new group.

The 120 feet comes from the SRD. Dungeon Adventuring puts wandering monsters "2d6 × 10 feet away", so 120 feet is the greatest distance a dungeon encounter rolls. Wilderness Adventuring uses "4d6 × 10 yards", or "1d4 × 10 yards" if either side is surprised, so 120 feet is also the greatest distance rolled with surprise and the least rolled without it. A battle that opens at a distance rolled with surprise therefore starts on the grid.

### Free rounds

A free round is played once, in the phase the battle is in when the round comes.

- **A battle that starts on the grid** handles free rounds as a dungeon battle does.
- **A battle that starts in the abstract phase** plays a free round for the monsters as an abstract round and checks for the switch after it. A free round for the party that's still unused at the switch, in `monsters_hold_rounds`, is used on the grid.

### Closing stops at 120 feet in the abstract phase

A member at 120'(40') and a group with the same rate can together close 240 feet in a round of the abstract phase. Without a limit, they could reach melee before the grid opened.

In the abstract phase of a tactical game on a hex, a move to close therefore stops 120 feet from the other side instead of 5. The rule has these parts:

- **It applies group by group.** The stop is 120 feet between a member and a group that has a living monster, hasn't fled, and isn't a runner. Against a runner, or a group with no living monster, the stop is 5 feet, as in 3.2, so a member can still strike a fallen monster that could rise. `_close_advance` limits a member's move against the target and against each other living group that stands between the member and the target, and uses the stop that fits each. A group the member has already passed doesn't hold the member back. `_closing_distance` applies the same stop to a group's move.
- **Nobody is moved back.** A member or group already nearer than its stop stays where it is.
- **The declaration check and the round use the same calculation.** A refused declaration takes no draw and changes nothing.
- **A melee attack on a group that's out of reach is refused** with `combat.attack.out_of_reach`, as in 3.2. A member can still close with a runner and attack it in melee. An attack with a weapon that can be thrown is a missile attack beyond 5 feet and follows the missile rules, including `combat.attack.out_of_range`.
- **A move that only closes stays legal** and stops at the limit.

Missile attacks, spells, and retreats work as in 3.2. The limit is measured to the members a group can see, as closing is in 3.2, and the switch measures to every living member. The grid can therefore open with a gap under 120 feet, and placement accepts any gap.

### What the client receives

The command that causes the switch returns these events after the events of the round, spawn, or opening that caused it:

1. `MonsterEscapedEvent` for each far runner that escapes at the switch.
2. `BattlefieldSetEvent`, with the new code `tactical.field.open` or, on a supplied field, `tactical.field.supplied`.
3. One `CombatantPlacedEvent` for each living combatant on the field. The fallen get none, as `TacticalView.combatants` lists no fallen member. A client reads fallen monsters from `TacticalView.bodies`.
4. One `GroupApproachedEvent` for each approaching group with a living monster. The last abstract event measured the group from the party line, and this one gives the distance the grid phase starts from.

When a battle starts on the grid, a free round for the monsters follows these events, as in a dungeon.

`GameSession.mode` changes from `battle` to `tactical`. The client then reads `EncounterView.tactical` and sends `DeclareTacticalRound`. A client reads the view again at the switch, because every rate, range, and distance in it changes.

A loop that sends `ResolveBattleRound` while the mode is `battle` stops at the switch. In a tactical game on a hex, the end of `battle` mode doesn't mean the end of the battle. `EncounterView.in_battle` stays true through both phases.

No `PartyRanksChangedEvent` follows the switch. The ranks events of the abstract round that caused it come before it, as in 3.2. `GameSession._between_rounds` skips the ranks event when `battle.grid` is set, including for a `SpawnMonsters` that caused the switch, and still runs `_note_damage`.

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
| `EncounterGroup.distance_feet` | Stays at the value it had when the grid opened, as it does in a dungeon, where the grid opens with the encounter. |
| Each group's gap | Decides where the group goes, as [From gaps to squares](#from-gaps-to-squares) describes. |

`_range_scale` in `crawl/_party_location.py` reads the scale from the open battle. When it becomes 1, every rate and range in the rules, views, and previews changes with it.

### From gaps to squares

osrlib takes each group's gap before it clears the advances. The gap decides what happens to the group:

| Group | What happens |
| --- | --- |
| Already fled | Nothing. It's out of the battle. |
| Gap of 120 feet or less | It's placed on the field, whether or not it's a runner. A runner on the field runs for an edge. |
| Gap over 120 feet, a runner with a movement rate above 0 and a monster that can move | It has escaped, with `MonsterEscapedEvent`. `_leave_helpless_behind` first splits off the monsters that can't move, as it does before an escape in 3.2, and the group left behind becomes an approaching group at the same distance. |
| Gap over 120 feet, any other group | It becomes an approaching group at that distance. This includes a runner that can't move, because of a condition or a movement rate of 0, which stays where it is, as in 3.2, and a group with no living monster, so a monster that can rise again isn't lost. |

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

The abstract phase keeps the numbers from 3.2. The grid phase uses dungeon numbers.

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

An approaching group is recorded in a new optional field, `TacticalBattle.approaching`, which maps the group's ID to its distance in feet from the party's anchor. The field is omitted from a save when it's empty. `EncounterGroup.distance_feet` keeps its meaning.

While a group is approaching:

- It can't attack or cast, and nobody can target it. Neither side can attack the other without reply.
- `EncounterGroupView.approaching` is true in the player view, and `EncounterGroupView.distance_feet` shows its distance when it has a living monster. The distance is measured from the party's anchor, not from the nearest member. The referee view contains `EncounterState` and `BattleState`, so a referee reads `TacticalBattle.approaching`. Both stay true and at 120 feet while a group that has arrived waits for the next round, so a client that loads a save in that round still shows what's coming.
- The players see it even when all its monsters are invisible. In the abstract phase, `GroupMovedEvent` and the player view already show the count and distance of every group, whatever the party can see. An invisible monster's entry onto the field is for the referee only, as in a dungeon.
- It still counts toward the end of the battle as it does in 3.2, so the battle doesn't end in victory while a living monster is out there.

`approaching` holds only groups that haven't fled. Whatever marks a group fled removes it, such as `SetGroupMorale` with a score of 2. A group that splits off an approaching group, through `_split_off_shaken` or `_leave_helpless_behind`, joins `approaching` at the same distance. The event that reports the split gives that distance.

### Approach and arrival

Approach happens at the start of each round the party declares, before initiative. The groups that arrived in an earlier round and the waiting combatants enter first, and then the other approaching groups move. A group that arrives therefore enters in the next round, and the party always has a round between hearing that a group is 120 feet away and seeing it on the field. Approach doesn't happen in a round the monsters are held, or in a free round for the monsters.

1. **A group that has become a runner has escaped if its movement rate is above 0 and one of its monsters can move,** with `MonsterEscapedEvent`, after `_leave_helpless_behind` has split off the monsters that can't move.
2. **Each other approaching group moves** by three times the encounter rate of its slowest living monster that can move, because it's still at outdoor distances. The move stops at 120 feet. A group with no monster that can move stays where it is. A new event, `GroupApproachedEvent` with the code `tactical.group.approached`, reports the group and its distance after the move to the players, once.
3. **A group at 120 feet has arrived.** It stays in `approaching` at 120 feet, where it can't attack or be attacked, until the next round is declared. Then it leaves `approaching`, and its living monsters enter with `tactical.combatant.entered`, as reinforcements do in 3.2, and take their turns in that round. Its fallen monsters lie at the monsters' anchor. On the open field, the group comes on at the east edge, 150 feet from where the party formed up, so its distance can be higher after it enters than the 120 feet reported before.
4. **An empty field brings the next group.** If no living monster is on the field, none is waiting, and no other group is at 120 feet, the nearest approaching group with a living monster arrives at once, at 120 feet, whatever its rate, and enters in the next round. A waiting monster whose group has fled has left the queue by then, so it doesn't delay the arrival. Ties go to encounter order. The party waits at most one round for an empty field to fill, and a group that can't move can't keep a battle open. A group whose last monster dies while it's more than 120 feet away stays in `approaching` until one of its monsters rises. If it had already arrived at 120 feet, it leaves `approaching` when the next round is declared, and its bodies are laid at the monsters' anchor.

Approach takes no draw. A save made between a group's arrival and its entry stores the group in `approaching` at 120 feet, and it loads to the same views.

### Entering a crowded field

In 3.2, a waiting combatant enters at its side's anchor or one of the squares next to it, up to nine in all, and waits when they're taken. A hex battle changes this in two ways:

- **On the open field, a waiting monster takes a square on the east edge first.** It enters at the free square of column 36 nearest the monsters' anchor, and the northern one of two at the same distance. A group therefore comes on beside a party that stands at the edge, not behind it. Column 36 has 25 squares. The rule for other fields applies only when they're all taken. A field from the referee uses that rule from the start, and so does any grid whose battlefield or anchors aren't those of `open_field()`.
- **A waiting combatant that finds its anchor and the squares next to it taken enters at the free square nearest the anchor,** over the whole field. The party therefore can't hold a group off the field by standing on the monsters' anchor.

A combatant waits only when the field has no free square, which a supplied field smaller than the battle can cause, as in 3.2. An arrived group with no square to enter stays at 120 feet. The open field has 925 squares and exits on every side, so it can't stall this way. #1064 covers the supplied field.

### Reinforcements and NPC parties

`SpawnMonsters` takes one of four paths, and each monster is placed or queued once. A monster that's dead, fled, or already queued isn't queued again.

| Phase | Distance | What happens |
| --- | --- | --- |
| Abstract | Leaves an opening group | The group joins, and the switch follows in the same command. |
| Abstract | Leaves no opening group | The group joins the abstract battle, as in 3.2. |
| Grid | 120 feet or less | The group joins `waiting` and enters at the next round by the rules in "Entering a crowded field", whatever its distance. On the open field, that's the east edge first. |
| Grid | More than 120 feet | The group joins `approaching` at that distance. |

An NPC party acts in the abstract phase as in 3.2: a policy registered for its group decides first, and `NpcPartyPolicy` otherwise. On the grid, it acts as an NPC party does in a dungeon's tactical battle, which ignores registered policies.

osrlib doesn't model encirclement in either phase.

## A field from the referee

A referee can send `SetBattlefield` on a hex, and no battle waits for one.

| When | What it does |
| --- | --- |
| In `encounter` mode | Stores the field for the grid phase. The abstract phase, if there is one, is unchanged. |
| In `battle` mode, before the switch | Stores the field, as above. This mode is new for the command, and only under a tactical ruleset. An abstract ruleset still refuses it with `session.command.wrong_mode`. |
| In `tactical` mode, before the first round on the grid is declared and before any free round for the monsters on the grid | Replaces the field and places everyone on it again. |
| In `tactical` mode, after that | Refused with `tactical.field.round_declared`. |

A supplied field uses its own anchors and `place_combatants`, so every group on the field forms up around the monsters' anchor, as on a supplied field in a dungeon. It has only the exits the referee gives it. The fallen lie at their side's anchor. Approaching groups keep approaching and enter at the supplied monsters' anchor.

In 3.2, the command refuses a field in `tactical` mode once `battle.round` is above 0. After an abstract phase, that check would always refuse the field, because the battle has already counted rounds. A new optional field, `TacticalBattle.opened_after`, records how many rounds the battle had when the grid opened, and the command compares `battle.round` with it. It's omitted from saves when it's 0, so dungeon saves don't change. A replacement field keeps `opened_after` and `approaching`.

A free round for the monsters in the abstract phase counts as a round before the grid opened, so the referee can still replace the field after it. A free round for the monsters on the grid ends the time for replacing it, as in a dungeon.

A day of flight takes the encounter to another place, where a stored field no longer fits. `_run_for_a_day` in `crawl/_flight.py` clears `EncounterState.supplied_field` where it clears `campfire`, whether or not the party changes hex.

## Leaving the field

A member leaves the field only when `MoveCombatant.exit` contains the key of an exit beside the last square of the path. A path that continues past the boundary gets `tactical.move.illegal_step` with the problem `out_of_bounds`, and an exit that isn't beside the last square gets `tactical.move.no_exit`.

A member who has left is out of the battle while others are still fighting, and rejoins the party if the battle ends another way. Victory and defeat are checked first. Otherwise, when a member has left and no member who can move is still on the field, the party has fled, and members who can't move are carried.

`_party_fled` in `crawl/_tactical_battle.py` handles a party that flees the grid, as it does in a dungeon. On a hex, it reaches the wilderness branch of `_start_flight` in `crawl/encounter.py` and then `crawl/_flight.py`, the path a formation retreat takes from an abstract hex battle in 3.2. The events and their visibility are the ones that path emits in 3.2:

1. `battle.ended.fled` ends the battle. The monsters count as attackers, which can add `encounter.stance.changed`, and surprise no longer applies.
2. If no group pursues, `encounter.evasion.succeeded` ends the encounter with no roll.
3. Otherwise, `encounter.evasion.rolled` reports the wilderness evasion roll to the referee. On a success, `encounter.evasion.succeeded` ends the encounter.
4. On a failure, `encounter.evasion.pursuit` starts a day of flight. When a faster pursuer can catch the party, `encounter.flight.rolled` reports that roll to the referee. The day can end with `encounter.flight.caught`, `encounter.flight.pursued`, or `encounter.flight.sheltered`, or with none of them when no pursuer is left or the party falls during the day.

Every group that would pursue after a formation retreat counts as a pursuer, wherever it stood: on the field, waiting, or approaching.

The party runs in a random direction, whichever edge it crossed. Evasion and Pursuit says "The fleeing side moves in a random direction". If the pursuers catch the party, the encounter is at 5 feet, so a battle that follows starts on the grid.

A monster that's routed or turned runs to the nearest exit it can reach. Its group has fled when every living monster in it has left the field. That replaces the 360-foot rule of the abstract phase.

## What the players see

The player view of an open field shows all of it: `width`, `height`, and `origin` have values, `seen` is `None`, and `exits` lists the whole boundary. The player's copy of `tactical.field.open` includes the width and height. A map-derived field hides its size because the size could reveal unexplored rooms. The open field is the same in every battle, so its size reveals nothing.

The distances of approaching groups reveal nothing new either, because the player view shows every group's count and distance in the abstract phase, invisible groups included. The previews leave out monsters the party can't see, as in a dungeon.

Sight and light on the grid follow the rules of a dungeon's tactical battle: the party sees every monster on the field that isn't invisible, and `EncounterGroupView.lit` comes from `_group_lit`. Daylight on a hex lights every group, and magical darkness and carried lights work as they do in a dungeon. One rule is new. `_group_lit` checks a campfire only in an abstract battle, so on the grid a campfire lights a group that has a monster on the field within 30 feet of the party's anchor, where osrlib places the fire.

A stationary *silence* covers the whole encounter in both phases. On a grid with no dungeon cells, every check that a tactical cast makes for it must call `_in_stationary_silence` from `crawl/_spells.py`, for members and for NPC casters. `_silenced` in `crawl/_tactical_magic.py` looks for a dungeon cell and raises `ValueError` on a hex, and the NPC casting checks in `crawl/_tactical_monsters.py` don't look for stationary *silence* at all.

*Web* and burning oil leave nothing on the squares, and a door action gets `tactical.door.supplied_field`, as on a supplied field.

A dungeon level with `light="open_sky"` is still a dungeon level. Its battles start on the grid at any distance, on a map-derived or supplied field.

## What changes in the API

| Member | Change |
| --- | --- |
| `BattlefieldSetEvent`, code `tactical.field.open` | New. The battle moved to, or started on, an open field. It needs an entry in the event code registry in `crawl/events.py` and a template in `messages.py`. |
| `GroupApproachedEvent`, code `tactical.group.approached` | New. An approaching group's distance from the party's anchor, at the switch and after each move. It contains the group's ID, the naming fields of `GroupMovedEvent`, and `distance_feet`, and it has player visibility, as `GroupMovedEvent` does. |
| `EncounterGroupView.approaching` | New. True while the group is an approaching group. |
| `MonstersLeftBehindEvent.distance_feet`, `MonsterFledEvent.distance_feet` | For a group that splits off an approaching group, the approach distance. |
| `TacticalBattle.opened_after` | New and optional. The number of rounds before the grid opened. |
| `TacticalBattle.approaching` | New and optional. Each approaching group's distance in feet from the party's anchor. |
| `Ruleset.combat_mode` | `"tactical"` also applies on a hex when a group that's willing to fight is within 120 feet. |
| `SessionMode.TACTICAL`, `BattleState.grid` | Possible on a hex, and can start during a battle. |
| `BattleState.range_scale` | Still the multiplier in force. On a hex it's 3 until the grid opens and 1 after. |
| `BattleState.round` | Can be above 0 when a tactical battle opens. |
| `SetBattlefield` | Allowed in `battle` mode under a tactical ruleset, through `allowed_modes_under`. `allowed_modes`, which holds under every ruleset, doesn't change. |
| `EncounterState.supplied_field` | Allowed on a hex. A day of flight clears it. |
| `EncounterGroupView.distance_feet` | Shows an approaching group's distance instead of `None`. |
| `SpawnMonsters` | On a hex grid, a group spawned more than 120 feet away approaches before it enters. The docstring of `distance_feet` needs this. |
| `tactical.field.abstract` | Means only that `combat_mode` is `"abstract"`, in `encounter` mode. In `battle` mode under that ruleset, `SetBattlefield` still gets `session.command.wrong_mode`. |
| `tactical.field.round_declared` | Counts rounds from when the grid opened. |
| `tactical.door.supplied_field` | Also applies on an open field. |
| `combat.attack.out_of_reach` | In the abstract phase, also refuses a melee attack on a group the member can't close with because of the 120-foot limit. |
| `PartyRanksChangedEvent` | Not emitted once the grid is open. |
| `EncounterGroup.distance_feet` | In a tactical battle, the group's distance when the grid opened. The docstring says "the distance the encounter opened at", which is the same thing in a dungeon. |

`DeclareTacticalRound`, `MoveCombatant`, `TakeTacticalAction`, `EndTacticalTurn`, and the three `preview_tactical_*` functions work on a hex as they do in a dungeon.

`"tactical"` covers every battle without a second ruleset field. A save stores the mode and the grid, so it always shows which phase a battle is in. A game that wants abstract battles throughout uses `"abstract"`.

## Saves and replay

This design needs no schema change. osrlib is on schema 7 for reasons of its own (#1068), and a 3.2.0 save loads through that migration. The guide to saves says that new optional fields can use the same version, and that renaming a field, removing one, or changing its meaning requires a new one. This design adds two optional fields and one event, and every existing field keeps its meaning. `range_scale` is still the multiplier in force, and `EncounterGroup.distance_feet` is still the group's distance when the grid opened.

`_open_state_problems` in `persistence.py` keeps its checks for towns, dungeon references, and pursuit, and changes these:

- `tactical` mode is allowed on a hex when the ruleset's `combat_mode` is `"tactical"` and the grid's `field` is `None`.
- `supplied_field` is allowed on a wilderness encounter.
- The range scale must be 3 on a hex without a grid and 1 everywhere else.
- `opened_after` must be from 0 to `battle.round`, 0 in a dungeon, and below `battle.round` while a round on the grid is open.
- Each key of `approaching` must be a group of the encounter that hasn't fled, at a distance of at least 120 feet, and none of its monsters may be in `positions`, `waiting`, or `left`. `approaching` must be empty in a dungeon.
- No ID may appear twice in `waiting`, or in both `waiting` and `positions`.
- On a hex, each monster of a group that hasn't fled, living or fallen, must be on the field, waiting, gone by an exit, or in an approaching group. A fallen monster can rise again and needs a place to stand.

### Saves from 3.2.0

A 3.2.0 save in `battle` mode on a hex under a tactical ruleset is the same as one from the abstract phase. It loads, and the battle moves to the grid at the next check that finds an opening group: the end of its next round, or a spawn before that. A battle that ends in that round, or whose near groups are all runners, has no switch. A save with the sides already in melee plays its next round as an abstract round, with the melee attacks the save's positions allow, and then the grid opens with the sides one square apart. osrlib doesn't treat such a save as a special case.

osrlib 3.2.0 refuses a save made in the grid phase of a hex battle, and one with a stored field on a hex.

### Logs from 3.2.0

`replay_session` runs a log with the rules of the installed version and stops at the first command the session refuses. It doesn't compare the result with the saved state. A 3.2.0 log in which a tactical game fought on a hex isn't guaranteed to replay as it played:

- **No group came within 120 feet of a member, and nobody closed that far:** The replay is the same as in 3.2.0.
- **A check found an opening group:** The replay opens the grid. If the log then holds a `resolve_battle_round` for that battle, it's refused with `session.command.wrong_mode`, and `replay_session` raises `ContentValidationError`.
- **A side closed past 120 feet:** The closing limit changes the round. The replay can refuse a melee attack with `combat.attack.out_of_reach`, or accept every command and end in a different state.

Other 3.2.0 logs aren't affected. The determinism guide already says to use the same osrlib version for an exact replay. `replay_game` with `recorded_engine_version` raises `ReplayVersionError` before it runs a log from another version. A save whose log can't be replayed still loads and plays.

## Release

Release this as **4.0.0**, a major version. The README promises semantic versioning for public APIs, and the docstring of `Ruleset.combat_mode` in 3.2 promises that combat outside a dungeon is always abstract. A client written to that promise breaks: its tactical game on a hex changes to `tactical` mode partway through a battle, refuses `ResolveBattleRound` from then on, and refuses a melee attack from beyond 120 feet. The changelog entry goes under `Changed` and tells such a client to check the mode after every command in a battle.

## Tests

Extend the existing files. No golden file changes, and the suite needs no new sweep or fuzz test. Each case uses a fixed seed and scenario.

| Where | What to check |
| --- | --- |
| `test_tactical_field.py` | The open field's size, anchors, and exits. Placement for gaps of 0, 5, 60, and 120 feet, for two groups with different gaps, for two groups with the same gap, and for a party in one, two, and three columns. |
| `test_commands.py` | `SetBattlefield` is allowed in `battle` mode only under a tactical ruleset. |
| `test_travel.py`, a new test named `test_a_tactical_battle_on_a_hex_moves_to_the_grid_at_120_feet` | A battle at 420 feet between sides that each move 120 feet per round stays abstract with tripled numbers, stands at 180 feet after one round, and stops at 120 feet after the next. The grid opens at the end of that round with dungeon rates and ranges. The round counter continues, no ranks event follows the switch, and the battle survives a save and a replay. A battle at 120 feet starts on the grid. |
| `test_travel.py` | In the abstract phase, a melee attack on a group 240 feet away is refused with no draw, and a member closes with a runner and attacks it. |
| `test_travel.py` | A near group that won't fight leaves as the battle opens, and the battle stays abstract while another group is 700 feet away. |
| `test_travel.py`, the short bow test | `SetBattlefield` is accepted before the battle. The other assertions stay, because a battle at 450 feet is still abstract. |
| `test_travel.py` | The last member leaves by an edge with a group still approaching, and the evasion roll and day of flight follow. The flight clears a supplied field. With no pursuer, the party gets away with no roll. |
| `test_travel.py`, a new campfire test on the grid | The fire lights a group with a monster 20 feet from the party's anchor but not one 45 feet from it. The existing abstract campfire test stays. |
| `test_tactical_battle.py` | An approaching group moves, shows its distance, arrives, and enters at the east edge in the next round. The players hear of a group of invisible monsters as they do in the abstract phase. The group doesn't move while the monsters are held. It arrives at once when the field is empty and nothing is waiting, and doesn't when a nearer group is waiting, unless that group has fled. A runner with a movement rate of 0 doesn't escape. A group spawned on the grid at 60 feet and one at 300 feet take their two paths, each monster queued once. A group at 120 feet is still marked as approaching, also after a save and a load. A group that splits off an approaching group approaches at the same distance, and the battle ends when both are dead. |
| `test_tactical_battle.py` | `SetBattlefield` works before the switch and twice after it, and is refused once a round on the grid is declared. The player's copy of `tactical.field.open` has the width and height. A `SpawnMonsters` that causes the switch ends with the placement events and the distance of each approaching group. |
| `test_tactical_battle.py` | A monster killed in the abstract phase lies on the field after the switch and can be targeted there. A waiting monster on the open field enters at the free square of the east edge nearest the anchor, and next to the edge when all 25 squares there are taken. On a supplied field, it enters at the anchor, next to it, or at the nearest free square. |
| `test_tactical_magic.py` | A stationary *silence* stops a member's cast and an NPC's cast on a hex. |
| `test_persistence.py`, with one new file in `tests/saves` | A 3.2.0 save in the middle of a hex battle under a tactical ruleset loads, plays an abstract round, and moves to the grid. A save with a group approaching loads and plays on. A save whose `approaching` names a group on the field, or whose open round is the one in `opened_after`, is refused. A save taken after `SetGroupMorale` makes an approaching group flee loads. |

## Work

Use one pull request per item. Every pull request that changes behavior adds its `CHANGELOG.md` entry.

1. **Build the field and place the combatants.** In `crawl/tactical.py`, add one constant and three pure functions, with their tests in `test_tactical_field.py`. Nothing calls them yet, so this item changes no behavior.
    - `OPEN_FIELD_FEET = 120`, the distance at which the grid opens and the longest gap that `open_field_square` accepts.
    - `open_field() -> SuppliedField`, which returns the 37 by 25 battlefield with its anchors and exits.
    - `open_field_square(gap_feet) -> Square`, which returns the square on row 12 where a group with that gap forms up.
    - `place_on_open_field(field, member_ids, groups, *, columns) -> Placement`, where `groups` gives each group's ID, gap in feet, and living monster IDs in encounter order. It returns the squares and facings that [From gaps to squares](#from-gaps-to-squares) describes for the living, with anyone who doesn't fit in `Placement.unplaced`. The caller places the fallen with `open_field_square`.
2. **Fight on the grid on a hex.** This item turns the feature on, and it's one pull request because no part of it is correct without the others. It adds the switch and its three checks, the closing limit, the carry-over, approaching groups and their event, the entry rule for a crowded field, the four paths of `SpawnMonsters`, `SetBattlefield` in `battle` mode with `opened_after`, the save checks, the campfire rule, the *silence* checks, the cleared field after a day of flight, the event codes and messages, and the tests. It updates the docstrings that say hex battles are abstract, including `Ruleset.combat_mode`, `BattleState.range_scale`, `EncounterGroup.distance_feet`, `SetBattlefield`, `SpawnMonsters.distance_feet`, and the module docstrings of `crawl/battle.py` and `crawl/tactical.py`, and the two existing tests that pin the old modes of `SetBattlefield` in `test_commands.py` and `test_travel.py`. This needs item 1.
3. **Update the guides and the register.** Revise the tactical combat, overland travel, sessions and commands, views and visibility, ruleset options, determinism and saves, and LLM referees guides, and `docs/front-ends/tactical-battle.md`. Add the register entry below and revise the entries listed after it. This needs item 2.
4. **Release 4.0.0.** This needs items 1 through 3.

Item 2 can be started while item 1 is in review, against the four names item 1 defines. Item 3 can be drafted from this plan at any time and checked against the code when item 2 is merged.

## Entry for the adaptations register

Add this entry after "Areas, reach and sight in the open":

> ### Close combat on a hex uses dungeon distances
>
> Wilderness Adventuring triples distances outdoors.
>
> > **Ranges and movement rates:** Are measured in yards, instead of feet. This means that ranges and movement rates are tripled.
>
> Under `combat_mode="tactical"`, osrlib applies that rule only while the sides are more than 120 feet apart. The battle is abstract until then, with tripled rates and ranges. When a group that's willing to fight is within 120 feet of a member, the battle moves to a grid of 5-foot squares and uses the rates and ranges of a dungeon. A member who moves 120 feet per round before the switch moves 40 feet, or 8 squares, after it. The battle doesn't move back.
>
> Four more rulings keep close combat on the grid and every battle moving:
>
> - Before the grid opens, a move to close stops 120 feet from a group that's willing to fight, so the two sides meet on the grid.
> - The party forms up again in its ranks when the grid opens, and each group stands as far from the party as it was from the nearest member.
> - A group that's still more than 120 feet away stays off the grid, approaches at the tripled rate, and can't attack or be attacked. It comes on at the edge of the grid in the round after it's within 120 feet.
> - When no monster is left on the grid or waiting to enter, the nearest group off it arrives at once, and enters in the next round.
>
> A wilderness encounter can start 240 yards away, which is 144 squares of 5 feet. A battlefield that large is unusable on a client with a small viewport, such as a phone. Starting the grid at 120 feet keeps it to the distances a dungeon encounter rolls, which Dungeon Adventuring puts at "2d6 × 10 feet away".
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
- **What the players are shown.** Add that the players see all of an open field and the distances of approaching groups.

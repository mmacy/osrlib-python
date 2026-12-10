# Phase 20 plan: tactical combat

Phase 20 of [the osrlib spec](spec.md) adds a second combat mode, the tactical battle, in which every combatant stands on a grid built from the dungeon map and combat runs in the style of SSI's Gold Box games. A game chooses it with one `Ruleset` field. The range-track battle stays the default and doesn't change. The maintainer approved the design on 2026-12-09, including the choice of how a side's turn is ordered under side initiative. The release is 2.23.0. Everything is additive within `SCHEMA_VERSION` 4.

## Goal

A game can run any battle on a grid of 5-foot squares, where each combatant has a square and a facing, moves by a path, and acts on its own turn, under the same B/X rules the range-track battle applies. Today every battle runs on a one-dimensional range track: each monster group has one distance from the party line, each member has an advance along it, and one `ResolveBattleRound` command resolves a whole round. That model has no positions across the track, no facing, and no flanking, so a game that wants to show a fight on a map has nothing to draw, and rules that depend on position (an attack from behind, an area's footprint, a gaze in melee) are read by osrlib's adaptations for the track instead of by geometry.

## Evidence

The SRD's combat procedure is written for a table with miniatures or a map, and most of the tactical mode's rules rest on it directly. Each ruling below sits next to the SRD text it rests on, quoted exactly from `srd/`. Where the SRD is silent, the ruling is marked as osrlib's own.

| Ruling | Page | SRD text |
| --- | --- | --- |
| Spells and melee movement are declared before initiative. | Combat | "Players must inform the referee if they intend to cast a spell or move when in melee. Other actions need not be declared." |
| Scroll reads are declared as casts, a member's gaze defense is declared for the round, and the weapon that decides slowness is declared, because initiative order reads it. | | osrlib's ruling. The range-track battle already reads a scroll read as a cast and takes the gaze defense in the round's declaration. |
| A side acts in the order movement, missiles, spells, melee, and the other side then does the same. | Combat | "Winning side acts: Monster morale, Movement, Missile attacks, Spell casting, Melee attacks" and "Other sides act: In initiative order." |
| `tactical_side_turns="phases"` keeps that order across a side's members, so no member moves after another has attacked. | Combat | As above. |
| `tactical_side_turns="combatants"` gives each member a whole turn in the order the player chooses, and side initiative decides only which side goes first. | | osrlib's ruling, after the Gold Box convention. |
| Under individual initiative each combatant takes a whole turn in the rolled order. | Combat | "Instead of an initiative roll per side, a roll may be made for each individual involved in a battle, modified by DEX." |
| `EndTacticalTurn(delay=True)` moves the actor to the end of the round's order. | | osrlib's ruling. The SRD has no delayed action. |
| A slow actor's whole turn comes last. | Combat | "Combatants attacking with two-handed melee weapons ... always act last in the round, as if they had lost initiative." |
| A combatant's movement budget is its encounter rate. | Encounters | "During encounters, a character can move up to one third of their base movement rate per round in feet (in the dungeon) or yards (in the wilderness)." |
| The budget applies to every combatant, each at its own rate. | Combat | "Combatants can move up to their encounter movement rate each round." |
| Squares are 5 feet, and a 10-foot cell is two by two squares. | Combat | Melee attacks "Are possible when opponents are 5’ or less from each other." The square size is osrlib's ruling, chosen so that melee reach is the neighbouring squares and so that it matches the 5-foot frontage the range track already uses. |
| A 10-foot passage fits two combatants abreast. | Other Combat Issues | "The referee should judge the number of opponents that can attack a single combatant, bearing in mind the combatant’s size and the available space around them." The same section's 10' passage line gives room for two or three characters side by side, and a 10-foot cell is two squares wide. |
| A straight step costs 2 points and a diagonal step 3, the budget is the encounter rate in feet times 2/5, and missile and spell ranges use the same measure. | | osrlib's ruling. A straight step is 5 feet and a diagonal 7.5 feet, so a 40' encounter rate buys 16 points, which is 8 straight steps. |
| Melee reaches the eight neighbouring squares, and a missile needs a target that isn't adjacent. | Combat | Melee attacks "Are possible when opponents are 5’ or less from each other." Missile attacks "Are possible when opponents are more than 5’ from one another." |
| A combatant next to an able enemy moves only by a declared fighting withdrawal or retreat. | Combat | "When in melee with a foe, only the following forms of movement are possible:" |
| A fighting withdrawal moves at half rate and never nearer an enemy the combatant started next to. | Combat | "Fighting withdrawal: The combatant moves backwards at up to half their encounter movement rate. There must be clear space behind the combatant." |
| A retreat moves at full rate with no action, and attackers get +2 and ignore the shield that round. | Combat | "Retreat: The combatant turns and flees from melee, moving up to their full encounter movement rate. This round: the retreating combatant may not attack; the opponent gains a +2 bonus to all attacks against the retreating combatant and ignores any AC bonus due to the combatant’s shield (if applicable)." |
| A mover who steps next to an enemy stops there. | Combat | The "In Melee" rule above, read at the moment the mover comes into melee. |
| A declared caster doesn't move and takes no other action. | Combat | "Sole action: When casting a spell, no other actions may be taken in the round." "No movement: The spell caster cannot move and cast a spell in the same round." |
| A declared caster who is hit or fails a saving throw before the cast loses the spell. | Combat | "If a spell caster loses initiative and is successfully attacked or fails a saving throw before their turn, the spell being cast is disrupted and fails. It is removed from the caster’s memory as if it had been cast." |
| Spells check line of sight between squares. | Combat | "Line of sight: Unless noted in a spell’s description, the intended target (a specific monster, character, object, or area of effect) must be visible to the caster." |
| A melee attack from the target's rear arc ignores the target's shield, for any attacker. | Other Combat Issues | "Attacking from Behind: AC bonuses from shields are negated." The rear arc, the three squares behind a combatant, is osrlib's ruling. |
| A thief's rear-arc melee attack on a target another combatant has struck in melee since the target's last turn is a back-stab. | Thief | "When attacking an unaware opponent from behind, a thief receives a +4 bonus to hit and doubles any damage dealt." Reading a foe busy with another attacker as unaware is osrlib's ruling, behind `Ruleset.back_stab_engaged_foe`. |
| The facing rules (a combatant faces the way it steps and the target it attacks, and a melee attack turns its target toward the attacker unless it came from the rear arc) are osrlib's. | | osrlib's ruling. The SRD has no facing. |
| The surprise free round keeps its back-stab. | Encounters | "One side surprised: The side that is not surprised gains a one round advantage. The surprised side cannot act that round." |
| There are no attacks of opportunity and no guarding. | Combat | The SRD has neither. The "In Melee" movement rule above is what keeps a front line in place. |
| Monsters are placed at the rolled encounter distance. | Encounters | "Dungeon: 2d6 × 10 feet." |
| A group that fails morale runs for the nearest exit. | Morale (Optional Rule) | "Higher than morale score: The monster will surrender or attempt to flee." |
| A monster opens doors, stuck ones included, unless they are wedged or held by magic it can't pass. | Dungeon Adventuring | "Monsters that live in the dungeon can usually open doors (even stuck doors), unless they are blocked, magically closed, or wedged shut with spikes." |
| *Sleep* takes the aimed group's creatures in range and sight. | Sleep | "Range: 240’". The page gives a Hit Dice budget and no area, so which creatures it can reach is osrlib's ruling. |
| *Confusion* and *haste* fill their count nearest the centre first, with ties in spawn order. | Confusion, Haste | "3d6 creatures within a 30’ radius area" and "Up to 24 creatures in a 30’ radius area". The order of filling is osrlib's ruling. |
| An area spell's centre is any square in range and sight. | Fire Ball | "Flame streaks towards a point within range and detonates in a 20’ radius sphere." |
| *Lightning bolt* doesn't bounce, as today. | Lightning Bolt | "Bouncing: If the lightning bolt hits a solid barrier before its full length is reached, it is reflected and travels for any remaining distance of its full length in the direction of the caster." osrlib leaves this out (see "Left out"). |
| Breath shapes map to squares. | Dragon | "Cloud: 50’ long, 40’ wide, 20’ high." "Cone: 2’ wide at the mouth, 30’ wide at far end." "Line: 5’ wide along whole length." |
| The sea dragon's spittle is a 20-foot cloud centred on an aimed square within 100 feet. | Dragon | "Poison spittle, 100’ range, 20’ diameter. Save versus breath or die." |
| A breath with no range in the data takes one target in the breather's line of sight. | Hellhound | "2-in-6 chance per round of breathing fire. One target." |
| A petrifying gaze reaches adjacent creatures at the start of the gazer's turn, except those averting their eyes or using a mirror. | Basilisk | "Unless averting eyes or using a mirror, characters in melee are affected each round." |
| *Bless* reads "not in melee" as "not next to an enemy". | Bless | "Allies within a 20’ square area who are not yet in melee gain a +1 bonus to attack and damage rolls and a +1 bonus to morale." |
| Positions end with the battle. | Encounters | "An encounter is assumed to take at least one full turn to complete, including time to rest, regroup, clean weapons, bind wounds, and so on, afterwards." |

## Design rules

1. **The SRD and the spec decide every rules question.** A convention from grid-based computer games is adopted only where the SRD is silent, as an entry in `docs/adaptations.md` locked by a named test.
2. **The range-track battle doesn't change in behavior.** A characterization golden merges before any refactor of `battle.py` and stays the same byte for byte through the phase.
3. **The geometry is a kernel module.** `osrlib.core.tactical` takes no session and makes no draws.
4. **Everything is additive.** New `Ruleset` fields have defaults that keep today's battle, the new session mode and commands are new values and types, and `SCHEMA_VERSION` stays 4. The release is 2.23.0.

## The switch, the state, and the layers

- `Ruleset.combat_mode` takes `"range_track"` (the default) or `"tactical"`. It is a documented adaptation. The branch is inside `start_battle`, which every path that opens a battle already calls: monsters that attack, pursuers that catch the party, and `EngageBattle`.
- `SessionMode.TACTICAL` is a new mode, because the mode decides which commands the session accepts. The range-track `ResolveBattleRound` is refused in it, and the tactical commands are refused in `battle` mode.
- `session.battle` stays set during a tactical fight, so every rule that reads the battle's bookkeeping finds it. `BattleState.grid` is a `TacticalBattle` in a tactical fight and `None` in a range-track one. It contains the battlefield, each combatant's square and facing, and a `TacticalRound`.
- A tactical round spans many commands, and a save can fall in the middle of one. `TacticalRound` therefore contains everything that a round needs from one command to the next: the order, who has acted, declared and disrupted casts, retreats, gaze defenses, the side's phase, and the working state that the range-track round keeps in memory for the length of one command.
- The battle bookkeeping that both modes use is shared: `hiding`, `morale`, `melee_engagements`, `concentration`, and `fired_last_round`.
- `osrlib.core.tactical` is a new public kernel module: `Battlefield`, squares, an eight-way `Facing`, step and path costs, reachability, deterministic shortest paths, line of sight, the rear arc, and the squares that each spell, breath, and wand shape covers. It imports nothing from `osrlib.crawl`.
- `osrlib.crawl.tactical` and private `_tactical_*` modules contain the state models, battlefield derivation and placement, the command handlers, the default monster policy, and the preview.

## The battlefield

- A square is 5 feet on a side, so a 10-foot cell is two by two squares.
- Walls are thin edges between squares, as in the dungeon model, and a door is an edge too. A square can also be blocked.
- **The derived field.** The session floods from the party's cell through open edges and open doors. It takes a keyed room whole, follows a corridor for the encounter distance plus 30 feet, and spans at most 64 cells each way. An edge where the flood stopped at open floor or an open door is an *exit*, a way off the field. A closed door on the boundary is a *door exit*, a wall until it opens. A secret door the party hasn't found is a wall.
- **The numbering.** The squares of a derived field are numbered on the dungeon level, two to a cell, so cell `(x, y)` holds the squares from `(2x, 2y)` to `(2x + 1, 2y + 1)`. A front end draws the battle over its map without an offset, and no square's numbers tell the players how far the field runs into ground they haven't seen.
- **The explicit field.** A referee command hands the open encounter a `Battlefield`, which replaces derivation for that fight. An authored battlefield on `KeyedEncounter` is deferred (see "Left out").
- **Placement takes no draws.** The party forms ranks in marching order from an anchor in its cell, back from the monsters and never ahead of its front rank, as many abreast as `Party.columns` and the space allow, facing the monsters. The monsters fill squares by walking cost from an anchor at the rolled encounter distance in the party's sight. Each side keeps to the squares nearer its own anchor by walking cost, so nobody starts across a wall from their side. For a keyed encounter the session limits the monsters to the area's squares. A combatant that finds no room waits off the field and enters when a later round opens, and so does a group that joins the battle later.

## The round

1. `DeclareTacticalRound` contains what is declared before initiative: spells and scroll reads, melee movement (fighting withdrawal or retreat) for members next to an enemy, each member's gaze defense, and the weapon that decides slowness. NPC adventurers declare at the same point.
2. `roll_initiative` runs with the existing `Participant` model.
3. Under side initiative, each side acts as a block, and `Ruleset.tactical_side_turns` chooses how the block is ordered. The maintainer chose this on 2026-12-09.
    - `"phases"` (the default) follows the SRD's order. The player sends commands for any member, and the side's phase only moves forward, through movement, missiles, spells, and melee. So no member moves after another member has attacked, and a command that would move the phase back is refused at no cost.
    - `"combatants"` gives each member a whole turn, movement and then one action, before the next member starts, in the order the player chooses. Side initiative decides only which side goes first.
4. Under individual initiative, every member and every monster is a participant and takes a whole turn in the rolled order, under either value of `tactical_side_turns`. `EndTacticalTurn(delay=True)` moves the actor to the end of the round's order, once a round and before the actor has moved or acted.
5. Slow weapons and fixed first or last places keep their meaning. A slow actor's whole turn comes last, and a monster group with a fixed place takes its turns first or last as it does today.
6. Monster turns run inside the player's commands. When a command ends the party's part of the order, the session runs the monsters' turns that follow through a private tactical policy, which draws its choices only from the monster-action stream, until a party member's turn comes up or the round ends. The round ends with the existing end-of-round helper.

The commands are these:

| Command | What it does |
| --- | --- |
| `DeclareTacticalRound` | Opens a round with the declarations above, then rolls initiative. |
| `MoveCombatant` | Moves the acting combatant along a path of squares, within its budget. |
| `TakeTacticalAction` | Takes one `TacticalAction`, structured like `BattleDeclaration`, so the existing item, scroll, give, wake, and turning checks are reused. |
| `EndTacticalTurn` | Ends the actor's turn, or with `delay=True` moves the actor to the end of the round's order. |

## Movement and melee

- A straight step costs 2 points and a diagonal step 3. A combatant's budget is its encounter rate in feet times 2/5, and *haste* doubles the rate as it does today. The same measure gives missile and spell range: a path cost of `p` is `p × 5/2` feet.
- Melee reach is the eight neighbouring squares. A missile attack needs a target that isn't adjacent.
- A diagonal step can't cut a wall corner. A combatant can cross an ally's square but can't stop in it. An enemy's square blocks.
- A combatant next to an able enemy is in melee. It moves only by a declared fighting withdrawal, at half rate and never nearer an enemy it started next to, or a declared retreat, at full rate with no action, which gives attackers the existing +2 and lets them ignore its shield that round.
- A mover who steps next to an enemy stops there.
- There are no attacks of opportunity and no guarding, because the SRD has neither. The SRD's melee movement rule keeps the front line in place.
- A member on a square that touches a door opens or closes it as the turn's action, on a field built from the map, with the refusals in the order `OpenDoor` and `CloseDoor` use. The member at the door turns its key and passes its *wizard lock*, and nobody forces a stuck door in a battle. Opening a door springs its open-trigger room traps that hit one creature, on the member who opened it.
- A monster opens a door by the test the chase applies to a pursuer, as its action, planning its path as if every door it can open stood open. A fleeing monster counts a door exit it can open as an exit.
- The battlefield follows the dungeon's door states after every command, so a door a referee or a spell opens or shuts changes the field.

## Facing and the back-stab

- Facing is state, never a command. The player view shows it for every combatant the party can see.
- A combatant faces the way it steps and the target it attacks. A melee attack turns its target toward the attacker, unless the attack came from the target's rear arc. The target stays turned until its next turn.
- The rear arc is the three squares behind a combatant: the square directly behind it and the two beside that square. A melee attack from the rear arc sets `AttackContext.behind_target` for any attacker, so the target's shield doesn't count.
- A thief's rear-arc melee attack on a target that another combatant has struck in melee since the target's last turn also sets `target_unaware`. That gives the class ability's +4 to hit and double damage, and sets `AttackRolledEvent.back_stab`. This reading sits behind `Ruleset.back_stab_engaged_foe`, which is on by default.
- The other two routes stay as they are: the back-stab in the party's surprise free round, and the hide in shadows and move silently route with `back_stab_needs_both_skills`.

## Spells, areas, and special monsters

- Single-target and up-to-N spells check range and line of sight between squares.
- Areas map to squares by geometry. `Ruleset.aoe_friendly_fire` keeps its meaning: with it on, an area covers every creature on its squares that the spell's page scope names, friends included, and with it off, an area aimed at the other side never catches a creature of the caster's side.
- A declared caster doesn't move and takes no other action. A caster who takes no action keeps the spell. A declared caster loses the spell the moment an attack hits them or they fail a saving throw before the cast.
- *Sleep* takes the aimed group's creatures that are in range and in sight, weakest first within its Hit Dice budget.
- *Confusion* and *haste* fill their count with the creatures nearest the centre first, with ties in spawn order.
- A cone or a line can be aimed at any square.
- A cone, a line, or a cloud breath starts at the breather's square and points toward the square of a member the breather sees, the aim that catches the most members it sees, then the fewest of its own side, then the member first in marching order, with no draw. The sea dragon's spittle is a 20-foot cloud centred on such a square within 100 feet. A breath that would catch no member it sees isn't used, and a breather doesn't move or strike that turn.
- A breath with no range in the data, such as the hellhound's, takes one member the breather sees in its line of sight, at any distance.
- A petrifying gaze reaches the members on the eight squares next to the gazer at the start of the gazer's turn, before it moves or attacks, except those averting their eyes or using a mirror. A member declares the guard in `TacticalDeclaration.gaze_defense`.
- A curse made together, such as five sprites', is led by the monster whose turn it is when enough of its group are on the field and haven't finished their turns, at a member in its line of sight. The others' turns end with the curse.
- An NPC adventurer band follows `NpcPartyPolicy`'s rules measured on the grid. An NPC caster declares its spell before initiative, is disrupted as a member is, and casts by the grid's targeting. A cure goes by touch, and its target holds its square until the cure is cast. An NPC also shoots, drinks a healing potion, wakes a sleeping band member next to it, and back-stabs by the engaged-foe route.
- A group that is running neither breathes, gazes, curses, nor declares a spell.
- A fallen monster's body lies on the square where it fell and stops nobody's move or sight. A member next to it can strike it, and a member farther off can shoot at it or throw a flask at it in range and sight, with no attack roll, so fire can be put to a fallen troll. A damaging spell can't name a body. A monster that regenerates gets up on its square, or on the nearest free square it could walk to, or waits off the field when the field has no free square.
- On both tracks, a monster's or an NPC adventurer's invisibility ends as a member's does. An attack ends it once the whole attack action has resolved, and a breath, a share of a curse, or a cast ends it too.
- *Bless* reads "not in melee" as "not next to an enemy".
- An area anchored on its caster is centred on the caster's square.
- *Lightning bolt* doesn't bounce, as today.
- An effect anchored to a 10-foot cell, such as a *web*, covers that cell's four squares. A *web* or a burning-oil pool stays on its cell, and catches or burns a member or a monster who steps into the cell, and a *web* stops the walker on its first square.

## Ending

- Victory and defeat end the battle as they do today.
- A combatant that crosses an exit leaves the fight. When every able member has left, the existing pursuit code takes over through a shared helper, with the exit's direction as `fled_through` and each group's path distance to the exit as its gap. Helpless members are carried, as `Evade` carries them.
- A group that fails morale runs for the nearest exit, and it has fled when it crosses one.
- Positions end with the battle. The party stands on its cell as one body again, as it does after a range-track battle.

## Views and previews

- `EncounterView.tactical` shows the field squares the party has seen, with the walls, exits, doors, and effects that touch them, each visible combatant's square and facing and whether its turn is over, whose turn it is, the phase, each member's declaration, the members who delayed, the casters the players know of, the bodies, and the movement budget left. A front end that loads a save in the middle of a round draws the round from it alone. It is `None` in a range-track battle.
- Three pure preview functions in `osrlib.crawl.tactical` give the choices the session accepts, from the checks the commands run: `preview_tactical_declaration` for the declarations, gaze guards included, `preview_tactical_turn` for a member's moves with their costs and paths, exits, attacks at monsters and at bodies, doors, and magic, and `preview_tactical_area` for the squares and creatures of an aimed area. Each reads the session and changes nothing.
- `GameSession.preview` returns the rejections any command would get, by running it on a copy of the session.
- No player view shows a combatant the party can't see, a square the party hasn't seen, or a monster's hit points.

## Persistence

- `BattleState.grid`, `TacticalBattle`, `TacticalRound`, and `SessionMode.TACTICAL` are additive within `SCHEMA_VERSION` 4. A save written before the phase loads with `grid` unset.
- A save can fall between any two tactical commands. Loading it and sending the rest of the commands gives the same game as the uninterrupted run, and a replay from the seed and the command log gives the same game too.
- The new commands and their events are new types, which the schema rule admits within a version.

## Reuse

The tactical battle calls the range-track battle's existing rules helpers for blows, hit effects, the gaze roll, morale, disruption, concentration, hiding, items, and the end of a round, among them `_party_blow`, `_apply_hit_effects`, `_gaze`, `_group_morale`, `_watch_disruption`, `_back_stab_from_hiding`, `_resolve_magic_item_use`, and `_round_passes`. The seams chunk prepares them:

- The geometry those helpers read becomes an interface, with a range-track implementation and a grid implementation.
- Three resolvers come out of the round handler: a party attack on a named target, a breath on named targets, and one member's magic.
- The start of a flight is factored out of the battle's ending check, so the tactical exit can call it.
- The door lookups take a position and a direction, not only the party's cell.

## Left out

| Item | Why |
| --- | --- |
| Footprints larger than one square | A large monster occupies one square in this phase. Multi-square footprints change pathing, reach, and areas everywhere, and this is a documented limit. |
| Authored battlefields in the adventure document | They add adventure-schema and editor work, and the explicit-field referee command covers the need for now. |
| A public policy protocol for tactical monsters | A grid policy needs a stable interface that the phase hasn't yet tested, so a registered `ActionPolicy` is ignored in a tactical battle. |
| Guarding | The SRD has no guard action. |
| Attacks of opportunity | The SRD has none, and its melee movement rule already keeps a front line in place. |
| Player-side automatic combat | It is a front-end convenience that needs the public policy protocol first. |
| Forcing a door or picking a lock in battle | Forcing adds a STR roll and a failure case to the door action, and the phase opens only doors that open without a roll. |
| Web and burning oil as square-bound areas | They stay location-bound effects on cells, and moving them to squares changes the effects engine. The grid reads a cell's effect for each square in it. |
| *Lightning bolt*'s bounce | osrlib doesn't bounce the bolt on the range track either, and the grid keeps that reading. |
| Wilderness battlefields | osrlib has no wilderness adventuring yet. |

## Chunks

Each chunk is one pull request cut from `origin/main`, with its tests, its `docs/adaptations.md` entries, and its changelog bullet.

| Branch | Contents | Order |
| --- | --- | --- |
| `phase-20-spec` | The `docs/spec.md` changes and this plan. | First |
| `phase-20-characterization` | A session command-log golden covering the range-track battle's rules, with no source change. | Parallel with the kernel |
| `phase-20-seams` | The seams under "Reuse", with every golden, save fixture, and battle test unchanged. | After the characterization |
| `phase-20-kernel-geometry` | `osrlib.core.tactical` with property tests. | Parallel with the characterization |
| `phase-20-field` | Battlefield derivation from the dungeon map, the reader of door states, the anchors, and placement in `osrlib.crawl.tactical`, as pure functions with property tests over generated levels. | After the kernel |
| `phase-20-skeleton` | `combat_mode`, `SessionMode.TACTICAL`, `BattleState.grid`, the explicit-field referee command, `DeclareTacticalRound`, `MoveCombatant`, `EndTacticalTurn`, initiative, `tactical_side_turns` with both orderings for both sides, monsters that move, exits and flight, save checks, and a minimal view. | After the seams and the field |
| `phase-20-attacks` | `TakeTacticalAction` with melee and missile attacks, facing, the rear arc, the three back-stab routes, withdrawal and retreat, hide, and monster melee and shots. | Next |
| `phase-20-magic` | Cast, turn undead, use and give an item, and wake, with shape placement and line-of-sight targeting. | Next |
| `phase-20-monsters` | NPC party declarations and turns, breath, gaze, curse, morale flight, shaken splits, fallen bodies, and the end of a monster's invisibility on an attack. | Next |
| `phase-20-doors` | The open-door action, door exits, monsters opening doors, and the pursuit's door check for open edges. | Next |
| `phase-20-preview` | The three preview functions, `GameSession.preview`, and the complete tactical view. | Next |
| `phase-20-fixes` | Fixes to targets, declarations from members who can't act, the cost of a move out by an exit, the players' copy of a monster's move, and `GameSession.execute`'s `ValueError`. | After the preview |
| `phase-20-preview-monsters` | Gaze guards in the declaration preview, blows and shots at bodies in the turn preview, and the declaring member named in every declaration rejection. | After the monsters |
| `phase-20-goldens` | The tactical goldens for the milestone battle and a monsters battle under each of the three orderings. | After the monsters |
| `phase-20-view` | The open round in the tactical view for a reloaded save, flasks and shots at bodies, and clearer names for preview fields. | After the preview for monsters |
| `phase-20-docs` | A guide page, the register sweep, and edits to the guides and front-end pages that describe battles. | Last |

## Verification

- The tactical goldens, `tests/goldens/phase20_tactical_*.json`, record the milestone battle and a monsters battle under each of the three orderings. `tests/test_tactical_goldens.py` replays each run from its command log, and each run saved and loaded at every command boundary equals the uninterrupted run and the replay.
- The fuzzed command sequences include the tactical commands and never raise.
- Under `"phases"`, a move after the side's first attack is refused at no cost. Under `"combatants"`, a second member can't start until the first member's turn ends.
- The characterization golden and every other range-track golden stay unchanged through every chunk.

## Milestone

Under side initiative with each value of `tactical_side_turns`, and under individual initiative, a party meets goblins in a room off a corridor. The fighter strikes. The thief back-stabs from the rear arc, with `AttackRolledEvent.back_stab` set. A *fire ball* catches creatures by geometry. A declared caster who is hit loses the spell. A group fails morale and leaves by an exit. The party opens a door and flees into a pursuit. No range-track golden changes.

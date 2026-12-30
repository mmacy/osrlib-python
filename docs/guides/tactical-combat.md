# Tactical combat

By default, [`GameSession`][osrlib.crawl.session.GameSession] resolves combat without a battle map, in the style of *The Bard's Tale* and *Wizardry*. In an **abstract battle**, party members stand in ranks and monster groups stand at a distance in feet. One [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] command resolves the whole round.

Set [`Ruleset.combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] to `"tactical"` to fight on a grid of 5-foot squares in the style of SSI's Gold Box games. Dungeon fights start on the grid. On a hex, the grid opens at close range. In a **tactical battle**, each combatant occupies a square, faces one of eight compass directions, moves along a path and acts on an individual turn. Both modes apply the same B/X rules for encounter distance, surprise, reactions, attacks, damage, saving throws, spells, morale, pursuit and experience.

| Aspect | Abstract battle | Tactical battle |
| --- | --- | --- |
| Positions | Group distances in feet from the party line, plus each member's advance | Coordinates and eight-way facing on a dungeon map, an open field, or a field the referee supplies |
| Commands per round | One [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] containing every member's declaration | [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound], followed by [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] and [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction] or [`EndTacticalTurn`][osrlib.crawl.commands.EndTacticalTurn] per member |
| Session mode | `battle` | `tactical` |
| Spatial rules | Ranks, corridor frontage, and distances in feet | Line of sight, rear-arc flanking, area templates, and walls between squares |
| Typical UI | Monster group list and combat menu | Top-down grid of squares, walls, doors, and combatants |

Use abstract battles for text crawlers, single-exchange combat menus, or narrated play, and tactical battles when your front end renders a grid and lets players position each character.

## Enable tactical combat

Pass `Ruleset(combat_mode="tactical")` to [`GameSession.new`][osrlib.crawl.session.GameSession.new]:

```{.python .no-run}
rules = Ruleset(combat_mode="tactical")
session = GameSession.new(party, adventure, seed=9, ruleset=rules)
```

A dungeon fight starts in [`SessionMode.TACTICAL`][osrlib.crawl.commands.SessionMode.TACTICAL] at any distance, even on a level with `light="open_sky"`. A [fight on a wilderness hex](overland-travel.md#fight-in-the-open) can start in `battle` and [move to `tactical`](#switch-to-the-grid-on-a-hex) during play. The session refuses `ResolveBattleRound` in `tactical` and tactical round commands in `battle` with `session.command.wrong_mode`.

Three additional [`Ruleset`][osrlib.core.ruleset.Ruleset] fields configure grid behavior:

- [`tactical_side_turns`][osrlib.core.ruleset.Ruleset.tactical_side_turns] (`"phases"` by default, or `"combatants"`): selects whether party members share side initiative by B/X combat phase or take complete individual turns (see [Declarations, initiative, and turn order](#declarations-initiative-and-turn-order)).
- [`back_stab_engaged_foe`][osrlib.core.ruleset.Ruleset.back_stab_engaged_foe] (`True` by default): allows a thief to back-stab from behind an enemy already attacked in melee since that enemy's last turn (see [Melee, missiles, facing, and back-stabs](#melee-missiles-facing-and-back-stabs)).
- [`readying_takes_action`][osrlib.core.ruleset.Ruleset.readying_takes_action] (`True` by default): with `False`, a member readies a weapon or a shield for free during their own turn with a [`ReadyItem`][osrlib.crawl.commands.ReadyItem] (see [Spells, items, and aiming areas](#spells-items-and-aiming-areas)).

## Switch to the grid on a hex

**Check [`GameSession.mode`][osrlib.crawl.session.GameSession.mode] after every command.** While the battle is still at range, use [`EncounterView.grid_at_feet`][osrlib.crawl.views.EncounterView.grid_at_feet] to mark the threshold on the range track. The session checks the distance when the battle starts, at the end of each abstract round and when a group joins. If a group willing to fight is within 120 feet of any living member, the battle goes straight to `tactical`. The group must have a living monster and still be in the fight. A group that failed morale or whose living monsters are all turned or afraid can't trigger the switch. A battle can end without ever reaching the grid.

1. In `battle`, use [`preview_battle_round`][osrlib.crawl.battle.preview_battle_round] and send `ResolveBattleRound`. To advance, choose `action="move"` with `move="close"` and a `target_group_id`. See [how to close with an orc](overland-travel.md#close-with-an-orc-on-the-road).
2. When the mode changes to `tactical`, [`EncounterView.in_battle`][osrlib.crawl.views.EncounterView.in_battle] stays true. Discard the abstract preview and read the [player view](#the-player-view) again. Draw `encounter.tactical`, refresh [movement rates, ranges and distances](views-and-visibility.md#distances-on-a-hex), and use the [tactical previews](#build-a-turn-loop-from-the-previews). The battle stays on the grid until it ends.

### Close to 120 feet

A member and a group stop closing when they're 120 feet apart if the group has a living monster and is willing to fight. A member can still close to 5 feet to run down a fleeing group or strike a fallen monster in a group with no survivors. The session checks each intervening group with a living monster against its own limit. Groups behind the member or beyond the target don't block the move. A member or group already at the limit or closer stays put, and the session emits no movement event for that attempt. Monsters close on the nearest member they can see, but the switch counts invisible members too. The gap can therefore be less than 120 feet.

If a member can't get within 5 feet, a melee attack with `move="close"` gets `combat.attack.out_of_reach`. The session refuses the whole round without advancing time or rolling any dice. Offer the move alone. A weapon the member can throw, such as a dagger, counts as a missile beyond 5 feet and can get `combat.attack.out_of_range` instead.

### Read the events at the switch

A fleeing group more than 120 feet away escapes if it can move. If some monsters can't move, they stay behind as a separate group. The session reports the split with [`MonstersLeftBehindEvent`][osrlib.crawl.events.MonstersLeftBehindEvent] before the group's [`MonsterEscapedEvent`][osrlib.crawl.events.MonsterEscapedEvent]. After any escapes, look for these events in order.

1. [`BattlefieldSetEvent`][osrlib.crawl.events.BattlefieldSetEvent] gives the width and height. The code is `tactical.field.open` for the [open field](#fight-on-an-open-field) or `tactical.field.supplied` for a [referee's field](#a-battlefield-the-referee-supplies).
2. Each living combatant placed on the field gets a [`CombatantPlacedEvent`][osrlib.crawl.events.CombatantPlacedEvent] with its square and facing. Bodies get no placement event.
3. One [`GroupApproachedEvent`][osrlib.crawl.events.GroupApproachedEvent] (`tactical.group.approached`) follows for each [approaching group](#track-approaching-groups) with a living monster. For example, "The 3 orcs (group-0002) are now 240' away." The starting distance is the gap to the nearest living member before the party forms up again. The last abstract event measured the distance from the party line.

Filter events through [`player_copy`][osrlib.crawl.events.player_copy] before showing them to players. Reread `TacticalView.bodies` for fallen monsters and [each group's distance](views-and-visibility.md#distances-on-a-hex) after the switch.

The round count continues. The switch preserves morale and melee history, retainer checks, concentration, hiding, reloads, effects and conditions. **The whole party forms up again**, wherever the members stood in the abstract phase. The session clears `advance_feet` and `arrived_round`. Use the new squares for movement and targeting.

If the monsters surprise the party, they take their free round in the mode the battle starts in. If an abstract free round brings them close enough, the grid opens afterward. The party can use any remaining free round on the grid.

## Build a turn loop from the previews

A tactical round spans multiple `session.execute` calls, with monster turns resolving automatically inside `CommandResult.events` whenever initiative passes to the monsters. Query the preview functions in [`osrlib.crawl.tactical`][osrlib.crawl.tactical] to offer only legal choices in your UI. Each function reads the session in place without mutating state, advancing the clock, or drawing random numbers, and restricts output to explored squares and visible creatures:

| Function | When to call | Returns |
| --- | --- | --- |
| [`preview_tactical_declaration`][osrlib.crawl.tactical.preview_tactical_declaration] | Between rounds (`not tactical.round_open`) | [`TacticalDeclarationPreview`][osrlib.crawl.tactical.TacticalDeclarationPreview], whose `.members` lists [`TacticalDeclarationOption`][osrlib.crawl.tactical.TacticalDeclarationOption] entries (`.moves`, `.weapons`, `.slow_weapons`, `.spells`, `.scrolls`, and `.gaze_defenses`) |
| [`preview_tactical_turn`][osrlib.crawl.tactical.preview_tactical_turn] | When a member is in `tactical.acting`, and after each command | [`TacticalTurnPreview`][osrlib.crawl.tactical.TacticalTurnPreview] with `.moves`, `.exits`, `.attacks`, `.body_attacks`, `.doors`, `.magic` (spells, items, `turn_undead`, `give_item`, `wake`, and `ready_item`), and `.can_hide`, or `.rejection` when unable to act |
| [`preview_tactical_area`][osrlib.crawl.tactical.preview_tactical_area] | While aiming an area or targeted magic action | [`TacticalAreaPreview`][osrlib.crawl.tactical.TacticalAreaPreview] with `.squares` and `.affected` in resolution order, or `.rejections` |

[`TacticalTurnPreview.moves`][osrlib.crawl.tactical.TacticalTurnPreview.moves] returns [`TacticalMoveOption`][osrlib.crawl.tactical.TacticalMoveOption] entries with `.cost`, `.movement_left`, and `.ends_move` (whether entering that square stops movement). Pass a destination square to [`TacticalTurnPreview.path`][osrlib.crawl.tactical.TacticalTurnPreview.path] to build `MoveCombatant.path`:

```{.python .no-run}
preview = preview_tactical_turn(session, hild.id)
target = preview.moves[-1].square
session.execute(MoveCombatant(character_id=hild.id, path=preview.path(target)))
```

Drive a front-end combat loop with this sequence:

1. Check [`TacticalView.round_open`][osrlib.crawl.views.TacticalView.round_open] on `session.view(Visibility.PLAYER).encounter.tactical`. When `False`, collect choices from `preview_tactical_declaration(session).members` and execute `DeclareTacticalRound`.
2. While `round_open` is `True`, iterate [`TacticalView.acting`][osrlib.crawl.views.TacticalView.acting] and call `preview_tactical_turn(session, member_id)` for each acting member.
3. Execute the player's command: `MoveCombatant`, `TakeTacticalAction` (which ends that member's turn), or `EndTacticalTurn`.
4. Filter `result.events` through [`player_copy`][osrlib.crawl.events.player_copy] to render both the member's action and any monster turns that ran inside the call, then repeat from step 1 until `session.mode` leaves `SessionMode.TACTICAL`.

`preview_tactical_turn` plans one route per reachable square (avoiding visible *webs* and burning oil first, then minimizing cost) and skips squares outside `seen`. A player-drawn path outside `preview.moves`, such as crossing a hazard or stepping into unseen floor, can still be valid. Validate custom commands once before submission with [`GameSession.preview`][osrlib.crawl.session.GameSession.preview], which tests the command on a serialized copy of the session and returns `tuple[Rejection, ...]` (`()` when valid, with `.code` and `.params` on each [`Rejection`][osrlib.core.validation.Rejection]). Do not call `session.preview` on every cursor move, because serialization cost scales with session history.

## The player view

Read [`EncounterView.tactical`][osrlib.crawl.views.EncounterView.tactical] (`session.view(Visibility.PLAYER).encounter.tactical`) to render the battlefield as the party sees it. Squares use `(x, y)` coordinates (`x` increases east, `y` increases south), mapping each 10-foot dungeon cell `(cx, cy)` to the `2x2` block from `(2 * cx, 2 * cy)` to `(2 * cx + 1, 2 * cy + 1)` so a 10-foot corridor fits two combatants abreast. [`TacticalView`][osrlib.crawl.views.TacticalView] groups battlefield state into map geometry, combatants, and round progress:

- **Map geometry**: On a map-derived battlefield, `seen` lists squares from explored or lit dungeon cells, the squares of the combatants and bodies the view lists, and the squares along each open line of sight from a member who isn't blind to a listed monster or a body. The line's squares aren't added to the party's map memory, so they leave `seen` when the line closes. `width`, `height`, and `origin` are `None` so map bounds stay hidden (size your viewport from `seen`). On an [open field](#fight-on-an-open-field) or a custom battlefield from [`SetBattlefield`](#a-battlefield-the-referee-supplies), `width`, `height`, and `origin` define the full rectangle and `seen` is `None`. Outer boundaries act as solid walls unless opened by `exits` or `doors`, while `walls` and `exits` list internal or exit edges touching `seen` as canonical [`edge_key`][osrlib.core.tactical.edge_key] strings (`"{x},{y}:north"` or `":west"`). On a map-derived battlefield, `walls` also lists each side of a seen, unblocked square where the ground ends: the square past it is off the battlefield or is a blocked square outside `seen`, and the side isn't an exit. Draw a wall where a seen square's side is in `walls`, an exit where it's in `exits`, and darkness where the square past it isn't in `seen`. `blocked` lists impassable squares, `doors` lists [`TacticalDoorView`][osrlib.crawl.views.TacticalDoorView] entries (`.squares`, `.sides`, `.open`), and `effects` lists [`TacticalEffectView`][osrlib.crawl.views.TacticalEffectView] entries (`.kind`, `.squares`) for *webs* and burning oil.
- **Combatants and bodies**: `combatants` ([`TacticalCombatantView`][osrlib.crawl.views.TacticalCombatantView]) lists party members on the grid in marching order followed by every living monster on the field that isn't invisible, in the light or not, with `.id`, `.group_id`, `.square`, `.facing` (lowercase [`Facing`][osrlib.core.tactical.Facing] string such as `"northeast"`), `.side` (`"party"` or `"monsters"`), `.able`, and `.turn_over`. Look up member names and hit points on [`PlayerView.party`][osrlib.crawl.views.PlayerView.party] (monster hit points are never exposed). `bodies` ([`TacticalBodyView`][osrlib.crawl.views.TacticalBodyView]) lists the bodies of fallen monsters and NPCs on the field, in the light or not, while `waiting` and `left` list off-grid party members.
- **Round progress**: `round`, `round_open`, `acting`, `movement_left` (`dict[str, int]` keyed by member ID), and `declarations` (`dict[str, TacticalDeclaration]`), along with the initiative and spell-tracking fields covered next.

Use the [group distances in the current view](views-and-visibility.md#distances-on-a-hex) for monsters on the grid and groups still approaching. Light and darkness hide no monster on the grid: invisibility is the only thing that keeps one out of `combatants`, and `player_copy` strips an invisible monster's initiative and moves. [`EncounterGroupView.lit`][osrlib.crawl.views.EncounterGroupView.lit] still reports whether the party's light reaches the group, and [`seen_by`][osrlib.crawl.views.EncounterGroupView.seen_by] lists the members with a line of sight to one of its listed monsters.

## Declarations, initiative, and turn order

Open each round with [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound], building a [`TacticalDeclaration`][osrlib.crawl.commands.TacticalDeclaration] from `preview_tactical_declaration(session).members` only for party members with pre-initiative choices:

- **Spells and scrolls** (`spell_id` and `reversed` unpacked from [`TacticalSpellChoice`][osrlib.crawl.tactical.TacticalSpellChoice] in `.spells`, or an instance ID from `.scrolls` in `item_id`): required to cast or read a scroll on your turn (`TacticalView.casting` and `npc_casting` track pending casters). A declared caster cannot move or take other actions that round, but can end their turn without casting to keep a memorized spell. Choose targets or `aim` later in `TakeTacticalAction` after combatants move. If an attack hits the caster or the caster fails a saving throw before acting, the spell is lost (`TacticalView.disrupted`) and casting returns `tactical.cast.disrupted`.
- **Leaving melee** (`move="fighting_withdrawal"` or `"retreat"` from `.moves`): required to move when starting next to a visible able enemy (one that is not asleep, paralyzed, petrified, or dead).
- **Slow weapons** (`weapon_id`): `.weapons` lists all wielded weapons accepted here, and `.slow_weapons` marks the `slow`-quality subset (such as two-handed swords, crossbows, or charged staff strikes) that must be declared to attack and places that member's turn after non-slow combatants.
- **Gaze defense** (`gaze_defense="avert_eyes"` or `"mirror"` from `.gaze_defenses`): guards against petrifying gazes at the start of an adjacent gazer's turn and combines with any other declaration. `"avert_eyes"` applies `-4` to the member's attacks and `+2` to the gazer's attacks against them, while `"mirror"` applies `-1` and requires carrying a mirror. `preview_tactical_declaration` always offers gaze defenses so the UI never reveals whether a gazer is nearby.

```{.python .no-run}
decl_preview = preview_tactical_declaration(session)
by_id = {opt.character_id: opt for opt in decl_preview.members}
casting = TacticalDeclaration(character_id=ysolde.id, **by_id[ysolde.id].spells[0].model_dump())
backing_off = TacticalDeclaration(character_id=hild.id, move=by_id[hild.id].moves[0])
session.execute(DeclareTacticalRound(declarations=(casting, backing_off)))
```

`DeclareTacticalRound` calls [`roll_initiative`][osrlib.core.combat.roll_initiative] for everyone on the grid, preserving fixed slots for monsters such as zombies that always act last. If the party still has a free round, the monsters sit it out. Commands for a member outside `TacticalView.acting` fail with `tactical.turn.not_yours` at no cost, and incapacitated members lose their turn when reached.

A member under *confusion* makes a saving throw as the round opens if they are 3rd level or higher. A member who makes it takes orders as usual that round. For any other confused member, the session rolls on the spell's behaviour table and takes the turn itself: the member isn't in `acting`, commands that name them fail with `session.command.member_confused` while the party is acting, and their declaration is void. [`TacticalView.session_played`][osrlib.crawl.views.TacticalView.session_played] lists these members for the round, so your client can say why they have no turn. Show the player the attack and movement events that the session returns for the member, and let the other members play on. When every member is confused, `DeclareTacticalRound` plays the whole round, so open the next one. The save is new each round, so keep offering confused members their declarations. See [the adaptations register](../adaptations.md#the-tactical-battle-a-confused-combatants-turn) for how the table reads on the grid.

Turn order follows [`Ruleset.individual_initiative`][osrlib.core.ruleset.Ruleset.individual_initiative] and [`Ruleset.tactical_side_turns`][osrlib.core.ruleset.Ruleset.tactical_side_turns]:

- **Side initiative with `tactical_side_turns="phases"` (default)**: `TacticalView.side_acting` indicates the active side, and party turns follow the OSE SRD sequence (`"movement"`, `"missiles"`, `"spells"`, `"melee"`). Members in `acting` can go in any order, but each action advances [`TacticalView.phase`][osrlib.crawl.views.TacticalView.phase] forward and rejects earlier-phase commands with `tactical.phase.passed` (when slow and fast party members share a contiguous block in `acting`, let everyone finish moving before any melee swing advances `phase`). Monsters follow the same phase sequence on their turn.
- **Side initiative with `tactical_side_turns="combatants"`**: matches Gold Box turn flow. A member's first command starts their turn (move, then action or `EndTacticalTurn`), blocking other members until that turn ends.
- **Individual initiative (`individual_initiative=True`)**: `TacticalView.order` lists visible combatants in rolled order, and each takes a complete turn, ignoring `tactical_side_turns`. Before moving or acting, a member can call `EndTacticalTurn(character_id=..., delay=True)` once per round (`TacticalView.delayed`) to drop to the end of the round's order (rejected under side initiative with `tactical.turn.delay_side_initiative`).

Calling `EndTacticalTurn()` with `character_id=None` ends all currently acting members' turns at once.

## Movement, disengagement, and exits

[`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] moves a member along a `path` of `(x, y)` squares starting on their current square, and every combatant occupies one square regardless of creature size:

- **Movement budget**: [`movement_points`][osrlib.core.tactical.movement_points] converts encounter movement rate (`rate_feet * 2 // 5`, adjusted by encumbrance and doubled under *haste*), giving 16 points for a 40-foot rate. Orthogonal steps cost 2 points and diagonal steps cost 3 (diagonal steps cannot cut corners past walls or blocked squares). Members can split [`TacticalView.movement_left`][osrlib.crawl.views.TacticalView.movement_left] across multiple `MoveCombatant` calls.
- **Occupancy and engagement**: Members can walk through living allies' squares without stopping on them, cannot enter visible enemies' squares, and stop immediately upon stepping adjacent to a visible able enemy. Moving ends spell concentration and faces the member along the final step.
- **Unseen terrain**: On known squares, illegal paths fail at zero cost (for example, `tactical.move.illegal_step` with `problem="wall"`). On map-derived battlefields, a refusal never depends on ground the view doesn't show. Validation reads the terrain itself only up to the first step onto or diagonally past a square outside `seen`, and from there on it reads only what the view lists. A step across a side the view lists as a wall is refused with `problem="wall"` whatever lies past it (rock, the battlefield's end, or unseen floor), unless the side is also in `exits`, and a diagonal step past the end of such a wall is refused with `problem="cut_corner"`. Any other step into unseen ground is accepted. From there, the member walks until an unseen obstacle or invisible enemy blocks a step, stops on the preceding square, pays the blocked step's cost, and triggers [`CombatantBlockedEvent`][osrlib.crawl.events.CombatantBlockedEvent].

### Leave melee

B/X has no attacks of opportunity or guard actions. A member starting next to a visible able enemy can move only by declaring a disengagement in `DeclareTacticalRound` (otherwise rejected with `tactical.move.in_melee`):

- **Fighting withdrawal** (`move="fighting_withdrawal"`): moves at half encounter rate.
- **Retreat** (`move="retreat"`): moves at full encounter rate, forfeits actions for the round, and gives attackers `+2` to hit while ignoring the retreating member's shield.

Neither move can step closer in movement points to any enemy that stood adjacent at the member's first move of the round, and the move must finish on a square non-adjacent to all of those enemies (otherwise rejected with `tactical.move.no_clear_path`).

### Leave the battle by an exit

[`TacticalTurnPreview.exits`][osrlib.crawl.tactical.TacticalTurnPreview.exits] lists [`TacticalExitOption`][osrlib.crawl.tactical.TacticalExitOption] entries (`.exit`, `.square`, `.cost`, `.movement_left`) for reachable seen exits. Pass `exit=leave.exit` to both `preview.path` and `MoveCombatant` so paths resolve even when the member already stands on `leave.square` (crossing costs 2 points, ends the member's turn, and removes them from the fight):

```{.python .no-run}
leave = preview.exits[0]
path = preview.path(leave.square, exit=leave.exit)
session.execute(MoveCombatant(character_id=wat.id, path=path, exit=leave.exit))
```

End the path on the field. A step off the open field gets `tactical.move.illegal_step` with `problem="out_of_bounds"`. An exit that doesn't touch the last square gets `tactical.move.no_exit`.

A member who leaves takes no further turns and rejoins the party if the battle ends another way. The session checks victory and defeat first. Otherwise, once at least one member has left and nobody still on the field can move, the party flees, carrying helpless members. Spending the last movement point of a turn doesn't make a member helpless.

- On a hex, follow the [wilderness evasion and flight events](overland-travel.md#escape-from-battle).
- In a dungeon, the party faces out from the cell inside the last exit crossed and shuts the door if it can. Pursuit uses each group's walking distance to the exit. On a supplied dungeon field the party stays on its current cell and flees without a direction.

## Actions: attacks, spells, areas, and doors

Execute turn actions with [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction], passing a [`TacticalAction`][osrlib.crawl.commands.TacticalAction] whose `action` is `"attack"`, `"cast"`, `"use_item"`, `"turn_undead"`, `"give_item"`, `"wake"`, `"ready_item"`, `"hide"`, `"open_door"`, `"close_door"`, or `"hold"`. Resolving an action ends that member's turn, so move first.

### Melee, missiles, facing, and back-stabs

Attack actions (`action="attack"`, with one ID in `targets`) apply standard B/X attack, range-band, ammunition, and reload rules:

- **Melee and missile reach**: Melee reaches the eight adjacent squares without crossing walls or cutting corners (no SRD weapon has longer reach). Missile attacks and thrown flasks require line of sight to a non-adjacent target within long range, while dual-use weapons such as daggers strike in melee when adjacent and throw otherwise. Copy `weapon_id` and `ammunition_id` from [`TacticalTurnPreview.attacks`][osrlib.crawl.tactical.TacticalTurnPreview.attacks] (`ammunition_id=None` fires plain ammunition).
- **Fallen bodies and hiding**: Targeting a corpse from [`TacticalView.bodies`][osrlib.crawl.views.TacticalView.bodies] (`TacticalTurnPreview.body_attacks`, or throwing oil or holy water from `magic`) hits automatically without an attack roll, such as burning a fallen troll so it cannot regenerate. A damaging spell such as *magic missile* can name a corpse in range and line of sight, with no attack roll or saving throw, and an area that deals fire or acid, such as *fire ball*, burns a fallen troll on its squares. Thieves can take `action="hide"` when no visible able enemy stands adjacent.
- **Facing and rear arc**: Combatants never spend a command to turn. Moving sets facing along the last step, attacking turns the attacker toward the target, and a melee attack turns the target toward the attacker until the target's next turn unless the strike came from the target's **rear arc** (the three squares behind the target, tested by [`in_rear_arc`][osrlib.core.tactical.in_rear_arc]). Facing changes outside movement emit [`CombatantFacedEvent`][osrlib.crawl.events.CombatantFacedEvent]. Any melee attack from the rear arc ignores the target's shield, so engaging a foe from the front lets an ally flank from behind.
- **Back-stabs**: Set `back_stab=True` when [`TacticalAttackOption.back_stab`][osrlib.crawl.tactical.TacticalAttackOption.back_stab] is non-`None`: on a surprise free round, from hiding (governed by `Ruleset.back_stab_needs_both_skills`), or, when [`Ruleset.back_stab_engaged_foe`][osrlib.core.ruleset.Ruleset.back_stab_engaged_foe] is `True`, from the rear arc of a foe attacked in melee since its last turn.

### Spells, items, and aiming areas

Under `"phases"`, `"cast"`, `"use_item"`, `"turn_undead"`, `"give_item"`, `"wake"`, and `"ready_item"` run in the `"spells"` phase, and all of them appear in [`TacticalTurnPreview.magic`][osrlib.crawl.tactical.TacticalTurnPreview.magic] as [`TacticalMagicOption`][osrlib.crawl.tactical.TacticalMagicOption] entries. Skip any option where `option.rejection` is set, copy `action`, `spell_id`, `spell_mode`, `reversed`, and `item_id`, and populate the action from whichever targeting mode applies:

- **Untargeted (`option.accepted_untargeted` is `True`)**: pass no `targets` or `aim` (such as `"turn_undead"`, which affects visible undead on the grid, caster-centered spells such as *protection from evil 10' radius*, or `"ready_item"`, which readies a weapon or a shield from the member's pack). A `"ready_item"` option's `puts_away` names the items the readying would put back in the pack first, such as the shield for a two-handed sword, so warn the player before they choose it.

  The `"ready_item"` action takes the member's action under either setting of [`readying_takes_action`][osrlib.core.ruleset.Ruleset.readying_takes_action]. When [`EncounterView.readying_takes_action`][osrlib.crawl.views.EncounterView.readying_takes_action] is `False`, readying is free on the grid: send a [`ReadyItem`][osrlib.crawl.commands.ReadyItem] for a member in `tactical.acting` before their action, and they keep their action and their movement. [`EncounterView.ready_items`][osrlib.crawl.views.EncounterView.ready_items] then has an entry for each member in `tactical.acting`, judged as the command. Once the member has taken their action or ended their turn, the session refuses the command with `tactical.turn.finished`, so a member can't shoot and then take up a shield for the monsters' turn.
- **Creature-targeted (`option.targets` is non-empty)**: pass `(target_id,)` in `targets`. Targeted spells require line of sight and grid range (*sleep* takes one visible creature ID in `targets` and affects that creature's group, weakest Hit Dice first), touch spells reach the eight adjacent squares, thrown flasks target a visible monster or corpse in range, and `"give_item"`, `"wake"`, and administering a potion require adjacent squares.
- **Area-aimed (`option.aim` is a [`TacticalAimRule`][osrlib.crawl.tactical.TacticalAimRule])**: area spells and wands, staves, or rods compute their footprint ([`area_squares`][osrlib.core.tactical.area_squares], blocked by walls) from [`TacticalAction.aim`][osrlib.crawl.commands.TacticalAction.aim] based on `option.aim.kind`:
  - **`kind="point"`**: centers a sphere or cube (such as *fire ball* or *web*) on `aim`, an unblocked seen square in range and line of sight (*confusion* and *haste* select creatures nearest `aim`).
  - **`kind="line"`**: starts a line (such as *lightning bolt*) at `aim` and extends through [`TacticalAction.toward`][osrlib.crawl.commands.TacticalAction.toward], stopping at the first wall without bouncing.
  - **`kind="direction"`**: aims a cone (such as a wand of cold) from the user's square in the direction of `aim`.

With [`Ruleset.aoe_friendly_fire`][osrlib.core.ruleset.Ruleset.aoe_friendly_fire] enabled (default), indiscriminate areas hit both allies and monsters on covered squares. When `False`, harmful areas hit only monsters and helpful areas affect only allies (*dispel magic* affects everyone in its area either way). On map-derived grids, *web* and burning oil cover all four squares of their 10-foot cell. [`TacticalMoveOption.hazards`][osrlib.crawl.tactical.TacticalMoveOption.hazards] lists any hazards a planned path crosses.

Call `preview_tactical_area` to inspect affected squares and targets before committing. Below, aiming *fire ball* at `(8, 1)` catches the party alongside the goblins, whereas `(11, 1)` hits two goblins alone:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MemorizedSpell
from osrlib.core.tactical import Battlefield
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    DeclareTacticalRound,
    EngageBattle,
    EnterDungeon,
    SetBattlefield,
    SpawnMonsters,
    TacticalAction,
    TacticalDeclaration,
    TakeTacticalAction,
)
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.tactical import preview_tactical_area, preview_tactical_turn
from osrlib.messages import format_message

rules = Ruleset(combat_mode="tactical")
stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
hild = create_character(
    name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=stream
).character
ysolde = create_character(
    name="Ysolde",
    class_id="magic_user",
    alignment=Alignment.LAWFUL,
    ruleset=rules,
    stream=stream,
    starting_spell_ids=["sleep"],
).character
ysolde.memorized_spells = [MemorizedSpell(spell_id="fire_ball")]

level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), light="daylight")
adventure = Adventure(
    name="A First Delve",
    town=TownSpec(name="Startingdale"),
    dungeons=(DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,)),),
)
session = GameSession.new(Party(members=[hild, ysolde]), adventure, seed=2, ruleset=rules)
session.execute(EnterDungeon(dungeon_id="crypt"))
session.execute(SpawnMonsters(template_id="goblin", count_fixed=3, distance_feet=10))
session.execute(SetBattlefield(battlefield=Battlefield(width=16, height=4), party_anchor=(6, 1), monster_anchor=(7, 1)))
session.execute(EngageBattle())
session.execute(DeclareTacticalRound(declarations=(TacticalDeclaration(character_id=ysolde.id, spell_id="fire_ball"),)))

option = next(opt for opt in preview_tactical_turn(session, ysolde.id).magic if opt.action == "cast")
print(option.spell_id, option.spell_mode, option.aim.kind, option.aim.range_feet)
# fire_ball damage point 240

fields = option.model_dump(include={"action", "spell_id", "spell_mode", "reversed", "item_id"})
for aim in ((8, 1), (11, 1)):
    area = preview_tactical_area(session, TacticalAction(character_id=ysolde.id, aim=aim, **fields))
    print(aim, len(area.squares), area.affected)
# (8, 1) 30 ('character-0001', 'character-0002', 'monster-0001', 'monster-0002', 'monster-0003')
# (11, 1) 30 ('monster-0001', 'monster-0003')

result = session.execute(TakeTacticalAction(action=TacticalAction(character_id=ysolde.id, aim=(11, 1), **fields)))
print(format_message(result.events[0]))
# character-0002 casts fire_ball [Damage] at monster-0001 and monster-0003.
```

### Doors in combat

On map-derived battlefields, [`TacticalTurnPreview.doors`][osrlib.crawl.tactical.TacticalTurnPreview.doors] lists [`TacticalDoorOption`][osrlib.crawl.tactical.TacticalDoorOption] entries (`.action` as `"open_door"` or `"close_door"`, and `.door_side` as `Direction.NORTH`, `EAST`, `SOUTH`, or `WEST`) for doors touching the member's square:

```{.python .no-run}
door_opt = preview.doors[0]
door = TacticalAction(character_id=hild.id, action=door_opt.action, door_side=door_opt.door_side)
session.execute(TakeTacticalAction(action=door))
```

Door actions belong to the `"movement"` phase so allies acting afterward can walk through. Opening an interior door removes the wall edge, opening a boundary door creates an exit, and closing a door restores the wall. Keyed locks open only if the acting member carries the key, while doors that are still stuck and unkeyed locked doors stay shut because combatants cannot force doors or pick locks during battle. Monsters also spend their action to open unlocked doors along their path and advance on their next turn.

## Battlefields, monsters, and saves

### Fight on an open field

[`open_field`][osrlib.crawl.tactical.open_field] builds a rectangle with no walls or blocked squares. As on a supplied field, `TacticalView` shows the whole map. Here `width` is 37, `height` is 25, `origin` is `(0, 0)`, `exits` lists all 124 boundary edges and `seen` is `None`.

Each side has an **anchor**, the square where waiting combatants first try to enter. The party's anchor is `(6, 12)` and the monsters' anchor is `(36, 12)`, on the east edge. The field always runs west to east, so its orientation gives away nothing about the party's direction of travel.

[`place_on_open_field`][osrlib.crawl.tactical.place_on_open_field] places everyone without a random draw.

- The party faces east in ranks extending west from its anchor, normally three abreast. Members who advanced farthest stand in front. Earlier arrival breaks ties, then marching order. The party's chosen [rank width](views-and-visibility.md#render-maps-encounters-and-battle-positions) still applies.
- Each group within 120 feet forms up facing the party, even if it's running away. Count east from the party's anchor by the group's distance from the nearest living member, rounding up to at least one square. Groups take the nearest free squares closer to their starting square than to the party's anchor. The nearest group forms up first, with ties in encounter order.
- All dead party members lie at the party's anchor, even those who died before the battle. Fallen monsters lie at their group's starting square. If the group is still more than 120 feet away at the switch, its dead stay off the field. Bodies occupy no space. A fallen monster on the field can still be targeted or rise again.

A routed or turned monster runs for the nearest exit it can reach. A monster that can't move can't escape. The group escapes when its last living monster crosses an exit.

A campfire lights a group with a monster within 30 feet of the party's anchor, even through a wall on a supplied field. The player view doesn't give the fire's location ([#1070](https://github.com/mmacy/osrlib-python/issues/1070)).

A stationary *silence* prevents party members from casting anywhere at the encounter site in either phase. NPC adventurers ignore it in the abstract phase ([#1066](https://github.com/mmacy/osrlib-python/issues/1066)) but can't cast on the hex grid while it lasts.

### Track approaching groups

Look for [`EncounterGroupView.approaching`][osrlib.crawl.views.EncounterGroupView.approaching] in the player view. An approaching group has no combatants on the field. It can't attack, cast or be targeted, even if a bow could shoot that far. Show its [distance from where the party formed up](views-and-visibility.md#distances-on-a-hex) beside the field. The party can't win while living enemies are still approaching. If a group splits, the new group starts at the same distance. Read that distance from `MonsterFledEvent` or `MonstersLeftBehindEvent`.

**Reaching 120 feet gives the party a round of warning.** When you send `DeclareTacticalRound`, the session handles entry and movement before initiative. During a free round for the party, only the first step applies. A free round for the monsters skips all three.

1. Waiting combatants and groups that reached 120 feet in an earlier round try to enter. Look for `tactical.combatant.entered` for each combatant that takes a square. Monsters held by surprise enter but can't act. Fallen monsters in an entering group lie at the monsters' anchor. If the group's last survivor died at 120 feet, the session places its bodies there at this step. Anyone who died while waiting in the queue lies at their side's anchor.
2. A fleeing group still approaching escapes if it can move. Monsters that can't move stay behind in a separate group at the same distance. If the last enemies escape, the command ends the battle. Other groups advance at three times the encounter rate of their slowest living monster that can move. Double that rate if every living monster in the group is hasted. A group with no mobile monsters stays put.
3. Groups stop at 120 feet. If none reaches that distance and no living monster is on the field or waiting to enter, the nearest group with a living monster jumps to 120 feet, whatever its speed. The session compares distances after movement and breaks ties in encounter order. Each group whose distance changed gets one `GroupApproachedEvent`.

A group that reaches 120 feet either way stays at `distance_feet=120` with `approaching=True` and takes no turn that round. It tries to enter when you declare the next round. If nobody fits, the group stays at 120 feet and tries again each round. Once one monster enters, the rest join the queue if they can't fit.

While a living group approaches, mark [`TacticalView.monster_entry`][osrlib.crawl.views.TacticalView.monster_entry] as the first square it will try. The actual square depends on who stands there when the group arrives. If the field is `None`, leave the marker off. A custom anchor can give away an invisible monster's position, so the view withholds it when a living monster outside the approaching groups is unaccounted for.

For each monster entering on a hex, the session tries the east edge first only if `encounter.supplied_field` is absent or `None` and the battlefield and both anchors match [`open_field()`][osrlib.crawl.tactical.open_field]. The monster takes the free square on that edge nearest `(36, 12)`, preferring the northern square in a tie. The edge is 150 feet from where the party formed up, so a group reported at 120 feet can be farther away once it enters.

If the edge is full or the field doesn't meet those conditions, the monster tries its side's anchor. Party members always try their anchor first. If the anchor is occupied, the combatant tries the neighbouring squares clockwise, starting in the direction of the other anchor, then the nearest free square anywhere on the field.

[`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] can trigger the switch in `battle`. On a grid that's already open on a hex, reinforcements more than 120 feet away approach as above. **At 120 feet or less, they join the queue directly.** Until they enter, the player view shows `distance_feet=None`, `approaching=False` and `waiting_or_unseen=True`. The same fields can describe invisible monsters already on the field, so leave the group's location open. At the next declaration they enter at the monsters' anchor if it's free, then follow the usual entry rules. For example, even with `distance_feet=5`, the first monster takes `(36, 12)` on the open field if that square is free ([#1069](https://github.com/mmacy/osrlib-python/issues/1069)).

### Map-derived battlefields and standalone geometry

When a dungeon fight starts without a custom map, [`derive_field`][osrlib.crawl.tactical.derive_field] floods from the party's cell across open floor and open doors, taking keyed rooms whole and extending corridors to encounter distance plus [`CORRIDOR_MARGIN_FEET`][osrlib.crawl.tactical.CORRIDOR_MARGIN_FEET] (30 feet), up to 64 cells per side. Open flood boundaries become exits, closed boundary doors become door exits (turning into exits if opened), and unfound secret doors stay walls. [`choose_anchors`][osrlib.crawl.tactical.choose_anchors] and [`place_combatants`][osrlib.crawl.tactical.place_combatants] place both sides without RNG draws, queuing overflow combatants in [`TacticalBattle.waiting`][osrlib.crawl.tactical.TacticalBattle.waiting] to enter at the start of later rounds.

For standalone grid math without `GameSession`, construct a [`Battlefield`][osrlib.core.tactical.Battlefield] in [`osrlib.core.tactical`][osrlib.core.tactical] (using `edge_key` and [`exits_from`][osrlib.core.tactical.exits_from]) and call [`reachable`][osrlib.core.tactical.reachable], [`nearest`][osrlib.core.tactical.nearest], [`shortest_path`][osrlib.core.tactical.shortest_path], [`has_line_of_sight`][osrlib.core.tactical.has_line_of_sight], [`sight_line`][osrlib.core.tactical.sight_line], or `area_squares`.

### Supply a custom battlefield { #a-battlefield-the-referee-supplies }

Adventure documents cannot embed battlefields. To stage an authored set piece, execute the referee command [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield] with a `Battlefield`, `party_anchor`, and `monster_anchor`:

```{.python .no-run}
hall = Battlefield(width=8, height=2, blocked=((4, 0),), exits=("0,0:west", "0,1:west"))
session.execute(SetBattlefield(battlefield=hall, party_anchor=(1, 0), monster_anchor=(7, 1)))
```

With `combat_mode="tactical"`, choose when to send `SetBattlefield`. The session never waits for the referee.

| Mode | Result |
| --- | --- |
| `encounter` or `battle` | The session stores the field for this encounter (`tactical.field.stored`). It doesn't change the abstract rounds or open the grid early. |
| `tactical` before the first round on the grid | The session replaces the field and places everyone again (`tactical.field.supplied`). You can replace it more than once. Earlier abstract rounds don't count. |
| `tactical` once a round on the grid has been declared or the monsters have taken a free round there | The session refuses the change with `tactical.field.round_declared`. |

Choose distinct, unblocked anchors inside the field. The party forms up in marching order and all groups on the field gather around the monsters' anchor, regardless of their earlier distances. On a hex, the fallen lie at their side's anchor and [approaching groups](#track-approaching-groups) retain their distances. A day of flight clears the stored field even if the party stays on the same hex.

Only the exits you supply work. Open and supplied fields have no dungeon cells, so *web* and burning oil leave no hazards on the squares. Door actions get `tactical.door.supplied_field`. With `combat_mode="abstract"`, the session refuses `SetBattlefield` with `tactical.field.abstract` in `encounter` and `session.command.wrong_mode` in `battle`.

### Monster behavior and battle endings

On any grid, monsters and NPC bands use built-in behavior, and the session ignores an [`ActionPolicy`][osrlib.crawl.battle.ActionPolicy] you registered for their group. In a fight on a hex, the session calls your policy only until the grid opens. The session runs their turns during party commands. Players still choose their own actions.

Each monster checks morale at turn start, fleeing toward the nearest exit if routed. Otherwise, it holds position when adjacent to an able member or in clear ranged sight, or walks the lowest-cost path toward the nearest visible member before attacking on the monster-action RNG stream. Monster abilities and [`NpcPartyPolicy`][osrlib.crawl.battle.NpcPartyPolicy] rules use grid geometry for breath templates, adjacent gazes, coordinated group curses, NPC spell declarations and touch cures, regenerating corpses standing up on the nearest free square, and invisibility ending after an attack or cast resolves (see [the adaptations register](../adaptations.md#the-tactical-grid-5-foot-squares-and-a-step-cost-of-2-or-3)).

Read [`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent] for victory, [defeat](../adaptations.md#a-battle-ends-in-defeat-when-nobody-in-the-party-can-act) or [flight](#leave-the-battle-by-an-exit). A win normally returns the party to `exploring` in a dungeon or `traveling` on a hex. A defeat leads to `game_over`. The referee can also close the fight with [`EndEncounter`][osrlib.crawl.commands.EndEncounter] without a `BattleEndedEvent`. Check the mode after each command.

## Save in the middle of a round

[`save_game`][osrlib.persistence.save_game], [`load_game`][osrlib.persistence.load_game], and [`replay_session`][osrlib.persistence.replay_session] work between any two commands, including mid-round. Replay starts from the opening, so it reproduces the party's initial formation even if the players never issued a formation command. [`BattleState.grid`][osrlib.crawl.battle.BattleState.grid] serializes [`TacticalBattle`][osrlib.crawl.tactical.TacticalBattle] and [`TacticalRound`][osrlib.crawl.tactical.TacticalRound] (battlefield, positions, facings, initiative order, completed turns, remaining movement, declarations, and phase), and a client restoring mid-round can rebuild its UI directly from [`TacticalView`][osrlib.crawl.views.TacticalView]. See [saves and replay on a hex](determinism-saves-replay.md#resume-a-battle-on-a-hex) for groups still approaching and logs from 3.2.0.

## The complete program

The script below equips a fighter and a thief, starts a corridor fight against three goblins, and runs a policy loop to completion: under `"phases"`, members without an adjacent target close in first, then members attack (preferring back-stabs when offered). Each iteration round-trips the session through `save_game` and `load_game` before executing the next command. With seed 9, the party slays one goblin, breaks the others' morale, misses a parting back-stab on a fleeing goblin, and wins in four rounds:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.events import Visibility
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.tactical import distance_points
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    Command,
    DeclareTacticalRound,
    EndTacticalTurn,
    EngageBattle,
    EnterDungeon,
    EquipItem,
    GrantItem,
    MoveCombatant,
    SessionMode,
    SpawnMonsters,
    TacticalAction,
    TakeTacticalAction,
    TurnParty,
)
from osrlib.crawl.dungeon import Direction, DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.events import player_copy
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.tactical import TacticalTurnPreview, preview_tactical_turn
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game

# A fighter and a thief.
rules = Ruleset(combat_mode="tactical")
stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
hild = create_character(
    name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=stream
).character
wat = create_character(
    name="Wat", class_id="thief", alignment=Alignment.NEUTRAL, ruleset=rules, stream=stream
).character

# A lit corridor 20 cells long, running east from the entrance.
corridor = LevelSpec(
    number=1,
    width=20,
    height=1,
    entrance=(0, 0),
    light="daylight",
    edges={f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 20)},
)
crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(corridor,))
adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
session = GameSession.new(Party(members=[hild, wat]), adventure, seed=9, ruleset=rules)
for member, items in ((hild, ("sword", "chainmail", "shield")), (wat, ("short_sword", "leather"))):
    for item_id in items:
        session.execute(GrantItem(character_id=member.id, item_id=item_id))
        session.execute(EquipItem(character_id=member.id, item_id=item_id))
session.execute(EnterDungeon(dungeon_id="crypt"))
session.execute(TurnParty(facing=Direction.EAST))

# Spawn three goblins 40' east and engage.
session.execute(SpawnMonsters(template_id="goblin", count_fixed=3, distance_feet=40))
if session.mode is SessionMode.ENCOUNTER:
    session.execute(EngageBattle())
print(session.mode.value)
# tactical


def approach(preview: TacticalTurnPreview, enemies: list[tuple[int, int]]) -> MoveCombatant | None:
    """Move to the reachable square closest to an enemy."""
    if not preview.moves or not enemies:
        return None
    nearest = min(
        preview.moves,
        key=lambda move: (min(distance_points(move.square, enemy) for enemy in enemies), move.cost),
    )
    return MoveCombatant(character_id=preview.character_id, path=preview.path(nearest.square))


def next_command(session: GameSession) -> Command:
    """Pick the party's next tactical command."""
    tactical = session.view(Visibility.PLAYER).encounter.tactical
    if not tactical.round_open:
        return DeclareTacticalRound()
    enemies = [combatant.square for combatant in tactical.combatants if combatant.side == "monsters"]
    previews = [preview_tactical_turn(session, member_id) for member_id in tactical.acting]
    # Under "phases", move unengaged members before anyone attacks.
    for preview in previews:
        if not preview.attacks:
            move = approach(preview, enemies)
            if move is not None:
                return move
    for preview in previews:
        if preview.attacks:
            attack = min(preview.attacks, key=lambda option: option.back_stab is None)
            action = TacticalAction(
                character_id=preview.character_id,
                action="attack",
                targets=(attack.target_id,),
                weapon_id=attack.weapon_id,
                ammunition_id=attack.ammunition_id,
                back_stab=attack.back_stab is not None,
            )
            return TakeTacticalAction(action=action)
    return EndTacticalTurn()


lines = []
for _ in range(100):
    if session.mode is not SessionMode.TACTICAL:
        break
    session = load_game(save_game(session))
    result = session.execute(next_command(session))
    assert result.accepted, result.rejections
    copies = [player_copy(event) for event in result.events]
    lines.extend(format_message(copy) for copy in copies if copy is not None)

print(session.mode.value, sum(line.endswith("begins on the battlefield.") for line in lines))
# exploring 4
print([line for line in lines if "back-stab" in line])
# ['character-0002 misses a back-stab on the retreating monster-0001 with Short sword: rolled 4+5 = 9, needing 13.']
for line in lines[-6:]:
    print(line)
# The 2 goblins (group-0001) get away.
# The battle is won.
# monster-0001 (goblin) is routed.
# monster-0002 (goblin) is slain.
# monster-0003 (goblin) is routed.
# The encounter ends (victory).
```

## Where next

- [The tactical battle](../front-ends/tactical-battle.md) - a playable terminal app that renders `TacticalView` and drives player input from the previews.
- [The adaptations register](../adaptations.md#the-tactical-grid-5-foot-squares-and-a-step-cost-of-2-or-3) - the B/X basis and design rationale for each grid and tactical combat rule.
- [Views and visibility](views-and-visibility.md) - `PlayerView` fields and `player_copy` event filtering.
- [Determinism, saves, and replay](determinism-saves-replay.md) - serializing sessions and replaying command logs.
- [Carrying a party between adventures](carrying-a-party.md) - starting another adventure after a win or a rescue.
- [Ruleset options](ruleset-options.md) - configuring `combat_mode`, `tactical_side_turns`, `back_stab_engaged_foe`, and other `Ruleset` flags.

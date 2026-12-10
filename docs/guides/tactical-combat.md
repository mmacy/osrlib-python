# Tactical combat

osrlib fights a battle in one of two ways. By default it fights an abstract battle: combat without a map, which tabletop players call theatre of the mind. osrlib tracks the party's ranks and each monster group's distance from the party in feet, and takes one command for each round. A game can instead fight every battle in a dungeon on a grid of 5-foot squares, in the style of SSI's Gold Box games: each combatant stands on a square, faces one of eight directions, moves along a path, and acts on its own turn. osrlib calls this the tactical battle. Both modes apply the same B/X rules for attacks, damage, saving throws, spells, morale, and experience, so the choice is about presentation and positioning, not about which rules apply.

## Choose a combat mode

The two modes differ in what the session tracks and in how many commands a round takes:

| | Abstract battle | Tactical battle |
| --- | --- | --- |
| Positions | Each group's distance from the party line, and each member's advance along it | Each combatant's square and facing on a 5-foot grid built from the dungeon map |
| Commands for a round | One [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] with every member's declaration | [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound], then a [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] and a [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction] or [`EndTacticalTurn`][osrlib.crawl.commands.EndTacticalTurn] for each member |
| Session mode | `battle` | `tactical` |
| Position rules | Ranks, frontage, and distances in feet | Line of sight, flanking from the rear arc, area shapes, and walls between squares |
| What a front end draws | A list of groups and distances | A map of squares, walls, doors, and combatants |

Choose the abstract battle for a text game, a game that resolves a fight in one exchange, or a referee that narrates the fight. Choose the tactical battle for a game that draws the fight on a map and lets the player move each character.

The tactical battle uses the same encounter, surprise, reaction, and pursuit rules as the abstract battle. Only the part of play between the first blow and the end of the battle differs.

## Turn it on

Set the [`Ruleset`][osrlib.core.ruleset.Ruleset] field [`combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] to `"tactical"` and pass the ruleset to [`GameSession.new`][osrlib.crawl.session.GameSession.new]:

```{.python .no-run}
rules = Ruleset(combat_mode="tactical")
session = GameSession.new(party, adventure, seed=9, ruleset=rules)
```

Every way a battle opens follows the setting: an [`EngageBattle`][osrlib.crawl.commands.EngageBattle], monsters that attack, and pursuers that catch the party. The session is then in [`SessionMode.TACTICAL`][osrlib.crawl.commands.SessionMode.TACTICAL] instead of `battle`. It refuses `ResolveBattleRound` in `tactical` with `session.command.wrong_mode`, and it refuses the tactical commands in `battle` the same way. A battle outside a dungeon is an abstract battle whatever the setting, because osrlib builds a grid only from a dungeon level ([`combat_mode`](../adaptations.md#combat_mode-default-abstract)).

Two more ruleset fields matter only in a tactical battle:

- [`tactical_side_turns`][osrlib.core.ruleset.Ruleset.tactical_side_turns] chooses how the party's members share the party's turn under side initiative. See [Choose phases or combatants](#choose-phases-or-combatants).
- [`back_stab_engaged_foe`][osrlib.core.ruleset.Ruleset.back_stab_engaged_foe] lets a thief back-stab a foe that another combatant is fighting. See [Facing and the back-stab](#facing-and-the-back-stab).

## The battlefield

A [`Battlefield`][osrlib.core.tactical.Battlefield] is a rectangle of 5-foot squares. A 10-foot dungeon cell is two squares by two, so a 10-foot corridor fits two combatants abreast. Squares are `(x, y)` pairs, with `x` growing east and `y` growing south. A battlefield has three kinds of obstacle:

- A **blocked square** is solid: nobody stands in it, walks through it, or sees through it.
- A **wall** is an edge between two squares. It blocks movement and sight. A closed door is a wall until it opens.
- An **exit** is an edge a combatant leaves the battle by crossing, such as the open end of a corridor where the battlefield stops.

Walls and exits are named by edge keys such as `"3,0:west"`, the west side of square `(3, 0)`. [`edge_key`][osrlib.core.tactical.edge_key] builds one, and [`exits_from`][osrlib.core.tactical.exits_from] lists the exits beside a square. The geometry functions in [`osrlib.core.tactical`][osrlib.core.tactical] work on any battlefield without a session, such as [`reachable`][osrlib.core.tactical.reachable] for every square a combatant can move to, [`nearest`][osrlib.core.tactical.nearest] for the cheapest of several squares to reach, and [`shortest_path`][osrlib.core.tactical.shortest_path] for the route to one square, and the register entries for [the tactical grid](../adaptations.md#the-tactical-grid-5-foot-squares-and-a-step-cost-of-2-or-3) explain each measure.

### A battlefield built from the map

When a battle opens, the session builds the battlefield from the dungeon level with [`derive_field`][osrlib.crawl.tactical.derive_field]. It floods out from the party's cell through open edges and open doors:

- A keyed room is taken whole, so a fight in a room has the whole room.
- A corridor is followed for the encounter distance plus [`CORRIDOR_MARGIN_FEET`][osrlib.crawl.tactical.CORRIDOR_MARGIN_FEET], 30 feet, so the monsters' group and the party's back ranks have room.
- The field spans at most 64 cells each way.
- Where the flood stops at open floor or an open door, the edge is an exit. A closed door on the field's edge is a *door exit*, a wall that becomes an exit when someone opens the door.
- A secret door the party hasn't found is a wall, so the battlefield never gives it away.

The squares are numbered on the level, two to a cell: cell `(x, y)` holds the squares from `(2x, 2y)` to `(2x + 1, 2y + 1)`. A front end can draw the battle over its dungeon map without an offset, and a square's numbers say nothing about how far the field runs into ground the party hasn't seen. [The battlefield built from the dungeon map](../adaptations.md#the-tactical-grid-the-battlefield-built-from-the-dungeon-map) has the complete rules.

The session then places everyone with [`choose_anchors`][osrlib.crawl.tactical.choose_anchors] and [`place_combatants`][osrlib.crawl.tactical.place_combatants], which take no random draws. The party forms ranks in marching order behind an anchor square in its cell, as many abreast as [`Party.columns`][osrlib.crawl.party.Party.columns] and the space allow. The monsters gather round an anchor at the rolled encounter distance in the party's line of sight, inside their room for a keyed encounter. Each side keeps to the ground nearer its own anchor by walking cost, so nobody starts across a wall from their side, and everyone faces the other side. A combatant who finds no room waits off the field and enters at the start of a later round ([`TacticalBattle.waiting`][osrlib.crawl.tactical.TacticalBattle.waiting]). [Where the combatants start](../adaptations.md#the-tactical-grid-where-the-combatants-start) has the details.

### A battlefield the referee supplies

To fight on a map of your own, such as a set piece your game draws, send the referee command [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield] with the battlefield, the square the party forms up on, and the square the monsters gather round:

```{.python .no-run}
hall = Battlefield(width=8, height=2, blocked=((4, 0),), exits=("0,0:west", "0,1:west"))
session.execute(SetBattlefield(battlefield=hall, party_anchor=(1, 0), monster_anchor=(7, 1)))
```

Send it in `encounter` to store the map for the battle that follows, or in `tactical` before the first round to replace the map and place everyone again. Once anyone has acted on the field, the session refuses it. A supplied battlefield has no dungeon cells under it, so it has no doors, and a party that flees across one of its exits stays on its cell and flees in no direction ([A battlefield the referee supplies](../adaptations.md#the-tactical-battle-a-battlefield-the-referee-supplies)).

### What the players see of the field

[`EncounterView.tactical`][osrlib.crawl.views.EncounterView.tactical] is a [`TacticalView`][osrlib.crawl.views.TacticalView]. On a battlefield built from the map, it shows only the squares of cells in the party's map memory, in `seen`, and the walls, blocked squares, exits, doors, and effects that touch one. It gives no width, height, or origin, so size your drawing from `seen`. On a supplied battlefield it shows the whole map, with its width, height, and origin, and `seen` is `None`. [The player view](#the-player-view) lists the rest of its fields.

## The round

A round of a tactical battle spans many commands:

1. [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound] opens the round with what the party declares before initiative, and rolls initiative.
2. Each member takes a turn: a move with [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant], then one action with [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction], or an [`EndTacticalTurn`][osrlib.crawl.commands.EndTacticalTurn] to end the turn without acting.
3. The monsters' turns run inside the party's commands. When a command hands the order to the monsters, the session plays their turns, until a member's turn comes up or the round ends.
4. When every turn is over, the round ends, and the next command is a new `DeclareTacticalRound`.

### Declare before initiative

The SRD's Combat page says "Players must inform the referee if they intend to cast a spell or move when in melee. Other actions need not be declared." A [`TacticalDeclaration`][osrlib.crawl.commands.TacticalDeclaration] for a member states what that member declares, and a member who declares nothing needs no entry:

- `spell_id` and `reversed` declare a spell from memory, and `item_id` a scroll read. The target and the aim come later, with the cast, because combatants move in between ([Declaring a spell](../adaptations.md#the-tactical-battle-declaring-a-spell)).
- `move` declares a `"fighting_withdrawal"` or a `"retreat"` for a member who stands next to an enemy.
- `weapon_id` declares a slow weapon, such as a two-handed sword, which puts the member's turn after everyone who isn't slow ([A slow weapon is declared](../adaptations.md#the-tactical-battle-a-slow-weapon-is-declared)).
- `gaze_defense` guards against a petrifying gaze for the round, by `"avert_eyes"` (−4 to the member's attacks, and +2 to the gazer's attacks on them) or `"mirror"` (−1 to the member's attacks, and the member has to carry a mirror). It goes with any other declaration ([A petrifying gaze](../adaptations.md#the-tactical-battle-a-petrifying-gaze)).

```{.python .no-run}
casting = TacticalDeclaration(character_id=ysolde.id, spell_id="fire_ball")
backing_off = TacticalDeclaration(character_id=hild.id, move="fighting_withdrawal")
session.execute(DeclareTacticalRound(declarations=(casting, backing_off)))
```

### Initiative and whose turn it is

The session rolls [`roll_initiative`][osrlib.core.combat.roll_initiative] once for the round, for every member and monster on the field. A monster whose stat block fixes its place, such as a zombie, which always loses, keeps that place. When the party surprised the monsters, they take no turn in the first round. When the monsters surprised the party, their free round runs inside the command that opens the battle.

[`TacticalView.acting`][osrlib.crawl.views.TacticalView.acting] lists the members who may act now. Every turn command names the member it moves or ends the turn of, and a command for a member whose turn it isn't is refused with `tactical.turn.not_yours` at no cost. A member who can't act when their turn comes, such as one who is asleep or dead, loses the turn ([Whose turn it is](../adaptations.md#the-tactical-battle-whose-turn-it-is)).

### Choose phases or combatants

Under individual initiative (the ruleset's `individual_initiative`), every combatant takes a whole turn in the rolled order. Under side initiative, the default, each side acts as a block, and [`tactical_side_turns`][osrlib.core.ruleset.Ruleset.tactical_side_turns] decides how the party's members share the block:

- `"phases"`, the default, follows the SRD's order of a side's turn: movement, then missile attacks, then spell casting, then melee. Every member of the party's block may act, in any order, but the party's phase only moves forward. A missile attack moves it to missiles, a cast to spells, and a melee attack to melee, so once any member has attacked in melee, no member can move or shoot. A command of a passed phase is refused with `tactical.phase.passed`. [`TacticalView.phase`][osrlib.crawl.views.TacticalView.phase] shows the phase ([The phases of the party's turn](../adaptations.md#the-tactical-battle-the-phases-of-the-partys-turn)).
- `"combatants"` gives each member a whole turn, a move and then an action, before the next member starts, in the order the player chooses. The first command for a member starts their turn, and the session refuses every other member until `EndTacticalTurn` ends it.

Choose `"phases"` to follow the SRD's combat sequence. A player then moves everyone into place before anyone strikes, and a front end should offer the moves first. Choose `"combatants"` for the feel of a Gold Box game, where the player finishes one character before picking the next. The monsters follow the same order as the party under `"phases"`: all of them move, then the ones with no member next to them shoot, then the rest strike.

### Delay a turn

Under individual initiative, `EndTacticalTurn(character_id=..., delay=True)` moves the member to the end of the round's order, to act after everyone who comes later now. A member can delay once a round, and only before moving or acting. The SRD has no delayed action, so this is osrlib's ruling. Under side initiative a delay is refused with `tactical.turn.delay_side_initiative`, because the members of a block already act in any order.

`EndTacticalTurn()` with no member ends the turn of every member who may act now, which passes the rest of the party's part of the order.

## Movement and melee

[`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] moves a member along a path of squares that starts on the member's square. Each step goes to one of the eight neighbouring squares:

- A straight step costs 2 movement points and a diagonal step costs 3.
- A member's budget for the round is [`movement_points`][osrlib.core.tactical.movement_points] of their encounter movement rate: the rate in feet times 2, divided by 5. A 40' rate is 16 points, which is 8 straight steps. *Haste* doubles the rate, and encumbrance sets it, as in an abstract battle.
- A member can spend the budget over several moves in one turn. [`TacticalView.movement_left`][osrlib.crawl.views.TacticalView.movement_left] shows what is left.
- A diagonal step can't cut the corner of a wall or a blocked square.
- A member can cross an ally's square but can't stop on it. An enemy's square blocks the way.
- A move ends when the member steps next to an able enemy, one who isn't asleep, paralysed, turned to stone, or dead, because the member is then in melee.
- The member ends the move facing the way of their last step.

The session checks the path before anyone moves. A refused move changes nothing, and its rejection states the step that failed and why, such as `tactical.move.illegal_step` with a `problem` of `wall`.

On a battlefield built from the dungeon map, the session checks the terrain only up to the path's first step onto a square the party hasn't seen, or diagonally past an unseen square at the corner, so a refusal never reveals unseen ground. From that step on, the member walks until the terrain stops them: the field ends, the square is solid, a wall stands in the way, or a diagonal step would cut a corner. The member stops on the square before it, spends the movement for the part they walked and for the refused step, and crosses no exit. A [`CombatantBlockedEvent`][osrlib.crawl.events.CombatantBlockedEvent] gives the square, what stopped them in `problem`, and the refused step's movement in `cost`. A move can name only an exit beside a square the party has seen. [Moving, and moving in melee](../adaptations.md#the-tactical-battle-moving-and-moving-in-melee) has the full rules.

### Leave melee

The SRD's Combat page says "When in melee with a foe, only the following forms of movement are possible", and names the fighting withdrawal and the retreat. A member next to an able enemy can move only by the one they declared for the round, and a move without one is refused with `tactical.move.in_melee`:

- A **fighting withdrawal** moves at half the member's rate.
- A **retreat** moves at the full rate, but the member takes no action this round, and every attack on them gets +2 and ignores their shield.

In both, no step may come nearer to an enemy the member stood next to at their first move of the round, and the move must end out of those enemies' reach. A member who can't end out of reach has no clear path, and the move is refused with `tactical.move.no_clear_path`. There are no attacks of opportunity and no guard action, because the SRD has neither.

### Leave the battle by an exit

Set `exit` on `MoveCombatant` to cross an exit beside the path's last square. Crossing costs a straight step, the member's turn ends, and the member is off the field for the rest of the battle. To leave from where the member stands, give that square alone as the path:

```{.python .no-run}
session.execute(MoveCombatant(character_id=wat.id, path=((0, 1),), exit="0,1:west"))
```

When no member who can still move is on the field and at least one has left, the party flees through the exit the last member crossed. Helpless members are carried, as an [`Evade`][osrlib.crawl.commands.Evade] carries them. On a battlefield built from the map, the party moves to the cell inside that exit, each monster group's head start is its walking distance to the exit, and the abstract battle's flight runs from there: the party gets away from slower groups, and a group that keeps pace starts a pursuit ([Leaving by an exit](../adaptations.md#the-tactical-battle-leaving-by-an-exit)).

## Facing and the back-stab

Facing is state, never a command. A combatant faces the way of its last step, and turns to face the target it attacks. A melee attack turns its target to face the attacker until the target's next turn, unless the attack came from the target's rear arc. A turn that isn't part of a move gets a [`CombatantFacedEvent`][osrlib.crawl.events.CombatantFacedEvent] ([Facing in a fight](../adaptations.md#the-tactical-battle-facing-in-a-fight)).

The rear arc is the square directly behind a combatant and the two beside that square ([`in_rear_arc`][osrlib.core.tactical.in_rear_arc]). A melee attack from the rear arc ignores the target's shield, for any attacker, as the SRD's "Attacking from Behind" says. Because a target turns toward its first melee attacker, a second attacker can come at it from behind.

A thief back-stabs by setting `back_stab=True` on a melee [`TacticalAction`][osrlib.crawl.commands.TacticalAction]. The session accepts it in three cases ([Three ways to back-stab](../adaptations.md#the-tactical-battle-three-ways-to-back-stab)):

- In the party's free round after it surprised the monsters, as in an abstract battle.
- From hiding, after a `hide` action, under the ruleset's `back_stab_needs_both_skills`.
- From the target's rear arc, on a target that another combatant has attacked in melee since the target's last turn, while [`back_stab_engaged_foe`][osrlib.core.ruleset.Ruleset.back_stab_engaged_foe] is on.

[`TacticalAttackOption.back_stab`][osrlib.crawl.tactical.TacticalAttackOption.back_stab] in the turn preview says which case applies, so offer the back-stab only where it's set.

## Attacks and missiles

An attack is a [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction] whose action is `"attack"`, with one target in `targets`. The action ends the member's turn, so a member moves first and then attacks:

- A melee attack reaches the eight squares next to the member, across no wall and no cut corner. No weapon in the SRD reaches farther.
- A missile attack needs a target that isn't next to the member, within the weapon's long range, and in the member's line of sight. Range bands, ammunition, and reloading work as in an abstract battle.
- A weapon that works both ways, such as a dagger, is a melee attack on a target next to the member and a thrown missile otherwise.

The session judges the attack with the abstract battle's checks and resolves it at once with the abstract battle's resolution, so every modifier keeps its meaning ([Melee and missile range](../adaptations.md#the-tactical-battle-melee-and-missile-range)). The turn preview's [`TacticalTurnPreview.attacks`][osrlib.crawl.tactical.TacticalTurnPreview.attacks] lists the attacks a member can make. Send an option's `weapon_id` and `ammunition_id` back in the `TacticalAction`, and set `back_stab=True` when the option's `back_stab` isn't `None`. The `ammunition_id` names the stack a bow, a crossbow, or a sling fires. Without it, the shot fires plain ammunition, whichever stack the option named.

An attack can also name a fallen monster's body from [`TacticalView.bodies`][osrlib.crawl.views.TacticalView.bodies], with no attack roll. A member on a square next to the body strikes it in melee, which is how a burning torch puts fire to a fallen troll so it can't regenerate. A member farther off can shoot at the body or throw a flask of oil or holy water at it, with the body in range and in line of sight as for a living target. The turn preview lists the blows and shots at bodies in [`TacticalTurnPreview.body_attacks`][osrlib.crawl.tactical.TacticalTurnPreview.body_attacks], and a thrown flask's magic option names the bodies in its `targets` ([A fallen monster's body](../adaptations.md#the-tactical-battle-a-fallen-monsters-body)). A thief can also take a `"hide"` action when no enemy the party can see stands next to them ([Hiding](../adaptations.md#the-tactical-battle-hiding)).

## Spells, items, and areas

A member who declared a spell casts it with a `"cast"` action on their turn. A declared caster can't move and can take no other action, and may take no action at all and keep the spell. A declared caster who is hit by an attack, or fails a saving throw, before their turn loses the spell at once, and their later cast is refused with `tactical.cast.disrupted` ([A disrupted spell](../adaptations.md#the-tactical-battle-a-disrupted-spell)). Under `"phases"`, a cast, a turning, an item's use, a hand-over, and a wake belong to the spells phase ([Where magic and items fall in the phases](../adaptations.md#the-tactical-battle-where-magic-and-items-fall-in-the-phases)).

A spell that names its targets needs each one in range, measured between squares, and in the caster's line of sight. A touch reaches the eight squares next to the caster. A hand-over, a wake, and a potion given to another member need the two members on neighbouring squares. A turning reaches the undead on the field that the turning member sees ([A spell's targets on the grid](../adaptations.md#the-tactical-battle-a-spells-targets-on-the-grid)).

### Aim an area

An area spell, or a wand, staff, or rod whose power covers an area, takes its placement in [`TacticalAction.aim`][osrlib.crawl.commands.TacticalAction.aim]:

- A sphere or a block, such as *fire ball*'s, is centred on `aim`, an open square on the field that the caster sees and that is within range.
- A line that goes off at a point, such as *lightning bolt*'s, starts at `aim` and runs toward [`TacticalAction.toward`][osrlib.crawl.commands.TacticalAction.toward]. The bolt stops at the first wall and doesn't bounce ([A lightning bolt doesn't bounce](../adaptations.md#the-tactical-battle-a-lightning-bolt-doesnt-bounce)).
- A cone, such as a wand of cold's, starts at the user and points toward `aim`.
- An area centred on its caster takes no aim.

The area covers the squares that [`area_squares`][osrlib.core.tactical.area_squares] gives for its shape, so a wall shields what is behind it. *Sleep* takes the aimed creature's group, weakest first, among those in range and sight. *Confusion* and *haste* fill their count with the creatures nearest the centre ([Sleep, confusion, and haste choose their creatures](../adaptations.md#the-tactical-battle-sleep-confusion-and-haste-choose-their-creatures)).

[`TacticalMagicOption.aim`][osrlib.crawl.tactical.TacticalMagicOption.aim] in the turn preview gives the rule a square must meet, and [`preview_tactical_area`][osrlib.crawl.tactical.preview_tactical_area] returns the squares an aim covers and the creatures it takes, so a front end can draw the area under the cursor before the player commits. In this example, a magic-user's *fire ball* aimed at the goblin beside the party would catch the party too, and an aim three squares farther catches two goblins and nobody else:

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
# The example gives her a fire ball to cast, whatever her level.
ysolde.memorized_spells = [MemorizedSpell(spell_id="fire_ball")]
level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), light="daylight")
crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
session = GameSession.new(Party(members=[hild, ysolde]), adventure, seed=2, ruleset=rules)
session.execute(EnterDungeon(dungeon_id="crypt"))

# Three goblins next to the party, in a hall 80' by 20'.
session.execute(SpawnMonsters(template_id="goblin", count_fixed=3, distance_feet=10))
hall = Battlefield(width=16, height=4)
session.execute(SetBattlefield(battlefield=hall, party_anchor=(6, 1), monster_anchor=(7, 1)))
session.execute(EngageBattle())
casting = TacticalDeclaration(character_id=ysolde.id, spell_id="fire_ball")
session.execute(DeclareTacticalRound(declarations=(casting,)))

option = next(option for option in preview_tactical_turn(session, ysolde.id).magic if option.action == "cast")
print(option.spell_id, option.spell_mode, option.aim.kind, option.aim.range_feet)
# fire_ball damage point 240

fields = option.model_dump(include={"action", "spell_id", "spell_mode", "reversed"})
for aim in ((8, 1), (11, 1)):
    area = preview_tactical_area(session, TacticalAction(character_id=ysolde.id, aim=aim, **fields))
    print(aim, len(area.squares), area.affected)
# (8, 1) 30 ('character-0001', 'character-0002', 'monster-0001', 'monster-0002', 'monster-0003')
# (11, 1) 30 ('monster-0001', 'monster-0003')

result = session.execute(TakeTacticalAction(action=TacticalAction(character_id=ysolde.id, aim=(11, 1), **fields)))
print(format_message(result.events[0]))
# character-0002 casts fire_ball [Damage] at monster-0001 and monster-0003.
```

### Friendly fire

The ruleset's [`aoe_friendly_fire`][osrlib.core.ruleset.Ruleset.aoe_friendly_fire] keeps its meaning on the grid. With it on, the default, an area whose spell page names every creature catches each creature on its squares, members and monsters alike, which is why the first aim above lists the party. With it off, such an area catches only the monsters, or only the members when it helps them. *Dispel magic* ends the spells on every creature in its area whatever the setting ([`aoe_friendly_fire`](../adaptations.md#aoe_friendly_fire-default-on)).

### Webs and burning oil

A *web* and a pool of burning oil lie on a 10-foot cell, as they do when the party explores. On a battlefield built from the map, a *web* covers the four squares of the cell under its aim. A member or a monster who steps into such a cell is caught or burned, and a *web* stops the walker on its first square. The turn preview's planned paths avoid the webs and pools the party can see, and [`TacticalMoveOption.hazards`][osrlib.crawl.tactical.TacticalMoveOption.hazards] lists any a path can't avoid ([An effect that fills a 10-foot cell](../adaptations.md#the-tactical-battle-an-effect-that-fills-a-10-foot-cell)).

## Doors in battle

On a battlefield built from the map, a member opens or closes a door with a `TakeTacticalAction` whose action is `"open_door"` or `"close_door"`, standing on a square that touches the door, with `door_side` naming the side of the member's square the door is on. The door action is the member's action for the turn, and it belongs to the movement phase, so under `"phases"` the members who act after it can walk through the door:

```{.python .no-run}
door = TacticalAction(character_id=hild.id, action="open_door", door_side=Direction.EAST)
session.execute(TakeTacticalAction(action=door))
```

The session judges the door with the checks of [`OpenDoor`][osrlib.crawl.commands.OpenDoor] or [`CloseDoor`][osrlib.crawl.commands.CloseDoor], and the battlefield changes with the door: an opened door between two field cells becomes open floor, an opened door exit becomes an exit, and a closed door is a wall. A locked door opens only for the member at the door who carries its key, and a stuck door stays shut, because nobody forces a door in a battle ([Doors as actions](../adaptations.md#the-tactical-battle-doors-as-actions), [What a member can open in battle](../adaptations.md#the-tactical-battle-what-a-member-can-open-in-battle)).

Monsters open doors too. A monster plans its path as if every door it can open stood open, walks to the door, opens it as its action, and goes through on its next turn ([Monsters and doors](../adaptations.md#the-tactical-battle-monsters-and-doors)). When the party flees through a door exit, the last member out shuts the door behind the party, as an `Evade` does ([Fleeing through a door exit](../adaptations.md#the-tactical-battle-fleeing-through-a-door-exit)).

## What monsters do

A monster's turn runs through a default policy inside the session, and takes no random draw for its movement ([The monsters' default moves](../adaptations.md#the-tactical-battle-the-monsters-default-moves)):

1. A monster that stands next to an able member stays where it is. A monster with a ranged attack that has a shot at a member it can see also stays, to shoot.
2. Otherwise it walks the cheapest path toward the nearest member it can see, and stops when it steps next to one.
3. After its move, it attacks a member next to it, or shoots one, choosing the target and the attack routine on the monster-action stream as the abstract battle does ([The monsters' attacks](../adaptations.md#the-tactical-battle-the-monsters-attacks)).

A monster checks its group's morale at the start of its turn, with the abstract battle's triggers. A group that fails runs for the nearest exit, and has fled once every living monster of it has left the field ([Morale and flight](../adaptations.md#the-tactical-battle-morale-and-flight)). A registered [`ActionPolicy`][osrlib.crawl.battle.ActionPolicy] doesn't drive a monster on the grid.

Monsters use their special abilities on the grid, with the abstract battle's rules for when they do:

- A breath weapon is placed by geometry: a cone, a line, or a cloud starts at the breather and points at the square of a member it sees, chosen to catch the most members it sees and the fewest of its own side. A breather stays where it stands and strikes no blow that turn. Under `aoe_friendly_fire` a breath also catches the breather's own side on its squares ([Breath weapons](../adaptations.md#the-tactical-battle-breath-weapons)).
- A petrifying gaze, such as a basilisk's, comes at the start of the gazer's turn, before it moves or attacks, and reaches each member on one of the eight squares next to it. A member who declared no `gaze_defense` saves versus paralysis or turns to stone ([A petrifying gaze](../adaptations.md#the-tactical-battle-a-petrifying-gaze)).
- Sprites curse together, as the SRD's "Five sprites can collectively curse a target" says. The sprite whose turn it is leads the curse at a member it sees when enough of its group are on the field and haven't finished their turns, and the others' turns end with the curse ([A curse made together](../adaptations.md#the-tactical-battle-a-curse-made-together)).

A group that is running breathes, gazes, curses, and casts nothing ([Morale and a monster's special abilities](../adaptations.md#the-tactical-battle-morale-and-a-monsters-special-abilities)).

An NPC adventurer of an encounter group moves as a monster does, and the rules of [`NpcPartyPolicy`][osrlib.crawl.battle.NpcPartyPolicy] choose its actions, measured on the grid. An NPC caster declares its spell before initiative, as a member does, and loses it when hit or when it fails a saving throw before it casts. A cure goes by touch to a wounded band member next to the caster, and that band member holds its square until the cure comes. An NPC with no enemy next to it shoots at a member it sees, an NPC below half its hit points drinks a healing potion when no band member declared a cure, an NPC with nobody to strike wakes a sleeping band member next to it, and an NPC thief back-stabs from a member's rear arc while another combatant is fighting that member ([NPC adventurers](../adaptations.md#the-tactical-battle-npc-adventurers)).

A slain monster leaves its body on the square where it fell, and the body blocks nobody's move or sight. A monster that regenerates, such as a troll, gets up on that square when it's free, or else on the nearest free square it could walk to, and waits off the field to enter a later round when the field has no free square.

A creature that is invisible, member, monster, or NPC adventurer alike, stays unseen for the whole of its attack action, every swing and shot included, and becomes visible once that action has resolved. A breath, a share in a curse, and a cast end the invisibility too. This holds in an abstract battle as well ([An invisible attacker](../adaptations.md#the-tactical-battle-an-invisible-attacker)).

## How a battle ends

A tactical battle ends the ways an abstract battle does, with a [`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent]:

- **Victory**: every monster group is dead or has fled. Experience and treasure follow as in an abstract battle.
- **Defeat**: every member is dead or turned to stone. The session moves to `game_over`.
- **Flight**: every member who can still move has left by an exit, as [Leave the battle by an exit](#leave-the-battle-by-an-exit) describes.
- **The referee ends it**: [`EndEncounter`][osrlib.crawl.commands.EndEncounter] closes the encounter.

Positions end with the battle. The party stands on its cell as one body again, and the session leaves `tactical` mode for `exploring`, `encounter` (a pursuit), or `game_over`.

## The player view

[`TacticalView`][osrlib.crawl.views.TacticalView] is the battle as the party sees it. Draw from these fields:

- `seen`, `blocked`, `walls`, `exits`, `doors`, and `effects`: the map the party has seen, with the doors as [`TacticalDoorView`][osrlib.crawl.views.TacticalDoorView] entries and the webs and burning-oil pools as [`TacticalEffectView`][osrlib.crawl.views.TacticalEffectView] entries.
- `combatants`: each member on the field and each monster a member can see, as [`TacticalCombatantView`][osrlib.crawl.views.TacticalCombatantView] entries with a square, a facing, a side, whether the combatant can act, and whether its turn is over (`turn_over`). A monster's hit points are never shown.
- `round_open`, `round`, `acting`, `movement_left`, `phase`, `casting`, and `disrupted`: where the round stands and what each member has left.
- `declarations`, `delayed`, and `npc_casting`: each member's declaration for the open round, the members who delayed this round, and the NPC adventurers the players know are casting, as [`TacticalNpcCastView`][osrlib.crawl.views.TacticalNpcCastView] entries.
- `order` under individual initiative, which leaves out the monsters the party can't see, and `side_acting` under side initiative.
- `waiting` and `left`: the members off the field.
- `bodies`: the fallen monsters and NPC adventurers on squares a member sees, as [`TacticalBodyView`][osrlib.crawl.views.TacticalBodyView] entries.

While `tactical` is set, the abstract battle's fields of [`EncounterView`][osrlib.crawl.views.EncounterView], such as `declarers`, `front_rank`, and `advance_feet`, are empty. Each group's [`distance_feet`][osrlib.crawl.views.EncounterGroupView.distance_feet] is measured on the grid, from the nearest member on the field to the nearest monster of the group that a member sees, and is `None` when no member sees one, so it shows nothing that `combatants` doesn't. The players' copies of the events leave out what the party couldn't see: an unseen monster's initiative, the squares of a monster's path out of sight, and the size of a battlefield built from the map. In the players' copy of a [`CombatantMovedEvent`][osrlib.crawl.events.CombatantMovedEvent], `path` keeps only the squares where a member could see the monster, `cost` counts only the steps between those squares, and `facing` is `None` when the monster ends its move out of sight ([What the players are shown](../adaptations.md#the-tactical-battle-what-the-players-are-shown)).

## Build a turn loop from the previews

A front end offers the player only the choices the session accepts. Three preview functions in [`osrlib.crawl.tactical`][osrlib.crawl.tactical] answer that for the tactical battle. Each runs the checks the commands run, reads the session, changes nothing, and takes no random draw:

| Call | When | What it returns |
| --- | --- | --- |
| [`preview_tactical_declaration`][osrlib.crawl.tactical.preview_tactical_declaration] | Between rounds | For each member, the withdrawals, weapons, spells, scrolls, and gaze guards they may declare |
| [`preview_tactical_turn`][osrlib.crawl.tactical.preview_tactical_turn] | When a member may act, and after each command | The squares the member can move to, the exits, the attacks at monsters and at bodies, the doors and magic actions, and whether they can hide |
| [`preview_tactical_area`][osrlib.crawl.tactical.preview_tactical_area] | As the player points an area at a square | The squares the area covers and the creatures it takes, or its rejections |

The turn preview's `moves` are [`TacticalMoveOption`][osrlib.crawl.tactical.TacticalMoveOption] entries, one for each square the member can reach, with its cost and whether a move ends there. [`TacticalTurnPreview.path`][osrlib.crawl.tactical.TacticalTurnPreview.path] gives the planned path to a square, ready to send:

```{.python .no-run}
preview = preview_tactical_turn(session, hild.id)
target = preview.moves[-1].square
session.execute(MoveCombatant(character_id=hild.id, path=preview.path(target)))
```

The previews plan over the squares the party has seen and judge attacks only at the monsters it sees, so they never give away what the players don't know. The declaration preview offers `"avert_eyes"` to every member who can act, and `"mirror"` to every member who carries one, whether or not a gazer is on the field.

A move that the turn preview doesn't offer can still be legal. The preview keeps one planned path for each square, the one that enters the fewest *webs* and burning-oil pools and then costs the least, and plans every longer move from it. A square the member could reach only by walking through a hazard on the way can therefore be left out. So can a path across ground the party hasn't seen. To judge a path the player draws by hand, send its `MoveCombatant` to `GameSession.preview`.

For that and any other command, [`GameSession.preview`][osrlib.crawl.session.GameSession.preview] returns the rejections that `execute` would give. It runs the command on a copy of the session made through a save and a load, so its cost grows with the session. Call it once for a command the player is about to send, not on every cursor move. The tactical previews read the session in place.

A turn loop for a front end follows the round:

1. Read [`TacticalView.round_open`][osrlib.crawl.views.TacticalView.round_open]. Between rounds, build the declarations from `preview_tactical_declaration` and send `DeclareTacticalRound`.
2. During a round, read [`TacticalView.acting`][osrlib.crawl.views.TacticalView.acting] and call `preview_tactical_turn` for each member in it.
3. Send the player's choice: a `MoveCombatant` with a path from the preview, then a `TakeTacticalAction`, or an `EndTacticalTurn`.
4. Render the result's events through [`player_copy`][osrlib.crawl.events.player_copy], including the monsters' turns that ran inside the command, and go back to step 1 until the session leaves `tactical`.

[The complete program](#the-complete-program) runs this loop with a simple policy in place of a player.

## Save in the middle of a round

A save can fall between any two commands, in the middle of a round included. [`TacticalBattle`][osrlib.crawl.tactical.TacticalBattle], on [`BattleState.grid`][osrlib.crawl.battle.BattleState.grid], holds the battlefield, every position and facing, and the [`TacticalRound`][osrlib.crawl.tactical.TacticalRound] with everything the round carries from one command to the next: the order, whose turns are over, the movement spent, the declarations, and the phase. A game saved with [`save_game`][osrlib.persistence.save_game] and loaded with [`load_game`][osrlib.persistence.load_game] at any command boundary plays on exactly as the uninterrupted game, and [`replay_game`][osrlib.persistence.replay_game] rebuilds it from the seed and the command log. The complete program below saves and loads before every command and reaches the same ending.

A front end that loads a save in the middle of a round draws the round from the view alone, with no memory of the commands before the load. [`TacticalView`][osrlib.crawl.views.TacticalView] has what it needs: `declarations` for what each member declared, `delayed` for who has delayed, `casting` and `npc_casting` for the spells waiting to be cast, `disrupted` for the spells lost, `acting` for who may act now, `movement_left` for each member's points, and each combatant's `turn_over`.

## What the mode doesn't do

- A combatant occupies one square, whatever its size.
- An adventure document can't describe a battlefield. Use [`SetBattlefield`](#a-battlefield-the-referee-supplies) for a set piece.
- A registered `ActionPolicy` doesn't drive monsters on the grid, and there is no automatic combat for the party.
- There is no guard action and there are no attacks of opportunity.
- Nobody forces a stuck door or picks a lock in a battle.
- *Lightning bolt* doesn't bounce.
- A damaging spell can't name a fallen monster's body.
- A battle outside a dungeon is an abstract battle.

## The complete program

This program arms a fighter and a thief, meets three goblins in a corridor, and fights the battle on the grid to its end. A small policy stands in for the player: under `"phases"` every member with nobody to strike moves toward the nearest goblin first, and then the members attack, preferring a back-stab where the preview offers one. The program saves and loads the session before every command. With seed 9, the fighter and the thief kill one goblin, the other two fail their morale and run for the exit, the thief tries a back-stab on one of them as it runs, and the party wins:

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

# Three goblins 40' down the corridor, and the party fights.
session.execute(SpawnMonsters(template_id="goblin", count_fixed=3, distance_feet=40))
if session.mode is SessionMode.ENCOUNTER:
    session.execute(EngageBattle())
print(session.mode.value)
# tactical


def approach(preview: TacticalTurnPreview, enemies: list[tuple[int, int]]) -> MoveCombatant | None:
    """Returns a move to the offered square nearest an enemy, or None when the member has no move."""
    if not preview.moves or not enemies:
        return None
    nearest = min(
        preview.moves,
        key=lambda move: (min(distance_points(move.square, enemy) for enemy in enemies), move.cost),
    )
    return MoveCombatant(character_id=preview.character_id, path=preview.path(nearest.square))


def next_command(session: GameSession) -> Command:
    """Returns the party's next command: declare a round, close in, attack, or end the turns."""
    tactical = session.view(Visibility.PLAYER).encounter.tactical
    if not tactical.round_open:
        return DeclareTacticalRound()
    enemies = [combatant.square for combatant in tactical.combatants if combatant.side == "monsters"]
    previews = [preview_tactical_turn(session, member_id) for member_id in tactical.acting]
    # Under "phases" nobody moves after an attack, so the members with nobody to strike move first.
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

- [The tactical battle](../front-ends/tactical-battle.md) - a playable terminal app that draws the battlefield and builds its turn loop from the previews.
- [The adaptations register](../adaptations.md#the-tactical-grid-5-foot-squares-and-a-step-cost-of-2-or-3) - the ruling behind each rule of the grid and the tactical battle.
- [Views and visibility](views-and-visibility.md) - the player view and the players' copies of events.
- [Determinism, saves, and replay](determinism-saves-replay.md) - saving a session and replaying its command log.
- [Ruleset options](ruleset-options.md) - every `Ruleset` field, `combat_mode` and `tactical_side_turns` included.

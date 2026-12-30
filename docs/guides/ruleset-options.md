# Ruleset options

Configure optional B/X rules, referee adaptations, and house rules by constructing a [`Ruleset`][osrlib.core.ruleset.Ruleset] and passing it to [`GameSession.new`][osrlib.crawl.session.GameSession.new] or to standalone `osrlib.core` functions. `Ruleset` is frozen (`extra="forbid"`), persists in saves and replays, and raises Pydantic's `ValidationError` if you pass an unrecognized flag name.

## Construct a `Ruleset`

Call `Ruleset()` with no arguments for the default B/X configuration, which is the SRD as written with no house rule on. You can also override specific flags such as [`EncumbranceMode`][osrlib.core.ruleset.EncumbranceMode] to change how functions such as [`Character.movement_rate`][osrlib.core.character.Character.movement_rate] behave:

```python
from pydantic import ValidationError

from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.items import ItemInstance, equip
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import EncumbranceMode, Ruleset, XpAwardTiming
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.data import load_equipment

# Default configuration: standard B/X options plus osrlib's default adaptations.
default_rules = Ruleset()
assert default_rules.encumbrance is EncumbranceMode.BASIC
assert default_rules.variable_weapon_damage is True
assert default_rules.xp_award_timing is XpAwardTiming.ON_RETURN
assert default_rules.winning_town == "home"

creation = RngStreams(master_seed=3).get(CHARACTER_CREATION_STREAM)
fighter = create_character(
    name="Rurik", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=default_rules, stream=creation
).character

# An unarmored fighter moves at the base rate under basic encumbrance.
assert fighter.movement_rate(default_rules) == 120

plate_mail = load_equipment().get("plate_mail")
fighter.inventory.items.append(ItemInstance(template=plate_mail, quantity=1))
equip(fighter.inventory, fighter.definition, fighter.inventory.items[-1])

# Heavy armor caps basic-encumbrance movement at 60 feet per turn.
assert fighter.movement_rate(default_rules) == 60

# `none` disables encumbrance tracking, and passing `ruleset` fixes it for a session.
unencumbered_rules = Ruleset(encumbrance=EncumbranceMode.NONE)
assert fighter.movement_rate(unencumbered_rules) == 120

crypt = DungeonSpec(id="crypt", name="The Crypt", levels=(LevelSpec(number=1, width=1, height=1, entrance=(0, 0)),))
adventure = Adventure(name="A Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
session = GameSession.new(Party(members=[fighter]), adventure, seed=3, ruleset=unencumbered_rules)
assert session.ruleset is unencumbered_rules

# The model is frozen and rejects unknown flags outright.
try:
    Ruleset(nonexistent_flag=True)
except ValidationError:
    pass
else:
    raise AssertionError("Ruleset should reject an unknown flag")
```

## Quick reference

Every `Ruleset` field falls into one of three categories: optional rules printed in the OSE SRD alongside standard B/X procedures, documented adaptations that supply a deterministic rule where tabletop B/X leaves a judgment call to a human referee (see [the adaptations register](../adaptations.md)), or house rules, which the SRD doesn't print and which `Ruleset()` leaves off:

| Flag | Kind | Type and default | Effect |
| --- | --- | --- | --- |
| `hp_reroll_at_first_level` | Optional rule | `bool`, `False` | Reroll a 1st-level Hit Die when the raw roll is 1 or 2. |
| `max_hp_at_first_level` | House rule | `bool`, `False` | Count a 1st-level Hit Die as its maximum, without changing the dice thrown. |
| `ability_score_method` | House rule | `"3d6" \| "4d6_drop_lowest"`, `"3d6"` | Roll each new character's ability scores as 3d6, or as 4d6 with the lowest die dropped. |
| `encumbrance` | Optional rule | `EncumbranceMode`, `BASIC` | Select which encumbrance rule tracks carried weight and movement rate. |
| `variable_weapon_damage` | Optional rule | `bool`, `True` | Roll each weapon or combat-gear item's listed damage die instead of a flat `1d6`. |
| `individual_initiative` | Optional rule | `bool`, `False` | Roll `1d6` initiative per combatant instead of once per side. |
| `thac0_arithmetic` | Optional rule | `bool`, `False` | Compute target numbers as `THAC0 - AC` instead of looking up the attack matrix. |
| `weapon_reload` | Optional rule | `bool`, `False` | Prevent `reload`-quality weapons from firing in two consecutive rounds. |
| `hd5_counts_as_magical` | Optional rule | `bool`, `False` | Allow monsters of 5+ HD (or with silver/magic immunity) to harm silver/magic-immune targets. |
| `magic_item_death_save` | Adaptation | `bool`, `True` | Roll saving throws for a dead character's magic items against equipment-destroying deaths. |
| [`winning_town`][osrlib.core.ruleset.Ruleset.winning_town] | Adaptation | `"home"` (default) or `"any"` | Choose which town counts for a victory on return. |
| `xp_award_timing` | Adaptation | `XpAwardTiming`, `ON_RETURN` | Award XP when the trip ends (`ON_RETURN`) or immediately when earned (`IMMEDIATE`). |
| `deprivation_penalties` | Adaptation | `bool`, `False` | Apply attack, fatigue, movement, and hit-point penalties for going without food or water. |
| `aoe_friendly_fire` | Adaptation | `bool`, `True` | Include engaged front-rank party members in area effects targeted at melee range. |
| `formation_width_limit` | Adaptation | `bool`, `True` | Limit how many combatants can fight side by side in an abstract battle. |
| `failed_trap_removal_springs` | Adaptation | `bool`, `True` | Spring a treasure trap immediately when a thief fails [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap]. |
| `combat_mode` | Adaptation | `"abstract" \| "tactical"`, `"abstract"` | Use ranks throughout or fight on a grid in dungeons and at close range on a hex. |
| `tactical_side_turns` | Adaptation | `"phases" \| "combatants"`, `"phases"` | In a tactical battle under side initiative, move the party through the SRD's phases together, or give each member a whole turn in turn. |
| `back_stab_engaged_foe` | Adaptation | `bool`, `True` | In a tactical battle, let a thief back-stab, from its rear arc, a foe that another combatant has attacked in melee since the foe's last turn. |
| `back_stab_needs_both_skills` | Adaptation | `bool`, `True` | Require both the hide in shadows and the move silently roll for a back-stab from hiding, instead of either one. |
| `readying_takes_action` | Adaptation | `bool`, `True` | Make readying a weapon or a shield in a fight take the member's action, or with `False` make it free. |
| `retainer_xp_pct` | Adaptation | `int`, `50` | Set the percentage of each experience award a new retainer keeps, from 0 to 100. |
| `retainer_peril_checks` | Adaptation | `bool`, `True` | Roll a retainer's loyalty check when their employer falls and when half the party has fallen in a battle. |
| `referee` | Adaptation | `"present"` or `"absent"`, `"present"` | State whether a referee runs the table, or the players give the orders of every member. |
| `companion_control` | Adaptation | `"referee"` or `"player"`, `"referee"` | Choose who gives the orders of a companion who joins through `JoinParty`, or whose controller leaves: the referee, or the first living player character in marching order. |
| `retainer_adventure_checks` | Adaptation | `bool`, `True` | Roll each retainer's loyalty check after an adventure at the settlement, or with `False` roll none. |
| `forced_doors_stay_unstuck` | Adaptation | `bool`, `False` | Keep a stuck door free for good once it has been forced, instead of letting it stick again each time it shuts. |

## Optional B/X rules

These options toggle between standard and optional procedures printed in the OSE SRD:

- **`hp_reroll_at_first_level`** (`False` by default): When `False`, a 1st-level character's initial Hit Die roll stands as rolled. When `True`, osrlib rerolls the raw die (before adding the CON modifier) until it shows 3 or higher.
- **`encumbrance`** ([`EncumbranceMode.BASIC`][osrlib.core.ruleset.EncumbranceMode] by default): Selects how carried items affect movement rate. `NONE` disables tracking so characters move at the base 120'/turn regardless of load. `BASIC` sets movement rate from worn armour category (unarmoured, light, or heavy), stepped down when [`Character.carrying_treasure`][osrlib.core.character.Character.carrying_treasure] is `True`. That flag is the referee's judgment of whether the character carries "a significant amount of treasure", and in a session the referee sets and clears it with [`SetCarryingTreasure`][osrlib.crawl.commands.SetCarryingTreasure]. osrlib has no weight threshold for it. `DETAILED` sums the coin weight of armour, gear, and treasure and sets movement rate from weight bands. Both `BASIC` and `DETAILED` enforce the same maximum coin-weight cap, immobilizing characters who exceed it. Each member's [`MemberView.encumbrance`][osrlib.crawl.views.MemberView.encumbrance] states the weight the option counts, the maximum load, and, under `DETAILED`, the weight bands.
- **`variable_weapon_damage`** (`True` by default): When `True`, weapons and combat-usable gear (such as torches or holy water) roll their listed damage dice. When `False`, weapons and combat gear deal `1d6` (while unarmed strikes still deal `1d2` and monsters still roll their listed damage).
- **`individual_initiative`** (`False` by default): When `False`, each side rolls `1d6` once per round. When `True`, each combatant rolls `1d6` individually, adding DEX modifiers for characters, the class initiative bonus for halflings, and any caller-supplied modifier for monsters. Combatants with the same total, both with a slow weapon or both without, settle the tie with a roll-off among themselves, which orders only them, so the event can show two combatants with the same total. In a session's battle, a monster's modifier comes from its `initiative` ability: the wood golem rolls at -1, and a giant shrew at +1 in the round after the first round in which it attacked. Under side initiative, those modifiers don't apply.
- **`thac0_arithmetic`** (`False` by default): When `False`, attack target numbers come from the printed B/X attack matrix. When `True`, target numbers equal `THAC0 - AC` without clamping, differing from the matrix only when modifiers push `THAC0 - AC` outside the matrix's `2-20` bounds.
- **`weapon_reload`** (`False` by default): When `False`, missile weapons can fire every round. When `True`, attack validation rejects firing a `reload`-quality weapon (such as a crossbow) if the combat context records that it fired on the previous round.
- **`hd5_counts_as_magical`** (`False` by default): When `False`, only magic or silver weapons and effects harm creatures immune to mundane weapons. When `True`, attacking monsters with 5 or more remaining Hit Dice (or monsters that themselves require silver or magic weapons to harm) can also hit targets protected by silver/magic immunity.

## Documented adaptations

These options govern rules where tabletop B/X leaves the outcome to referee judgment (see [the adaptations register](../adaptations.md) for the rationale behind each default):

- **`magic_item_death_save`** (`True` by default): When `True` and a character dies to an equipment-destroying effect (such as lightning or disintegration), each carried magic item rolls a saving throw using the owner's save target for that category improved by the item's best combat bonus. Surviving items drop into a pile on the party's dungeon cell or hex. When `False`, destructive deaths destroy all carried magic items automatically.
- **`winning_town`** applies when a [concluding quest](gates-triggers-quests.md#the-completion-rule-and-the-ending) requires a return to town. By default (`"home"`), the party must return to the town in [`AdventurePlacement.town`][osrlib.crawl.adventure.AdventurePlacement.town]. Pass `Ruleset(winning_town="any")` to let the party win in any town on the map. Either way, [entering a town](overland-travel.md#enter-a-dungeon-or-a-town) settles the trip. This option leaves quest objectives and triggers unchanged. Without a map there's only one town.
- **`xp_award_timing`** ([`XpAwardTiming.ON_RETURN`][osrlib.core.ruleset.XpAwardTiming] by default): With `ON_RETURN`, survivors earn XP for defeated monsters and recovered treasure when [the trip ends](sessions-commands-events.md#settle-a-trip). A quest can end the trip in a dungeon by winning on completion. A temporary visit to town leaves the trip open. With `IMMEDIATE` (designed for continuous delves without town trips), monster XP pays out when an encounter ends and treasure XP pays out on acquisition. Returning to town awards nothing extra, and losing treasure later does not revoke earned XP. Under either timing, [treasure earns XP only once](../adaptations.md#what-the-party-picks-up-again). With `ON_RETURN`, a find cached for a later trip still counts when brought home.
- **`deprivation_penalties`** (`False` by default): osrlib tracks daily food and water consumption regardless of this setting. When `True`, going one full day without food or water applies `-1` to attack rolls and halves the rest interval before fatigue sets in (from 6 turns to 3). A second day also halves movement rate, and from the third day onward, the character also loses `1d4` hit points per day. Hunger and thirst do not stack, so only the further-advanced track applies.
- **`aoe_friendly_fire`** (`True` by default): When `True`, an area effect (such as *fireball* or dragon breath) aimed at a monster group engaged in melee with the party can also hit party members in that group's front rank. When `False`, area effects aimed at monsters never target party members. In a tactical battle, an area catches the creatures on its squares, and with `False` an area that harms catches only the monsters.
- **`formation_width_limit`** (`True` by default): In an abstract dungeon battle, osrlib caps front-rank width at 5 feet per combatant across the widest unbroken square of floor around the party (2 abreast in a 10-foot corridor, 4 in a `2x2`-cell room, 8 in a `4x4`-cell room). Only a monster group's front rank (up to `min(count, formation_width)`) can make melee attacks, and formation width bounds how much of an area effect's footprint hits a rank. [On a hex](../adaptations.md#how-many-enemies-can-reach-the-party-in-the-open), while the battle is abstract, enemies able to strike share four more places than there are members in the row facing them. Seven can strike a row of three and five can strike a lone member. When `False`, the cap disappears in both places. The party keeps any width the players chose. On the grid, adjacent squares determine who can strike. On a hex [an area's width](../adaptations.md#the-area-footprint) always comes from its shape.
- **`failed_trap_removal_springs`** (`True` by default): When `True`, a thief who fails [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap] immediately springs the trap on themselves. When `False`, a failed attempt emits [`TrapEvent`][osrlib.crawl.events.TrapEvent] (`exploration.trap.removal_failed`) and leaves the discovered trap armed: that thief cannot retry, another thief may try, and taking the treasure still gives the trap its chance to spring.
- **`combat_mode`** (`"abstract"` by default) determines when to use a grid. With `"abstract"`, osrlib tracks party ranks and group distances in feet. Send one [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] per round. With `"tactical"`, dungeon fights start on a grid of 5-foot squares. On a wilderness hex, the fight [moves to the grid](tactical-combat.md#switch-to-the-grid-on-a-hex) when a group willing to fight is within 120 feet of a living member. Check the mode after every command.
- **`tactical_side_turns`** (`"phases"` by default): Matters only in a tactical battle under side initiative. With `"phases"`, the party's members act in any order, but the party's turn moves forward through movement, missiles, spells, and melee, so nobody moves after a member has attacked in melee. With `"combatants"`, each member takes a whole turn, a move and an action, before the next member starts. Individual initiative ignores it.
- **`back_stab_engaged_foe`** (`True` by default): Matters only in a tactical battle. When `True`, a thief's melee attack with `back_stab` from the rear arc of a foe that another combatant has attacked in melee since the foe's last turn is a back-stab. When `False`, a back-stab on the grid needs the party's free round or a hiding thief, as in an abstract battle.
- **`back_stab_needs_both_skills`** (`True` by default): A thief who hides during a battle, with a [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] whose `action` is `hide`, can back-stab from hiding. The session rolls hide in shadows when the hide resolves and move silently when the back-stab comes up, and only the referee sees either roll. When `True`, the attack is a back-stab only when both rolls passed. When `False`, either roll passing is enough. The session makes both rolls under either setting, so the flag changes no draw, and the monsters' choice of targets reads the hide in shadows roll alone under either setting. At first level, where hide in shadows is 10% and move silently 20%, a thief's attack from hiding is a back-stab 2% of the time with the flag on and 28% with it off. At seventh level, where they're 45% and 55%, it's about 25% and about 75%. Neither setting is the rules as written, as [the adaptations register](../adaptations.md#a-back-stab-needs-surprised-monsters-or-a-hiding-thief) explains.
- **`readying_takes_action`** (`True` by default): The SRD has no rule for changing weapons in a fight. When `True`, readying a weapon, a piece of gear with a combat use, or a shield from the pack takes the member's action for the round: a [`ReadyItem`][osrlib.crawl.commands.ReadyItem] in an encounter, which takes the encounter round, and a `ready_item` declaration or tactical action in a battle. When `False`, readying is free: send `ReadyItem` in an encounter, between the rounds of an abstract battle, or during the member's own turn on a grid before their action, and it takes no time. The declaration and the tactical action stay legal and still take the action. A player client reads the setting from [`EncounterView.readying_takes_action`][osrlib.crawl.views.EncounterView.readying_takes_action], and [the adaptations register](../adaptations.md#readying_takes_action-default-on) has the details.
- **`retainer_xp_pct`** (`50` by default): The percentage of each experience award a new retainer keeps, from 0 to 100. The default is the SRD's rule, which says the XP retainers receive "is penalised by –50%". Set 100 for a table that gives retainers a full share. The session divides an award evenly over the living members and gives a retainer this percentage of their share, and the rest is lost. Each [`RetainerRecord`][osrlib.crawl.party.RetainerRecord] has its own percentage from the moment a command writes it, so the option doesn't change a retainer already in the party. See [the adaptations register](../adaptations.md#retainer_xp_pct-default-50).
- **`retainer_peril_checks`** (`True` by default): The SRD says a retainer's loyalty check "may be required in extreme peril", and leaves the occasions to the referee. When `True`, the session rolls the check itself, once for each retainer in a battle for each cause: when the retainer's employer is killed or turned to stone, and when half of the members who began the battle have fallen. An employer's death outside a battle rolls it too. A retainer who fails deserts: the referee gets their orders, the session accepts only a retreat for them in a battle, and they leave the party with what they carry when the encounter ends. When `False`, the session rolls none of these checks, for a table whose referee calls each one with [`CheckLoyalty`][osrlib.crawl.commands.CheckLoyalty], which rolls either way. A party with no retainers is unaffected by the option.
- **`referee`** (`"present"` by default): Whether a referee runs this table. Set `"absent"` for one person playing alone, or for friends who each run some of the party. The players then give the orders of every member: a companion goes to the first living player character in marching order, a deserting retainer takes orders from their employer's player until they leave, and an author's `appears_as` has no effect. `Ruleset(referee="absent")` is enough, because a `companion_control` you leave out becomes `"player"`. A ruleset with `referee="absent"` and `companion_control="referee"` raises a pydantic `ValidationError`. The option changes no draw and no rule of play. [Play with no referee](retainers-and-companions.md#play-with-no-referee) describes such a game, and [the adaptations register](../adaptations.md#referee-default-present) lists the rulings.
- **`companion_control`** (`"referee"` by default): Who gives the orders of a companion when a [`JoinParty`][osrlib.crawl.commands.JoinParty] adds them to the party. With `"referee"`, the companion joins with no controller, and the players see a reduced form of them in [`PlayerView.companions`][osrlib.crawl.views.PlayerView.companions] instead of a sheet. With `"player"`, the first living player character in marching order controls the companion, and the players see the whole sheet. The option also decides who gets a companion when the player character who controls them leaves the party or becomes a retainer. At other times, a referee's `GrantControl` or `RevokeControl`, or a player's `TakeControl`, changes the controller. It changes no draw. See [the adaptations register](../adaptations.md#companion_control-default-referee).
- **`retainer_adventure_checks`** (`True` by default): The SRD makes a loyalty check for each retainer "After an adventure", and a retainer who fails "will not work for the PC again". When `True`, [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] rolls that check for each retainer who came back, and one who fails quits. At a loyalty of 7, an average Charisma's, the check fails 15 times in 36. Set `False` for a table that doesn't use the check: the settlement then rolls nothing and never creates the `"loyalty"` stream, and the +1 for a bonus and the -1 for pay still owed still change the score. See [the adaptations register](../adaptations.md#retainer_adventure_checks-default-true).
- **`forced_doors_stay_unstuck`** (`False` by default): The SRD says doors the party opens are likely to swing shut behind it, and doesn't say whether a stuck door sticks again. When `False`, it does, so the party forces the door on every pass or holds it open with an iron spike. When `True`, the first opening in play frees the door: a successful [`ForceDoor`][osrlib.crawl.commands.ForceDoor], a *knock*, or a monster that opens it. The door still swings shut, and the party then opens it with [`OpenDoor`][osrlib.crawl.commands.OpenDoor], which needs no roll and makes no noise. Under either setting, offer `ForceDoor` when [`EdgeView.door_stuck`][osrlib.crawl.views.EdgeView.door_stuck] is true. The first `OpenDoor` that finds the door stuck is accepted and reports `exploration.door.stuck` in a player [`DoorEvent`][osrlib.crawl.events.DoorEvent]. Later tries while it sticks are refused with the same code. See [the adaptations register](../adaptations.md#forced_doors_stay_unstuck-default-off).

[Retainers and companions](retainers-and-companions.md) describes the rules that `retainer_xp_pct`, `retainer_peril_checks`, `referee`, `companion_control`, and `retainer_adventure_checks` change.

## House rules

These options change character creation in ways the OSE SRD doesn't print. `Ruleset()` leaves both off, so a game uses them only when you turn them on:

- **`ability_score_method`** (`"3d6"` by default): With `"3d6"`, each ability score is the sum of three d6, as the SRD says. With `"4d6_drop_lowest"`, each ability throws four d6 and the lowest one doesn't count. When two or more tie for lowest, the first of them thrown is dropped. [`AbilityScoreRolls.rolls`][osrlib.core.character.AbilityScoreRolls.rolls] keeps the three dice that count, and [`AbilityScoreRolls.dropped`][osrlib.core.character.AbilityScoreRolls.dropped] has the dropped die of each ability, so a client can show all four. The method draws 24 dice from the creation stream instead of 18, so the same seed gives different scores and a different character. NPC adventurers always roll 3d6.
- **`max_hp_at_first_level`** (`False` by default): When `True`, a first-level character's hit points are the class's hit die at its maximum plus the CON modifier, and at least 1, and [`HitPointRoll.maximized`][osrlib.core.character.HitPointRoll.maximized] is `True`. The hit die is still thrown, and so are the rerolls of `hp_reroll_at_first_level`, so the starting gold roll after them is the same either way. Later levels roll their hit dice as usual.

`examples/rulesets/creation_house_rules.json` in the osrlib repository is a ruleset document with both house rules on and every other field at its default. It writes out every field, so a copy shows the whole ruleset:

```json
--8<-- "examples/rulesets/creation_house_rules.json"
```

Load it with [`Ruleset.model_validate_json`](https://docs.pydantic.dev/latest/api/base_model/#pydantic.BaseModel.model_validate_json), and pass the result wherever you'd pass a `Ruleset`:

```{.python .no-run}
from pathlib import Path

from osrlib.core.ruleset import Ruleset

rules = Ruleset.model_validate_json(Path("examples/rulesets/creation_house_rules.json").read_text(encoding="utf-8"))
assert rules == Ruleset(ability_score_method="4d6_drop_lowest", max_hp_at_first_level=True)
```

## Where next

- [The adaptations register](../adaptations.md) - rule citations and design rationale for each documented adaptation and settled SRD ambiguity.
- [Listeners and flags](listeners-and-flags.md) - custom game state in `session.flags` and event listeners.
- [Gates, triggers, and quests](gates-triggers-quests.md) - adventure-authored behavior on doors, transitions, triggers, and quests.
- [Sessions, commands, and events](sessions-commands-events.md) - passing a `Ruleset` into `GameSession.new`.
- [Carrying a party between adventures](carrying-a-party.md) - choosing the rules for the next adventure.

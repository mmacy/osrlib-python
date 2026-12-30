# Adaptations and interpretations

osrlib follows the B/X rules as the SRD writes them (rules-as-written, or RAW). Every place where that isn't enough, and every house rule osrlib offers, is recorded here, as one of three kinds of entry:

- **Interpretations**, where the SRD text is ambiguous or silent, and osrlib commits to one reading.
- **Documented adaptations**, where the tabletop game assumes a human referee, and osrlib provides a default behind a `Ruleset` flag.
- **House rules**, which change a procedure in a way the SRD doesn't print. Each one is a `Ruleset` flag that's off by default, so `Ruleset()` is the SRD as written.

Look here instead of searching docstrings. Every entry is also stated in the docstring of the member it applies to and locked by a test.

Each entry also cites the source files and test names that lock it. Those citations point into [the osrlib repository](https://github.com/mmacy/osrlib-python), not to pages on this site.

## Terms used here

- **Template and instance** - A template is the frozen catalog entry for a monster or an item, like a [`MonsterTemplate`][osrlib.core.monsters.MonsterTemplate]. An instance is one copy of it in play, like a [`MonsterInstance`][osrlib.core.monsters.MonsterInstance], with its current hit points and conditions.
- **Effects ledger** - The [`EffectsLedger`][osrlib.core.effects.EffectsLedger] contains every running effect, like a spell, a poison, or a lit torch, and resolves each one as the game clock moves. On this page, "the ledger" means the effects ledger.
- **Round and turn** - A round is 10 seconds and a turn is 10 minutes, as in the SRD. Battles run in rounds, and exploration runs in turns.
- **Cell** - One 10' × 10' square of a dungeon level. An entry in a printed table is called a table entry here, not a cell.
- **Square** - One 5' × 5' square of a tactical battle map, a [`Battlefield`][osrlib.core.tactical.Battlefield]. Two squares by two make a cell. On a battle map built from a dungeon level, squares are numbered on the level, so cell `(x, y)` holds the squares from `(2x, 2y)` to `(2x + 1, 2y + 1)`.
- **Draw and stream** - A draw is one random number the engine takes. Every draw comes from a named stream, so one subsystem's rolls never shift another's. A step that "consumes no draw" leaves every later roll as it would have been. See [RNG streams](reference/rng-streams.md).
- **Stable order** - When the engine sorts things that tie, it keeps them in the order it was given them, so the result never depends on chance.
- **Kernel and GameSession** - The kernel is `osrlib.core`, the rules functions you can call directly (see [Rules without a session](guides/rules-without-a-session.md)). A [`GameSession`][osrlib.crawl.session.GameSession] runs one party through one adventure. You can [take the party to another adventure](guides/carrying-a-party.md) after a win or a voluntary departure.
- **Caller** - The code that calls a kernel function: your game, or the session. A value "the caller supplies" is an argument that code passes, because the kernel can't work it out.
- **Ruleset flags** - Options on [`Ruleset`][osrlib.core.ruleset.Ruleset]. Some switch the SRD's optional rules on or off, others switch the defaults that [Documented adaptations](#documented-adaptations) lists, and the rest turn on the rules that [House rules](#house-rules) lists.
- **Marching order** - The order of the party's members. In battle, it decides who stands in front among members at the same distance from a group who got there in the same round. It also decides which member a rule means by "the first living member".
- **Front rank and back rank** - In battle, the ranks toward a monster group are the living members sorted by their distance to it and cut into rows as wide as the formation width, or as the party's chosen columns when that's smaller. The first row is the front rank toward that group, and every member behind it is in the back rank. Melee reaches only the members of the front rank who stand within 5' of the group. See [The battle round](#the-battle-round).
- **Abstract battle** - A battle fought without a map, the default [`combat_mode`](#combat_mode-default-abstract). osrlib tracks the party's ranks and each monster group's distance in feet from the party line, where the party stood when the encounter opened, in the style of The Bard's Tale. Each party member stands a distance in feet forward of the line.
- **Declaration** - What one party member will do in a battle round, like attack a group or cast a spell. The party sends every member's declaration in one `ResolveBattleRound` command.
- **Movement step and magic phase** - Parts of a battle round. The side that wins initiative acts first. In the party's turn, the session resolves movement, then missile attacks, then magic, then melee.
- **Policy** - An [`ActionPolicy`][osrlib.crawl.battle.ActionPolicy] chooses what a monster group does each round. The default is [`ScriptedPolicy`][osrlib.crawl.battle.ScriptedPolicy], and a game can register a different one.
- **Group** - An [`EncounterGroup`][osrlib.crawl.encounter.EncounterGroup] is a group of monsters in an encounter. A group has one distance from the party line, checks morale as a whole with its own score, and is what a party member's attack aims at.
- **Stance** - The monsters' attitude toward the party in an encounter, which the reaction roll sets. See [The encounter procedure](#the-encounter-procedure).
- **Morale score** - A monster's ML in its stat block, from 2 to 12. A morale check rolls 2d6, and a roll over the score breaks the group.
- **Player view and referee view** - What a session shows the players and the referee: a [`PlayerView`][osrlib.crawl.views.PlayerView] and a [`RefereeView`][osrlib.crawl.views.RefereeView]. See [Views and visibility](guides/views-and-visibility.md).
- **Keyed encounter** - Monsters that an adventure places in an area in advance, as a [`KeyedEncounter`][osrlib.crawl.dungeon.KeyedEncounter]. They spawn when the party enters the area.
- **`manual` ability** - A [`MonsterAbility`][osrlib.core.monsters.MonsterAbility] marked `manual` is text for the referee to read and act on. osrlib doesn't apply it.
- **Gate** - A condition something has to pass. An immunity gate on a monster lets damage through only from the sources it lists, like silver or magic weapons.
- **Destructive death** - A death from a source that also destroys what the victim carries, like a lightning bolt or a breath weapon.
- **THAC0** - The attack roll a creature needs to hit AC 0. The roll it needs against another AC comes from THAC0 and that AC.
- **Mode** - A named variant. A spell's mode is one of the ways it can be cast, like *sleep*'s two. The attack matrix mode is the printed table, as opposed to the `thac0_arithmetic` formula.
- **Key** - A label on damage, like `fire`, `silver`, `magic`, or `holy`. A gate's keys are the labels it lets through.
- **Quality tags** - Labels on a weapon in the equipment data, like melee, missile, blunt, brace, charge, reload, and slow, which rules read.
- **Round boundary** - The moment one round ends and the next begins, when the ledger resolves expirations and ticks.
- **Attach and release** - The ledger attaches an effect when it starts on a creature, item, or cell, and releases it when something cuts it short, like *dispel magic* or a light put out.
- **Override** - A correction to the SRD data, in a file under `tools/srd_compile/overrides/`, that the compiler applies with a reason for each entry.
- **Surprise and free round** - When an encounter opens, each side may be surprised. A surprised side loses its first round, which is the other side's free round.
- **Onset** - For a poison, the delay before it kills.
- **Footprint** - How many creatures an area effect catches. See [The area footprint](#the-area-footprint).
- **Purse** - A character's coins, a [`CoinPurse`][osrlib.core.items.CoinPurse].
- **Hoard** - A pile of treasure the engine generates, like the treasure in a monster's lair.
- **Compiler** - The build step in `tools/srd_compile/` that turns the SRD's pages into osrlib's data files.
- **Replay** - Running the accepted commands again in order. [`replay_session`][osrlib.persistence.replay_session] starts from the opening, the state before the first command in a saved game. [`replay_game`][osrlib.persistence.replay_game] takes the starting inputs separately. Both repeat commands that listeners issued without running the listeners.
- **Clamp** - To keep a value inside a range: a value below the range becomes the lowest value, and one above it becomes the highest.
- **Player character, retainer, and companion** - The three kinds of party member. A retainer is a member whom a player character, the employer, hired. A companion travels with the party for the story and works for nobody. Every other member is a player character. See [A retainer and a companion are party members with a record](#a-retainer-and-a-companion-are-party-members-with-a-record).
- **Controller** - The player character whose player gives a member's orders, or nobody, which means the referee. In [a game with no referee](#referee-default-present), nobody controls a member only while the party has no player character. See [Each member has a controller, and the server enforces it](#each-member-has-a-controller-and-the-server-enforces-it).
- **Companion the referee controls** - A companion with no controller. The players see only a reduced form of them, as [Companions: what the players see of one the referee controls](#companions-what-the-players-see-of-one-the-referee-controls) describes.
- **Deserting** - The state of a retainer who failed a loyalty check in great danger, or whom a referee ruled a deserter. The referee, or the employer in a game with no referee, controls a deserting retainer, the deserter, who leaves the party once no encounter is open and a player character stands. See [A retainer who fails a loyalty check deserts](#a-retainer-who-fails-a-loyalty-check-deserts).
- **Retainer in service** - A retainer who is neither dead, turned to stone, nor deserting. Only a retainer in service earns a wage, holds a share of treasure, and is paid at the settlement.
- **Unsettled** - A retainer in service who took part in a [trip that ended](#when-the-party-returns-to-safety) and still awaits [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers], even if the party won in the dungeon.

## Interpretations

### Multi-prime-requisite XP tiers have no penalties

The elf and the halfling get their stated XP bonuses and never an XP penalty. An elf with INT 9 and STR 9 has a 0% modifier, never −10%.

The SRD applies the standard XP-modifier table "to characters with a single prime requisite", and the elf's and halfling's class descriptions list only bonuses (+5%, +10%). So osrlib reads the two classes as having bonus tiers and no penalty tiers. Locked by `test_classes.py::TestXpModifier::test_multi_prime_requisite_classes_have_no_penalties`.

### XP tiers evaluate best-first, first-match-wins

Every class's XP modifier uses one representation: a list of tiers, each a `{modifier_pct, minimum scores}` pair. The engine checks the tiers from best to worst, and the first tier whose minimums all hold wins.

- The standard table's penalty rows work only this way. A prime requisite of 7 has to fall past the +10%, +5%, and no-modifier tiers to reach −10%.
- The halfling's +5% tier for "at least 13 in one prime requisite" becomes two tiers, each with one minimum, under the same rule.

Locked by `test_classes.py::TestXpModifier`.

### XP percentage results floor

osrlib rounds a modified XP award down. The SRD never says how to round a ±5/10/20% XP modifier, so osrlib uses integer arithmetic that rounds toward negative infinity. Locked by `test_classes.py::TestApplyXp::test_modifier_floors`.

### First-level HP re-roll repeats until the die shows 3 or more

With `hp_reroll_at_first_level` on, a first-level character re-rolls their class hit die while it shows 1 or 2. The engine checks the raw die, before the CON modifier, and each re-roll consumes a draw.

The optional rule says a roll of "1 or 2" may be re-rolled, but not whether a re-rolled 1 or 2 is re-rolled again, so osrlib keeps re-rolling. The loop always ends, because the smallest class hit die is a d4, which can show 3 or 4. Locked by `test_character.py::TestRollHitPoints`.

### Sub-par scores are every score 8 or less, or two or more 5 or less

[`scores_are_sub_par`][osrlib.core.character.scores_are_sub_par] and [`AbilityScoreRolls.sub_par`][osrlib.core.character.AbilityScoreRolls.sub_par] say that a set of scores as rolled is sub-par when every score is 8 or less, or when two or more scores are 5 or less. osrlib only reports the fact. `Ruleset` has no flag for it, and `create_character` never refuses or rerolls sub-par scores.

The SRD's "Sub-Par Characters" rule gives two examples of very poor scores: "an 8 or less in every score or an extremely low rating in more than one ability". The first is exact. The second leaves "extremely low" to the referee, so osrlib fixes it at 5 or less, because every ability table in the SRD has a row boundary between 6 and 5. At 5 or less, STR's melee modifier, the WIS and CON modifiers, and DEX's AC and missile modifiers are -2 or worse, INT makes the character illiterate, CHA lowers the maximum number of retainers and their loyalty, and a prime requisite's XP modifier is -20% instead of -10%. Locked by `test_sub_par_scores.py::test_each_clause_at_its_boundary` and `test_sub_par_scores.py::test_any_two_abilities_at_5_meet_the_second_clause`.

### Adjustment reductions are even per lowered score

When a player lowers ability scores to raise another, each lowered score has to drop by an even amount, and the total raise must be exactly half the total reduction.

The SRD says "For every two points by which an ability score is reduced, one point may be added". It doesn't say whether one score may drop by an odd amount as long as the total is even. osrlib applies the two-for-one trade to each score, so no point of a reduction goes unused. [`adjustment_limits`][osrlib.core.abilities.adjustment_limits] reports the step as `lower_step`, and each ability's `lowest` is a whole number of steps below the rolled score. Locked by `test_abilities.py::TestAdjustment`.

### Gear combat facets are exempt from class weapon policies

Any class may buy, carry, and use a torch, holy water, and burning oil, whatever its weapon restrictions.

- All three items appear on both the weapon table and the gear list. Each compiles as one gear item with an embedded combat facet, the weapon stats it uses in a fight, so no item has two ids.
- Class weapon policies cover only the weapons list. A strict reading of the quality tags would forbid a cleric holy water or a torch, so osrlib applies one rule to all three items instead.
- That allows more than a strict reading would, and on purpose: a magic-user, who may use only a dagger in RAW, may also throw oil or swing a torch.

Locked by `test_items.py::TestEquipLegality`.

### Basic encumbrance tracks treasure weight against the general 1,600-coin cap

Under basic and detailed encumbrance alike, a character whose tracked weight is above 1,600 coins can't move (movement 0). The one exception is a character who wears gauntlets of ogre power under detailed encumbrance, described in [the next entry](#gauntlets-of-ogre-power-raise-every-detailed-encumbrance-band).

The SRD states the maximum load rule in the general encumbrance text: "The maximum load any character can carry is 1,600 coins of weight". Basic encumbrance says "The weight of treasure carried is tracked to make sure that the character's maximum load is not exceeded." So osrlib reads the cap as general, not as an extra that only detailed encumbrance has.

Whether a character is "carrying a significant amount of treasure" under basic encumbrance stays a referee judgment. The referee records it with [`SetCarryingTreasure`][osrlib.crawl.commands.SetCarryingTreasure], which sets the plain `carrying_treasure` boolean on the character, and osrlib invents no weight threshold for it and never sets it by itself ([#506](https://github.com/mmacy/osrlib-python/issues/506)). The judgment slows the character to the "Carrying Treasure" rate and doesn't lift the maximum load. [`EncumbranceView.carrying_treasure`][osrlib.crawl.views.EncumbranceView.carrying_treasure] shows it in the player view. Locked by `test_items.py::TestMovementRates`, `test_carrying_treasure.py`, and the encumbrance property tests.

### Gauntlets of ogre power raise every detailed encumbrance band

Under detailed encumbrance, a character who wears gauntlets of ogre power adds the template's `max_load_bonus_coins`, 1,000 coins, to every movement band and to the maximum load. Movement rates are in feet per turn, with the encounter rate per round in parentheses, as the SRD prints them:

| Movement rate | Without the gauntlets | Wearing the gauntlets |
| --- | --- | --- |
| 120' (40') | Up to 400 coins | Up to 1,400 coins |
| 90' (30') | Up to 600 coins | Up to 1,600 coins |
| 60' (20') | Up to 800 coins | Up to 1,800 coins |
| 30' (10') | Up to 1,600 coins | Up to 2,600 coins |

When the engine spreads a recovered haul across the party, it loads the wearer up to 2,600 coins.

The reason is the gauntlets' page: "The character's ability to carry weight is increased by 1,000 coins. (i.e. the character can carry 1,400 coins without becoming encumbered.)" The 1,400 is the first detailed band, 400 coins, plus the bonus. The page's encumbrance bullet also refers to the detailed rules.

Basic encumbrance doesn't change. Its movement rates depend on armour, not weight, and its cap stays at 1,600 coins. Gauntlets that a character carries but doesn't wear add nothing. Locked by `test_item_rules.py::TestGauntletsOfOgrePower`.

### An item that sets STR changes the rules that use STR in play

A character who wears gauntlets of ogre power has STR 18. Six rounds after a character puts on a ring of weakness, the ring's curse takes hold, and the character has STR 3. When a character has both, the curse's 3 applies. [`Character.effective_strength`][osrlib.core.character.Character.effective_strength] is the score in play: the set score if there is one, or else the rolled STR. osrlib uses it in the rules that resolve something during play:

- The melee modifier, on attack rolls and on damage, unarmed attacks included.
- The chance to force a stuck door.
- The wielder's will in a sentient sword's control check.

The rules for creating and advancing a character use the rolled score in `Character.scores` instead, and a set score never changes it:

- A class's minimum scores.
- The trade of ability points at creation.
- The experience modifier for a prime requisite.

The reason is the gauntlets' page: "A character who wears these gauntlets has a Strength score of 18. This grants all the usual bonuses". The SRD's Strength table gives two bonuses, to melee and to open doors, and the gauntlets' page adds that unarmed attacks "Deal 1d2+3 damage". The ring's page says "the wearer's STR is reduced to 3". A sword's control check takes "The sum of STR and WIS scores" when the sword tries to take charge, so it uses the score the wielder has at that moment. The experience modifier comes from the SRD's Prime Requisite table, not from the Strength table, so osrlib doesn't count it among the gauntlets' bonuses. A fighter who puts the gauntlets on doesn't earn experience faster.

The player view's character sheet shows the score in play as `effective_strength`, with the melee modifier and the chance to force a door that combat and the session use, and its `scores` show the rolled STR. Carrying capacity follows the gauntlets' bullet about extra weight, in [the entry above](#gauntlets-of-ogre-power-raise-every-detailed-encumbrance-band). Locked by `test_operative_strength.py`, with `test_an_intelligent_swords_contest_uses_the_strength_in_effect` for the control check, and by `test_magic_items.py::TestEnchantedArms::test_cursed_strength_set_dominates_worn_gauntlets`.

### Miscellaneous gear is a flat 80 coins under detailed encumbrance

Under detailed encumbrance, a character who carries any miscellaneous gear adds a flat 80 coins of weight, once, however much gear it is.

- The SRD gives adventuring gear no weight for each item, and says gear "may be counted as 80 coins of weight". osrlib reads that as one flat amount.
- Items whose listed weight is `-`, like holy water and burning oil, have no separate weight. They're gear, so the flat 80 covers them.

Locked by `test_items.py::TestWeights`.

### Ammunition weighs 0

Ammunition compiles with a weight of 0. The ammunition table has no weight column, and the SRD says "The listed weight of missile weapons already includes the weight of the ammunition and its container." Locked by `test_srd_data.py::TestEquipmentData`.

### Which weapon fires which ammunition

The SRD's ammunition table lists "Arrows (quiver of 20)", "Crossbow bolts (case of 30)", "Silver tipped arrow (1)", and "Sling stones", and it doesn't say which weapon fires each one. osrlib reads it from the names. Each ammunition template's `fired_by` lists the weapons that fire it: arrows and silver tipped arrows for the short bow and the long bow, crossbow bolts for the crossbow, and sling stones for the sling. A magic weapon fires what its mundane base weapon fires, so a bow +1 fires arrows. Locked by `test_srd_data.py::TestEquipmentData`.

### Each shot fires one unit of ammunition and uses it up

The SRD sells ammunition, "Arrows (quiver of 20)", "Crossbow bolts (case of 30)", "Silver tipped arrow (1)", and "Sling stones", and defines "**Missile:** Thrown or fired weapon (greater than 5’ distance)." It doesn't say how a shot uses ammunition, whether fired ammunition can be recovered, or what a character with an empty quiver can do. osrlib reads it this way:

- A weapon fires ammunition when an ammunition template's `fired_by` lists it, or lists a magic weapon's mundane weapon. With the built-in catalog, that's the short bow, the long bow, the crossbow, the sling, the bow +1, and the sling +1. The templates an adventure bundles count too. A thrown weapon, such as a dagger, a hand axe, a javelin, a spear, or a silver dagger, fires nothing, and neither does a thrown flask.
- A shot from a weapon that fires ammunition needs one unit that the weapon fires, and uses it up, whether it hits or misses. A shot that only destroys a *mirror image*, or strikes a fallen creature, uses one too. A shot that fizzles uses none. A bow has no melee quality, so an attack with a bow at 5' is a shot too.
- When the last unit of a stack is fired, the stack leaves the member's inventory. Fired ammunition isn't recovered, as fired enchanted ammunition isn't (see [Enchanted arrows and crossbow bolts: both bonuses apply, each shot uses one, and fired ammunition is gone](#enchanted-arrows-and-crossbow-bolts-both-bonuses-apply-each-shot-uses-one-and-fired-ammunition-is-gone)).
- A battle declaration names the ammunition in `BattleDeclaration.ammunition_id`: an enchanted stack's instance id, or the catalog id of plain ammunition, such as `"silver_tipped_arrow"`. A declaration that names none fires the first stack in the member's carried items of plain ammunition, with the `standard` material, that the weapon fires. It never fires silver tipped arrows or an enchanted stack, so a player spends those only on purpose.
- The session refuses a shot that names no ammunition, from a member who carries no plain ammunition the weapon fires, with `battle.declaration.no_ammunition`, before the round, at no cost. A member who carries only silver tipped or enchanted ammunition gets the same refusal until the declaration names a stack. An attack that names no weapon passes over a missile weapon with no plain ammunition, so a member with a dagger and a bow with no arrows throws the dagger.
- A named stack with no unit left for a shot, as under *haste* once the first shot fires its last unit, leaves a shot with plain ammunition. A shot that has no unit left to fire when it comes up fizzles with `battle.missile.fizzled` and the reason `battle.declaration.no_ammunition`. The second shot under *haste* with nothing left to fire isn't made, and the session reports nothing for it, as for a second swing that finds no target.
- A silver tipped arrow's shot counts as a silver weapon, from a mundane bow too, because the arrow is what strikes. The SRD says "Some monsters can only be harmed by magical or silver weapons", and its lycanthrope page says "In animal form, can only harmed by silver weapons or magic." The weapon's own keys stay, so a bow +1 firing a silver tipped arrow has `silver` and `magic`.
- An NPC adventurer's missile weapon that fires ammunition counts only while the NPC carries a unit it fires, so an NPC with nothing to fire closes instead of shooting. An NPC fires enchanted ammunition first, then plain ammunition, then any other ammunition the weapon fires, because it has no player to name a stack.
- A monster's missile attack, such as a hobgoblin's arrow or a giant's boulder, comes from its stat block, not a carried weapon, so it uses no ammunition.

The combat functions in `osrlib.core.combat` don't track inventory, so they never require a unit. A shot whose `AttackContext.ammunition` is `None` resolves as a plain shot. Locked by `test_mundane_ammunition.py`.

### A thrown weapon stays on the field until the battle ends

The OSE SRD's Weapons and Armour page calls a missile a “Thrown or fired weapon (greater than 5’ distance).” The Weapons page gives the Dwarven Thrower a special power, “After being thrown: It returns to its wielder’s hands.” That power stays manual. The SRD gives no rule for recovering an ordinary thrown weapon. In both abstract and tactical battles, osrlib rules as follows.

- Each missile attack that throws a weapon instead of firing ammunition takes one weapon out of the thrower's hands, hit or miss. This applies to party members and NPC adventurers, including attacks on a *mirror image* or a fallen creature. A stab in melee or a throw that fizzles leaves the weapon in hand. Under *haste*, a second throw takes another ready weapon of the same kind.
- A party that holds the field recovers its weapons. Each weapon goes back into the thrower's hands, or into their pack if they can no longer equip it. When the party flees or falls, the weapons stay in the pile on the cell or hex where the fight took place, even if a chase follows.
- NPC adventurers who stand their ground recover their weapons. Those who run leave them in the pile. A slain NPC's weapon drops with its other equipment.

Locked by `test_mundane_ammunition.py`, `test_tactical_attacks.py`, and `test_npc_shot_range.py`.

### Sling stones cost 0, lot size 1

Sling stones cost 0 and are bought one at a time. The table entry for their cost reads `Free`, so osrlib sets the cost to 0 and the purchase lot to 1. Locked by `test_srd_data.py::TestEquipmentData`.

### Item display names name the unit the session counts

The SRD prints item names for a price list or a treasure table, like `Torches (6)`, `Holy water (vial)`, and `Arrows +1 (3d10 arrows)`, so they name a lot and have no plural. Every compiled equipment and magic item template also has a `display_name` for one unit in a sentence and a `display_name_plural` for two or more. The compiler writes them by these rules:

- The display name is the printed name with a trailing parenthesis dropped, in lowercase. A word printed all in capitals keeps its capitals, because it's an abbreviation or a Roman numeral: "potion of ESP", "treasure map II".
- It names one of the units that the item's `quantity` counts, not a lot. The compiler drops the plural ending from ammunition, so `Arrows (quiver of 20)` is "arrow" and `Arrows +1` is "arrow +1". Gear sold in a lot or as a substance is named by the unit or the container the SRD's descriptions give, so `Torches (6)` is "torch", `Holy water (vial)` is "vial of holy water", and `Oil (1 flask)` is "flask of oil". Those names come from `overrides/equipment.json`, with a reason for each.
- Body armour is a suit, "suit of chainmail" and "suit of armour +1", and the SRD's `Leather` is "suit of leather armour". Boots and gauntlets are a pair, "pair of boots of speed". The drums of panic and the elven cloak and boots are each a set.
- A spell scroll keeps its spell count, "spell scroll with 3 spells". The compiler moves a label after a colon to the front, so `Elemental Summoning Device: Air` is "air elemental summoning device", except a treasure map's numeral, which stays at the end.
- The plural ending goes on the word that names the item, before any `of`, `with`, `vs`, comma, bonus, numeral, or opening parenthesis, so the plurals read "vials of holy water", "swords +1, +3 vs undead", and "treasure maps II". The ending is the regular English one, except that "staff" becomes "staves".

A template you write without the fields gets its `name`, and a plural by the same rule, which counts `of`, `with`, and `vs` in any case, because an author often writes a name in title case. So "Idol of the drowned saint" becomes "Idols of the drowned saint", and "Staff Of Power" becomes "Staves Of Power". `osrlib.core.items` has the one implementation of the rule, which the compiler imports, so every compiled plural is the one the rule gives. Locked by `test_item_display_names.py`.

### INT-granted languages come from the Other Languages table and may not duplicate natives

A character with high INT picks extra languages from the twenty Other Languages, and can't pick a language their class already speaks. So a dwarf can't spend an INT language on Dwarvish.

The SRD says such a character "may also choose additional languages from the list of languages available in the setting", at the referee's discretion. osrlib reads the setting's list as the Other Languages table. Locked by `test_character.py::TestExtraLanguages`.

### The attack matrix is clamp(THAC0 − AC, 2, 20) and extends beyond the printed columns

The roll an attacker needs is `clamp(THAC0 − AC, 2, 20)`: THAC0 minus the defender's AC, raised to 2 if it's lower and lowered to 20 if it's higher.

- Every entry in the printed attack matrix equals that formula, and a property test over the compiled table checks it.
- An AC outside the printed columns, −3 to 9, uses the same formula. The printed range is a limit of the page layout, not of the rules.
- The limits of 2 and 20 are what make matrix mode differ from the `thac0_arithmetic` flag, which uses THAC0 − AC with no limits, once modifiers push a total past them.

Locked by `test_monster_data.py::TestCombatTables` and `test_combat.py::TestAttackRoll::test_matrix_versus_arithmetic_divergence_at_the_plateaus`.

### Initiative ties re-roll

Tied sides re-roll initiative until they differ. They re-roll in the order they were passed, each re-roll consumes a draw, and the new roll is the side's total.

Under individual initiative, a tie is settled by a roll-off among the tied. Each combatant rolls once and keeps that total. Combatants with the same total and the same slow flag each roll 1d6 again, with no modifier, and the roll-off orders only them, within the place their shared total gives them. A combatant with a slow weapon and one without never roll off against each other, because the slow one acts later whatever the dice say. Any who tie again roll again among themselves, until every tie is settled. The acting order sorts by slow weapon, then total, then each roll-off roll in turn. A d6 gives at most six different totals for one modifier, so re-rolling until every total differs, as osrlib did through 2.16.0, never ended with seven or more combatants. The roll-off ends for any number of combatants, and it doesn't favour whoever was passed first.

RAW offers "re-roll or resolve simultaneously". Resolving at the same time would need a different combat model, which the engine doesn't attempt, so osrlib always re-rolls. Locked by `test_combat.py::TestInitiative` and `test_initiative_roll_off.py`.

### Slow actors act after all non-slow actors

A combatant with a slow weapon acts after every combatant without one. Among themselves, slow actors go in their side's initiative order, or in each actor's initiative under individual initiative, then in stable order.

That's how osrlib reads "always act last, as if they had lost initiative" for the general case. Locked by `test_combat.py::TestInitiative::test_slow_actors_act_last_by_side_initiative`.

### Monsters with a fixed place in the order, and monster initiative modifiers

The SRD gives four monsters an initiative line. Every other monster page under `srd/` has none. The blink dog's Blink bullet depends on which side has initiative but doesn't change it, so it stays `manual`. The compiler gives each of the four an `initiative` ability with params, through the overrides in `tools/srd_compile/overrides/monsters.json`:

- Zombie: "Initiative: Always lose (no roll)." The params are `place: "last"`.
- Pit viper: "Initiative: Always gains initiative (no roll), due to special senses." The params are `place: "first"`.
- Giant shrew: "Initiative: Always win initiative in the round of their first attack. +1 to initiative in the round of their second attack." The params are `first_attack_place: "first"` and `second_attack_modifier: 1`.
- Wood golem: "Initiative: -1 penalty due to stiff movement." The params are `modifier: -1`.

A group with a fixed place takes its turn apart from the monster side's roll. A group fixed `"first"` takes its turn before the party and before the rest of the monsters, and a group fixed `"last"` takes its turn after both. The other groups of the side roll as one side against the party, as before, so a band of zombies and goblins has its goblins before or after the party as the roll falls, and its zombies after everyone. Under side initiative, a tie between the party and the rest of the monster side re-rolls as usual, and the re-roll never moves a fixed group. A side whose groups are all fixed rolls no die, although the party still rolls its own. Several groups with the same fixed place take their turns in the encounter's order of groups. A group that splits off another during the round, because some of its members became afraid or turned or were left behind helpless, belongs to the part of the group it left. When that group has already taken its turn, the new group takes none that round, and when it hasn't, the new group acts in that group's part, so no monster acts twice in a round. Attacks with a slow weapon still come after every block, the zombies' included.

[`InitiativeRolledEvent.fixed`][osrlib.core.events.InitiativeRolledEvent.fixed] names each group that didn't roll and its place, and the group has no entry in `entries`. The event's `order` puts a group fixed `"first"` before every key that rolled and a group fixed `"last"` after every key that rolled and isn't slow. Under individual initiative, a fixed group rolls nothing either and holds the same place, before or after every participant that rolled.

The SRD's Combat page gives a monster an initiative modifier only under its optional rule for individual initiative: "The referee may determine an initiative modifier for monsters that are very fast or slow, instead of applying a DEX modifier." So osrlib applies the wood golem's -1 and the giant shrew's +1 only under the `individual_initiative` ruleset flag, and a side's roll under side initiative has no modifier (osrlib's reading). The fixed places apply under both kinds of initiative, because the zombie's and the pit viper's lines take no roll at all.

The giant shrew's round of its first attack is the first round in which the group attacked, which osrlib counts in [`BattleState.attack_rounds`][osrlib.crawl.battle.BattleState.attack_rounds]. A round counts when a melee attack, a monster's shot such as a giant's boulder, a breath, or an NPC adventurer's shot of the group comes up in its turn, the monsters' free round after a surprise included. Initiative comes before the round's actions, so osrlib reads the rule as fixing the shrews first in every round until they have attacked, and giving them +1 in the round after that. A monster saved by osrlib 2.17.0 or earlier carries the template that release compiled, in which the four abilities are `manual`, so it keeps rolling with the side.

Locked by `test_monster_side.py::TestAFixedPlaceInTheRoundsOrder`, `TestTheGiantShrewAndTheWoodGolem`, and `TestTheInitiativeData`.

### Helpless defenders are hit automatically in melee, consuming no attack draw

A melee attack on a paralysed, sleeping, or petrified defender hits automatically. The engine makes no attack roll, so it consumes no draw, and rolls only damage. A missile attack on the same defender rolls to hit as usual.

- The rule is RAW: "Helpless opponents, such as those magically paralysed or frozen, can be automatically hit in melee".
- A sleeping creature can't defend itself, so osrlib counts it as helpless too. For what else sleep does in combat, see [Asleep grants auto-hit and dies-to-a-blade](#asleep-grants-auto-hit-and-dies-to-a-blade-dozing-is-a-caller-modifier).
- A petrified creature is frozen in stone, so it counts as helpless ([#166](https://github.com/mmacy/osrlib-python/issues/166)).

A defender whose AC is `No hit roll required`, like green slime or yellow mould, is also hit without a roll. That applies to missile attacks too. Locked by `test_combat.py::TestAttackRoll::test_helpless_defender_auto_hit_consumes_no_draw` and `test_rules_calls.py::TestMeleeHitsAPetrifiedCreature`.

### Morale "incapacitated" means dead, paralysed, petrified, or asleep

A creature counts as incapacitated when it's dead, paralysed, petrified, or asleep. The RAW trigger text says "slain, paralysed, etc", and osrlib uses this reading for two rules:

- The morale check that a side makes when half of it is incapacitated.
- The rule that a sleeping creature dies to a blade.

Other morale rules follow RAW:

- Situational adjustments to a morale check are clamped to ±2.
- An adjustment is a bonus or penalty to morale, as in the Morale page's "–1 morale penalty" and *bless*'s "+1 bonus to morale", so osrlib adds it to the morale score that the roll is compared with. A side with a +1 bonus holds on a roll one higher than its score.
- Adjustments never apply to a morale score of 2 or less, which means the monster never fights, or 12 or more, which means it never checks.
- After two passed checks, a monster makes no more checks.

Locked by `test_combat.py::TestMorale`.

### Energy drain reverses level_up

Energy drain takes levels from a character, or Hit Dice from a monster, by reversing what gaining them did.

For a character, each drained level undoes `level_up`:

- Above name level, the character loses the flat hit point bonus that level gave, with no roll and no CON modifier.
- Otherwise, the engine rolls the class hit die plus the CON modifier (minimum 1 per die) and subtracts the result. This is the RAW-faithful reading of "loses one Hit Die of hit points", and it means a character needs no record of the hit points each level gave.
- While the character keeps at least one level, maximum and current hit points don't drop below 1. A character dies of drain only by losing the last level.
- The drained XP depends on the `xp_policy` param of the monster's `energy_drain` ability. A wight's `"halfway"` leaves the character halfway between the XP threshold of the old level and that of the new level, rounded down: a fighter drained from level 3 (4,000 XP) to level 2 (2,000 XP) is left with 3,000 XP. The `"level_minimum"` of a wraith, spectre, or vampire leaves the character at exactly the new level's threshold.
- A drain of two levels, like a spectre's, applies the procedure twice and sets XP once.

For a monster, each drained Hit Die costs a rolled d8 of hit points, and its THAC0 and saves become those of the reduced Hit Dice. A monster drained below 1 HD dies.

The wight's page says a drain takes "all other benefits due to the drained level". So wherever a rule measures a creature by its Hit Dice, a drained monster counts the Hit Dice it has left, plus its template's modifier:

- *Sleep* counts them against its Hit Dice budget, and to decide whether the monster is a 4+1 creature.
- *Confusion* checks them to decide whether a subject of 2+1 HD or greater re-saves.
- A protection scroll's ward counts the monster in its 1-3, 4-5, or 6+ HD band.
- The `hd5_counts_as_magical` optional rule checks them for "a monster with 5 HD or greater".

Two things stay with the template. The turning column does, because the turning table reads "Hit Dice of Monster Type" (see [The turning column](#the-turning-column-is-the-hd-count-2-only-at-count-2-counts-above-9-unturnable)). The XP value does too, because a stat block's XP is "Pre-calculated XP award for defeating the monster".

The drain event has a field for the spawn consequence, like rising as a wight in 1d4 days. The engine doesn't act on it: the kernel kills the victim, and the game narrates what the victim becomes. The SRD gives the consequence for "A person drained of all levels", so only a `combat.drain.slain` event for a character sets the field. When the character survives the drain, the field is `None`.

The event's other fields, for anyone reading it:

- `levels_lost` counts the level that killed. A spectre drains two levels, so when it drains a level-2 fighter, the fighter loses level 2, then dies losing level 1, and the event reports 2.
- `hp_lost` is the drop in maximum hit points: the maximum before the drain minus the maximum after. Because of the floor of 1, it can be smaller than the hit points rolled for the lost levels.

Locked by `test_drain.py`, `test_turning_and_staff.py`, `test_drain_and_regen.py::TestSleepOnDrainedMonsters`, and `test_drain_and_area.py`.

### The damage pipeline order

Damage resolves in a fixed order:

1. The gate. If the defender's `harmed_only_by` or energy defenses exclude the source, the engine rolls no damage, and the event reports that.
2. The damage roll, plus STR for melee.
3. The doublings: brace, charge, and back-stab.
4. The minimum of 1.
5. The reductions, rounded down and never below 1.

Halving for a successful save-for-half also rounds down. A back-stab adds +4 to hit and doubles damage, both from the thief tag's params, when the caller says the target is unaware and attacked from behind. Locked by `test_combat.py::TestDamagePipeline`.

### An ignored shield loses its bonus and keeps its penalty

The Other Combat Issues page says of attacking from behind, "AC bonuses from shields are negated", and the Combat page says a retreating combatant's opponent "ignores any AC bonus due to the combatant's shield". When `AttackContext` sets `behind_target` or `defender_retreating`, the attack is made against the armour class the defender would have without the shield. For a magic shield, that takes away the enchantment along with the +1 every shield gives. A cursed shield that makes armour class worse, like the cursed shield -2 or the cursed shield that sets AC 9 [10], gives no bonus to negate, so it still counts. That's osrlib's reading. Locked by `test_ignored_shield.py`.

### The WIS save modifier applies to magical non-breath saves only

The WIS modifier applies to saving throws against magic, except saves against breath attacks. That's how osrlib reads "does not normally include saves against breath attacks". Any further referee discretion is a modifier the caller supplies. Locked by `test_combat.py::TestSavingThrows`.

### `hd5_counts_as_magical` implements the whole invulnerabilities optional rule

The `hd5_counts_as_magical` flag applies the whole SRD optional rule it cites, not only the half its name describes. With the flag on, two kinds of monster get through a gate that admits only silver or magic weapons:

- A monster of 5 HD or more.
- "another invulnerable monster", in the rule's words, which means a monster that has such a gate itself.

Applying half an optional rule would be an undocumented departure from the SRD. The flag follows the rule's wording, so it affects only weapon gates whose keys are silver, magic, or both. Gates keyed to an element, and mixed gates, are unaffected, like the mummy's fire-or-magic gate and the black pudding's fire-only gate. Locked by `test_combat.py::TestDamagePipeline`.

### The `holy` damage key is admitted through any gate on undead targets, and only there

Holy water damages an undead target through any gate. Against a living target, the throw resolves normally, and the damage pipeline reports no effect.

- "Holy water inflicts damage on undead monsters": the specific rule overrides the general immunity. Otherwise the wight's silver-or-magic gate would stop the one weapon made for it.
- Throwing holy water at a living target is deliberately *not* refused. A refusal is free (no roll, no time, no log entry), so it would be a way to test for undead at no cost.

Locked by `test_combat.py::TestSplashWeapons`.

### Variable weapon damage off means 1d6 for weapons and gear facets

With variable weapon damage off, every PC attack with a weapon *or* a gear item's combat facet deals 1d6, as RAW says: "PC attacks inflict 1d6 damage".

- Unarmed attacks stay 1d2, because the unarmed rule is a specific rule, not a weapon.
- Monster damage doesn't change, because monsters "deal the damage indicated in the description".

Locked by `test_combat.py::TestDamagePipeline::test_variable_damage_flag_off`.

### Splash damage is two applications

A splash weapon deals its damage twice: once when it hits, and again when the douse effect expires two round boundaries later. That's how osrlib reads "The listed damage is inflicted for two rounds, as the liquid drips off". In a battle the clock advances at the end of each round, so the second die lands at the end of the round after the hit, and a target that survives the first die has a round to act. The douse attaches on every hit that deals damage, whether or not the target survives the first die, because the liquid "douses the target". When it comes due on a creature that has died, the second die lands only when it still counts against the body: when the creature regenerates and the element is one its regeneration can't heal, as the troll "Cannot regenerate damage from these sources". So a troll burns again however it fell, whether the first die, a sword, or an earlier round killed it, and a flask thrown at its body burns it twice. A troll that is already dead for good, whose fire and acid total has reached its maximum hit points, is an ordinary corpse, because the troll's page calls fire "The only way to permanently kill a troll" and more fire changes nothing. An ordinary corpse takes no second die, and nothing is rolled for it, so a target the party kills in the first round takes no second die wherever the die can't matter. In 2.17.0 the douse lasted one round, so both dice landed in the round of the hit. Locked by `test_splash_timing.py` and `test_combat.py::TestSplashWeapons::test_douse_applies_twice_then_expires`.

- Unlit oil deals no damage.
- A caller can turn spilled oil into a pool attached to a location: a 3-foot pool that burns for 1 turn once lit and deals 1d8 to creatures passing through. The caller says who passes through.
- In a session, the session anchors the pool to a cell, as [Light, darkness, and location-bound effects](#light-darkness-and-location-bound-effects) describes.
- Monsters with `uses_fire` ignore burning oil.

Locked by `test_combat.py::TestSplashWeapons`.

### Torch and burning oil deal fire damage, and holy water has the holy key

A torch or burning oil deals fire damage, and holy water deals `holy` damage. The three items are listed both as gear and as weapons, and osrlib sets their damage sources. Because a torch or oil hit is fire damage, it counts toward a troll's fire and acid total. Locked by `test_combat.py::TestSplashWeapons::test_douse_applies_twice_then_expires`.

In a session, a torch is fire only while it burns. The weapon table lists the torch as a 1d4 melee weapon, the torch's entry says "When lit, casts light in a 30' radius", and the yellow mould's page says "a burning torch does 1d4 damage". Lighting a torch uses up one torch from the member's stack and puts a light effect on the member, so a member's blow with a wielded torch is fire when the member also has a torch burning, and plain 1d4 damage otherwise. That holds for a blow at a living creature and at a body. A burning torch is in its bearer's hand, so a member with a torch burning can swing it when an `attack` names `"torch"`, with no unlit torch left. A torch lit from a stack the member wields stays wielded too: an `attack` that names no weapon swings it as an improvised weapon, after any true weapon, so a member who wields one torch and lights it fights with it. Its light effect records that with the `in_hand` param, which goes with the torch when it's handed over, and the player view shows it as `in_hand` on the torch's entry in `PlayerView.effects`, whose `light_source` is `"torch"`. A torch lit from the pack isn't chosen by default, so a magic-user who carries the party's torch still fights as before unless the declaration names it. When the light runs out, the player sees `exploration.light.expired`, and the member fights with what they still wield, or unarmed. An NPC adventurer never lights a torch, so a torch it wields deals plain 1d4. The attack roll and the damage dice are the same either way, and the attack's `attack_name` stays `"improvised"`. A fire blow counts against a troll's regeneration, sets off its fear of fire, harms a creature that only fire harms, such as an ochre jelly or a black pudding, and is absorbed by a creature immune to fire, such as a hellhound or a flame salamander. In 2.18.0 a blow with a torch at a living creature was never fire, a blow at a body always was, a member who lit their last torch couldn't swing it, and an NPC adventurer's torch was always fire ([#550](https://github.com/mmacy/osrlib-python/issues/550)). Locked by `test_fire_damage.py` and `test_fallen_targets.py`.

### The wood golem's Flammable counts the dice of fire it takes

The Golem page gives the wood golem "Flammable: -2 to saves against fire attacks; suffers one extra point of damage per die." Fire is a damage source or a saving throw whose element is `fire`, the same test a troll's regeneration and its fear of fire make. osrlib reads the rest this way:

- The golem's saving throws against fire, such as a *fire ball*'s or a wand of fire balls', take -2.
- Each die of fire damage it takes deals 1 point more. A flat bonus isn't a die, so a burning flaming sword deals its 1d8, its +1, and 1 point for the die.
- A save for half halves the damage first, and then the golem takes 1 point for each die rolled. A reduction per die, such as *resist fire*, comes off before the halving, as the entry below says.
- Damage with no dice, such as a dragon's breath equal to its hit points, has no die to add a point to.
- The page also says a golem "Can only be harmed by magical attacks". A burning torch and a flask of burning oil aren't magical, so the golem takes none of their damage, and the extra point doesn't change that.

Neither part draws. Locked by `test_flammable.py`.

### A reduction per die comes off each die before a save's halving

The Resist Fire page says fire-based damage "Is reduced by 1 point per damage die rolled. (Each die inflicts a minimum of 1 damage.)" *Resist cold*, the ring of fire resistance, and the potion of fire resistance reduce their element's damage the same way. osrlib reads it this way:

- Each die loses the reduction and keeps at least 1, so a die that rolled 1 loses nothing. A flat bonus on the roll isn't a die and loses nothing.
- When a save halves the damage, as against a *fire ball*, a breath weapon, or a wand of fire balls, the SRD doesn't say whether the reduction or the halving comes first. A halved total has no dice left to reduce, so osrlib reduces each die first, then halves the total, rounding down.
- A half that comes to 0 deals no damage, as a halved total below 1 deals none without a reduction.
- Damage with no dice, such as a dragon's breath equal to its hit points, has no die to reduce.
- The reductions that divide damage, such as the mummy's half damage, apply after the reduction per die and the halving.

None of it draws. Locked by `test_per_die_reduction.py`.

### Breath-weapon daily limits are per-monster data

A breath weapon's limit of three uses a day is data on each monster, not a general rule.

- The SRD prints the limit for the dragons, the dragon turtle, and the chimera.
- The Dragon page says "Can be used up to three times per day", so the count starts again each day ([#573](https://github.com/mmacy/osrlib-python/issues/573)). The battle sets a monster's `breath_uses_today` back to 0 when its group comes to act on a later day of the session's clock than `breath_day`, the day on which it last breathed. The day turns over every 8,640 rounds, the moment at which the party eats a day's rations, so a dragon met again the next day, or still fighting when the day turns, breathes again. A monster from a save made by 2.17.0 or earlier has no `breath_day`, so a dragon saved with breaths spent counts them as spent on the day the battle first sees it, and keeps them until the next day starts. That's osrlib's reading, because such a save doesn't say on which day the dragon breathed.
- The hellhound has no daily limit. Its 2-in-6 chance each round is data that the default policy reads, and the kernel resolves the breath whenever it's used.
- osrlib treats every breath weapon as a destructive death. The SRD's examples of destroyed items ("a lightning bolt spell or a dragon's breath") illustrate energy deaths in general, so a hellhound's fire kill destroys the victim's mundane equipment too.
- A dragon is immune to nonmagical sources of its breath's element, or elements, and saves automatically against magical ones.

Locked by `test_combat.py::TestBreathAndGaze`.

### The HD-budget targeting mode consumes weakest-first

A spell with a Hit Dice budget affects the weakest creatures first.

- Candidates sort by effective HD. Less than 1 HD counts as 1, fixed hit point bonuses are dropped, and a character counts their level. Ties keep stable order.
- The budget spends whole creatures. A target whose HD exceed what's left is skipped, and selection goes on to the next.

For the *sleep* spell's arithmetic, see [Sleep's mode arithmetic](#sleeps-mode-arithmetic). Locked by `test_combat.py::TestTargeting`.

### Monster XP validation: above-21-HD inflation and the negative-modifier band

The XP printed in a stat block is authoritative. When the compiler builds the data, it checks each printed value against the XP table:

- The expected XP is the base for the HD row, plus the number of asterisks times the bonus column. Above 21 HD, *both* amounts first gain 250 for each HD above 21. The dragon turtle (HD 30*, XP 9,000) matches this reading.
- A negative hit point modifier maps to the *lower* band. The goblin's 1-1 checks against "Less than 1" (XP 5), and still uses the unmodified "Up to 1" row of the attack matrix (THAC0 19 [0]). Attacking as 1 HD higher applies only to a positive modifier.
- A mismatch with the table fails the build unless an override records it.

Locked by `test_monster_data.py::TestCombatTables`.

### Poison failure is death, with optional onset; riders leave the damage unaffected

A failed save against poison is death, either at once or after an onset delay.

- The target saves versus death or poison.
- A form with a delay, like the giant rattler's "death in 1d6 turns", becomes an effect that kills when the delay runs out.
- When poison comes with a damaging attack, the save doesn't change the damage, per RAW.

Locked by `test_effects.py::TestLedger::test_delayed_death_poison`.

### Petrification suspends the target's other effects

While a target is petrified, its other effects pause: they don't tick, and their durations stop. So an adventurer who was poisoned before turning to stone is still poisoned after *stone to flesh*. Petrification is permanent but recoverable, because a petrified creature isn't dead. Locked by `test_effects.py::TestLedger::test_petrification_suspends_other_effects`.

### A party turned wholly to stone has fallen

When a death or petrification leaves nobody standing during play, the mode changes to `game_over`. The SRD doesn't say what happens when nobody is left but statues, so this is osrlib's judgement. If the party falls after victory or departure, the ending stands, but [the fallen party can't start another adventure](#a-newcomer-can-rescue-a-fallen-party-but-cant-replace-it).

- A member stands while they're neither dead nor petrified.
- In a battle, `battle.ended.defeat` comes before the end of the game.
- A statue isn't dead, so it still counts among `Party.living_members()` and keeps its rank.
- The party has also lost when the last member who stands leaves by a play command or by their own choice. That happens when every player character is dead or turned to stone and the last retainer quits at a [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers]. `DismissRetainer`, `LeaveBehind`, and `LeaveParty` refuse to take out the last member standing, and a deserter stays while no player character stands.
- The check runs only for a command whose events killed or petrified a member, or took one out of the party other than by a referee's `RemoveMember`, not whenever the party has nobody standing. So a stone party carried to town with `PlaceParty` stays in `town`.
- The temple's services are clerical. A magic-user who joins with `AddMember` can cast *stone to flesh* on a statue.

Locked by `test_petrified_party.py`, and by `test_party_lifecycle.py::TestTheLastMemberStandingLeaves`.

### A newcomer can rescue a fallen party but can't replace it

When the last member standing falls, osrlib records the IDs of everyone in the party in [`PartyState.fallen`][osrlib.crawl.states.PartyState.fallen]. This is osrlib's ruling for a total party kill. Play can continue with that party only if someone on the list stands again. If nobody can be rescued and [nobody in town can carry on](#continuing-with-characters-in-town-after-a-party-falls), the players start a new game with new 1st-level characters.

- A referee or trigger can bring the party to town with [`PlaceParty`][osrlib.crawl.commands.PlaceParty] for *raise dead* or *stone to flesh*. Even `ends_expedition=True` leaves the trip open while the party is fallen.
- A newcomer can join and help. Adding a member, removing the dead, or saving and reloading doesn't change who fell. If a rescuer dies and rises again, the party still needs to restore one of the recorded members.
- Until then the party can't win, set out, finish its trip, or return to a dungeon. In town, `SetOut` on a map, `EnterDungeon` without one, `EndExpedition`, `Rejoin`, and dungeon or hex placements get `party.fallen`. A quest can still complete. Even a quest that would win on completion now waits for a [return to safety](#when-the-party-returns-to-safety).
- Restoring a recorded member clears `fallen`. A referee who restores a member in `game_over` still has to place the party to resume play. In town the party can settle the trip, or the referee can put it back in the dungeon on the same trip.
- [`LeaveAdventure`][osrlib.crawl.commands.LeaveAdventure] in town gives up on the rescue and forfeits the open trip's award. A hand-off without a rescue or `CarryOn` preserves `fallen`, so [`GameSession.new`][osrlib.crawl.session.GameSession.new] refuses that party with `session.start.party_fallen`.

Locked by `test_expeditions.py::TestAFallenParty`, `test_add_member.py`, and `test_remove_member.py`.

### A battle ends in defeat when nobody in the party can act

The SRD's carcass crawler page says "Paralysed victims will be devoured, if the crawler is left in peace." No page says what becomes of a party that is helpless to the last member, and a monster whose attacks paralyse and do no damage would fight such a party forever. osrlib applies the crawler's sentence to every monster and NPC adventurer, and to sleeping members as well as paralysed ones. That's osrlib's reading.

- At the end of a battle round in which no living member can act, while a monster that can act is still in the fight, each paralysed or sleeping member dies. A member can't act while they're dead, paralysed, petrified, or asleep, as [Morale "incapacitated" means dead, paralysed, petrified, or asleep](#morale-incapacitated-means-dead-paralysed-petrified-or-asleep) reads it. How long a condition has left doesn't count, but a condition that runs out as the round's clock moves is gone before the check.
- A statue stays a statue. With nobody left standing, the battle ends in defeat and the session in `game_over`, as in [A party turned wholly to stone has fallen](#a-party-turned-wholly-to-stone-has-fallen): `battle.ended.defeat`, then `GameOverEvent` with the `cause` `party_fallen`. Each member dies as any member does, with the `dead` condition, a `DeathEvent`, and a death record, so *raise dead* in town can bring them back.
- A confused member acts by the behaviour table, and an entangled member can still fight, so a party with either isn't helpless.
- A monster that can act is alive, isn't paralysed, petrified, or asleep, isn't turned or afraid, and belongs to a group that hasn't fled and isn't fleeing after a failed morale check. In a tactical battle it also stands on the battlefield, so a monster that left by an exit or still waits to enter doesn't count. A monster that the party's surprise holds for the round counts. When no such monster is left, because the monsters sleep too or all run, the battle goes on.
- The check runs at the end of every battle round: a round of `ResolveBattleRound`, a tactical round under every turn ordering, and the monsters' free round when they surprise the party. It runs after the round's clock has moved and before the check for the battle's end, so a party in which nobody can act is slain rather than carried off in a retreat. A referee's paralysis between rounds ends nothing until the next round ends. In a tactical battle, a round in which the last member falls helpless plays through to its end inside the command that felled them, because the session skips the turns of members who can't act.
- A battle can open on a party that can't act, when a hostile group attacks a party that can only `Wait` (see [Evasion and pursuit](#evasion-and-pursuit)). The round can still be played with nobody declaring: an abstract battle takes a `ResolveBattleRound` with no declarations, and a tactical one a `DeclareTacticalRound` with none. The battle ends at the end of that first round. When the monsters open with a free round, it ends at the end of the free round, inside the command that opened the battle.
- The ending draws nothing.

Locked by `test_helpless_party.py`.

### A petrified member comes along as a dead member's body does

The SRD doesn't say what a party does with a companion turned to stone. osrlib reads the statue as it reads a dead member's body: the others bring it along, and it doesn't stop the party. So `MoveParty`, `UseStairs`, `TravelToTown`, `EnterDungeon`, and the [overland travel commands](guides/overland-travel.md) accept a party with a petrified member, and the statue travels with the party until *stone to flesh* or a referee's command frees it.

- The statue doesn't walk, so it doesn't set the pace. `exploration_rate` reads the slowest member who is neither dead nor petrified, and a statue's load doesn't overload the party.
- Nothing on the walk, at a trap, or in a haul harms, tests, or loads the statue, as nothing does a dead member's body. A cell's burning oil and *web* pass it by, and so does a room, door, or treasure trap that hits the whole party, so its saves don't count toward whether a chute takes the party.
- A room trap that the party's step springs hits the first member in marching order who stands, so a statue at the head of the order doesn't take it. A door trap with no named opener does the same.
- `TakeTreasure` gives the statue no share, as it gives a dead member none, and a party whose living members are all petrified is refused with `session.command.no_living_members`.
- `EnterDungeon` checks `party.fallen` before movement. If the command reaches the movement check, a party whose living members are all petrified has nobody to walk. Movement and travel commands then refuse it with `exploration.move.cannot_move` and the `character` param naming the first statue in marching order. The `reason` param `no_living_member` doesn't fit, because a statue isn't dead and counts among `Party.living_members()`.
- The statue doesn't run either, so the party's run, its chase, and its battle formation move read only the members who stand, as the walk does. In a chase and in a formation move, *haste* doubles the party's rate when every member who stands is hasted, whether or not the statue is, and the formation moves at the encounter rate of its slowest member who stands. `Evade` and the chase's running rate count a *web* only on a member who stands, so a statue caught in a *web* doesn't stop the party, and `Evade` refuses a party as overloaded only for a member who stands, so a statue's load doesn't. A party whose living members are all petrified still can't run: `Evade` refuses it with `encounter.evade.nobody_able_to_act`, and its running rate in a chase that's already running is 0.
- A statue's coins and rations stay with the statue: `Evade(drop="treasure")` and `Evade(drop="food")` still scatter them and still count them when they decide whether the party has anything to drop.

Locked by `test_party_cannot_walk.py` for the walk and by `test_statue_in_party_runs.py` for the run, the chase, and the formation move.

### The canonical tick order

At each round boundary, the ledger resolves expirations before ticks, the periodic steps of effects like a troll's regeneration, which heals each round. Effects due at the same moment resolve in the order they were attached. The ledger's `effects` list is in that order, and a save writes the list as it is, so a loaded game resolves them in the same order.

Only the effects engine writes creature conditions, except `dead`, which the kernel's death routine writes. Locked by `test_effects.py::TestLedger`.

### A creature has a condition once, however many effects give it

The SRD says what a paralysing hit does to a creature, as the carcass crawler's page does: "A hit by a tentacle causes paralysis for 2d4 turns (**save versus paralysis**)." It's silent on a hit that lands on a creature that is already paralysed, and on any other condition given twice, so this reading is osrlib's.

- Each further hit resolves as the monster's page says: the creature saves, and on a failed save the duration is rolled and the hit attaches its own effect. So a creature that is already paralysed makes the same draws as one that isn't.
- Each effect keeps its own duration and its own release rules. A *dispel magic* ends a *hold person* and leaves a ghoul's paralysis. The creature has the condition while any effect gives it, so it stays paralysed until the last of its effects ends, and a cure that ends them all, like *cure light wounds* against paralysis, clears it.
- The views list each condition once. [`MemberView.conditions`][osrlib.crawl.views.MemberView.conditions] shows `paralysed` once however many effects give it, and a group's `condition_counts` counts each creature once for each condition it has.
- The condition events are per effect. Each effect that gives the condition brings a `condition_gained` event, and each one that ends brings a `condition_removed` event, so read whether a creature has a condition from the view, not from a count of the events.

The rule is the same for every condition and every source, on party members and on monsters, in a battle and outside one. A save that holds a record for each effect loads as it was and shows each condition once. Locked by `test_condition_held_once.py`.

### Troll damage splits into regenerable and non-regenerable ledgers

The ledgers in this heading are two damage totals, not the effects ledger: a troll keeps fire and acid damage apart from its other damage, in a separate total on the instance, `nonregen_damage`. Regeneration never heals that total.

- A troll is permanently dead only when its fire and acid total alone reaches its maximum hit points.
- Otherwise, a troll that dies at 0 hp revives 2d6 rounds later, counted from the round of the killing damage, and rises with 1 hp. The 2d6 is rolled on the effects stream. The SRD says it will "fight again in 2d6 rounds", so a roll of N has it fight again in the Nth round after the round it died in. It gets up at the end of the round before, when the round's effects tick, so a roll of 1 has it up at the end of the round it died in. Locked by `test_revive_timing.py`.

Locked by `test_effects.py::TestRegeneration` and the troll battle golden.

A party burns a fallen troll by striking its body. The troll's page says "Fire and acid: Cannot regenerate damage from these sources. The only way to permanently kill a troll", and the SRD doesn't say how a combatant reaches a body. osrlib reads it this way:

- In a battle that is still running, a member's `attack` or thrown flask can name one fallen creature of the group it's aimed at in `targets`, and it strikes that body. Every fallen creature of a group that hasn't fled can be struck in this way, whether or not it can get back up, so a declaration's acceptance, a refusal, a candidate judgement of `preview_battle_round`, and the player view are the same for a troll's body and a goblin's. The players first learn that a body regenerates as they learn it of a standing troll: from `DamageDealtEvent.non_regenerable` on fire or acid damage, from `combat.death.permanent`, or from the `MonsterRevivedEvent` when it gets up.
- A blow at a body makes no attack roll, because a body can't defend itself, and a `FallenStruckEvent` reports it in place of an `AttackRolledEvent`. The weapon's damage is rolled on the combat stream and dealt through `deal_damage`. At 0 hp a blow changes nothing lasting, except that fire or acid adds to the troll's `nonregen_damage`, and the troll is dead for good once that total reaches its maximum hit points. A burning torch and burning oil deal fire, and a flask burns the body a second time at the end of the next round, when the body is a regenerating creature's that the element harms for good. Holy water at a body that isn't undead is absorbed.
- The blow identifies no magic weapon, applies no on-hit effect, and engages nobody for *protection from evil*. An unidentified magic weapon deals the mundane weapon's damage, so the damage event says nothing about the enchantment. The blow takes the weapon's reach and range checks, and a melee blow needs the member in the party's front rank toward the group. It ends the member's invisibility and hiding as any attack does.
- A `damage` spell, such as *magic missile* or the reversed *cure light wounds*, can name a fallen creature too. A touch on a body makes no attack roll, and a body makes no saving throw. Any other spell still can't name a dead creature of the encounter.
- A fallen creature's conditions aren't in the player view, so a body can be struck whether or not it's invisible, and a *mirror image* on it destroys no image.
- Naming a living creature chooses it as the blow's target, as [a member chooses which monster a blow lands on](#a-member-chooses-which-monster-a-blow-lands-on) describes.
- An area that deals damage and is aimed at a group also covers each fallen creature of the group that the damage still counts against, by the rule a flask's second die follows: a body whose regeneration the area's element blocks. So a *fire ball*, a scroll of *fire ball*, or a wand of fire balls aimed at a group burns a fallen troll in it, and a *lightning bolt* doesn't, because a troll's regeneration heals lightning. An ordinary corpse, a troll already dead for good among them, is neither a target nor an event, so an area at a group of goblins with a dead goblin in it plays as it did before. A body makes no saving throw and takes no place of the area's capacity, because it lies on the floor under the creatures still standing, so the area covers the same living creatures as before. The body's damage is rolled on the area's stream after the living targets', and the area's `DamageDealtEvent` and `combat.death.permanent` tell the players what a blow at the body would. A troll that the area burns for good gives no more experience, because the party gets a defeated monster's experience once, when the encounter ends. An area that deals no damage, such as *web*, a breath or an NPC's area spell aimed at the party, and an area centred on the party never cover a body, and no area covers a fallen party member. In 2.18.0 no area covered a body ([#551](https://github.com/mmacy/osrlib-python/issues/551)).
- Striking a body gives no experience. A battle still ends when no group that hasn't fled has a living monster, and a troll that is down then stays dead, as [the encounter procedure](#the-encounter-procedure) describes, so the party needs to burn a body only while another group fights on.

Locked by `test_fallen_targets.py`.

A character who wears a ring of regeneration has the same fire and acid total, in `Character.nonregen_damage`, because the ring's page says "Fire or acid damage: Cannot be regenerated." The ring heals 1 hp a round, up to maximum hit points minus that total. It heals nothing once the wearer is at 0 hp.

Other healing, like a potion or a cure spell, heals fire and acid damage as well as the rest. Healing doesn't lower the total, so the total can end up larger than the damage the wearer still has. The next time the wearer takes damage, `deal_damage` first lowers the total to the damage the wearer had before that hit, then adds any fire or acid damage from the new hit. For example, a wearer with 10 maximum hit points takes 6 fire damage, so the total is 6. A potion heals the wearer back to 9 hp, 1 point of damage. When the next hit lands, `deal_damage` lowers the total from 6 to 1 before it applies the hit.

`deal_damage` lowers a troll's total the same way. Regeneration alone can't make a troll's total larger than its damage, because regeneration heals only the damage that isn't fire or acid.

The field defaults to 0, so a save made before the field existed loads under the same `schema_version`. Locked by `test_drain_and_regen.py::TestRegenerationRing`.

### Mummy rot heals naturally once per ten full rest days and blocks magical healing

Mummy rot blocks magical healing and slows natural healing: the victim recovers 1d3 hit points once per ten consecutive full days of rest, and the effect counts the days. That's how osrlib reads "Magical healing is ineffective; natural healing is ten times slower". *Cure disease* removes it.

`apply_healing` treats healing as `magical` unless the caller names another source, because osrlib treats instantaneous healing as magical healing. So a caller that forgets to name the source still respects the block. Locked by `test_effects.py::TestMummyRot`.

### Asleep grants auto-hit and dies-to-a-blade; dozing is a caller modifier

The asleep condition, which the *sleep* spell causes, has two effects in combat:

- A sleeping defender is hit automatically in melee.
- "a single attack with a bladed weapon can kill", so a melee hit with a bladed weapon kills outright, with no damage roll.

The decisions behind the second effect:

- osrlib reads "bladed" as a weapon with the melee quality and without the blunt quality, because the SRD's blunt list exists to separate crushing weapons from edged ones. A gear item's combat facet, a monster's natural attack, and an unarmed strike don't count.
- The kill works only in melee, and the immunity gate still applies first, so a sword that the black pudding's fire-only gate stops kills nothing.

A dragon that's dozing "may be attacked for one round with a +2 bonus". That's a situational modifier the caller supplies, not a condition. Locked by `test_combat.py::TestDamagePipeline::test_sleeping_defender_dies_to_a_blade` and its neighbors.

### Falling damage floors per full 10 feet

The engine rolls 1d6 for each full 10 feet fallen, and nothing at all for a fall of less than 10 feet. Locked by `test_combat.py::TestHealingAndFalling`.

### Reload is enforced from caller context

Under the `weapon_reload` flag, a weapon with the reload quality can't fire in two rounds running. The attack validator refuses the attack when the context the caller supplies shows that the weapon fired last round.

- In a session, the session tracks which members fired last round and supplies that context.
- A game that calls the kernel directly supplies the context itself, and the kernel enforces the rule only as far as that context is accurate.

Locked by `test_combat.py::TestValidateAttack`.

### Two-handed weapons and shields conflict at equip time

`validate_equip` refuses a two-handed weapon and a shield together, with `items.equip.two_handed_with_shield`, whichever of the two the character equips second. osrlib refuses the conflict when the character equips, rather than ignoring the shield when an attack resolves. Locked by `test_items.py::TestTwoHandedShieldConflict`.

### Monster spawn HP is minimum 1, ½ HD is 1d4, fixed forms are exact

A spawned monster's hit points are its HD count in d8s, or 1d4 for ½ HD, plus its signed modifier, with a minimum of 1. The engine rolls nothing for a `1hp` monster or for the hydra's forms with 8 hit points per HD. Locked by `test_monster_data.py::TestSpawnHitPoints`.

### Compiled monster data conventions

The SRD compiler turns the SRD's monster pages into monster templates, with these conventions:

- An AC of `No hit roll required` means attacks hit automatically.
- `Varies` morale compiles to no morale score.
- A page that packs several variants into one stat block expands to a separate entry for each, under numbered ids like `vampire_7`, because each frozen template has to be spawnable. An ability bullet that packs one item per variant, such as the elemental's `Lesser / Intermediate / Greater` size, gives each entry its own item. The compiler splits only the bullets it lists by page, variant, and label, and the build fails when a listed bullet doesn't split or when another bullet on a packed page would.
- The entries one packed stat block expands to are the forms of one creature, and they share a `family_id`, like `vampire` for `vampire_7` to `vampire_9`. Every other entry is a family of one, and its family id is its id.
- An entry's `display_name` is its printed name rewritten for a sentence. A trailing parenthesis goes (`Veteran (2)`, `Dwarf (Monster)`), the word after a comma moves to the front (`Centipede, Giant` becomes "giant centipede"), a leading `Normal` goes (`Normal Wolf`), and every word is lowercase but the proper noun "Neanderthal". The plural takes the regular English ending, except for the irregular plurals the compiler lists, like "wolves", "cyclopes", and "giant squid".
- The `undead` tag comes automatically from the standard bullet the SRD prints on undead pages. The shadow is excluded, because its page says "incorporeal (but not undead)".
- The `person` tag comes from the `General.md` §Persons list, the SRD's default for a rule otherwise left to the referee's judgment.
- The `enchanted` tag is curated by hand in the overrides, with a reason for each entry.
- The `intelligent` field is curated by hand in the overrides, with a reason for each entry that quotes the monster's page, because no stat block has an intelligence row. It's `True` where the page calls the monster intelligent, highly intelligent, or very intelligent, `False` where it calls the monster unintelligent or mindless, and `None` everywhere else.
- The `large` field is curated by hand in the overrides, with a reason for each entry that quotes the monster's page, because no stat block has a size row and the SRD gives no size statistic, so each entry is osrlib's reading. The Halfling page states the rule it serves: "halflings gain a +2 bonus to Armour Class when attacked by large opponents (greater than human-sized)". It's `True` where the monster's page does one of three things. First, it gives the creature a size word (large, huge, massive, gigantic, gargantuan, or the tyrannosaurus's "Great (over 20’ tall)"), such as the dragons' "gigantic, carnivorous, winged reptiles", the devil swine's "huge swine", and the name "Large Herd Animal". Second, it states a height, length, or wingspan greater than 6', such as the ogre's "8–10’ tall" and the giant rattler's "10’ long". The 6' line is osrlib's reading of "human-sized", because the SRD gives no human height. Third, it gives the creature Trample, whose text is "+4 to-hit human-sized or smaller creatures". That's the Halfling page's measure, so a creature that tramples human-sized creatures is larger than they are, and the mastodon, the stegosaurus, and both rhinoceroses count by it. A herd's Stampede, on the Horse and Herd Animal pages, doesn't count, because it's a herd of 20 or more that tramples, not one animal. "Giant" alone doesn't count, because the SRD uses it for a creature bigger than its ordinary kind, like the "3’ long" giant ferret. So the giant octopus and the giant squid, whose pages say only "Giant", stay `False`. The lesser efreeti's "giant men" counts, because its ordinary kind is human, so men of giant size are larger than human-sized. A page that describes a creature only by what it resembles gives no bonus, such as the hellhound's "the size of a small pony" and the bronze golem's "resemble fire giants", and neither does a page that gives no size, such as the horse's, the hippogriff's, or the wyvern's. A battle sets [`AttackContext.attacker_large`][osrlib.core.combat.AttackContext.attacker_large] from the attacking monster's template for each of its attacks. An NPC adventurer is a character, and characters are human-sized or smaller, so its attacks are never large. Locked by `test_halfling_large_attackers.py`.
- The `player_intro` field is written by hand in the overrides, with a reason for each entry that quotes the SRD's description. The wording is osrlib's, not the SRD's. It's what the players are shown when they meet the creature, in place of the SRD's description. Every template with the `person` category has one, because the SRD describes those creatures by class, by level, or by how they live, such as the bandit's "NPC thieves who live by robbery." A few other templates have one because their SRD description reads as rules text, such as the shadow's "incorporeal (but not undead)". Every other template shows the players the SRD's description. Locked by `test_player_intro.py`.
- The XP values printed in a stat block are authoritative.
- A compound alignment compiles to a model of the options.
- A leader's or chieftain's XP compiles to structured notes, and the leader's stats stay as prose.

Locked by `test_monster_data.py`, and the names and families by `test_monster_names.py`.

Every attack routine has a `use` label, which the default policy reads (see [The default action policy and morale](#the-default-action-policy-and-morale)):

- The first routine is `primary`.
- A later routine whose attacks are a breath, a gaze, or a spell is `special`. The compiler labels it by the attacks' names.
- Every other later routine is labelled by hand from the monster's text. It's `alternative` where the SRD's "or" offers a free choice each round, and `situational` where the text ties the routine to a range, a chance, water, a ship, a form, or a loadout.

The compiler applies the labels after the overrides, so routines that an override splits, like the bone golem's, get labels too. When a later routine has no label, the compiler fails the build and reports the monster. The stat blocks printed on spell pages get labels the same way. Locked by `test_attack_routines.py::TestTheCatalog` and `TestTheCompilerRefusesAnUnlabelledRoutine`.

### The event discriminator is `event_type`, with outcome-bearing codes

Every kernel event class has an `event_type` field, typed as a `Literal` with one value, and the `KernelEvent` union tells events apart by it. The value is snake_case, it stays the same across schema versions, and new values are only ever added.

- The message `code` can name the outcome, from a closed set for each class, like `combat.attack.hit` and `combat.attack.missed`. So formatters choose their text by code, while consumers tell events apart by `event_type` and skip values they don't know.
- The default English formatter handles every code: an unknown code formats as the code string itself.

Locked by `test_events_kernel.py`.

### The combat kernel streams

The combat kernel uses three streams:

- `"combat"` for battle resolution: attacks, damage, saves, morale, and initiative.
- `"effects"` for randomness inside effects: durations, onsets, revival delays, and natural-healing rolls.
- `"monster_spawn"` for spawned hit points.

They're separate so that a change to the combat rules never shifts spawned hit points or effect draws. Locked by the Phase 2 milestone goldens.

### Spell ids are page-derived slugs, dual pages take `_c`/`_mu`, reversed forms are entry data

A spell's id is its primary name as a slug, without the reversed form in parentheses, like `cure_light_wounds`.

- Some spells are printed as separate `(C)` and `(MU)` pages. Each pair compiles as two entries, with `_c`/`_mu` suffixes, because the two differ mechanically: *hold person* is a 2nd-level cleric spell at 9 turns and 180', but a 3rd-level magic-user spell at 1 turn per level and 120'.
- A reversible spell's reverse is a `ReversedForm` on its entry, never a separate catalog entry.
- The range line belongs to the normal form. A reverse whose text states a distance of its own has it as its `ReversedForm.range_spec`: *cause fear* "Causes a target within 120’ to flee", so it reaches 120' while *remove fear* reaches "The caster or a creature touched". Every other reverse reaches as far as its normal form.
- The *invisible stalker* page's `(MU)` marker distinguishes the monster page, not a pair of spells, so its id stays plain.

Locked by `test_spell_data.py::TestCensus` and `test_reversed_range.py`.

### `Spells.md` is the single magic-rules source, and spell pages are identified by the level line

The compiler reads the rules of magic from `Spells.md` alone. `Rules_of_Magic.md` has identical content, and the compiler never reads it.

The compiler identifies a spell page by its italic level line, like `*3rd Level [Magic-User Spell](...)*`. It never uses the `**Duration:**` or `**Range:**` labels, because those also appear on potion, hazard, and water-vessel pages. Locked by the compiler census (106 pages, 34 + 72 list entries).

### Memorization is a full-replacement preparation with the timing gates deferred

`memorize_spells` replaces a caster's whole list of memorized spells in one call, as the daily preparation.

- The SRD's limits on when a caster can prepare, once a day, after uninterrupted sleep, and taking an hour, are exploration procedure. The session (`osrlib.crawl`) enforces them. A game that calls `memorize_spells` directly can call it at any time.
- A caster may memorize the same spell more than once, per RAW.

Locked by `test_memorization.py::TestMemorizeSpells`.

### Arcane casters fix normal/reversed at memorization; divine casters choose at cast

An arcane caster chooses a spell's normal or reversed form when memorizing it, and a divine caster chooses when casting. Per `Spells.md`, the arcane form "must be selected when the spell is memorized", while divine casters reverse "when it is cast".

- So a divine caster's memorized copies never have a reversed flag, and setting one is refused with `magic.memorize.divine_reverses_at_cast`.
- A divine caster's reversed cast uses any memorized copy of the spell.

Locked by `test_memorization.py` and `test_casting.py::TestCastingPipeline`.

### A scroll's reader chooses the spell's form when reading

The SRD's spell scroll entry says "Reading the script aloud conjures the effect of a specific spell", and nothing about reversing a scroll's spell. osrlib's reading is that the reader chooses the normal or reversed form when reading the scroll, from an arcane scroll or a divine one, as a divine caster chooses "when it is cast". The scroll holds the spell, not a memorized copy, so the arcane rule that the form "must be selected when the spell is memorized" has nothing to apply to.

- `UseItem.reversed` and a battle's `use_item` declaration with `reversed` read the scroll's spell reversed. The targeting, the read's check at the scroll's caster level, and the cast all use the reversed form, so a reversed *remove fear* is judged at *cause fear*'s own 120'. A read that names no mode takes the first mode of the form it reads.
- A reversed read of a spell with no reverse gets the code a memorized cast of that spell gets for the same mistake: `magic.cast.not_reversible` outside a battle.
- A reversed read of a scroll the party hasn't identified is answered as any other read of it is: it's accepted and takes the read's round whatever spell the scroll holds, and a spell with no reverse reports `items.scroll.misread` when the read is judged.
- The session ignores `reversed` for any item other than a spell scroll.

Locked by `test_reversed_scroll_reads.py`.

### Casting consumes the first matching memorized copy, and touch attacks consume it hit or miss

Casting uses up the first matching memorized copy, the one with the lowest index. A disruption removes a copy the same way ("as if it had been cast").

*Cause wounds* is cast by touch:

- In combat, the touch needs a melee attack roll ("In combat, a melee attack roll is required"). osrlib reads the inverse too: outside combat, the touch needs no roll.
- The copy is spent whether or not the touch lands, because RAW has no rule for holding the charge.
- The touch attack on a retreating target gets the Retreat rule's +2 and ignores the shield, as every attack on a retreating combatant does. You state it with [`CastContext.target_retreating`][osrlib.core.spells.CastContext.target_retreating]. In a battle, the session sets it on a member's cast or scroll at a monster in a group that runs, and on an NPC adventurer's cast at a member who declared a retreat.

Locked by `test_casting.py::TestCuresAndRestoration`, and the touch attack on a retreating target by `test_retreating_defender.py::TestAGroupThatRunsIsARetreatingDefender`.

### The holy symbol is not a mechanical gate on casting or turning

A cleric doesn't need a holy symbol to turn undead or cast spells. `Cleric.md` states "A cleric must carry a holy symbol" as a class edict, beside faithfulness to a deity, not as a condition of any procedure. The holy symbol is in the gear data, so a game that wants the stricter reading can check the cleric's inventory itself. Locked by `test_turning.py::TestValidation::test_holy_symbol_is_not_a_gate`.

### Starting books are filled to capacity, book capacity is per level, and books never auto-shrink

A caster's spell book holds, at each spell level, as many spells as the caster can memorize at that level.

- An arcane caster starts play with a full book: one first-level spell at level 1.
- A cleric starts with no spells, because the cleric's level-1 row has no slots.
- `add_spell_to_book` limits the book, for each spell level, to the current number of slots at that level. That's how osrlib reads RAW's "exactly the number of spells that the character is capable of memorizing".
- The book is a physical object and never shrinks on its own. A drained character may have more spells in their book than the limit, and can't add more.
- Drain makes a caster forget the memorized copies that no longer fit, newest first at each level. RAW is silent, and newest first is deterministic without new state.

Locked by `test_memorization.py`.

### Category and immunity gates resolve as no-effect, never as rejections

A spell cast at a target that its category or an immunity excludes has no effect, and the cast isn't refused.

- The reason is the same as for holy water: a refusal is free and would reveal hidden state. Casting *charm person* at a disguised doppelgänger, or *sleep* at a wight, mustn't be a way to detect them at no cost.
- Casting at an ineligible target uses up the copy and reports `magic.cast.no_effect`.
- Immune and excluded creatures use none of an HD budget, because the exclusion happens during resolution, not as a validator refusal.

Locked by `test_casting.py::TestCastingPipeline::test_no_effect_still_consumes_the_copy` and `TestSleep`.

### A disguise changes what the players are shown, not the rules

A template that sets `MonsterTemplate.appears_as` is a creature disguised as the template it names, such as a doppelgänger seen as a goblin or a wight among bandits. The SRD's Doppelgänger page gives the creature "Shape stealing: Can adopt the form of any human-like creature (7’ tall or less) observed" and "Reversion: If killed, reverts to its original form." osrlib reads a disguise this way:

- While the disguise holds, the players are shown the creature as the template it appears as, and none of its own identity: its group's label, the group's `family_id` and `categories` in the player view, and the `family_id` of the events that report the group (#302, #580). No refusal or candidate judgement reads a creature's categories, because a category gate resolves as no effect (see [Category and immunity gates resolve as no-effect, never as rejections](#category-and-immunity-gates-resolve-as-no-effect-never-as-rejections)), so none of them tells a disguised creature from the one it appears as. One function, `encounter._shown_template`, decides what the players are shown of a creature, and the view, the group labels, and the events all read it.
- The rules act on the creature's own template: its Hit Dice, its armour class, its attacks, its saving throws, and its own categories, which spells, turning, and wards read. So the cleric is offered a turning against the "bandits" as against any bandits, and the turning reaches the wight. A *charm person* cast at the doppelgänger has no effect, as the page's "Spell immunity: Unaffected by sleep and charm spells" says.
- A disguise doesn't hide what the players see happen once they act, and they can come to see through it from that, as they can at a table. That includes the result of a spell or a turning tried on the creature, the names of its attacks and their damage, how far it moves, and the numbers on its attack rolls and saving throws (#528). The players' copy of an attack or a saving throw states the roll, the modifier, the total, the number needed, and the armour class for every creature, a disguised one included, as the SRD's attack and saving throw procedures work them out in the open. A disguise doesn't hide how the creature behaves either, and that can show before the party acts. A zombie disguised as a goblin still attacks on sight, as the Zombie page's "Guardians: Always attack on sight." says, so its encounter opens with the stance `attacks` where real goblins would roll a reaction. This is osrlib's choice: a disguise hides what the creature is, and its statistics and its behaviour are learned in play.
- The disguise ends when the creature dies, by the page's reversion rule, and death is the only end the session applies. A `MonsterRevealedEvent` follows the event that reports the death, and from then on the creature shows its own family and categories, so a group with a dead doppelgänger and a living one shows no family. The creature's `disguise_ended` records the end in a save.
- An adventure whose template names no template of the catalog, its own id, or a template that is disguised itself is refused when it loads. A template that sets only `display_name` and `family_id` to another creature's, the way 2.18.0 wrote a disguise, still loads and shows its own categories.

Locked by `test_disguise.py`.

### The players read a creature's description only where it's safe to show

The SRD gives each monster one description and doesn't say who reads it. osrlib shows the players a description of each group they meet, in the player view and in the events that report the meeting, and reads the SRD's silence this way:

- The `intro` of a template that an adventure bundles is for the referee, and the players are never shown it (#819). They're shown the template's `player_intro`, or nothing when the author wrote none.
- A built-in template shows its `player_intro`, or its `intro` when it has none (see [Compiled monster data conventions](#compiled-monster-data-conventions)).
- A group has no description when its label isn't one of the names of the creature the text describes, because the text would undo the label (#817). That covers a group that code opens under a label of its own, and a bundled copy of a built-in template that has another name and still has the built-in `player_intro`.
- A group of several families has no description, whatever its label and its creatures' order, because the text would describe only some of them. A wandering table row that lists several kinds of creature makes such a group. Each creature counts as the family it was labelled by, so the death of a disguised creature doesn't take the description from the rest of its group.
- A disguised creature shows the description of the template it appears as, until it dies.

Locked by `test_player_intro.py`.

### Sleep's mode arithmetic

*Sleep* has two modes. Neither allows a saving throw, and neither affects undead.

Mode 1 affects "A single creature with 4+1 Hit Dice". osrlib reads that as a monster whose HD count is exactly 4 and whose fixed modifier is positive, like 4+1 or 4+3.

Mode 2 affects "A total of 2d8 Hit Dice of creatures of 4 HD or lower each". Mode 2 excludes mode 1's creatures. Mode 2:

- Costs each creature its HD count, with fixed bonuses dropped, as the spell page says: "a 3+2 HD monster would be treated as having 3 HD". A creature with less than 1 HD counts as 1.
- Spends the budget weakest first through the HD-budget targeting mode, with ties in stable order.

A creature of 5 HD or more is beyond both modes.

Both modes judge a drained monster by the Hit Dice it has left, plus its template's modifier. An ogre drained from 4+1 to 3+1 is no longer a mode 1 creature, and mode 2 takes it for 3 HD. A 5 HD grizzly drained to 4 HD becomes eligible for mode 2. Locked by `test_casting.py::TestSleep` and `test_drain_and_regen.py::TestSleepOnDrainedMonsters`.

### Magic missile is 1 + 2×⌊(level−1)/5⌋ missiles, resolved instantly

*Magic missile* fires 1 + 2 × ⌊(level − 1) / 5⌋ missiles: one up to 5th level, three at 6th to 10th, and five at 11th to 15th. osrlib derives the count from "three missiles at 6th–10th level, five missiles at 11th–15th level".

- Each missile takes one target that the caller supplies, and missiles at the same target stack.
- Each missile hits with no attack roll and no save.
- The spell resolves when it's cast, so the printed 1-turn duration does nothing in the engine.

Locked by `test_casting.py::TestMagicMissile`.

### Lightning bolt kills destroy equipment; disintegrate kills permanently and destroys carried gear

A creature that *lightning bolt* kills dies a destructive death, so what it carries is destroyed too. *Disintegrate* destroys "the material form ... instantly and permanently", which osrlib reads as permanent death that also destroys carried equipment, because the material form includes what the creature carries. Locked by `test_casting.py::TestFireBallAndLightningBolt` and `TestSaveOrDie`.

### Spell damage presents the `magic` key

Spell damage counts as magic at a weapon gate: it passes any gate whose keys include `magic`. So a wight's silver-or-magic gate lets *magic missile* through, and a gargoyle's magic-only gate lets *fire ball* through. Without the key, those gates would block spell damage. Locked by the Phase 3 spell-battle golden (three missiles damaging the wight).

### The hold/charm person gate admits any character and only `person`-category monsters

*Hold person* and *charm person* affect any character, and only monsters in the `person` category.

- Undead are never affected. Excluding them resolves as no effect.
- *Hold monster* and *charm monster* affect anything but undead.
- *Charm monster* has two modes: one creature of more than 3 HD, or 3d6 creatures of 3 HD or less.

Locked by `test_casting.py::TestHoldAndCharm`.

### A charmed enemy stops fighting

The OSE SRD's *charm person* says “The subject regards the caster as a close friend and will come to the caster’s defence.” In an abstract or tactical battle, osrlib takes a monster or NPC adventurer under *charm person* or *charm monster* out of the fight. It stops attacking the party, even under a custom policy, and fights again if the charm ends. The referee decides what orders it obeys. It doesn't join the party, and a charm on a party member leaves the player in control.

When only charmed enemies remain, the party wins. A charm alone earns no XP and drops no loot. As with other surviving monsters, the encounter's end clears their effects. Survivors of a keyed group stay in their area, hostile after a fight.

### Charm re-saves are monthly/weekly/daily by INT, with month = 30 days

A charmed creature saves again at an interval that its INT sets:

- INT 3-8: monthly.
- INT 9-12: weekly.
- INT 13-18: daily.

A month is 30 days and a week is 7. Monsters have no INT score, so they use the middle, weekly band, and an override can correct that for a monster. The engine rolls the re-save on the `effects` stream when the effect ticks, and a passed save ends the charm. Locked by `test_casting.py::TestHoldAndCharm`.

### The cumulative-effects rule: largest bonus plus largest penalty per statistic

When several spells change the same statistic, only the largest bonus and the largest penalty apply. `Spells.md` says "Multiple spells affecting the same game statistic do not combine.", and osrlib applies that whenever the engine reads the statistic. So a *bless* and a *blight* offset each other, and two *blesses* don't stack.

- Spell modifiers combine freely with modifiers from other sources, as RAW's exception for magic items allows.
- A spell's morale modifier goes through `check_morale`'s existing modifier argument, inside the morale rule's ±2 clamp and its exemptions for morale scores of 2 and 12. That keeps one rule for adjustments instead of a second channel.

Locked by `test_casting.py::TestBuffsAndWards` and `test_spell_properties.py`.

### Shield's AC values apply as better-of

*Shield* never makes a target's AC worse. The target's AC is the better of its current AC and the value the spell gives, "AC 2 [17] against missiles, AC 4 [15] against other attacks", so a target in plate armour keeps its plate AC. Locked by `test_casting.py::TestBuffsAndWards`.

### Striking applies to weapon attacks of any kind, never unarmed, and attaches to the wielder

*Striking* works on any weapon attack, missile weapons included, and never on an unarmed strike, because RAW names no weapon type.

- The enchantment attaches to the *wielder*, because item instances have no ids. If the wielder hands the weapon away while the spell lasts, the enchantment stays with the wielder.
- While the enchantment lasts, the wielder counts as magical at weapon gates.

Locked by `test_casting.py::TestBuffsAndWards`.

### Protection from evil: the melee ban is data, and monster alignment resolves at spawn

*Protection from evil* has two parts:

- Enchanted, constructed, and summoned creatures can't start a melee with the ward's bearer. That ban is structured params that the session reads in battle, because the kernel can't see who starts a melee.
- The ward's ±1 applies against creatures of another alignment.

The ±1 needs each monster's alignment to be settled, even when its template, `MonsterTemplate.alignment`, allows more than one. So `MonsterInstance.alignment` is resolved when the monster spawns: the caller's choice, else the template's `usual`, else its only option. An unresolved alignment counts as different, so the ±1 applies against it too. Locked by `test_casting.py::TestBuffsAndWards`.

### Small nonmagical missiles are character weapon missiles and thrown splash items

The heading describes what *protection from normal missiles* stops: a character's missile weapons and thrown splash items, and a monster's attack only when the caller says it's a small missile. osrlib draws that boundary from the spell page's examples ("no protection is granted against hurled boulders or enchanted missiles"):

- A missile weapon use or a thrown splash item sets the `DamageSource.missile` flag.
- The engine never sets the flag on a monster's attack by itself. The caller sets `AttackContext.monster_missile` when the attack is a small missile in the story, like a hobgoblin's arrow.

Locked by `test_casting.py::TestBuffsAndWards::test_protection_from_normal_missiles_boundary`.

### All spell-attached effects are dispellable, monster effects are not, and survival is 5% per level of deficit

*Dispel magic* can end any effect that a spell attached, but no effect that a monster caused, and magic items are exempt.

- RAW says *dispel magic* "ends spell effects" without qualification. `permanent=True` means the effect has no duration that expires, not that it can't be dispelled, so *continual light* and *flesh to stone* can be dispelled.
- `cast_spell` records the caster's level on each effect it attaches. When that level is higher than the dispelling caster's, the effect survives on a d100 roll at or under 5% for each level of difference. The engine rolls for each effect.
- Effects that monsters cause, like poison, rot, and regeneration, can't be dispelled, by design.

Locked by `test_casting.py::TestSilenceWebDispelFeeblemind`.

### Raise dead: 0 days at level 7, a 14-elapsed-day weakness, and permanent undead destruction

*Raise dead* works within 4 days per caster level above 7th, which is 0 days at level 7, as RAW says. Only characters can be raised: all four races in the Classic rules are human or demihuman, and monsters aren't.

The revived character:

- Has 1 hp, and a weakness effect that lasts 14 days of elapsed time. That simplifies "two full weeks of bed rest", because tracking rest belongs to the session. A game that wants strict bed rest can extend or release the effect through the ledger.
- Can't attack, cast, turn undead, or use another class ability while the weakness lasts, because RAW says the subject "cannot attack, cast spells, or use other class abilities". A weakened thief is refused a lock pick, a treasure trap inspection or removal, and a hide in shadows with `session.command.member_weakened`, and the view's rejection maps for those actions and `EncounterView.can_hide` say so. A back-stab is an attack, so it's refused already. A weakened member can still listen at a door or search, because anyone can, but at the chance any class has: 1-in-6, and no chance of noticing construction. In B/X the demihumans are classes, and their better chances are on their class pages in the same form as the thief's skills, such as the halfling page's "Halflings have a 2-in-6 chance of hearing noises" under listening at doors, used by choice in a listen or a search, so the thief's hear noise, the dwarf's, the elf's, and the halfling's listening, the elf's secret doors, and the dwarf's room traps and construction tricks all fall back. Infravision is passive and stays. Move silently is rolled only for a hiding thief's back-stab, so it never comes up. Climbing sheer surfaces isn't resolved by the engine. Locked by `test_weakened_class_abilities.py`.
- Can't carry heavy items. The SRD doesn't say which items are heavy, but it measures what a character carries as a load, and its encumbrance rules stop a character past a limit: "The maximum load any character can carry is 1,600 coins of weight. Characters carrying more than this cannot move." osrlib's reading of "heavy" is a lower limit on that load, enforced the same way. Under basic encumbrance, the movement rate depends on "whether they are carrying a significant amount of treasure (as judged by the referee)", so a weakened member whose `carrying_treasure` is set is over the limit. Under detailed encumbrance, a load in the table's heaviest band, "Up to 1,600 coins", is over it, so the limit is 800 coins, the top of the band before it, raised by worn gauntlets of ogre power as every band is. With encumbrance off, nothing applies. A weakened member over the limit can't move, as a member past the maximum load can't: `MoveParty`, `UseStairs`, and an `Evade` are refused for the party with the reason `overloaded`, and the member's rates in the player view are 0. Under detailed encumbrance, the view's `EncumbranceView.max_load_coins` and `treasure_room_coins` give the lower limit, and `movement_bands` stops at it. The haul spreader treats the lower limit as the member's maximum load. No give, take, purchase, or pickup is refused for it. Under detailed encumbrance, the party lifts the stop by dropping the load or handing it to another member. Under basic encumbrance, the stop lasts until the referee clears `carrying_treasure` with `SetCarryingTreasure`, because the flag is the referee's judgment and no other command changes it, a treasure drop on `Evade` included. The limit applies to the `weakened` condition whatever set it, and to an effect with the `cannot_carry_heavy` param, which the spell's weakness has. Locked by `test_weakened_heavy_load.py`.
- Moves at half rate. The `weakened` condition halves the member's rate whatever set it, the spell or a referee's `SetMemberCondition`, and so does an effect's `movement_multiplier_pct` param, which the spell's weakness has at 50. The param is a whole number from 1 to 100, checked when a save or a bundled spell loads, because it only ever slows its bearer, and no effect stops a bearer moving. Every rate the session moves a member by reads it: the member's movement rate in the player view and its encumbrance bands, the party's exploration rate, the party's running rate in an evasion or a chase, and the member's encounter rate in a battle. The party moves at its slowest living member's rate, so a weakened member slows the whole party, as the rule for the slowest member already says. Every rate takes its steps in one order: the load sets the rate, the weakness halves it, the deprivation penalty halves it again under `deprivation_penalties`, and *haste* doubles it last, for a member alone or, for the party, only when every living member is hasted. Each step rounds down. Locked by `test_raise_dead_weakness_rate.py`.
- Can't be healed by *any* source, because RAW says the subject "has 1 hit point" until the recovery completes, and no magical healing shortens it. The hit point returns to normal recovery when the weakness ends.

Used against undead, the spell destroys a creature that fails its save, permanently, like turning's `D`. Locked by `test_casting.py::TestCuresAndRestoration::test_raise_dead_level_seven_allows_zero_days`.

### Neutralize poison's revival window is caller-attested, and only characters revive

*Neutralize poison* revives a character who died of poison within ten rounds, when the caller states that's how and when the character died. The page says "A **character** who has died from poisoning can be revived, if *neutralize poison* is cast within ten rounds". The kernel has no record of the cause of death, so passing `CastContext.rounds_since_death` *is* the caller's statement that the target died of poison that many rounds ago. Leave it out for any other death.

- Only a `Character` can be revived, because the page's usage is titled "Characters".
- Revival brings the character back at 1 hp, which is osrlib's choice, since RAW names no hit point total.

In a session, the session supplies the value from its death record (see [The session's context](#the-sessions-context)). Locked by `test_casting.py::TestCuresAndRestoration`.

### Cure light wounds removes paralysis from any source

*Cure light wounds* in its `cure_paralysis` mode ends paralysis whatever caused it, as the spell page says: "Curing paralysis: Paralysing effects are negated." The mode releases each effect in the ledger that paralyses the target. Then it removes any `paralysed` condition the target still has, like one a game granted with `grant_condition` with no effect behind it. It removes no other condition.

*Cure disease* and *neutralize poison* work the same way for their own conditions, because their pages name no source either: "Cure a subject of any disease: Including those of magical origin" and "Neutralize the effects of poison on a character". Each releases the ledger effects that put its condition on the target, then removes any `diseased` or `poisoned` condition the target still has ([#257](https://github.com/mmacy/osrlib-python/issues/257)). The other cures, like *remove fear* and *stone to flesh*, lift a condition only by releasing the ledger effect that granted it ([#166](https://github.com/mmacy/osrlib-python/issues/166)). Locked by `test_rules_calls.py::TestCureLightWoundsLiftsParalysis`.

### Silence automates both forms: moving on a failed save, stationary on a passed one

osrlib runs *silence 15' radius* for both outcomes of the target's save:

- On a failed save, the target gains `silenced`, which the casting validator checks, and the silence moves with the creature.
- On a passed save, the spell’s effect “remains stationary”. In a dungeon, the silence covers the party's cell or, on a grid drawn from the dungeon, the cell of the creature that saved. On a hex, the party can't cast at the encounter site until the spell expires or the encounter ends. The session checks for stationary silence for NPC adventurers only on the hex battle's grid ([#1066](https://github.com/mmacy/osrlib-python/issues/1066)). The rest of the hex stays unaffected.
- The session leaves the stationary area however the spell is cast: from memory or from a scroll, in a battle or outside one, and by an NPC adventurer at a member who saves.
- The area takes its radius from the spell's `radius_feet` param.
- The session knows the spell by its data, not by its id. Its mode's effect gives the `silenced` condition, with `silence` as the `effect_kind` param. So a copy of the spell that an adventure bundles under another id leaves the same area.

Locked by `test_casting.py::TestSilenceWebDispelFeeblemind`, `test_exploration.py::TestStationarySilence`, `test_battle.py::TestSilencedCellInBattle`, `test_cast_outcomes.py`, and `test_travel.py::TestEncountersOnTheRoad::test_a_stationary_silence_stays_at_the_encounter_site`.

### Web escape tiers depend on STR, with the augmented and giant tiers caller-asserted

How long a creature takes to escape a *web* depends on its STR:

- Normal strength escapes in 2d4 turns, rolled on the effects stream when the effect attaches.
- STR raised by magic above 18 escapes in 4 rounds, and giant strength in 2 rounds. Until effects that grant those exist, the caller states them through `CastContext.strength_tiers`.

The blocking cube is a location effect (see [Light, darkness, and location-bound effects](#light-darkness-and-location-bound-effects)). The web's flammability stays manual, for the referee. Locked by `test_casting.py::TestSilenceWebDispelFeeblemind`.

### Feeblemind targets only `arcane_magic` casters

*Feeblemind* affects only a target with the `arcane_magic` class tag. The spell page's target is "an arcane spell caster (e.g. a magic-user or elf)", and any other target resolves as no effect. Locked by `test_casting.py::TestSilenceWebDispelFeeblemind`.

### The turning column is the HD count, `2*` only at count 2, counts above 9 unturnable

A cleric turns undead by rolling against the turning table in the cleric's class description. The table's rows are the cleric's level, and its columns are the monster's Hit Dice. A monster's column is its `hit_dice.count` as a string, with three exceptions:

- A count of 2 with a special ability (asterisked HD) maps to `2*`, as the table's footnote says.
- Counts 7 to 9 share the `7-9` column.
- Counts above 9 have no column, so turning fails.

Modifiers never shift columns, so the mummy's 5+1 turns on column 5. The asterisk changes the column only at a count of 2. A wight's HD is `3*`, and it turns on column 3, like any 3 HD monster.

osrlib applies the printed table as it is. The table's footnote lets the referee expand it for more powerful undead, and osrlib leaves that to the game's content.

The column belongs to the kind of monster, because the SRD compares the roll "against the HD of the type of undead monsters targeted". So a drained monster turns on its template's column, and a wight drained to 2 HD still turns on column 3. Locked by `test_turning.py::TestColumnMapping`, the verbatim table fidelity test, and `test_drain_and_area.py::TestTheTurningColumnStaysWithTheType`.

### The turning pool spends lowest-first, stops at the first unaffordable monster, and always affects one

A turning takes two kinds of 2d6 roll:

1. The turn roll. The engine rolls 2d6 for each candidate *type* of monster and compares it with that type's table entry on the turning table. A number in the entry succeeds when the roll meets it. `T` always succeeds, and `D` succeeds and destroys the monsters.
2. The pool roll. On any success, the engine rolls 2d6 once, for the total Hit Dice the turning affects.

The pool spends its Hit Dice like this:

- It affects eligible monsters lowest HD first, with ties in candidate order.
- Each monster costs its HD count, with a minimum of 1 and fixed bonuses dropped, as *sleep* counts them.
- The pool stops at the first monster it can't afford, because RAW says excess Hit Dice "are wasted", not reallocated.
- A success always affects at least one undead. osrlib picks the cheapest eligible monster.

A monster whose table entry is `D` is destroyed permanently. Every other affected monster gains the `turned` condition, which has no set duration and can't be dispelled, and the encounter releases it when it ends. A turned monster attacks no one and runs from the battle if it can (see [The default action policy and morale](#the-default-action-policy-and-morale)). Only monsters in the `undead` category are candidates, and any other monster is unaffected.

In a session, a turning's candidates are the living monsters of the encounter's groups that haven't fled. The candidate order is the encounter's group order, then each group's monster order, both in battle and before it. A monster killed earlier in the round or the encounter doesn't make its type a candidate, and nor does one whose group left the battle. The reason is the SRD's "At least one undead monster will always be affected on a successful turning". That can't hold for a type with no monster left to affect. Locked by `test_turning.py`, `test_spell_properties.py`, and `test_turning_and_staff.py`.

### The `magic` RNG stream, and the attach-time/tick-time split

Every draw inside spell resolution comes from the `"magic"` stream: targeting dice, damage dice, touch-attack rolls, forced saves when the spell is cast, dispel survival rolls, and both turning rolls. So a change to the combat rules never shifts spell results, and a change to spells never shifts combat.

Draws inside an effect stay on the `"effects"` stream, as [The combat kernel streams](#the-combat-kernel-streams) describes. Those are durations rolled when the effect attaches, *web* escape dice, and saves made when the effect ticks, like the charm re-save. That's why `cast_spell` takes both streams.

A dice duration's per-level bonus is added to the dice's modifier when the spell is cast, so *fly*'s `1d6` turns +1 per level attaches as `1d6+5` at level 5. The modifier is held at 999,999, up or down, the largest a dice expression can write, so a spell whose bonus would pass it lasts its dice plus 999,999 of its unit, and the cast goes ahead.

Spell resolution has no `Ruleset` flags: every choice is rules-as-written or an interpretation, never a variant the referee picks. Locked by the Phase 3 milestone goldens.

### Encounter tables: hand-mapped ids, table counts override, variant pools

The compiler uses these rules for the SRD's dungeon encounter tables.

- Each table entry's monster name is mapped by hand to a compiled monster id, and the compiler checks the mapping, because the printed links don't resolve.
- The count dice printed in the table override the monster description's number appearing, as the SRD's note says.
- An entry that packs variants, like `Veteran`, `Vampire`, or `Hellhound`, compiles with every variant's id. Each spawned monster picks one with equal chance, on the wandering stream.
- The two hydra entries have `variant_dice`, so the engine rolls the printed HD dice once, on the wandering stream, and picks the template from the result.
- Rows for NPC adventurers compile as structured `npc_party` entries, and the session fields a generated party for them (see [NPC parties in play](#npc-parties-in-play-encounter-sides-like-any-other)).
- The "Basic Adventures" typo and the singular "Expert Adventurer" labels are normalized in `overrides/encounter_tables.json`, with a note of where each correction comes from.

Locked by `test_encounter_data.py` and `test_exploration.py::TestWandering`.

### Yards in a wilderness encounter

Wilderness Adventuring sets the scale for both sides.

> **Ranges and movement rates:** Are measured in yards, instead of feet. This means that ranges and movement rates are tripled.

osrlib measures combat distances in feet. While a battle on a wilderness hex is abstract, [`BattleState.range_scale`][osrlib.crawl.battle.BattleState.range_scale] is 3. The game triples movement rates, missile range limits and spell ranges, including extra range per caster level. A member who moves 40 feet per round in a dungeon moves 120 feet per round in this phase. A routed group gets away once it's more than 360 feet from every living party member. The scale drops to 1 when [the battle moves to the grid](#close-combat-on-a-hex-uses-dungeon-distances). A dungeon level uses 1 even under an open sky.

Supply the actual distance in feet to [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] or [`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty]. Both views already show the adjusted rates and ranges. The [miles a party can march](#marching-pace-in-rounds) still depend on its base rate.

See `core/combat.py`, `crawl/battle.py`, `crawl/views.py` and `test_travel.py::TestEncountersOnTheRoad`, especially `test_a_short_bow_shoots_150_yards_and_the_goblins_purse_lands_on_the_hex` and `test_a_group_that_runs_only_escapes_past_120_yards`.

### Areas, reach and sight in the open

Wilderness Adventuring distinguishes the size of an effect from its range.

> **Areas:** Of spell effects, breath weapons, etc. are still measured in feet.

Before the grid opens, a *fire ball* can travel 720 feet and still bursts in a 20-foot radius. A sea dragon can spit 300 feet. On the grid these ranges drop to 240 and 100 feet respectively. The poison covers a circle just 20 feet across in either case. A ward centred on the caster keeps its radius even when the spell lists that radius as its range. *Control weather* already specifies “240 yards around the caster”, so osrlib converts that to 720 feet once.

Under Melee Attacks, Combat says “Are possible when opponents are 5’ or less from each other.” osrlib uses that same reach for touch spells. Light radii and infravision distances also stay in feet.

See `core/spells.py`, `crawl/battle.py` and `test_travel.py::TestEncountersOnTheRoad`, especially `test_a_fire_ball_reaches_240_yards_but_its_diameter_is_still_forty_feet`, `test_magic_missile_is_out_of_range_by_one_foot_until_the_goblin_closes` and `test_the_sea_dragon_spits_a_hundred_yards`.

### Close combat on a hex uses dungeon distances

Wilderness Adventuring triples distances outdoors.

> **Ranges and movement rates:** Are measured in yards, instead of feet. This means that ranges and movement rates are tripled.

With `combat_mode="tactical"`, osrlib triples rates and ranges until a group willing to fight is within 120 feet of a living party member. The battle then uses dungeon rates and ranges on a grid of 5-foot squares until it ends. With `combat_mode="abstract"`, the tripled rates and ranges apply throughout the battle.

A wilderness encounter can start 240 yards away, a gap of 144 squares of 5 feet each. A battlefield that large is unusable on a client with a small viewport, such as a phone. Starting the grid at 120 feet limits the gap to distances a dungeon encounter can roll. Dungeon Adventuring puts wandering monsters "2d6 × 10 feet away".

Running the Game gives a tabletop scale of "5 yards for outdoor encounters". osrlib uses 5-foot squares outdoors because areas and melee reach still use feet.

Three more rulings let the sides meet on the grid without waiting for distant groups. Before the grid opens, [closing stops at 120 feet](guides/tactical-combat.md#close-to-120-feet) between a member and a group willing to fight. Once it opens, nearby groups [form up on the field](guides/tactical-combat.md#fight-on-an-open-field), and a group more than 120 feet away [approaches off the field](guides/tactical-combat.md#track-approaching-groups), where it can't attack or be attacked. If no living monster is on the field or waiting to enter and no group has reached 120 feet, the nearest group with a living monster arrives at 120 feet whatever its speed.

Locked by `test_travel.py::TestEncountersOnTheRoad::test_a_tactical_battle_on_a_hex_moves_to_the_grid_at_120_feet`.

### How many enemies can reach the party in the open

Other Combat Issues leaves the number to the referee.

> The referee should judge the number of opponents that can attack a single combatant, bearing in mind the combatant’s size and the available space around them.

In an abstract battle with [`formation_width_limit`](#formation_width_limit-default-on) on, the party stands up to three abreast unless the players choose a width with [`SetPartyColumns`][osrlib.crawl.commands.SetPartyColumns]. Only living members fill a row. Count one 5-foot square opposite each place in the front row, plus two at each end (one beside the row and one diagonally in front). That gives seven enemies room to strike a party three abreast. A member who closes alone faces five. Enemy groups in melee share those places in encounter order, skipping enemies that can't attack. If five orcs face a row of three, two goblins in the next group can strike. If the orcs fall asleep, all seven places open up.

The party can strike each group's own front rank, its first living members up to the full formation width, and every enemy with a place to strike the party. If five of twelve orcs in front of a row of three fall asleep, the party can strike the five sleepers and all seven orcs fighting past them. A shot or flask aimed at a group still has a target when another group closes first.

Wilderness Adventuring says that when three or more monsters surprise the party, “the monsters may have moved to encircle the party.” osrlib doesn't model encirclement. Turning off `formation_width_limit` removes the cap on melee attackers in abstract combat. On the grid, [the squares around each member](#the-tactical-grid-melee-reaches-the-eight-neighbouring-squares) determine how many enemies can strike.

See `crawl/battle.py` and `test_travel.py::TestEncountersOnTheRoad::test_only_the_orcs_facing_the_front_row_and_its_ends_can_strike`.

### Campfire light

Hazards and Challenges gives a radius for ordinary light.

> Typical light sources enable normal vision within a 30’ radius.

osrlib treats a campfire as a torch for light. When [`EncounterState.campfire`][osrlib.crawl.encounter.EncounterState.campfire] is true, the fire lights the party and groups up to 30 feet from the party line. On the grid, the fire burns at the party's anchor. A group is lit if a monster on the field is within 30 feet of that square. Walls on a supplied field don't block the firelight. Darkness can put out that light. An encounter that interrupts a night or day in camp has a fire. A one-turn rest has none. The party leaves the fire behind when it flees. By day, the party needs no fire to see distant groups.

See `crawl/session.py`, `crawl/battle.py` and `test_travel.py::TestEncountersOnTheRoad`, especially `test_the_campfire_lights_thirty_feet_at_night_and_goes_out_when_the_party_leaves` and `test_on_the_grid_the_campfire_burns_at_the_partys_anchor`.

### Terrain on a six-mile hex map

The SRD's Wilderness Adventuring page lists "Broken lands, desert, forest, hills" for speed, "Barren lands, hills, mountains, woods" for losing direction, and "Aerial, barren, desert, forest, hills" for encounters. [`TERRAIN_RULES`][osrlib.core.wilderness.TERRAIN_RULES] treats broken lands as barren and woods as forest. Cities and settled lands appear only in the encounter lists, so a party there moves at normal speed and can't lose direction. Forest and jungle count as "dense woodland" for evasion (Evasion and Pursuit).

Both chances are in six. The last column identifies the d8 column in Wilderness Encounters. Water is impassable on foot, so the land rules don't apply there.

| Terrain | Cost | Lose direction | Encounter | Encounter table |
| --- | ---: | ---: | ---: | --- |
| `clear`, `grassland` | 60 | 1 | 1 | Clear, Grasslands |
| `settled` | 60 | 0 | 1 | Settled |
| `city` | 60 | 0 | 1 | City |
| `forest` | 90 | 2 | 2 | Forest |
| `hills`, `barren` | 90 | 2 | 2 | Barren, Hills, Mountains |
| `desert` | 90 | 3 | 2 | Desert |
| `jungle` | 120 | 3 | 3 | Jungle |
| `swamp` | 120 | 3 | 3 | Swamp |
| `mountains` | 120 | 2 | 3 | Barren, Hills, Mountains |

See `core/wilderness.py`, `test_wilderness.py::test_terrain_costs_and_chances`, and `test_wilderness.py::test_evasion_sizes_speed_woodland_and_minimum`.

### Roads replace the terrain cost

Wilderness Adventuring lists maintained roads alongside the other terrain modifiers and gives their speed as "50% faster". Following a road costs 40 per hex in any land terrain. A party on a mountain road moves at the same speed as one on a road across grassland. The terrain still determines which monsters the party might meet.

See `core/wilderness.py` and `test_wilderness.py::test_six_miles_per_hex_and_exact_partial_distance`.

### Marching pace in rounds

Wilderness Adventuring gives miles per day by "dividing their base movement rate by five". To convert that distance to rounds, osrlib spreads it over eight hours. At 120 feet, a party can march 24 miles across clear land, or four six-mile hexes. Each hex takes two hours (720 rounds). osrlib reads "33% slower" as exactly two-thirds speed, so the same party takes three hours per forest hex.

For a full hex, [`rounds_to_leave`][osrlib.core.wilderness.rounds_to_leave] multiplies the cost by 1,440 rounds (four hours), divides by the movement rate, and rounds up. [`crossed_after`][osrlib.core.wilderness.crossed_after] measures progress in 518,400 equal parts per hex. Every whole-number rate covers an exact number of parts each round, so stopping or changing pace costs no progress. Unused time in the last round doesn't carry over to the next hex.

See `core/wilderness.py` and `test_wilderness.py::test_six_miles_per_hex_and_exact_partial_distance`.

### Which hex sets the pace

Wilderness Adventuring lists "**Maintained roads:** 50% faster." It doesn't specify which terrain counts when the party crosses a boundary. [`Travel`][osrlib.crawl.commands.Travel] uses the hex the party leaves so players can judge the cost from visible ground. A road replaces that cost only in a direction the road follows. A party halfway across the hex still has half to go if it changes direction or turns onto a road.

See `crawl/_travel.py` and `test_travel.py::test_a_slow_party_crosses_a_mountain_in_two_days_or_turns_onto_the_road_halfway`.

### How long a forced march lasts

Wilderness Adventuring says "The distance travelled is increased by 50%." osrlib extends the [eight-hour march](#marching-pace-in-rounds) to 12 hours at the same pace. Use `forced=True` on each order that needs the extra time. The party incurs the cost only when it marches past eight hours.

See `crawl/_travel.py` and `test_travel.py::TestTheDay::test_a_forced_march_ends_after_twelve_hours_and_the_party_owes_a_days_rest`.

### A night in camp and the next marching day

Wilderness Adventuring says "The referee updates time records, with special attention to rations, spell durations, and the party’s need to rest." Rules of Magic requires "an uninterrupted night’s sleep." Neither specifies the hours of camp. On the road, a night's [`Rest`][osrlib.crawl.commands.Rest] takes the longer of eight hours and the time until the setting's next dawn. Camping at midnight with dawn at 6 means waking at 8.

A new marching day requires both a dawn and a completed night's or day's rest since the last marching day began. Rest in town or underground also counts. This prevents a second eight-hour march before dawn.

See `crawl/_travel.py`, `crawl/exploration.py`, and `test_travel.py::TestTheDay::test_a_night_underground_doesnt_begin_a_new_day_before_dawn`.

### When the party owes a full day's rest

Wilderness Adventuring gives three rules for rest.

> After a forced march, characters must rest for a full day.

> Characters must rest for one day per six days of travel.

> If characters press on without resting, they suffer a penalty of -1 to hit and damage rolls until they have rested for one full day.

osrlib applies the penalty when a march takes the party past eight hours or when it finishes a night's rest after its sixth marching day. The party can finish the forced march and continue at a normal pace on later days. It can't force another day's march until it takes a full day's rest. The penalty applies only once. One full day's rest anywhere clears it and resets the count.

The party owes the rest as a group. A member who joins or rejoins while the party owes rest takes the penalty when the party next marches. If the party rests for a full day first, the newcomer avoids the penalty.

Dungeon Adventuring gives a separate rule for fatigue.

> Characters must rest for one turn every hour in the dungeon.

> A –1 penalty to attack and damage rolls is incurred until the characters rest for one turn.

osrlib treats “in the dungeon” as the boundary of this rule. When the party goes outdoors, dungeon fatigue ends and `turns_since_rest` resets to zero. Leaving the dungeon doesn't clear the marching penalty or count as a day's rest.

See `crawl/_travel.py`, `crawl/_journey.py`, `test_travel.py::TestTheDay`, and `test_travel.py::TestTheMarchsPenalty`.

### When the party checks for a wrong turn

Wilderness Adventuring says "At the start of each day of travel, the referee should roll to determine if the group loses direction." The players can change course at each hex, so osrlib waits until the first crossing that could take the party off course. Use the [chance for the terrain](#terrain-on-a-six-mile-hex-map) the party leaves. A day spent entirely on safe routes or partway across a hex needs no roll.

See `crawl/_travel.py` and `test_losing_the_way.py::test_a_safe_step_keeps_its_course_without_a_roll`.

### How far the party strays

Hazards and Challenges says "For example, if the party intends to head north, the referee may determine that they are actually heading northeast."

osrlib chooses left or right with equal probability. On each unsafe crossing that marching day, the party turns 60° to that side from the direction the players chose. If the turn would lead off the map or into water, the party takes the [nearest open direction](#breaking-a-tie-between-open-directions).

A safe crossing prevents a turn on that step alone. [Regaining bearings](#how-a-lost-party-gets-its-bearings) cancels the wrong turn for the rest of the marching day. The party has already rolled for that day, so it gets no second roll. Conversely, tomorrow's roll can put the party back on course without revealing yesterday's mistake.

See `crawl/_travel.py`, `crawl/_journey.py`, `test_losing_the_way.py::test_finding_its_bearings_ends_the_days_wrong_turn_without_another_roll`, `test_losing_the_way.py::test_a_party_veers_to_one_side_all_day_and_finds_out_when_it_sees_a_landmark`, and `test_losing_the_way.py::test_a_party_that_veers_into_water_takes_the_way_nearest_its_own`.

### Which routes, guides, and landmarks prevent a wrong turn

Hazards and Challenges says "When travelling with a reliable guide, following a trail or river, or heading towards an obvious landmark, there is no risk of getting lost."

- A road is as reliable as a trail. The party must follow a marked route out of the hex. Crossing a road gives no protection.
- A guide is reliable while every condition in a nonempty [`guided_when`][osrlib.crawl.adventure.AdventurePlacement.guided_when] holds. A map can qualify as a guide.
- A named place counts as an obvious landmark within its [`landmark_range`][osrlib.crawl.region.HexSpec.landmark_range], including the limit. A step towards it must reduce the distance in hexes.

See `crawl/_chart.py`, `crawl/_journey.py`, `crawl/_travel.py`, and `test_losing_the_way.py::test_a_safe_step_keeps_its_course_without_a_roll`.

### How a lost party gets its bearings

Hazards and Challenges says "It may take some time for a lost party to realise that it is moving in the wrong direction."

The players chart what they see at the address they believe they've reached. Walking back onto the intended course by chance doesn't tell them where they are. The game compares the surroundings with the chart on arrival and after each accepted command. Outdoors, it also checks each time the clock advances, even partway through a march or rest. A guide who joins at dusk can correct the chart before the party wakes. Viewing the map or attempting a refused move never corrects it.

A lost party gets its bearings in any of these circumstances.

- It reaches a town hex, gains a guide, or sees a landmark with a unique name. At a distance, the party has only the landmark's name to identify it. Two landmarks with the same name can still guide a step toward them.
- It recognizes a named place, dungeon entrance, or pile of goods charted elsewhere. On the hex itself, the party can distinguish places by name and description together. If both match more than one place, recognizing the place alone can't settle the party's position.
- The surroundings contradict the chart, including notes made while lost. Compare terrain, route names and directions, shores, named places, visible entrances, and piles. A known entrance or pile implies dry land even on an otherwise blank hex. The players know the map's dimensions, so the edge also counts.
- A charted dungeon entrance is missing at the party's believed address, even on otherwise blank terrain. An entrance hidden by `shown_when` gives no clue. A missing pile or a charted landmark that's missing or in the wrong direction also reveals the mistake. Picking up or dropping goods without leaving the hex gives no clue.
- The referee moves the party with [`PlaceParty`][osrlib.crawl.commands.PlaceParty], or the party [reaches a hex named in a pattern](#which-hex-triggers-an-arrival) or [emerges on a different hex](#where-to-draw-the-party-during-a-tunnel-crossing).

When the party gets its bearings, the game moves its discoveries to their true addresses. [`BearingsFoundEvent`][osrlib.crawl.events.BearingsFoundEvent] reports a correction even if only an earlier entry was wrong. A correction when a game opens appears in the first view without an event.

If a lost party falls, [`CarryOn`][osrlib.crawl.commands.CarryOn] corrects the chart before the new party starts in town. The players learn the hex where the party fell outdoors. For a fall underground, they learn the entry hex, even if a tunnel took the party elsewhere.

See `crawl/_chart.py`, `crawl/_journey.py`, `crawl/_start.py`, `crawl/_travel.py`, `crawl/_away.py`, and `test_losing_the_way.py`, especially `test_what_tells_a_lost_party_where_it_is`, `test_two_places_with_the_same_name`, `test_a_pile_tells_a_lost_party_where_it_is`, and `test_the_chart_of_a_lost_party_that_fell_underground_is_put_right`.

### Which hex triggers an arrival

Wilderness Adventuring says "The referee describes the terrain passed through and any sites of interest that the party comes across, asking players for their actions, as required."

[`HexEnteredPattern`][osrlib.crawl.triggers.HexEnteredPattern] matches the true hex. A trigger or quest could reveal the location, so arriving on any hex named in such a pattern restores bearings. This applies even when the trigger has already fired or a condition fails. It prevents players from learning whether a hidden condition holds by watching for a correction.

See `crawl/interpreter.py`, `crawl/_journey.py`, and `test_losing_the_way.py::test_a_trigger_waits_on_a_hex_for_the_party_that_truly_comes_there`.

### Where to draw the party during a tunnel crossing

Dungeon Adventuring accounts for "mapping their progress" when characters explore a dungeon. The SRD gives no rule for discovering a change of hex underground. osrlib records the true entry hex in [`Journey.entered`][osrlib.crawl.states.Journey.entered]. A tunnel into another placed dungeon changes the party's true hex, but the players' marker stays where they believe they went in.

Compare the exit hex with the entry hex when the party emerges. A different hex restores bearings even if the party has visited both ends of the tunnel before. Returning to the same hex gives no new evidence by itself.

See `crawl/_journey.py`, `test_travel.py::test_a_tunnel_leads_to_the_other_dungeons_hex`, and `test_losing_the_way.py::test_a_tunnel_tells_a_party_that_has_marched_to_both_its_ends`.

### Foraging on a forced march

Wilderness Adventuring says "Foraging for herbs, fruits, nuts, etc. can be performed alongside normal movement". A forced march extends the time spent walking at the same pace, so osrlib allows foraging on every marching day, including a forced march. It takes no extra time. A longer day gives no second attempt.

See `crawl/_travel.py`, `test_travel.py::TestTheDay::test_a_forced_march_ends_after_twelve_hours_and_the_party_owes_a_days_rest`, and `test_losing_the_way.py::test_what_the_party_forages_feeds_those_with_nothing_first`.

### Who eats the food the party finds

Wilderness Adventuring says "The party has a 1-in-6 chance per day of finding enough food for 1d6 human-sized beings."

Each marching day adds one pending roll. At each daily meal outside town, including underground, resolve one pending roll. A meal in town cancels all pending rolls. Count each member as one person. Add the food to the packed rations to decide [who eats](#rest-fatigue-sleep-and-provisions). Among those who eat, give the foraged food first to members without rations, breaking ties in marching order. Discard any surplus.

See `crawl/exploration.py` and `test_losing_the_way.py::test_what_the_party_forages_feeds_those_with_nothing_first`.

### Breaking a tie between open directions

Hazards and Challenges says, "If the party becomes lost, the referee will decide how far off course they are travelling (possibly at random)." In Evasion and Pursuit, "The fleeing side moves in a random direction, determined by the referee (no mapping is possible)." Neither specifies how to choose between two equally small turns when water or the edge of the map blocks that direction.

[`RegionSpec.open_way`][osrlib.crawl.region.RegionSpec.open_way] prefers the turn closer to the party's intended course. If the turns still tie or there's no intended course, it chooses clockwise without another roll. For example, if north is blocked and both diagonals are open, a party with no intended course turns northeast.

See `crawl/region.py` and `test_region.py::test_the_open_way_nearest_to_where_the_party_strays`.

### Wilderness encounters on land

Wilderness Encounters directs the referee to "Look up the d12 result in the sub-table indicated." [`roll_wilderness_encounter`][osrlib.core.wilderness.roll_wilderness_encounter] uses the eight land columns of the d8 table and all 29 d12 columns they lead to, regardless of party level. These include flyers and swamp swimmers. Rolls on land skip the lake, river, ocean, sea, and optional Lost World tables.

- For "C - Human", use "Human, City" in cities and "Human, Settled" in settled land.
- On the Dragon table, "Hydra (or Sea Hydra)" means a land hydra with "1d8+4 heads" (Hydra). Basilisks and salamanders stand because the note says "Re-roll at sea."
- "Termite, Water" on the swamp's Swimmer table means the "Swamp Termite" from Water Termite.

See `tools/srd_compile/wilderness.py`, `tools/srd_compile/overrides/encounter_tables.json`, and `test_encounter_data.py::test_wilderness_terrain_blocks_and_land_columns`.

### One variant per wilderness group

The SRD's Game Statistics (Monsters) page explains Number Appearing. "The second value indicates the number of monsters encountered roaming in the wilderness." When one name covers several variants, osrlib chooses one with equal probability for the whole group, then uses that variant's second value. For example, "Salamander" gives either 2d4 flame salamanders or 1d3 frost salamanders (Salamander). A group includes only the creatures counted there. Extra followers described in prose, such as "For every merchant, 4 guards are present" (Merchant), don't appear automatically.

See `core/wilderness.py`, `test_encounter_data.py::test_wilderness_group_counts_and_variants`, and `test_wilderness.py::test_one_variant_per_group_and_its_own_count`.

### High-level NPC parties on foot

Adventuring Parties lists separate groups for a high-level cleric, fighter, or magic-user. [`generate_high_level_party`][osrlib.core.npc.generate_high_level_party] uses the classes and level dice for each role, with expert equipment, magic item rolls, and shared treasure.

- The fighter has "2d4 retainers (level 1d4+2, any class)". Roll each class on the NPC adventurer d8 table, where fighter comes up twice. Roll each level on 1d4+2 regardless of class.
- The magic-user's "mercenaries may be of different alignment". osrlib gives them the leader's alignment, as it does the apprentices, so the party has one alignment.
- Expert adventurers have a "75% chance of being mounted, in the wilderness." osrlib generates expert and high-level parties on foot and skips the mount roll.

See `core/npc.py`, `test_encounter_data.py::test_wilderness_evasion_and_party_tables`, and `test_npc.py::test_high_level_parties`.

### Encounter-table and reaction models live in core/tables.py

Encounter tables and reaction rolls follow these rules:

- The reaction table clamps a total into its outer bands, "2 or less" and "12 or more".
- Reaction rolls are visible only to the referee. Players learn reactions from how the monsters behave, as they learn morale results.
- A dungeon level's encounter table is the level number clamped into the printed bands: 1, 2, 3, 4-5, 6-7, and 8+.

The models for both are in `core/tables.py` because of layering. `osrlib/data/` loaders import the modules that define their models, and `core` modules import the loaders. Defining these models under `crawl/` would make `load_encounter_tables()` import from core, through data, into crawl. Locked by `test_encounter_data.py` and `test_kernel_checks.py::TestRollReaction`.

### The crawl streams

The game separates these [random streams](reference/rng-streams.md).

- `"wandering"` covers the dungeon check, table roll, count and choice of variants.
- `"wilderness"` covers the hour and result of the outdoor check and the group it brings.
- `"encounter"` covers surprise, distance and reaction everywhere, distraction in dungeons, and evasion and flight on a hex. The outdoor check is hidden from the players, so its rolls never shift those of an encounter or a chase.
- `"exploration"` covers forcing doors, listening, searching, traps, tinder and thief skills.
- `"monster_action"` covers monster decisions so a different policy never shifts attack or damage draws.

Trap resolution draws, like saves, damage, and the number of darts in a volley, are on the exploration stream, because they're part of the trap procedure. Durations of conditions rolled when an effect attaches stay on the effects stream, as [The combat kernel streams](#the-combat-kernel-streams) describes. Locked by the Phase 4 delve golden and `test_battle.py::TestDefaultPolicy`.

### Detection checks: precedence, zero-chance, and pick-pockets arithmetic

A detection check uses the first chance that applies, in this order: the thief's skill row, then a class tag, then the 1-in-6 that everyone has.

- Spotting construction tricks is the exception. Only dwarves can, and the baseline is **zero**, because the SRD gives that perception to dwarves alone.
- A zero chance consumes no draw.
- Pick pockets is capped at 99 ("always at least a 1% chance of failure"). The penalty for a victim above 5th level is a modifier the caller supplies. A roll of more than twice the effective chance is noticed.

Locked by `test_kernel_checks.py`.

### The time-cost census and the thirds odometer

Every exploration command has a fixed cost in game time, except `UseFeature`, whose cost is the time its author wrote for the act. A round is 10 seconds and a turn is 10 minutes.

| Command | Time cost |
| --- | --- |
| `TurnParty`, `ReorderParty`, `SetPartyColumns`, `OpenDoor`, `CloseDoor`, `WedgeDoor` | None |
| `ForceDoor` | None. Forcing takes a moment, and its cost is the noise. |
| `ListenAtDoor` | None. The limit of once per door is what holds it back. |
| Equipping and unequipping, `DropItems`, `GiveItems`, `TakeItems`, `WakeMember`, `ExtinguishSource`, `PromoteRetainer` | None |
| `PurchaseEquipment` | None, because time in town is abstract. |
| Every referee command | None |
| `CastSpell` and `TurnUndead` outside battle | One round |
| `LightSource` | One round, whether it lights or not. A command makes one tinder attempt, RAW, unless it sets `until_lit`, which makes one attempt a round until the source lights, a round has an event the players see or changes what the command needs, or one turn of rounds has passed |
| `Search`, `InspectTreasure`, `Rest(turn)` | One turn |
| `RemoveTreasureTrap` | One turn, osrlib's choice of a symmetric cost, where RAW is silent |
| `PickLock` | One turn, osrlib's choice, where RAW is silent and the skill is delicate work. A pick at a door with no lock takes no time and no roll, osrlib's reading where RAW is silent |
| `TakeTreasure` | One turn, RAW's turn for packing bags |
| `UseFeature` | The use's authored `turns`, 0 by default. They don't pass when the feature's trap drops the party into an encounter. The turns pass as a `Search`'s turn does, and a wandering encounter stops the turns that are left |
| `MoveParty` | The odometer, for each cell |
| A passage | The odometer, the cost of a step onto its landing cell |
| `UseStairs` | The odometer, the cost of one unexplored cell (osrlib's choice) |
| `Rest(night)` | 48 turns |
| `Rest(day)` | 144 turns |
| `PrepareSpells` | 6 turns |
| Travel | The turns that the town's `travel_turns` lists for the dungeon |

The odometer counts movement in thirds of a foot. An unexplored cell costs 30 units and an explored cell 10, which is exactly the SRD's rule that a party moves three times as fast through familiar areas. An action that costs a turn moves the clock on to the next turn boundary, which takes in any partial move. A referee's `AdvanceTime` isn't an action that costs a turn: it moves the clock by exactly the span it states, so one turn from round 61 ends at round 121. Locked by `test_exploration.py::TestTimeCostCensus`, `TestOdometer`, and `test_advance_time_span.py`.

### The acts a feature offers, and their prices

The SRD leaves what a lever, a shrine, or a hermit does to the referee. An adventure for osrlib writes each thing the players can choose to do with a `custom` feature as a [`FeatureUseSpec`][osrlib.crawl.dungeon.FeatureUseSpec], and the party does it with [`UseFeature`][osrlib.crawl.commands.UseFeature] ([#818](https://github.com/mmacy/osrlib-python/issues/818), [#902](https://github.com/mmacy/osrlib-python/issues/902), [#903](https://github.com/mmacy/osrlib-python/issues/903)). osrlib's rulings:

- A use or a feature whose `shown_when` doesn't hold gets the answer that one which doesn't exist gets, `exploration.feature.use_unknown` or `exploration.feature.unknown`, and the player view leaves it out. A refusal never shows the players that the author is withholding something.
- `UseFeature` needs a `use_id` when more than one use is on offer, not when the author wrote more than one. A demand for an id while the players see one act would tell them that another exists.
- The session checks the gate before the price, so a party that fails both reads the gate's refusal.
- While an encounter is open, the session finds the use the command names before it checks that the monsters are calm, and it checks that before the gate and the price. A use that isn't on offer therefore answers `exploration.feature.use_unknown` in front of any monsters, as an id that names nothing does, and only a use the player view lists answers `exploration.feature.not_calm`. The monsters come before the gate and the price, because no gate opened or price paid would let the party act.
- A price is paid whole or the use is refused, and a refusal takes nothing, draws nothing, passes no time, and fires no trigger.
- Coin comes from the members' purses in marching order. Each purse pays as much of what's owed as it's worth, smallest coins first, and takes its change as the fewest coins, as a [`RemoveCoins`][osrlib.crawl.commands.RemoveCoins] with `value_cp` does. Items come from the members' packs in the same order, spare ones before any in use. A dead member's purse and pack pay, because the party carries them.
- A companion the referee controls pays nothing, in coin or items, as at the temple ([Companions: treasure and the temple](#companions-treasure-and-the-temple)).
- A magic item given as a price takes its effects with it. The session doesn't check for a curse, as `RemoveItem` doesn't.
- Coin and valuables spent while a trip is open reduce the treasure gain for [the return award](#who-earns-xp-for-a-trip), even during a temporary stop in town. The engine adds back retainer wages.
- A price also lowers the payer's entry in [`GameSession.treasure_baselines_cp`][osrlib.crawl.session.GameSession.treasure_baselines_cp] by the coin and the valuables they gave, because osrlib treats what a member brought as spent before what they found. `RemoveCoins` leaves that entry alone, so the two differ when the payer later leaves the party. Suppose that a member brings 100 gp, finds 100 gp, gives up 100 gp, and is then removed, while the others have found 500 gp. The award for treasure is 400 XP when the member paid a price and 500 XP when a `RemoveCoins` took the coin ([#929](https://github.com/mmacy/osrlib-python/issues/929)).
- An item that a use's gate, price, or `shown_when` names counts as one the adventure depends on, as a door's gate item does, so nobody leaves the party with it. The rule covers every copy that anyone carries, so a price of one potion of healing keeps a member with any potion of healing in the party. An item in a price that's in the built-in equipment catalog, such as a torch, doesn't count, because the party can buy another in town. The same item in a gate or a `shown_when` does count, as it does in a door's gate.
- The player view shows a price with each magic item's true name, because the author chose to ask for it by name. A party that carries the item unidentified can work out what it is, because the view stops reporting that the party can't pay. A `has_item` gate gives the same hint when it opens. An author who wants the item to stay a mystery doesn't ask for it in a price.
- On an accepted use, the players read the gate's success text and then the use's own, with a space between.

Locked by `test_priced_uses.py::TestSeveralUses`, `TestShownWhen`, `TestThePrice`, and `TestLeavingWithWhatAUseNeeds`, and, for an open encounter, by `test_calm_encounters.py::TestSeveralUsesInAnEncounter`.

### Acts in town

The SRD's base town is a place a referee describes. An adventure for osrlib puts its people in [`TownSpec.features`][osrlib.crawl.adventure.TownSpec.features], and the party deals with them through [`UseFeature`][osrlib.crawl.commands.UseFeature] ([#905](https://github.com/mmacy/osrlib-python/issues/905)). They work as [the acts of a feature in a dungeon](#the-acts-a-feature-offers-and-their-prices) do, with these differences:

- The party reaches every feature of the town from anywhere in town, because osrlib has no map of it.
- The turns an act takes pass as a rest in town does. The clock, effects, and provisions advance, no wandering monster comes, and the turns don't count toward fatigue.
- A town takes only `custom` features, with no cell, no trap, and no treasure. The town has no map, nothing there springs a trap, and what the party is given is a trigger's consequence.
- The player view lists the town's features in every mode, and says whether the session would accept an act only in town.

Locked by `test_town_features.py::TestTownFeatures`, and by `TestAnActInEveryMode` for one feature in town, while exploring, and in an encounter.

### The places a town lists

The SRD leaves what a town offers to the referee. A town in osrlib offers all of its commands unless the author lists places in [`TownSpec.offered_services`][osrlib.crawl.adventure.TownSpec.offered_services], and then it offers only the kinds listed ([#905](https://github.com/mmacy/osrlib-python/issues/905)). osrlib's rulings:

- The kinds are `outfitter`, `treasure_buyer`, `money_changer`, `temple`, and `hiring_hall`, one for each trade the commands do. Exchanging coins is separate from buying treasure, because the SRD gives a table of rates for coins and prices a valuable on its own.
- A command of a missing kind is refused with `town.service.not_offered`, right after the check of the mode, so the players read the same reason whatever else is wrong with the command.
- [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] and [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer] need no hiring hall. They're between the party and people it already employs, and a town that refused the settlement would keep the party from leaving, because [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] waits for it.
- [`Rest`][osrlib.crawl.commands.Rest], `EnterDungeon`, [`EndExpedition`][osrlib.crawl.commands.EndExpedition], and [`LeaveAdventure`][osrlib.crawl.commands.LeaveAdventure] need no town service.
- [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind], [`Rejoin`][osrlib.crawl.commands.Rejoin], [`RollRecruit`][osrlib.crawl.commands.RollRecruit], and [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit] need no service either. A new player character can join in any town, but [a fallen party still needs a rescue](#a-newcomer-can-rescue-a-fallen-party-but-cant-replace-it).
- An item of built-in gear in a price doesn't count as one the adventure depends on while the town has an outfitter, because the party can buy another. In a town without one, it counts.

Locked by `test_town_features.py::TestServices`.

### A valuable the adventure needs isn't for sale

In the SRD a character sells what they like. A party in osrlib can't buy a sold valuable back, so a sale of the piece that a quest asks for would leave the quest open for good. [`SellTreasure`][osrlib.crawl.commands.SellTreasure] refuses it ([#900](https://github.com/mmacy/osrlib-python/issues/900), [#802](https://github.com/mmacy/osrlib-python/issues/802)). osrlib's rulings:

- When the party leaves an adventure unfinished, [`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off] records the items and valuables it still needs in [`PartyState.needed`][osrlib.crawl.states.PartyState.needed]. In the next adventure, the same restrictions apply to selling these valuables and letting members leave with required items.
- A valuable the adventure depends on is one that nobody leaves the party with: one that a gate, a price, a `shown_when`, a trigger that can still fire, or a clause of an unfinished quest names. A quest's failure clause doesn't count, because the party never needs it. Neither does the activation of a quest that's already active, an objective that's complete, or the `reveal_when` of an objective that's already revealed, because none of them can matter again. A `repeatable` trigger that has fired does count ([#938](https://github.com/mmacy/osrlib-python/issues/938)). The refusal is `town.sell.still_needed`, and it sells none of the pieces the command names.
- A [`TreasureSoldPattern`][osrlib.crawl.triggers.TreasureSoldPattern] that names the piece lifts the refusal while something can still hear the sale: a trigger that's repeatable or hasn't fired, the activation of an inactive quest, or, in an active quest, the failure, an objective that isn't complete, or the reveal of a hidden one.
- The conditions beside the pattern have to hold once the sale is done, so a sale that nothing would act on is refused. The session works that out before it sells anything. A buyer who has to ask first is a flag beside the pattern, and the town refuses the piece until the flag is set.
- A sale takes the pieces from the party and adds their price to the carriers' purses. So a `has_item` condition for a piece being sold is false after the sale, and a `party_coin` condition counts the price. The price doesn't count when the seller is a companion the referee controls, whose purse the party can't spend from. The session reads every other condition as it stands, a `has_item` for anything else included.
- The session judges a command that sells several pieces on all of them together. The player view's `town_sell_rejections` answers for each piece alone, so the two can differ.
- When one command sells several pieces, each sale's trigger acts in turn, and what one does can stop another from hearing its sale. The session doesn't foresee that ([#948](https://github.com/mmacy/osrlib-python/issues/948)).
- The session doesn't read a trigger's `chance_in_six` before the sale, because the roll comes after it. A trigger that rolls can miss a sale that went through.
- `town.sell.still_needed` tells the players that a piece matters, as `party.remove.carries_quest_item` does when a member leaves. A sale the party couldn't undo would cost them more than the hint does.
- A `TreasureSoldPattern` also counts as a mention of the valuable. A member can't leave with a piece that a quest asks the party to sell, and the party can't sell it before that quest is active.
- The players' copy of the sale keeps the authored id of each piece, because the players already have it. The player view's inventory shows it for a piece that a member they see carries. The view never shows the inventory of a companion the referee controls, but the players' copy of `ItemAcquiredEvent` has the id when such a companion takes the piece.
- Only valuables can be sold, so `validate_adventure` reports a pattern with any other id. It also reports the pattern when the town lists its places and has no `treasure_buyer`, because no sale could match it.

Locked by `test_town_features.py::TestSales`, `TestAGrantedValuable`, `TestWhoMaySell`, `TestAValuableStillNeeded`, and `TestASaleThatIsHeard`, and by `test_remove_member_quest_items.py`, which has the test of the failure clause.

### Conditions on the party's coin and members

A gate, a trigger, a quest clause, and a `shown_when` can test these two conditions. osrlib's rulings:

- [`PartyCoinCondition`][osrlib.crawl.gates.PartyCoinCondition] counts the coins that a price could take: every member's purse, a dead member's included, except the purse of a companion the referee controls. Gems and jewellery don't count.
- [`MemberCondition`][osrlib.crawl.gates.MemberCondition] looks for one living member who matches every field the author set. A retainer or a companion counts as a player character does, and a member who is asleep, paralysed, or turned to stone counts as living.
- The condition reads a companion's true class and level, even when the players see another class. A gate that opens for a disguised thief can therefore give the players a clue, which is for the author to decide.

Locked by `test_priced_uses.py::TestConditions`.

### An authored roll is stored in a flag

[`RollFlag`][osrlib.crawl.commands.RollFlag] rolls an author's dice, such as a module's "roll 1d3 for the rumour", and stores the total in a flag. It draws from the `adjudication` stream, [`ADJUDICATION_STREAM`][osrlib.crawl.session.ADJUDICATION_STREAM], because the roll is a referee's ruling that no SRD rule calls for. A trigger's `chance_in_six` and the dice of an authored `GrantCoins` or `DamageMember` draw from the same stream. The streams the rules use don't move, so an adventure that adds a roll changes no attack, save, or wandering check. The flag gets the total as rolled, 0 or less included, with no floor of 1, because the author tests the number the dice show.

Locked by `test_priced_uses.py::TestRollFlag`.

### A trap on a feature the party works

The SRD's trigger is "an action which causes it to spring (e.g. turning a door handle, walking into a specific area)". Working a `custom` feature with [`UseFeature`][osrlib.crawl.commands.UseFeature] is such an action, so the feature's trap can spring then ([#895](https://github.com/mmacy/osrlib-python/issues/895)). osrlib's rulings:

- The trap hits the member the command names, or the first living member in marching order who can act when it names nobody. With `affects="party"`, it hits everyone who isn't dead or petrified.
- Every act the feature offers can spring it, on the trap's own `chance_in_six`, until it has sprung once. It can't reset, as a cache's trap can't.
- Within one use, the session checks the gate, takes the price, springs the trap, and then reports the act. A refused act springs nothing. A member the trap kills still did the act, so the act's triggers fire.
- The act's turns pass after the trap. When the trap's chute drops the party into an encounter, the turns don't pass.
- The party can work a feature in front of calm creatures, and its trap can spring there too. A trap that moves the party ends that encounter as `"departed"` before the move, so a keyed group stays in its area at the stance it had, a wandering group is gone, and the landing runs its own arrival checks. The encounter's closing time passes, as at the end of any encounter. The act's turns then pass where the party lands, unless it lands in an encounter.
- A trap or a hazard that harms the party and doesn't move it leaves the encounter open and the creatures' stance as it was. The harm is the room's doing, not an attack by the party on the creatures.
- Nobody can find or remove the trap beforehand, because a thief inspects treasure caches only. A referee can disarm it with [`SetTrapState`][osrlib.crawl.commands.SetTrapState].
- `validate_adventure` refuses a trap that nothing could spring: one on a `custom` feature with no use, and any on a `construction_trick` ([#939](https://github.com/mmacy/osrlib-python/issues/939)). A saved game that contains one loads and plays as before. It also refuses a `found_text` on a `custom` feature's trap, and a condition on that trap being `found`, because nobody can find it.
- A trap's [`sprung_text`][osrlib.crawl.dungeon.TrapSpec.sprung_text] and [`found_text`][osrlib.crawl.dungeon.TrapSpec.found_text] reach the players when it springs and when it's found. A trap that rolls and doesn't spring tells the players nothing, unless they already knew of it.

Locked by `test_hazards.py::TestTheMemberWhoActs`, `TestATrapOnACustomFeature`, `TestATrapInFrontOfCalmCreatures`, and `TestTrapTexts`.

### A hazard with no trap

[`ApplyHazard`][osrlib.crawl.commands.ApplyHazard] applies a trap's effect to the members a referee or an adventure names ([#904](https://github.com/mmacy/osrlib-python/issues/904)). osrlib's rulings:

- It resolves as a sprung trap does, on the same streams: saves, damage, and falls on `exploration`, and durations on `effects`. The SRD says that "Damage inflicted by a triggered trap is usually automatic, without an attack roll", so a hazard makes no attack roll either. It rolls no chance of springing, because the author's trigger already decided that it happens.
- One command strikes every member it names, in order, so the players read its text once, and a hazard that moves the party moves it once.
- An adventure can name one of its companions by [`CharacterSpec.id`][osrlib.crawl.adventure.CharacterSpec.id], as any consequence can. A companion who is dead, petrified, or not in the party is left out, so the others the command names are still struck, and the interpreter records a note only when nobody is left.
- The `"@party"` and `"@first"` selectors pass over dead and petrified members, as a trap does. A hazard on an `"@actor"` who is dead is dropped with a note.
- A hazard that moves the party works while the party explores a dungeon, and in front of calm creatures, whatever sent it: a use, the clock, a flag, or a referee. As with a trap's chute, the encounter ends as `"departed"` before the move. In front of any other creatures, and in town, the session refuses it. A hazard that doesn't move the party works in every mode except `returning`.
- An `EndEncounter` after such a hazard in the same trigger ends the encounter the party landed in. When it landed in none, the command is dropped with a note, because the hazard already ended the encounter.
- The act's turns pass before the hazard that a use triggers, and after the trap that a use springs. A three-turn act in front of calm creatures therefore costs 180 rounds when a triggered hazard drops the party into an empty area, because those turns count toward the encounter's minimum of one turn, and 240 rounds when the feature's trap does, because the encounter ends first and the turns pass after it.
- Validation follows a trigger's consequences in order, and refuses a hazard that moves the party where the pattern or an earlier consequence puts the party in town or in an encounter. A sale and an act on a feature of the town happen only in town, so their triggers start there. It follows a quest's rewards the same way, from a start it can't know, because a quest can complete anywhere. An encounter counts even though the hazard would run in front of calm creatures, because an author can't rely on their being calm. An `EndEncounter` before it makes it run every time. A trigger on an encounter ending can have one, because the encounter has closed by then.
- `"@actor"` stands for the member the matched event names as doing something: using a feature, getting an item, speaking to monsters, or joining the party. Validation refuses it for a death or a departure, where the member can't be struck any more, and in a quest's rewards.
- A grant to an actor who is dead, or whose pack the players don't see, goes to the first living member whose pack they do see. Otherwise a reward could vanish into a pack the players can't open. An `AwardXP` still pays a dead actor, because experience belongs to the person and stays with them if they're raised.

Locked by `test_hazards.py::TestTheActorSelector`, `TestApplyHazard`, `TestAMovingHazardInFrontOfCalmCreatures`, `TestAnActInTown`, `TestACompanionNamedByTheirId`, and `TestATableWithNoReferee`.

### Lasting modifiers

The SRD has curses and withering effects but no general rule for a penalty that a place lays on a character. An adventure writes one as a [`LastingModifier`][osrlib.crawl.dungeon.LastingModifier]. osrlib's rulings:

- It counts as a spell's modifier does: of the lasting modifiers and spell modifiers on one kind of roll, only the largest bonus and the largest penalty apply.
- A member has a given modifier once. Laying it again replaces it and starts its duration over.
- A member who passes the hazard's saving throw doesn't get it, even when the save only halves the damage. A member the hazard kills doesn't get it either.
- It stays on a member who dies, and they still have it if they're raised. A cure therefore reaches the dead: the `"@party"` and `"@actor"` selectors of a `LiftModifier` select every member who has the modifier, dead or alive. `"@first"` is still the first living member. If a cure passed over the dead, a shrine would go on offering it, and taking its price, while it did nothing.
- An [`EffectActiveCondition`][osrlib.crawl.gates.EffectActiveCondition] on its id counts every member, including a dead one and a companion the referee controls. An act shown while someone has the modifier can therefore hint to the players that such a companion has it.
- When several modifiers set a member's Strength, the one laid earliest applies, whatever the scores, as with any effects that set Strength. Laying an id again counts as laying it then. The member's `effective_strength` in the player view shows which score is in force.
- *Dispel magic* doesn't end it. Its duration does, or a [`LiftModifier`][osrlib.crawl.commands.LiftModifier], so the adventure decides what cures it. *Remove curse* ends only one the author marks as a [curse](#a-curse-that-remove-curse-lifts).
- It can change attack rolls, damage, saving throws, and armour class by 1 to 20 either way, or set Strength. The engine refuses any other kind, and any narrowing the rules wouldn't read, when the document loads. A saving throw bonus can be narrowed to an element, but the saves that traps and hazards call for have no element, so it never counts for them.
- The players see the author's label and the numbers, and never the authored id. They see nothing about a companion the referee controls.

Locked by `test_hazards.py::TestLastingModifiers`.

### A curse that remove curse lifts

The SRD says of *remove curse*: "This spell removes a single curse from the subject. It may allow a character to discard a cursed magic item." An author marks a lasting modifier as a curse with [`LastingModifier.curse`][osrlib.crawl.dungeon.LastingModifier.curse], and the spell then lifts it. osrlib's rulings:

- One cast lifts everything the spell can lift from its target: every modifier marked as a curse, and the curse of every cursed item. The SRD says "a single curse" and gives no way to choose which one, and osrlib's spell already freed a member from all their cursed items at once, so curses of both kinds follow that rule.
- The spell does this from memory, from a scroll, in a battle, and at the temple. The reversed spell, *curse*, lifts nothing.
- The players read the same `LastingModifierEvent` as for a `LiftModifier`. The [`SpellCastEvent`][osrlib.core.events.SpellCastEvent] has `manual` set to false when the cast lifted something. For a companion the referee controls, the players' copy reads the same whether or not there was a curse to lift.
- The temple sells the service for a member who has one, and an [`EffectActiveCondition`][osrlib.crawl.gates.EffectActiveCondition] on its id stops holding once no member has it.
- The mark is off by default, so a modifier without it is untouched by the spell, and the cast stays `manual` for the referee to rule on. The players aren't told of the mark. The author can say it in the label.

Locked by `test_hazards.py::TestACurseAClericCanLift`, and for a companion the players can't see by `test_companion_secrets_and_removals.py`.

### A condition on a trap reads what the party knows

A [`TrapStateCondition`][osrlib.crawl.gates.TrapStateCondition] holds on the state the party last learned about a trap, which is the state the player view shows, and not on the trap's true state ([#917](https://github.com/mmacy/osrlib-python/issues/917)). A description that changed when a referee disarmed an undiscovered trap would tell the players that the trap exists. A found trap that then springs is `sprung` and no longer `found`.

Locked by `test_hazards.py::TestTrapStateCondition`.

### Rest, fatigue, sleep, and provisions

Resting clears fatigue and running exhaustion, a full night's sleep lets casters prepare spells, and the party eats and drinks once a day.

Fatigue and exhaustion:

- The engine attaches fatigue (−1 to attack and damage rolls) after six consecutive turns without rest, which is the dungeon rule. Time in town and travel time don't count toward it.
- A full turn of rest clears fatigue, even when a wandering monster interrupts the rest on a later turn. On a map, [going outdoors](#when-the-party-owes-a-full-days-rest) also clears dungeon fatigue.
- An interrupted rest's full turns are the whole turns before the wandering-monster check that brought the monsters, because that check is the first step of the next turn. So a rest broken during its first turn clears nothing.
- Each full turn of rest also counts toward the three that clear running exhaustion, and the next rest adds to that count.

Sleep and spell preparation:

- A night is 48 turns, which is 8 hours. The SRD has no time-of-day model, so a night is a length of time, not a time of day.
- Spell preparation requires an uninterrupted night's sleep. An interrupted night isn't sleep, even when its full turns clear fatigue.
- Preparation happens at most once per sleep, and costs six turns for divine and arcane casters alike.
- A wandering encounter during preparation doesn't undo the memorization already written. The SRD doesn't say, so this is osrlib's reading.
- An interrupted day of rest heals nothing, which is RAW.

Food and water:

- The party eats and drinks from what it carries together. The SRD speaks of rations at the party's level, as in the Wilderness Adventuring page's "The referee updates time records, with special attention to rations", and doesn't tie a ration to the pack that holds it. In 2.29.0 each member ate only from their own pack and drank only from their own waterskin ([#820](https://github.com/mmacy/osrlib-python/issues/820)).
- At each day boundary, each member who needs a ration after [foraging](#who-eats-the-food-the-party-finds) takes one, a standard ration before an iron ration. RAW is silent on the order, and fresh food spoils first.
- A member who needs a ration eats from their own pack first. A member who carries none eats from the pack of the member who carries the most rations at that moment, the first in marching order among equals, and that pack gives a standard ration before an iron one. The order of packs is osrlib's. A `ProvisionsEvent`'s `from_id` names the member whose ration it was. Locked by `test_exploration.py::TestProvisions::test_a_member_with_no_ration_eats_from_the_richest_pack` and `test_equal_packs_go_to_the_first_in_marching_order_and_give_standard_before_iron`.
- When the rations and foraged food together don't cover every member, every ration is eaten. The food goes to the members who have gone the most days in a row without food, then to the first in marching order, so a party on short rations takes turns going hungry instead of starving the same member. The turn-taking is osrlib's. Locked by `test_exploration.py::TestProvisions::test_a_short_day_feeds_the_longest_hungry_first_and_eats_every_ration` and `test_a_party_on_short_rations_takes_turns`.
- A waterskin that any member carries waters the whole party for the day, because the engine doesn't track water by the pint. The party goes short of water only when no member carries one. Locked by `test_exploration.py::TestProvisions::test_one_waterskin_waters_the_whole_party`.
- The player view estimates how long packed food will last without foraging. `SuppliesView.food_days` is the party's rations divided by its members, rounded down, and `food_short_first_ids` names the members who go short at the first feeding the rations don't cover, chosen by the same rule the daily step uses. Because a waterskin is never used up, water has no quantity and no time left. `SuppliesView.water_short_ids` names every member when the party carries no waterskin and is empty otherwise, from the same check the daily step makes. It has no counterpart of `food_days`. Locked by `test_supplies_view.py::TestFood` and `TestWater`.
- The town supplies food and water for everyone. A rest in town uses no packed rations. This is osrlib's ruling ([#998](https://github.com/mmacy/osrlib-python/issues/998)).
- Only the members the daily step feeds share their packs. A dead member's pack is never drawn on, and its rations and waterskin count only once a living member takes them. A petrified member neither eats nor drinks. The SRD's *flesh to stone* "Transforms a living creature (including equipment) into stone", so the statue's rations and waterskin are stone too, and they don't feed or water the party. The daily step passes the statue by, with no event, and leaves its rations and its days without food and water as they were, so it collects no deprivation penalty while it's stone. The player view's food and water fields in `SuppliesView` leave the statue out the same way. Locked by `test_supplies_view.py::TestStatues` and `test_exploration.py::TestProvisions::test_a_statues_rations_and_waterskin_feed_and_water_nobody`.

Locked by `test_exploration.py::TestRestAndFatigue` and `TestProvisions`, and by `test_rest_credit.py`.

### Resting for several days in one command

The Damage, Healing, and Death page says "For each full day of complete rest, a character or monster recovers 1d3 hit points", so a hurt party often rests for days on end. [`Rest.days`][osrlib.crawl.commands.Rest.days] sends them as one command ([#907](https://github.com/mmacy/osrlib-python/issues/907)). osrlib's rulings:

- A rest of several days is that many one-day rests, with the same dice in the same order, the same events, and the same listeners after each day. Only the closing [`RestEndedEvent`][osrlib.crawl.events.RestEndedEvent] is new.
- The command log lists the days that ran as one-day rests, with any commands that listeners ran between them, and never the long command. A replay runs no listeners, so it has to run every command in the order it happened. The session then runs a [`ConcludeRest`][osrlib.crawl.commands.ConcludeRest], which emits the `RestEndedEvent` and changes nothing, so the log has a command for that event too and the replay matches the original event for event.
- The rest stops when a wandering encounter interrupts it. The interrupted day isn't counted and heals nobody.
- The rest stops when the party's rations won't feed every member at the next feeding, so the players decide before anyone goes hungry, not after. The SRD's Time, Weight, Movement page says "As game time passes, the referee should pay attention to resources that the party consumes. For example: food, water, fuel for light sources". It stops for water in the same way, when nobody carries a waterskin. In town nobody goes short, so neither stops a rest there.
- The first day always runs, so a party with no food can still rest a day at a time.
- The rest stops at the end of a day on which a member dies. The *Raise Dead* page says "The caster can raise a person that has been dead for no longer than four days per level of the caster above 7th", so days that pass unnoticed can put a dead member out of reach.
- The rest stops when a member leaves the party, such as a retainer who deserts, or when anything else changes where the party stands, such as a trigger that opens an encounter or moves the party. A trap's effect from a trigger's `ApplyHazard` counts as any other cause does: one that kills a member ends the rest as a death, and one that drops the party elsewhere ends it as a change.
- When the last day asked for passes, the rest is complete, whatever else happened that day.
- If the game enters `victory`, `left`, or `game_over` during a rest, the rest stops. The engine skips `ConcludeRest` and emits no `RestEndedEvent`.

[`PlayerView.rests`][osrlib.crawl.views.PlayerView.rests] states what each kind of rest will do from now. It rolls nothing and says only that a day's hit points are rolled. `RestView.can_be_interrupted` is true for every rest in a dungeon, even on a level whose author turned the wandering checks off, because a false would tell the players so. `RestView.heals` leaves out a companion the referee controls, whose hit points the players don't see.

Locked by `test_long_commands.py::TestALongRest` and `TestWhatARestWillDo`, and `test_hazards.py::TestATriggerDuringALongRest`.

### Doors: forcing, noise, swing-shut, locks

Doors follow these rules:

- Any attempt to force a door makes noise for the next wandering-monster check, because the banging is the same either way. On a level whose checks are off, no check follows, so the session records no noise. Only a *failed* attempt denies the party surprise against the room beyond, exactly as RAW is written.
- A door the party opened swings shut once the party is in neither cell beside it, unless it's wedged. RAW's "likely to swing shut" becomes always, so a party that wants a door to stay open behind it has to wedge it. A door that a monster opens in a chase or in a tactical battle, or that a referee's `SetDoorState` opens while it's shut, doesn't swing shut behind the party, even when the party opened it earlier. Locked by `test_pursuit_doors.py::test_a_door_a_pursuer_opens_stays_open_when_the_party_had_opened_it_first` and `test_exploration.py::TestDoors::test_a_door_a_referee_opens_after_the_party_opened_it_stays_open_behind_the_party`.
- A stuck door that was forced is stuck again once it shuts, unless [`forced_doors_stay_unstuck`](#forced_doors_stay_unstuck-default-off) is on, which frees it for good. The SRD says nothing about whether it sticks again.
- A failed attempt to pick a lock locks that thief out of that lock until the thief's next level.
- A thief knows whether a pick opened the lock, so a failed pick reports `exploration.door.pick_failed` to the players. The SRD's Thief page has the referee hide only some rolls: "The referee should roll for hear noise, hide in shadows and move silently on the player's behalf, as the thief does not immediately know if the attempt was successful." Open locks isn't among them. The roll itself stays the referee's.
- A thief at a door with no lock finds that out at once, with no roll and no time spent, and the party remembers it. Opening the door, or trying to force it while it's stuck, teaches the party the same thing, because a lock without a key stops both before the party can try the door. RAW says nothing about picking a door with no lock, so this is osrlib's reading.
- The first `OpenDoor` that finds the door stuck or locked reports `exploration.door.stuck` or `exploration.door.locked` to every player. The first `ForceDoor` that finds a lock does the same. The command is accepted and the door stays shut. Discovery costs no time, toll, roll or noise. The same obstacle on the next try gives a refusal instead. The tactical action keeps its own checks and never spends an action to discover an obstacle.
- `EdgeView.door_stuck` and `door_locked` record the party’s observations. A failed shove marks a stuck door, and a failed pick marks a lock. A hidden hold or wizard lock gives the same mark as a physical obstacle, so its secret expiry or removal leaves the last observation in place. If `OpenDoor` gets past a previously stuck door and reaches a lock, it reports the lock even if known and clears the stuck mark. Lifting a known *wizard lock* clears only a lock mark first learned under that known spell. Opening a door clears both marks, and unlocking or freeing it clears the corresponding mark. A *knock* opens the door, and the view still identifies a known *wizard lock* separately.
- `OpenDoor` and `ForceDoor` read the lock last, after a hold, whether the door is stuck, and its gate. So a refusal for any of those reports one true fact and nothing about a lock, and a refused command records nothing. An `OpenDoor` at a locked, stuck door hears `exploration.door.stuck` from every member, the one who carries its key too, and the key doesn't turn. A `ForceDoor` at a locked door that isn't stuck hears `exploration.door.not_stuck`. Only a door that would otherwise open, or a stuck door that would otherwise be forced, reports a lock. The SRD lists stuck and locked doors separately and gives no order for trying them, so the order is osrlib's.
- A party at a door that stands open sees whether it has a lock, so the pick-lock map and `PickLock` count an open door with no lock as known not locked, and a `CloseDoor` records it so the party still knows once the door is shut. This holds however the door came to be open: it started open, the party opened it, a referee opened it, or a *knock* did. A *wizard lock* holds only a shut door, so an open door shows nothing of one the party doesn't know of, and a key never shows. Locked by `test_door_refusal_order.py`.
- Each character may listen at a door once. Listening costs no time, and the engine rolls it whatever is behind the door.
- Undead make no noise, so silence at a door doesn't say whether the room is empty. That's the rule that a result never reveals hidden state, applied to exploration.

Locked by `test_exploration.py::TestDoors` and `TestListening`, and the failed pick by `test_pick_lock_failed.py`.

### Knock, hold portal, and wizard lock act on a door's state

The three door spells are cast at a door and change its [`DoorState`][osrlib.crawl.dungeon.DoorState]. The SRD names doors, gates, chests, and other portals and items. osrlib has a lock state only for doors, so the spells act on doors, and a referee rules on a cast at a chest or another container.

- A cast names its door with a door reference, which [`door_ref`][osrlib.crawl.dungeon.door_ref] builds. The door has to be on a side of the party's cell and known to the party, as for the door commands. That reach keeps *hold portal* and *wizard lock* within their "10’" and *knock* within its "60’". osrlib has no line of sight beyond the party's cell, so *knock* doesn't reach farther doors (osrlib's reading). A battle declaration can't name a door.
- *Knock* "Causes locked, barred, secured, or stuck doors, gates, chests, and so forth to open." The door opens and counts as opened by the party, so it swings shut behind it. A lock is unlocked, as a picked lock is. A stuck door is stuck again once it shuts, as a forced one is, unless [`forced_doors_stay_unstuck`](#forced_doors_stay_unstuck-default-off) is on, which frees both for good. A secret door is a target only once it's found, because the page says "they must be known to the caster". The door's gate still applies, as it does to a thief's pick, so a *knock* at a door whose gate the party doesn't meet is refused before the copy is spent (osrlib's reading).
- *Knock* on a held door opens it, and the hold ends, because "A knock spell opens the held portal instantly" and a hold's one effect is to keep the door shut. *Knock* on a wizard-locked door opens it and leaves the lock, because "Bypassing does not destroy a wizard lock", so the lock applies again once the door shuts.
- *Hold portal* lasts its "2d6 turns", rolled when the spell is cast on the effects stream, the stream that rolls spell durations. The hold ends when the clock reaches its last round, wherever the party is, with an `exploration.door.hold_ended` event: a player event when the party knew of the hold, and a referee event otherwise. "Creatures with at least 3 Hit Dice more than the caster can open the held portal with one round of effort": a party member at least 3 levels above the caster opens the door with `ForceDoor`, whether or not it's stuck, with no roll and one round of time, and the hold ends. Any other `OpenDoor` or `ForceDoor` is refused with `exploration.door.held`.
- A hold that the party doesn't know of, because the referee placed it, plays as a stuck door, so no refusal names the hold. At a door the party knows isn't stuck, such as one it has opened before with `OpenDoor` or one freed under [`forced_doors_stay_unstuck`](#forced_doors_stay_unstuck-default-off), the refusal still shows that something has changed. `OpenDoor` reports `exploration.door.stuck`, and a `ForceDoor` is accepted and fails as a failed attempt at a stuck door does: the same `exploration.door.stuck` event, the same noise and alerted area, and no time. It makes the same open-doors roll a stuck door gets and ignores the result, because no roll could open the door, so a hold the party doesn't know of never moves a draw. A door that isn't stuck reads as stuck under such a hold, so `ForceDoor` there is accepted too, where it would be refused with `exploration.door.not_stuck`. Once the hold ends, the door plays as itself again: a door that isn't stuck opens, and `ForceDoor` there is refused with `exploration.door.not_stuck`. A member at least 3 levels above the hold's caster still breaks it.
- *Wizard lock* is permanent and locks any door, with or without a lock. `OpenDoor` and `ForceDoor` report `exploration.door.locked` at a wizard-locked door as at any locked door, so trying the door doesn't tell the party which kind of lock holds it. The caster passes, as the page says: "Can freely pass through any portals locked by their own spell", and so does a living member whose class casts arcane spells, at least 3 levels above the caster ("Magic-using characters 3 or more levels higher than the caster of wizard lock may pass"). A member who passes the lock is named in an `exploration.door.wizard_lock_passed` event, and the party knows of the lock from then on.
- A thief can't pick a wizard lock. The page lists the ways past one, and a thief's open locks isn't among them. A pick at a wizard-locked door that the party doesn't know of reads as any failed pick: it spends the turn, makes the open-locks roll an ordinary pick makes and ignores it, reports `exploration.door.pick_failed`, and locks the thief out of the door until their next level. The referee's roll event gives the chance as 0. Once the party knows of the lock, the pick-lock map and the command refuse every thief with `exploration.lock.wizard_locked`.
- A party's *hold portal* on a door that's held already keeps the higher of the two casters' levels and the later of the two ends, so a party can't weaken a hold it doesn't know the strength of. The cast reports the same events either way, and the party knows of a hold from then on, but not its strength. A referee's `SetDoorState` replaces a hold, stronger or weaker, because it's the referee's ruling.
- A party's *wizard lock* on a door that already has one at the new caster's level or higher leaves the old lock and its caster, so a party can't take a stronger lock over and then pass it. A higher new lock replaces the old one. The cast reports the same events either way (osrlib's reading).
- A pick at a wizard lock that the party doesn't know of locks the thief out of the door. When the lock is lifted while the party knows of it, the session gives those attempts back, so the thieves can pick an ordinary lock that remains. When the party doesn't know of the lock, the attempts stay used, because a refund would show that something about the door had changed.
- An adventure writes a wizard lock in [`DoorSpec.wizard_lock_level`][osrlib.crawl.dungeon.DoorSpec.wizard_lock_level], with the caster's level, and a referee places or lifts a hold or a wizard lock with `SetDoorState`. The party doesn't know of a hold or a lock that the author or the referee placed until play shows it, so the player view of such a door is the view of a door without one.
- The SRD's Dungeon Adventuring page has monsters open doors, and these spells can stop them: "Monsters that live in the dungeon can usually open doors (even stuck doors), unless they are blocked, magically closed, or wedged shut with spikes." osrlib's monsters never walk through doors on the map. A pursuit reads the one door the party flees through with `Evade.through`, as [Evasion and pursuit](#evasion-and-pursuit) describes. A held door there stops every pursuer except a creature with at least 3 Hit Dice more than the hold's caster, and a wizard-locked door stops every pursuer except NPC adventurers with a magic-user 3 or more levels above the lock's caster. Otherwise a hold the party casts stops only the party.

Locked by `test_door_spells.py`.

### Dispel magic ends holds and wizard locks on the doors of its cell

The OSE SRD's *Dispel Magic* "ends spell effects within a 20’ cube area", and "Effects created by lower level casters are automatically dispelled. Effects created by higher level casters have a 5% chance per level difference of not being dispelled." *Hold portal* "Magically prevents a portal (e.g. door, gate, etc.) from being opened", and the *Wizard Lock* page says "The magical lock is permanent". Both are spell effects, so a dispel can end them.

- A dispel's area is the targets the cast names, as it is for the effects in the ledger. A dispel cast at a cell reference centres its 20’ cube on that 10’ cell, so it reaches the four doors on the cell's sides, a secret door the party hasn't found included (osrlib's reading). A dispel cast at a creature, or with no target, reaches no door. A battle declaration of *dispel magic* names a group, so it reaches no door either.
- Each hold and each wizard lock gets the roll a ledger effect gets, at the level of its caster: the hold's `hold_caster_level` and the lock's `wizard_lock_level`. An effect of the dispelling caster's level or lower ends with no roll. An effect of a higher-level caster takes one d% on the magic stream and survives on a roll at or under 5% for each level of difference. The rolls go north, east, south, west, the hold before the lock, after the kernel's own rolls, so a dispel draws more only when a door it reaches has a hold or a lock of a higher-level caster.
- An ended hold reports `exploration.door.hold_ended`, and an ended wizard lock reports `exploration.door.wizard_lock_dispelled`. Each is a player event when the party knew of the hold or the lock, and a referee event otherwise, as the masking rules for an unknown hold and an unknown lock require. An ended lock that the party knew of gives back the picks made at it, as a lifted one does. A dispel that ends a hold or a lock the party knew of reports as a cast that worked, `magic.cast.cast`, even when it ended nothing in the ledger. One that ends only a hold or a lock the party didn't know of keeps `magic.cast.no_effect`, the report of a cast that ended nothing, because the players saw nothing end.

Locked by `test_dispel_doors.py`.

### Searching and traps

A search covers the party's current cell, costs a turn, and reveals every matching hidden feature on the cell. A `room_traps` search also reaches the cells beyond the cell's doors and the threshold the party can see into. Finding a trap protects the party from a room trap but not from a treasure trap.

Searching:

- The cell is the SRD's 10' × 10' search area.
- Each character may search a cell once for each kind of search: `secret_doors`, `room_traps`, and `construction`.
- The engine rolls a search whatever the cell contains.
- A `room_traps` search also covers the searched cell's door edges. So the party can find an `open`-trigger trap on the far side of a known door from the side it threatens, before opening the door.
- A `room_traps` search also covers the threshold: each cell beside the searched cell that the party can see into, across an open side or through a door that stands open at the time of the search. An `enter`-trigger trap of another area on that cell can be found there, before the party steps onto it. The SRD lets adventurers "search a 10' × 10' area for room traps", and a trap's trigger is an action such as "walking into a specific area", so a party that searches the floor ahead before it walks on finds the trap before it rolls. A shut door hides the floor beyond it. The find states the side the party looked across, as a find through a door states the door's side.
- A member who searched a cell while a door was shut has used that cell's `room_traps` attempt, and opening the door doesn't give it back. A refund would also give the member a second chance at the trap of the cell's own area, which the SRD's one chance rules out: "Each character can only make one attempt to search a specific area or item." Another member can search, or the same member can search from another cell beside the threshold. Shutting the door again doesn't make the party forget a trap it has found.
- The player view shows a trap found on the threshold in `EdgeView.trap_state` on an edge the party can see across, an open side or a door that stands open, between a cell the party knows holds the trap and a cell the party has walked outside the room. The cells known to hold the trap are the cell where a search found it and the area's walked cells. A shut door shows nothing, because the party can't see the floor beyond it. A side whose other cell the party has only seen shows nothing, so whether a side is marked never tells the players whether a cell they haven't walked belongs to the room. The edge shows the state the party last learned, so a referee's `SetTrapState` that the party witnesses disarming or springing it shows `removed` or `sprung` there, and one that arms it clears the edge.
- An undiscovered secret door hides its trap along with itself, because a search result never reveals hidden state.
- Discovering a secret door clears the `room_traps` attempts of both cells that the door's edge joins. Without that, a cell searched before the discovery would keep its trap hidden for good, because each character searches a cell once. The discovery is new information about both cells' 10' squares, so osrlib lets the party search again on either side. That holds whichever side the discovery named, and whether it came from a `secret_doors` search or from the referee's `SetDoorState` with `discovered=True`. Every other attempt, on those two cells or anywhere else, stays as it was. When the referee's `SetDoorState` with `discovered=False` hides a discovered secret door again, both cells get their `secret_doors` attempts back, so the party can look for the door again from either side. Hiding a door that was never discovered gives nothing back.
- A `secret_doors` search also finds the caches and transitions that the author hid with `FeatureSpec.hidden` and `TransitionSpec.hidden`. This is osrlib's reading, not an SRD rule. The SRD's search for secret doors is a search of "a 10’ × 10’ area", and it scopes its searching rules: "The following stipulations apply to searching for secret doors, room traps, and treasure traps." It gives elves their bonus for doors: "Elves have a 2-in-6 chance of locating secret or hidden doors when searching". osrlib extends the secret-door search to hidden caches and hidden transitions, because one roll searches the cell, so the same 1-in-6 chance, and with it the elf's 2-in-6 for doors, finds a loose flagstone or a trapdoor under a rug. The SRD's Designing a Dungeon page lists "Trapdoors: Leading to a hidden area." among a room's specials, but it gives no way to find one.
- One roll finds every hidden thing on the cell: each undiscovered secret door on its sides, each hidden cache there, and each hidden transition there, as one `construction` roll finds every construction trick on a cell. The one-attempt rule covers the cell, not each thing in it: "Each character can only make one attempt to search a specific area or item."
- Until the party finds a hidden cache or transition, the player view leaves it out, and every command that would use it gets the rejection that the same cell gets with nothing there. A hidden cache in a keyed area whose monsters remain stays hidden until it is found, and then the monsters guard it.
- A party that arrives on a hidden transition's cell by taking the transition that it leads back to has used the way, so the session records the hidden end as found. A trap's slide or a referee's placement onto the cell doesn't find it.
- The referee's `SetHiddenState` sets a hidden cache or transition found, or hidden again. Hiding a found one again gives every member back their `secret_doors` attempt on each cell where a search finds it, as arming a known trap gives back the searches for it. The players saw the thing, so the refund shows them nothing new. Hiding one the party never found changes nothing, and no attempt comes back.

Finding a trap depends on the trap's kind, because in B/X anyone can find and avoid a room trap, and only a thief can take a treasure trap out:

- A found room trap never springs, at its area's edge or at one of its doors. The party walks around the known pit.
- A found treasure trap still rolls its spring chance on every `TakeTreasure`, until a thief removes it or a referee's `SetTrapState` disarms or springs it.
- When a referee's `SetTrapState` arms a room trap the party knew of, the `room_traps` attempts come back on the cells the party knows lie at the trap: the area's walked cells, both cells of each edge where the party found the trap from outside or a door sprang it, and their neighbours across an open side or a door the party knows of. The session works the cells out from what the players know, never from the room's authored cells, so the refund can't show how far the room reaches. It doesn't read whether a door is open. A member who searched a cell beside a part of the room the party never walked, and found nothing there, doesn't get that attempt back. The players see that cell's attempt stay spent, as it would beside any other cell, and the member can search the cells the refund reaches.
- Each character may try once to find a treasure trap and once to remove it, until a referee's `SetTrapState` arms a trap the party knew of again, which gives the tries back. The SRD says removal "may be attempted only once per trap", and it doesn't say what a failure does. By default, a failed removal springs the trap on the thief, which is the classic reading.
- With the ruleset's `failed_trap_removal_springs` off, a failed removal leaves the trap armed, and the party still knows where it is. In the SRD, a trap springs "when a character performs the action that triggers a trap", and the action that triggers a treasure trap is opening the cache. So the trap gets its spring roll at the next `TakeTreasure`, as any found treasure trap does. The thief who failed can't try again, and another thief can.
- The engine reports the player-visible `exploration.trap.safe` only for a known treasure trap whose trigger resolved without springing. Past a found room trap, the engine rolls no die, so there's nothing to report. An unknown trap's spring die is visible only to the referee.

How a room trap springs:

- A room trap's `trigger` is the action that springs it. `enter` rolls when the party enters a cell of the area. `open` rolls when the party opens a door of the area, through `OpenDoor` or a successful `ForceDoor`. The same roll comes on every opening, until the trap springs, unless it resets, or a referee's `SetTrapState` disarms or springs it.
- `leave` rolls when the party goes from a cell of the area to a cell outside it on its own feet: a `MoveParty` step, a walk through a passage, a climb by `UseStairs` from a cell of the area, or the move back out of a keyed area after the party evades its monsters. A step between two cells of the area doesn't roll it. A trap's slide and a referee's `PlaceParty` don't roll it either, because the party doesn't walk. So a room whose only way out is a staircase can still spring its `leave` trap. The trap rolls before the step or the climb resolves, so a spring that carries the party down a chute, leaves no one standing, or leaves the party unable to walk cancels the step. `MoveParty`, `UseStairs`, `TravelToTown`, and `EnterDungeon` make the same test before they move the party: a party can't walk while it's overloaded, while a living member is paralysed, asleep, or otherwise can't move, or while every living member is confused. A petrified member doesn't stop it, as "A petrified member comes along as a dead member's body does" says. Movement time follows the distance the party covered, so the cancelled step or climb takes no movement time, because the party never took it. An `enter` trap rolls after the step, so a party that an `enter` trap's chute carries away has taken its step and spends the step's time. The spring hits the first member in marching order who stands, as the other room triggers do. The SRD says only that a trap springs "When a character performs the action that triggers a trap", and it describes no trap that springs on the way out, so these are osrlib's readings. A `room_traps` search finds a `leave` trap only from a cell inside its area, because the threshold search covers only the floor of an `enter` trap the party is about to step on. The player view shows its state on the area alone, in `EnteredAreaView.trap_state`, and on no edge, because marking the ways out would show how far the room reaches.
- The SRD gives every trap one chance: "When a character performs the action that triggers a trap, there is a 2-in-6 chance of the trap being sprung." A printed adventure often gives a trap its own odds, so `TrapSpec.chance_in_six` holds the trap's chance, with the SRD's 2 as the default. It's part of the trap you write, not a house rule, so it's on the trap and not on the `Ruleset`. The session throws one d6 at every chance, 6 included.
- The SRD says nothing about a trap that springs more than once. A room trap with `TrapSpec.resets` set arms itself again after it springs, so it rolls at every trigger until the party finds it or a referee's `SetTrapState` disarms or springs it. Seeing a trap spring is not finding it: the party learns that a trap is there, and the player view shows it as `sprung`, but the party doesn't learn how to avoid it, so it keeps rolling. A `room_traps` search can still find it, and a found room trap never springs. A trap rolls at most once in one command, so a resetting trap whose chute drops the party back into its own area, or into the area of a second trap whose chute leads back, springs once for that command and not again on the chute's arrival. A treasure trap can't reset, because the party empties the cache the first time it opens it.
- A referee's `SetTrapState` with `sprung` stops a resetting trap, as a ruling that it has jammed, until `SetTrapState` arms it again. Arming a resetting trap the party has seen spring makes the party forget it, as arming a found trap does.
- osrlib rolls once for the party's step or door opening, not once for each member. The SRD's wording is "When a character performs the action that triggers a trap", and the party moves as one, so the character who performs the action is the first member in marching order who stands, or the member who forces the door. A statue the party carries doesn't step into the trap. A trap with `affects="triggerer"` hits that one member. So a 6-in-6 pit that resets catches only the leader on each step into it, and the members behind the leader walk in unharmed.
- A door belongs to the area from either adjoining cell, so the blade over the lintel drops on the way out too.
- If one door joins two trapped areas, the far side rolls first.
- Each spring hits the opener: the forcing character, or else the first member in marching order who stands, which leaves out a statue the party carries. If an earlier spring killed the opener, it hits the next member standing.
- A spring needs a victim who stands, so the engine rolls no spring die for a party with no one left standing.
- A spring that carries the party away from the door, like a chute, cancels the springs behind it, because the party is no longer opening the door.

The SRD doesn't settle these spring rules, so they're osrlib's readings.

What a trap does:

- A trap with a transition, like a slide, moves the whole party, because the party model has one location. When the trap allows a save, it moves the party only if at least one victim fails the save, so a party that passes every save stays on the trapped cell. A transition with no save always moves the party ([#167](https://github.com/mmacy/osrlib-python/issues/167)).
- The darts volley resolves as one damage application whose rolls are every dart's die.
- A treasure trap that `TakeTreasure` springs hits the character who reaches in: the command's `recipient_id` when it names one, and otherwise the first member in marching order who stands. This is osrlib's reading.

A treasure trap springs only when its cache is opened, so the model rejects `trigger="enter"` on `kind="treasure"`. Schema version 3 added that rejection, and its lossless migration rewrites the unused value to `"open"` on load. Locked by `test_exploration.py::TestSearching`, `TestTreasureTraps`, `TestFailedTrapRemoval`, `TestDoorTraps`, `TestTwoTrappedAreas`, `TestTrapResolutionCensus`, `TestDiscoveringASecretDoorRefundsTheCellsTrapSearch`, `TestDiscoveringASecretDoorRefundsBothCells`, `TestHidingASecretDoorAgainRefundsItsSearches`, and `test_hidden_features.py`.

### A recovered haul spreads across the party: usable items, even wealth, everyone mobile

When the party takes treasure, the engine spreads it across the party. Items go to members who can use them, each member gets an even share of the wealth, and nobody is loaded past their maximum load. This is a documented adaptation.

RAW never says who physically carries the loot. It says the split is the players' business: "Awarded XP is always divided evenly, irrespective of how the players decide to divide the treasure" (*Awarding XP*). What RAW does state are the consequences: "The maximum load any character can carry is 1,600 coins of weight. Characters carrying more than this cannot move", and "The movement rate of the party as a whole is determined by the speed of the slowest member" (*Time, Weight, Movement*). So if one character took the whole haul, a single pickup could stop the whole party. There's no tabletop referee to say "spread it out", so the engine does.

The engine places the haul in three passes: items, then valuables, then coins. Items go first, while every carrier still has room, because only some classes can use them. Valuables and coins follow, to even out the shares.

- **Items go where they are useful.** The engine prefers a carrier whose class may use the item, judged by the same class policies `validate_equip` enforces, plus a magic item's `usable_by`: the fighter takes the plate mail, the magic-user the arcane wand, the cleric the divine staff. Equipped state is *not* consulted, because the question is where the item belongs, not whether the carrier's hands are full at that moment. When nobody's class can use an item, it still goes in somebody's pack.
- **Gems and jewellery divide by worth, not by count.** Three 50 gp gems against one 300 gp ring is even in objects and lopsided in wealth, and wealth is what a share means. Value is also cheap to move, since a 1,000 gp gem weighs one coin, so balancing it costs the party nothing in mobility. The engine deals pieces richest first, each to whoever currently has the least by value.
- **Coins divide evenly, denomination by denomination.** Every coin weighs 1 whatever its metal, so an even split of a denomination is even in worth *and* in weight. It's the one place where a fair share and a mobile party come to the same thing. The engine doesn't use coins to make up for a big gem: matching a 1,000 gp gem in coin means 1,000 coins of weight, which would immobilise the carrier.
- **Nothing is ever loaded past the maximum load.** The maximum load is 1,600 coins, unless the carrier wears gauntlets of ogre power. A carrier who would go over their maximum load doesn't take the piece, and the engine tries another carrier. So a take can't immobilise anyone whom some other arrangement would have kept moving.
- **What won't fit stays where it lies.** The engine adds the excess to the pile on the party's cell or hex and emits `exploration.item.left_behind`. The party takes the richest denomination first, so a party short on space takes platinum and leaves copper.

Marching order breaks ties without a roll. Set `TakeTreasure.recipient_id` to limit the haul to what one member can carry. `GiveItems` changes who carries the treasure without changing its total value. `DropItems` reduces what the party carries until it [picks the goods up again](#what-the-party-picks-up-again). Locked by `test_exploration.py::TestTreasureDistribution`.

### Light, darkness, and location-bound effects

Light sources:

- Lighting a torch or a flask of oil uses up one, and putting it out forfeits what's left. osrlib doesn't track part-burned items, so relighting starts a fresh one.
- A burning lantern's light goes with the lantern. The lantern stays in the pack while its oil burns, so a member holds at most one burning lantern light for each lantern they carry. A lantern handed over with `GiveItems`, `TakeItems`, a battle's `give_item` declaration, or `RemoveMember` with `give_to` takes its light to the new carrier with the time it has left. A command moves or puts out only the lights of the lanterns it moves. Who chooses decides which lantern goes: a member who gives or drops keeps their light, so an unlit spare goes first and a member with two burning lanterns keeps the older light, while a member who takes from a helpless companion reaches for a burning lantern first. A lantern can leave a member some other way, through a referee's `RemoveItem`, a toll a gate or a trigger takes, or an attack that destroys equipment, and its light then goes out with an `exploration.light.extinguished` event after the command. A save from osrlib 2.18.0 or earlier can hold a lantern light with no lantern under it, because those versions left the light on the member the lantern left. `load_game` marks such a light, which burns on its holder until it runs out, never moves or goes out with another item, and never counts against a lantern the member carries, so that lantern can still be lit. A member whose lanterns all burn can't light another, and `LightSource` refuses it with `exploration.light.already_burning`, because a lantern burns one flask at a time. A torch is used up when it's lit, so a member who lights a second torch while one burns carries two lights, one for each torch. The SRD's lantern entry says "Shutters allow the light to be hidden and the flame protected" and nothing about a lantern set down. A dropped lantern goes out, as `ExtinguishSource` puts one out, with its oil lost and an `exploration.light.extinguished` event, because the session has no light that burns on a cell and lights the party. That's osrlib's reading. Locked by `test_lantern_light_moves.py`.
- When a light effect expires, the session adds `exploration.light.expired` for the players, because the ledger's expiry event is visible only to the referee.
- When the party has no open flame, which is an active `brightness="flame"` effect, lighting needs the tinder box, which works on 2-in-6 each round, RAW.
- `LightSource` with `until_lit` keeps striking as one command. The SRD's tinder box entry says "Using a tinder box takes one round. There is a 2-in-6 chance of success per round." Each strike is still one round and one draw from the `exploration` stream, so the run makes the strikes, the draws, the clock, and the state that the same strikes sent one command at a time make. The run stops when the source lights, after a round that passes with an event the players see, such as a light burning out, a healing from a ring of regeneration, or the day's food and water, and after one turn of rounds, `ROUNDS_PER_TURN`, with no flame. A round whose events only the referee sees doesn't stop the run, and its events stay in the result in order, unless the round changes the party's light, as the end of a *darkness* does, or what the command's checks decide. The work the session does after a command reads only player events and that state, which is why the run still matches single commands. The end of a ring of weakness's onset is such a referee-only round: it sets the wearer's strength, which nothing after a command and no check of `LightSource` reads. The SRD gives no limit on tries, so the bound of one turn is osrlib's, taken from the unit that exploration time is counted in. No round of `LightSource` makes a wandering-monster check, in either form. The closing `LightEvent` reports the strikes in `tries` and the rounds in `rounds`, and an unlit stop's `stopped_by` says whether the limit or an event ended it. The command stays illegal in an encounter and a battle, so the field never stands for a member's action in a round. Locked by `test_light_until_lit.py`.

Darkness:

- A darkness effect on any member puts out the whole party's light while it lasts, because the printed radii cover a marching party. `blocks_infravision` turns off infravision too.
- A darkness effect cast at a dungeon cell stays at that cell. The SRD gives *darkness* "a 15’ radius" and *continual darkness* "a 30’ radius", so the effect puts out the whole party's light while the party stands on that level within the radius of the cell, and the party is lit again when it walks out. osrlib counts the radius in whole ten-foot cells along the longer of the two axes, as it counts a light's reach: 15' reaches one cell around the anchor and 30' reaches three. Walls don't stop it. Searching, the reveal, surprise, and who sees whom in a battle all follow, because they all read the party's light. Locked by `test_darkness_at_a_cell.py`.
- Following RAW, `Search`, `InspectTreasure`, `PickLock`, and reading need light. Searching and listening also work by the actor's infravision.
- The party can move in darkness with `MoveParty`. When the party is unlit and not every living member has infravision, it's surprised on 1-3 instead of 1-2. This is the blind-party adaptation.
- A cell is visible when it's explored or the party stands in it.

Location effects anchor to a cell reference, `cell:{dungeon}:{level}:{x},{y}`, and run their enter hooks in the order they were attached:

- The burning-oil pool. When the party drops oil with `DropItems` and lights it with `LightSource`, the engine puts the pool from [Splash damage is two applications](#splash-damage-is-two-applications) on the cell. Every living member who enters while it burns takes its 1d8.
- Stationary *silence* (see [Silence automates both forms](#silence-automates-both-forms-moving-on-a-failed-save-stationary-on-a-passed-one)).
- *Web*'s blocking cube. Entering it attaches the entangled escape countdown. A web cast on a location lasts the spell's duration on the cell, and the escape params are on the effect.

A spell or a scroll can be aimed only at a cell of the level the party stands on. `CastSpell`, a scroll read with `UseItem`, and a battle's `cast` declaration refuse any other cell reference, and every cell reference while the party is in town, with `magic.cast.unknown_target`.

While a living member is entangled, the party can't move. The party doesn't leave a member behind on its own, and leaving someone is a decision for a referee command.

The web's flammability, *cloudkill*, and the walls stay manual, for the referee. The visible-cell rule is a simplification of the visible flag in the spec. Locked by `test_exploration.py::TestLight` and `TestLocationEffects`, and the cell targets by `test_cast_cell_targets.py`.

### The hour of the day

The SRD counts time in rounds, turns, and days, and gives no hours for day and night. Its Wilderness Adventuring page plays a day at a time ("The players decide on their course of travel for the day."), and its monster pages say what a creature does by day or by night, such as the orc's "active at night" and the vampire's "Must rest in a coffin during the day", without saying when night falls. osrlib supplies the hours ([#548](https://github.com/mmacy/osrlib-python/issues/548)):

- A new party starts at `Adventure.start_hour`, 8 in the morning by default. A [party from another adventure](guides/carrying-a-party.md) continues at the same round and hour. The new adventure sets its own dawn and dusk.
- Day runs from `Adventure.dawn_hour` up to `Adventure.dusk_hour`, 6 and 18 by default, and the rest of the day is night. Both numbers are osrlib's, and an author can set them. A document whose dawn isn't earlier than its dusk fails to load.
- The session's clock still counts the rounds since play started. The day count and the day boundary, when the party eats its rations and a monster's daily uses come back, fall every 24 hours after play starts. With the default start, that's at eight in the morning, not at midnight.
- An hour is six turns. `GameSession.hour` and `GameSession.daytime` report the hour and whether it's day, and the player view shows both, underground too, because the view already shows the time that has passed.
- A `TimeOfDayCondition` holds by day or by night wherever a condition is read: a gate, a trigger, a quest clause, a keyed encounter's `requires`, which is read as the party enters and held for its stay, a wandering row's `requires`, which is read when the row comes up, and a description variant's `condition`.

Locked by `test_time_of_day.py`.

### Time away from an adventure

The OSE SRD's *Time, Weight, Movement* says, “The referee must adjudicate what may be accomplished in a given period of time.” It includes “durations of spells or magical effects” among the resources to track. osrlib uses the party's clock across adventures. Only play advances it. Opening and closing a game take no time.

On a [return visit](guides/campaigns.md#return-to-an-adventure), `ResumeAdventure` applies the elapsed rounds to effects on creatures and places, ends overdue door holds, then reports [missed marks](guides/gates-triggers-quests.md#marks-missed-while-the-party-is-away). Each one-time deadline still matters. For a recurring event such as a patrol, osrlib reports only the latest occurrence so a long absence can't trigger a patrol for every day away. The same limit applies separately to dawn and dusk. Only the referee sees what happened in the party's absence.

Time away counts toward natural healing when the party next meets the survivors of a keyed encounter. It doesn't replace slain monsters or restock treasure. See `test_returning.py` and `test_campaign.py`.

### A level lit by daylight

A level's `LevelSpec.light` is `"dark"` by default, `"daylight"` for a place lit by daylight at every hour, or `"open_sky"` for a place open to the sky, such as a hillside or a ruined courtyard, which is lit by daylight by day and dark by night ([#487](https://github.com/mmacy/osrlib-python/issues/487), [#548](https://github.com/mmacy/osrlib-python/issues/548)). An `"open_sky"` level by day follows every rule below, and at night it plays as a `"dark"` level. When dawn or dusk comes while the party stands on it, a player `LightEvent` at `exploration.light.dawn` or `exploration.light.dusk` says so, and the rules follow the change at once: the party's light, its sight, the monsters' -1, and the vampire's save. Cells the party saw by day stay on its map. A surprise already rolled stands. The SRD's light rules assume the dark. The Hazards and Challenges page says "Characters will usually want to bring a source of light with them on underground expeditions.", "Parties carrying a light in a dark environment usually cannot surprise others", and raises the wandering chance for a party "carrying bright light sources in a dark environment". osrlib reads a daylight level as the place those rules don't cover:

- The party counts as lit without a light of its own, so `Search`, `InspectTreasure`, `PickLock`, and reading need no torch. A darkness effect on a member still puts the light out, as it puts out a torch.
- The party sees every cell that sight reaches from where it stands, with no limit from a light's radius. The reveal floods through open floor and open doors, so it sees past corners, and walls and shut or undiscovered doors stop it.
- A light the party carries doesn't stop the party surprising monsters, because the place isn't dark. The monsters roll for surprise as they do against an unlit party.
- The party is lit, so it's surprised on 1-2, and the blind-party adaptation doesn't apply.
- Light as bright as daylight, such as the cleric's *continual light*, doesn't add 1 to the wandering-monster chance, because the place isn't dark.
- In a battle, every monster group is lit, so every member who isn't blind sees every group.
- A torch or a lantern still burns down when it's lit, and lighting one still needs a flame or a tinder box. Daylight doesn't light a torch.
- Orcs and goblins take −1 on their attack rolls. Their pages say "Hate the sun: -1 to-hit in full daylight.", and osrlib reads a daylight level as full daylight. The goblin page exempts the goblin king and his bodyguards, and osrlib spawns neither.

Orcs and goblins take the same −1 on a dark level when the cleric's *continual light* reaches them, because its page says "The magical light is as bright as full daylight (creatures that suffer attack penalties in daylight are affected)." The light reaches a monster when it's cast on the monster, or when it's on a living member who stands within its 30' radius of the monster's group, measured by the member's distance from the group, as for `EncounterGroupView.lit`. A darkness effect that puts out the party's light puts out a member's *continual light* here too. The magic-user's *continual light* "is not as bright as daylight", so it gives no penalty. A *continual light* cast on a cell gives none either, because an abstract battle measures no distance between a map cell and a group.

The player view shows the setting as `ExploredLevelView.light`, because the players can see the sky, and whether it's day as `PlayerView.daytime`. The setting covers a whole level, and osrlib has no setting for one lit room in a dark level. Locked by `test_daylight_level.py` and `test_time_of_day.py`.

### A vampire in daylight

The vampire's entry in the OSE SRD states "Sunlight: Save versus death each round or be disintegrated." ([#554](https://github.com/mmacy/osrlib-python/issues/554)). The bullet is nested under "Destroying", and the compiler takes it out of manual as a `sunlight` ability of each vampire's template. osrlib plays it like this:

- The save falls once a round, at the end of the round, before the clock moves on, for each living vampire in an open encounter or battle while the party stands on a level lit by daylight. That's every round of a battle, the monsters' free round and the party's free round included, every encounter round, the round of a turning attempt, every round of a pursuit, and every round of a referee's `AdvanceTime`. A vampire whose group takes no turn in the round, such as in the party's free round, still saves. A group that has left the encounter doesn't.
- The save is versus death and draws from the combat stream, in the order of the encounter's groups and their members. Nothing draws on a dark level, at night on an `"open_sky"` level, or with no such vampire present.
- Time the referee advances with `AdvanceTime` is rounds passing, so while a vampire stands in daylight in the open encounter, the span passes one round at a time and each round rolls the saves. Once no vampire is left in the sunlight, because the last one fell or dusk came, the rest of the span passes as it does with no vampire present, and draws nothing more. If the last monster falls, the encounter ends in victory, and in a battle the battle ends in victory with it. The encounter's closing advance to the turn counts toward the span, so the clock still stops where the span ends unless the encounter's minimum of one turn runs past it. Referee time rolls no wandering check and moves no monster, as at any other time, because the referee decides what the monsters do. The effects on a vampire, its regeneration among them, tick each round on every path.
- A failed save destroys the vampire for good. A player `MonsterDisintegratedEvent` comes right after the save, and the death's events, at `combat.death.permanent`, come after that. The "At 0hp: Change into gaseous form; flee to coffin." escape doesn't apply, because disintegration isn't the loss of hit points.
- The vampire counts as slain. The Awarding XP page states "XP is awarded for monsters defeated (i.e. slain, outsmarted, captured, scared away, etc.)", so the party gets its experience when the encounter ends, as for any slain monster, and a keyed area doesn't keep it among its survivors. When sunlight destroys the last monster of an encounter outside a battle, the encounter ends at once with the outcome `"victory"`: in an encounter round, in a pursuit round, where the party hasn't escaped anyone, and after a failed turning attempt, where no battle opens because no monster is left to fight. A battle ends in victory as it does when the party kills the last monster.
- A vampire met in daylight outside a battle saves in the same way, each encounter round. The OSE SRD's other vampire rules, the coffins among them, stay manual.

Locked by `test_vampire_sunlight.py`.

### Wandering monsters

On a hex, use [the daily check](#when-to-check-for-monsters-outdoors). In a dungeon, each level has a chance of wandering monsters, which the SRD prints as 1-in-6. osrlib adjusts that chance with these modifiers:

- +1 for noise since the last check.
- +1 for light as bright as daylight, which is the brightness of the cleric's *continual light* in osrlib's spell data. A torch or lantern flame is the baseline that the printed 1-in-6 already assumes. The +1 doesn't apply on a level lit by daylight, as [A level lit by daylight](#a-level-lit-by-daylight) describes. It doesn't apply while a darkness effect puts out the party's light either, because the bright light is out too.
- −1 while the party hides.

The cleric's and the magic-user's *continual light* differ in brightness ([#487](https://github.com/mmacy/osrlib-python/issues/487)). The cleric's page says "The magical light is as bright as full daylight (creatures that suffer attack penalties in daylight are affected).", so its effect's brightness is `"daylight"` and it adds the +1. The magic-user's page says "The magical light is sufficient for reading, but is not as bright as daylight.", so its brightness is `"reading"`, as the *light* spell's is, and it adds nothing.

The chance is clamped to 0-6, and a chance of zero skips the roll. RAW says only that the referee "may increase" or "may decrease" the chance and gives no amounts, so osrlib sets each modifier at 1.

The decrease is for hiding, not for resting, because the SRD ties it to an out-of-the-way place: "If the party rests quietly in an out-of-the-way location, the referee may decrease the chance of wandering monsters being encountered."

- A plain `Rest` checks at the level's chance, plus noise and light, so wandering monsters can interrupt a rest in a dungeon.
- A `Rest` with `hidden` set takes the −1 on every check during the rest. The game or the referee decides whether a place is out of the way, and the session accepts the flag as given.
- On a level with the printed 1-in-6 chance, a hidden rest brings the chance to zero, so the session rolls no check. On a level with a higher chance, or with noise or bright light, it still rolls.
- In town, the session accepts `hidden`, and it changes nothing there, because no checks run in town.

A level can turn its checks off with `WanderingSpec.enabled` set to `False` ([#494](https://github.com/mmacy/osrlib-python/issues/494)). The Dungeon Adventuring page says "The referee makes checks as applicable." and "A check is typically rolled once every two turns in the dungeon.", so a level where no check applies is the referee's call, and the author makes it for the level. On such a level the session makes no roll and emits no `WanderingCheckEvent`, whatever the light. Forcing a door there makes no noise for a later check, because no check follows, so the party carries no noise to the next level it enters, however soon it leaves. A `chance_in_six` of 0 keeps its meaning: a level with wandering monsters only after noise or under bright light. Locked by `test_wandering_off.py`.

Dungeon checks stop during encounters and battles. Dungeon Adventuring describes wandering monsters as "moving in the direction of the party." They can't be surprised in a dungeon, though the party can. NPC adventurers still check for surprise. See `test_exploration.py::TestWandering` and `test_rest_hiding.py`.

#### When to check for monsters outdoors

Wilderness Adventuring gives the frequency but leaves the hour to the referee.

> **Frequency:** A check is typically rolled once per day, but the referee may choose to make more checks: up to three or four per day.

The first time the clock advances outdoors after each dawn, osrlib rolls 1d12 and schedules a check that many hours later. The new roll replaces a check that hasn't been made, and a check whose hour would be the next dawn or later never comes. So there's at most one check from each dawn to the next. A party that sets out late in the day has a smaller chance of a check before dawn, because it spends less time outdoors.

[`Travel`][osrlib.crawl.commands.Travel] and [`Rest`][osrlib.crawl.commands.Rest] make the check. If it comes due during an encounter, or while time passes in any other way, it waits until the party next marches or rests outdoors. [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime] never brings an encounter itself. Once due, a check lapses at the next dawn, when the party enters a town or a dungeon, or if it came due while the party [ran from monsters](#a-day-of-flight).

See `crawl/_travel.py`, [`DayCheck`][osrlib.crawl.states.DayCheck] and `test_travel.py::TestTheDaysCheck`, especially `test_dawns_roll_replaces_a_check_that_has_not_come`, `test_a_check_that_comes_due_at_another_moment_waits_for_the_next_march_or_rest` and `test_a_check_lapses_in_town_and_at_dawn`.

#### Which hex supplies the encounter

Wilderness Adventuring says “The chance of encountering a wandering monster depends on the terrain being explored”. Hazards and Challenges adds “Each area should have its own table of wandering monsters, which the referee rolls on when an encounter takes place.”

Use the terrain of the party's true hex when the check falls. A [zone](guides/settings-and-hex-maps.md#choose-what-the-party-can-meet) can replace the chance, the table or both. If the chosen row's condition fails, nothing appears. The game makes no second roll. Dungeon modifiers for noise, light and hiding don't apply.

An encounter on the last step stops the party on its old hex with 100% of the distance covered. Only the rounds the party walked count toward that distance and the day's march. A round lost to surprise belongs to the encounter.

If the party stays on that hex, the next [`Travel`][osrlib.crawl.commands.Travel] can cross the boundary in zero rounds, even after the day's march runs out. A waiting encounter check comes first. Crossing takes no time, so it schedules no new check and starts no new marching day. Even after a night in camp, the party can [stray](#how-far-the-party-strays) on the course of the day it marched there. Roll if this is that day's first unsafe crossing.

See `crawl/_travel.py` and `test_travel.py::TestTheDaysCheck`, especially `test_a_round_lost_to_surprise_belongs_to_the_encounter_and_not_to_the_march`, `test_something_met_on_the_last_step_keeps_the_party_on_its_hex_until_it_is_dealt_with` and `test_a_zones_own_table_names_what_comes_and_a_row_can_wait_for_a_flag`. See also `test_losing_the_way.py::test_a_crossing_finished_after_camp_uses_the_previous_days_course_in_secret`.

#### Interrupted sleep in camp

Wilderness Adventuring calls for checks as part of the daily sequence. “The referee makes checks as applicable.” Damage, Healing, and Death says “If the rest is interrupted, the character or monster will not heal that day.” Rules of Magic lets a spell caster memorize spells only “after an uninterrupted night’s sleep.”

Even a party that rests all day faces a check. An encounter interrupts the current rest even on its last round. Whole turns already spent resting count toward recovery from fatigue and exhaustion. The interrupted rest gives no sleep or natural healing, so the party has to start it over after the encounter. In a rest of several days, completed days still count.

See `crawl/exploration.py` and `test_travel.py::TestTheDaysCheck::test_an_encounter_in_camp_has_a_fire_and_ends_a_rest_that_the_party_can_begin_again`.

#### Surprise on a hex

Encounters says “Each side that is not already aware of the other’s presence rolls 1d6.” Wilderness Adventuring allows surprise on either side of a wandering encounter.

> Wandering monsters are encountered 4d6 × 10 yards away.

The distance falls to “1d4 × 10 yards” if either side is surprised. Both sides normally roll outdoors. In the dark, a visible [campfire](#campfire-light) or carried light gives the party away, so the monsters skip their roll. The dungeon rule for wandering monsters doesn't apply here.

See `crawl/encounter.py` and `test_travel.py::TestGettingAway::test_monsters_that_are_surprised_never_see_the_party_go`.

#### The party's first decision

Encounters says “Any sides that are not surprised decide how they will respond to the encounter.” When both are surprised, “neither side has any advantage.”

A wandering group that attacks on sight can still be hundreds of feet away. Unless the attackers alone gained surprise, osrlib gives the party an order before battle on a hex. The party can try [`Evade`][osrlib.crawl.commands.Evade]. If it spends a round instead, the usual rules for surprise and reaction apply. Attackers that alone are surprised lose one round. If the party spends that round on anything but `Evade`, battle begins when it has passed.

In forest and jungle, a party that alone is surprised by attacking or hostile monsters still gives its first order, because dense woodland gives it [a chance to evade](#cover-and-surprise-during-evasion). If `Evade` fails, a day of flight begins. Any other order that takes a round comes too late, whether it's talk, a wand or a holy symbol. The monsters take their free round, and nothing else comes of the order. Everywhere else the monsters take that round at once.

A referee who explicitly sets `stance="attacks"` on [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] starts battle immediately.

See `crawl/encounter.py`, `test_travel.py::TestTheDaysCheck::test_a_party_that_sees_its_attackers_gives_the_first_order`, `test_travel.py::TestTheDaysCheck::test_attackers_that_are_surprised_lose_one_round`, `test_travel.py::TestGettingAway::test_a_party_surprised_in_a_forest_can_run_before_the_monsters_act` and `test_travel.py::TestGettingAway::test_an_order_that_takes_a_round_comes_too_late_in_an_ambush`.

### The encounter procedure

When an encounter opens, the game checks surprise, sets the distance and determines the monsters' reaction. Awareness, a specified distance or a fixed stance can replace a roll. See [surprise on a hex](#surprise-on-a-hex) for wilderness distances.

Distance:

- In a dungeon, the engine rolls 2d6 × 10' and caps the result at the longest unobstructed straight sight line from the party's cell. RAW rolls 2d6 × 10' only "if there is uncertainty", because "the situation in which the encounter occurs often determines how far away the monster is". osrlib reads the walls around the party's cell as that situation.
- A keyed encounter's roll is capped at the keyed area's extent from the party's cell instead: the grid distance to the farthest cell of the area, at least one cell. The party has just walked in, so the monsters are in the room with it, and the sight line back down the corridor it came from isn't the situation. Inside a rectangular room the two measures agree, but the sight line of a party that has just stepped in through a doorway or an open edge runs back down the corridor, which would let the distance grow by the corridor's length. A party that came up the stairs into the middle of a room meets the monsters no farther than the room's farther half, and an area that bends round a corner reaches its far end, because the cap ignores the walls inside the area. Wandering monsters come from outside, so they keep the sight-line cap. The roll is still made, so the draws are the same and only the distance differs. An author who knows where the monsters stand sets `KeyedEncounter.distance_feet`, from 0 to 120, and then the session rolls no distance but still caps the author's at the area's extent.
- The sight line runs in the four grid directions, through the edges that sight crosses: open floor, and open doors that aren't secret. In a rectangular room, that's the room's extent from the party's cell. Down a straight corridor, it's the whole passage, so the printed 20'-120' range stays available wherever the space allows it.
- The shortest distance is one cell, 10', so a sealed cell never gives 0'.
- Darkness never shortens the line, because light decides surprise, not distance. A monster the party can't see is still exactly as far away as it is.
- In a dungeon, a distance the caller supplies is capped the same way as a rolled one, so a referee spawn's `distance_feet` is a ceiling: a group never appears farther away than the encounter's space allows. A group that joins an open encounter is capped by that encounter's space, the keyed area's extent when the encounter is the area's and the sight line otherwise.
- The cap draws nothing from the stream.

Surprise:

- A keyed encounter's monsters expect the party when the area's flag says so.
- A failed attempt to force a door alerts the room.
- When the party carries light in darkness, the monsters don't roll for surprise at all. On a level lit by daylight, they roll.
- A successful listen at a door makes the party aware of the monsters.
- Surprise gives the other side one free round, however the battle starts. Surprised monsters give the party a free battle round, in which the monsters hold while the party acts. A surprised party loses an encounter round, in which hostile or attacking monsters can open battle with a surprise round that the session runs.

Reaction: the SRD's reaction table assumes a referee who decides what each result means in play. osrlib sets the monsters' stance, their attitude toward the party, from the 2d6 roll:

- 2 or less: the monsters attack. On a hex, check [who decides first](#the-partys-first-decision).
- 3-5, hostile: the monsters attack at the end of the next encounter round, unless the party has started to evade or a parley has improved the stance.
- 6-8, uncertain: the monsters wait, and the engine rolls the reaction again at the end of the round, with no modifier, unless they answered a parley in that round.
- 9-11, indifferent: the party can pass freely.
- 12 or more: the monsters are friendly.

Only monsters in the attacking and hostile stances pursue a party that evades.

A parley moves the stance one step ([#898](https://github.com/mmacy/osrlib-python/issues/898)). The Encounters page says "PCs may attempt to communicate with monsters. Opening an encounter in this way can influence the monsters’ behaviour", and that when one character speaks, "that character’s NPC reactions modifier due to CHA ... is used to modify the monster reaction roll." It doesn't say what a second roll does to monsters that have already reacted. If each roll replaced the stance, a friendly group that the party went on talking to would attack about as often as a group of strangers. So osrlib reads the page's word "influence" as a nudge:

- The party can parley any number of times. Each parley is a reaction roll with the speaker's CHA modifier, and the stance moves one step toward the row it names: attacks, hostile, uncertain, indifferent, friendly.
- A parley never takes a stance below uncertain. Talk alone never starts a fight with a group that was willing to talk. The opening roll, the later rolls of an uncertain group that the party keeps waiting, an attack by the party, a failed turning, and what the author writes are what make a group hostile or bring it to blows.
- A hostile group can be talked round: a roll that names a better row makes it uncertain, and its deadline no longer applies. A roll of hostile or attacks leaves it hostile, with the deadline it had. A group whose stance is attacks can be talked down to hostile the same way, and then it gets a deadline, so it still attacks unless the party talks it round. Talk neither puts the attack off nor brings it on, so a group whose attack is due at the end of the round attacks then. Before, every hostile answer set a new deadline.
- An attack outside a battle can be forgiven. Surprised monsters lose a round, so the party can talk to a group it has attacked before that group strikes back. When a parley, or the later roll of an uncertain group, brings the group to indifferent or friendly outside a battle, the group forgives the attack: the party can leave it with `PartWays` and use a feature in front of it, and the area remembers it as calm. The SRD is silent on this, so it's osrlib's ruling. It keeps the stance the players see and the commands they can give in step.
- An uncertain group that answers a parley isn't rolled for again at the end of the same round. The answer is its reaction for the round, and a second roll could turn a talk into a fight with no act of the party's between them. An uncertain group that the party meets with silence, by a `Wait` or another act, is still rolled for each round and can still attack.
- A group whose stance is fixed answers with the stance it keeps, and rolls nothing, as [What an adventure author fixes about a keyed encounter](#what-an-adventure-author-fixes-about-a-keyed-encounter) says.

A calm group is one whose stance is indifferent or friendly. The SRD's row for indifferent is "Indifferent, may negotiate", so osrlib reads a calm group as one that lets the party act in front of it, and gives the players a way on that needs no referee:

- `PartWays` leaves a calm group. It takes one round and ends the encounter with the outcome `"departed"`. The party stays where it is, a wandering or spawned group is gone, and a keyed group stays in its area. Any other stance refuses it with `encounter.part_ways.not_calm`, and a pursuit with `encounter.part_ways.mid_pursuit`. A party in which nobody can act isn't refused, because the monsters let it be and otherwise it could only wait.
- A `Wait` in front of a calm wandering group does the same: wandering monsters were on their way somewhere, so they go. A group that a referee's `SpawnMonsters` or `SpawnNpcParty` placed is there for the referee's reason, so it stays until the party leaves it. When such a group joins wandering monsters, a `Wait` sends neither away.
- Any other `Wait` outside a dungeon chase emits `EncounterRoundPassedEvent` to the players, with the stance the monsters kept through the round, before the monsters act on it. In a dungeon chase, `Wait` produces a `PursuitEvent`. On a hex it [stops the flight](#stopping-to-face-pursuers).
- `UseFeature` works during an encounter with a calm group, for a feature the party can reach, and `exploration.feature.not_calm` refuses it in front of any other. A use that takes no turns takes one encounter round, because every act in an encounter does. A use with turns takes those turns, makes no wandering-monster checks, because the checks stop during encounters, and doesn't end the encounter. Its turns count toward the party's next required rest, as they do with no encounter open.

In an encounter, every offensive act goes through `EngageBattle`, except for an item: a scroll, a wand, a staff, or a rod can be used outside a battle. A use of the party's that damages one of the encounter's monsters, kills it, puts a condition on it, or makes it roll a saving throw is an attack, whether or not the save holds. So a wand of paralysation, a *web*, a wand of fear, and a *charm person* are attacks, and so is a *disintegrate* that kills with no damage roll. The monsters turn hostile, and those that don't run off and aren't charmed attack at the end of the round or when their surprise ends. A fixed stance turns too, as it does when a turning fails. The SRD doesn't say how monsters take such a use, so this is osrlib's ruling. It goes by what the use does and not by what it's for, so an *invisibility* read onto a monster counts too. A use that does none of the four, such as a wand of enemy detection, changes no stance. Turn undead is the other exception: it has a separate command, used in an encounter before any battle. Using it in front of onlookers that aren't undead starts a battle, which is osrlib's reading.

Time and the end of an encounter:

- An encounter takes at least one full turn, as the SRD says. It ends at `max(next turn boundary, start + one turn)`: the next turn boundary, or one full turn after it opened, whichever is later. So an encounter that opened partway through a turn can also end partway through a turn.
- When an encounter ends, it releases `turned` effects and every other effect on its monsters, because the story moves on. A dead troll's pending revival becomes narration after the battle.
- When an encounter opens, `start_encounter` attaches the regeneration effect to each monster whose template has the `regeneration` ability, so a troll heals and revives only while its encounter runs.
- A keyed encounter that the party evaded opens again the next time the party enters the area, with the same monsters, unless they were calm, as [Keyed areas keep their monsters between visits](#keyed-areas-keep-their-monsters-between-visits) describes.
- An encounter whose last monster dies outside a battle ends at once with the outcome `"victory"`, as a won battle ends it. The death can come from a wand, a spell read from a scroll, or an effect that runs out while time passes. The party gets the experience for each slain monster, and a keyed area is marked resolved. The SRD says nothing of an encounter with no monster left to meet, so this is osrlib's reading.
- Monsters that run from the party outside a battle get away as the encounter round closes. The SRD's Wand of Fear page says creatures in the cone "will flee from the wielder of the wand at maximum speed for 30 rounds", and a monster that runs at full speed from an encounter distance is out of sight within a few rounds. In a battle, such a group moves its full rate away each round and is gone past 120'. Outside a battle, the encounter records one distance for each group and no place for each member, so a group whose living members are all turned or afraid, or one that failed morale, is marked fled at the end of the round with a `MonsterEscapedEvent`, and it ends the encounter routed, as a group that ran out of a battle does. Its members who can't move, such as one caught in a *web*, stay behind as a group of their own, as they do in a battle, and a group with no living member able to move stays until one can. Surprised monsters don't act in the round they lose, so they run in the next one. Leaving draws nothing.
- An encounter whose monsters are all slain or gone ends with the outcome `"victory"` through `end_encounter`, whichever way the last of them went: a kill, a group that ran off, or both in turn. The party gets the experience for each slain monster and each routed one, as it does after a battle. When one group runs and another stays, the encounter goes on with the group that stayed. The SRD's Awarding XP page counts a monster "scared away" as defeated, and it says nothing of an encounter with nobody left to meet, so this is osrlib's reading.

Locked by `test_encounter.py`, the free rounds by `test_encounter.py::TestSurpriseFreeRounds`, the distance bound by `test_encounter.py::TestEncounterDistance`, the end after a last kill outside a battle by `test_last_kill_ends_encounter.py`, the monsters that run off outside a battle by `test_frightened_monsters_leave.py`, the regeneration effect by `test_monster_regeneration.py`, and the parley's step, the calm group's acts, the `Wait`, and the attack outside a battle by `test_calm_encounters.py`.

### Keyed areas keep their monsters between visits

The SRD gives no rule for what a keyed room holds when a party comes back to it. Its Encounters page says only that "An encounter begins when characters meet a monster, either due to there being a planned encounter in the area being explored or because a wandering monster check ... indicates an encounter". osrlib reads a planned encounter as the monsters the area holds, met when the party walks in:

- The session spawns an area's monsters the first time the party enters the area, rolling the count, the hit points, and the carried treasure once, as it rolls the lair hoard once. It records their groups in `DungeonState.keyed_groups`, which holds only monster ids that the session minted.
- An encounter opens when the party enters the area, not on a step between two of its cells. `DungeonState.entry_checked_area` records the area whose check has run for the party's present stay, and the check after each arrival opens the encounter only when the party's area differs from it. A stair, a passage, a slide, and the way in from town each count as entering the area the party lands in. `PlaceParty` runs no arrival checks. It keeps the record only when it puts the party back in the area the record names, and otherwise clears it, so the party's next step into an area from outside, or its first step inside an area it was placed in, opens the encounter. A placement in town clears the record. A wandering encounter inside the area doesn't change the record.
- When an encounter in the area ends, the session keeps the area's monsters that are neither slain nor routed, in their groups, with their hit points and the treasure they carry. Routed has the meaning `end_encounter` gives it: a monster that fled, one still fleeing after a failed morale check, one a cleric turned, and an afraid member of a group whose living members are all turned or afraid. A routed monster is worth its experience and never comes back, even when the party then evades the rest of its group. When none of the area's monsters is left, the area is resolved. A referee's `EndEncounter` with `resolve_area=True` resolves it too and forgets its monsters.
- The area remembers the stance its monsters had when the encounter ended, in `KeyedGroupState.stance` ([#898](https://github.com/mmacy/osrlib-python/issues/898)). A group the party has fought is remembered as hostile, whatever its stance said when the battle began, unless it forgave the attack, as [The encounter procedure](#the-encounter-procedure) describes. In a save made before `EncounterState.fought` existed, an open battle shows that the party fought the group. A chase in such a save can have followed a battle or not, and nothing in the save tells which, so osrlib takes it as not fought.
- An encounter that ends with the outcome `parley`, by a referee's `EndEncounter` or a trigger's, is a truce, and it lasts. The area remembers the stance the encounter ended with, raised to indifferent when it was lower, even when the party fought the group. So a group whose toll is paid lets the party walk past, and `Approach` reaches it.
- The next time the party enters the area, survivors that were hostile or uncertain meet it again: the encounter opens with them and spawns nothing. It rolls surprise and distance again, because it's a new meeting. A group remembered as hostile or attacks opens at hostile, with no reaction roll, whatever stance the author wrote and whether or not it's fixed. The exception is a group of monsters that always attack, such as zombies, with no stance from the author: they attack on sight again, as their SRD page says. A group remembered as uncertain, or a record with no stance, from a save made before the field existed, takes the author's stance or rolls a reaction.
- Survivors that were indifferent or friendly open no encounter and roll nothing. They know the party and let it be. While the party stands in the area, the player view lists them in `EnteredAreaView.groups`, with their stance. `requires` still decides whether they're home. Monsters that the party left hostile or uncertain aren't listed, so the view never warns of an encounter to come.
- `Approach` opens the encounter with a calm group at the stance the area remembers. Neither side rolls surprise, because the page checks it only for "any side that is not expecting the encounter", and there's no reaction roll, because the group has already reacted. The distance is rolled, or taken from the author, as at any meeting. The command takes no time by itself, as walking into an encounter doesn't. A refusal is `encounter.approach.no_calm_group` wherever no calm group stands, so it tells the players nothing about an area whose monsters they haven't met.
- A survivor heals while the party is away. The SRD's Damage, Healing, and Death page says "For each full day of complete rest, a character or monster recovers 1d3 hit points". osrlib takes monsters left alone in their area to be resting, so when the encounter opens again, by the party's entry or by `Approach`, each wounded survivor recovers 1d3 hit points for each full day since the last encounter with it ended, up to its maximum. The rolls are on the `"effects"` stream, as a character's natural healing is, and they stop once the monster is at its maximum, so a long absence costs at most one draw for each hit point it lacked. The players don't see the wounds close, so the session leaves out the healing's player events and emits only the referee's hit point reports.
- Every effect on the area's monsters ends with the encounter, as the encounter procedure says, so a survivor that was asleep, paralysed, afraid, or turned when the party left is free of it when the party comes back. A troll that was down when the encounter ended counts as slain, and its pending revival is narration after the battle, so it doesn't come back.
- A group that a referee's `SpawnMonsters` added to the area's encounter, and a wandering encounter in the area, aren't the area's monsters. They neither stay in the area nor keep it unresolved.
- A party that evades the monsters, or escapes a chase after a failed evasion or a battle retreat, goes back to the cell it stepped into the area from. The SRD's Encounters page says that when the other side lets the party flee, "the evasion automatically succeeds; the encounter is avoided", and osrlib reads an avoided encounter as one the party has left. The move emits a `PartyMovedEvent`, takes no time, and runs no arrival checks: no trap roll, no treasure roll, and no encounter. A party that came into the area by a stair, a passage, or a slide, or whose encounter was saved by osrlib 2.16.0 or earlier, has no such cell and stays where it is. A party that fled through a door with `Evade.through` goes to the cell beyond that door instead, as [Evasion and pursuit](#evasion-and-pursuit) describes. A party the pursuers catch is in a battle on the same cell. A parley, a referee's `EndEncounter`, and a trigger that sends one leave the party where it is.
- Once the party has met the area's monsters, and while any of them stand there, they guard every treasure cache in the area: one the author wrote, the treasure rolled for `AreaSpec.treasure`, and the lair hoard. The SRD's Designing a Dungeon page says "**Treasure:** If a monster is in the room, roll the treasure type indicated in its description. Otherwise, the treasure depends on the dungeon level", so unguarded treasure is treasure in a room with no monsters, and treasure in a room whose monsters are home is theirs. "Met" is a fact the session holds: the area's record in `DungeonState.keyed_groups` has a monster standing. The session refuses `TakeTreasure`, `InspectTreasure`, and `RemoveTreasureTrap` on a guarded cache with `exploration.feature.guarded`, and the player view lists the cache in `features_here` with `MapFeatureView.guarded` true and that code in its rejection maps, so a client can say the monsters are in the way. The party has seen the monsters, so this tells the players nothing hidden. The refusal holds whatever the monsters' stance, friendly included, and it holds while a calm group stands there with no encounter open, because the treasure is theirs. An author whose creatures give the party their treasure writes a `ResolveArea`, or an `EndEncounter` with `resolve_area=True`, as a trigger's consequence. An author frees a cache that isn't theirs, such as one the creatures never found, with `FeatureSpec.guarded=False`. Rolled area treasure has no such field, because the SRD's line makes it the monsters'. The lair hoard doesn't exist until the monsters are first met, and it stays out of the view until the area is resolved. The SRD is silent on taking treasure in front of the monsters that own it, so this is osrlib's reading. A referee who rules that the monsters gave their treasure up resolves the area.
- A room whose monsters the party hasn't met guards nothing, so its caches look and answer as an empty room's would, and no view field or refusal tells the players the room holds monsters. Two kinds of room guard nothing. One is a room whose monsters the party has never met, which a referee's `PlaceParty` can put the party in without opening its encounter, because a placement runs no arrival checks. A party placed on a chest there can take it before its next step inside opens the encounter, and a referee who wants the chest guarded places the party outside the room. The other is a room whose entry check found the monsters away under `requires`, which holds for the party's stay, because nobody is home.
- A party wiped out in the area ends the encounter with no rewards: no experience for the monsters it slew, no loot dropped, and no time passed, because nobody is left to earn or take them. The monsters' effects end, so a troll stops regenerating, and the area keeps its survivors with their treasure and the round, as any other ending does, so a [rescued party](#a-newcomer-can-rescue-a-fallen-party-but-cant-replace-it) finds the same monsters there.
- A save from osrlib 2.16.0 or earlier has no record. The next time its party enters an unresolved area, the session spawns a new group and records it, and its party's first step inside an unresolved area it already stands in opens the encounter once.

Locked by `test_keyed_areas.py`, `test_end_encounter.py::TestResolvingTheArea`, and, for the stance an area remembers and the approach, `test_calm_encounters.py`.

### A monster moves in its fastest mode that works in a dungeon

The SRD's Game Statistics (Monsters) page says "If the monster has multiple modes of movement (e.g. walking, flying, climbing), they are listed individually, separated by slashes." It doesn't say which mode a monster uses when, so osrlib chooses: in an encounter, a battle, and a chase, a monster moves in the fastest of its modes that works in a dungeon. One rule sets the rate for a group that closes on the party, a group that flees a battle, and a group that pursues the party, so a monster moves at the same speed in all three.

- A mode works in a dungeon when it has no descriptor, or when its descriptor is `flying` or `gliding`, ignoring letter case. A normal bat, "Nocturnal, flying mammals that roost in caves or ruins", at 9' (3') / 120' (40') flying, closes on the party at 40' a round and pursues it at 120'.
- A mode with any other descriptor never counts, because it needs something the dungeon doesn't model. A monster with no mode that counts moves in the first mode its stat block prints.
- When two modes that count are equally fast, the one printed first counts.
- The same rule applies to a template an adventure bundles. A mode such as `climbing` or `burrowing`, which no built-in template has, doesn't count.
- NPC adventurers move at their own movement rates, which have no modes.

The compiled monster data has these descriptors:

| Descriptor | Modes | Example | Counts in a dungeon | Reading |
| --- | --- | --- | --- | --- |
| None | 224 | `orc`, 120' (40') | Yes | The monster's ordinary movement. |
| `flying` | 41 | `normal_bat`, 120' (40') flying | Yes, except for an insect swarm | A flier crosses a room or a corridor in the air. The limits after this table say what osrlib doesn't model. |
| `gliding` | 2 | `draco`, 210' (70') gliding | Yes | The draco has "skin flaps between legs that enable gliding" and "sometimes shelter in caves". The sea dragon's gliding is "Leap out of the water and glide for up to 6 rounds", which needs water, but its gliding and its swimming are both 180' (60'), so its rate is the same either way. |
| `swimming` | 10 | `water_elemental_lesser`, 180' (60') swimming | No | osrlib doesn't model water in a dungeon. |
| `in water` | 1 | `lizard_man`, 120' (40') in water | No | The same reading as swimming. |
| `in webs` | 1 | `black_widow`, 120' (40') in webs | No | The black widow is faster only in the webs of its "web-filled lairs", and osrlib doesn't model where webs are. |
| `in human form` | 1 | `devil_swine`, 120' (40') in human form | No | It's a form, not a way of moving. The devil swine's ordinary 180' (60') is faster anyway. |

In osrlib 2.17.0 and before, a monster always moved in its mode with no descriptor, or its first mode when it had none, so a flying mode never counted. These templates now move faster, with their old and new rates:

| Template | Rate in 2.17.0 | Rate now |
| --- | --- | --- |
| `black_dragon` | 90' (30') | 240' (80') flying |
| `blue_dragon` | 90' (30') | 240' (80') flying |
| `cave_locust` | 60' (20') | 180' (60') flying |
| `chimera` | 120' (40') | 180' (60') flying |
| `cockatrice` | 90' (30') | 180' (60') flying |
| `djinni_lesser` | 90' (30') | 240' (80') flying |
| `draco` | 120' (40') | 210' (70') gliding |
| `efreeti_lesser` | 90' (30') | 240' (80') flying |
| `gargoyle` | 90' (30') | 150' (50') flying |
| `giant_bat` | 30' (10') | 180' (60') flying |
| `giant_roc` | 60' (20') | 480' (160') flying |
| `giant_vampire_bat` | 30' (10') | 180' (60') flying |
| `gold_dragon` | 90' (30') | 240' (80') flying |
| `green_dragon` | 90' (30') | 240' (80') flying |
| `griffon` | 120' (40') | 360' (120') flying |
| `harpy` | 60' (20') | 150' (50') flying |
| `hippogriff` | 180' (60') | 360' (120') flying |
| `large_roc` | 60' (20') | 480' (160') flying |
| `manticore` | 120' (40') | 180' (60') flying |
| `normal_bat` | 9' (3') | 120' (40') flying |
| `pegasus` | 240' (80') | 480' (160') flying |
| `pixie` | 90' (30') | 180' (60') flying |
| `red_dragon` | 90' (30') | 240' (80') flying |
| `robber_fly` | 90' (30') | 180' (60') flying |
| `small_roc` | 60' (20') | 480' (160') flying |
| `spectre` | 150' (50') | 300' (100') flying |
| `sprite` | 60' (20') | 180' (60') flying |
| `stirge` | 30' (10') | 180' (60') flying |
| `white_dragon` | 90' (30') | 240' (80') flying |
| `wraith` | 120' (40') | 240' (80') flying |
| `wyvern` | 90' (30') | 240' (80') flying |

osrlib doesn't model the space a flier needs, or the flight limits that two monster pages state:

- osrlib has no ceiling height or passage width, so a flier moves at its flying rate in any space. A giant roc flies at 480' (160') and a red dragon at 240' (80') down a 10' corridor. The SRD has no text that limits flight indoors.
- The Pixie page says "Limited flight: Small wings only allow 3 turns of flight. Must rest 1 turn after flying." osrlib doesn't count a pixie's turns of flight, so a pixie flies for a whole battle or chase.
- The Insect Swarm page says "A swarm may be composed of creepers (e.g. spiders, ants, centipedes) or flyers (e.g. bees, hornets). Some swarms are capable of both types of movement (e.g. beetles, locusts)." The built-in templates don't say which kind a swarm is, so `insect_swarm_2`, `insect_swarm_3`, and `insect_swarm_4` move at their ground rate, 30' (10'), as they did in osrlib 2.17.0. A swarm of flyers therefore moves slower than its page allows. A swarm template that an adventure bundles follows the general rule, so its flying mode counts.

An author who wants a grounded flier or a swarm of creepers bundles a copy of the monster without the flying rate, as [Bundling custom monsters with an adventure](guides/authoring-custom-content.md#bundling-custom-monsters-with-an-adventure) describes.

Locked by `test_pursuit_rates.py`, whose test of the descriptors fails when the compiled data gains a descriptor that this table doesn't read.

### What an adventure author fixes about a keyed encounter

The SRD's Encounters page leaves a planned encounter to the referee who planned it: "Sometimes, circumstances make it obvious how a monster will react. Otherwise, the referee may roll on the table below". A `KeyedEncounter` records what the author has decided in advance, and the session rolls only what the author left open:

- `requires` is a condition that has to hold for the monsters to be home, read each time the party enters the area. When it fails, nothing spawns, no encounter opens, nothing is rolled, and the area's caches aren't guarded, while the lair hoard stays out of reach until the area is resolved. The area isn't resolved by a failed condition, so the party meets the monsters, or the survivors of an earlier visit, when it holds on a later entry. Whether the monsters are home is decided at the entry check and holds for the party's stay in the area: `DungeonState.entry_found_away` latches an area whose check found nobody home. Every way of arriving decides the latch in one place: a step or a relocation into the area reads the condition, the move back after an evasion reads it too and latches an area whose monsters are away, and an area the party leaves is forgotten. The check runs before the area's entry triggers fire, so a flag that a trigger on the area's own entry sets counts from the next entry. A party that a referee's `PlaceParty` puts in an area, or that an evasion moves back into an area whose monsters are home, hasn't had the area's check: the monsters it has met there count as home until its first step inside, which then opens the encounter or latches the monsters away. Monsters it hasn't met guard nothing in that window, as in any room whose monsters the party hasn't met. The cache guard and a listen at the room's own door read that answer, so a flag set elsewhere, or an item the party drops in front of the monsters, neither frees a chest the visible monsters guard nor brings absent monsters home to guard one, and the players learn nothing hidden from the guard. A listen at the door of a room the party isn't in reads the condition as it stands, so monsters that are away are as silent as an empty room. Once the party has met the area's monsters, a listen hears the survivors the area keeps, so a room where only silent undead are left standing is silent.
- `requires` takes any condition a gate takes, a negated one and a count with `FlagAtLeastCondition` included, and each is read once on entry and holds for the stay. An item named only in `requires` doesn't keep a member in the party under `RemoveMember`: a gate's item does, because without it the party can't pass, whereas a `requires` item decides only whether the room's monsters are home. A quest that needs those monsters can still become unfinishable when the member who carries the item leaves, so an author names the item in the quest's own clauses when the quest depends on it.
- `ResolveArea` clears an area at any time, whether or not the party has met its monsters, as `EndEncounter` with `resolve_area=True` clears it at the end of an encounter. The session rolls a lair hoard only when the monsters first spawn, so a lair cleared before the party met its monsters has no hoard, and an author who wants treasure left behind keys a treasure cache. The monsters the area had recorded stay in `session.monsters`, as slain ones do. A trigger on the area's own entry that sends it is refused with `session.area.encounter_open` when the party finds the monsters home, because their encounter opened in the same command, and it resolves the area when `requires` finds them away. `requires` is the field for monsters that are there only while something holds.
- `KeyedMonster.hit_points` gives each monster the hit points the adventure lists, and nothing is drawn for them. The SRD rolls a monster's hit points from its Hit Dice and is silent on an adventure that states them, so osrlib takes the printed number, even one above what the Hit Dice could roll, such as a chieftain's among common goblins. A value is from 1 to 999.
- `carried_treasure=False` rolls no individual or group treasure for the monsters, for an adventure that lists the room's treasure. `hoard` governs only the lair hoard.
- `party_aware` says the party expects the encounter, so the session rolls no surprise for the party. The SRD's Encounters page says "A check for surprise is made for any side that is not expecting the encounter" and "Each side that is not already aware of the other's presence rolls 1d6", so a party that has watched a creature from the doorway, or meets one asleep, chained, or in plain sight, doesn't roll. `aware` already says the same of the monsters. A `SpawnMonsters` takes `stance`, `aware`, and `party_aware` with the same meanings, for the encounter it opens. A group that joins an open encounter shares that encounter's surprise and stance, so the session doesn't read the three there.
- `stance_fixed` keeps the author's `stance` for the whole encounter. A `Parley` is still accepted, because a refusal costs nothing and would tell the players that the stance is fixed before they spent the attempt. It takes its encounter round, rolls no reaction, and the monsters answer with the stance they keep: the players get a `ParleyAnsweredEvent` with `changed` false, so a trigger on `parley_answered` fires for a creature whose words the author wrote. Before, the parley reported `encounter.parley.unanswered`, which no command emits now. A hostile fixed stance still attacks at its deadline. No rejection map and no view field differs from an encounter whose stance isn't fixed. Each meeting that opens as the party walks in takes the stance and `stance_fixed` from the `KeyedEncounter`, so a fixed stance holds on every visit, until the area remembers the group as hostile or attacks. Then the group opens at hostile (see [Keyed areas keep their monsters between visits](#keyed-areas-keep-their-monsters-between-visits)). An encounter that `Approach` opens takes the stance the area remembers, and `stance_fixed` from the `KeyedEncounter`. An author's `stance_fixed` rules on talk, not on blows, so an attack turns the group hostile.
- A monster whose SRD page says it attacks on sight rolls no reaction and attacks at once. The SRD's Encounters page says "Sometimes, circumstances make it obvious how a monster will react. Otherwise, the referee may roll on the table below", and its reaction table keeps "Attacks" apart from "Hostile, may attack". The compiler sets `MonsterTemplate.always_attacks` from an override that quotes the page. It marks the zombie, whose page says "Guardians: Always attack on sight.", and the minotaur, whose page says "Aggressive: Attack same size or smaller creatures on sight." Every party member is a minotaur's size or smaller, so osrlib reads that condition as always true of a party. An encounter whose monsters all always attack takes the stance `attacks`, so the battle opens at once, with the usual free round for a side that surprised the other, and there is no encounter round in which to parley. The fixed-stance parley, which takes its round and changes nothing, is for an author's `stance_fixed`. A group that mixes such monsters with others rolls its reaction as usual, because one stance covers the encounter. A keyed encounter's own `stance` wins over the marker. Pages that come close and aren't marked: the gargoyle's "Almost always attack when approached", the giant crab's "Attack any moving creature", whose condition the party controls, the killer bee's "Usually attack on sight. Always attack intruders within 30’ of their hive", the giant scorpion's and the triceratops's "Normally attack on sight", the shark's "Triggered by the scent of blood: always attack", and each "Hate" entry that names one foe, such as the goblin's hatred of dwarves.
- `description` is the author's text for the players about what the creatures are doing as the party meets them, with variants by condition in `description_when` ([#918](https://github.com/mmacy/osrlib-python/issues/918)). The SRD's Designing a Dungeon page tells the referee to "Make notes describing each area on the map that was given a number", and says nothing of when the players hear them. The session chooses the text as the encounter opens and keeps it in `EncounterState.description`, so `EncounterStartedEvent` and the encounter's view say the same thing until it ends, even when a flag changes in between. A calm group with no encounter open shows the text that is current when the view is built, in `EnteredAreaView.groups_description`, as a room's description does. A wandering or spawned encounter has no such text.
- `KeyedGroupCondition` lets an author read a keyed group: calm, present, or gone. A group in an open encounter reads as calm by the encounter's stance, unless the party has fought it. Monsters the party hasn't met are present. The condition doesn't read `requires`, so a group that is away for now is still present, and only a resolved area's group is gone.

Locked by `test_keyed_authoring.py`, and, for the text, the condition, and the answers of a fixed stance, by `test_calm_encounters.py`.

### Evasion and pursuit

A [wilderness chase](#a-day-of-flight) takes a day at a time. A dungeon chase takes a round at a time.

#### Pursuit in a dungeon

When the party evades in a dungeon, the game compares the two sides' speeds.

- The party's speed is its slowest member's running rate, in full feet per round. Each group's speed is its own running rate: a monster group runs at the full rate of its mode, chosen as [A monster moves in its fastest mode that works in a dungeon](#a-monster-moves-in-its-fastest-mode-that-works-in-a-dungeon) describes, and an NPC group at its slowest living member's rate. A dead member doesn't slow the group, as a dead party member doesn't slow the party, and a petrified party member doesn't either (see [A petrified member comes along as a dead member's body does](#a-petrified-member-comes-along-as-a-dead-members-body-does)). In osrlib 2.17.0 a chase counted an NPC group's dead members too, so a band whose slow members had died was still outrun. The engine doesn't model a group that strings out.
- *Haste* doubles a side's speed when every member of that side who stands is under it, because the SRD's Haste page says "Subjects’ maximum movement rates are doubled" and a side runs at its slowest member's pace. A party with one member unhasted still runs at that member's rate. The battle's formation move reads the same rule, so a hasted party's retreat and the chase after it run at the same doubled rate. In osrlib 2.17.0 neither side's running rate read *haste*, so a hasted party ran at 120' from orcs at 120', and a hasted group ran at its ordinary rate.
- The SRD's rule decides, for each group, whether it chases the party: "**Fleeing side faster:** The evasion automatically succeeds, unless the fleeing side is forced to stop." and "**Fleeing side not faster:** A pursuit occurs." A group that can and will pursue chases the party only while it runs at least as fast as the party. When the party runs faster than every such group, the evasion succeeds at once with `encounter.evasion.succeeded`. Otherwise a pursuit starts with `encounter.evasion.pursuit`, and only the groups that keep pace pursue. A group the party outruns stands where it is, as a group that dropped out does. A party forced to stop runs at 0 and outruns nobody. In osrlib 2.17.0 the party got away only when it ran faster than the slowest pursuer, so a slow group let the party get away from a fast one too.
- A retreat of the whole party from a battle is an evasion, and the same function decides it. When the party runs faster than every group that would follow, it gets away at once: the round's `battle.ended.fled` is followed by `encounter.evasion.succeeded`, and the encounter ends with the outcome `"evaded"`, so a party in a keyed area goes back to the cell it came from. Otherwise the battle turns into a pursuit against the groups that keep pace. In osrlib 2.17.0 a retreat started a chase against every group that could follow, whatever its speed.
- A party with nobody able to act can't run. The SRD's evasion rule says "The evasion automatically succeeds, unless the fleeing side is forced to stop", and says nothing about a fleeing side with members who can't move themselves. When every living member is paralysed, petrified, asleep, or confused, the session refuses `Evade` with `encounter.evade.nobody_able_to_act` for every drop, and the refusal draws nothing, takes no time, and changes nothing. A confused member counts because the SRD's Confusion page says its subjects "become unable to control their actions", and fleeing isn't on its Subject Behaviour table. When at least one member can act, the members who can act carry the ones who are paralysed, petrified, asleep, or confused at the party's usual rate, with no cost in speed or encumbrance (osrlib's reading). They can't carry a member who is entangled: the SRD's Web page says "Entangled creatures can’t move", so while a member who stands is caught in a *web* the session refuses `Evade` with `encounter.evade.cannot_move`, the reason `entangled`, and the member's id, as `MoveParty` refuses with `exploration.move.cannot_move`. A party whose running rate is 0 can't run either. The SRD's Time, Weight, Movement page says of the maximum load "Characters carrying more than this cannot move", so the session refuses `Evade` with `encounter.evade.cannot_move`, the reason `overloaded`, and the member's id when a member who stands would still carry more than the maximum load once the drop is made. When more than one member is entangled or overloaded, the rejection names the first in marching order. `Evade(drop="treasure")` scatters the coins before the party runs, so a member overloaded only by coins can run with that drop. If nobody in the party can act during a pursuit that's already running, or a member who stands is caught in a *web*, the party stops, its speed is 0, and the pursuers close the gap at their own speed until they reach it.
- A party in which nobody can choose what to do, because every living member is paralysed, petrified, asleep, or confused, can't choose to fight either. The session refuses `EngageBattle` with `encounter.engage.nobody_able_to_act`, and `EncounterView.engage_rejections` states the same answer. A party whose members are all dead or turned to stone has fallen, so its `EngageBattle` is still accepted and the battle ends in defeat. Such a party can only `Wait`, or leave a calm group with `PartWays`, and each round the monsters act on their reaction to it, as they do for any party that waits: a hostile group attacks at its deadline, and an uncertain one rolls again. A battle that opens on such a party ends in defeat at the end of its first round, as [A battle ends in defeat when nobody in the party can act](#a-battle-ends-in-defeat-when-nobody-in-the-party-can-act) describes.
- Outside a battle, a confused member can't be told to do anything. Every command that names a member to act, or to take something into their hands, refuses a confused member with `session.command.member_confused`, after the checks for an unknown and an incapacitated member. The party can't walk when every living member is confused, and `MoveParty`, `UseStairs`, `TravelToTown`, and `EnterDungeon` are refused with `exploration.move.cannot_move` and the `reason` param `confused`. A party with one member who isn't confused moves, leading the confused along. A leave trap whose spring leaves only confused members standing cancels the step or the climb it interrupted, as it does when the spring paralyses the party. In a battle the behaviour table chooses a confused member's action instead (see [The battle round](#the-battle-round)).
- The party can drop bait. `Evade(drop="treasure")` scatters every living member's coins, and `"food"` drops one ration per member (osrlib's reading). During the pursuit, `DropItems` drops new bait each round. Only living members' coins and rations count, and a member who can't act still counts. `EncounterView.evade_rejections` in the player view states, from the same check the command makes, which of these drops the session would accept now.
- `Wait`, `DropItems`, `UseItem`, `GiveItems`, `TakeItems`, and `WakeMember` each take the encounter round. During a dungeon chase the party keeps running while a member drinks a potion or hands something over, and the gap changes as it does in any round of the chase.
- While monsters pursue the party, the session refuses `Parley` with `encounter.parley.mid_pursuit` and `TurnUndead` with `encounter.turning.mid_pursuit`. A refusal draws nothing, takes no time, and changes nothing. The SRD doesn't forbid either action: its Encounters page says "Any action is possible in an encounter" and lists parley among the common actions, and its Evasion and Pursuit page says only that "Each side is assumed to be running at full speed". So the refusal is osrlib's own rule, and the SRD gives no reason for it. The party can parley or turn again once the pursuit has ended.
- Bait distracts the pursuers on 3-in-6 when it matches what they want. Intelligent monsters want treasure, and unintelligent monsters want food. A template's `intelligent` field says which one a monster is. The built-in templates set it where the monster's SRD page says so in its prose, such as the invisible stalker's "Highly intelligent" and the basilisk's "Unintelligent". They leave it `None` for every other monster, including one whose page calls it semi-intelligent or of low intelligence, because the SRD's bait rule names only intelligent and unintelligent monsters. So the treasure type decides the bait for those monsters, as the next bullet describes.
- For a template whose `intelligent` is `None`, osrlib uses the treasure type as a stand-in for intelligence: a monster whose treasure type has letters wants treasure, and any other monster wants food. The SRD's General page says that an unintelligent monster can have treasure letters, so the stand-in can be wrong for such a monster. A template that an adventure bundles can set `intelligent` to say which bait tempts its monster.
- One distraction roll stops the whole side, because the pursuers act as a pack.
- A group pursues only while it can: it hasn't fled, it isn't running after a failed morale check, a living member is neither turned nor afraid, a living member can move, its running rate is more than 0, and its morale score, its template's or a referee's ruling, isn't 2, because the SRD says "A score of 2: Means the monster will not fight". A group that has held two morale checks in the encounter pursues whatever its score, because it "will fight until killed". So a yellow mould never pursues, and a referee's ruling of 2 during a chase drops the group from it. A group that falls asleep, is paralysed, or is frightened during the chase drops out of it at once. When no group still pursues, or the party now runs faster than every group left in the chase, the party escapes at the start of that round with `encounter.pursuit.escaped`, rolls no distraction die, and gains no exhaustion. The party can come to run faster when a fast pursuer drops out or when it drops the coins that slowed it. The SRD's pursuit rules say nothing about a pursuer that can no longer run or that runs from the party itself, so this is osrlib's reading.
- Each group's `distance_feet` follows the chase (osrlib's reading). The party runs as one body, so a group's distance is its distance from the party. Each round, a pursuing group's distance grows by the party's speed and shrinks by the group's own speed, and the gap in `PursuitState.gap_feet` and `EncounterView.pursuit_gap_feet` is the nearest pursuer's distance. When the nearest pursuer drops out and the next one is farther back, the gap grows to that group's distance. A group that doesn't pursue, such as one that has dropped out, stands where it is, so it falls behind by the party's speed each round. A wand or other device used during the chase measures its reach from these distances. When a battle retreat starts the chase, each group's distance becomes its distance from the nearest standing member. When the party turns to fight with `EngageBattle`, or the pursuers catch it, each group stands where the chase has left it, no nearer than 5'. So only the pursuers that reached the party stand at 5', and a group that dropped out is as far behind as the party ran after it stopped. The SRD's pursuit rules track one distance between the two sides and say nothing about a pursuer that drops back.
- A group that has dropped out of the chase joins it again, once it can and will pursue, only while it stands within 120' of the party, the sight distance a group that runs from a battle uses. Beyond that it has lost sight of the party and stays out of the chase, as the SRD's Evasion and Pursuit page says: "Most monsters will stop pursuing if they lose sight of characters." Such a group isn't marked fled and isn't routed, so it earns no experience. A group that is pursuing keeps pursuing at any distance, so a chase that starts with a group farther than 120' away, such as one the referee's `SpawnMonsters` placed there, runs as it did before. When `load_game` restores a chase from a save that predates `PursuitState.pursuer_ids`, it moves every group that hasn't fled to the gap, and the chase's next round counts every group able and willing to pursue.
- The pursuit ends when bait distracts the pursuers, when they reach melee (a gap of 5' or less, which starts a battle at 5'), when the party outruns every pursuer left, or after 30 rounds, when both sides are spent and the monsters give up. Every pursuer runs at least as fast as the party, so no pursuer's distance grows, and the gap grows only when the nearest pursuer drops out. A pursuer exactly as fast as the party keeps the same distance for the whole chase, and the 30-round limit is what ends that pursuit. No sight distance ends a chase, because a pursuer that keeps pace never falls behind.
- The party can flee through a door. The SRD's Evasion and Pursuit page says "**Obstacles:** Burning oil or other obstacles may also slow or stop a pursuit", and its Dungeon Adventuring page says "Monsters that live in the dungeon can usually open doors (even stuck doors), unless they are blocked, magically closed, or wedged shut with spikes." `Evade.through` names an open door on a side of the party's cell, and the party runs through it and shuts it. The party can't open a shut door while it flees, so a shut door is refused with `encounter.evade.door_shut`, and a door wedged open, which can't be shut, with `exploration.door.wedged`. The SRD doesn't say where the door stands in the chase, so osrlib places it where the party starts to run and reads it in every round of the chase. A shut door that is wedged, under a *wizard lock*, or held by a *hold portal* stops every pursuer, except for the creatures the two spell pages let through, as the items below describe, because monsters open doors "unless they are blocked, magically closed, or wedged shut with spikes", and the chase ends with `encounter.pursuit.blocked` and the outcome `"escaped"`, before any distraction roll and with no exhaustion. A plain or stuck shut door costs the pursuers nothing, because the SRD says monsters open "even stuck doors" and a member forces a stuck door in no time. They leave it open, and the players see it open, because the party stands at the door while the chase is abstract. Every pursuer counts as a monster that opens doors. The check takes no draw.
- `Evade.spike` also wedges the door shut with an iron spike, as the SRD's Adventuring Gear page allows: "May be used for wedging doors open or shut". Hammering the spike takes the chase's first round, so the party doesn't run in that round and each pursuer closes by its full speed (osrlib's reading). A pursuer that reaches the party in that round catches it at the door, and the spike isn't used. A chase that ends in that round, or an evasion that succeeds at once, uses no spike either.
- `Evade.door_spell` and `Evade.caster_id` cast *hold portal* or *wizard lock* on the door as the party flees. The SRD gives no time for a cast outside a battle, so the cast takes the chase's first round, as the spike does: the party doesn't run in that round, and the spell takes effect at the end of it unless a pursuer reaches the party first (osrlib's reading). A party the pursuers catch at the door doesn't cast, so the caster keeps the memorized copy, and a chase that ends in that round, or an evasion that succeeds at once, casts nothing either. The cast is otherwise a `CastSpell` at the door: its caster must be able to act and have a memorized copy, a refused cast is refused before any draw, and a *hold portal* rolls its "2d6 turns" on the effects stream. That roll is the only draw an `Evade` with a spell adds. The session knows a door spell by its effect's `door_effect` param, as it does for `CastSpell`, so a spell an adventure bundles with the effect of *hold portal* or *wizard lock* works too, and `encounter.evade.not_a_door_spell` refuses any other spell. With `spike` too, the spike and the spell both go in at the end of the round.
- The *Hold Portal* page says "Creatures with at least 3 Hit Dice more than the caster can open the held portal with one round of effort." When a pursuing group has a living member able to move whose Hit Dice, or an NPC adventurer's level, is at least the hold's caster level plus 3, the hold breaks. A monster's Hit Dice don't count the hit point bonus after them, so a 4+1 HD monster counts as 4, as for *sleep*. When the hold breaks, it ends and the door opens. Every pursuer spends that round at the door, because they all stand behind the one door, so each group's distance grows by the party's running rate. The round has one door outcome for every group (osrlib's reading). A referee `DoorEvent` at `exploration.door.hold_broken` names the creature. The players see a `DoorEvent` at `exploration.door.opened` with no `character_id`, because the player view shows the door open and no longer held, and the round's `encounter.pursuit.round` with the larger gap. No player event names a group, counts the groups the door stopped, or states a Hit Die.
- The *Wizard Lock* page says "Magic-using characters 3 or more levels higher than the caster of wizard lock may pass." A pursuing group of NPC adventurers with a living member able to move whose class casts arcane spells, at that level or higher, passes the lock, by the rule a party member passes it with, and the pursuers open the door as they open a plain one. A monster never passes a wizard lock, whatever its Hit Dice, because osrlib reads "Magic-using characters 3 or more levels higher than the caster of *wizard lock* may pass" as a rule for characters alone (osrlib's reading).
- A party that gets away through a door ends on the cell beyond it, facing away from it. Its arrival there is the arrival of a `MoveParty` step: the area's leave trap rolls first, then the cell is revealed, and the area entry, the doors swinging shut, the cell's effects, the area's treasure and trap checks, and the area's own encounter run as they do for a step, so the party can run into the next room's monsters. The step takes no time of its own, because the encounter's turn covers it. A party the pursuers catch, or that turns to fight with `EngageBattle`, stays on its cell and no longer leaves by the door.
- A party can run the rest of a chase in one command with [`Wait.until_pursuit_ends`][osrlib.crawl.commands.Wait.until_pursuit_ends], because a party that keeps running has nothing to decide while nothing about the chase changes ([#907](https://github.com/mmacy/osrlib-python/issues/907)). It's that many plain `Wait` commands, with the same dice, events, and listeners, and the command log lists those `Wait` commands, as for [a rest of several days](#resting-for-several-days-in-one-command). It stops when the pursuit ends. It also stops after a round in which a member falls, recovers, or can no longer act, a retainer starts deserting, the party or a pursuer changes speed, or a group joins or leaves the chase, because any of those can change what the players want to do. The distance closing by itself doesn't stop it, so the party gives up the chance to drop bait before it's caught. Locked by `test_long_commands.py::TestALongWait`.
- [`EncounterView.evade_returns_to`][osrlib.crawl.views.EncounterView.evade_returns_to] names the cell the party goes back to when it gets away without naming a door. It reads only what the party knows, so it doesn't say whether the way back is still open, whether a trap springs as the party leaves, or whether the area's encounter is already settled. Any of those can keep the party where it is ([#936](https://github.com/mmacy/osrlib-python/issues/936)). Locked by `test_long_commands.py::TestWhereAFlightEnds`.
- Running exhaustion gives −2 to attacks, damage, and AC until the party rests for three turns. The engine applies the AC penalty as +2 to attackers' rolls, through `attack_penalty_of_attackers`.

Locked by `test_encounter.py::TestEvasionAndPursuit`, the curated `intelligent` values, the page text each one rests on, and the bait for each curated monster by `test_pursuit_intelligence.py`, the party with nobody able to act by `test_evade_nobody_able.py`, the two refusals by `test_encounter.py::TestNoParleyOrTurningDuringAChase`, and the item commands' round by `test_member_reach.py::test_give_items_works_in_an_encounter_and_takes_a_round`, the groups' distances during and after a chase by `test_pursuit_distances.py`, who chases, at what speed, and when the party outruns them by `test_pursuit_rates.py`, and the flight through a door by `test_pursuit_doors.py`.

#### Who pursues on a hex

Encounters leaves the decision to the referee.

> **Monsters:** The referee must decide whether monsters pursue fleeing PCs. (A low roll on the Monster Reactions table may be taken to indicate that the monster will pursue.)

Only hostile or attacking groups give chase. A fleeing group or one with nobody able to follow stays behind. A group with morale 2 stays behind unless it has already passed two morale checks. Even a slower group can force a day of flight. Count living party members and mobile pursuers for the wilderness table. Compare the party's running rate with the fastest pursuing group's rate. No new group can join a chase.

See `crawl/_flight.py`, `crawl/encounter.py` and `test_travel.py::TestGettingAway::test_a_party_that_runs_for_a_day_and_then_escapes`.

#### Cover and surprise during evasion

Evasion and Pursuit suggests that “dense woodland may give a surprised side a 10% chance of evasion.” For the usual roll, “in a densely wooded area, the chance of evasion may be increased by 25%.”

Forest and jungle count as dense woodland. If only the party was surprised, it has that 10% chance against pursuers there and can't evade them elsewhere. If only the monsters were surprised, the party escapes automatically while they lose their round. Otherwise use the wilderness table. Add 25 percentage points for forest or jungle and another 25 if the party is at least twice as fast. Subtract 25 if the pursuers are at least twice as fast. Limit the adjusted chance to 5%-100%.

See [`evasion_chance`][osrlib.core.wilderness.evasion_chance] in `core/wilderness.py`, `test_wilderness.py::test_evasion_sizes_speed_woodland_and_minimum` and `test_wilderness.py::test_surprise_precedes_modifiers_except_when_mutual`.

#### A day of flight

Evasion and Pursuit specifies a direction but no distance.

> The fleeing side moves in a random direction, determined by the referee (no mapping is possible).

A failed evasion costs 24 hours of flight. The party eats, gets no sleep and uses up its march. A whole day's flight brings no forage. It isn't a forced march, so it adds no rest debt beyond the marching day's. If [the chase ends early](#where-a-chase-ends), it costs the hours it lasted, added to what the party had marched that day, up to the 12 hours of a forced march. After a whole day, roll 1d6 clockwise from north. Move one hex, turning aside from water and the map edge [as on a wrong turn](#breaking-a-tie-between-open-directions). Stay put if there's no way out. The players learn the direction and see the arrival as usual. Flight alone neither loses nor restores bearings. One hex gives the party one arrival where it can recognize a landmark or trigger an event.

See `crawl/_flight.py`, `test_travel.py::TestGettingAway::test_a_party_that_runs_for_a_day_and_then_escapes`, `test_travel.py::TestGettingAway::test_a_vampire_that_chases_the_party_until_dawn_burns` and `test_losing_the_way.py::test_a_chase_says_nothing_of_where_the_party_is`.

#### Where a chase ends

Evasion and Pursuit says “If the pursuing side’s movement rate is greater than that of the fleeing side, there is a 50% chance of it catching up.”

Reaching a town hex ends the chase before this roll. The party still has to enter town. A party unable to run at day's end is caught where it stands. If the last pursuer dies during the day, the chase ends on the current hex at that time. If nobody in the party is left standing, the game ends there before any roll. When the day has passed, osrlib works out who can still chase and how fast. If nobody can, the party escapes without leaving its hex.

See `crawl/_flight.py` and `test_travel.py::TestGettingAway`, especially `test_a_town_shelters_the_party`, `test_a_party_that_can_no_longer_run_is_caught_where_it_is_and_still_has_an_order`, `test_a_pursuer_that_dies_on_the_way_catches_nobody` and `test_a_party_that_falls_as_it_runs_falls_on_its_hex`.

#### Stopping to face pursuers

Evasion and Pursuit leaves the next move to the fleeing side.

> If the fleeing group decides to stop fleeing, it is caught (the pursuit ends).

Pursuers who catch up finish 5 feet away. Otherwise roll a fresh encounter distance without surprise. The party can try to evade again or stop at that distance. Spending a round on anything else, even waiting or talking, counts as stopping. So does any battle, including one that a failed attempt to turn undead starts. A caught party can't evade while the group still threatens it. A successful parley can remove the threat.

See `crawl/encounter.py`, `crawl/_flight.py` and `test_travel.py::TestGettingAway`, especially `test_a_party_that_stops_running_fights_at_a_distance`, `test_a_failed_turning_ends_the_chase` and `test_a_party_that_talks_its_pursuers_round_can_leave`.

#### What stays behind

Treasure Types says “Each individual carries this much treasure.” Evasion and Pursuit gives the rule for dropped treasure under In the Dungeon.

> **Dropping treasure:** Intelligent monsters have a 3-in-6 chance of stopping pursuit to pick up treasure dropped by fleeing characters.

On a hex, the slain leave their goods in the pile where the flight begins, and so do pursuers that die on the way. Groups that can't or won't pursue stay behind. The dungeon rules for distracting pursuers with food or treasure don't apply outdoors. Goods scattered with `Evade` are lost, though dropping coins can lighten the load enough to run.

See `crawl/_flight.py`, `crawl/encounter.py` and `test_travel.py::TestGettingAway::test_the_slain_and_the_helpless_stay_on_the_hex_that_the_party_runs_from`.

#### Retreat from a wilderness battle

Encounters limits evasion to “before combat has begun”.

osrlib also uses the wilderness roll when the party retreats in formation or [flees across the edge of the grid](#the-tactical-battle-leaving-by-an-exit). Groups still approaching or waiting to enter can pursue. The fight ends first. Treat the opponents as attackers and ignore surprise, even if the monsters caught the party earlier. Without pursuers, the party escapes without a roll. A failed roll starts a day of flight in a random direction, whichever edge the party crossed.

See `crawl/encounter.py`, `test_travel.py::TestGettingAway::test_a_retreat_from_battle_leads_into_the_same_chase` and `test_travel.py::TestEncountersOnTheRoad::test_leaving_the_grid_leads_into_the_same_chase_and_the_day_clears_the_field`.

### The battle round

An abstract battle runs in rounds. Each round, the party sends one command with one declaration for each living, able member, and each monster group acts through its policy. On this page, "the session" runs the battle, and the battle module is part of it.

A declaration is a `BattleDeclaration`. Its `action` field says what the member does: `attack`, `cast`, `turn_undead`, `move`, `use_item`, `give_item`, `wake`, `ready_item`, `hide`, or `hold`. Its `move` field says how the member moves, and takes `close`, `fighting_withdrawal`, or `retreat`. The combinations that move a member are these:

- `action="move"` with `move="close"` closes on the group in `target_group_id`, and does nothing else.
- `action="attack"` with `move="close"` closes on the group in `target_group_id` and attacks it in the same round.
- `action="move"` with `move="fighting_withdrawal"` or `move="retreat"` falls back.

A round runs in this order:

1. The party declares. The session works out where every declared move would put each member, and judges every declaration there. If any declaration fails, the session refuses the whole round, and nothing changes.
2. The spells being cast are announced, and NPC adventurers choose their actions.
3. Initiative decides which side acts first.
4. The side that won initiative takes its block, and then the other side takes its block. A monster group that always wins initiative, such as a pit viper, takes its turn before both, and one that always loses, such as a zombie, takes its turn after both (see [Monsters with a fixed place in the order](#monsters-with-a-fixed-place-in-the-order-and-monster-initiative-modifiers)). The party's block is movement, then missile attacks, then magic, then melee, and the movement step ends with the members who hide. The monsters' block is each group's morale check, then flight, then gazes, then the actions each group's policy chose, in order. In the party's free round after a surprise, the monsters' block does nothing.
5. Attacks with a `slow` weapon come last, after both blocks.
6. The clock advances one round, and the session checks whether the battle has ended.

So when the monsters win initiative, they strike at the members where they stood when the round was declared, before any member moves.

A declaration *fizzles* when it fails a check just before it resolves, because something earlier in the round changed what the check reads. A fizzled declaration has no effect. `DeclarationFizzledEvent` reports a fizzled melee attack with the code `battle.melee.fizzled`, a fizzled shot or throw with `battle.missile.fizzled`, a fizzled wand, staff, or rod use with `magic.device.fizzled`, and a fizzled turning with `magic.turning.fizzled`. `SpellDisruptedEvent` reports a fizzled cast or scroll read with `magic.cast.fizzled`.

#### Distance in an abstract battle and each member's advance

The SRD gives combat no map. Its Combat page measures two things: melee attacks "Are possible when opponents are 5' or less from each other", and missile attacks "Are possible when opponents are more than 5' from one another". Its Encounters page rolls one distance for an encounter: "Dungeon: 2d6 × 10 feet". osrlib keeps that one measure of distance in an abstract battle, and gives each party member their own distance from the monsters.

- A group's distance is measured from the party line, where the party stood when the encounter opened.
- Each member has an advance, their place in feet forward of the party line, in `BattleState.advance_feet`. Every member starts a battle on the line, at zero. A member behind the line has a negative advance.
- A member's distance to a group is the group's distance minus the member's advance. `member_distance_feet` works it out, and the player view reports it in `EncounterGroupView.member_distance_feet`.
- Every group lies along the same line, so a member 20' forward of the line is 20' nearer every group. The SRD doesn't say where a second group stands, and a corridor runs one way, so osrlib reads every group as lying ahead of the party when the battle opens. A member ends up on the far side of a group only when the group passes them, that is, closes beyond them, which it does only while it can't see them (see [A monster group closes on the nearest member it can see, and strikes only what it reaches](#a-monster-group-closes-on-the-nearest-member-it-can-see-and-strikes-only-what-it-reaches)).
- An abstract battle has no facing and no flanking, and osrlib adds none. A member behind the line is farther from every group.

A group's distance never goes below zero, so the party line moves back when the party falls back behind it. At the end of the party's movement step, when every living member the monsters can see stands behind the line, the line moves back to the foremost of them. It also moves back when a closing group would stop behind it. Every advance and every group's distance grow by the same number of feet, so no distance between a member and a group changes. A player-visible `PartyLineMovedEvent` (`battle.line.moved`) reports the shift, with every member's advance and every group's distance after it, so a battle screen that plays a round back event by event ends where the player view after the round stands. When every living member is invisible, the line stays where it is.

Positions end with the battle. The next battle starts with every member on the line again, and the party stands on its cell as one body. That's what the Encounters page assumes when an encounter's turn includes "time to rest, regroup, clean weapons, bind wounds, and so on, afterwards". Each battle's `BattleStartedEvent` states each member's advance and each group's distance and members, and a `PartyRanksChangedEvent` with the opening ranks follows it. A save written in the middle of a battle keeps the positions.

Locked by `test_member_positions.py`, the line's move by `test_member_positions.py::TestThePartyLineMovesBack` and `test_monster_reach.py::TestReviewRegressions`, the player view by `test_battle_player_view.py::TestThePositionsInThePlayerView`, and the playback of a round from its events by `test_battle_ranks.py::TestPlayingARoundBackFromItsEvents`.

#### Declarations and ranks

- The session rejects the whole round if any declaration is invalid, because accepting part of a round would complicate replay. It judges each declaration as if every move the round declares had already happened (see [Moving and attacking](#moving-and-attacking)).
- In a dungeon with `formation_width_limit` on, the formation width is the frontage the space around the party offers: the widest square of unbroken floor that includes the party's cell, with five feet of frontage for each member. In a room 30' by 50', the widest square is 30' across, so six members fight side by side (see [`formation_width_limit`](#formation_width_limit-default-on) for more examples). The SRD says a 10' passage has "Enough space for at most 2–3 characters to fight side-by-side." osrlib takes the lower number, so each member needs 5', and applies that to whatever space the party stands in. Two members fit side by side in a 10'-wide passage, however long it runs, and in a room the rank is as wide as the room's shorter side.
- The ranks toward a group are the living members sorted by their distance to it, nearest first, and cut into rows of the formation width. A row never mixes distances, so two members at 5' and one at 25' make two rows. Among members at the same distance, the member who got there in an earlier round stands in front, and marching order settles a tie. A member who hasn't moved has stood on the line since round zero, so before anyone moves, the ranks are the marching-order ranks. The player view's `EncounterView.ranks` lists the rows toward the nearest group, and its first row is `EncounterView.front_rank`. `BattleRoundPreview.ranks` lists the rows a planned round's moves would leave, and each movement event (`MemberMovedEvent`, `MemberWithdrewEvent`, and `GroupMovedEvent`) includes the rows and each group's front rank as the move leaves them. When the rows or a group's front rank change without a move, as when a member dies or a group that is wiped out makes another group the nearest, a player-visible `PartyRanksChangedEvent` (`battle.ranks.changed`) states them right after the events that caused the change. The SRD leaves who stands in front to "The referee should judge the number of opponents that can attack a single combatant, bearing in mind the combatant's size and the available space around them". This order is osrlib's reading: a member already fighting keeps their place, and newcomers fill the places left.
- The distance that ranks, reach, and ranges measure is how far apart a member and a group stand, whichever side of the group the member is on, so a member the group passed by 5' is within its reach. `member_distance_feet` and `MemberMovedEvent` report the signed value, which is negative for such a member.
- Melee reaches only the members of the front rank toward a group who stand within 5' of it, in both directions. `group_front_rank` and the player view's `EncounterGroupView.front_rank` list them. The session refuses a melee attack by a member farther than 5' from the group with `combat.attack.out_of_reach`, and by a member within 5' outside the front rank with `battle.declaration.not_in_front_rank`, in that order. With `formation_width_limit` off, a row holds every member at its distance, so every member within 5' of a group can fight it. There's no penalty for firing into melee, because the SRD has none.
- A party melee attack that names no monster hits the first living, visible monster of the group's front rank, its first living monsters as many as the formation width allows, with no draw (see [A monster group fights in a front rank as wide as the formation](#a-monster-group-fights-in-a-front-rank-as-wide-as-the-formation)). Monsters pick their targets with equal chance, on the monster-action stream (see [Monsters pass over statues](#monsters-pass-over-statues-and-ghouls-and-thouls-turn-from-the-members-they-paralyse)).
- A staff of striking is "Used as a magical melee weapon", so only a member who stands in a group's front rank within 5' of it may use one on that group. The same goes for the staves of power and wizardry, which strike the same way (see [Every magic staff is a staff](#every-magic-staff-is-a-staff)). The session judges that against the ranks the round's declared moves produce, as it does a melee attack, and refuses any other member's use with the same two codes.
- Under individual initiative, the session still resolves each side as a block, all of one side's actions and then all of the other's. It orders the blocks by each side's best individual total, because the SRD's phase sequence is per side. A monster group with a fixed place takes its turn in a block of its own, before or after both (see [Monsters with a fixed place in the order](#monsters-with-a-fixed-place-in-the-order-and-monster-initiative-modifiers)).

Locked by `test_member_positions.py::TestTheRanksTowardAGroup`, `test_move_and_attack.py::TestTheFrontRankAfterTheMoves`, `test_battle_player_view.py::TestThePositionsInThePlayerView`, and `test_battle_ranks.py`.

#### A frightened member flees

The SRD's *cause fear* "Causes a target within 120’ to flee for the duration unless they save versus spells", and a wand of fear's creatures "will flee from the wielder of the wand at maximum speed". Monsters that are afraid already break away and run. A party member is a player's character, so osrlib reads the fear as a limit on the player's orders instead of an action the session takes for the player:

- In a battle, the only declaration the session accepts from an afraid member is `action="move"` with `move="retreat"`, the full-rate run that "maximum speed" names. A member who can't move, such as one caught in a *web*, may only `hold`. Any other declaration gets `battle.declaration.member_afraid` before every other check, so the round's preview and each `BattleCandidate` judgement give the same answer. The member's `MemberView.conditions` shows `afraid`.
- The session requires the declaration rather than replacing it, as confusion's table replaces one, because the fear's outcome is fixed, not rolled. A client can then offer the one choice, and the command log records what the member did.
- A frightened member who retreats alone falls back their full rate each round, takes the retreat's +2 to be hit, and loses their shield's AC, as any lone retreat does. They stay in the battle, and the party line follows the rule it always does, so a party whose other members hold doesn't move back with them. When the fear ends, the member can close again.
- When every declarer retreats, the frightened members because they must and the others by choice, the party retreats as a formation, and the battle ends in flight with the evasion's test at the slowest member's rate. A party in which every member is afraid does this unless one of them can't move. That member may only `hold`, so not every declarer retreats, and the battle goes on.
- A member who becomes afraid during a round, such as one the party's wand of fear catches under `aoe_friendly_fire`, makes none of the round's later attacks, casts, or item uses.
- In a tactical battle, [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound] applies the same check to the grid's declarations. It refuses a frightened member's declared spell, scroll, weapon, or fighting withdrawal, and a retreat from one who can't move, with `battle.declaration.member_afraid`, and [`preview_tactical_declaration`][osrlib.crawl.tactical.preview_tactical_declaration] offers them none of these. The session accepts a guard against a gaze. On their turn the member takes no action, but may move and end their turn.
- A member who declared a spell or a scroll read on the grid can't move that round, so a member who becomes afraid after the round opens would be stuck, unable to cast or to run. The SRD doesn't say what becomes of a cast the caster gives up before their turn, so osrlib rules that the member drops it. At the end of the command that frightened them, the session removes the cast from the declaration and reports it with a [`DeclarationDroppedEvent`][osrlib.crawl.events.DeclarationDroppedEvent] that the players see. The member then runs as one who declared nothing. The spell was never cast, so it stays memorized, and a hit later in the round can't disrupt it. A disruption that took the spell before the fear isn't undone. A retainer who starts deserting drops a declared cast the same way.
- Outside a battle, while an encounter is open, an afraid member can't be the one who acts in any command, such as `Parley`, `TurnUndead`, `UseItem`, `GiveItems`, `TakeItems`, or `WakeMember`, and the session refuses them with `session.command.member_afraid`. `DropItems` is the exception: the SRD's Evasion and Pursuit page tells of "treasure dropped by fleeing characters", so dropping goods is something a fleeing member does, and a frightened member may drop items in an encounter and during a pursuit. `Evade`, `Wait`, and `EngageBattle` are the party's commands and are unaffected. A battle that opens applies the battle rule.
- While exploring, with no encounter open, there's nothing to flee from, so the fear limits nothing. It runs out by the clock or ends with *remove fear*, and it applies again if an encounter opens while it lasts.
- The fear is the `afraid` condition from any source, a referee's `SetMemberCondition` included. One test of it, `_afraid`, serves the party and the monsters. The two sides differ on purpose in what it does: a monster's group splits and the frightened members run out of the fight, while a party member retreats by declaration and stays in it. No monster in the compiled data frightens the party with an ability the battle applies. The lycanthropes' wolfsbane and the rats' and orcs' fears are manual abilities the referee resolves.

Locked by `test_afraid_member.py` and `test_tactical_fleeing_declarations.py`.

#### The party chooses how many stand abreast

The Party Organisation page makes the formation the players' choice: "players may decide to move in a two-column formation, with well-armoured characters in front, weaker characters in the middle, and a rear guard. The group may define different standard marching orders for common situations (e.g. standard exploration, combat, opening doors, searching, etc.)". Without a choice, a party stands as many abreast as the space allows, so in an open room a party of six stands in one rank and every member can be attacked in the first round ([#496](https://github.com/mmacy/osrlib-python/issues/496)).

- The players choose with `SetPartyColumns`, which sets `Party.columns`: at most that many members stand side by side, or as many as the dungeon allows when it's unset. On a hex the default is three abreast. It's a player command and saved party state, not a `Ruleset` flag, because the SRD gives the choice to the players. It lasts across battles until the next `SetPartyColumns`. A save written before osrlib had the field loads with it unset.
- The command takes a whole number from 1 to the number of members in the party, or none. The bound counts the dead, because a dead member keeps a place in the party and can be raised. The setting in force is always accepted, even after a `RemoveMember` leaves fewer members than it. Any other number gets `exploration.party.bad_columns`. The session accepts the command in town, on the road, and while exploring, as it accepts `ReorderParty`, and refuses it with `session.command.wrong_mode` once an encounter has begun. A battle's opening ranks come from the setting when the battle starts, and in a battle a member changes places only by the moves a round declares (see [A member who withdraws alone](#a-member-who-withdraws-alone)). The player view's `party_columns_rejections` gives the rejections for each value now.
- [On a hex](#how-many-enemies-can-reach-the-party-in-the-open), each row holds at most the smaller of the number of living members and the chosen width (three by default). In a dungeon, each row of the party holds the smaller of the space's width (`EncounterView.formation_width`, see [`formation_width_limit`](#formation_width_limit-default-on)) and `columns`. The player view reports that number in `PlayerView.rank_width` in an encounter or a battle. Outside one, `rank_width` is `columns`, because the session measures the space from cells the party may not have seen yet, and the view shows the space's width only where `EncounterView.formation_width` shows it. The ranks toward each group, the opening ranks, the ranks in the view, and the ranks on the movement events all come from the same code, so a board built from a battle's events still arrives at the view. With `formation_width_limit` off, the space has no limit, and the rows are `columns` wide.
- The marching-order ranks outside a battle use the same width, so `Party.ranks` caps each rank at `columns` too. No rule outside a battle reads those ranks: a trap springs on the first member in marching order who stands, and surprise is rolled for the whole party, so the choice changes who is in front only in an encounter and a battle.
- In a dungeon the monsters' front rank keeps the space's width. Other Combat Issues asks the referee to consider “the available space around them.” A narrower line leaves that space open. So two members in front in a room six wide can be attacked by six goblins, and the default policies pick each goblin's target from the two with equal chance. A party member in the front rank hits the first living monster of the monsters' front rank that the member can see.
- Monsters don't flank a narrow line or go around it in an open room. The first row toward a group screens the rows behind it from every attack aimed at one member: a monster's or an NPC adventurer's blow, a monster's missile attack, which it aims at the first row (see [Monsters and NPC archers shoot at the first row](#monsters-and-npc-archers-shoot-at-the-first-row)), an NPC archer's shot, an NPC's spell at one target, a petrifying gaze, and a breath that hits one target. Only an area reaches the rows behind. This isn't a rule from the SRD. It's osrlib's present limit, because an abstract battle has no facing and no flanking, and whether monsters should go around a narrow line is filed for the maintainer as [#571](https://github.com/mmacy/osrlib-python/issues/571).
- The members behind the front rank can't fight in melee, with `battle.declaration.not_in_front_rank`, whatever weapon they wield. The SRD gives no weapon the reach to strike past a fellow member: a spear's and a pole arm's brace quality only doubles damage against a charge ("Bracing against the ground doubles damage against charging monsters"), and osrlib models nothing more. Missile fire needs no place in the front rank, so the back ranks shoot and cast as before.
- An area aimed at the monsters keeps the space's width, because it lies across the monsters (see [The area footprint](#the-area-footprint)). An area aimed at the party covers the party's rows by depth from the front, as it always has, one row for each 10' of its span. A narrow line has fewer members in each row and more rows. So the sea dragon's poison spittle, "20’ diameter", covers two rows: four members of a party of six in two columns, and all six when they stand in one row. An area that spans 30' or more covers all three rows of that party, as it covers the one row.

Locked by `test_party_columns.py`.

#### Each combatant moves at its encounter rate, not the party's

The Combat page says "Movement rate: Combatants can move up to their encounter movement rate each round." The Encounters page sets that rate: "During encounters, a character can move up to one third of their base movement rate per round in feet". The rate belongs to the combatant, so each member moves at their rate, not the party's.

- A member's encounter rate is a third of their movement rate after encumbrance, doubled while *haste* is on them. The player view reports it in `MemberView.encounter_rate_feet`.
- A declaration with `move="close"` and `action="move"` or `action="attack"` moves only the member who declares it, toward the group in `target_group_id`. The member normally stops 5 feet from that group or the first living group in the way that hasn't fled. Before a fight on a hex moves to the grid, the stop is [120 feet from a group willing to fight](guides/tactical-combat.md#close-to-120-feet). A close never moves a member back. A member already at the stop or closer doesn't move, and the session reports no event for them.
- A fighting withdrawal or a retreat that not every declarer makes moves its member back alone (see [A member who withdraws alone](#a-member-who-withdraws-alone)).
- In the party's movement step, the members who fall back alone move first and the members who close move next, each in marching order. A `MemberMovedEvent` (`battle.member.moved`) reports each member whose advance changes. A member who can't move stays where they are.
- A monster group moves as one body, because its monsters share one stat block. The first `MonsterAction` with `kind="close"` in the group's actions, by a monster that can move, moves the group, at that monster's encounter rate in the mode chosen as [A monster moves in its fastest mode that works in a dungeon](#a-monster-moves-in-its-fastest-mode-that-works-in-a-dungeon) describes, doubled when every living monster of the group is hasted.

Locked by `test_member_positions.py::TestACloseMovesOnlyTheMember` and `TestFallingBackAlone`, and `test_battle.py::TestAFormationMoveNeedsEveryDeclarer`.

#### Formation moves

The party moves as a formation when every declarer makes the same defensive move. That's the convention of The Bard's Tale, where the party moves as one:

- When every declarer retreats, the formation moves off at the full encounter rate of the slowest member who stands (the OSE SRD's Combat page says "full encounter movement rate"). In a dungeon, the party escapes if it outruns everyone who would follow. Otherwise a [dungeon chase](#pursuit-in-a-dungeon) begins. On a hex, use the [wilderness evasion roll](#retreat-from-a-wilderness-battle).
- When every declarer makes a fighting withdrawal, the formation backs off at half that rate.
- A formation move moves the groups, not the members. Every group's distance grows by the formation's move, and no member's advance changes, so members who stand apart stay apart. *Haste* doubles the move only when every member who stands has it.
- A battle screen sees each group's `distance_feet` grow by the move, and every `member_distance_feet` grow by the same amount, while `EncounterView.advance_feet` doesn't change. So the screen redraws the gap between the party and each group, not the members' places.
- `move="close"` never moves the formation. It moves only the member who declares it, and it needs no agreement.
- A round whose only declarer declares a defensive move is a formation move, because everyone agreed.
- When a formation retreat starts a dungeon chase, the starting gap is the smallest distance from a standing member to a group that can follow, measured after the move. A standing member is one who is neither dead nor turned to stone, because a statue doesn't run. So a member who stood forward of the others starts the chase nearest the pursuers.

The `move` field takes the SRD's two defensive moves and `close`. Schema versions before 4 had a fourth move, `withdraw`. When osrlib loads an older command log, its lossless migration, which converts the log to the current schema without losing information, removes `withdraw` from the declaration and leaves the member holding, which is how that round played out.

Locked by `test_battle.py::TestAFormationMoveNeedsEveryDeclarer` and `test_member_positions.py::TestTheFormationAndTheEnd`.

#### A member who withdraws alone

A `fighting_withdrawal` or a `retreat` that not every declarer makes belongs to the declaring member alone, as the OSE SRD's Combat page describes both moves: "The combatant moves backwards at up to half their encounter movement rate" and "The combatant turns and flees from melee, moving up to their full encounter movement rate". The member moves back, away from the monsters, and nobody else moves.

- The member moves back half their encounter rate for a fighting withdrawal, or their full rate for a retreat. *Haste* on the member doubles it.
- Their advance goes down, and it can go below zero, behind the party line. The ground behind the line is the way the party came, so osrlib reads the SRD's "There must be clear space behind the combatant" as always met.
- Any member may fall back alone, wherever they stand, and needs no replacement. Once they've moved, the members then nearest each group form its front rank.
- A withdrawal alone needs no group in melee, and it can share a round with another member's `move="close"`. A retreat alone doesn't end the battle.

The declaration's `replacement_id` is optional. A member who falls back alone can leave it unset, or name a member to trade places with in the marching order. The trade moves nobody. Marching order decides who stands in front among members at the same distance from a group who got there in the same round. So when the withdrawing member steps out of a front rank, naming a member at the same distance brings that member into it. A member who stands farther back reaches the front rank only with `move="close"`.

The named member has to meet all of these conditions, or the session refuses the round with `battle.declaration.replacement_unavailable`:

- They're another declarer, not the withdrawing member.
- They aren't also making a fighting withdrawal or a retreat.
- No withdrawing member earlier in marching order has named them, even in a declaration the session refuses.

Apart from those conditions, nothing about the named member matters: not their rank, their rate, or which action they declared, and not whether they can move. In a formation move, a declaration that sets `replacement_id` gets the same code, because every member moves with the party.

A withdrawal alone is the only way the marching order changes in battle, and the session refuses `ReorderParty` in battle. The changed order lasts after the battle, until a `ReorderParty` outside an encounter sets it again.

In the party's movement step, a `MemberMovedEvent` reports each member's move back, and the trade follows right after it. A `MemberWithdrewEvent` (`battle.member.withdrew` or `battle.member.retreated`) reports the trade. The trade happens only when the move happens and both members are alive. A member who can no longer move when the step comes stays where they are, and the two keep their places in the marching order.

A retreat's penalties fall only on the members who retreat, and they last the whole round, whichever side acts first: "This round: ... the opponent gains a +2 bonus to all attacks against the retreating combatant and ignores any AC bonus due to the combatant's shield". A formation retreat is every declarer retreating, so it exposes every member to those penalties, including against monsters that win initiative and strike before the party moves off. A confused member's attack on a fellow member who declared a retreat gets no bonus (osrlib's reading), because the SRD gives the bonus to the retreating combatant's opponent, and a fellow member isn't one.

During a formation retreat, the session remembers which members stood in each group's front rank within 5' of it when the round was accepted. It resolves that group's `melee` on any of those members, even after the formation move has added to the group's distance and taken it out of reach. The SRD gives the opponent its attacks against a retreating combatant for the whole round, and this is how osrlib reads that for a party that wins initiative and moves off first. The default policies close first and aim at the members their close will reach, so the rule matters most for a `melee` aimed at a member the group can no longer reach, like one from a policy that your game supplies. The player view never shows this reach, because a formation retreat ends the battle when the round ends. A member who retreats alone has no such rule: once they've moved out of reach, the group's melee doesn't reach them.

Locked by `test_member_positions.py::TestFallingBackAlone`, `TestTheTrade`, and `TestTheTradeRefusals`, by `test_single_withdrawal.py`, and the formation retreat's exposure by `test_single_withdrawal.py::TestAFormationRetreatIsExposedAllRound`.

#### Moving and attacking

The Combat page says "Movement and attacking may be combined in the same round." So a member may close on a group and attack it in one round.

- With `action="attack"` and `move="close"`, the member closes in the party's movement step and attacks in the missile step or the melee step of the same round. A member reaches a group in melee this round when their distance to it is at most their encounter rate plus 5'.
- Before the round starts, the session works out where every declared move would put each member, with the same arithmetic the movement step uses, and judges every declaration there. The member's distance after their close decides whether the attack is a melee or a missile attack, and which weapon the session chooses when the declaration sets no `weapon_id`. A melee attack is judged against the front rank that every declared move and trade would produce, so a member who steps into the place another member leaves can strike in the same round. `combat.attack.out_of_reach` reports the distance the close would leave.
- That projection leaves out what the monsters do, because the session decides that after it rolls initiative. When the monsters act first, a member's close can fall short, and their melee attack then fizzles (see [A melee attack that position stops fizzles](#a-melee-attack-that-position-stops-fizzles)).
- To judge a plan before you send it, call `preview_battle_round` with the declarations planned so far. It runs the same checks over the same projection, takes no draw, and changes nothing.
- To judge the actions a member could still choose, pass them to `preview_battle_round` as `candidates`, each with the targets to try. Each candidate is judged in place of the member's own planned declaration, after every other member's planned move. The result gives every rejection at each target, with the codes the plan's own rejections use, and says whether an attack would be a melee or a missile attack there, as the session decides it at the projected distance.

Some actions can't combine with a move:

- A caster can't move. The Combat page says "No movement: The spell caster cannot move and cast a spell in the same round." The session refuses `action="cast"` with any `move` with `battle.declaration.cast_cannot_move`.
- `action="attack"` takes only `move="close"`. The session refuses `action="attack"` with `move="fighting_withdrawal"` or `move="retreat"` with `battle.declaration.move_not_combinable`. For a retreat, that's the SRD as written: "the retreating combatant may not attack". The SRD forbids attacking only for a retreat. It takes nothing away from a fighting withdrawal, and the SRD as written would allow a missile attack after the move. osrlib doesn't represent that, because a member declares one thing per round and the fighting withdrawal is that thing. This is osrlib's reading. An `action="move"` declaration with `move="fighting_withdrawal"` or `move="retreat"` makes no attack, even when it also sets a `weapon_id` or a `target_group_id`.
- `action="turn_undead"`, `action="use_item"`, `action="give_item"`, `action="wake"`, `action="ready_item"`, `action="hide"`, or `action="hold"` with any `move` gets `battle.declaration.move_not_combinable`. Turning, using an item, handing one over, waking a sleeper, readying a weapon or a shield, and hiding are each a member's whole action for the round, which is osrlib's reading.
- `action="attack"` with `move="close"`, from a member who can't move, gets `battle.declaration.cannot_move`.

The session checks for `battle.declaration.cast_cannot_move` and `battle.declaration.move_not_combinable` after the back-stab checks and before the checks for the action, and each has the member's id as its `character` param. It checks for `battle.declaration.cannot_move` on an attack after the attack's group and weapon checks.

Locked by `test_move_and_attack.py` and `test_single_withdrawal.py::TestNoAttackWhileWithdrawing`.

#### A melee attack that position stops fizzles

The session judges a melee attack before the round starts, but the round can change where members stand before the melee step. The Combat page allows melee only when "opponents are 5' or less from each other". So a declared melee attack resolves only if, when the party's melee step comes, the member stands in the group's front rank within 5' of it.

- Otherwise the attack fizzles. The member makes no attack roll, and the session reports a player-visible `DeclarationFizzledEvent` with the code `battle.melee.fizzled`. Its `group_id` is the group. Its `reason` is `combat.attack.out_of_reach` when the member is farther than 5' from the group, or `battle.declaration.not_in_front_rank` when the member is within 5' but not in its front rank.
- That happens when a member the round expected to step back can no longer move and still stands in the place. It also happens when the monsters win initiative and the group runs before the member's close.
- An attack that closes from beyond 5' to within 5' stays a melee attack wherever the member ends up. When the close falls short, the attack fizzles instead of turning a dagger's stab into a throw the player never declared.
- A slow melee attack faces the same check again when it resolves at the end of the round. A staff's strike for a charge takes the same checks at the same two points, and fizzles as a device use does (see [Every magic staff is a staff](#every-magic-staff-is-a-staff)).
- Against a group that runs, what decides it is where the member stood when the round was accepted: a member who already stood within 5' of the group still strikes it, wherever it has run since, and a member who was closing on it fizzles. A group that runs out of the battle altogether leaves nothing to strike, so even a member who stood within 5' of it fizzles with `combat.attack.out_of_reach`. The SRD gives the opponent its attack against a retreating combatant, and osrlib reads only a member already within 5' as that opponent. When the group acts first, the session reports the group's `GroupMovedEvent` before the member's `AttackRolledEvent`, because it reports events in the order it resolves them, and it doesn't reorder them. The attack event has [`defender_retreating`][osrlib.core.events.AttackRolledEvent.defender_retreating] set, so you can word the attack as a blow struck as the group turned to run rather than as a sword stroke at the distance the group now stands. The field is set on every attack that gets the retreat's +2, in both directions, including an attack on a member who declared a retreat.
- An attack whose group has no living monster the member can see left to strike fizzles too, with the reason `battle.declaration.no_target`. That's the code the session refuses such an attack with at the start of the round. It happens when the party's missiles or spells, or an earlier member's melee, kill every monster in the group. The session checks for a target before it checks the member's position, as it does at the start of the round, so the member gets `no_target` whether or not they closed, and wherever they stand.

A shot, a thrown weapon, or a thrown flask fizzles the same way when it comes up and can't reach anyone in its group, with the code `battle.missile.fizzled` and the group's id. The reason is one of these: `battle.declaration.no_target` when the group has no living monster the member can see left in its reachable rank, `battle.declaration.unknown_group` when the group ran out of the battle, which is the code a wand aimed at a group that left the battle fizzles with, or `combat.attack.out_of_range` when the group now stands beyond the weapon's or the flask's long range, for example because it ran from the party first. `validate_attack` refuses a shot past long range before the round with the same code. A slow missile weapon, such as a crossbow, gets the same check when its shot comes up at the end of the round. A shot also fizzles, with the reason `battle.declaration.no_ammunition`, when the member has no unit left that the weapon fires as the shot comes up (see [Each shot fires one unit of ammunition and uses it up](#each-shot-fires-one-unit-of-ammunition-and-uses-it-up)). The member spends no ammunition, keeps the flask, and draws nothing. The fizzle ends the member's attempt to hide, as a melee fizzle does, but it isn't an attack, so it leaves the member's invisibility and identifies no magic weapon. The event's `item_id` is the flask's catalog id for a thrown flask. A wand, staff, or rod aimed at a group whose monsters are all dead still resolves, as an area spell aimed at that group does: the device spends a charge and catches nobody.

Locked by `test_move_and_attack.py::TestTheMeleeStep` and `TestTheMeleeFizzleEvent`, by `test_melee_no_target.py`, for a shot or a throw by `test_missile_no_target.py`, and for the attack event's `defender_retreating` by `test_retreating_defender.py`.

#### Light and sight are reported in the view only

The Hazards and Challenges page says "Typical light sources enable normal vision within a 30' radius." and "Infravision works within a limited range (60' for monsters, unless specified otherwise in a monster's description)." The Adventuring Gear page says a torch "casts light in a 30' radius", and the Dwarf and Elf pages each give "infravision to 60'". The Combat page's only rule about sight is for spells: "Unless noted in a spell's description, the intended target ... must be visible to the caster."

With members at different distances from a group, the group can stand beyond every member's light. osrlib reports what each member can see, and the session refuses nothing because of it:

- `EncounterGroupView.lit` is true when a living member with a burning light, like a torch or a lantern, stands within that light's radius of the group, measured by the member's distance from the group. A darkness effect that puts out the party's light leaves every group unlit. On a level lit by daylight, every group is lit unless such a darkness puts the light out.
- `EncounterGroupView.seen_by` lists the living members who see the group: every member who isn't blind when the group is lit, and otherwise each member whose infravision reaches it. A blind member is never in it, even when the group is lit. A darkness effect that stops infravision leaves it working for nobody.
- The SRD says "Visible light (normal or magical) and large heat sources prevent infravision from functioning." osrlib doesn't apply that in battle, so an elf beside a torchbearer still sees a group past the torchlight by infravision.
- The session accepts a missile attack, a thrown item, or a spell aimed at a group nobody can see. Your game decides whether to offer one, and how to describe it.
- Invisibility makes no difference inside a group that the members can't see. The darkness hides every creature of the group, and the view shows none of their conditions, so a declaration or a candidate judgement that names one of its creatures is judged as it would be for a visible creature, and the blow or the spell resolves on that creature. A blow that names no creature goes to the first living monster of the group's front rank, invisible or not. A declaration that names a creature fizzles for invisibility only when a member can see the group as the action comes up. So the session's answers never single out an invisible creature that the players can't see (#602). In 2.18.0 such a declaration was refused with `battle.declaration.invisible_target`. Locked by `test_unseen_invisible_target.py`.
- When an encounter ends, the effects still on its creatures end with it, and the events that report it are the referee's. The creatures are dead, gone, or left behind, and an effect that ends on one of them, such as the invisibility of a creature the players never saw, isn't something the players watch. In 2.18.0 those events were the players'.
- In a battle, the player view shows no conditions for a group that the party can't see, and the condition events about its creatures have referee visibility, decided by the sight of the party once the command has resolved. When a confused creature of such a group strikes a fellow, the blow goes to the referee too: its attack, damage, and saving throw events. A creature's death reaches the players either way, and so does the party's own attack on such a group, the result of a member's own turning, and an attack from such a group on a member.

Locked by `test_battle_player_view.py::TestLightAndSightInThePlayerView`, and for the events about such a group by `test_unseen_group_events.py`.

#### Turn undead, disruption, and concentration

- Turn undead resolves in the magic phase, needs no declaration posting, and can't be disrupted, because it's a class ability, not a spell. It names no group. It reaches every living monster in the groups that haven't fled when it resolves (see [the turning pool](#the-turning-pool-spends-lowest-first-stops-at-the-first-unaffordable-monster-and-always-affects-one)).
- The session detects disruption by the RAW trigger: a declared caster is successfully attacked, or fails a save, before acting.
- A caster who declares anything other than `cast` or `hold` stops concentrating. A turning counts, so a cleric who declares one stops concentrating, even when confusion stops the turning before it resolves.
- A caster maintains one concentration spell at a time: casting a second ends the first, and a spell that needs no concentration leaves it alone ([#167](https://github.com/mmacy/osrlib-python/issues/167)).

Locked by `test_rules_calls.py::TestTurningEndsConcentration` and `test_rules_calls.py::TestOneConcentrationSpellAtATime`.

#### An attack that names no weapon

An `attack` declaration that names no weapon uses the wielded weapon that suits the attack ([#162](https://github.com/mmacy/osrlib-python/issues/162)). The SRD decides melee or missile by distance alone: "Melee: Close quarters weapon (5' or less)" and "Missile: Thrown or fired weapon (greater than 5' distance)". So the member's distance to the group decides it: a melee attack at 5' or less, and a missile attack beyond. The session measures it when it accepts the round, after the close the same declaration makes, if any. So a member who closes into reach with a dagger strikes with it, and a member who stays back throws it.

- The session takes the first wielded item with the `melee` or `missile` quality, in the order the member equipped them.
- For a missile attack, it prefers the first whose long range reaches the group. When none reaches, it takes the first missile weapon, and then refuses the attack with `combat.attack.out_of_range`.
- A real weapon comes before an improvised one, and equip order holds within each kind. An improvised weapon is a gear item whose stats come from its combat facet, like a torch. A member who lights a torch and then draws a sword, the usual dungeon setup, swings the sword. The torch still counts when nothing else suits the attack, because the weapon table gives it the melee quality.
- A splash weapon never counts, because a `use_item` declaration throws it. A magic item with no base weapon, like a wand, has no weapon stats.
- A member with nothing that suits the attack strikes unarmed.

The session makes the choice once, when it accepts the round. The round then plays out exactly as if the player had named that weapon, even when the distance changes before the attack resolves. The command log contains the declaration as it was sent. Locked by `test_weapon_default_and_device_recheck.py`.

#### The magic phase re-check

The session judges a declaration twice: once when it accepts the round, and again in the magic phase immediately before the declaration resolves. The second time, it runs every check the declaration passed the first time, because the phases between the two can change what those checks read. Failing any one of them fizzles the declaration, whatever the round changed to cause the failure. Two cases that occur:

- An ally's *silence 15' radius* anchors on the party's cell earlier in the same magic phase. The re-check refuses a cast with `magic.cast.silenced_area`.
- The party's last torch goes out as its bearer dies in the missile phase. The re-check refuses a scroll read with `exploration.action.requires_light`.

A cast or scroll read that the re-check refuses isn't cast, and it never raises an exception out of the round. The caster loses the memorized copy, or the scroll loses its spell, exactly as a disruption loses it. The round reports it with `magic.cast.fizzled` on `SpellDisruptedEvent`, whose `reason` field contains the first rejection code the re-check produced. A caster the round already disrupted reports `magic.cast.disrupted` instead, because the disruption check runs first.

A wand, staff, or rod use and a turning get the same re-check ([#145](https://github.com/mmacy/osrlib-python/issues/145)):

- A wand aimed at a group that fled the battle fizzles with `battle.declaration.unknown_group`.
- A staff's strike for a charge doesn't resolve in the magic phase. It's a blow with a slow weapon, so it faces a melee attack's checks instead (see [Every magic staff is a staff](#every-magic-staff-is-a-staff)). A staff of striking in the hands of a member named in a `replacement_id`, whose trade didn't happen, fizzles with `battle.declaration.not_in_front_rank`, because those checks read the ranks as they stand.
- A turning fizzles with `battle.declaration.no_target` when no living monster is left in any group that hasn't fled, because the missile phase or an earlier declaration in the magic phase killed the monsters or drove them off. That check asks whether any monster is left, not whether any undead is, so it tells the player nothing about which monsters are undead.

A potion given to another member to drink and a hand-over are checked again too, where the members stand then (see [One member reaches another](#one-member-reaches-another)).

`DeclarationFizzledEvent` reports a device use or a turning that fizzles, with the code `magic.device.fizzled` or `magic.turning.fizzled` and the same `reason` field. `SpellDisruptedEvent` stays for spells and scrolls, so its `spell_id` always identifies a spell. A fizzled device use costs what a `hold` costs: the device was never used, so it keeps its charge, isn't identified, and breaks no invisibility. A fizzled turning draws nothing and costs nothing.

Each battle round advances the clock one round through the ledger. Locked by `test_battle.py`, the formation moves by `test_battle.py::TestAFormationMoveNeedsEveryDeclarer`, a member's withdrawal alone by `test_member_positions.py` and `test_single_withdrawal.py`, and the re-check by `test_battle.py::TestTheMagicPhaseRechecksADeclaration` and, for devices and turnings, `test_weapon_default_and_device_recheck.py` and `test_turning_and_staff.py`.

#### One member reaches another

The SRD doesn't say whether one character can hand an item to another in a fight, or give a potion to another to drink. Its Potions page says "Drinking a full dose of a potion takes one round", and doesn't say the drinker has to be the character who carries the potion. Its Combat page says "Players must inform the referee if they intend to cast a spell or move when in melee. Other actions need not be declared", so the rules expect other actions in a round without listing them. Where no rule applies, the Referee's Role page says "When a player wishes to do something not covered by a standard rule, the referee must consider how to determine the outcome", and the Time, Weight, Movement page says "The referee must adjudicate what may be accomplished in a given period of time." These are osrlib's rulings ([#224](https://github.com/mmacy/osrlib-python/issues/224), [#225](https://github.com/mmacy/osrlib-python/issues/225)).

Reach:

- Outside a battle, the party stands together, so any member reaches any other.
- In a battle, two members reach each other when their advances are within 5' of each other. That's the Combat page's distance for melee, which is "possible when opponents are 5' or less from each other". The session judges it where the two members will stand once the round's declared moves are made, with the projection it uses for an attack that closes. So a member who closes 20' toward a group this round is out of reach of a member who stays on the line.
- The session refuses an action on a member out of reach with `battle.declaration.member_out_of_reach`. Its `character` param is the member who acts, and its `target` param is the other member.
- `EncounterView.advance_feet` gives each member's advance, so a front end can tell who reaches whom before the round. `preview_battle_round` reports the refusal for a planned round, after the moves planned so far, and for each target of a candidate you pass it in `candidates`.

A potion for someone else:

- `UseItem.target_id`, or the one id in a `use_item` declaration's `targets`, is the id of the member who drinks. With no target, the carrier drinks.
- The use and the round it takes are the carrier's. The potion's effect lands on the drinker, and so do the sickness of mixed potions and the weekly limit of a potion of invulnerability.
- A member who is dead or turned to stone can't drink, and the session refuses the use with `items.use.target_cannot_drink`. A member who is asleep or paralysed can be given a potion to drink, which is osrlib's reading of what a carrier can do for a helpless companion.
- A target that isn't a party member gets `items.use.target_not_allowed`.
- `ItemUsedEvent.target_id` is the drinker's id when the carrier gave the potion to another member.

Handing an item over:

- `GiveItems` is legal during an encounter, where it takes the encounter round, as `DropItems` and `UseItem` do. In town, on the road, and while exploring, it takes no time.
- In a battle, a hand-over is a declaration: `action="give_item"`, with the item in `item_id` and the recipient as the one id in `targets`. It moves one item, or one unit of a stack. It's the giver's whole action for the round. It resolves in the party's magic phase, with the party's other item uses, and reports an `ItemsGivenEvent`.
- The declaration gets the checks `GiveItems` makes, in the same order: the recipient is another member, who is able to act, a magic item whose curse has been revealed can't leave its bearer, and the giver carries the item. Reach comes last.
- The session refuses the `GiveItems` command in a battle, because a battle round is one command with a declaration for each member.

Taking a helpless member's goods:

- `TakeItems` lets a member who can act take items and coins from a member who is dead, paralysed, or asleep. The taker is the one who acts, so `character_id` names the taker, as it names the actor in every other command, and `from_id` names the helpless member. The SRD gives no procedure for it. osrlib's reading is that a companion can take what a fallen or sleeping member carries. The helpless member stays in the party, unlike a member who leaves with `RemoveMember`, so *raise dead* can still reach them.
- A burning torch can be taken too. Lighting a torch uses the item up, so a burning torch is a light effect on its bearer and not an item in the pack. A `"torch"` in a take's `item_ids` takes a burning torch from the helpless member's hand first, and its light moves to the taker with the time it has left, because a torch in the hand is the one a companion reaches for. An unlit torch from the pack comes only once no burning one is left. A member who can act chooses what they give, so a `"torch"` in `GiveItems` gives an unlit torch from the pack first, and the burning one in the hand only when no unlit one is left. `ItemsGivenEvent.lit_item_ids` lists what arrived burning. A burning lantern's light moves with the lantern. `ItemsTakenEvent.lit_item_ids` lists each torch and lantern that arrived burning. A dead member's burning torch lights nothing until someone takes it, because the party's light counts only living members, and it burns down on the body meanwhile. A sleeping or paralysed member's torch still lights the party. A member who leaves play with `RemoveMember` and `give_to` hands over a torch burning in their hand with everything else, as a `GiveItems` of it would, and the torch keeps the time it has left and whether it was lit in hand, as a sword's light and a lantern's do. Without `give_to`, the torch leaves with the member.
- The goods move as `GiveItems` moves them, with the same checks of what the source carries. An equipped item comes off, a magic item releases its effects, and everything arrives unequipped in the taker's pack.
- A petrified member's goods can't be taken, and the session refuses with `exploration.take.source_petrified`. The SRD's *flesh to stone* "Transforms a living creature (including equipment) into stone", so the equipment is part of the statue until *stone to flesh* restores the member.
- A cursed item whose curse has been revealed stays with the member it binds, dead or not, and the session refuses it with `items.curse.stuck`. The SRD's cursed weapons say "the character comes under the curse and is not able to discard the item" and "The curse can only be removed with magic". Death doesn't lift the curse, so the item stays until *remove curse*, and a revived member still carries it. A cursed item whose curse hasn't been revealed is taken like any other item and stays unrevealed. `RemoveMember` with `give_to` is different: the member leaves play, and the curse, which held only that member, goes with them.
- A member who can act hands goods over with `GiveItems`, and the session refuses them as a source with `exploration.take.source_able`.
- It's legal in town, while exploring, and in an encounter, where it takes the encounter round, as `GiveItems` does. The session refuses it in a battle. A battle declaration for it would need a new action kind with the taker as the declarer and the source as the one id in `targets`, the reach check of `give_item` between the two members' advances, and the same one-item limit.
- It reports an `ItemsTakenEvent` with the code `exploration.item.taken`. Its `character_id` is the taker, who acted, as in every other event that names a member who acts, and `from_id` is the member the goods came from. It has the goods fields of an `ItemsGivenEvent`, built by the same code, so the item names, the valuables' own names, and the identification of a bag of holding that now takes treasure work as they do for a gift.
- `PlayerView.take_items_rejections` answers for every pair of members from the check the command makes, keyed by the source and then by the taker. Locked by `test_take_items.py`.

Waking a sleeper:

- The SRD's Sleep page says "**Awakening:** Enchanted creatures can be forcefully awakened (e.g. by slapping)." [`WakeMember`][osrlib.crawl.commands.WakeMember] lets a member who can act wake a member asleep from the spell, and a battle declaration with `action="wake"` does the same in a battle, as the waker's action for the round, with the reach check of a hand-over. The sleeper's sleep ends at once.
- The rule is about creatures "enchanted by this spell", so a wake ends only the effects of the kind `sleep`, the kind every *sleep* spell's effect has, whether a member, a monster, an NPC adventurer, a scroll, or a device cast it. A sleeper with any other sleep is refused with `exploration.wake.not_enchanted`: a referee's [`SetMemberCondition`][osrlib.crawl.commands.SetMemberCondition] with `asleep`, whose effect has the kind `asleep`, and an authored trap's sleep, whose kind is `trap_asleep`. The marker is the kind the spell's effect has always had, so a sleeper in a save from 2.18.0 can be woken. The kinds are in `PlayerView.effects`, so the refusal reveals nothing.
- A dead sleeper is refused with `party.member.dead`, a petrified one with `exploration.wake.target_petrified`, and a member who isn't asleep with `exploration.wake.not_asleep`. The checks of the waker come first.
- Waking takes no time in town, on the road, and while exploring, as a hand-over does. In an encounter it takes the encounter round. That round advances a dungeon chase or stops a wilderness flight. `PlayerView.wake_member_rejections` answers for every pair of members from the check the command makes, keyed by the sleeper and then by the waker.
- Monsters and NPC adventurers can wake a sleeper of their group with a `MonsterAction` of the kind `"wake"`, judged by the same check of the sleeper. A group stands together at one distance from the party, so its members are beside each other. The wake is the waker's one action for the round, so a monster that has carried out its action can't also wake a sleeper. The default NPC policy, `NpcPartyPolicy`, has an NPC that would otherwise do nothing, because it has no member to attack or stands behind its band's front rank, wake the first sleeper of its band. It never gives up a heal, a potion, a cast, a shot, or an attack for it. The default monster policy, `ScriptedPolicy`, never wakes a monster. That is the default policy's choice, not a rule: nothing in the monster data says which monsters have the wit to shake a companion awake, so a game whose monsters do it gives them a policy of its own.

Locked by `test_wake_member.py`.

Touch:

- Most touch spells give their range as "The caster or a creature touched". osrlib reads touch as melee reach, 5', so `validate_cast` refuses a touch spell at a `CastContext.distance_feet` beyond 5' with `magic.cast.out_of_range` ([#166](https://github.com/mmacy/osrlib-python/issues/166)).
- In a battle, the session passes the distance from the caster to each target. For a member target, that's the distance between the two members after the round's declared moves, as for reach. For a monster target, it's the caster's distance to the monster's group. So a cleric's *cure light wounds* reaches a member who stands beside them, and not one who has closed 20' ahead.
- A touch on a monster follows the rule for melee. The *cause light wounds* page says "In combat, a melee attack roll is required", and osrlib gives every touch on a monster the reach of a melee attack. A caster within 5' of the monster's group has to stand in the party's front rank toward it, or the session refuses the cast with `battle.declaration.not_in_front_rank`. The monster must be in its group's front rank or, [on a hex](#how-many-enemies-can-reach-the-party-in-the-open), have a place to strike the party. Otherwise the session refuses the cast with `combat.attack.out_of_reach`, whose `target` param is the monster's id. So a cleric in the second rank can't reach past the fighters to touch a goblin, and in a dungeon a cleric in the front rank can't reach past the goblins in front to touch one behind them. A touch spell at a group farther than 5' gets `magic.cast.out_of_range`, from the spell's range.
- The NPC adventurers of a group stand together, so an NPC cleric's cure spell reaches any member of its group.
- The Staff of Healing page says the staff "Has the power to heal those touched", so a staff of healing takes the same reach in a battle. Another member has to stand within 5' of its user, or the use gets `battle.declaration.member_out_of_reach`. A monster's group has to stand within 5' of the user, or the use gets `combat.attack.out_of_reach`, and then the touch follows the rule for melee, as a touch spell's does. A target id gets `items.use.unknown_target` unless it's a party member's or a creature's in a group of the encounter that hasn't fled. That's the code an id that matches no creature gets, so a dead creature of an encounter that has ended gets it too.
- A creature that's dead or turned to stone can't be healed, so the session refuses a staff of healing used on one with `items.use.target_cannot_be_healed`, in a battle and outside one, as it refuses a potion given to such a member. The refused round costs nothing, so the staff stays unidentified.
- The Staff of Healing page says the staff "Is effective on any individual at most once per day". A use on a creature the staff already healed that day would do nothing, so the session refuses it with `items.use.target_healed_today`, in a battle and outside one, after the check for a creature that's dead or turned to stone. The refusal costs no action, no round, and no draw. The session records the day the staff last healed each creature in the staff's instance state, so the limit resets when the session's day count changes.
- A potion, a staff of healing, and a hand-over act on one creature, the one id in a declaration's `targets`. A potion and a staff of healing take an empty `targets` as the member who uses them. A hand-over has no default recipient. The session refuses a declaration with any other number of ids with `battle.declaration.target_count`, whose `supplied` param is the number given.

When the step comes:

- A potion given to another member, a hand-over, and a staff of healing's touch are checked again in the magic phase, where the members stand then. The members' moves come earlier in the party's block, but a member who can no longer move when the movement step comes stays where they were, so two members can end up farther apart than the round expected.
- A potion or a hand-over that fails the check doesn't happen, and the item stays with the member who carries it. That happens when the drinker died or turned to stone, the recipient can no longer act, or the two members no longer reach each other. The session reports a `DeclarationFizzledEvent`, at `magic.potion.fizzled` for the potion and at `battle.give.fizzled` for the hand-over, with the item in `item_id`, the member it was for in `target_id`, and the failed check's rejection code in `reason`. The fizzle costs what a hold costs: no draw, and nothing changes hands. A potion that fizzles isn't identified.
- A staff of healing that fails the check fizzles with `magic.device.fizzled`, like any other device use.

Locked by `test_member_reach.py`, `test_potion_target.py`, `test_review_fixes.py`, and `test_session_reports.py`.

#### Readying a weapon or a shield

The SRD has no rule for changing weapons in a fight. Its Combat page lists what a character does in a round and says "Other actions need not be declared", and its Referee's Role page says "When a player wishes to do something not covered by a standard rule, the referee must consider how to determine the outcome". osrlib's ruling is that a member can ready one weapon, piece of gear with a combat use, or shield from their pack during an encounter or a battle, and that doing so takes the member's action for the round ([#706](https://github.com/mmacy/osrlib-python/issues/706)). Tables rule it both ways, so the cost is the flag [`readying_takes_action`](#readying_takes_action-default-on), and with the flag off readying is free. This entry describes the default. The rest of it, what can be readied and what a readying puts away, holds under either setting.

- `EquipItem` and `UnequipItem` are legal only in town, on the road, and while exploring, so without this ruling a fighter who meets goblins 60' away with a sword and a shield equipped and a short bow in the pack can't shoot them. In an encounter the readying is a `ReadyItem` command, which takes the encounter round as `UseItem` does. That round advances a dungeon chase or stops a wilderness flight. In an abstract battle it's a declaration with `action="ready_item"` and the item in `item_id`, which resolves in the party's magic phase with the party's other item uses, so the member attacks with the weapon from the next round. On a grid it's a `TacticalAction` with `action="ready_item"`, in the spells phase, and it ends the member's turn as a `use_item` does.
- Only what a member fights with can be readied: a weapon, gear with a combat use such as a torch or a flask of oil, an enchanted weapon, a magic staff, and a shield, mundane or magic. Armour, a ring, a wand, a rod, and a miscellaneous magic item can't be readied in a fight, and the session refuses them with `items.ready.not_weapon_or_shield`. An item that `EquipItem` calls not equippable, such as a potion or ammunition, keeps `items.equip.not_equippable`.
- The result is what `EquipItem` gives while exploring. The class checks are the same, a readied weapon joins the member's wielded weapons beside the ones already there, a mundane stack is readied whole, and a magic item's worn effects attach.
- Where `EquipItem` would refuse a two-handed weapon beside a shield with `items.equip.two_handed_with_shield`, a readying puts the conflicting items back in the pack first, in the same action: the shield for a two-handed weapon, and every wielded two-handed weapon for a shield. A shield readied while another is worn puts the worn shield away first, ahead of any two-handed weapon. Neither equip command is legal in a fight, so refusing would leave the fighter no way to draw the bow. Each item goes back as `UnequipItem` puts it there, releasing a magic item's worn effects. A cursed item whose curse has been revealed can't come off, so the session refuses the readying with `items.curse.stuck`, and nothing changes. A cursed item whose curse hasn't been revealed goes back to the pack and stays unrevealed, as it does for `UnequipItem`.
- A member who can't act, is confused, or is afraid is refused as for a hand-over or a wake. In a battle, a member who can't act by the time the magic phase comes doesn't ready, as a hand-over doesn't happen, and a confused member's readying happens only in a round the member acts with free will. A readying whose item to put away had its curse revealed earlier in the round, as a monster's blow can reveal a worn shield's, fizzles with a `DeclarationFizzledEvent` at `battle.ready.fizzled`, and nothing changes.
- A readying draws no dice. Every check runs before the command takes effect, so a refused readying costs no draw, no time, and no state.
- `ItemReadiedEvent` reports the readying, with the ids of the items put away in `put_away_ids`. `EncounterView.ready_items` lists, for each member in an encounter or each declarer in an abstract battle, every weapon and shield in the pack with the rejections the session would give the readying and the items it would put away, and `TacticalTurnPreview.magic` lists the same on a grid. `EncounterView.readying_takes_action` shows the players which ruling the table plays.

Locked by `test_ready_item.py`.

### A back-stab needs surprised monsters or a hiding thief

A thief back-stabs in battle in two cases: in the free round the party gets by surprising the monsters, and from hiding. The OSE SRD's thief entry says "When attacking an unaware opponent from behind, a thief receives a +4 bonus to hit and doubles any damage dealt." An abstract battle has no facing: it gives each group a distance from the party and no position, so no attack comes from behind by geometry there. A battle on the grid adds a third case, from the rear arc (see [The tactical battle: three ways to back-stab](#the-tactical-battle-three-ways-to-back-stab)). osrlib reads "an unaware opponent from behind" in two ways: as a monster the party surprised, in the round it can't act, and as a monster a hiding thief strikes without being noticed.

Either way, the back-stab works like this:

- A member declares a back-stab by setting `BattleDeclaration.back_stab` on an `attack`.
- The attack has to be a melee attack, because a back-stab is a strike from behind. A missile weapon, or a dagger aimed at a group more than 5' from the thief after their close, doesn't qualify.
- The member's class needs the `back_stab` ability. Its params give the +4 to hit and the ×2 damage multiplier, which doubles the whole sum of the weapon's dice and the member's modifiers. The attack ignores the defender's shield, as the kernel does for any attack from behind (see [the damage pipeline order](#the-damage-pipeline-order)).
- The kernel marks the attack with `AttackRolledEvent.back_stab`, on an automatic hit too, so a game can say so.

In the free round:

- The session accepts a back-stab from any member who can make one while `BattleState.monsters_hold_rounds` is above zero as it accepts the round, which is the party's free round. Every attack roll the declaration makes that round is a back-stab, even when the monsters win initiative and their held turn passes first.
- A thief can close on a group and back-stab it in the same round, with `move="close"` on the attack. The session judges the back-stab at the distance the close will reach, so a thief reaches a group up to their encounter rate plus 5' away. That's 35' for a thief in leather armour under the default `basic` encumbrance, and 45' for one in no armour. *Haste* doubles the rate. A group farther away can't be back-stabbed in the free round, because the Encounters page gives the surprising side one round: "The side that is not surprised gains a one round advantage."

The Thief page limits hiding and sneaking. Hide in shadows "Requires the thief to be motionless—attacking or moving while hiding is not possible", and with move silently, "A thief may attempt to sneak past enemies unnoticed." Neither skill covers a thief who hides during a fight and then strikes from hiding. osrlib allows it, and reads the two skills together: hide in shadows to go unseen, and move silently to reach the monster unheard. The ruleset's `back_stab_needs_both_skills` flag chooses how the two rolls combine, and neither setting is the rules as written. A thief hides and strikes this way:

- A member whose class has thief skills can declare `action="hide"` when they won't stand in the first row of the party's ranks toward any group still in the fight, once the round's declared moves are made. The session refuses any other member's hide with `battle.declaration.hide_not_a_thief` or `battle.declaration.hide_in_front_rank`, and `EncounterView.can_hide` lists who can hide. `BattleRoundPreview.can_hide` lists who could hide beside the declarations planned so far, judged where the other members' planned moves would leave the party. A hide takes the member's action for the round, and it can't combine with a move. Hiding is a battle declaration only, so every battle starts with nobody hiding.
- The hide resolves at the end of the party's movement step, in marching order, and the session rolls hide in shadows on the combat stream. The Thief page says "The referee should roll for hear noise, hide in shadows and move silently on the player’s behalf, as the thief does not immediately know if the attempt was successful", so only the referee sees the roll, in a `DetectionRolledEvent`. The players see a `HideAttemptedEvent`, which doesn't say how the roll went and comes right before the referee's `DetectionRolledEvent`, and `EncounterView.hiding` lists who is hiding. `BattleState.hiding` holds each result for the referee, and a save keeps it.
- A hiding member can declare a back-stab in any round. It needs no place in the group's front rank, but the group has to stand within 5' of the member, or the declaration has to set `move="close"` to bring it within 5'. The session accepts it because the member is hiding, never because of how the roll went, so a refusal reveals nothing the referee keeps from the players.
- A `close` on a back-stab from hiding is part of the thief's approach. The thief closes in the party's movement step with the round's other moves, the close doesn't end the attempt, and the move silently roll at the attack is the roll for that approach. That's a second departure from the Thief page's "attacking or moving while hiding is not possible": osrlib lets a hiding thief move up to a monster and strike it. After the attack, the thief stands where the close took them.
- When the attack comes up, before its first attack roll, the session rolls move silently on the combat stream, again for the referee alone. It makes the roll whatever the hide in shadows roll was and whichever way the flag is set, so the two settings draw the same numbers. A back-stab with a slow weapon, such as a battle axe, comes up when its blow resolves after both sides' blocks, so the session rolls then, and the thief stays hidden through the monsters' block before it. Under *haste*, the declaration's two swings share the one roll, made before the first, so both are back-stabs or neither is.
- With `back_stab_needs_both_skills` on, the default, the attack is a back-stab when both rolls passed. With it off, the house rule, either roll passing is enough. Otherwise the attack is an ordinary melee attack. The players learn which from `AttackRolledEvent.back_stab`. At first level, where hide in shadows is 10% and move silently 20%, an attack from hiding is a back-stab 2% of the time under the default and 28% under the house rule. At seventh level, where they're 45% and 55%, it's about 25% and about 75%.
- The Thief page says "If a hide in shadows or move silently roll fails, the referee knows that the thief has been noticed and should determine enemies’ actions appropriately." So the monsters' choice of targets reads the hide in shadows roll alone, under both settings. When the session or a built-in policy picks one member for a monster or an NPC adventurer to attack, shoot at, cast at, or breathe on, it passes over a hiding member whose roll passed while it can pick another member. A member turned to stone is never another member it can pick, so when every other member in reach is stone, the hiding member is the only one left. When that member is the only one it can pick, the monster finds them. A member whose roll failed has been noticed and can be picked like anyone else. Hiding changes only the choice of a target: a group still closes on the nearest member it can see, a hiding member included, and an area, like a red dragon's breath, covers a hiding member as it covers anyone in its ranks.

A member stays hiding from the hide until the first of these:

- The member's next declaration other than `hold` or `hide` comes up in its step of the round. A `hold` keeps the attempt, so a thief can stay hidden for several rounds, and a second `hide` replaces it with a new roll. An `attack` comes up in the missile or the melee step, so a `close` on any attack, a back-stab or an ordinary one, doesn't end the attempt. An attack with a slow weapon, a back-stab or an ordinary one, comes up when its blow resolves after both sides' blocks, so the thief stays hidden through the monsters' block before it, and the monsters pass over a thief whose hide in shadows roll passed.
- The member takes damage, which is a `DamageDealtEvent` on them with an `amount` above 0. Damage of 0 doesn't end the attempt, because the member took no damage.
- A monster or an NPC adventurer attacks the member, shoots at them, or casts a spell at them alone, when that action resolves.
- The member can't act, or is confused, at the end of a round.
- The battle ends.

A back-stab declared from hiding whose attempt ended before the attack came up still needs no place in the front rank, but it's an ordinary attack, and the session makes no move silently roll for it. A thief whose attempt has ended can hide again in a later round.

The session refuses a back-stab with the first of these that applies: `battle.declaration.back_stab_not_attack`, `battle.declaration.back_stab_no_ability`, `battle.declaration.back_stab_target_aware` when the monsters aren't surprised and the member isn't hiding, the attack's group and weapon checks, `battle.declaration.back_stab_not_melee`, and then the melee checks, judged after the round's declared moves. A hiding member's back-stab skips `battle.declaration.not_in_front_rank`. A refused round costs nothing, like any refused round. `EncounterView.can_back_stab` lists the declarers who pass `battle.declaration.back_stab_no_ability` and `battle.declaration.back_stab_target_aware`, from the same checks the session runs, and `BattleRoundPreview.can_back_stab` contains the same list for a planned round, because neither check reads where the members stand.

Locked by `test_back_stab.py`, `test_thief_hide.py`, and `test_can_back_stab.py`.

### Spell effect consumption in battle

Battle reads these spells and conditions on each combatant:

- *Haste* makes the bearer's attack declaration resolve twice, and doubles the bearer's moves in an abstract battle. The party's combined move doubles when every member who stands has the speed multiplier, which is osrlib's reading. A monster group's close and its flight double the same way, when every living monster of the group has it, and so does each side's running rate in an evasion and a chase, as [Evasion and pursuit](#evasion-and-pursuit) describes. A hasted monster's `melee` or `shoot` action rolls its whole routine twice, and a hasted NPC adventurer's `melee` or `npc_shoot` resolves twice, because the Haste page says "Subjects may make double the normal number of attacks per round". The second attack follows the rule a hasted party member's second swing follows: it goes to the same target while the session would still carry the action out at it, and otherwise to the first member in marching order whom the built-in policies would let the monster pick for that kind of action. For a `melee`, that's a member of the group's reach, or, during a formation retreat, a member the group could strike when the round began, and for a `shoot` or an `npc_shoot` it's a member of the first row toward the group. A monster's second `melee` also turns from its target when `ScriptedPolicy` would pass that member over for another in reach: a member it has just turned to stone, and, for a ghoul or a thoul, a member it has just paralysed, because the Ghoul page says "After paralysing a target, ghouls will attack others". Picking that member takes no draw, and the second attack makes the same kinds of draw, on the same streams, as the first. When nobody can take it, there's no second attack. A hasted confused monster attacks once, as a hasted confused member does, because confusion replaces its action. A breath, a cast, a drink, and the sprites' curse resolve once, because the page says "The number of spells a subject may cast per round is not doubled" and "The use of devices such as wands is also not doubled" (osrlib's reading for a breath). In 2.18.0 a hasted monster or NPC adventurer attacked once a round. Locked by `test_one_action_per_monster.py::TestHaste`.
- An invisible combatant can't be targeted. The player view shows that a group has an invisible member, in `EncounterGroupView.visible_conditions` and `condition_counts`, while a member can see the group (#594), and a refused target tells the players which member it is. In a group that the members can't see, invisibility makes no difference to the party's targeting, as [Light and sight are reported in the view only](#light-and-sight-are-reported-in-the-view-only) describes (#602). A spell or scroll declared at an invisible target gets `battle.declaration.invisible_target`, and a staff of healing's touch on an invisible creature other than its user gets `items.use.invisible_target`, a member included. Outside a battle, a scroll read with `UseItem` refuses an invisible monster or NPC adventurer of the open encounter with `magic.cast.invisible_target`, and a staff of healing refuses one with `items.use.invisible_target`. An invisible party member is still a target outside a battle, because an ally cooperates with the caster. The session ends the invisibility when the bearer attacks or turns undead.
- A caster who is invisible can name themself as a spell's target in a battle, on either side. The Combat page's rule is that the target "must be visible to the caster", and osrlib reads it as a rule about seeing someone else: a caster doesn't have to see themself to touch themself. The Invisibility page expects an invisible creature to cast: "If the subject attacks or casts a spell, the invisibility is broken". So a member's declaration, the re-check when the cast comes up, and a candidate judgement of `preview_battle_round` accept the caster's own id while the caster is invisible, and an invisible NPC cleric that's the most wounded of its group cures itself. The cast ends the caster's invisibility before the spell resolves, as every cast does. Naming another creature who is invisible is still refused with `battle.declaration.invisible_target`. Locked by `test_invisible_caster.py` and `test_npc_stale_targets.py`.
- The other side can't target an invisible combatant either. The Combat page says "the intended target (a specific monster, character, object, or area of effect) must be visible to the caster", and the Magic Missile page says "a visible target within range". NPC adventurers choose their actions at the start of the round, so a member can turn invisible before the action comes up, for example when another member casts *invisibility* on them first. An NPC's spell at an invisible target then fizzles with `battle.declaration.invisible_target`, as a party member's declared cast at an invisible target does, and the NPC loses the memorized copy. That holds for a target on either side. An NPC never declares a cast at a target who is already invisible or dead when the round starts, so it keeps that copy, and an NPC cleric's cure goes to the most wounded NPC it can see or to itself. The session skips a melee attack or a shot by an NPC adventurer or a monster at an invisible member, whatever its policy chose, and the skipped action takes no draw. The Combat page says of the declarations, "Other actions need not be declared", so the other side's shot or blow was never announced, and the session reports no event for the skipped action, as for a monster whose target stepped out of reach. The default policies already leave invisible members out of every pick, and a single-target breath picks when it resolves, from the members the monster can see. An area covers the ranks it reaches, an invisible member included, because an area isn't aimed at anyone: an NPC's area spell, a monster's area breath, and a petrifying gaze, which reaches every member of the front rank within 5'.
- *Mirror image* loses one image for each attack on the bearer, with no attack roll. The rule covers a monster's or an NPC adventurer's attack, a party member's weapon attack, a staff's charged strike, a thrown flask, and a confused combatant's blow. A staff's strike at an image still spends its charge. A flask that destroys an image deals no damage, on the throw or at the next round, and the flask is gone. A touch spell's attack in a battle, such as the reversed *cure light wounds*, is an attack on the bearer too: it destroys one image, makes no attack roll, and has no effect on the target, whether a member, an NPC adventurer, or a scroll's reader delivers it. The cast still spends the memorized copy or the scroll's spell. Every attack that destroys an image, on either side, gives the players a `MirrorImageDestroyedEvent` that names the attacker and the target, and the referee also gets the `EffectTickedEvent` of kind `mirror_image`. The page says the images "look and behave exactly as the caster" and doesn't say that anyone can count them, so the player event doesn't say how many remain. A touch's cast also gets its `magic.cast.no_effect` event. Locked by `test_mirror_image_event.py`. Outside a battle a touch makes no attack, so it touches the target without destroying an image. Locked by `test_touch_mirror_image.py`.
- Confusion replaces the bearer's declaration with the result of its 2d6 behaviour roll, on the combat stream, because it's a roll the rules require, not a choice a policy makes. Its re-saves draw on the magic stream, per its params. The SRD gives a subject of 2+1 HD or more a save each round, "acting with free will that round if they make the save", so every confused combatant on both sides makes its save at the start of the round, before any declaration is carried out and before the monsters' policies choose: the party in marching order, then each acting group's members in the group's order. A creature that makes the save acts with free will for that round: a party member carries out their whole declaration, and a monster or NPC acts by its policy. The save ends nothing, so the creature saves again the next round until the spell's duration runs out. A creature that fails, or gets no save, acts by the behaviour table, and a party member's whole declaration is void, the move included. The session still accepts any declaration from a confused member, because the declaration comes before the save. A void declaration announces nothing: a void cast posts no `SpellDeclaredEvent`, and an NPC adventurer that fails its save declares nothing.
- A combatant that the confusion takes hold of during a round, after the round's saves, makes the round's save before it acts, by the same rule on both sides, and acts with free will that round if it makes it. The SRD gives the save "each round", and the round's saves have already been made. The SRD doesn't say when a creature confused during the round saves, so the timing is osrlib's reading, for both sides. The save comes when the combatant's next chance to act comes up. For a monster or an NPC adventurer, that's the start of its group's turn. For a member, it's the start of the party's block. A member whom a fellow member's *confusion* catches in the magic step saves before their own magic in that step, or before the melee step when their attack is still to come. A member whose slow blow hasn't come up yet saves before the slow attacks at the end of the round. So a party member whom an NPC adventurer's *confusion* catches before the party's block saves, and so does a monster whom the party's *confusion* catches before its group's turn. A combatant that has already acted that round needs no save and doesn't act again: a monster whose group's turn came first, and a member whose hold, move, hide, shot, throw, or magic has already resolved. Under individual initiative the session still resolves each side as a block, so the same points apply. (On the grid, individual turns differ: see [The tactical battle: a confused combatant's turn](#the-tactical-battle-a-confused-combatants-turn).) Each combatant makes at most one confusion save a round. A monster or NPC adventurer carries out one action a round, so one that acts by the behaviour table spends that action on the roll, whatever it gives, and one that makes its save carries out one action of its policy's. Neither save gives a creature a second action or takes away the one it has. The save draws on the magic stream, so a round makes a draw it didn't make before only when confusion takes hold of a combatant of 2+1 HD or more before it acts.
- A formation move is judged over the members acting with free will that round, and the members acting by the table go with the formation, as the helpless do. A party in which nobody has free will that round has no formation move, so it can't leave the battle, and a confused party in which one member saves and retreats leaves with that member. The session makes both rolls itself each round, not as ticks of the effect, so effects still draw at the times that [The `magic` RNG stream](#the-magic-rng-stream-and-the-attach-timetick-time-split) describes.
- A confused party member whose behaviour roll gives an attack makes one ordinary melee attack with the weapon they would strike with at 5' if they declared an attack without naming one: the first wielded weapon with the `melee` quality, a true weapon before an improvised one such as a torch. A magic weapon's bonus, its on-hit effect such as the energy-drain sword's, and its identification on the first attack roll all apply. A blow that only destroys a mirror image makes no attack roll, so it identifies nothing. A member who wields no melee weapon strikes unarmed, including a member with only a bow. A member who wields a staff of striking swings it as a plain staff, and the blow never spends a charge. A blow at a monster engages it for *protection from evil* and breaks the party's wards that name it, as any melee attack does. This is osrlib's reading, the counterpart of a confused monster using its first attack routine. The SRD's Confusion page names only whom the subject attacks.
- That blow is a melee attack, so it takes the checks an ordinary melee attack takes: the member must stand within 5' of the nearest monster group and in its front rank, as a confused monster attacks the party only from its front rank. A member who rolls an attack on the caster's group and fails either check, such as a cleric in the third rank of a 10' corridor, attacks no one and shoots nothing, so the blow never spends ammunition. A confused combatant whose own state refuses an attack, because it's weakened or blind, still makes its behaviour roll and then attacks no one. That holds for a party member, a monster, and an NPC adventurer. The blow is never a back-stab and doesn't take *haste*'s second attack, because both come from a declaration and confusion replaces it.
- An attack on the subject's group goes at a fellow member picked with equal chance from the living members the confused member can see, whatever their places in the marching order. That's osrlib's reading of "Attack subject's group". A confused monster picks among the visible members of its own group in the same way. The blow on a fellow member is made at 5' with the same weapon, gets no retreat bonus, and engages no one for *protection from evil*. Like any attack, it pops a mirror image on a target under *mirror image* instead of rolling, and it ends the attacker's invisibility.
- `entangled` stops a member's declared moves and a monster's moves from its policy, while an entangled member in the front rank still fights.
- A `weakened` creature can't attack or cast. The kernel's validators refuse those actions, and the session reports the refusals. A monster or NPC adventurer that's weakened or blind makes no melee attack and no shot, whatever its policy chose, because the *light* spell's page says "A blind creature cannot attack". A monster in either state makes no breath attack either, because the SRD calls a breath an attack, as in the chimera's "Dragon head: 50% chance of breath attack". The policy still chooses first, so its draws don't change. A petrifying gaze still works, because a gaze takes no action and the SRD doesn't tie it to the gazer's ability to attack. Locked by `test_blind_and_weakened_attackers.py`.
- *Protection from evil*'s melee ban: a monster whose template has a warded category can't start a melee with a warded target of a different alignment. So the default policy's target pick skips that target, and the session skips a melee on that target that any policy chooses, while missiles and breath still land. A scroll of protection's ward bars the monsters it names in the same way. An NPC adventurer is a person, which neither protection bars. The ban breaks for a target who has engaged the barred creature in melee, and the ±1 modifiers stay, as RAW's clause says.

Locked by `test_battle.py::TestEffectConsumption`, the invisible targets by `test_invisible_targets.py` and, for the other side's actions, `test_npc_stale_targets.py`, and a confused member's blow by `test_confused_member_weapon.py`.

### A member chooses which monster a blow lands on

The SRD doesn't say which member of a group a blow lands on, so osrlib leaves the choice to the player who declares the attack. An `attack`, a thrown flask, or a shot can name one living monster of its group in `targets`:

- The named monster is the target when the member can see it and reach it. A melee blow reaches the group's front rank and, [on a hex](#how-many-enemies-can-reach-the-party-in-the-open), every enemy with a place to strike the party. A shot or a thrown flask reaches any member of the group at the group's range, because a missile isn't stopped by the front rank. An invisible monster is refused with `battle.declaration.invisible_target`, the code a spell aimed at it gets, and a melee blow at a monster beyond melee reach with `battle.declaration.unknown_target` and the reason `out_of_reach`. The player view shows that a group has an invisible member, in `visible_conditions` and `condition_counts`, and a refusal names which one, as a spell's refusal of an invisible target already does. The front rank is the roster's first living members, as many as the formation width, which the view shows.
- A declaration that names nobody strikes the group's first living, visible monster of the reachable rank, so default play is unchanged.
- The session checks the named monster again when the blow comes up. The Combat page says "Players must inform the referee if they intend to cast a spell or move when in melee. Other actions need not be declared.", so a blow isn't bound to its named monster the way a cast is bound to its target. When the monster has died, left the group, turned invisible, or, for a melee blow, moved out of reach, the blow goes to the first living, visible monster of the front rank, as a blow that names nobody does. The `AttackRolledEvent` names the monster actually struck. Only when the group has no such monster does the blow fizzle, as an unnamed blow does. A second blow under *haste* chooses the same way: the named monster while it can still take the blow, and otherwise the first monster of the front rank.
- A thief's back-stab, in the party's free round or from hiding, can name a monster within melee reach. A staff's charged strike, an NPC adventurer's or a monster's attack on the party, and a confused member's blow choose their targets as before. osrlib has no two-weapon fighting.
- `EncounterMemberView.helpless` says which monsters the players can see are helpless: asleep, paralysed, or turned to stone, the states in which a party member's melee blow hits without a roll. It's True only in a battle, for a living, visible monster in a group a member can see.

Locked by `test_attack_choice.py`.

### The area footprint

An area effect aimed at a monster group affects as many of the group as its shape covers. osrlib works that out from the shape's size, because an abstract battle measures distance, not positions on a map. The SRD leaves this to the referee, so it's a documented adaptation.

- An area holds `ceil(span / 10) × width` creatures. The span is how far the shape reaches into the group, counted as one rank of creatures for every 10', a cell's depth.
- A radius shape spans its diameter, because a circle reaches twice its radius across. Lines, cubes, and clouds span their length. A shape that has only a diameter, such as the sea dragon's cloud of poison spittle, "20’ diameter", spans that diameter. A cone spans its length minus the caster's distance to the group, because a cone starts at the caster.
- In a dungeon the width is the formation width. Choosing fewer columns doesn't narrow it. With `formation_width_limit` off, the dungeon imposes no width limit.
- On a hex, osrlib counts one creature across for every 5 feet of the area's own width, whatever the party's marching order or the `formation_width_limit` setting. Use a sphere's diameter, a cube's side, a cone's far end, or the stated width of a line or cloud. Count at least one creature across, including when only a length is given. A *fire ball* spans 40 feet and covers eight creatures abreast in four rows, up to 32. A *lightning bolt* spans 60 feet but is only 5 feet wide, so it covers one creature in each of six rows.
- For example, a *fire ball* has a 20' radius, so it spans 40'. In a 10' corridor, where the width is 2, it catches ceil(40 / 10) × 2 = 8 monsters. A cone 60' long, aimed at a group 30' away, spans 30', so in the same corridor it catches 6.
- The area takes the group's creatures in spawn order, the fixed order in which the session created them, up to its capacity.
- Under `aoe_friendly_fire`, an area aimed at a group also catches the members of the group's front rank who stand within 5' of it. They come after the monsters, in marching order, and use up whatever capacity is left. A caster who stands farther than 5' from the group isn't caught by their area.
- A breath weapon, or an NPC adventurer's area spell, aimed at the party covers rows toward the breathing or casting group from the front, by distance. On a hex, count rows as wide as the area for these attacks and for spells centred on a party member. The first row's depth is that row's distance, which is also the gap a cone crosses before it reaches the party. Each later row is at least 10' deeper than the row in front of it, as a cell is deep, and never shallower than the row's distance, so depth never goes down. The area covers the rows in order while a row's depth is less than the span past the first row, and stops at the first row it doesn't reach. So a cone covers the rows that start nearer the group than its length, and never covers a farther row past a nearer one. Before any member has moved, every row stands at the group's distance, so the area covers `ceil(span / 10)` ranks from the front.
- A breath that hits one target, like the hellhound's, picks with equal chance from the first row toward the group, at any distance, leaving out invisible members. The pick is on the monster-action stream.
- A member's area spell that names no group is centred on the party, on the one member the declaration names in `targets`, or on the caster when it names none. The SRD's areas that help the party are placed on it: *protection from evil 10' radius* "wards the caster and all allies within 10’", *bless* helps "Allies within a 20’ square area who are not yet in melee", *resist cold* protects "All creatures within range", and *invisibility 10' radius* covers "A selected creature and all creatures within 10’ of it". A usage whose range is the caster's own surroundings, such as *protection from evil 10' radius*'s "10’ around the caster", is always centred on the caster, and naming another member is refused with `battle.declaration.area_around_caster`. An abstract battle has no positions across a row, so the area reaches half its extent from the centre's row each way: a sphere's radius, or half a square's side or a line's length. The rows stand at the depths of the rule above: 10' apart, and a row that stands farther back at its own distance. So in a 10' corridor, with every member on the line, a 10' radius centred on the third row reaches the second and third rows, and one centred on the second row reaches the first three. An area aimed at a group covers `ceil(span / 10)` rows from the front, two for a 10' radius, while one centred on a member reaches that far each way from the centre's row, three rows for a 10' radius. Which creatures in its reach the area covers is the scope the spell's page gives, which the compiler records as each area usage's `area_scope`. A usage whose page says allies, *protection from evil 10' radius* and *bless*, covers the members it reaches and no monster, and *bless* leaves out a member in melee, in the front rank of a group within 5'. A usage whose page names every creature in the area, *resist cold*, *invisibility 10' radius*, *fire ball*, *lightning bolt*, *dispel magic*, and *web*, covers the members it reaches, invisible members included, and under `aoe_friendly_fire` also one row of a group that fights a member it reaches, when those monsters, 5' beyond that member, are within reach. That's the mirror of the friendly fire an area aimed at a group deals to the members fighting it. *Blight*, whose page names "enemies within a 20’ square area", covers only those monsters. So a harmful area centred on the party, such as a *fire ball*, burns the members it covers. An area aimed at a group reads the same scope (#583). A usage whose page names allies, *bless* or *protection from evil 10' radius*, has nobody to help in a monster group, so a cast or a scroll read of it at a group is refused with `battle.declaration.area_for_allies`, and a candidate judgement says so, which tells a client to offer it on the party. *Blight* aimed at a group takes the group's monsters and no member, and a usage whose page names every creature, such as *fire ball*, takes the group's monsters and, under `aoe_friendly_fire`, the members in melee with it, as before. Locked by `test_group_area_scope.py`. The spell's range is checked against the caster's distance to the centre, and a declaration that names more than one centre, or a centre that isn't a living member, is refused. In 2.16.0 every area spell took its targets from a monster group. Locked by `test_party_side_area.py`.
- The mirror holds for an NPC adventurer. An `npc_cast` of an area usage whose `target_id` names an NPC of the caster's own group, when the usage helps its targets, covers the group's living NPCs, with its range checked at 0'. The NPCs of a group stand together at one distance, so the area reaches every one of them, and *bless* leaves out the NPCs of the group's front rank while a member stands within 5' of the group. A usage whose page names allies covers only the NPCs. A usage whose page names every creature, such as *resist cold* or *invisibility 10' radius*, also covers the party's front rank toward the group under `aoe_friendly_fire` when those members stand within 5' of the group and 5' is within the area's reach, half its extent. That's the mirror of the monsters a party-centred area catches. osrlib reads a usage as helping its targets when it offers no saving throw and either its page names allies, as *bless* and *protection from evil 10' radius* do, or it gives only bonuses or invisibility, as *resist cold* and *invisibility 10' radius* do. A usage that deals damage, puts a condition such as *web*'s on its targets, or ends spells, as *dispel magic* does, still covers the party's ranks toward the group, and so does an action that names no target or names a member. When the NPC at the centre has died or turned invisible by the time the cast comes up, the cast fizzles, and the NPC loses the memorized copy. [`NpcPartyPolicy`][osrlib.crawl.battle.NpcPartyPolicy] casts only spells that deal damage or heal, so this changes only what a policy of your own can do. In 2.19.0 every NPC area spell covered the party's ranks ([#538](https://github.com/mmacy/osrlib-python/issues/538)). Locked by `test_npc_area_on_own_group.py`.

Locked by `test_battle.py::TestAreaFootprint`, and the rows by distance by `test_monster_reach.py::TestAreasAndGazes` and `TestReviewRegressions`.

A spell in an HD-budget mode can also aim at a group. A `cast` in an `hd_budget` mode with a `target_group_id` and no `targets` takes its candidates from that group, and the targeting mode spends the budget on them weakest first. The player view shows group ids but no monster ids, so a front end built on the player view casts *sleep* in battle this way.

Which members of the group are candidates depends on whether the spell has an area:

- The SRD's *sleep* page gives the spell a range and a Hit Dice budget but no area. So a group-aimed *sleep* takes every living member of the group, in spawn order. That's the same cast as naming each of those members in `targets`. The page says it "Causes creatures (except undead) to fall into a magical slumber", and a creature already in that slumber can't fall into it, so a *sleep* leaves out every creature already asleep, and its Hit Dice go to the ones awake. Other spells that grant a condition, such as *hold person* and *web*, still take a creature that already has it, because their pages don't say whether a second cast lands. Locked by `test_sleep_on_sleepers.py`.
- *Death spell*'s page gives it "a 60' cube area". A group-aimed *death spell*, like any `hd_budget` mode with an area, takes the candidates its area would take under the footprint rule above: the group's living members in spawn order, up to the area's capacity, then the engaged front rank under `aoe_friendly_fire`.

When a declaration sets both `target_group_id` and `targets`, the session uses the named `targets`, with no footprint, so a recorded command log replays as it did. The session refuses a declaration that sets neither with `magic.cast.target_count`. Locked by `test_battle_player_view.py::TestAnHdBudgetSpellAimedAtAGroup` and `test_drain_and_area.py::TestAnHdBudgetSpellWithAnAreaAimedAtAGroup`.

### A monster group closes on the nearest member it can see, and strikes only what it reaches

The Combat page gives monsters the same movement and melee rules as characters, and the Encounters page leaves their tactics to the referee: "The referee determines monsters' reaction to the party." osrlib reads them this way:

- A group's `close` action, a `MonsterAction` with `kind="close"`, moves it up to one encounter rate toward the nearest living member it can see. The group normally stops 5 feet away. Before a fight on a hex moves to the grid, a group willing to fight [stops 120 feet away](guides/tactical-combat.md#close-to-120-feet). A group already at its stop or closer doesn't move, and the session reports no event for it.
- A member who is invisible doesn't stop a group, because the group can't see them. So a group can pass an invisible thief and close on the members behind. A member turned to stone does stop a group, so a statue in a corridor still stops it.
- A thief who is hiding does stop a group, because hiding changes only which member the monsters pick to attack (see [A back-stab needs surprised monsters or a hiding thief](#a-back-stab-needs-surprised-monsters-or-a-hiding-thief)).
- When the group can see no member, it moves toward the party line and stops the same distance from it.
- When the group's stopping point would be behind the party line, the line moves back first (see [Distance in an abstract battle and each member's advance](#distance-in-an-abstract-battle-and-each-members-advance)). So a group reaches the member it closes on in as many rounds as its rate needs.
- A monster's melee attack resolves only on a member who stands in the group's front rank within 5' of it when the attack comes up, and the session skips a melee on anyone else. A formation retreat is the exception (see [A member who withdraws alone](#a-member-who-withdraws-alone)).
- In a dungeon, only the group's first living monsters, as many as the formation width allows, make melee attacks (see [A monster group fights in a front rank as wide as the formation](#a-monster-group-fights-in-a-front-rank-as-wide-as-the-formation)).

The Combat page's "Movement and attacking may be combined in the same round" doesn't limit the rule to one side, so osrlib applies it to monsters as it does to party members. When a group's move will bring a member within reach, the default policies follow each monster's `close` action with a `melee` action in the same round, aimed at a member of the front rank the move will produce. A policy that your game supplies can do the same, or close and attack in separate rounds.

Locked by `test_monster_reach.py`, and the statue by `test_monster_tactics.py::TestStatues`.

### A monster group fights in a front rank as wide as the formation

In a dungeon, [formation width](#formation_width_limit-default-on) limits how many party members can fight a group hand to hand (see [Declarations and ranks](#declarations-and-ranks)). The same width applies to the monsters ([#214](https://github.com/mmacy/osrlib-python/issues/214)). [On a hex](#how-many-enemies-can-reach-the-party-in-the-open), only enemies able to attack take up places, and groups share those places only when striking the party. The following front-rank rules describe dungeon battles.

- A group's front rank is its first living monsters in the group's order, as many as the formation width allows. That's two in a 10' corridor. Only the monsters in the front rank make melee attacks on the party. Six skeletons there strike with two, and a thief who runs ahead of the party alone takes two skeletons' attacks, not six.
- The monsters that can strike are the ones the party can strike. A party member's melee attack on the group reaches only its front rank, and hits the first living monster there that the member can see.
- A monster keeps its place in the front rank while it lives, whatever it does that round: it holds, breathes, or lies asleep or paralysed. A paralysed party member keeps their place in the party's front rank in the same way, and the member behind can't fight past them. When a front monster dies, it leaves the front rank, and the next living monster in the group's order steps up.
- In a dungeon the width depends on the space around the party. A party that chose fewer columns stands narrower, and the monsters' front rank stays as wide (see [The party chooses how many stand abreast](#the-party-chooses-how-many-stand-abreast)). The front rank is for each group, as the party's ranks are judged toward each group, so two groups in a corridor strike with two monsters each.
- Only melee needs a place in the front rank. Any monster of the group can use a breath weapon or a petrifying gaze, and any NPC adventurer can shoot, cast, or drink a potion, as the party's back ranks shoot and cast past their front rank. A breath that hits one target still picks from the first row toward the group, and a gaze still reaches only the party's front rank within 5'.
- Any monster of the group can shoot with an attack routine that has a range, such as a giant's boulder, as any NPC adventurer can shoot (see [Monsters and NPC archers shoot at the first row](#monsters-and-npc-archers-shoot-at-the-first-row)).
- NPC adventurers are a group of the other side like any other. Their first living members, as many as the width, fight hand to hand, and the rest can shoot, cast, and heal from behind.
- A confused monster in the front rank can attack the party. A confused monster behind it that rolls an attack on the party can't reach the party, so it attacks no one. An attack on another monster of the group needs no place in the front rank.
- The session applies the front rank after the group's policy has chosen, so a policy that your game supplies can't change who stands in front, whatever order it returns its actions in. The session skips a `melee` by any monster behind the front rank, and that monster makes no draw for it.
- With `formation_width_limit` off, every living monster of a group is in its front rank, and every one can attack.

Two rules apply to every action a policy chooses, not only to melee:

- A monster or NPC adventurer that can't act when its action comes up doesn't act, whatever its policy chose. NPC adventurers choose their actions at the start of the round, so an NPC whom the party puts to sleep before the NPCs act makes no attack, shot, cast, or drink that round. A confused member who can't act makes no behaviour roll, as a confused party member makes none.
- A scroll of protection's ward and *protection from evil* bar a monster from melee whatever its policy chose (see [Spell effect consumption in battle](#spell-effect-consumption-in-battle)).

In a dungeon with the cap on, the player view shows how many monsters of a group can strike at most, the smaller of `EncounterGroupView.count` and `EncounterView.formation_width`. The group's first `"alive"` entries in `EncounterGroupView.members`, as many as the width allows, are its front rank. The roster doesn't report individual conditions, and `condition_counts` counts conditions across the whole group, so a front end can't tell whether a sleeping monster is one of those in front.

Locked by `test_monster_frontage.py`.

### Monsters and NPC archers shoot at the first row

A reader of the SRD will expect a monster's missile, or an NPC archer's, to reach the members at the back of the party. In osrlib it doesn't. The members in front screen the members behind them from arrows as well as from blades.

- A monster's attack routine is a ranged routine when every attack in it has a [`range_feet`][osrlib.core.monsters.MonsterAttack.range_feet]. The built-in catalog gives one to the attacks whose stat block gives a range ([#492](https://github.com/mmacy/osrlib-python/issues/492)): the cloud, fire, and frost giants' boulders ("Boulder throwing: Up to 200’"), the stone giant's ("Up to 300’"), the cyclops's rock ("Rock throwing: Up to 200’"), the manticore's tail spikes ("180’ range"), the spitting cobra's spit ("Range: 6’"), and the cave locust's spit ("10’ range"). The white ape's entry prints "1 × thrown rock (1d6)" and gives no range, so its rock has none and the default policy never throws it.
- The Combat page says missile attacks "Are possible when opponents are more than 5’ from one another" and gives a missile weapon three bands: "Short range: +1 ... Long range: -1 ... Beyond long range: Attack not possible." A monster's entry gives one limit and no bands. osrlib reads that as an attack possible up to the limit with no range bonus or penalty. That's osrlib's reading.
- Under the default policy, while every member the group can see is farther than 5' from it, a monster with a ranged routine shoots from where the group stands instead of closing, unless closing serves it better. The SRD doesn't say when such a monster throws and when it closes, so osrlib reads it this way: the monster shoots when its group's close can't bring a member within its reach this round, or when the ranged routine's average damage is at least that of its best primary or alternative routine. Otherwise it closes and swings in the same round, as it did in 2.17.0. So a cloud, fire, or frost giant within one move closes and swings its weapon (6d6, 5d6, or 4d6 against a 3d6 boulder), and the cyclops does the same with its club (3d10 against a 3d6 rock). The stone giant's weapon and boulder both deal 3d6, so it throws at any distance up to 300'. The manticore's six 1d6 spikes average 21 against 10 for its claws and bite, so it throws them until they run out. The cave locust's spit deals no damage, so the locust closes and bites. The comparison draws nothing. A monster that shoots draws its target from the monster-action stream, and a second time for its routine only when more than one ranged routine reaches that member, which no built-in monster has. A monster that closes draws what it drew in 2.17.0. The shooter picks its target with equal chance from the first row of the party's ranks toward its group, leaving out invisible members and members beyond the routine's range, as an NPC archer does. Any monster of the group can shoot, not only its front rank. When no member of that row is within range, or the monster is weakened or blind, the monster closes instead. Once a member is within 5', the monster fights in melee with its primary or alternative routines, so a giant swings its weapon and doesn't throw. The draws come from the monster-action stream.
- A ranged attack is a missile past 5', so it doesn't hit a helpless target automatically, because the Other Combat Issues page says "Helpless opponents ... can be automatically hit in melee". Within 5' it's a blow in melee, as a thrown dagger is, because missile attacks "Are possible when opponents are more than 5’ from one another". So the spitting cobra's spit at 5' hits a sleeping member automatically, as it did in 2.17.0. The manticore's spikes are small missiles, which *protection from normal missiles* stops. Its page says "no protection is granted against hurled boulders", so a boulder isn't one, and osrlib doesn't count a spit as one either.
- The cyclops's page says "Attack penalty: -2 penalty on all hit rolls, due to limited depth perception." Battle adds -2 to every attack roll the cyclops makes, with its club and with a thrown rock, from its `attack_penalty` ability's `attack_bonus` ([#575](https://github.com/mmacy/osrlib-python/issues/575)). A save contains the template a monster was spawned from, so a cyclops in a save from 2.17.0 or earlier keeps its manual ability and rolls with no penalty, as it did then.
- The manticore's page says "24 in total; 2 regrow each day". Each spike it throws spends one of the 24, and a manticore with none left doesn't shoot. Two spent spikes regrow each time the session's clock starts a new day, the moment at which the party eats a day's rations.
- The cave locust's page says its spit is "Used defensively" and "Target treated as AC 9 [10]". The default policy doesn't model when a locust is on the defensive. Its spit deals no damage, so under the rule above a locust closes and bites, and only a policy of your own makes it spit. The spit is rolled against AC 9 whatever the target wears, through [`MonsterAttack.target_ac`][osrlib.core.monsters.MonsterAttack.target_ac] ([#574](https://github.com/mmacy/osrlib-python/issues/574)). That armour class takes the place of the target's armour, shield, *shield* spell, and any other armour class bonus, because the page sets the armour class the target is treated as. What changes the roll itself, such as cover or the +2 against a retreating target, still applies, because the page says nothing of the roll. That's osrlib's reading. The referee rules on the stench from the [`HitEffectDueEvent`][osrlib.crawl.events.HitEffectDueEvent] that follows a hit.
- The session skips a monster's `shoot` that a policy of your own chooses when the target is invisible, dead, within 5' of the group, or beyond the routine's range, when the monster is weakened or blind, or when it has no missile left, and the skipped action draws nothing, as an NPC's skipped `npc_shoot` does.
- An NPC adventurer with a missile weapon shoots while every member it can see is farther than 5' from its group. It picks its target with equal chance from the first row of the party's ranks toward its group, leaving out invisible members and members beyond the long range of every missile weapon it wields. The shot's range band is that member's distance to the group. When no member of that row is within long range, the NPC closes instead, because `validate_attack` refuses a party member's shot past long range with `combat.attack.out_of_range`. A missile weapon that fires ammunition counts only while the NPC carries a unit it fires, so an NPC with nothing to fire closes too. The session also skips an `npc_shoot` that a policy of your own aims past long range.
- An NPC adventurer's spell with one target picks its target from the same first row, leaving out members beyond the spell's range. *Magic missile* takes one target per missile, and the Magic Missile page says "Multiple missiles may be directed at a single target", so an NPC aims every missile at the member it picked. That's osrlib's reading: each action a policy chooses has one target, as a monster's whole attack routine strikes the one member its policy picked.

The SRD has no rule for firing past the members in front, so osrlib reads the first row as the line of sight. That's osrlib's reading. Locked by `test_monster_missile_attacks.py`, `test_monster_reach.py::TestWhoTheGroupReaches`, `test_monster_tactics.py::TestTheSpittingCobrasSpit`, `test_npc_shot_range.py`, and `test_npc_spell_picks.py`.

### The default action policy and morale

The default policy, `ScriptedPolicy`, follows a monster's scripted pattern, a fixed way of fighting that its data records, when it has one. Otherwise the group closes, which means it moves toward the party, and attacks. It draws only from the monster-action stream.

Scripted patterns and movement:

- A breath weapon with `uses_per_day` opens with breath, then breath or melee with equal chance while daily uses remain, as the dragons do in RAW.
- For a breath weapon that works on a chance in six each round (`per_round_chance_in_six`), like the hellhound's, the policy rolls the chance each round.
- A breath with a range reaches only that far. The SRD's sea dragon has "Poison spittle, 100' range, 20' diameter", so it spits only while the nearest member its group can see is 100' away or nearer, and the session skips a breath that a policy of your own chooses past the range. It's the only built-in breath with a `range_feet`. Every other breath reaches as far as its length.
- The policy uses a breath only when it would reach someone. A breath that hits one target picks from the members the group can see in the first row toward it, so while every member of that row is invisible, the monster takes its next action and the policy rolls no chance for the breath. An area breath always has a size, because a template whose area breath has none is refused when it's built, so it always covers the first row it reaches. Locked by `test_breath_coverage.py`.
- Otherwise, a group closes while every member it can see is farther than 5' from it, and melees once one is within reach. When its move will bring a member within reach, it closes and melees in the same round (see [A monster group closes on the nearest member it can see](#a-monster-group-closes-on-the-nearest-member-it-can-see-and-strikes-only-what-it-reaches)).
- A monster with a ranged attack routine, such as a giant's boulder, shoots from where its group stands while every member it can see is farther than 5' away and one in the first row is within its range, unless its close reaches a member this round and its melee deals more on average (see [Monsters and NPC archers shoot at the first row](#monsters-and-npc-archers-shoot-at-the-first-row)). The spitting cobra's spit reaches 6', so the cobra closes and spits from 5', which is osrlib's reading.
- Groups never cast, because casting tags are `manual` data.
- Each monster or NPC adventurer carries out one action a round, whatever its policy returns. The first of its actions other than a `close` that the session carries out spends its action, and the session skips every later one by it except a `close`, drawing nothing. A `hold` spends the action too, and an action the session skips spends nothing. One action rolls every attack of the routine it names, so an owl bear's `melee` rolls its claw, claw, and bite. The SRD's monster pages give a monster's attacks by the round, "The attacks that the monster can use each round", and an alternative routine is used in place of another, "Alternative attack routines: Are noted with “or” or square brackets", so osrlib reads a monster as making one routine a round. In 2.18.0 the session resolved every action a policy returned, so a policy that gave an ogre three `melee` actions made it attack three times. Locked by `test_one_action_per_monster.py`.

Attack routines (see [Compiled monster data conventions](#compiled-monster-data-conventions) for the `use` labels):

- A monster that melees picks its target, then one of its attack routines. It picks with equal chance among the routines whose `use` is `primary` or `alternative`: the thoul claws or swings a weapon, the mule kicks or bites, and the spitting cobra spits or bites. A monster with one such routine draws nothing for the pick.
- For a melee, the policy never picks a `situational` routine. The SRD ties such a routine to a situation osrlib doesn't model: a charge or a trample chance, water, a ship, a form, or a loadout. So the default policy never rolls the 3-in-4 trample chance of the elephant and its kin, or the cave locust's 50% jump. A situational routine with a range, such as a giant's boulder, is one the policy uses only to shoot, beyond 5'.
- A policy that your game supplies can name a situational routine in `MonsterAction.routine` when the game decides the situation applies. Battle then rolls that routine's attacks as melee attacks. A ranged routine named in a `melee` is rolled at 5' as melee attacks, and one named in a `shoot` is rolled as missile attacks at the target's distance, which has to be more than 5'.
- A `special` routine is a breath, a gaze, or a spell. Battle rolls no attack for one, even when a policy names it. It also never rolls an attack entry named `gaze` or `breath` as an attack, because a breath and a gaze resolve another way.
- A confused monster that attacks uses its first routine, which is osrlib's reading.

Morale:

- At the start of the monsters' turn each round, battle checks each group's morale when a trigger applies, and records the checks for the rest of the battle. The triggers are the side's first death and half the side incapacitated. The SRD gives both by side: "First death on side: The first time one of their number is killed in battle." and "Side half incapacitated: When half the monsters are incapacitated (slain, paralysed, etc)."
- The monsters' side is every group in the encounter, which is the side that initiative rolls for. A band of several groups, such as a hobgoblin leading goblins, is one side, so the hobgoblin's death makes the goblins check. When a trigger holds for the side, each group checks once for it, with its own morale score and modifier, and each group keeps its own count toward "Two successes: If a monster makes two successful morale checks in an encounter, it will fight until killed". The count lasts for the whole encounter, in `EncounterGroup.morale_checks_held`, so a group that held two checks in one battle makes no check in a later battle of the same encounter, and a group that splits off keeps its group's count. A group of NPC adventurers is on the same side as the monsters it fights beside, as it is for initiative, and it checks at its own score of 9.
- Half the side counts every member of every group in the encounter, dead ones included: a group that has fled, a group that split off afraid or turned, a group of NPC adventurers, and a group that a spawn added to the battle. A member of a fled group counts as not incapacitated, because it ran rather than fell (osrlib's reading). A group that a spawn adds to a running battle doesn't check for a trigger that already held on the side before it came, because "the first time one of their number is killed" happened without it. It checks for a trigger that first holds after it joins.
- A monster's alternate morale score applies when the battle's state or the keyed encounter meets its condition. Fear of fire applies in a round when fire or acid damaged one of the group's creatures, as the troll's entry says: "Fear of fire: Morale 8 when attacked with fire or acid." That counts a blow, a thrown flask, and an area of a cast, a scroll read, or a device, such as a *fire ball* or a wand of fire balls. The driver ant's `in melee` applies once one of the group's monsters has made a melee attack in this battle, once a party member has made a melee attack on one of them, or while the group stands within 5' of a living member, because its entry says "Attack relentlessly, once they are engaged in melee (morale 12)." (osrlib's reading of "engaged"). The wolf's `in larger packs` applies while the pack is large enough, because its entry says "Strength in numbers: Packs of 4 or more wolves have morale 8. If the pack is reduced to less than 50% of its original size, this morale bonus is lost." The pack is every member of the monsters' side with the wolf's template, in every group, and its original size counts the dead. The alternate holds while the pack started with 4 or more and the members that are neither dead nor in a fled group are at least half that start, so a pack of 4 keeps morale 8 with 2 standing and loses it with 1 (osrlib's reading of "the pack"). The leader alternates, the orc's, dwarf's, and elf's `with leader`, the goblin's and hobgoblin's `with king`, the kobold's `with chieftain`, and the gnome's `in sight of leader or chieftain`, apply to a keyed group whose line names a `leader_line`, while a monster of the leader's line is alive in a group that hasn't fled and doesn't run. A group runs when it has failed morale or when its living members are all turned or afraid, and a turned or afraid monster breaks away from its group into such a group, as a bullet below describes, so a leader that flees, is afraid, or is turned no longer leads. The pages describe the leader ("Groups are led by an orc with 8 hit points", "A 3HD (15hp) king and 2d6 2HD (2d6hp) bodyguards live in the goblin lair"), and osrlib models only the link: the leader is whatever monster the author keyed. A leader who is asleep or paralysed still leads, because the condition names the leader's presence (osrlib's reading). That holds when the leader's own group fails morale and runs without it, because a group that runs leaves its helpless members behind in a group of their own that doesn't run. osrlib reads the gnome's "in sight of" as the leader's presence too, because an abstract battle has no line of sight between monsters. The rocs' `in lair` applies to a keyed encounter's own monsters when the encounter sets `in_lair`. osrlib keeps it apart from `hoard`, because the Treasure Types page says hoards are "usually hidden in the monsters’ lair", which makes a lair without a hoard possible, and a room's treasure isn't always a lair's. A group that a spawn added, or a wandering group, has no line and no lair, so it checks at its template's `morale` unless the referee rules otherwise. One of these facts decides every alternate condition in the built-in data. A referee's `SetGroupMorale` sets a group's score outright, over the template's and every alternate, until the referee clears it or the encounter ends. It doesn't undo a check already made, so a group that has held two checks still fights on, and a group that splits off keeps the ruling. Locked by `test_group_morale.py`. A spell's morale modifier applies under [the cumulative-effects rule](#the-cumulative-effects-rule-largest-bonus-plus-largest-penalty-per-statistic).
- A group with a morale score of 2 routs when battle starts, or as it joins a battle already running. A referee's ruling of 2 in a battle routs the group at once, unless the group has held two checks in the encounter, because "If a monster makes two successful morale checks in an encounter, it will fight until killed".
- A group that fails a check is exposed that round as a retreating combatant is (see [A member who withdraws alone](#a-member-who-withdraws-alone)), then flees at full speed. In abstract combat the group escapes once it stands more than 120 feet from every living member in a dungeon, or more than 360 feet on a hex. At the switch, a fleeing group more than 120 feet away escapes if it can move, leaving helpless monsters behind. On the grid a monster that can't move can't escape. The group escapes when its last living monster crosses an exit. In abstract combat the session measures from the members, so a member who closed on the group keeps it in the battle longer. Moving the party line never pushes a group out. A group whose living members are all turned or afraid counts as gone, for ending the battle, by the same measure. When the battle ends with such a group past that limit, it leaves the battle as a group that got away, marked fled with its members routed, even when its own move never took it past.
- Turned undead attack no one, as the cleric page says: "Flee from the cleric's presence if possible, and will not harm the cleric". A group whose living members are all turned or afraid retreats as a whole, and it's exposed as a group that fails morale is: every attack on it gets the retreat's +2 and ignores the shield. When the encounter ends while such a group is still present, each of its living members ends routed and counts for the experience award, as a member of a group that failed morale does, and the group keeps its shared treasure. That holds however the encounter ends: the referee's [`EndEncounter`][osrlib.crawl.commands.EndEncounter], an evasion, or an escape from a pursuit. The SRD's Awarding XP page counts a frightened monster as defeated: "XP is awarded for monsters defeated (i.e. slain, outsmarted, captured, scared away, etc.)".
- When a turning or a fear effect catches only some of a group, the turned and afraid members break away as one new group, with the group's label, and the rest fight on as the original group (osrlib's reading). The SRD's Wand of Fear page says creatures in the cone "will flee from the wielder of the wand at maximum speed for 30 rounds", and the reversed *remove fear* "Causes a target within 120’ to flee for the duration", so an afraid monster runs even when its fellows stand. The new group's living members are all turned or afraid, so it retreats as a whole, as the bullet above describes: it attacks no one, moves away each round of a battle, gets away as an encounter round closes outside a battle, doesn't pursue a fleeing party, and ends the encounter routed. A member who also can't move, such as one that is paralysed, breaks away too and lies where it is. NPC adventurers break away from their party the same way. The split happens as soon as the effect lands: after each turning, device use, scroll, and cast in the party's magic phase, so a monster frightened in the party's half of a round doesn't act with its old group in the monsters' half, and, outside a battle, as soon as the `UseItem` that frightened it resolves, before the encounter round or pursuit round it takes. It also happens when a battle starts and at the start of each monsters' turn. Splitting a group draws nothing. After a split, both groups stay on the monsters' side, so the side's first death and half the side incapacitated still count every member of both. The new group keeps the morale record of the group it left: it doesn't check again for a trigger that group has already checked for, and the checks the group held still count toward its two successes. `EndEncounter` and every other way an encounter ends split such a group before the outcomes are decided, so the afraid members are routed even in a session restored from an older save. When the turning or the fear on a member of the new group ends, the member stays in the new group, and the group fights as a group of its own once a living member is neither turned nor afraid. During a chase, it pursues again only within 120' of the party, as the evasion rules above describe.

A fled group stays in the player view's `groups`, in order, with `fled` set. The session refuses every declaration aimed at it with `battle.declaration.unknown_group`: an attack, a `close` move, a thrown item, a device, or a spell. The party can still declare against a group that's running but still within that limit of a member, because the party can chase the group or shoot at it. The player view marks that group with `fleeing`, and with `fled` too once it has got away. A cast aimed at a group that flees earlier in the same round fizzles at the magic phase's re-check (see [The battle round](#the-battle-round)).

Chasing routed monsters is left to the game. osrlib would treat it as the evasion procedure with the party as the pursuer, and that isn't built yet.

No group in the compiled data has a morale score of 2, so tests force both the battle-start branch and the join branch. Locked by `test_battle.py::TestDefaultPolicy` and `TestMoraleAndEnds`, for the routine pick by `test_attack_routines.py`, for a group that joins by `test_spawn_into_encounter.py::TestAGroupThatWillNotFight`, for a fled group by `test_battle_player_view.py::TestAFledGroup`, for a group that a turning or a fear effect catches in part by `test_turned_undead_flee.py` and `test_afraid_members_break_away.py`, and for the retreat's +2 on a group whose living monsters are all turned or afraid by `test_retreating_defender.py::TestAGroupThatRunsIsARetreatingDefender`, for the side's shared triggers by `test_monster_side.py::TestTheSideSharesItsMoraleTriggers`, for the driver ant's alternate by `test_monster_side.py::TestTheDriverAntsInMelee`, and for the wolf's by `test_monster_side.py::TestAWolfPack`.

### Monsters pass over statues, and ghouls and thouls turn from the members they paralyse

A monster that melees picks a target with equal chance among the members of the party's front rank it can reach. Two rules narrow that choice, and the policy applies them in this order:

1. A member turned to stone is a statue and out of the fight. While a target that isn't stone is in reach, no monster picks a statue. The SRD doesn't say this, so it's osrlib's judgement.
2. A ghoul or a thoul also passes over a paralysed member, while a target that is neither paralysed nor stone is in reach. When no one else is in reach, it attacks the paralysed member. The ghoul's entry says "After paralysing a target, ghouls will attack others", and the thoul's entry says the same of thouls.

So a ghoul whose reach holds only a paralysed member and a statue attacks the paralysed member, because rule 1 removes the statue first.

The second rule comes from data, not from the monster's id. The ghoul's and the thoul's `paralysis` abilities have the param `attacks_others`, and the policy passes over paralysed members for any monster whose `paralysis` ability has it. The carcass crawler's and the gelatinous cube's entries have no such clause, so they keep attacking the members they paralyse.

NPC adventurers use the built-in [`NpcPartyPolicy`][osrlib.crawl.battle.NpcPartyPolicy]. They pass over statues the same way. They still attack a paralysed member, because the second rule comes from the ghoul's and the thoul's monster entries, and an NPC adventurer isn't a ghoul. This is osrlib's reading.

When every member in reach is stone, the monster attacks a statue. That happens when the front rank is all stone and members behind it still stand:

- A statue keeps its place in the ranks, because it still counts among the party's living members. So the front rank can be all statues.
- The battle goes on, because the session ends the game only when nobody is left standing (see [A party turned wholly to stone has fallen](#a-party-turned-wholly-to-stone-has-fallen)).
- The monster can't reach past the statues to the ranks behind, because melee reaches only the front rank, in both directions.
- Holding would leave the monsters idle in front of the statues and stall the battle, so the monster attacks a statue and the fight goes on. A dead member leaves the ranks at once, so a front rank is never made of the dead.

A monster picks one target a round, and the session applies the same two rules between the attacks of its routine. When an attack leaves its target one the rules pass over, the routine's remaining attacks go to the first other member in marching order whom the rules let the monster pick, with no draw for the pick. A ghoul has two claws and a bite, so when its first claw paralyses its target, the second claw and the bite go to another member in reach. When no other member is in reach, they stay on the paralysed one. The routine's later attacks turn only from a target that an attack of that routine has just left passed over. A target that a policy of your own names although the rules would already pass it over keeps the routine's attacks, because no attack of the routine changed it. No petrifier in the compiled data rolls another attack after a petrifying one in the same routine (the basilisk's gaze is resolved once a round, apart from its bite), but a routine that did would turn from the statue the same way. A monster's second routine under *haste* chooses its target again at its start, as it did before: it goes to the named target unless the rules would pass that target over at that moment, however the target got that way (see [Spell effect consumption in battle](#spell-effect-consumption-in-battle)). So a hasted ghoul that a policy of your own aims at a member who is already paralysed makes its first routine on that member and its second on another member in reach. When none of the members in reach is paralysed or stone, or when all of them are stone, these rules leave the choice as it is, so the monster's draw doesn't change. Locked by `test_monster_tactics.py`.

### Battle applies six kinds of monster attack effect and the petrifying gaze, and leaves the rest to the referee

When a monster's attack hits in battle, the session applies each effect the attack lists, if both of these are true:

- The effect is `paralysis`, `poison`, `disease`, `energy_drain`, `petrification`, or `blindness`.
- The monster's ability for that effect isn't `manual`, which would leave it to the referee.

The effects apply once for each hit, so a target hit by two paralysing claws saves twice. A dead or petrified target takes none of these effects.

B/X has five saving throw categories:

- Death, which covers poison.
- Wands.
- Paralysis, which covers petrification.
- Breath.
- Spells.

The saves work like this:

- The target saves versus paralysis against paralysis and petrification.
- The target saves versus death, with the ability's modifier, against poison. A failed save against poison kills at once, or when the poison's onset runs out.
- Mummy rot and energy drain allow no save.
- An elf, whose class has `ghoul_paralysis_immunity`, rolls no save against the ghoul's or the thoul's paralysis, and isn't paralysed. osrlib has no model of size, so the same paralysis also affects a creature larger than an ogre, which the SRD exempts.

Blindness comes from the spitting cobra, whose entry says "Blinding spit: Range: 6'. A hit causes permanent blindness (save vs poison)." A spit hit makes the target save versus death, the category for poison, or be blinded for good. The blindness is permanent and can't be dispelled, and no spell that osrlib runs ends it, so a cure is the referee's call. The SRD's combat rules say "A blind character is unable to attack", so the session refuses an attack from a blind member with `combat.attack.attacker_blind`.

The basilisk and the medusa have a petrifying gaze. The session runs it through `resolve_gaze`, once a round while a member stands within 5' of the gazer's group, before the group acts. The gaze reaches the members of the group's front rank who stand within 5' of it, and takes no attack roll. The session never rolls the basilisk's `gaze` attack entry as an attack. A gaze works through sight, so it never reaches a blind member, including the surprise gaze described below. That's osrlib's reading.

The SRD's basilisk says "Unless averting eyes or using a mirror, characters in melee are affected each round". So a member's `BattleDeclaration` can set `gaze_defense` to `avert_eyes` or `mirror` for one round, alongside any action:

- **`avert_eyes`** - the member has the `averted_eyes` condition from the moment the round is accepted until it ends, and `resolve_gaze` spares them. The basilisk's and the medusa's entries give the cost: "-4 penalty to-hit; the basilisk gains a +2 bonus to attack". The −4 applies to every attack roll the member makes that round, whatever it's aimed at, because the SRD gives it without naming a target. The +2 applies only to a gazer's attacks on the member, because the SRD names the gazer for it.
- **`mirror`** - the gaze spares the member too, and every attack roll they make that round takes the −1 that the basilisk's entry gives for "Fighting by looking in a mirror". No monster gains a bonus against them. The SRD's equipment list has the mirror, "Useful for looking around corners or for reflecting a gaze attack", so the member has to carry one. The session refuses a `mirror` defense from a member who doesn't carry a mirror with `battle.declaration.no_mirror`.

Neither defense draws anything or emits a separate event, so a round with no defense draws the same dice it would if gaze defenses didn't exist. A back-rank member is out of the gaze's reach and needs no defense. A member who can't act, and so doesn't declare, is already spared by `resolve_gaze`.

The basilisk's entry also says "Characters surprised by a basilisk meet its gaze". The SRD gives no range for the gaze and doesn't say what a group does. The limits on distance, stance, rank and number of saves are osrlib's rulings.

- The session settles the monsters' stance before the gaze, so the reaction roll, when there is one, and the opening stance come before any saves. Friendly basilisks never turn a surprised party to stone as the encounter opens.
- Beyond 30 feet nobody meets the surprise gaze. The limit is the same in a dungeon and outdoors because the SRD's rule on yards doesn't name a gaze.
- Within 30 feet, at any other stance, each member of the front rank who can meet the gaze saves once for the whole group, however many basilisks there are. The back ranks are safe. A party that fits in the front rank can still lose everyone.
- It also comes when the basilisk is surprised too, because the clause is about the characters and a gaze takes no action.
- The party declares nothing before the encounter opens, so no gaze defense can spare a member from it.
- A battle that opens from that encounter brings no second surprise gaze. If the battle opens at once with the monsters' free round, the basilisk doesn't gaze again in that round, so a member at 5' meets its gaze once that round. A battle that opens later gazes at the front rank in each round the basilisk is in melee, as any battle does.
- A basilisk that joins an encounter already open, like one a referee spawns into it, surprised no one. So it doesn't gaze at the party as it joins, even when the party was surprised as the encounter opened.

The medusa's entry has no surprise clause. A medusa that surprises the party gazes in its free round only if it's already at 5', and then only at the front rank. That's osrlib's reading.

The SRD says a basilisk or a medusa that sees its reflection saves or turns to stone, and osrlib leaves that to the referee. The basilisk's entry gives it a 2-in-6 chance and the medusa's gives no chance at all, so both monsters' `mirrors` abilities are `manual`. The session applies the basilisk's `surprise` ability and both monsters' `averting_eyes` abilities, so those aren't `manual`. The medusa's disguise is also left to the referee. Locked by `test_avert_eyes.py`, and the surprise gaze outside a battle by `test_monster_tactics.py`.

An effect in a later attack routine applies when battle resolves that routine. The spitting cobra's poison bite is an alternative routine, so under the default policy the cobra bites in about half the rounds it fights and spits in the rest. The vampire's charming gaze is a special routine, which battle never rolls, so the referee applies it.

The session applies only the six kinds above and the petrifying gaze. The referee applies the attack effects and gazes below from the monster's description. When a hit has one of these attack effects, the session emits a referee-visibility [`HitEffectDueEvent`][osrlib.crawl.events.HitEffectDueEvent] at `battle.hit_effect.due` right after the hit, once for each effect and each hit. The event names the monster, the target, the attack, and the effect's tag, so you know that a ruling is due and on whom. It draws nothing and changes nothing. The players don't see it, because a tag such as `charm` would tell them what the hit does before the referee rules. No event comes for a hull damage effect, such as the giant squid's `1d10_hull_damage`, when the hit lands on a creature, because only a vessel has a hull. No event comes for a gaze the session doesn't apply, or for a `special` routine such as the vampire's charming gaze, because battle never rolls those as attacks ([#500](https://github.com/mmacy/osrlib-python/issues/500)):

- `1d10_heat`: bronze golem.
- `1d10_hull_damage`: lesser sea serpent, giant squid.
- `2_hull_damage`: giant squid.
- `6d6_hull_damage`: sperm whale.
- `blistering`: oil beetle.
- `blood_drain`: giant leech.
- `blood_sucking`: stirge, giant weasel.
- `charm`: devil swine, dryad, harpy, nixie, vampire.
- `charming_gaze`: vampire.
- `choking`: yellow mould.
- `confusion`: normal bat.
- `constriction`: giant octopus, rock python, giant squid.
- `consume_flesh`: green slime.
- `curse`: sprite, after a failed save against the sprites' joint curse rather than after a hit, as the next paragraph describes.
- `disease`, where the ability is `manual`: giant rat, normal rat.
- `grab`: rhagodessa.
- `knock_down`: horned chameleon.
- `lodged_stinger`: killer bee.
- `petrify`: gorgon.
- `poison`, where the ability is `manual`: giant centipede, sea snake, tarantella.
- `rusting`: rust monster.
- `stench`: cave locust.
- `strength_drain`: shadow.
- `stun`: bull shark, freshwater termite, saltwater termite, swamp termite.
- `unconsciousness`: giant vampire bat.

Locked by `test_monster_attack_effects.py`, and the referee's event by `test_hit_effect_due.py`.

The sprites' curse is a group action. The Sprite page says "Five sprites can collectively curse a target (no attack roll; **save versus spells**). The effect is determined by the referee", and the compiler records it as the `curse` ability with `casters` 5 and `save` `"spells"`. A `MonsterAction` of kind `curse` by one sprite takes it and the next four living sprites of its group that can act, can attack, and haven't carried out their action this round, in the group's order, and it spends all five's actions. With fewer than five, the session skips it and nobody's action is spent. No attack roll is made, and the target needs no place in the sprites' reach, because the page gives no range. A `JointSpellEvent` tells the players that the casters curse the target, as a referee at a table would say, and the target saves versus spells on the combat stream, as a save against magic, so a character's WIS modifier counts. On a failed save, the referee's `HitEffectDueEvent` names the first sprite, the target, and the `curse`, and the session applies nothing, because the page leaves the effect to the referee. The players see the sprites curse one of them and see the save, and learn what the curse does only from the referee. Under the default policy, each full five of a group's sprites that can act makes one curse a round, the first of the five leading it, at a member drawn with equal chance from the first row of the party's ranks toward the group, leaving out invisible members and passing over a hiding thief while another member is there. The sprites left over hold, because their only attack is the curse, and the sprites never close. So ten sprites curse twice a round and four never curse, and every fight with sprites draws differently from 2.18.0, where each sprite closed and rolled an attack with its spell. *Haste* doesn't double the curse. The curse action is the only way sprites curse: the session skips a `melee` or a `shoot` with the sprite's `spell` routine, whose attack lists the `curse` effect, because the page rules out a lone sprite's attack roll twice over, by needing five sprites and by "no attack roll". The skip draws nothing and spends nothing, and a confused sprite that rolls an attack makes none. In 2.18.0 such a `melee` rolled an attack. The cyclops's curse, "once a week", stays `manual`. Locked by `test_sprite_curse.py`.

### The session's context

The session adds bookkeeping, visibility rules, and referee commands on top of the kernel.

Characters and deaths:

- The party's [`IdAllocator`][osrlib.core.monsters.IdAllocator] assigns missing character IDs in party order. For a fresh party whose highest character ID is `character-0007`, the next is `character-0008`. The counters travel with [`PartyState`][osrlib.crawl.states.PartyState] across adventures, so the engine never reuses an ID it issued, even after a member leaves.
- Dead members stay in the party. Their coins and valuables count toward [the trip's treasure](#who-earns-xp-for-a-trip), but they get no XP unless raised before the award.
- The party's death records include the round and cause of each character's death. [Handing off the party](guides/carrying-a-party.md) preserves these records and the clock, so a change of adventure doesn't restart the time limit for a cure. The cause is `poison` when poison killed the character, as the death's [`DeathEvent.poison`][osrlib.core.events.DeathEvent.poison] reports: a monster's poison, at once or when its onset runs out, the sea dragon's spittle ("Poison spittle ... **Save versus breath** or die"), a potion of poison, or a trap whose [`TrapEffect.poison`][osrlib.crawl.dungeon.TrapEffect.poison] is set. A failed save versus death isn't enough, because the SRD's save versus death covers death ray and poison alike, so *finger of death*, *death spell*, and *disintegrate* don't kill by poison. A trap's author says which of its traps are poison, as the SRD's poison gas ("save versus poison or die") and sprung needle ("A needle coated with poison") are. Otherwise the cause is `damage` when the character took damage after their last failed save, as from a green dragon's chlorine gas, and `unknown` when they didn't.
- *Raise dead* always uses that record for its day count, and *neutralize poison* uses it for its round window only after a death by poison. A game that calls the kernel's spell functions, like `cast_spell`, without a session has to supply those values itself, like `CastContext.rounds_since_death` (see [Neutralize poison's revival window](#neutralize-poisons-revival-window-is-caller-attested-and-only-characters-revive)).
- Every cast in a session reads the record the same way: `CastSpell`, a scroll read, a cast or a scroll read in an abstract or a tactical battle, and the temple's services. So a member's *raise dead* in a battle has the time limit of its caster's level, or of a scroll's lowest casting level, and leaves the raised member with 1 hit point and the weakness, as it does outside a battle. The SRD says nothing about a member raised mid-fight, so the battle's own rules place them. In an abstract battle the raised member is a living member again as the cast resolves: they take their place in marching order in the ranks at the advance where they fell, and a `PartyRanksChangedEvent` states the new ranks after the cast. They made no declaration for the round, so they don't act in it, but a monster that acts after the cast can attack them. From the next round they declare like any other member, and the weakness refuses their attacks and casts. On the grid, the rule that places a creature that gets up stands them on a free square (see [The tactical battle: a fallen monster's body](#the-tactical-battle-a-fallen-monsters-body)). Locked by `test_raise_dead_in_battle.py`.

Visibility:

- Session flags are visible only to the referee, because how the game's content uses them is secret.
- Neither view includes the seed, which is only in the save.
- The player view contains only an enumerated list of fields, and a property test checks that nothing else leaks into it. It shows an undiscovered secret door as a wall.
- `SetDoorState` emits door events that only the referee sees.
- A [`HitPointsReportedEvent`][osrlib.core.events.HitPointsReportedEvent] about a party member has player visibility ([#787](https://github.com/mmacy/osrlib-python/issues/787)). The kernel marks every such event for the referee, because it can't tell a party member from a monster, whose hit points the players don't see. The player view states the current and maximum hit points of each party member, alive, dead, or turned to stone, and of no other creature, so the session shows the players the events about the party's members and leaves the events about monsters and NPC adventurers with the referee. One function decides it for the view and for the events, by the party as the command left it. An event that a listener returns keeps the visibility the listener gave it, and a log that an earlier osrlib saved keeps the visibility it was saved with. Locked by `test_member_hit_points_events.py`.
- `SetTrapState` emits a [`TrapStateSetEvent`][osrlib.crawl.events.TrapStateSetEvent] that only the referee sees. The player view shows, for each trap the party knows of, the state the party last learned, from a spring, a find, a removal, or a referee ruling it witnessed, and it shows nothing about a trap the party doesn't know of. The party knows of a trap once it has found the trap, seen it spring, or removed it. A refund of search, inspection, or removal attempts is worked out only from facts the players have. So a referee whose ruling on a known trap the party witnesses, which is `SetTrapState`'s default, changes what the players see, and arming the trap makes the party forget it and gives back the attempts the members spent on it. A ruling with `witnessed=False` changes the trap's true state, which play reads, and nothing the players see: [`DungeonState.trap_beliefs`][osrlib.crawl.dungeon.DungeonState.trap_beliefs] records what the party last learned, no attempt comes back, and the party keeps where it found the trap. That's an adventure's "the trap is reset by its keepers". The party learns the true state when it meets the trap again: the trap springs on it, a member who hasn't searched the cell or inspected the cache finds it, a thief's `RemoveTreasureTrap` reaches a trap that is gone, or the referee rules on it in front of the party. A trap that the party found and then saw removed or sprung, and that the referee arms again unseen, plays as a trap the party never found, because the party believes it spent: it springs when triggered, and a member who hasn't tried can find it. A find of such a cache trap tells the players it was armed again, so the thieves' removal attempts on it come back. A pass over the trap that doesn't spring shows the party nothing new, because the spring roll is the referee's and a pass over an armed trap looks the same as a pass over a spent one. Where the party believes a found trap is still on a cache but it is gone, a `RemoveTreasureTrap` and a `TakeTreasure` throw the die that a real attempt or opening throws and ignore it, so the change never moves a draw. Locked by `test_unseen_trap_changes.py`. A trap that the referee disarms or springs before the party knows of it shows no state, and [`DungeonState.unnoticed_traps`][osrlib.crawl.dungeon.DungeonState.unnoticed_traps] records it so the view can tell it from a trap the party saw spring. Arming a trap the party doesn't know of gives back no attempt, because an attempt that came back would tell the players that the cell or the cache is trapped.

Triggers and quests:

- A quest can fail ([#858](https://github.com/mmacy/osrlib-python/issues/858)). The SRD has no quests, so these rules are osrlib's. A quest's `failure` clause is read only while the quest is active, and before its objectives, so one event that matches both fails the quest. When one command leads to both a completion and a failure, whichever the interpreter reaches first stands. Triggers, and quests listed earlier in the adventure, act on an event before this quest's failure clause is checked, so what they do on the event that matches the clause can complete the quest, and pay it, first. An event that matches the clause while the quest is inactive does nothing, then or when the quest starts, and an event that matches both the activation and the failure starts the quest and fails it. `failed` is as final as `completed`: the objectives stop changing, the rewards aren't paid, and no quest command is accepted. A quest that concludes the adventure doesn't end the session when it fails. An item that only a failure clause names doesn't keep a member in the party under `RemoveMember`, because the party never needs it to finish the quest, and a failed quest protects no item. Locked by `test_quest_failure.py` and `test_remove_member_quest_items.py`.
- The interpreter issues at most 1,000 commands for one command that it didn't issue itself, its notes included, and a cascade of reactions also stops at depth 5. The SRD has no triggers, so both limits are osrlib's. No adventure osrlib ships makes the interpreter issue more than 12 commands for one command, so only a document whose triggers feed each other reaches the size limit. At the limit, the interpreter records one note and issues nothing more for that command, and every command issued before the limit stands. Locked by `test_cascade_size_limit.py`.
- For one command that a player or the referee sends, an adventure's triggers and quests create at most 1,000 monsters and NPC adventurers and grant at most 10,000 items ([#974](https://github.com/mmacy/osrlib-python/issues/974)). The limits are osrlib's, as the one on commands is, because an adventure of 8 KB could otherwise create 96,000 monsters. A command counts for the most it can create, before it rolls, and one that could pass the limit is held back whole with one note, so it draws nothing. The days of one rest share a limit. The rewards that a referee's `CompleteQuest` with `grant_rewards` pays have a limit of their own, so a replay pays the same. Locked by `test_creation_budget.py`.

Referee commands:

- `PlaceParty` triggers no hooks, which are the location effects that run when the party enters a cell, and no traps, treasure rolls, or keyed encounters, because it's a referee tool. It reports what the placement changed, as a walk does: a dungeon entry when the party comes from town or another dungeon, a level entry with `via="placed"` when it comes from another level of the same dungeon, a `PartyMovedEvent` with the code `exploration.party.placed` when it stays on the level, so a client doesn't draw the placement as a step, an area entry when the cell is in an area the party wasn't in, and a town entry when it comes from a dungeon to town. So an entry trigger fires on a placement only when the party crosses into what the trigger names. The doors the party opened and left open swing shut behind it, as they do after a step or a trip to town ([#479](https://github.com/mmacy/osrlib-python/issues/479)). Locked by `test_place_party.py`.
- `SetTrapState` records a referee's ruling about a trap and rolls nothing. The SRD gives a trap a trigger ("an action which causes it to spring") and a thief's skill to remove a treasure trap, and says nothing about other ways to make a trap safe, so a way the party invents is the referee's call. It also says "Monsters may be able to bypass traps without risk, if the referee wishes", and a trap that a monster set off, or that its keepers reset, is the referee's call too. A disarmed trap is in the state a thief's removal leaves a treasure trap in, a sprung trap is in the state a spring leaves, and no effect resolves. An armed trap rolls again. When the party knew of it, the party forgets it, each member gets back their `room_traps` search on the cells where a search can find the room trap, and each thief gets back their inspection and removal of the treasure trap, so a thief whose removal failed gets another roll. The SRD says "Each character can only make one attempt to search a specific area or item" and that removing a treasure trap "may be attempted only once per trap". Giving the attempts back is osrlib's reading: a trap the players saw reset is a new trap to find, as a discovered secret door is new information about both its cells. A search or an inspection never finds a disarmed or sprung trap. Locked by `test_set_trap_state.py`.
- `SetHiddenState` records that the party has learned of a hidden cache or transition without a search, such as from a guide who shows it, and rolls nothing. It emits a [`HiddenStateSetEvent`][osrlib.crawl.events.HiddenStateSetEvent] that only the referee sees, and the player view shows the thing from then on.
- A referee's `AdvanceTime` runs full bookkeeping but no wandering-monster checks, since the referee controls encounters.
- `DamageMember`, `HealMember`, `SetMemberCondition`, and `ClearMemberCondition` carry out a referee's ruling on a party member's hit points or conditions ([#482](https://github.com/mmacy/osrlib-python/issues/482)). The SRD leaves such outcomes to the referee: the sprite's page says that the effect of a curse "is determined by the referee", and characters who go without food or water "may begin to suffer penalties, at the referee’s discretion". Its page on hazards gives a fall "1d6 damage per 10’ fallen" with no trap to roll it, so the referee sends the total, or the dice in `amount_dice` for the session to roll on the adjudication stream. `DamageMember` and `HealMember` are also authored consequences, with the party selectors, for a module's "the roof falls" or "the spring heals 1d6" ([#549](https://github.com/mmacy/osrlib-python/issues/549)). The damage goes through `deal_damage` with no attacker, so death, the death record, destroyed equipment, and the party-wipe check follow as they do from a trap, and only the dice of `amount_dice` and a destructive kill's magic item saves draw, from the adjudication stream. The healing goes through `apply_healing`, and a block that would make it heal nothing (dead, weakened, or diseased for magical healing) is a rejection. A condition is a ledger effect named for the condition and marked as the referee's, so `ClearMemberCondition` releases only what the referee set and never a condition a rule gave, and a cure that lifts the condition ends it too. A referee can't set `dead`, `confused`, `exhausted`, `turned`, or `averted_eyes`, because each comes from a rule's effect, a death, or a member's own declaration. The players see each change as they see it from any other cause, and no event says the referee caused it. A referee's `invisible` has the kind of the *invisibility* spell, so it ends when the member attacks or casts, as the spell's does. A referee's `afraid` isn't magical fear, so *remove fear* ends it with no saving throw, where the SRD gives the save only against magical fear. Any command sent between battle rounds that changes the ranks states them in a `PartyRanksChangedEvent`, and a party that falls between rounds ends the battle in defeat before the game ends. Locked by `test_referee_harm.py`.
- `SpawnMonsters` works only in a dungeon, because the combat space needs a party cell. It rolls its count dice on the encounter stream and opens a standard encounter, which rolls surprise for both sides, distance, and reaction, like a wandering encounter.
- While an encounter or battle is already running, `SpawnMonsters` adds one group to that encounter instead. That's how a referee brings in the allies an SRD monster summons. The group rolls no surprise or reaction, and it shares the encounter's stance and surprise. The spawn costs no time, so the group first acts in the next round.
- During a pursuit, the session refuses the spawn with `encounter.spawn.mid_pursuit`. The SRD's pursuit rules give no way for a new group to join a chase, so a chase keeps the groups the encounter had when it started (osrlib's rule).
- `SpawnNpcParty` sets the size of the band in one of three ways. `count_fixed` gives an exact size and draws nothing. `count_dice` rolls the size on the encounter stream. With neither set, the session rolls the B/X number for the band's kind. Setting both `count_fixed` and `count_dice` fails validation, as it does on `SpawnMonsters` ([#167](https://github.com/mmacy/osrlib-python/issues/167)).
- `SpawnNpcParty` and `PlaceParty` aren't legal while an encounter or a battle is running, so the session refuses them with `session.command.wrong_mode`.

Locked by `test_session.py`, `test_crawl_properties.py`, `test_spawn_into_encounter.py`, and `test_rules_calls.py::TestSpawnNpcPartyTakesAFixedSize`.

### Persistence and replay

[`save_game`][osrlib.persistence.save_game] includes the adventure itself in the [save payload](guides/determinism-saves-replay.md#read-the-save-payload). Register listeners and custom monster action policies again after loading.

- The `run` block always includes the accepted commands. The event log is optional.
- [`load_game`][osrlib.persistence.load_game] preserves unrecognized event types as dictionaries. It validates each block and checks references between them after upgrading older saves.
- Loading can work across engine versions. [`replay_game`][osrlib.persistence.replay_game] raises `ReplayVersionError` if you pass a `recorded_engine_version` that differs from the installed version.

`test_persistence.py` covers migrations from earlier schemas, including the repair of duplicate item IDs and stale effect references. `test_phase4_goldens.py` compares loading with replay at the checkpoints of a recorded game.

### What goes with a party

After `victory` or a voluntary departure (`left`), [`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off] copies the party, towns, and adventure progress. No time passes. Pass the resulting `party_state` to [`GameSession.new`][osrlib.crawl.session.GameSession.new] to start the next adventure in its town.

- Effects on members continue for their remaining duration. Effects on monsters, doors, and cells stay with the old adventure. Starting with a plain `Party` resets the clock and clears old effect links. The engine reapplies worn equipment effects and preserves death and petrification.
- The party's clock continues, but a [`TimeElapsedPattern`][osrlib.crawl.triggers.TimeElapsedPattern] without `since_flag` counts from the round the new adventure opened.
- An adventure's local IDs for bundled items and spells, authored valuables, and lasting modifiers gain the adventure key when they leave it. For example, a key called `silver-key` from the mines becomes `@mines/silver-key` and can't open another adventure's `silver-key` lock. The party retains the definitions it needs to use its gear and spells.
- A party that leaves without winning still has to [protect items the unfinished adventure needs](#a-valuable-the-adventure-needs-isnt-for-sale).
- Handing off a victory saved before 3.0 closes any remaining trip on the copy without awarding XP or making new shares due.

Locked by `test_hand_off.py` and `test_campaign_names.py`.

### The treasure compiler: entry grammar, magic clauses, and TreasureRef semantics

The compiler parses each treasure-type entry with a fixed grammar. An entry has an optional `NN%:` chance that the treasure is present at all, quantity dice with multipliers and coin suffixes attached, counts of gems and jewellery, and structured magic clauses. A magic clause has `any`, a named category, or a pool of categories. It also has a count or count dice, any exclusions, and extras like `+ 1 potion`.

- A pool picks one of its categories with equal chance before the sub-table roll.
- An exclusion re-rolls exactly the named master-table category, and the re-rolls consume draws, as the wandering-monster re-roll does.
- `TreasureRef` letters resolve by SRD section, and letters in parentheses are lair treasure.
- `extra_gp` joins the hoard, `multiplier` repeats the whole roll, and `special` and `see_below` generate nothing. The reduction for a small lair stays prose, for the referee.
- Each gem's value comes from the d20 value table, and each piece of jewellery is worth 3d6 × 100 gp. Both values are fixed when the treasure is generated.
- Appraisal is instant and exact, because B/X prices treasure for the XP economy. A haggling or appraisal minigame is left to the game.

Locked by `test_treasure_data.py` and `test_treasure_kernel.py`.

### Treasure generation order, tiers, and the treasure stream

The engine generates treasure in the order the entry is printed, and finishes each item before it starts the next:

- Each gem's value, and each piece of jewellery's value.
- Each magic item in full: its sub-table, the d8 armour type for generic armour, charges at creation, ammunition quantities, scroll contents, and sword sentience last. For sentience, the 1-in-20 special purpose comes first, then the printed procedure.

All of it is on the `"treasure"` stream, so the stream alone reproduces the draws. A referee's or a consequence's `GrantValuable` with no `value_gp` rolls its piece the same way, on the same stream, with the gem table's d20 or jewellery's 3d6 x 100, and a rolled piece weighs what the encumbrance rows give its kind ([#549](https://github.com/mmacy/osrlib-python/issues/549)).

- The tier picks the printed B/X sub-table column from the party's highest living level, with 4 or more counting as expert.
- A caller that generates treasure directly, outside a session, chooses the tier, and passes a stream and an allocator.

Locked by `test_treasure_kernel.py`, `test_magic_items.py`, and the phase 5 hoard golden.

### Hoards generate lazily, appear as engine-created caches, and are untrapped

The engine rolls treasure when it's first needed, not when the adventure loads, and never changes the adventure you wrote to do it.

- A keyed encounter's lair hoard, the treasure kept in the monsters' lair, is rolled once, when the group first spawns.
- The engine puts the hoard in a cache, a container of treasure the party can take, on the first cell in the area's list of cells. It records the cache in the dungeon state, the overlay where the session records what play has changed, so the authored specs stay frozen. Piles and features gain fields for valuables and magic items, which default to empty.
- When the party evades a keyed encounter and comes back, it meets the same monsters, and the hoard isn't rolled again. The session records the area in `DungeonState.generated_lair_hoards` when it rolls the hoard, and doesn't roll it again. The party finds the cache from the first visit, or nothing if it already took that treasure.
- Carried treasure is rolled when the monsters spawn. `SpawnMonsters` rolls no carried treasure, because the referee grants carried loot explicitly.
- An area's treasure specs are rolled the first time the party enters the area. Unguarded treasure uses the bands on the SRD's *Designing a Dungeon* page.
- Generated hoards are untrapped, because a trap on treasure is authored content, not something generation produces.

For one keyed group, the order of draws on the treasure stream is the carried treasure for each monster line of the keyed encounter, in the order the author listed them, then the lair hoard. Locked by `test_exploration.py::TestTreasure`, `test_loot_and_traps.py::TestLairHoardOnce`, and the milestone golden.

### A stocked trap room gets one of the SRD's example room traps

The SRD's room stocking table gives a trap room, and its "Example Room Traps" list gives six traps a referee can use: "Falling block", "Gas", "Mist", "Pit", "Scything blade", and "Slide". The SRD calls them examples, so using them is osrlib's choice. [`stock_level`][osrlib.crawl.stocking.stock_level] gives each trap room one of the six, picked with one draw among the examples its `trap_examples` argument allows, after the room's stocking draws. The slide is left out when you pass no landing, because only the caller knows the level below. The trap springs when the party enters the room, on the SRD's 2-in-6, and springs once. A trap room that rolled treasure keeps the unguarded treasure, because treasure traps are out of scope for stocking.

The six compile into `dungeon_design.json`. Where the SRD's words leave a value open, the value is osrlib's, set in an override with its reason:

- The falling block and the scything blade hit one victim, the first living member in marching order, because each is one block or one blade. The SRD doesn't say whom they hit.
- The mist reaches the whole party, as the gas it "looks like" fills the room. It has no effect, so it springs and harms no one.
- The pit is 10 feet deep, so it deals 1d6 by the SRD's falling rule. The SRD says only "inflicting falling damage on any who fall in".

Two more values are osrlib's without an override:

- The compiler reads the scything blade's "attacking for 1d8 damage" as automatic 1d8 damage, because a trap in osrlib makes no attack roll, under the SRD's rule that "Damage inflicted by a triggered trap is usually automatic, without an attack roll".
- The slide's landing is the cell the caller passes as a [`SlideLanding`][osrlib.crawl.stocking.SlideLanding]. The SRD says only "sending them to a lower level".

Locked by `test_dungeon_design_data.py` and `test_stock_level.py`.

### Loot drops: slain sides drop, routed sides keep

Treasure carried by slain monsters joins the pile on the party's cell or hex. The group's shared treasure goes into the pile when all its members are slain. A routed group, one that fled, keeps everything and leaves with it. Defeated NPC adventurers drop their equipment and their share of the group's U + V treasure bundle the same way: one bundle of treasure types U and V for the whole group. Locked by `test_encounter.py` and the milestone golden.

### When the party returns to safety

The OSE SRD's Awarding XP page says “XP is awarded to all characters who survive an adventure and return to safety. Awarded XP is calculated from treasure recovered and monsters defeated.”

For this award, osrlib treats each expedition as an adventure. A party can earn XP on several trips while pursuing one quest. [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] opens a trip without a map. On a map, [`SetOut`][osrlib.crawl.commands.SetOut] opens the trip. A [`PlaceParty`][osrlib.crawl.commands.PlaceParty] into a dungeon or onto a hex opens one if there's no trip open. These are osrlib's rulings on what counts as a return to safety.

- A walk home with [`TravelToTown`][osrlib.crawl.commands.TravelToTown] settles the trip when the party reaches town with someone still standing.
- A placement in town can be temporary, for example for a rescue. Set `ends_expedition=True` on the placement to settle on arrival, or send [`EndExpedition`][osrlib.crawl.commands.EndExpedition] in town when the players decide the trip is over. Until then the referee can put the party back in the dungeon on the same trip. In town the party must settle an open trip before it can set out or leave with `LeaveAdventure`, unless the players give up on a rescue ([#1009](https://github.com/mmacy/osrlib-python/issues/1009)).
- By default, a party wins once it completes a concluding quest and is in its [winning town](#winning_town-default-home) with no open trip. This can happen in town without a trip at all. The first concluding quest to finish gets credit unless another wins on completion before the return. Only the win produces [`AdventureCompletedEvent`][osrlib.crawl.events.AdventureCompletedEvent].
- With [`wins_on="completion"`][osrlib.crawl.quests.QuestSpec.wins_on], the author declares the place where the quest ends safe. An open encounter ends as with `EndEncounter(outcome="departed")`. Defeated monsters count, the usual turn passes, and treasure still on the floor earns nothing. The party settles its trip before victory and quest rewards ([#1004](https://github.com/mmacy/osrlib-python/issues/1004)). This is also how [adventures from before 3.0](guides/upgrading-to-3.md#preserve-an-adventures-ending) end when loaded from a stamped document.
- If [the party falls](#a-newcomer-can-rescue-a-fallen-party-but-cant-replace-it) on the way home or during that last turn, the trip stays open. The quest stays complete. In either case victory waits until a member who fell stands again and the party is in a qualifying town with no open trip.

### Any town settles a trip

Awarding XP says "XP is awarded to all characters who survive an adventure and return to safety." Any town on the map offers safety, even if the party set out from another town. [`EnterTown`][osrlib.crawl.commands.EnterTown] settles the trip. Reaching the hex, camping, entering or leaving a dungeon, and leaving the adventure on the road all leave the trip open. Winning on completion can settle the trip on the road.

See `crawl/_expeditions.py` and `test_travel.py::TestTrips::test_a_party_leaves_on_the_road_and_goes_on_with_its_trip_in_the_next_adventure`.

### Who earns XP for a trip

Under the default [`on_return` timing](#xp_award_timing-default-on_return), the engine calculates the award when the party settles its trip.

1. At departure the engine records the value of all the party's coins, gems, and jewellery in copper pieces. Magic items and mundane gear count for zero. A member who joins raises this starting value by what they bring. [A member who leaves](#what-a-departing-member-takes-earns-no-experience) lowers it by at most what they brought. [Dropping and recovering treasure](#what-the-party-picks-up-again) also adjusts the starting value.
2. Subtract that adjusted starting value from what the party now carries and add back retainer wages paid during the trip. Each whole gp of gain earns 1 XP. A loss earns zero. For example, a party that finds 80 gp and spends 20 gp at the outfitter before `EndExpedition` earns 60 treasure XP. Spending after settlement doesn't change the award.
3. Add XP for defeated monsters. Divide the total evenly among living members still in the party who took part in the trip, rounding down. The dead contribute what they carry but take no share. A member raised before settlement counts as a survivor. Each share goes through the retainer or companion adjustment where applicable, then `apply_xp` for class modifiers and the limit of one level per award.

[`Expedition.members`][osrlib.crawl.states.Expedition.members] lists everyone who set out, joined on the road or in a dungeon, or went back out with the party. Someone recruited during a stop in town doesn't reduce anyone's share or receive XP for the trip unless they go back in. Settlement clears the trip record, including the defeated monsters, starting treasure, and wages.

Locked by `test_expeditions.py`, `test_award.py`, and `test_persistence.py`.

### What the party picks up again

The OSE SRD's Awarding XP page counts "Treasure that PCs bring back from an adventure". It doesn't say how to distinguish a new find from the party's belongings. Treasure earns XP only once. A pile on a hex or a dungeon cell records the coins and valuables the party dropped and how much counted toward its starting treasure.

- With `immediate` XP, the engine excludes the party's drops from each pickup. If the party drops 10 gp and a monster leaves 5 gp in the same pile, taking all 15 gp earns 5 treasure XP before division. If the party can carry only 10 gp, it takes its own coins first and earns nothing yet. This rule applies separately to each denomination. The engine tracks gems and jewellery by instance ID.
- With `on_return` XP, a find counts when the party brings it home. If the party leaves 10 gp from town at the gate and brings home 5 gp it found, it earns 5 treasure XP before division. Recovering the original 10 gp later earns nothing. If the party leaves the 5 gp find behind instead, it still counts when brought home, even on a later trip, in another adventure, or by a party formed with `CarryOn`.

Dropping coins or valuables reduces the carrier's starting balance by their value, down to zero. The trip's starting value falls by the same amount. With no trip open, the pile records the full value as brought. Each carrier who picks up part of the drop restores as much of that recorded value as they take, both to their balance and to the trip's starting value. Retainer shares use this adjusted gain under either timing.

See `test_travel.py::test_only_new_treasure_in_a_mixed_pile_earns_experience` ([#1021](https://github.com/mmacy/osrlib-python/issues/1021)).

### Treasure in a 3.1 save

The Awarding XP page bases the award on "treasure recovered". A 3.1 save records what's in a pile but leaves out who dropped it. osrlib treats the whole pile as unclaimed treasure so the party can still earn XP for finds it couldn't carry. This includes any coins or valuables the party dropped before the save. From 3.2 onward, [`DropPile.party_drops`][osrlib.crawl.dungeon.DropPile.party_drops] records new drops separately. Replaying a 3.1 command log can change the return award because leaving starting gold behind no longer cancels a find.

See `test_award.py::test_an_unmarked_pile_in_a_3_1_save_still_counts_as_treasure`.

### A retainer and a companion are party members with a record

The SRD's Retainers page says "Retainers are NPCs hired to accompany a character on adventures", and leaves everyone else who travels with a party, such as a freed prisoner or a guide, to the referee. osrlib has three kinds of member: a player character, a retainer whom one player character employs, and a companion who travels with the party and works for nobody.

- All three are ordinary characters in [`Party.members`][osrlib.crawl.party.Party.members], so marching order, light, encumbrance, battle declarations, and saves treat them alike.
- A retainer has one [`RetainerRecord`][osrlib.crawl.party.RetainerRecord] in [`Party.retainers`][osrlib.crawl.party.Party.retainers], and a companion has one [`CompanionRecord`][osrlib.crawl.party.CompanionRecord] in [`Party.companions`][osrlib.crawl.party.Party.companions]. A member with no record is a player character.
- A retainer's employer is a player character in the party, and a retainer can't employ anyone. The SRD states its limit on retainers under the heading "Limit per PC".
- The party refuses records that break these rules, when a save loads and when a command changes them, and a refused change leaves the party as it was.
- The engine omits both lists when the party has no records. A save from before osrlib had retainers loads as a party of player characters. Saving again preserves that party in `party_state.party`.
- A referee's [`SetRetainer`][osrlib.crawl.commands.SetRetainer] makes any member a retainer and changes any field of the record, and the employer's Charisma limit, which the SRD states for hiring, doesn't apply to it. A new record gets the loyalty the SRD's Charisma table gives the employer, and the SRD's example of a standard rate, "a fee of 1gp per day plus a half share of treasure". [`MakePlayerCharacter`][osrlib.crawl.commands.MakePlayerCharacter] deletes a record.
- A retainer's loyalty score is the referee's. The SRD says "the referee should roll 2d6 against the retainer’s loyalty", and osrlib hides the score from the players as well as the roll, so no player view and no event the players see states the score. [`LoyaltyChangedEvent`][osrlib.crawl.events.LoyaltyChangedEvent] has referee visibility, and [`RetainerView`][osrlib.crawl.views.RetainerView] has the record's other terms.

Locked by `test_party_records.py`, `test_member_kinds.py`, and `test_retainer_views.py::TestTheLoyaltyScoreIsTheReferees`.

### Each member has a controller, and the server enforces it

The SRD says retainers are "following instructions from PCs", and it has the referee play everyone else. osrlib records who gives each member's orders as a controller: a player character's id, or nothing for the referee.

- A player character's controller is that character.
- A retainer's controller is their employer or the referee, and never another member.
- A companion's controller is the referee or any player character in the party.
- A referee's [`RevokeControl`][osrlib.crawl.commands.RevokeControl] takes a retainer's or a companion's orders, and [`GrantControl`][osrlib.crawl.commands.GrantControl] gives them to a player character. Each reports a [`ControlChangedEvent`][osrlib.crawl.events.ControlChangedEvent] the players see.
- The session can't tell who sent a command, so it carries out an order for any member, as it always has. [`GameSession.ordered_members`][osrlib.crawl.session.GameSession.ordered_members] returns the members a command gives orders to. [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission] adds each one's controller, and refuses a referee command and an order to a member the referee controls, so a server that seats players can refuse an order from a player who doesn't control the member. [`MemberView.ordered_by`][osrlib.crawl.views.MemberView.ordered_by] gives a client the same rule for each member.
- A command orders the member who carries it out. A command the party carries out together, such as a move, orders no one member, and neither does a referee command. A member who is only named, such as the one who receives a gift, is given no order. The one who takes a withdrawing member's place, by `replacement_id`, is given one, because the trade changes their place in the marching order for good. A `TakeItems` orders only the taker, and a `TakeControl` only the character who takes the companion, so a server that wants the other player's consent to either checks the field itself.
- [`SellTreasure`][osrlib.crawl.commands.SellTreasure] orders each member who carries one of the valuables it names, in marching order, because it takes their goods. A player can't sell what a companion the referee controls carries.
- A [`WedgeDoor`][osrlib.crawl.commands.WedgeDoor] and an [`Evade`][osrlib.crawl.commands.Evade] with `spike` are the party's decisions and name no member, so the spike comes from the first living member in marching order who carries one and whom the referee doesn't control. When only the referee's members carry spikes, the session refuses with `exploration.door.no_spike`.
- `EndTacticalTurn` with no member orders each member whose turn it ends. With `tactical_side_turns` set to `"combatants"`, once one member's turn has started that's the rest of the party's run too, though the view's `acting` lists the one member.

Locked by `test_member_control.py::TestTheCommandCensus`, `test_member_control.py::TestTheOtherCommands`, `test_member_control.py::TestEndingEveryTurnOrdersTheMembersWhoseTurnsEnd`, `test_member_control.py::TestEnforcementBelongsToTheServer`, `test_command_permission.py::TestThePermission`, `test_command_permission.py::TestTheViewSaysWhoMayOrderEachMember`, `test_command_permission.py::TestATradeOrdersTheReplacement`, `test_command_permission.py::TestTheMembersTheCommandOnlyNames`, `test_command_permission.py::TestASaleOrdersTheCarriers`, and `test_command_permission.py::TestASpikeIsNeverTheReferees`.

### A retainer and a companion keep a percentage of each experience award

The SRD's Awarding XP page says the awards "are totalled and divided evenly between all characters who survived the adventure—this includes retainers", and its Retainers page says "Because retainers are generally not directly involved in decision making, instead following instructions from PCs, XP they receive is penalised by –50%". Neither says where the retainer's lost half goes, or whether the penalty comes before or after the class's adjustment for prime requisites.

- An award divides evenly over the living members whatever their kind, so a retainer or a companion makes every share smaller. [`AdventureXpAwardEvent.share`][osrlib.crawl.events.AdventureXpAwardEvent.share] is that even share.
- A retainer or a companion then keeps the `xp_share_pct` of their record, rounded down. The rest is lost, and no other member gets it.
- The class's adjustment for prime requisites applies after the share, to what the member kept.
- A referee's [`AwardXP`][osrlib.crawl.commands.AwardXP] to a retainer or a companion is reduced the same way.
- A new retainer's percentage is [`Ruleset.retainer_xp_pct`](#retainer_xp_pct-default-50). The SRD has no rule for a companion, and osrlib's default for a [`CompanionRecord`][osrlib.crawl.party.CompanionRecord] is 50, the same as a retainer's.
- Each [`XpAwardedEvent`][osrlib.crawl.events.XpAwardedEvent] states the award before the share in `award` and the percentage in `xp_share_pct`. The serialized event leaves the percentage out at 100, so an award to a player character serializes as it did before osrlib had retainers.

Locked by `test_xp_share.py`.

### Retainers leave with their employer, and a leaving member's companions pass on

The SRD has a retainer work for one character, and doesn't say what happens to a retainer whose employer leaves the game. In osrlib a [`RemoveMember`][osrlib.crawl.commands.RemoveMember] of an employer removes their retainers too, the dead ones included, after the employer and in marching order.

- Each retainer leaves as the employer does. The member named in `give_to` takes what the retainer carries. Without `give_to`, it leaves the game, and only what the retainer brought on the delve comes off the treasure snapshot, so the treasure they found and took earns nothing, as [What a departing member takes earns no experience](#what-a-departing-member-takes-earns-no-experience) describes.
- The session refuses `give_to` when it names one of those retainers, counts who is left standing after the retainers have gone, and checks the retainers for an item the adventure depends on.
- To keep a retainer, a referee gives them another employer with `SetRetainer`, or makes them a player character, before removing the employer.
- A companion the leaving member controlled stays in the party. With [`Ruleset.companion_control`](#companion_control-default-referee) at `player`, their controller becomes the first living player character in marching order, or the first who is dead when none lives. With `referee`, or when the party has no other player character, it becomes the referee. The same goes for the companions of a player character whom a `SetRetainer` makes a retainer.
- A retainer or a companion who dies stays a member with their record, as any dead member stays, until a command removes them.

Locked by `test_member_kinds.py::TestRemovingAnEmployer`, `test_member_kinds.py::TestRemovingARetainerOrACompanion`, `test_treasure_baselines.py::TestEveryWayOfLeaving::test_removed_with_the_employer`, and `test_command_permission.py::TestACompanionPassesOn`.

### One NPC adventurer at a time

[`generate_npc_adventurer`][osrlib.core.npc.generate_npc_adventurer] builds a single adventurer of a class and level the caller chooses, the way [NPC adventuring parties: generation](#npc-adventuring-parties-generation) builds each member of a basic party: ability scores, hit points, and spells, in that order. [`roll_npc_class_and_level`][osrlib.core.npc.roll_npc_class_and_level] is that procedure's roll on the NPC Adventurer Class and Level table. Both draw from the one stream the caller passes, so a procedure that isn't a wandering party can generate adventurers without advancing the `"npc_party"` stream. osrlib's readings:

- The Adventuring Parties page says "Either roll the alignment of each NPC or roll once for the party." A party rolls once. A single adventurer rolls a d6 of their own on the NPC Adventurer Alignment table, before any other draw, unless the caller passes an alignment.
- The adventurer has the basic party's equipment for their class at every level. The plate armour belongs to an expert party.
- The adventurer carries no coins, no treasure, and no magic items. The page's treasure types U and V are "shared among the group", and its magic item rolls are for an expert party. So the function takes no treasure stream and assigns no item instance ids, and [`AddMember`][osrlib.crawl.commands.AddMember] accepts the adventurer as built.
- The level is from 1 to the class's highest level, and the function doesn't check the class's minimum ability scores, the same as for a party's members.
- A caller can pass the adventurer's six ability scores, and can turn the kit off with `kit=False`, for a person an adventure describes with scores and gear. Passed scores take the place of the 18 score draws, and no kit takes no draw, so neither changes any other draw. The function doesn't check passed scores against the class's minimums. The hit dice are rolled in every case.

`generate_npc_party` builds its members from the same two functions, and its draws are unchanged. Locked by `test_npc_adventurer.py`, whose `TestThePartyGeneratorIsBuiltFromThesePieces` rebuilds a basic party from the two functions draw for draw, and an expert party in everything but each member's inventory, which has an expert party's plate armour and magic items. `TestScoresAndKitOfTheCallers` locks the draw order for each combination of passed alignment and scores. The NPC-party golden files lock the party generator's draws for whole sessions.

### A day's search in town finds 1d4-1 applicants

The SRD's Retainers page says "Potential retainers may be located by frequenting drinking establishments or by paying to post notices of help wanted". It states no time, no cost, and no number of applicants, and it has the referee play the applicants. [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers] is the search, and these are osrlib's rulings:

- A search takes a day, 144 turns, the length of a day's [`Rest`][osrlib.crawl.commands.Rest]. When the clock is partway through a turn, the turn in progress is the first of the 144, as it is for a rest. Food, water, and effects run as on any day in town. A search isn't a day of rest, so nobody heals and nobody has slept.
- A search rolls 1d4-1 for the number of applicants, so it can find nobody. An adventure sets other dice in [`TownRetainers.applicants_dice`][osrlib.crawl.adventure.TownRetainers.applicants_dice], which can roll 20 at most.
- A search costs nothing unless the adventure sets [`TownRetainers.search_fee_gp`][osrlib.crawl.adventure.TownRetainers.search_fee_gp]. The party pays the fee as it pays [a temple fee](#town-services-full-value-selling-coin-exchange-and-the-temples-six-services): from every member's purse in marching order, the dead included, in whole gold pieces, except that a companion the referee controls pays nothing, as in [Companions: treasure and the temple](#companions-treasure-and-the-temple), so the players' event never names a purse they can't see. The session refuses a search the purses can't pay for with `items.purchase.insufficient_funds`, before any time passes.
- Each applicant is a classed character. The class and the level come from the NPC Adventurer Class and Level table of the SRD's Adventuring Parties page, by its d8 and the Basic column's 1d3, and [`generate_npc_adventurer`][osrlib.core.npc.generate_npc_adventurer] builds the rest, as [One NPC adventurer at a time](#one-npc-adventurer-at-a-time) describes. The Retainers page also allows "normal humans", and an adventure offers one as a named candidate, as [Normal humans: the level-0 class and the class choice](#normal-humans-the-level-0-class-and-the-class-choice) describes. A search never rolls one.
- An applicant's level is at most the highest level among the party's living player characters, and at least 1, because the table rolls only classed characters. The page says retainers "must be of equal or lower level to the hiring PC", so the party's highest-level player character can hire every applicant a search rolls. A retainer's or a companion's level doesn't raise the limit. A party whose living player characters are all normal humans, at level 0, still finds 1st-level applicants, and hires only a normal human that the adventure names.
- The SRD has no table of names. Each rolled applicant gets a name from a list of 40 that osrlib wrote, drawn from the names not already in use in the party or among the applicants.
- An applicant asks 1 gp a day for each level and a half share of treasure, and a normal human asks 5 sp a day. The page's example of a standard rate is "a fee of 1gp per day plus a half share of treasure", and multiplying the fee by the level is osrlib's reading of "More experienced retainers will want a higher rate of pay".
- The applicants the session rolled leave at the party's next search. An adventure's named candidates, in [`TownRetainers.candidates`][osrlib.crawl.adventure.TownRetainers.candidates], answer the first search and stay until the party hires them or they leave with ill will. On a map, the setting and the current adventure supply the named candidates. When the party returns to an adventure, the candidates it met there are for hire again without another search. They keep their character sheets and applicant IDs, and still refuse the same members. A town names at most 100 candidates, the limit a keyed encounter has on its monsters, and a candidate lists at most 100 items. A candidate has one of the built-in classes, at a level that class has, and mundane gear, and [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports one the session couldn't build.
- Every die comes from the `"hiring"` stream, in a fixed order: each new candidate's sheet, the number of applicants, and then each applicant's class and level, name, and sheet. A refused search doesn't create the stream.
- The players see each applicant's name, class, level, and asking terms in [`PlayerView.town_applicants`][osrlib.crawl.views.PlayerView.town_applicants]. The rest of the sheet is the referee's until the applicant joins the party.

Locked by `test_hiring.py::TestSeekingRetainers`, `TestTheSearchFee`, `TestTheTownsDice`, `TestNamedCandidates`, and `TestValidatingCandidates`.

### Retainers: the hiring roll

The SRD's Retainers page says "Once an offer is made, the referee determines the potential retainer’s reaction by rolling 2d6 on the table below", and it specifies three modifiers to the roll and a penalty for ill will. [`roll_hiring_reaction`][osrlib.core.retainers.roll_hiring_reaction] makes the roll, on the `"hiring"` stream, and reads it on the Retainer Hiring Reactions table, which compiles into `retainers.json`. osrlib's readings:

- "Roll again" is the table's result for 6 to 8, and the page doesn't say when the new roll is made or what modifies it. osrlib rolls the 2d6 again at once, with the same modifiers, and repeats until another result comes up, so every offer gets an answer. The roll's event lists every roll.
- The result for 12 or more, "Offer accepted, +1 loyalty", compiles to an accepted answer with a `loyalty_modifier` of 1, not to a fifth kind of answer.
- "Ill will" is an answer of its own, and it isn't an acceptance. The page states one effect for it, the penalty to later rolls, and osrlib reads an applicant who bears a character ill will as one who turns the offer down.
- The table's ends are printed open, as "2 or less" and "12 or more", so a total below 2 is in the lowest band and a total above 12 is in the highest.
- Each modifier is a number in the range the page states for it: the CHA modifier from -2 to +2, the generosity modifier from -2 to +2 ("+1 or +2 for generous offers, -1 or -2 for poor offers"), and the reputation modifier from -2 to 0 ("A penalty of -1 or -2 may be applied, if the hiring PC has a bad reputation"). A number outside its range raises `ValueError` and takes no draw. The function doesn't clamp the number to the range, because the page has no rule for a larger modifier, so one is the caller's mistake.
- The ill-will modifier is -1 or 0. The page says "The applicant’s ill will incurs a –1 penalty to further hiring reaction rolls made in the same settlement or area", and osrlib reads that as one penalty, however many applicants answered with ill will.
- The roll's event is visible only to the referee, the same as a monster reaction roll's event, because the page has the referee roll it.
- Hiring has a stream to itself, so an offer made in town never changes how the next monsters react.

Locked by `test_retainers.py::TestHiringReactionTableFidelity`, `TestHiringReactionTableModel`, and `TestRollHiringReaction`.

### An offer's terms score against what the applicant asks

The Retainers page lists the modifiers to the hiring roll and has the referee judge the offer: "The referee may apply a bonus or penalty, depending on the attractiveness of the deal (+1 or +2 for generous offers, -1 or -2 for poor offers)." [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] makes one character's offer to one applicant and rolls the answer as [Retainers: the hiring roll](#retainers-the-hiring-roll) describes. osrlib's rulings:

- An offer has two terms, a daily fee and a share of treasure, and each scores against what the applicant asks. The fee scores -1 below the asked fee, 0 from there up, and +1 at twice the asked fee or more. Twice nothing is nothing, so for an applicant who asks no fee, the fee scores +1 at 1 gp a day or more, the page's example of a standard rate. The share scores -1 below the asked share, 0 from there up, and +1 at a full share. The offer's modifier is the sum, from -2 to +2. A term scores +1 only when it's above what the applicant asks, so a full share offered to an applicant who asked a full share scores 0.
- Only a player character hires, as [A retainer and a companion are party members with a record](#a-retainer-and-a-companion-are-party-members-with-a-record) says, and the character has to be able to act. The session refuses a retainer's or a companion's offer, and a dead, paralysed, petrified, sleeping, or confused character's.
- The page says "A character’s Charisma score defines the maximum number of retainers that will work for them at any one time". The session counts a character's living retainers against the Charisma table's number, and a dead retainer doesn't count.
- The session refuses an offer to an applicant of a higher level than the character. It doesn't refuse an offer for its terms: an applicant answers any fee and any share.
- An applicant who refuses a character accepts no further offer from that character, whatever its terms. Another character can still make one. The page doesn't say whether a character can ask again, and without this ruling a player would repeat the offer until a roll succeeded.
- An applicant who answers with ill will leaves and doesn't come back, a named candidate included. The page's "–1 penalty to further hiring reaction rolls made in the same settlement or area" then applies to every character's offers in the town. The penalty doesn't end by itself, because the page states no end for it, and a referee's [`SetHiringIllWill`][osrlib.crawl.commands.SetHiringIllWill] clears it. Each town has its own [`TownState.ill_will`][osrlib.crawl.states.TownState.ill_will]. A town's penalty doesn't apply in the next adventure's town.
- An applicant who accepts joins at the back of the marching order with the gear they came with. Their record has the terms offered, the loyalty that [`starting_loyalty`][osrlib.core.retainers.starting_loyalty] gives for the character's Charisma and the roll, and [`Ruleset.retainer_xp_pct`](#retainer_xp_pct-default-50). The character's player gives their orders.
- The players learn the answer and never the roll. The roll's event and the new retainer's loyalty score have referee visibility, and an acceptance on a total of 12 or more looks the same to the players as any other.
- A refused command makes no roll and doesn't create the `"hiring"` stream. [`PlayerView.town_offer_rejections`][osrlib.crawl.views.PlayerView.town_offer_rejections] states the refusal each offer would get, from the check the command makes.

Locked by `test_hiring.py::TestRefusingAnOffer`, `TestTheHiringRoll`, `TestAnAcceptedOffer`, `TestARefusedOffer`, `TestAnAnswerOfIllWill`, and `TestTheViews`.

### A bad reputation is a count of the retainers who left unpaid

The Retainers page says "A penalty of -1 or -2 may be applied, if the hiring PC has a bad reputation", and doesn't say what earns one. osrlib records a reputation for each party member, from 0 to -2, and applies it to the hiring roll of each offer the member makes. Unlike a town's ill will, [`PartyState.reputation`][osrlib.crawl.states.PartyState.reputation] follows the employer to the next adventure.

- The count is 1 for each retainer who leaves a character with pay still owed, to -2 at worst. The session lowers the employer's reputation by itself when a retainer leaves with [`owed_cp`][osrlib.crawl.party.RetainerRecord.owed_cp] above 0, while the employer is a member of the party: a retainer who deserts, one who quits after [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers], and one let go with a [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer]. The page's "A disgruntled retainer may spread word to others in the area" is the reading. The [`ReputationChangedEvent`][osrlib.crawl.events.ReputationChangedEvent] follows the retainer's [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent].
- A retainer who quits paid in full costs nothing, because the check after an adventure is the retainer's choice, not the employer's ill treatment.
- Retainers that a [`RemoveMember`][osrlib.crawl.commands.RemoveMember] of their employer takes with them cost nothing, because the employer's reputation leaves the game with the employer.
- A referee's [`SetReputation`][osrlib.crawl.commands.SetReputation] sets the reputation to any of the three values, to apply the count where the session doesn't, for any other reason, and to clear it.
- The players see it as [`MemberView.reputation`][osrlib.crawl.views.MemberView.reputation]. A character knows what the town says about them, whereas the roll that the reputation modifies is the referee's.
- Reputation belongs to the member. A character who stays in town returns with the same reputation, and applicants still available remember turning them down.

Locked by `test_hiring.py::TestReputation`, whose `test_a_retainer_who_leaves_unpaid_costs_one_to_a_floor_of_minus_two` locks the count, by `test_hiring.py::TestTheHiringRoll`, by `test_desertion.py::TestADeserterLeftUnpaid`, by `test_retainer_pay.py::TestDismissal` and `TestQuitting`, and by `test_retainer_pay.py::test_retainers_removed_with_their_employer_cost_no_reputation`.

### Retainers: loyalty scores and loyalty checks

The Retainers page says "Loyalty is determined by the hiring character’s CHA", and "To make a loyalty check, the referee should roll 2d6 against the retainer’s loyalty. If the roll is lower than or equal to the retainer’s loyalty, the check succeeds." [`starting_loyalty`][osrlib.core.retainers.starting_loyalty] gives the score and [`check_loyalty`][osrlib.core.retainers.check_loyalty] rolls the check, on the `"loyalty"` stream. osrlib's readings:

- A new retainer's loyalty is the Loyalty column of the CHA table for the hiring character's score, plus 1 when the hiring roll came to 12 or more.
- A loyalty score stays in the range from 2 to 12, the totals a 2d6 can make. The page states no range for loyalty, only that it "may be adjusted". [`adjust_loyalty`][osrlib.core.retainers.adjust_loyalty] applies a bonus or a penalty and limits the score to that range.
- A loyalty check always rolls. The Morale page's rule that a score of 2 or 12 never checks is about a monster's morale score, and the same page says "Retainers do not make morale checks in combat". So a retainer with a loyalty of 12 passes every check that has no penalty, one with a loyalty of 2 passes only on a roll of 2, and every check takes two draws.
- The page specifies no modifier to a single check. `check_loyalty` accepts one so that a caller can apply a ruling, and adds it to the loyalty score for that check, so a positive modifier makes the check easier to pass. The modifier isn't limited to the Morale page's -2 to +2, which is a morale rule.
- The check's event is visible only to the referee, who keeps a retainer's loyalty score. The players learn how a check went from what the retainer does.
- Loyalty has a stream to itself, apart from `"combat"`, so a check made in the middle of a battle never changes the battle's attack, damage, or morale rolls.

Locked by `test_retainers.py::TestStartingLoyalty`, `TestAdjustLoyalty`, `TestCheckLoyalty`, and `TestStreams`.

### A retainer checks loyalty when their employer falls and when half the party has fallen

The SRD's Morale page says "Retainers do not make morale checks in combat, but a loyalty check may be required in extreme peril", and its Retainers page has the check made "In situations of unexpectedly great danger". Neither page says which situations those are. osrlib's session rolls the check for two of them, with [`check_loyalty`][osrlib.core.retainers.check_loyalty] on the `"loyalty"` stream, at the end of the command that brings the situation about:

- **The employer falls** (`employer_fell`). The retainer's employer is killed or turned to stone. An employer who is asleep or paralysed hasn't fallen. Each of that employer's retainers checks, but another character's retainers don't check.
- **Half the party has fallen** (`half_fallen`). Half or more of the members who began the battle are dead, paralysed, turned to stone, or asleep, which is how [the morale check for a side](#morale-incapacitated-means-dead-paralysed-petrified-or-asleep) counts the monsters. Every retainer checks, whoever employs them. This cause exists only in a battle.
- The members who began a battle are the ones who could act when it opened: a member who was dead, paralysed, turned to stone, or asleep then didn't begin it, and doesn't count toward half. So members who were down before a blow was struck never make the opening of a battle a cause, and only the fall of a member who began the battle counts toward half. A member who has left the party no longer counts either way. The retainers count themselves.
- In a battle a retainer checks once for each cause, however many employers fall or members follow. One fall can be both causes, and then a retainer checks for each. The record of who began the battle, which employers fell, and who has checked is [`BattleState.peril`][osrlib.crawl.battle.BattleState.peril], which a save includes, so a game saved and loaded in the middle of a battle neither repeats a check nor skips one.
- Outside a battle, an employer's death or petrification is checked with the command that causes it, whether the party is in town, exploring, or in an encounter.
- When several retainers check, the `employer_fell` checks come first and the `half_fallen` checks second, each in marching order. A retainer who fails the first makes no second.
- A retainer checks when they're alive, aren't deserting already, and can act. One who is asleep, paralysed, or turned to stone doesn't know what has happened. In a battle that retainer checks at the end of the first command after which they can act, unless the battle has ended or, for `employer_fell`, the employer stands again. Outside a battle that retainer makes no check, then or later.
- A retainer who is deserting when a cause arises has already fled from the danger. In a battle the cause counts as checked for them with no roll, so a referee who then keeps them with `SetRetainer` isn't overruled by a check for that cause in the same command or later in the battle. That holds whether the retainer deserts after a failed check or by a referee's ruling.
- A member a referee makes a retainer during a battle checks from then on. When the party had no retainer as the battle opened, the members who began it are the ones who can act when the first member becomes one.
- A retainer never makes a morale check. No rule in osrlib checks a party member's morale, and the tests verify that a battle with retainers in it rolls morale only for the monster groups.
- [`Ruleset.retainer_peril_checks`](#retainer_peril_checks-default-true) turns these checks off. A party that never has retainers makes no loyalty checks, so its save has no `"loyalty"` stream.

Each check's [`LoyaltyCheckedEvent`][osrlib.core.events.LoyaltyCheckedEvent] states its cause, and only the referee sees it.

Locked by `test_peril.py::TestTheEmployerFallsInABattle`, `TestHalfThePartyFalls`, `TestWhoChecks`, `TestARetainerNeverChecksMorale`, `TestOnTheGrid`, `TestOutsideABattle`, and `TestSavesAndReplays`.

### A referee or a trigger can call for a loyalty check

The SRD leaves "situations of unexpectedly great danger" to the referee, and osrlib's two causes can't cover every table's ruling. [`CheckLoyalty`][osrlib.crawl.commands.CheckLoyalty] rolls one retainer's check whenever a referee sends it:

- The referee can call for a check in town, while exploring, in an encounter, and in either kind of battle. The command is refused in `victory`, `left`, and `game_over`.
- Its `modifier`, from -12 to 12, is added to the loyalty score for that check alone, as [`check_loyalty`][osrlib.core.retainers.check_loyalty] reads a modifier. A check at -12 always fails, and one at 12 always passes.
- The session refuses the command for a member who isn't a retainer, for a dead retainer, and for one who is deserting already, and a refusal takes no draw. A retainer who is asleep, paralysed, or turned to stone can be made to check, because the referee has decided that they do.
- The check's cause is `ruling`. It's separate from the checks the session rolls itself, so it doesn't use up a retainer's check for a cause in a battle, and it rolls with [`Ruleset.retainer_peril_checks`](#retainer_peril_checks-default-true) turned off.
- A retainer who fails deserts, as [the next entry](#a-retainer-who-fails-a-loyalty-check-deserts) describes.
- An adventure's author can't know a retainer's id, so an authored `CheckLoyalty`, as a trigger's consequence or a quest's reward, addresses `@retainers`: every retainer who is alive and isn't deserting, in marching order. `validate_adventure` refuses any other address. With no such retainer, the consequence does nothing and records no note.

Locked by `test_check_loyalty.py`.

### A retainer who fails a loyalty check deserts

The SRD's Retainers page says of a check made in peril, "If the roll fails, the retainer will likely flee." osrlib takes the retainer out of the player's control and has them flee as [a frightened member flees](#a-frightened-member-flees):

- The session sets the record's [`deserting`][osrlib.crawl.party.RetainerRecord.deserting] and gives the retainer's orders to the referee. The players see a [`RetainerSetEvent`][osrlib.crawl.events.RetainerSetEvent] with the flag set and the check's cause, and a [`ControlChangedEvent`][osrlib.crawl.events.ControlChangedEvent] with the code `session.retainer.deserting` and the same cause. A retainer the referee already ran reports only the first. Neither event states the roll or the loyalty score, and only the referee sees the check's `LoyaltyCheckedEvent`. In [a game with no referee](#referee-default-present), the employer keeps the orders, so only the `RetainerSetEvent` is reported.
- In a battle of either kind, the only order the session accepts for a deserter is a retreat, whoever sends it, and a deserter who can't move may only hold. An abstract battle refuses every other declaration with `battle.declaration.member_deserting`. A tactical battle refuses a declared weapon, spell, scroll, or fighting withdrawal, a retreat from a deserter who can't move, and every action in the deserter's turn, with the same code, and the deserter may move and end their turn. A deserter who declared a spell or a scroll read before they began to desert drops it, as [a frightened member does](#a-frightened-member-flees), so they can run. The previews and [`EncounterView.can_hide`][osrlib.crawl.views.EncounterView.can_hide] and `can_back_stab` agree with the commands.
- A deserter who is also afraid is refused for the fear, with `battle.declaration.member_afraid`, since the fear's check comes first.
- In an encounter outside a battle, a deserter carries out no command, and the session refuses one with `session.command.member_deserting`. A frightened member may drop items, and a deserter may not, because what they carry leaves with them. For the same reason a deserter neither gives items nor is given them.
- A referee's commands still act on a deserter.
- While every player character is dead or turned to stone, none of these limits apply. The deserter takes orders as a retainer in service does, in a battle of either kind and out of one, and keeps the flag, as [When no player character stands, a deserter stays](#when-no-player-character-stands-a-deserter-stays) describes.
- A referee's `SetRetainer` with `deserting` set is a ruling that the retainer deserts. It rolls nothing, leaves the controller as it was, and binds the retainer the same way.
- A referee who rules that the retainer stays clears the flag with `SetRetainer` and returns the orders with [`GrantControl`][osrlib.crawl.commands.GrantControl], in a battle or out of one. A retainer kept this way has still made their check for the cause in this battle, and doesn't make it again, and the same goes for a cause that arose while they were deserting.
- In a battle, any player may send what the round needs from a deserter to close, though the deserter's controller is the referee. An abstract battle's [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] needs a declaration for every member in [`EncounterView.declarers`][osrlib.crawl.views.EncounterView.declarers], and a tactical round stays open until the deserter's turn ends. So [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission] allows the deserter's own entry in a `ResolveBattleRound` or a [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound], and an [`EndTacticalTurn`][osrlib.crawl.commands.EndTacticalTurn]. It refuses every other order to them with `party.control.deserting`: a [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant], because a player could walk the deserter to the enemy, and a round in which another member names the deserter in `replacement_id`, because the trade could put the deserter in the front rank. The referee gives those orders. In [a game with no referee](#referee-default-present), the employer's player gives every order.

Locked by `test_desertion.py::TestAFailedCheck`, `TestADeserterInABattle`, `TestADeserterOnTheGrid`, `TestADoorOnTheGrid`, `TestADeserterInAnEncounter`, and `TestTheRefereeRulesOtherwise`, and by `test_tactical_fleeing_declarations.py::TestADeserterDropsTheirCast` and `test_command_permission.py::TestADeserterInABattle`.

### A deserter leaves when no encounter is open

The SRD says a retainer who fails "will likely flee", and doesn't say when they're gone or what they take. In osrlib a deserter leaves the party at the end of the first accepted command after which the session is in town or exploring, which are the modes [`RemoveMember`][osrlib.crawl.commands.RemoveMember] is legal in:

- A retainer who fails a check in town or while exploring leaves with the command that rolled it. So does one a referee sets deserting there with `SetRetainer`.
- A retainer who fails in an encounter or a battle stays in the party until the encounter ends, and leaves with the command that ends it. That includes an encounter with no battle, such as a parley or a pursuit: the encounter's state counts the party's members, so nobody leaves in the middle of one.
- The deserter leaves through the path `RemoveMember` uses, so their id is retired and everything the session tracked about them goes. The [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] has the `reason` `deserted`. Several deserters leave in marching order.
- The deserter takes everything they carry, except what the adventure depends on, which is what `RemoveMember` refuses to let leave the game. Those items pass to the first other member in marching order who can act, or to the first who is neither dead nor turned to stone when nobody can act. A companion the referee controls gets them only when nobody else stands, because the players don't see that pack and the item would vanish from their sight. The hand-over comes with an [`ItemsGivenEvent`][osrlib.crawl.events.ItemsGivenEvent]. A burning light source among them arrives burning. The hand-over is part of the one removal path, so a deserter of any kind gets it the same way. A member who leaves in good order hands over more, as [Companions: leaving](#companions-leaving) describes.
- A deserter who leaves with [`owed_cp`][osrlib.crawl.party.RetainerRecord.owed_cp] above 0 lowers their employer's reputation by 1, as [the reputation entry](#a-bad-reputation-is-a-count-of-the-retainers-who-left-unpaid) states.
- A deserter who carries the party's only light takes it. The party is told with the `exploration.light.left_party` event, and plays on in the dark.
- A deserter who dies before they leave never leaves. The body stays in the party with its record, as any dead member's does.
- A deserter who can't move, because they're asleep, paralysed, turned to stone, or caught in a *web*, leaves at the end of the first command after which they can move. It's the test a battle uses to let a deserter hold instead of retreat.
- While no player character stands, no deserter leaves, as [the next entry](#when-no-player-character-stands-a-deserter-stays) describes.
- Deserters stay in the party while the mode is `game_over`, `victory`, or `left`.

Locked by `test_desertion.py::TestTheDeparture`, `TestWhatTheAdventureDependsOn`, `TestThePartysOnlyLight`, `TestWhoCantLeave`, and `TestADeserterLeftUnpaid`, and by `test_party_lifecycle.py::TestTheHandOverStaysInThePlayersSight` and `test_check_loyalty.py::test_fuzzed_sequences_with_retainers_never_raise_and_round_trip`.

### When no player character stands, a deserter stays

The SRD says a retainer who fails a check in peril "will likely flee", and that "Retainers are NPCs hired to accompany a character on adventures". It doesn't say what they do once the last player character is dead. If they left, the players would have nobody to play while somebody in the party could still go on. A member stands when they're neither dead nor turned to stone, and osrlib rules for a party in which no player character stands:

- A retainer still checks loyalty for the same causes, with the same dice, and one who fails is still marked as deserting. But they don't leave, whoever else stands, a companion included.
- The deserter takes orders as a retainer in service does. The session doesn't refuse them a command in an encounter, a declaration in an abstract battle, or an action in a tactical one, so they can fight a battle to its end. Fear still binds them, as it binds anyone.
- Who gives the orders doesn't change. At a table with no referee, that's the player of the employer, who is dead. At a table with a referee, the referee gives them, as [A retainer who fails a loyalty check deserts](#a-retainer-who-fails-a-loyalty-check-deserts) describes.
- The players can promote anyone who stands, as [Dismissing a retainer and promoting one](#dismissing-a-retainer-and-promoting-one) describes. That ends the desertion of the member they promote.
- Once a player character stands, by a promotion, an enrolment, or a spell, the rules for a deserter apply again. When no encounter is open, each deserter who can move leaves at the end of the command that brought the player character.
- Pay still treats the retainer as deserting. They earn no wage and no share, `SettleRetainers` passes them by, and `DismissRetainer` refuses them.
- A party in which nobody at all stands has lost the game, [whatever play took the last one](#a-party-turned-wholly-to-stone-has-fallen). So a retainer who is the last one standing and quits at a `SettleRetainers` ends it, and the players can promote them first.

While one player character stands, a dead character's retainer can fail the check that their employer's death causes and leave before the dead character's player can promote them. The desertion stands, and that player [enrols a new character in town](#when-characters-die-a-new-player-character-in-town).

Locked by `test_party_lifecycle.py::TestALoneDeserter`, `TestWhoSendsTheOrders`, `test_a_lone_deserter_uses_a_feature_in_an_encounter`, `test_a_lone_deserter_parleys`, `test_a_lone_deserter_fights_a_battle_to_its_end`, `test_a_lone_deserter_fights_a_tactical_battle_to_its_end`, `test_the_flag_binds_the_deserter_again_when_a_player_character_stands`, and `test_a_dismissal_and_an_offer_keep_their_rules_for_a_lone_deserter`.

### What a departing member takes earns no experience

[The treasure award](#who-earns-xp-for-a-trip) depends on the gain since the party set out. The SRD's Awarding XP page counts "Treasure that PCs bring back from an adventure", and doesn't say what happens to treasure a member takes away when they leave the party. osrlib's rulings:

- When the party enters the dungeon, osrlib records the value of each member's coins and valuables in [`GameSession.treasure_baselines_cp`][osrlib.crawl.session.GameSession.treasure_baselines_cp]. For a newcomer who joins during the delve, the baseline is what they carry as they join. The treasure snapshot increases by the same amount. A retainer's [`treasure_baseline_cp`][osrlib.crawl.party.RetainerRecord.treasure_baseline_cp] contains a copy of their entry for the referee.
- A member's baseline doesn't grow with what they find, and it doesn't change when they become a retainer or a player character during the delve, so nothing a member found before they became a retainer counts as brought.
- When a member leaves for any reason, whether removed, deserting, quitting, dismissed, or leaving as a companion, the snapshot drops by the smaller of what they carry as they go and their baseline. A member who hands their goods to another member as they leave carries none of them out, so the hand-over changes no award, and what they brought goes to the recipient's baseline. Coin a member brought from town changes nobody's award, and the treasure they found and took is treasure the party lost, by which the award is smaller. A member removed with 500 gp they found earns the party nothing for it. A retainer who entered with 1,000 gp and deserts with it, while the others found 500 gp, leaves an award for 500 gp. One who brought 60 gp, found 350 gp, and deserts with all 410 gp makes the award 350 XP smaller.
- If the member returns with [`Rejoin`][osrlib.crawl.commands.Rejoin] before settlement, osrlib restores their baseline and adds back what it subtracted from the snapshot. A character who brought 60 gp and found 350 gp still brings the party 350 gp of treasure if they leave and return on that trip. On a later trip all 410 gp count as brought. Rejoining in town alone doesn't earn a share of a trip the character missed.
- A departure takes off no more than the member's baseline put into the snapshot, so the baselines never add up to more than the snapshot, and no departure takes it below zero. The exception is a referee's removal from the pack of a companion the referee controls of more than the companion brought. It lowers the snapshot by the whole value removed, as [Companions: treasure and the temple](#companions-treasure-and-the-temple) describes, so the snapshot can then fall short of the baselines and go below zero.
- A wage paid from a member's purse has already come off their baseline, because the coin they brought left with it, and wages never change the snapshot itself, as [A retainer's wage comes out of the party's purses each day](#a-retainers-wage-comes-out-of-the-partys-purses-each-day) explains.
- Coins aren't marked, so osrlib treats a member's brought value as spent or handed over before anything they found, as it does for a departure and a wage. When a member gives coins or valuables to another member, by `GiveItems`, `TakeItems`, a battle's `give_item`, or a hand-over as they leave, the value given moves from the giver's baseline to the recipient's, up to the giver's baseline, and the rest is found treasure. So coin a member brought and handed to someone who leaves with it changes no award. A member who leaves with the rest of their goods after handing over only what the adventure depends on, as a deserter and a retainer turned to stone do, is the exception: what they keep counts as what they brought first, and only the part of their baseline it can't cover moves with the item. So the coin a deserter brought and takes away still changes no award, and when the item itself was brought, the found treasure the member takes with it counts as brought, and as much of the item's value counts as found. A member who gave away what they brought and then leaves with coin the others found takes the found coin out of the award, and dropped coin that another member picks up counts as found.
- The award never goes below zero, as for any loss of treasure.
- With `xp_award_timing` set to `immediate`, the experience for treasure was paid when the party got it, and a departure takes none of it back, as dropping treasure takes none back.
- Saves from schema 6 onward record every member's baseline in `party_state.expedition.treasure_baselines_cp` when the trip has a treasure snapshot. Schema 5 saves omit baselines the engine can infer. Saves from osrlib 2.34.0 and earlier omit all of them.
- To infer baselines, [`migrate_5_to_6`][osrlib.persistence.migrate_5_to_6] starts with each retainer's recorded `treasure_baseline_cp` when available. For the other members, it uses the value of their coins and valuables at load time. If either group exceeds the available amount, the migration scales that group's values down proportionally and rounds each down to whole copper pieces. It treats a negative snapshot from a 2.34.0 removal as zero for this calculation. Explicit baselines in the save take precedence.

Locked by `test_treasure_baselines.py`, `test_desertion.py::TestTreasure`, `TestTheTreasureBaseline`, and `TestTreasureUnderImmediateTiming`, `test_remove_member.py::TestTreasure`, `test_retainer_pay.py::TestWages::test_wages_paid_out_of_found_treasure_survive_a_desertion`, and the invariant that `test_check_loyalty.py::test_fuzzed_sequences_with_retainers_never_raise_and_round_trip` checks after every accepted command.

### A retainer's wage comes out of the party's purses each day

The Retainers page says retainers "will usually want a guaranteed fee (per day or per adventure)", and its example is "a fee of 1gp per day plus a half share of treasure". osrlib pays the fee per day. osrlib doesn't model a retainer's private money, so everything a retainer carries is the party's, and the wage leaves the party when it's paid. osrlib's rulings:

- The wage is paid at each day boundary, the moment the session uses up the day's food and water, after the [`ProvisionsEvent`][osrlib.crawl.events.ProvisionsEvent]s. Every way time passes goes through that moment, so a day of [`Rest`][osrlib.crawl.commands.Rest], a [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers], an [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime], travel, and a battle's rounds each pay once for each boundary they cross, and the wage is due in town too.
- Each retainer in service whose `wage_cp_per_day` is above 0 is paid, in marching order. A retainer in service is neither dead, turned to stone, nor deserting. A statue is stone with their pack, as the dead are without one, so neither earns a wage. A retainer who is asleep or paralysed is still in service and earns the wage.
- The wage comes from the employer's purse first, then from the other members' purses in marching order, the dead and the retainers included, the retainer's own purse among them. The employer pays first even when dead, so a dead employer's coins keep their retainers paid. A companion the referee controls pays nothing, because the players don't see their purse, as at the temple ([Companions: treasure and the temple](#companions-treasure-and-the-temple)). The same purses pay the settlement and a dismissal.
- A purse pays in copper pieces, exactly: it spends its smallest coins first and takes its change as the fewest coins, as a [`RemoveCoins`][osrlib.crawl.commands.RemoveCoins] with `value_cp` does. The party pays a temple fee in whole gold pieces, but a purse of silver can pay a wage of 1 gp a day for each level.
- What the purses can't pay is added to the retainer's [`owed_cp`][osrlib.crawl.party.RetainerRecord.owed_cp]. A [`WagePaidEvent`][osrlib.crawl.events.WagePaidEvent] says who paid how much and what is owed now, with the code `session.retainer.wage_owed` when anything of the day's wage went unpaid.
- Wages don't reduce the experience for treasure. The session leaves the treasure snapshot alone when it pays a wage during an adventure, keeps a running total of the wages paid since the party left town in [`GameSession.adventure_wages_cp`][osrlib.crawl.session.GameSession.adventure_wages_cp], and adds the total back when it works out the treasure gain, for the return award and for the shares. So the gain is what the party's coins and valuables are worth now, less the snapshot, plus the wages paid. A save records the total in `party_state.expedition.wages_cp` while the trip is open, even when the total is zero.
- A wage paid from a member's purse, a retainer's or anyone else's, lowers what that member brought on the delve, their entry in [`GameSession.treasure_baselines_cp`][osrlib.crawl.session.GameSession.treasure_baselines_cp], by the same amount, because the coin they brought has left with the wage. A member who leaves later takes off the snapshot only what remains of it.
- A deserting retainer earns no wage, and what they were owed goes with them when they leave, after it costs their employer reputation.
- The SRD's upkeep, "food and lodgings", is the food and water that every member uses up. Lodging has no price in the SRD and isn't charged.

Locked by `test_retainer_pay.py::TestWages`, `TestWagesAndTheAward`, and `TestOutOfService::test_a_statue_earns_no_wage`.

### A retainer's share of treasure falls due when the trip ends

The SRD's Retainers page says “Fractional shares of treasure are calculated by dividing the treasure by the total number of shares”. Five PCs and a half-share retainer split 2,750 gp into 500 gp per PC and 250 gp for the retainer.

- When [the trip ends](#when-the-party-returns-to-safety), the engine uses the same treasure gain as for [the return award](#who-earns-xp-for-a-trip), in copper pieces before rounding. This applies under either XP timing, including when the party wins in a dungeon.
- Only members who went on the trip count. Each living player character has 100 shares and each retainer in service has their [`treasure_share_pct`][osrlib.crawl.party.RetainerRecord.treasure_share_pct]. Companions, the dead, and retainers who are petrified or deserting have none.
- After any XP award, the engine adds each retainer's `gain_cp * treasure_share_pct // total_shares` to `owed_cp` and records it in `adventure_share_cp`. On a map, `adventure_share_cp` also includes any earlier shares the party has yet to settle. Only the new share increases `owed_cp`. A positive share produces a [`TreasureShareDueEvent`][osrlib.crawl.events.TreasureShareDueEvent]. The party decides how to divide the rest.
- Each retainer in service who took part becomes unsettled even if the gain was zero. [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] pays what the party can afford and checks loyalty in town. An ordinary town placement leaves the trip open, so the shares aren't due yet.

Locked by `test_retainer_pay.py::TestShares`, whose `test_the_srd_s_worked_example_five_player_characters_and_a_half_share_split_2750_gp` locks the SRD's example.

### The settlement after an adventure pays the retainers and rolls their loyalty

The page makes a loyalty check "After an adventure", and says that a retainer who fails "will not work for the PC again". Its loyalty adjustments are "granting generous treasure rewards may increase loyalty" and "lack of treasure may decrease loyalty". [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] is that moment, and these are osrlib's rulings:

- The party can settle with retainers in town or on the road. In town, sell gems and jewellery first so the party has coin to pay the shares. A party can win or leave with retainers still unsettled. Until it settles with every retainer in service, `SetOut`, `Travel`, `EnterTown`, and [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] can return `town.retainers.unsettled`, even if the trip earned nothing.
- A retainer out of service is settled as the dead are: one who died, was turned to stone, or started deserting since the return holds nobody back, takes no pay and no bonus, and the settlement clears their flag without a check. A bonus to one is refused with `town.retainers.retainer_dead`, `town.retainers.retainer_deserting`, or `town.retainers.retainer_petrified`. A statue can't quit, because it can't walk away, and a deserter who can't walk away yet leaves only by [the rules for deserters](#a-deserter-leaves-when-no-encounter-is-open).
- It pays what is owed to every retainer in service first, in marching order, from the purses as a wage is paid, and then each bonus. Too little coin isn't refused: the settlement pays what it can and the rest stays owed. A bonus is refused when the purses can't cover it on top of everything owed, with `town.retainers.bonus_unaffordable`.
- For each unsettled retainer, a retainer still owed pay loses 1 loyalty, and one paid a bonus at least as large as the larger of their share for the adventure, `adventure_share_cp`, and one day's wage gains 1, to at most 12. The day's wage is the floor so that a tip after an adventure that brought nothing home doesn't buy loyalty, and when the share and the wage are both 0, any bonus is enough. [`RetainerView.loyalty_bonus_cp`][osrlib.crawl.views.RetainerView.loyalty_bonus_cp] states the amount. The changes come before the check, have referee visibility, and apply whether or not [`retainer_adventure_checks`](#retainer_adventure_checks-default-true) is on.
- Then the session rolls each unsettled retainer's check on the `"loyalty"` stream, in marching order. A retainer who fails quits: they leave in town with their mundane gear, and the coins, valuables, and magic items they carried pass to their employer, dead or alive, or, when the employer is turned to stone, to the first other member who isn't. The players learn of it from a [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] with the reason `quit`. A retainer who quits while owed pay lowers the employer's reputation, as [A bad reputation is a count of the retainers who left unpaid](#a-bad-reputation-is-a-count-of-the-retainers-who-left-unpaid) describes. A quitter leaves even when they're the last member standing, because a quit isn't a command that a refusal could stop.
- The settlement is also how the party pays wages that fell due in town, with no adventure: a settlement with something owed and nobody unsettled pays and rolls nothing. One with nothing owed, nobody unsettled, and no bonus is refused with `town.retainers.nothing_to_settle`, and creates no stream.

Locked by `test_retainer_pay.py::TestSettling`, `TestSettlementRefusals`, `TestTheLoyaltyBonus`, `TestOutOfService`, `TestQuitting`, and `TestTheDungeonWaitsForTheSettlement`.

### Dismissing a retainer and promoting one

The SRD says retainers "will not continue working for a PC if treated poorly" and has no rule for letting one go or for taking one over. osrlib's rulings:

- [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer], in town, pays what is owed from the purses as the settlement does, and the retainer leaves as a quitter does: with their mundane gear, and their coins, valuables, and magic items to the employer. Pay left unpaid costs the employer 1 reputation. A dismissal rolls no check, an unsettled retainer can be dismissed, and a living retainer who can't act can be dismissed. The session refuses to dismiss a dead retainer, a deserting one, or the last member standing.
- A retainer turned to stone can be dismissed, and the party parts with the statue. It's paid nothing, because the coin would leave the game in its purse, it keeps everything it carries, and the employer's reputation doesn't change. A statue that carries an item the adventure depends on can't be dismissed, with `party.remove.carries_quest_item`, as `RemoveMember` refuses.
- [`PromoteRetainer`][osrlib.crawl.commands.PromoteRetainer], in town, on the road, or while exploring, makes the retainer of a dead employer a player character, who gives their own orders and takes full shares from then on. While a player character stands, a deserting retainer can't be promoted. The record goes with the promotion, so the pay owed and the unsettled flag go with it, and the promotion costs nobody reputation: the retainer hasn't left, and what they carry is the party's from then on. That holds for a dead employer, and for an employer turned to stone, whose debt lapses too, so they owe nothing if a spell brings them back. A dead or petrified retainer can be promoted, and becomes a dead or petrified player character whom a spell can bring back.
- While every player character is dead or turned to stone, `PromoteRetainer` accepts any other member who stands: a retainer, deserting or not and whether or not their employer is dead, or a companion. The promotion is then the one a referee's [`MakePlayerCharacter`][osrlib.crawl.commands.MakePlayerCharacter] makes. A companion whose sheet the players couldn't see becomes a player character with a sheet they can, and [`PlayerView.promote_rejections`][osrlib.crawl.views.PlayerView.promote_rejections] answers for that companion before the promotion without telling the players anything new.

Locked by `test_retainer_pay.py::TestDismissal`, `TestOutOfService`, and `TestPromotion`, and by `test_party_lifecycle.py::TestWhoCanBePromoted`.

### When characters die: leaving a member behind

The SRD says a character "reduced to 0 hit points or less is killed", and doesn't say what the party does with the body. The body stays in the party until somebody takes it out. At a table with a referee, `RemoveMember` does. The players do it themselves, in town, with [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind]. osrlib's rulings:

- The command takes out a player character, a retainer, or a companion who is dead or turned to stone. A standing player character can stay in town for as long as the players choose. It refuses a retainer or a companion who stands, because `DismissRetainer` lets a retainer go and the adventure decides when a companion parts from the party.
- A player character has to stand afterwards, so the players promote or enrol somebody before they leave their last one behind.
- A member who employs a retainer in the party stays until the retainers are promoted, dismissed, or left behind themselves. `RemoveMember` takes the retainers along, and a player who only means to leave a body shouldn't lose a living retainer by it.
- An item any unfinished adventure needs passes to another member who stands, chosen [as for a deserter](#a-deserter-leaves-when-no-encounter-is-open), so never into a pack the players can't see while a member whose pack they can see stands. It passes from a statue too, though nobody can take anything else from one. The member keeps everything else in town. [`TakeItems`][osrlib.crawl.commands.TakeItems] takes gear and coins from a dead member first, and a player character who is retiring gives theirs away with [`GiveItems`][osrlib.crawl.commands.GiveItems].
- Leaving a retainer in town neither pays them nor changes anyone's reputation. The debt stays with the retainer. If the employer is away too, they return first or both return together. A retainer whose employer is gone for good or is no longer a player character returns as a player character with no pay due.
- A companion the member controlled passes to another player character, as [Retainers leave with their employer](#retainers-leave-with-their-employer-and-a-leaving-members-companions-pass-on) describes.
- The command orders the member it takes out, so their player sends it, for a dead character too. The employer's player sends it for a dead retainer. A dead companion whom the referee controls is the referee's to leave behind. With [no referee](#referee-default-present), a player controls every companion, so the players can leave each one behind.
- The [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] has the reason `left_behind`, or `retired` for a player character who stands.

Locked by `test_party_lifecycle.py::TestLeaveBehind`, and by `TestWhoSendsTheOrders::test_who_leaves_a_dead_companion_behind` and `test_a_dead_retainer_is_their_employer_s_player_s_to_leave` there.

### Rest and effects while a character stays in town

The SRD's Damage, Healing, and Death page says “For each full day of complete rest, a character or monster recovers 1d3 hit points.” The Mummy page says “natural healing is ten times slower.” How time passes for a character left in town is osrlib's ruling.

- [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind] records the character, their effects, town and round of departure in [`PartyState.away`][osrlib.crawl.states.PartyState.away]. A character waiting on the current map can [rejoin][osrlib.crawl.commands.Rejoin] only in that town. A character waiting off the map can rejoin in any town. The character returns under the same ID at the back of the marching order.
- The party's clock measures the absence. The game resolves it on return, without advancing the clock again. Each full day of rest allows natural healing up to maximum HP, subject to effects such as mummy rot. Damage restarts the count from the round it lands. To bound the work for a long absence, osrlib counts at most 3,650 days of healing.
- The town supplies food and water when a new day begins. A character who returns standing clears deprivation then without using provisions. One turn of rest clears dungeon fatigue, three clear exhaustion, and a full day clears the marching penalty. A full day away counts as sleep for spell preparation once the party has slept at least once.
- Petrification prevents rest and suspends other effects until the character is flesh again. Effects otherwise run for the full absence. A lethal poison kills on the round it comes due. The time for *raise dead* counts from that round. A dead character can rejoin but stays dead.

Locked by `test_away.py::TestTheRecord`, `TestTheTimeAway`, and `TestWhoTheyComeBackAs`.

### Continuing with characters in town after a party falls

osrlib rules that a [fallen party](#a-newcomer-can-rescue-a-fallen-party-but-cant-replace-it) needn't end the campaign if a player character who stayed in town can still stand. [`CarryOn`][osrlib.crawl.commands.CarryOn] lets those characters continue without rescuing the fallen.

- Only characters already away can take over. While the party is fallen, `LeaveBehind` removes a member permanently, so a newcomer who joins a rescue can't leave with the party's gold and then take over.
- In `game_over`, `victory`, or `left`, the players choose up to 100 characters in marching order. At least one must return as a standing player character after [the time away](#rest-and-effects-while-a-character-stays-in-town). The adventure's `max_size` doesn't apply. Those omitted stay in town and can rejoin later.
- The fallen party loses its open trip without payment. Every member, including statues and rescuers, leaves for good with their belongings. Items an unfinished adventure needs join the pile on the dungeon cell or hex where the party fell. In town they pass to the first standing player character in the chosen order.
- `CarryOn` clears `fallen` without changing the ending. Characters waiting on the current map must be in the same town. The new party starts there, or in the home town if everyone waited off the map. [`Campaign.close`][osrlib.crawl.campaign.Campaign.close] refuses to end a campaign while somebody can carry on. After `CarryOn`, a run that ended in `game_over` still counts as `fallen` in the history.

Locked by `test_away.py::TestCarryOn`, `test_travel.py::test_a_new_party_goes_back_for_the_key_on_the_hex_where_the_old_one_fell`, and `test_campaign.py::test_who_stayed_in_town_carries_on_and_goes_back_for_what_the_dead_carried`.

### When characters die: a new player character in town

The SRD's Party Organisation page expects characters to join a game that has started: "As new PCs join play, the experience levels of the characters in the party may diverge." It doesn't say where they come from. In osrlib a player finds one in town, with two commands, and needs no referee:

- [`RollRecruit`][osrlib.crawl.commands.RollRecruit] takes a day, as a search for retainers does, and costs no fee. It rolls six ability scores by the ruleset's [`ability_score_method`][osrlib.core.ruleset.Ruleset.ability_score_method].
- The recruit waits in town until somebody enrols them or rolls another, whatever the party does in between. One waits at a time. The Creating a Character page says that with very poor scores "the referee may allow you to discard the character and start again". With no referee to ask, the player may always roll again, and each roll costs a day.
- [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit] takes the choices that the Creating a Character page gives the player: the name, class, alignment, trade of ability points, starting spell book, and extra languages, by the rules that [`create_character`][osrlib.core.character.create_character] applies. A spell the adventure adds can be in the spell book. A normal human, at level 0, and a class of your own can't be enrolled.
- The new member is a 1st-level player character with no experience, whatever the level of the others, at the back of the marching order. The session rolls their hit points and their 3d6 × 10 gold pieces. They buy their gear in town, or get it from other members where the town has no outfitter.
- A magic-user or an elf arrives with their starting spell memorized, in its normal form, as a [generated character](#generated-parties-spells-already-memorized) does, so they can cast it on the first day. The SRD has a caster memorize spells after a night's sleep, and the recruit has spent at least a day in town.
- An adventure's [`PartySpec.max_size`][osrlib.crawl.adventure.PartySpec.max_size] is the most player characters that enrolment can bring the party to. The session refuses both commands while the party has that many living ones. A character turned to stone counts as living, because a spell can bring them back. Retainers and companions don't count, and an adventure that gives no number sets no limit. The same limit applies to `Rejoin` for a living player character.
- A party with no player character standing can enrol one in town, while a retainer or a companion stands. A [fallen party](#a-newcomer-can-rescue-a-fallen-party-but-cant-replace-it) brought to town can enrol someone to help with a rescue. The recruit can't take over.
- The [`MemberAddedEvent`][osrlib.crawl.events.MemberAddedEvent] has the new member's id. A [`MemberJoinedPattern`][osrlib.crawl.triggers.MemberJoinedPattern] hears the enrolment, as it hears a hire, so a trigger meant for one person names them in `character_ref`, and one meant for a kind of member gives the `kind`.
- A refused command takes no time and draws nothing.

Locked by `test_party_lifecycle.py::TestRollRecruit`, `TestEnrolRecruit`, `TestThePartysSize`, `TestTheRecruitView`, and `TestSaves`.

### Normal humans: the level-0 class and the class choice

The SRD's Normal Human page describes "Non-adventuring humans without a character class", and the Retainers page says "Retainers can be of any class (including normal humans—effectively of level 0)" and "When a normal human (i.e. a retainer of level 0 with no character class) gains XP, they must choose an adventuring character class". osrlib compiles the class `normal_human` and adds [`ChooseClass`][osrlib.crawl.commands.ChooseClass], with these rulings:

- **The class.** The THAC0 of 20 [-1] and the saving throws D14 W15 P16 B17 S18 come from the Normal Human page and the NH rows of the Combat Tables page, and the compiler checks that the two pages agree. The page's "½ (2hp)" Hit Dice is a d4, the "½ (roll 1d4)" of the Game Statistics page. The page doesn't say which armour and weapons a normal human may use, which languages they speak, or whether Constitution adjusts their hit points. osrlib's rulings, recorded in the class's overrides, fill these in. A normal human may use any armour, shield, and weapon, as a sailor among the specialists is "typically being equipped with a sword, shield, and leather armour". They speak Common, the tongue the Languages page says characters "typically" speak, and the alignment language every character has. Constitution adjusts their hit points, as the Ability Scores page applies it "when rolling a character’s hit points". The class has no prime requisite, no experience table, and no title.
- **Level 0.** A normal human is level 0 and no other level, and every other built-in class starts at level 1. A class whose one level is level 0 is a level-0 class, so a custom class can be one too. A level-0 class can't have a `divine_magic`, `arcane_magic`, `turn_undead`, or `scroll_use` ability, a spell slot, or thief skills, because the rules for spells, turning, scrolls, and thief skills read the character's level from 1, and a class document, a party document, or a save with such a class is refused when it loads. A level drain kills a normal human, who has no level to lose. A normal human counts as 1 Hit Die against a spell that spends a budget of Hit Dice, as the *sleep* page says to "Treat monsters with less than 1 HD as having 1 HD".
- **Experience.** A normal human gains experience as any member does, and as a retainer keeps their percentage of each award. They keep it all at level 0.
- **When the choice opens.** The choice opens with a normal human's first point of experience. The session blocks nothing while the choice waits: the party can go into a dungeon with a normal human who hasn't chosen, and the player can choose in town or while exploring. Outside a battle or an encounter is osrlib's reading of a choice made "after gaining XP on an adventure".
- **The classes.** A normal human may take any built-in class of their race, so a human takes the cleric, the fighter, the magic-user, or the thief. The dwarf, the elf, and the halfling are races as well as classes, and the session refuses them with `creation.class.race_mismatch`. A class's minimum scores still apply, and a prime requisite sets no minimum. A magic-user's starting spell book comes with the command, as it does at character creation.
- **What the new character keeps.** The character keeps their name, ability scores, alignment, languages, gear, and experience, and becomes level 1. Experience past the second level's threshold stops one point short of it, so one award never raises a character more than one level. The session rolls the new class's first-level hit die, with the ruleset's re-roll and maximum options, on the `advancement` stream, and the character's maximum and current hit points rise by however much the roll beats the old maximum. A lower roll takes nothing away.
- **Gear the new class can't use.** Equipped gear the new class can't use goes to the pack, and a magic item's worn effects end. A worn item whose curse has been revealed can't come off, so the session refuses a class that couldn't wear it with `items.curse.stuck`.
- **Companions.** An adventure writes a normal human companion, such as a guide or someone the party escorts, as a [`CharacterSpec`][osrlib.crawl.adventure.CharacterSpec] with the class `normal_human` and level 0. Whoever controls the companion sends `ChooseClass`. While the referee controls them, the players' view has no entry for them in `PlayerView.class_choice_rejections`, and the `ClassChosenEvent` goes to the referee alone, as every event that states a hidden sheet does. The players see the change in the companion's [`CompanionView`][osrlib.crawl.views.CompanionView]: the class the author wrote in `appears_as` while there is one, which the choice leaves in place, and the new class otherwise. The view shows what the companion wears and holds, so gear the new class can't use visibly leaves their hands, and an author's disguise doesn't hide that: a companion shown as a fighter who takes the magic-user class takes off their armour and shield in front of the party. A joining line names no level for a normal human, whose level is 0.
- **Hiring.** An adventure names a normal human for hire at level 0, as [`RetainerCandidate`][osrlib.crawl.adventure.RetainerCandidate] describes, and the session's search never rolls one. A normal human asks 5 sp a day, half the 1st-level rate, which becomes the wage in their retainer record that the day's pay and the settlement use, as the Retainers page says "those employed for unskilled tasks will have lower demands", and the generous mark for the fee is 1 gp. A normal human comes with a dagger and the standard supplies, and a normal human that [`generate_npc_adventurer`][osrlib.core.npc.generate_npc_adventurer] builds with no name is named "Normal Human". A retainer who takes a class keeps the terms they were hired on, wage included, until a referee's `SetRetainer` changes them.

Locked by `test_normal_humans.py::TestTheClassAgainstTheSrd`, `TestLevelZero`, `TestCustomLevelZeroClasses`, `TestCompanions`, `TestFighting`, `TestTheKernel`, `TestTheCommand`, `TestRefusals`, and `TestHiring`.

### Companions: the people an adventure writes

The SRD has rules for a retainer the party hires and none for anyone else who travels with a party, such as a freed prisoner, a guide, or a person the party escorts. osrlib lets an adventure write such a person as a [`CharacterSpec`][osrlib.crawl.adventure.CharacterSpec] in [`Adventure.characters`][osrlib.crawl.adventure.Adventure.characters], and [`JoinParty`][osrlib.crawl.commands.JoinParty] adds them to the party as a companion. osrlib's rulings:

- A character's class is one of the seven classes that [`generate_npc_adventurer`][osrlib.core.npc.generate_npc_adventurer] builds, and their level is one the class has. `validate_adventure` refuses any other, with an id that isn't unique, a class the players see that isn't a class, an item that's in neither the equipment catalog nor the magic-item catalog, and an id that starts with `@`, which marks a party selector.
- The session rolls whatever the author doesn't state on the `"npc_party"` stream, in the order `generate_npc_adventurer` draws: a d6 for the alignment, 3d6 for each of the six ability scores, the hit dice, and a spell caster's spells. Stated scores and a stated alignment take the place of their draws. The session always rolls the hit dice and then replaces the total with stated hit points, so stating them changes no other draw.
- A character with no gear stated has the basic kit of their class. Stated gear is one lot of each mundane item id in the list, and one item for each magic item id (see [Companions: magic items and authored consequences](#companions-magic-items-and-authored-consequences)). Going through the list in order, the character wears the first suit of armour and the first shield their class allows, and holds each weapon their class allows while their hands have room: a two-handed weapon takes both hands, any other weapon one, and a shield one. So a shield listed after a two-handed weapon goes in the pack, and a two-handed weapon listed after a shield does too. Everything else is in the pack. An empty list is a character who carries nothing.
- A character joins once in a game. The session records the member id each character joined as, and refuses a second `JoinParty` for the same character with `party.join.already_joined`: while they're in the party, after they've left, after they've died, and after a referee has removed them. An adventure that wants the same person back writes a second character.
- A character joins in town or while the party explores. An encounter's monsters aren't members, so an adventure that frees a prisoner written as a monster ends the encounter and then has the character join, as two consequences of one trigger. A `JoinParty` an adventure issues while an encounter is open waits for the encounter to close, as [Commands that wait for combat to end](#commands-that-wait-for-combat-to-end) describes.
- Each entry in `adventure_state.joined_characters` maps one of this adventure's characters to a distinct member ID. For a member who has left, `load_game` checks that the ID has the form `character-NNNN` and its number doesn't exceed the party's character counter.
- A companion takes the next ID from the party's counter, as for [`AddMember`][osrlib.crawl.commands.AddMember], and joins at the back of the marching order. If the companion travels to another adventure, [`CompanionRecord.appears_as`][osrlib.crawl.party.CompanionRecord.appears_as] preserves their disguise.
- A refused `JoinParty` creates no stream, takes no draw, and changes nothing.

Locked by `test_companions.py::TestTheCharacterSpec`, `test_companions.py::TestValidateAdventure`, `test_companions.py::TestJoinParty`, `test_companions.py::TestTheAuthorsScenario`, and `test_companions.py::test_a_refusal_never_creates_the_stream_a_join_would_use`.

### Companions: magic items and authored consequences

An author can give a companion a magic item in [`CharacterSpec.item_ids`][osrlib.crawl.adventure.CharacterSpec.item_ids], and can name the companion by their `CharacterSpec.id` in a consequence or a reward.

- A magic item is made when the companion joins, as a grant makes one, with its rolls on the `"treasure"` stream. It arrives identified, so a cursed item's curse is revealed, as it is whenever an item is identified.
- The companion wears or holds magic armour, shields, weapons, and staves by the rules for mundane gear. Rings, wands, rods, and other items stay in the pack.
- The players see what a companion the referee controls wears and wields, so magic arms show their true names there, such as "Sword -1, Cursed", because they arrive identified. The pack stays hidden.
- A consequence that names a companion reaches them whoever controls them, so an author can put goods in a pack the players don't see. When the companion isn't in the party, the consequence is dropped with a note.

Locked by `test_companion_magic_items.py` and `test_companion_secrets_and_removals.py`.

### Companions: leaving

[`LeaveParty`][osrlib.crawl.commands.LeaveParty] takes a companion out of the party the way [`RemoveMember`][osrlib.crawl.commands.RemoveMember] takes any member out, and its [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] has the reason `left`. The SRD has no rule for what a person who walks away takes with them. Every departure goes through one removal path, and the reason decides what stays with the party:

- A member who leaves in good order keeps their own gear, the mundane equipment they wear, hold, and carry, and hands over what they carried for the party. That's a companion who left (`left`), and a retainer who quit (`quit`) or was dismissed (`dismissed`). Their coins, their gems and jewellery, their magic items, and any item the adventure depends on pass to the member the command chooses, as a `GiveItems` of them would. For `LeaveParty` that's the first other member in marching order who can act, or the first who is neither dead nor turned to stone when nobody can act. The event names that member in `given_to`, and an [`ItemsGivenEvent`][osrlib.crawl.events.ItemsGivenEvent] before it lists what changed hands, when anything did.
- A deserter (`deserted`) takes everything except an item the adventure depends on, which passes to another member who stands, as [A deserter leaves when no encounter is open](#a-deserter-leaves-when-no-encounter-is-open) describes. The event's `given_to` stays `None`. The same goes for a member the players leave behind (`left_behind`) or retire (`retired`) with `LeaveBehind`.
- A referee's `RemoveMember` (`removed`) hands everything to the member its `give_to` names, or takes it all out of the game without one, as it always has.
- Only the part the member brought on the delve comes off the treasure snapshot. If they [return before settlement](#what-a-departing-member-takes-earns-no-experience), the treasure they found still counts toward the award.
- [`CarryOn`][osrlib.crawl.commands.CarryOn] reports `left_behind` for each member of the fallen party. [Only items an unfinished adventure needs survive](#continuing-with-characters-in-town-after-a-party-falls).
- A companion leaves in town or while the party explores. A referee's `LeaveParty` during an encounter or a battle is refused with `session.command.wrong_mode`, so nobody leaves the field in the middle of a fight. One an adventure issues then waits for the encounter to close, as [Commands that wait for combat to end](#commands-that-wait-for-combat-to-end) describes.
- The command is for a character who is still a companion. The session refuses it with `party.leave.not_in_party` for a character who never joined or has already gone, and with `party.leave.not_companion` for one a referee has since made a retainer or a player character.
- The last member who can go on doesn't leave. The session refuses with `party.remove.last_standing`, as it does for `RemoveMember`.
- A dead companion can leave. The body goes, and the same goods stay with the party.

Locked by `test_companions.py::TestLeaveParty` and `test_desertion.py::TestWhatTheAdventureDependsOn`.

### Commands that wait for combat to end

An encounter uses the party and location it started with. A trigger or quest can still call for someone to join or leave, or for the party to return home, during the fight.

- The engine holds an authored [`JoinParty`][osrlib.crawl.commands.JoinParty], [`LeaveParty`][osrlib.crawl.commands.LeaveParty], or [`PlaceParty`][osrlib.crawl.commands.PlaceParty] with `ends_expedition=True`. An ordinary placement during combat still fails and the referee gets a note. A referee sending a command directly must wrap it in [`HoldUntilEncounterEnds`][osrlib.crawl.commands.HoldUntilEncounterEnds] to defer it.
- The referee sees [`CommandHeldEvent`][osrlib.crawl.events.CommandHeldEvent] and [`GameSession.held_commands`][osrlib.crawl.session.GameSession.held_commands]. A save preserves the list, and `load_game` refuses a nonempty list outside an encounter. Players see results only when the commands run.
- Held commands wait until no encounter is open. Escaping one group straight into another fight postpones them again. The command that ends the last encounter runs them in order before listeners see the events. If a quest reward ends the encounter, the held commands run before the next reward.
- The engine checks each held command when it runs and drops refusals with a referee note. If the party falls first, the engine drops the whole list with a note for each command.

Locked by `test_expeditions.py` and `test_held_companion_commands.py`.

### Companions: the patterns that match a member

Three trigger patterns match what happens to a member: [`MemberJoinedPattern`][osrlib.crawl.triggers.MemberJoinedPattern], [`MemberLeftPattern`][osrlib.crawl.triggers.MemberLeftPattern], and [`MemberDiedPattern`][osrlib.crawl.triggers.MemberDiedPattern]. Each can name a character by the id in the adventure's `characters`, and matches any member when it names none.

- A pattern that names a character matches only the member that character joined as. Before the character joins, it matches nothing.
- `MemberJoinedPattern` can also name a kind of member, and `MemberLeftPattern` a reason, so an adventure can tell a companion who left from a member a referee removed.
- `MemberJoinedPattern` skips returns with `Rejoin` or `CarryOn` so a character can't earn a joining reward twice. `MemberLeftPattern` matches every qualifying departure, so a repeatable trigger can fire again for the same character.
- `MemberDiedPattern` matches the death of a party member. It doesn't match the death of a monster or of an NPC adventurer the party fights.

Locked by `test_companions.py::TestThePatterns`.

### Companions: what the players see of one the referee controls

The SRD has the referee play everyone the players don't, and it doesn't say what the players know about such a person. osrlib shows the players the whole sheet of a companion a player controls, in [`PlayerView.party`][osrlib.crawl.views.PlayerView.party], and a reduced form of a companion the referee controls, in [`PlayerView.companions`][osrlib.crawl.views.PlayerView.companions]. osrlib's rulings:

- A [`CompanionView`][osrlib.crawl.views.CompanionView] has what the party can observe: the name, the class, the weapons in hand, the armour and shield worn, the conditions, and whether the companion is dead. An author can write a different class for the players to see in [`CharacterSpec.appears_as`][osrlib.crawl.adventure.CharacterSpec.appears_as], and the view then states that class and nothing that tells the two apart. An authored condition on a member's class still reads the true one, and what it opens can be a clue ([Conditions on the party's coin and members](#conditions-on-the-partys-coin-and-members)). Each item in hand or on shows a `quantity` of 1, whatever stack it comes from, because an `EquipItem` can put a whole stack of torches or a quiver in hand and its count would state what the pack holds.
- The players get no ability scores, alignment, level, experience, spells, pack contents, or hit points of such a companion, from a view or from an event. The players' copy of the [`MemberAddedEvent`][osrlib.crawl.events.MemberAddedEvent] states the class the players see, in both `class_id` and `shown_class_id`, and level 0. A set `shown_class_id` marks the event whose level means nothing, so a message names no level for it.
- The session reports no hit points for such a companion. They're left out of the creatures whose hit points the session states, so each [`HitPointsReportedEvent`][osrlib.core.events.HitPointsReportedEvent] for them has referee visibility.
- Eight kinds of event state part of a sheet and have referee visibility when they're about such a companion: an experience award, a new level, an energy drain, the three events for a caster's memory and spell book, and a referee's grant or removal of items.
- What a companion does in front of the party stays visible, as a monster's is: an attack roll, a saving throw, damage dealt and taken, healing, a spell cast, a condition gained or lost, an item used, dropped, or handed over, and a share of treasure the party named them for.
- The numbers of those events that come from the sheet are left out of the players' copy. An attack by the companion has no modifier, total, or number needed, because those state the level and Strength. An attack on the companion has no armour class or number needed. A saving throw by the companion has no modifier or number needed. A tactical move by the companion has no movement left and a cost of 0, because those state the load. The roll, whether it hit or saved, and the damage stay. The referee's event keeps every number, and carries a flag (`attacker_sheet_hidden`, `defender_sheet_hidden`, `target_sheet_hidden`, or `sheet_hidden`) that tells `player_copy` what to leave out. An event without a flag serializes as it did before the flags existed.
- The daily feeding tells the players which of their members ate and which went short, but not whose ration it was. The players' copy of a [`ProvisionsEvent`][osrlib.crawl.events.ProvisionsEvent] has no `from_id` when it names such a companion, and the event carries `source_hidden` so `player_copy` knows to leave it out. The companion's own food and water events have referee visibility, because whether they ate from their pack or went short states what it holds. Their days without food are likewise left out of [`PlayerView.deprivation`][osrlib.crawl.views.PlayerView.deprivation]. The party still sees each of its other members fed or hungry, as it would see the companion hand over a ration, and the rations stay pooled. A light that burns down or goes out gets its event whoever carries it, because the party sees the light, and no light, torch, oil, or water event states a count.
- The maps of what each member could do have no entry for such a companion, in the view and in the temple's lists. The view's `effects` has only the light they carry. The names in `item_names` cover what they wear and hold, but not what's in their pack.
- [`preview_battle_round`][osrlib.crawl.battle.preview_battle_round], [`preview_tactical_turn`][osrlib.crawl.tactical.preview_tactical_turn], [`preview_tactical_area`][osrlib.crawl.tactical.preview_tactical_area], and [`preview_tactical_declaration`][osrlib.crawl.tactical.preview_tactical_declaration] take a `visibility`, which defaults to the players'. For the players they offer no orders for such a companion: `preview_battle_round` refuses every declaration for them, and every candidate entry that names them, with `party.control.referee_controls` alone, whatever the sheet would say. A referee's client passes `Visibility.REFEREE` to get the orders it needs.
- The companion still has a place in the marching order, in the battle's ranks, on the battlefield, and among the members who declare. A group's `seen_by` in a battle leaves them out, because their sight, such as an elf's infravision, would state their race.
- [`PlayerView.supplies`][osrlib.crawl.views.PlayerView.supplies] counts nothing in their pack: no torches, oil, lanterns, rations, or waterskins, in the counts or in the light reserve, and their torch or lantern makes no reserve light usable. They eat and drink from the party's store, as the daily step feeds them, so they're among the members the food and water figures divide by and can be named as short. The daily step itself still feeds the party from every member's rations, theirs included, so a party with such a companion can eat for longer than `food_days` says, and the players' events for those meals leave out whose ration it was.
- An [`Evade`][osrlib.crawl.commands.Evade] that drops treasure or food leaves their coins, gems, jewellery, and rations with them, because the players can't drop what they can't see. Its refusals count only the other members: with nothing to drop among them, the session refuses with `encounter.evade.nothing_to_drop`, whatever the companion carries. An overloaded companion still stops the party, with `encounter.evade.cannot_move` naming them. That tells the players the companion is overloaded, a limit osrlib accepts.
- A change of control changes the form in the next view. [`GrantControl`][osrlib.crawl.commands.GrantControl] shows the sheet, and [`RevokeControl`][osrlib.crawl.commands.RevokeControl] hides it. A companion a referee makes a retainer or a player character has a sheet.
- A retainer the referee controls keeps a whole sheet. The players hired them and know who they are.

The session can't tell who sent a command, so it judges a command that names such a companion by the rules, and a refusal can state a fact about them. For example, a refused `PurchaseHealing` for a companion at full hit points says so. A server that seats players refuses a player's order to a member they don't control, using `GameSession.command_permission`, and decides which commands that only name such a companion it passes on.

Locked by `test_companion_sheet_leaks.py::TestTheDailyFeeding`, `test_companion_views.py::TestTheReducedView`, `test_companion_views.py::TestAChangeOfControlChangesTheForm`, `test_companion_views.py::TestTheJoiningEvent`, `test_companion_views.py::TestTheMemberMaps`, `test_companion_views.py::TestHitPoints`, `test_companion_views.py::TestBothKindsOfBattle`, the tests in `test_companion_sheet_leaks.py`, which include two companions with very different sheets whose views match at every step, and the sweeps in `test_companion_views.py::TestTheSweepOverAPlayedScenario` and `test_companion_views.py::test_fuzzed_commands_never_show_the_players_the_hidden_sheet`, which plant distinctive values on a hidden sheet and search everything the players get for them.

### Companions: treasure and the temple

A companion the referee controls decides for themselves what they pick up and what they pay for. osrlib's rulings:

- A [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure] that names no recipient divides the haul among the members who can carry it, and passes such a companion by. The players can't see that companion's pack, so a share that went there would be out of their sight. A command that names the companion gives them the whole haul, and the players see the event because the party watched it.
- When only such companions can carry, the session refuses an unnamed `TakeTreasure` with `exploration.treasure.no_carrier`.
- An authored grant or removal of goods, a `GrantItem`, `GrantCoins`, `GrantValuable`, `RemoveItem`, or `RemoveCoins`, with the selector `@party` or `@first` passes such a companion by, as an unnamed `TakeTreasure` does, so a reward or a toll lands in a pack the players see. An `AwardXP`, `DamageMember`, or `HealMember` with those selectors still counts the companion, because it lands on the person. The `@carrier` selector looks in every living member's pack, theirs included.
- A referee's grant to or removal from such a companion's pack during an open trip moves the treasure snapshot by the same value, so the return award neither counts it as treasure found nor as treasure lost. It moves what the companion brought on the delve by the same value too, to 0 at the least, so a companion who leaves with a referee's grant changes no award. The award states treasure the players saw change hands, and stays the same for them as for the referee. Treasure the party names the companion for in a `TakeTreasure` counts, because the party watched it go into the pack.
- The temple takes nothing from such a companion's purse. The view's `town_healing_funds_gp` leaves their coins out, and [`PurchaseHealing`][osrlib.crawl.commands.PurchaseHealing] collects the fee from the other members even when the companion is the patient.
- A purchase of equipment takes nothing from such a companion's purse either, even when the companion is the buyer. In 2.36.0 a purchase for the companion came out of that purse, and its refusal told the players that the purse was short.
- A companion a player controls takes a share and pays as any member does.

Locked by `test_companion_views.py::TestTakeTreasure`, `test_companion_views.py::TestTheTemple`, `test_long_commands.py::TestAPurchase`, `test_companion_sheet_leaks.py::TestSelectors`, `test_companion_sheet_leaks.py::TestTheReturnAward`, and `test_treasure_baselines.py::TestEveryWayOfLeaving::test_a_referee_s_grant_to_a_hidden_companion_leaves_with_them_and_changes_no_award`.

### Companions: taking control

[`TakeControl`][osrlib.crawl.commands.TakeControl] lets a player take a companion another player controls, so the players can pass a companion among themselves without the referee. osrlib's rulings:

- The command is refused for a companion the referee controls with `party.control.referee_controls`, and for a retainer with `party.control.retainer`. Only a referee's `GrantControl` gives the players a companion the referee controls, and a retainer's orders come from their employer.
- The command orders the character who takes the companion, so a server checks that the player who sent it controls that character. The session doesn't ask the player who gives the companion up.
- The character who takes control is a player character, and can be dead, as the controller a referee names can.

Locked by `test_companions.py::TestTakeControl`.

### Replaying a game that started with records

[`replay_session`][osrlib.persistence.replay_session] restores the starting formation and the original retainer and companion records from the [`opening`][osrlib.crawl.session.GameSession.opening]. For a separate log or a save from before 3.0, pass the starting records to [`replay_game`][osrlib.persistence.replay_game] in `retainers` and `companions`. Without those records, `replay_game` treats every starting member as a player character.

Locked by `test_companions.py::TestReplayWithRecords`.

### A `@carrier` removal can name a magic item by its catalog id

A trigger's consequences and a quest's rewards can't know a magic item's instance id, because the session assigns it in play. So a [`RemoveItem`][osrlib.crawl.commands.RemoveItem] with `@carrier` can name the item by its catalog id, and the interpreter picks the instance. It takes one item, so the `quantity` is 1. A stack of magic ammunition, such as `arrows_plus_1`, is one item, so the removal takes the whole stack, as a removal by its instance id does.

- The item comes from the first living member in marching order who carries one.
- That member's spare goes first: an item in their pack before one they have equipped, and then the order of their inventory.

A consequence that names a companion by their `CharacterSpec.id` picks the instance from that companion's items by the same rules. A session command still refuses a magic item's catalog id, because two copies can differ in their charges and their curse.

Locked by `test_authored_magic_removal.py` and `test_companion_secrets_and_removals.py`.

### The `npc:` prefix is reserved for NPC adventurers

The session records a defeated NPC adventurer under `npc:<class_id>`, and a pattern names one the same way. So [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] refuses a bundled monster whose id starts with `npc:`, which would otherwise record as an NPC adventurer.

Locked by `test_bundled_npc_prefix.py`.

### A granted valuable's id is one of the adventure's valuable ids

A [`GrantValuable`][osrlib.crawl.commands.GrantValuable] in a trigger or a quest can give its piece an `id`, so a later condition, pattern, or removal can name a reward. [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] holds it to the rules of a placed valuable's id, so no two places in an adventure state the same one. One place can still make several pieces with one id, through `@party` or a repeatable trigger. Then a condition holds while a member carries any of them, and each removal takes one.

The session refuses a command's `id` that a catalog item has or that has the form of an instance id, with `session.command.valuable_id`, because a removal by that id would take the wrong thing.

Locked by `test_granted_valuable_id.py`.

### Treasure weight covers coins, valuables, and the five priced magic categories

`treasure_weight_coins` counts the weight of a character's treasure, in coins: the purse, valuables, and the magic items that the heading calls priced, which are the kinds the SRD's encumbrance table gives a weight.

- Those kinds are potion, scroll, rod, staff, and wand, and the table's rows are [`TreasureWeight`][osrlib.core.items.TreasureWeight].
- Rings and miscellaneous items weigh nothing unless their page gives a figure.
- An identified bag of holding takes the treasure when that lightens the load, as [the next entry](#treasure-goes-in-a-bag-of-holding-when-that-lightens-the-load-and-the-first-use-identifies-the-bag) describes.
- Enchanted weapons and armour count as equipment, alongside their mundane bases, not as treasure, so basic encumbrance's treasure tracking stays accurate. They weigh what the base weighs, except enchanted armour, which weighs half, as the SRD's armour page says. The base is the instance's `base_item_id`, or the template's when the instance has none.
- A magic staff has the mundane staff as its base, but it's one of the priced kinds, so it counts as treasure and never as equipment.
- A spent stack, which is a magic item at quantity 0, weighs nothing, because the character no longer carries it.

A property test checks the weight against a direct formula. Locked by `test_items.py` and the closed-form property in `test_crawl_properties.py`.

### Treasure goes in a bag of holding when that lightens the load, and the first use identifies the bag

The bag of holding's page says "Up to 10,000 coins of weight can be placed in the bag" and "When full: The bag weighs 600 coins." It states a weight only for a full bag, and it doesn't say how treasure gets into the bag. osrlib has no command for that. osrlib's ruling needs no command and no setting on the item:

- A character puts their treasure in an identified bag of holding when that makes the load lighter, up to the bag's capacity of 10,000 coins. The treasure is everything `treasure_weight_coins` counts: coins, gems, jewellery, and potions, scrolls, rods, staves, and wands.
- Each bag weighs the smaller of what it holds and 600 coins, the weight the page states for a full bag. So 300 coins and a bag weigh 300 coins, 5,000 coins and a bag weigh 600, and a load never weighs more with a bag than without one. The page states no weight for a partly filled bag, so this is osrlib's reading: a bag is never heavier than what it holds, and never heavier than a full bag. "When full: The bag weighs 600 coins" would also support a bag whose weight grows in proportion to its contents, but the page states only the full weight, and taking the smaller of the contents and 600 coins needs no formula the page doesn't give.
- Treasure the bag can't take weighs what it weighs, so 10,500 coins and one bag weigh 1,100 coins.
- A character with two bags fills one before starting the next, so 15,000 coins weigh 1,200 coins, and 25,000 coins weigh 6,200. Filling one bag first is the lightest way to pack, because a bag that holds less than 600 coins saves nothing.

The SRD's page on magic items says "The most common way of identifying magic items is by trial and error", and putting treasure in a bag is using it. So a bag of holding is identified the first time it takes treasure: when the treasure that the carrier's identified bags don't hold weighs more than 600 coins, which is when the bag would first make the load lighter. The SRD's small sack "Can hold up to 200 coins", so more than 200 coins in "a normal-looking, small sack" is another point a referee could choose, but under osrlib's ruling treasure goes in the bag only when that lightens the load, so more than 600 coins is the first moment the bag is used. Until the bag is identified, it holds nothing, weighs nothing, and shows as "a curious device", so every number in the player view is what it would be with any other unidentified miscellaneous item. Identification is about what the party learns of the item, not about a load, so the same rule applies when the ruleset's `encumbrance` is `none`.

- The session checks every member after every accepted command, so any accepted command after which the rule holds identifies the bag. Examples are `TakeTreasure`, a referee's `GrantCoins` or `GrantItem`, `GiveItems` in either direction, `RemoveMember` with `give_to`, `SellTreasure`, `ExchangeCoins` into more coins, and `DropItems` or `RemoveItem` of a full bag that leaves a second bag with work to do. A command whose trigger or quest reward grants treasure has the event in its result too, from the nested command. The [`ItemIdentifiedEvent`][osrlib.crawl.events.ItemIdentifiedEvent] closes the command's events.
- When the engine spreads a recovered haul across the party, it counts each carrier's bags, identified or not, so a carrier with a bag takes coins up to what the bag and the maximum load allow. A bag changes the spread only once it holds more than 600 coins, so a bag that changes the spread is identified at the end of the same `TakeTreasure`.
- A save from 2.16.0 or before can hold an unidentified bag whose carrier has more than 600 coins of treasure outside the identified bags, because those releases put treasure in an unidentified bag. In that engine the party had already used the bag, so `load_game` identifies it as it loads, by the same rule, and the member weighs what the save showed and can move as before. No event records that identification, so the loaded `event_log` has no `ItemIdentifiedEvent` for the bag, and a client that rebuilds what the party knows from the log takes the bag's name from the view. A `replay_game` of the save's command log starts from the party before any command, so it identifies the bag with an event at the first accepted command after which the rule holds, and the replay and the load agree that the bag is identified.
- A party that starts a new session with an unidentified bag and more than 600 coins of treasure outside the identified bags has the bag identified as the session is created, by the same rule and with no event, so the first view shows the member's true load and movement rate and the party can set out from town at once.
- [`EncumbranceView.treasure_room_coins`][osrlib.crawl.views.EncumbranceView.treasure_room_coins] says how many more coins of treasure a member can take and still move. It counts only identified bags.

This changed in the release after 2.16.0. Before it, a bag with anything in it weighed 600 coins, and an unidentified bag took treasure, so a member with 300 gp and a bag carried 600 coins of weight, and a player could tell from the weight what the unidentified item was. In a game where a member carries a bag of holding, movement rates can be faster, and the session emits an `ItemIdentifiedEvent` from commands that didn't emit one before. A game where nobody carries a bag of holding is unchanged.

The ruling leaves two things out:

- Objects by size. The page also says "Objects of up to 10’×5’×3’ can fit inside the bag." osrlib puts only treasure in the bag, so weapons, armour, and gear weigh what they weigh.
- The bag of devouring. Its page says "A normal-looking, small sack that devours objects placed inside it", and it's in the catalog as text for the referee. osrlib doesn't model it, so it takes no treasure, lightens nothing, destroys nothing, and is never identified by taking treasure. Until it's identified, it looks the same as an unidentified bag of holding.

Locked by `test_bag_of_holding.py`, `test_loose_ends.py`, and the closed-form property in `test_crawl_properties.py`.

### The magic item catalog: automated mechanics and manual prose

The compiler builds every item on the printed sub-tables, with both the B and X probability columns. The sparse basic column compiles as printed.

- Items with automated mechanics get them from the hand-curated `_MAGIC_ITEM_MECHANICS`, as spells do from `_SPELL_MECHANICS`. Every other item compiles as prose tagged `manual`, for the referee.
- A staff's weapon fields come from its page instead: its base, its bonus, its strike for a charge, whether it has other powers, and the classes that may wield it. A device page that says "Does not use charges" gives the device no charges (see [Every magic staff is a staff](#every-magic-staff-is-a-staff)).
- A "versus" clause compiles to structured references to categories and tags, never to matched prose. Lycanthropes and undead are category tags. Spell users and regenerating creatures are sets of templates worked out from their abilities.
- The girdle of giant strength is the one automated item whose mechanics depend on a `Ruleset` flag, `variable_weapon_damage`, and the tests name it as such.
- The ring of regeneration works only `while_alive`, and the displacer cloak penalizes only melee attackers.
- The energy-drain sword drains automatically on every hit, at the `level_minimum` XP policy. That's osrlib's default for a computer game, over RAW's "may command".
- Where the SRD's text is cut off, `overrides/magic_items.json` completes it, with a note of the source (`helm_of_telepathy`).

Locked by `test_srd_data.py` and the `test_magic_items.py` census.

### The flaming sword burns on command, and its fire and bonuses apply while it burns

The Sword +1, Flaming's page says "Bursts into flames, on command. When flaming:" and lists "Casts light: In 30’ radius", "Can set things alight: Treated as a torch", "Inflicts fire damage: Which may have special effects on certain creatures", "Grants an attack bonus: Against certain types of creature", and "Duration: The sword blazes until commanded to cease." osrlib reads it this way:

- The command is the one the sword +1, light has ("On command, produces light in a 30’ radius"). A `UseItem` naming the sword lights it, or puts it out when it burns, and takes one round while exploring and the encounter's round in an encounter. In a battle, a `use_item` declaration naming the sword gives the command in the magic phase, and it's the member's action for the round, as every other item use in a battle is. The SRD gives the command no cost, so the round is osrlib's, by analogy with those uses. A member under *haste* still gives one command, because *haste* doubles attacks, so the sword's first burning blow comes in the next round. The command is no attack, so it doesn't end the member's invisibility. It identifies the sword, as any first use of an item does, so a sword the party hasn't identified never burns and its blows show as any sword +1's. The command of an unidentified sword that has no such power is accepted too and does nothing, as [Commanding an item the party hasn't identified](#commanding-an-item-the-party-hasnt-identified) describes.
- The light is a light effect on the member who carries the sword, with no duration and the sword's instance id in its `instance_id` param. It lights the party, as a torch does, and a group within its 30' in a battle, so a member without infravision sees a group that stood in the dark once the sword is lit beside them. The session moves the light to whichever member carries the sword after every command, so a give, a take, or a member's departure with `give_to` carries it. A sword that leaves the party's hands goes out, with an `exploration.light.extinguished` event, because the session has no light that burns on a cell. A member who dies keeps carrying the sword, and the light on a dead member lights nobody.
- While the sword burns, its damage has the fire element, and its four "+N vs" clauses replace its +1 on the attack roll only, because the page says "Grants an attack bonus". Its damage roll stays +1. The clauses are +2 against the troll and every creature whose regeneration fire blocks ("trolls (or other creatures that cannot regenerate fire damage)"), +2 against the pegasus, the hippogriff, and the rocs, +3 against the treant, and +3 against the undead. The page's "or other bird-like creatures" and "or other plant-based creatures" are the referee's call, so only the creatures the page names compile. Unlit, the sword is a plain sword +1.
- Fire from the sword is magical, so a creature immune only to nonmagical fire, such as a red dragon or a hellhound, takes it, and a creature immune to all fire, such as a flame salamander, doesn't. The fire counts against a troll's regeneration, sets off its fear of fire, and burns a fallen troll.
- The session doesn't apply "Can set things alight", because it models nothing that a flame can set on fire. An NPC adventurer or a monster that carries the sword never commands it, so it deals a sword +1's blows.

The element and the clauses' flags come from `overrides/magic_items.json`, whose reason quotes the page, and the light from `_MAGIC_ITEM_MECHANICS`. In 2.18.0 the sword had no command, dealt no fire, and had no bonus against any creature ([#556](https://github.com/mmacy/osrlib-python/issues/556)). The sword +1, light's light also stayed on the member who lit it when the sword changed hands. Locked by `test_fire_damage.py`.

### Enchanted arrows and crossbow bolts: both bonuses apply, each shot uses one, and fired ammunition is gone

The magic weapons table rolls "Arrows +1", "Arrows +2", "Crossbow Bolts +1", and "Crossbow Bolts +2" in stacks, such as "Arrows +2 (1d6 arrows)". The SRD says "**Bonus:** Enchanted weapons specify a bonus that is applied to both attack rolls and damage rolls made with the weapon." It doesn't say how a stack is used up, whether fired ammunition can be recovered, or how a magic bow's bonus combines with a magic arrow's. osrlib reads them this way:

- A shot made with a magic bow and magic arrows is made with both weapons, so both bonuses apply. A bow +1 firing arrows +2 adds 3 to the attack roll and 3 to the damage.
- A shot with enchanted ammunition is a magic weapon's, so it harms a creature that only magic harms, from a mundane bow too.
- Each shot uses up one unit, whether it hits or misses. A shot that only destroys a *mirror image* uses one too, because the arrow was fired. A shot that fizzles uses none, because it isn't fired.
- When the last unit is fired, the stack leaves the member's inventory. Fired ammunition isn't recovered.
- A stack with no unit left for a shot leaves a shot with the member's plain ammunition (see [Each shot fires one unit of ammunition and uses it up](#each-shot-fires-one-unit-of-ammunition-and-uses-it-up)).
- The first attack roll of a shot with the stack identifies it, as "using a weapon in battle" identifies a magic weapon. A shot at a fallen creature makes no attack roll, so it uses a unit without identifying the stack, and an unidentified stack adds nothing to that shot's damage, as an unidentified magic weapon deals the plain weapon's damage there.
- An NPC adventurer shoots enchanted ammunition its weapon fires, one unit a shot, on the same terms. It never identifies the stack, because the players never identify an NPC's items. As with an NPC's magic weapon (see [NPC parties in play: encounter sides like any other](#npc-parties-in-play-encounter-sides-like-any-other)), only the name is masked, so the shot's attack `modifier` and its damage include the stack's bonus.

A member names a stack for an attack in `BattleDeclaration.ammunition_id`, and the weapon has to be in the `fired_by` of the stack's mundane ammunition (see "Which weapon fires which ammunition"). Locked by `test_magic_ammunition.py`.

### Magic items enter play unidentified, identify on first meaningful use, and curses stick

A magic item shows a generic name until it's identified. An enchanted weapon, piece of ammunition, suit of armour, or shield is named after one unit of the mundane item underneath it, "a {base} with a faint aura", like "an arrow with a faint aura" or "a suit of chainmail with a faint aura", and a suit of enchanted armour whose mundane armour isn't recorded is "a suit of armour with a faint aura". A miscellaneous item is "a curious device". The player view's `item_names`, the `item_names` of the player-visible item events, and `EquipmentDestroyedEvent` name an unidentified item the same way, so a cursed item reads as the item it passes for. An item is identified by any of these:

- Its first meaningful use.
- The referee's `IdentifyItem`.
- A worn item's effect attaching.
- A bag of holding taking treasure, the first time its carrier's treasure outside the identified bags weighs more than 600 coins.
- An attack on a character who wears enchanted defenses, because the bonus shows itself in battle.

A cursed item reveals itself at the same moment and sticks. The engine refuses `UnequipItem` for a cursed sword, weapon, armour, shield, or ring alike, with `items.curse.stuck`, until *remove curse*. A cursed ring reveals itself the moment it's equipped, because its onset is automatic.

Equipping a shield while a shield is worn, or a suit of armour while a suit is worn, sends the worn item back to the pack, which is taking it off. The Armour and Shields pages say that once a cursed shield or suit of armour has been used, "the character comes under the curse and is not able to discard the item" and that it "can only be removed with magic". So when the worn item's curse has been revealed, `EquipItem` is refused with `items.curse.stuck`, the rejection `UnequipItem` gives for that item, and `validate_equip` and the `equip` kernel give the same refusal. The class checks come first, so a member whose class can't use the new shield or suit gets that refusal. A worn item that can come off goes back to the pack with its worn effects released, as `UnequipItem` would leave it, and a curse that hasn't been revealed doesn't stop the swap, as it doesn't stop `UnequipItem`. A weapon, a ring, and a two-handed weapon beside a shield displace nothing, because `equip` adds the weapon to the wielded list and refuses a third ring and the two-handed weapon, so a revealed cursed item in those places stays put. Locked by `test_equip_over_cursed_item.py`.

Until its curse is revealed, a worn cursed shield or suit of armour shows in the player view's armour class as the +1 item that the SRD says every test shows: its base item with a +1 enchantment. The monsters roll against the real armour class all along, and `Character.armour_class` and the referee view have the real number. Taking the item off before the first battle is legal, because the SRD binds the curse once the armour "has been used". A generated NPC adventurer knows no more than a player does, so it weighs a rolled shield or suit by the same reading: it wears a cursed one wherever it would wear the +1 item that the cursed one tests as, and fights at its real armour class. It weighs a cursed sword the same way, as a sword +1. Nothing in a battle reveals the curse on an NPC's armour, so the item drops as loot still unidentified. Locked by `test_unrevealed_curse_view.py`, `test_npc_cursed_armour.py`, and `test_npc_magic_weapon.py`.

*Remove curse* frees each member it targets from the cursed items they carry, all of them in one cast, and from each [lasting modifier marked as a curse](#a-curse-that-remove-curse-lifts). The item stays cursed and identified, but the member can put it down, and the effects of item curses, like the ring of weakness's, end.

- The session does this however the spell is cast: from memory or from a scroll, in a battle or outside one, by an NPC adventurer, and at the temple.
- For a companion the referee controls, the players' copy of the event has `manual` set to false whether or not there was a curse to lift, so it says nothing about their pack. The referee's copy stays true to what happened.
- When the spell lifts something, the session's [`SpellCastEvent`][osrlib.core.events.SpellCastEvent] has `manual` set to false. A cast that finds nothing to lift keeps `manual`, so a referee can still rule on a curse the session doesn't hold. Locked by `test_player_text.py` and `test_companion_secrets_and_removals.py`.
- The reversed spell, *curse*, frees nothing.
- The session knows *remove curse* by the ids of the two built-in spells, `remove_curse_c` and `remove_curse_mu`. No data marks the spell, because its mode is manual and has no effect. An adventure can't bundle a spell under a built-in id, so no bundled spell frees stuck items, whatever its id starts with.

Locked by `test_cast_outcomes.py`.

Charges are rolled when the item is created, and only the referee ever sees them (RAW "undiscoverable"). The player view never shows a charge count, a potion's remaining duration, an item's internal state, sentience, or a hoard the party hasn't found. Locked by `test_magic_items.py`, `test_exploration.py`, and the leak property test.

### Commanding an item the party hasn't identified

The Magic Items page says "The most common way of identifying magic items is by trial and error". The player view names an unidentified item by its category, as "a ring", "a scroll", or "a curious device", or by the weapon or armour underneath it, as "a sword with a faint aura", so it doesn't show what the item does. A refusal costs nothing, so a refusal that depended on the item would tell a player for free which unidentified sword is the sword +1, flaming, or which unidentified scroll is a spell scroll. One rule covers every command of an item the party hasn't identified, a `UseItem` or a battle's `use_item` declaration:

- Whether the command is accepted depends only on what the players have been shown. The checks come in one order: the member can act, and the member carries the item. A scroll then takes the reader's sight, the light, a spent scroll, a silenced reader of an identified protection scroll, and then the targets the read names, as [Scrolls](#scrolls-per-spell-burn-minimum-caster-level-the-thief-fizzle-wards-and-curses) describes. A rod, staff, or wand then takes only the checks of what the players can see, which are the same in a battle and outside one, as the list for an unidentified rod, staff, or wand below describes. An unidentified item that isn't a potion, a scroll, or a device takes no further check. A potion keeps its own checks.
- An accepted command costs what a real one costs: the round outside a battle, the encounter's round in an encounter, and the member's action in a battle.
- Every accepted command ends in an event that names the item as the view does. A command that puts nothing to work reports an `ItemUsedEvent` whose code says what the member learned. `items.item.no_effect` is an item with no power a command sets off, which stays unidentified. `items.scroll.unusable` is a spell scroll whose list the reader's class can't use, which stays unidentified. `items.scroll.misread` is a scroll the reader has read without putting it to work, which is identified. `items.device.unusable` is a rod, staff, or wand whose own checks refuse the use, which stays unidentified and spends no charge. In a battle, a read whose checks fail by the time it comes up reports `items.scroll.fizzled` instead (see [Scrolls](#scrolls-per-spell-burn-minimum-caster-level-the-thief-fizzle-wards-and-curses)).
- The Invisibility page says "If the subject attacks or casts a spell, the invisibility is broken". A battle's item use that puts a power of the item to work ends the member's invisibility, whether the session resolves the power or leaves it to the referee: a spell read from a spell scroll, a protection scroll's circle, of any kind, and a rod's, staff's, or wand's power. The session can't tell whether a power it leaves to the referee is an attack, and several are. A referee can give back an invisibility that ended wrongly with `SetMemberCondition`, but can't end a spell's invisibility that wrongly lasted, because `ClearMemberCondition` ends only the referee's own effect. A use where nothing happens leaves the member invisible: `items.item.no_effect`, `items.scroll.unusable`, `items.scroll.misread`, `items.scroll.fizzled`, and `items.device.unusable`. So do a treasure map, a cursed scroll, whose curse falls on the reader, a potion, and a sword's light.

For an unidentified item that isn't a potion, a scroll, or a device:

- An item whose power a command sets off uses it and is identified. Today that's a sword that lights, as [The flaming sword burns on command](#the-flaming-sword-burns-on-command-and-its-fire-and-bonuses-apply-while-it-burns) describes.
- Any other item does nothing, stays unidentified, and reports `items.item.no_effect`. The command draws nothing.
- Once the item is identified, a command of an item with no use is refused at no cost, with `items.use.not_usable`, or `battle.declaration.item_unusable` in a battle.

For an unidentified rod, staff, or wand:

- A use that the device's own checks accept works as it would for an identified device, and identifies it.
- A use that they refuse does nothing and reports `items.device.unusable`. That's a member whose class can't use the device, a device with no charges left, a staff of striking outside a battle, and a use aimed at something the device can't act on, such as a strike that can't reach its group or a wand of cold aimed at a member. The device spends no charge and stays unidentified, and the use draws nothing.
- The checks of what the players know are the same for every device, in a battle and outside one: a group that is in the battle and hasn't fled (`battle.declaration.unknown_group`), an id that names a member or a creature the party can act on (`items.use.unknown_target`), and a creature that isn't invisible to the party (`items.use.invisible_target`).
- In a battle, the device's own checks are made when the round is accepted, where the declared moves put the members, and again when the use comes up. A wand, a rod, or a staff aimed at no group comes up in the magic phase, and a use that fails them there does nothing.
- An unidentified staff aimed at a group takes a strike's place in the round, whatever its kind. A strike is a blow with a slow weapon, so the staff counts as slow when the round rolls initiative, and it comes up with the slow blows at the end of the round. There its outcome is one of three, the same for every kind: a group that has run out of the battle fizzles with `magic.device.fizzled` and the reason `battle.declaration.unknown_group`, a strike the staff can make strikes, and any other use does nothing with `items.device.unusable`. A member who is dead or helpless by then makes no use and gets no event, as a member whose slow attack can't come up. The one exception is a staff of a kind that doesn't strike whose use works in the magic phase, where its kind resolves. Its event there shows the players what the staff is, so they learn nothing from where it comes up.

In 2.18.0 a `UseItem` of an unidentified sword was accepted for the sword +1, light and refused at no cost for every other sword, so a player could find the light sword among unidentified swords for free. In 2.18.0 every battle use of a scroll or a device ended the member's invisibility, even one where nothing happened, a treasure map, or a cursed scroll. In 2.19.0 a use of an unidentified device was refused at no cost for the device's own checks, so a free refusal told a cleric or a magic-user which kinds of staff an unidentified staff could be. Locked by `test_unidentified_item_commands.py`, `test_unidentified_scroll_reads.py`, `test_unidentified_item_pairs.py`, `test_unidentified_devices.py`, and `test_unidentified_device_pairs.py`.

### Item bonuses use a separate channel, outside the cumulative caps

Bonuses from equipped items, like enchanted weapons and armour, rings of protection, and the displacer cloak, come from what the character has equipped at the moment the engine reads them. They're never effects in the ledger, so unequipping takes effect at once, and nothing needs dispelling.

- Ledger effects that come from items, like potion durations, wards, and the onset of weakness, attach with `from_item=True`, and can't be dispelled.
- Those item effects sit outside the cumulative-effects cap, which applies only among spell effects. So `modifier_total` is the capped total of spell modifiers plus the sum of item modifiers.

For maintainers: `strength_set`, `ac_bonus`, and the damage-multiplier kinds are in `MODIFIER_KINDS`. Locked by `test_effects.py`, `test_combat.py`, and `test_magic_items.py`.

### Potions: hidden 1d6+6-turn durations, mixing, and the weekly inversion

- A potion lasts 1d6 + 6 turns, rolled on the effects stream and hidden from the player.
- Drinking a potion while another one runs cancels both, and stops potions from working for 3 turns. Instantaneous and permanent forms are exceptions.
- A character who uses a potion of invulnerability more than once in a week gets −2 instead of +2. The engine counts the week by the game clock's days, for each character.
- A character can give a potion to another party member to drink, and the drinker gets its effect (see [One member reaches another](#one-member-reaches-another)).

Locked by `test_exploration.py::TestUseItem`, and a potion given to another member by `test_member_reach.py`.

### Scrolls: per-spell burn, minimum caster level, the thief fizzle, wards, and curses

Every scroll:

- The Scrolls and Maps page says "A scroll can only be used if there is enough light to read by." A blind member sees by no light, so a read by a blind member is refused with `items.scroll.reader_blind`, before the light is checked, for every kind of scroll, identified or not. The cursed scroll's curse comes from "Merely looking at the baneful script", and a treasure map is read by sight too. Blindness is a condition the player view shows, so the players learn nothing about the scroll from the refusal. In a battle, a reader who goes blind before the read comes up fizzles as a reader whose light went out does: an identified spell scroll loses its spell with `magic.cast.fizzled`, and any other scroll stays as it was with `items.scroll.fizzled`.

Spell scrolls:

- A scroll loses each spell as it's cast from it. The page calls this burning.
- osrlib checks and resolves a scroll's spell as if the lowest class level able to cast it were casting, from the compiled progression. So the scroll's caster level decides how many targets a mode needs and how far it reaches. The engine reads the scroll through a stand-in for the character, `_ScrollReader`, so the character never changes.
- Reading a scroll doesn't require the arcane ability to read magical script, because the scroll itself is the medium (osrlib's reading).
- A 10th-level thief reads arcane scrolls with the printed 10% chance of error, resolved as a fizzle: the spell burns, and nothing resolves.

Reading a scroll the party hasn't identified:

- A read of an unidentified scroll follows the rule in [Commanding an item the party hasn't identified](#commanding-an-item-the-party-hasnt-identified), and the player view calls it "scroll" and lists none of its spells (#394, #452). Its checks of what the players know come after the member's ability to act and the scroll being carried: the reader's sight, the light, a spell scroll with no spells left, which only a save made elsewhere holds, and then the targets, each of which has to be a target a spell can name. In a battle, a group the declaration names has to be in the battle and not fled, and a fallen creature counts as a target. Every kind of scroll takes the same checks, and every other read is accepted.
- A cursed scroll, a protection scroll, and a treasure map resolve as an identified one does, except that a silenced reader misreads a protection scroll (see the protection scrolls below).
- A spell scroll whose list the reader's class can't use casts nothing, spends nothing, and stays unidentified, with `items.scroll.unusable`. The Scrolls and Maps page says "Only arcane spell casters can use scrolls of arcane spells. Only divine spell casters can use scrolls of divine spells.", that arcane spell scrolls "Are written in magical script that can only be read by magic", and that divine ones "Are written in normal languages (usually Common), but can only be used by divine spell casters". So the reader learns that it's a spell scroll of a kind they can't use, and nothing more.
- A spell scroll the reader can use casts the spell the read specifies, or its first spell, when that spell is on it and the mode and targets are ones the cast accepts. Any other read is a misread: it casts nothing and spends nothing, the scroll is identified, because the reader has read what's on it, and the event is `items.scroll.misread`. A reader who can't cast now, such as one who is silenced, misreads too. Neither an unusable read nor a misread draws anything, so each takes the same draws a refused read took in 2.18.0, none.
- In a battle, the contents are judged when the read comes up. A read whose checks of what the players know fail by then, because the light went out, the reader went blind, a named creature turned invisible in a group a member sees, or its group left, never happens: the scroll still has its spells and stays unidentified, and the round reports a `DeclarationFizzledEvent` with the code `items.scroll.fizzled`, which identifies no spell. A read of an identified cursed scroll, protection scroll, or map whose checks fail as it comes up never happens either, with the same event. A read of an identified spell scroll that fails its checks as it comes up still fizzles as before, losing the spell.
- Once a scroll is identified, the view lists its spells, and a read it can't take is refused for free as before.

Locked by `test_unidentified_scroll_reads.py`, `test_scroll_read_targets.py`, and `test_unidentified_item_pairs.py`.

Cursed scrolls:

- A cursed scroll triggers when it's read, and picks one of the six compiled curses with equal chance. Energy drain and slow healing are automated, and the rest are manual.
- The energy drain curse resolves through `drain_levels` at the `halfway` XP policy, as the curse's wording says.
- Slow healing doubles the rest days that natural healing takes, and halves healing spells, rounded down. The curse halves healing, where *cause disease* blocks it, so the curse isn't a disease and attaches no condition.

Protection scrolls:

- A protection scroll attaches one ward to the reader that covers the whole party, with a count for each HD band in structured params (`affected_1_3`, `affected_4_5`, and `affected_6_plus`).
- The ward bars the listed creatures from melee, through the same rules as *protection from evil*. It breaks for the whole party when any member attacks a barred monster in melee.
- The Scrolls and Maps page gives a number of creatures for each band, like "1–3 HD: 2d12 undead affected", and doesn't say which creatures the ward bars when more of them are present. The ward bars the first ones in the encounter's order: its groups in the order they joined the encounter, and each group's monsters in the order the group lists them.
- The page says "Reading the script aloud conjures a circle of protection", so a silenced member can't put a protection scroll to work. A silenced member's read of an identified protection scroll is refused with `magic.cast.caster_incapacitated`, as a silenced reader of an identified spell scroll is, and the refusal costs nothing. A silenced member's read of an unidentified one is accepted, because a refusal would tell the players its kind: the reader reads the script without speaking it, so the scroll is identified, nothing is conjured or spent, and the event is `items.scroll.misread`, as for a misread spell scroll. The compiler marks each scroll whose page section says it works by reading it aloud with the `read_aloud` param: the protection scrolls and the spell scrolls. The cursed scroll's curse comes from "Merely looking at the baneful script", and the treasure map's section says nothing of reading aloud, so both work for a silenced reader.

Locked by `test_casting.py`, `test_exploration.py`, `test_battle.py`, and `test_silenced_scroll_reader.py`.

### Devices spend a charge and a round, exhaust to inert, and never recharge

Using a wand, staff, or rod spends one charge and the user's action for the round.

- The use resolves in the magic phase, through the kernel's damage and save rules, with the item's printed area shape under [the area footprint](#the-area-footprint) rule. A staff's strike for a charge is the exception, because it's a blow with a slow weapon (see [Every magic staff is a staff](#every-magic-staff-is-a-staff)).
- Device areas are destructive, like *lightning bolt*: a kill destroys the victim's equipment.
- An exhausted device goes inert, and the session refuses any further use with `items.device.inert`, rather than silently doing nothing. A device the party hasn't identified can't be refused that way, so a use of one with no charges does nothing and reports `items.device.unusable` (see [Commanding an item the party hasn't identified](#commanding-an-item-the-party-hasnt-identified)).
- Devices never recharge and never show their charges.
- A staff of healing heals by touch. In a battle its target has to be within 5' of its user (see [One member reaches another](#one-member-reaches-another)).

Locked by `test_battle.py` and `test_exploration.py`.

### Every magic staff is a staff

The Rods, Staves, Wands page gives every staff the same "Dimensions: 2” thick, 6’ long", so osrlib reads every magic staff as a mundane staff with magic in it. The compiler sets `base_item_id` to `"staff"` on all seven staves.

- A character swings a magic staff as the mundane staff: 1d4 damage, blunt, two-handed, and slow. So its wielder can't also use a shield (see [Two-handed weapons and shields conflict at equip time](#two-handed-weapons-and-shields-conflict-at-equip-time)), and an attack with it comes after both sides' blocks (see [Slow actors act after all non-slow actors](#slow-actors-act-after-all-non-slow-actors)). An enchanted battle axe is slow the same way, because the attack reads the qualities of the weapon underneath.
- The Staff of Wizardry page says "In melee: Treated as a staff with a +1 magic bonus to attack and damage rolls", and the Staff of Snakes page says "In melee: Treated as a staff with a +1 magic bonus to attacks and damage". Those two staves have an `attack_bonus` and a `damage_bonus` of 1. The other staves have no bonus.
- Who can wield a staff follows the class's weapon policy for the mundane staff, whoever may use the staff's powers. So a cleric can wield a staff of power, and a fighter can wield any staff.
- The magic-user is the exception. The Rods, Staves, Wands page says "Although magic-users are generally only allowed to use daggers in combat, they are able to use the *staff of power*, *staff of striking*, and *staff of wizardry* in melee." The compiler reads that sentence into the `melee_class_ids` param of those three staves, and `validate_equip` lets a class the param lists wield the staff whatever its weapon policy says. A magic-user who equips any other staff gets `items.equip.weapon_not_allowed`, as a magic-user who equips a plain staff does.
- The param applies only once the party has identified the staff. The player view calls every unidentified staff "a staff", so a magic-user's equip of any unidentified staff gets `items.equip.weapon_not_allowed`, with the plain staff's params, and the refusal doesn't tell the three apart from the others. An NPC adventurer's rolled staff is unidentified too, so an NPC magic-user carries it and keeps the dagger. For the same reason, `TakeTreasure` doesn't prefer a magic-user as the carrier of an unidentified staff. A magic-user who already wields one of the three unidentified, which osrlib 2.20.0 allowed, keeps it, and an `attack` declaration with it is accepted as with any wielded staff.
- Who can use a staff's powers is still its `usable_by`, from the usage bullet on its page.
- The staves of power and wizardry strike for a charge, as the staff of striking does. The Staff of Striking page says "Expending one charge: Inflicts 2d6 damage on a successful hit". The Staff of Power page says "Melee: Expending one charge, inflicts 2d6 damage on a successful hit", and the Staff of Wizardry page says "Striking: Expending one charge, inflicts 2d6 damage on a successful hit". The compiler reads each line into the same `striking` effect, and the same code resolves all three.
- A `use_item` declaration of a striking staff with a group in `target_group_id` is the strike. It's a melee attack roll that takes the staff's attack bonus, so the staff of wizardry's +1 applies. A hit deals the printed 2d6, with no damage bonus and no Strength. Its `items.device.activated` event has no `manual` text. An `attack` declaration swings the staff without spending a charge.
- The strike is a blow with a slow weapon. The Staff of Striking page says "Used as a magical melee weapon", and the weapons table gives the staff "Blunt, Melee, Slow, Two-handed". So the strike resolves where a slow `attack` with the same staff would, after both sides' blocks, and not in the magic phase with the other device uses (see [Slow actors act after all non-slow actors](#slow-actors-act-after-all-non-slow-actors)). The session counts the strike slow when it rolls initiative, as it does the swing.
- The strike takes what a melee attack takes. It gets +2 against a group that's fleeing. It counts as melee with the monster it's aimed at, for *protection from evil*, and it breaks a protection ward that bars that monster.
- The identification, the `items.device.activated` event, the charge, and the end of the member's invisibility all come when the strike resolves.
- A member who can't strike by then is treated as a member whose slow `attack` can't. A member who is dead or helpless makes no strike, and nothing reports it. The strike faces the melee step's checks when that step comes and again when it resolves (see [A melee attack that position stops fizzles](#a-melee-attack-that-position-stops-fizzles)). So a member who stood within 5' of a group when the round was accepted still strikes it after it runs, unless it has run out of the battle. A strike that fails the checks fizzles as a device use does, with `magic.device.fizzled` and the staff's instance id, and the same reason a melee attack would get. The staff keeps its charge and isn't identified.
- The staves of power and wizardry have other powers too. The Staff of Power page says the staff "may evoke five different magical effects", and the Staff of Wizardry page says it "may evoke a dozen different magical effects". The compiler reads that sentence into the `manual_powers` param of the two staves. A `use_item` declaration of either one with no `target_group_id` is one of those powers: it spends a charge, makes no attack roll, and the `items.device.activated` event has the staff's `manual` text for the referee to rule on. Outside a battle, every `UseItem` of either staff is one of those powers, the same way.
- The staff of striking has no other power. Outside a battle, `UseItem` refuses it with `items.use.battle_only`, and a `use_item` declaration of it with no `target_group_id` gets `battle.declaration.item_needs_group`, as does an area wand's. Once the staff is identified, those are refusals. A use of an unidentified one does nothing instead (see [Commanding an item the party hasn't identified](#commanding-an-item-the-party-hasnt-identified)).
- The Staff of Healing and Staff of Snakes pages both say "No charges: Does not use charges". The category page's 3d10 charges apply "Unless noted", so the compiler reads that line, and those two staves have no charges. Every other staff has 3d10.
- A magic staff weighs as treasure, at the 40 coins the encumbrance table gives a staff. `equipment_weight_coins` doesn't count it again as the mundane staff underneath.
- An attack with a magic staff is a use of it, so the first attack roll identifies the staff, as the first attack roll with an enchanted weapon identifies the weapon. A magic staff counts as magical against a monster that only magic harms, as every magic item used as a weapon does.
- The player view shows every unidentified magic staff as "a staff", with the mundane staff's `qualities`. "A staff" is the name of the weapon underneath, and the qualities are the same for all seven, so a player can't tell one staff from another by either one.

The session leaves these powers to the referee, in each template's `manual` text:

| Staff | Powers the session resolves | Powers left to the referee |
| --- | --- | --- |
| Commanding | None | Commanding animals, humans, and plants |
| Healing | Healing by touch | None |
| Power | The strike | Cone of cold, *continual light*, *fire ball*, *lightning bolt*, and *telekinesis* |
| Snakes | The +1 swing | The snake that coils around a creature the staff hits |
| Striking | The strike | None |
| Withering | None | Aging a creature the staff hits |
| Wizardry | The +1 swing and the strike | Cone of cold, paralysation, eight spells, the whirlwind, and the sacrifice |

A game runs one of those powers with a use the session doesn't resolve. That's any use of the staff of commanding, and for the staves of power and wizardry, a `UseItem` outside a battle or a `use_item` declaration with no `target_group_id`. The session spends a charge, takes the member's action for the round, and puts the staff's text in the `manual` of the `items.device.activated` event. The referee, or the game, applies the power the player chose. The staves of snakes and withering set off their powers when they hit, so the referee applies the power when an `attack` with the staff hits. A use of either staff reports its text the same way, and spends a charge only from the staff of withering, because the staff of snakes has none.

Locked by `test_magic_staves.py`, `test_battle.py::TestEveryUnidentifiedStaffShowsTheStaffsQualities`, the charges census in `test_treasure_data.py`, and the weight property in `test_crawl_properties.py`.

### Rings cap at two, worn on hands

A character can wear at most two rings, `MAX_RINGS_WORN = 2`, one on each hand (RAW). The equip check refuses a third with `items.ring.hands_full`.

The ring of protection's 5'-radius variant also protects the members beside the wearer:

- In battle, it extends its AC bonus to the other members of the wearer's row in the ranks toward the attacking group, the members at the same distance from that group, against attacks. A member who stands alone at their distance from the group has nobody beside them. The battle space has nothing finer than the rank, and the printed example, "two characters fighting beside the wearer", is exactly melee defense.
- The bonus reaches allies as context the caller supplies (`AttackContext.defender_ally_ac_bonus`), and it never stacks across rings. The wearer's +1 comes from equipped items, as [Item bonuses](#item-bonuses-use-a-separate-channel-outside-the-cumulative-caps) describes.
- Saving throws, and anything outside battle, count the wearer alone, because a save resolves in the kernel for one character, and outside battle the party has no positions.

Locked by `test_items.py` and `test_magic_items.py`.

### The item streams

Items and treasure use these streams:

- `"treasure"`: every generation draw, which covers presence, quantity dice, values, sub-table rolls, charges, and sentience.
- `"npc_party"`: NPC composition, which covers alignment, class rows, level dice, scores, hit dice, and spell picks.
- `"magic"`: item use, beside spells. That covers device damage and saves, targeting for spells cast from scrolls, and the dice of potion effects.
- `"effects"`: durations rolled when an effect attaches, and the cursed scroll's pick of a curse, as [The combat kernel streams](#the-combat-kernel-streams) describes.
- `"advancement"`: the energy-drain sword's drains and the drain curse, beside `drain_levels`.

Locked by the phase 5 goldens and `test_treasure_kernel.py`.

### Generated parties: size and level

[`generate_party`][osrlib.crawl.party_generation.generate_party] rolls a party of player characters for someone who wants to start at once. When the caller gives no size or level, both come from the adventure's [`PartySpec`][osrlib.crawl.adventure.PartySpec]:

- **Size.** The party has `min_size` characters when the spec gives one. Otherwise it has 6, or `max_size` when that's below 6. An adventure with no spec gets 6. The SRD's Party Organisation page says "The ideal size of a group is between 6 and 8 characters", and osrlib takes the low end, because it's the fewest characters for one person to run, and retainers can add to them.
- **Level.** Every new character is of `min_level`, or level 1 for an adventure with no spec. A `min_level` above 14, the highest level any class reaches, gives characters of level 14.
- **A party some players started.** The new characters bring the living characters already in the party up to that size, and there are none when that many are living. A dead one doesn't count.

One call adds at most 100 characters, the limit an NPC party has. A larger `min_size` gives as many as bring the party, its dead included, to the [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] a session accepts, also 100. A count from the caller is refused when it's over 100 or takes the party over that limit.

Locked by `test_party_generation.py::TestSizeAndLevel`.

### Generated parties: classes, alignment, and names

The SRD has a player choose a class, an alignment, and a name. `generate_party` chooses them, and puts the characters in marching order:

- **Class.** The Party Organisation page says "It is wise for a party to consist of a mix of characters of different adventuring classes." The function gives out one class at a time until every new character has one. It takes the class with the fewest living characters in the party so far, among the classes that at least one character without a class can take: their scores meet its minimums, and it reaches the party's level. A tie goes to the first of fighter, cleric, magic-user, thief, dwarf, elf, and halfling. The class goes to the character who can take it and has the highest prime requisite for it. For a class with two prime requisites, the elf and the halfling, the lower of the two is compared. A tie goes to the character rolled first. The first four classes have no minimum scores, so every new party of four or more has one of each. A living character of a custom class counts as none of the seven.
- **Scores.** The scores stay as rolled, in order, with no ability adjustment. A character with sub-par scores isn't rolled again, because the Creating a Character page leaves that to the referee.
- **Alignment.** The Creating a Character page has the player "Decide whether your character is Lawful, Neutral, or Chaotic". When the caller doesn't decide, every new character is lawful. The default is osrlib's, and it takes no roll.
- **Languages.** A character with a high INT has no extra languages, because the page says they "may" choose them.
- **Names.** The names come from the list of 40 that osrlib gives rolled applicants for hire, without repeats. Names the caller gives replace them and change no roll. A drawn name is replaced, with no draw, when it's already taken: by somebody in the party, alive or dead, by a name the caller gives, or by a character rolled earlier. The replacement is the first free name on the list. It can be a name that a later character drew, and that character then gets the next free one.
- **Marching order.** The new characters are listed with the best armour class first. A tie goes to the character with the most hit points, and then to the one rolled first.
- **Order of the dice.** Each character's scores, gold, and name are rolled together, before any class is chosen. So the rolls are the same for a given seed, ability score method, and place in the order of rolling, whatever the number of new characters, their level, the characters already in the party, and the hit point options. The name a character ends up with depends on that roll, the names the party and the caller already have, and the characters rolled before them, so the first characters of a larger party are named as a smaller party's are.

Locked by `test_party_generation.py::TestClasses`, `TestAlignment`, `TestScores`, `TestNames`, `TestMarchingOrder`, `TestIndependence`, and `TestMembersAlreadyInTheParty`.

### Generated parties: the equipment kits

The Creating a Character page says "Your character starts play with 3d6 × 10 gold pieces", and leaves what to buy to the player. Each character `generate_party` rolls buys their class's kit from that gold. The kits are osrlib's, and every item and price is in the SRD's equipment lists:

| Class | What the character buys, in order |
| --- | --- |
| Fighter, dwarf | sword; supplies; plate mail, chainmail, or leather; shield; sling and 20 stones; pack |
| Cleric | mace; holy symbol; supplies; plate mail, chainmail, or leather; shield; sling and 20 stones; pack |
| Magic-user | dagger; supplies; lantern; 3 flasks of oil, or 1; pack |
| Thief | dagger; thieves' tools; supplies; leather; sword; sling and 20 stones; pack |
| Elf | sword; supplies; plate mail, chainmail, or leather; long bow and 20 arrows, or a shield; pack |
| Halfling | short sword; sling and 20 stones; supplies; plate mail, chainmail, or leather; shield; pack |

"Supplies" are four purchases: 6 torches, a tinder box, 7 days of standard rations, and a waterskin. "Pack" is three: a backpack, 12 iron spikes, and a rope.

- **When the gold is short.** The character goes through the list in order. Where there's a choice, they buy the first item the gold covers, and they skip a purchase it doesn't cover and go on to the next. The gold left over stays in their purse.
- **What everyone can afford.** The least gold the dice give is 30, so every character has a melee weapon, every cleric has a holy symbol, which the Cleric page says a cleric "must carry", and every thief has the thieves' tools that opening locks requires.
- **What's equipped.** The character wears and wields everything in the kit that can be worn or wielded. A long bow takes two hands, so an elf buys either the bow or a shield.

Locked by `test_party_generation.py::TestKits`.

### Generated parties: characters above first level

The SRD has no procedure for a player character who starts above first level. A character that `generate_party` rolls at a higher level has:

- The experience that their class's level starts at, and no more.
- The first level's hit die, with the ruleset's options for it, and then a die for each level that adds one, as if they had gained the levels in play.
- The number of spells their class's table gives at that level.
- The kit, bought from the same 3d6 × 10 gold pieces, and no magic items.

A class that doesn't reach the level is closed to the character, so a party above 8th level has no halfling.

Locked by `test_party_generation.py::TestAboveFirstLevel`.

### Generated parties: spells already memorized

The SRD's Spells page says "A spell caster can memorize new spells once a day, after an uninterrupted night’s sleep", and says nothing of what a new character has in mind. Under that rule alone, a new magic-user enters the dungeon with no spell. A character that `generate_party` rolls therefore arrives with their spells memorized, and can cast on the first day:

- Every slot the character's level gives has a spell of its level, drawn from their class's list, in its normal form. A 1st-level cleric has no slots.
- The draw at each spell level is among the spells osrlib applies: those with at least one mode that the catalog doesn't mark as manual. For a manual mode, osrlib spends the slot and leaves the result to a referee, and a table that rolls its party in one call may have no referee. Where osrlib applies no spell of a level, the draw is among all of them.
- A caster gets a spell more than once only when they have more slots of its level than osrlib has spells to draw from. The Spells page says characters "may opt to memorize the same spell twice", which osrlib reads as leave to repeat a spell and not as a limit of two, here and in [`PrepareSpells`][osrlib.crawl.commands.PrepareSpells]. A 14th-level cleric, for example, memorizes *raise dead*, the one 5th-level cleric spell osrlib applies, four times.
- The spell book of a magic-user or an elf "contains exactly the number of spells that the character is capable of memorizing", as the Spell Books page says. At each level it has every spell they memorized, and when one of those repeats, the rest are drawn without repeats from the level's other spells, which osrlib doesn't apply.
- The repeats, and the spells in a high-level book that osrlib doesn't apply, both come from how few high-level spells osrlib applies today. [Issue #913](https://github.com/mmacy/osrlib-python/issues/913) tracks applying more of them.

Afterwards the rule applies as usual: a caster prepares a new selection after a night's sleep. A character from [`create_character`][osrlib.core.character.create_character] still starts with nothing memorized.

Locked by `test_party_generation.py::TestSpells`.

### An adventure's size

[`measure_adventure`][osrlib.crawl.adventure.measure_adventure] gives an adventure a coarse size that a player may see before play. The SRD has no such measure, so the limits are osrlib's: up to 23 areas is small, 24 to 54 is medium, and 55 or more is large. They're halfway between the 13, 34, and 75 rooms of the generator's sizes, so a generated adventure measures as the size it was asked for. The counts of levels, areas, and keyed encounters are for the author and the referee, because a party finds out how deep a dungeon goes by playing.

Locked by `test_adventure_metadata.py::TestMeasureAdventure`.

### NPC adventuring parties: generation

For basic and expert adventurers, osrlib makes these rolls on the `npc_party` stream.

1. One d6 alignment roll for the whole party.
2. For each member, the d8 row for class and level, then the level dice for the party's kind: 1d3 for a basic party, and the row's dice for an expert one. The compiler checks the demihuman level limits.
3. Ability scores of 3d6 in order. Class requirements are skipped, because the printed d8 row is authoritative, and re-rolling for a requirement would contradict it.
4. Hit points: the first-level hit die, then one `level_up` roll for each level above first.
5. Spells: picks with equal chance for each slot. An arcane caster's book holds exactly the spells it memorizes.

Equipment:

- Members wear a fixed set of equipment for their class, the SRD's "Basic equipment appropriate to their class" made concrete, with plate armour for expert clerics, dwarves, and fighters.
- The dwarf's battle axe is two-handed, so the dwarf carries the set's shield instead of using it.
- When a rolled one-handed magic weapon replaces a member's two-handed weapon and leaves no two-handed weapon wielded, as when a dwarf's sword +1 replaces the battle axe or an elf's sling +1 replaces the long bow, the member takes up the best shield they carry, if their class may use one. The shields are weighed as a rolled shield is, by the armour class every test shows, so the shield can be a magic one or a cursed one that tests as a shield +1, and the member then fights at their real armour class.
- The set's generic Axe and Bow resolve to `battle_axe` and `long_bow`.
- The elf's set has a quiver of 20 arrows, and the halfling's has 20 sling stones. The SRD prices sling stones as "Free" with no lot, so their compiled lot is one stone, and the set grants 20, osrlib's number, as many as a quiver of arrows holds. A member who wields a rolled bow +1 or sling +1 and carries nothing it fires gets 20 arrows or 20 sling stones, so the launcher can shoot. That takes no draw and no id.

Treasure:

- Expert members roll Expert magic items at 5% per level for each suitable sub-table. Basic parties get none, per RAW's note that this is for Expert parties only. Rolls the member's class can't use are ignored, and better weapons and armour are equipped. The Adventuring Parties page says "Rolled items that cannot be used by the NPC should be ignored (no re-roll)", and osrlib reads that as the class's armour and weapon policies and the item's usability. An item the class can use is kept even when the member's hands are full: a fighter who wears a shield carries a rolled two-handed axe +1 or bow +1.
- Enchanted ammunition is usable only with a weapon that fires it, so a member keeps rolled arrows or bolts, carried, when a weapon they wield fires them, and drops them otherwise. With the built-in equipment, that's an elf who rolls arrows for its long bow or bow +1. Keeping a stack takes no draw and no id, because the stack was rolled and numbered before the choice.
- A rolled magic weapon is compared with the first wielded weapon that makes the same kind of attack, melee or missile. It beats a mundane weapon. It beats an enchanted one when its attack bonus is higher, or when the bonuses are equal and its average damage, with its damage bonus, is higher, so a sword +1 (1d8) beats a war hammer +1 (1d6). The winner is wielded in that weapon's place, and the other goes into the member's carried items. A weapon that makes both kinds, such as a dagger, is compared with the first wielded weapon that makes either kind. A wielded weapon of the other kind stays, so a halfling who rolls a sword +2 keeps the sling. The rolled weapon goes on only where a player's would, so a two-handed one stays in the pack of a member who wears a shield. An NPC knows no more than a player does, so a cursed sword whose curse isn't revealed is compared as a sword +1, the way a cursed shield or suit is compared as the +1 item every test shows (see [Magic items enter play unidentified, identify on first meaningful use, and curses stick](#magic-items-enter-play-unidentified-identify-on-first-meaningful-use-and-curses-stick)). The Swords page says the curse takes hold "Once the sword has been used in combat" and prints no test result, so osrlib reads the sword the way the Armour and Shields page reads armour. So a thief's cursed sword -1 keeps its place against a rolled dagger +1, and in a battle the NPC fights at the sword's real penalty.
- A rolled magic staff counts as a magic weapon only when its swing takes a bonus, which is the staff of snakes and the staff of wizardry (see [Every magic staff is a staff](#every-magic-staff-is-a-staff)). So an elf who rolls a staff of wizardry wields it in place of the sword. A magic-user carries a rolled staff of wizardry and keeps the dagger, because a rolled staff is unidentified and a magic-user can wield one of the three staves only once it's identified. A cleric, who wears a shield, carries a staff of snakes. Staves roll before swords, and a sword +1 rolled after a staff of wizardry replaces it, because the bonuses are equal and the sword's 1d8 averages more than the staff's 1d4. Every other staff swings as a mundane staff, and the member carries it. A staff whose powers the member's class can't use is ignored, though the class could swing it as a mundane staff, because each staff's page restricts the item itself, for example "Usable by arcane spell casters only", and the Adventuring Parties page says "Rolled items that cannot be used by the NPC should be ignored (no re-roll)".
- The group shares one bundle of treasure types U and V, rolled on the treasure stream.

Locked by `test_npc.py`, `test_npc_magic_weapon.py`, `test_magic_ammunition.py`, and the NPC-party golden.

### NPC parties in play: encounter sides like any other

An NPC party fights as an encounter side, like any monster group.

- `SpawnNpcParty` and wandering `npc_party` rows field a real generated party. Their count dice stay on the wandering stream.
- `EncounterGroup.monster_ids` contains the ids of combatants, monsters and NPCs alike.
- The roster event is visible only to the referee, so players learn what a party is made of by fighting it.
- An NPC group checks morale at the Veteran's morale score of 9, always counts as intelligent for distraction, and is worth XP as if each level were a Hit Die, recorded under `npc:<class_id>`. An NPC normal human, at level 0, is worth the XP of a monster of less than 1 Hit Die, because the Normal Human page gives them half a Hit Die. Locked by `test_normal_humans.py::TestCustomLevelZeroClasses::test_a_defeated_npc_normal_human_is_worth_less_than_1_hit_die`.
- The default `NpcPartyPolicy` heals an ally below half hit points with the best cure it has, drinks a healing potion when no NPC of its group casts a cure that round, casts automated attack spells highest level first, shoots at more than 5' at a member within its weapon's long range, and otherwise melees.
- NPC casters declare at the start of the round, and can be disrupted exactly like the party's casters. An NPC party that is running, because it failed morale or because its living members are all turned or afraid, declares nothing.
- An NPC caster picks a spell only when `validate_cast` accepts it with the targets and the distance the cast resolves with: the member it picked at that member's distance, every missile at that member, an area spell at the nearest member's distance, and a cure on its own group at 0'. The policy measures the range where everyone stands when the round starts, as the session does for a party member's declared cast, and doesn't count on a move later in the round, such as the NPC group's close or a party member's advance. That's osrlib's reading of the Combat page's rule "The spell caster cannot move and cast a spell in the same round." osrlib applies the rule to the range check alone. An NPC group stands at one distance from the party, so a caster whose groupmates close still moves with the group in the round it casts. When `validate_cast` refuses the cast, the NPC takes its next action, so a caster beyond its spell's range shoots or closes, and a silenced cleric fights instead of healing. When the spell comes up, the session checks it again. A spell that something earlier in the round made illegal fizzles as a party member's does in the magic phase: the NPC loses the memorized copy, and a `SpellDisruptedEvent` at `magic.cast.fizzled` states the rejection code in its `reason`. A spell aimed at a target who has died since the round started, a member or an NPC of the caster's own group, fizzles with `magic.cast.unknown_target`, the code a party member's cast at a dead monster fizzles with. That includes *magic missile* with every missile at that target. The session declares an NPC's cast only when the rules allow it as the round starts, whatever policy chose it, as it refuses a party member's cast before the round. So a cast that a policy of your own declares for a weakened or silenced NPC, or at a target already dead, invisible, or out of range, isn't declared, the NPC keeps the copy, and that action does nothing that round. The fizzle is only for what changes after the declaration.
- An NPC attacks with the first enchanted weapon it wields that makes the attack, and with the first mundane one only when it wields no enchanted one. That covers an NPC built by hand and one from a save made before osrlib replaced the kit weapon. A cursed sword counts, because the Swords page says a character under its curse "will favour the sword and use it whenever possible". The players never identify an NPC's items, so the attack event names an unidentified magic weapon by the mundane weapon underneath, a "Sword" for a sword +1 or a sword -1, cursed. A party member's attack names the weapon in full, because that attack identifies the weapon in the same command. Only the name is masked. The attack's `modifier` still includes the weapon's bonus or penalty, and a hit's `DamageDealtEvent` still has `magic` in its `keys`, as they do for a party member's attack.

Locked by `test_npc.py`, `test_npc_magic_weapon.py`, `test_npc_spell_picks.py`, `test_npc_stale_targets.py`, and `test_battle.py`.

### Town services: full-value selling, coin exchange, and the temple's six services

`SellTreasure` pays a valuable's exact rolled value to its carrier, because appraisal is exact: the engine knows each valuable's rolled value and doesn't estimate it (see [the treasure compiler](#the-treasure-compiler-entry-grammar-magic-clauses-and-treasureref-semantics)). Magic items have no fixed sale value, so the session refuses to sell one with `town.sell.no_fixed_value`. Pricing one is left to the game. A valuable that the adventure still depends on isn't for sale ([A valuable the adventure needs isn't for sale](#a-valuable-the-adventure-needs-isnt-for-sale)).

`ExchangeCoins` changes a member's coins at the rates of the SRD's "Coin Conversion Rates" table, whose "Value in cp" row is 500, 100, 50, 10, and 1 for pp, gp, ep, sp, and cp, with no fee ([#509](https://github.com/mmacy/osrlib-python/issues/509)). The SRD gives the rates and no rule for who exchanges coins or at what cost, so osrlib reads the rates as what any town pays. Value is never created or lost: the session refuses an exchange into one denomination that doesn't come to a whole number of coins with `town.exchange.inexact`, and an exchange `into="fewest"` gives the fewest coins of the same value, largest denomination first. The exchange takes no game time. It lets a party lighten its purses in town, because every coin weighs 1 whatever its metal. Locked by `test_town_coins.py`.

`PurchaseHealing` offers six services. The SRD lists no temple prices, so osrlib sets these standard prices:

- Cure light wounds, 25 gp.
- Cure serious wounds, 100 gp.
- Cure disease, 150 gp.
- Neutralize poison, 150 gp.
- Remove curse, 200 gp.
- Raise dead, 1,500 gp.

An adventure can set a different price for any service in `TownSpec.healing_prices`, and a service it doesn't list costs the standard price ([#162](https://github.com/mmacy/osrlib-python/issues/162)). A price is 0 or more, and 0 makes the service free. The prices are part of the adventure, so a save contains them and a replayed purchase charges what it charged the first time. The standard table, `HEALING_SERVICES`, is read-only.

Each service casts the real spell through the kernel and honours the windows in the death record: raise dead's day limit and the 14-day weakness. Remove curse also unsticks cursed equipment and lifts a lasting modifier marked as a curse. Every service works in any town with a temple, whatever its free-text `services` says ([The places a town lists](#the-places-a-town-lists)).

The temple cleric casts the first usage of the service's spell, unless the command names another in `spell_mode` ([#368](https://github.com/mmacy/osrlib-python/issues/368)). The temple sells cure light wounds in both of the SRD's usages: `heal`, the first, and `cure_paralysis`, which ends the member's paralysis. Every other service is sold in its spell's first usage alone. The other usages of the temple's spells are cure disease's `kill_green_slime`, neutralize poison's `items`, and raise dead's `destroy_undead`. The first two are manual usages, which the session can't resolve, so the party would pay for a cast that changes nothing. Raise dead's `destroy_undead` usage destroys an undead monster, and the patient is a party member, who is never undead. The temple refuses those three with `town.healing.mode_not_offered`, and a key the spell doesn't have with `magic.cast.unknown_mode`. The price is the same for every usage of a service.

The temple cleric is of the lowest level that can cast the service, unless the command sets `caster_level` ([#226](https://github.com/mmacy/osrlib-python/issues/226)). A higher level lets the temple raise a member who died days ago. Raise dead reaches back 4 days for each caster level above 7th, so the default level 7 cleric raises only a member who died less than a day ago, and a level 9 cleric raises one dead up to 8 days. The session refuses a level below the lowest that can cast the service, or above 14, the highest cleric level, with `town.healing.caster_level_out_of_range`. The price is the same at every level. A game that wants a higher-level priest to cost more sets the town's price.

The temple refuses a service that would do nothing, with `town.healing.no_effect` ([#167](https://github.com/mmacy/osrlib-python/issues/167), [#363](https://github.com/mmacy/osrlib-python/issues/363)). The rejection's `reason` param, given here in parentheses, names the case:

- Cure light wounds' `cure_paralysis` usage on a member who is dead (`dead`) or isn't paralysed (`not_paralysed`), checked in that order.
- The healing usage of cure light wounds or cure serious wounds on a member who is dead (`dead`), `weakened` (`weakened`), `diseased` (`diseased`), or at full hit points (`full_hit_points`), checked in that order. Neither condition lets a member heal by magic, so the spell would restore nothing.
- Cure disease on a member who isn't diseased (`not_diseased`).
- Neutralize poison on a member who is neither poisoned nor dead of poison within the spell's 10-round window (`not_poisoned`).
- Remove curse on a member who carries no item whose curse has been revealed and has no item curse's effect, such as a ring of weakness's or a cursed scroll's, and no lasting modifier marked as a curse (`not_cursed`). These are the things the spell lifts.
- Raise dead on a living member (`not_dead`), on a dead member whose death the session didn't record (`no_death_record`), or on a member dead longer than the spell reaches at the cleric's level. That case is `caster_level_too_low` when a higher temple cleric could raise the member, and `dead_too_long` when none could. The session judges the reach with the same check the spell uses when it resolves, so the temple and a cleric's cast can't disagree.

The usage check runs first, the level check second, and the funds check third, so a party that can't pay gets `items.purchase.insufficient_funds`, not `town.healing.no_effect`. Like every refusal, these take no coin, no draw, and no time.

The player view states the temple's answer before the purchase, from the same checks the command makes. `PlayerView.town_healing_rejections` is empty for a member and service when some cleric level from the service's minimum to 14 can perform it, and `town_healing_caster_levels` gives the lowest such level. Otherwise the rejections are those of a purchase at the default level. Whether the temple sells a service never gets worse with the level, because only raise dead's reach depends on it, so the view tries the lowest and the highest level and searches between them only when the two differ. `town_healing_rejections` and `town_healing_caster_levels` answer for each service's first usage, and `town_healing_mode_rejections` answers for each usage of cure light wounds, the one service the temple sells in more than one usage. `town_healing_funds_gp` is the sum of each purse's whole gold pieces, the number the funds check compares with the price.

The temple charges the party, not the patient:

- The fee comes from the treated member's purse first, then from the other members' purses in marching order, dead members included.
- Each purse pays in whole gold pieces. It pays the smaller of two amounts: what's still owed, or its total value rounded down to a whole gold piece. It keeps any value below a gold piece.
- Once the fee is paid, the purses after that pay nothing. The temple never takes value below a whole gold piece from any purse.

A purchase of equipment is paid the same way, with the buyer's purse first ([#907](https://github.com/mmacy/osrlib-python/issues/907)). The SRD doesn't say whose coin buys the party's gear. In 2.36.0 only the buyer paid, so a party that could afford a suit of armour together had to move coins between its members first. A price at a feature and a retainer's pay still count the purses to the copper piece, not to the whole gold piece ([#937](https://github.com/mmacy/osrlib-python/issues/937)).

So what the party can spend in town is the whole gold pieces in each purse, not the purses' total worth. A party whose whole gold pieces fall short is refused with `items.purchase.insufficient_funds` and keeps every coin. For example, at 10 sp to 1 gp, two members who each have 12 gp and 5 sp are worth 25 gp between them, the fee for cure light wounds. Each purse can pay only 12 whole gold pieces, though, so together they pay 24 gp, and the party can't buy the service.

Raise dead is the reason the party pays. The patient is a corpse, no rule gives a corpse coin, and a party that splits its treasure never has 1,500 gp in one purse. So the documented revival flow (game over, `PlaceParty` to town, raise dead) works only if the party's purses can pay together. Locked by `test_award.py::TestTownServices`, `test_award.py::TestPooledHealingFees`, `test_rules_calls.py::TestTempleRefusesAUselessService`, `test_temple.py`, `test_temple_services_view.py`, `test_temple_spell_modes.py`, and `test_long_commands.py::TestAPurchase`.

### Listener-returned events are authored events

A listener returns only the events it creates itself.

- A listener that reacts by running referee commands, like the fetch-quest pattern, must not return those commands' events. The nested `execute` already logged them, and returning them would log them twice.
- So a replay of the command log runs without listeners, and matches the original event for event.
- The listener's stored state belongs to the game. Saves restore it, the game registers the listener again, and replay never re-derives it.

Locked by `test_session.py` and the phase 5 milestone golden.

### Generated levels: the accretion layout

The SRD's "Designing a Dungeon" procedure has you map the dungeon (step 3) but gives no procedure for drawing the map, so the layout that [`generate_level`][osrlib.crawl.generation.generate_level] and [`generate_dungeon`][osrlib.crawl.generation.generate_dungeon] use is osrlib's. osrlib calls it accretion: the level grows outward from the cell where the party arrives, and each new piece attaches to a wall of the floor laid so far. osrlib calls every room or corridor cell floor, and the shortest route between two cells a path, whose length is its number of steps.

1. The arrival cell goes near a side of the grid for the top level, or anywhere for a level the party reaches by stairs, with a short passage leading from it.
2. Growth places every room that isn't hidden. It starts with a spine of rooms at the ends of long passages into open rock, so the level spreads across the grid first. Then it attaches rooms to rooms, rooms to corridors, passages with a room at the end, rows of like rooms along a corridor, suites of small rooms around one room, and wings, which are blocks of three to six rooms that share walls and open into each other. A site is scored by the rock in front of it, so growth branches toward open space instead of extending the newest piece.
3. Hidden rooms go in after every other room (see [Generated levels: hidden rooms](#generated-levels-hidden-rooms)).
4. Loops follow: short connecting passages and doors in shared walls, each only where the path between its two sides is long, so a loop saves a real walk.
5. The doors are rolled (see [Generated levels: door odds](#generated-levels-door-odds)), the stairs down go where the path from the arrival cell is longest, and a few dead-end passages and alcoves of one or two cells go in last.

Rules against corridor tangles keep corridors one cell wide and apart from one another, and a room accepts new pieces only up to a number of exits that grows with its size, so no room becomes a hub. A room is never smaller than 4 cells. Every level gets exactly the number of rooms you ask for. The layout divides the grid into fixed 2 by 2 blocks, and it places a piece only if one untouched block is left for each room still owed. When growth fails 60 times in a row, a fallback that draws nothing places a 2 by 2 room in the nearest untouched block. The rooms are numbered in order of the length of the path from the arrival cell, and each room's area id is its number as a string, such as `"1"`, as a room drawn in a map editor gets.

Within one osrlib version, the same settings and stream state give the same level. A later version can lay out a different level from the same seed, so no golden file checks a generated level.

Locked by `test_generation.py`, `test_generation_quality.py`, and `test_generation_smoke.py`.

### Generated levels: door odds

The SRD gives no frequencies for doors: "Doors are common in many dungeons, some hidden, some obvious, some locked, and some stuck." The odds that [`LayoutSettings`][osrlib.crawl.generation.LayoutSettings] uses by default are osrlib's, in whole percentages:

| Door | Stuck | Locked | Secret |
| --- | --- | --- | --- |
| With a corridor on at least one side | 14 in 100 | Never | Never |
| Between two rooms | 6 in 100 | Never | Never |
| On a loop connection | By its sides, as in the first two rows | 17 in 100 | 10 in 100 |
| Into a hidden room | Never | Never | Always |

Stuck doors are uncommon, so the party forces a door now and then rather than on most routes. Only a loop connection, a door or passage between two places that were already connected, can have a locked or secret door, so neither is ever the only way to anything but a hidden room. A stuck door can be on the only way, because forcing it is how the party gets through. A secret door is never also stuck or locked. Each door's dice are rolled whatever the odds, so changing the odds moves none of the draws that lay out the rooms, the corridors, and the loops. Changing only the stuck odds changes nothing on the map but the doors. Locked and secret doors block the path that numbers the rooms, places the stairs, and decides where the last dead-end passages and alcoves can attach, so changing their odds can change the room numbers, the stairs cell, and those last passages.

Locked by `test_generation.py`.

### Generated levels: hidden rooms

A generated level has a few hidden rooms by default, one for every 12 rooms, rounded down. A hidden room is a plain rectangle of 2 or 3 cells a side whose only way in is one secret door, and nothing lies beyond it, because every later step of the layout leaves hidden rooms alone. The SRD's "some hidden" doors suggest such rooms without saying how many there are or where they go, so osrlib chose this. The hidden rooms count toward the room total and take the highest numbers, so a gap in the numbers near the entrance never gives one away. [`GeneratedLevel.hidden_room_ids`][osrlib.crawl.generation.GeneratedLevel.hidden_room_ids] lists them. On a crowded level a hidden room can find no place that leaves room for the hidden rooms after it, and then it's placed as an ordinary room, so a level can have fewer hidden rooms than its settings ask for.

Locked by `test_generation.py`.

### Generated adventures: a lair on each level

The SRD's room dice give a level its monsters and treasure one room at a time, and nothing among them stands out as the level's goal. [`generate_adventure`][osrlib.crawl.generation.generate_adventure] therefore keys one lair on each level before it stocks the other rooms, unless you pass `lairs=False`. The SRD says to note "Monsters, treasures, and areas that play an important role in the adventure" first, but it gives no rule for choosing them, so the lair is osrlib's choice:

- The lair is the highest-numbered room that isn't hidden. The rooms are numbered by the length of the path from the arrival cell, so it's the room farthest from where the party arrives on the level.
- Its monsters come from one row of the level's encounter table, picked with one draw among the rows whose every monster has a lair treasure type. Every encounter table has such rows. The number of monsters is the row's number appearing, rolled as for a wandering group, not the larger number that a stat block gives for a lair.
- The room's keyed encounter has `hoard=True` and `in_lair=True`, so the session rolls the monsters' lair treasure when the party first meets them, and any alternative a stat block gives for monsters met in their lair applies.
- The SRD matches a monster's Hit Dice to the dungeon level, so the lair's monsters suit the level as the rest of its monsters do.

The lair's draws come first on the level's stocking stream, and the room stocking then leaves the lair alone, because it already has an encounter.

Locked by `test_generate_adventure.py`.

### Generated adventures: treasure in every hidden room

The SRD says nothing about what a room behind a secret door holds. [`generate_adventure`][osrlib.crawl.generation.generate_adventure] puts treasure in every hidden room, so finding one is worth the search. A hidden room is stocked like any other room first. Then, when it has no treasure, it gets the unguarded treasure for its level, from the bands on the SRD's *Designing a Dungeon* page, which the session rolls when the party first enters. Every band gives silver, so the room always holds coins. A hidden room whose monsters keep a lair hoard gets the unguarded treasure as well, because a hoard can come up empty: some monsters keep no lair treasure type, such as wolves, and every entry of a treasure type is a percentage chance. This step draws nothing at generation time, so it moves no other draw. A hidden room can still hold monsters or a trap as well as its treasure.

Locked by `test_generate_adventure.py`.

### The tactical grid: 5-foot squares and a step cost of 2 or 3

[`osrlib.core.tactical`][osrlib.core.tactical] measures a battle map in squares 5' on a side, two by two to a dungeon cell. The SRD gives movement and range in feet and has no grid, so the grid and its costs are osrlib's:

- A step to one of the four squares that share a side costs 2 movement points, and a step to one of the four diagonal squares costs 3. A diagonal crosses about 7', so it costs half as much again as a straight step.
- The Combat page says "Combatants can move up to their encounter movement rate each round", and the Encounters page says "a character can move up to one third of their base movement rate per round in feet". [`movement_points`][osrlib.core.tactical.movement_points] turns that rate into points: the rate in feet times 2, divided by 5, rounded down. A 40' rate is 16 points, which is 8 straight steps or 5 diagonal ones.
- A combatant whose rate is above 0 but gives fewer than 2 points, such as the grey ooze's 3' a round, gets 2 points, one straight step. Rounding it to nothing would hold the creature still for the whole battle, which no SRD rule does.
- Range uses the same costs. [`distance_points`][osrlib.core.tactical.distance_points] is the cost of the cheapest path on an empty map, and [`distance_feet`][osrlib.core.tactical.distance_feet] is 2.5' a point, rounded down. One diagonal square is 7' away, and two are 15'.

Locked by `test_tactical.py::TestMovementCosts`.

### The tactical grid: a diagonal step can't cut a corner

A diagonal step passes between two squares, the ones that share a side with both its ends. The step is allowed only when both ways round the corner are open: neither of those two squares is blocked, and none of the four edges between them and the two ends is a wall. So a combatant can't slip diagonally past the end of a wall or the corner of a pillar. Other combatants don't make a corner, so a combatant can step diagonally between two enemies who stand corner to corner. The SRD has no grid, so this is osrlib's ruling. Locked by `test_tactical.py::TestDiagonalCorners`.

### The tactical grid: melee reaches the eight neighbouring squares

The Combat page says melee attacks "Are possible when opponents are 5’ or less from each other", and missile attacks "Are possible when opponents are more than 5’ from one another". On the grid, osrlib reads "5’ or less" as the eight squares around a combatant, the diagonal ones included, although a diagonal square is about 7' away by range. [`adjacent`][osrlib.core.tactical.adjacent] returns whether two squares are within 5' in this sense:

- A wall between two squares that share a side breaks their adjacency.
- A diagonal neighbour is adjacent only when the corner between them isn't cut, by the rule for a diagonal step above.
- Other combatants don't break adjacency.

Locked by `test_tactical.py::TestAdjacency`.

### The tactical grid: line of sight runs between square centres, and a corner needs both ways open

The Combat page says a spell's target "must be visible to the caster", and that a target behind complete cover "cannot be hit". It doesn't say how to decide what a creature sees on a map. [`has_line_of_sight`][osrlib.core.tactical.has_line_of_sight] draws a straight line from the centre of one square to the centre of the other:

- The line is blocked when it crosses a wall or passes through a blocked square.
- When the line passes exactly through a corner where four squares meet, it goes through only when both ways round the corner are open, by the same test as a diagonal step. So a line that grazes the end of a wall or the corner of a pillar is blocked, and two diagonal neighbours see each other exactly when they're adjacent.
- The test uses whole-number arithmetic, so it's exact, and it gives the same answer from either end.
- Creatures never block sight in the kernel. Light, darkness, and invisibility are the caller's to apply.

Locked by `test_tactical.py::TestLineOfSight` and `test_tactical_properties.py::test_line_of_sight_matches_an_exact_segment_walk`.

### The tactical grid: facing and the rear arc

The Thief page says "When attacking an unaware opponent from behind, a thief receives a +4 bonus to hit and doubles any damage dealt." The SRD doesn't define "behind" on a map, so osrlib does:

- A combatant faces one of eight directions, a [`Facing`][osrlib.core.tactical.Facing]. [`facing_toward`][osrlib.core.tactical.facing_toward] gives the direction from one square toward another. Each direction covers 45 degrees, and the boundary between two directions has a slope of tan 22.5 degrees, which is irrational, so no square lies on it and there's never a tie.
- The rear arc is the direction opposite the defender's facing and the two directions either side of it. [`in_rear_arc`][osrlib.core.tactical.in_rear_arc] places an attacker in it when the direction from the defender to the attacker is one of those three. For an attacker next to the defender, that's the three squares behind. Farther away, it's the 135 degrees behind.

Whether the defender is unaware is the caller's to decide. Locked by `test_tactical.py::TestRearArc` and `test_tactical.py::TestFacingToward`.

### The tactical grid: the squares an area of effect covers

The SRD sizes each area in feet, like *fire ball*'s "20’ radius sphere" or a dragon's cone, "2’ wide at the mouth, 30’ wide at far end". [`area_squares`][osrlib.core.tactical.area_squares] lists the squares an area covers on the grid. A square is covered when its centre lies inside the shape, measured from the centre of the origin square:

- A `sphere`, and a `cloud` with a `diameter_feet` such as the sea dragon's "20’ diameter" spittle, covers each square whose centre is within the radius, the edge included. A 20' radius covers 49 squares.
- A `cube` or a `square`, such as *death spell*'s "60’ cube area" or *bless*'s "20’ square area", is a block centred on the origin's centre. A centre on its north or west side is inside and one on its south or east side isn't, so the block is exactly `side_feet / 5` squares a side. A 10' cube covers the origin and the squares west, north, and northwest of it.
- A `line`, such as *lightning bolt*'s "60’ long and 5’ wide", and a `cloud` with a length and a width, such as the gorgon's "Cloud 60’ long, 10’ wide", is a strip that starts at the origin's centre and runs its length toward the aim square. The aim can be any square, and it sets only the direction. A centre at the start is inside and one at the far end isn't, so a 60' line along a row covers 12 squares. A centre on the strip's left side, looking along it, is inside and one on its right side isn't, so a 10' strip along a row is 2 squares wide. A cloud's height is ignored, because the grid is flat.
- A `cone` is the same strip, widening evenly from its mouth to its far end, as the SRD's "60’ long and 30’ wide at the far end" for a wand of cold. A cone that lists no mouth width starts at a point.
- A cone is never narrower than one square, so for coverage its width at any distance is at least 5'. A dragon's 2' mouth is narrower than a square, so near the dragon the cone covers what a strip 5' wide along its axis covers, and it widens past that farther out. Without the floor, a narrow cone aimed between the eight compass directions would miss the squares next to the creature that breathes, and the squares it covers wouldn't connect to it. A line, and a cloud with a length, has the same floor, and no strip is shorter than one square either, so the squares any area covers always connect to its origin.
- The origin square is always covered. The caller chooses it: for a breath weapon or a wand, the square of the creature that breathes or wields it, and for a spell that goes off at a point, such as *fire ball*'s "point within range", the square the caster picks.

A wall stops an area. A square is covered only when the origin has line of sight to it, by the rule above, so a *fire ball* doesn't burn through a wall, and a blocked square is never covered. The rule is the same for every shape, and it's made for each square on its own: a square is covered only when the origin sees it. So a wall across the whole width of a strip ends it there, but a pillar that hides part of a wide strip leaves only the squares behind it uncovered, and the strip goes on past it on either side. *Lightning bolt*'s page also says "If the *lightning bolt* hits a solid barrier before its full length is reached, it is reflected and travels for any remaining distance of its full length in the direction of the caster." The kernel doesn't cover the reflected part, so the caller applies it.

Locked by `test_tactical.py::TestAreaShapes`, `test_tactical.py::TestAreasStopAtWalls`, `test_tactical.py::TestCatalogShapes`, and `test_tactical_properties.py::test_every_covered_square_connects_to_the_origin_on_an_open_field`.

### The tactical grid: the battlefield built from the dungeon map

For a dungeon battle, osrlib builds the battlefield from the level unless the referee supplies one. On encounter distance, the Encounters page says "The situation in which the encounter occurs often determines how far away the monster is. If there is uncertainty, the encounter distance may be determined randomly", and for a dungeon that's "2d6 × 10 feet". So the map has to reach at least as far as the distance the encounter opens at. [`derive_field`][osrlib.crawl.tactical.derive_field] builds it by flooding out from the party's cell:

- The flood crosses open edges and open doors. A wall, a closed door, and the side of a cell that a passage leaves by stop it. Stairs, trapdoors, and chutes are floor, and no transition is a way off the field.
- A keyed room is taken whole. Once the flood enters a cell of an [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec], it takes every cell of the area it can walk to from there without leaving the area, however far, so a fight in a room has the whole room.
- Along a corridor, the flood runs the distance it's asked for plus [`CORRIDOR_MARGIN_FEET`][osrlib.crawl.tactical.CORRIDOR_MARGIN_FEET], 30 feet, counted in 10-foot steps along the way it walks. The margin leaves room for the monsters' group behind their anchor and for the party's back ranks.
- The field spans at most 64 cells each way, so that at 2 squares to a cell it fits the largest battlefield, 128 squares a side. The window starts 32 cells west and north of the party's cell and moves as little as it has to in order to stay on the level. A room larger than the window is cut at the window's edge.
- Where the flood stops at open floor or an open door, the edge is an exit, and crossing either of its two square edges leaves the battle. An exit across an open door records the door's reference, so the door can close.
- A closed door on the field's edge is a door exit, recorded with its door reference and both square edges. It's a wall on the battlefield and not an exit while it's closed.
- A closed door and an open door with field cells on both sides are recorded the same way, as a door between two field cells.
- [`DerivedField.open_door`][osrlib.crawl.tactical.DerivedField.open_door] and [`DerivedField.close_door`][osrlib.crawl.tactical.DerivedField.close_door] change a door by its reference and return a new field. A door between two field cells opens by removing its two edges from the battlefield's walls, and closes by adding them back. The squares beyond a door exit are blocked or off the map, so a door exit opens by becoming an exit across an open door: its two edges join the battlefield's exits, and they stay listed walls wherever they aren't on the battlefield's boundary, because the kernel needs a listed wall under an exit there. Such an exit closes by leaving the exits and becoming a door exit again. Opening a door doesn't add the ground beyond it to the field, because the field is the ground the battle opened on. A door opened and closed again, or closed and opened again, leaves a field equal to the one before, and nothing else on the field changes. [`door_on`][osrlib.crawl.tactical.DerivedField.door_on] names the door on a side of a square, and [`door_squares`][osrlib.crawl.tactical.DerivedField.door_squares] lists the squares that touch it: the two on the field's side of a door exit or an exit, and the four on both sides of a door between two field cells.
- A cell inside the field's rectangle that the flood didn't take is 4 blocked squares.
- The squares are numbered on the level, two to a cell, so cell `(x, y)` holds the squares from `(2x, 2y)` to `(2x + 1, 2y + 1)`, and the battlefield's origin is twice the field's northwest cell. A square's numbers are the same however far the flood ran, so the player view and the events never tell the players how far the field reaches into ground they haven't seen, and a front end draws the battle over its dungeon map without an offset.
- A secret door the party hasn't found is a wall, with no door record and no exit, as the player view shows it, so the map never gives the door away. [`door_edges`][osrlib.crawl.tactical.door_edges] reads which doors stand open and which secret doors the party has found the way the view does.

Locked by `test_tactical_field.py::TestCorridor`, `test_tactical_field.py::TestRoomOffACorridor`, `test_tactical_field.py::TestSecretDoor`, `test_tactical_field.py::TestRoomTooLarge`, `test_tactical_field.py::TestTransitions`, `test_tactical_field_properties.py::test_the_flood_takes_exactly_the_documented_cells`, `test_tactical_field_properties.py::test_walls_between_cells_match_the_level`, `test_tactical_field_properties.py::test_every_cut_and_every_door_has_its_record`, `test_tactical_field_properties.py::test_an_unknown_secret_door_is_the_same_as_a_wall`, `test_tactical_field_properties.py::test_squares_map_to_cells_and_back`, `test_tactical_field_doors.py::test_every_door_toggles_validates_and_toggles_back`, `test_tactical_field_doors.py::test_opening_a_door_agrees_with_deriving_the_field_with_it_open`, and `test_tactical_level_squares.py::test_the_players_see_the_same_squares_as_with_a_wall_where_the_hall_is`.

### The tactical grid: where the combatants start

The SRD says where an encounter starts only as a distance, and it leaves the party's formation to the players. The Party Organisation page says "players may decide to move in a two-column formation, with well-armoured characters in front, weaker characters in the middle, and a rear guard." Placement takes no random draw. On a hex, use the [open field](guides/tactical-combat.md#fight-on-an-open-field) unless the referee supplies a field. The following rules describe dungeon placement.

- [`choose_anchors`][osrlib.crawl.tactical.choose_anchors] puts the party's anchor on the front square at the party's left in its cell, for the way the party faces. The monsters' anchor is the square outside the party's cell, in the party's line of sight, whose distance from the party's anchor is nearest the encounter distance. Ties go to the square most nearly in the direction the party faces, counted in 45-degree turns, then to the smaller `y`, then to the smaller `x`. For a keyed encounter, the anchor is in the area's cells when any square there qualifies, because the monsters are in their room. When no square outside the party's cell qualifies, as in a closet with its door shut, the anchor is the square of the party's own cell that best meets the same tests.
- [`place_combatants`][osrlib.crawl.tactical.place_combatants] gives each side its own ground, split by walking cost: the party has the squares that cost no more to walk to from its anchor than from the monsters' anchor, and the monsters have the squares that cost strictly less from theirs. Each side then reaches all of its ground without passing the other side, and nobody starts across a wall from their side or in the other side's ranks.
- The party forms ranks behind its anchor, as seen from the monsters' anchor, with the first members in marching order in front, and nobody stands ahead of the front rank. A rank holds at most `columns` members, from the anchor's file outward, and only squares in the open from the anchor, whose walking cost is the straight-line cost. `columns` is [`Party.columns`][osrlib.crawl.party.Party.columns], so a party that hasn't set it stands as many abreast as the space allows, as it does in an abstract battle. Members beyond what full ranks hold widen the ranks, front rank first. Only then does a member stand round a corner from the anchor, nearest by walking cost first.
- The monsters fill their ground group by group, each group in its order, by walking cost from their anchor, then clockwise from the direction of the party. The caller can limit them to a set of squares, such as a keyed area's, so the monsters of a keyed encounter start in their room.
- Everyone faces the other side's anchor, and no two combatants share a square. When a side runs out of its own ground, the rest of its combatants are left unplaced, and the result lists them in order.

Locked by `test_tactical_field.py::TestAnchors`, `test_tactical_field.py::TestPlacement`, and `test_tactical_field_properties.py::test_placement_keeps_each_side_to_its_ground_in_path_order`.

### The tactical battle: whose turn it is

The Combat page's combat sequence has the side that wins initiative act first, through monster morale, movement, missile attacks, spell casting, and melee attacks, and then the other sides act "In initiative order." It doesn't say how the members of one side split the side's turn when each is moved on its own, and a battle on the grid moves them one at a time. osrlib's rulings:

- [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound] rolls [`roll_initiative`][osrlib.core.combat.roll_initiative] once for the round, for every party member and every monster on the field, on the combat stream. A monster group's fixed place and modifier apply as in an abstract battle, so a zombie's "Always lose (no roll)." puts its turns last.
- Under side initiative, the side whose turn it is acts as one block, and the ruleset's [`tactical_side_turns`][osrlib.core.ruleset.Ruleset.tactical_side_turns] says how the party's members share it. With `"phases"`, every member of the party's run starts their turn together, and any member whose turn isn't over may act, in any order. With `"combatants"`, the first command for a member starts their turn, and every other member is refused with `tactical.turn.not_yours` until [`EndTacticalTurn`][osrlib.crawl.commands.EndTacticalTurn] ends it.
- Under individual initiative, each combatant takes a whole turn in the rolled order, whatever `tactical_side_turns` says. The SRD has no delayed action, so `EndTacticalTurn` with `delay` set is osrlib's: it moves the member to the end of the round's order, once a round, and only before the member has moved. Under side initiative it's refused with `tactical.turn.delay_side_initiative`, because the members of a run already act in any order.
- `EndTacticalTurn` with no member ends the turn of every member who may act now, which passes the party's part of the order. With no member able to act, it's refused with `tactical.turn.nobody_acting`.
- A combatant who can't act when its turn comes, such as one who is dead, asleep, paralysed, or off the field, loses the turn with no event. A combatant asleep or paralysed when the round opens doesn't roll initiative.
- After every accepted command while a round is open, a referee's command included, the session settles the order: it skips each combatant who can't act and runs the monsters' turns up to the next member who can act or the round's end. A referee command that kills or puts to sleep the member whose turn it is therefore hands the turn on, and never leaves the round waiting for a command nobody can send. A turn command for a member who can't act is refused with `tactical.actor.cannot_act`.
- The monsters' turns run inside the command that hands the order to them, so the player never sends a command for a monster. When the party surprised the monsters, they take no turn in the first round, as the Encounters page says: "The surprised side cannot act that round." When the monsters surprised the party, their free round runs as soon as the battle opens, with no initiative roll, every monster on the field acting in the encounter's order.
- A round ends when every turn in it is over, with the clock's round and the end-of-round rules an abstract battle runs.

Every command names the member it moves or ends the turn of, and a command for a member whose turn it isn't is refused at no cost. Locked by `test_tactical_battle.py::TestDeclaringARound`, `test_tactical_battle.py::TestFixedPlaces`, `test_tactical_battle.py::TestPhases`, `test_tactical_battle.py::TestCombatants`, `test_tactical_battle.py::TestIndividual`, `test_tactical_battle.py::TestSettlingTheOrder`, and `test_tactical_battle.py::TestSurprise`.

### The tactical battle: moving, and moving in melee

The Combat page's "In Melee" section says "When in melee with a foe, only the following forms of movement are possible", and names two: "Fighting withdrawal: The combatant moves backwards at up to half their encounter movement rate. There must be clear space behind the combatant." and "Retreat: The combatant turns and flees from melee, moving up to their full encounter movement rate." [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] moves a member along a path of squares, and osrlib reads the section on the grid this way:

- A member's budget for a round is [`movement_points`][osrlib.core.tactical.movement_points] of their encounter rate, which encumbrance sets, doubled under *haste*, and the member can spend it over several moves in their turn. Crossing an exit costs a straight step.
- A member can cross a living ally's square but can't stop in it. An enemy's square blocks the way. A diagonal step can't cut a corner, as in the kernel.
- A combatant who stands next to an able enemy, one who isn't dead, paralysed, turned to stone, or asleep, is in melee. A member in melee moves only by the fighting withdrawal or the retreat they declared for the round in `DeclareTacticalRound`, and a move without one is refused with `tactical.move.in_melee`. A declaration needs an able enemy beside the member when the round opens.
- At a declarer's first move of the round, the session records the square the member stands on and the able enemies next to it, in [`TacticalRound.disengaging`][osrlib.crawl.tactical.TacticalRound.disengaging]. For the rest of the round, no step of the member's brings it nearer, in movement points, to any recorded enemy's current square than the step before, and every move must end out of their reach, on a square next to none of them. A step nearer is refused with `tactical.move.nearer_enemy`. A member who can't end a move out of reach has no clear space to move into, which the fighting withdrawal's "There must be clear space behind the combatant." requires, and the move is refused with `tactical.move.no_clear_path`. The record holds across the member's moves, so a member can't break off and come straight back in the same round, nor circle round an enemy. "moves backwards" and "clear space behind" become these tests, which the grid can check exactly.
- The rules above hold for a fighting withdrawal and a retreat alike. A fighting withdrawal's budget is half the member's rate, and a retreat spends the full rate.
- A move ends when the member steps next to an able enemy, because the member is then in melee. A move that goes on past such a square is refused with `tactical.move.illegal_step` and the problem `stopped`. A recorded enemy doesn't stop a withdrawal or a retreat, because the move is how the member leaves that melee.
- The member ends the move facing the way of their last step.

The session checks the path before anyone moves, so a refused move changes nothing and draws nothing, and its rejection names the step that failed and why. On a battlefield built from the dungeon map, the check reads terrain only up to the path's first step into ground the party hasn't seen, as [what the players are shown](#the-tactical-battle-what-the-players-are-shown) rules, and from there the member walks until the terrain refuses a step. Locked by `test_tactical_battle.py::TestMovement`, `test_tactical_battle.py::TestInMelee`, and `test_tactical_unseen_ground.py`.

### The tactical battle: creatures a side can't see

The SRD's *invisibility* says only that the subject "becomes invisible", and it leaves to the referee what happens when someone walks into a creature they can't see. osrlib's rulings for a battle on the grid:

- The party sees every monster of the encounter that stands on the field and isn't invisible, from the moment the battle opens to its end. Light, infravision, darkness, and line of sight hide no monster from the party, so a group beyond the torch's light is on the field when the battle opens, and a monster that walks out of the light or around a corner stays there. The Other Combat Issues page's one rule of sight is "A blind character is unable to attack", and an abstract battle accepts an attack at a group in the dark, so a party on the grid fights the monsters that fight it. Invisibility is the only thing that takes a monster out of the party's sight. A monster that is invisible when the battle opens isn't on the field for the players until its invisibility ends (see [An invisible attacker](#the-tactical-battle-an-invisible-attacker)). Which members have a monster in line of sight still matters to a turning, a missile, and a spell, and [`EncounterGroupView.seen_by`][osrlib.crawl.views.EncounterGroupView.seen_by] lists them. Locked by `test_tactical_sight.py`.
- Each rule of movement counts only the enemies the mover's side can see. The monsters see every member who isn't invisible.
- An enemy the mover's side can't see doesn't put the mover in melee, doesn't stop a move beside it, and doesn't count toward a fighting withdrawal or a retreat.
- A path that steps onto the square of a creature the mover's side can't see stops on the last square before it that no other combatant holds. The mover spends movement only to there and crosses no exit the move named, and a [`CombatantBlockedEvent`][osrlib.crawl.events.CombatantBlockedEvent] says the way was blocked. A monster that walks into a member it can't see stops the same way.
- No rejection names a creature the party can't see, so a refusal never tells the players where one stands.
- The players' copies of the events leave out what the party couldn't see: an invisible monster's place in the initiative roll and its moves, and the size of a battlefield built from the map.

Locked by `test_tactical_battle.py::TestUnseen`.

### The tactical battle: the map the party walks

A battle on a battlefield built from the dungeon map moves the members across the dungeon's cells, and the SRD's mapping is the players' own, so what the party remembers is osrlib's ruling. A cell a member stands on during the battle, from placement, entry, or a move, joins the party's map memory when the member enters it, as a cell the party walks into does. Walking the battlefield sets off no trap, enters no keyed area, and starts no keyed encounter: those are the steps of the party's own move from cell to cell, and the party doesn't make one in a battle. When the party flees by an exit, it stands on the cell inside the exit, which a member has already walked into, and that cell runs nothing more, as the cell a party evades from runs nothing. The cell beyond the exit gets everything a step into a cell does when the flight ends, as after an `Evade`. Locked by `test_tactical_battle.py::TestMapMemory`.

### The tactical battle: a combatant with no square waits to enter

[`place_combatants`][osrlib.crawl.tactical.place_combatants] leaves a combatant unplaced when its side runs out of ground, as a party of four does in a narrow dead end. The SRD has no battle map, so what happens to such a combatant is osrlib's ruling. It waits off the field, in [`TacticalBattle.waiting`][osrlib.crawl.tactical.TacticalBattle.waiting], and takes no turn. In a dungeon, a waiting combatant tries its side's anchor and the eight squares around it at the start of a round, clockwise from the direction of the other anchor. If they're all taken, it waits for the next round. A group that joins the battle, such as one a referee spawns, waits the same way. On a hex, [reinforcements enter as long as there's a free square](guides/tactical-combat.md#track-approaching-groups), so occupying the anchor and its neighbours can't block them. A waiting combatant who dies or whose group flees leaves the queue. Locked by `test_tactical_battle.py::TestEntering` and `test_tactical_battle.py::TestApproaching`.

### The tactical battle: the monsters' default moves

A monster takes its turn through a default policy inside the session. The SRD leaves a monster's tactics to the referee, so the policy is osrlib's:

- A monster that can't move, or that already stands next to an able member, stays where it is.
- Otherwise it walks the cheapest path to a free square next to the nearest member it can see, which is a member who isn't invisible and to whom it has line of sight. It stops when it steps next to an able member it can see, as a member does, and it walks no farther than its budget. It can cross a fellow monster's square but doesn't stop on one. Ties go to the member first in marching order, then to the goal square with the smaller `y`, then `x`, and [`shortest_path`][osrlib.core.tactical.shortest_path] breaks ties between paths.
- A monster that sees no member, or has no way to reach one, stays where it is.
- A monster with a ranged routine that has a shot from where it stands, at a member it can see who isn't next to it, stays where it is to shoot.
- A square where something it couldn't see stopped its move counts as blocked whenever the monster plans a move, until its side sees a creature standing there, so a monster that an invisible member blocks doesn't walk into the same square every turn.
- An NPC adventurer of an encounter group moves the same way.
- A monster plans through the doors it can open, as [Monsters and doors](#the-tactical-battle-monsters-and-doors) describes.

The moves take no draw, because nothing in them calls for a die. A registered action policy doesn't drive a monster on the grid. Locked by `test_tactical_battle.py::TestMonsters` and `test_tactical_attacks.py::TestMonsters::test_a_blocked_monster_remembers_the_square_724`.

### The tactical battle: leaving by an exit

The Encounters page's evasion rules apply to a party that runs from a battle, and osrlib uses exits to decide when the party has left the battlefield. osrlib's rulings for a battle on the grid:

- A member leaves the battle by ending a move across an exit beside the last square of the path, with `exit` set on `MoveCombatant`. The member's turn ends, and the member isn't on the field for the rest of the battle.
- When no member who can still move is on the field and at least one has left, the party flees through the exit the last member crossed. The members still on the field can't move, so they're carried, as an `Evade` carries a helpless member, and nothing is dropped.
- On a battlefield built from the dungeon map, the party moves to the cell inside that exit, facing out, and the exit's direction is the way it fled, as `fled_through` records it. Each monster group's gap is the walking distance from its nearest monster on the field to the exit, plus the step across it. From there the abstract battle's flight runs unchanged: the party evades the groups that are slower, and a group that keeps pace opens a pursuit.
- If the referee supplied the dungeon battlefield with [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield], the party stays on its cell and flees without a direction. On a hex, leaving either an open or a supplied field starts [wilderness evasion](#retreat-from-a-wilderness-battle).
- When the battle ends any other way while some members have left, such as in victory, the members who left are with the party again, because positions end with the battle.
- The step across the exit costs a straight step, and the move's `cost` and the movement spent both count it. A member who leaves walks the whole path, across a fellow member's square included, because the back-off from an ally's square applies only to a walk that ends on the field.

Locked by `test_tactical_battle.py::TestLeaving`, `test_tactical_battle.py::TestLeavingByAnExit`, and `test_tactical_battle.py::TestAScriptedBattle`.

### The tactical battle: a battlefield the referee supplies

Under a tactical ruleset, a referee can use [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield] to choose the field and both sides' anchors. In `encounter` or `battle` the session stores the field until the grid opens. In `tactical` the command replaces the field and places everyone again with [`place_combatants`][osrlib.crawl.tactical.place_combatants]. A replacement leaves approaching groups at their current distances. The session refuses a replacement once a round on the grid starts, including a free round for the monsters, because a new map would undo moves already made. A day of flight clears the field. Locked by `test_tactical_battle.py::TestTheExplicitField` and `test_tactical_battle.py::TestTheSwitch`.

### The tactical battle: an action ends the turn

A member's turn on the grid is a move with `MoveCombatant` and then one action with [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction]: an attack, a hide, opening or closing a door, a cast, a turning, an item's use, a hand-over, a wake, or `hold`, which is no action. An attack names one living monster the party can see in `targets`. The action ends the member's turn, so nobody moves after acting. The session judges the action with the abstract battle's checks for a [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] of the same kind, measured on the grid, and resolves it at once with the abstract battle's resolution, so every modifier the abstract battle applies keeps its meaning: the retreat's +2 and lost shield, haste's second swing, range bands, ammunition, reloading, and the gaze stances. Every new draw is on the stream the abstract battle uses for the same thing. Locked by `test_tactical_attacks.py::TestPhases::test_a_member_moves_then_acts_and_cannot_move_after`.

### The tactical battle: the phases of the party's turn

The SRD's Combat page orders a side's turn: "Movement", then "Missile attacks", then "Spell casting", then "Melee attacks". Under side initiative with `tactical_side_turns` of `"phases"`, the members share the party's turn in any order, so osrlib holds the order on the whole party instead of on each member. The turn starts in the movement phase. A missile attack moves it to the missile phase, a spell to the spells phase, and a melee attack to the melee phase, and it never moves back within the party's run of turns. A move, a hide, or a door action belongs to the movement phase and a missile attack to the missile phase, so once the turn has passed a phase, a command of that phase is refused with `tactical.phase.passed` at no cost. The actions that aren't attacks are placed as [The tactical battle: where magic and items fall in the phases](#the-tactical-battle-where-magic-and-items-fall-in-the-phases) says. [`TacticalView.phase`][osrlib.crawl.views.TacticalView.phase] shows the phase. Under `"combatants"` and under individual initiative, each combatant moves and then acts, and there is no phase.

The monsters keep the same order under `"phases"`: every monster in the run moves, then the monsters with no member next to them shoot, then the monsters next to a member strike. Locked by `test_tactical_attacks.py::TestPhases`.

### The tactical battle: melee and missile range

The SRD's Combat page says melee attacks "Are possible when opponents are 5’ or less from each other", and missile attacks "Are possible when opponents are more than 5’ from one another." On the grid, 5' or less is the eight squares next to a combatant across no wall and no cut corner, for every weapon. No weapon in the SRD has a longer reach. A missile attack needs a target that isn't next to the attacker, within the weapon's long range by the kernel's distance, and in the attacker's line of sight, and each failure has its own code: `tactical.action.missile_adjacent`, `combat.attack.out_of_range`, and `tactical.action.out_of_sight`. A melee attack on a target that isn't next to the attacker gets `tactical.action.not_adjacent`. A weapon that works both ways, such as a dagger, is a melee attack on a target next to the member and a thrown missile otherwise. A monster shoots under the same three conditions. Locked by `test_tactical_attacks.py::TestMelee` and `test_tactical_attacks.py::TestMissiles`.

### The tactical battle: a slow weapon is declared

The SRD's Combat page says "Combatants attacking with two-handed melee weapons (and some missile weapons—as indicated in the equipment description) always act last in the round, as if they had lost initiative." Initiative is rolled before anyone acts, so a member who means to attack with a slow weapon declares it in [`TacticalDeclaration.weapon_id`][osrlib.crawl.commands.TacticalDeclaration.weapon_id], and their whole turn then comes after everyone who isn't slow. An attack with a slow weapon that wasn't declared is refused with `tactical.action.slow_weapon_undeclared`. A member who declared a slow weapon may attack with another weapon, and their turn still comes last. Locked by `test_tactical_attacks.py::TestDeclarations`.

### The tactical battle: facing in a fight

A combatant faces the way of its last step. An attacker turns to face its target, and a melee attack turns the target to face the attacker, unless the attack came from the target's rear arc, the target can't act, or the target's side can't see the attacker. A target that has turned stays facing that attacker until its own next turn starts, and another melee attack doesn't turn it again, so a second attacker can come at it from behind. A turn that isn't part of a move gets a [`CombatantFacedEvent`][osrlib.crawl.events.CombatantFacedEvent]. The SRD has no facing, so these rules are osrlib's, in the style of SSI's Gold Box games. Locked by `test_tactical_attacks.py::TestFacing`.

### The tactical battle: attacks from the rear arc

The SRD's "Attacking from Behind" says "AC bonuses from shields are negated." On the grid, a melee attack from the target's rear arc, the square behind it and the two beside that (see [`in_rear_arc`][osrlib.core.tactical.in_rear_arc]), is an attack from behind for any attacker, a monster's included, so the target's shield doesn't count. A missile attack is never from behind. Locked by `test_tactical_attacks.py::TestFacing`.

### The tactical battle: three ways to back-stab

The thief's class page says "When attacking an unaware opponent from behind, a thief receives a +4 bonus to hit and doubles any damage dealt." A thief declares a back-stab with `back_stab` on a melee `TacticalAction`, and the session accepts it in three cases:

- In the party's free round after it surprised the monsters, from any square next to the target, as in an abstract battle.
- From hiding, from any square next to the target. A hiding thief may move, and the move silently roll when the attack comes up covers the approach, as it covers a close from hiding in an abstract battle. The two rolls decide whether it's a back-stab, as the ruleset's `back_stab_needs_both_skills` says ([A back-stab needs surprised monsters or a hiding thief](#a-back-stab-needs-surprised-monsters-or-a-hiding-thief)).
- On a foe that another combatant has attacked in melee since the foe's last turn started, from the foe's rear arc, while [`back_stab_engaged_foe`](#back_stab_engaged_foe-default-on) is on. The foe's attention is on the other attacker. A miss counts as an attack, because the foe still had to meet it. [`TacticalBattle.struck_at`][osrlib.crawl.tactical.TacticalBattle.struck_at] records the attacks, and a save keeps it.

When the free round or the engaged foe accepts the back-stab, the attack is a back-stab without a roll. Otherwise the session refuses it with `battle.declaration.back_stab_target_aware`. [`AttackRolledEvent.back_stab`][osrlib.core.events.AttackRolledEvent.back_stab] marks each back-stab. Locked by `test_tactical_attacks.py::TestBackStab`.

### The tactical battle: hiding

A member whose class has thief skills hides with `action="hide"` when they stand next to no able enemy the party can see, which is the grid's front rank, and the session refuses it otherwise with `battle.declaration.hide_in_front_rank`. The hide resolves at once, with the abstract battle's roll and events, and the attempt ends as it does in an abstract battle: when the member attacks, takes damage, or is attacked, or can't act at the end of a round. Locked by `test_tactical_attacks.py::TestDeclarations`.

### The tactical battle: the monsters' attacks

After its move, a monster next to a member it can see attacks one of them, and a monster with a ranged routine and no member next to it shoots, as the abstract battle's policy picks: the targets pass over statues and unnoticed hiding members, and a ghoul passes over the members it has paralysed. The target and the routine are drawn on the monster-action stream, and the attack rolls on the combat stream, as in an abstract battle. A ring of protection 5' radius shields the members on the eight squares next to its wearer, which is how the grid reads the ring's "Allies within 5’". A monster that hates the sun takes its penalty from the lights within reach of it on the grid. An NPC adventurer strikes in melee by the same rule, and shoots and casts as [The tactical battle: NPC adventurers](#the-tactical-battle-npc-adventurers) describes. Locked by `test_tactical_attacks.py::TestMonsters`.

### The tactical battle: morale and flight

A monster checks its group's morale at the start of its turn, with the abstract battle's triggers, so each trigger is checked once. A group that fails, or whose members are all turned or afraid, runs: each of its monsters walks the cheapest path to an exit and crosses it when its budget allows, breaking away from melee as it goes, and the attacks on it get the bonus for a fleeing foe. A fleeing monster counts a door exit it can open as an exit, opens it as its action when it gets there, and leaves by it in its next turn, as [Monsters and doors](#the-tactical-battle-monsters-and-doors) describes. The group has fled once every living monster of it has left the field, whether its last monster on the field crossed an exit or died there, and the monsters that left count as routed for experience, as in an abstract battle. A fleeing monster that can reach no exit stands its ground and fights a member next to it. Victory, defeat, experience, and treasure then come from the same end of battle as in an abstract battle, and a member who left the field counts as the skeleton rules. Locked by `test_tactical_attacks.py::TestMonsters::test_a_group_that_fails_morale_leaves_by_an_exit`, `test_tactical_attacks.py::TestEndings`, and `test_tactical_attacks.py::TestAWonBattle`.

### The tactical battle: doors as actions

The SRD's Dungeon Adventuring page opens and closes doors in exploration, and its Combat page has no door in a round, so a door in a battle is osrlib's ruling. On a battlefield built from the dungeon map, a member opens or closes a door with [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction] and `action` set to `"open_door"` or `"close_door"`, standing on one of the four squares that touch the door, with `door_side` naming the side of the member's square the door is on. The door action is the member's action for the turn, so it ends the turn, and it belongs to the movement phase, so under `"phases"` it's refused with `tactical.phase.passed` after any member's attack. A member who is afraid, or who declared a retreat, can't take one. An open field or a battlefield a referee supplied with [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield] has no doors, so the door actions are refused there with `tactical.door.supplied_field`.

The session judges the door with the checks of [`OpenDoor`][osrlib.crawl.commands.OpenDoor] or [`CloseDoor`][osrlib.crawl.commands.CloseDoor], in their order, at the cell under the member's square, and a refusal costs nothing. It changes the dungeon's door state as those commands do, with their events, and the battlefield with it: an opened door between two cells of the field is open floor and an opened door on the field's edge is an exit, while a closed door is a wall. Line of sight, movement, the view, and the cells the party remembers all follow the battlefield. A secret door the party hasn't found has no record on the field, so a door action at it gets `exploration.door.no_door`, as a wall does. Locked by `test_tactical_doors.py::TestAMemberOpensADoor` and `test_tactical_doors.py::TestTheRefusals`.

### The tactical battle: what a member can open in battle

A member in a battle opens a door that `OpenDoor` would open: a door that isn't stuck, held, or barred by its gate, and that isn't locked, or whose key the member carries, or whose *wizard lock* the member passes. In a battle the member at the door turns the key and passes the lock, so a key that another member carries, on the field or gone from it, doesn't open the door, and the door is refused with `exploration.door.locked`, `OpenDoor`'s refusal for a lock and a wizard lock alike. A stuck door that hasn't been freed is refused with `exploration.door.stuck`, because forcing a door and picking a lock take more than a round, and neither is part of a tactical battle. Only a spike keeps a door from closing: a combatant in the doorway doesn't, because combatants stand on squares and a door is an edge between two squares. Opening a door rolls each of its open-trigger room traps that hits one creature, with the member who opened the door as the one who springs it, as forcing a door does, and with the trap procedure's draws on the exploration stream. A trap that hits the whole party, or whose effect would move the party, doesn't spring in a battle and stays armed, because the party is spread across the field and the fight goes on where it stands. Locked by `test_tactical_doors.py::TestTheMemberAtTheDoor`, `test_tactical_doors.py::TestTraps`, and `test_tactical_doors.py::TestTheRefusals`.

### The tactical battle: monsters and doors

The SRD's Dungeon Adventuring page says "Monsters that live in the dungeon can usually open doors (even stuck doors), unless they are blocked, magically closed, or wedged shut with spikes." On the grid, a monster opens a shut door by the same test the chase applies to a pursuer at the door the party fled through (`encounter._door_check`), so the two modes agree. A wedged door stops it. A *wizard lock* stops it unless it's an NPC adventurer who passes the lock. A *hold portal* stops it unless it has at least 3 Hit Dice more than the caster, and then it breaks the hold as it opens the door, with a referee event that names it. A lock and a gate don't stop it, as they don't stop a pursuer. Monsters use the doors the field has, so a secret door the party hasn't found, or that a referee has hidden again, is a wall to them too. No rule in the SRD sets apart a kind of monster that can't open doors, so every monster can, as every pursuer can in the chase.

A monster plans its move as if every door it can open stood open, line of sight included, because it knows the dungeon it lives in. When its way to a member is shortest through a shut door, it walks to the square before the door and opens the door as its action, if it gets there with no member next to it to strike, and it goes on through in its next turn. A monster that opens a door doesn't attack in that turn. A fleeing monster plans its way out the same way, and counts a door exit it can open as an exit. A door a monster opens is one the party didn't open, whoever opened it before, so it doesn't swing shut behind the party later, and it springs no trap. Its event goes to the players when they can see the monster or a square beside the door, and only to the referee otherwise. A monster that can't open the door in its way, and sees no member another way, stands where it is. Locked by `test_tactical_doors.py::TestAMonsterOpensADoor` and `test_tactical_doors.py::TestADoorExit::test_a_fleeing_monster_opens_a_door_exit_and_leaves_by_it`.

### The tactical battle: fleeing through a door exit

A door on the battlefield's edge is a door exit, and once it's open it's an exit that members and monsters can leave by. When the party flees through it, the last member out shuts the door behind the party, as an [`Evade`][osrlib.crawl.commands.Evade] through a door shuts it, and the way the party fled is the door's side. The chase then reads the shut door as it does after an `Evade`: a *hold portal* holds back the pursuers who can't break it, a *wizard lock* holds back those who don't pass it, and otherwise the pursuers open it and come on. A door a spike wedges open can't be shut, so the party leaves it open, and the chase reads an open door as no obstacle. Locked by `test_tactical_doors.py::TestADoorExit`.

### The tactical battle: the field follows the door states

The dungeon's door states are the authority for the battlefield. After every accepted command, the session brings the field into line with them, so a door that a referee's [`SetDoorState`][osrlib.crawl.commands.SetDoorState] or a spell opens or shuts in a battle changes the battlefield too. A secret door that a referee hides again in a battle is a wall on the field, open or not, as it is on the party's map, until the party finds it again. A save whose field disagrees with the door states, or with the grid's battlefield, or that names a door the level doesn't have, is refused on load, because no session saves such a field. Locked by `test_tactical_doors.py::TestTheFieldFollowsTheDoors`, `test_tactical_doors.py::TestAHiddenDoor`, and `test_tactical_doors.py::TestSaves`.

### The tactical battle: declaring a spell

The SRD's Combat page says "Players must inform the referee if they intend to ***cast a spell*** or ***move when in melee***. Other actions need not be declared." A member who means to cast declares the spell, and its reversed form, in [`TacticalDeclaration.spell_id`][osrlib.crawl.commands.TacticalDeclaration.spell_id] when the round opens, before initiative, and a member who means to read a scroll declares it in [`TacticalDeclaration.item_id`][osrlib.crawl.commands.TacticalDeclaration.item_id]. The declaration names no target, mode, or aim: those are named at the cast, because the combatants move between the declaration and the caster's turn and the SRD gives no rule for a target that has moved. The session checks that the caster holds the spell in memory or carries the scroll, and posts a [`SpellDeclaredEvent`][osrlib.crawl.events.SpellDeclaredEvent] for each spell declared from memory.

"**No movement:** The spell caster cannot move and cast a spell in the same round", so a declared caster's move is refused with `tactical.move.casting`, and a declaration of both a move and a spell with `battle.declaration.cast_cannot_move`. "**Sole action:** When casting a spell, no other actions may be taken in the round", so a declared caster's other action is refused with `tactical.action.casting`. A declared caster may take no action at all and keep the spell. The SRD doesn't say what happens to a declared spell the caster doesn't cast, so keeping it is osrlib's ruling. A cast or a scroll read that wasn't declared, or that names another spell or form, is refused with `tactical.cast.undeclared`. A member who is asleep, paralysed, petrified, or dead can't declare a spell, a scroll, or a weapon, as in an abstract battle: the declaration is refused with `magic.cast.caster_incapacitated` or `combat.attack.attacker_incapacitated`, and a round that leaves the member out is accepted. Locked by `test_tactical_magic.py::TestDeclaringACast` and `test_tactical_battle.py::TestDeclarationsOfAMemberWhoCannotAct`.

### The tactical battle: a disrupted spell

The SRD's Combat page says "If a spell caster loses initiative and is successfully attacked or fails a saving throw before their turn, the spell being cast is disrupted and fails. It is removed from the caster’s memory as if it had been cast." On the grid the spell is disrupted when it happens, not when the caster's turn comes: a member who declared a spell from memory, and whose turn hasn't ended, loses the spell the moment a monster's attack hits them or they fail a saving throw against any effect, a member's wand or area included. The [`SpellDisruptedEvent`][osrlib.core.events.SpellDisruptedEvent] follows the hit or the save, the memorized copy is gone at once, and the caster's later cast is refused with `tactical.cast.disrupted`. A hit or a failed save after the caster's turn changes nothing, and the caster's own area doesn't disrupt the spell it casts. A scroll read isn't disrupted, as in an abstract battle. Locked by `test_tactical_magic.py::TestDisruption`.

### The tactical battle: where magic and items fall in the phases

Under `tactical_side_turns` of `"phases"`, the party's turn runs through the SRD's "Movement", "Missile attacks", "Spell casting", and "Melee attacks". A cast and a scroll read are in the spells phase. The SRD places only spells, so osrlib places the rest by what each is like: a turning, a potion, a device's use, a hand-over, a wake, and a readying of a weapon or a shield are in the spells phase, because each is a round's whole action that isn't an attack. A thrown flask of oil or holy water is a missile attack, in the missiles phase. A staff's charged strike is a melee blow, in the melee phase. Locked by `test_tactical_magic.py::TestDeclaringACast::test_a_cast_moves_the_phase_past_missiles`, `test_tactical_magic.py::TestItems::test_a_thrown_flask_moves_the_phase_to_missiles`, and `test_tactical_magic.py::TestItems::test_a_staff_of_striking_strikes_a_creature_next_to_the_wielder`.

### The tactical battle: a spell's targets on the grid

The SRD's Combat page says "**Line of sight:** Unless noted in a spell’s description, the intended target (a specific monster, character, object, or area of effect) must be visible to the caster." A spell that names its targets, one or up to a number, needs each one in the caster's line of sight, or the cast is refused with `tactical.action.out_of_sight`, and within the spell's range by the kernel's distance between the squares, or `magic.cast.out_of_range`. A touch reaches the eight squares next to the caster. A spell with an area carries its aim in [`TacticalAction.aim`][osrlib.crawl.commands.TacticalAction.aim]: a sphere or a block is centred on the aim, a line goes off at the aim and runs toward [`TacticalAction.toward`][osrlib.crawl.commands.TacticalAction.toward], and a cone starts at the user and points toward the aim. The aim must be a square on the field, not blocked, that the caster sees, within the spell's range. On a battlefield built from the map, an aim at a square the party hasn't seen is refused with `tactical.aim.out_of_sight` before any other check of the square, so the refusals never map unseen ground: `tactical.aim.off_field` and `tactical.aim.blocked` answer only for squares the party has seen. A cone's direction or a line's `toward` can be any square, on the field or off it, because the SRD names only a length and a width. The area covers the squares of the shape that are on the field. A cone pointed off the field from its edge can cover no square, and the action is still accepted and catches nobody, because refusing it would show the player where the field ends on ground the party hasn't seen. *Dispel magic* ends the spells on every creature in its area, members included, whatever `aoe_friendly_fire` says, as in an abstract battle. A cone leaves out its user's own square. An area whose page centres it on the caster, such as *protection from evil 10' radius*, covers the squares around the caster's square. The area covers the squares [`area_squares`][osrlib.core.tactical.area_squares] gives, so a wall shields what lies behind it. A spell or a scroll can't name a dead member, whose body stays on the field, unless its usage can bring a dead character back: *raise dead*'s restore-life usage, and *neutralize poison*'s cure, whose page says "A character who has died from poisoning can be revived, if *neutralize poison* is cast within ten rounds". As in an abstract battle, the cast can name any dead member, and a member whom it can't revive makes it a cast with no effect. No action can name a member who has no square, such as one who left by an exit. Both get `tactical.target.unknown`. A spell whose usage deals damage can name a fallen monster's body, as [a fallen monster's body](#the-tactical-battle-a-fallen-monsters-body) describes. Locked by `test_tactical_magic.py::TestTargetsOffTheField`, `test_tactical_magic.py::TestNamedTargets`, `test_tactical_magic.py::TestAreas`, `test_tactical_magic.py::TestAimsOnUnseenGround`, `test_tactical_magic.py::TestAreasOffTheEdge`, and `test_raise_dead_in_battle.py::TestNeutralizePoisonOnTheGrid`.

### The tactical battle: sleep, confusion, and haste choose their creatures

*Sleep*'s page says "A total of 2d8 Hit Dice of creatures of 4 HD or lower each." and "**Weakest first:** Targets with the least HD are affected first." On the grid the cast names one creature, and the spell takes the creatures of its group, its encounter group or the party, that the party sees, that stand in the caster's line of sight, and that are within the spell's 240', weakest first. *Confusion* says "3d6 creatures within a 30’ radius area" and *haste* "Up to 24 creatures in a 30’ radius area". Neither says which creatures are taken when more stand in the area, so osrlib fills the count with the creatures nearest the centre first, and breaks a tie with the members in marching order and then the monsters in the order they were spawned. Locked by `test_tactical_magic.py::TestRulings::test_sleep_takes_the_aimed_groups_creatures_in_range_and_sight` and `test_tactical_magic.py::TestRulings::test_confusion_fills_its_count_nearest_the_centre_first_with_ties_in_spawn_order`.

### The tactical battle: a confused combatant's turn

A battle on the grid reads *confusion* as an abstract battle does: the same saves, on the magic stream, and the same 2d6 behaviour roll, on the combat stream. The Confusion page says how a subject "acts that round" and nothing about squares, so what the outcome means on the grid is osrlib's ruling:

- The saves come as the round opens, before anything is announced: the members on the field in marching order, then each monster and NPC adventurer of the groups that act that round. A running group and a group that loses the round to surprise make none. In the monsters' free round, only the monsters save.
- A combatant that *confusion* catches after the round opens saves when its turn comes up, and before its gaze if it has one. One that has already had its turn needs no save until the next round. Each combatant makes at most one confusion save a round, and `TacticalRound.confusion_checked` and `TacticalRound.free_will` record the results in a save file.
- A member who makes the save takes orders that round as any member does. For a member who fails, or gets no save, the session takes the turn. The member isn't in [`TacticalView.acting`][osrlib.crawl.views.TacticalView.acting], a command that names them gets `session.command.member_confused` while their side is acting, and [`preview_tactical_turn`][osrlib.crawl.tactical.preview_tactical_turn] reports the same rejection.
- Under side initiative the session takes the confused members' turns after the turns of the members the players direct, as an abstract battle resolves a confused member's blow at the end of the party's block. Under individual initiative, each turn comes at the member's own place in the order. A round in which every member is confused plays through inside the `DeclareTacticalRound` that opens it.
- What a confused member declared is void, and nothing announces it. A member whom *confusion* catches after declaring a cast drops it with a `DeclarationDroppedEvent`, whose `cause` is `confused`, and keeps the spell in memory, because the party saw the cast begin. A guard against a gaze stays, and so do the penalties of a withdrawal or a retreat the member has already begun.
- "Attack caster's group" sends a member at the monsters and a monster or an NPC adventurer at the party. "Attack subject's group" sends a member at a fellow member, and a monster or an NPC adventurer at another of its encounter group. An attacker never picks an invisible target.
- A combatant with a target next to it strikes one, picked with equal chance on the combat stream, and doesn't move. With no target next to it, it walks toward the nearest target in its line of sight, by the rules of [the monsters' default moves](#the-tactical-battle-the-monsters-default-moves) and with the movement it has left, and strikes if the walk brings it next to one. A combatant in melee doesn't walk off to strike a fellow, because leaving melee takes a declared move. With no target it can reach, it attacks no one.
- "No action" leaves the combatant where it stands. A combatant that is weakened or blind makes the roll, then neither walks nor attacks.
- The attack is one melee attack, as in an abstract battle: a member strikes with the weapon they would use at 5' and never shoots, a monster uses its first routine, and nobody gets a back-stab or *haste*'s second attack. The attacker's place in the target's rear arc still counts, because it comes from where the two stand. A fellow member who is retreating gives no bonus.
- A group that runs harms nobody, so a confused monster in it runs along. With `tactical_side_turns` of `"phases"`, a confused monster walks and strikes in one piece, among the monsters in melee.

Locked by `test_tactical_confusion.py`.

### The tactical battle: bless and melee

*Bless*'s page says "Allies within a 20’ square area who are not yet in melee gain a +1 bonus to attack and damage rolls". On the grid a member is in melee when they stand next to an able enemy the party sees, as the grid's melee movement reads it, so the spell passes over such a member. Locked by `test_tactical_magic.py::TestRulings::test_bless_passes_over_a_member_next_to_an_enemy`.

### The tactical battle: a lightning bolt doesn't bounce

*Lightning bolt*'s page says "**Bouncing:** If the *lightning bolt* hits a solid barrier before its full length is reached, it is reflected and travels for any remaining distance of its full length in the direction of the caster." On the grid the bolt stops at the first wall in its path, and doesn't come back. Locked by `test_tactical_magic.py::TestRulings::test_a_lightning_bolt_stops_at_a_wall_and_doesnt_bounce`.

### The tactical battle: an effect that fills a 10-foot cell

On a battlefield derived from the map, each square lies in one of the map's 10-foot cells. An area that is a 10-foot block, such as *web*'s "10’ cube area", covers the four squares of the cell under its aim, so it lines up with the cell the effect occupies when the party explores. A *web* or a burning-oil pool that lies on a cell catches or burns a member or a monster who steps into the cell, as it does a party that walks into it, a fleeing monster's run to an exit included, and a web stops the walker on the first square of it. A monster doesn't plan its walk around either. A creature that saves against a *silence* cast on it leaves the silence on its cell, as the page's "the spell’s effect remains stationary" says, and a member who stands in that cell can't cast. On a battlefield the referee supplies, which has no cells, a 10-foot block is the block `area_squares` gives, centred on the aim, and a stationary silence lies on the party's cell, as in an abstract battle. Locked by `test_tactical_magic.py::TestRulings::test_a_web_on_a_derived_field_covers_its_cells_four_squares`, `test_tactical_magic.py::TestRulings::test_a_member_who_walks_into_a_webbed_cell_stops_and_is_caught`, `test_tactical_magic.py::TestRulings::test_a_member_who_walks_into_burning_oil_takes_its_damage`, `test_tactical_magic.py::TestMonstersAndCells`, and `test_tactical_magic.py::TestRulings::test_a_creature_that_saves_against_silence_leaves_it_on_its_cell`.

### The tactical battle: turning has no range

The cleric's page says "Clerics can invoke the power of their deity to repel undead monsters encountered" and gives the turning no range. The Combat page's line of sight rule applies, so on the grid a turning reaches the living monsters on the field that the turning member sees, and no others. Locked by `test_tactical_magic.py::TestTurningGivingWaking::test_turning_reaches_the_undead_the_turner_sees`.

### The tactical battle: items, giving, and waking

A device, a potion, a scroll, and a thrown flask are used with the abstract battle's checks and resolution, measured on the grid. A wand's, a staff's, or a rod's area is aimed as a spell's area is, and one that gives a range needs the aim within it, or the use is refused with `tactical.aim.out_of_range`. A staff that names one monster strikes it, if it's a staff of striking or a staff the party hasn't identified, and the strike is a melee blow with a slow weapon: it needs the monster next to the member, and the staff declared in [`TacticalDeclaration.weapon_id`][osrlib.crawl.commands.TacticalDeclaration.weapon_id]. A thrown flask needs one monster the member sees that isn't next to them. A potion given to another member, a hand-over, a wake, and a touch on another member need the two members on squares next to each other, which is the grid's 5'. Locked by `test_tactical_magic.py::TestItems` and `test_tactical_magic.py::TestTurningGivingWaking`.

### The tactical battle: creatures a spell removes or brings in

A creature a spell slays, such as one *disintegrate* destroys, leaves its square and stops blocking the way, as a creature slain by a blow does. No spell in osrlib's catalog creates creatures when it's cast: a spell that summons, such as *conjure elemental*, is a manual spell, and the referee brings the creature in with [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters]. Its group waits off the field and enters when the next round opens, by [the entry rule](#the-tactical-battle-a-combatant-with-no-square-waits-to-enter). Locked by `test_tactical_magic.py::TestSummonedAndRemoved`.

### The tactical battle: magic and the creatures the party can't see

A member can't name a creature the party can't see: the cast is refused with `tactical.target.unknown`, the same code and fields as for an id that names nobody. A creature the party sees that the caster doesn't is refused with `tactical.action.out_of_sight`. An area catches every creature on its squares, an unseen one included. Every event of a spell, a device, a thrown flask, or a turning about a living creature the party doesn't see when the action is taken goes to the referee alone: its saving throw, its damage, its hit points, its conditions, its death, and its defeat if the battle ends. The players' copy of the cast's [`SpellCastEvent`][osrlib.core.events.SpellCastEvent] lists only the targets the party sees, and a referee [`TargetsSelectedEvent`][osrlib.core.events.TargetsSelectedEvent] lists them all. On the grid one creature of a group can be invisible while the others are seen, so the test is made for each creature. A count or a Hit Dice budget with an area is refused with `magic.cast.target_count` when the party sees none of the creatures on its squares, whether or not an unseen one stands there, so the refusal doesn't tell the players about one. Locked by `test_tactical_magic.py::TestNamedTargets::test_a_target_the_party_cant_see_gets_the_unknown_code` and `test_tactical_magic.py::TestLeaks`.

### The tactical battle: what the players are shown

The SRD leaves what the players know of a fight to the referee's description, so osrlib decides what to show in the view, the previews and the players' copies of events.

- Under individual initiative, [`TacticalView.order`][osrlib.crawl.views.TacticalView.order] lists the members and the monsters the party sees, in the order their rolls set. A monster the party can't see is left out, so the order doesn't tell the players how many creatures they can't see, or when those creatures act. Under side initiative, [`TacticalView.side_acting`][osrlib.crawl.views.TacticalView.side_acting] names the side whose turn it is, which the players know from the initiative roll. Locked by `test_tactical_preview.py::TestTheView::test_individual_initiative_shows_the_order_without_unseen_monsters`.
- Players see the whole open field, including its size and every exit. As in the abstract phase, players learn an approaching group's count and distance even if every monster is invisible. The distance is measured from the party's anchor and is `None` when the whole group is dead. Locked by `test_tactical_battle.py::TestApproaching` and `test_tactical_battle.py::TestTheSwitch`.
- [`EncounterGroupView.distance_feet`][osrlib.crawl.views.EncounterGroupView.distance_feet] for a group on the field is the straight-line distance on the grid from the nearest member on the field to the nearest monster of the group that the party sees, and it's `None` while the party sees none, so it never gives the players a distance to a monster the battlefield hides. Locked by `test_tactical_group_distance.py`.
- The view lists the doors that touch a square the party has seen, and the *web* spells and pools of burning oil that lie on one. A secret door the party hasn't found is a wall. A stationary *silence* isn't shown, since it can't be seen. Locked by `test_tactical_preview.py::TestTheView::test_doors_show_their_squares_sides_and_state`, `test_tactical_preview.py::TestTheView::test_a_secret_door_the_party_has_not_found_is_not_shown`, and `test_tactical_preview.py::TestTheView::test_a_burning_pool_on_a_seen_cell_is_shown_and_one_on_an_unseen_cell_is_not`.
- On a battlefield built from the map, [`TacticalView.seen`][osrlib.crawl.views.TacticalView.seen] holds the squares of the cells in the party's map memory, the squares of the members, of the monsters the party sees, and of the bodies, and the squares along each line of sight from a member to one of those monsters or bodies. The party sees every monster on the field that isn't invisible, so a monster beyond the torch would otherwise stand on a lone seen square with dark between it and the party. A member has a line when the member is on the field, living, and not blind, and [`has_line_of_sight`][osrlib.core.tactical.has_line_of_sight] finds it open. The line's squares are the ones that test walks, so they tell the players nothing that the monster's place doesn't: the way between is open. They don't join the party's map memory, so they show while the line is open and go dark when a wall, a closed door, or a move closes it. The previews and every check that asks whether ground is seen read the same squares, so a move along a line is checked against its terrain, and an area can be aimed at a square of one. Locked by `test_tactical_seen_ground.py::TestSightLines` and `test_tactical_seen_ground.py::TestMovesOverSightLines`.
- On a battlefield built from the map, [`TacticalView.walls`][osrlib.crawl.views.TacticalView.walls] also lists each side of a seen square where the ground ends: a combatant can stand on the square, the square past that side is off the battlefield or is a blocked square the party hasn't seen, and the side isn't an exit. [`derive_field`][osrlib.crawl.tactical.derive_field] records a wall only between two cells of the field, because the battlefield's boundary and its blocked squares stop a move without one, so those lists alone show solid rock and floor the party hasn't seen alike. The field's flood stops at open floor only where it leaves an exit, so on the level each of these sides is a wall, a closed door, or the side of a passage. A blocked square the party has seen is a cell off the field, and nothing says what lies past it, so its own sides are never listed. The wall is in the view alone: the battlefield holds none there, and the view of a battlefield a referee supplied lists the battlefield's own walls. A step across a side the view lists as a wall is refused, and a refusal never depends on ground the view doesn't show: the problem is `wall` whether rock, the battlefield's end, or floor the party hasn't seen lies past the side, as the rule for a refused move below says. Locked by `test_tactical_seen_ground.py::TestWhereTheGroundEnds` and `test_tactical_unseen_ground.py::TestAWallTheViewLists`.
- [`preview_tactical_turn`][osrlib.crawl.tactical.preview_tactical_turn] offers attacks only at the monsters a member sees, plans moves only over squares the party has seen, and offers only the doors on the field that a member can open or close. A monster the party can't see doesn't stop a planned move, as it doesn't stop the move's checks, and a preview never names it. Locked by `test_tactical_preview.py::test_the_previews_change_nothing_and_agree_with_execute`.
- A planned move knows the *webs* and pools of burning oil the view shows, and no others. It takes a path that enters none of them wherever one is within the member's movement, whatever that path costs, and it lists the ones its path enters in [`TacticalMoveOption.hazards`][osrlib.crawl.tactical.TacticalMoveOption.hazards]. A square in a seen *web* ends a move, as the web catches whoever walks into it, so no square past it through the web is offered. Locked by `test_tactical_preview.py::test_planned_moves_agree_with_execute_around_webs_and_burning_oil`, `test_tactical_preview.py::TestHazardsOnAPlannedPath::test_the_plan_walks_around_a_pool_it_can_avoid`, and `test_tactical_preview.py::TestHazardsOnAPlannedPath::test_a_web_square_ends_the_move_and_nothing_past_it_is_offered`.
- The magic options in [`preview_tactical_turn`][osrlib.crawl.tactical.preview_tactical_turn] name only the members and the monsters a member sees. An item the party hasn't identified gets no aim rule and names no creatures, and the read of an unidentified scroll names no usage, because each would tell the players what the item is. Locked by `test_tactical_preview.py::test_the_magic_previews_change_nothing_and_agree_with_execute`, `test_tactical_preview.py::TestTheMagicPreviews::test_aim_rules_follow_the_shape`, and `test_tactical_preview.py::TestUnidentifiedItems::test_two_different_unidentified_scrolls_preview_alike`.
- [`preview_tactical_declaration`][osrlib.crawl.tactical.preview_tactical_declaration] offers each member who can act the guards against a petrifying gaze that the declaration accepts, `avert_eyes` always and `mirror` to a member who carries a mirror, whether or not a gazer is on the field. An abstract battle's declaration takes a guard with no gazer in sight, and offering one only near a gazer would tell the players of a gazer they can't see or haven't recognised. [`TacticalTurnPreview.body_attacks`][osrlib.crawl.tactical.TacticalTurnPreview.body_attacks] offers a blow at each body next to the member and a shot at each body in range and sight, among the bodies [`TacticalView.bodies`][osrlib.crawl.views.TacticalView.bodies] lists, and a thrown flask's option and a damaging spell's name those bodies in their `targets`, each where the action's checks accept it. Locked by `test_tactical_preview.py::TestTheMonsterPreviews` and `test_tactical_preview.py::test_the_magic_previews_change_nothing_and_agree_with_execute`.
- [`TacticalView`][osrlib.crawl.views.TacticalView] carries all the players know of the open round, so a save loaded in the middle of a round draws the same: each member's declaration in `declarations`, the members who delayed in `delayed`, and in `npc_casting` the spell each NPC adventurer declared whose [`SpellDeclaredEvent`][osrlib.crawl.events.SpellDeclaredEvent] the players got, because a member saw the NPC as the round opened. An NPC's cast is listed only while the party sees the NPC, as the NPC itself is, so it leaves the list when the NPC turns invisible and comes back when the party sees it again before its turn. An NPC the party didn't see as the round opened is never listed. [`EncounterView.party_free_round`][osrlib.crawl.views.EncounterView.party_free_round] stays true while the round the party's surprise holds the monsters in is open. Locked by `test_tactical_monsters.py::TestTheViewAfterAReload`.
- [`preview_tactical_area`][osrlib.crawl.tactical.preview_tactical_area] lists the squares of an area that the party has seen and the creatures on them that a member sees, and a body that the action names. An area that would catch only creatures the party can't see shows no creature, and it covers no unseen square. It lists no body that an area covers, as [a fallen monster's body](#the-tactical-battle-a-fallen-monsters-body) describes. Locked by `test_tactical_preview.py::TestTheMagicPreviews::test_an_area_over_only_unseen_creatures_looks_empty`, `test_tactical_preview.py::TestTheMagicPreviews::test_on_a_derived_field_the_area_shows_only_seen_squares`, `test_tactical_preview.py::TestTheMagicPreviews::test_a_spell_at_a_body_previews_what_execute_selects`, `test_tactical_monsters.py::TestTheSpellPreviewsAtABody`, and `test_tactical_monsters.py::TestAnAreaOverABody::test_the_area_preview_is_the_same_over_a_troll_s_body_and_a_goblin_s`.
- A refused [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] never depends on terrain the view doesn't show. On a battlefield built from the map, the session checks a path's terrain only up to its first step into ground the party hasn't seen: onto an unseen square, or diagonally past an unseen square at the corner. From that step on, the check reads the battlefield's bounds, blocked squares, walls, and corners only as the view lists them. A straight step across a side that [`TacticalView.walls`][osrlib.crawl.views.TacticalView.walls] lists and `exits` doesn't is refused with the problem `wall`, a step into a square in `blocked` with `blocked`, and a diagonal step past a listed blocked square or past the end of such a wall with `cut_corner`. The accept-and-stop rule keeps a move from probing ground the party hasn't seen, and a wall the view lists leaves nothing to probe, so the member isn't charged movement for walking into it. A side in `exits` is an exit even when `walls` lists it too, and a step across it is judged as on any unseen ground. The checks that don't read terrain still apply to the whole path, such as the member's budget and a step onto a seen enemy, and a square within one square of a seen able enemy counts as next to it whatever lies between them. The member walks until the terrain refuses a step, stops on the square before it, spends the movement for the part walked and for the refused step, and crosses no exit, and a [`CombatantBlockedEvent`][osrlib.crawl.events.CombatantBlockedEvent] gives the square, the reason in `problem`, and the refused step's movement in `cost`. Charging the refused step keeps a bump from being a free look at the squares around the member, and the check has already counted that step against the member's budget. The square the member bumped into doesn't become seen, because the party's map memory records whole 10-foot cells and the bump shows one square. A move names only an exit beside a square the party has seen, and any other exit is refused with `tactical.move.no_exit` whether it's there or not. Locked by `test_tactical_unseen_ground.py`.
- The players get the whole of a move by a monster they see, its path, its cost, and its facing, behind a pillar or out of the light as much as in it. A walk changes no invisibility, so the move of an invisible monster has referee visibility, and the players get no copy of it. Locked by `test_tactical_preview.py::TestThePlayersCopyOfAMonstersPath`.

### The tactical battle: breath weapons

The Dragon page gives the "Shapes of breath weapon" as "**Cloud:** 50’ long, 40’ wide, 20’ high.", "**Cone:** 2’ wide at the mouth, 30’ wide at far end.", and "**Line:** 5’ wide along whole length.", and the sea dragon's breath is "Poison spittle, 100’ range, 20’ diameter." The SRD doesn't say where a breath is placed. On the grid a cone, a line, and a cloud with a length start at the breather's square, point toward an aimed square, and leave out the breather's own square. The cloud's height doesn't matter on a flat map. The sea dragon's spittle is a 20' cloud centred on an aimed square within 100'. The kernel's [`area_squares`][osrlib.core.tactical.area_squares] places each shape, so a wall shields what lies behind it, as it does a spell's area.

The breather aims at the square of a member it sees and has a line of sight to. The aim is the one that catches the most such members, then the one that catches the fewest of the breather's own side, then the one at the member first in marching order, and the choice takes no draw. A breath whose every aim catches no member it sees isn't used, and draws nothing. Whether it breathes is the abstract battle's rule: a breath with a chance in six rolls it each turn, and a breath with uses a day is used at once when none is spent today and after that on an even chance while uses remain, both on the monster-action stream. A monster that breathes stays where it stands that turn and strikes no blow, and under side turns by phases its breath comes with the shots. The Hellhound page says "2-in-6 chance per round of breathing fire. One target." and gives no range, so its breath takes one member it sees in its line of sight, at any distance, picked with equal chance on the monster-action stream. Under `aoe_friendly_fire` a breath also catches the breather's own side on its squares, with the sides reversed from a member's cast, and it never catches the breather. A creature of the breather's side that the breath slays before its own turn loses that turn. Every event about a creature the party can't see goes to the referee alone. An adventure's own monster can give its breath a shape or dimensions the grid can't place, such as a line with no width, which an abstract battle accepts because it reads only a length, and such a breath is never used on the grid. Locked by `test_tactical_monsters.py::TestBreathShapes`, `test_tactical_monsters.py::TestABreathTheGridCantPlace`, `test_tactical_monsters.py::TestBreathAim`, `test_tactical_monsters.py::TestWhenAMonsterBreathes`, `test_tactical_monsters.py::TestTheHellhound`, `test_tactical_monsters.py::TestBreathFriendlyFire`, `test_tactical_monsters.py::TestABlockMateSlainBeforeItsTurn`, and `test_tactical_monsters.py::TestBreathAndTheUnseen`.

### The tactical battle: a petrifying gaze

The Basilisk page says "Unless averting eyes or using a mirror, characters in melee are affected each round." On the grid a member is in melee with a gazer when they stand on one of the eight squares next to it, in its melee reach, so a wall or a closed door between them keeps the gaze off, and so does a diagonal that cuts a wall's corner. The gaze comes at the start of the gazer's turn, before it moves or attacks, and only a gazer that can act and whose group isn't running gazes. A member guards with [`TacticalDeclaration.gaze_defense`][osrlib.crawl.commands.TacticalDeclaration.gaze_defense] when the round opens. "**Averting eyes:** -4 penalty to-hit; the basilisk gains a +2 bonus to attack.", and the member keeps the `averted_eyes` condition until the round ends, or until the battle ends, however it ends, when that comes first. "Fighting by looking in a mirror incurs a -1 penalty to attack", and a member who declares a mirror without carrying one is refused with `battle.declaration.no_mirror`. A member who is asleep, paralysed, or turned to stone can't declare a guard, as an abstract battle takes no declaration from them, and is refused with `tactical.actor.cannot_act`. Before the fight moves to the grid, the same surprise rule applies as in an abstract battle. Within 30 feet, unless the basilisks are friendly, the surprised party's front rank meets the group's gaze once. The basilisks don't gaze again in the monsters' free round. A gazer seeing its own reflection in a mirror is the referee's to resolve in both modes. A member who is blind, asleep, or already turned to stone doesn't meet the gaze. Locked by `test_tactical_monsters.py::TestTheGaze`, `test_tactical_monsters.py::TestTheGazePassesBy`, `test_tactical_monsters.py::TestARoundsGrantsEndWithTheBattle`, and `test_tactical_monsters.py::TestTheSurpriseGaze`.

### The tactical battle: a curse made together

The Sprite page says "Five sprites can collectively curse a target (no attack roll; **save versus spells**)." On the grid the sprite whose turn it is leads the curse when enough others of its group are on the field and haven't finished their turns. Its target is a member it sees in its line of sight, at any distance, picked with equal chance on the monster-action stream, and the others' turns end with the curse. With too few to join, or nobody in sight, nobody curses and nothing is drawn. A sprite never strikes a blow, as in an abstract battle. Locked by `test_tactical_monsters.py::TestTheCurse`.

### The tactical battle: NPC adventurers

[`NpcPartyPolicy`][osrlib.crawl.battle.NpcPartyPolicy]'s rules choose for an NPC band on the grid, measured by squares and lines of sight instead of ranks, and a registered `ActionPolicy` is still ignored. An NPC caster declares its spell before initiative, as a member does, with a [`SpellDeclaredEvent`][osrlib.crawl.events.SpellDeclaredEvent] that goes to the referee alone when the party can't see the caster. The Combat page says "If a spell caster loses initiative and is successfully attacked or fails a saving throw before their turn, the spell being cast is disrupted and fails." The grid watches an NPC's declared spell as it watches a member's, and a disrupted NPC does nothing on its turn. The SRD gives no tactics for adventurers on the other side, so these are osrlib's:

- The policy's order holds across the band as the round opens: every cure is chosen first, then an NPC below half its hit points that carries a healing potion declares nothing when no band-mate cures, because it drinks on its turn, and only then may the others declare an attack spell.
- A cure goes by touch to the most wounded NPC of the band below half its hit points on the caster's square or one next to it. The cure's target holds its square that round until the cure is cast, and the caster doesn't move either, so the touch still reaches the target on the caster's turn. The hold ends when the cure can no longer come: the caster is slain, leaves the field, can't act, is confused, runs with its band, loses the spell, or has its cast disrupted. An area spell is aimed at the square of a member the caster sees, the one that catches the most members it sees, then the fewest NPCs, then the member first in marching order, with no draw. A line goes off at that square and runs on away from the caster. A spell with one target goes to a member it sees in its line of sight whom the rules let it name, picked with equal chance on the monster-action stream. The NPC chooses as the round opens and casts on its turn at the creatures that stand on the area's squares, or at its target if the target is still in range and sight, and otherwise the spell fizzles. A save whose declared aim lies off the field or on a blocked square is refused on load.
- An NPC with no enemy next to it shoots at a member it sees in its line of sight within the long range of a missile weapon it can fire, picked with equal chance on the monster-action stream.
- An NPC below half its hit points drinks a healing potion it carries when no NPC of the band declared a cure. An NPC with nobody to strike shakes awake a band member next to it whom a *sleep* spell put to sleep.
- The Thief page says "When attacking an unaware opponent from behind, a thief receives a +4 bonus to hit and doubles any damage dealt." An NPC thief back-stabs by the grid's engaged-foe route: under `back_stab_engaged_foe`, from the member's rear arc, when another combatant has struck the member in melee since the member's turn started. An NPC thief doesn't hide, as in an abstract battle.

Locked by `test_tactical_monsters.py::TestAnNpcCaster`, `test_tactical_monsters.py::TestNpcArchersAndThieves`, `test_tactical_monsters.py::TestAnNpcBackStabRefused`, `test_tactical_monsters.py::TestNpcPotions`, `test_tactical_monsters.py::TestTheNpcsOrderOfChoices`, `test_tactical_monsters.py::TestAnNpcAimInASave`, and `test_tactical_monsters.py::TestAScriptedNpcBattle`.

### The tactical battle: a fallen monster's body

The Troll page says "**Return from death:** If killed (0hp), will regenerate and fight again in 2d6 rounds." and "**Fire and acid:** Cannot regenerate damage from these sources. The only way to permanently kill a troll." On the grid a fallen monster's body lies on the square where it fell, and it stops nobody's move or sight. [`TacticalView.bodies`][osrlib.crawl.views.TacticalView.bodies] lists every body of the encounter's creatures on the field, in the light or not, as the party sees every monster on the field that isn't invisible (see [Creatures a side can't see](#the-tactical-battle-creatures-a-side-cant-see)), and a body is never invisible. Line of sight limits only what a member can do to a body, through the reach checks below. A member on a square next to a body can strike it with an `attack` that names it, through the abstract battle's blow at a fallen creature, with no attack roll, so a burning torch puts fire to a fallen troll. A member can also shoot at a body, or throw a flask of oil or holy water at it, as in an abstract battle, which is how a party burns a troll that nobody wants to stand next to. The shot or the throw goes through the abstract battle's resolution at a fallen creature, with no attack roll, and it needs the body within the weapon's or the flask's range and in the member's line of sight, measured on the grid as for a living target. A throw or a shot at a body next to the member is refused with `tactical.action.missile_adjacent`, as it is at a living target, a blow from farther off with `tactical.action.not_adjacent`, a shot or a throw at a body out of the member's line of sight with `tactical.action.out_of_sight`, and an id that names no body on the field with `tactical.target.unknown`. The SRD doesn't say how a spell reaches a body, so the grid follows the abstract battle's reading in [the troll's ledgers](#troll-damage-splits-into-regenerable-and-non-regenerable-ledgers). A spell whose usage deals damage, such as *magic missile* or the reversed *cure light wounds*, can name a body in `targets`, whether it's cast from memory or read from a scroll, and it resolves through the abstract battle's cast at a fallen creature: a touch on a body makes no attack roll, and a body makes no saving throw. It needs the body within the spell's range and in the caster's line of sight, measured on the grid as for a living target, so a touch reaches a body on one of the eight squares next to the caster and is refused with `magic.cast.out_of_range` from farther off. A body out of the caster's line of sight is refused with `tactical.action.out_of_sight`. A spell that deals no damage, such as *cure light wounds*' healing, can't name a body, and gets `tactical.target.unknown`, the code an id that names no creature gets. A body the view doesn't list, such as one of a group that fled, gets that code from every spell. An area that deals damage covers each body on its squares that the damage still counts against, as an area aimed at a group does in an abstract battle: a *fire ball*, a scroll of *fire ball*, or a wand of fire balls burns a fallen troll on its squares, with no saving throw, and a *lightning bolt* passes over it, as every area passes over an ordinary corpse. [`TacticalMagicOption.targets`][osrlib.crawl.tactical.TacticalMagicOption.targets] offers a body to each spell that accepts it, and [`preview_tactical_area`][osrlib.crawl.tactical.preview_tactical_area] lists a body that the action names in `affected`. The area preview doesn't list a body that an area covers, because the bodies an area's damage still counts against are those of regenerating creatures, and the players learn that a body regenerates only when the damage lands, as in an abstract battle. So an area's preview over a troll's body and over a goblin's is the same. Where the bodies lie is saved with the grid's positions, and a save that puts one off the field or on a blocked square is refused on load. A creature that gets up is placed after the command that brought it back, whatever the command was: a round's end, a referee's `AdvanceTime`, a referee command after which the session ends the round, or a member's *raise dead* at a dead member's body. It stands on the square where it fell when nobody else stands there. Otherwise it stands on the nearest free square it could walk to from its body, through the field's walls and doors but past whoever stands in the way, and a tie goes to the square with the smaller `y`, then `x`. When no free square can be walked to, it takes the nearest free square of the field in a straight line, with the same tie order. A [`CombatantPlacedEvent`][osrlib.crawl.events.CombatantPlacedEvent] reports the move. Two that get up together are placed in the order of the battle's positions. When the field has no free square at all, the creature waits off the field, as a combatant that didn't fit as the battle opened does, and comes on at the start of a later round by the rule that brings waiting combatants on. Locked by `test_tactical_monsters.py::TestBodies`, `test_tactical_monsters.py::TestAFlaskOrAShotAtABody`, `test_tactical_monsters.py::TestASpellAtABody`, `test_tactical_monsters.py::TestTheSpellPreviewsAtABody`, `test_tactical_monsters.py::TestAnAreaOverABody`, `test_tactical_monsters.py::TestATrollThatGetsUp`, and `test_raise_dead_in_battle.py::TestTacticalBattle`.

### The tactical battle: an invisible attacker

The Invisibility page says "If the subject attacks or casts a spell, the invisibility is broken, ending the spell." A member's, a monster's, and an NPC adventurer's invisibility end the same way, in both modes. The invisibility ends once the creature's attack action for the round has fully resolved, so every swing, routine, or shot of that action is made unseen, a hasted creature's second routine or shot included, for members, monsters, and NPC adventurers alike. It ends however the action ended: after a hit, a miss, a mirror image struck, or a kill on the first attack of a routine. A breath, each caster's share of a curse, and a cast end it too. Then the effects that made the creature invisible end, and the party sees it: in an abstract battle if a member can, and on the grid wherever it stands on the field. The Pixie page says "May remain invisible when attacking", but a pixie's invisibility is a manual ability, so no data makes a monster naturally invisible, and the referee resolves a pixie's. Locked by `test_tactical_monsters.py::TestAnInvisibleAttacker` and `test_tactical_monsters.py::TestWhenInvisibilityEnds`.

### The tactical battle: morale and a monster's special abilities

A group that runs neither breathes, gazes, curses, nor declares a spell, because a running group only runs, as in an abstract battle. A breath, a curse, or a cast already resolved stands. Swallowing whole is a manual ability in both modes, so what happens to a member inside a monster that runs is the referee's to rule. Locked by `test_tactical_monsters.py::TestMoraleAndSpecials`.

## Documented adaptations

`Ruleset`-flagged deviations from rules-as-written. The flags `hp_reroll_at_first_level`, `encumbrance`, `variable_weapon_damage`, `individual_initiative`, `thac0_arithmetic`, `weapon_reload`, and `hd5_counts_as_magical` are SRD optional rules rather than adaptations, so this section doesn't list them. The flags `ability_score_method` and `max_hp_at_first_level` are house rules, which [House rules](#house-rules) lists.

### `combat_mode` (default `abstract`)

By default, osrlib tracks [ranks and distances](#distance-in-an-abstract-battle-and-each-members-advance) without a battle map. With `"tactical"`, dungeon fights start on a grid of 5-foot squares. A [fight on a wilderness hex](#close-combat-on-a-hex-uses-dungeon-distances) starts on the grid or moves there when a group willing to fight comes within 120 feet of a living member.

The SRD describes play with miniatures or a map but specifies no grid for combat. osrlib uses [a square grid](#the-tactical-grid-5-foot-squares-and-a-step-cost-of-2-or-3) and [individual turns](#the-tactical-battle-whose-turn-it-is) in the style of SSI's Gold Box games. In `tactical` mode the session refuses `ResolveBattleRound` with `session.command.wrong_mode`. Tactical round commands get the same refusal in `battle`. Locked by `test_tactical_battle.py::TestTheModeSwitch` and `test_travel.py::TestEncountersOnTheRoad`.

### `tactical_side_turns` (default `phases`)

Under side initiative on the grid, `"phases"` starts the turns of every member of the party's run together and lets them act in any order, and `"combatants"` gives each member a whole turn before the next starts. Individual initiative ignores it. [The tactical battle: whose turn it is](#the-tactical-battle-whose-turn-it-is) has the details. Locked by `test_tactical_battle.py::TestPhases` and `test_tactical_battle.py::TestCombatants`.

### `back_stab_engaged_foe` (default on)

On the grid, a thief's back-stab from the rear arc of a foe that another combatant has attacked in melee since the foe's last turn counts as one on an unaware opponent. With the flag off, a back-stab on the grid needs the party's free round or a hiding thief, as in an abstract battle. [The tactical battle: three ways to back-stab](#the-tactical-battle-three-ways-to-back-stab) has the details. Locked by `test_tactical_attacks.py::TestBackStab::test_the_engaged_foe_route_needs_the_flag`.

### `readying_takes_action` (default on)

The SRD has no rule for changing weapons in a fight, as [Readying a weapon or a shield](#readying-a-weapon-or-a-shield) quotes, so the cost of readying is the referee's ruling, and tables rule it both ways. With the flag on, readying a carried weapon or shield takes the member's action for the round. With it off, readying is free: `ReadyItem` is also legal in a battle and takes no time anywhere. The `ready_item` declaration and tactical action are unchanged under either setting, and each still takes the member's action.

With the flag off, a `ReadyItem` allows this in each mode:

- In an encounter, the session accepts it as it does with the flag on, and it passes no round, during a pursuit too, so the monsters don't act and the chase doesn't move.
- In an abstract battle, a member in `EncounterView.declarers` readies between rounds, with the checks a `ready_item` declaration from them makes, and then declares any action for the round, such as a shot with the bow just readied.
- In a tactical battle, a member readies during their own turn before their action: a round is open, the member is in `TacticalView.acting`, and they haven't taken their action or ended their turn. The readying uses neither the action nor the movement, doesn't end or start the turn, and doesn't change the phase under `"phases"`. A member who declared a spell may ready before casting, as a member in an abstract battle may ready between rounds before declaring a cast. Under `"combatants"` a member can't ready while another member is partway through a turn. Once the member has acted, the session refuses the readying with `tactical.turn.finished`, so a member can't shoot a bow and then take up a shield for the monsters' turn. Under individual initiative, a member who delays their turn can ready before the delay and again after it, which is the same as acting after the monsters.

There's no limit on how many times a member readies. A confused member is refused with `session.command.member_confused`. In an abstract battle, that's because the free readying would come before the round's save, which decides whether the member acts with free will. In a tactical battle, the save comes first, so a member who made it readies like any other, and only a member who acts by the behaviour table is refused. A readying draws no dice under either setting, and a refused one costs no draw, no time, and no state. The flag is a table rule, so the player view shows it in `EncounterView.readying_takes_action`, and `EncounterView.ready_items` judges the form of readying the table plays. With the flag on, the session refuses `ReadyItem` in a battle with `session.command.wrong_mode`, as it did before the flag existed. Locked by `test_free_readying.py` and `test_ready_item.py::test_what_leaves_the_equipped_slots_is_what_the_event_and_the_option_name`.

### `deprivation_penalties` (default off)

With the flag on, going without food or water has penalties, which the SRD leaves "at the referee's discretion, for example". The engine tracks consumption whether the flag is on or off. The defaults come from the SRD's examples:

- After one full day without food or water, −1 to attack rolls, through a modifier effect the engine writes. Fatigue also comes after three turns without rest instead of six.
- After two days, movement also halves: the member's exploration rate, which sets the party's when they're slowest, their running rate in an evasion or a chase, their encounter rate in a battle, and the player view's movement rate for them.
- From the third day on, the character loses 1d4 hit points each day, rolled on the effects stream.

Water and food deprivation don't stack, and the worse of the two applies. The numbers in the schedule are invented, since the SRD gives only an open list. The schedule counts each member's own days without food or water, and the party's shared rations decide who goes short on a day they don't cover everyone, as [Rest, fatigue, sleep, and provisions](#rest-fatigue-sleep-and-provisions) describes. Locked by `test_exploration.py::TestProvisions`, `test_a_short_day_feeds_the_longest_hungry_first_and_eats_every_ration` among them.

### `aoe_friendly_fire` (default on)

With the flag on, an area that overlaps a melee catches the party too. An area that lands on a group at melee range (5' or less) adds the party's engaged front rank after the monsters, in marching order, and they use up whatever footprint capacity is left. With the flag off, an area aimed at a monster group never includes party members. Locked by `test_battle.py::TestAreaFootprint`.

On the grid the flag keeps its meaning with squares in place of the footprint: with it on, an area whose page names every creature catches each creature on its squares, members and monsters alike, and with it off, such an area catches only the monsters, or only the members when it helps them. Locked by `test_tactical_magic.py::TestAreas::test_friendly_fire_decides_whether_a_harmful_area_catches_members` and `test_tactical_magic.py::TestAreas::test_a_helpful_area_for_every_creature_catches_monsters_only_with_friendly_fire`.

### `formation_width_limit` (default on)

With the flag on, the space around the party limits how many combatants fight side by side. RAW prints one number and leaves the rest to judgement. Other Combat Issues gives one example.

> **10’ passage:** Enough space for at most 2–3 characters to fight side-by-side.

- [On a hex](#how-many-enemies-can-reach-the-party-in-the-open), enemy groups in abstract melee share four more places than the width of the party's front row. The following measurements apply in dungeons.
- osrlib uses the low end, two in ten feet, and measures the space instead of naming a number for each kind of cell.
- The rank width is the side of the largest square of open cells that includes the party's cell, times 10', divided by 5' for each combatant. That's two in a one-cell passage, however far it runs, and at a crossroads of one-cell passages. A room gives twice its shorter side in cells: four in a room two cells square, eight in a room four cells square, and four in a room 2 by 8 cells.
- The measured space stops at walls, at doors, and between a cell of an area and a cell of no area. A doorway is a threshold, not room to fight side by side, and a room's open mouth never counts the corridor beyond it.
- An open edge between two areas is open floor. The SRD's rule judges "the available space around" a combatant, and an area is a unit of the adventure's key, not a wall: a cell cut out of a room for a prompt, a talk spot, or a trap leaves the floor around it as open as before. So a room cut into several areas that join by open edges is one space. A 5 by 5 room with a one-cell area at its centre gives 10 on that cell and everywhere else in the room, as it does keyed as one area, so the width never shows the players that the room holds a separately keyed cell ([#567](https://github.com/mmacy/osrlib-python/issues/567)).
- The rule has one weakness. Corridor cells keyed as an area are floor of the same kind as a room, so the space crosses a room's open mouth into such a corridor, where it stops at corridor cells of no area. A band of corridor cells two deep beside a 3 by 3 room's open side gives 4 when the cells belong to no area and 6 when they're keyed as an area.
- The width comes from the party's cell, which doesn't change during a battle, so it stays the same for the whole fight. The player view reports it in `EncounterView.formation_width`.
- The ranks toward each group are rows this wide, or narrower when the party chose fewer columns (see [The party chooses how many stand abreast](#the-party-chooses-how-many-stand-abreast)), so the width caps how many members can fight one group hand to hand.
- Each monster group's front rank is as wide, and only its monsters make melee attacks (see [A monster group fights in a front rank as wide as the formation](#a-monster-group-fights-in-a-front-rank-as-wide-as-the-formation)).
- The same limit bounds how much of an area effect's footprint a formation takes.

With the flag off, any number of enemies can strike. The party keeps any width the players chose. Otherwise every member at the same distance stands in one row. A dungeon imposes no limit on an area's width. Outdoors the [area's own width](#the-area-footprint) still applies. Locked by `test_battle.py::TestFormationWidth`, `test_battle_player_view.py::TestThePositionsInThePlayerView`, `test_monster_frontage.py`, and, for the boundaries between areas, `test_fighting_space.py`.

### `magic_item_death_save` (default on)

The SRD gives the referee an optional save for a dead character's magic items, and osrlib makes it the default. When a kill destroys equipment, as lightning and disintegration do, the engine rolls a save for each carried magic item:

- The engine rolls 1d20 for the item. The item saves when the roll reaches the owner's saving throw target in the category of what killed the owner: a breath weapon uses breath, a spell uses spells, a device uses wands, and anything else uses death.
- The item adds its best combat bonus to the roll, the highest of its attack, damage, and AC bonuses, so a better item is more likely to survive. A cursed item's bonuses are penalties, so its roll goes down, by 2 for a −2 item.

[`EquipmentDestroyedEvent.saved_items`][osrlib.core.events.EquipmentDestroyedEvent.saved_items] lists the items that survive. When a party member dies in a dungeon or on the road, the engine moves those items into the [pile][osrlib.crawl.dungeon.DropPile] on the party's cell or hex during the command that killed the member. With the flag off, items share their owner's fate. Locked by `test_combat.py::TestDestroyEquipment` and `test_loot_and_traps.py::TestBreathSavedItems`.

### `winning_town` (default `home`)

Awarding XP requires a "return to safety" but gives no victory condition for a quest. When [`QuestSpec.wins_on`][osrlib.crawl.quests.QuestSpec.wins_on] is `"return"`, osrlib treats the adventure's home town as the destination. That preserves a quest's original ending when you place the adventure on a larger map. A different town [settles the trip](#any-town-settles-a-trip) and play continues.

Set [`Ruleset.winning_town`][osrlib.core.ruleset.Ruleset.winning_town] to `"any"` if reaching any town should suffice. The concluding quest must still be complete, with no open trip. A party resuming an adventure in a qualifying town can win on [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure].

See `core/ruleset.py`, `crawl/_expeditions.py`, and `test_travel.py::TestTrips::test_another_town_settles_the_trip_and_wins_only_if_the_ruleset_says_so`.

### `xp_award_timing` (default `on_return`)

The default, `on_return`, pays survivors for defeated monsters and recovered treasure when [the trip ends](#when-the-party-returns-to-safety). The author can make the concluding quest's location safe.

`immediate` is the convention of computer role-playing games, offered as an adaptation:

- The party earns monster XP when the encounter ends and treasure XP when it picks up [new treasure](#what-the-party-picks-up-again).
- Each award divides among the members living at that moment.
- Dropping treasure doesn't take back XP. Settling the trip adds no more XP.

Both timings leave retainer shares due at settlement. Locked by `test_award.py::TestImmediateTiming`.

### `retainer_xp_pct` (default 50)

The percentage of each experience award a new retainer keeps. 50 is RAW: the SRD's Retainers page says the XP retainers receive "is penalised by –50%". A table that gives retainers a full share sets 100, and a table that gives them another fraction sets that percentage.

- The flag sets the `xp_share_pct` of a [`RetainerRecord`][osrlib.crawl.party.RetainerRecord] when a command writes a new one and names no percentage, as a [`SetRetainer`][osrlib.crawl.commands.SetRetainer] with `xp_share_pct` unset does.
- Each record then has its own number, so the flag doesn't change a retainer already in the party, and a referee can give one retainer different terms.
- It doesn't set a companion's share.

Locked by `test_member_kinds.py::TestMakingARetainer` and `test_xp_share.py::TestEveryOtherAward`.

### `retainer_peril_checks` (default `True`)

Whether the session rolls a retainer's loyalty checks in peril itself. The SRD says "a loyalty check may be required in extreme peril", and leaves it to the referee to say when. With `True`, the session rolls [the two checks osrlib defines](#a-retainer-checks-loyalty-when-their-employer-falls-and-when-half-the-party-has-fallen). A table whose referee calls every check sets `False`.

- With `False`, an employer's fall and the fall of half the party roll nothing, and a battle keeps no record of them.
- A referee's or a trigger's [`CheckLoyalty`][osrlib.crawl.commands.CheckLoyalty] rolls either way, and a retainer who fails it deserts either way.
- A deserter leaves the party either way, including one a referee sets deserting with `SetRetainer`.

Locked by `test_peril.py::TestTheSwitch`.

### `referee` (default `present`)

Whether a referee runs the table. The SRD's game has one, who plays everyone the players don't, so `present` is the default. A person who plays alone, or friends who each run some of the party, set `absent`, and the players then give the orders of every member. osrlib's rulings for `absent`:

- [`companion_control`](#companion_control-default-referee) is `player`. An input that leaves it out gets that value, which the ruleset stores, and an input that gives `referee` for it is refused, because the two contradict each other. `GameSession.new` refuses such a ruleset too, because pydantic's `model_construct` and `copy` can build one without the check, and its save wouldn't load.
- A companion goes to the first living player character in marching order when they join, when their controller leaves the party or becomes a retainer, and when a [`RevokeControl`][osrlib.crawl.commands.RevokeControl] takes them from another. A `RevokeControl` of a retainer is refused with `party.control.unchanged`, because their employer already has them.
- A companion waits with no controller only while the party has no player character. The command that brings one in gives them the companion, with a [`ControlChangedEvent`][osrlib.crawl.events.ControlChangedEvent] the players see.
- A party's starting record of a retainer or a companion with no controller gets one as the session is built: the employer, or the first living player character. No event reports it.
- A retainer who [deserts](#a-retainer-who-fails-a-loyalty-check-deserts) keeps taking orders from their employer's player until they leave. The rules that bind a deserter are the same: a retreat is still the only order the session accepts for them in a battle, until [no player character stands](#when-no-player-character-stands-a-deserter-stays).
- The players see every member's whole sheet, so [`CharacterSpec.appears_as`][osrlib.crawl.adventure.CharacterSpec.appears_as] has no effect, and the event that reports the join states the companion's own class and level.
- The session refuses no referee command, because the interpreter that runs the adventure's triggers sends those and the session can't tell who sent one. `GameSession.command_permission` still refuses each for a player.
- The option changes no draw.

Locked by `test_command_permission.py::TestTheRulesetField`, `test_command_permission.py::TestNoReferee`, and `test_command_permission.py::TestACompanionPassesOn`.

### `companion_control` (default `referee`)

Who gives a companion's orders when they join through [`JoinParty`][osrlib.crawl.commands.JoinParty]. The SRD has the referee play everyone the players don't, so `referee` is the default: the companion joins with no controller, and the players see the reduced form of [Companions: what the players see of one the referee controls](#companions-what-the-players-see-of-one-the-referee-controls). A table that would rather play the people who join it sets `player`.

- With `player`, the companion's controller is the first living player character in marching order. Retainers and other companions ahead of that character are passed over.
- When no player character is alive, the controller is the first player character in marching order, whose player is still at the table. When the party has no player character at all, the referee controls the companion.
- The option also decides who gets a companion when their controller leaves the party or becomes a retainer, as [Retainers leave with their employer, and a leaving member's companions pass on](#retainers-leave-with-their-employer-and-a-leaving-members-companions-pass-on) describes. At other times, a referee's `GrantControl` and `RevokeControl` and a player's `TakeControl` change the controller, whatever the option says.
- It changes no draw, and it doesn't apply to a companion in a party's starting records, whose controller the record states.

Locked by `test_companions.py::TestCompanionControl` and `test_command_permission.py::TestACompanionPassesOn`.

### `retainer_adventure_checks` (default `True`)

On is RAW: the Retainers page makes a loyalty check "After an adventure". With it on, [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] rolls that check for each retainer who came back, as [The settlement after an adventure pays the retainers and rolls their loyalty](#the-settlement-after-an-adventure-pays-the-retainers-and-rolls-their-loyalty) describes. At a loyalty of 7, the score an average Charisma gives, the check fails 15 times in 36, and some tables don't use it.

- With it off, the settlement still pays, still marks the retainers settled, and still changes loyalty by 1 for a bonus or for pay owed, but it rolls no check and never creates the `"loyalty"` stream.
- A referee's or a trigger's [`CheckLoyalty`][osrlib.crawl.commands.CheckLoyalty] rolls either way, and the checks in peril follow [`retainer_peril_checks`](#retainer_peril_checks-default-true).

Locked by `test_retainer_pay.py::TestSettling::test_with_the_checks_off_nothing_is_rolled_and_the_loyalty_changes_still_apply`.

### `forced_doors_stay_unstuck` (default off)

Whether a stuck door stays free once it has been opened. The SRD's Dungeon Adventuring page says "Doors opened by adventurers (by whatever means) are likely to swing shut after they pass", and doesn't say whether a stuck door sticks again when it does. With the flag off, it does, and the party forces it on every pass or wedges it open. With it on, the first opening frees the door for good. A freed door still swings shut behind the party. `OpenDoor` then opens it, in a tactical battle too, and `ForceDoor` is refused with `exploration.door.not_stuck`, as at a door that was never stuck.

- Whatever opens a stuck door in play frees it: a `ForceDoor` that succeeds or that breaks a *hold portal*, a *knock*, and a monster that opens the door in a chase or in a tactical battle. Each of them overcame what made the door stick, so the rule is the same for all of them.
- A door that a referee or a trigger opens with `SetDoorState` isn't freed, because the command changes only what it names. A portcullis written as a stuck door that a lever raises is stuck again once it drops, unless something in play has freed it.
- `SetDoorState.unstuck` frees a door or makes a freed one stick again, under either setting. An author whose portcullis should bar the way again after the party has forced it sets `unstuck` to `False` in the consequence that drops it.
- A failed attempt to force the door doesn't free it.
- Pursuers aren't affected. A stuck door costs them nothing, as a door that isn't stuck costs them nothing, so only a spike, a *hold portal*, or a *wizard lock* on a freed door stops them.
- A lock, a gate, and a hold still apply to a freed door. A hold the party doesn't know of still plays as a stuck door, so a freed door that's refused with `exploration.door.stuck` is under one, or a referee has made it stick again.
- The session records the freeing in [`DoorState.unstuck`][osrlib.crawl.dungeon.DoorState.unstuck] only with the flag on. With it off the door does stick again, so there is nothing to record, and a save from before the flag existed stays equal to a replay of its command log.
- The first `OpenDoor` that finds a stuck door is accepted and reports `exploration.door.stuck` in a player `DoorEvent`. The view sets `EdgeView.door_stuck`. Another try while it sticks is refused with the same code.

Locked by `test_forced_doors_stay_unstuck.py`.

## House rules

These `Ruleset` flags turn on rules that the SRD doesn't print. Each one is off by default, so a game uses it only when you turn it on. `examples/rulesets/creation_house_rules.json` in the osrlib repository is a ruleset with both of these on.

### `ability_score_method` (default `3d6`)

`3d6` is RAW: each ability score is the sum of three d6.

`4d6_drop_lowest` throws four d6 for each ability, and the lowest die doesn't count, so the score is the sum of the other three, from 3 to 18:

- When two or more dice tie for lowest, the first of them thrown is dropped, so the same draws always give the same three dice in the same order.
- [`AbilityScoreRolls.rolls`][osrlib.core.character.AbilityScoreRolls.rolls] keeps the three dice that count, in the order thrown, and [`AbilityScoreRolls.dropped`][osrlib.core.character.AbilityScoreRolls.dropped] has the dropped die of each ability.
- All four dice of STR are thrown before any of INT, and so on in the SRD's order, so the scores take 24 draws from the creation stream instead of 18. The same seed gives different scores, and a different hit die and starting gold after them, than it gives with `3d6`.

The method affects only the characters you create, and NPC adventurers always roll 3d6. Locked by `test_creation_house_rules.py::test_4d6_drop_lowest_counts_three_dice_and_names_the_dropped_one` and `test_creation_house_rules.py::test_4d6_drop_lowest_throws_the_draws_in_order_and_advances_24_dice`.

### `max_hp_at_first_level` (default off)

With the flag off, a first-level character's hit points are the class's hit die as rolled plus the CON modifier, as RAW says. With the flag on, they're the hit die's size plus the CON modifier, and at least 1, and [`HitPointRoll.maximized`][osrlib.core.character.HitPointRoll.maximized] is `True`:

- The hit die is still thrown, and so are the rerolls of `hp_reroll_at_first_level`, so [`HitPointRoll.rolls`][osrlib.core.character.HitPointRoll.rolls] lists the same dice as with the flag off. The stream ends in the same place, so the starting gold roll after the hit die is the same either way.
- The flag affects only character creation. [`level_up`][osrlib.core.classes.level_up] rolls each later level's hit die as usual.

Locked by `test_creation_house_rules.py::test_the_maximum_draws_what_the_roll_draws_so_the_gold_is_the_same` and `test_creation_house_rules.py::test_the_maximum_is_the_die_size_plus_the_modifier_and_at_least_1`.

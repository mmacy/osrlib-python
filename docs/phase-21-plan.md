# Phase 21 plan: retainers and companions

**Status: built. The maintainer approved this plan for implementation on 2026-12-20, and pull requests #848, #850, #852, #853, #856, #859, #860, #864, and DOCS_PR built it. The open follow-up issues are #847, #849, #851, #854, #855, #857, #858, #862, and #865.** "Decided" lists the rulings the maintainer made, and "Choices without a separate ruling" lists the choices that the plan made and the maintainer can still change.

Phase 21 of the osrlib spec lets people who aren't player characters travel with the party. There are two kinds. A character hires a **retainer** in town, pays them, shares treasure and experience with them, and can lose them when the danger or the pay is worse than they agreed to. A **companion** is an NPC who joins because of the story: a freed prisoner, a guide, a person the party escorts, or an ally who later turns on the party. The phase closes issues #172 and #799.

## Goal

A game with no referee can hire, pay, and lose retainers by the SRD's rules, through player commands and the session's own triggers, and an adventure can add a companion to the party and take one away. A game with a referee gets the same rules and can overrule each of them. Today a game can only add a character with the referee command `AddMember`, and that character is an ordinary member with a full experience share, no pay, no loyalty, and no limit from Charisma.

Clients need this for four jobs, in this order of demand: hiring in town with no referee, replacing a dead character (including taking over a retainer), a companion who joins during play, and a town whose adventure names the people for hire.

## The three kinds of member

| Kind | How they join | Who gives their orders | Employer, pay, and the Charisma limit | Loyalty |
| --- | --- | --- | --- | --- |
| Player character | Character creation or `AddMember` | Their player | No | No |
| Retainer | A character hires them | The employer's player | Yes | Yes |
| Companion | The adventure or the referee adds them | The referee, who can give them to a player | No | No |

A player character who joins late, such as a replacement for one who died, is a player character added with `AddMember`. It is neither of the new kinds.

Mercenaries and specialists are out of scope. The SRD's Hirelings page says "Hirelings do not accompany characters on adventures", and its Mercenaries page says "Mercenaries will not accompany characters on adventures". Both serve strongholds, armies, ships, and months of downtime, which the spec leaves out. A man-at-arms, a torchbearer, or a porter who goes into the dungeon is a retainer: a 1st-level fighter, or a normal human once that PR is built.

The words "hireling" and "henchman" are not osrlib terms. The docs say once that a B/X retainer covers what other editions call a henchman.

## Evidence

The table pairs each ruling with the SRD text that supports it, quoted from `srd/`. Where the SRD leaves a matter to the referee, the table marks the ruling as osrlib's, and the ruling becomes an entry in `docs/adaptations.md` that a named test enforces.

| Ruling | Page | SRD text |
| --- | --- | --- |
| A character keeps at most the number of living retainers their Charisma allows. | Retainers | "A character’s Charisma score defines the maximum number of retainers that will work for them at any one time" |
| A retainer's level is at most the hiring character's, checked when the offer is made. | Retainers | "must be of equal or lower level to the hiring PC" |
| An offer is answered by 2d6 on the Retainer Hiring Reactions table, plus the hiring character's reaction modifier. | Retainers | "Once an offer is made, the referee determines the potential retainer’s reaction by rolling 2d6 on the table below" and "The roll is modified by the hiring character’s NPC reactions modifier due to CHA" |
| The offer's terms add from -2 to +2. | Retainers | "The referee may apply a bonus or penalty, depending on the attractiveness of the deal (+1 or +2 for generous offers, -1 or -2 for poor offers)." How an offer earns each number is osrlib's ruling: see "Hiring". |
| A bad reputation subtracts 1 or 2. | Retainers | "A penalty of -1 or -2 may be applied, if the hiring PC has a bad reputation." What earns a bad reputation is osrlib's ruling. |
| "Roll again" rolls again at once, with the same modifiers. | Retainers | The table's result for 6 to 8. |
| Ill will costs 1 on later hiring rolls in the same town. | Retainers | "further hiring reaction rolls made in the same settlement or area" |
| An applicant asks 1 gp a day and a half share by default. | Retainers | "For example: a fee of 1gp per day plus a half share of treasure." Scaling the wage by level is osrlib's ruling, based on "More experienced retainers will want a higher rate of pay". |
| The employer pays the retainer's keep and gear. | Retainers | "The hiring PC must also pay for the retainer’s daily upkeep (food and lodgings) and for any new adventuring gear, weapons, or mounts the retainer requires." |
| A retainer's treasure share is the treasure divided by the number of shares. | Retainers | "Fractional shares of treasure are calculated by dividing the treasure by the total number of shares." |
| Experience divides evenly over the survivors, retainers included, and a retainer then keeps half. | Awarding XP, Retainers | "divided evenly between all characters who survived the adventure" and "Awarded XP is always divided evenly, irrespective of how the players decide to divide the treasure." The Retainers page halves what a retainer receives. |
| Loyalty starts at the score for the hiring character's Charisma, plus 1 on a hiring roll of 12 or more. | Retainers | "Loyalty is determined by the hiring character’s CHA" |
| A loyalty check is 2d6, and it succeeds at the loyalty score or under. | Retainers | "If the roll is lower than or equal to the retainer’s loyalty, the check succeeds." |
| A retainer never makes a morale check. | Morale | "Retainers do not make morale checks in combat, but a loyalty check may be required in extreme peril" |
| A retainer checks loyalty in peril, and a failure takes them out of the player's control. | Retainers | "In situations of unexpectedly great danger. If the roll fails, the retainer will likely flee." Which situations count is osrlib's ruling: see "Loyalty". |
| A retainer checks loyalty after each adventure and quits on a failure. | Retainers | "If the roll fails, the retainer will not work for the PC again." |
| Generous pay raises loyalty, and unpaid pay lowers it. | Retainers | "Saving a retainer from danger or granting generous treasure rewards may increase loyalty." and "Ill-treatment of a retainer or lack of treasure may decrease loyalty." The amounts are osrlib's ruling. |
| A player gives a retainer's orders. | Retainers | "instead following instructions from PCs" |
| Who an applicant is, how many answer, and what finding them costs. | Retainers, Hirelings | The SRD states no numbers: "The response will depend on the availability of suitable hirelings in the area and the offer made." osrlib's ruling. |
| Companions: who runs them, what the players see of them, and their experience share. | | The SRD has no rule for an NPC who travels with the party without being hired. osrlib's ruling. |
| What happens to a retainer whose employer dies, and what a deserter takes. | | The SRD is silent. osrlib's ruling. |

## Design rules

1. **A retainer and a companion are party members.** Each is an ordinary `Character` in `Party.members`, so marching order, light, encumbrance, battle declarations, both battle modes, and saves apply with no change. Only the rules that treat them differently read the records below.
2. **Control is a property of a member, separate from the member's kind.** It says who gives the member's orders: a player, or the referee.
3. **Every retainer rule works with no referee.** Each step the SRD gives the referee is either a session rule with a stated trigger or a play command, and each has a referee command that overrules it.
4. **The players never see a loyalty score, a loyalty roll, or the sheet of a companion the referee runs.**
5. **Everything is additive within `SCHEMA_VERSION` 5.** A game with no retainers and no companions makes no new draw, so every golden file stays byte-identical.
6. **Values and wording come from the SRD or from osrlib.** Nothing comes from a printed book or from another publisher's hiring tables.

## Control

Each retainer and companion has a controller: the id of a player character, or nothing, which means the referee. osrlib has no model of players, so control goes to a character, and that character's player gives the orders. A client that seats players, such as a virtual tabletop, seats the member with that character. In a game with one player, the controller is either the player or the referee.

- A retainer's controller is their employer.
- A companion's controller is set when they join, by `Ruleset.companion_control`. The default, `referee`, gives them to the referee. A game with no referee sets `player`, which gives each companion to the first player character in marching order. The session doesn't play a companion itself, so a game with no referee that keeps the default has nobody to give a companion's orders in a battle.
- **`GrantControl(member_id, character_id)`** and **`RevokeControl(member_id)`** are referee commands for a retainer or a companion. A change of control is a player-visible event.
- **`TakeControl(character_id, member_id)`** is a play command that gives a companion to the named character. The session accepts it only for a companion that a player already controls, so the players can settle among themselves who runs a companion, and the referee's companions stay the referee's. It doesn't apply to a retainer, whose controller is the employer.
- **Asking the players is the client's job.** A command resolves at once, so the session can't wait for an answer to "who takes this companion?", and a companion with no controller in a game with no referee would have nobody to give their orders. The companion therefore always joins with a controller, and the event that reports the join names it. A client with several players asks them and sends `TakeControl` for the one who volunteers. At a table with a referee, the client passes the volunteer to the referee, who sends `GrantControl`.
- **Enforcement belongs to the server.** osrlib can't tell who sent a command, so it accepts an order for any member, as it does today. It reports each member's controller in the views, and a new public function returns the members that a command gives orders to. A server uses the view and the function to refuse a player's order to a member the referee runs. A server that knows which player plays which character, as a virtual tabletop does, also refuses an order to a member another player's character controls.
- A player character's control doesn't change in this phase. A charmed player character that the referee runs would use the same property later.

## What the players see

A player sees the whole sheet of every player character and every retainer, as today. How much of a companion's sheet the players see depends on who controls the companion.

- **While a player controls the companion**, the player view shows the whole sheet.
- **While the referee controls the companion**, the player view shows what the party can observe: the name, the class, the weapon in hand, the armour and shield worn, the conditions, and whether they are dead. It doesn't show ability scores, alignment, level, experience, spells, pack contents, or hit points, so nothing on the sheet reveals a companion who means to turn on the party. An author can write a different class for the players to see, for a thief who poses as a fighter.
- `PlayerView.party` lists the members whose sheets the players see, as `MemberView`. A new `PlayerView.companions` lists the companions the referee runs, in the reduced form, and a new `PlayerView.marching_order` gives every member's id in order.
- The session reports no hit points for a companion the referee runs, as for a monster. `TakeTreasure` doesn't put treasure in such a companion's pack unless the command names them.

## The records

`Party` gains two lists, because both describe relationships between members and a party document should include them.

`retainers`, one record for each retainer:

| Field | Meaning |
| --- | --- |
| `member_id` | The retainer. |
| `employer_id` | The character who hired them. |
| `controller_id` | The employer, or nothing after a failed loyalty check or a referee's `RevokeControl`. |
| `loyalty` | From 2 to 12. Referee-side. |
| `wage_cp_per_day` | The daily fee, 0 or more. |
| `treasure_share_pct` | 50 is a half share and 0 is none. |
| `xp_share_pct` | 50 by the SRD. |
| `owed_cp` | Pay that has come due and hasn't been paid. |
| `deserting` | Set by a failed loyalty check in peril. |

`companions`, one record for each companion:

| Field | Meaning |
| --- | --- |
| `member_id` | The companion. |
| `controller_id` | A player character, or nothing for the referee. |
| `xp_share_pct` | 50 by default. A person the party escorts has 0. |

A retainer can't be an employer, because the SRD's limit is "per PC". The employer's limit counts living retainers. A companion counts against no one's limit.

## Hiring

- **`SeekRetainers`** (play, town) spends a day and puts applicants in the session's pool, replacing the ones nobody hired. By default it rolls 1d4-1 applicants, each a classed character from the SRD's NPC Adventurer Class and Level table (the d8 class roll and the Basic column's 1d3 for level), with the level capped at the party's highest. A new public kernel function builds one adventurer of a given class and level, and it shares code with `generate_npc_party` without changing that function's draws.
- With **`TownSpec.retainers`**, an adventure sets the dice, a fee for the search, and named candidates with their own class, level, gear, and asking terms. Named candidates stay until hired.
- An applicant asks 1 gp a day for each level and a half share.
- **`OfferRetainer(character_id, applicant_id, wage_cp_per_day, treasure_share_pct)`** (play, town) makes the offer. Validation refuses, at no cost, an employer who is a retainer or a companion, is dead, or is at their limit, and an applicant above the employer's level. The session then rolls the reaction. Each of the two terms scores -1 below what the applicant asks, 0 at it, and +1 at double the wage or at a full share, and the sum is the offer's modifier.
- Accepted: the applicant joins at the back of the marching order with the gear they came with, and the record is created. Refused: that applicant accepts no further offers from that character. Ill will: the applicant leaves, and later hiring rolls in the town are at -1, which doesn't stack.
- A character's reputation is -1 for each retainer who left them unpaid, to a floor of -2. A referee can set it.
- The player view gains the applicants (name, class, level, asking terms) and a map of the rejections each offer would get, as `town_healing_rejections` does for healing.

## Pay

A retainer's wage and treasure share leave the party when paid. osrlib doesn't model a retainer's private money, so everything on a retainer's sheet is the party's property that the retainer carries: the gear the employer bought, and hauled treasure.

- **Wage.** At each day boundary, where the session already uses up rations, each living retainer's wage is taken from the employer's purse, then from the other purses in marching order. What can't be paid is added to `owed_cp`. A wage paid during an adventure lowers the treasure snapshot by the same amount, so wages don't reduce treasure experience.
- **Treasure share.** When the party returns to town, after the experience award, each surviving retainer is owed `gain * share / total shares`, where `gain` is the same treasure gain the award counted, each surviving player character counts for 100 shares, and each surviving retainer counts for their `treasure_share_pct`. The amount is added to `owed_cp`.
- **`SettleRetainers`** (play, town) pays what is owed from the party's coin and takes an optional bonus for each retainer, then rolls each retainer's loyalty check for the adventure. The players settle after selling gems and jewellery, so a share that came home as gems isn't counted as unpaid. `EnterDungeon` is refused while a retainer who came back from an adventure is unsettled.
- **Gear.** `PurchaseEquipment` and `GiveItems` already equip a retainer. Lodging has no price in the SRD and isn't charged. A retainer uses up rations as every member does.
- A companion is paid nothing and has no treasure share. A companion who wants pay becomes a retainer: see "Changing kind".

## Experience

Both award functions keep dividing evenly over the living members, and a retainer or a companion then receives their `xp_share_pct` of the share before the class's experience modifier applies. The rest is lost. Every other award they receive, such as `AwardXP`, is reduced the same way. `AdventureXpAwardEvent.share` keeps its meaning, and `XpAwardedEvent` gains the percentage applied.

## Loyalty

Loyalty is a retainer rule. It limits a player's control, so a companion has no loyalty score: the referee decides what a companion does, and an author takes one away with `LeaveParty`.

A kernel function `check_loyalty` rolls the check on a new `loyalty` stream and returns a referee-visible `LoyaltyCheckedEvent`.

- **After an adventure.** `SettleRetainers` rolls it. A retainer still owed pay loses 1 loyalty first. A retainer paid a bonus at least equal to their share for the adventure gains 1 first, to at most 12. A failure means the retainer quits: they leave in town with their own gear, and the coins, valuables, and magic items they carried pass to the employer.
- **In peril.** The session rolls it, once for each retainer in a battle for each cause, when the retainer's employer is killed or turned to stone, and when half of the members who began the battle have fallen. An employer's death outside a battle rolls it too.
- **By ruling.** `CheckLoyalty(member_id, modifier)` is a referee command and a consequence, so a referee or a trigger can call for a check anywhere.
- **A failure in peril takes the retainer out of the player's control.** The record's controller is cleared and `deserting` is set. While `deserting` is set, the session accepts only a retreat for that retainer in either battle mode, whoever sends the order, as it does for a frightened member. When the encounter ends, or at once outside a battle, the retainer leaves with everything they carry, except an item the adventure depends on, which passes to the first member still standing. Treasure a deserter takes doesn't count toward the experience award. The SRD says the retainer "will likely flee", so a referee who rules otherwise clears `deserting` with `SetRetainer` and can return control with `GrantControl`.

## Changing kind

- **`PromoteRetainer`** (play) makes the retainer of a dead employer a player character: the record is deleted, and the character takes full shares from then on. This is how a player takes over a retainer after their character dies.
- **`MakePlayerCharacter(member_id)`** (referee) does the same for any retainer or companion, so a referee can give a player whose character died a companion to play.
- **`SetRetainer(member_id, ...)`** (referee) makes any member a retainer or changes any field of the record. It is how a companion enters a character's service.
- **`DismissRetainer`** (play, town) pays what is owed and removes the retainer. A dismissal that leaves pay unpaid costs the employer reputation.
- Removing an employer with `RemoveMember` removes their retainers too, so a promotion comes first when the player wants to keep one. Removing a companion's controller returns the companion to the referee.
- A dead retainer or companion stays a member, as any dead member does. A dead retainer takes no share and earns no wage.

## Companions in an adventure

Issue #799 asks for this. The adventure document gains `characters`, a list of people who can join: an id, a name, a class and level, and optionally ability scores, hit points, alignment, gear by item id, an experience share, and a class for the players to see. A character with no stated scores is generated when they join.

- **`JoinParty(character_ref)`** is a consequence and a referee command. The character joins as a companion. `validate_adventure` refuses a reference to a character the document doesn't define.
- **`LeaveParty(character_ref)`** removes them, so a guide can leave at a boundary or after a time through the existing trigger patterns.
- New trigger patterns match a member who joined, left, or died, so an escort quest can fail when the person escorted dies.
- An author writes a prisoner who stands in a room as a monster and then joins as two consequences: the encounter ends, and the character joins.
- The adventure's information for players, shown before play, doesn't list `characters`.

## Normal humans

The SRD lets a retainer be a normal human "of level 0", who "must choose an adventuring character class" on gaining experience. `Character.level` is at least 1 today. The last rules PR adds a `normal_human` class compiled from the SRD's Normal Human page and the NH row of its saving throw table, allows level 0 for that class only, stores the experience a normal human earns, and adds a play command that picks the class. It is separable from the rest of the phase.

## Views, events, and streams

- `MemberView` gains `retainer` (the employer, the terms, and what is owed, with no loyalty) and `controller_id`. The referee view shows both records whole through `Party`.
- `MemberAddedEvent` gains the member's kind and controller, so a client that seats players can seat the newcomer.
- New events report applicants found, an offer's answer, a hire, pay taken, shares coming due, a change of control, a member leaving (with the reason), and a change of kind. The hiring roll and every loyalty event have referee visibility.
- Two new streams, `hiring` and `loyalty`.
- The Retainer Hiring Reactions table is compiled from `srd/Retainers.md` into `src/osrlib/data/` under the OGL.

## Ruleset options

| Field | Default | Effect |
| --- | --- | --- |
| `companion_control` | `referee` | Who gets a companion when they join. A game with no referee sets `player`. |
| `retainer_xp_pct` | 50 | The share of experience a hired retainer keeps. A table that gives retainers full experience sets 100. |
| `retainer_peril_checks` | `True` | Whether the session rolls the peril checks itself. A table whose referee calls every check sets `False`. |
| `retainer_adventure_checks` | `True` | Whether `SettleRetainers` rolls the check after an adventure. At an average Charisma that check fails 15 times in 36, and some tables don't use it. |

## What clients need

These items are outside this repository. They are listed so that the phase's commands and views suit the clients.

- bxapi lists the play commands by hand, so each new play command needs an entry there, and its docstring must not start with "Referee:".
- bxapi enforces its limit on party size only for `AddMember`. A hire or a companion adds a member by another command and isn't checked until bxapi changes.
- bxapi can refuse a player key's order to a member the referee runs, using the controller in the view and the function that names a command's members. bxapi has no record of which player plays which character, so refusing an order to another player's member is the work of a client that seats players, such as bxvtt.
- A client reads everything it shows from the player view and from previews, so the applicants, the limit, and the reasons an offer would be refused are all view data.

## Left out

| Item | Why |
| --- | --- |
| Mercenaries and specialists | The SRD keeps both out of adventures, and they serve wilderness, stronghold, and downtime play that the spec leaves out. |
| An AI that plays retainers or companions | Out of scope by the maintainer's ruling. The controller on each record leaves room for it. |
| The referee taking control of a player character | A charmed character would use it. It needs rules of its own for what the player still sees and does. |
| A companion with a treasure share or a wage | A companion who is paid is a retainer, and `SetRetainer` makes one. |
| An adventure that adds a retainer directly | The adventure can't know which character would be the employer. A referee uses `SetRetainer`. |
| Members who never fight, and limits on where a member will go | Bearers and guides in published modules have them. An author can approximate a limit with `LeaveParty` on a trigger. |
| A companion who becomes a monster | Turning on the party needs a member to change sides. An author can pair `LeaveParty` with `SpawnNpcParty`. |
| Recruiting a monster or an NPC adventurer in an encounter | A monster instance can't become a character. A companion from `characters` covers the scripted cases. |
| A fee paid for each adventure instead of each day | The SRD allows either, and one way of paying is enough for the first version. |
| Followers a character attracts at name level | They come with strongholds. |
| Charmed and summoned creatures on the party's side | They are a separate feature with no rule in common with hiring. |

## Pull requests

Each PR is cut from `origin/main`, with its tests, its `docs/adaptations.md` entries, and its changelog bullet.

| Branch | Contents | Order |
| --- | --- | --- |
| `phase-21-kernel` | The compiled hiring table, the hiring roll and loyalty check kernel functions, the single-adventurer generator, and the two streams. | First |
| `phase-21-records` | Both records on `Party`, control and its two referee commands, the function that names a command's members, `SetRetainer`, `MakePlayerCharacter`, the experience share, the view changes, and an old-save fixture. | First |
| `phase-21-hiring` | Applicants, `SeekRetainers`, `OfferRetainer`, `TownSpec.retainers`, reputation, ill will, and the view's hiring data. | After the kernel and the records |
| `phase-21-pay` | Wages, shares, `SettleRetainers`, the check after an adventure, `DismissRetainer`, and `PromoteRetainer`. | After hiring |
| `phase-21-peril` | The peril checks and desertion in the abstract battle, the tactical battle, and exploration, and `CheckLoyalty`. | After the records |
| `phase-21-companions` | `Adventure.characters`, `JoinParty`, `LeaveParty`, `companion_control`, `TakeControl`, the reduced view of a companion the referee runs, and the member patterns. | After the records |
| `phase-21-normal-humans` | The `normal_human` class, level 0, and the class choice. | After hiring |
| `phase-21-docs` | A guide page, the register sweep, and edits to every page and docstring that says osrlib has no retainer rules. | Last |

## Verification

- Every existing golden file and save fixture stays unchanged through every PR.
- A new golden file runs a hire, an adventure with a peril check, a companion who joins and leaves, a return, and a settlement. It replays from its command log and survives a save and load at every command boundary.
- Table fidelity tests assert the hiring table and the Charisma columns against `srd/`.
- The fuzzed command sequences include the new commands and never raise, and every refused command costs no draw, no time, and no state.
- No player view and no player copy of an event carries a loyalty score, a loyalty or hiring roll, or a hidden field of a companion the referee runs.

## Decided

The maintainer ruled on these on 2026-12-20.

- An NPC who joins through the story is a companion, a kind of member separate from a retainer.
- A player controls their retainers. The referee controls a companion and can give control to a player and take it back.
- `Ruleset.companion_control` says who gets a companion when they join, with `referee` as the default. An AI that plays members is out of scope.
- The players see a reduced view of a companion the referee runs, so the sheet gives away nothing.

## Choices without a separate ruling

The maintainer approved the plan as a whole and didn't rule on these choices one by one. Each PR builds the choice as stated here, and the maintainer can change it when reviewing that PR.

1. **Scope.** Retainers and companions only, with mercenaries and specialists left out.
2. **Money.** Pay leaves the party, everything a retainer carries is the party's property, and `SettleRetainers` is required before the next `EnterDungeon`. The alternative gives each retainer a purse of their own and needs a rule for telling their coin from the treasure they haul.
3. **Peril triggers.** The employer falls, or half the party has fallen, plus `CheckLoyalty` for rulings and triggers.
4. **osrlib's numbers.** 1d4-1 applicants for a day's search, 1 gp a day for each level, the offer scoring under "Hiring", the loyalty changes under "Loyalty", and a companion's default half share of experience.
5. **The class the players see.** A companion's class is shown unless the author writes another. The alternative hides the class of every companion the referee runs.
6. **Normal humans.** They are built in this phase as its last rules PR. The alternative defers them to an issue of their own.
7. **The `Ruleset` fields.** The four fields under "Ruleset options". A ruling elsewhere in this plan might deserve a field too.
8. **`TakeControl`.** It is a play command, and the session doesn't ask the current controller's player to agree. A client that wants an offer and an acceptance confirms with that player before it sends the command.
9. **Release.** One minor release when the phase is complete. The alternative adds an earlier release after the pay PR.

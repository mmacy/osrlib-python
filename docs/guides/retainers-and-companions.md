# Retainers and companions

A party can include people who aren't player characters. A **retainer** is someone a player character hires in town, pays, and can lose when the danger or the pay is worse than they agreed to. A **companion** is someone the adventure puts in the party for the story, such as a guide, a freed prisoner, or a person the party escorts. A B/X retainer covers what other editions call a henchman. osrlib doesn't use the words "hireling" or "henchman". The SRD's Hirelings page counts retainers among its hirelings, and its other two kinds, mercenaries and specialists, don't go on adventures, so osrlib leaves them out.

Every rule for retainers works in a game with no referee, through play commands and rules the session applies itself. A game with a referee, such as a virtual tabletop, gets the same rules, and the referee can overrule each one with a referee command. The [adaptations register](../adaptations.md#a-retainer-and-a-companion-are-party-members-with-a-record) lists every ruling osrlib makes where the SRD leaves the matter to the referee.

## The three kinds of member

Every member of [`Party.members`][osrlib.crawl.party.Party.members] is an ordinary [`Character`][osrlib.core.character.Character], so marching order, light, encumbrance, battle declarations, and saves treat all three kinds alike. Only the rules that treat a retainer or a companion differently read their records, [`Party.retainers`][osrlib.crawl.party.Party.retainers] and [`Party.companions`][osrlib.crawl.party.Party.companions]. A member with neither record is a player character.

| Kind | How they join | Who gives their orders | Employer, pay, and the Charisma limit | Loyalty |
| --- | --- | --- | --- | --- |
| Player character | Character creation, [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit] in town, or a referee's [`AddMember`][osrlib.crawl.commands.AddMember] | Their player | No | No |
| Retainer | A player character hires them with [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] | The employer's player | Yes | Yes |
| Companion | The adventure or the referee adds them with [`JoinParty`][osrlib.crawl.commands.JoinParty] | The referee, who can give them to a player | No | No |

A player character can also join late, such as a replacement for one who died. The players enrol one in town, as [When characters die](#when-characters-die) shows, and a referee adds any character with `AddMember`.

Each member has a **controller**, the player character whose player gives the member's orders, or nobody, which means the referee gives them. osrlib has no model of players, so control goes to a character, and a client that seats players seats the member with that character's player. A player character controls themselves, a retainer's controller is their employer, and a companion's controller is the referee or any player character. Read the kind and the controller from [`MemberView.kind`][osrlib.crawl.views.MemberView.kind] and [`MemberView.controller_id`][osrlib.crawl.views.MemberView.controller_id], or on the server from [`Party.kind_of`][osrlib.crawl.party.Party.kind_of] and [`Party.controller_of`][osrlib.crawl.party.Party.controller_of].

A few terms recur below:

- A **retainer in service** is one who is neither dead, turned to stone, nor deserting. Only a retainer in service earns a wage, takes a share of treasure, and is paid at the settlement.
- A **deserting** retainer failed a loyalty check in great danger. The referee controls them, and they leave the party once no encounter is open. In [a game with no referee](#play-with-no-referee), their employer's player keeps giving their orders until then. While no player character stands, they stay, as [When characters die](#when-characters-die) describes.
- A **companion the referee controls** is one whose controller is nobody. The players see only a reduced form of them, as [What the players see of a companion](#what-the-players-see-of-a-companion) describes.

## Hire retainers in town

Search for applicants in town, then make an offer to one of them.

If your game edits [`GameSession.hiring`][osrlib.crawl.session.GameSession.hiring] directly, switch to the hiring commands. Each read returns a new, frozen [`HiringState`][osrlib.crawl.hiring.HiringState]. You can't replace it, assign to its fields, or edit its lists or dictionary. A referee can change a member's reputation with [`SetReputation`][osrlib.crawl.commands.SetReputation] or set or clear the town's ill will with [`SetHiringIllWill`][osrlib.crawl.commands.SetHiringIllWill]. Read `session.hiring` again after each change.

[`SeekRetainers`][osrlib.crawl.commands.SeekRetainers] spends a day, costs the town's search fee, and fills the list of applicants. By default a search rolls 1d4-1 applicants, so it can find nobody. Each is a classed character with a class and level from the SRD's NPC Adventurer Class and Level table, at most the level of the party's highest-level living player character, and each asks 1 gp a day for each level and a half share of treasure. The applicants nobody hired leave at the next search.

An adventure sets up its town's hiring in [`TownSpec.retainers`][osrlib.crawl.adventure.TownSpec.retainers], a [`TownRetainers`][osrlib.crawl.adventure.TownRetainers] with these fields:

- **`applicants_dice`:** The dice for the number of applicants a search rolls, `"1d4-1"` by default.
- **`search_fee_gp`:** What a search costs, nothing by default. The party pays it from its members' purses in marching order, as it pays a temple fee, and a companion the referee controls pays nothing.
- **`candidates`:** Named people for hire, each a [`RetainerCandidate`][osrlib.crawl.adventure.RetainerCandidate] with its own class, level, gear, and asking terms. A candidate answers the party's first search and stays until the party hires them or they leave with ill will.

[`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] has a player character offer an applicant a daily wage, in copper pieces, and a share of treasure, as a percentage of a player character's share. The session rolls the applicant's answer on the SRD's Retainer Hiring Reactions table, with these modifiers:

- The character's Charisma modifier to NPC reactions.
- The offer: each term scores -1 below what the applicant asks, 0 at it, and +1 at twice the wage or at a full share, and the two scores add up.
- The character's reputation as an employer, 0, -1, or -2.
- -1 once any applicant in the town has answered with ill will.

The answer is one of three. An applicant who **accepts** joins at the back of the marching order as the character's retainer, with the gear they came with. One who **refuses** accepts no further offer from that character, though another character can try. One who answers with **ill will** leaves for good, and every later offer in the town is at -1.

The session refuses an offer, at no cost, from a member who isn't a player character, can't act, or already has as many living retainers as their Charisma allows, and an offer to an applicant of a higher level than the character. It never refuses an offer for its terms.

To build the hiring screen, read these fields of the player view:

- [`PlayerView.town_applicants`][osrlib.crawl.views.PlayerView.town_applicants]: each applicant's id, name, class, level, and asking terms, as [`ApplicantView`][osrlib.crawl.views.ApplicantView] entries.
- [`PlayerView.town_seek_retainers_rejections`][osrlib.crawl.views.PlayerView.town_seek_retainers_rejections] and [`PlayerView.town_retainer_search_fee_gp`][osrlib.crawl.views.PlayerView.town_retainer_search_fee_gp]: whether the session would accept a search now, and what it costs.
- [`PlayerView.town_offer_rejections`][osrlib.crawl.views.PlayerView.town_offer_rejections]: for each member and each applicant, the rejection an offer would get, or an empty tuple when the session accepts it.
- [`MemberView.retainer_limit`][osrlib.crawl.views.MemberView.retainer_limit], [`MemberView.reputation`][osrlib.crawl.views.MemberView.reputation], and [`PlayerView.town_hiring_ill_will`][osrlib.crawl.views.PlayerView.town_hiring_ill_will]: the numbers behind the offer's chances that the players know.

The hiring roll, its modifiers, and the new retainer's loyalty score have referee visibility. A referee's client reads the hiring state, the applicants with what the session rolled for them, each character's reputation, and the town's ill will, from [`RefereeView.hiring`][osrlib.crawl.views.RefereeView.hiring], and each retainer's whole record, loyalty included, from [`Party.retainers`][osrlib.crawl.party.Party.retainers] in the referee view's `party`. The players see the answer as an [`OfferAnsweredEvent`][osrlib.crawl.events.OfferAnsweredEvent] whose code is `town.hiring.offer_accepted`, `town.hiring.offer_refused`, or `town.hiring.offer_ill_will`, and after an acceptance a [`MemberAddedEvent`][osrlib.crawl.events.MemberAddedEvent] with the kind `retainer` and a [`RetainerHiredEvent`][osrlib.crawl.events.RetainerHiredEvent] with the terms:

```{.python .no-run}
applicant = view.town_applicants[0]
offer = OfferRetainer(
    character_id="character-0001",
    applicant_id=applicant.id,
    wage_cp_per_day=applicant.wage_cp_per_day,
    treasure_share_pct=applicant.treasure_share_pct,
)
result = session.execute(offer)
print([copy.code for copy in map(player_copy, result.events) if copy is not None])
# ['town.hiring.offer_accepted', 'session.member.added', 'town.hiring.hired']
```

A character's reputation falls by 1, to -2 at worst, each time one of their retainers leaves with pay still owed. A referee sets it with [`SetReputation`][osrlib.crawl.commands.SetReputation], and sets or clears the town's ill will with [`SetHiringIllWill`][osrlib.crawl.commands.SetHiringIllWill]. To make a retainer of any member without a roll, such as a companion who wants pay, a referee sends [`SetRetainer`][osrlib.crawl.commands.SetRetainer] with the employer, and the employer's Charisma limit doesn't apply to it.

## Pay retainers

osrlib doesn't model a retainer's own money. Everything a retainer carries is the party's, and a wage or a share leaves the party when the party pays it. Read what a retainer is owed from [`MemberView.retainer`][osrlib.crawl.views.MemberView.retainer], a [`RetainerView`][osrlib.crawl.views.RetainerView] with the terms and the pay and never the loyalty score.

- **Wages:** At each day boundary, in town, on the road, or in a dungeon, the session pays each retainer in service their daily wage from the employer's purse, then from the other members' purses in marching order. The party never pays from the purse of a companion the referee controls, because the players don't see it, and the same holds for the settlement, a dismissal, and the search fee. A [`WagePaidEvent`][osrlib.crawl.events.WagePaidEvent] reports the payment, with the code `session.retainer.wage_owed` when the purses couldn't pay it all, and the rest goes into [`RetainerView.owed_cp`][osrlib.crawl.views.RetainerView.owed_cp]. Wages don't reduce the experience the party earns for treasure.
- **Shares.** When [the trip ends](sessions-commands-events.md#settle-a-trip), the engine calculates shares only for members who took part. Each living player character counts for 100 shares and each retainer in service for their `treasure_share_pct`. The engine adds the retainer's share to the amount owed after any XP award. Read [`RetainerView.adventure_share_cp`][osrlib.crawl.views.RetainerView.adventure_share_cp] for the amount and [`TreasureShareDueEvent`][osrlib.crawl.events.TreasureShareDueEvent] for a positive share.
- **Payment.** Each retainer in service who went on the trip becomes unsettled even if the party found nothing. Before setting out again, send [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] in town or on the road. Otherwise `SetOut`, `Travel`, `EnterTown`, and [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] can return `town.retainers.unsettled`. If the party needs coin, it can sell gems and jewellery in town first with [`SellTreasure`][osrlib.crawl.commands.SellTreasure]. `SettleRetainers` pays what each retainer is owed, then each [`RetainerBonus`][osrlib.crawl.commands.RetainerBonus] you pass, and then rolls each unsettled retainer's loyalty check, as [Loyalty](#loyalty) describes.
- **Dismissal:** [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer], in town, pays what the retainer is owed and lets them go. A retainer who leaves still owed pay costs the employer 1 reputation.
- **Promotion:** When a player's character dies, [`PromoteRetainer`][osrlib.crawl.commands.PromoteRetainer] makes one of that character's retainers a player character, so the player can take them over. When every player character is dead or turned to stone, it accepts any retainer or companion who stands. A referee does the same for any retainer or companion with [`MakePlayerCharacter`][osrlib.crawl.commands.MakePlayerCharacter].

To build the settlement screen, read [`PlayerView.town_settle_rejections`][osrlib.crawl.views.PlayerView.town_settle_rejections], [`PlayerView.town_enter_dungeon_rejections`][osrlib.crawl.views.PlayerView.town_enter_dungeon_rejections], which has `town.retainers.unsettled` until the settlement, and [`PlayerView.town_settle_funds_cp`][osrlib.crawl.views.PlayerView.town_settle_funds_cp], and offer bonuses up to the funds minus the total owed. [`RetainerView.loyalty_bonus_cp`][osrlib.crawl.views.RetainerView.loyalty_bonus_cp] is the smallest bonus that makes a retainer more loyal, and `None` for one whose loyalty no bonus changes. [`PlayerView.town_dismiss_rejections`][osrlib.crawl.views.PlayerView.town_dismiss_rejections] and [`PlayerView.promote_rejections`][osrlib.crawl.views.PlayerView.promote_rejections] answer for the other two commands, member by member. [Views and visibility](views-and-visibility.md#read-character-sheets-and-masked-magic-items) describes each field.

A retainer hired during a stop in town gets no share of the open trip's treasure or XP unless they go back into the dungeon with the party. A member who joins in the dungeon counts immediately. A member raised before the trip ends counts as a survivor.

The return award divides evenly among living party members who took part. A retainer keeps a percentage of one share (`xp_share_pct`, 50 by default) before the adjustment for class. The rest is lost. A companion keeps the percentage the adventure gives them, 50 unless it says otherwise. Each [`XpAwardedEvent`][osrlib.crawl.events.XpAwardedEvent] states the percentage in `xp_share_pct`. The serialized event leaves the key out at 100, so a client that reads the JSON treats a missing key as 100.

## Loyalty

Each retainer has a loyalty score from 2 to 12, set from the employer's Charisma when they're hired. A loyalty check rolls 2d6 on the `"loyalty"` stream and passes at or under the score. The players never see the score or a check: [`LoyaltyCheckedEvent`][osrlib.core.events.LoyaltyCheckedEvent] and [`LoyaltyChangedEvent`][osrlib.crawl.events.LoyaltyChangedEvent] have referee visibility, and the players learn how a check went from what the retainer does. A retainer never makes a morale check. A companion has no loyalty score, because the referee decides what a companion does.

The session rolls the checks the SRD calls for in great danger itself, at the end of the command that brings the danger about:

- **The employer falls:** The retainer's employer is killed or turned to stone, in a battle or out of one.
- **Half the party falls:** In a battle, half or more of the members who began it are dead, paralysed, turned to stone, or asleep. Every retainer checks.

A retainer who fails deserts. The session sets their record's `deserting`, gives their orders to the referee, and reports a [`RetainerSetEvent`][osrlib.crawl.events.RetainerSetEvent] and a [`ControlChangedEvent`][osrlib.crawl.events.ControlChangedEvent] with the code `session.retainer.deserting`. In a game with no referee, the orders stay with the employer's player, so only the `RetainerSetEvent` reports it. Both events state why in `cause`, so read the `RetainerSetEvent` to tell the players of every desertion. Show it from [`RetainerView.deserting`][osrlib.crawl.views.RetainerView.deserting]. While a player character stands, the only order the session accepts for a deserter in a battle is a retreat, or a hold when they can't move, whoever sends it. The deserter leaves the party with everything they carry at the end of the first command after which no encounter is open, they can move, and a player character stands, with a [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] whose `reason` is `deserted`. The treasure a deserter found and took earns the party no experience, and the coin they brought from town changes no award, because any member who leaves takes off the treasure snapshot only what they brought on the adventure, as [What a departing member takes earns no experience](../adaptations.md#what-a-departing-member-takes-earns-no-experience) describes. A deserter who is asleep, paralysed, turned to stone, or caught in a *web* waits until they can move, and one in a party with no player character standing stays and takes orders as before, as [When characters die](#when-characters-die) describes. An item the adventure depends on stays with the party. A referee who rules that the retainer stays clears `deserting` with [`SetRetainer`][osrlib.crawl.commands.SetRetainer] before the encounter ends and gives the orders back with [`GrantControl`][osrlib.crawl.commands.GrantControl].

For any other danger, a referee sends [`CheckLoyalty`][osrlib.crawl.commands.CheckLoyalty] with a modifier of their choosing, and an adventure sends it from a trigger with `member_id="@retainers"`, which checks every retainer who is alive and isn't deserting. A retainer who fails deserts in the same way. [Consequences, selectors, and visibility](gates-triggers-quests.md#consequences-selectors-and-visibility) describes the selector.

After an adventure, [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] rolls each unsettled retainer's check. A retainer still owed pay loses 1 loyalty first, and one paid a bonus of at least [`RetainerView.loyalty_bonus_cp`][osrlib.crawl.views.RetainerView.loyalty_bonus_cp] gains 1. That amount is the larger of their share for the adventure and one day's wage. A retainer who fails quits: they leave in town with their mundane gear, their coins, gems, jewellery, and magic items pass to the employer, and the players see a `MemberRemovedEvent` whose `reason` is `quit`.

## The complete program for a retainer

Hild, a 2nd-level fighter, hires a retainer, takes them into a dungeon where the referee calls for a loyalty check, comes home with 300 gp, and settles with them. A [`GrantCoins`][osrlib.crawl.commands.GrantCoins] stands in for the treasure the party finds:

```python
from osrlib.core.abilities import AbilityScore
from osrlib.core.alignment import Alignment
from osrlib.core.character import Character
from osrlib.core.events import Visibility
from osrlib.core.items import CoinPurse, Inventory
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    CheckLoyalty,
    EnterDungeon,
    GrantCoins,
    OfferRetainer,
    RetainerBonus,
    SeekRetainers,
    SettleRetainers,
    TravelToTown,
)
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec, WanderingSpec
from osrlib.crawl.events import player_copy
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession

hild = Character(
    name="Hild",
    class_id="fighter",
    race="human",
    level=2,
    xp=2000,
    scores={ability: 13 for ability in AbilityScore},
    alignment=Alignment.LAWFUL,
    max_hp=12,
    current_hp=12,
    inventory=Inventory(purse=CoinPurse(gp=50)),
)
level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), wandering=WanderingSpec(chance_in_six=0))
crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
town = TownSpec(name="Startingdale", travel_turns={"crypt": 1})
adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,))
session = GameSession.new(Party(members=[hild]), adventure, seed=1)

# A day's search fills the list of applicants, and Hild could make an offer to each of them.
session.execute(SeekRetainers())
view = session.view(Visibility.PLAYER)
print([(found.name, found.class_id, found.level, found.wage_cp_per_day) for found in view.town_applicants])
# [('Jessamy', 'fighter', 1, 100), ('Oswin', 'dwarf', 2, 200), ('Quill', 'cleric', 1, 100)]
print(view.town_offer_rejections["character-0001"])
# {'applicant-0001': (), 'applicant-0002': (), 'applicant-0003': ()}
print(view.party[0].retainer_limit, view.party[0].reputation)
# 5 0

# Hild offers the first applicant the terms they ask. Only the referee sees the roll.
applicant = view.town_applicants[0]
offer = OfferRetainer(
    character_id="character-0001",
    applicant_id=applicant.id,
    wage_cp_per_day=applicant.wage_cp_per_day,
    treasure_share_pct=applicant.treasure_share_pct,
)
result = session.execute(offer)
print([copy.code for copy in map(player_copy, result.events) if copy is not None])
# ['town.hiring.offer_accepted', 'session.member.added', 'town.hiring.hired']
retainer = session.view(Visibility.PLAYER).party[1]
print(retainer.name, retainer.kind.value, retainer.controller_id, retainer.retainer.wage_cp_per_day)
# Jessamy retainer character-0001 100

# In the dungeon the referee calls for a loyalty check. A pass shows the players nothing.
session.execute(EnterDungeon(dungeon_id="crypt"))
check = session.execute(CheckLoyalty(member_id=retainer.id))
print([event.visibility.value for event in check.events], check.events[0].passed)
# ['referee'] True

# The party comes home with 300 gp. Jessamy's half share is 50 of the 150 shares: 100 gp, in copper pieces.
session.execute(GrantCoins(character_id="character-0001", coins={"gp": 300}))
session.execute(TravelToTown())
view = session.view(Visibility.PLAYER)
owed = view.party[1].retainer
print(owed.owed_cp, owed.loyalty_bonus_cp, owed.unsettled)
# 10000 10000 True
print([rejection.code for rejection in view.town_enter_dungeon_rejections])
# ['town.retainers.unsettled']

# The settlement pays the share and the smallest bonus that raises loyalty, then rolls the check after the adventure.
bonus = RetainerBonus(member_id=retainer.id, bonus_cp=owed.loyalty_bonus_cp)
result = session.execute(SettleRetainers(bonuses=(bonus,)))
print([event.code for event in result.events])
# ['town.retainers.paid', 'session.retainer.loyalty_changed', 'retainer.loyalty.passed', 'town.retainers.settled']
print([event.visibility.value for event in result.events])
# ['player', 'referee', 'referee', 'player']
print(session.view(Visibility.PLAYER).town_enter_dungeon_rejections)
# ()
```

## Companions in an adventure

An adventure lists the people who can join the party in [`Adventure.characters`][osrlib.crawl.adventure.Adventure.characters], each a [`CharacterSpec`][osrlib.crawl.adventure.CharacterSpec] with an `id`, a `name`, a `class_id`, and a `level`, and optionally ability scores, hit points, alignment, gear, an experience share, and a class for the players to see (`appears_as`). The session rolls whatever the author leaves out when the character joins.

- [`JoinParty`][osrlib.crawl.commands.JoinParty] adds the character at the back of the marching order as a companion, and [`LeaveParty`][osrlib.crawl.commands.LeaveParty] takes them out. Both name the character by the spec's `id` in `character_ref`, so an author writes them as a trigger's consequences or a quest's rewards, and a referee sends them directly. A character joins once in a game, and [`GameSession.joined_characters`][osrlib.crawl.session.GameSession.joined_characters] maps each spec's `id` to the member id the character joined as.
- Both commands run in town, on the road, and while exploring. One that a trigger or a quest sends during an encounter or a battle waits in a [`HoldUntilEncounterEnds`][osrlib.crawl.commands.HoldUntilEncounterEnds] and runs when no encounter remains open. The referee sees the held commands in [`RefereeView.held_commands`][osrlib.crawl.views.RefereeView.held_commands], and the players learn nothing until a held command runs.
- A companion who leaves keeps their own gear and hands over the coins, gems, jewellery, and magic items they carry, and any item the adventure depends on. The `MemberRemovedEvent` has the `reason` `left`.
- Three trigger patterns match what happens to a member: [`MemberJoinedPattern`][osrlib.crawl.triggers.MemberJoinedPattern], [`MemberLeftPattern`][osrlib.crawl.triggers.MemberLeftPattern], and [`MemberDiedPattern`][osrlib.crawl.triggers.MemberDiedPattern]. Each can name a character from `characters`, so an escort quest can fail when the person escorted dies.
- A companion takes no pay and no share of treasure, and counts against nobody's limit of retainers. A companion who wants pay becomes a retainer when a referee sends `SetRetainer`.

[People who join the party](gates-triggers-quests.md#people-who-join-the-party) shows an adventure in which a guide joins and leaves through triggers.

### Who controls a companion

[`Ruleset.companion_control`][osrlib.core.ruleset.Ruleset.companion_control] sets a companion's controller when they join. The default, `"referee"`, gives them to the referee. With `"player"`, each companion goes to the first living player character in marching order. The session doesn't play a companion itself, so a game with no referee sets [`Ruleset.referee`][osrlib.core.ruleset.Ruleset.referee] to `"absent"`, which sets `companion_control` to `"player"` too, as [Play with no referee](#play-with-no-referee) describes.

When the player character who controls a companion leaves the party or becomes a retainer, the companion passes on by the same field: to the first living player character in marching order with `"player"`, and to the referee with `"referee"` or when the party has no player character left.

A command resolves at once, so the session can't wait for the players to answer "who runs this companion?". A companion always joins with a controller, and the `MemberAddedEvent` that reports the join states it. Change it afterwards with these commands:

- [`GrantControl`][osrlib.crawl.commands.GrantControl] and [`RevokeControl`][osrlib.crawl.commands.RevokeControl] are referee commands that give a retainer's or a companion's orders to a player character and take them back. A retainer can go only to their employer.
- [`TakeControl`][osrlib.crawl.commands.TakeControl] is a play command that gives a companion a player already controls to another player's character, so the players can settle among themselves who runs one. A client with several players asks them and sends `TakeControl` for the one who volunteers. At a table with a referee, the client passes the volunteer to the referee, who sends `GrantControl`. The session refuses `TakeControl` for a companion the referee controls and for a retainer.

Each change reports a [`ControlChangedEvent`][osrlib.crawl.events.ControlChangedEvent] the players see.

### What the players see of a companion

The players see the whole sheet of every player character, every retainer, and every companion a player controls, in [`PlayerView.party`][osrlib.crawl.views.PlayerView.party]. A companion the referee controls isn't there. [`PlayerView.companions`][osrlib.crawl.views.PlayerView.companions] lists them as a [`CompanionView`][osrlib.crawl.views.CompanionView] with what the party can observe: the name, the class or the class the author wrote in `appears_as`, the weapons in hand, the armour and shield worn, the conditions, and whether they're dead. Nothing the players get states their ability scores, alignment, level, experience, spells, pack contents, or hit points, so the players learn nothing from the numbers about a companion who means to turn on the party.

To draw the party in marching order, read [`PlayerView.marching_order`][osrlib.crawl.views.PlayerView.marching_order] and look each id up in `party` and then in `companions`. A change of control changes the form in the next view. The battle previews take a `visibility` argument and offer the players no orders for a companion the referee controls, and a referee's client passes `Visibility.REFEREE` to plan that companion's turn. [Views and visibility](views-and-visibility.md#companions-the-referee-controls) has the details.

## Normal humans

The SRD's Retainers page says retainers "can be of any class (including normal humans—effectively of level 0)", such as a porter or a torchbearer. osrlib's `"normal_human"` class is the one built-in class whose level is 0. An adventure offers a normal human for hire as a [`RetainerCandidate`][osrlib.crawl.adventure.RetainerCandidate] with that class at level 0, who asks 5 sp a day, and writes a normal human companion as a `CharacterSpec` with the same class and level. A search never rolls a normal human.

The page also says "When a normal human (i.e. a retainer of level 0 with no character class) gains XP, they must choose an adventuring character class." A normal human keeps the experience they're awarded, and from their first point the session accepts [`ChooseClass`][osrlib.crawl.commands.ChooseClass], a play command in town, on the road, or while exploring, which makes them a 1st-level cleric, fighter, magic-user, or thief. A magic-user starts with a spell book of one first-level spell, so send its id in `spell_ids` for the magic-user class, and send none for the others. They keep their kind, so a retainer stays a retainer on the same terms. The session never makes the choice for the player and blocks nothing while it waits, so read [`PlayerView.class_choice_rejections`][osrlib.crawl.views.PlayerView.class_choice_rejections] to offer it, with the reason the session would refuse each class. The map doesn't check `spell_ids`: it lists the magic-user class as open, and the session refuses a `ChooseClass` for it with `magic.book.capacity_mismatch` when `spell_ids` doesn't name one spell, so ask the player for the spell before you send it. A companion the referee controls has no entry there, and the referee sends their `ChooseClass`.

Here Hild hires Odo, a porter the town names, and Odo becomes a magic-user once Odo has experience:

```python
from osrlib.core.abilities import AbilityScore
from osrlib.core.alignment import Alignment
from osrlib.core.character import Character
from osrlib.core.events import Visibility
from osrlib.core.items import CoinPurse, Inventory
from osrlib.crawl.adventure import Adventure, RetainerCandidate, TownRetainers, TownSpec
from osrlib.crawl.commands import AwardXP, ChooseClass, OfferRetainer, SeekRetainers
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession

hild = Character(
    name="Hild",
    class_id="fighter",
    race="human",
    level=2,
    xp=2000,
    scores={ability: 13 for ability in AbilityScore},
    alignment=Alignment.LAWFUL,
    max_hp=12,
    current_hp=12,
    inventory=Inventory(purse=CoinPurse(gp=50)),
)
odo = RetainerCandidate(id="odo", name="Odo", class_id="normal_human", level=0)
town = TownSpec(name="Startingdale", retainers=TownRetainers(candidates=(odo,)))
crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(LevelSpec(number=1, width=1, height=1, entrance=(0, 0)),))
session = GameSession.new(Party(members=[hild]), Adventure(name="A First Delve", town=town, dungeons=(crypt,)), seed=3)

# The search finds Odo, who asks 5 sp a day. Hild offers twice that.
session.execute(SeekRetainers())
applicant = next(found for found in session.view(Visibility.PLAYER).town_applicants if found.name == "Odo")
print(applicant.class_id, applicant.level, applicant.wage_cp_per_day)
# normal_human 0 50
offer = OfferRetainer(
    character_id="character-0001", applicant_id=applicant.id, wage_cp_per_day=100, treasure_share_pct=50
)
session.execute(offer)
odo_id = session.party.retainers[0].member_id

# With experience, the choice opens for the four human classes. Odo keeps half of the award, as a retainer.
session.execute(AwardXP(character_id=odo_id, amount=200))
choices = session.view(Visibility.PLAYER).class_choice_rejections[odo_id]
print([class_id for class_id, rejections in choices.items() if not rejections])
# ['cleric', 'fighter', 'magic_user', 'thief']

# A magic-user's first spell book comes with the command, so a choice without one is refused.
refused = session.execute(ChooseClass(character_id=odo_id, class_id="magic_user"))
print([rejection.code for rejection in refused.rejections])
# ['magic.book.capacity_mismatch']
session.execute(ChooseClass(character_id=odo_id, class_id="magic_user", spell_ids=("sleep",)))
odo = session.member(odo_id)
print(odo.class_id, odo.level, odo.xp, odo.spell_book, session.party.kind_of(odo_id).value)
# magic_user 1 100 ('sleep',) retainer
```

[Normal humans: the level-0 class and the class choice](../adaptations.md#normal-humans-the-level-0-class-and-the-class-choice) lists osrlib's rulings, and [Level-0 classes and the normal human](authoring-custom-content.md#level-0-classes-and-the-normal-human) describes the class itself.

## Ruleset options

Five [`Ruleset`][osrlib.core.ruleset.Ruleset] fields change these rules. [Ruleset options](ruleset-options.md#documented-adaptations) describes each one, and each has an entry in the adaptations register.

| Field | Default | Effect |
| --- | --- | --- |
| [`referee`](../adaptations.md#referee-default-present) | `"present"` | Whether a referee runs the table. A game with no referee sets `"absent"`, and the players then give every member's orders. |
| [`companion_control`](../adaptations.md#companion_control-default-referee) | `"referee"` | Who controls a companion when they join, and when their controller leaves. It's `"player"` when `referee` is `"absent"`. |
| [`retainer_xp_pct`](../adaptations.md#retainer_xp_pct-default-50) | `50` | The percentage of each experience award a new retainer keeps. A table that gives retainers full experience sets `100`. |
| [`retainer_peril_checks`](../adaptations.md#retainer_peril_checks-default-true) | `True` | Whether the session rolls the checks in great danger itself. A table whose referee calls every check sets `False` and sends `CheckLoyalty`. |
| [`retainer_adventure_checks`](../adaptations.md#retainer_adventure_checks-default-true) | `True` | Whether `SettleRetainers` rolls the check after an adventure. At an average Charisma the check fails 15 times in 36, and some tables don't use it. |

## Enforce control on a server

The session can't tell who sent a command, so it carries out an order for any member, as it carries out every command. Enforcement belongs to the server, which knows who is at the table. Pass each command a player sends to [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission] before you call `execute`. It changes nothing, and it returns a [`CommandPermission`][osrlib.crawl.commands.CommandPermission]:

1. Refuse the command when `allowed` is false, because no player may send it. That's a referee command, such as `GrantControl`, or an order to a member the referee controls. `rejections` has the reason codes.
2. Refuse it when a `controller_id` in `members` isn't `None` and isn't a character the sender plays. `members` lists the members the command gives orders to: the one who forces a door, casts a spell, hands over items, or declares an action in a battle round.
3. Pass it to `execute` otherwise. The session can still refuse it for the mode or for any rule of play.

A command the party carries out together, such as `MoveParty`, has no `members`, so step 2 lets any player send it. Whether one player can decide for the others is up to your game.

Two commands name another member at that member's expense, and `members` leaves that member out, so check the field yourself if your game wants the other player's consent:

- **`TakeItems.from_id`:** A helpless member whose goods the taker gets. `members` has only the taker, even when `from_id` is a paralysed companion the referee controls.
- **`TakeControl.member_id`:** A companion who may be under another player's control. `members` has only the character who takes them, so any player can take a companion from another.

For `SellTreasure`, `members` has the members who carry the valuables. The players don't know what a companion the referee controls carries, but a player can guess an id. `command_permission` refuses a sale of that companion's valuable, and `execute` refuses an id that nobody carries. Answer both the same way, or the difference tells the player that the companion has it.

In a battle, any player may send what the round needs from a deserting retainer to close, so `command_permission` allows it with a `controller_id` of `None`, and step 2 lets it through:

- **The deserter's own declaration:** An abstract battle's [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] needs one for every member in [`EncounterView.declarers`][osrlib.crawl.views.EncounterView.declarers]. While a player character stands, the session accepts only a retreat, or a hold when they can't move. In a tactical battle's [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound], where an entry is optional, the session refuses them a weapon, a spell, a scroll, and a fighting withdrawal, but accepts a `gaze_defense`, and a retreat from melee when they can move.
- **The end of the deserter's turn:** A tactical round stays open until the deserter's turn ends, so any player may send an [`EndTacticalTurn`][osrlib.crawl.commands.EndTacticalTurn].

The referee gives a deserter every other order. `command_permission` refuses a [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] for the deserter, and a round in which another member names the deserter in `replacement_id`, with `party.control.deserting`. On the grid, a deserter stays where they are unless the referee moves them.

A companion the referee controls is different, because the referee decides what they do. In an abstract battle, your server collects the players' declarations, adds the referee's, and sends the round itself, as [Several players and no referee](#several-players-and-no-referee) shows for a table without one.

A client needs less. [`MemberView.ordered_by`][osrlib.crawl.views.MemberView.ordered_by] is the player character whose player may give a member's orders, or `None` when no player may, so it says whose screen offers the member's actions. [`Command.command_order`][osrlib.crawl.commands.Command.command_order] says whether a command is the party's decision or one member's order, and [`Command.command_order_fields`][osrlib.crawl.commands.Command.command_order_fields] has the path to each field that decides. For a [`Search`][osrlib.crawl.commands.Search], that's `character_id` alone, so a client can ask the player of the member who searches. The [command schemas](../reference/commands/index.md) list all three for every command, for a client written in another language.

The example below runs two sessions: one at a table with a referee, where a companion joins under the referee's control, and one with no referee:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.events import Visibility
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, CharacterSpec, TownSpec
from osrlib.crawl.commands import Command, GiveItems, GrantControl, JoinParty, TakeControl
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.events import player_copy
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession


def new_game(rules: Ruleset) -> GameSession:
    creation = RngStreams(master_seed=5).get(CHARACTER_CREATION_STREAM)
    hild, osric = (
        create_character(name=name, class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=creation)
        for name in ("Hild", "Osric")
    )
    # Brenna is a thief who tells the party she's a fighter.
    brenna = CharacterSpec(id="guide", name="Brenna", class_id="thief", level=2, appears_as="fighter")
    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
    crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
    town = TownSpec(name="Startingdale")
    adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,), characters=(brenna,))
    return GameSession.new(Party(members=[hild.character, osric.character]), adventure, ruleset=rules, seed=5)


def may_send(session: GameSession, command: Command, seat: set[str]) -> bool:
    """Return whether the player who plays the characters in `seat` may send `command`."""
    permission = session.command_permission(command)
    return permission.allowed and all(member.controller_id in seat | {None} for member in permission.members)


# At a table with a referee, the companion joins under the referee's control.
session = new_game(Ruleset())
joined = session.execute(JoinParty(character_ref="guide"))
copy = player_copy(joined.events[0])
print(copy.name, copy.kind.value, copy.controller_id, copy.class_id, copy.level)
# Brenna companion None fighter 0
brenna_id = session.joined_characters["guide"]
view = session.view(Visibility.PLAYER)
print(view.marching_order, [member.name for member in view.party], [companion.name for companion in view.companions])
# ('character-0001', 'character-0002', 'character-0003') ['Hild', 'Osric'] ['Brenna']

# The players can't give her orders, and can't take her for themselves.
give = GiveItems(character_id=brenna_id, recipient_id="character-0001", coins={"gp": 1})
print(may_send(session, give, seat={"character-0001"}))
# False
print([rejection.code for rejection in session.command_permission(give).rejections])
# ['party.control.referee_controls']
refused = session.execute(TakeControl(character_id="character-0001", member_id=brenna_id))
print([rejection.code for rejection in refused.rejections])
# ['party.control.referee_controls']

# The referee gives her to Hild's player, and her whole sheet joins the party's.
session.execute(GrantControl(member_id=brenna_id, character_id="character-0001"))
view = session.view(Visibility.PLAYER)
print([(member.name, member.class_id) for member in view.party], view.companions)
# [('Hild', 'fighter'), ('Osric', 'fighter'), ('Brenna', 'thief')] ()
print(view.party[2].ordered_by)
# character-0001
print(may_send(session, give, seat={"character-0001"}), may_send(session, give, seat={"character-0002"}))
# True False

# Osric's player volunteers to run her. TakeControl orders the character who takes her.
volunteer = TakeControl(character_id="character-0002", member_id=brenna_id)
print(session.ordered_members(volunteer), may_send(session, volunteer, seat={"character-0002"}))
# ('character-0002',) True
session.execute(volunteer)
print(session.party.controller_of(brenna_id))
# character-0002

# A game with no referee gives each companion to the first player character in marching order.
solo = new_game(Ruleset(referee="absent"))
joined = solo.execute(JoinParty(character_ref="guide"))
print(joined.events[0].controller_id, [member.name for member in solo.view(Visibility.PLAYER).party])
# character-0001 ['Hild', 'Osric', 'Brenna']
```

## Play with no referee

One person can play the whole party alone, or a group of friends can each run some of it. Set [`Ruleset.referee`][osrlib.core.ruleset.Ruleset.referee] to `"absent"` for either game. `Ruleset(referee="absent")` is enough, because `companion_control` then becomes `"player"`. The players give the orders of every member:

- A companion joins under the first living player character in marching order, and the players see the whole sheet, so an author's `appears_as` has no effect.
- A deserting retainer keeps taking orders from their employer's player until they leave. The session still accepts only a retreat for them in a battle, or a hold when they can't move, unless no player character stands.
- `RevokeControl` gives a companion back to the first living player character in marching order, because there's no referee to take the orders.

The field changes no draw and no rule of play. The session still accepts referee commands, because the interpreter that runs an adventure's triggers sends them. Don't accept one from a player: `command_permission` refuses each with `session.command.referee_only`.

A person who plays the whole party alone may order everyone, so a server for that game checks only `allowed`.

### Several players and no referee

When several players share the party, each plays one or more player characters and gives the orders of the retainers and companions those characters control. The server checks each command with `may_send`, as [Enforce control on a server](#enforce-control-on-a-server) shows, and has four more things to settle:

- **Party decisions:** Any player may send `MoveParty` or `Rest`, so choose a rule for your game: the first command to arrive wins, one player leads, or the players vote.
- **An abstract battle's round:** `ResolveBattleRound` has a declaration for every member who declares, so no one player may send a whole round. Collect each player's declarations, check each player's own, and send the round yourself once every member in `declarers` has one. When nobody can act, `declarers` is empty, and the round still has to be sent. A member who falls back can name another in `replacement_id` to trade places with in the marching order, and `members` includes the member they name. A trade with another player's member is therefore refused, unless your server asks that player and accepts the declaration itself.
- **A tactical battle's round:** `DeclareTacticalRound` needs entries only for the members with something to declare, and `declarers` is empty in a tactical battle, so the session can't tell you whose entry is missing. Ask each player whether they're done, check each player's own entries, and send the round when all of them are, with no entries if nobody has one. In the round, each player moves their own members and ends their turns. An `EndTacticalTurn` with no `character_id` ends the turn of every member who can still act, so have each player's client name the member instead.
- **A sale:** One `SellTreasure` can name valuables that several members carry, and then no one player may send it. Have each player sell what their own members carry.

In this example, Hild and Osric belong to two players, and Brenna to Hild's player, because Hild is first in marching order. The server collects one round of an abstract battle:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.events import Visibility
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.validation import Rejection
from osrlib.crawl.adventure import Adventure, CharacterSpec, TownSpec
from osrlib.crawl.commands import (
    BattleDeclaration,
    Command,
    EngageBattle,
    EnterDungeon,
    JoinParty,
    ResolveBattleRound,
    SessionMode,
    SpawnMonsters,
)
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession

HILD, OSRIC, BRENNA = "character-0001", "character-0002", "character-0003"
collected: dict[str, BattleDeclaration] = {}


def may_send(session: GameSession, command: Command, seat: set[str]) -> bool:
    """Return whether the player who plays the characters in `seat` may send `command`."""
    permission = session.command_permission(command)
    return permission.allowed and all(member.controller_id in seat | {None} for member in permission.members)


def declare(session: GameSession, declarations: tuple[BattleDeclaration, ...], seat: set[str]) -> bool:
    """Keep one player's declarations, and return whether that player may give them."""
    if not may_send(session, ResolveBattleRound(declarations=declarations), seat):
        return False
    collected.update({declaration.character_id: declaration for declaration in declarations})
    return True


def resolve_when_ready(session: GameSession) -> tuple[Rejection, ...] | None:
    """Send the round once every declarer has a declaration, and return its rejections, or `None` while one is missing.

    A refused round keeps the declarations, so only the players named in the rejections declare again.
    """
    encounter = session.view(Visibility.PLAYER).encounter
    if session.mode is not SessionMode.BATTLE or encounter is None:
        return None
    if any(member_id not in collected for member_id in encounter.declarers):
        return None
    round_ = ResolveBattleRound(declarations=tuple(collected[member_id] for member_id in encounter.declarers))
    result = session.execute(round_)
    if result.accepted:
        collected.clear()
    return tuple(result.rejections)


rules = Ruleset(referee="absent")
creation = RngStreams(master_seed=5).get(CHARACTER_CREATION_STREAM)
hild, osric = (
    create_character(name=name, class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=creation)
    for name in ("Hild", "Osric")
)
crypt = DungeonSpec(id="crypt", name="Crypt", levels=(LevelSpec(number=1, width=1, height=1, entrance=(0, 0)),))
adventure = Adventure(
    name="A First Delve",
    town=TownSpec(name="Startingdale"),
    dungeons=(crypt,),
    characters=(CharacterSpec(id="guide", name="Brenna", class_id="thief", level=2),),
)
session = GameSession.new(Party(members=[hild.character, osric.character]), adventure, ruleset=rules, seed=5)

# The server sends the referee commands itself, as an adventure's triggers would.
session.execute(JoinParty(character_ref="guide"))
session.execute(EnterDungeon(dungeon_id="crypt"))
session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=40))
session.execute(EngageBattle())
print(session.mode.value, session.view(Visibility.PLAYER).encounter.declarers)
# battle ('character-0001', 'character-0002', 'character-0003')

# Osric's player may not order Brenna, by a declaration or by trading places with her.
hold = {member_id: BattleDeclaration(character_id=member_id, action="hold") for member_id in (HILD, OSRIC, BRENNA)}
trade = BattleDeclaration(character_id=OSRIC, action="move", move="fighting_withdrawal", replacement_id=BRENNA)
print(declare(session, (hold[BRENNA],), seat={OSRIC}), declare(session, (trade,), seat={OSRIC}))
# False False

# Osric has no mirror, so the session refuses the round, and Hild's player doesn't have to declare again.
mirror = BattleDeclaration(character_id=OSRIC, action="hold", gaze_defense="mirror")
print(declare(session, (hold[HILD], hold[BRENNA]), seat={HILD}), resolve_when_ready(session))
# True None
declare(session, (mirror,), seat={OSRIC})
print([(rejection.code, rejection.params["character"]) for rejection in resolve_when_ready(session)])
# [('battle.declaration.no_mirror', 'character-0002')]
declare(session, (hold[OSRIC],), seat={OSRIC})
print(resolve_when_ready(session), collected)
# () {}
```

When a player leaves the table for good, the server decides who plays their characters from then on, because the session knows no players. When one of their characters leaves the party, the companions that character controlled pass to the first living player character in marching order, and a [`ControlChangedEvent`][osrlib.crawl.events.ControlChangedEvent] reports each.

## Leave a character in town

If a player misses an evening or a character needs time to heal, send [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind] in town. The others can play on, even into another adventure. In osrlib 3.1 or later, send [`Rejoin`][osrlib.crawl.commands.Rejoin] in town to bring the character back at the end of the marching order with the same ID. Neither command advances the clock or requires a town service.

If the character stayed behind on the [current map](overland-travel.md), return to that town to pick them up. A character who stayed off this map can rejoin in any town. After the party falls, choose characters waiting in the same town on the map for `CarryOn`. If you mix towns, `party.carry_on.apart` lists their IDs in `params["towns"]`.

Kell stays in Clayford with one hit point while Maren visits the mines. The referee advances the clock a day. When Maren gets home, pick Kell's ID from [`PlayerView.away`][osrlib.crawl.views.PlayerView.away] and check the new sheet after the return.

```python
from osrlib.core.character import CHARACTER_CREATION_STREAM
from osrlib.core.events import Visibility
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import TownSpec
from osrlib.crawl.commands import AdvanceTime, DamageMember, EnterDungeon, LeaveBehind, Rejoin, TravelToTown
from osrlib.crawl.generation import generate_adventure
from osrlib.crawl.party import Party
from osrlib.crawl.party_generation import generate_party
from osrlib.crawl.session import GameSession

stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
rolled = generate_party(count=2, ruleset=Ruleset(), stream=stream)
party = Party(members=list(rolled.characters))
mines = generate_adventure(name="Salt Mines", town=TownSpec(name="Clayford"), seed=11).adventure
game = GameSession.new(party, mines, seed=17)
kell = game.view(Visibility.PLAYER).party[0]
for order in (
    DamageMember(character_id=kell.id, amount=1),
    LeaveBehind(character_id=kell.id),
    EnterDungeon(dungeon_id="dungeon"),
    AdvanceTime(n=1, unit="day"),
    TravelToTown(),
):
    result = game.execute(order)
    assert result.accepted, result.rejections

(waiting,) = game.view(Visibility.PLAYER).away
result = game.execute(Rejoin(character_id=waiting.id))
assert result.accepted, result.rejections
back = game.view(Visibility.PLAYER).party[-1]
print(back.name, back.id == kell.id, back.current_hp)
# Kell True 2
```

### Who can stay behind

You can leave a player character in town, or any dead or petrified member, including a retainer or companion. At least one player character must still **stand** (be alive and free of petrification) in the party. A companion the departing member controlled passes to another player character.

`PlayerView.away` lists everyone waiting in town in departure order, including the dead and petrified. A standing player character's departure has the reason `retired`, but they can still come back. [`RemoveMember`][osrlib.crawl.commands.RemoveMember] is permanent. **While `party_fallen` is true, even `LeaveBehind` is permanent.** A newcomer who joins a rescue can't step out and then [carry on after the party falls](campaigns.md#when-the-campaign-ends).

### What happens while they're away

The view shows each character as they left. The game works out what happened when you bring them back. First you get a `MemberAddedEvent` with [`returned`][osrlib.crawl.events.MemberAddedEvent.returned] set to true. Events for the time away follow. Refresh the view before you offer actions.

- A wounded character normally heals 1d3 HP per full day of rest, up to maximum HP. The game counts up to 3,650 days of healing. Damage interrupts a day's rest and starts the next day of healing from that round. Mummy rot slows healing to a tenth of the usual rate.
- For characters who return standing, one turn of rest clears fatigue and three clear exhaustion. A full day clears the marching penalty. Once a new day begins, the town supplies food and water and clears deprivation without using the character's provisions. A full day away counts as sleep for spell preparation, though the party must have slept at least once.
- Effects continue. A character turned to stone can't rest, and effects suspended by petrification wait until it ends. A lethal poison can kill someone who left alive. The time limit for *raise dead* runs from the round they died, even if you learn of it days later. Returning to the party doesn't revive the dead.

### Gear, treasure, and retainers

Items an unfinished adventure needs pass to a standing member before departure. The character keeps everything else. Use [`GiveItems`][osrlib.crawl.commands.GiveItems] before leaving, or [`TakeItems`][osrlib.crawl.commands.TakeItems] to recover goods from a body. You can't take gear from a statue.

A character who misses a trip earns no share of it. If they leave and return while the same trip is open, what they brought still counts as brought and what they found still counts as treasure. If they're still away at settlement, treasure they took away earns no return award. On a later trip, everything they bring back counts as brought.

A retainer returns to the same employer on the same terms, including outstanding pay. If both are away, bring the employer back first. If the employer is gone for good or no longer a player character, the retainer returns as a player character with no pay due.

### Handle a refusal in town

Check [`PlayerView.town_leave_behind_rejections`][osrlib.crawl.views.PlayerView.town_leave_behind_rejections] by member ID before offering `LeaveBehind` and [`PlayerView.town_rejoin_rejections`][osrlib.crawl.views.PlayerView.town_rejoin_rejections] by waiting character ID before offering `Rejoin`. In town an empty tuple means the game accepts that order. For either command, inspect `result.rejections` if `result.accepted` is false.

| Command | Code | What to do |
| --- | --- | --- |
| `Rejoin` | `party.rejoin.other_town` | Go to the town in `params["town"]` first. |
| Either | `session.command.wrong_mode` | Wait for `town` mode. On a return visit, send `ResumeAdventure` first. |
| `LeaveBehind` | `session.command.unknown_member` | Pick a current member from `marching_order`. Use `Rejoin` for someone already away. |
| `LeaveBehind` | `party.leave_behind.still_standing` | A standing retainer or companion can't wait in town. To part permanently, dismiss the retainer or have the referee or adventure release the companion. |
| `LeaveBehind` | `party.leave_behind.employs_retainers` | Check `params["retainers"]`. Promote, dismiss, or leave behind each retainer first, including the dead. |
| `LeaveBehind` | `party.leave_behind.last_player_character` | Restore, enrol, promote, or bring back another player character who can stand. |
| `Rejoin` | `party.fallen` | [Rescue someone who fell](sessions-commands-events.md#rescue-a-fallen-party), or give up the rescue and use `CarryOn` after play ends. |
| `Rejoin` | `party.rejoin.not_away` | Refresh `away` and use an ID from that list. |
| `Rejoin` | `party.rejoin.employer_away` | Send `Rejoin` for the ID in `params["employer"]` first. |
| `Rejoin` | `town.recruit.party_full` | Make room for a living player character under [`PartySpec.max_size`][osrlib.crawl.adventure.PartySpec.max_size]. The game checks this limit before resolving the time away. Petrified player characters count. |
| `Rejoin` | `party.full` | Make room in the 100-member party. Even a dead member takes a place. |

On a server, [check control](#enforce-control-on-a-server) separately. If `command_permission` returns `party.control.referee_controls` for `LeaveBehind`, have the referee send it. `Rejoin` is a party decision.

## When characters die

Give the players these four choices when a member dies. All of them are play commands, so a table with no referee can use every one. A member **stands** when they're neither dead nor turned to stone.

- **Bring them back.** In town, a [`PurchaseHealing`][osrlib.crawl.commands.PurchaseHealing] with the service `raise_dead` pays the temple to raise a dead member. The temple doesn't turn stone back to flesh, so a petrified member needs a caster with *stone to flesh*.
- **Promote somebody who is already there.** [`PromoteRetainer`][osrlib.crawl.commands.PromoteRetainer] makes a dead employer's retainer a player character, in town or in a dungeon. When no player character stands, it accepts any retainer or companion who stands.
- **Find somebody new.** In town, [`RollRecruit`][osrlib.crawl.commands.RollRecruit] spends a day and rolls a new character's ability scores, and [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit] adds that character to the party at 1st level.
- **Leave the body behind.** In town, [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind] takes a dead or petrified member out of the party. You can [bring them back later](#leave-a-character-in-town) if the party hasn't fallen when they leave.

If everyone dies or turns to stone, newcomers can [help with a rescue](sessions-commands-events.md#rescue-a-fallen-party) but can't replace the fallen party. To resume that trip, at least one member who fell must stand again. Characters already away can [continue the campaign](campaigns.md#when-the-campaign-ends) without the fallen party.

If a retainer or companion survived, the party can play on. If the last one standing is a retainer, promote them before you send `SettleRetainers`: a retainer who fails the check after an adventure quits, and with nobody left standing, that ends the game. A retainer who was deserting doesn't leave while no player character stands. They can take orders as any retainer does, so they can win the fight, or find the way back to town.

Two things surprise players, so tell them:

- **The other deserters go.** As soon as a player character stands and no encounter is open, each deserter who can move leaves at the end of the command. So when two deserters survive and the players promote one, the other leaves with that same command. Enrolling a character sends every deserter away.
- **A retainer can leave before you promote them.** While another player character stands, a dead character's retainer checks loyalty when their employer dies. One who fails leaves once no encounter is open. That character's player enrols a new character in town.

### Bring in a new player character

Osric dies, his party leaves him behind, and his player enrols Wren:

```python
from osrlib.core.abilities import AbilityScore
from osrlib.core.alignment import Alignment
from osrlib.core.character import Character
from osrlib.core.events import Visibility
from osrlib.core.items import CoinPurse, Inventory
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, PartySpec, TownSpec
from osrlib.crawl.commands import DamageMember, EnrolRecruit, LeaveBehind, PurchaseEquipment, RollRecruit, TakeItems
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession


def fighter(name: str) -> Character:
    return Character(
        name=name,
        class_id="fighter",
        race="human",
        level=1,
        xp=0,
        scores={ability: 12 for ability in AbilityScore},
        alignment=Alignment.LAWFUL,
        max_hp=6,
        current_hp=6,
        inventory=Inventory(purse=CoinPurse(gp=20)),
    )


level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
adventure = Adventure(
    name="A First Delve",
    town=TownSpec(name="Startingdale"),
    dungeons=(crypt,),
    party=PartySpec(min_level=1, max_level=3, max_size=2),
)
party = Party(members=[fighter("Hild"), fighter("Osric")])
session = GameSession.new(party, adventure, seed=7, ruleset=Ruleset(referee="absent"))

# Osric is dead. This command stands in for the fight that killed him.
session.execute(DamageMember(character_id="character-0002", amount=6))
view = session.view(Visibility.PLAYER)
print(view.town_leave_behind_rejections["character-0002"])
# ()

# Hild takes his coins, and then the party leaves him behind.
session.execute(TakeItems(character_id="character-0001", from_id="character-0002", coins={"gp": 20}))
parted = session.execute(LeaveBehind(character_id="character-0002"))
print([(event.code, event.reason.value) for event in parted.events])
# [('session.member.removed', 'left_behind')]

# A day in town finds somebody new. The view says which classes the scores allow and what each one asks for.
session.execute(RollRecruit())
recruit = session.view(Visibility.PLAYER).town_recruit
print({ability.value: score for ability, score in recruit.ability_rolls.scores.items()})
# {'str': 11, 'int': 16, 'wis': 9, 'dex': 13, 'con': 6, 'cha': 15}
print([option.class_id for option in recruit.classes if not option.rejections])
# ['cleric', 'elf', 'fighter', 'magic_user', 'thief']

# Osric's player chooses, and the event has the new member's id.
enrolled = session.execute(EnrolRecruit(name="Wren", class_id="thief", alignment=Alignment.NEUTRAL))
wren_id = enrolled.events[0].character_id
wren = session.party.member(wren_id)
print(wren_id, wren.level, wren.max_hp, wren.inventory.purse.gp)
# character-0003 1 3 90

# Wren spends the starting gold like any other member, and the party is full again.
bought = session.execute(PurchaseEquipment(character_id=wren_id, item_ids=("sword",)))
print(bought.accepted, wren.inventory.purse.gp)
# True 80
print([rejection.code for rejection in session.view(Visibility.PLAYER).town_roll_recruit_rejections])
# ['town.recruit.party_full']
```

[`RecruitView`][osrlib.crawl.views.RecruitView] has everything the player's choices need: the classes, how far each one lets the player trade ability points, the spells for a starting spell book, and the languages. A magic-user or an elf arrives with their starting spell memorized. The recruit waits as long as the party likes, across an adventure too, and a save includes them. A new `RollRecruit` replaces them.

To say beforehand what the session would refuse, read [`PlayerView.promote_rejections`][osrlib.crawl.views.PlayerView.promote_rejections], [`PlayerView.town_leave_behind_rejections`][osrlib.crawl.views.PlayerView.town_leave_behind_rejections], [`PlayerView.town_roll_recruit_rejections`][osrlib.crawl.views.PlayerView.town_roll_recruit_rejections], and [`PlayerView.town_enrol_recruit_rejections`][osrlib.crawl.views.PlayerView.town_enrol_recruit_rejections]. The most common refusals are:

- `party.leave_behind.employs_retainers`: the member has retainers in the party. Promote, dismiss, or leave behind each of them first.
- `party.leave_behind.last_player_character`: no player character would stand. Promote or enrol somebody first.
- `town.recruit.party_full`: the party has as many living player characters as the adventure's [`PartySpec.max_size`][osrlib.crawl.adventure.PartySpec.max_size] allows.
- `party.full`: the party has [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members, 100, counting retainers, companions, and the dead. Both recruit commands are refused with it. So are `Rejoin`, an offer to an applicant and the commands [`AddMember`][osrlib.crawl.commands.AddMember] and [`JoinParty`][osrlib.crawl.commands.JoinParty]. Leave a dead member behind to make room.

Neither recruit command says which player asked, because the session knows no players. The [`MemberAddedEvent`][osrlib.crawl.events.MemberAddedEvent] has the new member's id, so a server that seats players connects that id to the player who sent the command. At a table with a referee, `command_permission` refuses a player's `PromoteRetainer` or `LeaveBehind` for a member the referee controls, such as a deserter or a hidden companion, so the referee sends it.

The adaptations register has the rulings: [a deserter with no player character left](../adaptations.md#when-no-player-character-stands-a-deserter-stays), [leaving a member behind](../adaptations.md#when-characters-die-leaving-a-member-behind), and [a new player character](../adaptations.md#when-characters-die-a-new-player-character-in-town).

## Saves and replay

The party can leave an adventure with unpaid retainers. Their terms, unpaid shares, and employers' reputations go with the party. Use [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] in the next town before entering a dungeon if `town.retainers.unsettled` blocks departure. A referee-controlled companion still appears to the players as the class in [`CompanionRecord.appears_as`][osrlib.crawl.party.CompanionRecord.appears_as], even after leaving the adventure where they joined.

[`load_game`][osrlib.persistence.load_game] restores retainer and companion records, hiring history, and pay. In the [save payload](determinism-saves-replay.md#read-the-save-payload), `party_state` includes employer reputations and the current trip's wages. The town in `setting_state.towns` includes applicants, departed candidates, ill will, and the waiting recruit. You can still read the combined hiring record through `session.hiring`.

[`replay_session`][osrlib.persistence.replay_session] reads the starting records from the opening, the state before the first command. For a separate command log or a save from before 3.0, pass those records to [`replay_game`][osrlib.persistence.replay_game] as `retainers` and `companions`. A game that never searches for retainers or adds companions needs no extra draws for them.

## Where next

- [Views and visibility](views-and-visibility.md) - every field of the hiring and settlement screens, and the reduced view of a companion.
- [Carrying a party between adventures](carrying-a-party.md) - preserving retainer debts and companion disguises.
- [Gates, triggers, and quests](gates-triggers-quests.md#people-who-join-the-party) - writing companions into an adventure, and the patterns that match a member.
- [Ruleset options](ruleset-options.md#documented-adaptations) - the five options for retainers and companions.
- [The adaptations register](../adaptations.md#a-retainer-and-a-companion-are-party-members-with-a-record) - every ruling osrlib makes for retainers and companions, and the test that enforces it.

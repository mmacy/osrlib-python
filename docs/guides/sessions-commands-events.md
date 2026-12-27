# Sessions, commands, and events

A [`GameSession`][osrlib.crawl.session.GameSession] runs one party through one adventure. Pass a [`Command`][osrlib.crawl.commands.Command] to [`GameSession.execute`][osrlib.crawl.session.GameSession.execute] for each player or referee action. The [`CommandResult`][osrlib.crawl.commands.CommandResult] tells you what happened or why the game refused the command.

## Execute commands and read events

Call [`GameSession.new`][osrlib.crawl.session.GameSession.new] to validate the adventure, assign missing member IDs, and start play in `town`. A party continuing [on the road](overland-travel.md) starts in `traveling`. A [return visit](campaigns.md#return-to-an-adventure) starts in `returning`. A plain [`Party`][osrlib.crawl.party.Party] starts at round zero. A [party from another adventure](carrying-a-party.md) continues at the same round and hour. Each command determines how much time passes. For example, [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers] takes a day in town.

When a command is legal, `execute` updates session state, appends the command to `session.command_log` (a rest of several days or a wait until a pursuit ends goes in as the short commands it ran), appends the resulting [`Event`][osrlib.core.events.Event] instances to `session.event_log`, and runs registered listeners in registration order. Events contain structured fields, a `visibility`, and a message code rather than rendered English prose. Pass each event to [`player_copy`][osrlib.crawl.events.player_copy] before rendering output for players, and pass each copy it returns to [`format_message`][osrlib.messages.format_message] when you want a default English line:

```{.python .no-run}
session = GameSession.new(party, adventure, seed=7)
session.execute(EnterDungeon(dungeon_id="crypt"))
assert session.mode is SessionMode.EXPLORING

moved = session.execute(MoveParty(direction=Direction.EAST))
assert moved.accepted
assert moved.events[0].code == "exploration.party.moved"
copies = [player_copy(event) for event in moved.events]
lines = [format_message(copy) for copy in copies if copy is not None]
assert lines == ["The party moves to (1, 0), facing east."]
```

`moved.events` contains the full reaction chain for that `execute` call in log order: the command handler's events first, followed by any events produced by listeners (including nested `session.execute` calls) without duplicates. For example, a single `MoveParty` result can include the movement event, a portcullis opening from a trigger, and the journal entry recording that change. You can render the entire chain from `CommandResult.events` without reading `session.event_log`. To write listeners that react to events, see [Listeners and flags](listeners-and-flags.md).

Every event includes a `code` and a `visibility`. Event codes use dot-separated `snake_case` segments grouped by subsystem, such as `exploration.party.moved` or `combat.attack.hit`. `format_message` dispatches on `event.code` and returns the code string itself if it encounters an unfamiliar code from a newer engine release, so formatting never raises an exception. See [Views and visibility](views-and-visibility.md) for event visibility filtering, [the events reference](../reference/events/index.md) for event payloads, and [the message code reference](../reference/message-codes.md) for default message templates.

## Inspect game state

Use [views](views-and-visibility.md) to draw a player or referee screen. If you need to inspect the running game directly, `GameSession` groups its data into three blocks in [`osrlib.crawl.states`][osrlib.crawl.states].

| Attribute | What you can read |
| --- | --- |
| [`session.party_state`][osrlib.crawl.session.GameSession.party_state] | The party, clock, effects, ID counters, employer reputations, current trip, and [`journey`][osrlib.crawl.states.PartyState.journey] on a map |
| [`session.setting_state`][osrlib.crawl.session.GameSession.setting_state] | Applicants, ill will, and the recruit waiting in town. Index `towns` by `"<setting ID>:<town ID>"` on a map or by `session.adventure_state.key` without one. Index `regions` by setting ID. |
| [`session.adventure_state`][osrlib.crawl.session.GameSession.adventure_state] | The party's location, changes to the map, monsters, flags, quests, and journal |

The seed, random streams, mode, current encounter and battle, and logs belong to the run itself. Read them directly on `GameSession`. To inspect the state before the first command, use [`session.opening`][osrlib.crawl.session.GameSession.opening]. It's `None` for games loaded from saves made before 3.0.

Existing attributes such as `session.clock` and `session.flags` still work. For example, `session.flags` refers to the same dictionary as `session.adventure_state.flags`. Assigning to a forwarded attribute validates the value and copies a list or dictionary, so after `session.flags = d`, editing `d` has no effect on the game. Use commands such as [`SetFlag`][osrlib.crawl.commands.SetFlag] to make changes you can [replay](determinism-saves-replay.md). Direct edits bypass the command log.

Read [`session.hiring`][osrlib.crawl.session.GameSession.hiring] again after a [hiring command](retainers-and-companions.md#hire-retainers-in-town). Each read combines the party's reputations and the town's hiring information into a new, read-only result.

Check [`session.party_state.expedition`][osrlib.crawl.states.PartyState.expedition] to see whether a trip is open. When it's `None`, `session.treasure_snapshot_cp` reads as `None`, `session.adventure_wages_cp` as `0`, `session.treasure_baselines_cp` as `{}`, and `session.defeated_monsters` as `[]`. Assigning to any of the four raises `ValueError`. Changing either empty collection in place raises `TypeError`.

## Handle rejections and exceptions

`execute` validates the session mode and all command preconditions before rolling dice, advancing the clock, or mutating state. When a game rule blocks an action (such as walking into a wall, picking a lock without thieves' tools, or calling `EnterDungeon` when the party is already inside), `execute` returns `CommandResult(accepted=False)` with structured [`Rejection`][osrlib.core.validation.Rejection] entries in `result.rejections` instead of raising an exception. Rejected commands leave the clock, `session.command_log`, and `session.event_log` unchanged:

```{.python .no-run}
rounds_before = session.clock.rounds
log_len = len(session.event_log)

blocked = session.execute(EnterDungeon(dungeon_id="crypt"))  # already exploring
assert blocked.accepted is False
assert blocked.rejections[0].code == "session.command.wrong_mode"
assert session.clock.rounds == rounds_before
assert len(session.event_log) == log_len
```

Each `Rejection` specifies a dotted `code` and a `params` dict so your front end can format player feedback (see [the rejection code reference](../reference/rejection-codes.md)). Gate refusals (`exploration.door.gate_refused` and `exploration.transition.gate_refused`) also include the adventure author's `refusal` string in `params`, which your front end should display to the player (see [Gates, triggers, and quests](gates-triggers-quests.md)). When [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] refuses a round, every rejection of a declaration has the declaring member's id as its `character` param, so you can show each player the rejections of their own declaration.

Exceptions signal broken API contracts or invalid data rather than illegal player moves:

- [`ContentValidationError`][osrlib.errors.ContentValidationError] (a subclass of [`OsrlibError`][osrlib.errors.OsrlibError]): invalid adventure content (such as an unknown monster ID) or a serialized command or event with a recognized type whose fields fail validation.
- [`SaveVersionError`][osrlib.errors.SaveVersionError]: a save document written by a newer `schema_version` than the installed library supports.
- [`ReplayVersionError`][osrlib.errors.ReplayVersionError] occurs when you pass [`replay_game`][osrlib.persistence.replay_game] a `recorded_engine_version` that differs from the installed version. [`replay_session`][osrlib.persistence.replay_session] allows a version mismatch.
- `ValueError` and `TypeError`: invalid Python arguments, such as an unrecognized command class or an out-of-range RNG seed.

Lookup failures inside referee commands (for example, `GrantItem` with a stale `character_id` or unknown `item_id`) return rejections (`session.command.unknown_member` or `session.command.unknown_item`) instead of raising exceptions. If you expose `GameSession` over HTTP, map rejections and exception classes to separate status codes, as shown in [the FastAPI pattern](../front-ends/fastapi-pattern.md).

## Session modes and allowed commands

Read [`GameSession.mode`][osrlib.crawl.session.GameSession.mode] to decide which commands to offer. [`SessionMode`][osrlib.crawl.commands.SessionMode] includes six modes during play (`town`, `traveling`, `exploring`, `encounter`, `battle`, and `tactical`), three terminal modes (`game_over`, `victory`, and `left`), and `returning` before play resumes. Check the mode after every command. With [`combat_mode="tactical"`][osrlib.core.ruleset.Ruleset.combat_mode], a [battle on a hex](tactical-combat.md#switch-to-the-grid-on-a-hex) can move from `battle` to `tactical` while [`EncounterView.in_battle`][osrlib.crawl.views.EncounterView.in_battle] stays true.

In `returning`, register listeners and send [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure] to settle the time away. Play resumes in `town` or `traveling`. Returning to town can also win the adventure. Every other command, including referee commands, gets `session.command.wrong_mode`. Both views and saves work. [`advance_rounds`][osrlib.crawl.session.GameSession.advance_rounds] and [`advance_turns`][osrlib.crawl.session.GameSession.advance_turns] raise `ValueError`. Check the mode after `execute` returns because [listeners](listeners-and-flags.md) can issue more commands.

Each [`Command`][osrlib.crawl.commands.Command] subclass lists the modes it allows under every ruleset in `allowed_modes`.

```{.python .no-run}
# Each command declares its legal modes as data - MoveParty works only while exploring.
assert MoveParty.allowed_modes == frozenset({SessionMode.EXPLORING})
```

To list the commands the session accepts now, call [`allowed_modes_under`][osrlib.crawl.commands.Command.allowed_modes_under] with the session's ruleset. The session refuses a command with `session.command.wrong_mode` exactly when `session.mode in type(command).allowed_modes_under(session.ruleset)` is false. Two commands allow extra modes. With `readying_takes_action=False`, `ReadyItem` also works in `battle` and `tactical`. With `combat_mode="tactical"`, [`SetBattlefield`](tactical-combat.md#a-battlefield-the-referee-supplies) also works in `battle`.

Each class also states who sends the command, in [`command_kind`][osrlib.crawl.commands.Command.command_kind]. A `play` command is the players' to send. A `referee` command belongs to the referee, or to the adventure's triggers. A play command's [`command_order`][osrlib.crawl.commands.Command.command_order] says whether it's a decision for the party (`party`), an order to one member (`member`), or an order to whichever members its fields decide (`varies`). To check a player's command on a server, call [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission], as [Enforce control on a server](retainers-and-companions.md#enforce-control-on-a-server) shows.

Play commands follow the party's current phase:

- **Dungeon exploration** (`MoveParty`, `TurnParty`, `OpenDoor`, `Search`, `UseFeature`, `Approach`, and related exploration actions): legal in `exploring`.
- **Camp and preparation** (`ReorderParty`, `SetPartyColumns`, `LightSource`, `Rest`, `CastSpell`, `PromoteRetainer`): legal in `town`, `traveling`, and `exploring`. Each strike of a tinder box is a round, so set [`LightSource.until_lit`][osrlib.crawl.commands.LightSource.until_lit] to keep striking as one command, and read the closing `LightEvent`'s `tries` and `rounds` to say how long it took. To rest for several days, set [`Rest.days`][osrlib.crawl.commands.Rest.days] with `kind="day"`. The rest stops early when monsters interrupt it, when a member dies or leaves, or when the party's food or water runs out, and the closing [`RestEndedEvent`][osrlib.crawl.events.RestEndedEvent] says why and how many days passed.
- **Choosing a class**: [`ChooseClass`][osrlib.crawl.commands.ChooseClass] is legal in `town`, `traveling`, and `exploring`. It makes a normal human, a level-0 member with no adventuring class, a 1st-level cleric, fighter, magic-user, or thief once they have gained experience (see [Level-0 classes and the normal human](authoring-custom-content.md#level-0-classes-and-the-normal-human)).
- **On a map**, use [`SetOut`][osrlib.crawl.commands.SetOut] in `town` and [`LeaveDungeon`][osrlib.crawl.commands.LeaveDungeon] in `exploring`. In `traveling`, use [`Travel`][osrlib.crawl.commands.Travel], [`EnterTown`][osrlib.crawl.commands.EnterTown], or `EnterDungeon`. You can also use `UseItem` on the road. Both `LeaveAdventure` and `SettleRetainers` work on the road and in town.
- **Town business** (`EndExpedition`, `PurchaseEquipment`, `SellTreasure`, `PurchaseHealing`, `ExchangeCoins`, `SeekRetainers`, `OfferRetainer`, `DismissRetainer`): legal in `town`. A town whose author listed its places refuses the commands that need another kind of place with `town.service.not_offered`, as [`TownServiceKind`][osrlib.crawl.commands.TownServiceKind] describes. [`UseFeature`][osrlib.crawl.commands.UseFeature] also works in `town`, on the people and places of the town. Check [whether the party can set out](#settle-a-trip) before offering `SetOut` or, without a map, `EnterDungeon`.
- **Changing who plays in town.** Use `LeaveBehind` and [`Rejoin`][osrlib.crawl.commands.Rejoin] to [let a character sit out a trip](retainers-and-companions.md#leave-a-character-in-town). Use `RollRecruit` and `EnrolRecruit` to [add a new 1st-level player character](retainers-and-companions.md#when-characters-die).
- **After the party falls.** Use [`CarryOn`][osrlib.crawl.commands.CarryOn] in `game_over`, `victory`, or `left` to [continue with characters who stayed in the same town](campaigns.md#when-the-campaign-ends).
- **Encounter actions** (`Parley`, `PartWays`, `Evade`, `EngageBattle`, `Wait`, `TurnUndead`, `ReadyItem`): legal in `encounter`. [`PartWays`][osrlib.crawl.commands.PartWays] leaves a group that's indifferent or friendly, and [`Approach`][osrlib.crawl.commands.Approach], legal in `exploring`, goes back to one the party left in its area. `UseFeature` is legal in `encounter` too, in front of an indifferent or friendly group. Under a ruleset whose [`readying_takes_action`][osrlib.core.ruleset.Ruleset.readying_takes_action] is off, `ReadyItem` is also legal in `battle` and `tactical`, which its `allowed_modes` leaves out because the default ruleset refuses it there. In a dungeon, `Wait` runs one round of a chase. Set [`Wait.until_pursuit_ends`][osrlib.crawl.commands.Wait.until_pursuit_ends] to run it until the party gets away, is caught, or has something new to decide.
- **Combat rounds** (`ResolveBattleRound`): legal in `battle`. On the grid, [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound], [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant], [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction], and [`EndTacticalTurn`][osrlib.crawl.commands.EndTacticalTurn] are legal in `tactical`, and a round takes several of them (see [Tactical combat](tactical-combat.md)).
- **Piles.** [`DropItems`][osrlib.crawl.commands.DropItems] leaves goods on the [current hex](overland-travel.md#leave-things-on-a-hex) in `traveling` or the current cell in `exploring`. In either mode, use [`TakeTreasure(feature_id="pile")`][osrlib.crawl.commands.TakeTreasure] to pick them up. In `encounter`, dropping goods takes a round. Goods dropped during a chase can distract pursuers and are gone for good.
- **Item transfers.** `GiveItems` works in `town`, `traveling`, `exploring`, and `encounter` (where handing over an item consumes the encounter round), whereas in `battle` a character transfers an item by submitting a [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] with `action="give_item"`, and in `tactical` by taking a [`TacticalAction`][osrlib.crawl.commands.TacticalAction] with the same `action`. [`TakeItems`][osrlib.crawl.commands.TakeItems] works in the same four modes, with the same timing, and lets a member who can act take the goods of a member who is dead, paralysed, or asleep, such as the tinder box of a torch-bearer who has died. Its `character_id` is the taker, and `from_id` is the helpless member. Read [`PlayerView.take_items_rejections`][osrlib.crawl.views.PlayerView.take_items_rejections] to offer it only for the pairs of members the session accepts. `GiveItems`, `TakeItems`, and `DropItems` each require at least one item or coin. Otherwise the game returns `exploration.item.nothing_named`.
- **Waking a sleeper**: [`WakeMember`][osrlib.crawl.commands.WakeMember] works in `town`, `traveling`, `exploring`, and `encounter`, with the timing of `TakeItems`, and lets a member who can act shake awake a member whom a *sleep* spell put to sleep. Its `character_id` is the waker, and `target_id` is the sleeper. A sleep from another source, such as a referee's `SetMemberCondition` or a trap, can't be woken this way. In `battle`, the waker declares a [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] with `action="wake"` and the sleeper as the one id in `targets`, and the two have to stand within reach, as for a hand-over. In `tactical`, the waker takes a [`TacticalAction`][osrlib.crawl.commands.TacticalAction] with `action="wake"`, from a square next to the sleeper's. Read [`PlayerView.wake_member_rejections`][osrlib.crawl.views.PlayerView.wake_member_rejections] to offer it only where the session accepts it.
- **Readying a weapon or a shield**: `EquipItem` and `UnequipItem` work only in `town`, `traveling`, and `exploring`. Once monsters are met, a member readies a weapon, gear with a combat use, or a shield from the pack instead, as their action for the round: with [`ReadyItem`][osrlib.crawl.commands.ReadyItem] in `encounter`, where it takes the encounter round as `UseItem` does, with a [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] whose `action` is `"ready_item"` in `battle`, and with a [`TacticalAction`][osrlib.crawl.commands.TacticalAction] whose `action` is `"ready_item"` in `tactical`. A readying puts away what the item would displace or conflict with: the shield for a two-handed weapon, and the shield already worn and every wielded two-handed weapon for a shield. Read [`EncounterView.ready_items`][osrlib.crawl.views.EncounterView.ready_items] to offer each item with the session's answer and the items it would put away. Tables rule the cost both ways, so the ruleset's [`readying_takes_action`][osrlib.core.ruleset.Ruleset.readying_takes_action] chooses it. When it's off, readying is free: `ReadyItem` passes no round in `encounter`, readies a declarer between the rounds of a `battle`, and readies a member in `tactical.acting` before their action in `tactical`, and the declaration and the tactical action stay legal and still take the action. A player client reads the setting from [`EncounterView.readying_takes_action`][osrlib.crawl.views.EncounterView.readying_takes_action].

Commands move the session between modes as play progresses:

- On a map, `SetOut` and `LeaveDungeon` switch to `traveling` on the current hex. `EnterTown` switches to `town` and `EnterDungeon` starts exploration at an entrance on that hex. [Check the march events](overland-travel.md#read-the-end-of-a-march) before moving the party marker.
- Without a map, [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] moves the party from `town` to the dungeon entrance (`exploring`), and `TravelToTown` returns the party from `exploring` to `town`.
- Stepping into an area with a keyed encounter from outside it, unless the party left the area's monsters indifferent or friendly, sending `Approach` to such a group, rolling a wandering monster, or executing `SpawnMonsters` or `SpawnNpcParty` in `exploring` or `traveling` starts an encounter. Check the mode even when the opening stance is `"attacks"`. On a hex the party might still have [time to evade](#handle-an-encounter-on-the-road). `SpawnMonsters` can add a group in `encounter`, `battle` or `tactical`. On a hex the new group can trigger the switch to `tactical`. If the grid is already open, check [when reinforcements enter](tactical-combat.md#track-approaching-groups). During a chase `SpawnMonsters` gets `encounter.spawn.mid_pursuit`.
- `EngageBattle` starts a fight in `battle` by default. With `combat_mode="tactical"` the fight starts in `tactical` in a dungeon or [on a hex at close range](overland-travel.md#fight-in-the-open). After victory or escape, play normally resumes in `exploring` in a dungeon or `traveling` on a hex. If the party still faces pursuers, play resumes in `encounter`. [Defeat](../adaptations.md#a-battle-ends-in-defeat-when-nobody-in-the-party-can-act) ends play in `game_over`.
- [`EndEncounter`][osrlib.crawl.commands.EndEncounter] closes an active `encounter`, `battle`, or `tactical` battle and returns the party to `exploring` in a dungeon or `traveling` on the same hex, whatever the monsters' stance. The players leave an indifferent or friendly group themselves with `PartWays`, and a `Wait` lets such a group from a wandering check go on its way. Pass `resolve_area=True` if a keyed area's monsters should not reappear when the party re-enters. Without it, the monsters still standing stay in the area. `outcome="parley"` leaves them at least indifferent, even after a fight, so the party can walk past them. `outcome="departed"` leaves them with the stance they had, or hostile when the party fought them. An adventure can send it from a trigger when the monsters answer a parley friendly, as [Talking past a group](gates-triggers-quests.md#talking-past-a-group) shows.
- During play, an accepted command that fells the last member standing (whether in combat, or by a trap, a fall, starvation, or poison ticking under `AdvanceTime`), or after which the last retainer standing quits, switches the session to `game_over` and emits [`GameOverEvent`][osrlib.crawl.events.GameOverEvent]. Check [`cause`][osrlib.crawl.events.GameOverEvent.cause] for `"party_fallen"` or call [`format_message`][osrlib.messages.format_message] for the English text.
- A concluding quest wins the adventure [on return or on completion](gates-triggers-quests.md#the-completion-rule-and-the-ending). Wait for [`AdventureCompletedEvent`][osrlib.crawl.events.AdventureCompletedEvent] or mode `victory` before showing a win.
- [`LeaveAdventure`][osrlib.crawl.commands.LeaveAdventure] ends play in `left` and emits [`AdventureLeftEvent`][osrlib.crawl.events.AdventureLeftEvent] when the party leaves voluntarily from town or the road. For a fallen party it [ends the rescue](#rescue-a-fallen-party) instead.

[`SessionMode.terminal`][osrlib.crawl.commands.SessionMode] is true in `victory`, `left`, and `game_over`. All three refuse every play command except `CarryOn`. A fall after victory or departure leaves the mode unchanged. So does `CarryOn`, which changes who goes on to the next adventure. You can [hand off the party](carrying-a-party.md) in any terminal mode.

Most referee commands (such as `GrantItem`, `SetFlag`, `AwardXP`, `AdvanceTime`, and the [lifecycle commands](#attribution-stamps-and-lifecycle-commands)) allow every mode except `returning`, including all three terminal modes. `allowed_modes` checks only game-phase legality, not caller permissions, so a networked server must restrict player requests to player command classes rather than accepting arbitrary referee commands from clients. The referee commands that open or close an encounter, rule on one of its groups, move the party, or change who is in it restrict `allowed_modes`, because each one depends on whether an encounter is open and whether the game has ended. An encounter can open in a dungeon or on a wilderness hex. Only `PlaceParty` can resume play from `game_over`. No command resumes play from `victory` or `left`.

- Omit `character_id` from [`GrantItem`][osrlib.crawl.commands.GrantItem], [`GrantCoins`][osrlib.crawl.commands.GrantCoins], or [`GrantValuable`][osrlib.crawl.commands.GrantValuable] to put the goods on the ground where the party stands. For example, `GrantCoins(coins={"gp": 20})` adds 20 gp to the pile and emits [`LootDroppedEvent`][osrlib.crawl.events.LootDroppedEvent] with code `exploration.loot.placed`. The party acquires the coins when it picks them up. In town, name a recipient or the game returns `session.grant.no_floor`.
- `EndEncounter` is legal only in `encounter`, `battle`, and `tactical`, because it closes the open encounter.
- [`SetGroupMorale`][osrlib.crawl.commands.SetGroupMorale] is legal only in `encounter`, `battle`, and `tactical`, because it rules on a group of the open encounter. [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield] requires tactical combat and works in `encounter`, `battle` and [before the first round on the grid](tactical-combat.md#a-battlefield-the-referee-supplies) in `tactical`.
- [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] and [`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty] open an encounter in `exploring` or `traveling`. Only `SpawnMonsters` can add a group in `encounter`, `battle`, or `tactical`. Neither works in town or in a terminal mode.
- [`PlaceParty`][osrlib.crawl.commands.PlaceParty] is legal in `town`, `traveling`, `exploring`, and `game_over`. Use `PlaceParty(location=PartyLocation(kind="wilderness"), hex="0303")` to move to dry land on the map. Use `PartyLocation(kind="town", town_id="bell")` to choose Bell. Omit `town_id` for the home town. For a [rescue](#rescue-a-fallen-party), choose a town that offers the healing the party needs.
- [`AddMember`][osrlib.crawl.commands.AddMember], [`RemoveMember`][osrlib.crawl.commands.RemoveMember], [`JoinParty`][osrlib.crawl.commands.JoinParty], and [`LeaveParty`][osrlib.crawl.commands.LeaveParty] are legal in `town`, `traveling`, and `exploring`. An authored `JoinParty`, `LeaveParty`, or `PlaceParty` with `ends_expedition=True` [waits until no encounter is open](gates-triggers-quests.md#joining-or-leaving-during-a-fight). [`TakeControl`][osrlib.crawl.commands.TakeControl], a play command, is legal in all six modes of play.

In a tactical battle, the session settles the turn order after every accepted command while a round is open, a referee command included. A [`DamageMember`][osrlib.crawl.commands.DamageMember] or a [`SetMemberCondition`][osrlib.crawl.commands.SetMemberCondition] that kills, paralyses, or puts to sleep the member whose turn it is passes the turn on, runs the monsters' turns that follow, and ends the round when nobody left in it can act ([Whose turn it is](../adaptations.md#the-tactical-battle-whose-turn-it-is)).

### Handle an encounter on the road

A single [`Travel`][osrlib.crawl.commands.Travel] or [`Rest`][osrlib.crawl.commands.Rest] can open an encounter, start a battle or end the game. Read the events in order, then use the new player view to [offer the next choice](views-and-visibility.md#offer-encounter-actions-on-a-hex).

1. Only the referee sees [`EncounterCheckEvent`][osrlib.crawl.events.EncounterCheckEvent]. If a group appears, the players get [`EncounterStartedEvent`][osrlib.crawl.events.EncounterStartedEvent] in the same result. The interrupted march or rest reports `travel.march.stopped` or `exploration.rest.interrupted`.
2. In `encounter` mode, send [`PartWays()`][osrlib.crawl.commands.PartWays] to leave indifferent or friendly monsters. If they're still uncertain, [`Evade()`][osrlib.crawl.commands.Evade] is safest. Only hostile or attacking monsters can give chase. [`EvasionEvent`][osrlib.crawl.events.EvasionEvent] reports `encounter.evasion.succeeded` or `encounter.evasion.pursuit`. A formation retreat in `battle` and [leaving the grid](overland-travel.md#escape-from-battle) in `tactical` use the same procedure.
3. If pursuit begins, **the same command runs the first day**. Read [`FlightEvent`][osrlib.crawl.events.FlightEvent] for the direction and [outcome](overland-travel.md#decide-whether-to-keep-running) of each completed day. Send another `Evade` to try to escape again. `Wait()` stops the party and `Wait(until_pursuit_ends=True)` works only in a dungeon.

Only the referee sees [`EvasionRolledEvent`][osrlib.crawl.events.EvasionRolledEvent] and [`FlightRolledEvent`][osrlib.crawl.events.FlightRolledEvent]. Use [`player_copy`][osrlib.crawl.events.player_copy] to filter every event before sending it to players.

### Settle a trip

An expedition is one trip away from town. On a map, `SetOut` opens the trip and `EnterTown` settles it in any town. Entering and leaving dungeons along the way leaves the trip open. Without a map, `EnterDungeon` opens a trip and [`TravelToTown`][osrlib.crawl.commands.TravelToTown] settles it on the walk home. Settlement awards XP under the default rules, makes [retainers' shares](retainers-and-companions.md) due, and closes the trip. A quest that wins on completion can settle the trip wherever the party completes it.

A referee can use `PlaceParty` to take the party into a dungeon or bring it back. A placement in a dungeon or on a hex opens a trip if needed. A town placement leaves the trip open by default, so the referee can put the party back in the dungeon on the same trip. Set `ends_expedition=True` on a town placement to settle the trip on arrival.

When the mode is `town`, use [`PlayerView`][osrlib.crawl.views.PlayerView] to decide what to offer.

1. If `party_fallen` is true, [rescue a member](#rescue-a-fallen-party) first.
2. If `expedition_open` is true, offer [`EndExpedition`][osrlib.crawl.commands.EndExpedition] before shopping. Spending coin before settlement reduces the treasure gain. `SetOut`, `EnterDungeon` without a map, and `LeaveAdventure` can return `town.expedition.open` until the trip ends. If the trip is already over, `EndExpedition` returns `town.expedition.none_open`.
3. Read the mode again. Ending the trip can win the adventure. If play continues, check `town_enter_dungeon_rejections`. On a map it returns `travel.map.use_road` in town. Offer `SetOut` instead. For `town.retainers.unsettled`, send [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] to pay the retainers and check loyalty.

### Rescue a fallen party

When everyone is dead or petrified, [`PartyState.fallen`][osrlib.crawl.states.PartyState.fallen] records the members' IDs. That record survives a save and reload. A referee can use `PlaceParty` to move the party from `game_over` to `town` for a rescue. Even with `ends_expedition=True`, the trip stays open.

Buy *raise dead* with [`PurchaseHealing`][osrlib.crawl.commands.PurchaseHealing] while the temple can still raise the character, or bring in a magic-user to cast *stone to flesh*. Newcomers can help but can't take over. Until one of the recorded members is alive and free of petrification, the party can't win. In town, `EnterDungeon`, `EndExpedition`, `Rejoin`, and a `PlaceParty` into a dungeon all return `party.fallen`.

After a rescue, settle the trip in town or use `PlaceParty` to resume it in the dungeon. A referee who restores a member in `game_over` still needs `PlaceParty` to resume play.

To give up on the rescue in town, send `LeaveAdventure()`. The party forfeits any open trip's award and returns to `game_over` with a `GameOverEvent`. If someone already away can [carry on](campaigns.md#when-the-campaign-ends), send `CarryOn` before closing the game or handing off the party. Otherwise start a new game with new 1st-level characters.

## Parse commands and events from JSON

Commands and events are frozen Pydantic models configured with `extra="ignore"` and discriminated by `command_type` (on `Command`) or `event_type` (on `Event`). Use [`parse_command`][osrlib.crawl.commands.parse_command] and [`parse_any_event`][osrlib.crawl.events.parse_any_event] to deserialize JSON dicts back into concrete models.

Both parsers return `None` when given a `command_type` or `event_type` not defined in the installed version of osrlib, and `parse_any_event` also returns `None` when a known event class receives a well-formed `code` it doesn't list. That behavior lets older clients and tools skip unfamiliar records from newer engine versions without crashing:

```{.python .no-run}
# Commands and events round-trip through their wire discriminator; unknown types parse to None.
move_payload = MoveParty(direction=Direction.EAST).model_dump(mode="json")
assert parse_command(move_payload) == MoveParty(direction=Direction.EAST)
assert parse_command({"command_type": "some_future_command"}) is None

event_payload = moved.events[0].model_dump(mode="json")
assert parse_any_event(event_payload) == moved.events[0]
assert parse_any_event({"event_type": "some_future_event", "code": "x.y"}) is None
```

If `command_type` or `event_type` (and event `code`) matches a known class, but required fields are missing or have invalid types, the parser raises [`ContentValidationError`][osrlib.errors.ContentValidationError]. It raises the same error when the value you pass isn't a mapping, such as a JSON array or number. A `command_type` or `event_type` that isn't a string names no class, so the parser returns `None` for it:

```{.python .no-run}
# A malformed payload of a *known* type is a broken API contract: it raises, never rejects.
try:
    parse_command({"command_type": "move_party"})  # missing the required 'direction'
except ContentValidationError:
    pass
else:
    raise AssertionError("expected ContentValidationError")
```

To show a client which field was wrong, read pydantic's error from the exception's `__cause__`, or validate the payload with [`AnyCommand`][osrlib.crawl.commands.AnyCommand] and catch `ValidationError`. A dice expression the command can't use has the error `type` `dice_invalid` or `dice_out_of_range`, and the second one has the numbers in `ctx`, so a client can word the message without parsing `msg`:

```{.python .no-run}
# 100d100 can roll 10,000, and a span of turns is at most 28 days. 1d7 has a die osrlib doesn't roll.
refusals = []
for n_dice in ("100d100", "1d7"):
    try:
        parse_command({"command_type": "advance_time", "n_dice": n_dice, "unit": "turn"})
    except ContentValidationError as error:
        assert isinstance(error.__cause__, ValidationError)
        refusals.extend(error.__cause__.errors())
print([(refusal["type"], refusal["loc"]) for refusal in refusals])
# [('dice_out_of_range', ('advance_time', 'n_dice')), ('dice_invalid', ('advance_time', 'n_dice'))]
print(refusals[0]["ctx"])
# {'highest': 10000, 'limit': 4032, 'minimum': 1}
```

[`osrlib.crawl.commands`][osrlib.crawl.commands] lists the dice fields and what each `type` means.

`parse_any_event` handles both kernel and crawl events (and [`load_game`][osrlib.persistence.load_game] uses it when reading saved event logs). If your code uses only `osrlib.core`, call [`parse_event`][osrlib.core.events.parse_event] to parse kernel events.

## Attribution stamps and lifecycle commands

Every command accepts an optional `source` string that records which trigger, quest, or game subsystem issued it. `session.execute` ignores `source` during execution, but preserves it on the command in `session.command_log` across saves and replays so you can audit why a state change happened:

```{.python .no-run}
# The source stamp annotates the log and changes nothing about execution.
session.execute(AddJournalEntry(text="The lever grinds.", source="trigger:lever-east"))
assert session.command_log[-1].source == "trigger:lever-east"
assert session.view(Visibility.PLAYER).journal[-1].text == "The lever grinds."
```

The built-in [`Interpreter`][osrlib.crawl.interpreter.Interpreter] sets `source="trigger:{id}"` or `source="quest:{id}"` on every referee command it executes (see [Gates, triggers, and quests](gates-triggers-quests.md)), and records a referee note when a consequence is dropped.

Authored content and custom listeners also use referee lifecycle commands to record trigger firings, journal entries, notes, and quest state in `GameSession`. Both replay functions rebuild that state from `command_log` without running listeners.

- [`MarkTriggerFired`][osrlib.crawl.commands.MarkTriggerFired], [`AddJournalEntry`][osrlib.crawl.commands.AddJournalEntry], and [`RecordNote`][osrlib.crawl.commands.RecordNote]: record fired trigger IDs, player-visible journal entries, and referee notes. `MarkTriggerFired.trigger_id` accepts any string ID, even if no authored trigger uses it.
- [`ActivateQuest`][osrlib.crawl.commands.ActivateQuest], [`RevealObjective`][osrlib.crawl.commands.RevealObjective], [`CompleteObjective`][osrlib.crawl.commands.CompleteObjective], [`CompleteQuest`][osrlib.crawl.commands.CompleteQuest], and [`FailQuest`][osrlib.crawl.commands.FailQuest]: advance quest progress in `session.quests`. Because [`PlayerView`][osrlib.crawl.views.PlayerView] reads display names and offer text from the adventure's [`QuestSpec`][osrlib.crawl.quests.QuestSpec] definitions, these commands validate `quest_id` and `objective_id` against the adventure (`session.command.unknown_quest`, `session.command.unknown_objective`) and reject out-of-order state transitions (`session.command.quest_state`). `CompleteQuest` and `FailQuest` require the quest to be active. `CompleteQuest` doesn't verify the quest's completion rule, and it pays the quest's rewards only with `grant_rewards=True`. `Interpreter` checks the completion rule first and issues the reward commands afterward. `FailQuest` makes the quest [failed for good](gates-triggers-quests.md#when-a-quest-fails), with no rewards.

## The complete program

```python
from pydantic import ValidationError

from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.events import Visibility
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import AddJournalEntry, EnterDungeon, MoveParty, SessionMode, parse_command
from osrlib.crawl.dungeon import Direction, DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.events import parse_any_event, player_copy
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message

rules = Ruleset()
creation = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
hero = create_character(
    name="Hild",
    class_id="fighter",
    alignment=Alignment.LAWFUL,
    ruleset=rules,
    stream=creation,
)
party = Party(members=[hero.character])

crypt = DungeonSpec(
    id="crypt",
    name="The Old Crypt",
    levels=(
        LevelSpec(
            number=1,
            width=2,
            height=1,
            entrance=(0, 0),
            edges={"1,0:west": Edge(kind=EdgeKind.OPEN)},
        ),
    ),
)
town = TownSpec(name="Startingdale", travel_turns={"crypt": 1})
adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,))

session = GameSession.new(party, adventure, seed=7)
session.execute(EnterDungeon(dungeon_id="crypt"))
assert session.mode is SessionMode.EXPLORING

moved = session.execute(MoveParty(direction=Direction.EAST))
assert moved.accepted
assert moved.events[0].code == "exploration.party.moved"
copies = [player_copy(event) for event in moved.events]
lines = [format_message(copy) for copy in copies if copy is not None]
assert lines == ["The party moves to (1, 0), facing east."]

rounds_before = session.clock.rounds
log_len = len(session.event_log)

blocked = session.execute(EnterDungeon(dungeon_id="crypt"))  # already exploring
assert blocked.accepted is False
assert blocked.rejections[0].code == "session.command.wrong_mode"
assert session.clock.rounds == rounds_before
assert len(session.event_log) == log_len

# Each command declares its legal modes as data - MoveParty works only while exploring.
assert MoveParty.allowed_modes == frozenset({SessionMode.EXPLORING})

# Commands and events round-trip through their wire discriminator; unknown types parse to None.
move_payload = MoveParty(direction=Direction.EAST).model_dump(mode="json")
assert parse_command(move_payload) == MoveParty(direction=Direction.EAST)
assert parse_command({"command_type": "some_future_command"}) is None

event_payload = moved.events[0].model_dump(mode="json")
assert parse_any_event(event_payload) == moved.events[0]
assert parse_any_event({"event_type": "some_future_event", "code": "x.y"}) is None

# A malformed payload of a *known* type is a broken API contract: it raises, never rejects.
try:
    parse_command({"command_type": "move_party"})  # missing the required 'direction'
except ContentValidationError:
    pass
else:
    raise AssertionError("expected ContentValidationError")

# 100d100 can roll 10,000, and a span of turns is at most 28 days. 1d7 has a die osrlib doesn't roll.
refusals = []
for n_dice in ("100d100", "1d7"):
    try:
        parse_command({"command_type": "advance_time", "n_dice": n_dice, "unit": "turn"})
    except ContentValidationError as error:
        assert isinstance(error.__cause__, ValidationError)
        refusals.extend(error.__cause__.errors())
print([(refusal["type"], refusal["loc"]) for refusal in refusals])
# [('dice_out_of_range', ('advance_time', 'n_dice')), ('dice_invalid', ('advance_time', 'n_dice'))]
print(refusals[0]["ctx"])
# {'highest': 10000, 'limit': 4032, 'minimum': 1}

# The source stamp annotates the log and changes nothing about execution.
session.execute(AddJournalEntry(text="The lever grinds.", source="trigger:lever-east"))
assert session.command_log[-1].source == "trigger:lever-east"
assert session.view(Visibility.PLAYER).journal[-1].text == "The lever grinds."
```

## Where next

- [Views and visibility](views-and-visibility.md) - player and referee snapshots built from session state.
- [Listeners and flags](listeners-and-flags.md) - registering listeners that run after accepted commands.
- [Retainers and companions](retainers-and-companions.md) - the commands that hire, pay, and control retainers and companions.
- [Determinism, saves, and replay](determinism-saves-replay.md) - saving a game and replaying it from a save or a separate command log.
- [Carrying a party between adventures](carrying-a-party.md) - ending a game and sending the first command in the next one.
- [The FastAPI pattern](../front-ends/fastapi-pattern.md) - mapping rejections and `osrlib.errors` exceptions to HTTP responses.

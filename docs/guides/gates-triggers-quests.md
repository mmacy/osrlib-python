# Gates, triggers, and quests

Author conditional doors, reactive dungeon events, and quests as declarative data on an [`Adventure`][osrlib.crawl.adventure.Adventure]:

- **Gates** ([`GateSpec`][osrlib.crawl.gates.GateSpec]) block a door, a level transition, or the use of a feature until a condition is met.
- **Triggers** ([`TriggerSpec`][osrlib.crawl.triggers.TriggerSpec]) match emitted events and execute referee commands in response.
- **Quests** ([`QuestSpec`][osrlib.crawl.quests.QuestSpec]) track objectives, issue rewards, can fail, and optionally conclude the adventure in `victory`.

Gates run automatically when the party opens a door, uses a transition, or works a feature (see [Building an adventure](../getting-started/building-an-adventure.md#the-grid-and-its-edges) for dungeon geometry). Triggers and quests run only when you register [`Interpreter`][osrlib.crawl.interpreter.Interpreter] on the session (see [Listeners and flags](listeners-and-flags.md)).

## Gating a door or a stair

Set `requires` on a [`DoorSpec`][osrlib.crawl.dungeon.DoorSpec] or [`TransitionSpec`][osrlib.crawl.dungeon.TransitionSpec] to a [`GateSpec`][osrlib.crawl.gates.GateSpec] to guard that passage with a condition and optional [`NarrativeBlock`][osrlib.crawl.narrative.NarrativeBlock] text. A feature's use takes a gate in the same field, as [Pulling a lever](#pulling-a-lever) shows.

```{.python .no-run}
sentinel = GateSpec(
    condition=HasItemCondition(item_id="brass_key"),
    narrative=NarrativeBlock(
        refusal="The bronze sentinel folds its arms. Brass, it says. Brass or nothing.",
        success="The brass key turns in the sentinel's palm and the door swings wide.",
    ),
)
gated_door = Edge(kind=EdgeKind.DOOR, door=DoorSpec(requires=sentinel))
```

The engine evaluates the gate's condition against live session state each time the party attempts to open a closed door (`OpenDoor`) or cross a transition. If the party drops or sells a required key, the gate blocks them again the next time the door is closed and opened. These are the condition types:

- [`HasItemCondition`][osrlib.crawl.gates.HasItemCondition]: checks whether any party member carries or equips an item matching `item_id` (resolved against the equipment catalog, bundled `Adventure.items`, or the magic-item catalog, see [authoring custom content](authoring-custom-content.md)), or carries the gem or piece of jewellery whose authored id, a [`ValuableSpec.id`][osrlib.crawl.dungeon.ValuableSpec.id] or a [`GrantValuable.id`][osrlib.crawl.commands.GrantValuable.id], is `item_id`. Setting `consumes=True` turns the gate into a toll: each time `OpenDoor` opens the closed door (or the party crosses the gated transition), the engine removes one matching item from the first carrying member in marching order and emits [`ItemConsumedEvent`][osrlib.crawl.events.ItemConsumedEvent] before the door or arrival event (walking through an already-open door consumes nothing, whereas closing and reopening the door consumes another item). A gate takes no coins. To charge a coin toll, see [Taking a toll at a door](#taking-a-toll-at-a-door).
- [`FlagEqualsCondition`][osrlib.crawl.gates.FlagEqualsCondition] checks whether the [flag](#share-a-flag-between-adventures) named by `key` strictly equals `value`. Set it with [`SetFlag`][osrlib.crawl.commands.SetFlag]. Missing keys never match `False`, and `True` does not match `1`.
- [`EffectActiveCondition`][osrlib.crawl.gates.EffectActiveCondition]: checks whether any party member currently has an active effect of the specified kind (useful when an item or spell must be active rather than in a pack).
- [`FlagAtLeastCondition`][osrlib.crawl.gates.FlagAtLeastCondition] checks whether the [flag](#share-a-flag-between-adventures) named by `key` is an `int` of at least `value`. A missing key, a string, and a `bool` never satisfy it. Use it to test a count that [`IncrementFlag`][osrlib.crawl.commands.IncrementFlag] keeps, as [Counting with a flag](#counting-with-a-flag) shows.
- [`TimeOfDayCondition`][osrlib.crawl.gates.TimeOfDayCondition]: checks whether it's day or night, with `period` set to `"day"` or `"night"`. Day runs from the adventure's [`dawn_hour`][osrlib.crawl.adventure.Adventure.dawn_hour] up to its [`dusk_hour`][osrlib.crawl.adventure.Adventure.dusk_hour], 6 and 18 by default, and the party's first adventure sets the clock's [`start_hour`][osrlib.crawl.adventure.Adventure.start_hour], 8 by default. Use it for a gate that shuts at dusk, a trigger that fires only after dark, or a keyed encounter whose monsters are home only by night.
- [`KeyedGroupCondition`][osrlib.crawl.gates.KeyedGroupCondition]: checks the monsters keyed to an area (`dungeon_id`, `level_number`, and `area_id`), with `state` set to `"calm"`, `"present"`, or `"gone"`. A group is calm while it's indifferent or friendly, present while any of it still stands, met or not, and gone once the area is resolved. A calm group is present too. Use it for a guard who opens the gate only to friends, or a room that reads differently once its monsters are gone. `validate_adventure` reports a condition that names an area with no keyed encounter.
- [`PartyCoinCondition`][osrlib.crawl.gates.PartyCoinCondition]: checks whether the coins the party can spend are worth at least `value_cp` copper pieces. It takes nothing.
- [`MemberCondition`][osrlib.crawl.gates.MemberCondition]: checks whether one living member matches every field you set of `class_id`, `min_level`, `alignment`, and `character_ref`, the id of a character in the adventure's [`characters`][osrlib.crawl.adventure.Adventure.characters].
- [`AnyOfCondition`][osrlib.crawl.gates.AnyOfCondition]: holds when at least one of the conditions in its `conditions` does. It can't contain another `AnyOfCondition`, or a `HasItemCondition` with `consumes=True`.

To require several things at once, set [`GateSpec.conditions`][osrlib.crawl.gates.GateSpec.conditions] to a tuple of conditions in place of `condition`. The gate opens only when all of them hold, and it takes one item for each that sets `consumes=True`.

Every condition takes `negate=True`, which makes it hold exactly when it would otherwise fail. A negated `FlagEqualsCondition` holds while the flag is unset, so a gate can stay open until a trigger writes the flag, and a negated `HasItemCondition` refuses a party that carries the item. A negated `HasItemCondition` can't set `consumes=True`, because the party can't pay a toll with an item nobody carries, and the document fails to load.

When a gate's condition fails, `execute` rejects the command with `exploration.door.gate_refused`, `exploration.transition.gate_refused`, or `exploration.feature.gate_refused`, includes `narrative.refusal` in `Rejection.params`, and consumes no RNG draws, time, or items.

Locks and gates operate independently on a door:

- On a door that is both locked and gated, the engine checks the gate first (`exploration.door.gate_refused`) and the lock last (`exploration.door.locked`), so a gate refusal, a stuck door or a hold never shows the players whether the door has a lock. Picking the lock with [`PickLock`][osrlib.crawl.commands.PickLock] clears only the lock, leaving the gate check active.
- A `has_item` gate on a locked door isn't a key. To write a key that opens the lock, set [`DoorSpec.key_item_id`][osrlib.crawl.dungeon.DoorSpec.key_item_id] on the locked door. While any member carries that item, a dead member included, as for a gate's item, `OpenDoor` and [`ForceDoor`][osrlib.crawl.commands.ForceDoor] pass the ordinary lock check. When the key turns, the command unlocks the door and emits `exploration.door.unlocked` before the door's other event, naming the member who carries the key, or, when that member can't act, the first member in marching order who can. The key takes no extra time and isn't consumed, and the door stays unlocked after it shuts. A thief's pick opens the lock without the key, and the gate still applies after the key has turned. The player view never names the key, so the party learns which door it opens by trying it.
- A *knock* at a gated door is checked against the gate too, and a gate the party doesn't meet refuses the cast with `exploration.door.gate_refused` before the spell is spent. A *knock* that opens a gated door pays its toll, as `OpenDoor` does.
- Gates are checked only while a door is closed. Opening a gated door with [`SetDoorState`][osrlib.crawl.commands.SetDoorState] lets the party pass freely until the door closes again. To raise a portcullis when the party pulls a lever, give the lever a use, and fire a trigger with a `SetDoorState` consequence when the party uses it, as [Pulling a lever](#pulling-a-lever) shows.

### Gate narrative beats and narrator lookup

A [`NarrativeBlock`][osrlib.crawl.narrative.NarrativeBlock] stores authored text strings called *beats*. On a gate, the engine uses `refusal` (returned in `Rejection.params`) and `success` (attached to [`DoorEvent`][osrlib.crawl.events.DoorEvent], [`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent] for cross-level or cross-dungeon transitions, [`PartyMovedEvent`][osrlib.crawl.events.PartyMovedEvent] for same-level transitions, or [`FeatureUsedEvent`][osrlib.crawl.events.FeatureUsedEvent] for a feature's use). [`format_message`][osrlib.messages.format_message] appends `success` after its default English message. osrlib ignores `journal` on a gate's `NarrativeBlock` (use [a trigger](#scripting-the-dungeon-with-triggers) to add a journal entry when a door opens), and `PlayerView` never exposes gate definitions or their narrative blocks.

If you build an LLM narrator that reads `NarrativeBlock.guidance` alongside a gate's `success` event, map the event back to the gated spec in `session.adventure`:

- **Doors**: read the cell and direction directly from `DoorEvent`.
- **Cross-level or cross-dungeon transitions**: read the origin cell from `LocationEnteredEvent.transition_ref`.
- **Same-level transitions**: `PartyMovedEvent` has no `transition_ref`, so look up the transition on the cell the party occupied *before* the command ran.
- **Passages**: pass the pre-command cell and the [`MoveParty`][osrlib.crawl.commands.MoveParty] direction to [`LevelSpec.passage_at`][osrlib.crawl.dungeon.LevelSpec.passage_at].
- **Features**: read `dungeon_id`, `level_number`, `feature_id`, and `use_id` from `FeatureUsedEvent`.

## Scripting the dungeon with triggers

Add [`TriggerSpec`][osrlib.crawl.triggers.TriggerSpec] entries to `Adventure.triggers` to run referee commands automatically when an event matches (for example, setting a flag and writing a journal entry when the party picks up a key):

```{.python .no-run}
sentinel_wakes = TriggerSpec(
    id="sentinel-wakes",
    when=ItemAcquiredPattern(item_id="brass_key"),
    consequences=(SetFlag(key="barrow.key_found", value=True),),
    narrative=NarrativeBlock(
        fired="The sentinel's head turns a few degrees, and stops.",
        journal="The brass key is ours. Something in the barrow noticed.",
    ),
)
```

Register [`Interpreter`][osrlib.crawl.interpreter.Interpreter] after creating the session (and again after calling `load_game`) so triggers and quests evaluate after each accepted command:

```{.python .no-run}
session = GameSession.new(Party(members=[hero.character]), adventure, seed=11)
session.register_listener(Interpreter(session))
```

Give a trigger a `name` to label it for the referee, such as `"The sentinel notices the key"`. A referee tool can show the name in place of the `id`, and the name reaches the referee-only `TriggerFiredEvent` and never the players. The narrative's `speaker` is different: the players see it with the trigger's `journal` line.

When multiple triggers in `Adventure.triggers` match the same event, `Interpreter` fires them in document order. By default, each trigger fires at most once per session (tracked in `session.fired_triggers` across saves and replays). Set `repeatable=True` to fire on every match.

### Patterns and conditions

Set `TriggerSpec.when` to one of the event patterns:

- [`AreaEnteredPattern`][osrlib.crawl.triggers.AreaEnteredPattern]: matches when the party enters a keyed area (`dungeon_id`, `level_number`, and `area_id`).
- [`LevelEnteredPattern`][osrlib.crawl.triggers.LevelEnteredPattern]: matches when the party arrives on a dungeon level via stairs, from town, or from the road.
- [`DungeonEnteredPattern`][osrlib.crawl.triggers.DungeonEnteredPattern] and [`TownEnteredPattern`][osrlib.crawl.triggers.TownEnteredPattern]: match dungeon entry (`dungeon_id`) or town entry. On a map, `TownEnteredPattern()` matches the home town. Use `TownEnteredPattern(town_id="bell")` for Bell.
- [`HexEnteredPattern`][osrlib.crawl.triggers.HexEnteredPattern] matches [arrival on a hex](#reaching-a-hex), even if the party never enters the town or dungeon there.
- [`FeatureUsedPattern`][osrlib.crawl.triggers.FeatureUsedPattern]: matches when the party works a feature (`dungeon_id`, `level_number`, and `feature_id`) with [`UseFeature`][osrlib.crawl.commands.UseFeature], with an optional `use_id` for one act of a feature that offers several. Leave out `dungeon_id` and `level_number` for a town feature. Set `town_id` for another town or omit it for home. See [Pulling a lever](#pulling-a-lever), [Offering several acts](#offering-several-acts), and [An act in town](#an-act-in-town).
- [`ItemAcquiredPattern`][osrlib.crawl.triggers.ItemAcquiredPattern]: matches when a member acquires an item matching `item_id` from a cache, a pile, a purchase, or `GrantItem`, or takes or is granted the valuable whose authored id (`ValuableSpec.id` or `GrantValuable.id`) is `item_id`. An item one member gives another doesn't match.
- [`TreasureSoldPattern`][osrlib.crawl.triggers.TreasureSoldPattern]: matches when the party sells the valuable whose authored id (`ValuableSpec.id` or `GrantValuable.id`) is `item_id` in town. See [Selling a quest object](#selling-a-quest-object).
- [`MonsterDefeatedPattern`][osrlib.crawl.triggers.MonsterDefeatedPattern]: matches when a monster of `template_id` is slain or routed. A monster that fled the battle, and an undead monster that a cleric turned, counts as routed. Set `outcome="slain"` to match only a kill, or `outcome="routed"` to match only a monster that fled or was turned. Because the engine emits defeat events when combat ends, this pattern fires at the end of the battle rather than mid-round.
- [`FlagSetPattern`][osrlib.crawl.triggers.FlagSetPattern]: matches a write of `key` by [`SetFlag`][osrlib.crawl.commands.SetFlag], [`IncrementFlag`][osrlib.crawl.commands.IncrementFlag], or [`RollFlag`][osrlib.crawl.commands.RollFlag] (and `value`, or any value when `value=None`).
- [`DawnDuskPattern`][osrlib.crawl.triggers.DawnDuskPattern]: matches dawn or dusk (`moment="dawn"` or `moment="dusk"`), wherever the party is. See [Dawn and dusk](#dawn-and-dusk).
- [`TimeElapsedPattern`][osrlib.crawl.triggers.TimeElapsedPattern]: matches the clock reaching `turns` turns after the start of the adventure, or after the most recent write of `since_flag`, wherever the party is. With `repeats=True`, it matches every `turns` turns. See [After a number of turns](#after-a-number-of-turns).
- [`EncounterStartedPattern`][osrlib.crawl.triggers.EncounterStartedPattern]: matches an encounter opening, however it opened: a keyed area, a wandering check, or a `SpawnMonsters` or `SpawnNpcParty`. Use a trigger that fires once for the line the players read on first meeting a creature.
- [`ParleyAnsweredPattern`][osrlib.crawl.triggers.ParleyAnsweredPattern]: matches the monsters answering a [`Parley`][osrlib.crawl.commands.Parley], with an optional `stance` for the answer. A group whose stance is fixed answers too, with the stance it keeps. It's the pattern for "the party talked and the creatures are friendly". See [Talking past a group](#talking-past-a-group).
- [`StanceChangedPattern`][osrlib.crawl.triggers.StanceChangedPattern]: matches the monsters' stance changing, with an optional `stance` and `cause` (`"opened"`, `"parley"`, `"reroll"`, `"turn_failed"`, or `"attacked"`). Without a `cause`, it also matches the stance an encounter opens with.
- [`EncounterEndedPattern`][osrlib.crawl.triggers.EncounterEndedPattern]: matches an encounter ending, with an optional `outcome`, such as a journal line when the party backs away from a group with `outcome="evaded"`.
- [`MemberJoinedPattern`][osrlib.crawl.triggers.MemberJoinedPattern]: matches a member joining the party, with an optional `character_ref` for a character in the adventure's `characters` and an optional `kind` (`"player_character"`, `"retainer"`, or `"companion"`). A return with [`Rejoin`][osrlib.crawl.commands.Rejoin] or [`CarryOn`][osrlib.crawl.commands.CarryOn] never matches, even for a repeatable trigger. See [People who join the party](#people-who-join-the-party).
- [`MemberLeftPattern`][osrlib.crawl.triggers.MemberLeftPattern]: matches a member leaving the party, with an optional `character_ref` and an optional `reason`: `"left"` for a companion's [`LeaveParty`][osrlib.crawl.commands.LeaveParty], `"removed"` for a referee's [`RemoveMember`][osrlib.crawl.commands.RemoveMember], `"deserted"` for a retainer who fled after a failed loyalty check, `"quit"` for a retainer who failed the check after an adventure, `"dismissed"` for a retainer let go with [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer], and `"left_behind"` or `"retired"` for a fallen member or a living player character taken out with [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind]. `CarryOn` also reports `"left_behind"` for each member of the fallen party. The pattern matches every departure that meets its filters. If a character rejoins and leaves again, a repeatable trigger can fire again for that same character.
- [`MemberDiedPattern`][osrlib.crawl.triggers.MemberDiedPattern]: matches the death of a party member, with an optional `character_ref`. It doesn't match the death of a monster or of an NPC adventurer.

Each encounter pattern takes an optional `template_id`, which matches when the encounter holds a creature of that template: a monster id from the monster catalog, or `npc:<class_id>`, such as `"npc:fighter"`, for an NPC adventurer. A creature disguised as another matches by its own template.

A referee's [`PlaceParty`][osrlib.crawl.commands.PlaceParty] matches the entry patterns only when it crosses into what they name, as a walk does. A placement to another cell of the level the party is on matches no level or dungeon pattern, a placement to another level of the same dungeon matches the level pattern and not the dungeon pattern, and a placement in town while the party is in town matches nothing. A placement into an area the party wasn't in matches `AreaEnteredPattern`, but it opens no keyed encounter.

Add optional `conditions` using the same condition classes as [gates](#gating-a-door-or-a-stair) (`HasItemCondition`, `FlagEqualsCondition`, `EffectActiveCondition`, `FlagAtLeastCondition`, `TimeOfDayCondition`, `KeyedGroupCondition`, `PartyCoinCondition`, `MemberCondition`, `TrapStateCondition`, and `AnyOfCondition`, each with an optional `negate`) to require live state checks at the moment `when` matches. All of them have to hold. For a state where either of two things is enough, use one `AnyOfCondition`. Trigger conditions cannot set `consumes=True`. A trigger has one pattern, so to fire on either of two events, write one trigger for each.

### Reaching a hex

To complete a survey when the party reaches Crow Tor, use the hex address. To require the party to go inside the mine, use `DungeonEnteredPattern` instead.

```python
from osrlib.crawl.quests import ObjectiveSpec, TriggerClause
from osrlib.crawl.triggers import HexEnteredPattern

reach_tor = ObjectiveSpec(id="survey", when=TriggerClause(pattern=HexEnteredPattern(at="0401")))
```

Use the same pattern in `TriggerSpec.when`. Validation requires a [map](settings-and-hex-maps.md) and a hex on dry land. The pattern matches [`HexReachedEvent`][osrlib.crawl.events.HexReachedEvent] at the true address when the party marches there, emerges from a dungeon there, or a referee moves it onto a different wilderness hex. Setting out from town leaves the party on the same hex and doesn't match.

**Naming the hex in a pattern restores a lost party's bearings on arrival.** This happens even if a condition fails or a one-time trigger has already fired. Use a pattern here only if you're willing to reveal the location on every arrival.

### Firing on a chance

Set `chance_in_six` on a trigger, from 1 to 5, for a module's "1 in 6 chance each time the party enters that the creature is here". Each time the trigger would otherwise fire, the interpreter rolls a d6, and the trigger fires on a roll equal to or under the chance. Leave it unset for a trigger that fires every time. A document with a chance outside 1 to 5 fails validation when it loads.

```{.python .no-run}
lurker = TriggerSpec(
    id="lurker-home",
    when=AreaEnteredPattern(dungeon_id="barrow", level_number=1, area_id="den"),
    repeatable=True,
    chance_in_six=1,
    consequences=(SpawnMonsters(template_id="ghoul", count_fixed=1, distance_feet=20),),
)
```

The roll comes last. The interpreter rolls only when the pattern matches, the trigger hasn't fired or is `repeatable`, every condition holds, and the depth limit lets it act, so a match that fails any of those draws nothing. A roll above the chance leaves the trigger unfired and records no note, so a trigger that fires once can still fire on a later match. Add `repeatable=True` when the chance applies to every visit, as above, and leave it off for something that happens once, on the first visit whose roll succeeds.

The interpreter rolls by executing [`RollDice`][osrlib.crawl.commands.RollDice] with `"1d6"` and `source="trigger:{id}"`, before `MarkTriggerFired`. The roll draws from [`ADJUDICATION_STREAM`][osrlib.crawl.session.ADJUDICATION_STREAM], and the command log records it, so a replay draws the same. The referee sees the roll in a `DiceRolledEvent`, followed by the trigger's `TriggerFiredEvent` when it succeeds. The players never see the chance or the roll, only what the consequences show. A trigger without a chance draws nothing, so an adventure that sets no chance plays draw for draw as it did before the field existed.

### Share a flag between adventures

Use [`AdventurePlacement.flags`][osrlib.crawl.adventure.AdventurePlacement.flags] to let adventures on the same map react to each other. Map each local flag name to a distinct setting flag name. Two flags with the same spelling stay independent unless you pair them.

In [the Ashvale campaign](campaigns.md#walk-from-alder-to-bell), the referee records the party's signal with `SetFlag(key="beacon_lit", value=True)`. A trigger can issue the same command. Each author uses the name defined for their part of the game.

| Where you test the flag | Key | How the placement connects it |
| --- | --- | --- |
| *The River Watch* | `beacon_lit` | `flags={"beacon_lit": "bell_warned"}` |
| Bell's town description | `bell_warned` | The town belongs to the setting and reads its flags directly. |
| *The Siege* | `alarm` | `flags={"alarm": "bell_warned"}` |

Use the setting's keys for town descriptions and for the descriptions, visibility, uses, and gates of features the setting supplies. Features the adventure adds to its home town use the adventure's keys. If both define a feature with the same ID there, the adventure's feature takes precedence.

Each time you open an adventure, the game copies each paired flag's current value and last write round from the setting. If the setting flag is unset, the game clears any old local value and round. Opening the adventure emits no [`FlagSetEvent`][osrlib.crawl.events.FlagSetEvent]. To react to an earlier write, test the flag as a condition.

During play, `SetFlag`, `IncrementFlag`, and `RollFlag` update both flags at the same round and emit one `FlagSetEvent` with the local flag name.

### Dawn and dusk

A [`DawnDuskPattern`][osrlib.crawl.triggers.DawnDuskPattern] matches the moment the clock reaches the adventure's [`dawn_hour`][osrlib.crawl.adventure.Adventure.dawn_hour] or [`dusk_hour`][osrlib.crawl.adventure.Adventure.dusk_hour], in town, underground, or on a level open to the sky. Use it for a gate that shuts at nightfall, by setting a flag the gate reads, or for a creature that leaves its lair at dusk:

```{.python .no-run}
nightfall = TriggerSpec(
    id="gates-shut",
    when=DawnDuskPattern(moment="dusk"),
    repeatable=True,
    consequences=(SetFlag(key="town.gates", value="shut"),),
)
```

The session emits a referee-visible [`DawnDuskEvent`][osrlib.crawl.events.DawnDuskEvent] at each dawn and dusk during play, and the pattern matches that event. A [return visit](#marks-missed-while-the-party-is-away) reports only the latest of each. The players learn of the change from a player [`LightEvent`][osrlib.crawl.events.LightEvent] only while the party stands on a level whose `light` is `"open_sky"`, and from the hour in the player view. A party underground learns nothing from the trigger beyond what its consequences show, so give the trigger a `journal` line only when the party would notice the change.

The interpreter reads a command's events after the command is done, so a dawn or dusk trigger fires after everything else the command did, such as the whole of a day's rest. A command that passes several dawns and dusks, such as a long rest, a trip to town, or an `AdvanceTime`, has one event for each in the order they came. A repeatable trigger fires once for each, and a trigger that fires once fires on the first. The conditions are checked against the state at the end of the command, so a `TimeOfDayCondition` reads the hour the command ended at, not the hour of the dawn or dusk. A dawn or dusk trigger can have a `chance_in_six`, and the interpreter rolls it for each matching event.

A dawn trigger whose consequence advances the clock past another dawn matches its own consequence's event, one level deeper each time, and stops at the depth limit that [When a consequence fails](#when-a-consequence-fails) describes. With dawn at hour 0 and dusk at hour 24, the day has neither, and a trigger or quest clause with a `DawnDuskPattern` fails validation when the document loads.

### After a number of turns

Use the turn count to decide when a rival party breaks through a wall, water rises, or a ritual ends. A [`TimeElapsedPattern`][osrlib.crawl.triggers.TimeElapsedPattern] matches the moment the clock reaches the end of a count. With `turns` alone, the count runs from [`AdventureState.opened_round`][osrlib.crawl.states.AdventureState.opened_round]. If the party starts this adventure at round 180, a one-turn trigger first fires at round 240. With `since_flag`, it runs from the most recent write of that flag by `SetFlag`, `IncrementFlag`, or [`RollFlag`][osrlib.crawl.commands.RollFlag], whatever value was written, so one trigger can start another's count. A flag that is never written starts no count.

For "the workers break through 6 turns after the party arrives", a trigger that fires once on the party entering the mine sets a flag, and a second trigger counts from it:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EnterDungeon, Rest, SetFlag
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec, WanderingSpec
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import DungeonEnteredPattern, TimeElapsedPattern, TriggerSpec

workers_start = TriggerSpec(
    id="workers-start",
    when=DungeonEnteredPattern(dungeon_id="mine"),
    consequences=(SetFlag(key="mine.workers", value="digging"),),
)
wall_breached = TriggerSpec(
    id="wall-breached",
    when=TimeElapsedPattern(turns=6, since_flag="mine.workers"),
    consequences=(SetFlag(key="mine.wall", value="breached"),),
    narrative=NarrativeBlock(journal="From the east comes the crash of falling stone."),
)
level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), wandering=WanderingSpec(chance_in_six=0))
adventure = Adventure(
    name="The Old Mine",
    town=TownSpec(name="Startingdale", travel_turns={"mine": 2}),
    dungeons=(DungeonSpec(id="mine", name="The Old Mine", levels=(level,)),),
    triggers=(workers_start, wall_breached),
)

rules = Ruleset()
creation = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
hero = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=creation)
session = GameSession.new(Party(members=[hero.character]), adventure, seed=7)
session.register_listener(Interpreter(session))

# The trip takes 2 turns, so the party arrives at round 120 and the count runs from there.
session.execute(EnterDungeon(dungeon_id="mine"))
assert session.flag_rounds == {"mine.workers": 120}
for _ in range(5):
    session.execute(Rest(kind="turn"))
assert "mine.wall" not in session.flags

# The sixth turn after the arrival ends at round 480, the mark.
result = session.execute(Rest(kind="turn"))
elapsed = [event for event in result.events if event.code == "session.time.elapsed"]
assert [(event.since_flag, event.rounds_total) for event in elapsed] == [("mine.workers", 480)]
assert session.flags["mine.wall"] == "breached"
assert session.journal[-1].text == "From the east comes the crash of falling stone."
```

[`GameSession.flag_rounds`][osrlib.crawl.session.GameSession.flag_rounds] records the round of each flag's write, and the referee view shows it as [`RefereeView.flag_rounds`][osrlib.crawl.views.RefereeView.flag_rounds]. Writing the flag again moves the mark, so a count that hasn't ended starts over, and a count that has ended runs again.

For something that happens every few turns, set `repeats=True`. The pattern then has a mark every `turns` turns after the start of the adventure or the flag's write, and a `repeatable` trigger fires at each one. A trigger that fires once fires at the first mark it matches, whatever `repeats` says. Here the water rises every 3 turns once the sluice is opened, and writing `mine.sluice` again restarts the series from that write:

```{.python .no-run}
water_rises = TriggerSpec(
    id="water-rises",
    when=TimeElapsedPattern(turns=3, since_flag="mine.sluice", repeats=True),
    repeatable=True,
    consequences=(IncrementFlag(key="mine.water"),),
)
```

Each event carries `occurrence`, which mark of the series it is, 1 for the first. A pattern without `repeats` matches only the first, so a single-mark trigger and a repeating trigger can share a count.

During play, the game emits a referee-visible [`TimeElapsedEvent`][osrlib.crawl.events.TimeElapsedEvent] at each mark, and the pattern matches that event. It emits one only for the `turns` and `since_flag` pairs that the adventure's triggers and quest clauses name, so two triggers with the same pair share one event and both fire on it. The event comes wherever time passes: in town, on the road, underground, in a battle round, and in `game_over`, `victory`, or `left`, where a referee's `AdvanceTime` still moves the clock. A command that passes several marks, such as a long rest or a trip to town, has one event for each, in the order of their rounds, after the dawn or dusk of the same round.

The interpreter reads a command's events after the command is done, so a trigger fires after everything else the command did, and its conditions are checked against the state at the end of the command. A trigger's consequences run as commands of their own, so a flag that a trigger writes starts its count at the round the command that fired the trigger ended on. A repeating count's marks don't depend on when its trigger fires, so a night's rest over a 6-turn series passes all eight of its marks, and a repeatable trigger fires eight times after the rest.

`turns` is a whole number from 1 to 4,032, 28 days, the most one `AdvanceTime` passes. A save records the flag rounds, and a save without them loads with none, so a flag it already holds starts no count until it's written again. Nothing checks that the adventure writes a `since_flag`, as nothing checks the key of a `FlagSetPattern`.

### Marks missed while the party is away

A timer on a [shared flag](#share-a-flag-between-adventures) uses the most recent write across adventures. If a second adventure writes the flag at round 13, a one-turn timer in the first adventure is due at round 73, even if the party is still away. Use the first adventure's local name in `since_flag`.

If the party first opens that adventure at round 90, register the interpreter before advancing time. The first command that moves the clock reports the missed mark at round 73. Later visits won't report it again. As on a return, a repeating timer reports only its latest missed mark.

When the party [returns to an adventure](campaigns.md#return-to-an-adventure), register the [`Interpreter`][osrlib.crawl.interpreter.Interpreter] before sending [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure]. The count still starts at the adventure's first opening or the last write of `since_flag`. The game reports marks after the round the party left through the round it returned, in chronological order. It includes only the latest missed dawn and the latest missed dusk.

Suppose the party leaves after turn 8 and returns after turn 40. Two patterns count 12 turns from the start of the adventure. Each matches one event on return, even if both triggers are repeatable.

| Pattern | Turn reported | `occurrence` | [`missed_for`][osrlib.crawl.events.TimeElapsedEvent.missed_for] |
| --- | --- | --- | --- |
| `TimeElapsedPattern(turns=12)` | 12 | 1 | `"once"` |
| `TimeElapsedPattern(turns=12, repeats=True)` | 36 | 3 | `"repeating"` |

The one-time pattern gets its first mark only if the party missed it. The repeating pattern gets only its latest missed mark, so a trigger that increments a flag once per day can't count days spent elsewhere. Even if both marks fall on the same round, `missed_for` keeps each pattern from matching the other's event. During ordinary play `missed_for` is `None`, and the next repeating mark in this example falls at turn 48.

Only the referee sees missed marks. The interpreter checks conditions at the end of the command that reports them. To announce a change in town, put the news in the trigger's [`narrative.journal`][osrlib.crawl.narrative.NarrativeBlock.journal]. For a discovery in the dungeon, set a flag and let a later trigger reveal the news when the party enters the area.

### Counting with a flag

To make something happen after several events, such as when the party destroys all eight skeletons in a crypt, count the events in a flag. A repeatable trigger adds one to the flag with [`IncrementFlag`][osrlib.crawl.commands.IncrementFlag] on each defeat, and a second trigger watches the flag's writes and fires once the count reaches eight:

```{.python .no-run}
count_skeletons = TriggerSpec(
    id="count-skeletons",
    when=MonsterDefeatedPattern(template_id="skeleton", outcome="slain"),
    repeatable=True,
    consequences=(IncrementFlag(key="crypt.skeletons_destroyed"),),
)
crypt_cleansed = TriggerSpec(
    id="crypt-cleansed",
    when=FlagSetPattern(key="crypt.skeletons_destroyed"),
    conditions=(FlagAtLeastCondition(key="crypt.skeletons_destroyed", value=8),),
    consequences=(SetFlag(key="crypt.cleansed", value=True),),
    narrative=NarrativeBlock(journal="The last of the crypt's dead lies still."),
)
```

`IncrementFlag` treats a flag that was never written as 0, so the first defeat stores 1. Each increment emits a [`FlagSetEvent`][osrlib.crawl.events.FlagSetEvent] with the new count, which is what `crypt-cleansed` matches. A battle that destroys several skeletons ends with one `MonsterDefeatedEvent` for each, so the count goes up once for each skeleton, and `crypt-cleansed` fires on the write that reaches eight. With `outcome="slain"`, a skeleton that a cleric turned doesn't count, because it isn't destroyed. A quest objective can test the same count: give its `TriggerClause` the `FlagSetPattern` and the `FlagAtLeastCondition`.

`IncrementFlag` refuses a flag that holds a string or a `bool` with `session.command.flag_not_a_count`, and the interpreter drops that consequence with a note, so give a counter its own key.

### Talking past a group

With a referee, a party that talks a group round hears what the creatures say, takes what they offer, and walks on when the referee ends the meeting. With no referee, a trigger does all three. Match the friendly answer with a `ParleyAnsweredPattern`, and give the trigger an [`EndEncounter`][osrlib.crawl.commands.EndEncounter] with `outcome="parley"` and `resolve_area=True`, so the group no longer stands in the party's way or guards the room's caches. Here a party meets three gnomes in their den and talks them into lending it a lantern:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EndEncounter, EnterDungeon, GrantItem, MoveParty, Parley, SessionMode, SetFlag
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DungeonSpec,
    Edge,
    EdgeKind,
    KeyedEncounter,
    KeyedMonster,
    LevelSpec,
    WanderingSpec,
)
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import ParleyAnsweredPattern, TriggerSpec

# The gnomes keep the burrow's middle cell. They expect the party, the party expects them, and they
# meet it indifferent, one step from friendly, so one good answer wins them over.
den = AreaSpec(
    id="den",
    name="Gnome den",
    cells=((1, 0),),
    encounter=KeyedEncounter(
        monsters=(KeyedMonster(template_id="gnome", count_fixed=3),),
        aware=True,
        party_aware=True,
        stance=ReactionResult.INDIFFERENT,
        hoard=False,
    ),
)
level = LevelSpec(
    number=1,
    width=3,
    height=1,
    entrance=(0, 0),
    edges={"1,0:west": Edge(kind=EdgeKind.OPEN), "2,0:west": Edge(kind=EdgeKind.OPEN)},
    areas=(den,),
    wandering=WanderingSpec(chance_in_six=0),
)

gnomes_befriended = TriggerSpec(
    id="gnomes-befriended",
    when=ParleyAnsweredPattern(template_id="gnome", stance="friendly"),
    consequences=(
        GrantItem(character_id="@first", item_id="lantern"),
        SetFlag(key="burrow.gnomes_befriended", value=True),
        EndEncounter(outcome="parley", resolve_area=True),
    ),
    narrative=NarrativeBlock(journal="The gnomes lend us a lantern and wave us on toward the deep tunnels."),
)

adventure = Adventure(
    name="The Gnome Burrow",
    town=TownSpec(name="Startingdale", travel_turns={"burrow": 1}),
    dungeons=(DungeonSpec(id="burrow", name="The Burrow", levels=(level,)),),
    triggers=(gnomes_befriended,),
)

rules = Ruleset()
creation = RngStreams(master_seed=40).get(CHARACTER_CREATION_STREAM)
hero = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=creation)
session = GameSession.new(Party(members=[hero.character]), adventure, seed=40)
session.register_listener(Interpreter(session))
session.execute(EnterDungeon(dungeon_id="burrow"))
session.execute(MoveParty(direction=Direction.EAST))
assert session.mode is SessionMode.ENCOUNTER

# Seed 40 rolls a friendly answer. The parley's round ends, and then the trigger acts.
result = session.execute(Parley(character_id=hero.character.id))
assert [event.code for event in result.events] == [
    "encounter.reaction.rolled",
    "encounter.parley.answered",
    "encounter.stance.changed",
    "session.trigger.fired",
    "exploration.item.acquired",
    "session.flag.set",
    "encounter.ended",
    "session.journal.entry_added",
]
assert session.mode is SessionMode.EXPLORING
assert session.flags["burrow.gnomes_befriended"] is True
assert session.party.members[0].inventory.carried_item("lantern") is not None

# The den is resolved, so the party walks through it and back with no encounter.
for direction in (Direction.EAST, Direction.WEST, Direction.WEST):
    assert session.execute(MoveParty(direction=direction)).accepted
    assert session.mode is SessionMode.EXPLORING
```

A parley moves the stance one step toward the result it rolls: from uncertain to indifferent, and from indifferent to friendly. An uncertain group therefore needs at least two good answers before it's friendly, so match `"indifferent"` when a civil answer is enough. Talk alone never takes a stance below uncertain, so a `ParleyAnsweredPattern` with `stance="hostile"` matches only a group that was hostile already, and one with `stance="attacks"` matches nothing.

The interpreter reads a command's events after the command is done, so the trigger acts after the parley's encounter round has ended, and after any battle that the round opened. A parley's round opens a battle only with a group that was already hostile, that the party didn't talk round, and whose attack is due. The trigger's `EndEncounter` then ends that battle with the trigger's outcome, so a trigger that ends the encounter on a `"hostile"` answer calls off a fight that may have begun.

When the parley's round already closed the encounter, or the session refuses the `EndEncounter` for another reason, the interpreter drops it with a note, as [When a consequence fails](#when-a-consequence-fails) describes, and runs the trigger's other consequences. Match `ParleyAnsweredPattern` rather than `StanceChangedPattern(stance="friendly")`, because a parley that leaves the stance as it was emits no `StanceChangedEvent`, so a group that met the party friendly and stays friendly would never fire the trigger.

### Acting in front of a calm group

A group is calm while its stance is `"indifferent"` or `"friendly"`, and it lets the party act in front of it. In an encounter with a calm group, the players can work a feature in the area with [`UseFeature`][osrlib.crawl.commands.UseFeature], and leave with [`PartWays`][osrlib.crawl.commands.PartWays]. The group stays calm in its area after the party leaves, so it opens no encounter when the party walks back in, and the players go up to it again with [`Approach`][osrlib.crawl.commands.Approach].

Tell the players what the group is doing with [`KeyedEncounter.description`][osrlib.crawl.dungeon.KeyedEncounter.description], and put the act on a feature. Here two goblins are digging out a cart. The party walks away, comes back, helps, and hears what the goblins know:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    Approach,
    EndEncounter,
    EnterDungeon,
    MoveParty,
    PartWays,
    SessionMode,
    SetFlag,
    UseFeature,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    DescriptionVariant,
    Direction,
    DungeonSpec,
    Edge,
    EdgeKind,
    FeatureSpec,
    FeatureUseSpec,
    KeyedEncounter,
    KeyedMonster,
    LevelSpec,
    WanderingSpec,
)
from osrlib.crawl.gates import KeyedGroupCondition
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import FeatureUsedPattern, TriggerSpec

carters_gone = KeyedGroupCondition(dungeon_id="mine", level_number=1, area_id="tunnel", state="gone")
tunnel = AreaSpec(
    id="tunnel",
    name="Muddy tunnel",
    cells=((1, 0),),
    description="Deep ruts fill with water where a cart has stuck.",
    description_when=(DescriptionVariant(condition=carters_gone, text="Deep ruts lead away into the dark."),),
    encounter=KeyedEncounter(
        monsters=(KeyedMonster(template_id="goblin", count_fixed=2),),
        aware=True,
        party_aware=True,
        stance=ReactionResult.INDIFFERENT,
        description="Two mud-caked goblins heave at a cart and glare at you between pulls.",
        hoard=False,
    ),
    features=(
        FeatureSpec(
            id="cart",
            kind="custom",
            description="A cart sunk to its axles.",
            cell=(1, 0),
            use=FeatureUseSpec(label="Push the cart"),
        ),
    ),
)
level = LevelSpec(
    number=1,
    width=2,
    height=1,
    entrance=(0, 0),
    edges={"1,0:west": Edge(kind=EdgeKind.OPEN)},
    areas=(tunnel,),
    wandering=WanderingSpec(chance_in_six=0),
)
cart_freed = TriggerSpec(
    id="cart-freed",
    when=FeatureUsedPattern(dungeon_id="mine", level_number=1, feature_id="cart"),
    consequences=(SetFlag(key="mine.cart_freed", value=True), EndEncounter(outcome="parley", resolve_area=True)),
    narrative=NarrativeBlock(journal="The goblins say the east stair is trapped, and trundle off."),
)
adventure = Adventure(
    name="The Mud Mine",
    town=TownSpec(name="Startingdale", travel_turns={"mine": 1}),
    dungeons=(DungeonSpec(id="mine", name="The Mine", levels=(level,)),),
    triggers=(cart_freed,),
)

rules = Ruleset()
creation = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
hero = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=creation)
session = GameSession.new(Party(members=[hero.character]), adventure, seed=7)
session.register_listener(Interpreter(session))
session.execute(EnterDungeon(dungeon_id="mine"))
session.execute(MoveParty(direction=Direction.EAST))
print(session.view("player").encounter.description)
# Two mud-caked goblins heave at a cart and glare at you between pulls.

# The party leaves them to it, and the goblins stay calm when it comes back.
assert session.execute(PartWays()).accepted
session.execute(MoveParty(direction=Direction.WEST))
session.execute(MoveParty(direction=Direction.EAST))
assert session.mode is SessionMode.EXPLORING
(area,) = session.view("player").explored[0].areas
print([(group.count, group.label_plural, group.stance) for group in area.groups])
# [(2, 'goblins', 'indifferent')]

# The party goes up to them and pushes the cart, and the trigger sends them on their way.
assert session.execute(Approach()).accepted
handle = next(feature.id for feature in session.view("player").explored[0].features if feature.use_label)
assert session.execute(UseFeature(feature_id=handle)).accepted
assert session.mode is SessionMode.EXPLORING
print(session.view("player").explored[0].areas[0].description)
# Deep ruts lead away into the dark.
```

A group that isn't calm refuses `UseFeature` with `exploration.feature.not_calm` and `PartWays` with `encounter.part_ways.not_calm`. A calm group still guards the area's treasure caches, because the treasure is theirs. When the creatures mean the party to have it, send a [`ResolveArea`][osrlib.crawl.commands.ResolveArea], or an `EndEncounter` with `resolve_area=True`, from the trigger.

### People who join the party

A module has people who travel with the party for a while: a guide, a prisoner the party frees, a merchant it escorts. osrlib calls each one a companion. [Retainers and companions](retainers-and-companions.md#companions-in-an-adventure) describes how a client shows them and who gives their orders. Write each one as a [`CharacterSpec`][osrlib.crawl.adventure.CharacterSpec] in [`Adventure.characters`][osrlib.crawl.adventure.Adventure.characters], with an `id`, a `name`, a `class_id`, and a `level`. Everything else is optional:

- **`scores`, `hit_points`, and `alignment`:** State them for a person the module describes exactly. The session rolls whatever you leave out when the character joins, on the `"npc_party"` stream.
- **`item_ids`:** The mundane equipment and magic items the character carries, one lot for each id. Magic items arrive identified, with whatever they leave to chance rolled on the `"treasure"` stream, and magic armour, shields, and weapons are worn or held as mundane ones are. Leave it unset for the basic kit of the class, or pass `()` for a person who carries nothing.
- **`xp_share_pct`:** The percentage of each experience share the character keeps. The default is 50. Set 0 for a person the party escorts.
- **`appears_as`:** A class for the players to see in place of the character's own, for a thief who says she's a fighter. It has no effect when a player controls the companion, or in a game with no referee, because the players see the whole sheet.

[`JoinParty`][osrlib.crawl.commands.JoinParty] adds the character to the back of the marching order as a companion, and [`LeaveParty`][osrlib.crawl.commands.LeaveParty] takes them out. Both name the character by `character_ref`, the spec's `id`, so they need no selector. A trigger can send either one, and so can a referee. The session runs both in town and while the party explores, and a character joins once in a game. A `JoinParty` into a party that already has [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members, 100, is refused with `party.full`, and the interpreter drops it with a note, as it does any consequence the session refuses. One a trigger or a quest sends while an encounter is open waits, as [Joining or leaving during a fight](#joining-or-leaving-during-a-fight) describes.

Who gives a companion's orders depends on [`Ruleset.companion_control`](ruleset-options.md#documented-adaptations). With the default, `"referee"`, the players see a companion as a [`CompanionView`][osrlib.crawl.views.CompanionView] in [`PlayerView.companions`][osrlib.crawl.views.PlayerView.companions], which has only what the party can observe. With `"player"`, which a game with no referee uses, the first living player character in marching order controls the companion, and the players see a whole sheet in `PlayerView.party`.

Here a guide joins the party as it enters a mine and leaves when it's back in town:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.events import Visibility
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, CharacterSpec, TownSpec
from osrlib.crawl.commands import EnterDungeon, JoinParty, LeaveParty, SetFlag, TravelToTown
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec, WanderingSpec
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import DungeonEnteredPattern, MemberLeftPattern, TownEnteredPattern, TriggerSpec

# Brenna is a thief of the 3rd level who tells the party she's a fighter. The author states her gear and
# leaves her ability scores, hit points, and alignment to the dice.
brenna = CharacterSpec(
    id="guide",
    name="Brenna",
    class_id="thief",
    level=3,
    item_ids=("leather", "sword", "rope"),
    appears_as="fighter",
)

guide_joins = TriggerSpec(
    id="guide-joins",
    when=DungeonEnteredPattern(dungeon_id="mine"),
    consequences=(JoinParty(character_ref="guide"),),
    narrative=NarrativeBlock(journal="Brenna is waiting at the adit, and offers to show us the way down."),
)
guide_turns_back = TriggerSpec(
    id="guide-turns-back",
    when=TownEnteredPattern(),
    consequences=(LeaveParty(character_ref="guide"),),
)
guide_gone = TriggerSpec(
    id="guide-gone",
    when=MemberLeftPattern(character_ref="guide", reason="left"),
    consequences=(SetFlag(key="mine.guide_gone", value=True),),
    narrative=NarrativeBlock(journal="Brenna takes her leave of us at the town gate."),
)

level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), wandering=WanderingSpec(chance_in_six=0))
adventure = Adventure(
    name="The Old Mine",
    town=TownSpec(name="Startingdale", travel_turns={"mine": 1}),
    dungeons=(DungeonSpec(id="mine", name="The Old Mine", levels=(level,)),),
    characters=(brenna,),
    triggers=(guide_joins, guide_turns_back, guide_gone),
)

rules = Ruleset()
creation = RngStreams(master_seed=21).get(CHARACTER_CREATION_STREAM)
hero = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=creation)
session = GameSession.new(Party(members=[hero.character]), adventure, seed=21)
session.register_listener(Interpreter(session))

# Brenna joins at the back of the marching order as the party enters the mine.
session.execute(EnterDungeon(dungeon_id="mine"))
guide_id = session.joined_characters["guide"]
assert [member.id for member in session.party.members] == [hero.character.id, guide_id]

# The referee controls her, so the players get the reduced form and not her sheet.
view = session.view(Visibility.PLAYER)
assert [member.id for member in view.party] == [hero.character.id]
(companion,) = view.companions
assert (companion.name, companion.class_id) == ("Brenna", "fighter")
assert [item["template"]["id"] for item in companion.wielded] == ["sword"]

# Back in town she leaves, and the pattern that names her matches.
result = session.execute(TravelToTown())
assert [event.code for event in result.events] == [
    "exploration.location.entered",
    "session.trigger.fired",
    "session.member.removed",
    "session.trigger.fired",
    "session.flag.set",
    "session.journal.entry_added",
]
left = result.events[2]
assert (left.character_id, left.reason) == (guide_id, "left")
assert session.flags["mine.guide_gone"] is True
assert [member.id for member in session.party.members] == [hero.character.id]
```

A companion who leaves keeps their own equipment. Their coins, gems, jewellery, and magic items, and any item the adventure depends on, pass to the first other member who can act, and the [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] names that member in `given_to`.

To free a prisoner the adventure keys as a monster, give one trigger two consequences: an [`EndEncounter`][osrlib.crawl.commands.EndEncounter] with `outcome="parley"` and `resolve_area=True`, and then a `JoinParty`. The encounter ends first, so the prisoner joins at once.

#### Joining or leaving during a fight

Write the [`JoinParty`][osrlib.crawl.commands.JoinParty] or [`LeaveParty`][osrlib.crawl.commands.LeaveParty] directly in the trigger's consequences or the quest's rewards. If the party is in an encounter or battle, the interpreter wraps the command in [`HoldUntilEncounterEnds`][osrlib.crawl.commands.HoldUntilEncounterEnds]. It does the same for a [return to town that ends the trip](#bring-the-party-home). A referee sending one of these commands during a fight must wrap it explicitly or get `session.command.wrong_mode`.

- The referee can see [`GameSession.held_commands`][osrlib.crawl.session.GameSession.held_commands] and [`CommandHeldEvent`][osrlib.crawl.events.CommandHeldEvent]. Players see the results only when the commands run. Saving and loading preserves the list.
- The commands wait until no encounter is open. If the party flees straight into another encounter, they wait through that one too.
- The command that ends the last encounter runs the list in order before listeners see its events. A trigger on `EncounterEndedPattern` can already see the new companion. If a held command fails its checks, the referee gets a note. If the party falls first, the engine drops the whole list and records a note for each command.

For an escort quest, start the quest when the person joins, and give it a `failure` clause that matches their death. Here the party escorts Lady Orla to a shrine, and she dies on the way:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.events import Visibility
from osrlib.core.items import Coins
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, CharacterSpec, TownSpec
from osrlib.crawl.commands import DamageMember, EnterDungeon, GrantCoins, JoinParty, MoveParty
from osrlib.crawl.dungeon import AreaSpec, Direction, DungeonSpec, Edge, EdgeKind, LevelSpec, WanderingSpec
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.party import Party
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import (
    FIRST_LIVING_SELECTOR,
    AreaEnteredPattern,
    DungeonEnteredPattern,
    MemberDiedPattern,
    MemberJoinedPattern,
    TriggerSpec,
)
from osrlib.messages import format_message

orla = CharacterSpec(id="ward", name="Lady Orla", class_id="magic_user", level=1, item_ids=(), xp_share_pct=0)
ward_waits = TriggerSpec(
    id="ward-waits",
    when=DungeonEnteredPattern(dungeon_id="hold"),
    consequences=(JoinParty(character_ref="ward"),),
)
escort = QuestSpec(
    id="escort",
    name="The Lady's Road",
    activation=TriggerClause(pattern=MemberJoinedPattern(character_ref="ward")),
    failure=TriggerClause(pattern=MemberDiedPattern(character_ref="ward")),
    objectives=(
        ObjectiveSpec(
            id="deliver",
            name="Bring Lady Orla to the shrine",
            when=TriggerClause(pattern=AreaEnteredPattern(dungeon_id="hold", level_number=1, area_id="shrine")),
        ),
    ),
    rewards=(GrantCoins(character_id=FIRST_LIVING_SELECTOR, coins=Coins(gp=100)),),
    narrative=NarrativeBlock(
        offer="Lady Orla asks you to see her safely to the shrine.",
        completion="Lady Orla kneels at the shrine, and pays what she promised.",
        failure="Lady Orla is dead, and nobody is left to pay you.",
    ),
)

level = LevelSpec(
    number=1,
    width=2,
    height=1,
    entrance=(0, 0),
    edges={"1,0:west": Edge(kind=EdgeKind.OPEN)},
    areas=(AreaSpec(id="shrine", name="Shrine", cells=((1, 0),)),),
    wandering=WanderingSpec(chance_in_six=0),
    light="daylight",
)
adventure = Adventure(
    name="The Hold",
    town=TownSpec(name="Startingdale", travel_turns={"hold": 1}),
    dungeons=(DungeonSpec(id="hold", name="The Hold", levels=(level,)),),
    characters=(orla,),
    triggers=(ward_waits,),
    quests=(escort,),
)

rules = Ruleset()
creation = RngStreams(master_seed=21).get(CHARACTER_CREATION_STREAM)
hero = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=creation)
session = GameSession.new(Party(members=[hero.character]), adventure, seed=21)
session.register_listener(Interpreter(session))

session.execute(EnterDungeon(dungeon_id="hold"))
assert session.quests["escort"].status == "active"

# A referee's ruling stands in for the arrow that kills her. Her death fails the quest in the same command.
result = session.execute(DamageMember(character_id=session.joined_characters["ward"], amount=20))
print(format_message(result.events[-1]))
# Quest failed: The Lady's Road. Lady Orla is dead, and nobody is left to pay you.

# Reaching the shrine without her completes nothing and pays nothing.
session.execute(MoveParty(direction=Direction.EAST))
assert session.quests["escort"].objectives["deliver"].complete is False
(quest,) = session.view(Visibility.PLAYER).quests
print(quest.name, quest.status)
# The Lady's Road failed
```

A pattern that names a character matches only the member that character joined as, so the quest doesn't fail when another member dies, and the pattern matches nothing before the character joins. [When a quest fails](#when-a-quest-fails) describes the clause and the order the interpreter checks it in.

### Pulling a lever

A lever, a bell, a wheel, or anything else the players choose to work is a `custom` [`FeatureSpec`][osrlib.crawl.dungeon.FeatureSpec] with a [`FeatureUseSpec`][osrlib.crawl.dungeon.FeatureUseSpec] in its `use`. osrlib calls the act a use. The use's `label` is the text a client puts on the button, `requires` is an optional gate, and `turns` is the time the act takes. The players work the feature with [`UseFeature`][osrlib.crawl.commands.UseFeature] while the session is exploring, or in an encounter with a calm group, as [Acting in front of a calm group](#acting-in-front-of-a-calm-group) shows, and the session emits a [`FeatureUsedEvent`][osrlib.crawl.events.FeatureUsedEvent]. The use does nothing else by itself: what the lever does is a trigger on a [`FeatureUsedPattern`][osrlib.crawl.triggers.FeatureUsedPattern]. Here a lever needs a crowbar to shift, takes a turn to heave down, and raises the portcullis:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EnterDungeon, GrantItem, MoveParty, SetDoorState, UseFeature
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    FeatureSpec,
    FeatureUseSpec,
    LevelSpec,
    WanderingSpec,
)
from osrlib.crawl.events import player_copy
from osrlib.crawl.gates import GateSpec, HasItemCondition
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import FeatureUsedPattern, TriggerSpec
from osrlib.crawl.views import build_player_view
from osrlib.messages import format_message

# The lever stands in the gatehouse, and the portcullis bars the way east. Nobody opens the
# portcullis by hand: it's a stuck door that only the lever's trigger raises.
lever = FeatureSpec(
    id="lever",
    kind="custom",
    description="A rusted iron lever juts from the wall beside the portcullis.",
    use=FeatureUseSpec(
        label="Pull the lever",
        requires=GateSpec(
            condition=HasItemCondition(item_id="crowbar"),
            narrative=NarrativeBlock(
                refusal="The lever is rusted fast. Bare hands won't shift it.",
                success="The crowbar bites, and the lever groans down.",
            ),
        ),
        turns=1,
    ),
)
gatehouse = AreaSpec(id="gatehouse", name="Gatehouse", cells=((1, 0),), features=(lever,))
level = LevelSpec(
    number=1,
    width=3,
    height=1,
    entrance=(0, 0),
    edges={
        "1,0:west": Edge(kind=EdgeKind.OPEN),
        "2,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec(stuck=True)),
    },
    areas=(gatehouse,),
    wandering=WanderingSpec(chance_in_six=0),
)
portcullis_rises = TriggerSpec(
    id="portcullis-rises",
    when=FeatureUsedPattern(dungeon_id="keep", level_number=1, feature_id="lever"),
    consequences=(SetDoorState(dungeon_id="keep", level_number=1, x=2, y=0, direction=Direction.WEST, open=True),),
    narrative=NarrativeBlock(journal="We pulled the gatehouse lever, and the portcullis rose."),
)
adventure = Adventure(
    name="The Old Keep",
    town=TownSpec(name="Startingdale"),
    dungeons=(DungeonSpec(id="keep", name="The Old Keep", levels=(level,)),),
    triggers=(portcullis_rises,),
)

creation = RngStreams(master_seed=12).get(CHARACTER_CREATION_STREAM)
hero = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=creation)
session = GameSession.new(Party(members=[hero.character]), adventure, seed=12)
session.register_listener(Interpreter(session))
session.execute(EnterDungeon(dungeon_id="keep"))
session.execute(MoveParty(direction=Direction.EAST))

# The view offers the act under the lever, with its label, and says why the lever won't move yet.
(shown,) = build_player_view(session).explored[0].features
(act,) = shown.uses
print(act.label, [rejection.code for rejection in act.rejections])
# Pull the lever ['exploration.feature.gate_refused']

# A refused pull costs nothing and fires nothing.
refused = session.execute(UseFeature(feature_id=shown.id))
print(refused.rejections[0].params["refusal"])
# The lever is rusted fast. Bare hands won't shift it.
assert session.fired_triggers == []

# With a crowbar, the pull succeeds. The turn passes, and then the trigger raises the portcullis.
session.execute(GrantItem(character_id=hero.character.id, item_id="crowbar"))
rounds = session.clock.rounds
result = session.execute(UseFeature(feature_id=shown.id))
print([event.code for event in result.events])
# ['exploration.feature.used', 'session.trigger.fired', 'exploration.door.opened', 'session.journal.entry_added']
print("\n".join(format_message(copy) for event in result.events if (copy := player_copy(event)) is not None))
# The party acts: Pull the lever. The crowbar bites, and the lever groans down.
# Journal: We pulled the gatehouse lever, and the portcullis rose.
print(session.clock.rounds - rounds)
# 60

# The way east is open.
assert session.execute(MoveParty(direction=Direction.EAST)).accepted
```

The party reaches a feature listed on an area without a `cell` from every cell of the area, a feature listed on an area with a `cell` only from that cell, and a feature listed on the level itself, which always has a cell, only from its cell. The session refuses a feature that isn't where the party stands, or doesn't exist, with `exploration.feature.unknown`, so the refusal never shows whether the feature is somewhere else. The session checks in this order: it refuses a feature out of reach with `exploration.feature.unknown`, a treasure cache, a construction trick, or a custom feature with no use on offer with `exploration.feature.not_usable`, a missing or unknown `use_id` with `exploration.feature.use_required` or `exploration.feature.use_unknown`, any act while an encounter is open whose monsters aren't calm with `exploration.feature.not_calm`, a party in which no living member can act, because each is paralysed, petrified, asleep, or confused, with `exploration.feature.nobody_able_to_act` (or, when the command names a `character_id`, a member who isn't in the party with `session.command.unknown_member` and one who can't act with `session.command.member_incapacitated` or `session.command.member_confused`), a use whose gate fails with `exploration.feature.gate_refused`, and last a use whose price the party can't pay with `exploration.feature.cannot_pay`. The feature comes first, so a feature out of reach answers `unknown` whatever state the party is in. A dead or petrified member doesn't stop the others, and the party needs no light, because a lever can be found by feel. A refused use draws no dice, passes no time, and changes nothing.

On an accepted use, the session takes the gate's toll first, from the first member in marching order who carries the item, a dead member included, as at a door, and then the use's price. If the feature has a `trap`, the trap gets its chance to spring next, as [Trapping a feature](#trapping-a-feature) describes. Then the session emits the `FeatureUsedEvent`, with the gate's `success` text and then the use's own in its `narrative`, and passes the use's `turns` as [`Search`][osrlib.crawl.commands.Search] passes its turn: the wandering checks run and the party's light burns down as the time passes, and a wandering encounter that opens stops the time that's left. The interpreter reads the command's events after all of that, so the trigger acts last, even when the time opened an encounter. A trigger's consequences can do anything a consequence does, including moving the party with `PlaceParty` or opening an encounter with `SpawnMonsters`.

The party can use a feature any number of times, and each use emits its event. A trigger fires once unless it's `repeatable`. For a lever that works once, give the use a gate on a flag the trigger sets, such as a negated `FlagEqualsCondition` whose refusal reads "The lever is already down." To take the act off the players' list instead, put the same condition in the use's `shown_when`.

The player view lists the feature by the same rules as any other feature, so the party sees it once it has entered the area, or seen the cell of a level feature. A [`MapFeatureView`][osrlib.crawl.views.MapFeatureView] of a feature lists each act on offer in its `uses`, with the label and the price, and while the session is exploring or in an encounter, each act's `rejections` hold what `UseFeature` would answer now, and its `member_rejections` hold the answer for each member the command could name. The view never shows the gate itself, only the refusal a client gets when it asks.

### Offering several acts

A person the party can question, a shrine with more than one ritual, or a control panel offers more than one act. Write each act as a [`FeatureUseSpec`][osrlib.crawl.dungeon.FeatureUseSpec] in the feature's [`uses`][osrlib.crawl.dungeon.FeatureSpec.uses] instead of `use`, and give each one an `id`. A feature that sets both `use` and `uses` fails validation when it loads. Each act has its own `label`, gate, `turns`, and text, and these fields decide when the players see it and what it costs:

- [`shown_when`][osrlib.crawl.dungeon.FeatureUseSpec.shown_when]: conditions that all have to hold for the players to be offered the act. While one doesn't hold, the player view leaves the act out, and `UseFeature` answers `exploration.feature.use_unknown`, the code for an act that doesn't exist. A `custom` feature takes a `shown_when` of its own, for a person who arrives later or leaves. While it doesn't hold, the feature isn't in the view and `UseFeature` answers `exploration.feature.unknown`.
- [`price`][osrlib.crawl.dungeon.FeatureUseSpec.price]: what the party pays each time, as a [`PriceSpec`][osrlib.crawl.dungeon.PriceSpec] of coin in copper pieces, items, or both.
- [`narrative`][osrlib.crawl.dungeon.FeatureUseSpec.narrative]: a block whose `success` the players read each time the party does the act, and whose `refusal` they read when they can't pay the price.

`shown_when` and a gate do different jobs. Use `shown_when` for an act the players shouldn't know about yet, and a gate for an act they can see and try, and be refused.

Here a hermit answers three questions and sells a potion. One question goes away once it's answered, with one of three rumours, and another appears only after the party finds a grave:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.items import Coins
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EnterDungeon, GrantCoins, GrantItem, RollFlag, SetFlag, UseFeature
from osrlib.crawl.dungeon import (
    AreaSpec,
    DungeonSpec,
    FeatureSpec,
    FeatureUseSpec,
    LevelSpec,
    PriceItemSpec,
    PriceSpec,
)
from osrlib.crawl.events import player_copy
from osrlib.crawl.gates import FlagEqualsCondition
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import FeatureUsedPattern, FlagSetPattern, TriggerSpec
from osrlib.crawl.views import build_player_view
from osrlib.messages import format_message

hermit = FeatureSpec(
    id="hermit",
    kind="custom",
    description="A hermit sits by a small fire, sorting dried herbs.",
    uses=(
        # Always on offer. The text is the whole answer, so it needs no trigger.
        FeatureUseSpec(
            id="ask_about_the_well",
            label="Ask about the well",
            narrative=NarrativeBlock(success='"Dry these ten years," says the hermit.'),
        ),
        # On offer until the party has asked once. The trigger below rolls which rumour the hermit tells.
        FeatureUseSpec(
            id="ask_for_news",
            label="Ask for news",
            shown_when=(FlagEqualsCondition(key="hermit.news_told", value=True, negate=True),),
        ),
        # On offer only once the party has found the grave.
        FeatureUseSpec(
            id="ask_about_the_grave",
            label="Ask about the grave",
            shown_when=(FlagEqualsCondition(key="grave.found", value=True),),
            narrative=NarrativeBlock(success='"My brother," says the hermit, and says no more.'),
        ),
        # The hermit sells healing potions for 150 gp and a flask of oil.
        FeatureUseSpec(
            id="buy_potion",
            label="Buy a potion",
            price=PriceSpec(value_cp=15_000, items=(PriceItemSpec(item_id="oil_flask"),)),
            narrative=NarrativeBlock(
                success="The hermit counts the coins twice, then hands over a clay bottle.",
                refusal='"Gold and lamp oil," says the hermit, "or no potion."',
            ),
        ),
    ),
)


def used(use_id: str) -> FeatureUsedPattern:
    return FeatureUsedPattern(dungeon_id="woods", level_number=1, feature_id="hermit", use_id=use_id)


rumours = ("The bridge troll fears fire.", "The old mine has a second door.", "The baron's ring is a fake.")
triggers = (
    # What the seller hands over is a consequence of the paid act.
    TriggerSpec(
        id="potion-sold",
        when=used("buy_potion"),
        repeatable=True,
        consequences=(GrantItem(character_id="@first", item_id="potion_of_healing"),),
    ),
    # One of three rumours: roll 1d3 into a flag, then fire the trigger that waits for that number.
    TriggerSpec(
        id="news-told",
        when=used("ask_for_news"),
        consequences=(SetFlag(key="hermit.news_told", value=True), RollFlag(key="hermit.rumour", expression="1d3")),
    ),
    *(
        TriggerSpec(
            id=f"rumour-{number}",
            when=FlagSetPattern(key="hermit.rumour", value=number),
            narrative=NarrativeBlock(journal=text),
        )
        for number, text in enumerate(rumours, start=1)
    ),
)
hut = AreaSpec(id="hut", name="Hermit's hut", cells=((0, 0),), features=(hermit,))
level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), areas=(hut,))
adventure = Adventure(
    name="The Hermit",
    town=TownSpec(name="Startingdale"),
    dungeons=(DungeonSpec(id="woods", name="The Woods", levels=(level,)),),
    triggers=triggers,
)

creation = RngStreams(master_seed=12).get(CHARACTER_CREATION_STREAM)
hero = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=creation)
session = GameSession.new(Party(members=[hero.character]), adventure, seed=12)
session.register_listener(Interpreter(session))
session.execute(EnterDungeon(dungeon_id="woods"))


def offers():
    """The hermit's handle, and each act on offer by its label."""
    (shown,) = build_player_view(session).explored[0].features
    return shown.id, {act.label: act for act in shown.uses}


def do(label: str) -> None:
    """Do the act with this label, as a client does when the players press its button, and print what they read."""
    feature_id, acts = offers()
    result = session.execute(UseFeature(feature_id=feature_id, use_id=acts[label].id))
    for rejection in result.rejections:
        print(rejection.code, "-", rejection.params.get("refusal", ""))
    for event in result.events:
        if (copy := player_copy(event)) is not None:
            print(format_message(copy))


# The grave isn't on the list, because nobody has found it.
print(list(offers()[1]))
# ['Ask about the well', 'Ask for news', 'Buy a potion']
do("Ask about the well")
# The party acts: Ask about the well. "Dry these ten years," says the hermit.

# The news is told once. The act then leaves the list.
do("Ask for news")
# The party acts: Ask for news.
# Journal: The old mine has a second door.
print(list(offers()[1]))
# ['Ask about the well', 'Buy a potion']

# Finding the grave opens a question.
session.execute(SetFlag(key="grave.found", value=True))
print(list(offers()[1]))
# ['Ask about the well', 'Ask about the grave', 'Buy a potion']

# The view shows the price, so a client can put it on the button.
price = offers()[1]["Buy a potion"].price
print(price.value_cp, [(item.quantity, item.name) for item in price.items])
# 15000 [(1, 'flask of oil')]

# A price is paid whole or not at all.
do("Buy a potion")
# exploration.feature.cannot_pay - "Gold and lamp oil," says the hermit, "or no potion."
session.execute(GrantCoins(character_id=hero.character.id, coins=Coins(gp=200)))
session.execute(GrantItem(character_id=hero.character.id, item_id="oil_flask"))
do("Buy a potion")
# character-0001 gives up a flask of oil and 150 gp in coin.
# The party acts: Buy a potion. The hermit counts the coins twice, then hands over a clay bottle.
# character-0001 acquires a potion.
```

To match one act, set [`FeatureUsedPattern.use_id`][osrlib.crawl.triggers.FeatureUsedPattern.use_id] to its `id`. Without a `use_id`, the pattern matches every act of the feature. A client names the act the same way, in [`UseFeature.use_id`][osrlib.crawl.commands.UseFeature.use_id], with the `use:` handle from [`FeatureUseView.id`][osrlib.crawl.views.FeatureUseView.id]. The command can leave `use_id` out while only one act is on offer. With more than one on offer, the session refuses it with `exploration.feature.use_required`.

The players never see an act's `id`, so it can say what the act is for. Keep each `id` the same from one version of the adventure to the next. The engine takes the id of an act and never reads what a player types, so a client that lets players speak freely has to choose one of the acts on offer itself.

### Charging a price

The party pays all of a price or the session refuses the act with `exploration.feature.cannot_pay`. A refusal takes nothing, passes no time, and fires no trigger. The session checks the price last, after the gate.

- **Coin** comes from the members' purses in marching order. Each purse pays as much of what's owed as it can, smallest coins first, and gets its change back as the fewest coins.
- **Items** come from the members' packs in the same order, spare ones before any that a member has in use. An item's id is a catalog id, the id of an item in `Adventure.items`, or the authored id (`ValuableSpec.id` or `GrantValuable.id`) of a gem or piece of jewellery. A price can ask for a valuable once, because it's one object.
- **Who pays**: every member, a dead one included, except a companion the referee controls, whose pack the players don't see.

Each member who pays gets an [`ItemsRemovedEvent`][osrlib.crawl.events.ItemsRemovedEvent], before the `FeatureUsedEvent`. The coin and valuables count as treasure lost, so they lower the experience the party earns for treasure on its return, as a referee's `RemoveCoins` does.

The price buys the act and nothing more. What the seller hands over is a trigger's consequence, so register the [`Interpreter`][osrlib.crawl.interpreter.Interpreter], and make the trigger `repeatable` when the party can buy more than once.

### Taking a toll at a door

A door's gate takes no price. Write the toll as an act that costs coin, have a trigger record the payment in a flag, and have the door's gate read the flag. This gate also opens to a party with a cleric, so its condition is an [`AnyOfCondition`][osrlib.crawl.gates.AnyOfCondition]:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.items import Coins
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EnterDungeon, GrantCoins, OpenDoor, SetFlag, UseFeature
from osrlib.crawl.dungeon import (
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    FeatureSpec,
    FeatureUseSpec,
    LevelSpec,
    PriceSpec,
)
from osrlib.crawl.gates import AnyOfCondition, FlagEqualsCondition, GateSpec, MemberCondition
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import FeatureUsedPattern, TriggerSpec

paid = FlagEqualsCondition(key="gate.toll", value="paid")
keeper = FeatureSpec(
    id="gatekeeper",
    kind="custom",
    description="A gatekeeper leans on a halberd. A tin bowl sits on the ledge.",
    cell=(0, 0),
    # Nobody pays twice: the act is on offer only while the toll is unpaid.
    use=FeatureUseSpec(
        label="Pay the toll",
        shown_when=(paid.model_copy(update={"negate": True}),),
        price=PriceSpec(value_cp=500),
        narrative=NarrativeBlock(
            success="Five gold pieces ring in the bowl.", refusal="The gatekeeper looks at the empty bowl."
        ),
    ),
)
# The gate opens to a party that has paid, or one with a cleric.
gate = DoorSpec(
    requires=GateSpec(
        condition=AnyOfCondition(conditions=(paid, MemberCondition(class_id="cleric"))),
        narrative=NarrativeBlock(refusal="The gatekeeper lowers the halberd across the way."),
    )
)
toll_paid = TriggerSpec(
    id="toll-paid",
    when=FeatureUsedPattern(dungeon_id="road", level_number=1, feature_id="gatekeeper"),
    repeatable=True,
    consequences=(SetFlag(key="gate.toll", value="paid"),),
)
level = LevelSpec(
    number=1,
    width=2,
    height=1,
    entrance=(0, 0),
    edges={"1,0:west": Edge(kind=EdgeKind.DOOR, door=gate)},
    features=(keeper,),
)
adventure = Adventure(
    name="The Toll Road",
    town=TownSpec(name="Startingdale"),
    dungeons=(DungeonSpec(id="road", name="The Toll Road", levels=(level,)),),
    triggers=(toll_paid,),
)

creation = RngStreams(master_seed=12).get(CHARACTER_CREATION_STREAM)
party = [
    create_character(name=name, class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=creation)
    for name in ("Hild", "Osric")
]
for created in party:
    created.character.inventory.purse.spend(created.character.inventory.purse.value_cp // 100)
session = GameSession.new(Party(members=[created.character for created in party]), adventure, seed=12)
session.register_listener(Interpreter(session))
session.execute(EnterDungeon(dungeon_id="road"))

print(session.execute(OpenDoor(direction=Direction.EAST)).rejections[0].params["refusal"])
# The gatekeeper lowers the halberd across the way.
print(session.execute(UseFeature(feature_id="gatekeeper")).rejections[0].code)
# exploration.feature.cannot_pay

# Hild has 2 gp and Osric a platinum piece worth 5. Hild pays 2, and Osric pays the other 3 and gets 2 in change.
hild, osric = session.party.members
session.execute(GrantCoins(character_id=hild.id, coins=Coins(gp=2)))
session.execute(GrantCoins(character_id=osric.id, coins=Coins(pp=1)))
result = session.execute(UseFeature(feature_id="gatekeeper"))
print([event.code for event in result.events][:3])
# ['session.items.removed', 'session.items.removed', 'exploration.feature.used']
print(hild.inventory.purse.value_cp, osric.inventory.purse.value_cp)
# 0 200
assert session.execute(OpenDoor(direction=Direction.EAST)).accepted
```

To charge for each crossing, clear the flag with a trigger that fires when the party arrives on the other side.

### An act in town

A patron, a tavern's gossip, or a scholar who reads old letters belongs in the town. List each one in [`TownSpec.features`][osrlib.crawl.adventure.TownSpec.features] as a `custom` feature with its acts, and everything in [Offering several acts](#offering-several-acts) works there too. The party reaches every feature of the town, whether it's in the tavern or the temple, and the player view lists them in [`PlayerView.town_features`][osrlib.crawl.views.PlayerView.town_features]. A pattern for one leaves out `dungeon_id` and `level_number`.

Here a patron gives the party a letter with a text for its carrier to read, and the town lists its two places by name:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.items import GearTemplate
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownServiceSpec, TownSpec
from osrlib.crawl.commands import GrantItem, PurchaseHealing, SetFlag, UseFeature
from osrlib.crawl.dungeon import DungeonSpec, FeatureSpec, FeatureUseSpec, LevelSpec
from osrlib.crawl.gates import FlagEqualsCondition
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import FeatureUsedPattern, TriggerSpec
from osrlib.crawl.views import build_player_view
from osrlib.messages import format_message

letter = GearTemplate(
    id="reeves_letter",
    name="Reeve's letter",
    weight_coins=0,
    cost_gp=0,
    description='"To the miller: give the bearers the key, and ask nothing."',
)
reeve = FeatureSpec(
    id="reeve",
    kind="custom",
    description="The reeve sits under the oak with a tally stick.",
    uses=(
        FeatureUseSpec(
            id="take_job",
            label="Ask about the mill",
            shown_when=(FlagEqualsCondition(key="mill.job", value=True, negate=True),),
            narrative=NarrativeBlock(success='"Nobody comes back from it. Take this to the miller."'),
        ),
        FeatureUseSpec(
            id="ask_pay",
            label="Ask about the pay",
            narrative=NarrativeBlock(success='"Fifty gold, when the wheel turns again."'),
        ),
    ),
)
town = TownSpec(
    name="Millbrook",
    offered_services=(
        TownServiceSpec(kind="outfitter", name="Odd's Chandlery", description="Rope, oil, and gossip."),
        TownServiceSpec(kind="treasure_buyer", name="The Sign of the Scales"),
    ),
    features=(reeve,),
)
job_taken = TriggerSpec(
    id="job-taken",
    when=FeatureUsedPattern(feature_id="reeve", use_id="take_job"),  # no dungeon and no level: the town
    consequences=(
        SetFlag(key="mill.job", value=True),
        GrantItem(character_id="@first", item_id="reeves_letter"),
    ),
)
mill = DungeonSpec(id="mill", name="The Mill", levels=(LevelSpec(number=1, width=1, height=1, entrance=(0, 0)),))
adventure = Adventure(name="The Still Wheel", town=town, dungeons=(mill,), items=(letter,), triggers=(job_taken,))

creation = RngStreams(master_seed=12).get(CHARACTER_CREATION_STREAM)
hero = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=creation)
session = GameSession.new(Party(members=[hero.character]), adventure, seed=12)
session.register_listener(Interpreter(session))

(shown,) = build_player_view(session).town_features
print(shown.description, [act.label for act in shown.uses])
# The reeve sits under the oak with a tally stick. ['Ask about the mill', 'Ask about the pay']

result = session.execute(UseFeature(feature_id=shown.id, use_id=shown.uses[0].id))
print(format_message(result.events[0]))
# The party acts: Ask about the mill. "Nobody comes back from it. Take this to the miller."

# The view shows the letter's text to whoever carries it.
view = build_player_view(session)
print([act.label for act in view.town_features[0].uses])
# ['Ask about the pay']
for item in view.party[0].inventory["items"]:
    if item["template"]["id"] == "reeves_letter":
        print(item["template"]["description"])
# "To the miller: give the bearers the key, and ask nothing."

# Millbrook lists its places, and none is a temple.
print([(place.kind.value, place.name) for place in view.town_offered_services])
# [('outfitter', "Odd's Chandlery"), ('treasure_buyer', 'The Sign of the Scales')]
refused = session.execute(PurchaseHealing(character_id=hero.character.id, service="cure_light_wounds"))
print(refused.rejections[0].code, refused.rejections[0].params)
# town.service.not_offered {'kind': 'temple'}
```

The town has no map, nothing to open, and nothing that springs, so [`TownSpec`][osrlib.crawl.adventure.TownSpec] raises `ValueError` for a feature of another kind, and for one with a `cell`, a `trap`, or treasure. The turns an act takes pass with no wandering-monster checks.

[`TownSpec.offered_services`][osrlib.crawl.adventure.TownSpec.offered_services] is optional. A town that lists at least one place refuses the commands of every kind it doesn't list. A town that lists none offers them all: gear, healing, the sale of treasure, coin exchange, and hiring. [`TownServiceKind`][osrlib.crawl.commands.TownServiceKind] describes the kinds and the commands each one needs.

### Rolling for a result

[`RollFlag`][osrlib.crawl.commands.RollFlag] rolls dice and stores the total in a flag. Use it as a consequence when a module's roll chooses between several results, such as the three rumours in [Offering several acts](#offering-several-acts). Write one trigger for each result, with a [`FlagSetPattern`][osrlib.crawl.triggers.FlagSetPattern] on the flag and the number. For a range, such as "on a 1 or 2", leave the pattern's `value` unset and test the flag with a [`FlagAtLeastCondition`][osrlib.crawl.gates.FlagAtLeastCondition], negated for the low end.

Every run of the consequence rolls again and replaces the flag's value, so a repeatable trigger tells a new rumour each time. The dice come from the stream [`RollDice`][osrlib.crawl.commands.RollDice] uses, so the rules' dice don't change, and only the referee sees the roll. For one thing that happens or doesn't, with no result to keep, use [`chance_in_six`](#firing-on-a-chance) instead.

### Trapping a feature

An idol that curses whoever touches it, a chest lid with a needle under it, and an altar that burns the unfaithful all strike one member, the one who acted. Put a [`TrapSpec`][osrlib.crawl.dungeon.TrapSpec] with `kind="treasure"` and `trigger="open"` in the `trap` of a `custom` feature, and the trap can spring each time the party works the feature, whichever act it chose, until it has sprung once. The chance is the trap's `chance_in_six`, 2 in 6 by default.

The trap strikes the member that [`UseFeature.character_id`][osrlib.crawl.commands.UseFeature.character_id] names. When the command names nobody, it strikes the first living member in marching order who can act. A client can ask the players who does the act and read [`FeatureUseView.member_rejections`][osrlib.crawl.views.FeatureUseView.member_rejections] to leave out the members who can't. The [`FeatureUsedEvent`][osrlib.crawl.events.FeatureUsedEvent] states who acted in its `character_id`.

Within one use, the session checks the gate, takes the price, springs the trap, and then emits the `FeatureUsedEvent` that the triggers match. A member the trap kills still did the act, so its triggers fire. A `custom` feature with a trap and no use fails validation, because nothing could spring the trap.

The trap can also spring when the party works the feature in front of indifferent or friendly monsters. If it moves the party, the encounter ends first, as with [`PartWays`][osrlib.crawl.commands.PartWays]: a keyed group stays in its area and remembers its stance. Any other trap leaves the encounter open and the monsters' stance as it was.

A trap has two texts for the players. [`sprung_text`][osrlib.crawl.dungeon.TrapSpec.sprung_text] is what they read when it springs, and [`found_text`][osrlib.crawl.dungeon.TrapSpec.found_text] is what they read when a search or a thief finds it. Each arrives in the `narrative` of the [`TrapEvent`][osrlib.crawl.events.TrapEvent]. A thief can only inspect a treasure cache, so a trap on a `custom` feature is never found before it springs. Validation refuses a `found_text` on one.

To have a place read differently once its trap has sprung, give its `description_when` a [`TrapStateCondition`][osrlib.crawl.gates.TrapStateCondition], as [Change a description as the adventure changes](module-text.md#change-a-description-as-the-adventure-changes) shows. It needs no trigger and no flag.

### Cursing the member who acts

A trap springs once, on a chance. For a hazard that strikes every time, or that follows something other than a use, write an [`ApplyHazard`][osrlib.crawl.commands.ApplyHazard] consequence. Its `effect` is the same [`TrapEffect`][osrlib.crawl.dungeon.TrapEffect] a trap has, so it can call for a saving throw, deal damage, poison, or give a condition, and its `text` is what the players read. Its `character_ids` are selectors, and `"@actor"` is the member who did what the trigger matched.

A `TrapEffect` can also leave a [`LastingModifier`][osrlib.crawl.dungeon.LastingModifier] on the member: a bonus or a penalty with an `id` for the adventure and a `label` for the players. It lasts for its duration or, with no duration, until a [`LiftModifier`][osrlib.crawl.commands.LiftModifier] names its `id`. An [`EffectActiveCondition`][osrlib.crawl.gates.EffectActiveCondition] whose `kind` is that `id` holds while a member has the modifier. Set its [`curse`][osrlib.crawl.dungeon.LastingModifier.curse] to `True`, and a cleric's *remove curse* lifts it too, whether a member casts the spell, someone reads it from a scroll, or the party buys it at the temple. Here an idol curses whoever touches it, and the cure is a shrine that offers a prayer only while someone needs it, or a cleric's *remove curse*:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.effects import ModifierSpec
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    ApplyHazard,
    EnterDungeon,
    GrantCoins,
    LiftModifier,
    PurchaseHealing,
    TravelToTown,
    UseFeature,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    DungeonSpec,
    FeatureSpec,
    FeatureUseSpec,
    LastingModifier,
    LevelSpec,
    TrapEffect,
    WanderingSpec,
)
from osrlib.crawl.events import player_copy
from osrlib.crawl.gates import EffectActiveCondition
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import ACTOR_SELECTOR, PARTY_SELECTOR, FeatureUsedPattern, TriggerSpec
from osrlib.crawl.views import build_player_view
from osrlib.messages import format_message

curse = LastingModifier(
    id="idol_curse",
    label="The idol's curse",
    modifiers=(ModifierSpec(kind="attack_bonus", value=-2),),
    curse=True,  # *remove curse* lifts it, as well as the shrine
)

idol = FeatureSpec(
    id="idol",
    kind="custom",
    description="A squat stone idol with chips of jet for eyes.",
    use=FeatureUseSpec(label="Touch the idol"),
)
shrine = FeatureSpec(
    id="shrine",
    kind="custom",
    description="A shrine to a kinder god, with a dry basin before it.",
    use=FeatureUseSpec(
        label="Pray to be freed of the curse",
        shown_when=(EffectActiveCondition(kind="idol_curse"),),
        narrative=NarrativeBlock(success="The basin fills with clear water, and drains again."),
    ),
)

touched = TriggerSpec(
    id="idol-curses",
    when=FeatureUsedPattern(dungeon_id="crypt", level_number=1, feature_id="idol"),
    consequences=(
        ApplyHazard(
            character_ids=(ACTOR_SELECTOR,),
            effect=TrapEffect(modifier=curse),
            text="The jet eyes flare, and a cold weight settles on your sword arm.",
        ),
    ),
    repeatable=True,
)
prayed = TriggerSpec(
    id="shrine-frees",
    when=FeatureUsedPattern(dungeon_id="crypt", level_number=1, feature_id="shrine"),
    consequences=(LiftModifier(character_ids=(PARTY_SELECTOR,), modifier_id="idol_curse"),),
    repeatable=True,
)

level = LevelSpec(
    number=1,
    width=1,
    height=1,
    entrance=(0, 0),
    areas=(AreaSpec(id="crypt_hall", name="Crypt hall", cells=((0, 0),), features=(idol, shrine)),),
    wandering=WanderingSpec(chance_in_six=0),
)
adventure = Adventure(
    name="The Jet-Eyed Idol",
    town=TownSpec(name="Threshold"),
    dungeons=(DungeonSpec(id="crypt", name="The crypt", levels=(level,)),),
    triggers=(touched, prayed),
)

ruleset = Ruleset()
stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
members = [
    create_character(
        name=name,
        class_id="fighter",
        alignment=Alignment.NEUTRAL,
        ruleset=ruleset,
        stream=stream,
    ).character
    for name in ("Hild", "Osric")
]
session = GameSession.new(Party(members=members), adventure, seed=7, ruleset=ruleset)
session.register_listener(Interpreter(session))
session.execute(EnterDungeon(dungeon_id="crypt"))


def players_read(result):
    copies = [player_copy(event) for event in result.events]
    return "\n".join(format_message(copy) for copy in copies if copy is not None)


# Osric touches the idol, and the curse falls on Osric alone.
osric = session.party.members[1]
print(players_read(session.execute(UseFeature(feature_id="idol", character_id=osric.id))))
# The party acts: Touch the idol.
# A hazard strikes character-0002. The jet eyes flare, and a cold weight settles on your sword arm.
# character-0002 now carries The idol's curse.

# The view shows who has it, what the author calls it, and what it does.
(effect,) = build_player_view(session).effects
print(effect.character_id, effect.label, [(change.kind, change.value) for change in effect.modifiers])
# character-0002 The idol's curse [('attack_bonus', -2)]

# Somebody has the curse now, so the shrine offers its prayer. It lifts the curse, and the offer goes.
print(players_read(session.execute(UseFeature(feature_id="shrine"))))
# The party acts: Pray to be freed of the curse. The basin fills with clear water, and drains again.
# character-0002 is free of The idol's curse.
print(build_player_view(session).effects)
# ()
print([len(feature.uses) for feature in build_player_view(session).explored[0].features])
# [1, 0]

# Osric touches the idol again, and this time the party goes to the temple. The cleric casts *remove curse*.
session.execute(UseFeature(feature_id="idol", character_id=osric.id))
session.execute(GrantCoins(character_id=osric.id, coins={"gp": 200}))
session.execute(TravelToTown())
healed = session.execute(PurchaseHealing(character_id=osric.id, service="remove_curse"))
print([event.code for event in healed.events if event.code.startswith("party.modifier.")])
# ['party.modifier.lifted']
print(build_player_view(session).effects)
# ()
```

The players never see the `id`. They see the `label` and the numbers in [`PlayerView.effects`][osrlib.crawl.views.PlayerView.effects], and a [`LastingModifierEvent`][osrlib.crawl.events.LastingModifierEvent] when the modifier is laid, is lifted, or runs out. The attack bonus, the saves, and the armour class on the member's sheet don't include it, as they don't include a spell's bonus, so show the entry beside them.

A lasting modifier can change attack rolls, damage, saving throws, and armour class, or set the member's Strength. When two set a member's Strength, the one laid earliest applies. A member who passes the hazard's saving throw doesn't get it. It counts as a spell's modifier does: only the largest bonus and the largest penalty on a kind of roll apply. *Dispel magic* never ends one, and *remove curse* ends only one with `curse` set. One cast lifts every such curse from its target, together with the curses of their cursed items. The players aren't told which modifiers are curses, so name it in the `label`.

An `ApplyHazard` without a `transition` works in every mode except `returning`. A transition requires a dungeon. It works while exploring or in a dungeon encounter with indifferent or friendly monsters. That encounter ends before the party moves, as when a trap's chute drops it, so an `EndEncounter` after the hazard finds nothing to end and is dropped with a note, unless the party landed in another encounter, which it then ends. In front of any other monsters, in town, or on a hex, the interpreter drops the hazard with a note. Validation follows the trigger's consequences in order and refuses such a hazard where the party would be in town, on a hex, or in an encounter:

- In a trigger on an `EncounterStartedPattern`, a `StanceChangedPattern`, or a `ParleyAnsweredPattern`, put an `EndEncounter` before it. Without one, the hazard would run only when the monsters happen to be calm.
- After a `SpawnMonsters` or a `SpawnNpcParty` in the same trigger, put an `EndEncounter` between the two.
- In a trigger on a `HexEnteredPattern`, a `TownEnteredPattern`, a `TreasureSoldPattern`, or a `FeatureUsedPattern` for a feature of the town, or after a `PlaceParty` to town or a hex, put a `PlaceParty` into a dungeon before it.

A quest can complete anywhere, so validation accepts such a hazard as a quest's reward, unless an earlier reward puts the party in town, on a hex, or in an encounter. If the quest completes in town, on a hex, in front of monsters that aren't calm, or in a victory, the interpreter drops the hazard with a note.

A modifier stays on a member who dies, and they still have it if they're raised. A `LiftModifier` to `"@party"` or `"@actor"` frees the dead as well as the living, so a cure the party pays for always reaches whoever needs it.

### Consequences, selectors, and visibility

When a trigger fires, `Interpreter` executes referee commands stamped with `source="trigger:{id}"` in this order:

1. [`MarkTriggerFired`][osrlib.crawl.commands.MarkTriggerFired] with `narrative.fired` (if set).
2. Each command in `consequences`, in authored order.
3. [`AddJournalEntry`][osrlib.crawl.commands.AddJournalEntry] with `narrative.journal` (if set).

`consequences` accepts any [`ConsequenceCommand`][osrlib.crawl.commands.ConsequenceCommand]: `GrantItem` (for mundane equipment or unidentified magic items), `GrantCoins`, `GrantValuable` (for a gem or a piece of jewellery), `ApplyHazard` (which strikes members as a trap does), `LiftModifier` (which ends a lasting modifier), `DamageMember`, `HealMember`, `RemoveItem`, `RemoveCoins`, `AwardXP`, `SetFlag`, `IncrementFlag`, `RollFlag` (which stores a dice total in a flag), `SpawnMonsters` (which adds reinforcements when an encounter is already open), `SpawnNpcParty`, `SetDoorState`, `SetTrapState`, `SetHiddenState` (which reveals a hidden cache or transition, such as stairs that appear when the party turns a statue), `PlaceParty`, `AdvanceTime`, `EndEncounter`, `ResolveArea`, `JoinParty`, `LeaveParty`, and `CheckLoyalty` (which has the party's retainers check loyalty).

To [start an encounter on the road](overland-travel.md#fight-in-the-open), use `SpawnMonsters` or `SpawnNpcParty` as a consequence while the party is in `traveling`. For example, `SpawnMonsters(template_id="orc", count_fixed=4, distance_feet=180)` puts four orcs 60 yards away. If a later consequence ends the encounter, the party is still on that hex.

A consequence can roll dice where a module's key does. Give `GrantCoins` a `coins_dice` such as `"1d6x100"` and a `denomination` in place of `coins` for "the idol pays 1d6 x 100 gold pieces", give `DamageMember` or `HealMember` an `amount_dice` such as `"1d6"` in place of `amount` for "the roof falls on the party" or "the spring heals 1d6", and give `AdvanceTime` an `n_dice` such as `"1d4"` in place of `n` for "1d4 turns pass". `SpawnMonsters` already rolls its `count_dice`. The session rolls the dice when it runs the command, on [`ADJUDICATION_STREAM`][osrlib.crawl.session.ADJUDICATION_STREAM], the stream `RollDice` uses, so the rules' streams draw as they would without the roll. The command log records the command with its expression, and a replay runs it at the same place in that stream, so it rolls the same. A roll below 1 counts as 1, and a document whose expression can't roll above 0, such as `"1d4-4"`, fails validation when it loads, because its dice would never change the result. With `character_id="@party"`, the interpreter issues one command for each living member in marching order, and each rolls its own dice, so each member takes their own 1d6. The referee sees the dice in a `DiceRolledEvent`, and the players see the coins, the damage, the healing, or what the time passing does.

To leave a reward for the party to pick up, omit `character_id` from `GrantItem`, `GrantCoins`, or `GrantValuable`. The reward joins the pile on the party's cell or hex. For example, `GrantItem(item_id="lantern")` puts one lantern on the ground. An `ItemAcquiredPattern` for the lantern matches when a member takes it. In town a grant needs a recipient or the game refuses it with `session.grant.no_floor`.

With a recipient, `GrantValuable` gives a member a gem or a piece of jewellery of a stated `kind`, with the `name` and `phrase` the players read, a `value_gp`, and a `weight_coins`, for "the hermit gives the party a pearl worth 100 gp". Leave `value_gp` unset to roll the value on the treasure tables, as treasure generation does, and leave `weight_coins` unset for the weight of a rolled piece of that kind. The piece arrives in the member's valuables as treasure does, and the players see its name and its value there.

To clear a keyed room before the party gets there, send [`ResolveArea`][osrlib.crawl.commands.ResolveArea] with the room's `dungeon_id`, `level_number`, and `area_id`. A trigger on a flag can send it, such as when the party frees the prisoners whose guards then leave. It marks the area resolved, so no monsters spawn when the party walks in and the area's treasure caches aren't guarded, and it forgets any survivors the party met there. It's a referee ruling, so the players see no event. The session refuses it while the area's own encounter is open, with `session.area.encounter_open`, because `EndEncounter` with `resolve_area=True` closes that one. It's accepted for an area that is already resolved and changes nothing, so a repeatable trigger can send it. A trigger on the area's own entry that sends it is refused with `session.area.encounter_open` when the party finds the monsters home, because their encounter opened in the same command, and it resolves the area when the keyed encounter's `requires` finds them away. Resolving a lair whose monsters the party never met leaves no lair hoard, because the hoard is rolled when the monsters first spawn, so put a `treasure_cache` in a room you clear this way if treasure should stay behind. For monsters that are away only for a while, or there only while something holds, use the keyed encounter's `requires` instead, as [Building an adventure](../getting-started/building-an-adventure.md#how-a-keyed-room-behaves-across-visits) describes.

Because character IDs are assigned per session, consequence commands that target a character must use a selector string, or the `id` of one of the adventure's characters, rather than a literal character ID (literal IDs fail adventure validation):

- [`PARTY_SELECTOR`][osrlib.crawl.triggers.PARTY_SELECTOR] (`"@party"`): expands to one command per living party member in marching order.
- [`FIRST_LIVING_SELECTOR`][osrlib.crawl.triggers.FIRST_LIVING_SELECTOR] (`"@first"`): targets the first living party member in marching order.
- [`ACTOR_SELECTOR`][osrlib.crawl.triggers.ACTOR_SELECTOR] (`"@actor"`): targets the member who did what the trigger matched. It's valid only in a trigger on a `FeatureUsedPattern` (who worked the feature), an `ItemAcquiredPattern` (who got the item), a `ParleyAnsweredPattern` (who spoke), or a `MemberJoinedPattern` (who joined). If that member is dead by then, a grant goes to the first living member whose pack the players see, and the interpreter drops a hazard, damage, or healing with a note. An `AwardXP` still pays the dead member, and a `LiftModifier` still frees them.
- [`CARRIER_SELECTOR`][osrlib.crawl.triggers.CARRIER_SELECTOR] (`"@carrier"`, valid only on `RemoveItem`): targets the first living member in marching order carrying that item, or carrying the valuable that `item_id` names by its authored id. A magic item's catalog id works too, with a `quantity` of 1. A stack of magic ammunition counts as one item, so the removal takes the whole stack.
- [`RETAINERS_SELECTOR`][osrlib.crawl.triggers.RETAINERS_SELECTOR] (`"@retainers"`, the only address a `CheckLoyalty` accepts, in its `member_id`): expands to one command per retainer who is alive and isn't deserting, in marching order.
- A [`CharacterSpec.id`][osrlib.crawl.adventure.CharacterSpec.id], such as `"marsh-guide"`: targets that companion, whether the players or the referee control them. When they aren't in the party, the command is dropped with a note. A `JoinParty` sent during an encounter waits, so a command for the same companion that follows it in the same consequences is dropped.

An `ApplyHazard` and a `LiftModifier` take `"@party"`, `"@first"`, `"@actor"`, and a `CharacterSpec.id` in `character_ids`, and the interpreter sends one command for all the members they name, so the players read its text once. A hazard leaves out petrified members, and a lift leaves out members who don't have the modifier.

A gift to `"@actor"` when someone joins the party can go to the wrong person. The referee controls a companion who joins, and the players can't see that companion's pack, so the grant goes to the first living member whose pack they do see. In a trigger on `MemberJoinedPattern(character_ref="guide")`, `GrantItem(character_id="@actor", item_id="rope")` gives the rope to the leader of the party and not to the guide. To have the guide arrive with a rope, list it with the rest of their gear in the `item_ids` of their entry in the adventure's `characters`.

For a danger the session can't see, such as a dragon that wakes or a bridge that starts to give way, send `CheckLoyalty(member_id="@retainers", modifier=-1)`. Each retainer rolls 2d6 against their loyalty with the modifier added to the score, and one who fails deserts: the referee takes their orders, and they leave the party with what they carry once no encounter is open and a player character stands. A party with no retainers rolls nothing, and the interpreter records no note for it.

When the players choose to pay, use a [price](#charging-a-price), which draws on every purse and refuses the act when the party can't pay. When a trigger takes coin without asking, such as a thief in a crowd, write a `RemoveCoins` with `value_cp`, the price in copper pieces, rather than with `coins`. You can't know which coins the party will carry, and `coins` takes exactly the denominations it names, so a member with only gold can't pay `coins=Coins(sp=5)`. `RemoveCoins(character_id="@first", value_cp=50)` takes 5 sp worth from the first living member's coins, smallest coins first, and gives the change back as the fewest coins. The session refuses it with `items.coins.insufficient_value` only when the member's whole purse is worth less.

The two narrative beats target different audiences: `narrative.fired` attaches to `TriggerFiredEvent` (`Visibility.REFEREE`), whereas `narrative.journal` creates a player-visible journal entry exposed in [`PlayerView`][osrlib.crawl.views.PlayerView].

### When a consequence fails

If the session rejects an individual consequence (for example, `SpawnNpcParty` during an open encounter, `RemoveCoins` when the target lacks enough coins, or `RemoveItem` with `"@carrier"` when nobody carries the item), `Interpreter` skips only that consequence, logs a [`RecordNote`][osrlib.crawl.commands.RecordNote] naming the trigger, consequence index, command type, and rejection code or reason, and continues running the remaining consequences without retrying later.

To prevent infinite trigger loops, `Interpreter` bounds reaction depth. Player commands execute at depth `0`, and each triggered or quest-driven command runs at `depth + 1`. At depth `5` or deeper, `Interpreter` suppresses further firings and logs a `RecordNote` instead of executing `MarkTriggerFired`, so a once-only trigger halted by the depth cap can still fire on a later turn.

`Interpreter` also bounds the size of a cascade. For one command that it didn't issue itself, it issues at most 1,000 commands, its notes included. A rest of several days has this limit for each day. At the limit it records one `RecordNote` and issues nothing more for that command. Every command issued before the limit stands, and a trigger whose firing the limit held back counts as not fired. The adventures osrlib ships never make it issue more than 12 commands for one command, so only triggers that feed each other, such as two repeatable triggers that each set the flag the other watches, reach the limit. Give such a pair a condition that stops it, such as a `FlagAtLeastCondition` on a count.

What those commands create has a limit too. For one command that a player or the referee sends, however many days it covers, an adventure's triggers and quests create at most 1,000 monsters and NPC adventurers together, and grant at most 10,000 items:

- A command counts for the most it can create: the highest total of its dice, the `quantity` of a [`GrantItem`][osrlib.crawl.commands.GrantItem], or the number of `item_ids` of a character who joins. A hazard that drops the party somewhere else counts for the 100 monsters a room there can hold.
- A command that could pass the limit isn't issued at all, so it rolls nothing and changes nothing. The same goes for each later one that creates the same thing, even one that would fit. One `RecordNote` says so, and the commands that create nothing still run.
- A command that the session refuses doesn't count, and neither does one that the referee or your game sends itself. The monsters of a room the party walks into, or of a wandering check, don't count either: each of those has its own limit of 100.

## Authoring a quest

Add [`QuestSpec`][osrlib.crawl.quests.QuestSpec] entries to `Adventure.quests` to track multi-step objectives and rewards. The same registered [`Interpreter`][osrlib.crawl.interpreter.Interpreter] evaluates `Adventure.quests` in document order *after* checking all triggers for an event, so flag or item changes from a trigger are already in place when quest clauses run.

Quest rules use [`TriggerClause`][osrlib.crawl.quests.TriggerClause], which pairs `pattern` (any trigger pattern above) with optional `conditions`:

```{.python .no-run}
--8<-- "examples/tui_crawler/content.py:fetch-quest"
```

### Bundled quest items

A quest object is either a bundled item or a named valuable. Make it a bundled [`GearTemplate`][osrlib.core.items.GearTemplate] in `Adventure.items` when it has no sale value, such as the Jade Idol above or the brass key in [the complete program](#the-complete-program). Make it a valuable with an id when the party can sell it or it counts toward treasure experience, as [A valuable as a quest object](#a-valuable-as-a-quest-object) shows. Acquisition events report a mundane item by its catalog ID, which [`ItemAcquiredPattern`][osrlib.crawl.triggers.ItemAcquiredPattern] and [`HasItemCondition`][osrlib.crawl.gates.HasItemCondition] match:

```{.python .no-run}
--8<-- "examples/tui_crawler/content.py:bundled-idol"
```

Place the item in a cache with `item_ids=("jade-idol",)`, match pickup with `ItemAcquiredPattern`, and guard the return objective with `TownEnteredPattern` plus `HasItemCondition(item_id="jade-idol")` so returning empty-handed does not complete the quest. Setting `cost_gp=0` has no shop side effects because the town shop stocks only built-in SRD equipment and rejects bundled IDs with `items.purchase.not_stocked` (see [bundling custom items](authoring-custom-content.md#bundling-custom-items-with-an-adventure)).

### A valuable as a quest object

A gem or a piece of jewellery has a sale value and a weight, which a bundled item doesn't. To name one in a trigger, a condition, or a removal, give its [`ValuableSpec`][osrlib.crawl.dungeon.ValuableSpec] an [`id`][osrlib.crawl.dungeon.ValuableSpec.id], and write that id where you'd write an item's catalog id: in an `ItemAcquiredPattern`, a `HasItemCondition` on a trigger, a quest clause, or a gate, and a `RemoveItem`. When the party takes the piece, the [`ValuableInstance`][osrlib.core.items.ValuableInstance] the member carries keeps the id in `authored_id`, through gives, drops, pick-ups, and saves. A piece that a `GrantValuable` gives the party can have an [`id`][osrlib.crawl.commands.GrantValuable.id] too, and you name it the same way. The condition holds while a member carries the piece, and stops holding once the party sells it, a removal takes it, or a gate takes it as a toll. The events list the piece by its instance id, such as `"valuable-0001"`, and an `ItemAcquiredEvent` also has its authored id in `valuable_authored_ids`, which the pattern matches on.

Here a collector pays for the idol on delivery. A `town_entered` trigger with a `has_item` condition on the idol fires only when the party comes home carrying it, takes it from whoever carries it with `"@carrier"`, and pays the first member:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.events import Visibility
from osrlib.core.items import Coins
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import EnterDungeon, GrantCoins, RemoveItem, TakeTreasure, TravelToTown
from osrlib.crawl.dungeon import AreaSpec, DungeonSpec, FeatureSpec, LevelSpec, ValuableSpec
from osrlib.crawl.gates import HasItemCondition
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import CARRIER_SELECTOR, FIRST_LIVING_SELECTOR, TownEnteredPattern, TriggerSpec
from osrlib.data import load_equipment, load_monsters

# The idol is a piece of jewellery with a sale value and a weight, and an id the triggers can name.
idol = ValuableSpec(id="jade_idol", kind="jewellery", name="Jade idol", value_gp=500, weight_coins=10)
altar = FeatureSpec(id="altar", kind="treasure_cache", cell=(0, 0), valuables=(idol,))
level = LevelSpec(
    number=1,
    width=1,
    height=1,
    entrance=(0, 0),
    areas=(AreaSpec(id="shrine", name="Shrine", cells=((0, 0),), features=(altar,)),),
)

# The collector pays on delivery: the party comes home carrying the idol, and he takes it.
delivery = TriggerSpec(
    id="idol-delivered",
    when=TownEnteredPattern(),
    conditions=(HasItemCondition(item_id="jade_idol"),),
    consequences=(
        RemoveItem(character_id=CARRIER_SELECTOR, item_id="jade_idol"),
        GrantCoins(character_id=FIRST_LIVING_SELECTOR, coins=Coins(gp=1000)),
    ),
    narrative=NarrativeBlock(journal="The collector weighs the idol in both hands and counts out a thousand gold."),
)

adventure = Adventure(
    name="The Collector's Idol",
    town=TownSpec(name="Startingdale", travel_turns={"shrine": 1}),
    dungeons=(DungeonSpec(id="shrine", name="The Shrine", levels=(level,)),),
    triggers=(delivery,),
)
validate_adventure(adventure, load_monsters(), load_equipment())

rules = Ruleset()
creation = RngStreams(master_seed=11).get(CHARACTER_CREATION_STREAM)
hero = create_character(name="Brakka", class_id="dwarf", alignment=Alignment.LAWFUL, ruleset=rules, stream=creation)
session = GameSession.new(Party(members=[hero.character]), adventure, seed=11)
session.register_listener(Interpreter(session))

session.execute(EnterDungeon(dungeon_id="shrine"))
(cache,) = session.view(Visibility.PLAYER).explored[0].features
session.execute(TakeTreasure(feature_id=cache.id))

# The piece Brakka carries remembers the id the author gave it.
brakka = session.party.members[0]
(carried,) = brakka.inventory.valuables
print(carried.authored_id, carried.instance_id)
# jade_idol valuable-0001
gold = brakka.inventory.purse.gp

session.execute(TravelToTown())
assert session.fired_triggers == ["idol-delivered"]
assert brakka.inventory.valuables == []
assert brakka.inventory.purse.gp == gold + 1000
print(session.journal[-1].text)
# The collector weighs the idol in both hands and counts out a thousand gold.
```

A party that comes home without the idol, because it left the idol in a pile or a gate took it, doesn't satisfy the condition, so the collector pays nothing, and the trigger waits for a later return. A `RemoveItem` that names a valuable by its id takes the one piece, so its `quantity` stays 1, and `validate_adventure` refuses a larger one. [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] also checks that no two valuables in the adventure share an id, and that no item in the equipment catalog, the adventure's bundled items, or the magic-item catalog has it, so one id names one thing. In play the id names the valuable alone: a member who carries an item with the same catalog id, such as gear another adventure bundled, doesn't satisfy the condition, and neither `"@carrier"` nor a gate's toll takes that item. A `GrantItem` can't name a valuable, and neither can a door's `key_item_id`. To give the party a gem or a piece of jewellery, use `GrantValuable`, and give the grant an [`id`][osrlib.crawl.commands.GrantValuable.id] when a pattern, a condition, or a removal has to name the piece.

#### Selling a quest object

The party can sell a valuable but can't buy it back, so the session refuses to sell one that the adventure still depends on, with `town.sell.still_needed`. The adventure depends on a valuable that a gate, a price, a trigger that can still fire, or a clause of an unfinished quest names, whether in a condition, an [`ItemAcquiredPattern`][osrlib.crawl.triggers.ItemAcquiredPattern], or a [`TreasureSoldPattern`][osrlib.crawl.triggers.TreasureSoldPattern]. A quest's `failure`, its `activation` once the quest is active, an objective that's complete, and the `reveal_when` of an objective that's already revealed don't count. You write nothing to get that protection.

To let the party sell the piece, say what the sale does. Write a [`TreasureSoldPattern`][osrlib.crawl.triggers.TreasureSoldPattern] with its id in a trigger, a quest's `failure`, or an objective:

```python
from osrlib.crawl.commands import SetFlag
from osrlib.crawl.gates import HasItemCondition
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.triggers import AreaEnteredPattern, ItemAcquiredPattern, TreasureSoldPattern, TriggerSpec

sold = TreasureSoldPattern(item_id="jade_idol")

# The party can take the money, and the errand fails when it does.
errand = QuestSpec(
    id="return-idol",
    name="The Idol's Return",
    activation=TriggerClause(pattern=ItemAcquiredPattern(item_id="jade_idol")),
    objectives=(
        ObjectiveSpec(
            id="at-the-altar",
            when=TriggerClause(
                pattern=AreaEnteredPattern(dungeon_id="barrow", level_number=1, area_id="altar"),
                conditions=(HasItemCondition(item_id="jade_idol"),),
            ),
        ),
    ),
    failure=TriggerClause(pattern=sold),
)

# Word of the sale gets around.
rumour = TriggerSpec(id="idol-sold", when=sold, consequences=(SetFlag(key="idol.sold", value=True),))
print(errand.failure.pattern.item_id, rumour.when.pattern_type)
# jade_idol treasure_sold
```

The pattern lifts the refusal only while it can still match:

- A trigger lifts it while it's `repeatable` or hasn't fired.
- An inactive quest lifts it only with its `activation`.
- An active quest lifts it with its `failure`, with an objective that isn't complete, and with the `reveal_when` of a hidden objective.

The conditions beside the pattern also have to hold once the sale is done, and the session works that out before it sells anything. To sell the idol only once a buyer has asked for it, put a [`FlagEqualsCondition`][osrlib.crawl.gates.FlagEqualsCondition] beside the pattern, and the session refuses the sale until the flag is set.

The sale itself changes what the party carries and its coin:

- A [`HasItemCondition`][osrlib.crawl.gates.HasItemCondition] for the piece itself doesn't hold after the sale, so negate it or leave it out. One for something else, such as a letter of introduction, needs the party to carry it.
- A [`PartyCoinCondition`][osrlib.crawl.gates.PartyCoinCondition] counts the price of the piece, unless a companion the referee controls sells it. The party can't spend from that companion's purse.
- When one command sells several pieces, the conditions have to hold once all of them are sold.

The roll of a trigger's `chance_in_six` comes after the sale, so a trigger that rolls can miss a sale that went through.

A town that lists its places needs a `"treasure_buyer"` for the pattern to match, and [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports one without it. The players see which pieces the town won't buy in [`PlayerView.town_sell_rejections`][osrlib.crawl.views.PlayerView.town_sell_rejections].

### Activation and hidden objectives

Set `activation` to a `TriggerClause` to start the quest when an event matches (recording `narrative.offer` on the activation event and in `session.journal`), or omit `activation` to make the quest active as soon as `GameSession.new` creates the session (in which case `PlayerView.quests` displays `offer` immediately, with no activation event or initial journal entry).

Each quest defines at least one [`ObjectiveSpec`][osrlib.crawl.quests.ObjectiveSpec] in `objectives`. Set `hidden=True` to omit an objective from `PlayerView.quests` until either its optional `reveal_when` clause matches or its `when` completion clause matches (completing a hidden objective reveals it automatically). Validation rejects `reveal_when` when `hidden=False`.

### The completion rule and the ending

Use `completion` to decide which objectives the party must meet. The default, `"all"`, requires every objective. With `"any"`, the first objective the party meets completes the quest.

Set `concludes_adventure=True` on a quest that can win the adventure. Choose [`wins_on`][osrlib.crawl.quests.QuestSpec.wins_on] by deciding where the party reaches safety. For example, suppose the party has to find a chapel in the barrow.

- Choose `"return"` (the default) if getting out alive is part of the adventure. Finding the chapel completes the quest. The party can still fight, collect treasure, or die on the way out. The party wins when the quest is complete and it's in the home town with no open trip. [`winning_town="any"`](ruleset-options.md#documented-adaptations) lets it win in any town on the map. An objective that requires `TownEnteredPattern()` still requires entry into the home town.
- Choose `"completion"` if the chapel itself is a sanctuary. Finding it ends any open encounter as [`EndEncounter(outcome="departed")`][osrlib.crawl.commands.EndEncounter] would. The usual turn passes and defeated monsters count toward the award. If the party survives, it settles the trip and wins right there. Players have no further chance to pick up treasure. [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] rejects this setting on a quest without `concludes_adventure=True`.

These are alternative endings for the same objective. Put one of the quests in `Adventure.quests` and register the [`Interpreter`][osrlib.crawl.interpreter.Interpreter] to run it.

```python
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.triggers import AreaEnteredPattern

find_chapel = ObjectiveSpec(
    id="find-chapel",
    when=TriggerClause(pattern=AreaEnteredPattern(dungeon_id="barrow", level_number=1, area_id="chapel")),
)
survey = QuestSpec(
    id="survey",
    name="Chart the way to the chapel",
    objectives=(find_chapel,),
    concludes_adventure=True,
    wins_on="return",
)
sanctuary = QuestSpec(
    id="sanctuary",
    name="Take refuge in the chapel",
    objectives=(find_chapel,),
    concludes_adventure=True,
    wins_on="completion",
)
```

Use [`QuestCompletedEvent`][osrlib.crawl.events.QuestCompletedEvent] to mark the quest complete and [`AdventureCompletedEvent`][osrlib.crawl.events.AdventureCompletedEvent] to show the victory screen. The second event occurs once, after any trip award, when the mode changes to `victory`. Both events include the quest's completion text. If several quests can win the adventure, the first to complete gets credit unless a later quest wins on completion before the party gets home.

If the whole party falls, even on the turn that ends a fight, a completed quest stays complete. Even with `wins_on="completion"`, victory now requires [rescuing a member who fell](sessions-commands-events.md#rescue-a-fallen-party) and returning to town with no trip open.

#### Bring the party home

If the only way into the chapel is a one-way chute, a quest that wins on return needs a way out. Give the party stairs back to the entrance or let the altar send everyone home. For the latter, add [`PlaceParty`][osrlib.crawl.commands.PlaceParty] to the quest's rewards and set `ends_expedition=True`. Use the same command in a trigger's consequences if the players should choose when to leave, for example by using the altar.

```python
from osrlib.crawl.commands import PlaceParty
from osrlib.crawl.dungeon import PartyLocation
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.triggers import AreaEnteredPattern

home = PlaceParty(location=PartyLocation(kind="town"), ends_expedition=True)
escape = QuestSpec(
    id="escape",
    name="Escape through the chapel",
    objectives=(
        ObjectiveSpec(
            id="reach-chapel",
            when=TriggerClause(pattern=AreaEnteredPattern(dungeon_id="barrow", level_number=2, area_id="chapel")),
        ),
    ),
    concludes_adventure=True,
    wins_on="return",
    rewards=(home,),
)
```

If guards attack as the party enters, the return [waits for the fighting to end](#joining-or-leaving-during-a-fight). Only the placement waits. The interpreter continues with the next reward. A placement without `ends_expedition=True` leaves the trip open in town and the players must send [`EndExpedition`][osrlib.crawl.commands.EndExpedition] to finish it. During a fight the interpreter drops that ordinary placement with a referee note.

[Review the adventure](../getting-started/building-an-adventure.md#review-the-adventure) with `Ruleset(referee="absent")`. Look for `review.quest.no_way_home` if a concluding quest requires a visit to a place the party can't get back from.

#### Load an older adventure

Pass the whole document to [`check_document(document, "adventure")`][osrlib.versioning.check_document] before validating the returned payload. For schema 5 and earlier, the function fills in `wins_on="completion"` on concluding quests so the adventure still ends where its author intended. [`load_game`][osrlib.persistence.load_game] does the same for the adventure in an older save. Without the envelope, `Adventure.model_validate` treats the payload as new and a missing `wins_on` means `"return"`.

### When a quest fails

Set `failure` to a `TriggerClause` that matches the event that loses the quest: the death of the person the party escorts, a `TimeElapsedPattern` when time runs out, or a flag the adventure sets. When an event matches the clause while the quest is active, the interpreter issues [`FailQuest`][osrlib.crawl.commands.FailQuest], and the session emits a [`QuestFailedEvent`][osrlib.crawl.events.QuestFailedEvent] (`session.quest.failed`) that the players see. A quest without the clause never fails unless a referee sends `FailQuest`.

A failed quest is final. Its rewards aren't paid, its objectives stay as they were, and the session refuses every later quest command for it with `session.command.quest_state`, including a referee's `CompleteQuest`. It stays in `PlayerView.quests` with the status `"failed"`. A quest with `concludes_adventure=True` that fails doesn't end the session, so play goes on, but completing that quest can no longer bring the session to `victory`.

These rules decide what happens when the failure meets another clause:

- **One event matches the failure and an objective:** The quest fails, and the objective doesn't complete, even if it's the last one. The interpreter checks `failure` before the objectives.
- **One command leads to both a completion and a failure:** Whichever the interpreter reaches first stands, because both statuses are final. It takes the command's events in order, and finishes everything one event causes before it reads the next.
- **A trigger, or a quest listed earlier, acts on the same event:** It acts before the interpreter checks this quest, and so does everything its commands cause. A flag it sets can fail this quest before the event reaches the quest's objectives. It can also complete this quest, and pay its rewards, before the event reaches `failure`. If a trigger on `boom` sets the flag `win` that completes the quest, a quest whose `failure` matches `boom` is completed, not failed.
- **The event comes while the quest is inactive:** Nothing happens, and the interpreter doesn't look back at the event when the quest starts later. If the failure can come first, have a trigger record it in a flag, and test the flag in the conditions of `activation` with a negated `FlagEqualsCondition`.
- **One event matches `activation` and `failure`:** The quest starts and fails at once, and the players see both events.

A quest has one `failure` clause. When several things can lose the quest, write a trigger for each that sets the same flag, and match that flag with a `FlagSetPattern`. Conditions and patterns can't read a quest's status, so to change something else in the adventure when the quest fails, write a trigger with the same pattern as the clause.

### Rewards

`QuestSpec.rewards` accepts the same [`ConsequenceCommand`][osrlib.crawl.commands.ConsequenceCommand] types and character selectors (`"@party"`, `"@first"`, `"@carrier"`, `"@retainers"`) as trigger consequences, but not `"@actor"`, because no single member completes a quest. They're executed in authored order *after* the quest completes with `source="quest:{id}"`. To remove a fetched quest item upon delivery, place `RemoveItem(character_id="@carrier", item_id=...)` first in `rewards`, with the item's catalog id, mundane or magic, or the valuable's authored id.

When the interpreter completes a quest, it sends each reward as a separate command. If the referee rules that the party earned the quest another way, send [`CompleteQuest`][osrlib.crawl.commands.CompleteQuest] with `grant_rewards=True`. The default is `False`. A second completion or an attempt to complete a failed quest gets `session.command.quest_state`.

Both paths process each reward before starting the next. For example, a reward that ends the fight releases a held return before the next reward runs. If the engine refuses a reward, it records a referee note and continues. The referee's command produces one log entry and listeners see the events together after the last reward. With the interpreter, triggers can fire between rewards, which can change the order of dice rolls.

The timing of the win matters for the rewards.

- If completing the quest wins the adventure, the rewards run in `victory`. The engine accepts grants, XP awards, and flags, but drops `SpawnMonsters`, `SpawnNpcParty`, and `PlaceParty` with a note.
- If the quest completes in the dungeon and wins on return, rewards can still start a fight or send the party home. Under the default `on_return` XP rule, coin the party receives before settling the trip can increase treasure XP. Coin granted after settlement earns no treasure XP. Use `AwardXP` for an explicit quest award.

### Which beat goes where

Quest and objective `NarrativeBlock` instances supply text for each player-visible lifecycle step:

| Moment | Block | Field |
| --- | --- | --- |
| Quest activates | `QuestSpec.narrative` | `offer` |
| Hidden objective reveals | `ObjectiveSpec.narrative` | `offer` |
| Objective completes | `ObjectiveSpec.narrative` | `progress` |
| Quest completes | `QuestSpec.narrative` | `completion` |
| Quest fails | `QuestSpec.narrative` | `failure` |

Each beat appears on the corresponding quest event and is appended to `session.journal` automatically. Set `speaker` on the block to attribute its beats, such as `"Sister Halda"`. Each quest event includes the speaker of the block its beat came from in its `speaker` field, the quest's for the activation, the completion, and the failure, and the objective's for an objective's reveal and completion, and the journal entry records the speaker too. The quest's speaker is also [`QuestView.speaker`][osrlib.crawl.views.QuestView.speaker] in the player view. A trigger's speaker goes on its `TriggerFiredEvent`, its `JournalEntryAddedEvent`, and its journal entry, so the players see it with the trigger's `journal` line. Don't give a trigger a speaker whose name only the referee may know. A block with no speaker gives `None` on the events. Quest and objective blocks do not use `NarrativeBlock.journal` (and osrlib ignores `QuestSpec.narrative.progress`, `ObjectiveSpec.narrative.completion`, and `ObjectiveSpec.narrative.failure`).

### Narrator guidance

Set `guidance` on any `NarrativeBlock`, or on [`LevelSpec.guidance`][osrlib.crawl.dungeon.LevelSpec] for level-wide atmosphere, to give a narrator that uses a language model its instructions, such as the mood of a place and what never to say. Put a module's own text for the referee in a `referee_notes` field instead, as [Putting a module's text in an adventure](module-text.md) describes:

```{.python .no-run}
--8<-- "examples/tui_crawler/content.py:level-guidance"
```

osrlib never prints `guidance`, includes it in events, or exposes it on `PlayerView`. A narrating front end reads it directly from `session.adventure`.

## The complete program

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.items import GearTemplate
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import EnterDungeon, GrantItem, MoveParty, OpenDoor, SessionMode, SetFlag
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    KeyedEncounter,
    KeyedMonster,
    LevelSpec,
)
from osrlib.crawl.gates import GateSpec, HasItemCondition
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.party import Party
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import DungeonEnteredPattern, ItemAcquiredPattern, TriggerSpec
from osrlib.data import load_equipment, load_monsters

sentinel = GateSpec(
    condition=HasItemCondition(item_id="brass_key"),
    narrative=NarrativeBlock(
        refusal="The bronze sentinel folds its arms. Brass, it says. Brass or nothing.",
        success="The brass key turns in the sentinel's palm and the door swings wide.",
    ),
)

# The level: a 4x1 corridor, entered at the west end, with the gated door at the far end.
level = LevelSpec(
    number=1,
    width=4,
    height=1,
    entrance=(0, 0),
    edges={
        "1,0:west": Edge(kind=EdgeKind.OPEN),
        "2,0:west": Edge(kind=EdgeKind.OPEN),
        "3,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec(requires=sentinel)),
    },
    areas=(
        AreaSpec(
            id="guard_post",
            name="Guard post",
            description="Two goblins crouch over a game of knucklebones.",
            cells=((3, 0),),
            encounter=KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=2),)),
        ),
    ),
)

sentinel_wakes = TriggerSpec(
    id="sentinel-wakes",
    when=ItemAcquiredPattern(item_id="brass_key"),
    consequences=(SetFlag(key="barrow.key_found", value=True),),
    narrative=NarrativeBlock(
        fired="The sentinel's head turns a few degrees, and stops.",
        journal="The brass key is ours. Something in the barrow noticed.",
    ),
)

recover_the_key = QuestSpec(
    id="the-key",
    name="The Brass Key",
    activation=TriggerClause(pattern=DungeonEnteredPattern(dungeon_id="barrow")),
    objectives=(
        ObjectiveSpec(
            id="find-the-key",
            when=TriggerClause(pattern=ItemAcquiredPattern(item_id="brass_key")),
            narrative=NarrativeBlock(progress="The key came out of the spoil heap, green with age."),
        ),
    ),
    rewards=(SetFlag(key="barrow.errand", value="done"),),
    narrative=NarrativeBlock(
        offer="Find the brass key lost in the barrow to get past the bronze sentinel.",
        completion="The brass key is in hand. The errand is closed.",
    ),
)

barrow = DungeonSpec(id="barrow", name="The Barrow", levels=(level,))
town = TownSpec(name="Startingdale", travel_turns={"barrow": 2})
adventure = Adventure(
    name="The Barrow of the Knucklebone Goblins",
    town=town,
    dungeons=(barrow,),
    items=(GearTemplate(id="brass_key", name="Brass key", cost_gp=0),),
    triggers=(sentinel_wakes,),
    quests=(recover_the_key,),
)

# Validation catches unknown ids and broken geometry before play ever starts.
validate_adventure(adventure, load_monsters(), load_equipment())

rules = Ruleset()
creation = RngStreams(master_seed=11).get(CHARACTER_CREATION_STREAM)
hero = create_character(name="Brakka", class_id="dwarf", alignment=Alignment.LAWFUL, ruleset=rules, stream=creation)
session = GameSession.new(Party(members=[hero.character]), adventure, seed=11)
session.register_listener(Interpreter(session))

session.execute(EnterDungeon(dungeon_id="barrow"))
# Crossing the threshold activated the quest, and its offer opened the journal.
assert session.quests["the-key"].status == "active"
assert session.journal[0].text.startswith("Find the brass key")

session.execute(MoveParty(direction=Direction.EAST))
session.execute(MoveParty(direction=Direction.EAST))

# Keyless, the sentinel's door is an illegal command, and the refusal costs nothing.
refused = session.execute(OpenDoor(direction=Direction.EAST))
assert not refused.accepted
assert refused.rejections[0].code == "exploration.door.gate_refused"
assert refused.rejections[0].params["refusal"].startswith("The bronze sentinel")

# The key lands, and everything watching for it reacts inside the same command:
# the trigger first, then the quest, then the quest's reward.
granted = session.execute(GrantItem(character_id="character-0001", item_id="brass_key"))
assert [event.code for event in granted.events] == [
    "exploration.item.acquired",
    "session.trigger.fired",
    "session.flag.set",
    "session.journal.entry_added",
    "session.quest.objective_completed",
    "session.quest.completed",
    "session.flag.set",
]
assert session.fired_triggers == ["sentinel-wakes"]
assert session.flags["barrow.key_found"] is True
assert session.journal[1].text == "The brass key is ours. Something in the barrow noticed."
# One objective, the `all` rule: finishing it finished the quest, and the reward
# landed after the completion.
assert session.quests["the-key"].status == "completed"
assert session.flags["barrow.errand"] == "done"
# Every command a trigger or a quest issued says whose idea it was.
assert {command.source for command in session.command_log if command.source} == {
    "trigger:sentinel-wakes",
    "quest:the-key",
}

opened = session.execute(OpenDoor(direction=Direction.EAST))
assert opened.accepted
assert opened.events[0].narrative == "The brass key turns in the sentinel's palm and the door swings wide."

result = session.execute(MoveParty(direction=Direction.EAST))
assert result.accepted

# Stepping into the keyed area creates the goblins and starts an encounter.
assert session.mode is SessionMode.ENCOUNTER
assert len(session.monsters) == 2
```

## Where next

- [The TUI crawler](../front-ends/tui-crawler.md) - the Jade Idol quest in a playable two-level barrow ending in `victory`.
- [Sessions, commands, and events](sessions-commands-events.md) - lifecycle commands and terminal session modes.
- [Carrying a party between adventures](carrying-a-party.md) - moving on after victory or protecting quest items when the party leaves early.
- [Determinism, saves, and replay](determinism-saves-replay.md) - how `fired_triggers`, `journal`, and `quests` persist across saves and replays.
- [Views and visibility](views-and-visibility.md) - how active and failed quests and revealed objectives appear on `PlayerView`.

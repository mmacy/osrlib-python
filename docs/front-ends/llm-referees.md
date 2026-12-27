# LLM referees

You can connect a language model to [`GameSession`][osrlib.crawl.session.GameSession] as an in-process referee or narrator: expose the command JSON Schema in a tool definition, pass [`RefereeView`][osrlib.crawl.views.RefereeView] and unfiltered [`Event`][osrlib.core.events.Event] payloads as observations, execute the JSON commands the model returns, and replay recorded command sequences from the same master seed. To run every snippet on this page together on Python 3.14+ with `osrlib` installed (see the [Quickstart](../getting-started/quickstart.md); no LLM SDK or API key is required), copy [the complete program](#the-complete-program).

## Define tools from the JSON Schemas

The documentation build publishes discriminated-union JSON Schemas for the full command and event registries at [commands.json](../reference/commands/commands.json) (discriminated on `command_type`) and [events.json](../reference/events/events.json) (discriminated on `event_type`), alongside the human-readable [command schema reference](../reference/commands/index.md) and [event schema reference](../reference/events/index.md).

In Python, generate those identical JSON Schemas from [`AnyCommand`][osrlib.crawl.commands.AnyCommand] and [`AnyEvent`][osrlib.crawl.events.AnyEvent] with Pydantic's [`TypeAdapter`][pydantic.type_adapter.TypeAdapter]. Because `TypeAdapter(AnyCommand).json_schema()` emits a top-level `oneOf` union, wrap it under a `"command"` property when registering a single tool with LLM APIs that require `parameters` to have `"type": "object"` (or register each class in [`ALL_COMMAND_CLASSES`][osrlib.crawl.commands.ALL_COMMAND_CLASSES] via `cls.model_json_schema()` as its own tool):

```{.python .no-run}
command_schema = TypeAdapter(AnyCommand).json_schema()
assert command_schema["discriminator"]["propertyName"] == "command_type"
assert len(command_schema["oneOf"]) == len(ALL_COMMAND_CLASSES)

tool_definition = {
    "name": "execute_command",
    "description": "Execute one player or referee command against the session.",
    "parameters": {
        "type": "object",
        "properties": {"command": command_schema},
        "required": ["command"],
    },
}

observations = TypeAdapter(AnyEvent).json_schema()
assert observations["discriminator"]["propertyName"] == "event_type"
assert len(observations["oneOf"]) == len(ALL_EVENT_CLASSES)
assert json.loads(json.dumps(tool_definition)) == tool_definition
```

Every model property in `command_schema` and `observations` includes a `description` generated from its attribute docstring (with mkdocstrings cross-references such as ``[`MoveParty`][osrlib.crawl.commands.MoveParty]`` reduced to plain `` `MoveParty` `` labels), so an LLM reading `tool_definition` sees what each parameter controls and emits arguments such as `{"command": {"command_type": "move_party", "direction": "east"}}`.

Each command, event, and enum definition has a `description` too, written as CommonMark. It is the class docstring's text before its first section, followed by the command's `Modes:`, `Rejections:`, and `Events:` sections when it has them, so an LLM reads which session modes accept the command, the codes that refuse it, and the events it emits. The docstring's `Attributes:`, `Raises:`, and `Examples:` sections are left out of the description, because each property has its own `description` and the other two describe Python use.

On each step of your agent loop, stop once [`SessionMode.terminal`][osrlib.crawl.commands.SessionMode] becomes `True` (`game_over`, `victory`, or `left`) or a `max_steps` retry cap is reached, validate the model's `command` dict with [`parse_command`][osrlib.crawl.commands.parse_command], and pass structured validation errors, [`Rejection`][osrlib.core.validation.Rejection] codes (see [the rejection code reference](../reference/rejection-codes.md)), or emitted events into the next `decide(observation, feedback)` call:

```{.python .no-run}
def run_agent_steps(session: GameSession, decide, *, max_steps: int = 10) -> CommandResult | None:
    feedback: dict | None = None
    last_result: CommandResult | None = None
    for _ in range(max_steps):
        if session.mode.terminal:
            break
        observation = session.view(Visibility.REFEREE).model_dump(mode="json")
        call = decide(observation, feedback)
        if call is None:
            break
        payload = call.get("command")
        if not isinstance(payload, dict):
            feedback = {"error": "invalid_payload", "detail": "expected a command object"}
            continue
        try:
            command = parse_command(payload)
        except ContentValidationError as error:
            feedback = {"error": "invalid_payload", "detail": str(error)}
            continue
        if command is None:
            feedback = {"error": "unknown_command", "command_type": payload.get("command_type")}
            continue
        last_result = session.execute(command)
        if not last_result.accepted:
            feedback = {"rejections": [r.model_dump(mode="json") for r in last_result.rejections]}
            continue
        feedback = {"events": [e.model_dump(mode="json") for e in last_result.events]}
    return last_result
```

`parse_command` returns `None` for an unknown `command_type` and raises [`ContentValidationError`][osrlib.errors.ContentValidationError] when a known command has invalid or missing fields. Once `command` parses, `session.execute(command)` checks game-rule preconditions and returns `CommandResult(accepted=False)` without consuming RNG draws, advancing the clock, or mutating state, so feeding `feedback` back to the model lets it self-correct without corrupting the session.

## Modify the world with referee commands

Player commands resolve the party's actions, whereas referee commands let your agent adjudicate rulings, spawn encounters, grant or remove items, and update world state. Both belong to `AnyCommand` and return the same [`CommandResult`][osrlib.crawl.commands.CommandResult] envelope:

- **Flags and seeded rolls**: [`SetFlag`][osrlib.crawl.commands.SetFlag] writes a `str`, `int`, or `bool` entry to `session.flags` for gates, triggers, quests, or later prompts to inspect (see [Listeners and flags](../guides/listeners-and-flags.md)). [`RollDice`][osrlib.crawl.commands.RollDice] rolls a dice expression (such as `"1d20"` or `"3d6+2"`) on [`ADJUDICATION_STREAM`][osrlib.crawl.session.ADJUDICATION_STREAM] so ad-hoc referee rulings stay deterministic, logged, and isolated from combat and exploration RNG streams.
- **Starting an encounter.** [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] and [`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty] open an encounter in `exploring` or `traveling`. Choose a fixed count or a dice expression (up to 100 creatures). In a dungeon, the room or line of sight limits `distance_feet`. [On a hex](../guides/overland-travel.md#fight-in-the-open), give the actual distance in feet. Use the ranges in the current view. Once the grid opens, read [positions and approaching groups](../guides/views-and-visibility.md#distances-on-a-hex) from `battle.grid`. `SpawnMonsters` can also add reinforcements in `encounter`, `battle` or `tactical` outside a chase. Check the mode afterward. A new group can [bring the fight onto the grid](../guides/tactical-combat.md#switch-to-the-grid-on-a-hex). On an existing grid, reinforcements queue for the next round unless they're [still approaching](../guides/tactical-combat.md#track-approaching-groups) from more than 120 feet away on a hex.
- **Ending an encounter.** [`EndEncounter`][osrlib.crawl.commands.EndEncounter] closes an `encounter`, `battle`, or `tactical` battle with `outcome="parley"` or `outcome="departed"` and returns to `traveling` on the same hex or `exploring` in a dungeon. Pass `resolve_area=True` so a keyed area's monsters are gone for good. Without it, survivors stay in the area. `outcome="parley"` makes a truce, so they let the party come and go, even after a fight. After `outcome="departed"`, only survivors that are `indifferent` or `friendly` and weren't fought do, and any others meet the party again.
- **Morale.** [`SetGroupMorale`][osrlib.crawl.commands.SetGroupMorale] sets the morale score a group of the open encounter checks against, from 2 to 12, or clears your ruling with `score=None`. Use it for the situations a monster page leaves to you, such as whether a spawned or wandering band of orcs has its leader with it ("6 (8 with leader)"). The ruling replaces the template's score and its alternates until you clear it or the encounter ends. A ruling of 2 sends the group out of a battle at once, but a group that has held two checks still fights on. The players see no event for it, only the group standing or running.
- **Battlefields.** With `combat_mode="tactical"`, use [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield] to stage a fight in a dungeon or on a hex. Send it in `encounter` or `battle`, or [replace the field](../guides/tactical-combat.md#a-battlefield-the-referee-supplies) before the first round on the grid.
- **Rewards, tolls, and identification**: [`GrantItem`][osrlib.crawl.commands.GrantItem], [`GrantCoins`][osrlib.crawl.commands.GrantCoins], and [`AwardXP`][osrlib.crawl.commands.AwardXP] grant mundane or magic items, coins, or XP to a party member, and [`GrantValuable`][osrlib.crawl.commands.GrantValuable] grants a gem or a piece of jewellery of a stated value, or one the treasure tables roll. Send `GrantCoins` with `coins_dice` and a `denomination` to have the session roll the coins. [`RemoveItem`][osrlib.crawl.commands.RemoveItem] and [`RemoveCoins`][osrlib.crawl.commands.RemoveCoins] deduct items or coins (such as for a bribe or custom toll). Send `RemoveCoins` with `value_cp`, a price in copper pieces, to have the member pay from whatever coins they carry and get change back, or with `coins` to take exact denominations. [`IdentifyItem`][osrlib.crawl.commands.IdentifyItem] reveals a carried magic item's true identity (and any curse) without requiring the character to use it. [`SetCarryingTreasure`][osrlib.crawl.commands.SetCarryingTreasure] records your judgment of whether a member carries a significant amount of treasure, which under basic encumbrance slows the member to the "Carrying Treasure" rate. osrlib has no weight threshold for that judgment, so your agent decides when to send it, for example after the party takes a large hoard.
- **Hit points and conditions**: [`DamageMember`][osrlib.crawl.commands.DamageMember] deals damage to a member for a ruling osrlib doesn't model, such as a fall the SRD gives "1d6 damage per 10’ fallen": send the total in `amount`, or the dice in `amount_dice` to have the session roll them, with an optional `element` and `destructive`. A member at 0 hit points dies, and the session records the death and ends the game when nobody is left standing. [`HealMember`][osrlib.crawl.commands.HealMember] restores hit points up to the maximum, from `amount` or rolled from `amount_dice`, and refuses with `party.member.dead` or `party.heal.blocked` when the member is dead, weakened, or diseased (for `magical` healing). [`SetMemberCondition`][osrlib.crawl.commands.SetMemberCondition] puts a condition such as `paralysed` or `blind` on a member, for `rounds` or until [`ClearMemberCondition`][osrlib.crawl.commands.ClearMemberCondition] ends it. [`ApplyHazard`][osrlib.crawl.commands.ApplyHazard] strikes members as a trap does, with a saving throw, damage, poison, a condition, or a lasting bonus or penalty, and with a `text` the players read, and [`LiftModifier`][osrlib.crawl.commands.LiftModifier] ends such a bonus or penalty. `ClearMemberCondition` ends only a condition your agent set, never one a spell, a monster, or a trap gave. [`REFEREE_CONDITIONS`][osrlib.crawl.commands.REFEREE_CONDITIONS] lists the conditions both commands accept, and the referee view's `clear_member_condition_rejections` says which of a member's conditions `ClearMemberCondition` would end. In a tactical battle, a command that kills, paralyses, or puts to sleep the member whose turn it is hands the turn on, and can end the round. The players see the damage, the healing, and the condition as they would from any other cause, and no event carries your agent's reason, so keep the reason in the command's `source` or your own log.
- **Party roster**: [`AddMember`][osrlib.crawl.commands.AddMember] appends a fresh character (`id=None`, with no active conditions, magic items, or valuables) to the back of the marching order in `town`, `traveling`, or `exploring` and reports the assigned `character-NNNN` ID on [`MemberAddedEvent`][osrlib.crawl.events.MemberAddedEvent]. [`RemoveMember`][osrlib.crawl.commands.RemoveMember] permanently retires a member's ID in `town`, `traveling`, or `exploring` (at least one standing member must remain). Name another active member in `give_to` to transfer gear and coins. If the departing member carries an item the adventure still needs, omitting `give_to` gives `party.remove.carries_quest_item`. Check unfinished quests, triggers, gates, and placement conditions such as a dungeon entrance's `shown_when`. [`JoinParty`][osrlib.crawl.commands.JoinParty] adds a person from the adventure's `characters` as a companion, named by `character_ref`, and [`LeaveParty`][osrlib.crawl.commands.LeaveParty] has them leave with their own gear while the party keeps its treasure. The players see only a reduced form of a companion you control, in `PlayerView.companions`, so describe what such a companion does and not what's on their sheet.
- **Retainers and companions**: [`SetRetainer`][osrlib.crawl.commands.SetRetainer] makes any member a retainer or changes a retainer's terms, loyalty, pay owed, or `deserting`, and [`MakePlayerCharacter`][osrlib.crawl.commands.MakePlayerCharacter] makes a retainer or a companion a player character. [`CheckLoyalty`][osrlib.crawl.commands.CheckLoyalty] rolls a retainer's loyalty check for a danger the session can't see. [`GrantControl`][osrlib.crawl.commands.GrantControl] and [`RevokeControl`][osrlib.crawl.commands.RevokeControl] give a retainer's or a companion's orders to a player character and take them back. A retainer's loyalty score is in each record of `RefereeView.party.retainers` and never in the player view, so keep it out of anything you write for the players. [Retainers and companions](../guides/retainers-and-companions.md) describes the rules these commands overrule.
- **Doors, traps, movement, and time**: [`SetDoorState`][osrlib.crawl.commands.SetDoorState] updates a door's `open`, `wedged`, `discovered`, `unlocked`, or `unstuck` state anywhere in the adventure. [`SetTrapState`][osrlib.crawl.commands.SetTrapState] records a ruling about a room trap (named by `area_id`) or a treasure trap (named by the authored `feature_id` of the cache or the `custom` feature) anywhere in the adventure: `state="disarmed"` when the party makes a trap safe without a thief's roll, `"sprung"` when something set it off, and `"armed"` when its keepers reset it. It rolls nothing and resolves no trap effect. A disarmed or sprung trap never rolls again, and an armed one rolls again on the next entry, door opening, `TakeTreasure`, or use of the feature. The player view shows the current state of every trap the party knows of, for all three states, and shows nothing about a trap the party doesn't know of. The party knows of a trap once it has found the trap, seen it spring, or removed it. So a referee who arms, disarms, or springs a trap the party knows of changes what the players see, and arming it makes the party forget the trap and gives back the attempts the members spent on it. Your agent can't use it to reset a trap the party knows of in secret, because the players see the reset. [`SetHiddenState`][osrlib.crawl.commands.SetHiddenState] sets a cache or a transition that the author hid as found, so the player view shows it, as when an NPC shows the party a loose flagstone. With `found=False`, it hides a found one again and gives the members back their `secret_doors` searches on each cell where a search finds it. [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime] advances the clock by rounds, turns, or days (up to 28 days per command), expiring timed effects and charging daily provisions without rolling wandering checks. Send it with `n_dice`, such as `"1d4"`, in place of `n` to have the session roll the span.
- **Moving the party.** [`PlaceParty`][osrlib.crawl.commands.PlaceParty] moves the party without triggering a trap, treasure roll, or keyed encounter. It reports entries when the party crosses into a dungeon, level, area, or town, and `exploration.party.placed` for a move within a level. It works in `town`, `traveling`, `exploring`, and `game_over`. For a [map](../guides/overland-travel.md), set `location.kind` to `"wilderness"` and supply `hex` on the command, or set `location.kind` to `"town"` and supply `location.town_id` to choose a town. A dungeon or hex placement starts or resumes a trip. For a return to town, set `ends_expedition=True` to settle on arrival. Leave it false for a temporary visit. A [fallen party](../guides/sessions-commands-events.md#rescue-a-fallen-party) can only go to town for a rescue, and its trip stays open.
- **Journal, notes, and triggers**: [`AddJournalEntry`][osrlib.crawl.commands.AddJournalEntry] appends player-visible story text to `PlayerView.journal`, [`RecordNote`][osrlib.crawl.commands.RecordNote] logs a referee-only [`NoteRecordedEvent`][osrlib.crawl.events.NoteRecordedEvent], and [`MarkTriggerFired`][osrlib.crawl.commands.MarkTriggerFired] records a trigger ID in `session.fired_triggers`.
- **Quest state**: [`ActivateQuest`][osrlib.crawl.commands.ActivateQuest], [`RevealObjective`][osrlib.crawl.commands.RevealObjective], [`CompleteObjective`][osrlib.crawl.commands.CompleteObjective], [`CompleteQuest`][osrlib.crawl.commands.CompleteQuest], and [`FailQuest`][osrlib.crawl.commands.FailQuest] advance quests defined on `Adventure.quests`. `CompleteQuest` marks an active quest completed. Check the mode before ending the loop. A [concluding quest](../guides/gates-triggers-quests.md#the-completion-rule-and-the-ending) normally leaves the party to find its way home before it wins. When your agent completes a quest manually rather than through [`Interpreter`][osrlib.crawl.interpreter.Interpreter], set `grant_rewards=True` to have the session pay `QuestSpec.rewards` as the interpreter would. Without it, the command pays no rewards. `FailQuest` marks an active quest failed, which is final, so send it only when the party can no longer complete the quest.

After starting `session = new_session(seed=7)` and entering `"crypt"` (see [the complete program](#the-complete-program)), the referee sets a flag and starts an encounter:

```{.python .no-run}
# Set a session flag, then spawn an encounter at 30 feet.
session.execute(SetFlag(key="ambush_sprung", value=True))
result = session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30))
assert result.accepted
```

## Observe full state and hidden rolls

[`GameSession.execute`][osrlib.crawl.session.GameSession.execute] returns all emitted events in `result.events` without filtering by [`Visibility`][osrlib.core.events.Visibility]. Unlike a player-facing server (which strips `Visibility.REFEREE` events as shown in [the FastAPI pattern](fastapi-pattern.md)), an in-process referee agent reads the full stream, including hidden surprise, reaction, morale, and secret-door detection rolls:

```{.python .no-run}
# Unfiltered events include referee-only rolls alongside player events.
codes = [event.code for event in result.events]
assert "session.monsters.spawned" in codes
assert any(event.visibility is Visibility.REFEREE for event in result.events)
```

Call [`session.view(Visibility.REFEREE)`][osrlib.crawl.session.GameSession.view] between commands. The [`RefereeView`][osrlib.crawl.views.RefereeView] has flat fields for the party, monsters and their hit points, NPCs, flags, fired triggers, quests (including hidden objectives), dungeon state, active effects, and both logs. Use `feature_handles` to send the same `feature_id` a player would and `clear_member_condition_rejections` to tell which conditions `ClearMemberCondition` can end.

Serialize this [snapshot](../guides/views-and-visibility.md) for a referee prompt with `view.model_dump(mode="json")`. It omits the master seed, RNG stream positions, player-handle key, and effect ID mapping. To resume play later, store the [save document](../guides/determinism-saves-replay.md#saves) separately.

```{.python .no-run}
# RefereeView includes flags and monster hit points, omitting RNG state and master_seed.
view = session.view(Visibility.REFEREE)
assert view.flags == {"ambush_sprung": True}
assert all(monster.current_hp >= 0 for monster in view.monsters)
dumped = view.model_dump()
assert "master_seed" not in dumped and "rng_streams" not in dumped
```

## Narrate from event codes

Events never contain engine-generated English prose. Instead, every event provides a dotted message `code` (such as `encounter.started` or `encounter.surprise.rolled`) and typed fields (see [the event schema reference](../reference/events/index.md) and [the message code reference](../reference/message-codes.md)).

Separate the context you pass to private referee adjudication from the context you pass to player-facing narration:

- **Referee adjudication**: Pass `session.view(Visibility.REFEREE)` and unfiltered `result.events` so the referee model sees hidden rolls, monster hit points, and flags.
- **Player-facing narration**: Pass each event through [`player_copy`][osrlib.crawl.events.player_copy] and pass `session.view(Visibility.PLAYER)`, so hidden surprise totals, reaction rolls, monster hit points, and authored ids of places and creatures the party hasn't been shown cannot leak into prose shown to players.

When you want a default English summary alongside (or instead of) the raw event dicts, call [`format_message`][osrlib.messages.format_message] on the players' copies, which formats each event and appends any authored narrative beat attached to it:

```{.python .no-run}
# Send the players' copy of each event, never the event itself.
copies = [player_copy(event) for event in result.events]
player_lines = [format_message(copy) for copy in copies if copy is not None]
print("\n".join(player_lines))
# Encounter: 2 goblins at 30'.
# The monsters' bearing: indifferent.
```

## Narrate authored content

When refereeing an adventure that uses gates, triggers, and quests (see [Gates, triggers, and quests](../guides/gates-triggers-quests.md)), coordinate your agent with the adventure's authored mechanics and prose:

- **Register `Interpreter` for authored mechanics**: Call `session.register_listener(Interpreter(session))` after creating or loading the session so [`Interpreter`][osrlib.crawl.interpreter.Interpreter] evaluates triggers, advances quests, records `fired_triggers`, and issues quest rewards automatically as logged commands without prompt-side bookkeeping.
- **Deliver authored beats verbatim**: Quest `offer`, `completion`, and `failure` beats, objective `progress` beats, and gate `success` and `refusal` beats arrive on player-visible events or in `rejections[].params.refusal`, along with optional `speaker` attribution (such as `"the temple almoner"`). Present those beats verbatim in the speaker's voice and write the model's narration around them rather than paraphrasing them.
- **Separate agent commands with `Command.source`**: Set [`Command.source`][osrlib.crawl.commands.Command] on referee commands the model issues (for example, `source="agent:referee"`). Because `Interpreter` stamps its commands with `trigger:{id}` or `quest:{id}`, inspecting `command.source` in `session.command_log` distinguishes the model's choices from authored consequences during evaluation.
- **Read the referee's text as content**: The adventure's text for the referee is what the module says is true: each place's `referee_notes` (on [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec.referee_notes], [`FeatureSpec`][osrlib.crawl.dungeon.FeatureSpec.referee_notes], [`LevelSpec`][osrlib.crawl.dungeon.LevelSpec.referee_notes], [`DungeonSpec`][osrlib.crawl.dungeon.DungeonSpec.referee_notes], and [`TownSpec`][osrlib.crawl.adventure.TownSpec.referee_notes]), the headed sections in [`Adventure.referee_sections`][osrlib.crawl.adventure.Adventure.referee_sections], and the NPCs and factions in [`Adventure.roster`][osrlib.crawl.adventure.Adventure.roster]. Read them from `session.adventure` (or `RefereeView.adventure`) and give your agent the ones for where the party is, so it knows what a room's key says, what the rooms of a level share, and what an NPC wants. The player text that goes with them, each place's `description`, is in the player view. [Putting a module's text in an adventure](../guides/module-text.md) maps every field.
- **Read `guidance` as narrator direction**: `guidance` is the author's instructions to your agent about how to narrate, such as the mood of a place and what never to say, whereas the referee's text contains the facts it narrates. Read it from `session.adventure` (or `RefereeView.adventure`) as staging notes. Authors attach object-specific direction on [`NarrativeBlock.guidance`][osrlib.crawl.narrative.NarrativeBlock] and level-wide direction on [`LevelSpec.guidance`][osrlib.crawl.dungeon.LevelSpec.guidance] (such as level 1 of [the TUI crawler's](tui-crawler.md) barrow). Neither the referee's text nor `guidance` appears in events or `PlayerView`, so never show either to a player. Your agent narrates from them, and it tells the players a fact from the referee's text only when the party learns it in play, such as on a search or by asking an NPC:

```{.python .no-run}
--8<-- "examples/tui_crawler/content.py:level-guidance"
```

## Replay trajectories for evaluation

Every random draw in `osrlib` comes from a named stream forked from the session's master seed, so executing the same accepted commands from the same starting party, adventure, `Ruleset`, and seed under the same `engine_version` produces identical events and state (see [Determinism, saves, and replay](../guides/determinism-saves-replay.md)):

```{.python .no-run}
# Repeat the same commands from the same seed and compare serialized events.
replay = new_session(seed=7)
replay.execute(EnterDungeon(dungeon_id="crypt"))
replay.execute(SetFlag(key="ambush_sprung", value=True))
rerun = replay.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30))
assert [e.model_dump(mode="json") for e in rerun.events] == [e.model_dump(mode="json") for e in result.events]
```

Keep two distinctions in mind when designing an evaluation harness:

- **Replaying a recorded trajectory vs. comparing prompts**: Re-executing a saved seed and command list reproduces the exact events offline without calling an LLM, which is useful for regression-testing your scoring or narration pipeline. To compare two prompts or models, start each candidate on a fresh `new_session(seed=...)` with the same seed, party, and adventure and let each model choose its own commands against identical initial rolls (once a model makes a different draw on an RNG stream, subsequent rolls on that stream diverge while independent streams remain aligned).
- **Recording rejected or malformed tool calls**: `session.command_log` stores only accepted commands. If your benchmark scores invalid-JSON rates or rule rejections, record each raw model tool call and its `feedback` dict in your harness log alongside `session.command_log`.

## The complete program

```python
import json

from pydantic import TypeAdapter

from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.events import Visibility
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    ALL_COMMAND_CLASSES,
    AnyCommand,
    CommandResult,
    EnterDungeon,
    SetFlag,
    SpawnMonsters,
    parse_command,
)
from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.events import ALL_EVENT_CLASSES, AnyEvent, player_copy
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message

command_schema = TypeAdapter(AnyCommand).json_schema()
assert command_schema["discriminator"]["propertyName"] == "command_type"
assert len(command_schema["oneOf"]) == len(ALL_COMMAND_CLASSES)

tool_definition = {
    "name": "execute_command",
    "description": "Execute one player or referee command against the session.",
    "parameters": {
        "type": "object",
        "properties": {"command": command_schema},
        "required": ["command"],
    },
}

observations = TypeAdapter(AnyEvent).json_schema()
assert observations["discriminator"]["propertyName"] == "event_type"
assert len(observations["oneOf"]) == len(ALL_EVENT_CLASSES)
assert json.loads(json.dumps(tool_definition)) == tool_definition


def run_agent_steps(session: GameSession, decide, *, max_steps: int = 10) -> CommandResult | None:
    feedback: dict | None = None
    last_result: CommandResult | None = None
    for _ in range(max_steps):
        if session.mode.terminal:
            break
        observation = session.view(Visibility.REFEREE).model_dump(mode="json")
        call = decide(observation, feedback)
        if call is None:
            break
        payload = call.get("command")
        if not isinstance(payload, dict):
            feedback = {"error": "invalid_payload", "detail": "expected a command object"}
            continue
        try:
            command = parse_command(payload)
        except ContentValidationError as error:
            feedback = {"error": "invalid_payload", "detail": str(error)}
            continue
        if command is None:
            feedback = {"error": "unknown_command", "command_type": payload.get("command_type")}
            continue
        last_result = session.execute(command)
        if not last_result.accepted:
            feedback = {"rejections": [r.model_dump(mode="json") for r in last_result.rejections]}
            continue
        feedback = {"events": [e.model_dump(mode="json") for e in last_result.events]}
    return last_result


def new_session(seed: int) -> GameSession:
    """Build a corridor four cells long and a 1st-level fighter."""
    rules = Ruleset()
    stream = RngStreams(master_seed=seed).get(CHARACTER_CREATION_STREAM)
    hero = create_character(
        name="Hild",
        class_id="fighter",
        alignment=Alignment.LAWFUL,
        ruleset=rules,
        stream=stream,
    )
    level = LevelSpec(
        number=1,
        width=4,
        height=1,
        entrance=(0, 0),
        edges={f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 4)},
    )
    crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
    town = TownSpec(name="Startingdale", travel_turns={"crypt": 1})
    adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,))
    return GameSession.new(Party(members=[hero.character]), adventure, seed=seed)


session = new_session(seed=7)
session.execute(EnterDungeon(dungeon_id="crypt"))

# Exercise the validation and rejection feedback loop with a deterministic stub model:
# 1) unknown command -> 2) invalid payload -> 3) blocked wall move -> 4) flag -> 5) ambush -> 6) stop.
scripted_calls = iter(
    [
        {"command": {"command_type": "unknown_move"}},
        {"command": {"command_type": "move_party", "direction": "up"}},
        {"command": {"command_type": "move_party", "direction": "north"}},
        {"command": {"command_type": "set_flag", "key": "ambush_sprung", "value": True}},
        {"command": {"command_type": "spawn_monsters", "template_id": "goblin", "count_fixed": 2, "distance_feet": 30}},
        None,
    ]
)
seen_feedback: list[dict | None] = []


def stub_decide(_observation: dict, feedback: dict | None) -> dict | None:
    seen_feedback.append(feedback)
    return next(scripted_calls)


result = run_agent_steps(session, stub_decide)
assert result is not None and result.accepted
assert seen_feedback[1] == {"error": "unknown_command", "command_type": "unknown_move"}
assert seen_feedback[2] is not None and seen_feedback[2]["error"] == "invalid_payload"
assert seen_feedback[3] is not None and seen_feedback[3]["rejections"][0]["code"] == "exploration.move.blocked"

# Unfiltered events include referee-only rolls alongside player events.
codes = [event.code for event in result.events]
assert "session.monsters.spawned" in codes
assert any(event.visibility is Visibility.REFEREE for event in result.events)

# Send the players' copy of each event, never the event itself.
copies = [player_copy(event) for event in result.events]
player_lines = [format_message(copy) for copy in copies if copy is not None]
print("\n".join(player_lines))
# Encounter: 2 goblins at 30'.
# The monsters' bearing: indifferent.

# RefereeView includes flags and monster hit points, omitting RNG state and master_seed.
view = session.view(Visibility.REFEREE)
assert view.flags == {"ambush_sprung": True}
assert all(monster.current_hp >= 0 for monster in view.monsters)
dumped = view.model_dump()
assert "master_seed" not in dumped and "rng_streams" not in dumped

# Repeat the same commands from the same seed and compare serialized events.
replay = new_session(seed=7)
replay.execute(EnterDungeon(dungeon_id="crypt"))
replay.execute(SetFlag(key="ambush_sprung", value=True))
rerun = replay.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30))
assert [e.model_dump(mode="json") for e in rerun.events] == [e.model_dump(mode="json") for e in result.events]
```

## Where next

- [Gates, triggers, and quests](../guides/gates-triggers-quests.md) - authoring quests, triggers, narrative beats, and narrator `guidance`.
- [Putting a module's text in an adventure](../guides/module-text.md) - the referee's text, the players' text, and narrator `guidance`, field by field.
- [Views and visibility](../guides/views-and-visibility.md) - comparing `RefereeView` and `PlayerView` fields.
- [Determinism, saves, and replay](../guides/determinism-saves-replay.md) - saving sessions and replaying `command_log` under a fixed seed.
- [Carrying a party between adventures](../guides/carrying-a-party.md) - handling the three ways a game can end.
- [The FastAPI pattern](fastapi-pattern.md) - serving untrusted player clients the players' copy of each event.
- [The message code reference](../reference/message-codes.md) - event message codes and default English templates.

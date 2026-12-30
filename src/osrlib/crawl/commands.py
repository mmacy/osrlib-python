"""The command set: typed requests, the union that parses them, and the result of executing one.

A command is an object that describes one action, like moving the party east. Commands are how
your code changes the game, so start with this module. Build a command, pass it to
[`GameSession.execute`][osrlib.crawl.session.GameSession.execute], and read the
[`CommandResult`][osrlib.crawl.commands.CommandResult] it returns. The result's `accepted`
field is `True` when the session accepted the command. A refused command comes back with
[`Rejection`][osrlib.core.validation.Rejection]s, and an accepted one comes back with the
events it caused. Use [`player_copy`][osrlib.crawl.events.player_copy] to filter each event and
show players only the copies it returns. Render them with
[`format_message`][osrlib.messages.format_message] for a default English line or with your
own text. Read what to draw from
[`GameSession.view`][osrlib.crawl.session.GameSession.view] rather than from the session's
attributes, because the player view leaves out what the players mustn't see.

Every command is a pydantic model. It's frozen, which means you can't change its fields after
you build it. A `command_type` field identifies its class, so a command serializes to a JSON
object with a `command_type` key. [`AnyCommand`][osrlib.crawl.commands.AnyCommand] is the union
of every command class, and pydantic uses the `command_type` key to pick the class when it parses
one. [`parse_command`][osrlib.crawl.commands.parse_command] turns one serialized mapping back
into a command. It returns `None` for a `command_type` it doesn't recognize.

Which commands the session accepts depends on where the party is. A
[`SessionMode`][osrlib.crawl.commands.SessionMode] is one of these states: `town`, `traveling`, `exploring`,
`encounter`, `battle`, and `tactical` while play goes on, and `game_over`, `victory`, or `left` once
the game has ended. A game that returns to an adventure starts in `returning`, which accepts only
[`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure]. Each command class lists the modes it's legal in
under every ruleset as its `allowed_modes` class attribute. The session refuses a command sent in any other mode with
`session.command.wrong_mode`, before it runs any other check. Two commands are legal in more modes under
some rulesets, so to find out whether the session accepts a command in the current mode, call
[`Command.allowed_modes_under`][osrlib.crawl.commands.Command.allowed_modes_under] with the session's
ruleset. With [`Ruleset.readying_takes_action`][osrlib.core.ruleset.Ruleset.readying_takes_action] off,
[`ReadyItem`][osrlib.crawl.commands.ReadyItem] is also legal in `battle` and `tactical`. With
[`Ruleset.combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] set to `"tactical"`,
[`SetBattlefield`][osrlib.crawl.commands.SetBattlefield] is also legal in `battle`.

There are two kinds of command. A play command is an action the players choose, like moving
the party or attacking. A referee command is an action the game's referee takes, like granting
an item or spawning monsters. Each class states its kind in
[`command_kind`][osrlib.crawl.commands.Command.command_kind], and a play command's class says whether it's the
party's decision or one member's order in [`command_order`][osrlib.crawl.commands.Command.command_order]. A server
that takes commands from players calls
[`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission] with each one.

Game logic issues referee commands, not the players. The issuer can be a
[`Listener`][osrlib.crawl.session.Listener] you write, the interpreter that runs an
adventure's triggers, or an LLM referee. Referee commands grant and take away items and coins, award
XP, deal damage, heal, set conditions, add and remove party members, bring one of the adventure's characters
into the party and take them out, make a member a retainer or a player
character, say who gives a retainer's or a companion's orders, set flags, spawn monsters, end
encounters, move the clock, record whether a member is carrying treasure, and record quest progress.
Each one's summary starts with "Referee:". The session logs and replays them like any other command.
No referee command is legal in `returning`. Most are legal in every other mode.
These commands have additional restrictions.

- [`PlaceParty`][osrlib.crawl.commands.PlaceParty] is legal only in `town`, `traveling`, `exploring`, and
  `game_over`. It can't move the party out of an open encounter, and in `victory` or `left` it would
  restart play.
- [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] and
  [`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty] open encounters in `exploring` and `traveling`.
  Only `SpawnMonsters` can add a group in `encounter`, `battle`, or `tactical`. Neither works in town
  or after play ends.
- [`EndEncounter`][osrlib.crawl.commands.EndEncounter] is legal only in `encounter`,
  `battle`, and `tactical`, because it closes the open encounter.
- [`SetGroupMorale`][osrlib.crawl.commands.SetGroupMorale] is legal only in `encounter`,
  `battle`, and `tactical`, because it rules on a group of the open encounter.
- With `combat_mode="tactical"`, the referee can use `SetBattlefield` to stage a map in `encounter` or in
  `battle` on a hex, or to replace the map in `tactical` before the first grid round starts.
- [`AddMember`][osrlib.crawl.commands.AddMember],
  [`RemoveMember`][osrlib.crawl.commands.RemoveMember],
  [`JoinParty`][osrlib.crawl.commands.JoinParty], and
  [`LeaveParty`][osrlib.crawl.commands.LeaveParty] are legal only in `town`, `traveling`, and `exploring`.
- [`HoldUntilEncounterEnds`][osrlib.crawl.commands.HoldUntilEncounterEnds] is legal only in `encounter`,
  `battle`, and `tactical`, because it holds a command until the open encounter closes.
- [`CheckLoyalty`][osrlib.crawl.commands.CheckLoyalty] requires a game still in progress.

Each command class's docstring states its contract in three sections. `Modes:` lists the session
modes that accept it, `Rejections:` lists the codes it can be refused with, and `Events:`
lists the events it emits when it's accepted. The
[command schema pages](https://mmacy.github.io/osrlib-python/reference/commands/) give each
command's JSON Schema, and `commands.json` there is the whole union as one file.

These fields take a dice expression: `amount_dice` on [`DamageMember`][osrlib.crawl.commands.DamageMember] and
[`HealMember`][osrlib.crawl.commands.HealMember], `coins_dice` on [`GrantCoins`][osrlib.crawl.commands.GrantCoins],
`n_dice` on [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime], `count_dice` on
[`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] and [`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty], and
`expression` on [`RollDice`][osrlib.crawl.commands.RollDice] and [`RollFlag`][osrlib.crawl.commands.RollFlag]. When one
of them can't be used, building the command raises pydantic's `ValidationError`, and the entry in its `errors()` has a
`loc` that ends in the field's name and one of these values as its `type`. Compare `type` rather than reading `msg`,
whose wording can change:

- `dice_invalid`: [`parse`][osrlib.core.dice.parse] can't read the expression. The text isn't in the dice notation, the
  die isn't one of [`ALLOWED_SIDES`][osrlib.core.dice.ALLOWED_SIDES], or a number is longer than the notation allows,
  such as 1,000 dice or more. So `"1000d1000"` is invalid and not out of range: it has too many dice of a size osrlib
  doesn't roll. The entry has no `ctx`, because an expression that can't be read has no total to state.
- `dice_out_of_range`: the expression can be read, and the highest total it can roll is one the field doesn't accept.
  The entry's `ctx` has that total as `highest`, the most it may be as `limit`, and the least it may be as `minimum`.
  When `highest` is more than `limit`, the dice roll too high. Otherwise `highest` is less than `minimum`, which is 1,
  and the dice can never roll above 0. `minimum` is `None` for a `count_dice`, which accepts such dice and creates one
  creature, and for a `RollFlag`, which stores the total as rolled. `RollDice` accepts any total, so it never has this
  error.

A dice field in a consequence command inside an [`Adventure`][osrlib.crawl.adventure.Adventure] has the same errors, but
the dice fields of the adventure's other models don't. `parse_command` raises
[`ContentValidationError`][osrlib.errors.ContentValidationError] from pydantic's error, which you can read as the
exception's `__cause__`.

The commands, grouped by what the party is doing:

- Returning to an adventure (`returning`): [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure].
- Moving in a dungeon (`exploring`):
  [`MoveParty`][osrlib.crawl.commands.MoveParty],
  [`TurnParty`][osrlib.crawl.commands.TurnParty],
  [`UseStairs`][osrlib.crawl.commands.UseStairs], and
  [`TravelToTown`][osrlib.crawl.commands.TravelToTown] from the entrance cell in a game without a map.
- Moving on a setting's map: [`SetOut`][osrlib.crawl.commands.SetOut] (`town`),
  [`Travel`][osrlib.crawl.commands.Travel] and [`EnterTown`][osrlib.crawl.commands.EnterTown] (`traveling`),
  [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] (`traveling`), and
  [`LeaveDungeon`][osrlib.crawl.commands.LeaveDungeon] (`exploring`) from the entrance cell.
- Doors (`exploring`): [`OpenDoor`][osrlib.crawl.commands.OpenDoor],
  [`CloseDoor`][osrlib.crawl.commands.CloseDoor],
  [`ForceDoor`][osrlib.crawl.commands.ForceDoor],
  [`PickLock`][osrlib.crawl.commands.PickLock],
  [`WedgeDoor`][osrlib.crawl.commands.WedgeDoor], and
  [`ListenAtDoor`][osrlib.crawl.commands.ListenAtDoor].
- Searching, treasure, and features (`exploring`):
  [`Search`][osrlib.crawl.commands.Search],
  [`InspectTreasure`][osrlib.crawl.commands.InspectTreasure],
  [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap],
  [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure] (also in `traveling` for a pile), and
  [`UseFeature`][osrlib.crawl.commands.UseFeature], which also works in `town` and in an `encounter` with calm
  monsters.
- Party, gear, and light (`town`, `traveling`, and `exploring`):
  [`ReorderParty`][osrlib.crawl.commands.ReorderParty],
  [`PromoteRetainer`][osrlib.crawl.commands.PromoteRetainer],
  [`GiveItems`][osrlib.crawl.commands.GiveItems],
  [`EquipItem`][osrlib.crawl.commands.EquipItem],
  [`UnequipItem`][osrlib.crawl.commands.UnequipItem],
  [`LightSource`][osrlib.crawl.commands.LightSource],
  [`ExtinguishSource`][osrlib.crawl.commands.ExtinguishSource], and
  [`ChooseClass`][osrlib.crawl.commands.ChooseClass] for a normal human who has gained experience.
- Dropping and using items (`traveling`, `exploring`, and `encounter`):
  [`DropItems`][osrlib.crawl.commands.DropItems] and
  [`UseItem`][osrlib.crawl.commands.UseItem].
- Rest and spells (`town`, `traveling`, and `exploring`): [`Rest`][osrlib.crawl.commands.Rest],
  [`PrepareSpells`][osrlib.crawl.commands.PrepareSpells],
  [`LearnSpell`][osrlib.crawl.commands.LearnSpell], and
  [`CastSpell`][osrlib.crawl.commands.CastSpell].
- Town (`town`): `EnterDungeon` without a map,
  [`PurchaseEquipment`][osrlib.crawl.commands.PurchaseEquipment],
  [`SellTreasure`][osrlib.crawl.commands.SellTreasure],
  [`PurchaseHealing`][osrlib.crawl.commands.PurchaseHealing],
  [`ExchangeCoins`][osrlib.crawl.commands.ExchangeCoins],
  [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers],
  [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer],
  [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer],
  [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind],
  [`Rejoin`][osrlib.crawl.commands.Rejoin],
  [`RollRecruit`][osrlib.crawl.commands.RollRecruit],
  [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit], and
  [`EndExpedition`][osrlib.crawl.commands.EndExpedition] to finish an open trip in town.
- In town or on the road (`town` and `traveling`): [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers]
  and [`LeaveAdventure`][osrlib.crawl.commands.LeaveAdventure].
- After the whole party has fallen and play has ended (`game_over`, `victory`, and `left`):
  [`CarryOn`][osrlib.crawl.commands.CarryOn], to go on with the characters who stayed in town.
- Meeting monsters again (`exploring`): [`Approach`][osrlib.crawl.commands.Approach], for a group the
  party left calm.
- Meeting monsters (`encounter`): [`Parley`][osrlib.crawl.commands.Parley],
  [`Evade`][osrlib.crawl.commands.Evade], [`Wait`][osrlib.crawl.commands.Wait],
  [`PartWays`][osrlib.crawl.commands.PartWays],
  [`TurnUndead`][osrlib.crawl.commands.TurnUndead],
  [`ReadyItem`][osrlib.crawl.commands.ReadyItem], and
  [`EngageBattle`][osrlib.crawl.commands.EngageBattle].
- Fighting (`battle`): [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound],
  with one [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] per member. It's
  the only play command that gives the party an order in `battle`. Most referee commands, including
  [`EndEncounter`][osrlib.crawl.commands.EndEncounter], work in `battle` too.
- Fighting on a grid (`tactical`): [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound],
  [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant],
  [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction], and
  [`EndTacticalTurn`][osrlib.crawl.commands.EndTacticalTurn], when the ruleset's
  [`combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] is `"tactical"`. The referee command
  [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield] supplies the map.
- Companions (every mode of play): [`TakeControl`][osrlib.crawl.commands.TakeControl], which moves a
  companion a player controls to another player's character.
- Referee commands: [`GrantItem`][osrlib.crawl.commands.GrantItem],
  [`GrantCoins`][osrlib.crawl.commands.GrantCoins],
  [`GrantValuable`][osrlib.crawl.commands.GrantValuable],
  [`RemoveItem`][osrlib.crawl.commands.RemoveItem],
  [`RemoveCoins`][osrlib.crawl.commands.RemoveCoins],
  [`SetCarryingTreasure`][osrlib.crawl.commands.SetCarryingTreasure],
  [`DamageMember`][osrlib.crawl.commands.DamageMember],
  [`HealMember`][osrlib.crawl.commands.HealMember],
  [`SetMemberCondition`][osrlib.crawl.commands.SetMemberCondition],
  [`ClearMemberCondition`][osrlib.crawl.commands.ClearMemberCondition],
  [`AddMember`][osrlib.crawl.commands.AddMember],
  [`RemoveMember`][osrlib.crawl.commands.RemoveMember],
  [`JoinParty`][osrlib.crawl.commands.JoinParty],
  [`LeaveParty`][osrlib.crawl.commands.LeaveParty],
  [`HoldUntilEncounterEnds`][osrlib.crawl.commands.HoldUntilEncounterEnds],
  [`SetRetainer`][osrlib.crawl.commands.SetRetainer],
  [`MakePlayerCharacter`][osrlib.crawl.commands.MakePlayerCharacter],
  [`GrantControl`][osrlib.crawl.commands.GrantControl],
  [`RevokeControl`][osrlib.crawl.commands.RevokeControl],
  [`SetReputation`][osrlib.crawl.commands.SetReputation],
  [`SetHiringIllWill`][osrlib.crawl.commands.SetHiringIllWill],
  [`CheckLoyalty`][osrlib.crawl.commands.CheckLoyalty],
  [`AwardXP`][osrlib.crawl.commands.AwardXP],
  [`IdentifyItem`][osrlib.crawl.commands.IdentifyItem],
  [`SetFlag`][osrlib.crawl.commands.SetFlag],
  [`RollFlag`][osrlib.crawl.commands.RollFlag],
  [`SetDoorState`][osrlib.crawl.commands.SetDoorState],
  [`SetTrapState`][osrlib.crawl.commands.SetTrapState],
  [`SetHiddenState`][osrlib.crawl.commands.SetHiddenState],
  [`PlaceParty`][osrlib.crawl.commands.PlaceParty],
  [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime],
  [`RollDice`][osrlib.crawl.commands.RollDice],
  [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters],
  [`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty],
  [`EndEncounter`][osrlib.crawl.commands.EndEncounter],
  [`SetGroupMorale`][osrlib.crawl.commands.SetGroupMorale],
  [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield],
  [`RecordNote`][osrlib.crawl.commands.RecordNote],
  [`AddJournalEntry`][osrlib.crawl.commands.AddJournalEntry],
  [`MarkTriggerFired`][osrlib.crawl.commands.MarkTriggerFired], and the quest commands
  [`ActivateQuest`][osrlib.crawl.commands.ActivateQuest],
  [`RevealObjective`][osrlib.crawl.commands.RevealObjective],
  [`CompleteObjective`][osrlib.crawl.commands.CompleteObjective],
  [`CompleteQuest`][osrlib.crawl.commands.CompleteQuest], and
  [`FailQuest`][osrlib.crawl.commands.FailQuest]. The session writes
  [`ConcludeRest`][osrlib.crawl.commands.ConcludeRest] for itself at the end of a long rest.

To work with the whole set, iterate
[`ALL_COMMAND_CLASSES`][osrlib.crawl.commands.ALL_COMMAND_CLASSES].
[`CONSEQUENCE_COMMAND_CLASSES`][osrlib.crawl.commands.CONSEQUENCE_COMMAND_CLASSES] and
[`ConsequenceCommand`][osrlib.crawl.commands.ConsequenceCommand] are the referee commands an
adventure document may contain.

Typical usage:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EnterDungeon, MoveParty, parse_command
from osrlib.crawl.dungeon import Direction, DungeonSpec, Edge, EdgeKind, LevelSpec, edge_key
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession

rules = Ruleset()
stream = RngStreams(master_seed=11).get(CHARACTER_CREATION_STREAM)
hero = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=stream)
corridor = LevelSpec(
    number=1,
    width=2,
    height=1,
    entrance=(0, 0),
    edges={edge_key((0, 0), Direction.EAST): Edge(kind=EdgeKind.OPEN)},
)
crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(corridor,))
adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
session = GameSession.new(Party(members=[hero.character]), adventure, seed=11)

# In town a move is refused: the mode gate runs before any other validation.
refused = session.execute(MoveParty(direction=Direction.EAST))
assert not refused.accepted
assert [rejection.code for rejection in refused.rejections] == ["session.command.wrong_mode"]

# Enter the dungeon, then walk one cell east.
session.execute(EnterDungeon(dungeon_id="crypt"))
moved = session.execute(MoveParty(direction=Direction.EAST))
assert moved.accepted
assert [event.event_type for event in moved.events] == ["party_moved"]

# A command serializes to JSON and parses back through the discriminated union.
wire = MoveParty(direction=Direction.EAST).model_dump(mode="json")
assert wire == {"command_type": "move_party", "source": None, "direction": "east"}
assert parse_command(wire) == MoveParty(direction=Direction.EAST)
assert parse_command({"command_type": "fly_party"}) is None
```
"""

from collections.abc import Mapping
from functools import cache
from operator import is_none, not_
from typing import Annotated, ClassVar, Literal, LiteralString, Self, Union, cast

from pydantic import (
    ConfigDict,
    Field,
    GetJsonSchemaHandler,
    SerializerFunctionWrapHandler,
    StrictInt,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_serializer,
    model_validator,
)
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema, InitErrorDetails, PydanticCustomError

from osrlib._parsing import _costly_keys_problem, _parse_problems
from osrlib.core._descriptions import _StrEnum
from osrlib.core.abilities import AbilityAdjustment
from osrlib.core.alignment import Alignment
from osrlib.core.character import Character
from osrlib.core.clock import _ADVANCE_DAYS_LIMIT, ROUNDS_PER_DAY, ROUNDS_PER_TURN, TimeUnit
from osrlib.core.dice import DiceExpression, _highest_total, parse
from osrlib.core.effects import Condition
from osrlib.core.events import Event
from osrlib.core.frozen import _Model
from osrlib.core.items import Coins
from osrlib.core.monsters import Element
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MemorizedSpell
from osrlib.core.tables import _SPAWN_LIMIT, ReactionResult
from osrlib.core.tactical import Battlefield
from osrlib.core.validation import Rejection
from osrlib.crawl.dungeon import _MAX_STATED_HIT_POINTS, Direction, PartyLocation, TrapEffect
from osrlib.crawl.party import MAX_PARTY_MEMBERS
from osrlib.crawl.region import HexAddress, HexDirection
from osrlib.errors import ContentValidationError

__all__ = [
    "ALL_COMMAND_CLASSES",
    "CONSEQUENCE_COMMAND_CLASSES",
    "REFEREE_CONDITIONS",
    "ActivateQuest",
    "AddJournalEntry",
    "AddMember",
    "AdvanceTime",
    "AnyCommand",
    "ApplyHazard",
    "Approach",
    "AwardXP",
    "BattleDeclaration",
    "CarryOn",
    "CastSpell",
    "CheckLoyalty",
    "ChooseClass",
    "ClearMemberCondition",
    "CloseDoor",
    "CoinExchangeTarget",
    "Command",
    "CommandKind",
    "CommandOrder",
    "CommandPermission",
    "CommandResult",
    "CompleteObjective",
    "CompleteQuest",
    "ConcludeRest",
    "ConsequenceCommand",
    "DamageMember",
    "DeclareTacticalRound",
    "DismissRetainer",
    "DropItems",
    "EndEncounter",
    "EndExpedition",
    "EndTacticalTurn",
    "EngageBattle",
    "EnrolRecruit",
    "EnterDungeon",
    "EnterTown",
    "EquipItem",
    "Evade",
    "ExchangeCoins",
    "ExtinguishSource",
    "FailQuest",
    "ForceDoor",
    "GiveItems",
    "GrantCoins",
    "GrantControl",
    "GrantItem",
    "GrantValuable",
    "HealMember",
    "HealingService",
    "HoldUntilEncounterEnds",
    "IdentifyItem",
    "IncrementFlag",
    "InspectTreasure",
    "JoinParty",
    "LeaveAdventure",
    "LearnSpell",
    "LeaveBehind",
    "LeaveDungeon",
    "LeaveParty",
    "LightSource",
    "LiftModifier",
    "ListenAtDoor",
    "MakePlayerCharacter",
    "MarkTriggerFired",
    "MoveCombatant",
    "MoveParty",
    "OfferRetainer",
    "OpenDoor",
    "OrderedMember",
    "Parley",
    "PartWays",
    "PaymentPreview",
    "PickLock",
    "PlaceParty",
    "PrepareSpells",
    "PromoteRetainer",
    "PurchaseEquipment",
    "PurchaseHealing",
    "ReadyItem",
    "RecordNote",
    "Rejoin",
    "RemoveCoins",
    "RemoveItem",
    "RemoveMember",
    "RemoveTreasureTrap",
    "ResolveArea",
    "ReorderParty",
    "ResolveBattleRound",
    "Rest",
    "ResumeAdventure",
    "RetainerBonus",
    "RevealObjective",
    "RevokeControl",
    "RollDice",
    "RollFlag",
    "RollRecruit",
    "Search",
    "SeekRetainers",
    "SessionMode",
    "SettleRetainers",
    "SetBattlefield",
    "SetCarryingTreasure",
    "SetDoorState",
    "SellTreasure",
    "SetFlag",
    "SetGroupMorale",
    "SetHiddenState",
    "SetHiringIllWill",
    "SetMemberCondition",
    "SetOut",
    "SetPartyColumns",
    "SetReputation",
    "SetRetainer",
    "SetTrapState",
    "SpawnMonsters",
    "SpawnNpcParty",
    "TacticalAction",
    "TacticalDeclaration",
    "TakeControl",
    "TakeItems",
    "TakeTacticalAction",
    "TakeTreasure",
    "TownServiceKind",
    "Travel",
    "TravelToTown",
    "TurnParty",
    "TurnUndead",
    "UnequipItem",
    "UseFeature",
    "UseItem",
    "UseStairs",
    "Wait",
    "WakeMember",
    "WedgeDoor",
    "parse_command",
]


class TownServiceKind(_StrEnum):
    """What a place in town does for the party: each kind stands for the commands it makes legal.

    An author lists the places of a town in
    [`TownSpec.offered_services`][osrlib.crawl.adventure.TownSpec.offered_services], each with one of these kinds, and
    the session then refuses the commands of every kind the town doesn't list. Each command that needs a kind names it
    in [`Command.town_service`][osrlib.crawl.commands.Command.town_service]. A client reads the kinds on offer from
    [`PlayerView.town_service_kinds`][osrlib.crawl.views.PlayerView.town_service_kinds]. The values appear in saved
    documents, so a later release can add a kind but doesn't rename one within a schema version.
    """

    OUTFITTER = "outfitter"
    """A shop that sells gear, with [`PurchaseEquipment`][osrlib.crawl.commands.PurchaseEquipment]."""
    TREASURE_BUYER = "treasure_buyer"
    """Someone who buys gems and jewellery, with [`SellTreasure`][osrlib.crawl.commands.SellTreasure]."""
    MONEY_CHANGER = "money_changer"
    """Someone who changes coins, with [`ExchangeCoins`][osrlib.crawl.commands.ExchangeCoins]."""
    TEMPLE = "temple"
    """A temple that heals, with [`PurchaseHealing`][osrlib.crawl.commands.PurchaseHealing]."""
    HIRING_HALL = "hiring_hall"
    """Wherever people look for work, such as a tavern or a notice board, with
    [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers] and
    [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer]. Paying and dismissing the retainers the party already has
    needs no such place."""


class SessionMode(_StrEnum):
    """Where the party is in play, which determines the commands the session accepts.

    Read the current mode from
    [`GameSession.mode`][osrlib.crawl.session.GameSession.mode], and check it against
    [`Command.allowed_modes_under`][osrlib.crawl.commands.Command.allowed_modes_under] with the session's
    ruleset to find out whether the session accepts a command now. The session refuses a command sent in a
    mode outside that set with `session.command.wrong_mode`.

    The values are lowercase strings, and saves contain them, so a value never changes
    within one `schema_version`. `town`, `traveling`, `exploring`, `encounter`, `battle`, and `tactical` are the
    modes of a game in progress.

    A play command is an action the players choose, like
    [`MoveParty`][osrlib.crawl.commands.MoveParty]. A referee command is an action game logic
    takes, like [`GrantItem`][osrlib.crawl.commands.GrantItem], and its summary starts with
    "Referee:".

    A return visit starts in `returning`. The only command you can send in this mode is
    [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure], a party order.

    `game_over`, `victory`, and `left` are terminal modes. The only play command they accept is
    [`CarryOn`][osrlib.crawl.commands.CarryOn] for a fallen party. It leaves the mode unchanged.
    Check [`Command.allowed_modes`][osrlib.crawl.commands.Command.allowed_modes] for referee commands.
    Only [`PlaceParty`][osrlib.crawl.commands.PlaceParty] can resume play from `game_over`.
    No command resumes play from `victory` or `left`.

    Call [`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off] in a terminal mode to export
    the party. If the party fell, rescue a member or send `CarryOn` before handing off to continue play.
    """

    RETURNING = "returning"
    """The party has returned to an adventure. The game still has to resolve the time away.
    [`GameSession.new`][osrlib.crawl.session.GameSession.new] starts in this mode when you pass `adventure_state`.
    Register listeners, then send [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure] to resume play.
    The game refuses every other command, including referee commands."""
    TOWN = "town"
    """The party can buy gear, sell treasure, and seek healing in town. To leave, use
    [`SetOut`][osrlib.crawl.commands.SetOut] on a map or [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon]
    without one."""
    TRAVELING = "traveling"
    """The party is outdoors on a setting's map, between its towns and its dungeons. It marches with
    [`Travel`][osrlib.crawl.commands.Travel], makes camp with [`Rest`][osrlib.crawl.commands.Rest], and enters the town
    or a dungeon on its hex with [`EnterTown`][osrlib.crawl.commands.EnterTown] or
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon]. A game without a map never has this mode."""
    EXPLORING = "exploring"
    """The party is standing on a cell of a dungeon level. Moving, doors, listening, searching,
    treasure, light, and stairs are legal here, and most of a session is spent in this mode."""
    ENCOUNTER = "encounter"
    """The party has met monsters, and nobody has attacked yet. The party can talk
    ([`Parley`][osrlib.crawl.commands.Parley]), run ([`Evade`][osrlib.crawl.commands.Evade]),
    hold ([`Wait`][osrlib.crawl.commands.Wait]), present a holy symbol
    ([`TurnUndead`][osrlib.crawl.commands.TurnUndead]), or attack
    ([`EngageBattle`][osrlib.crawl.commands.EngageBattle]). It can also drop or use items
    ([`DropItems`][osrlib.crawl.commands.DropItems], [`UseItem`][osrlib.crawl.commands.UseItem]).
    The session refuses every other play command until the encounter ends."""
    BATTLE = "battle"
    """A fight is underway.
    [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] is the only play command
    the session accepts that gives the party an order. Send one per round until the session leaves this mode.
    When the ruleset's [`combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] is `"tactical"`, a fight on a
    wilderness hex can leave this mode for `tactical` and go on there.
    [`TakeControl`][osrlib.crawl.commands.TakeControl], which only changes who gives a companion's orders, is
    accepted too."""
    GAME_OVER = "game_over"
    """The last member standing fell or left. Play stops until a referee or an authored command uses
    [`PlaceParty`][osrlib.crawl.commands.PlaceParty] to resume it. If a character who stayed in town can
    return as a standing player character, the players can use [`CarryOn`][osrlib.crawl.commands.CarryOn]
    and start the next adventure.

    Place the party in town to buy *raise dead* with [`PurchaseHealing`][osrlib.crawl.commands.PurchaseHealing]
    or recruit a magic-user with [`AddMember`][osrlib.crawl.commands.AddMember] to cast *stone to flesh*.
    Until one of the members in [`PartyState.fallen`][osrlib.crawl.states.PartyState.fallen] stands again,
    the party can't win. In town, [`SetOut`][osrlib.crawl.commands.SetOut] on a map,
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] without one,
    [`EndExpedition`][osrlib.crawl.commands.EndExpedition], [`Rejoin`][osrlib.crawl.commands.Rejoin], and
    dungeon or hex placements return `party.fallen`.
    [`LeaveAdventure`][osrlib.crawl.commands.LeaveAdventure] gives up on the rescue and returns to this mode."""
    VICTORY = "victory"
    """The party won the adventure. Show the final screen. The engine refuses play commands, except a
    [`CarryOn`][osrlib.crawl.commands.CarryOn] for a party that fell after it won, and never leaves this mode.
    [`QuestSpec.wins_on`][osrlib.crawl.quests.QuestSpec.wins_on] determines whether the party must return to town or
    can win where it completes the quest."""
    LEFT = "left"
    """The party used [`LeaveAdventure`][osrlib.crawl.commands.LeaveAdventure] to end a visit in town or on the road.
    The engine refuses the commands that it refuses in `victory`."""

    TACTICAL = "tactical"
    """A fight is underway on a grid of 5-foot squares, because the ruleset's
    [`combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] is `"tactical"`. In a dungeon, every fight starts in this
    mode. On a wilderness hex, a fight enters it once a group that will fight is within 120 feet of a member, at the
    start or after some rounds in `battle`, and never goes back.
    [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound] opens each round, and
    [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] and
    [`EndTacticalTurn`][osrlib.crawl.commands.EndTacticalTurn] play it, one combatant's turn at a time. The session
    refuses [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] here, and refuses the tactical commands
    in `battle`. `session.battle` is set as in `battle`, and its
    [`grid`][osrlib.crawl.battle.BattleState.grid] holds the squares. The session leaves this mode when the battle
    ends, as it leaves `battle`."""

    @property
    def terminal(self) -> bool:
        """Whether play has ended. Returns `True` in `game_over`, `victory`, and `left`."""
        return self in (SessionMode.GAME_OVER, SessionMode.VICTORY, SessionMode.LEFT)


class CommandKind(_StrEnum):
    """Who a command comes from: a player, or the game's referee.

    Read it from the class, as [`Command.command_kind`][osrlib.crawl.commands.Command.command_kind]. A server refuses
    a referee command that a player sends, and
    [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission] makes that check with the
    others a server needs.

    A value never changes within one `schema_version`.
    """

    PLAY = "play"
    """An action the players choose, such as [`MoveParty`][osrlib.crawl.commands.MoveParty]."""
    REFEREE = "referee"
    """A ruling or an action of the game's referee, such as [`GrantItem`][osrlib.crawl.commands.GrantItem]. Game logic
    sends it: the interpreter that runs an adventure's triggers, a listener, or a person or a model who referees. A
    game with no referee uses these commands too, because its interpreter sends them."""


class CommandOrder(_StrEnum):
    """Whose order a play command is: the party's, one member's, or one that the command's fields decide.

    Read it from the class, as [`Command.command_order`][osrlib.crawl.commands.Command.command_order]. It's a hint for
    a client that builds a command, so it can ask the right player before the command exists. To authorize a command
    that was sent, call [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission], which
    reads the command and the session.

    A value never changes within one `schema_version`.
    """

    PARTY = "party"
    """The party's decision, such as [`MoveParty`][osrlib.crawl.commands.MoveParty] or
    [`Rest`][osrlib.crawl.commands.Rest]. The command orders no one member, so how the players agree on it is up to
    your game."""
    MEMBER = "member"
    """One member's order. The command's `character_id` is the member who does the work, as in
    [`Search`][osrlib.crawl.commands.Search], [`Parley`][osrlib.crawl.commands.Parley], or
    [`CastSpell`][osrlib.crawl.commands.CastSpell], so ask that member's player."""
    VARIES = "varies"
    """An order that depends on the command's fields, such as
    [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound], which orders each member who declares, or
    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure], which orders one member when it names a `recipient_id` and
    nobody when it doesn't. Build the command and pass it to
    [`GameSession.ordered_members`][osrlib.crawl.session.GameSession.ordered_members] to get the members.
    [`Command.command_order_fields`][osrlib.crawl.commands.Command.command_order_fields] identifies the fields that
    decide."""


_ROUNDS_PER_UNIT: dict[TimeUnit, int] = {
    TimeUnit.ROUND: 1,
    TimeUnit.TURN: ROUNDS_PER_TURN,
    TimeUnit.DAY: ROUNDS_PER_DAY,
}


def _dice_error(kind: str, message: str, numbers: dict[str, int | None] | None = None) -> PydanticCustomError:
    """Build the pydantic error of a dice field, with its `type`, its `msg`, and the numbers for its `ctx`.

    pydantic takes the message as a template and annotates it `LiteralString`, but it replaces only the names of the
    context's keys in braces. No message has one: an expression with a brace doesn't parse, and that error has no
    context.
    """
    return PydanticCustomError(cast(LiteralString, kind), cast(LiteralString, message), numbers)


def _command_dice(expression: str) -> DiceExpression:
    """Parse a command's dice expression, or raise the pydantic error `dice_invalid` when `parse` refuses it.

    Pydantic reports the error in its `ValidationError`, so a web framework that validates a request body returns a
    client error for a malformed expression. [`parse`][osrlib.core.dice.parse] raises `ContentValidationError`, which
    pydantic would let escape from validation.
    """
    try:
        return parse(expression)
    except ContentValidationError as error:
        raise _dice_error("dice_invalid", str(error)) from error


_GRANT_COINS_LIMIT = 1_000_000
"""The most coins a [`GrantCoins`][osrlib.crawl.commands.GrantCoins] `coins_dice` expression can roll."""

_ROLL_FLAG_LIMIT = 1_000_000
"""The highest total a [`RollFlag`][osrlib.crawl.commands.RollFlag] expression can roll: the largest count that a
[`FlagAtLeastCondition`][osrlib.crawl.gates.FlagAtLeastCondition] tests."""

_HARM_LIMIT = 1_000
"""The most hit points a `DamageMember` or `HealMember` amount, or the `amount_dice` expression in its place, can be."""


def _bounded_dice(expression: str, limit: int, what: str, *, minimum: int | None = 1) -> str:
    """Return a dice expression that parses and whose highest total is from `minimum` to `limit`.

    The parser caps the number of dice, the modifier, and the multiplier, so one roll is cheap, and this bound keeps
    the total within what the command's fixed amount allows. An expression whose highest total is below 1, such as
    `"1d4-10"`, is refused too, because a roll below 1 counts as 1 and the dice would never matter. A spawn passes
    `None` for `minimum`, because it takes such an expression and creates one creature.

    An expression that doesn't parse raises `dice_invalid`, and one out of range raises `dice_out_of_range`. The
    module's docstring states what each means and what `ctx` has. `what` starts the message's statement of the limit,
    like `"the damage is"`.
    """
    highest = _highest_total(_command_dice(expression))
    if highest > limit:
        message = f"{expression!r} can roll {highest}, and {what} at most {limit:,}"
    elif minimum is not None and highest < minimum:
        message = f"{expression!r} can roll at most {highest}, and {what} at least {minimum}"
    else:
        return expression
    raise _dice_error("dice_out_of_range", message, {"highest": highest, "limit": limit, "minimum": minimum})


class Command(_Model):
    """The base class of every command.

    You don't construct this class. Construct one of the command classes, which all inherit
    `source` and `command_type` from it, and pass the command to
    [`GameSession.execute`][osrlib.crawl.session.GameSession.execute]. Annotate a parameter
    with `Command` when it takes any command object. Annotate it with
    [`AnyCommand`][osrlib.crawl.commands.AnyCommand] when pydantic has to build the command
    from serialized data.

    Commands are frozen: you can't change a field after construction. The session logs an
    accepted command exactly as it arrived, and replaying the log replays the game.
    Parsing a command ignores fields its class doesn't define, so a command from a newer
    engine still parses on an older one.

    Don't subclass this class to add your own actions. The session has no handler for a
    class defined outside osrlib, and
    [`GameSession.execute`][osrlib.crawl.session.GameSession.execute] raises `ValueError` for
    one. Issue referee commands, or register a
    [`Listener`][osrlib.crawl.session.Listener], instead.
    """

    model_config = ConfigDict(frozen=True, extra="ignore")

    command_type: str
    """The name that identifies the command class in serialized data. Each command class fixes
    it to a distinct snake_case string, like `"move_party"` or `"open_door"`. In Python,
    constructing the class sets it, so you don't pass it.
    [`parse_command`][osrlib.crawl.commands.parse_command] and the
    [`AnyCommand`][osrlib.crawl.commands.AnyCommand] union use it to rebuild the right class
    from a serialized mapping, so a mapping you pass to either one has to include it, like
    the JSON body of a request. A class's value never changes between releases."""
    source: str | None = Field(default=None, min_length=1)
    """Who or what issued the command on whose behalf: an authored trigger or quest id, or the
    name of one of your game's systems. The engine never reads it, so a command with a
    `source` does exactly what the same command without one does. The session logs and
    replays it with the command, so the log alone shows why something happened. Leave it
    `None` when there's nothing to record. An empty string fails validation when the command
    is constructed."""

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(SessionMode) - {
        SessionMode.RETURNING,
        SessionMode.TRAVELING,
    }
    """The session modes that accept this command.

    Read it from the class, like `MoveParty.allowed_modes`, and compare it with
    [`GameSession.mode`][osrlib.crawl.session.GameSession.mode] to offer only the commands
    the session accepts now. It's a class attribute, not a field, so it never serializes.
    [`GameSession.execute`][osrlib.crawl.session.GameSession.execute] checks it before
    anything else. The session refuses a command sent in any other mode with
    `session.command.wrong_mode`.

    The base class allows every mode but `returning`, which accepts only
    [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure], and `traveling`, which a command has to list itself.
    Every play command limits its modes. Most referee commands allow every mode but `returning`, but these referee
    commands limit theirs too:
    [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters],
    [`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty],
    [`PlaceParty`][osrlib.crawl.commands.PlaceParty],
    [`EndEncounter`][osrlib.crawl.commands.EndEncounter],
    [`SetGroupMorale`][osrlib.crawl.commands.SetGroupMorale],
    [`AddMember`][osrlib.crawl.commands.AddMember],
    [`RemoveMember`][osrlib.crawl.commands.RemoveMember],
    [`JoinParty`][osrlib.crawl.commands.JoinParty],
    [`LeaveParty`][osrlib.crawl.commands.LeaveParty], and
    [`HoldUntilEncounterEnds`][osrlib.crawl.commands.HoldUntilEncounterEnds]. Each command's `Modes:` section lists
    its modes.

    A command's `allowed_modes` are the modes the session accepts it in under every ruleset. Some
    commands are legal in more modes under some rulesets, so to offer only the commands the session accepts
    now, call [`allowed_modes_under`][osrlib.crawl.commands.Command.allowed_modes_under] with the session's
    ruleset instead."""
    command_kind: ClassVar[CommandKind]
    """Whether the command is a play command or a referee command, as a
    [`CommandKind`][osrlib.crawl.commands.CommandKind].

    Read it from the class, like `MoveParty.command_kind`. It's a class attribute, not a field, so it never
    serializes. Every class in [`ALL_COMMAND_CLASSES`][osrlib.crawl.commands.ALL_COMMAND_CLASSES] sets it, and this
    base class has no value, so reading `Command.command_kind` raises `AttributeError`. To list the commands a
    player's client can offer, keep the classes whose kind is
    [`CommandKind.PLAY`][osrlib.crawl.commands.CommandKind.PLAY]."""
    command_order: ClassVar[CommandOrder | None]
    """Whose order the command is, as a [`CommandOrder`][osrlib.crawl.commands.CommandOrder], or `None` for a
    referee command, which orders nobody.

    Read it from the class, like `Search.command_order`, to find out which player a client asks before it builds the
    command. It's a class attribute, not a field, so it never serializes. Every command class sets it, and this base
    class has no value. It doesn't say who controls a member:
    [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission] does, for one command."""
    command_order_fields: ClassVar[tuple[str, ...]] = ()
    """The fields that decide whom the command orders, each as a path from the command. Empty when no field does.

    It's a hint for a client's interface, such as the control that picks who searches. To authorize a command, call
    [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission].

    In a path, a dot goes into a nested model, and `[]` after a name stands for each entry of a list. `character_id`
    is a field of the command, as on [`Search`][osrlib.crawl.commands.Search]. `action.character_id`, on
    [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction], is a field of the model in `action`.
    `declarations[].character_id`, on [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound], is a field
    of each model in `declarations`. The same path works on the command's JSON.

    The value at a path is the id of a member the command orders, or `None` when that field orders nobody. Most
    commands have one path. `ResolveBattleRound` has a second, `declarations[].replacement_id`, for the member who
    trades places in the marching order with one who falls back. Two commands need more than their path:

    - [`EndTacticalTurn`][osrlib.crawl.commands.EndTacticalTurn] with no `character_id` orders every member whose
      turn it would end, which the session knows and the command doesn't say.
    - [`SellTreasure`][osrlib.crawl.commands.SellTreasure] has the ids of gems and jewellery at its path,
      `item_ids[]`, and orders the members who carry them.

    It's a class attribute, not a field, so it never serializes. Every class whose `command_order` is `member` or
    `varies` sets it. It's empty for a party command and a referee command."""

    town_service: ClassVar[TownServiceKind | None] = None
    """The kind of place in town the command needs, or `None` for a command that needs none, as most do.

    Read it from the class, like `PurchaseHealing.town_service`. It's a class attribute, not a field, so it never
    serializes. The session refuses the command with `town.service.not_offered` when the kind isn't one of the town's
    [`TownSpec.service_kinds`][osrlib.crawl.adventure.TownSpec.service_kinds]. It makes this check right after the
    check of the mode. A town whose author listed no services offers every kind."""

    @classmethod
    def allowed_modes_under(cls, ruleset: Ruleset) -> frozenset[SessionMode]:
        """The session modes that accept this command under `ruleset`.

        This is the check the session makes before any other: `session.mode in
        type(command).allowed_modes_under(session.ruleset)` is false exactly when the session refuses the command
        with `session.command.wrong_mode`. For every command it contains
        [`allowed_modes`][osrlib.crawl.commands.Command.allowed_modes], and it holds more modes when the
        ruleset makes the command legal in them. Two commands do so today:

        - [`ReadyItem`][osrlib.crawl.commands.ReadyItem] is also legal in `battle` and `tactical` with
          [`Ruleset.readying_takes_action`][osrlib.core.ruleset.Ruleset.readying_takes_action] off.
        - [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield] is also legal in `battle` with
          [`Ruleset.combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] set to `"tactical"`.

        Use this method to list the commands the session accepts now, as a client that offers commands or an
        HTTP API that serves them does. Use `allowed_modes` for what holds under every ruleset, such as a
        reference page or a schema that doesn't depend on a session. A command that passes this check can
        still be refused for another reason, so the method answers only the question of mode.

        Args:
            ruleset: The ruleset the session plays under, usually
                [`GameSession.ruleset`][osrlib.crawl.session.GameSession.ruleset].

        Returns:
            The modes the session accepts the command in under `ruleset`. It contains every mode in
            `allowed_modes`.

        Examples:
            ```python
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.commands import ReadyItem, SessionMode

            assert ReadyItem.allowed_modes_under(Ruleset()) == frozenset({SessionMode.ENCOUNTER})
            free = ReadyItem.allowed_modes_under(Ruleset(readying_takes_action=False))
            assert free == frozenset({SessionMode.ENCOUNTER, SessionMode.BATTLE, SessionMode.TACTICAL})
            ```
        """
        del ruleset
        return cls.allowed_modes

    @classmethod
    def __pydantic_init_subclass__(cls, **kwargs: object) -> None:
        """Reject subclasses that weaken the schema contract via `model_config`."""
        super().__pydantic_init_subclass__(**kwargs)
        if cls.model_config.get("extra") != "ignore":
            raise TypeError(f"{cls.__name__} must keep extra='ignore': the command schema grows additively")
        if not cls.model_config.get("frozen"):
            raise TypeError(f"{cls.__name__} must stay frozen: accepted commands are logged verbatim")


class CommandResult(_Model):
    """The outcome of one command: accepted with its events, or refused with its rejections.

    [`GameSession.execute`][osrlib.crawl.session.GameSession.execute] returns one for each
    command you pass it. Check `accepted` first. When it's `False`, show the player
    `rejections`. When it's `True`, render `events`. That check is your turn loop.

    A refused command draws no dice, spends no game time, changes nothing, and stays out of
    [`GameSession.command_log`][osrlib.crawl.session.GameSession.command_log]. Its result contains the rejections and no
    events. Because a refusal costs the party nothing, show it as the game telling the player "you can't do that", not
    as an error.

    An accepted command's `events` contains everything that happened, in the order the
    session logged it. That includes the events of every command a listener issued in
    reaction, so you can render the whole reaction from one result without reading
    [`GameSession.event_log`][osrlib.crawl.session.GameSession.event_log].
    """

    model_config = ConfigDict(frozen=True)

    accepted: bool
    """Whether the command ran. `False` means the session refused it before running any of it.
    No dice were drawn, no game time passed, nothing changed, and the command isn't in
    [`GameSession.command_log`][osrlib.crawl.session.GameSession.command_log]."""
    rejections: tuple[Rejection, ...] = ()
    """Why the command was refused. It's empty when the command was accepted. Each
    [`Rejection`][osrlib.core.validation.Rejection] has a dotted code and the structured facts
    behind it, never English text, so you choose the words to show. Each
    command's `Rejections:` section lists the codes that command can be refused with."""
    events: tuple[Event, ...] = ()
    """Everything the accepted command caused, in the order the session logged it. It's empty
    when the command was refused. The events of the command itself come first. Then, for each
    registered listener in turn, come the events of the commands that listener issued,
    however deeply nested, and then the events the listener emitted itself. Each event
    appears once. You can render the whole reaction from this tuple, without reading
    [`GameSession.event_log`][osrlib.crawl.session.GameSession.event_log]. Pass an event to
    [`format_message`][osrlib.messages.format_message] for a default English line."""


class PaymentPreview(_Model):
    """What the party would pay, from [`GameSession.preview_payment`][osrlib.crawl.session.GameSession.preview_payment].

    The three payment lists have one entry per member who pays, in the same order. All three are empty for a
    free service or a refusal. Check `rejections` to tell the two apart.
    """

    model_config = ConfigDict(frozen=True)

    rejections: tuple[Rejection, ...] = ()
    """Why the session would refuse the command. Empty when it would accept."""
    payers: tuple[str, ...] = ()
    """The member ids in payment order, including a buyer who would pay alone."""
    payments_cp: tuple[int, ...] = ()
    """The exact value in copper pieces each member would spend after change, zero for a member giving only goods."""
    item_ids: tuple[tuple[str, ...], ...] = ()
    """The goods each member would give, empty for a member paying only coin. As in
    [`ItemsRemovedEvent.item_ids`][osrlib.crawl.events.ItemsRemovedEvent.item_ids], a mundane item's catalog id
    appears once per unit and a magic item or valuable by its instance id."""


class OrderedMember(_Model):
    """A member that a command gives an order to, with who controls them.

    Read one from [`CommandPermission.members`][osrlib.crawl.commands.CommandPermission.members].
    """

    model_config = ConfigDict(frozen=True)

    member_id: str
    """The member's id, as in [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""
    controller_id: str | None
    """The player character whose player gives the member's orders, or `None` when no player character controls the
    member. It's what [`Party.controller_of`][osrlib.crawl.party.Party.controller_of] returns. `None` means the
    referee controls the member, or, with [`Ruleset.referee`][osrlib.core.ruleset.Ruleset.referee] set to `"absent"`,
    that the party has no player character left. When the command is allowed, a member with `None` needs no particular
    player."""


class CommandPermission(_Model):
    """Whether a player may send a command now, and whose orders it gives.

    [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission] returns it, and describes
    what "may" means and what the engine leaves for a server to check.
    """

    model_config = ConfigDict(frozen=True)

    allowed: bool
    """Whether some player may send the command. `False` means no player may, whoever they are. `True` doesn't say
    which player: compare each `controller_id` in `members` with the characters the sender plays."""
    members: tuple[OrderedMember, ...] = ()
    """The members the command gives orders to, in the order
    [`GameSession.ordered_members`][osrlib.crawl.session.GameSession.ordered_members] returns them. It's empty for a
    command that orders no one member, and it's filled in whether or not the command is allowed."""
    rejections: tuple[Rejection, ...] = ()
    """Why no player may send the command, one for each reason. It's empty when `allowed` is `True`. A
    [`Rejection`][osrlib.core.validation.Rejection] here has the same form as one from
    [`GameSession.execute`][osrlib.crawl.session.GameSession.execute], so a client can show both the same way."""


class MoveParty(Command):
    """Move the party one cell, turning to face the way it goes.

    The party must already be in a dungeon. Use
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] to start at the entrance
    and switch to `exploring`. A step onto a cell the party hasn't explored
    uses 10 feet of the party's movement, and a step onto an explored cell uses a third of
    that. Each time the movement adds up to the party's exploration rate, one turn passes on
    the game clock.

    A passage is a [`TransitionSpec`][osrlib.crawl.dungeon.TransitionSpec] whose `kind` is
    `"passage"`, standing on one side of a cell. A move toward that side crosses the passage
    instead of stopping at the wall there. The party arrives at the passage's destination,
    facing its `to_facing`, and the move costs what a step onto that destination cell costs.

    Modes:
        `exploring`

    Rejections:
        - `session.command.wrong_mode` - the session is not exploring a dungeon.
        - `exploration.move.cannot_move` - the party cannot move: no member is living, with the `reason` param
          `"no_living_member"`, it is overloaded, with the `reason` param `"overloaded"`, a living member who isn't
          petrified is unable to walk, every living member is petrified, or every living member who isn't petrified
          is confused, with the `reason` param `"confused"`. A petrified member doesn't stop the party, which brings
          the statue along as it brings a dead member's body.
        - `exploration.move.blocked` - a wall, a closed door, an undiscovered secret
          door, or the edge of the map is on that side, and no passage stands there, or only a hidden
          passage that the party hasn't found.
        - `exploration.transition.gate_refused` - the move would cross a passage
          whose authored condition ([`GateSpec`][osrlib.crawl.gates.GateSpec]) the
          party doesn't meet. The rejection includes the gate's authored refusal text.
          Like every refusal, it costs no movement, no time, and no toll.

    Events:
        [`PartyMovedEvent`][osrlib.crawl.events.PartyMovedEvent] with the new position
        and facing. Arriving in the new cell can set off more, each with a
        separate event. A [`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent]
        follows when the party crosses into a new area, level, or dungeon. A
        [`DoorEvent`][osrlib.crawl.events.DoorEvent] follows for each unwedged door the party
        opened that swings shut behind it. The area's treasure roll arrives as a
        [`HoardGeneratedEvent`][osrlib.crawl.events.HoardGeneratedEvent]. A room
        trap's spring check produces a
        [`DetectionRolledEvent`][osrlib.crawl.events.DetectionRolledEvent] and a
        [`TrapEvent`][osrlib.crawl.events.TrapEvent], and a trap that springs
        resolves at once.

        A pool of burning oil or a *web* on the cell affects the party as it arrives
        ([`DamageDealtEvent`][osrlib.core.events.DamageDealtEvent],
        [`HitPointsReportedEvent`][osrlib.core.events.HitPointsReportedEvent],
        [`DeathEvent`][osrlib.core.events.DeathEvent],
        [`EffectAttachedEvent`][osrlib.core.events.EffectAttachedEvent],
        [`ConditionGainedEvent`][osrlib.core.events.ConditionGainedEvent]). Monsters keyed to
        the area in the adventure (a keyed encounter) meet the party the first time it enters,
        with [`SurpriseRolledEvent`][osrlib.crawl.events.SurpriseRolledEvent]s,
        [`EncounterStartedEvent`][osrlib.crawl.events.EncounterStartedEvent],
        [`ReactionRolledEvent`][osrlib.core.events.ReactionRolledEvent], and
        [`StanceChangedEvent`][osrlib.crawl.events.StanceChangedEvent]. When their reaction is
        to attack, battle opens at once
        ([`BattleStartedEvent`][osrlib.crawl.events.BattleStartedEvent]).

        A move through a passage reports the crossing before the step, as
        [`UseStairs`][osrlib.crawl.commands.UseStairs] does. An
        [`ItemConsumedEvent`][osrlib.crawl.events.ItemConsumedEvent] comes first when
        the passage's gate takes an item as a toll. A `LocationEnteredEvent` follows when the
        level or dungeon changes, with `via` set to `"passage"` and `transition_ref`
        set to the passage's cell. Then come the `DoorEvent`s for the doors that swing shut
        on the level the party left, the `PartyMovedEvent` for the landing cell, and the
        landing cell's events.

        When the step's movement completes a turn on the game clock, the events of that turn
        follow:
        [`EffectExpiredEvent`][osrlib.core.events.EffectExpiredEvent] with a
        [`LightEvent`][osrlib.crawl.events.LightEvent] for a light burning out,
        [`FatigueEvent`][osrlib.crawl.events.FatigueEvent] when the fatigue penalty starts or ends,
        [`ProvisionsEvent`][osrlib.crawl.events.ProvisionsEvent] and
        [`WagePaidEvent`][osrlib.crawl.events.WagePaidEvent] on a day boundary,
        and [`WanderingCheckEvent`][osrlib.crawl.events.WanderingCheckEvent] when a
        wandering-monster check is due.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.EXPLORING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["move_party"] = "move_party"
    direction: Direction
    """Which way to step. The party turns to face that way as it goes, so a move is also a turn.
    To change facing without moving, use [`TurnParty`][osrlib.crawl.commands.TurnParty]. A
    direction with a wall, a closed door, an undiscovered secret door, or the edge of the map
    on that side of the party's cell gets the refusal `exploration.move.blocked`, unless a
    passage stands on that side that isn't a hidden one the party hasn't found. Read
    [`ExploredLevelView.edges`][osrlib.crawl.views.ExploredLevelView.edges] to find which sides
    of the cell the party can leave by."""


class TurnParty(Command):
    """Turn the party in place to a new facing (takes no game time).

    The party must already be in a dungeon (see
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon]). A turn never fails once the
    session is `exploring`.

    Modes:
        `exploring`

    Rejections:
        - `session.command.wrong_mode` - the session is not exploring a dungeon.

    Events:
        [`PartyMovedEvent`][osrlib.crawl.events.PartyMovedEvent] with the unchanged
        position and the new facing.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.EXPLORING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["turn_party"] = "turn_party"
    facing: Direction
    """The direction the party ends up facing. Its position doesn't change and no game time
    passes. The new facing is on the
    [`PartyMovedEvent`][osrlib.crawl.events.PartyMovedEvent], so you can redraw a first-person
    view from that event."""


class ReorderParty(Command):
    """Set the party's marching order.

    Marching order is the order the members walk in, front first. It determines who a door trap
    springs on, who reaches into a treasure cache, and who stands in the front rank when a
    fight starts. Pass the new order in `order`, a tuple of every member's id, front first.
    Send this in town, on the road, or while exploring. The session refuses it once an encounter or
    a battle has begun.

    During a battle, the order changes only when a member withdraws or retreats alone. That
    member trades places with the member named in
    [`BattleDeclaration.replacement_id`][osrlib.crawl.commands.BattleDeclaration.replacement_id].
    The new order stays after the battle, until you send this command again.

    Modes:
        `town`, `traveling`, `exploring`

    Rejections:
        - `session.command.wrong_mode` - an encounter or battle is underway, or the
          session has ended.
        - `exploration.party.bad_order` - `order` doesn't list exactly the current
          members, each once.

    Events:
        A [`PartyReorderedEvent`][osrlib.crawl.events.PartyReorderedEvent] with the new order.
        [`PlayerView.party`][osrlib.crawl.views.PlayerView.party] lists the members in the same
        order.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["reorder_party"] = "reorder_party"
    order: tuple[str, ...] = Field(min_length=1)
    """Every current member's id, dead members included, each exactly once, with the front of
    the marching order first. The ids are the
    [`MemberView.id`][osrlib.crawl.views.MemberView.id] values in
    [`PlayerView.party`][osrlib.crawl.views.PlayerView.party]. Marching order determines who a
    door trap springs on, who reaches into a cache, and who stands in the front rank when a
    fight starts. The session refuses any other list with `exploration.party.bad_order`."""


class SetPartyColumns(Command):
    """Choose how many members the party stands side by side, at most, or let the space decide.

    The SRD leaves the party's formation to the players: "players may decide to move in a two-column
    formation, with well-armoured characters in front, weaker characters in the middle, and a rear guard. The
    group may define different standard marching orders for common situations (e.g. standard exploration,
    combat, opening doors, searching, etc.)." In a dungeon the default is as many abreast as fit, so in an open
    room every member of a small party is in the front rank. Send `columns=2` and the party keeps two abreast
    wherever the space is wider, so its back ranks stay out of melee until a member in front falls or moves.
    Send `columns=None` to restore the default.

    On a wilderness hex, the default is three abreast. With
    [`formation_width_limit`][osrlib.core.ruleset.Ruleset.formation_width_limit] on, enemies in melee
    share four more places than there are members in the row facing them. A row of two gives six enemies
    room to strike. A member who advances alone faces five.

    The setting is [`Party.columns`][osrlib.crawl.party.Party.columns]. It lasts across battles, until you send
    this command again, and it's saved with the party. In a dungeon each rank holds the smaller of `columns` and
    the space's width, [`EncounterView.formation_width`][osrlib.crawl.views.EncounterView.formation_width]. The
    monsters' front rank and an area's footprint keep the space's width, so the monsters that can reach a narrow
    line are as many as before, and each member in front faces more of them.

    Send it in town, on the road, or while exploring, as for [`ReorderParty`][osrlib.crawl.commands.ReorderParty]. The
    session refuses it once an encounter has begun, because the battle's opening ranks come from the setting
    when the battle starts, and a member changes places in a battle only by the moves a round declares. Read
    [`PlayerView.party_columns_rejections`][osrlib.crawl.views.PlayerView.party_columns_rejections] to offer only
    the values the session accepts now. The command takes no game time and rolls nothing.

    Modes:
        `town`, `traveling`, `exploring`

    Rejections:
        - `session.command.wrong_mode` - an encounter or battle is underway, or the session has ended.
        - `exploration.party.bad_columns` - `columns` is less than 1, or more than the members in the party, the
          dead included, and more than the setting in force. The `columns` param is the number sent, and
          `max_columns` is the largest number the session accepts.

    Events:
        A [`PartyColumnsSetEvent`][osrlib.crawl.events.PartyColumnsSetEvent] with the new setting.
        [`PlayerView.party_columns`][osrlib.crawl.views.PlayerView.party_columns] shows it, and in an encounter
        [`PlayerView.rank_width`][osrlib.crawl.views.PlayerView.rank_width] shows the width it gives where the
        party stands.

    Examples:
        ```python
        from osrlib.core.abilities import AbilityScore
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import Character
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import SetPartyColumns
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        members = [
            Character(
                name=name,
                class_id="fighter",
                race="human",
                level=1,
                xp=0,
                scores={ability: 12 for ability in AbilityScore},
                alignment=Alignment.LAWFUL,
                max_hp=8,
                current_hp=8,
            )
            for name in ("Hild", "Osric", "Brand")
        ]
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=members), adventure, seed=7)

        result = session.execute(SetPartyColumns(columns=2))
        print(result.accepted, session.party.columns)
        # True 2
        print([[member.name for member in rank] for rank in session.party.ranks(6)])
        # [['Hild', 'Osric'], ['Brand']]

        too_wide = session.execute(SetPartyColumns(columns=4))
        print(too_wide.rejections[0].code, too_wide.rejections[0].params)
        # exploration.party.bad_columns {'columns': 4, 'max_columns': 3}
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["set_party_columns"] = "set_party_columns"
    columns: int | None = None
    """How many members stand side by side at most, from 1 to the number of members in the party, or `None` to
    restore the default (three abreast on a hex, as many as fit in a dungeon). The bound
    counts the dead, because a dead member keeps a place in the party until a
    [`RemoveMember`][osrlib.crawl.commands.RemoveMember] takes them out, and can be raised. So a setting sent while
    every member lived can be sent again after a death. The setting in force is always accepted, even after a
    `RemoveMember` leaves fewer members than it. A rank never holds more members than are living. The session
    refuses any other number with `exploration.party.bad_columns`."""


class OpenDoor(Command):
    """Open an unstuck, unlocked door on one side of the party's cell (takes no game time).

    The party must be exploring a dungeon (see
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon]). A closed door blocks
    [`MoveParty`][osrlib.crawl.commands.MoveParty], so open it first and then step
    through. The session refuses a command at an undiscovered secret door exactly as it
    refuses one at a blank wall, so a refusal never reveals a hidden door. To open a stuck
    door, use [`ForceDoor`][osrlib.crawl.commands.ForceDoor]. To open a locked one, use
    [`PickLock`][osrlib.crawl.commands.PickLock] first.

    Read the event before moving. The first attempt that finds a door stuck or locked is accepted and leaves
    it shut. The [`DoorEvent`][osrlib.crawl.events.DoorEvent] reports `exploration.door.stuck` or
    `exploration.door.locked` and the party remembers it on [`EdgeView`][osrlib.crawl.views.EdgeView].
    Trying again while the same obstacle holds gives a refusal with the same code.

    A room trap that triggers on `open` belongs to the area on either side of the door.
    Opening the door gives each such trap its chance to spring, 2 in 6 unless the trap's
    [`TrapSpec.chance_in_six`][osrlib.crawl.dungeon.TrapSpec.chance_in_six] says otherwise, on the
    first living member in marching order, unless the party has already found the trap.

    Modes:
        `exploring`

    Rejections:
        - `session.command.wrong_mode` - the session is not exploring a dungeon.
        - `exploration.door.no_door` - no known door on that side of the cell
          (undiscovered secret doors included).
        - `exploration.door.already_open` - the door already stands open.
        - `exploration.door.held` - a *hold portal* that the party knows of holds the door. A hold the party doesn't
          know of gets `exploration.door.stuck` instead.
        - `exploration.door.stuck` - the door is stuck. Force it with
          [`ForceDoor`][osrlib.crawl.commands.ForceDoor].
        - `exploration.door.gate_refused` - the door has an authored
          condition ([`GateSpec`][osrlib.crawl.gates.GateSpec]) the party doesn't
          meet. The rejection includes the gate's authored refusal text.
        - `exploration.door.locked` - the door is still locked, and no member carries its key. Pick the lock
          with [`PickLock`][osrlib.crawl.commands.PickLock] first. A *wizard lock* that no member passes gets this
          code too. The session checks the lock after every other check, so none of the refusals above tells the
          players whether the door has a lock, and this one means the lock is the only obstacle.

    Events:
        A [`DoorEvent`][osrlib.crawl.events.DoorEvent] with code `exploration.door.unlocked` and the id of the member
        who turns the key first when a member's key opens the lock (see
        [`DoorSpec.key_item_id`][osrlib.crawl.dungeon.DoorSpec.key_item_id]), then
        [`ItemConsumedEvent`][osrlib.crawl.events.ItemConsumedEvent] when
        the gate takes an item as a toll, then
        [`DoorEvent`][osrlib.crawl.events.DoorEvent] with code
        `exploration.door.opened`, which includes the gate's success text when its author
        wrote one. A door trap's spring check then produces a
        [`DetectionRolledEvent`][osrlib.crawl.events.DetectionRolledEvent] and a
        [`TrapEvent`][osrlib.crawl.events.TrapEvent], and a trap that springs
        resolves at once: a
        [`SavingThrowRolledEvent`][osrlib.core.events.SavingThrowRolledEvent] when
        it allows a save,
        [`DamageDealtEvent`][osrlib.core.events.DamageDealtEvent] and
        [`HitPointsReportedEvent`][osrlib.core.events.HitPointsReportedEvent] for
        damage, [`EffectAttachedEvent`][osrlib.core.events.EffectAttachedEvent] and
        [`ConditionGainedEvent`][osrlib.core.events.ConditionGainedEvent] for a
        condition it inflicts, and
        [`DeathEvent`][osrlib.core.events.DeathEvent] when it kills outright.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import EnterDungeon, MoveParty, OpenDoor
        from osrlib.crawl.dungeon import Direction, DoorSpec, DungeonSpec, Edge, EdgeKind, LevelSpec, edge_key
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession
        from osrlib.messages import format_message

        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hero = create_character(
            name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=stream
        ).character
        door = Edge(kind=EdgeKind.DOOR, door=DoorSpec())
        level = LevelSpec(number=1, width=2, height=1, entrance=(0, 0), edges={edge_key((0, 0), Direction.EAST): door})
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hero]), adventure, seed=7)
        session.execute(EnterDungeon(dungeon_id="crypt"))

        # The closed door blocks the way east until the party opens it.
        print(session.execute(MoveParty(direction=Direction.EAST)).rejections[0].code)
        # exploration.move.blocked

        result = session.execute(OpenDoor(direction=Direction.EAST))
        print([format_message(event) for event in result.events])
        # ['The door east of (0, 0) opens.']
        print(session.execute(MoveParty(direction=Direction.EAST)).accepted)
        # True
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.EXPLORING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["open_door"] = "open_door"
    direction: Direction
    """Which side of the party's cell the door is on. Read the cell's sides from
    [`ExploredLevelView.edges`][osrlib.crawl.views.ExploredLevelView.edges]: you can name any
    side whose edge has kind `door`. An undiscovered secret door shows as a wall until a
    `secret_doors` [`Search`][osrlib.crawl.commands.Search] finds it."""


class CloseDoor(Command):
    """Close an open door on one side of the party's cell (takes no game time).

    The party must be exploring a dungeon (see
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon]). You rarely need this command,
    because a door the party opened swings shut by itself once the party walks away from it,
    unless it's wedged.

    Modes:
        `exploring`

    Rejections:
        - `session.command.wrong_mode` - the session is not exploring a dungeon.
        - `exploration.door.no_door` - no known door on that side of the cell.
        - `exploration.door.already_closed` - the door is already closed.
        - `exploration.door.wedged` - a wedged door cannot swing.

    Events:
        [`DoorEvent`][osrlib.crawl.events.DoorEvent] with code
        `exploration.door.closed`. The party saw the open door's edge, so at a door with no lock the session records
        [`DoorState.known_not_locked`][osrlib.crawl.dungeon.DoorState.known_not_locked], and a
        [`PickLock`][osrlib.crawl.commands.PickLock] there is refused with `exploration.lock.not_locked`.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.EXPLORING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["close_door"] = "close_door"
    direction: Direction
    """Which side of the party's cell the door is on. Only a door the party knows about counts,
    so this is one of the `door` edges in
    [`ExploredLevelView.edges`][osrlib.crawl.views.ExploredLevelView.edges]. A wedged door
    can't close, and the session refuses it with `exploration.door.wedged`."""


class ForceDoor(Command):
    """Force a stuck door open with one member's STR-based open-doors roll (takes no game time).

    The party must be exploring a dungeon (see
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon]). Every attempt makes noise, so
    the next wandering-monster check gets the noise bonus, except on a level whose
    [`WanderingSpec.enabled`][osrlib.crawl.dungeon.WanderingSpec.enabled] is `False`, where no
    check follows and the session records no noise. A failed attempt also alerts the
    area beyond the door, so its monsters can't be surprised when the party meets them
    there. A door that gives way counts as opened: each room trap that triggers on `open`
    in the area on either side gets its chance to spring, 2 in 6 unless the trap's
    [`TrapSpec.chance_in_six`][osrlib.crawl.dungeon.TrapSpec.chance_in_six] says otherwise, unless the
    party has found it. The trap springs on the member who forced the door, or on the next member standing
    if an earlier spring killed them.

    A member who first finds a lock in the way reports `exploration.door.locked` in a
    [`DoorEvent`][osrlib.crawl.events.DoorEvent]. The command is accepted but stops before the shove, with no
    noise, roll or time spent. Further tries while the lock holds are refused.

    A forced door swings shut behind the party, and it's then stuck again unless
    [`Ruleset.forced_doors_stay_unstuck`][osrlib.core.ruleset.Ruleset.forced_doors_stay_unstuck] is on. With that flag
    on, open the door with [`OpenDoor`][osrlib.crawl.commands.OpenDoor] from then on.

    Modes:
        `exploring`

    Rejections:
        - `session.command.wrong_mode` - the session is not exploring a dungeon.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.member_incapacitated` - the member cannot act.
        - `session.command.member_confused` - the member is confused and can't be told to act.
        - `exploration.door.no_door` - no known door on that side of the cell.
        - `exploration.door.already_open` - the door already stands open.
        - `exploration.door.held` - a *hold portal* that the party knows of holds the door, and the member isn't at
          least 3 levels above its caster. A member who is breaks the hold in one round, with no roll. At a hold the
          party doesn't know of, the attempt is accepted and fails as at a stuck door, after the roll a stuck door
          gets, whose result it ignores.
        - `exploration.door.not_stuck` - the door isn't stuck, or has been freed for good. Open it with
          [`OpenDoor`][osrlib.crawl.commands.OpenDoor].
        - `exploration.door.gate_refused` - the door has an authored
          condition ([`GateSpec`][osrlib.crawl.gates.GateSpec]) the party doesn't
          meet. The session checks the gate before the attempt, so a refused attempt
          makes no noise, alerts nobody, and costs no roll.
        - `exploration.door.locked` - the door is locked, no member carries its key, and forcing doesn't open
          a lock. Pick it with [`PickLock`][osrlib.crawl.commands.PickLock] first. A *wizard lock* that no member
          passes gets this code too. The session checks the lock last, as `OpenDoor` does, so none of the refusals
          above tells the players whether the door has a lock, and no key turns at a door refused before this check.

    Events:
        A [`DoorEvent`][osrlib.crawl.events.DoorEvent] with code `exploration.door.unlocked` and the id of the member
        who turns the key first when a member's key opens the lock (see
        [`DoorSpec.key_item_id`][osrlib.crawl.dungeon.DoorSpec.key_item_id]). The key turns before the attempt, so the
        door stays unlocked whether or not it gives. Then
        [`ItemConsumedEvent`][osrlib.crawl.events.ItemConsumedEvent] on success when
        the gate takes an item as a toll, then
        [`DoorEvent`][osrlib.crawl.events.DoorEvent] with code
        `exploration.door.forced` on success, which includes the gate's success text
        when its author wrote one, or `exploration.door.stuck` on failure. A door that
        gives way is followed by the trap events of each door trap's spring check, as
        for [`OpenDoor`][osrlib.crawl.commands.OpenDoor]. A member who breaks a *hold portal* gets a `DoorEvent` with
        code `exploration.door.hold_broken` instead of `exploration.door.forced`, then the trap events and the
        events of the round the effort takes.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.EXPLORING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["force_door"] = "force_door"
    direction: Direction
    """Which side of the party's cell the stuck door is on, from the `door` edges in
    [`ExploredLevelView.edges`][osrlib.crawl.views.ExploredLevelView.edges]. The session refuses a door
    that isn't stuck with `exploration.door.not_stuck`. Open that one with
    [`OpenDoor`][osrlib.crawl.commands.OpenDoor], which makes no noise."""
    character_id: str
    """The member who tries to force the door, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]. The member's STR sets the open-doors
    chance, so send the strongest member. If the door gives way, a door trap the party hasn't
    found springs on this member."""


class WedgeDoor(Command):
    """Wedge a door with an iron spike so it can't swing shut or be closed (takes no game time).

    The party must be exploring a dungeon (see
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon]). The spike comes from the first
    living member in marching order who carries iron spikes, and one spike is used up. The
    party decides to spend it, so the command never takes one from a member the referee
    controls, and it's refused when only such members carry spikes.
    No play command removes the spike. Only the referee's
    [`SetDoorState`][osrlib.crawl.commands.SetDoorState] with `wedged=False` does.

    Modes:
        `exploring`

    Rejections:
        - `session.command.wrong_mode` - the session is not exploring a dungeon.
        - `exploration.door.no_door` - no known door on that side of the cell.
        - `exploration.door.wedged` - the door is already wedged.
        - `exploration.door.no_spike` - no living member carries iron spikes, apart from a member the
          referee controls.

    Events:
        [`ItemConsumedEvent`][osrlib.crawl.events.ItemConsumedEvent] for the spike,
        then [`DoorEvent`][osrlib.crawl.events.DoorEvent] with code
        `exploration.door.wedged`.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.EXPLORING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["wedge_door"] = "wedge_door"
    direction: Direction
    """Which side of the party's cell the door is on, from the `door` edges in
    [`ExploredLevelView.edges`][osrlib.crawl.views.ExploredLevelView.edges]. Wedging holds the
    door as it stands, open or shut. To keep a way back, wedge an open door before the party
    walks through it."""


class ListenAtDoor(Command):
    """Listen at a door for noise from the area beyond it (takes no game time).

    The party must be exploring a dungeon (see
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon]). The listener needs light, or
    infravision. Each member gets one attempt at each door for the rest of the game. A
    listener who hears the monsters beyond the door keeps them from surprising the party
    when it meets them there. Undead make no noise, so an area that contains only undead
    always sounds silent.

    Modes:
        `exploring`

    Rejections:
        - `session.command.wrong_mode` - the session is not exploring a dungeon.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.member_incapacitated` - the member cannot act.
        - `session.command.member_confused` - the member is confused and can't be told to act.
        - `exploration.door.no_door` - no known door on that side of the cell.
        - `exploration.action.requires_light` - the party is in the dark and the
          listener lacks infravision.
        - `exploration.listen.already_tried` - this character has already listened
          at this door.

    Events:
        [`DetectionRolledEvent`][osrlib.crawl.events.DetectionRolledEvent] with the
        roll, then [`ListenedEvent`][osrlib.crawl.events.ListenedEvent] with code
        `exploration.listen.heard` or `exploration.listen.silent`.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.EXPLORING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["listen_at_door"] = "listen_at_door"
    direction: Direction
    """Which side of the party's cell the door is on, from the `door` edges in
    [`ExploredLevelView.edges`][osrlib.crawl.views.ExploredLevelView.edges]. Listening reaches
    only the area directly beyond that door."""
    character_id: str
    """The member who listens, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. Each
    member gets one attempt at each door for the rest of the game, so send the best listener
    first. A thief hears on the hear-noise chance for their level. A dwarf, an elf, or a
    halfling hears on 2 in 6, and every other class on 1 in 6."""


class PickLock(Command):
    """Pick the lock of a locked door with a thief's skill and thieves' tools (one turn).

    The party must be exploring a dungeon (see
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon]). Only a member with thief
    skills can pick a lock. That member needs thieves' tools in their pack and light,
    and infravision isn't enough. A member who fails can't try that lock again until they
    gain a level. A picked door is unlocked but still closed, so follow with
    [`OpenDoor`][osrlib.crawl.commands.OpenDoor].

    Modes:
        `exploring`

    Rejections:
        - `session.command.wrong_mode` - the session is not exploring a dungeon.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `exploration.lock.not_a_thief` - the member is alive and has no thief skills, whether or not the
          member can act.
        - `session.command.member_incapacitated` - the member cannot act.
        - `session.command.member_confused` - the member is confused and can't be told to act.
        - `session.command.member_weakened` - the member is weakened by *raise dead*, which
          keeps them from using a class ability.
        - `exploration.lock.no_tools` - the member carries no thieves' tools.
        - `exploration.door.no_door` - no known door on that side of the cell.
        - `exploration.lock.not_locked` - the party knows the door has no lock left to pick: a thief unlocked it,
          the party learned that the door has no lock, or the door stands open and has no lock, which the party
          can see.
        - `exploration.action.requires_light` - the party has no light. Infravision
          isn't enough to pick a lock.
        - `exploration.lock.locked_out` - this member already failed at this lock at
          their current level.

    Events:
        [`DetectionRolledEvent`][osrlib.crawl.events.DetectionRolledEvent] with the
        skill roll, then a player-visible [`DoorEvent`][osrlib.crawl.events.DoorEvent] with the thief's id: code
        `exploration.door.unlocked` on a success, or `exploration.door.pick_failed` when the lock holds. The roll is
        the referee's, but the thief knows whether the lock opened. The attempt costs one turn, and the events of
        that turn follow: light burning down, the fatigue rule, and the wandering-monster
        check, each with its usual events.

        At a door with no lock that the party hasn't learned about, the thief finds no lock instead. The command
        rolls nothing and spends no time, records
        [`DoorState.known_not_locked`][osrlib.crawl.dungeon.DoorState.known_not_locked], and emits one
        [`DoorEvent`][osrlib.crawl.events.DoorEvent] with code `exploration.door.not_locked`. A later `PickLock` at
        that door is refused with `exploration.lock.not_locked`.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.EXPLORING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["pick_lock"] = "pick_lock"
    direction: Direction
    """Which side of the party's cell the locked door is on, from the `door` edges in
    [`ExploredLevelView.edges`][osrlib.crawl.views.ExploredLevelView.edges]. The session refuses a door
    that the party knows isn't locked with `exploration.lock.not_locked`."""
    character_id: str
    """The thief who picks, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. The member
    needs thief skills and thieves' tools in their pack. A member who fails can't try that lock
    again until they gain a level, so send the best lock picker first."""


class Search(Command):
    """Search the party's cell for one kind of hidden feature (one turn).

    The party must be exploring a dungeon (see
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon]). The searcher needs light, or
    infravision. Each member gets one attempt for each kind on each cell, for the rest of
    the game. A trap the party has found never springs.

    A `secret_doors` search also finds the caches and transitions that the author hid with
    [`FeatureSpec.hidden`][osrlib.crawl.dungeon.FeatureSpec.hidden] and
    [`TransitionSpec.hidden`][osrlib.crawl.dungeon.TransitionSpec.hidden], and one roll finds
    every hidden thing on the cell. The player view shows a hidden thing only once it is found.

    A `room_traps` search also covers the cell's known doors. A room trap that triggers on
    `open`, in the area beyond a known door, can be found from this side of the door.

    A `room_traps` search also covers the threshold: each cell next to the party's cell that the
    party can see into, across an open side or through a door that stands open when the member
    searches. A room trap that triggers on `enter`, in another area, can be found on that cell
    before the party steps onto it. A shut door hides the floor beyond it, so open the door before
    you search. A member who searched the cell while the door was shut has used that cell's
    `room_traps` attempt, and opening the door doesn't give it back, because a second search of the
    cell would also be a second chance at the trap of the cell's own area. Another member can
    search, or the same member can search from another cell beside the threshold.

    An undiscovered secret door hides any trap behind it from the cells on both sides. So
    when a member discovers a secret door, every member gets their `room_traps` attempt back
    on both cells the door joins, and can search again for the trap behind it. The referee's
    [`SetDoorState`][osrlib.crawl.commands.SetDoorState] with `discovered=True` gives the
    attempts back the same way. Attempts of other kinds, and attempts on every other cell,
    stay used.

    Modes:
        `exploring`

    Rejections:
        - `session.command.wrong_mode` - the session is not exploring a dungeon.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.member_incapacitated` - the member cannot act.
        - `session.command.member_confused` - the member is confused and can't be told to act.
        - `exploration.action.requires_light` - the party is in the dark and the
          searcher lacks infravision.
        - `exploration.search.already_tried` - this member already searched this
          cell for this kind.

    Events:
        [`DetectionRolledEvent`][osrlib.crawl.events.DetectionRolledEvent] with the
        roll, a [`TrapEvent`][osrlib.crawl.events.TrapEvent] for each room trap
        found, with the searcher's id in its `character_id`, then
        [`SearchCompletedEvent`][osrlib.crawl.events.SearchCompletedEvent] listing
        what turned up. For a trap found through a door or on the threshold, the events
        record that side of the party's cell twice: in the trap event's `direction`, and as
        a third part of the token in `found`, `"room_trap:<area id>:<direction>"`. For a
        trap found inside the party's area, they record no side. One turn passes, with the turn's usual events.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.EXPLORING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["search"] = "search"
    character_id: str
    """The member who searches, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. The
    chance depends on the member's class, so match the searcher to `kind`. An elf finds secret
    doors on 2 in 6. A dwarf finds room traps and construction tricks on 2 in 6. Every other
    class has 1 in 6 for secret doors and room traps, and no chance at construction tricks. A
    member weakened by *raise dead* has the chance of any class whatever their own class, because
    the better chances are class abilities. A search with no chance makes no roll, but it still uses
    up the member's attempt at that kind on the cell and takes the turn."""
    kind: Literal["secret_doors", "room_traps", "construction"]
    """Which kind of hidden feature to look for. `secret_doors` checks the four sides of the
    party's cell, and the cell for hidden caches and hidden transitions. `room_traps` checks the
    cell's area, the areas behind its known doors, and the cells next to it that the party can see
    into, so a trap that springs when a door opens, or one that springs when the party walks in, can
    be found from the corridor first.
    `construction` checks the cell for authored construction tricks, like a sliding wall or a
    false floor. Each member gets one attempt for each kind on each cell, so a party covers a
    cell by sending different members, or by sending one member once for each kind."""


class InspectTreasure(Command):
    """Have a thief check a treasure cache on the party's cell for a trap (one turn).

    The party must be exploring a dungeon (see
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon]), and it needs light: infravision
    isn't enough. Only a member with thief skills can find a treasure trap, and each member
    gets one attempt at each cache, until a referee's
    [`SetTrapState`][osrlib.crawl.commands.SetTrapState] arms a trap the party knew of on it again.
    Remove a trap found here with [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap]. Until then, finding
    the trap doesn't disarm it, and it still gets its chance to spring on every
    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure]. Only an authored cache can be
    trapped. Inspecting an available cache the engine generated always finds nothing. A
    generated lair cache stays unknown until the party resolves the area's keyed encounter.

    Modes:
        `exploring`

    Rejections:
        - `session.command.wrong_mode` - the session is not exploring a dungeon.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `exploration.trap.not_a_thief` - the member is alive and has no thief skills, whether or not the
          member can act.
        - `session.command.member_incapacitated` - the member cannot act.
        - `session.command.member_confused` - the member is confused and can't be told to act.
        - `session.command.member_weakened` - the member is weakened by *raise dead*, which
          keeps them from using a class ability.
        - `exploration.feature.unknown` - `feature_id` is malformed, stale, ambiguous,
          or matches no available treasure cache on this cell.
        - `exploration.feature.guarded` - the monsters the party has met in the cache's keyed area
          are standing there, and they guard the cache, whatever their stance. A cache in a room whose
          monsters the party hasn't met isn't guarded, and an author can free one with
          [`FeatureSpec.guarded`][osrlib.crawl.dungeon.FeatureSpec.guarded].
        - `exploration.action.requires_light` - the party has no light. Infravision
          isn't enough to inspect a cache.
        - `exploration.search.already_tried` - this member already inspected
          this cache.

    Events:
        [`DetectionRolledEvent`][osrlib.crawl.events.DetectionRolledEvent] with the
        skill roll, then either a [`TrapEvent`][osrlib.crawl.events.TrapEvent] with code
        `exploration.trap.found` or a
        [`SearchCompletedEvent`][osrlib.crawl.events.SearchCompletedEvent]
        reporting nothing. One turn passes, with the turn's usual events.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.EXPLORING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["inspect_treasure"] = "inspect_treasure"
    character_id: str
    """The thief who inspects, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. Only a
    member with thief skills can find a treasure trap, and each one gets a single attempt per
    cache."""
    feature_id: str
    """Which cache to check for a trap: a `feature:` handle from
    [`MapFeatureView.id`][osrlib.crawl.views.MapFeatureView.id] in the current player view, or the
    cache's raw id, an authored [`FeatureSpec.id`][osrlib.crawl.dungeon.FeatureSpec.id] or the id
    of a cache the engine generated. Both forms stay supported. A player client sends the handle,
    because the player view lists only handles. Both forms resolve against the same caches, the
    available ones the party can reach where it stands, so a raw id reaches and reveals
    nothing that a handle doesn't. A cache anywhere else gets the same
    `exploration.feature.unknown` rejection as an id that no cache has."""


class RemoveTreasureTrap(Command):
    """Have a thief disarm a treasure trap the party has already found (one turn).

    The party must be exploring a dungeon (see
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon]), and it needs light: infravision
    isn't enough. A member must already have found the trap with
    [`InspectTreasure`][osrlib.crawl.commands.InspectTreasure]. Only a member with thief
    skills can try, and each member gets one attempt at each trap, until a referee's
    [`SetTrapState`][osrlib.crawl.commands.SetTrapState] arms the trap again. A failed attempt springs
    the trap on the thief who tried, unless
    [`Ruleset.failed_trap_removal_springs`][osrlib.core.ruleset.Ruleset.failed_trap_removal_springs]
    is off. With the flag off, the trap stays armed and found, and another thief in the party
    can try. Once the trap is removed,
    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure] empties the cache safely.

    Modes:
        `exploring`

    Rejections:
        - `session.command.wrong_mode` - the session is not exploring a dungeon.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `exploration.trap.not_a_thief` - the member is alive and has no thief skills, whether or not the
          member can act.
        - `session.command.member_incapacitated` - the member cannot act.
        - `session.command.member_confused` - the member is confused and can't be told to act.
        - `session.command.member_weakened` - the member is weakened by *raise dead*, which
          keeps them from using a class ability.
        - `exploration.feature.unknown` - `feature_id` is malformed, stale, or
          ambiguous, matches no available trapped cache on this cell, names a cache
          with no trap, or names a trap the party hasn't found.
        - `exploration.feature.guarded` - the monsters the party has met in the cache's keyed area
          are standing there, and they guard the cache, whatever their stance. A cache in a room whose
          monsters the party hasn't met isn't guarded, and an author can free one with
          [`FeatureSpec.guarded`][osrlib.crawl.dungeon.FeatureSpec.guarded].
        - `exploration.trap.already_resolved` - the trap was already removed or has
          already sprung.
        - `exploration.action.requires_light` - the party has no light. Infravision
          isn't enough to remove a trap.
        - `exploration.search.already_tried` - this member already tried to remove
          this trap.

    Events:
        [`DetectionRolledEvent`][osrlib.crawl.events.DetectionRolledEvent] with the
        skill roll, then a [`TrapEvent`][osrlib.crawl.events.TrapEvent]:
        `exploration.trap.removed` on success. A failure gives `exploration.trap.sprung`, or
        `exploration.trap.removal_failed` when `failed_trap_removal_springs` is off.
        The sprung trap resolves at once against the thief, or against every living
        member when the trap catches the whole party. Each step is a separate event:
        a [`SavingThrowRolledEvent`][osrlib.core.events.SavingThrowRolledEvent] when
        the trap allows a save,
        [`DamageDealtEvent`][osrlib.core.events.DamageDealtEvent] and
        [`HitPointsReportedEvent`][osrlib.core.events.HitPointsReportedEvent] for
        damage, [`EffectAttachedEvent`][osrlib.core.events.EffectAttachedEvent] and
        [`ConditionGainedEvent`][osrlib.core.events.ConditionGainedEvent] for a
        condition, [`DeathEvent`][osrlib.core.events.DeathEvent] when it kills
        outright, and
        [`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent], `via`
        `"trap"`, when it drops the party somewhere else. One turn passes.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.EXPLORING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["remove_treasure_trap"] = "remove_treasure_trap"
    character_id: str
    """The thief who works on the trap, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]. A failed attempt springs the trap on
    this member."""
    feature_id: str
    """Which trapped cache to disarm: a `feature:` handle from
    [`MapFeatureView.id`][osrlib.crawl.views.MapFeatureView.id] in the current player view, or the
    cache's raw [`FeatureSpec.id`][osrlib.crawl.dungeon.FeatureSpec.id], since only an authored
    cache can be trapped. Both forms stay supported. A player client sends the handle, because the
    player view lists only handles. Both forms resolve against the same caches, the available
    ones the party can reach where it stands, so a raw id reaches and reveals nothing that a
    handle doesn't. A cache anywhere else, a cache with no trap, and a cache whose trap nobody has
    found all get the same `exploration.feature.unknown` rejection as an id that no cache has."""


class TakeTreasure(Command):
    """Take as much as the party can carry from a cache or pile in one turn.

    Use `feature_id="pile"` on the current hex while traveling or on the current cell while exploring.
    Check [`PlayerView.piles`][osrlib.crawl.views.PlayerView.piles] for the goods there.
    In a dungeon you can also name a treasure cache in
    [`PlayerView.features_here`][osrlib.crawl.views.PlayerView.features_here].

    By default the goods spread across the members who stand, which leaves out a dead member and a
    petrified one, because the party carries a statue as it carries a body. It also leaves out a companion the
    referee controls, whose pack the players don't see, so no treasure goes where the players can't follow it:

    - Each item goes to a member whose class can use it if possible, so the fighter takes the plate mail
      and the magic-user takes the arcane scroll.
    - Gems and jewellery divide by worth.
    - Coins divide evenly, one denomination at a time.

    A member who carries more than their maximum load can't move, and then the party can't
    move either. So the session never gives a member more than their maximum load. The maximum
    load is a weight of 1,600 coins. Under detailed encumbrance, a member who wears gauntlets of
    ogre power can carry 2,600. The party moves at its slowest member's rate, so a heavy load on
    one member slows everyone.

    Name `recipient_id` to have one member take all the goods instead, up to their maximum
    load. That member can be a companion the referee controls, and naming them is the only way such a companion
    takes any. Anything that won't fit stays in the pile. The party can
    lighten its load and come back for it. To change who carries what afterwards, use
    [`GiveItems`][osrlib.crawl.commands.GiveItems].

    Treasure earns XP only once. With immediate awards, only new treasure counts. With awards on
    return, a find the party dropped still counts when brought home, even on a later trip.

    The named recipient, or the first of the members the goods would spread across when nobody is named,
    reaches into the cache. A cache whose trap hasn't been removed gets its chance to spring
    on that member first.

    Modes:
        `traveling`, `exploring`

    Rejections:
        - `session.command.wrong_mode` - the party must be traveling or exploring.
        - `session.command.no_living_members` - nobody is left alive to carry anything, or every
          living member is petrified.
        - `session.command.unknown_member` - `recipient_id` matches no party member.
        - `session.command.member_incapacitated` - the recipient can't act.
        - `session.command.member_confused` - the recipient is confused and can't be told to act.
        - `exploration.treasure.no_carrier` - the command names no recipient, and the only members who stand are
          companions the referee controls. Name one of them in `recipient_id`.
        - `exploration.feature.unknown` - `feature_id` is malformed, stale, or
          ambiguous, or out of reach, or there's no pile on this cell or hex.
        - `exploration.feature.emptied` - the cache has already been emptied.
        - `exploration.feature.guarded` - the monsters the party has met in the cache's keyed area
          are standing there, and they guard the cache, whatever their stance. A cache in a room whose
          monsters the party hasn't met isn't guarded, and an author can free one with
          [`FeatureSpec.guarded`][osrlib.crawl.dungeon.FeatureSpec.guarded].

    Events:
        When the cache has a trap that hasn't been removed or sprung, its spring check comes
        first: a [`DetectionRolledEvent`][osrlib.crawl.events.DetectionRolledEvent], a
        [`TrapEvent`][osrlib.crawl.events.TrapEvent], and the trap's resolution
        when it springs. Then comes one
        [`ItemAcquiredEvent`][osrlib.crawl.events.ItemAcquiredEvent] for each member
        who took something, in marching order, listing their goods and coin value with
        `origin` `"treasure"`. An
        [`ItemsLeftBehindEvent`][osrlib.crawl.events.ItemsLeftBehindEvent] follows
        when the party couldn't carry it all. With immediate awards, a positive share of new treasure
        XP produces an [`XpAwardedEvent`][osrlib.crawl.events.XpAwardedEvent] for each living member.
        One turn passes. A trap that kills the whole party leaves the cache full, and only
        the turn passes.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.items import Coins
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import EnterDungeon, TakeTreasure
        from osrlib.crawl.dungeon import DungeonSpec, FeatureSpec, LevelSpec
        from osrlib.crawl.events import player_copy
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession
        from osrlib.messages import format_message

        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hero = create_character(
            name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=stream
        ).character
        chest = FeatureSpec(id="chest", kind="treasure_cache", cell=(0, 0), coins=Coins(gp=50), item_ids=("rope",))
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), features=(chest,))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hero]), adventure, seed=7)
        session.execute(EnterDungeon(dungeon_id="crypt"))

        result = session.execute(TakeTreasure(feature_id="chest"))
        print([format_message(copy) for event in result.events if (copy := player_copy(event)) is not None])
        # ['character-0001 acquires 50’ coil of rope and 50 gp in coin.']

        # The chest is empty now, so a second try is refused.
        print(session.execute(TakeTreasure(feature_id="chest")).rejections[0].code)
        # exploration.feature.emptied
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TRAVELING, SessionMode.EXPLORING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.VARIES
    command_order_fields: ClassVar[tuple[str, ...]] = ("recipient_id",)

    command_type: Literal["take_treasure"] = "take_treasure"
    feature_id: str
    """Use `"pile"` for the pile on the party's hex or cell. This is the only choice while traveling.

    For a dungeon cache, send the `feature:` handle from
    [`MapFeatureView.id`][osrlib.crawl.views.MapFeatureView.id]. The game also accepts an unambiguous
    [`FeatureSpec.id`][osrlib.crawl.dungeon.FeatureSpec.id] or generated cache ID. Both forms reach only
    caches the party can access from here. An unknown or distant cache gives `exploration.feature.unknown`.
    An empty authored cache gives `exploration.feature.emptied`."""
    recipient_id: str | None = None
    """One member to take all the goods, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id], or `None` to spread it across the
    living members. The named member fills their pack up to their maximum load, and the rest
    stays in the pile. Name a recipient to keep a specific item with a specific member. The
    named member is also the one who reaches into the cache, so a trap that hasn't been
    removed springs on them. If that trap leaves them unable to act, the goods spread across
    the living members instead."""


class UseFeature(Command):
    """Work a feature where the party stands: pull the lever, ring the bell, ask the patron about the job.

    The party must be in a dungeon (see [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon]) or in town. In a dungeon
    it can be exploring, or in an encounter with calm monsters, ones whose stance is `indifferent` or `friendly`. In
    town it reaches every feature of the town's [`features`][osrlib.crawl.adventure.TownSpec.features]. In a dungeon,
    the feature is a `custom` [`FeatureSpec`][osrlib.crawl.dungeon.FeatureSpec] with a
    [`use`][osrlib.crawl.dungeon.FeatureSpec.use] or several [`uses`][osrlib.crawl.dungeon.FeatureSpec.uses], and the
    party reaches it as [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure] reaches a cache: from the feature's cell,
    or from any cell of its area when the feature has no cell. The player view lists a town's features in
    [`PlayerView.town_features`][osrlib.crawl.views.PlayerView.town_features] and a dungeon's on its map, and it lists
    each act on offer in the feature's [`uses`][osrlib.crawl.views.MapFeatureView.uses], with its label, its price, and
    the reasons the session would refuse it now. The command takes the id of an act and never a sentence, so a game that
    lets players say what they do has to pick one of these acts itself.

    The party acts together, and one member does the act: the one in `character_id`, or the first living member in
    marching order who can act when the command names nobody. It matters who when the feature has a
    [`trap`][osrlib.crawl.dungeon.FeatureSpec.trap], which hits that member, or when a trigger's consequence addresses
    [`ACTOR_SELECTOR`][osrlib.crawl.triggers.ACTOR_SELECTOR]. A dead or petrified member doesn't stop the others. The
    act needs no light, because the party can feel for a lever it can't see, as it opens a door in the dark.

    When the use has a [`price`][osrlib.crawl.dungeon.FeatureUseSpec.price], the party pays all of it or the session
    refuses the use. The coin comes from the members' purses in marching order, and the items from their packs in the
    same order. A companion the referee controls pays nothing.

    When the feature has a trap that hasn't sprung or been removed, the act can spring it, on the trap's own
    [`chance_in_six`][osrlib.crawl.dungeon.TrapSpec.chance_in_six]. The trap springs after the payment and before the
    act is reported, so a member the trap kills still did the act, and its triggers still fire. A trap that drops the
    party into an encounter ends the act there, and the use's turns don't pass. A trap that moves the party away from
    calm monsters ends that encounter first, as [`PartWays`][osrlib.crawl.commands.PartWays] does. Any other trap leaves
    the encounter open and the monsters as calm as they were.

    The command does nothing else to the dungeon by itself. It reports the act with a
    [`FeatureUsedEvent`][osrlib.crawl.events.FeatureUsedEvent], and then the use's
    [`turns`][osrlib.crawl.dungeon.FeatureUseSpec.turns] pass. In town they pass as any time in town does, with no
    wandering-monster checks. What the lever does is the adventure's trigger on a
    [`FeatureUsedPattern`][osrlib.crawl.triggers.FeatureUsedPattern], which the
    [`Interpreter`][osrlib.crawl.interpreter.Interpreter] fires after the command. The party can use a feature any
    number of times.

    In an encounter, the calm monsters let the party act, and the encounter stays open. A use with `turns` spends
    them with no wandering-monster check, because the session makes none during an encounter. A use with none takes
    one encounter round.

    Modes:
        `town`, `exploring`, `encounter`

    Rejections:
        - `session.command.wrong_mode` - the session is in a battle, or the game is over.
        - `exploration.feature.unknown` - `feature_id` is malformed, stale, or ambiguous, or names no feature that
          the party can reach where it stands. A feature elsewhere on the level, a construction trick the party
          hasn't found, and an id that no feature has all get this code, so the refusal never tells the players
          that a feature exists somewhere else.
        - `exploration.feature.not_usable` - the feature is here, and the players can do nothing with it: a treasure
          cache, a construction trick, or a `custom` feature with no use on offer.
        - `exploration.feature.use_required` - the feature has more than one use on offer, and the command has no
          `use_id`.
        - `exploration.feature.use_unknown` - `use_id` names no use that the feature has on offer. A use whose
          [`shown_when`][osrlib.crawl.dungeon.FeatureUseSpec.shown_when] doesn't hold gets this code, as an id that
          no use has does.
        - `exploration.feature.not_calm` - an encounter is open, and its monsters aren't calm: their stance isn't
          `indifferent` or `friendly`, or they're chasing the party. The `stance` param
          is their stance.
        - `exploration.feature.nobody_able_to_act` - the command names no member, and no living member can act,
          because each one is paralysed, petrified, asleep, or confused. The session checks the feature first, so a
          feature the party can't reach gets `exploration.feature.unknown` whatever state the party is in.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.member_incapacitated` - the member in `character_id` is dead, paralysed, petrified, or
          asleep.
        - `session.command.member_confused` - the member in `character_id` is confused.
        - `session.command.member_afraid` - during an encounter, the member in `character_id` is afraid and fleeing.
        - `session.command.member_deserting` - during an encounter, the member in `character_id` is a retainer who is
          deserting while a player character stands.
        - `exploration.feature.gate_refused` - the use has a gate
          ([`GateSpec`][osrlib.crawl.gates.GateSpec]) with a condition that doesn't hold. The rejection's `refusal`
          param has the gate's authored refusal text, when its author wrote one. The session checks the gate after
          every other reason to refuse but the price.
        - `exploration.feature.cannot_pay` - the party can't pay all of the use's price. The rejection's `refusal`
          param has the `refusal` text of the use's
          [`narrative`][osrlib.crawl.dungeon.FeatureUseSpec.narrative], when its author wrote one.

        A refused command takes no draw, spends no time, and changes nothing.

    Events:
        An [`ItemConsumedEvent`][osrlib.crawl.events.ItemConsumedEvent] for each item the use's gate takes as a
        toll, then an [`ItemsRemovedEvent`][osrlib.crawl.events.ItemsRemovedEvent] for each member who pays part of the
        price. When the feature has a trap to spring, a referee-visible
        [`DetectionRolledEvent`][osrlib.crawl.events.DetectionRolledEvent] for the roll, and, when the trap springs, a
        [`TrapEvent`][osrlib.crawl.events.TrapEvent] and the events of what it does, with an
        [`EncounterEndedEvent`][osrlib.crawl.events.EncounterEndedEvent] before a move away from calm monsters. Then the
        [`FeatureUsedEvent`][osrlib.crawl.events.FeatureUsedEvent], which includes the success texts of
        the gate and of the use when their author wrote them. Then the use's turns pass, with the turns' usual events,
        and a wandering check that opens an encounter stops them there with the encounter's events. In an encounter,
        the turns bring no wandering check, and a use with no turns brings the events of one encounter round.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import EnterDungeon, GrantItem, UseFeature
        from osrlib.crawl.dungeon import DungeonSpec, FeatureSpec, FeatureUseSpec, LevelSpec
        from osrlib.crawl.events import player_copy
        from osrlib.crawl.gates import GateSpec, HasItemCondition
        from osrlib.crawl.narrative import NarrativeBlock
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession
        from osrlib.crawl.views import build_player_view
        from osrlib.messages import format_message

        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hero = create_character(
            name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=stream
        ).character
        crowbar = GateSpec(
            condition=HasItemCondition(item_id="crowbar"),
            narrative=NarrativeBlock(
                refusal="The lever is rusted fast.", success="The crowbar bites, and the lever groans down."
            ),
        )
        lever = FeatureSpec(
            id="lever",
            kind="custom",
            description="A rusted lever.",
            cell=(0, 0),
            use=FeatureUseSpec(label="Pull the lever", requires=crowbar),
        )
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), features=(lever,))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hero]), adventure, seed=7)
        session.execute(EnterDungeon(dungeon_id="crypt"))

        # The view offers the lever under its handle, and says why the session would refuse it now.
        (shown,) = build_player_view(session).explored[0].features
        (act,) = shown.uses
        print(act.label, [rejection.code for rejection in act.rejections])
        # Pull the lever ['exploration.feature.gate_refused']
        refused = session.execute(UseFeature(feature_id=shown.id))
        print(refused.rejections[0].params["refusal"])
        # The lever is rusted fast.

        session.execute(GrantItem(character_id=hero.id, item_id="crowbar"))
        result = session.execute(UseFeature(feature_id=shown.id))
        print([format_message(copy) for event in result.events if (copy := player_copy(event)) is not None])
        # ['The party acts: Pull the lever. The crowbar bites, and the lever groans down.']
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.EXPLORING, SessionMode.ENCOUNTER}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.VARIES
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["use_feature"] = "use_feature"
    feature_id: str
    """Which feature to work: a `feature:` handle from [`MapFeatureView.id`][osrlib.crawl.views.MapFeatureView.id]
    in the current player view, or the feature's authored [`FeatureSpec.id`][osrlib.crawl.dungeon.FeatureSpec.id].
    Both forms stay supported. A player client sends the handle, because the player view lists only handles. Both
    forms resolve against the same features, the ones the party can reach where it stands, so an authored id reaches
    and reveals nothing that a handle doesn't. A feature anywhere else gets the same `exploration.feature.unknown`
    rejection as an id that no feature has."""
    use_id: str | None = Field(default=None, min_length=1)
    """Which of the feature's uses to do: a `use:` handle from
    [`FeatureUseView.id`][osrlib.crawl.views.FeatureUseView.id] in the current player view, or the use's authored
    [`FeatureUseSpec.id`][osrlib.crawl.dungeon.FeatureUseSpec.id]. A player client sends the handle, because the
    player view lists only handles. `None`, the default, means the one use the feature has on offer, and the session
    refuses it with `exploration.feature.use_required` when the feature has more than one on offer. When the one use on
    offer changes between the view and the command, a command with no `use_id` does the new act, so a client should
    always send the handle of the act the player chose."""
    character_id: str | None = Field(default=None, min_length=1)
    """The member who acts, by [`MemberView.id`][osrlib.crawl.views.MemberView.id], or `None`, the default, for the
    first living member in marching order who can act. Read
    [`FeatureUseView.member_rejections`][osrlib.crawl.views.FeatureUseView.member_rejections] for who can."""


class DropItems(Command):
    """Leave one member's gear or coins on the current hex or dungeon cell.

    Dropping goods while traveling or exploring takes no time. Use
    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure] with `feature_id="pile"` to recover them
    here. Treasure already credited earns nothing again. A find left behind before the return award
    still counts when brought home.

    During an encounter, the drop uses up the encounter round, and the monsters then act on
    their reaction to the party, as for a [`Wait`][osrlib.crawl.commands.Wait]. On a hex, the
    party stops to drop goods. During a dungeon pursuit after an [`Evade`][osrlib.crawl.commands.Evade],
    dropped goods scatter behind the party instead of
    landing in a pile, and can't be picked back up. Dropped coins tempt intelligent pursuers
    and dropped rations tempt unintelligent ones, which can end the pursuit.

    A dropped lantern that was burning goes out, and its oil is lost, as with
    [`ExtinguishSource`][osrlib.crawl.commands.ExtinguishSource]. The member chooses, so each
    `"lantern"` drops an unlit spare first, and a member with two burning lanterns who drops one
    keeps the older light. An
    [`ItemsDroppedEvent`][osrlib.crawl.events.ItemsDroppedEvent] reports the drop, and a
    [`LightEvent`][osrlib.crawl.events.LightEvent] at `exploration.light.extinguished` follows it
    for each light put out.

    Modes:
        `traveling`, `exploring`, `encounter`

    Rejections:
        - `session.command.wrong_mode` - the party must be traveling, exploring, or in an encounter.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.member_incapacitated` - the member can't act.
        - `session.command.member_confused` - the member is confused and can't be told to act.
        - `session.command.member_deserting` - during an encounter, the member is a retainer who is deserting
          while a player character stands, and such a deserter keeps what they carry. A member who is afraid can still
          drop.
        - `exploration.item.nothing_named` - `item_ids` is empty and `coins` has no coins.
        - `items.curse.stuck` - a cursed item whose curse has been revealed can't be
          dropped.
        - `exploration.item.not_carried` - the member doesn't carry one of the items, or
          enough of the coins.
        - `encounter.none_active` - a second check behind the mode gate, which normal
          play never reaches.

    Events:
        [`ItemsDroppedEvent`][osrlib.crawl.events.ItemsDroppedEvent] with what
        was dropped. In an encounter, the encounter round's events follow. During a dungeon pursuit,
        a [`PursuitEvent`][osrlib.crawl.events.PursuitEvent] round follows instead, with
        the drop as bait.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TRAVELING, SessionMode.EXPLORING, SessionMode.ENCOUNTER}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["drop_items"] = "drop_items"
    character_id: str
    """The member whose pack and purse the goods leave, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""
    item_ids: tuple[str, ...] = ()
    """What to drop, one unit per entry, so repeat an id to drop more than one. Name a mundane
    item by its catalog id, like `torch` or `rope_hemp`. Name a magic item, a gem, or a piece
    of jewellery by the per-instance id it has in
    [`MemberView.inventory`][osrlib.crawl.views.MemberView.inventory]. The session refuses
    the same magic item, gem, or piece of jewellery named twice with
    `exploration.item.not_carried`, because the whole item leaves with the first entry. A cursed
    item whose curse has been revealed can't be dropped."""
    coins: Coins = Coins()
    """Coins to drop by denomination. The default drops none. During a dungeon chase, dropped coins are lost."""


class GiveItems(Command):
    """Hand items and coins from one party member to another.

    Use it to spread the load across the party, or to put an item in the hands of the
    member who can use it. `character_id` is the giver, and `recipient_id` is the member
    who takes the goods. A magic item that was equipped releases its effects and arrives
    unequipped in the recipient's pack. The giver chooses, so they keep their light while they
    can: each `"lantern"` gives an unlit spare first, and a member with two burning lanterns who
    gives one keeps the older light. Each `"torch"` gives an unlit torch from the pack first, and the
    torch burning in the giver's hand only when no unlit one is left. A burning torch or lantern
    arrives burning, with the time it has left, and `ItemsGivenEvent.lit_item_ids` lists it. Both
    members must be alive and able to act.

    Giving items takes no time in town, on the road, or while exploring. During an encounter, it uses the round,
    and the monsters then act on their reaction to the party, as for a
    [`Wait`][osrlib.crawl.commands.Wait]. This runs one round of a dungeon chase or stops a
    wilderness flight. The party stands together outside a battle, so any member can
    reach any other.

    In a battle, a member hands over one item as their declaration for the round: a
    [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] with
    `action="give_item"`. The session refuses this command in battle.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`

    Rejections:
        - `session.command.wrong_mode` - a battle is underway, or the session has ended.
        - `session.command.unknown_member` - `character_id` or `recipient_id` matches
          no party member.
        - `session.command.member_incapacitated` - the giver or the recipient can't
          act.
        - `session.command.member_confused` - the giver or the recipient is confused and can't be told to act.
        - `session.command.member_afraid` - during an encounter, the giver or the recipient is afraid and fleeing.
        - `session.command.member_deserting` - during an encounter, the giver or the recipient is a retainer who is
          deserting while a player character stands.
        - `exploration.give.same_member` - the giver and the recipient are the same member.
        - `exploration.item.nothing_named` - `item_ids` is empty and `coins` has no coins.
        - `items.curse.stuck` - a cursed item whose curse has been revealed can't be
          handed over.
        - `exploration.item.not_carried` - the giver doesn't carry one of the items, or
          enough of the coins.

    Events:
        [`EffectReleasedEvent`][osrlib.core.events.EffectReleasedEvent]s for the effects of
        an equipped magic item, then an
        [`ItemsGivenEvent`][osrlib.crawl.events.ItemsGivenEvent] with what changed hands.
        In an encounter, the encounter round's events follow. During a dungeon pursuit, a
        [`PursuitEvent`][osrlib.crawl.events.PursuitEvent] round follows instead.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING, SessionMode.ENCOUNTER}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["give_items"] = "give_items"
    character_id: str
    """The member handing the goods over, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]. The session refuses the recipient's id
    here with `exploration.give.same_member`."""
    recipient_id: str
    """The member taking the goods, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]. Both members have to be alive and able
    to act."""
    item_ids: tuple[str, ...] = ()
    """What changes hands, one unit per entry, so repeat an id to give more than one. Name items
    the same way as in [`DropItems.item_ids`][osrlib.crawl.commands.DropItems.item_ids]: a
    catalog id for a mundane item, and a per-instance id for a magic item, a gem, or a piece
    of jewellery. As there, the session refuses a per-instance id named twice with
    `exploration.item.not_carried`. A magic item that was equipped releases its effects and
    arrives unequipped in the recipient's pack."""
    coins: Coins = Coins()
    """Coins to hand over, by denomination. The default hands over none. Coins move from the
    giver's purse to the recipient's, which is how a party evens out the weight after it takes
    a lot of treasure."""


class TakeItems(Command):
    """Take items and coins from a party member who can't act: one who is dead, paralysed, or asleep.

    Use it when a member falls with goods the party needs, such as the only tinder box, or to strip
    a sleeping member's pack before the party carries them. `character_id` is the member who takes
    the goods and acts, and `from_id` is the helpless member. The goods change hands as a
    [`GiveItems`][osrlib.crawl.commands.GiveItems] from the helpless member would move them: an
    equipped item, worn armour or a wielded weapon included, comes off, a magic item releases its
    effects first, and everything arrives unequipped in the taker's pack. A burning lantern
    arrives burning, with its light. The taker reaches for what burns: a `"torch"` in `item_ids`
    takes a torch burning in the helpless member's hand before an unlit one from their pack, and a
    `"lantern"` takes a burning lantern before an unlit one. Each light moves to the taker with the
    time it has left. The helpless member stays
    in the party, so *raise dead* and *cure light wounds* can still reach them, and the party can
    hand the goods back once they can act.

    A member who can act hands goods over with `GiveItems` instead, and the session refuses them as
    `from_id` with `exploration.take.source_able`. A petrified member's goods are refused with
    `exploration.take.source_petrified`, because the OSE SRD's *flesh to stone* turns "a living
    creature (including equipment) into stone". A cursed item whose curse has been revealed stays
    with the member the curse binds, dead or not, so it's refused with `items.curse.stuck` until
    *remove curse* lifts the curse. A cursed item whose curse hasn't been revealed is taken like any
    other item, still cursed and unrevealed.

    It's legal in town, on the road, while exploring, and during an encounter, with the same timing as
    `GiveItems`. Outside an encounter it takes no time. During an encounter, it uses
    up the encounter round, and the monsters then act on their reaction to the party, as for a
    [`Wait`][osrlib.crawl.commands.Wait]. This runs one round of a dungeon chase or stops a
    wilderness flight. The session refuses it in a battle, which has no declaration that takes goods.

    [`PlayerView.take_items_rejections`][osrlib.crawl.views.PlayerView.take_items_rejections] says,
    for each pair of members, whether the session would refuse the pair now, from the same check
    the command makes, so a character sheet can offer the hand-over only where it's legal.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`

    Rejections:
        - `session.command.wrong_mode` - a battle is underway, or the session has ended.
        - `session.command.unknown_member` - `character_id` or `from_id` matches no party member.
        - `session.command.member_incapacitated` - the taker can't act.
        - `session.command.member_confused` - the taker is confused and can't be told to act.
        - `session.command.member_afraid` - during an encounter, the taker is afraid and fleeing.
        - `session.command.member_deserting` - during an encounter, the taker is a retainer who is deserting while a
          player character stands.
        - `exploration.take.source_petrified` - the member in `from_id` has been turned to stone.
        - `exploration.take.source_able` - the member in `from_id` can act, or is the taker.
        - `exploration.item.nothing_named` - `item_ids` is empty and `coins` has no coins.
        - `items.curse.stuck` - a cursed item whose curse has been revealed can't be taken.
        - `exploration.item.not_carried` - the member in `from_id` doesn't carry one of the items,
          or enough of the coins.

    Events:
        [`EffectReleasedEvent`][osrlib.core.events.EffectReleasedEvent]s for the effects of an
        equipped magic item, then an [`ItemsTakenEvent`][osrlib.crawl.events.ItemsTakenEvent],
        whose `character_id` is the taker and whose `from_id` is the member the goods came from.
        In an encounter, the encounter round's events follow. During a dungeon pursuit, a
        [`PursuitEvent`][osrlib.crawl.events.PursuitEvent] round follows instead.

    Examples:
        ```python
        from osrlib.crawl.commands import TakeItems

        command = TakeItems(character_id="character-0002", from_id="character-0001", item_ids=("tinder_box", "torch"))
        print(command.command_type)
        # take_items
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING, SessionMode.ENCOUNTER}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["take_items"] = "take_items"
    character_id: str
    """The member who takes the goods, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. This
    member acts, so they have to be alive and able to act. During an encounter, the taking is this
    member's action for the round."""
    from_id: str
    """The member whose goods are taken, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. They
    have to be dead, paralysed, or asleep, and not petrified."""
    item_ids: tuple[str, ...] = ()
    """What changes hands, one unit per entry, so repeat an id to take more than one. Name items the
    same way as in [`GiveItems.item_ids`][osrlib.crawl.commands.GiveItems.item_ids]: a catalog id
    for a mundane item, and a per-instance id for a magic item, a gem, or a piece of jewellery. The
    session refuses a per-instance id named twice with `exploration.item.not_carried`. Each `"torch"`
    takes one of the member's burning torches while they have one, and an unlit torch after that, so a
    burning torch counts as a torch they carry. Each `"lantern"` takes a burning lantern while they have
    one, and an unlit lantern after that. `ItemsTakenEvent.lit_item_ids` lists what arrived burning."""
    coins: Coins = Coins()
    """Coins to take, by denomination. The default takes none. Coins move from the helpless member's
    purse to the taker's."""


class WakeMember(Command):
    """Wake a party member whom a *sleep* spell put to sleep, by shaking or slapping them awake.

    The OSE SRD's Sleep page says "**Awakening:** Enchanted creatures can be forcefully awakened (e.g. by
    slapping)." `character_id` is the member who acts, and `target_id` is the sleeper. The command ends every
    effect of the kind `sleep` on the sleeper, the kind a *sleep* spell attaches, whether a member, a monster, an
    NPC adventurer, a scroll, or a device cast it. The sleeper can act again at once.

    The rule is about creatures "enchanted by this spell", so only that sleep ends this way. The session refuses a
    sleeper with `exploration.wake.not_enchanted` when any sleep on them comes from another source: a referee's
    [`SetMemberCondition`][osrlib.crawl.commands.SetMemberCondition] with `asleep`, whose effect has the kind
    `asleep`, or an authored trap's sleep, whose kind is `trap_asleep`. The kinds are in
    [`PlayerView.effects`][osrlib.crawl.views.PlayerView.effects], so the refusal reveals nothing that the view
    doesn't already show.

    It's legal in town, on the road, while exploring, and during an encounter, with the timing of
    [`TakeItems`][osrlib.crawl.commands.TakeItems]. Outside an encounter it takes no time. During an
    encounter, it uses up the encounter round, and the monsters then act on their reaction to the party, as for a
    [`Wait`][osrlib.crawl.commands.Wait]. This runs a round of a dungeon chase or stops a wilderness flight.
    In a battle, declare a [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] with `action="wake"`
    instead, which takes the member's action for the round.

    [`PlayerView.wake_member_rejections`][osrlib.crawl.views.PlayerView.wake_member_rejections] says, for each pair
    of members, whether the session would refuse the pair now, from the same check the command makes.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`

    Rejections:
        - `session.command.wrong_mode` - a battle is underway, or the session has ended.
        - `session.command.unknown_member` - `character_id` or `target_id` matches no party member.
        - `session.command.member_incapacitated` - the member who acts can't act.
        - `session.command.member_confused` - the member who acts is confused and can't be told to act.
        - `session.command.member_afraid` - during an encounter, the member who acts is afraid and fleeing.
        - `session.command.member_deserting` - during an encounter, the member who acts is a retainer who is
          deserting while a player character stands.
        - `party.member.dead` - the member in `target_id` is dead.
        - `exploration.wake.target_petrified` - the member in `target_id` has been turned to stone.
        - `exploration.wake.not_asleep` - the member in `target_id` isn't asleep, or is the member who acts.
        - `exploration.wake.not_enchanted` - a sleep on the member in `target_id` doesn't come from the *sleep*
          spell.

    Events:
        A [`SleeperWokenEvent`][osrlib.crawl.events.SleeperWokenEvent], then an
        [`EffectReleasedEvent`][osrlib.core.events.EffectReleasedEvent] and a
        [`ConditionRemovedEvent`][osrlib.core.events.ConditionRemovedEvent] for each sleep that ends. In an
        encounter, the encounter round's events follow. During a dungeon pursuit, a
        [`PursuitEvent`][osrlib.crawl.events.PursuitEvent] round follows instead.

    Examples:
        ```python
        from osrlib.crawl.commands import WakeMember

        command = WakeMember(character_id="character-0001", target_id="character-0003")
        print(command.command_type)
        # wake_member
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING, SessionMode.ENCOUNTER}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["wake_member"] = "wake_member"
    character_id: str
    """The member who wakes the sleeper, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. This member acts,
    so they have to be alive and able to act. During an encounter, the waking is this member's action for the
    round."""
    target_id: str
    """The sleeping member, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. Every sleep on them has to come
    from the *sleep* spell."""


class LightSource(Command):
    """Light a torch or a lantern, or set fire to a dropped flask of oil (one round).

    Use it in town, on the road, or while exploring. When no living member already has a flame
    burning, the member needs a tinder box, and each strike lights on a 2 in 6. Each
    attempt takes a round, whether or not it lights, as the OSE SRD's tinder box entry says.
    Lighting `oil_flask` consumes a flask from the pile on the party's cell or hex and leaves a pool of burning oil.

    A command makes one strike unless it sets `until_lit`. With `until_lit`, the member keeps
    striking, a round for each strike, until the source lights, until a round passes with an
    event the players see or a change in what the command needs, or until the strikes reach one
    turn of rounds,
    [`ROUNDS_PER_TURN`][osrlib.core.clock.ROUNDS_PER_TURN]. The strikes, the draws, the clock,
    and the state afterwards are the ones that sending the command once for each strike, and
    stopping at the same strike, would give.

    Modes:
        `town`, `traveling`, `exploring`

    Rejections:
        - `session.command.wrong_mode` - an encounter or battle is underway, or the
          session has ended.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.member_incapacitated` - the member can't act.
        - `session.command.member_confused` - the member is confused and can't be told to act.
        - `exploration.light.not_a_source` - `item_id` isn't `torch`, `lantern`,
          or `oil_flask`.
        - `exploration.item.not_carried` - the member doesn't carry the torch or the
          lantern, or carries a lantern and no oil flask. For `oil_flask`, no dropped
          flask is on the current cell or hex. There are no piles in town.
        - `exploration.light.already_burning` - `item_id` is `lantern`, and every lantern
          the member carries is burning. A torch is used up when it's lit, so a member can light
          a second torch while one burns.
        - `exploration.light.no_flame` - no flame is burning in the party, and the member
          has no tinder box.

    Events:
        An [`EffectAttachedEvent`][osrlib.core.events.EffectAttachedEvent] for the light's
        burn time, then a [`LightEvent`][osrlib.crawl.events.LightEvent] with code
        `exploration.light.lit`. A strike that doesn't light produces only a `LightEvent` with
        code `exploration.light.failed`. One round passes either way, and the events of that
        round follow. With `until_lit`, the strikes that failed before the last one produce no
        events, and the `LightEvent` of the last strike states the strikes and the rounds in
        `tries` and `rounds`. A run that stops unlit closes with an
        `exploration.light.failed` event whose `stopped_by` says why, followed by the events of
        the round that stopped it.

    Examples:
        ```python
        from osrlib.crawl.commands import LightSource

        command = LightSource(character_id="character-0001", item_id="torch", until_lit=True)
        print(command.model_dump(mode="json")["until_lit"])
        # True
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["light_source"] = "light_source"
    character_id: str
    """The member who strikes the light and then carries it, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]. The light goes with this member, so the
    party loses it when this member dies."""
    item_id: str
    """Which source to light: `torch`, `lantern`, or `oil_flask`. Lighting a torch uses it up,
    and it burns for a torch's full duration. A lantern burns one oil flask from the member's
    pack, and the member keeps the lantern. `oil_flask` sets fire to a flask already dropped on
    the current cell or hex. If it's still in the pack, use
    [`DropItems`][osrlib.crawl.commands.DropItems] first. The session refuses any other id with
    `exploration.light.not_a_source`."""
    until_lit: bool = False
    """Whether to keep striking the tinder box until the source lights, as one command. The default makes one strike,
    as a command did before the field existed.

    Each strike takes a round, and the member stops at the first of these:

    - The source lights. The `exploration.light.lit` event has the strikes in `tries`.
    - A round passes with an event that the players see, one for which
      [`player_copy`][osrlib.crawl.events.player_copy] returns a copy, such as a light elsewhere burning out, a
      condition ending, or the day's food and water. The `exploration.light.failed` event has
      `stopped_by="interrupted"`, and the round's events follow it, so you can show what happened before you offer
      the command again. A wounded member who wears a ring of regeneration heals every round, which the players see,
      so while that lasts the run stops after each strike.
    - A round changes what the command needs, with events only the referee sees: the party's light changes, as when
      a *darkness* ends, or the command's checks would now refuse it or would light the source with no strike. The
      run stops with `stopped_by="interrupted"` here too, and the player view shows the change.
    - The events of a round that only the referee sees, such as an effect expiring with nothing else to show for it,
      don't stop the run. They stay in the result in the order the rounds made them, before the closing event.
    - The strikes reach one turn of rounds, [`ROUNDS_PER_TURN`][osrlib.core.clock.ROUNDS_PER_TURN], with no
      flame. The `exploration.light.failed` event has `stopped_by="limit"`. The chance of that is (4/6) to the
      power of the turn's rounds.

    No round of a `LightSource` makes a wandering-monster check, so no encounter opens during the run. While a
    living member has a flame burning, the source lights at once with no strike, and the event has `tries` 0 and
    `rounds` 1. An encounter or a battle refuses the command with `session.command.wrong_mode`, with or without
    this field, because a member lights a source only outside them. A listener receives the run's events once,
    after the run, where single commands would give it the event of each failed strike in turn."""


class ExtinguishSource(Command):
    """Put out every torch and lantern one member has burning (takes no game time).

    Use it in town, on the road, or while exploring. The remaining burn time is lost. A doused torch
    is gone, and a doused lantern's oil is gone too, so lighting it again with
    [`LightSource`][osrlib.crawl.commands.LightSource] burns a new flask. A light from a
    spell or a magic sword isn't affected.

    Modes:
        `town`, `traveling`, `exploring`

    Rejections:
        - `session.command.wrong_mode` - an encounter or battle is underway, or the
          session has ended.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.member_incapacitated` - the member can't act.
        - `session.command.member_confused` - the member is confused and can't be told to act.
        - `exploration.light.not_burning` - the member has no torch or lantern burning.

    Events:
        For each doused source, an
        [`EffectReleasedEvent`][osrlib.core.events.EffectReleasedEvent] and a
        [`LightEvent`][osrlib.crawl.events.LightEvent] with code
        `exploration.light.extinguished`.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["extinguish_source"] = "extinguish_source"
    character_id: str
    """The member whose light goes out, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]. Every torch and lantern this member has
    burning goes out, and the remaining burn time is lost rather than saved for later."""


class EquipItem(Command):
    """Equip an item from a member's pack: wear armour or a ring, or wield a weapon (takes no game time).

    Use it in town, on the road, or while exploring. A weapon has to be equipped before a member can
    attack with it in battle. Once monsters are met, a member readies a weapon or a shield from
    the pack instead, with [`ReadyItem`][osrlib.crawl.commands.ReadyItem] in an encounter or a
    `ready_item` declaration or action in a battle, which takes the member's action for the
    round. Under a ruleset whose `readying_takes_action` is off, `ReadyItem` readies for free in
    a battle too. The session checks the member's class rules for armour and
    weapons before anything changes. Name a magic item by its instance id, and a mundane
    item by its catalog id, because mundane items have no per-instance id. A mundane id is
    either a built-in one from [`load_equipment`][osrlib.data.load_equipment] (see the
    [equipment id index](https://mmacy.github.io/osrlib-python/reference/content-ids/equipment/))
    or one the adventure bundles, which isn't in that index.

    A shield or a suit that replaces the one worn sends that one back to the pack, as
    [`UnequipItem`][osrlib.crawl.commands.UnequipItem] does. A worn item whose curse hasn't been revealed
    goes back like any other and stays unrevealed.

    Modes:
        `town`, `traveling`, `exploring`

    Rejections:
        - `session.command.wrong_mode` - an encounter or battle is underway, or the
          session has ended.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.member_incapacitated` - the member can't act.
        - `session.command.member_confused` - the member is confused and can't be told to act.
        - `exploration.item.not_carried` - nothing by that id is in the member's pack.
        - `items.equip.armour_forbidden`, `items.equip.armour_not_allowed`,
          `items.equip.shield_forbidden`, `items.equip.weapon_not_allowed`,
          `items.equip.weapon_forbidden` - the member's class may not use it.
        - `items.equip.two_handed_with_shield` - the member would hold a two-handed
          weapon and a shield together.
        - `items.equip.not_equippable` - potions, scrolls, ammunition, and gear with no
          combat use can't be equipped.
        - `items.equip.not_usable` - the member's class can't use the magic item.
        - `items.ring.hands_full` - the member already wears two rings.
        - `items.curse.stuck` - the item is a shield or a suit of armour, and the member wears one
          already whose curse has been revealed, so it can't come off to make room.

    Events:
        Usually none. Equipping a magic item that works while it's worn can attach its
        effects ([`EffectAttachedEvent`][osrlib.core.events.EffectAttachedEvent]), and the worn
        item that it replaces releases its effects
        ([`EffectReleasedEvent`][osrlib.core.events.EffectReleasedEvent]). Putting
        on a cursed ring identifies it and reveals its curse
        ([`ItemIdentifiedEvent`][osrlib.crawl.events.ItemIdentifiedEvent],
        [`CurseRevealedEvent`][osrlib.crawl.events.CurseRevealedEvent]).
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["equip_item"] = "equip_item"
    character_id: str
    """The member doing the equipping, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]. What they may wear and
    wield depends on their class."""
    item_id: str
    """What to equip, which has to be in this member's pack already. Name a magic item by its
    per-instance id, because each one is a distinct object. Name a mundane item by its catalog
    id, because mundane items stack and have no per-instance id. Both ids are in
    [`MemberView.inventory`][osrlib.crawl.views.MemberView.inventory]."""


class UnequipItem(Command):
    """Take off or put away an equipped item, returning it to the member's pack (takes no game time).

    Use it in town, on the road, or while exploring. A cursed item whose curse has been revealed
    can't be taken off until a *remove curse* lifts the curse, from a caster or from the
    temple's [`PurchaseHealing`][osrlib.crawl.commands.PurchaseHealing].

    Modes:
        `town`, `traveling`, `exploring`

    Rejections:
        - `session.command.wrong_mode` - an encounter or battle is underway, or the
          session has ended.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.member_incapacitated` - the member can't act.
        - `session.command.member_confused` - the member is confused and can't be told to act.
        - `exploration.item.not_equipped` - the member has nothing by that id equipped.
        - `items.curse.stuck` - a cursed item whose curse has been revealed can't be
          taken off.

    Events:
        Usually none. Taking off a magic item that works while it's worn releases its effects
        ([`EffectReleasedEvent`][osrlib.core.events.EffectReleasedEvent]).
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["unequip_item"] = "unequip_item"
    character_id: str
    """The member doing the unequipping, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""
    item_id: str
    """What to take off or put away. Name it the same way as in
    [`EquipItem.item_id`][osrlib.crawl.commands.EquipItem.item_id]. The item has to be equipped
    now, not in the pack. A cursed item whose curse has been revealed stays equipped until a
    *remove curse* lifts the curse."""


class Rest(Command):
    """Rest the party for one turn, a night, a full day (144 turns), or several days in one command.

    Send it in town, on the road, or while exploring. Set `kind` to `"turn"`, `"night"`, or `"day"` to choose
    the length. A turn is ten minutes of game time. A rest clears the party's fatigue, the −1
    penalty a party in a dungeon gets when it goes six turns without a turn of rest
    ([`FATIGUE_KIND`][osrlib.crawl.exploration.FATIGUE_KIND]). Three turns of rest also clear
    exhaustion, the heavier penalty a party gets for running from a long pursuit
    ([`EXHAUSTED_KIND`][osrlib.crawl.exploration.EXHAUSTED_KIND]).

    A night or a day of rest counts as sleep, which casters need before
    [`PrepareSpells`][osrlib.crawl.commands.PrepareSpells]. A full day of rest also applies
    natural healing to every living member.

    In a dungeon, the wandering-monster checks go on while the party rests. A check that
    turns up monsters interrupts the rest and opens an encounter. To lower the chance of each
    check by 1, set `hidden` when the party rests quietly in an out-of-the-way place.

    An interrupted rest isn't sleep, and it heals nobody. It still counts the full turns the
    party rested before the monsters came. One full turn clears fatigue, and each full turn
    counts toward the three turns of rest that clear exhaustion. A rest interrupted during
    its first turn clears nothing.

    On the road, camp lasts until dawn or for eight hours, whichever takes longer. A death or a wandering
    encounter can interrupt the rest. A check that has been [waiting][osrlib.crawl.states.DayCheck] comes as the
    rest begins. An interrupted night or day gives no sleep or healing. Start a new
    rest after the encounter. A night or day in camp has a fire. A one-turn rest has none.
    A new marching day requires both a dawn and a completed night's or day's rest since the first march of
    the current day. A full day's rest anywhere clears the [marching penalty][osrlib.crawl.commands.Travel].

    To rest for several days, set `days` with the `"day"` kind. The session rests one day after another, exactly as
    if you had sent a one-day rest for each: the same dice, the same events, and the same reactions from
    [listeners][osrlib.crawl.session.Listener] between the days. A day can end early. Between days, the rest
    stops if a member dies or leaves, the party changes location or mode, or the party is outside town and lacks
    food or water for the next feeding. The first day starts even if the party has no supplies.
    A [`RestEndedEvent`][osrlib.crawl.events.RestEndedEvent] says why the rest ended and how many days passed,
    unless the session itself ended during the rest, in a loss or a victory. Then the result has no `RestEndedEvent`.
    To show the players what a rest will do before they choose it, read
    [`PlayerView.rests`][osrlib.crawl.views.PlayerView.rests].

    [`GameSession.command_log`][osrlib.crawl.session.GameSession.command_log] records a rest of several days as the
    one-day rests that ran, with any commands that listeners ran between them, and then a
    [`ConcludeRest`][osrlib.crawl.commands.ConcludeRest] that emits the `RestEndedEvent`. So a replay runs everything
    in the same order and gives the same events.

    Modes:
        `town`, `traveling`, `exploring`

    Rejections:
        - `session.command.wrong_mode` - an encounter or battle is underway, or the
          session has ended.

    Events:
        The events of the time that passes come first: light burning down, a
        [`DawnDuskEvent`][osrlib.crawl.events.DawnDuskEvent] for each dawn and dusk, a
        [`TimeElapsedEvent`][osrlib.crawl.events.TimeElapsedEvent] for each mark of the adventure's
        [`TimeElapsedPattern`][osrlib.crawl.triggers.TimeElapsedPattern]s, provisions, retainers' wages, and
        the checks for monsters. A [`RestOwedEvent`][osrlib.crawl.events.RestOwedEvent] reports
        when the marching penalty starts or ends. A [`RestedEvent`][osrlib.crawl.events.RestedEvent] reports
        `exploration.rest.rested` on completion or `exploration.rest.interrupted` if monsters
        or a death on the road cut the rest short. A rest that clears fatigue or exhaustion, interrupted or not, adds a
        [`FatigueEvent`][osrlib.crawl.events.FatigueEvent] or an
        [`ExhaustionEvent`][osrlib.crawl.events.ExhaustionEvent], and a full day's natural
        healing adds a [`HealingAppliedEvent`][osrlib.core.events.HealingAppliedEvent]
        for each member it heals, and for each hurt member whom a condition keeps from healing.
        A member at full hit points gets no healing event. With `days` above 1, those events repeat for
        each day, and a [`RestEndedEvent`][osrlib.crawl.events.RestEndedEvent] comes last, or none does
        when the session ended.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import Rest
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hero = create_character(
            name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=stream
        ).character
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hero]), adventure, seed=7)

        ended = session.execute(Rest(kind="day", days=14)).events[-1]
        print(ended.reason, ended.days, ended.days_asked)
        # completed 14 14
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["rest"] = "rest"
    kind: Literal["turn", "night", "day"]
    """How long to rest. `turn` is a single turn, the rest a party in a dungeon needs once every
    six turns to avoid fatigue. `night` counts as sleep and takes 48 turns, or longer on the road
    if dawn is more than eight hours away. `day` is 144 turns,
    counts as sleep, and applies natural healing to every living member. Sleep is what
    [`PrepareSpells`][osrlib.crawl.commands.PrepareSpells] needs, so a caster's day starts with
    a `night` or a `day` rest. Exhaustion from a pursuit clears after three turns of rest in
    total. In a dungeon or on the road, a wandering encounter can cut any of the three short."""
    hidden: bool = False
    """Whether the party rests quietly in an out-of-the-way place, which the OSE SRD calls hiding.

    On a level with the usual 1-in-6 chance of wandering monsters, a hidden rest makes no
    wandering-monster rolls at all, as long as the party has made no noise and has no bright
    light. That's because `True` lowers the chance of each check during the rest by 1, after
    noise and bright light have raised it, and the session makes no roll for a chance of 0 in 6.
    The flag has no effect in town or on a wilderness hex.

    Your game or the referee decides whether the place qualifies. The session accepts the flag
    as given. With `False`, the default, the checks run at the level's chance with noise and
    light added, as they do while the party explores."""
    # The limit is `clock._ADVANCE_DAYS_LIMIT`, written out because the reference page shows this line.
    days: StrictInt = Field(default=1, ge=1, le=28)
    """How many days to rest, from 1 to 28, the most game time an
    [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime] can pass in one command. A number above 1 needs the `"day"`
    kind, and constructing the command with another kind fails validation. The rest can end on an earlier day, which
    [`RestEndedEvent.days`][osrlib.crawl.events.RestEndedEvent.days] reports. A rest of 1 day emits no
    `RestEndedEvent`. The serialized command has the key only when it's above 1, so every other rest serializes as it
    did before the field existed."""

    @model_validator(mode="after")
    def _several_days_are_days(self) -> Rest:
        if self.days > 1 and self.kind != "day":
            raise ValueError(f"a rest of several days needs kind 'day', got {self.kind!r}")
        return self

    @model_serializer(mode="wrap")
    def _omit_a_single_day(self, handler: SerializerFunctionWrapHandler):
        # Saved command logs and golden files with no long rest don't change. No return annotation, as
        # `XpAwardedEvent`'s serializer explains.
        dumped = handler(self)
        if self.days == 1:
            dumped.pop("days", None)
        return dumped


class PrepareSpells(Command):
    """Choose the spells a caster memorizes, replacing what they had memorized (six turns).

    Use it in town, on the road, or while exploring. The caster must have slept since their last
    preparation: a `night` or `day` [`Rest`][osrlib.crawl.commands.Rest] that a
    wandering encounter didn't interrupt. In a new session the party hasn't slept yet, so a
    caster's first preparation comes after a rest. The selections replace the memorized list rather
    than adding to it. Cast what the caster memorized with
    [`CastSpell`][osrlib.crawl.commands.CastSpell] outside battle, or with a `cast`
    [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] in one.
    The `CastSpell` example shows a caster resting, preparing, and casting.

    Modes:
        `town`, `traveling`, `exploring`

    Rejections:
        - `session.command.wrong_mode` - an encounter or battle is underway, or the
          session has ended.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `magic.memorize.not_a_caster` - the member is alive and their class casts no spells, whether or not
          the member can act.
        - `session.command.member_incapacitated` - the member can't act.
        - `session.command.member_confused` - the member is confused and can't be told to act.
        - `magic.memorize.needs_sleep` - the party hasn't slept since this caster's last
          preparation.
        - `magic.memorize.unknown_spell` - the game lacks a definition for a selection, or the
          caster selected a spell from another adventure that isn't in their visible spell book.
          Players can't see a referee-controlled companion's book.
        - `magic.memorize.wrong_list` - a selection isn't on the caster's spell list.
        - `magic.memorize.divine_reverses_at_cast` - a selection for a divine caster is
          reversed. A divine caster chooses the reversed form when casting instead.
        - `magic.memorize.not_in_book` - an arcane caster's selection isn't in their
          spell book.
        - `magic.memorize.not_reversible` - a reversed selection has no reversed
          form.
        - `magic.memorize.slots_exceeded` - the selections at some spell level outnumber
          the caster's slots at that level.

    Events:
        [`SpellsMemorizedEvent`][osrlib.core.events.SpellsMemorizedEvent] with the
        memorized list. Six turns pass, with each turn's usual events.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["prepare_spells"] = "prepare_spells"
    character_id: str
    """The caster, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. The party has to
    have slept since this caster's last preparation, so send a `night` or `day`
    [`Rest`][osrlib.crawl.commands.Rest] first."""
    selections: tuple[MemorizedSpell, ...] = ()
    """The spells to memorize. They replace the caster's current list rather than adding to it.
    Each [`MemorizedSpell`][osrlib.core.spells.MemorizedSpell] has a spell id and, for an
    arcane caster, whether the copy is the reversed form of a reversible spell. Repeat a spell
    to memorize more than one copy of it. The number at each spell level has to fit the
    caster's slots at that level, and an empty tuple clears the list. The caster's current
    list is in
    [`MemberView.memorized_spells`][osrlib.crawl.views.MemberView.memorized_spells].

    Choose the spells from
    [`MemberView.preparable_spells`][osrlib.crawl.views.MemberView.preparable_spells], which lists
    each spell that this caster may select in its normal form. An arcane caster may also select the
    reversed form of a listed spell that has an entry in
    [`PlayerView.reversed_spell_names`][osrlib.crawl.views.PlayerView.reversed_spell_names]. Group
    the list by [`PlayerView.spell_levels`][osrlib.crawl.views.PlayerView.spell_levels], and at each
    spell level select no more copies than the count there in
    [`MemberView.spell_slots`][osrlib.crawl.views.MemberView.spell_slots]."""


class LearnSpell(Command):
    """Add a spell to an arcane caster's spell book, when they gain a level or a mentor teaches them.

    Use it in town, on the road, or while exploring. At each spell level, no more spells fit in the book
    than the caster has slots at that level. The book never shrinks, so a caster
    who lost a level can have more spells in it than their slots, and can't learn more at
    that level until they regain the slots. No game time passes. What the learning costs in
    the story, like a mentor's week or the price of copying a scroll, is up to you.

    Modes:
        `town`, `traveling`, `exploring`

    Rejections:
        - `session.command.wrong_mode` - an encounter or battle is underway, or the
          session has ended.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.member_incapacitated` - the member can't act.
        - `session.command.member_confused` - the member is confused and can't be told to act.
        - `magic.book.not_arcane` - the member's class isn't an arcane caster.
        - `magic.book.unknown_spell` - the game lacks a definition for `spell_id` or a spell in
          the book, the caster is trying to learn a spell from another adventure, or a
          referee-controlled companion's hidden book contains a spell from another adventure.
          For that companion, the `spell` parameter repeats the requested ID to avoid revealing
          the contents of the book.
        - `magic.book.wrong_list` - the spell isn't on the caster's spell list.
        - `magic.book.duplicate` - the book already contains the spell.
        - `magic.book.capacity_exceeded` - the book is full at the spell's level.

    Events:
        [`SpellBookUpdatedEvent`][osrlib.core.events.SpellBookUpdatedEvent] with
        the added spell.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["learn_spell"] = "learn_spell"
    character_id: str
    """The arcane caster whose book gets the spell, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]. The session refuses a member whose class
    isn't an arcane caster with `magic.book.not_arcane`."""
    spell_id: str
    """The spell to write into the book, by its id in
    [`GameSession.effective_spells`][osrlib.crawl.session.GameSession.effective_spells]: a
    built-in spell (see the
    [spell id index](https://mmacy.github.io/osrlib-python/reference/content-ids/spells/)) or one
    the adventure bundles. It has to be on the spell list of the caster's class. At each spell
    level, no more spells fit in the book than the caster has slots at that level.
    [`MemberView.learnable_spells`][osrlib.crawl.views.MemberView.learnable_spells] lists each
    spell that this caster may learn, so build a learn dialog from it."""


class CastSpell(Command):
    """Cast a memorized spell outside battle (one round).

    The caster needs a memorized copy of the spell, which
    [`PrepareSpells`][osrlib.crawl.commands.PrepareSpells] gives them, and casting uses the
    copy up. Each target is an entity id, or a `cell:` reference for a spell that affects a
    place. This command isn't legal during an encounter or a battle. To cast at monsters the
    party has met, open battle with
    [`EngageBattle`][osrlib.crawl.commands.EngageBattle] and declare a `cast`
    [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] in the round.

    Modes:
        `town`, `traveling`, `exploring`

    Rejections:
        - `session.command.wrong_mode` - an encounter or battle is underway, or the
          session has ended.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.member_incapacitated` - the member can't act. A living member whose class casts no
          spells skips this check and gets the refusals below, as they would if they could act.
        - `session.command.member_confused` - the member is confused and can't be told to act.
        - `magic.cast.unknown_spell` - the game lacks the spell's definition or the spell is from
          another adventure and its ID is hidden from the players.
        - `magic.cast.silenced_area` - a *silence* effect covers the party's cell.
        - `magic.cast.unknown_target` - a target id isn't a party member's. No encounter is open
          in this command's modes, so the party can act on no other creature. A monster or an NPC
          adventurer of an encounter that has ended gets this code, with the same params as an id
          that matches nothing. A cell reference gets it too when it doesn't name a cell of the
          level the party stands on, and every cell reference gets it in town.
        - `magic.cast.not_memorized` - the caster has no memorized copy. A member who
          can't cast spells at all gets this code too.
        - `magic.cast.caster_incapacitated`, `magic.cast.caster_restrained`,
          `magic.cast.anti_magic_shell` - the caster can't cast right now.
        - `magic.cast.not_reversible` - `reversed` is set on a spell with no reversed
          form.
        - `magic.cast.unknown_mode` - `mode` matches no mode of the spell.
        - `magic.cast.target_count` - the number of targets is wrong for the mode.
        - `magic.cast.target_must_be_creature` - a target is a cell reference, and the
          mode works only on creatures, like *fire ball*'s or *sleep*'s.
        - `magic.cast.out_of_range` - a target is beyond the spell's range.

    Events:
        [`SpellCastEvent`][osrlib.core.events.SpellCastEvent], then the events of the
        spell's resolution: saving throws, damage, healing, and effects attached, each a
        separate event. One round passes.

    Examples:
        A magic-user rests in town, prepares *light*, and casts it on themselves in the
        dungeon so the party can see:

        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.spells import MemorizedSpell
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import CastSpell, EnterDungeon, PrepareSpells, Rest
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        mage = create_character(
            name="Wenna",
            class_id="magic_user",
            alignment=Alignment.NEUTRAL,
            ruleset=Ruleset(),
            stream=stream,
            starting_spell_ids=["light_mu"],
        ).character
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[mage]), adventure, seed=7)

        prepare = PrepareSpells(character_id=mage.id, selections=(MemorizedSpell(spell_id="light_mu"),))
        print(session.execute(prepare).rejections[0].code)  # no sleep yet
        # magic.memorize.needs_sleep
        session.execute(Rest(kind="night"))
        print(session.execute(prepare).accepted)
        # True

        session.execute(EnterDungeon(dungeon_id="crypt"))
        light = CastSpell(character_id=mage.id, spell_id="light_mu", mode="illuminate", targets=(mage.id,))
        result = session.execute(light)
        print([event.code for event in result.events])
        # ['magic.cast.cast', 'effects.effect.attached']
        print(session.party_light())
        # (True, True)
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["cast_spell"] = "cast_spell"
    character_id: str
    """The caster, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. The caster needs a
    memorized copy of the spell, and casting uses it up."""
    spell_id: str
    """The spell ID from [`MemberView.memorized_spells`][osrlib.crawl.views.MemberView.memorized_spells].
    Send the full ID, including the `@<key>/` prefix for a spell from another adventure.
    The [spell ID index](https://mmacy.github.io/osrlib-python/reference/content-ids/spells/)
    lists only built-in spells. A caster without a memorized copy gets `magic.cast.not_memorized`."""
    mode: str
    """Which of the spell's usages to cast, by that usage's
    [`SpellMode.key`][osrlib.core.spells.SpellMode] on the form you're casting. A spell with
    several usages, like *light*, has one mode for each. For a spell with one usage, you still name
    its one key. The session refuses a key the form doesn't have with `magic.cast.unknown_mode`."""
    reversed: bool = False
    """Cast the reversed form, like *cause light wounds* for *cure light wounds*. An arcane
    caster fixes the form when memorizing, so a reversed cast needs a reversed copy memorized.
    A divine caster memorizes the normal form and chooses the form here, when casting. The session
    refuses `reversed` on a spell with no reversed form, with `magic.cast.not_reversible`."""
    targets: tuple[str, ...] = ()
    """Who or what the spell targets: a party member's
    [`MemberView.id`][osrlib.crawl.views.MemberView.id], in any state, or, for a spell that
    affects a place rather than a creature, a cell reference in the
    `cell:{dungeon}:{level}:{x},{y}` form that [`cell_ref`][osrlib.crawl.dungeon.cell_ref]
    builds. A dead or petrified member can be named, so *raise dead* and *stone to flesh* work on
    them. The session refuses any other id with `magic.cast.unknown_target`, a monster's or an NPC
    adventurer's included, even one an earlier event named. A cell reference has to name a cell of
    the level the party stands on. The session refuses one that doesn't parse, names no cell of the
    adventure, or names a cell of another level or another dungeon with `magic.cast.unknown_target`,
    and in town it refuses every cell reference that way. A member who is invisible is still a
    target. The mode's targeting sets how many targets it takes, and the session refuses the
    wrong number with `magic.cast.target_count`.
    The session refuses a cell reference for a mode that works only on creatures with
    `magic.cast.target_must_be_creature`."""


class UseItem(Command):
    """Use a magic item: drink a potion, read a scroll, or activate a wand, staff, or rod (one round).

    Use it on the road, while exploring, or during an encounter. In battle, use an item with a
    `use_item` [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] instead. Name the
    member in `character_id` and the item in `item_id`. Using an item that has a use identifies it
    and reveals any curse. A magic sword that can light up when its wielder says so, the sword +1, light or
    the sword +1, flaming, turns its light on or off. A flaming sword whose flame burns deals fire
    damage. The light has no duration, stays with the sword when it changes hands, and goes out
    when no member carries the sword.

    In forest or jungle, attacking or hostile monsters that surprised only the party act before the member can use
    the item. Nothing is spent, and battle starts.

    The player view names a magic item the party hasn't identified only by its category, as "a ring" or
    "a scroll", or by the weapon or armour underneath it, as in "a sword with a faint aura". So a command
    of such an item is accepted or refused only on what the view shows, and an accepted one takes the
    round whatever the item turns out to be. The checks come in one order: the member can act, the
    member carries the item, and then, for a scroll, the checks listed under Rejections. An unidentified
    item that isn't a potion, a scroll, or a device takes no further check. A sword that lights on command
    is lit and identified. Any other such item does nothing, stays unidentified, and reports
    `items.item.no_effect`. Once the item is identified, a command of an item with no use is refused with
    `items.use.not_usable` at no cost.

    A device is a wand, a staff, or a rod. `target_id` is the id of whoever the item is used on:
    the party member who drinks a potion, a creature for a staff of healing's touch, or an
    encounter group for a device that covers an area. When the member reads a scroll with several
    spells on it, choose the spell and its targets with `spell_id`, `mode`, and `targets`. They
    work like the same fields of [`CastSpell`][osrlib.crawl.commands.CastSpell]. Set `reversed` to read the
    spell's reversed form.

    A scroll or a staff of healing names as a target only a creature the party can act on now: a
    party member, in any state, or a creature in a group of the open encounter that hasn't fled,
    which the player view lists in
    [`EncounterGroupView.members`][osrlib.crawl.views.EncounterGroupView.members]. A scroll's
    spell can't name a dead creature of the encounter, as a battle's `cast` can't. The session
    refuses any other id with the code it gives an id that matches nothing, so a creature of an
    encounter that has ended gets the same answer as an id that never existed.

    A device whose powers the session doesn't resolve, like a staff of commanding, spends a charge,
    and its [`ItemUsedEvent`][osrlib.crawl.events.ItemUsedEvent] has the device's text in `manual`
    for the referee to rule on. The staves of power and wizardry strike only in a battle, so here
    a use of either one is one of their other powers, like the cone of cold, the same way. The
    staff of striking has no other power, so the session refuses it with `items.use.battle_only`.

    A rod, staff, or wand the party hasn't identified follows the same rule. Its use is refused only for a
    `target_id` that names nothing the party can act on (a party member, a creature in a group of the open
    encounter that hasn't fled, or such a group), or that names an invisible monster or NPC adventurer of the
    open encounter. A use the device's own checks under Rejections would refuse
    is accepted and takes the round, but it does nothing, spends no charge, leaves the device unidentified,
    and reports `items.device.unusable`. So the session never tells the players for free which device it is.

    A member can give a potion they carry to another member to drink. The use is the carrier's,
    and so is the round it takes. The potion's effect lands on the drinker. Outside a battle the
    party stands together, so any member can reach any other.

    A scroll casts its spell at the lowest level that can cast it, whatever the reader's level.
    The session checks the read at that level. For example, a *magic missile* scroll fires one
    missile, so it takes one target, even when a 6th-level magic-user reads it. The session
    refuses a read before it uses up the scroll.

    A scroll the party hasn't identified lists none of its spells in the view. Under the same rule, a read
    of one is refused only for the member's sight, the light, a spent scroll, and each target in `targets`
    that a spell can't name (`magic.cast.unknown_target`, or `magic.cast.invisible_target` for an
    invisible monster or NPC adventurer of the open encounter). A cursed scroll, a protection scroll, and a
    treasure map work as an identified one does. A spell scroll that the member's class can't use casts
    nothing and spends nothing, stays unidentified, and reports `items.scroll.unusable`. One the class can
    use casts the spell `spell_id` names, or its first spell, when that spell is on it and the mode and
    targets are ones the cast accepts. Otherwise the read casts nothing and spends nothing, identifies the
    scroll, and reports `items.scroll.misread`. A member who can't cast now, such as one who is silenced,
    still reads it that way, and so does a silenced member who reads a protection scroll: it's identified,
    and nothing is conjured or spent. So a guess never costs a spell, but it costs the round, and the
    refusals below that depend on a scroll's contents are given only for an identified scroll.

    Modes:
        `traveling`, `exploring`, `encounter`

    Rejections:
        Any item:

        - `session.command.wrong_mode` - the session is in town or in battle, or has
          ended.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.member_incapacitated` - the member can't act.
        - `session.command.member_confused` - the member is confused and can't be told to act.
        - `session.command.member_afraid` - during an encounter, the member is afraid and fleeing.
        - `session.command.member_deserting` - during an encounter, the member is a retainer who is deserting while a
          player character stands.
        - `exploration.item.not_carried` - the member carries no magic item with
          that instance id.
        - `items.use.not_usable` - the item is identified and has no use, or the member's class
          can't use the identified device.

        By kind of item:

        - Potions: `items.use.target_not_allowed` when `target_id` isn't a party member's
          id, and `items.use.target_cannot_drink` when it's the id of a member who is dead or
          turned to stone. A member who is asleep or paralysed can be given a potion to drink.
        - Scrolls: `items.scroll.reader_blind` (the OSE SRD's Scrolls and Maps page says "A scroll can only be
          used if there is enough light to read by", so a blind member reads no scroll), then
          `exploration.action.requires_light` (reading needs light, and infravision isn't enough), then
          `items.scroll.spent` (a spell scroll with no spells left, which only a save made elsewhere holds). A
          silenced member reading an identified protection scroll, which works by "Reading the script aloud", gets
          `magic.cast.caster_incapacitated`. For an identified spell scroll, `items.scroll.wrong_caster`,
          `items.scroll.no_such_spell`, and `items.scroll.unknown_spell` (the session's spell
          catalog doesn't have the spell, or no built-in class casts it, so it has no
          [`minimum_caster_level`][osrlib.core.spells.minimum_caster_level] to resolve at), in
          that order, so a member who can't read the scroll
          gets `items.scroll.wrong_caster` whatever `spell_id` names. A read also gets the checks of a cast, at the
          scroll's level: `magic.cast.unknown_target` (a target that isn't a party member and
          isn't a living creature in a group of the open encounter that hasn't fled, or a cell
          reference that doesn't name a cell of the level the party stands on),
          `magic.cast.invisible_target` (an invisible monster or NPC adventurer of the open
          encounter, while an invisible member is still a target), `magic.cast.not_reversible`,
          `magic.cast.unknown_mode`,
          `magic.cast.target_count`, `magic.cast.target_must_be_creature`,
          `magic.cast.out_of_range`, `magic.cast.caster_incapacitated`,
          `magic.cast.caster_restrained`, and `magic.cast.anti_magic_shell`.
        - Devices, identified: `items.device.inert` (no charges left),
          `items.use.target_required` (an area device used in an encounter needs a
          `target_id`), `items.use.unknown_target` (a group that isn't in the open encounter or
          has fled, or a staff of healing's target that isn't a party member and isn't in a group
          of the open encounter that hasn't fled), `items.use.target_cannot_be_healed` (a
          staff of healing used on a creature that's dead or turned to stone),
          `items.use.invisible_target` (a staff of healing used on an invisible monster or NPC
          adventurer of the open encounter that stands),
          `items.use.target_healed_today` (a staff of healing used on a creature it already
          healed today, because the OSE SRD's staff "Is effective on any individual at most once
          per day"), and `items.use.battle_only` (a staff whose only power is its strike, like the staff of
          striking, works only as a battle declaration).
        - Devices the party hasn't identified: `items.use.unknown_target`, for a `target_id` that
          names no party member, no creature in a group of the open encounter that hasn't fled, and no such
          group, and `items.use.invisible_target`, for an invisible monster or NPC adventurer of the open
          encounter that stands.

    Events:
        [`ItemIdentifiedEvent`][osrlib.crawl.events.ItemIdentifiedEvent], and
        [`CurseRevealedEvent`][osrlib.crawl.events.CurseRevealedEvent] for a cursed item,
        the first time the item is used. An
        [`ItemUsedEvent`][osrlib.crawl.events.ItemUsedEvent] records what happened:
        a potion drunk, potions mixed, a scroll read, a device activated, a cursed
        scroll's curse, or a command of an unidentified item that did nothing. The events
        of the item's effect follow: healing, saving throws, damage, effects attached, and a scroll's
        [`SpellCastEvent`][osrlib.core.events.SpellCastEvent], each a separate event. While
        exploring, one round passes. During an encounter, the encounter round's events
        follow instead. During a dungeon pursuit, a [`PursuitEvent`][osrlib.crawl.events.PursuitEvent]
        round follows, because the party keeps running. When a wand of fear or a scroll of
        *cause fear* frightens only some of a group, a
        [`MonsterFledEvent`][osrlib.crawl.events.MonsterFledEvent] for the new group of afraid
        members comes before the round's events.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TRAVELING, SessionMode.EXPLORING, SessionMode.ENCOUNTER}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["use_item"] = "use_item"
    character_id: str
    """The member using the item, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. The
    member has to carry the item, and for a wand, staff, or rod, the member's class has to be
    able to use it."""
    item_id: str
    """The magic item to use, by its per-instance id from
    [`MemberView.inventory`][osrlib.crawl.views.MemberView.inventory]. Only magic items can be
    used with this command, so the session refuses a mundane item's id with
    `exploration.item.not_carried`."""
    target_id: str | None = None
    """Who the item is used on, for a potion or a device: a wand, a staff, or a rod.

    For a potion, pass the id of the party member who drinks it. The member in `character_id`
    gives it to them, and the potion's effect lands on them. Leave it `None`, or pass
    `character_id`, and the member who uses the potion drinks it. The session refuses an id that
    isn't a party member's with `items.use.target_not_allowed`, and a member who is dead or turned
    to stone with `items.use.target_cannot_drink`.

    For a device, pass a creature's id for a device that heals by touch, or an encounter group's
    [`EncounterGroupView.id`][osrlib.crawl.views.EncounterGroupView.id] for a device that covers
    an area. A healing device with `None` heals the member using it. It can touch a party member
    or a creature in a group of the open encounter that hasn't fled, and the session refuses any
    other id with `items.use.unknown_target`, a creature of an encounter that has ended included.
    The session refuses a healing device on a creature that's dead or turned to stone with
    `items.use.target_cannot_be_healed`. Then it refuses an invisible monster or NPC adventurer of
    the open encounter with `items.use.invisible_target`, while an invisible member is still a
    target. It refuses a healing device on a creature it already healed today with
    `items.use.target_healed_today`."""
    spell_id: str | None = None
    """The ID of the spell to read. For a spell from another adventure, use the full ID shown in
    [`PlayerView.spell_names`][osrlib.crawl.views.PlayerView.spell_names].
    `None` reads the first spell left on the scroll. Once the party has identified the scroll, its entry in
    [`MemberView.inventory`][osrlib.crawl.views.MemberView.inventory] lists the spells left, in the order a read
    takes them. Leave it `None` for anything that isn't a scroll."""
    mode: str | None = None
    """Which of the read spell's usages to cast, by that usage's
    [`SpellMode.key`][osrlib.core.spells.SpellMode]. `None` casts the first usage of the form the read takes,
    which is right for a spell with one usage."""
    reversed: bool = False
    """Read the scroll's spell in its reversed form, like *cause light wounds* off a scroll of *cure light wounds*.
    The reader chooses the form when reading, from an arcane scroll or a divine one, as a divine caster chooses when
    casting. Outside a battle, an identified scroll's spell with no reversed form is refused with
    `magic.cast.not_reversible`, the code a memorized cast gets. A read of a scroll the party hasn't identified isn't
    refused for it: the read reports `items.scroll.misread`, as any read the cast can't take does. The field applies
    only to a spell scroll, and the session ignores it for any other item, as it does for a battle's `use_item`
    declaration."""
    targets: tuple[str, ...] = ()
    """The read spell's targets, named as in
    [`CastSpell.targets`][osrlib.crawl.commands.CastSpell.targets]. During an encounter, a target
    can also be a living creature in a group that hasn't fled, by its
    [`EncounterMemberView.id`][osrlib.crawl.views.EncounterMemberView.id]. When it's empty,
    `target_id` is the single target, so a scroll spell with one target needs only `target_id`."""


class IdentifyItem(Command):
    """Referee: identify a magic item without the party having to use it.

    Use it when you identify an item some other way, like a sage's fee or a
    *detect magic* that osrlib doesn't resolve. Using an item with
    [`UseItem`][osrlib.crawl.commands.UseItem] identifies it as well. This command is
    legal in every mode except `returning`, and the session logs and replays it
    like any other command.

    Identifying an item tells the party what it is. After it, player-visible events can show the
    item's name, not only its instance id. A cursed item also has its curse revealed, and the
    bearer can't take it off until *remove curse*. An item that's already identified, with any
    curse already revealed, emits no event, and the command still succeeds.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.unknown_item` - the member carries no magic item with
          that instance id.

    Events:
        [`ItemIdentifiedEvent`][osrlib.crawl.events.ItemIdentifiedEvent] the first time. For a
        cursed item, a [`CurseRevealedEvent`][osrlib.crawl.events.CurseRevealedEvent] follows.
        None for an item that's already identified and revealed.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["identify_item"] = "identify_item"
    character_id: str
    """The member carrying the item, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]. A dead member's items can be
    identified too."""
    item_id: str
    """The magic item to identify, by its per-instance id. The id is in
    [`MemberView.inventory`][osrlib.crawl.views.MemberView.inventory], which shows the player
    a masked name until the item is identified. The referee view has the true name. A mundane
    item has nothing to identify, and the session refuses it with `session.command.unknown_item`."""


class UseStairs(Command):
    """Take the stairs, trapdoor, chute, or other transition on the party's cell.

    The party must be exploring a dungeon (see
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon]) and standing on a cell
    with an authored transition, a [`TransitionSpec`][osrlib.crawl.dungeon.TransitionSpec].
    The move uses as much movement as a step onto an unexplored cell. A passage doesn't
    count, because the party walks through a passage with
    [`MoveParty`][osrlib.crawl.commands.MoveParty]. On a cell with both a passage and
    stairs, this command takes the stairs.

    Modes:
        `exploring`

    Rejections:
        - `session.command.wrong_mode` - the session is not exploring a dungeon.
        - `exploration.move.cannot_move` - the party can't climb, as it can't take a
          [`MoveParty`][osrlib.crawl.commands.MoveParty] step: no member is living, with
          the `reason` param `"no_living_member"`, it is overloaded, a living member who isn't petrified can't
          move, such as one who is paralysed or asleep, every living member is petrified, or every living member who
          isn't petrified is confused, with the `reason` param `"confused"`.
        - `exploration.stairs.none` - the party's cell has no transition other than a
          passage, or only a hidden one that the party hasn't found.
        - `exploration.transition.gate_refused` - the transition has an
          authored condition ([`GateSpec`][osrlib.crawl.gates.GateSpec]) the party
          doesn't meet. The rejection includes the gate's authored refusal text. Like every
          refusal, it costs no movement, no time, and no toll.

    Events:
        [`ItemConsumedEvent`][osrlib.crawl.events.ItemConsumedEvent] first when
        the gate takes an item as a toll, then
        [`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent] when the
        level or dungeon changes, with the gate's success text when its author
        wrote one. That arrival event records how the party crossed: `via` is the
        transition's `kind`, and `transition_ref` is the cell the transition stands
        on, which is the cell the party left. Leaving a level shuts the unwedged doors the
        party opened on it, with a [`DoorEvent`][osrlib.crawl.events.DoorEvent] for each.

        The session then runs the destination cell's entry checks, the same ones as for
        [`MoveParty`][osrlib.crawl.commands.MoveParty]: a
        [`HoardGeneratedEvent`][osrlib.crawl.events.HoardGeneratedEvent] for area
        treasure, a
        [`DetectionRolledEvent`][osrlib.crawl.events.DetectionRolledEvent] and a
        [`TrapEvent`][osrlib.crawl.events.TrapEvent] for a room trap with its
        resolution, and the opening of an encounter with monsters keyed to that area in the adventure
        ([`SurpriseRolledEvent`][osrlib.crawl.events.SurpriseRolledEvent]s,
        [`EncounterStartedEvent`][osrlib.crawl.events.EncounterStartedEvent],
        [`ReactionRolledEvent`][osrlib.core.events.ReactionRolledEvent],
        [`StanceChangedEvent`][osrlib.crawl.events.StanceChangedEvent], and
        [`BattleStartedEvent`][osrlib.crawl.events.BattleStartedEvent] when the monsters
        attack). When the movement completes a turn on the game clock, the events of that
        turn follow, as they do for a step.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.EXPLORING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["use_stairs"] = "use_stairs"


class EnterDungeon(Command):
    """Enter a dungeon at its entrance cell facing north and start exploring.

    On a map, send [`SetOut`][osrlib.crawl.commands.SetOut] in town, then
    [`Travel`][osrlib.crawl.commands.Travel] until the party reaches the entrance hex. Entering a visible
    site takes no time and continues the open trip.

    Without a map, send this command in town. The trip takes the number of turns in
    [`TownSpec.travel_turns`][osrlib.crawl.adventure.TownSpec.travel_turns] for that dungeon, or no time if
    the dungeon has no entry there. Leaving town opens
    an [`Expedition`][osrlib.crawl.states.Expedition]. It records who took part and the
    starting value of their treasure. With XP on return, the gain over that value helps
    determine the award when the trip ends.

    Modes:
        `town`, `traveling`

    Rejections:
        - `session.command.wrong_mode` - the party is not in town or on the road.
        - `travel.map.use_road` - the party is in town on a map. Send [`SetOut`][osrlib.crawl.commands.SetOut] first.
        - `party.fallen` - restore a member of the fallen party before setting out.
        - `exploration.move.cannot_move` - the party can't walk, as for a
          [`MoveParty`][osrlib.crawl.commands.MoveParty] step: no member is living, with the `reason` param
          `"no_living_member"`, it is overloaded, a living member who isn't petrified can't move, such
          as one who is paralysed or caught in a *web*, every living member is petrified, or every living member who
          isn't petrified is confused, with the `reason` param `"confused"`.
        - `town.expedition.open` - a town placement left a trip open. Send
          [`EndExpedition`][osrlib.crawl.commands.EndExpedition] first.
        - `town.retainers.unsettled` - a retainer in service, one who is neither dead, turned to stone, nor deserting,
          came back from the last adventure and the party hasn't settled with them. Send
          [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] first. The rejection names each such retainer, in
          marching order, as `retainers`.
        - `travel.site.none_here` - the party is on the road, and no dungeon it can see with that id is on its hex.
        - `session.command.unknown_location` - `dungeon_id` matches no dungeon, or
          the dungeon has no level with an entrance.

        The session checks in this order and reports the first that fails.
        [`PlayerView.town_enter_dungeon_rejections`][osrlib.crawl.views.PlayerView.town_enter_dungeon_rejections]
        shows the first failing check in town before the dungeon lookup.

    Events:
        Without a map, travel time can cause these events before entry:
        [`EffectExpiredEvent`][osrlib.core.events.EffectExpiredEvent] with a
        [`LightEvent`][osrlib.crawl.events.LightEvent] for a light burning out, a
        [`DawnDuskEvent`][osrlib.crawl.events.DawnDuskEvent] for each dawn and dusk, a
        [`TimeElapsedEvent`][osrlib.crawl.events.TimeElapsedEvent] for each mark of the adventure's
        [`TimeElapsedPattern`][osrlib.crawl.triggers.TimeElapsedPattern]s, and
        [`ProvisionsEvent`][osrlib.crawl.events.ProvisionsEvent] on a day boundary, each followed by a
        [`WagePaidEvent`][osrlib.crawl.events.WagePaidEvent] for each retainer's wage.
        The engine makes no wandering-monster checks during travel, and travel doesn't count toward the party's rest,
        so no [`WanderingCheckEvent`][osrlib.crawl.events.WanderingCheckEvent] or
        [`FatigueEvent`][osrlib.crawl.events.FatigueEvent] appears during travel.

        Then [`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent] for
        the dungeon, `via` `"entrance"`, and the entrance cell's entry checks: a
        [`HoardGeneratedEvent`][osrlib.crawl.events.HoardGeneratedEvent] for area
        treasure, a
        [`DetectionRolledEvent`][osrlib.crawl.events.DetectionRolledEvent] and a
        [`TrapEvent`][osrlib.crawl.events.TrapEvent] for a room trap with its
        resolution, and the opening of an encounter with monsters keyed to that area in the adventure
        ([`SurpriseRolledEvent`][osrlib.crawl.events.SurpriseRolledEvent]s,
        [`EncounterStartedEvent`][osrlib.crawl.events.EncounterStartedEvent],
        [`ReactionRolledEvent`][osrlib.core.events.ReactionRolledEvent],
        [`StanceChangedEvent`][osrlib.crawl.events.StanceChangedEvent], and
        [`BattleStartedEvent`][osrlib.crawl.events.BattleStartedEvent] when the monsters
        attack).
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TOWN, SessionMode.TRAVELING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["enter_dungeon"] = "enter_dungeon"
    dungeon_id: str
    """Which dungeon to set out for, by
    [`DungeonSpec.id`][osrlib.crawl.dungeon.DungeonSpec] from the adventure's `dungeons`.
    The party arrives at the entrance cell, on the first of that dungeon's levels that has
    an entrance. On a map, an unknown ID, a hidden site, and a site elsewhere all give `travel.site.none_here`.
    Without a map, an unknown ID gives `session.command.unknown_location`."""


class TravelToTown(Command):
    """Travel from a dungeon's entrance back to town in a game without a map.

    The party must be exploring and standing on the entrance cell it arrived on. The trip
    takes as many turns as the trip out, with no wandering-monster checks. The unwedged
    doors the party opened on the level swing shut behind it.

    The walk home settles the trip. With the default XP timing, living members who took part share the award.
    Under either timing, retainers in service who took part become unsettled. Pay them and check loyalty with
    [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] before the next
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon].

    If the party completed a concluding quest on the trip, settlement can win the adventure.
    If nobody stands on arrival, the trip stays open and victory waits.

    Modes:
        `exploring`

    Rejections:
        - `session.command.wrong_mode` - the session is not exploring a dungeon.
        - `travel.map.use_road` - the game is on a setting's map. Send
          [`LeaveDungeon`][osrlib.crawl.commands.LeaveDungeon].
        - `exploration.move.cannot_move` - the party can't walk, as for a
          [`MoveParty`][osrlib.crawl.commands.MoveParty] step: no member is living, with the `reason` param
          `"no_living_member"`, it is overloaded, a living member who isn't petrified can't move, such
          as one who is paralysed or caught in a *web*, every living member is petrified, or every living member who
          isn't petrified is confused, with the `reason` param `"confused"`.
          [`PlayerView.can_travel_to_town`][osrlib.crawl.views.PlayerView.can_travel_to_town] is False
          while it can't.
        - `exploration.travel.not_at_entrance` - the party is not on the entrance
          cell.

    Events:
        [`DoorEvent`][osrlib.crawl.events.DoorEvent]s for the doors swinging shut, the
        events of the travel time passing, as [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] lists them, then
        [`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent] for
        town. If the party settles the trip, the events of
        [`EndExpedition`][osrlib.crawl.commands.EndExpedition] follow.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.EXPLORING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["travel_to_town"] = "travel_to_town"


class SetOut(Command):
    """Leave town and start a trip on the same hex.

    In a game on a map this switches to `traveling` and opens an
    [`Expedition`][osrlib.crawl.states.Expedition] without advancing the clock. Send
    [`Travel`][osrlib.crawl.commands.Travel] to march or [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon]
    to enter a site on this hex. [`EnterTown`][osrlib.crawl.commands.EnterTown] settles the trip in any town.

    Modes:
        `town`

    Rejections:
        - `session.command.wrong_mode` - the party isn't in town mode.
        - `travel.map.none` - the game has no map. Send `EnterDungeon`.
        - `party.fallen` - restore a member of the fallen party before setting out.
        - `exploration.move.cannot_move` - the party can't walk, as for
          [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon].
        - `town.expedition.open` - a town placement left a trip open. Send
          [`EndExpedition`][osrlib.crawl.commands.EndExpedition] first.
        - `town.retainers.unsettled` - pay the retainers with
          [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] first.

        The session checks in this order and reports the first that fails.

    Events:
        A [`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent] with `location_kind` `"wilderness"`.

    Examples:
        ```python
        from osrlib.crawl.commands import SessionMode, SetOut

        print(SetOut.allowed_modes == {SessionMode.TOWN}, SetOut().command_order)
        # True party
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TOWN})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["set_out"] = "set_out"


class Travel(Command):
    """March toward a neighbouring hex of the setting's map.

    Start with [`SetOut`][osrlib.crawl.commands.SetOut] or [`LeaveDungeon`][osrlib.crawl.commands.LeaveDungeon].
    Each order covers at most one hex. The slowest member and the terrain of the hex the party leaves determine the
    time. Following a road replaces the terrain cost. If the party stops short, progress counts toward leaving in
    any direction. Check [`MarchEndedEvent`][osrlib.crawl.events.MarchEndedEvent] before sending the next order.

    Read [`TravelView.moves`][osrlib.crawl.views.TravelView.moves] for time estimates and refusals.
    The game checks for a wrong turn on the first risky hex crossing of each marching day. Following a road,
    trail, or river, heading closer to a visible landmark, leaving settled land or a city, or travelling with a
    [guide][osrlib.crawl.adventure.AdventurePlacement.guided_when] prevents a wrong turn on that step.
    The party can lose its way without knowing it. Once it regains its bearings, the day's wrong turn ends
    without another roll.

    The party forages once per marching day, including a forced march. This takes no time and can save rations
    at the next meal outside town.

    A day's march is 8 hours, or 12 with `forced`. The next one begins after a night's or a day's
    [`Rest`][osrlib.crawl.commands.Rest] and a dawn. The party owes a full day's rest when it marches past
    eight hours or sleeps after its sixth marching day. Until it rests for a day, members take −1 on attack and
    damage rolls. The party can finish today's forced march and march normally on later days, but it can't force
    another day's march.

    A wandering encounter stops the march on the current hex. If it happens on the last step,
    [`TravelView.crossed_percent`][osrlib.crawl.views.TravelView.crossed_percent] reads 100. Send `Travel` again
    from that hex in any available direction. A [waiting check][osrlib.crawl.states.DayCheck] comes first.
    Crossing the boundary takes zero rounds, even if the party has spent its march or owes rest.

    Finishing that crossing after camp and dawn doesn't start a new marching day. The party can still stray.
    The game uses the course of the day the party marched there and rolls if this is its first risky crossing
    for that day.

    Modes:
        `traveling`

    Rejections:
        - `session.command.wrong_mode` - the party isn't on the road.
        - `party.fallen` - restore a member of the fallen party first.
        - `exploration.move.cannot_move` - the party can't walk, as for
          [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon].
        - `town.retainers.unsettled` - pay the retainers with
          [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] first.
        - `travel.direction.off_map` - the map ends there.
        - `travel.direction.water` - the party can't cross water on foot.
        - `travel.day.rest_owed` - `forced` is set, and the party owes a full day's rest from an earlier day.
        - `travel.day.spent` - the party has marched all day.

        The game checks in this order and reports the first failure. At 100% progress it skips the last two
        checks because the party has no distance left to march.

    Events:
        The events of the time that passes, as [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] lists them, a
        referee [`EncounterCheckEvent`][osrlib.crawl.events.EncounterCheckEvent] when the game makes the day's check,
        any events that open an encounter, and a
        [`RestOwedEvent`][osrlib.crawl.events.RestOwedEvent] when the party comes to owe a day's rest. Then a
        [`MarchEndedEvent`][osrlib.crawl.events.MarchEndedEvent].

        On arrival the referee receives a [`CourseRolledEvent`][osrlib.crawl.events.CourseRolledEvent] only
        if this crossing required a roll, then a [`HexReachedEvent`][osrlib.crawl.events.HexReachedEvent] with
        the true address. A [`BearingsFoundEvent`][osrlib.crawl.events.BearingsFoundEvent] reports any correction
        before [`HexEnteredEvent`][osrlib.crawl.events.HexEnteredEvent] gives the players their estimated position.

    Examples:
        ```python
        from osrlib.crawl.commands import Travel
        from osrlib.crawl.region import HexDirection

        march = Travel(direction=HexDirection.NORTHEAST)
        print(march.direction.value, march.forced)
        # northeast False
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TRAVELING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["travel"] = "travel"
    direction: HexDirection
    """The intended direction from [`MoveView.direction`][osrlib.crawl.views.MoveView.direction].
    A lost party can cross another side of the hex."""
    forced: bool = False
    """Allow up to 12 hours of marching today. Set this on each order that needs time beyond hour eight."""


class EnterTown(Command):
    """Enter the town on the current hex and settle the trip.

    It takes no time. Any town settles the trip, as [`TravelToTown`][osrlib.crawl.commands.TravelToTown] does in a game
    without a map. The towns that count for victory depend on
    [`Ruleset.winning_town`][osrlib.core.ruleset.Ruleset.winning_town].

    Modes:
        `traveling`

    Rejections:
        - `session.command.wrong_mode` - the party isn't on the road.
        - `exploration.move.cannot_move` - the party can't walk, as for
          [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon].
        - `town.retainers.unsettled` - pay the retainers with
          [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] first.
        - `travel.town.none_here` - the hex has no town.

        The session checks in this order and reports the first that fails.

    Events:
        A [`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent] for the town, and then the events of
        [`EndExpedition`][osrlib.crawl.commands.EndExpedition].

    Examples:
        ```python
        from osrlib.crawl.commands import EnterTown, parse_command

        print(parse_command({"command_type": "enter_town"}) == EnterTown())
        # True
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TRAVELING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["enter_town"] = "enter_town"


class LeaveDungeon(Command):
    """Return to the wilderness from a dungeon entrance on a map.

    The party has to stand on an entrance cell. It comes out on the dungeon's hex, or on the hex it came from when the
    adventure's [`AdventurePlacement`][osrlib.crawl.adventure.AdventurePlacement] doesn't place the dungeon. It takes no
    time, the trip stays open, and the unwedged doors the party opened on the level swing shut behind it.

    Modes:
        `exploring`

    Rejections:
        - `session.command.wrong_mode` - the session is not exploring a dungeon.
        - `travel.map.none` - the game has no map. Send [`TravelToTown`][osrlib.crawl.commands.TravelToTown].
        - `exploration.move.cannot_move` - the party can't walk, as for
          [`TravelToTown`][osrlib.crawl.commands.TravelToTown].
        - `exploration.travel.not_at_entrance` - the party is not on the entrance cell.

        The session checks in this order and reports the first that fails.

    Events:
        Each door that swings shut produces a [`DoorEvent`][osrlib.crawl.events.DoorEvent].
        If the party had dungeon fatigue, a [`FatigueEvent`][osrlib.crawl.events.FatigueEvent] with code
        `exploration.fatigue.recovered` follows. The party then receives a
        [`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent] with `location_kind` set to
        `"wilderness"`. The referee gets a [`HexReachedEvent`][osrlib.crawl.events.HexReachedEvent].
        Emerging on another hex restores bearings. A [`BearingsFoundEvent`][osrlib.crawl.events.BearingsFoundEvent]
        reports any correction before [`HexEnteredEvent`][osrlib.crawl.events.HexEnteredEvent].

    Examples:
        ```python
        from osrlib.crawl.commands import LeaveDungeon, parse_command

        print(parse_command({"command_type": "leave_dungeon"}) == LeaveDungeon())
        # True
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.EXPLORING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["leave_dungeon"] = "leave_dungeon"


class EndExpedition(Command):
    """Finish an open trip in town without advancing the clock.

    Send this party order after [`PlaceParty`][osrlib.crawl.commands.PlaceParty] brings the party to town
    for a temporary stay and the players decide to end the trip. Settle before shopping. Spending coin
    reduces the treasure gain that determines XP and retainers' shares. Both
    [`EnterTown`][osrlib.crawl.commands.EnterTown]
    and [`TravelToTown`][osrlib.crawl.commands.TravelToTown] already settle the trip.

    Offer this command in `town` when [`PlayerView.expedition_open`][osrlib.crawl.views.PlayerView.expedition_open]
    is true and [`PlayerView.party_fallen`][osrlib.crawl.views.PlayerView.party_fallen] is false.
    Until the trip ends, [`SetOut`][osrlib.crawl.commands.SetOut] on a map,
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] without one, and
    [`LeaveAdventure`][osrlib.crawl.commands.LeaveAdventure] can return `town.expedition.open`.

    Only living party members who took part share the return award. Under either XP timing, each retainer
    in service who took part becomes unsettled. If play continues, use
    [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] to pay them and check loyalty.

    Modes:
        `town`

    Rejections:
        - `session.command.wrong_mode` - the party isn't in town mode.
        - `party.fallen` - restore a member of the fallen party first.
        - `town.expedition.none_open` - there's no trip to settle.

        The engine reports the first failed check in this order.

    Events:
        With on-return XP, a positive award produces an
        [`AdventureXpAwardEvent`][osrlib.crawl.events.AdventureXpAwardEvent] if anyone qualifies.
        If the share is positive, each survivor gets an [`XpAwardedEvent`][osrlib.crawl.events.XpAwardedEvent]
        followed by a [`CharacterLeveledUpEvent`][osrlib.crawl.events.CharacterLeveledUpEvent] for a new level.
        Each positive retainer share then produces a
        [`TreasureShareDueEvent`][osrlib.crawl.events.TreasureShareDueEvent]. If settlement wins the adventure,
        [`AdventureCompletedEvent`][osrlib.crawl.events.AdventureCompletedEvent] follows.

    Examples:
        ```python
        from osrlib.crawl.commands import EndExpedition, parse_command

        command = parse_command({"command_type": "end_expedition"})
        assert isinstance(command, EndExpedition)
        print(command.command_order)
        # party
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TOWN})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["end_expedition"] = "end_expedition"


class LeaveAdventure(Command):
    """End a visit in town or on the road, or give up on a rescue.

    Send this party order when the players want to move on. It takes no time and changes the mode to `left`.
    Use it even if the party won on a previous visit. If this game is already in `victory` or `left`, call
    [`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off] directly.
    Retainer debts go with the party. If a retainer in service is unsettled, send
    [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] before setting out or marching again.

    Leaving on the road preserves the open trip. Continue on the same map with both `party_state` and
    `setting_state` from the hand-off. To finish the trip first, enter a town.

    If [`PlayerView.party_fallen`][osrlib.crawl.views.PlayerView.party_fallen] is true or nobody stands,
    leaving forfeits the open trip's award and returns the game to `game_over`. The party can't start
    another adventure while still fallen. If a character stayed in town before the fall, you can try
    [`CarryOn`][osrlib.crawl.commands.CarryOn] before handing off.

    Modes:
        `town`, `traveling`

    Rejections:
        - `session.command.wrong_mode` - the party isn't in town or on the road.
        - `town.expedition.open` - the party is in town. Finish the trip with
          [`EndExpedition`][osrlib.crawl.commands.EndExpedition] first. A fallen party can give up even with an open
          trip.

        The engine reports the first failed check in this order.

    Events:
        - [`AdventureLeftEvent`][osrlib.crawl.events.AdventureLeftEvent].
        - A [`GameOverEvent`][osrlib.crawl.events.GameOverEvent] in its place when the party gives up on a rescue.

    Examples:
        ```python
        from osrlib.crawl.commands import LeaveAdventure, SessionMode

        print(LeaveAdventure().command_order, SessionMode.LEFT.terminal)
        # party True
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TOWN, SessionMode.TRAVELING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["leave_adventure"] = "leave_adventure"


class ResumeAdventure(Command):
    """Resume play after resolving the time the party spent in other adventures.

    Send this party order first when [`Campaign.open`][osrlib.crawl.campaign.Campaign.open] returns a game in
    `returning` or you pass `adventure_state` to [`GameSession.new`][osrlib.crawl.session.GameSession.new].
    Register listeners first, including the [`Interpreter`][osrlib.crawl.interpreter.Interpreter] for triggers and
    quests. The game refuses every other command until you resume, even if the party comes straight back.

    The party's clock already includes the time away. This command takes no game time.

    1. Resolve effects left on creatures and places. A hurt troll can regenerate and a charmed monster makes
       any saves it was due, skipping rolls that can't succeed. Unexpired effects continue in play.
    2. End each overdue *hold portal*.
    3. Report missed marks in chronological order. Include each one-time mark, the latest mark of each repeating
       count, and the latest dawn and dusk the party missed.
    4. Resume in `town` or `traveling` at the party's current location. A party returning to a town that counts
       under [`Ruleset.winning_town`][osrlib.core.ruleset.Ruleset.winning_town] on a map can win immediately
       if the concluding quest is complete and no trip is open. Check the mode after listeners act.

    Players see the return. Only the referee sees what happened during the absence, even when a known light or
    door hold expired. Filter the result with [`player_copy`][osrlib.crawl.events.player_copy] to include any
    player-visible consequences of triggers, such as a journal entry.

    The party can visit an adventure it won but can't win it again. Send
    [`LeaveAdventure`][osrlib.crawl.commands.LeaveAdventure] to end the visit.

    Modes:
        `returning`

    Rejections:
        - `session.command.wrong_mode` - the game didn't start with a return, or the party has resumed already.

    Events:
        - [`AdventureResumedEvent`][osrlib.crawl.events.AdventureResumedEvent] reports the rounds away.
        - Effects and saving throws produce events grouped by creature or place, including a
          [`LightEvent`][osrlib.crawl.events.LightEvent] for each light that expired. Each uninterrupted stretch of
          regeneration that restores hit points produces one
          [`HealingAppliedEvent`][osrlib.core.events.HealingAppliedEvent].
        - A [`DoorEvent`][osrlib.crawl.events.DoorEvent] at `exploration.door.hold_ended` for each hold that ended.
        - A [`TimeElapsedEvent`][osrlib.crawl.events.TimeElapsedEvent] or a
          [`DawnDuskEvent`][osrlib.crawl.events.DawnDuskEvent] for each reported mark, dawn, or dusk.
        - An [`AdventureCompletedEvent`][osrlib.crawl.events.AdventureCompletedEvent] if the return wins the adventure.

    Examples:
        ```python
        from osrlib.crawl.commands import AdvanceTime, ResumeAdventure, SessionMode

        print([mode.value for mode in ResumeAdventure.allowed_modes])
        # ['returning']
        print(SessionMode.RETURNING in AdvanceTime.allowed_modes)
        # False
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.RETURNING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["resume_adventure"] = "resume_adventure"


class PurchaseEquipment(Command):
    """Buy equipment in town for one member, one purchase lot for each `item_ids` entry (takes no game time).

    The party must be in town. The session adds up the price of every entry first, and the party pays it together, as it
    pays for a [`PurchaseHealing`][osrlib.crawl.commands.PurchaseHealing]: the buyer's purse first, and then the other
    members' in marching order, dead members included. Each purse pays down to its last copper piece if needed.
    A companion the referee controls never pays, even as the buyer, because the players don't see their purse.
    [`PlayerView.town_healing_funds_gp`][osrlib.crawl.views.PlayerView.town_healing_funds_gp] is the most the party can
    pay. If the total is more, nothing is bought.

    The shop stocks only the built-in
    equipment from [`load_equipment`][osrlib.data.load_equipment] (see the
    [equipment id index](https://mmacy.github.io/osrlib-python/reference/content-ids/equipment/)).
    An item the adventure bundles isn't for sale, even when the party has seen its id, and
    the session refuses it as not stocked rather than as unknown. A purchase of an item the
    member already carries in the pack adds to that stack, so buying torches twice, or naming
    `"torch"` twice in one command, leaves one stack.

    Modes:
        `town`

    Rejections:
        - `session.command.wrong_mode` - the party is not in town.
        - `town.service.not_offered` - the town lists its services, and none is of the kind `outfitter`.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.member_incapacitated` - the member can't act.
        - `session.command.member_confused` - the member is confused and can't be told to act.
        - `session.command.unknown_item` - an entry matches no equipment item.
        - `items.purchase.not_stocked` - an entry is an item the adventure
          bundles, which the shop doesn't sell.
        - `items.purchase.insufficient_funds` - the party's purses can't cover the total.

    Events:
        [`ItemAcquiredEvent`][osrlib.crawl.events.ItemAcquiredEvent] with `origin="purchase"`.
        Its [`item_ids`][osrlib.crawl.events.ItemAcquiredEvent.item_ids] lists each unit in purchase order.
        A single `"torch"` in the command produces six entries in the event. Read `payers` and
        `payments_cp` to see who helped pay.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.events import Visibility
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import PurchaseEquipment
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hero = create_character(
            name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=stream
        ).character
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hero]), adventure, seed=7)

        # One lot of torches (1 gp) and a tinder box (3 gp).
        result = session.execute(PurchaseEquipment(character_id=hero.id, item_ids=("torch", "tinder_box")))
        print(result.accepted)
        # True

        inventory = session.view(Visibility.PLAYER).party[0].inventory
        print([(item["template"]["id"], item["quantity"]) for item in inventory["items"]])
        # [('torch', 6), ('tinder_box', 1)]
        print(inventory["purse"]["gp"])
        # 96
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TOWN})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)
    town_service: ClassVar[TownServiceKind | None] = TownServiceKind.OUTFITTER

    command_type: Literal["purchase_equipment"] = "purchase_equipment"
    character_id: str
    """The buyer, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. This member's purse
    pays for every entry, and the goods go into this member's pack."""
    item_ids: tuple[str, ...] = Field(min_length=1)
    """What to buy, one purchase lot per entry, so repeat an id to buy more lots. A purchase lot
    is what one purchase at the item's listed price delivers: a lot of torches costs 1 gp and
    arrives as six torches, while a weapon or a suit of armour is a single item. The ids come
    from [`load_equipment`][osrlib.data.load_equipment] (see the
    [equipment id index](https://mmacy.github.io/osrlib-python/reference/content-ids/equipment/)).
    The session refuses an id the adventure bundles with `items.purchase.not_stocked`, because
    it isn't for sale.
    An empty tuple fails validation when the command is constructed."""


class SellTreasure(Command):
    """Sell gems and jewellery in town at their full value (takes no game time).

    The party must be in town. Each entry is a valuable's instance id, and the
    gold goes into the purse of the member who carries it. A valuable sells for its full
    `value_gp`, so its sale price equals its XP value (1 gp for 1 XP). The OSE SRD prices
    treasure but gives no rate at which a town buys it, so osrlib uses full value. The SRD
    gives magic items no fixed sale value, so the session refuses to sell them.

    The command orders each member who carries one of the valuables, because it takes their goods, so
    [`GameSession.ordered_members`][osrlib.crawl.session.GameSession.ordered_members] returns those members in
    marching order. A player can't sell what a companion the referee controls carries, on a server that checks
    [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission].

    The players don't know what such a companion carries, and a player can guess an id. An id that nobody carries
    orders nobody, so `command_permission` allows the command and the session then refuses it. If your server reports
    the two refusals differently, it tells the player that the companion has the valuable. Answer both the same way.

    The party can't buy back a sold valuable. The engine protects valuables needed here or in an unfinished
    adventure listed in [`PartyState.needed`][osrlib.crawl.states.PartyState.needed]. To allow a sale here, write
    a trigger or clause with a [`TreasureSoldPattern`][osrlib.crawl.triggers.TreasureSoldPattern] for the valuable.
    The party can sell it while that trigger or clause would act on the sale. Read
    [`PlayerView.town_sell_rejections`][osrlib.crawl.views.PlayerView.town_sell_rejections] to leave such a piece out of
    a "sell everything" button, since one refused entry refuses the whole command. That map answers for each piece
    alone, and the session judges a command on all its pieces together.

    Modes:
        `town`

    Rejections:
        - `session.command.wrong_mode` - the party is not in town.
        - `town.service.not_offered` - the town lists its services, and none is of the kind `treasure_buyer`.
        - `town.sell.no_fixed_value` - an entry is a magic item, which has no fixed
          price.
        - `exploration.item.not_carried` - no member carries a valuable with that
          instance id, or `item_ids` lists the same instance id twice.
        - `town.sell.still_needed` - an entry is a valuable an adventure still needs, and no trigger or quest
          clause that would act on the sale now names it. The `item` param has the entry's instance id.

        A refused command sells nothing.

    Events:
        One [`TreasureSoldEvent`][osrlib.crawl.events.TreasureSoldEvent] for each member
        whose valuables sold, with the value in gold pieces added to their purse.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TOWN})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.VARIES
    command_order_fields: ClassVar[tuple[str, ...]] = ("item_ids[]",)
    town_service: ClassVar[TownServiceKind | None] = TownServiceKind.TREASURE_BUYER

    command_type: Literal["sell_treasure"] = "sell_treasure"
    item_ids: tuple[str, ...] = Field(min_length=1)
    """The gems and jewellery to sell, by the per-instance ids they have in
    [`MemberView.inventory`][osrlib.crawl.views.MemberView.inventory]. The value of each one goes
    to the member who carries it, so one command can pay several purses. Name each valuable
    once. Magic items have no fixed price, and the session refuses them with
    `town.sell.no_fixed_value`."""


CoinExchangeTarget = Literal["pp", "gp", "ep", "sp", "cp", "fewest"]
"""What an [`ExchangeCoins`][osrlib.crawl.commands.ExchangeCoins] gives back: one denomination, or `"fewest"`.

A denomination is the name of a [`Coins`][osrlib.core.items.Coins] field. `"fewest"` asks for the fewest coins
that make up the value given, largest denomination first."""


class ExchangeCoins(Command):
    """Change some of one member's coins into other denominations in town, at the SRD's rates (takes no game time).

    Use it to lighten a purse, or to make change. Every coin weighs 1 whatever its metal, so 50 sp changed into
    1 pp weighs 49 coins less. The rates come from the OSE SRD's "Coin Conversion Rates" table, whose "Value in
    cp" row is 500, 100, 50, 10, and 1 for pp, gp, ep, sp, and cp. The exchange charges no fee. Value is never
    created or lost: the session refuses an exchange into one denomination whose value doesn't come to a whole
    number of those coins. Exchange `into="fewest"` to change any coins into the fewest coins of the same value,
    which always comes out exactly and makes the purse as light as its value allows. An exchange that gives back
    the coins it was given is accepted and changes nothing, and the session still emits its event, with `given`
    equal to `received`.

    The party must be in town. The command makes no draws.

    Modes:
        `town`

    Rejections:
        - `session.command.wrong_mode` - the party is not in town.
        - `town.service.not_offered` - the town lists its services, and none is of the kind `money_changer`.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.member_incapacitated` - the member can't act.
        - `session.command.member_confused` - the member is confused and can't be told to act.
        - `items.coins.insufficient` - the purse has fewer coins of some denomination than `coins` asks for. The
          `coin` param is the first such denomination, from `pp` to `cp`.
        - `town.exchange.inexact` - the value of `coins` isn't a whole number of `into` coins. The `remainder_cp`
          param is the value, in copper pieces, that would be left over. When `coins` has one denomination, the
          `coin` param is that denomination and `exact_amount` is the largest amount of it, up to the amount given, that
          exchanges exactly. It can be 0.

    Events:
        [`CoinsExchangedEvent`][osrlib.crawl.events.CoinsExchangedEvent] with the coins given and the coins
        received.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.items import Coins
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import ExchangeCoins, GrantCoins
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hero = create_character(
            name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=stream
        ).character
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hero]), adventure, seed=7)
        session.execute(GrantCoins(character_id=hero.id, coins=Coins(gp=1903, sp=887)))

        refused = session.execute(ExchangeCoins(character_id=hero.id, coins=Coins(gp=1903), into="pp"))
        print(refused.rejections[0].code, refused.rejections[0].params["exact_amount"])
        # town.exchange.inexact 1900

        result = session.execute(ExchangeCoins(character_id=hero.id, coins=Coins(gp=1903, sp=887), into="fewest"))
        print(result.events[0].received)
        # pp=398 gp=1 ep=1 sp=2 cp=0
        print(result.events[0].given.total_coins - result.events[0].received.total_coins)
        # 2388
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TOWN})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)
    town_service: ClassVar[TownServiceKind | None] = TownServiceKind.MONEY_CHANGER

    command_type: Literal["exchange_coins"] = "exchange_coins"
    character_id: str
    """The member whose coins change, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. The coins given
    come out of this member's purse, and the coins received go into it."""
    coins: Coins
    """The coins to hand over, by denomination, in any mix. The purse must have at least this many coins of each
    denomination. To change a whole purse, copy the member's `purse` from
    [`MemberView.inventory`][osrlib.crawl.views.MemberView.inventory]. A pile with no coins fails validation when
    the command is constructed."""
    into: CoinExchangeTarget
    """What to receive for them: a denomination, such as `"pp"`, or `"fewest"` for the fewest coins of the same
    value. Any other value fails validation when the command is constructed."""

    @model_validator(mode="after")
    def _some_coins(self) -> ExchangeCoins:
        if self.coins.total_coins == 0:
            raise ValueError("an exchange needs at least one coin")
        return self


HealingService = Literal[
    "cure_light_wounds",
    "cure_serious_wounds",
    "cure_disease",
    "neutralize_poison",
    "remove_curse",
    "raise_dead",
]
"""The names of the temple's services, which is what
[`PurchaseHealing.service`][osrlib.crawl.commands.PurchaseHealing] accepts.

The set is closed: constructing a `PurchaseHealing` with any other name fails validation.
[`HEALING_SERVICES`][osrlib.crawl.exploration.HEALING_SERVICES] and
[`TownSpec.healing_prices`][osrlib.crawl.adventure.TownSpec.healing_prices] use this same type
for the keys of their price lists, so the services you offer from either list are always the
names the command accepts. Annotate a service parameter in your code with this type, and your type
checker catches a wrong name."""


class PurchaseHealing(Command):
    """Buy a temple healing service in town (takes no game time).

    The party must be in town. Name the patient in `character_id` and the service in `service`.
    Each service works as the matching spell, cast on the member by a temple cleric. The cleric is
    of the lowest level that can cast the service unless you choose a level in `caster_level`.
    The cleric casts the spell's first usage unless you choose another in `spell_mode`, such as
    *cure light wounds*'s `cure_paralysis`.

    The town's [`TownSpec.healing_prices`][osrlib.crawl.adventure.TownSpec.healing_prices] sets
    what each service costs, and a service the town doesn't list costs the standard price from
    [`HEALING_SERVICES`][osrlib.crawl.exploration.HEALING_SERVICES]. The OSE SRD describes the base
    town in prose and lists no temple prices, so osrlib sets the standard prices, by `service`
    value: `cure_light_wounds` 25 gp, `cure_serious_wounds` 100 gp, `cure_disease` 150 gp,
    `neutralize_poison` 150 gp, `remove_curse` 200 gp, and `raise_dead` 1,500 gp. The price is the
    same at every cleric level. To show what the party's town charges, read
    [`PlayerView.town_healing_prices`][osrlib.crawl.views.PlayerView.town_healing_prices].

    The whole party pays the fee, not only the patient. The temple takes it from the patient's
    purse first, then from the other members' purses in marching order, dead members included,
    until the fee is paid. A service the town sets at 0 gp takes nothing from any purse.

    The temple counts every copper piece. Two members with 12 gp and 5 sp each can pay for
    a 25 gp service together. To see who would pay how much, call
    [`GameSession.preview_payment`][osrlib.crawl.session.GameSession.preview_payment].

    Because the party pays, a dead member can be raised even when that member's purse is
    empty, and the party doesn't have to move coins between purses first. A companion the referee controls is
    the exception: the players don't see that companion's purse, so the temple takes nothing from it, even for
    the companion's own treatment.

    To learn before you send the command which services the temple can perform for each
    member, read
    [`PlayerView.town_healing_rejections`][osrlib.crawl.views.PlayerView.town_healing_rejections],
    which contains the rejections that follow the funds check, and
    [`PlayerView.town_healing_caster_levels`][osrlib.crawl.views.PlayerView.town_healing_caster_levels],
    which gives the `caster_level` to send. Both answer for each service's first usage. For a
    service the temple sells in more than one usage, read
    [`PlayerView.town_healing_mode_rejections`][osrlib.crawl.views.PlayerView.town_healing_mode_rejections]
    for the answer for each usage. To learn whether the party can pay, compare the
    price with
    [`PlayerView.town_healing_funds_gp`][osrlib.crawl.views.PlayerView.town_healing_funds_gp].

    Modes:
        `town`

    Rejections:
        - `session.command.wrong_mode` - the party is not in town.
        - `town.service.not_offered` - the town lists its services, and none is of the kind `temple`.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `magic.cast.unknown_mode` - `spell_mode` matches no usage of the service's spell.
        - `town.healing.mode_not_offered` - `spell_mode` names a usage the temple doesn't sell:
          a manual usage, which the session can't resolve, or one that works only on undead.
        - `town.healing.caster_level_out_of_range` - `caster_level` is below the lowest level
          that can cast the service, or above the highest level a cleric can reach. The
          rejection's `minimum` and `maximum` params give the lowest and highest levels the
          temple accepts for the service.
        - `items.purchase.insufficient_funds` - the party's coins are worth less than the town's price for the service.
        - `town.healing.no_effect` - the usage would do nothing for the member. The
          rejection's `reason` param says why. For the healing usage of `cure_light_wounds` and
          `cure_serious_wounds` it's `dead`, `weakened`, `diseased`, or `full_hit_points`,
          checked in that order, because neither condition lets a member heal by magic. For
          `cure_light_wounds`'s `cure_paralysis` usage it's `dead` or `not_paralysed`, checked
          in that order. For
          `cure_disease` it's `not_diseased`. For `neutralize_poison` it's `not_poisoned`, for
          a member who isn't poisoned and didn't die of poison in the last 10 rounds. For
          `remove_curse` it's `not_cursed`, for a member who carries no item whose curse has
          been revealed and has no item curse's effect and no
          [`LastingModifier`][osrlib.crawl.dungeon.LastingModifier] marked as a curse. For `raise_dead` it's `not_dead`
          for a living member, `no_death_record` for a dead member whose death the session didn't record,
          `caster_level_too_low` for a member a higher-level cleric could raise, and `dead_too_long` for a member no
          temple cleric can raise, checked in that order. The session checks the party's funds first, so a party that
          can't pay gets `items.purchase.insufficient_funds` instead.

    Events:
        A [`HealingPurchasedEvent`][osrlib.crawl.events.HealingPurchasedEvent] listing
        which purses paid and how much each one paid, then the events of the service's
        spell, like healing, the end of a poison or a disease, or the result of a *raise dead*.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TOWN})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY
    town_service: ClassVar[TownServiceKind | None] = TownServiceKind.TEMPLE

    command_type: Literal["purchase_healing"] = "purchase_healing"
    character_id: str
    """Who is treated, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. This member's
    purse pays first, and the rest of the party pays whatever is left. The member can be dead.
    `raise_dead` is the service for a dead member, and the session refuses it for a living
    one."""
    service: HealingService
    """Which service to buy. Each works as the matching spell, cast by the temple cleric.
    `remove_curse` also frees the member from cursed items whose curse has been revealed, so they
    can take them off, and lifts each [`LastingModifier`][osrlib.crawl.dungeon.LastingModifier] whose
    author marked it as a curse."""
    caster_level: int | None = None
    """The level of the temple cleric who casts the service, or `None` for the lowest level that
    can cast it, like level 2 for `cure_light_wounds` and level 7 for `raise_dead`.

    The level decides how long dead a member `raise_dead` can bring back: 4 days for each level
    above 7th. A level 7 cleric raises only a member who died less than a day ago, and a level 9
    cleric raises a member dead up to 8 days. The session refuses a level below the lowest that can
    cast the service, or above 14, the highest level a cleric can reach. The price is the same at
    every level. For each member and service,
    [`PlayerView.town_healing_caster_levels`][osrlib.crawl.views.PlayerView.town_healing_caster_levels]
    gives the lowest level that works."""
    spell_mode: str | None = None
    """Which usage of the service's spell the temple cleric casts, by that usage's
    [`SpellMode.key`][osrlib.core.spells.SpellMode], or `None` for the spell's first usage.

    The temple sells *cure light wounds* in two usages: `heal`, the first, which restores 1d6+1
    hit points, and `cure_paralysis`, which ends the member's paralysis. Every other service has
    one usage the temple sells, which is the spell's first. The temple doesn't sell a manual usage,
    such as *cure disease*'s `kill_green_slime` or *neutralize poison*'s `items`, because the session
    resolves nothing for one, or *raise dead*'s `destroy_undead`, which works only on undead. It
    refuses those with `town.healing.mode_not_offered`, and a key the spell doesn't have with
    `magic.cast.unknown_mode`. The price is the same for every usage of a service. For each member
    and each service the temple sells in more than one usage,
    [`PlayerView.town_healing_mode_rejections`][osrlib.crawl.views.PlayerView.town_healing_mode_rejections]
    gives the answer for each usage, and
    [`PlayerView.town_healing_mode_names`][osrlib.crawl.views.PlayerView.town_healing_mode_names]
    gives each usage's display name."""


class SeekRetainers(Command):
    """Spend a day in town looking for people to hire as retainers.

    The party must be in town. The OSE SRD's Retainers page says "Potential retainers may be located by frequenting
    drinking establishments or by paying to post notices of help wanted", and this command is that search. It
    takes a day, costs the town's search fee, and fills the list of applicants that
    [`PlayerView.town_applicants`][osrlib.crawl.views.PlayerView.town_applicants] shows. A character then makes an
    applicant an offer with [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer].

    A search finds two sorts of applicant:

    - The named candidates of the town's
      [`TownSpec.retainers`][osrlib.crawl.adventure.TownSpec.retainers], whom the adventure describes. Each one
      answers the party's first search and stays through later searches until the party hires them or they leave
      with ill will.
    - Applicants the session rolls. It rolls the town's
      [`applicants_dice`][osrlib.crawl.adventure.TownRetainers.applicants_dice] for how many, which is 1d4-1
      unless the adventure says otherwise, so a search can find nobody. Each one's class and level come from the
      SRD's NPC Adventurer Class and Level table, by its d8 for the class and the Basic column's 1d3 for the level.
      The level is at most the highest level among the party's living player characters, so that somebody can hire
      each one. It's at least 1, because a search never rolls a normal human, so a party of normal humans can hire
      only a normal human the adventure names. The applicant is then a whole character, with the ability scores,
      hit points, spells, and gear that [`generate_npc_adventurer`][osrlib.core.npc.generate_npc_adventurer] gives
      an NPC adventurer. They ask
      1 gp a day for each level and a half share of treasure. The rolled applicants the party didn't hire leave
      at the next search, and new ones take their place.

    The day is 144 turns, the length of a [`Rest`][osrlib.crawl.commands.Rest] of a day. When the clock is
    partway through a turn, the turn in progress is the first of the 144, as it is for a rest, so the search ends
    at the end of a turn and takes less than 8,640 rounds. Food, water, and every effect with a duration run as
    they do for any day in town. A day of searching isn't a day of rest: nobody heals, and the party hasn't slept,
    so a caster prepares no spells from it. A `Rest` does those.

    The town's [`search_fee_gp`][osrlib.crawl.adventure.TownRetainers.search_fee_gp] is nothing unless the
    adventure sets one. The party pays it as it pays a temple fee: from the members' purses in marching order,
    the dead included, down to the last copper piece, but never from a companion the referee controls.
    The session refuses the search when the purses can't pay, and
    [`PlayerView.town_seek_retainers_rejections`][osrlib.crawl.views.PlayerView.town_seek_retainers_rejections] has
    that answer before you send the command. A refused search takes no time and no money.

    Every die comes from the `hiring` stream. The number of applicants, who they are, and what a search costs are
    osrlib's rulings, which [the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/)
    records, because the SRD gives no numbers.

    Modes:
        `town`

    Rejections:
        - `session.command.wrong_mode` - the party is not in town.
        - `town.service.not_offered` - the town lists its services, and none is of the kind `hiring_hall`.
        - `items.purchase.insufficient_funds` - the party's coins are worth less than the
          town's search fee. The rejection has the fee as `cost_gp`.

    Events:
        The events of the day that passes, such as a [`DawnDuskEvent`][osrlib.crawl.events.DawnDuskEvent] for
        dusk and for dawn, a [`ProvisionsEvent`][osrlib.crawl.events.ProvisionsEvent] for each member's food and
        water, a [`WagePaidEvent`][osrlib.crawl.events.WagePaidEvent] for each retainer's wage, and the end of
        each effect that runs out, then an
        [`ApplicantsFoundEvent`][osrlib.crawl.events.ApplicantsFoundEvent] that lists everyone for hire now, says
        which of them are new, and says which purses paid the fee.

    Examples:
        ```python
        from osrlib.core.abilities import AbilityScore
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import Character
        from osrlib.core.events import Visibility
        from osrlib.core.items import CoinPurse, Inventory
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import SeekRetainers
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        hild = Character(
            name="Hild",
            class_id="fighter",
            race="human",
            level=2,
            xp=2000,
            scores={ability: 12 for ability in AbilityScore},
            alignment=Alignment.LAWFUL,
            max_hp=12,
            current_hp=12,
            inventory=Inventory(purse=CoinPurse(gp=50)),
        )
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hild]), adventure, seed=17)

        result = session.execute(SeekRetainers())
        print(result.events[-1].code, session.clock.rounds)
        # town.hiring.applicants_found 8640
        applicants = session.view(Visibility.PLAYER).town_applicants
        print([(found.id, found.name, found.class_id, found.level, found.wage_cp_per_day) for found in applicants])
        # [('applicant-0001', 'Nils', 'fighter', 2, 200), ('applicant-0002', 'Gisela', 'cleric', 2, 200)]
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TOWN})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY
    town_service: ClassVar[TownServiceKind | None] = TownServiceKind.HIRING_HALL

    command_type: Literal["seek_retainers"] = "seek_retainers"


class OfferRetainer(Command):
    """Have a character offer an applicant a place as their retainer, and roll the applicant's answer.

    The party must be in town. Name the character who makes the offer in `character_id`, the applicant in
    `applicant_id`, and the terms: a daily fee and a share of treasure. The applicants and what each one asks are
    in [`PlayerView.town_applicants`][osrlib.crawl.views.PlayerView.town_applicants], which a
    [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers] fills. The offer takes no game time.

    The session rolls the answer on the SRD's Retainer Hiring Reactions table, with
    [`roll_hiring_reaction`][osrlib.core.retainers.roll_hiring_reaction] on the `hiring` stream. It adds four
    modifiers to the 2d6:

    - The character's Charisma modifier to NPC reactions,
      [`MemberView.npc_reaction_modifier`][osrlib.crawl.views.MemberView.npc_reaction_modifier].
    - The offer. The SRD gives "+1 or +2 for generous offers, -1 or -2 for poor offers" and leaves the judging to
      the referee, so osrlib scores each of the two terms and adds the scores. The fee scores -1 below what the
      applicant asks, 0 from there up, and +1 at twice what they ask or more. For an applicant who asks no fee,
      the fee scores +1 at 100 or more, which is 1 gp a day, the SRD's example of a standard rate. The share of
      treasure scores -1 below what the applicant asks, 0 from there up, and +1 at a full share, 100. A term has
      to be above what the applicant asks to score +1, so a full share offered to an applicant who asked a full
      share scores 0.
    - The character's reputation as an employer,
      [`MemberView.reputation`][osrlib.crawl.views.MemberView.reputation]: 0, or the -1 or -2 of a bad one.
    - -1 when an applicant in this town has answered an offer with ill will,
      [`PlayerView.town_hiring_ill_will`][osrlib.crawl.views.PlayerView.town_hiring_ill_will].

    The answer is one of three:

    - **Accepted.** The applicant joins the party at the back of the marching order, with a new member id and the
      gear they came with, as the character's retainer. Their
      [`RetainerRecord`][osrlib.crawl.party.RetainerRecord] has the terms of the offer, the ruleset's
      [`retainer_xp_pct`][osrlib.core.ruleset.Ruleset.retainer_xp_pct] as their share of experience, and the
      loyalty score for the character's Charisma from
      [`starting_loyalty`][osrlib.core.retainers.starting_loyalty], one higher when the roll came to 12 or more.
      The character's player gives the retainer's orders.
    - **Refused.** The applicant stays among the applicants and accepts no further offer from this character.
      Another character can still make them one.
    - **Ill will.** The applicant leaves for good, and every later hiring roll in the town is at -1. A second
      applicant's ill will adds nothing more.

    The players learn the answer and never the roll: the roll, its modifiers, and the retainer's loyalty score go
    to the referee alone.

    Only a player character hires, and only up to the number of living retainers their Charisma allows, which is
    [`MemberView.retainer_limit`][osrlib.crawl.views.MemberView.retainer_limit]. The SRD says retainers "must be
    of equal or lower level to the hiring PC", so the session refuses an applicant of a higher level than the
    character. Any fee and any share that the command's fields allow is an offer the applicant answers, however
    poor. To learn before you send the command whether an offer would be refused, read
    [`PlayerView.town_offer_rejections`][osrlib.crawl.views.PlayerView.town_offer_rejections]. A refused command
    rolls nothing and changes nothing.

    Modes:
        `town`

    Rejections:
        - `session.command.wrong_mode` - the party is not in town.
        - `town.service.not_offered` - the town lists its services, and none is of the kind `hiring_hall`.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.member_incapacitated` - the character is dead, paralysed, petrified, or asleep.
        - `session.command.member_confused` - the character is confused, and can't be told to do anything.
        - `town.hiring.employer_not_player_character` - the character is a retainer or a companion. The rejection
          has the member's `kind`.
        - `town.hiring.unknown_applicant` - `applicant_id` matches nobody for hire, such as an applicant who was
          hired or who left at the last search.
        - `town.hiring.offer_already_refused` - the applicant has refused an offer from this character.
        - `town.hiring.retainer_limit_reached` - the character has as many living retainers as their Charisma
          allows. The rejection has that number as `limit`.
        - `town.hiring.applicant_level_too_high` - the applicant's level is above the character's. The rejection
          has the two levels as `applicant_level` and `level`.
        - `party.full` - the party has [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members, 100, the
          dead included. The rejection has the number as `members` and the most as `limit`.

        The session checks in this order and reports the first that fails.

    Events:
        A referee-visible [`HiringReactionRolledEvent`][osrlib.core.events.HiringReactionRolledEvent] with the
        roll, then an [`OfferAnsweredEvent`][osrlib.crawl.events.OfferAnsweredEvent] with the answer. After an
        acceptance, a [`MemberAddedEvent`][osrlib.crawl.events.MemberAddedEvent] whose kind is `retainer` and
        whose controller is the character, a [`RetainerHiredEvent`][osrlib.crawl.events.RetainerHiredEvent] with
        the terms, and a referee-visible [`LoyaltyChangedEvent`][osrlib.crawl.events.LoyaltyChangedEvent] with the
        loyalty score. After the town's first answer of ill will, an
        [`IllWillChangedEvent`][osrlib.crawl.events.IllWillChangedEvent].

    Examples:
        ```python
        from osrlib.core.abilities import AbilityScore
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import Character
        from osrlib.core.events import Visibility
        from osrlib.core.items import CoinPurse, Inventory
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import OfferRetainer, SeekRetainers
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        hild = Character(
            name="Hild",
            class_id="fighter",
            race="human",
            level=2,
            xp=2000,
            scores={ability: 12 for ability in AbilityScore},
            alignment=Alignment.LAWFUL,
            max_hp=12,
            current_hp=12,
            inventory=Inventory(purse=CoinPurse(gp=50)),
        )
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hild]), adventure, seed=17)

        session.execute(SeekRetainers())
        applicant = session.view(Visibility.PLAYER).town_applicants[0]
        print(applicant.name, applicant.level, applicant.wage_cp_per_day, applicant.treasure_share_pct)
        # Nils 2 200 50

        # Hild offers twice the fee the applicant asks, and the half share of treasure they ask.
        offer = OfferRetainer(
            character_id="character-0001",
            applicant_id=applicant.id,
            wage_cp_per_day=2 * applicant.wage_cp_per_day,
            treasure_share_pct=applicant.treasure_share_pct,
        )
        result = session.execute(offer)
        print([event.code for event in result.events if event.visibility is Visibility.PLAYER])
        # ['town.hiring.offer_accepted', 'session.member.added', 'town.hiring.hired']
        print([(member.name, session.party.kind_of(member.id).value) for member in session.party.members])
        # [('Hild', 'player_character'), ('Nils', 'retainer')]
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TOWN})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)
    town_service: ClassVar[TownServiceKind | None] = TownServiceKind.HIRING_HALL

    command_type: Literal["offer_retainer"] = "offer_retainer"
    character_id: str
    """The player character who makes the offer and becomes the employer, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""
    applicant_id: str
    """The applicant the offer is made to, by
    [`ApplicantView.id`][osrlib.crawl.views.ApplicantView.id], such as `"applicant-0001"`."""
    wage_cp_per_day: int = Field(ge=0, le=100_000_000)
    """The daily fee offered, in copper pieces, from 0 to 100,000,000. 100 is 1 gp a day. Compare it with the
    applicant's [`wage_cp_per_day`][osrlib.crawl.views.ApplicantView.wage_cp_per_day]: an offer below it takes 1
    from the hiring roll, and an offer of at least twice as much adds 1. When the applicant asks 0, an offer of 100
    or more adds 1."""
    treasure_share_pct: int = Field(ge=0, le=100)
    """The share of treasure offered, as a percentage of a player character's share, from 0 to 100. 50 is a half
    share. Compare it with the applicant's
    [`treasure_share_pct`][osrlib.crawl.views.ApplicantView.treasure_share_pct]: an offer below it takes 1 from
    the hiring roll, and an offer of 100 to an applicant who asked less adds 1."""


_BONUS_LIMIT_CP = 100_000_000
"""The largest `RetainerBonus.bonus_cp`. The field states it as a literal, because the reference pages render a field's
value and must not show a private name."""


class RetainerBonus(_Model):
    """A bonus the party pays one retainer in a [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers].

    Construct one for each retainer you reward and pass them in
    [`SettleRetainers.bonuses`][osrlib.crawl.commands.SettleRetainers.bonuses]. A bonus is coin on top of what the
    retainer is owed, and it leaves the party. A bonus of at least
    [`RetainerView.loyalty_bonus_cp`][osrlib.crawl.views.RetainerView.loyalty_bonus_cp] raises the retainer's
    loyalty by 1 before their check, to at most 12, if the settlement also pays everything they're owed. A smaller
    bonus is paid and changes nothing.

    Examples:
        ```python
        from osrlib.crawl.commands import RetainerBonus

        reward = RetainerBonus(member_id="character-0005", bonus_cp=25_000)
        print(reward.member_id, reward.bonus_cp)
        # character-0005 25000
        ```
    """

    model_config = ConfigDict(frozen=True)

    member_id: str
    """The retainer who gets the bonus, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""
    bonus_cp: int = Field(ge=1, le=100_000_000)
    """The bonus, in copper pieces, from 1 to 100,000,000. 100 is 1 gp."""


class SettleRetainers(Command):
    """Pay retainers and check their loyalty in town or on the road.

    When a trip ends, each retainer in service who took part becomes unsettled, even if they earned no
    treasure. Dead, petrified, and deserting retainers are out of service. The engine refuses
    [`SetOut`][osrlib.crawl.commands.SetOut], [`Travel`][osrlib.crawl.commands.Travel],
    [`EnterTown`][osrlib.crawl.commands.EnterTown], and
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] while a retainer in service is unsettled.
    Settle before moving on, even if the party has changed adventures.
    Settlement takes no game time. If you need coin, sell gems and jewellery in town first with
    [`SellTreasure`][osrlib.crawl.commands.SellTreasure].

    The command does three things, in this order:

    1. It pays each retainer in service what they're owed,
       [`RetainerView.owed_cp`][osrlib.crawl.views.RetainerView.owed_cp], in marching order: unpaid wages and the
       share of treasure. Each payment comes from the employer's purse first, then from the other members' purses
       in marching order, the dead and the retainers included, down to the last copper piece. A companion the
       referee controls pays nothing. When the party's coin runs out, the rest stays owed, and the command is still
       accepted.
    2. It pays each bonus in `bonuses`, in the same way. A bonus needs coin enough for every payment, so a bonus the
       party can't pay with what's left once it has paid what it owes is refused.
    3. It rolls the loyalty check after the adventure for each retainer who is unsettled, in marching order, with
       [`check_loyalty`][osrlib.core.retainers.check_loyalty] on the `loyalty` stream. The OSE SRD's Retainers page
       has a retainer check loyalty "After an adventure", and says "If the roll fails, the retainer will not work
       for the PC again". Before the roll, a retainer who is still owed pay loses 1 loyalty, and one paid a bonus of
       at least [`RetainerView.loyalty_bonus_cp`][osrlib.crawl.views.RetainerView.loyalty_bonus_cp], the larger of
       their share of the adventure and one day's wage, gains 1, to at most 12.
       [`Ruleset.retainer_adventure_checks`][osrlib.core.ruleset.Ruleset.retainer_adventure_checks] set to `False`
       turns the roll off, and the loyalty changes still apply.

    A retainer who fails the check quits. They leave the party with their mundane gear, and the coins,
    gems, jewellery, and magic items they carry pass to their employer, as do items any unfinished adventure needs.
    The employer gets a worse reputation when the retainer leaves still owed pay. Every unsettled retainer is
    settled afterwards, whether or not the check ran. When the last member standing quits, because every player
    character is dead or turned to stone, the party has lost, and the session ends in `game_over`. To avoid it, make the
    retainer a player character with [`PromoteRetainer`][osrlib.crawl.commands.PromoteRetainer] before you settle.

    A retainer in service is one who is neither dead, turned to stone, nor deserting. The others take no pay and
    make no check, and the settlement clears their unsettled flag: a statue keeps its pack and can't quit, and a
    deserter who can't walk away yet leaves only by the rules for deserters.

    The players see the payments and who quit, and never the roll, the loyalty score, or a change to it. To learn
    before you send the command whether it would be refused, read
    [`PlayerView.town_settle_rejections`][osrlib.crawl.views.PlayerView.town_settle_rejections]. A refused
    command rolls nothing and changes nothing.

    Modes:
        `town`, `traveling`

    Rejections:
        - `session.command.wrong_mode` - the party is neither in town nor on the road.
        - `town.retainers.nothing_to_settle` - no retainer is unsettled, no retainer in service is owed anything,
          and `bonuses` is empty.
        - `session.command.unknown_member` - a bonus names an id that matches no party member.
        - `town.retainers.not_retainer` - a bonus names a member who isn't a retainer. The rejection has the
          member's `kind`.
        - `town.retainers.retainer_dead` - a bonus names a dead retainer, who takes no pay.
        - `town.retainers.retainer_deserting` - a bonus names a deserting retainer, who has left the service.
        - `town.retainers.retainer_petrified` - a bonus names a retainer turned to stone.
        - `town.retainers.duplicate_bonus` - two bonuses name the same retainer.
        - `town.retainers.bonus_unaffordable` - the party's coin can't pay every bonus once it has paid what the
          retainers in service are owed. The rejection has the total to pay as `cost_cp` and the coin as `funds_cp`.

        The session checks in this order and reports the first that fails, taking the bonuses in the order given.

    Events:
        A [`RetainerPaidEvent`][osrlib.crawl.events.RetainerPaidEvent] for each retainer in service who was owed
        anything or got a bonus, in marching order. Then, for each unsettled retainer in service, the referee-visible
        [`LoyaltyChangedEvent`][osrlib.crawl.events.LoyaltyChangedEvent] of a change to their loyalty and the
        referee-visible [`LoyaltyCheckedEvent`][osrlib.core.events.LoyaltyCheckedEvent] of the check. For a retainer who
        fails, an [`ItemsGivenEvent`][osrlib.crawl.events.ItemsGivenEvent] for what passes to the employer, a
        [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] with the reason `quit`, and a
        [`ReputationChangedEvent`][osrlib.crawl.events.ReputationChangedEvent] when the employer's reputation falls.
        Last, a [`RetainersSettledEvent`][osrlib.crawl.events.RetainersSettledEvent] that names the retainers who were
        settled and stay, and a [`GameOverEvent`][osrlib.crawl.events.GameOverEvent] when nobody is left standing.

    Examples:
        ```python
        from osrlib.crawl.commands import RetainerBonus, SettleRetainers

        settle = SettleRetainers(bonuses=(RetainerBonus(member_id="character-0005", bonus_cp=25_000),))
        print(settle.command_type, [bonus.member_id for bonus in settle.bonuses])
        # settle_retainers ['character-0005']
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TOWN, SessionMode.TRAVELING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["settle_retainers"] = "settle_retainers"
    bonuses: tuple[RetainerBonus, ...] = Field(default=(), max_length=100)
    """The bonuses to pay, at most one for each retainer, as [`RetainerBonus`][osrlib.crawl.commands.RetainerBonus]
    values. Empty by default, which pays what is owed and nothing more."""


class DismissRetainer(Command):
    """Let a retainer go in town: pay what they're owed and take them out of the party.

    The party must be in town. The session pays the retainer what they're owed,
    [`RetainerView.owed_cp`][osrlib.crawl.views.RetainerView.owed_cp], from the employer's purse first and then
    from the other members' purses in marching order, the dead and the retainer included, down to the last copper
    piece. The retainer then leaves with their mundane gear, and the coins, gems, jewellery, and magic items they
    carry pass to their employer, as do items any unfinished adventure needs. The command takes no game time and
    draws nothing.

    The command is accepted when the party's coin can't pay all that is owed. The retainer leaves unpaid, and the
    employer's reputation falls by 1, to -2 at worst, which makes their later hiring rolls harder. Compare
    `owed_cp` with the party's coin before you send it.

    A retainer turned to stone can be dismissed too, and the party parts with the statue: it's paid nothing, it
    keeps everything it carries, and the employer's reputation doesn't change. You can't dismiss a statue with an item
    required here or in an unfinished adventure listed in [`PartyState.needed`][osrlib.crawl.states.PartyState.needed].

    A dismissed retainer isn't checked for loyalty, and a retainer who is unsettled can be dismissed. A deserting
    retainer who can't walk away yet can't be dismissed, because they leave by the rules for deserters. To learn
    before you send the command whether it would be refused, read
    [`PlayerView.town_dismiss_rejections`][osrlib.crawl.views.PlayerView.town_dismiss_rejections]. A refused
    command changes nothing.

    Modes:
        `town`

    Rejections:
        - `session.command.wrong_mode` - the party is not in town.
        - `session.command.unknown_member` - `member_id` matches no party member.
        - `town.retainers.not_retainer` - the member isn't a retainer. The rejection has the member's `kind`.
        - `town.retainers.retainer_dead` - the retainer is dead. A dead retainer stays a member, as any dead member
          does.
        - `town.retainers.retainer_deserting` - the retainer is deserting.
        - `party.remove.last_standing` - nobody else in the party is neither dead nor turned to stone.
        - `party.remove.carries_quest_item` - the retainer is turned to stone and carries an item the adventure
          depends on. The rejection has the retainer as `character` and the item as `item`.

        The session checks in this order and reports the first that fails.

    Events:
        A [`RetainerPaidEvent`][osrlib.crawl.events.RetainerPaidEvent] when the retainer was owed anything and
        isn't a statue, an [`ItemsGivenEvent`][osrlib.crawl.events.ItemsGivenEvent] for what passes to the
        employer, a [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] with the reason `dismissed`, and
        a [`ReputationChangedEvent`][osrlib.crawl.events.ReputationChangedEvent] when the employer's reputation
        falls.

    Examples:
        ```python
        from osrlib.crawl.commands import DismissRetainer

        dismissal = DismissRetainer(member_id="character-0005")
        print(dismissal.command_type, dismissal.member_id)
        # dismiss_retainer character-0005
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TOWN})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.VARIES
    command_order_fields: ClassVar[tuple[str, ...]] = ("member_id",)

    command_type: Literal["dismiss_retainer"] = "dismiss_retainer"
    member_id: str
    """The retainer to dismiss, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""


class PromoteRetainer(Command):
    """Make the retainer of a dead employer a player character, so a player can take them over.

    Use it when a player's character has died and the player wants to play one of that character's retainers. While no
    player character stands, which means that each one is dead or turned to stone, use it for any retainer or companion
    who stands, whoever they work for and whether or not they're deserting, so the players can go on. The session
    deletes the retainer's record, and from then on the member is a player character: their player gives their orders,
    and they take a full share of treasure and of every experience award. They keep their place in the marching order,
    their sheet, and everything they carry.

    What the retainer was owed goes with the record, and the session pays nothing and changes no reputation for it:
    everything a player character carries is the party's, so there's nobody left to pay. A promoted retainer who was
    unsettled after an adventure makes no loyalty check.

    A dead retainer, or one turned to stone, can be promoted too, and becomes a dead or petrified player character,
    whom a spell such as *raise dead* or *stone to flesh* can bring back. The party takes a full share of
    experience for them only when they're alive.

    While a player character stands, only a retainer can be promoted, and their employer must be dead. A referee who
    wants a player to take over any retainer or companion uses
    [`MakePlayerCharacter`][osrlib.crawl.commands.MakePlayerCharacter] instead.

    Promotion ends the member's desertion. Other deserters stop waiting for a player character: each one who can move
    leaves the party at the end of the command that promotes one, unless an encounter is open. A promoted companion
    whose sheet the players couldn't see becomes an ordinary member, and the players see the whole sheet from then on.

    When the party has a referee, the referee gives the orders of a deserter and of a companion no player was given,
    so [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission] lets only the referee
    send this command for one. With [`Ruleset.referee`][osrlib.core.ruleset.Ruleset.referee] set to `"absent"`, any
    player can send it.

    Use it in town, on the road, or while exploring. It draws nothing and takes no time.
    To check for refusals, read [`PlayerView.promote_rejections`][osrlib.crawl.views.PlayerView.promote_rejections].

    Modes:
        `town`, `traveling`, `exploring`

    Rejections:
        - `session.command.wrong_mode` - the party must be in town, on the road, or exploring.
        - `session.command.unknown_member` - `member_id` matches no party member.
        - `party.promote.not_retainer` - the member is a player character, or a companion who is dead or turned to
          stone or whose party has a player character standing. The rejection has the member's `kind`.
        - `party.promote.employer_living` - the retainer's employer isn't dead. The rejection has the employer's id
          as `employer`.
        - `party.promote.deserting` - the retainer is deserting, and has left the players' control.

        The session checks in this order and reports the first that fails. While no player character stands, it
        accepts any retainer or companion who stands.

    Events:
        A [`MemberKindChangedEvent`][osrlib.crawl.events.MemberKindChangedEvent] to `player_character`, then a
        [`ControlChangedEvent`][osrlib.crawl.events.ControlChangedEvent] that gives the member's orders to the
        member's player. A [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] with the reason `deserted`
        follows for each deserter who leaves now that a player character stands.

    Examples:
        ```python
        from osrlib.crawl.commands import PromoteRetainer

        takeover = PromoteRetainer(member_id="character-0005")
        print(takeover.command_type, takeover.member_id)
        # promote_retainer character-0005
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.VARIES
    command_order_fields: ClassVar[tuple[str, ...]] = ("member_id",)

    command_type: Literal["promote_retainer"] = "promote_retainer"
    member_id: str
    """The retainer or companion who becomes a player character, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""


class LeaveBehind(Command):
    """Let a member stay in town while the rest of the party plays on.

    Use this when a player misses an evening, a character needs rest, or the party leaves a body in town.
    You can leave a player character or any dead or petrified member. To let a standing retainer go, use
    [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer]. The adventure or referee decides when a
    standing companion leaves.

    The game adds the character to [`PartyState.away`][osrlib.crawl.states.PartyState.away] for a later
    [`Rejoin`][osrlib.crawl.commands.Rejoin]. If the party has already
    [`fallen`][osrlib.crawl.states.PartyState.fallen], the departure is permanent.

    Items an unfinished adventure needs pass to a standing member. A companion the referee controls
    receives them only if nobody else stands. The character keeps everything else. Use
    [`GiveItems`][osrlib.crawl.commands.GiveItems] first to hand over supplies, or
    [`TakeItems`][osrlib.crawl.commands.TakeItems] to recover them from a body. You can't take items from a statue.

    Leaving a retainer behind neither pays them nor changes the employer's reputation. A companion the
    departing member controlled passes to another player character. The command takes no time or dice rolls.
    Check [`PlayerView.town_leave_behind_rejections`][osrlib.crawl.views.PlayerView.town_leave_behind_rejections]
    before offering it.

    The command orders the member it names. So their player sends it, dead or alive, and a dead retainer's employer's
    player sends it for the retainer. With [`Ruleset.referee`][osrlib.core.ruleset.Ruleset.referee] set to `"absent"`,
    the referee controls nobody, so every member can be left behind by a player. With a referee,
    [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission] refuses a player's command
    for a companion the referee controls, and for a retainer who was deserting when they died.

    Modes:
        `town`

    Rejections:
        - `session.command.wrong_mode` - the party is not in town.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `party.leave_behind.still_standing` - the member is a retainer or a companion who is neither dead nor turned
          to stone. The rejection has the member's `kind`.
        - `party.leave_behind.employs_retainers` - the member employs retainers in the party, dead or alive, whom the
          rejection lists as `retainers`. Promote, dismiss, or leave behind each of them first.
        - `party.leave_behind.last_player_character` - no player character would stand without the member. Promote a
          retainer or enrol a recruit first.

        The session checks in this order and reports the first that fails.

    Events:
        An [`ItemsGivenEvent`][osrlib.crawl.events.ItemsGivenEvent] when anything the adventure depends on passes to
        another member, a [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] with the reason
        `left_behind`, or `retired` for a player character who stands, and a
        [`ControlChangedEvent`][osrlib.crawl.events.ControlChangedEvent] for each companion who passes to another
        player.

    Examples:
        ```python
        from osrlib.core.abilities import AbilityScore
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import Character
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import DamageMember, LeaveBehind
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        sheet = {"race": "human", "scores": {ability: 12 for ability in AbilityScore}, "alignment": Alignment.LAWFUL}
        hild = Character(name="Hild", class_id="fighter", level=1, xp=0, max_hp=6, current_hp=6, **sheet)
        wren = Character(name="Wren", class_id="thief", level=1, xp=0, max_hp=3, current_hp=3, **sheet)
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hild, wren]), adventure, seed=7)

        session.execute(DamageMember(character_id="character-0002", amount=5))
        parted = session.execute(LeaveBehind(character_id="character-0002"))
        print([(event.name, event.reason.value) for event in parted.events])
        # [('Wren', 'left_behind')]

        last = session.execute(LeaveBehind(character_id="character-0001"))
        print(last.rejections[0].code)
        # party.leave_behind.last_player_character
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TOWN})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["leave_behind"] = "leave_behind"
    character_id: str
    """The member to leave behind or retire, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""


class Rejoin(Command):
    """Bring one character back to the party in town.

    Pick an ID from [`PlayerView.away`][osrlib.crawl.views.PlayerView.away]. A character who stayed in town
    with [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind] returns with the same ID and belongings at the
    back of the marching order. The game resolves the absence without advancing the clock. On a setting's map, a
    character rejoins only in the town they stayed in. One who stayed in a town off the map rejoins in any town.

    - Each full day of rest normally restores 1d3 HP, up to maximum HP. The game counts at most 3,650 days
      of healing. Effects can slow or prevent healing. Damage restarts the count from that round.
    - Effects run for the full absence. Petrification suspends other effects and prevents rest until it ends.
      A lethal poison kills on the round it comes due. The dead stay dead, and the time limit for *raise dead*
      runs from the death.
    - A character who returns standing recovers from fatigue after one turn and exhaustion after three.
      The town supplies food and water when a new day begins, clearing deprivation without using provisions.
      A full day away counts as sleep for spell preparation if the party has slept at least once.

    A retainer returns to the same employer with any outstanding pay still due. If the employer has gone
    for good or is no longer a player character, the retainer becomes a player character with no pay due.
    A companion returns to their previous controller. If that player character is gone, the game
    assigns control again.

    If the trip they took part in is still open, the character can still share its award. Treasure they
    found on it still counts as found. On a later trip everything they carry counts as brought.
    [`MemberJoinedPattern`][osrlib.crawl.triggers.MemberJoinedPattern] skips returns.

    Modes:
        `town`

    Rejections:
        - `session.command.wrong_mode` - the party isn't in town mode.
        - `party.fallen` - restore a member of the fallen party first.
        - `party.rejoin.not_away` - refresh `PlayerView.away` and choose a listed ID.
        - `party.rejoin.employer_away` - bring back the retainer's employer in `params["employer"]` first.
        - `party.rejoin.other_town` - on a setting's map, the character stayed in the town `params["town"]`. Go there
          first.
        - `town.recruit.party_full` - make room for a living player character under
          [`PartySpec.max_size`][osrlib.crawl.adventure.PartySpec.max_size]. The game checks this limit
          before resolving the time away. Petrified player characters count.
        - `party.full` - make room under [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS].
          All 100 places are taken, counting the dead.

        The engine reports the first failed check in this order.

    Events:
        A [`MemberAddedEvent`][osrlib.crawl.events.MemberAddedEvent] with
        [`returned`][osrlib.crawl.events.MemberAddedEvent.returned] set to true, followed by events for the
        time away. These can include healing, effect expiry, and a [`DeathEvent`][osrlib.core.events.DeathEvent].

    Examples:
        ```python
        from osrlib.core.abilities import AbilityScore
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import Character
        from osrlib.core.clock import TimeUnit
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import AdvanceTime, LeaveBehind, Rejoin
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        sheet = {"race": "human", "scores": {ability: 12 for ability in AbilityScore}, "alignment": Alignment.LAWFUL}
        hild = Character(name="Hild", class_id="fighter", level=1, xp=0, max_hp=6, current_hp=6, **sheet)
        wren = Character(name="Wren", class_id="thief", level=1, xp=0, max_hp=4, current_hp=1, **sheet)
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hild, wren]), adventure, seed=7)

        session.execute(LeaveBehind(character_id="character-0002"))
        session.execute(AdvanceTime(n=7, unit=TimeUnit.DAY))
        back = session.execute(Rejoin(character_id="character-0002"))
        print(back.events[0].name, session.member("character-0002").current_hp)
        # Wren 4
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TOWN})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["rejoin"] = "rejoin"
    character_id: str
    """The character to bring back, by [`AwayView.id`][osrlib.crawl.views.AwayView.id]."""


class CarryOn(Command):
    """After the party falls, continue with characters who stayed in town.

    Use this when play has ended and [`PlayerView.party_fallen`][osrlib.crawl.views.PlayerView.party_fallen]
    is true. If a rescue is still in progress in town, give it up with
    [`LeaveAdventure`][osrlib.crawl.commands.LeaveAdventure] first.

    Choose 1 to 100 distinct IDs from [`PlayerView.away`][osrlib.crawl.views.PlayerView.away].
    At least one must return as a player character who's alive and free of petrification. The departure
    conditions in the view can be out of date. In a campaign,
    [`Campaign.check_close`][osrlib.crawl.campaign.Campaign.check_close]
    returns one `campaign.party.can_carry_on` refusal per eligible town. Choose at least one ID from
    one refusal's `params["characters"]` before closing. On a map, `params["town"]` gives its town ID.

    Everyone in the fallen party leaves permanently, including statues and anyone who joined a rescue.
    The party forfeits any open trip's award and loses everything those members carried except items
    an unfinished adventure needs. Those items join the pile on the dungeon cell or hex where the party fell.
    In town they pass to the first standing player character in the order you specify.

    The new party forms in the order you specify. Characters waiting on the current map must all be in one town.
    Characters waiting off the map can join them. If everyone waited off the map, the new journey
    starts in the home town. Otherwise it starts in the selected town. Each character returns as for
    [`Rejoin`][osrlib.crawl.commands.Rejoin], including rest and effects, but
    [`PartySpec.max_size`][osrlib.crawl.adventure.PartySpec.max_size] doesn't apply. Anyone else who
    stayed in town can rejoin later.

    The command clears [`PartyState.fallen`][osrlib.crawl.states.PartyState.fallen] without advancing the
    clock or changing the terminal mode. Call [`Campaign.close`][osrlib.crawl.campaign.Campaign.close] or
    [`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off] to take the party to another run.

    Modes:
        `game_over`, `victory`, `left`

    Rejections:
        - `session.command.wrong_mode` - play hasn't ended.
        - `party.carry_on.not_fallen` - the party hasn't fallen or has already carried on. Skip this command.
        - `party.rejoin.not_away` - refresh the list and replace the ID in `params["character"]`.
        - `party.rejoin.employer_away` - include the retainer's employer from `params["employer"]` too.
        - `party.carry_on.apart` - on a setting's map, the characters stayed in the different towns of
          `params["towns"]`. Name characters from one town.
        - `party.carry_on.nobody_stands` - include a player character who can stand after the time away.
          On a map, `params["town"]` names the town where the selected characters would start.

        The engine reports the first failed check in this order.

    Events:
        In a dungeon or on the road, [`ItemsDroppedEvent`][osrlib.crawl.events.ItemsDroppedEvent] for each member who
        drops required items. If the fallen party's chart needs correction,
        [`BearingsFoundEvent`][osrlib.crawl.events.BearingsFoundEvent] follows with `reason="fall"`.
        It reports the hex where the party fell outdoors or where it went underground.
        Then [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] with
        reason `left_behind` for each departing member, followed by the events of `Rejoin` for each
        returning character. In town, [`ItemsGivenEvent`][osrlib.crawl.events.ItemsGivenEvent] reports
        each transfer of required items last.

    Examples:
        ```python
        from osrlib.core.abilities import AbilityScore
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import Character
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import CarryOn, DamageMember, EnterDungeon, LeaveBehind
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        sheet = {"race": "human", "scores": {ability: 12 for ability in AbilityScore}, "alignment": Alignment.LAWFUL}
        hild = Character(name="Hild", class_id="fighter", level=1, xp=0, max_hp=6, current_hp=6, **sheet)
        wren = Character(name="Wren", class_id="thief", level=1, xp=0, max_hp=4, current_hp=4, **sheet)
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hild, wren]), adventure, seed=7)

        session.execute(LeaveBehind(character_id="character-0002"))
        session.execute(EnterDungeon(dungeon_id="crypt"))
        session.execute(DamageMember(character_id="character-0001", amount=20))
        print(session.mode.value)
        # game_over
        session.execute(CarryOn(character_ids=("character-0002",)))
        print([member.name for member in session.party.members], session.check_hand_off())
        # ['Wren'] ()
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(mode for mode in SessionMode if mode.terminal)
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["carry_on"] = "carry_on"
    character_ids: tuple[str, ...] = Field(min_length=1, max_length=MAX_PARTY_MEMBERS)
    """The characters to go on with, by [`AwayView.id`][osrlib.crawl.views.AwayView.id], in their marching order. Name
    each one once, and at most 100, the most members a party can have."""

    @field_validator("character_ids")
    @classmethod
    def _names_each_once(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(value)) != len(value):
            raise ValueError("character_ids names a character more than once")
        return value


class RollRecruit(Command):
    """Spend a day in town finding a new player character, and roll their ability scores.

    Use it when a player needs a new character, because theirs died or because somebody joins the game. The session
    rolls six ability scores by the ruleset's
    [`ability_score_method`][osrlib.core.ruleset.Ruleset.ability_score_method], on the `recruit` stream.
    The recruit then waits in [`PlayerView.town_recruit`][osrlib.crawl.views.PlayerView.town_recruit], which lists the
    classes the scores allow and what each one asks the player to choose. Send the player's choices in an
    [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit], which adds the character to the party.

    One recruit waits at a time, for as long as it takes. A new roll replaces the one who is waiting, so a player who
    doesn't want the scores can spend another day.

    The day is 144 turns, as it is for a [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers], and costs no fee. Food,
    water, wages, and every effect with a duration run as they do for any day in town, and nobody heals. The command is
    open to a party with no player character standing. A refused command takes no time and rolls nothing.

    Modes:
        `town`

    Rejections:
        - `session.command.wrong_mode` - the party is not in town.
        - `town.recruit.party_full` - the party has as many living player characters as the adventure's
          [`PartySpec.max_size`][osrlib.crawl.adventure.PartySpec], or more. The rejection has the number as
          `player_characters` and the most as `limit`. A character turned to stone counts as living.
        - `party.full` - the party has [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members, 100, the
          dead included, so it has no room for the recruit. The rejection has the number as `members` and the most as
          `limit`.

    Events:
        The events of the day that passes, such as a [`DawnDuskEvent`][osrlib.crawl.events.DawnDuskEvent] or a
        [`WagePaidEvent`][osrlib.crawl.events.WagePaidEvent], then a
        [`RecruitRolledEvent`][osrlib.crawl.events.RecruitRolledEvent] with the scores.

    Examples:
        ```python
        from osrlib.core.abilities import AbilityScore
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import Character
        from osrlib.core.events import Visibility
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import EnrolRecruit, RollRecruit
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        sheet = {"race": "human", "scores": {ability: 12 for ability in AbilityScore}, "alignment": Alignment.LAWFUL}
        hild = Character(name="Hild", class_id="fighter", level=1, xp=0, max_hp=6, current_hp=6, **sheet)
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hild]), adventure, seed=7)

        session.execute(RollRecruit())
        recruit = session.view(Visibility.PLAYER).town_recruit
        print([option.class_id for option in recruit.classes if not option.rejections])
        # ['cleric', 'elf', 'fighter', 'magic_user', 'thief']

        enrolled = session.execute(EnrolRecruit(name="Wren", class_id="thief", alignment=Alignment.NEUTRAL))
        print([(event.character_id, event.name) for event in enrolled.events])
        # [('character-0002', 'Wren')]
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TOWN})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["roll_recruit"] = "roll_recruit"


class EnrolRecruit(Command):
    """Make a first-level player character of the recruit waiting in town, and add them to the party.

    Send a [`RollRecruit`][osrlib.crawl.commands.RollRecruit] first. Its ability scores wait in
    [`PlayerView.town_recruit`][osrlib.crawl.views.PlayerView.town_recruit], and this command adds what the player
    chooses: the name, the class, the alignment, and the choices that go with the class. The choices follow the rules
    of [`create_character`][osrlib.core.character.create_character].

    The session rolls the hit points and then the starting gold on the `recruit` stream, by the ruleset's
    [`hp_reroll_at_first_level`][osrlib.core.ruleset.Ruleset.hp_reroll_at_first_level] and
    [`max_hp_at_first_level`][osrlib.core.ruleset.Ruleset.max_hp_at_first_level]. The new member goes to the back of the
    marching order with the gold and no gear, so buy some with
    [`PurchaseEquipment`][osrlib.crawl.commands.PurchaseEquipment]. A magic-user or an elf arrives with their starting
    spell memorized, in its normal form, and can cast it on the first day. The event has the new member's id. If your
    game seats players, connect that id to the player who asked, because the command doesn't say who they are.

    The command is open to a party with no player character standing. The recruit then stands, so each retainer who was
    deserting and can move leaves the party at the end of the command. The command takes no game time. A refused command
    rolls nothing, and the recruit keeps waiting. To learn which classes would be refused, read
    [`PlayerView.town_enrol_recruit_rejections`][osrlib.crawl.views.PlayerView.town_enrol_recruit_rejections].

    Modes:
        `town`

    Rejections:
        - `session.command.wrong_mode` - the party is not in town.
        - `town.recruit.party_full` - the party has as many living player characters as the adventure's
          [`PartySpec.max_size`][osrlib.crawl.adventure.PartySpec], or more. The rejection has the number as
          `player_characters` and the most as `limit`.
        - `party.full` - the party has [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members, 100, the
          dead included. The rejection has the number as `members` and the most as `limit`.
        - `town.recruit.none_held` - no recruit is waiting.
        - `creation.class.unknown` - `class_id` isn't a built-in class with a first level. A normal human, at level 0,
          can't be enrolled. The rejection has the id as `class`.
        - `creation.class.requirements_not_met` - a rolled score is below the class's minimum, once for each.
        - `creation.adjustment.not_lowerable`, `creation.adjustment.prime_requisite_lowered`,
          `creation.adjustment.class_restriction`, `creation.adjustment.reduction_not_even`,
          `creation.adjustment.below_floor`, `creation.adjustment.raise_not_prime_requisite`,
          `creation.adjustment.above_cap`, and `creation.adjustment.points_mismatch` - `adjustment` breaks a rule for
          trading ability points, as [`validate_adjustment`][osrlib.core.abilities.validate_adjustment] states them.
        - `magic.book.not_arcane`, `magic.book.unknown_spell`, `magic.book.wrong_list`, `magic.book.duplicate`, and
          `magic.book.capacity_mismatch` - `starting_spell_ids` isn't a starting spell book for the class.
        - `creation.languages.too_many`, `creation.languages.duplicate_choice`, `creation.languages.not_available`, and
          `creation.languages.duplicates_native` - `extra_languages` isn't a choice the class and the INT allow.

        The session checks in this order and reports the first that fails, except that it reports every fault in the
        last three groups together. When the trade is refused, it doesn't check the languages, because the INT that
        limits them isn't settled.

    Events:
        A [`MemberAddedEvent`][osrlib.crawl.events.MemberAddedEvent] with the new member's id, then a
        [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] with the reason `deserted` for each deserter who
        leaves.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.crawl.commands import EnrolRecruit

        enrolment = EnrolRecruit(
            name="Ysolde",
            class_id="magic_user",
            alignment=Alignment.NEUTRAL,
            starting_spell_ids=("sleep",),
            extra_languages=("elvish",),
        )
        print(enrolment.command_type, enrolment.class_id, enrolment.starting_spell_ids)
        # enrol_recruit magic_user ('sleep',)
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TOWN})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["enrol_recruit"] = "enrol_recruit"
    name: str = Field(min_length=1, pattern=r"\S")
    """The new character's name. It needs at least one character that isn't a space."""
    class_id: str
    """The class to play, by id, like `"fighter"`, from
    [`RecruitView.classes`][osrlib.crawl.views.RecruitView.classes]."""
    alignment: Alignment
    """The new character's alignment: `lawful`, `neutral`, or `chaotic`."""
    adjustment: AbilityAdjustment | None = None
    """A trade of ability points, as an [`AbilityAdjustment`][osrlib.core.abilities.AbilityAdjustment], or `None` to
    keep the scores as rolled. [`RecruitClassView.adjustment`][osrlib.crawl.views.RecruitClassView.adjustment] has its
    limits for each class."""
    starting_spell_ids: tuple[str, ...] = ()
    """The spells in the new character's spell book, by id: exactly one first-level spell for a magic-user or an elf,
    from [`RecruitClassView.starting_spell_ids`][osrlib.crawl.views.RecruitClassView.starting_spell_ids], and none for
    every other class. The new character has it memorized."""
    extra_languages: tuple[str, ...] = ()
    """The extra languages a high INT allows, by id, from
    [`RecruitClassView.extra_language_ids`][osrlib.crawl.views.RecruitClassView.extra_language_ids]. The player can
    choose fewer than the INT allows, or none."""


class Parley(Command):
    """Talk to the monsters, to move their stance one step toward a new reaction roll.

    An encounter must be open. An encounter opens when a wandering-monster check turns up
    monsters, when the party enters an area with monsters keyed to it in the adventure, or when
    the referee spawns them. The monsters' reaction to the party is their stance:
    `attacks`, `hostile`, `uncertain`, `indifferent`, or `friendly`. The session rolls their
    reaction with the speaker's CHA modifier, and the stance moves one step toward the row the
    roll names. An `indifferent` group whose roll says `friendly` becomes friendly, and one whose
    roll says `attacks` becomes only `uncertain`. The party can parley any number of times.

    Talking is never what starts a fight. A parley doesn't take the stance below `uncertain`, and an
    `uncertain` group that answered a parley doesn't roll again at the end of that round. A
    `hostile` group becomes `uncertain` when the roll names a better row than its own, and
    otherwise stays hostile: it still attacks when its patience runs out, which can be at the end
    of the parley's own round.

    In forest or jungle, attacking or hostile monsters that surprised only the party act before it can talk. The
    round passes with no reaction roll and no answer, and they attack.

    An adventure reacts to the answer with a
    [`ParleyAnsweredPattern`][osrlib.crawl.triggers.ParleyAnsweredPattern], such as a trigger that ends
    the encounter when the monsters answer friendly.

    Modes:
        `encounter`

    Rejections:
        - `session.command.wrong_mode` - no encounter is open.
        - `encounter.none_active` - a second check behind the mode gate, which normal
          play never reaches.
        - `encounter.parley.mid_pursuit` - a dungeon chase is in progress. On a hex, talking stops the flight.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.member_incapacitated` - the speaker can't act.
        - `session.command.member_confused` - the speaker is confused and can't be told to act.
        - `session.command.member_afraid` - during an encounter, the speaker is afraid and fleeing.
        - `session.command.member_deserting` - during an encounter, the speaker is a retainer who is deserting while a
          player character stands.

    Events:
        [`ReactionRolledEvent`][osrlib.core.events.ReactionRolledEvent], a
        [`ParleyAnsweredEvent`][osrlib.crawl.events.ParleyAnsweredEvent] with the answer, and a
        [`StanceChangedEvent`][osrlib.crawl.events.StanceChangedEvent] with `cause="parley"` when the
        stance changes. Then the encounter round ends, and `hostile` monsters whose patience has run
        out attack ([`BattleStartedEvent`][osrlib.crawl.events.BattleStartedEvent] and what
        follows). An encounter whose stance is fixed rolls nothing: the `ParleyAnsweredEvent` has the
        fixed stance and `changed` false, and the events of the round's end follow.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.ENCOUNTER})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["parley"] = "parley"
    character_id: str
    """The member who does the talking, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]. The member's CHA modifier applies to
    the reaction roll, so send the member with the best CHA."""


class Evade(Command):
    """Try to escape before combat or continue a wilderness flight.

    In `encounter` mode, check [`EncounterView.evade_rejections`][osrlib.crawl.views.EncounterView.evade_rejections]
    for the chosen drop. If no group pursues, the party leaves immediately. Only hostile or attacking groups
    can pursue. Groups fleeing after a failed morale check or entirely turned or afraid won't follow.

    On a hex, evade uncertain monsters before they turn hostile. If they're indifferent or friendly, use
    [`PartWays`][osrlib.crawl.commands.PartWays] to leave peacefully.

    Check [`EncounterView.party_surprised`][osrlib.crawl.views.EncounterView.party_surprised] and
    [`monsters_surprised`][osrlib.crawl.views.EncounterView.monsters_surprised] before running on a hex.
    If only the monsters are surprised, the party gets away automatically. If only the party was surprised,
    it has a 10% chance against pursuers in forest or jungle and can't evade them elsewhere. Against attackers
    in that cover, any other first order that takes a round lets them act for free and has no effect.
    Otherwise [`evasion_chance`][osrlib.core.wilderness.evasion_chance] uses group sizes, running rates and terrain.

    Each failed attempt costs 24 hours. The party eats, gets no sleep and uses up its march. It runs to a
    random neighbouring hex if possible. A town there ends the chase. Faster pursuers have a 50% chance of
    catching the party. If the party can still run, send `Evade` again. Spending a round on another order
    means stopping. Once battle begins, use a formation retreat to try to escape again. If the last pursuer
    dies on the way, the chase ends there, and the hours count toward the day's march.

    In a dungeon, the party escapes if it outruns every willing pursuer. Each group that can keep up runs at
    its own rate. Monsters use their fastest movement mode that works in a dungeon, including flight but
    excluding swimming. Groups with zero speed can't pursue. Each [`Wait`][osrlib.crawl.commands.Wait] or
    [`DropItems`][osrlib.crawl.commands.DropItems] runs a round. If no pursuer can keep up at the start of
    a round, the party escapes. Otherwise pursuers can close the gap even if the party has to stop.

    Members who can act carry sleeping, paralysed or petrified companions at the party's usual rate.
    A statue's rate and load don't count. A standing member caught in a *web* or carrying too much prevents
    the party from running. Scattering coins can lighten a load even outdoors, where bait won't distract pursuers.

    Modes:
        `encounter`

    Rejections:
        - `session.command.wrong_mode` - no encounter is open.
        - `encounter.none_active` - a second check behind the mode gate, which normal
          play never reaches.
        - `encounter.evade.already_evading` - a dungeon chase is already in progress.
        - `encounter.evade.surprised` - only the party was surprised and the monsters can pursue.
          In a forest or a jungle the party can still try.
        - `encounter.evade.caught` - on a hex, the monsters caught the party after a day's flight, or it stopped
          to face them. The party can still retreat from battle.
        - `encounter.evade.nobody_able_to_act` - no living member can act, because each one
          is paralysed, petrified, asleep, or confused. A party with nobody able to act can't run.
        - `encounter.evade.cannot_move` - the party can't run. The `reason` param says why, and
          the `character` param names the first member who stands, in marching order, that it applies
          to. With `entangled`, the member is caught in a *web*. With `overloaded`, the member
          would still carry more than the maximum load once the drop is made. In practice only
          `treasure` can clear an overload, because it scatters every coin first.
        - `encounter.evade.nothing_to_drop` - no living member has coins (for
          `treasure`) or rations (for `food`) to scatter.
        - `exploration.door.no_door` - `through` names a side of the party's cell with no door the party
          knows of.
        - `encounter.evade.door_shut` - the door that `through` names is shut. The party can't open a door
          while it flees, so it can run only through a door that stands open.
        - `exploration.door.wedged` - the door that `through` names is wedged open, so the party can't shut it
          behind it.
        - `exploration.door.no_spike` - `spike` is set and no living member carries iron spikes, apart from a
          member the referee controls.
        - With `door_spell`, after the door's own refusals, the refusals a
          [`CastSpell`][osrlib.crawl.commands.CastSpell] of that spell at the door gets from its caster and its
          spell, in its order: `session.command.unknown_member`, `session.command.member_incapacitated`,
          `session.command.member_confused`, `session.command.member_afraid`, or
          `session.command.member_deserting` for a `caster_id` who can't act, or who is deserting while a
          player character stands
          (a member whose class casts nothing skips these and gets `magic.cast.not_memorized`),
          `magic.cast.unknown_spell` for an unknown spell or a hidden spell from another adventure,
          `magic.cast.silenced_area` for a party in a *silence*, and the refusals of
          [`validate_cast`][osrlib.core.spells.validate_cast], such as
          `magic.cast.not_memorized` for a caster without a memorized copy.
        - `encounter.evade.not_a_door_spell` - `door_spell` names a spell with no mode that holds or
          wizard-locks a door. It comes after the silence check and before `validate_cast`.

        [`EncounterView.evade_rejections`][osrlib.crawl.views.EncounterView.evade_rejections] in the
        player view gives the rejections an `Evade` with each `drop` would get now, from the same
        check the session makes. Read it to disable a drop the session would refuse.

    Events:
        An [`ItemsDroppedEvent`][osrlib.crawl.events.ItemsDroppedEvent] for each member who
        scatters bait. For `food`, its `item_ids` has the catalog id of the ration the member
        dropped, `rations_standard` or `rations_iron`. Then an
        [`EvasionEvent`][osrlib.crawl.events.EvasionEvent] with code
        `encounter.evasion.succeeded`, which ends the encounter, or
        `encounter.evasion.pursuit`, which starts a chase. In a dungeon this includes the first
        [`PursuitEvent`][osrlib.crawl.events.PursuitEvent] round. A pursuit ends when the
        party escapes, when it exhausts the party at the round limit
        ([`ExhaustionEvent`][osrlib.crawl.events.ExhaustionEvent], with an
        [`EffectAttachedEvent`][osrlib.core.events.EffectAttachedEvent] and a
        [`ConditionGainedEvent`][osrlib.core.events.ConditionGainedEvent] for the
        exhaustion), or when the monsters catch the party and battle starts
        ([`BattleStartedEvent`][osrlib.crawl.events.BattleStartedEvent]).

        On a hex, if any group would pursue, the referee gets an
        [`EvasionRolledEvent`][osrlib.crawl.events.EvasionRolledEvent] before the `EvasionEvent`.
        A failed attempt runs the day in the same command. After any arrival, the referee gets a
        [`FlightRolledEvent`][osrlib.crawl.events.FlightRolledEvent] and the players get a
        [`FlightEvent`][osrlib.crawl.events.FlightEvent]. Neither event appears if the party or its last
        pursuer dies before the day ends.

        When the encounter ends, the session emits an
        [`EncounterEndedEvent`][osrlib.crawl.events.EncounterEndedEvent], a
        [`MonsterDefeatedEvent`][osrlib.crawl.events.MonsterDefeatedEvent] for each
        monster killed or driven off, a
        [`LootDroppedEvent`][osrlib.crawl.events.LootDroppedEvent] when the slain leave
        anything on the floor,
        [`EffectReleasedEvent`][osrlib.core.events.EffectReleasedEvent]s for the
        effects that end with it, and, under the immediate XP timing,
        [`XpAwardedEvent`][osrlib.crawl.events.XpAwardedEvent] and
        [`CharacterLeveledUpEvent`][osrlib.crawl.events.CharacterLeveledUpEvent].
        The clock then advances by the time the encounter took, with the usual
        [`LightEvent`][osrlib.crawl.events.LightEvent] and
        [`ProvisionsEvent`][osrlib.crawl.events.ProvisionsEvent] events for that time.
        When the party got away from a keyed area's monsters, last comes a
        [`PartyMovedEvent`][osrlib.crawl.events.PartyMovedEvent] for its move back to the cell
        it stepped into the area from, which takes no time and runs no trap or encounter checks.
        A party that came into the area by a stair, a passage, or a slide has no such cell and
        stays where it is. The monsters it ran from are there the next time it walks in.

        With `through`, a [`DoorEvent`][osrlib.crawl.events.DoorEvent] at `exploration.door.closed` comes
        before the `EvasionEvent`, and the party ends on the cell beyond that door instead, as `through`
        describes. With `spike`, an [`ItemConsumedEvent`][osrlib.crawl.events.ItemConsumedEvent] for the
        spike and a `DoorEvent` at `exploration.door.wedged` follow the first round of the chase. With
        `door_spell`, the cast's [`SpellCastEvent`][osrlib.core.events.SpellCastEvent] and a `DoorEvent` at
        `exploration.door.held` or `exploration.door.wizard_locked` follow it, after the spike's events. A
        `PursuitEvent` at `encounter.pursuit.blocked` ends a chase that the door stops. A round in which a
        pursuer breaks the hold reports a referee `DoorEvent` at `exploration.door.hold_broken`, a player
        `DoorEvent` at `exploration.door.opened`, and the round's `PursuitEvent`. No player event names the
        pursuer.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.ENCOUNTER})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.VARIES
    command_order_fields: ClassVar[tuple[str, ...]] = ("caster_id",)

    command_type: Literal["evade"] = "evade"
    drop: Literal["none", "treasure", "food"] = "none"
    """What to scatter behind the party as it runs. `treasure` empties every living member's
    purse onto the trail, where the coins are lost, and tempts intelligent monsters to stop
    for them. `food` drops one ration from each living member who carries one, and tempts
    unintelligent monsters. `none`, the default, drops nothing. The bait is dropped even when
    the party gets away at once, but it can distract pursuers only in a dungeon. When nobody has anything
    of that kind to drop, the session refuses the command with
    `encounter.evade.nothing_to_drop`, and the party doesn't run. A companion the referee controls keeps their
    coins and rations: the players can't see that pack, so the drop leaves it alone and doesn't count it."""
    through: Direction | None = None
    """The side of the party's cell with the door the party runs out through, or `None`, the default, for a
    flight that names no door. The door must be one the party knows of, and it must stand open, as the door
    the party came in by usually does. The party runs through it and shuts it behind it.

    During the chase, each round reads the door. The OSE SRD's Monsters and Doors rule says "Monsters that live
    in the dungeon can usually open doors (even stuck doors), unless they are blocked, magically closed, or
    wedged shut with spikes." So a door that is shut and wedged, shut under a *wizard lock*, or held shut by a
    *hold portal*, stops every pursuer, and the chase ends with a [`PursuitEvent`][osrlib.crawl.events.PursuitEvent] at
    `encounter.pursuit.blocked` and the outcome `"escaped"`. A held door doesn't stop a pursuer with at least 3 Hit
    Dice more than the hold's caster, and a wizard-locked door doesn't stop NPC adventurers with a magic-user 3 or
    more levels above the lock's caster, as `door_spell` describes. A plain or stuck door costs the pursuers nothing,
    and they leave it open, as the [adaptations register](https://mmacy.github.io/osrlib-python/adaptations/)
    says.

    When the party gets away, it ends on the cell beyond the door, facing away from it, and its arrival there
    runs what a [`MoveParty`][osrlib.crawl.commands.MoveParty] step into that cell runs: the reveal, the area
    entry, the cell's effects, the area's treasure and trap checks, and the area's own encounter, which can
    open in the same result. The step costs no time of its own, because the encounter's turn covers it. When
    the pursuers catch the party, it stays where it is."""
    spike: bool = False
    """Whether to wedge the door that `through` names shut with an iron spike. The OSE SRD's Adventuring Gear
    page says iron spikes "May be used for wedging doors open or shut". The spike comes from the first living
    member in marching order who carries iron spikes, as with [`WedgeDoor`][osrlib.crawl.commands.WedgeDoor].

    Wedging takes the party the first round of the chase, so it doesn't run in that round, and each pursuer
    closes by its whole running rate. A pursuer that reaches the party in that round catches it, and the spike
    isn't used. Otherwise the spike goes in at the end of the round, and the next round's check finds the door
    wedged shut. When no chase goes on past that first round, because the party got away at once or in that
    round, no spike is used. Setting it without `through` fails validation when the command is built."""
    door_spell: str | None = None
    """The id of the spell that `caster_id` casts on the door that `through` names as the party flees, such as
    `"hold_portal"` or `"wizard_lock"`, or `None`, the default, for no spell. The spell must have a mode with the
    door effect of *hold portal* or *wizard lock*, so a spell an adventure bundles with one of those effects works
    too, and the session casts that mode. The OSE SRD's *Hold Portal* page says the spell
    "Magically prevents a portal (e.g. door, gate, etc.) from being opened", and its *Wizard Lock* page says the
    spell "magically locks a door". The party shuts the door first, because the spells act on a shut door.

    The cast takes the party the first round of the chase, as `spike` does, so the party doesn't run in that round,
    and each pursuer closes by its whole running rate. A pursuer that reaches the party in that round catches it,
    and the spell isn't cast, so the caster keeps the memorized copy. Otherwise the spell is cast at the end of the
    round, as a [`CastSpell`][osrlib.crawl.commands.CastSpell] at the door would cast it: the copy is spent, and a
    *hold portal* rolls its duration, 2d6 turns, on the effects stream. When no chase goes on past that first round,
    no spell is cast. With `spike` too, the spike and the spell both go in at the end of the round.

    A *hold portal* stops every pursuer except one that the page lets through: "Creatures with at least 3 Hit Dice
    more than the caster can open the held portal with one round of effort." When a pursuing group has such a
    creature, every pursuer spends the round at the door, the hold ends, and the door opens. A *wizard lock* stops
    every pursuer except a group of NPC adventurers with a magic-user the page lets through: "Magic-using characters
    3 or more levels higher than the caster of wizard lock may pass." Then the pursuers open the door, as they open a
    plain one. Setting it without `through` or without `caster_id` fails validation when the command is built."""
    caster_id: str | None = None
    """The id of the member who casts `door_spell`, or `None`, the default, when the command names no spell. The
    member must be able to act and must have the spell memorized, as for a
    [`CastSpell`][osrlib.crawl.commands.CastSpell]. Setting it without `door_spell` fails validation when the
    command is built."""

    @model_validator(mode="after")
    def _door_fields_need_a_door(self) -> Evade:
        if self.spike and self.through is None:
            raise ValueError("spike needs through, the door to wedge")
        if self.door_spell is not None and self.through is None:
            raise ValueError("door_spell needs through, the door to cast it on")
        if self.door_spell is not None and self.caster_id is None:
            raise ValueError("door_spell needs caster_id, the member who casts it")
        if self.caster_id is not None and self.door_spell is None:
            raise ValueError("caster_id needs door_spell, the spell to cast")
        return self


class EngageBattle(Command):
    """Start a battle with the monsters the party has met.

    An encounter must be open. Attacks, spells, and an item's striking effects
    happen only in battle, so this is how the party starts a fight.
    [`TurnUndead`][osrlib.crawl.commands.TurnUndead] is the one aggressive act the
    party can take in an encounter without starting a battle first. When the monsters were
    surprised at the start of the encounter, the party gets a free first round. In forest or jungle, attacking or
    hostile monsters that surprised only the party get the free round instead. During a
    pursuit, the party turns and fights, and each group stands where the chase has left it, as
    its [`EncounterGroup.distance_feet`][osrlib.crawl.encounter.EncounterGroup.distance_feet] shows,
    and no nearer than 5'. In `battle` mode, send one
    [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] per round. In `tactical` mode, use
    [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound]. When
    [`Ruleset.combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] is `"tactical"`, a fight on a hex can start in
    `battle` and move to `tactical`, so check the mode after every command.

    Modes:
        `encounter`

    Rejections:
        - `session.command.wrong_mode` - no encounter is open.
        - `encounter.none_active` - a second check behind the mode gate, which normal
          play never reaches.
        - `encounter.engage.nobody_able_to_act` - no living member can choose to fight, because each one is
          paralysed, petrified, asleep, or confused. Such a party can only [`Wait`][osrlib.crawl.commands.Wait].
          [`EncounterView.engage_rejections`][osrlib.crawl.views.EncounterView.engage_rejections] states the answer
          before you send the command.

    Events:
        [`BattleStartedEvent`][osrlib.crawl.events.BattleStartedEvent]. A monster group
        whose morale score is 2 flees and gets away at once, with a
        [`MonsterFledEvent`][osrlib.crawl.events.MonsterFledEvent] followed right away by a
        [`MonsterEscapedEvent`][osrlib.crawl.events.MonsterEscapedEvent]. When every group
        has got away, the battle ends at once, with a
        [`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent] after the last
        `MonsterEscapedEvent`, and the events of the encounter's end.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.ENCOUNTER})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["engage_battle"] = "engage_battle"


class Wait(Command):
    """Hold for one encounter round, and let the monsters act on their stance.

    An encounter must be open. The monsters' stance is their reaction to the party:
    `attacks`, `hostile`, `uncertain`, `indifferent`, or `friendly`. Waiting spends a round
    to see what the monsters do. Monsters whose stance is `uncertain` roll a new reaction unless
    the stance is fixed. Hostile monsters attack once their patience runs out. Wandering monsters whose stance is
    `indifferent` or `friendly` go their way when the party waits, so the encounter ends as `departed`,
    unless a `SpawnMonsters` has added a group to them.
    Calm monsters of any other kind stay, and [`PartWays`][osrlib.crawl.commands.PartWays] ends the
    encounter with them. In a dungeon chase, waiting runs one round of pursuit.
    In a wilderness chase, waiting stops the party. Send [`Evade`][osrlib.crawl.commands.Evade]
    to keep running.

    Set `until_pursuit_ends` to run the rest of a dungeon chase in one command. The game runs each round
    exactly as if you had sent a `Wait` for each: the same dice, the same events, and the same reactions from
    [listeners][osrlib.crawl.session.Listener] between the rounds. It stops when the party gets away or is caught, and
    also after a round that changes the chase, so the players can choose again: a member falls, recovers, or can no
    longer act, a retainer starts deserting, the party or a pursuer speeds up or slows down, or a group joins or leaves
    the chase. After such a stop the pursuit is still running, and
    [`EncounterView.pursuit_gap_feet`][osrlib.crawl.views.EncounterView.pursuit_gap_feet] is still set, so send the
    command again to go on.

    [`GameSession.command_log`][osrlib.crawl.session.GameSession.command_log] records the rounds that ran as plain
    `Wait` commands, with any commands that listeners ran between them.

    Modes:
        `encounter`

    Rejections:
        - `session.command.wrong_mode` - no encounter is open.
        - `encounter.none_active` - a second check behind the mode gate, which normal
          play never reaches.
        - `encounter.wait.no_pursuit` - `until_pursuit_ends` requires a dungeon chase.

    Events:
        The encounter round's events, with an
        [`EncounterRoundPassedEvent`][osrlib.crawl.events.EncounterRoundPassedEvent] that tells the
        players the round passed and the monsters' stance. Calm wandering monsters leave
        instead, and the encounter ends. Unless their stance is fixed, `uncertain` monsters roll a new
        reaction ([`ReactionRolledEvent`][osrlib.core.events.ReactionRolledEvent], and a
        [`StanceChangedEvent`][osrlib.crawl.events.StanceChangedEvent] when it changes).
        Battle opens when the monsters attack, or when `hostile` monsters run out of
        patience ([`BattleStartedEvent`][osrlib.crawl.events.BattleStartedEvent]). During a
        dungeon pursuit, a [`PursuitEvent`][osrlib.crawl.events.PursuitEvent] round runs
        instead, which can end in an
        [`ExhaustionEvent`][osrlib.crawl.events.ExhaustionEvent] at the round limit
        (with an [`EffectAttachedEvent`][osrlib.core.events.EffectAttachedEvent]
        and a [`ConditionGainedEvent`][osrlib.core.events.ConditionGainedEvent] for the
        exhaustion) or in battle.

        When the encounter ends, the session emits
        [`EncounterEndedEvent`][osrlib.crawl.events.EncounterEndedEvent], a
        [`MonsterDefeatedEvent`][osrlib.crawl.events.MonsterDefeatedEvent] for each
        monster killed or driven off, a
        [`LootDroppedEvent`][osrlib.crawl.events.LootDroppedEvent] when the slain leave
        anything on the floor,
        [`EffectReleasedEvent`][osrlib.core.events.EffectReleasedEvent]s, and, under
        the immediate XP timing,
        [`XpAwardedEvent`][osrlib.crawl.events.XpAwardedEvent] and
        [`CharacterLeveledUpEvent`][osrlib.crawl.events.CharacterLeveledUpEvent].
        The round also brings the usual
        [`EffectExpiredEvent`][osrlib.core.events.EffectExpiredEvent],
        [`LightEvent`][osrlib.crawl.events.LightEvent], and
        [`ProvisionsEvent`][osrlib.crawl.events.ProvisionsEvent] events for the time that
        passes.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.ENCOUNTER})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["wait"] = "wait"
    until_pursuit_ends: bool = False
    """Whether to keep running until the pursuit ends or changes, rather than for one round. Only a dungeon
    chase allows this option.

    The gap closing never stops it, so a party that uses it gives up the chance to drop food or treasure with
    [`DropItems`][osrlib.crawl.commands.DropItems] before it's caught. Offer it beside the single `Wait`, not in place
    of it. To learn whether the chase is still on afterwards, read the last
    [`PursuitEvent`][osrlib.crawl.events.PursuitEvent] and
    [`EncounterView.pursuit_gap_feet`][osrlib.crawl.views.EncounterView.pursuit_gap_feet].

    The serialized command has the key only when it's true, so a plain `Wait` serializes as it did
    before the field existed."""

    @model_serializer(mode="wrap")
    def _omit_one_round(self, handler: SerializerFunctionWrapHandler):
        # As `Rest._omit_a_single_day`.
        dumped = handler(self)
        if not self.until_pursuit_ends:
            dumped.pop("until_pursuit_ends", None)
        return dumped


class PartWays(Command):
    """Leave calm monsters be, and end the encounter with them.

    Use this when the monsters' stance is `indifferent` or `friendly`. Leaving takes one encounter round.
    The party stays on its hex or dungeon cell. A wandering or spawned group goes its way.
    A keyed group stays in its area and remembers that it's calm, so
    the party can walk past it from then on, and [`Approach`][osrlib.crawl.commands.Approach] meets it again.

    Offer `PartWays` based on [`EncounterView.stance`][osrlib.crawl.views.EncounterView.stance] and
    [`pursuit_gap_feet`][osrlib.crawl.views.EncounterView.pursuit_gap_feet]. Like the referee's
    [`EndEncounter`][osrlib.crawl.commands.EndEncounter] with the outcome `departed`, it ends the meeting
    peacefully. If the monsters are still uncertain, use [`Evade`][osrlib.crawl.commands.Evade] to get away
    before they turn hostile.

    Modes:
        `encounter`

    Rejections:
        - `session.command.wrong_mode` - no encounter is open, or it has become a battle.
        - `encounter.none_active` - a second check behind the mode gate, which normal play never reaches.
        - `encounter.part_ways.mid_pursuit` - the monsters are chasing the party.
        - `encounter.part_ways.not_calm` - the monsters' stance is `attacks`, `hostile`, or `uncertain`. The
          `stance` param is their stance.

        A refused command takes no draw, spends no time, and changes nothing. A party with nobody able to act isn't
        refused, because calm monsters let it be.

    Events:
        The round's usual events, then an [`EncounterEndedEvent`][osrlib.crawl.events.EncounterEndedEvent] with the
        outcome `departed`. An encounter takes at least a turn, so the rest of the turn passes, with its usual events.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.tables import ReactionResult
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import EnterDungeon, PartWays
        from osrlib.crawl.dungeon import AreaSpec, DungeonSpec, KeyedEncounter, KeyedMonster, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hero = create_character(
            name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=stream
        ).character
        pickers = KeyedEncounter(
            monsters=(KeyedMonster(template_id="goblin", count_fixed=2),), stance=ReactionResult.INDIFFERENT
        )
        grove = AreaSpec(id="grove", cells=((0, 0),), encounter=pickers)
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), areas=(grove,))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hero]), adventure, seed=7)
        session.execute(EnterDungeon(dungeon_id="crypt"))
        print(session.mode.value, session.encounter.stance)
        # encounter indifferent
        result = session.execute(PartWays())
        print(session.mode.value, [event.outcome for event in result.events if event.code == "encounter.ended"])
        # exploring ['departed']
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.ENCOUNTER})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["part_ways"] = "part_ways"


class Approach(Command):
    """Go up to a calm group in the party's area, and open the encounter with it again.

    The party must be exploring, in an area whose keyed monsters it left `indifferent` or `friendly`. Such a group
    opens no encounter when the party walks in, so this is how the players choose to talk to it, trade with it, or
    attack it. The player view lists the groups the party can approach in the area's
    [`EnteredAreaView.groups`][osrlib.crawl.views.EnteredAreaView.groups], so offer the command when that isn't empty.

    The encounter opens at the stance the group was left in. Neither side can be surprised, so the session rolls
    neither surprise nor a reaction. The monsters have healed for the days since, and the distance is the author's or a
    roll, as whenever a keyed encounter opens. From there the encounter goes on as any other:
    [`Parley`][osrlib.crawl.commands.Parley], [`EngageBattle`][osrlib.crawl.commands.EngageBattle], or
    [`PartWays`][osrlib.crawl.commands.PartWays] to leave the group be again.

    Modes:
        `exploring`

    Rejections:
        - `session.command.wrong_mode` - the party isn't exploring a dungeon.
        - `encounter.approach.no_calm_group` - no calm keyed group stands in the party's area. The answer is the same
          for an empty room, for monsters the party hasn't met, and for monsters that aren't calm.
        - `encounter.approach.nobody_able_to_act` - no living member can act, because each one is paralysed,
          petrified, asleep, or confused.

        A refused command takes no draw, spends no time, and changes nothing.

    Events:
        The events of an encounter opening: a [`SurpriseRolledEvent`][osrlib.crawl.events.SurpriseRolledEvent] with no
        roll for each side, the [`EncounterStartedEvent`][osrlib.crawl.events.EncounterStartedEvent], and a
        [`StanceChangedEvent`][osrlib.crawl.events.StanceChangedEvent] with `cause="opened"`. The command takes no
        time by itself.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.tables import ReactionResult
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import Approach, EnterDungeon, PartWays
        from osrlib.crawl.dungeon import AreaSpec, DungeonSpec, KeyedEncounter, KeyedMonster, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession
        from osrlib.crawl.views import build_player_view

        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hero = create_character(
            name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=stream
        ).character
        goblins = KeyedMonster(template_id="goblin", count_fixed=2)
        pickers = KeyedEncounter(monsters=(goblins,), stance=ReactionResult.FRIENDLY)
        grove = AreaSpec(id="grove", cells=((0, 0),), encounter=pickers)
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), areas=(grove,))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hero]), adventure, seed=7)
        session.execute(EnterDungeon(dungeon_id="crypt"))
        session.execute(PartWays())

        (area,) = build_player_view(session).explored[0].areas
        print([(group.count, group.label_plural, group.stance) for group in area.groups])
        # [(2, 'goblins', 'friendly')]
        session.execute(Approach())
        print(session.mode.value, session.encounter.stance)
        # encounter friendly
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.EXPLORING})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.PARTY

    command_type: Literal["approach"] = "approach"


class TurnUndead(Command):
    """Present a holy symbol to turn undead monsters before a battle starts (one round).

    An encounter must be open, because outside one there are no monsters to turn. In
    battle, declare a `turn_undead`
    [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] instead.

    The turning reaches every living monster in the encounter's groups that haven't fled. It
    skips a monster that died earlier in the encounter, from a wand for example.

    A turned monster gains the `turned` condition. It flees from the cleric and attacks no one.
    A destroyed monster dies. The
    [`UndeadTurnedEvent`][osrlib.core.events.UndeadTurnedEvent] reports the outcome, and a
    separate condition or death event follows for each monster it affects.

    Presenting the symbol is an aggressive act. If any monster is left neither turned nor
    destroyed, the monsters that weren't turned attack at once, and battle starts. In a group
    that was only partly turned, the turned monsters, and any afraid ones, split off as a new
    group and flee.

    In forest or jungle, attacking or hostile monsters that surprised only the party act before the member can
    present the symbol. Nothing is turned, and battle starts.

    To learn which members the session would refuse, and why, before you send the command, read
    [`EncounterView.turn_undead_rejections`][osrlib.crawl.views.EncounterView.turn_undead_rejections] in the
    player view, which comes from the same checks.

    Modes:
        `encounter`

    Rejections:
        - `session.command.wrong_mode` or `encounter.none_active` - no encounter is open.
        - `encounter.turning.mid_pursuit` - nobody can turn undead during a dungeon chase.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `magic.turning.not_a_turner` - the member is alive and their class can't turn undead, whether or not
          the member can act.
        - `session.command.member_incapacitated` - the member can't act.
        - `session.command.member_confused` - the member is confused and can't be told to act.
        - `session.command.member_afraid` - during an encounter, the member is afraid and fleeing.
        - `session.command.member_deserting` - during an encounter, the member is a retainer who is deserting while a
          player character stands.
        - `magic.turning.caster_incapacitated` - a condition on the member prevents
          the attempt.

    Events:
        [`UndeadTurnedEvent`][osrlib.core.events.UndeadTurnedEvent] with the roll
        and the affected monsters, with each condition it causes as a separate event.
        One round passes. When every monster is turned or destroyed, the encounter ends
        ([`EncounterEndedEvent`][osrlib.crawl.events.EncounterEndedEvent]), after a
        [`LootDroppedEvent`][osrlib.crawl.events.LootDroppedEvent] when the destroyed
        undead leave anything on the floor. Otherwise a
        [`StanceChangedEvent`][osrlib.crawl.events.StanceChangedEvent] to `attacks`
        comes before the round, and battle starts after it
        ([`BattleStartedEvent`][osrlib.crawl.events.BattleStartedEvent]). A
        [`MonsterFledEvent`][osrlib.crawl.events.MonsterFledEvent] follows for each new group
        of turned and afraid members.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.ENCOUNTER})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["turn_undead"] = "turn_undead"
    character_id: str
    """The member who presents the holy symbol, usually a cleric, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]. The session refuses a member whose
    class can't turn undead with `magic.turning.not_a_turner`."""


class ReadyItem(Command):
    """Ready a weapon or a shield from a member's pack in a fight (one round, or none when readying is free).

    The SRD has no rule for changing weapons in a fight, so osrlib rules on it, and
    [`Ruleset.readying_takes_action`][osrlib.core.ruleset.Ruleset.readying_takes_action] chooses the ruling.
    [`EquipItem`][osrlib.crawl.commands.EquipItem] and [`UnequipItem`][osrlib.crawl.commands.UnequipItem] aren't legal
    once monsters are met, so this is how a fighter with a sword and shield draws the short bow from the pack while
    the goblins are still 60' away. Read
    [`EncounterView.readying_takes_action`][osrlib.crawl.views.EncounterView.readying_takes_action] to choose how to
    send a readying:

    - With the flag on, the default, readying takes the member's action for the round. Send this command in an
      encounter. In a battle, declare a [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] with
      `action="ready_item"` instead, and on a grid take a [`TacticalAction`][osrlib.crawl.commands.TacticalAction]
      with `action="ready_item"`. The session refuses this command in a battle with `session.command.wrong_mode`.
    - With the flag off, readying is free. Send this command in an encounter, in an abstract battle, or in a tactical
      battle, and it takes no time. The declaration and the tactical action stay legal, and each still takes the
      member's action.

    [`ReadyItem.allowed_modes_under`][osrlib.crawl.commands.Command.allowed_modes_under] returns the modes the
    session accepts this command in under a ruleset, and its `allowed_modes` holds only `encounter`.

    Every form gives the same result. The member can ready a weapon, gear with a combat use such as a torch, or a
    shield, mundane or magic, that is in their pack and not equipped. The result is what `EquipItem` gives while
    exploring, with one difference. The same class checks run, the weapon joins the member's wielded items beside the
    ones already there, and a magic item's worn effects attach. The difference is that readying puts what the item
    would displace or conflict with back in the pack first, in the same action, as `UnequipItem` would, where
    `EquipItem` would refuse or displace it: readying a two-handed weapon puts the shield away, and readying a shield
    puts away the shield already worn and then every wielded two-handed weapon. An item that can't come off, such as
    one whose curse has been revealed, makes the session refuse the readying, and nothing changes.

    In an encounter with the flag on, the round passes as it does for a [`UseItem`][osrlib.crawl.commands.UseItem]:
    the monsters act on their reaction to the party, as for a [`Wait`][osrlib.crawl.commands.Wait], and the
    round advances a dungeon chase or stops a wilderness flight. With the flag off, no round passes.
    Readying draws no dice.

    With the flag off, the command is also legal in these places:

    - Between the rounds of an abstract battle, for a member in
      [`EncounterView.declarers`][osrlib.crawl.views.EncounterView.declarers]. The member then declares any action
      for the round, such as an attack with the weapon just readied. The command gets the rejections a `ready_item`
      declaration from the member gets, each with the member's id as `character`, except that a confused member is
      refused, because a free readying can't come before the round's saving throw against the confusion.
    - During a tactical battle, for a member in [`TacticalView.acting`][osrlib.crawl.views.TacticalView.acting]: a
      round is open, the member's side is acting, the member hasn't taken their action or ended their turn, and under
      [`Ruleset.tactical_side_turns`][osrlib.core.ruleset.Ruleset.tactical_side_turns] `"combatants"` no other member
      is partway through a turn. The member keeps their action and their movement, and readying doesn't end the
      turn, change the phase, or start the turn. So a member can ready a shield before shooting, but not after.

    [`EncounterView.ready_items`][osrlib.crawl.views.EncounterView.ready_items] lists, for each member, every weapon
    and shield in the pack with the rejections the session would give the readying now and the items it would put
    away, from the same check the command makes.

    Modes:
        `encounter`. With [`Ruleset.readying_takes_action`][osrlib.core.ruleset.Ruleset.readying_takes_action] off,
        battle and tactical too. The class's allowed modes leave those two out, because the default ruleset refuses
        the command there.

    Rejections:
        - `session.command.wrong_mode` - no encounter is open, a battle is underway and readying takes the member's
          action, or the session has ended.
        - `session.command.unknown_member` - `character_id` matches no party member, in an encounter or an abstract
          battle.
        - `session.command.member_incapacitated` - the member can't act, in an encounter or an abstract battle.
        - `session.command.member_confused` - the member is confused and can't be told to act. In a tactical battle, a
          confused member who made the round's saving throw can ready.
        - `session.command.member_afraid` - the member is afraid and fleeing, in an encounter.
        - `battle.declaration.member_afraid` - the member is afraid and fleeing, in a battle.
        - `session.command.member_deserting` - the member is a retainer who is deserting while a player character
          stands, in an encounter.
        - `battle.declaration.member_deserting` - the member is a retainer who is deserting while a player character
          stands, in a battle.
        - `tactical.round.not_open` - no round of the tactical battle is open.
        - `tactical.actor.unknown`, `tactical.actor.monster`, `tactical.actor.cannot_act`,
          `tactical.actor.left_field`, `tactical.actor.waiting`, `tactical.actor.not_on_field` - on a grid, the id
          names nobody, a monster, a member who can't act, or a member who isn't on the battlefield.
        - `tactical.turn.finished` - on a grid, the member has taken their action or ended their turn this round.
        - `tactical.turn.not_yours` - on a grid, it isn't the member's turn.
        - `exploration.item.not_carried` - nothing by that id is in the member's pack. An item the member already
          has equipped isn't in the pack.
        - `items.equip.not_equippable` - potions, scrolls, ammunition, and gear with no combat use can't be
          equipped.
        - `items.ready.not_weapon_or_shield` - the item is one that `EquipItem` equips but that isn't a weapon, gear
          with a combat use, or a shield: armour, a ring, a wand, a rod, or a miscellaneous magic item.
        - `items.equip.shield_forbidden`, `items.equip.weapon_not_allowed`, `items.equip.weapon_forbidden` - the
          member's class may not use it. An unidentified magic staff gets the answer for a mundane staff, as it does
          from `EquipItem`. A readying never gets `items.equip.two_handed_with_shield`, because it puts the
          conflicting items away.
        - `items.curse.stuck` - an item the readying has to put away is cursed, and its curse has been revealed. A
          curse that hasn't been revealed doesn't stop the item going back to the pack, as it doesn't stop an
          `UnequipItem`.

        A refused command takes no draw, spends no time, and changes nothing.

    Events:
        An [`EffectReleasedEvent`][osrlib.core.events.EffectReleasedEvent] for each worn effect of an item put away,
        an [`EffectAttachedEvent`][osrlib.core.events.EffectAttachedEvent] for each worn effect of the readied item,
        then an [`ItemReadiedEvent`][osrlib.crawl.events.ItemReadiedEvent]. When the readying takes the encounter
        round, the round's events follow. During a dungeon chase, a [`PursuitEvent`][osrlib.crawl.events.PursuitEvent]
        reports that round.

    Examples:
        ```python
        from osrlib.crawl.commands import ReadyItem

        command = ReadyItem(character_id="character-0001", item_id="short_bow")
        print(command.command_type, command.model_dump(mode="json")["item_id"])
        # ready_item short_bow
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.ENCOUNTER})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    @classmethod
    def allowed_modes_under(cls, ruleset: Ruleset) -> frozenset[SessionMode]:
        """`encounter`, and with `readying_takes_action` off `battle` and `tactical` too, where readying is free."""
        if ruleset.readying_takes_action:
            return cls.allowed_modes
        return cls.allowed_modes | {SessionMode.BATTLE, SessionMode.TACTICAL}

    command_type: Literal["ready_item"] = "ready_item"
    character_id: str
    """The member who readies the item, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. What they may wield
    depends on their class."""
    item_id: str
    """What to ready, which has to be in this member's pack. Name it as for
    [`EquipItem.item_id`][osrlib.crawl.commands.EquipItem.item_id]: a magic item by its per-instance id, and a mundane
    item by its catalog id. A mundane id readies the member's stack of that item, as `EquipItem` equips it."""


class BattleDeclaration(_Model):
    """One party member's declared action for a battle round.

    You construct these yourself, one for each member who has to declare, and pass them all
    in one [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound].
    [`EncounterView.declarers`][osrlib.crawl.views.EncounterView.declarers] lists the
    members who have to declare this round. To offer only choices the session accepts, read
    these from the same player view:

    - Each group's
      [`front_rank`][osrlib.crawl.views.EncounterGroupView.front_rank], the members who can
      attack it in melee this round without moving, and its
      [`member_distance_feet`][osrlib.crawl.views.EncounterGroupView.member_distance_feet],
      each member's distance to it.
    - Each member's
      [`encounter_rate_feet`][osrlib.crawl.views.MemberView.encounter_rate_feet], how far
      they can move this round. A member can close on a group and attack it in the same round
      when their distance to it is at most that rate plus 5'. On a hex with
      `combat_mode="tactical"`, that works only against a group that's running or
      has nobody left alive.
    - `immobile` and `reloading` on the encounter view: who can't move, and who can't fire a
      reloading weapon this round.
    - Each group's [`members`][osrlib.crawl.views.EncounterGroupView.members], the individual
      monster or NPC ids and their coarse statuses. Use an `"alive"` entry's id to select a
      creature for a single-target or `up_to_n` spell or scroll, and a `"defeated"` entry's id
      to strike a fallen creature, as
      [`targets`][osrlib.crawl.commands.BattleDeclaration.targets] describes.
    - [`advance_feet`][osrlib.crawl.views.EncounterView.advance_feet] on the encounter view,
      how far each member stands forward of the party line. Two members reach each other when their advances
      differ by 5' or less. A member needs to reach another to hand them an item, to give them a
      potion to drink, or to touch them with a staff of healing or a touch spell, like *cure
      light wounds*.

    To check one member's choice against the choices already made for the round, call
    [`preview_battle_round`][osrlib.crawl.battle.preview_battle_round] with them. To check
    every target of each choice on a member's menu in the same call, pass the choices in its
    `candidates` argument, each a [`BattleCandidate`][osrlib.crawl.battle.BattleCandidate]
    with the target ids to try.

    `action` decides which other fields apply. Leave the others at their defaults.

    - `attack` uses `target_group_id` and, optionally, `weapon_id`, `move`, and `back_stab`.
      With no `weapon_id`, the member attacks with the wielded weapon that suits the attack,
      or with bare hands when they wield none. Set `move="close"` to close on the group first
      and attack it in the same round. Set `back_stab` for a thief's melee attack in the free
      round the party gets when it surprises the monsters, or from hiding after a `hide`. Name
      one creature of the group in `targets` to choose which one the blow lands on, a fallen one
      included, as [`targets`][osrlib.crawl.commands.BattleDeclaration.targets] describes.
    - `cast` uses `spell_id`, `spell_mode`, `reversed`, and `targets`. `spell_id` is a spell
      id, like `"sleep"`. `spell_mode` is the key of one of the spell's modes, and `reversed`
      picks the spell's reversed form. A caster can't move in the round they cast, so leave
      `move` at `None`.
    - `move` uses the `move` field, which is `close`, `fighting_withdrawal`, or `retreat`. A
      `close` moves this member toward the group in `target_group_id`, and nobody else. A
      `fighting_withdrawal` backs this member away slowly, facing the monsters, and a
      `retreat` turns and runs. When every member in `declarers` makes the same
      `fighting_withdrawal` or `retreat`, it's a formation move instead: the whole party moves
      as one body, and every group's distance changes.
    - `use_item` uses `item_id`. The member drinks a potion, reads a scroll, uses a wand,
      staff, or rod, or throws a splash weapon, like a flask of oil, at `target_group_id`. The
      staves of power, striking, and wizardry strike the group in `target_group_id` for a
      charge, and a strike is a melee attack, so only a member in the group's `front_rank` can
      strike with one. A staff is slow, so the strike comes after both sides' blocks, as an
      `attack` with the staff does, and it spends the charge then. A strike can name a living monster
      within melee reach in `targets`, on the terms of an `attack` that names one, and a
      strike that names a fallen creature is refused with `battle.declaration.unknown_target` and the
      reason `"fallen"`. A use of the staff of power
      or wizardry with no `target_group_id` is one of their other powers instead, like the cone
      of cold: it spends a charge, and its `ItemUsedEvent` has the staff's text in `manual` for
      the referee to rule on. The staff of
      striking has no other power, so the session refuses a use of it with no `target_group_id`,
      and the code is `battle.declaration.unknown_group`. To swing a staff without spending a
      charge, declare an `attack` with it. To give a potion to another member to drink, or to
      touch another member with a staff of healing, name that member as the one id in
      `targets`. The two members have to reach each other once the round's moves are made. It's
      the action of the member who carries the item, and the potion's effect lands on the
      drinker. A scroll read uses `spell_id`, `spell_mode`, `reversed`, and `targets`, or `target_group_id`
      for a group-targeted spell, on the same terms as a `cast`, except that the reader chooses the reversed form
      when reading, from an arcane scroll or a divine one. The session ignores `reversed` for any other item.
    - `give_item` uses `item_id` and `targets`. The member hands one item, or one unit of a
      stack, to the member named as the one id in `targets`. It's the giver's action for the
      round, and it resolves in the party's magic phase with the round's other item uses. The
      session checks it as [`GiveItems`][osrlib.crawl.commands.GiveItems] is checked, and the
      two members have to reach each other once the round's moves are made. The session refuses
      the `GiveItems` command in a battle.
    - `wake` uses `targets`. The member shakes awake the member named as the one id in `targets`, whom a *sleep*
      spell put to sleep. It's the waker's action for the round, and it resolves in the party's magic phase with
      the round's item uses. The session checks it as [`WakeMember`][osrlib.crawl.commands.WakeMember] is
      checked, and the two members have to reach each other once the round's moves are made, as for a
      `give_item`. The session refuses the `WakeMember` command in a battle.
    - `ready_item` uses `item_id`. The member readies a weapon, gear with a combat use, or a shield from their pack,
      as [`ReadyItem`][osrlib.crawl.commands.ReadyItem] does in an encounter, putting the shield away for a
      two-handed weapon, or the shield already worn and every wielded two-handed weapon away for a shield. It's the
      member's action for the
      round, and it resolves in the party's magic phase with the round's other item uses, so the member attacks with
      the weapon from the next round. The session checks it as it checks `ReadyItem`, and the item's own checks
      don't depend on where anyone stands.
      [`EncounterView.ready_items`][osrlib.crawl.views.EncounterView.ready_items] gives what the round would refuse
      for each item in each declarer's pack, and what each readying would put away. With
      [`Ruleset.readying_takes_action`][osrlib.core.ruleset.Ruleset.readying_takes_action] off, as
      [`EncounterView.readying_takes_action`][osrlib.crawl.views.EncounterView.readying_takes_action] shows, send a
      `ReadyItem` between rounds instead to ready for free, and declare any action for the round. The declaration
      stays legal then and still takes the member's action, and `ready_items` judges the command.
    - `turn_undead` uses nothing else. It reaches every living monster in the groups that
      haven't fled when it resolves. Turning resolves with the spells in the round. A hit
      can't disrupt it, because it's a class ability, not a spell.
      [`EncounterView.turn_undead_rejections`][osrlib.crawl.views.EncounterView.turn_undead_rejections]
      gives what the round would refuse for it, for each declarer.
    - `hide` uses nothing else. A thief tries to hide in shadows, which takes their action for
      the round. The member is then hiding until the attempt ends, and a hiding member can
      back-stab without a place in the front rank, as
      [`back_stab`][osrlib.crawl.commands.BattleDeclaration.back_stab] describes.
      [`EncounterView.can_hide`][osrlib.crawl.views.EncounterView.can_hide] lists the members who
      can hide this round.
    - `hold` does nothing. A member with no legal action declares it, because every member
      in `declarers` needs a declaration.

    Only `attack` and `move` take a `move`. The session refuses a `cast` that sets one with
    `battle.declaration.cast_cannot_move`, and a `turn_undead`, `use_item`, `give_item`, `wake`, `ready_item`,
    `hide`, or `hold` that sets one with `battle.declaration.move_not_combinable`.

    A member who is afraid, as [`MemberView.conditions`][osrlib.crawl.views.MemberView.conditions] shows, flees: the
    OSE SRD's *cause fear* makes its target "flee for the duration", and a wand of fear's creatures "flee from the
    wielder of the wand at maximum speed". The only declaration the session accepts from them is a `move` with
    `move="retreat"`, or a `hold` when they can't move, as a member caught in a *web* can't. Any other declaration
    gets `battle.declaration.member_afraid`. When every other declarer retreats too, the party retreats as a
    formation and the battle ends in flight. Otherwise the frightened member falls back alone each round.

    While a player character stands, a retainer who is deserting, as
    [`RetainerView.deserting`][osrlib.crawl.views.RetainerView.deserting] shows, flees too: the SRD says a retainer who
    fails a loyalty check in peril "will likely flee". The session accepts the same two declarations from them, whoever
    sends the round, and refuses any other with `battle.declaration.member_deserting`. A deserter who is also afraid
    gets the fear's code. While every player character is dead or turned to stone, a deserter fights as any other member
    does.

    `gaze_defense` goes with any action. It guards the member against a petrifying gaze, like
    a basilisk's or a medusa's, for this round only. Its values are `avert_eyes` and `mirror`.

    For a fight that opens and runs with declared attacks until it ends, see the
    [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] example.
    """

    model_config = ConfigDict(frozen=True)

    character_id: str
    """Whose declaration this is, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]. It has to be one of the ids in
    [`EncounterView.declarers`][osrlib.crawl.views.EncounterView.declarers], and each of those
    members needs a separate declaration in the same round."""
    action: Literal[
        "attack", "cast", "turn_undead", "move", "use_item", "give_item", "hide", "hold", "wake", "ready_item"
    ]
    """What this member does. `attack` strikes or shoots at a group, after a `close` when the
    declaration sets one, `cast` casts a spell, `turn_undead` presents a holy symbol, `move` moves
    the member toward the monsters or away from them, `use_item` uses a magic item or throws an
    item, `give_item` hands an item to another member, `wake` shakes awake a member a *sleep* spell put
    to sleep, `ready_item` readies a weapon or a shield from the member's pack, `hide` has a thief try to hide in
    shadows,
    and `hold` does nothing. This field determines which other fields apply, and `hide` and `hold`
    need none of them.

    A `hide` is open to a member whose class has thief skills, as the thief's does, and who doesn't
    stand in the party's front rank: the first row of the ranks toward any group that hasn't fled
    and has a living member. The session judges that where the members will stand once the round's
    declared moves are made, as it judges a melee attack. It refuses a `hide` by a member whose
    class has no thief skills with `battle.declaration.hide_not_a_thief`, a `hide` by a member
    weakened by *raise dead* with `session.command.member_weakened`, and a `hide` from the
    front rank with `battle.declaration.hide_in_front_rank`, in that order, after the back-stab
    checks and the check of `move`. Each has the member's id as its `character` param.

    The hide resolves in the party's movement step, after the members' moves, in marching order
    whatever order the declarations came in. A member who can't act or is confused when the step
    comes doesn't hide, and the session draws nothing for them. Otherwise the session rolls the
    member's hide in shadows skill, which only the referee sees, in a
    [`DetectionRolledEvent`][osrlib.crawl.events.DetectionRolledEvent] of kind `"hide_in_shadows"`.
    This roll, and the move silently roll of a back-stab from hiding, draw from the combat stream,
    [`COMBAT_STREAM`][osrlib.core.combat.COMBAT_STREAM], with the rest of the round's resolution, so
    a battle replays from its own streams. A session's thief checks outside a battle, like
    [`PickLock`][osrlib.crawl.commands.PickLock], draw from the exploration stream instead. The
    players see a
    [`HideAttemptedEvent`][osrlib.crawl.events.HideAttemptedEvent], which doesn't say whether the
    roll passed. The member is then hiding, as
    [`EncounterView.hiding`][osrlib.crawl.views.EncounterView.hiding] shows, until the attempt ends.
    A `hide` by a member who is already hiding replaces the attempt with a new roll, and a member
    can hide again in a later round after an attempt has ended.

    Hiding is a battle declaration only. A thief can't enter a battle already hiding, because
    nothing outside a battle makes a member hide, and every battle starts with nobody hiding. The
    back-stab in the party's free round after it surprises the monsters needs no `hide`."""
    target_group_id: str | None = None
    """Which monster group the action is aimed at, by
    [`EncounterGroupView.id`][osrlib.crawl.views.EncounterGroupView.id] from
    [`EncounterView.groups`][osrlib.crawl.views.EncounterView.groups].

    These declarations need it: an `attack`, a `close`, a thrown item, and a wand, staff, or rod
    that strikes or covers an area. A use of the staff of power or wizardry without it is one of the
    staff's other powers, not a strike. An area spell aimed at a group isn't placed at a point,
    because an abstract battle has no positions inside a group. It covers the group's living members
    in the order they were spawned. In a dungeon the formation width limits how many fit across the area.
    On a hex each five feet across the area covers one creature, whatever the party's formation. An area
    that deals damage also covers each of the group's fallen creatures that the damage still counts
    against, such as a troll's body under a *fire ball*, and never an ordinary corpse.

    A `cast` or a scroll read of a spell whose area covers creatures, such as *protection from evil
    10' radius*, *bless*, or *fire ball*, can leave this field unset to centre the area on the party.
    The centre is the one member named in `targets`, or the caster when `targets` is empty, and the
    spell's range is checked against the caster's distance to that member. A spell whose area is
    the caster's own, such as *protection from evil 10' radius*, whose range is "10’ around the
    caster", is always centred on the caster, and the session refuses another member's id with
    `battle.declaration.area_around_caster`. In a dungeon use the rows that
    [`EncounterView.ranks`][osrlib.crawl.views.EncounterView.ranks] lists. On a hex count rows as wide as
    the area. The area reaches each living member whose row lies within half the area's extent of
    the centre's row, a sphere's radius or half a square's side. The
    rows count as 10' apart, as a cell is deep, and a row that stands farther back starts at its
    own distance. So a 10' radius centred on a member in the second row of a 10' corridor reaches
    the first three rows, and one centred on the third row reaches the second and third. An area
    aimed at a group covers `ceil(span / 10)` rows from the front instead, so the same radius covers
    two rows there.

    Which creatures in its reach the area covers comes from the spell's page, as the usage's
    `area_scope` param states it:

    - `"allies"`, such as *protection from evil 10' radius*'s "the caster and all allies within
      10’": the members it reaches. *Bless* says "Allies ... who are not yet in melee", so it
      leaves out a member in the front rank of a group within 5'.
    - `"all"`, such as *resist cold*'s "All creatures within range" or *fire ball*'s "Creatures
      caught in the fire ball": the members it reaches and, under the ruleset's
      [`aoe_friendly_fire`][osrlib.core.ruleset.Ruleset.aoe_friendly_fire], the monsters of a
      group's front rank that fight a member it reaches, when they stand within its reach, 5'
      beyond that member. So a *fire ball* centred on the party burns the members it covers.
    - `"enemies"`, such as *blight*'s "enemies within a 20’ square area": only those monsters.

    An area aimed at a group reads the same scope. An `"allies"` usage has nobody to help there,
    so the session refuses it at a group with `battle.declaration.area_for_allies`, and you centre
    it on the party instead. An `"enemies"` usage takes the group's monsters and no member, and an
    `"all"` usage takes the group's monsters and, under `aoe_friendly_fire`, the members in melee
    with it, as above. The session refuses more than one id in `targets` with `magic.cast.target_count`, and an id that
    isn't a living party member with `magic.cast.unknown_target`. To learn which centres the session
    accepts, judge the cast in [`preview_battle_round`][osrlib.crawl.battle.preview_battle_round]
    with a [`BattleCandidate`][osrlib.crawl.battle.BattleCandidate] whose `target_field` is
    `"targets"`, at the member ids, and with one whose `target_field` is `"target_group_id"`, at the
    group ids.

    Some spell modes affect a total number of Hit Dice, like *sleep*'s. Their targeting mode is
    `hd_budget`. A `cast` in such a mode can set either this field or `targets`. With this field,
    the session collects the group's living members in spawn order. When the mode also has an
    area, like *death spell*'s 60' cube, it collects only the members inside the area, as for any
    area spell. The spell then spends its Hit Dice budget on the members it collected, fewest Hit
    Dice first.

    The session refuses a group that isn't in the encounter, or one whose
    [`EncounterGroupView.fled`][osrlib.crawl.views.EncounterGroupView.fled] is true, with
    `battle.declaration.unknown_group`."""
    weapon_id: str | None = None
    """Which wielded weapon to attack with, or `None` to have the session choose one.

    Name a mundane weapon by its catalog id, or a magic weapon by its per-instance id. The weapon
    has to be equipped already, so equip it with [`EquipItem`][osrlib.crawl.commands.EquipItem]
    before the fight, or ready it from the pack with a `ready_item` declaration in an earlier
    round, or with a [`ReadyItem`][osrlib.crawl.commands.ReadyItem] between rounds when readying is
    free. The session refuses a weapon that's only carried with
    `battle.declaration.weapon_not_wielded`, and a wielded magic item with no weapon stats, like a
    wand, with `battle.declaration.item_unusable`. Every magic staff is a staff, so a member who
    wields one can attack with it. A torch burning on the member is in their hand, so `"torch"`
    names it even when no unlit torch is left, and a blow with it is fire. Whether the attack is
    melee or missile depends on the weapon's qualities and the group's distance.

    A weapon the member throws leaves their hand for the rest of the battle. The member recovers it if
    the party holds the field. If the party flees, the weapon stays in the pile where the battle took place.

    With `None`, the member attacks with the wielded weapon that suits the attack. The member's
    distance to the group decides the attack: melee at 5' or less, and missile beyond 5'. It's the
    distance when the session accepts the round, after the member's own `close` when the
    declaration sets one. So a member who closes into reach with a dagger strikes with it, and a
    member who stays 20' away throws it. The session chooses the weapon this way:

    - It looks through the member's wielded items in the order they were equipped. It takes the
      first one with the `melee` quality for a melee attack, or the `missile` quality for a
      missile attack.
    - A real weapon comes before an improvised one, whatever order they were equipped in. An
      improvised weapon is a gear item, like a torch, that has the `melee` quality. So a member
      who lit a torch and then drew a sword swings the sword. The torch counts only when nothing
      else suits the attack. A burning torch counts as wielded when the member lit it from a stack
      they wield, so a member who wields one torch and lights it still swings it, and so does a
      member it was handed to burning. A torch lit from the pack counts only when the declaration
      names it. The view shows which: the torch's light in
      [`PlayerView.effects`][osrlib.crawl.views.PlayerView.effects] has `light_source` `"torch"`,
      and its [`in_hand`][osrlib.crawl.views.MemberEffectView.in_hand] is true when a default
      attack swings it.
    - For a missile attack, a weapon that fires ammunition, such as a bow, counts only while the
      member carries plain ammunition it fires, so a member with a dagger and a bow with no arrows
      throws the dagger. When no missile weapon has ammunition, they all count, and the session
      refuses the round with `battle.declaration.no_ammunition`.
    - For a missile attack, it takes the first weapon whose long range reaches the group. When
      none reaches, it takes the first missile weapon, and the session refuses the round with
      `combat.attack.out_of_range` before any of it resolves.
    - A splash weapon, like a flask of oil or a vial of holy water, never counts, because a
      `use_item` declaration throws it. A wand, or another magic item with no base weapon, has
      no weapon stats, so it never counts either.
    - A member with no weapon that suits the attack strikes unarmed.

    The session makes this choice once, when it accepts the round. The attack resolves with that
    weapon even when the distance changes before the attack resolves. The attack's
    [`AttackRolledEvent`][osrlib.core.events.AttackRolledEvent] reports the choice in
    `attack_name`: the weapon's name, `"improvised"` for a gear item like a torch, or
    `"unarmed"`."""
    ammunition_id: str | None = None
    """The ammunition an `attack` shoots: an enchanted stack's instance id, like `"magic-item-0003"` for arrows +1, or
    the catalog id of plain ammunition the member carries, like `"silver_tipped_arrow"`. `None` shoots plain
    ammunition.

    A shot from a bow, a crossbow, or a sling, or from a magic weapon whose mundane weapon is one of them, fires one
    unit of ammunition and uses it up. A weapon fires the ammunition whose `fired_by` lists it: a short bow or a long
    bow fires arrows and silver tipped arrows, a crossbow fires crossbow bolts, and a sling fires sling stones. Thrown
    weapons, such as a dagger or a javelin, fire nothing. Each ammunition entry in the player view's
    [`MemberView.inventory`][osrlib.crawl.views.MemberView.inventory] lists the weapons that fire it in `fired_by`,
    and each enchanted weapon entry has its mundane weapon's id in `base_item_id`.

    With `None`, the shot fires the first stack in the member's carried items of plain ammunition, with the
    `standard` material, that the weapon fires. It never fires silver tipped arrows or an enchanted stack, so the
    member spends those only by naming them here. A catalog id fires from the first stack with that id. With no
    `weapon_id`, the member shoots with the first wielded weapon that fires the named ammunition and whose long range
    reaches the group, or the first one that fires it when none reaches.

    A silver tipped arrow's shot counts as a silver weapon, so it harms a werewolf. An enchanted stack's shot takes the
    stack's bonus on top of the weapon's, so a bow +1 firing arrows +2 adds 3 to the attack roll and 3 to the damage,
    and it counts as a magic weapon against a creature that only magic harms.

    Each shot uses up one unit, whether it hits or misses, and a shot that only destroys a *mirror image* or strikes a
    fallen creature uses one too. A shot that fizzles uses none. When the last unit is fired, the stack leaves the
    member's inventory, and fired ammunition is never recovered. A named stack with no unit left for a shot leaves a
    shot with plain ammunition, so under *haste* the second shot can fire a plain arrow after the first fires the last
    enchanted one. A shot that has no unit left to fire when it comes up fizzles with `battle.missile.fizzled` and the
    reason `battle.declaration.no_ammunition`, and a second shot under *haste* with nothing left to fire isn't made.
    The first attack roll of a shot with an enchanted stack identifies it, as it identifies a magic weapon. A shot at a
    fallen creature makes no attack roll, so it doesn't identify the stack, and an unidentified stack adds nothing to
    its damage.

    The session refuses the declaration when:

    - The action isn't `attack`, with `battle.declaration.ammunition_not_attack`.
    - The member doesn't carry the ammunition: no magic item they have has this instance id, and no mundane item they
      carry has this catalog id, with `battle.declaration.ammunition_not_carried`.
    - The item isn't ammunition, with `battle.declaration.not_ammunition`.
    - The attack isn't a missile shot, such as a sword's blow or a dagger within 5', with
      `combat.attack.no_launcher`.
    - The weapon doesn't fire the ammunition, such as a crossbow with arrows, with `combat.attack.wrong_ammunition`.
    - The stack has no units left, with `combat.attack.ammunition_spent`.
    - The field is `None`, the shot is from a weapon that fires ammunition, and the member carries no plain ammunition
      that the weapon fires, with `battle.declaration.no_ammunition`. A member who carries only silver tipped or
      enchanted ammunition gets it too, until the declaration names a stack.

    None of these refusals depends on an enchanted stack's bonus, so they never tell one unidentified stack from
    another."""
    spell_id: str | None = None
    """For `cast`, send the full spell ID from
    [`MemberView.memorized_spells`][osrlib.crawl.views.MemberView.memorized_spells], including any
    `@<key>/` prefix. Omitting the ID gives `battle.declaration.missing_spell`.
    For `use_item`, choose a spell from the scroll's entry in
    [`MemberView.inventory`][osrlib.crawl.views.MemberView.inventory] or leave `None` to read
    the first spell left."""
    spell_mode: str | None = None
    """Which of the spell's usages to cast, by that usage's
    [`SpellMode.key`][osrlib.core.spells.SpellMode]. A `cast` declaration has to name one, or
    the session refuses it with `battle.declaration.missing_spell`. A scroll read can leave it `None` to
    take the spell's first usage."""
    reversed: bool = False
    """Cast the reversed form of the spell, on the same terms as
    [`CastSpell.reversed`][osrlib.crawl.commands.CastSpell.reversed]: an arcane caster needs a
    reversed copy memorized, and a divine caster chooses the form here. A `use_item` that reads a spell scroll
    reads its spell reversed, on the terms of [`UseItem.reversed`][osrlib.crawl.commands.UseItem.reversed]."""
    targets: tuple[str, ...] = ()
    """The spell or scroll's targets: party member ids from
    [`PlayerView.party`][osrlib.crawl.views.PlayerView.party], enemy ids from
    [`EncounterGroupView.members`][osrlib.crawl.views.EncounterGroupView.members], or, for a
    spell that affects a place, a cell reference like
    `cell:crypt:1:3,4` that [`cell_ref`][osrlib.crawl.dungeon.cell_ref] builds. For a spell whose
    area covers creatures, leave it empty and set `target_group_id` to aim the area at a group, or
    leave `target_group_id` unset and give at most one member id, the centre of an area on the party,
    as [`target_group_id`][osrlib.crawl.commands.BattleDeclaration.target_group_id] describes.

    An enemy must be a living monster or NPC in a current encounter group that hasn't fled.
    An unknown id, an enemy outside the current groups, a dead enemy, or an enemy in a fled
    group gets `magic.cast.unknown_target`, whose `target` param is the id you supplied.
    Refresh the player view and choose an `"alive"` member. A running group remains targetable
    until it leaves. A refused round changes no state, draws no randomness, and spends no time.
    A cell reference has to name a cell of the level the party stands on, or the session refuses
    it with `magic.cast.unknown_target`, as it does a reference that doesn't parse. Party member
    and cell targets otherwise retain the spell mode's existing checks.

    For a mode that affects a total number of Hit Dice (`hd_budget`), you can leave this empty
    and set `target_group_id` instead. The session then collects the targets from the group, as
    [`target_group_id`][osrlib.crawl.commands.BattleDeclaration.target_group_id] describes. When
    you set both fields, the session uses this one.

    The session refuses an invisible target with `battle.declaration.invisible_target`, except the
    caster, who can name themself while invisible. It checks
    a spell's range against the distance from the caster to each target: to the group of a
    targeted monster, or to a targeted member, where that member stands once the round's moves
    are made. A touch spell, like *cure light wounds*, reaches 5', so the session refuses it at a
    member who moves away from the caster this round with `magic.cast.out_of_range`. A touch
    spell on a monster follows the rule for melee, because the OSE SRD's touch needs a melee
    attack roll. The caster has to stand in the party's front rank toward the monster's group, or
    the session refuses the cast with `battle.declaration.not_in_front_rank`. The monster has to
    be within melee reach. Each group presents its own first living members, up to
    [`EncounterView.formation_width`][osrlib.crawl.views.EncounterView.formation_width]. On a hex the
    party can also reach every enemy with a place to strike it. For a monster beyond that reach,
    the game refuses the cast with `combat.attack.out_of_reach`.
    The `target` parameter is the monster's id.

    An `attack` or a thrown flask can name one creature of the group in `target_group_id` here,
    from the group's [`members`][osrlib.crawl.views.EncounterGroupView.members], to choose what the
    blow lands on. Leave the field empty and the blow strikes the group's first living monster the
    member can see in its reachable rank, as it always has.

    - An `"alive"` entry is the target when the member can see it and reach it. A melee blow reaches
      the group's front rank and, on a hex, every enemy with a place to strike the party. A shot or
      a thrown flask reaches any member of the group at the group's range. The entry's
      [`helpless`][osrlib.crawl.views.EncounterMemberView.helpless] says when the players can see
      that it's asleep, paralysed, or turned to stone, and a melee blow at such a creature hits
      without a roll. A thief's back-stab, in the free round or from hiding, can name one too. When
      the blow comes up and the creature has died, left the group, turned invisible, or, for a
      melee blow, moved out of reach, the blow goes to the first living, visible monster of the
      front rank, as a blow that names nobody does, because the SRD's Combat page says "Other
      actions need not be declared". The `AttackRolledEvent` names the monster actually struck.
      The blow fizzles only when the group has no such monster either. A second blow under *haste*
      chooses the same way.
    - A `"defeated"` entry is a fallen creature. In a battle that is still running, the blow or
      the flask strikes that body, whether or not the creature can get back up, so a party can burn
      a fallen troll with oil or a torch before it rises. A battle ends when no group that hasn't
      fled has a living monster, and then a fallen troll stays dead. The blow makes no attack roll,
      and a [`FallenStruckEvent`][osrlib.crawl.events.FallenStruckEvent] reports it in place of an
      `AttackRolledEvent`, followed by the damage. It takes the weapon's reach and range checks, and
      a melee blow needs the member in the party's front rank toward the group. It identifies no
      magic weapon, and an unidentified one strikes as the mundane weapon underneath. A flask burns
      the body on the throw, and again at the end of the next round when the creature regenerates and the
      flask's element is one its regeneration can't heal, as fire is for a troll. A `damage` spell, such as
      *magic missile* or the reversed *cure light wounds*, can name a fallen creature too, with no
      attack roll and no saving throw, and any other spell is refused one with
      `magic.cast.unknown_target`, as before.

    The session refuses an `attack` or a flask with `battle.declaration.unknown_target`, whose
    `reason` param is `"count"` for more than one id, `"not_in_group"` for an id that isn't a
    creature of the group, `"back_stab"` for a back-stab at a fallen creature, and `"out_of_reach"`
    for a melee blow at a living creature beyond melee reach. An invisible living
    creature gets `battle.declaration.invisible_target`, as a spell aimed at it does. To learn which
    creatures a member can strike, judge the attack in
    [`preview_battle_round`][osrlib.crawl.battle.preview_battle_round] with a
    [`BattleCandidate`][osrlib.crawl.battle.BattleCandidate] whose `target_field` is `"targets"`, at
    the ids of the group's members.

    Three other declarations read one id from this field. The session refuses a declaration of
    one of them with any other number of ids with `battle.declaration.target_count`, whose
    `expected` param is 1 and whose `supplied` param is the number of ids you gave. A potion
    and a staff of healing take an empty field as the member who uses them, and a `give_item`
    needs exactly one id.

    - For a `use_item` of a potion, it's the id of the member who drinks it. Leave it empty, or
      give the carrier's id, and the carrier drinks. The session refuses an id that isn't a party
      member's with `items.use.target_not_allowed`, a member who is dead or turned to
      stone with `items.use.target_cannot_drink`, and a member out of reach with
      `battle.declaration.member_out_of_reach`. A member who is asleep or paralysed can be given
      a potion to drink.
    - For a `use_item` of a staff of healing, it's the id of the creature the staff touches.
      Leave it empty, and the member using it is healed. The session refuses an id that matches no
      creature with `items.use.unknown_target`, a creature that's dead or turned to stone with
      `items.use.target_cannot_be_healed`, another creature that's invisible with
      `items.use.invisible_target`, a creature the staff already healed today with
      `items.use.target_healed_today`, and another member out of reach with
      `battle.declaration.member_out_of_reach`. A monster's group has to stand within 5' of the
      member, or the use gets `combat.attack.out_of_reach`. A touch on a monster then follows the
      rule for melee, as a touch spell's does.
    - For a `give_item`, it's the id of the member who takes the item. The session refuses the giver with
      `exploration.give.same_member`, an id that isn't a party member's with
      `session.command.unknown_member`, a member who can't act with
      `session.command.member_incapacitated`, and a member out of reach with
      `battle.declaration.member_out_of_reach`.
    - For a `wake`, it's the id of the sleeping member. The session refuses an id that isn't a party member's with
      `session.command.unknown_member`, and a sleeper with the refusals of
      [`WakeMember`][osrlib.crawl.commands.WakeMember]: `party.member.dead`, `exploration.wake.target_petrified`,
      `exploration.wake.not_asleep`, and `exploration.wake.not_enchanted`. Then it refuses a sleeper out of reach
      with `battle.declaration.member_out_of_reach`.

    `battle.declaration.member_out_of_reach` and `battle.declaration.target_count` have the
    declaring member's id as their `character` param. The first has the named member's id as
    `target`, and so do a `give_item`'s or a `wake`'s `session.command.unknown_member`, a `give_item`'s
    `session.command.member_incapacitated`, and a `wake`'s refusals of the sleeper."""
    move: Literal["close", "fighting_withdrawal", "retreat"] | None = None
    """Which movement this member makes this round, with a `move` action or, for `close` only, with an
    `attack`.

    In an abstract battle, each group stands at a distance from the party
    line, where the party stood when the encounter opened. Each member stands at an advance forward
    of that line, in [`EncounterView.advance_feet`][osrlib.crawl.views.EncounterView.advance_feet],
    and starts the battle on it. A member's distance to a group is the group's distance minus their
    advance. A member moves at their own encounter movement rate,
    [`MemberView.encounter_rate_feet`][osrlib.crawl.views.MemberView.encounter_rate_feet]: a third of
    their movement rate after encumbrance, doubled by *haste* on that member.

    `close` moves this member toward `target_group_id` at their rate, and nobody else. The member
    stops 5' from that group, and stops sooner rather than come within 5' of another group that's
    still in the fight. A member already within 5' of the group doesn't move. On a hex with
    `combat_mode="tactical"`, the member stops 120' from a group that will fight, because the battle
    moves to the grid there. The 5' stop still applies to a group that's running or has nobody left alive.

    - With a `move` action, the member only moves.
    - With an `attack`, the member moves in the party's movement step and attacks in the missile
      or the melee step of the same round. The session judges the attack as if the move had
      already happened. The member's distance after the move decides whether it's a melee or a
      missile attack, and a melee attack needs the member to be within 5' of the group and in its
      front rank after every move the round declares. A member who can't get that close this round
      gets `combat.attack.out_of_reach`, with that distance as `distance_feet`, and a member who
      gets close but finds no place left in the front rank gets
      `battle.declaration.not_in_front_rank`.

    The monsters can act before the party, and the party's missiles and spells come before its
    melee. A melee attack resolves only if, at the party's melee step, the group still has a living
    monster the member can see, and the member stands in the group's front rank within 5' of it.
    A group that has started to flee is the one exception to the position check. A member who stood
    within 5' of it when the round was accepted still gets the attack, with the bonus against a
    retreating combatant, unless the group runs out of the battle. Otherwise the member makes no
    attack, and the session reports a
    [`DeclarationFizzledEvent`][osrlib.core.events.DeclarationFizzledEvent] at
    `battle.melee.fizzled`, with the group's id as `group_id`. Its `reason` is one of these:

    - `battle.declaration.no_target` when the group has no such monster left, for example
      because the party's archers or casters killed them earlier in the round. The session
      checks this first, so the member gets it whether or not they closed, and wherever they
      stand.
    - `combat.attack.out_of_reach` when the member is farther than 5' from the group, or the
      group ran out of the battle.
    - `battle.declaration.not_in_front_rank` when the member is within 5' but not in its front
      rank.

    `fighting_withdrawal` and `retreat` take a member away from the monsters, with a `move` action.
    A `fighting_withdrawal` backs away at half the member's encounter rate, facing the monsters, and
    a `retreat` turns and runs at the full rate. The member makes no attack that round. Each one is
    either a formation move or a move the member makes alone:

    - When every member in `declarers` declares the same one, it's a formation move: the whole
      party moves as one body. That includes a round with only one declarer. The party moves at the
      encounter rate of its slowest member who stands, halved for a `fighting_withdrawal`, and doubled
      by *haste* when every member who stands has it. A statue doesn't move, so it's left out, as a
      dead member's body is. Every group's
      distance grows by that much, and no member's advance changes, so members who stand apart
      stay apart. A formation `retreat` ends the battle and is an evasion, judged as an
      [`Evade`][osrlib.crawl.commands.Evade] is. On a hex, ignore surprise and roll for escape even if
      the monsters caught the party earlier. A failed roll costs a day of
      [`flight`][osrlib.crawl.encounter.FlightState] in the same command.
      In a dungeon, if no group can and will pursue the retreating party and
      runs at least as fast as it, the party gets away at once: an
      [`EvasionEvent`][osrlib.crawl.events.EvasionEvent] at `encounter.evasion.succeeded` follows
      the `battle.ended.fled`, and the encounter closes with the outcome `"evaded"`. Otherwise the
      session goes back to `encounter` mode
      with a pursuit, which [`PursuitState`][osrlib.crawl.encounter.PursuitState] describes. The
      pursuit's starting gap is the smallest distance from any living member to any group that
      pursues, after the move. So a member who stood forward of the others starts the chase nearest
      the pursuers. Send
      [`Wait`][osrlib.crawl.commands.Wait] to run each round of it, or
      [`EngageBattle`][osrlib.crawl.commands.EngageBattle] to turn and fight.
    - Otherwise, the member moves back alone, and their advance goes down. It can go below zero,
      behind the line, because the way the party came is clear. When that leaves every member the
      monsters can see behind the line, the line moves back to the foremost of them at the end of
      the movement step. Every advance and every group's distance grow by the same amount, so no
      distance between a member and a group changes, as
      [`BattleState.advance_feet`][osrlib.crawl.battle.BattleState.advance_feet] describes. Any
      member can fall back alone, wherever they stand, and nobody else moves. It doesn't end the
      battle, even when it's a `retreat`. Once the member has moved, the members who are now
      nearest each group form its front rank.

    A member who retreats, alone or with the formation, is easier to hit for the whole round,
    whichever side acts first. Attackers get +2 against them and ignore the retreating member's
    shield.

    The session refuses a `move` action with no `move` with `battle.declaration.missing_move`, a
    `close` at a group that isn't in the encounter or has fled with
    `battle.declaration.unknown_group`, and any move by a member in
    [`EncounterView.immobile`][osrlib.crawl.views.EncounterView.immobile] with
    `battle.declaration.cannot_move`. An `attack` takes only `close`, and gets
    `battle.declaration.move_not_combinable` with a `fighting_withdrawal` or a `retreat`. A `cast`
    that sets any move gets `battle.declaration.cast_cannot_move`, because the OSE SRD says "The
    spell caster cannot move and cast a spell in the same round". A `turn_undead`, a `use_item`, a
    `give_item`, a `wake`, a `ready_item`, a `hide`, or a `hold` that sets any move gets
    `battle.declaration.move_not_combinable`. Each
    of these two codes has the member's id as its `character` param. The session checks for them
    after the back-stab checks and before the action's own checks.
    [The adaptations register](https://mmacy.github.io/osrlib-python/adaptations/)
    describes these rules in full."""
    replacement_id: str | None = None
    """A member to trade places with in the marching order, for a `fighting_withdrawal` or a
    `retreat` this member makes alone, by [`MemberView.id`][osrlib.crawl.views.MemberView.id].

    Leave it `None` for every other declaration, a formation move included. A member who falls
    back alone doesn't need to name anyone. Nobody else moves, and the members who are then nearest
    each group form its front rank.

    The trade changes only the marching order. It happens in the party's movement step, right
    after the withdrawing member's move, and a
    [`MemberWithdrewEvent`][osrlib.crawl.events.MemberWithdrewEvent] reports it. Marching order
    decides who stands in front among members at the same distance from a group who got there in
    the same round. So when the withdrawing member steps out of a front rank, naming a member who
    stands at the same distance brings that member to the front. The trade doesn't move the named
    member. A member who stands farther back reaches the front rank only with a `close` of their
    own. The new marching order stays after the battle.

    The named member has to be in
    [`EncounterView.declarers`][osrlib.crawl.views.EncounterView.declarers], can't be the
    withdrawing member, can't be making a `fighting_withdrawal` or a `retreat` of their own, and
    can't already be named by a withdrawing member earlier in marching order. Otherwise the session
    refuses the declaration with `battle.declaration.replacement_unavailable`, with the withdrawing
    member's id as the `character` param and the named id as `replacement`. A declaration in a
    formation move that sets this field gets the same code, because every member is moving.

    The trade happens only when the withdrawing member's move happens, and only while both members
    are alive. A withdrawing member who can no longer move when the movement step comes stays where
    they are, and the two keep their places in the marching order."""
    item_id: str | None = None
    """Which item a `use_item` declaration uses: a magic item's per-instance id for a potion, a
    scroll, a wand, a staff, a rod, or a sword that lights on command, or a mundane item's catalog
    id for a splash weapon thrown at a group, like a flask of oil or a vial of holy water. A
    declaration that names the sword +1, light or the sword +1, flaming gives the sword's command:
    it lights the sword, or puts it out when it burns, in the magic phase, and it's the member's
    action for the round. A flaming sword that burns deals fire from the next round on. Any other
    magic item the party hasn't identified, other than a potion, a scroll, or a device, is accepted
    too, because the player view doesn't show whether it has a power a command sets off. It takes the
    member's action, does nothing, stays unidentified, and reports `items.item.no_effect`, as
    [`UseItem`][osrlib.crawl.commands.UseItem] describes. A rod, staff, or wand the party hasn't
    identified is judged only by the group and targets the declaration names, and a use its own checks
    would refuse takes the member's action, does nothing, spends no charge, and reports
    `items.device.unusable`. An unidentified staff aimed at a group comes up with the slow blows at the
    end of the round, whatever its kind, unless a use of a kind that doesn't strike works in the magic
    phase. The session refuses any other
    mundane item, like a torch or a rope, an item the member doesn't carry, or an identified magic
    item that can't be used in battle, with `battle.declaration.item_unusable`. It judges the item before
    the group, so a declaration with no `target_group_id` and an item the member can't throw
    gets this code, not `battle.declaration.unknown_group`. To swing a torch, wield it and
    declare an `attack`.

    For a `give_item` declaration, it's the item to hand over, named as in
    [`GiveItems.item_ids`][osrlib.crawl.commands.GiveItems.item_ids]: a mundane item's catalog id,
    which hands over one unit of the stack, or a per-instance id for a magic item, a gem, or a piece
    of jewellery. The session refuses an item the giver doesn't carry, or no item, with
    `exploration.item.not_carried`, and a magic item whose curse has been revealed with
    `items.curse.stuck`.

    For a `ready_item` declaration, it's the weapon or shield to ready from the member's pack, named as in
    [`ReadyItem.item_id`][osrlib.crawl.commands.ReadyItem.item_id]. The session refuses it with the rejections
    `ReadyItem` lists after its checks of the member."""
    gaze_defense: Literal["avert_eyes", "mirror"] | None = None
    """How this member guards against a petrifying gaze this round, or `None` for no guard.

    A petrifying gaze, like a basilisk's or a medusa's, reaches each member who stands in the
    gazer's group's [`front_rank`][osrlib.crawl.views.EncounterGroupView.front_rank], within 5' of
    it, once a round. The session rolls a saving throw
    versus paralysis for each member it reaches, with no declaration needed. A member who fails
    turns to stone. The OSE SRD's basilisk entry says "Unless averting eyes or using
    a mirror, characters in melee are affected each round". This field picks one of those two
    guards:

    - `avert_eyes`: the gaze passes the member by, and the session gives them the
      `averted_eyes` condition for the round. The basilisk's and the medusa's entries set the
      cost: "-4 penalty to-hit; the basilisk gains a +2 bonus to attack". Every attack roll the
      member makes this round takes −4, whatever it's aimed at. Each attack a gazing monster
      makes on the member this round gains +2. Other monsters' attacks gain nothing, because
      the OSE SRD gives the bonus only to the gazer.
    - `mirror`: the member fights by watching a mirror, and the gaze passes them by. The
      basilisk's entry says "The reflection of a basilisk is harmless. Fighting by looking in a
      mirror incurs a -1 penalty to attack." Every attack roll the member makes this round takes
      −1, whatever it's aimed at, and no monster gains a bonus. The member has to carry a
      `mirror` from the equipment catalog, or the session refuses the declaration with
      `battle.declaration.no_mirror`. The OSE SRD also says that a gazer that sees its own
      reflection saves or turns to stone. osrlib doesn't apply that rule. If your game uses it,
      your game or the referee decides when it applies and resolves the gazer's save.

    You can set a guard with any `action`. It lasts from when the session accepts the round
    until the round ends. It makes no random roll and emits no event. The command log records it
    with the declaration.

    A member outside the gazer's group's front rank doesn't need a guard, because the gaze
    doesn't reach them.
    Neither does a member who can't act and so doesn't declare, because the gaze passes them by.

    When basilisks surprise the party within 30 feet and aren't friendly, the front rank meets
    their gaze once for the whole group. No guard protects against that gaze, because it comes
    as the encounter opens, before the party can declare anything.
    [The adaptations register](https://mmacy.github.io/osrlib-python/adaptations/) describes the
    gaze in full."""
    back_stab: bool = False
    """Make this `attack` a back-stab, or leave it `False` for an ordinary attack.

    The OSE SRD's thief entry says "When attacking an unaware opponent from behind, a thief
    receives a +4 bonus to hit and doubles any damage dealt." osrlib has no facing in battle, so
    the session reads an unaware opponent from behind in one of two ways: a monster the party
    surprised, in the round it can't act, or a monster a hiding thief strikes unnoticed. Set this
    field only when all of these are true:

    - The action is `attack`.
    - The member's class has the `back_stab` ability, as a thief's does.
    - The monsters can't act this round because the party surprised them, or the member is
      hiding. The first is the party's free round, while
      [`BattleState.monsters_hold_rounds`][osrlib.crawl.battle.BattleState.monsters_hold_rounds]
      is above zero. The second holds while the member is in
      [`EncounterView.hiding`][osrlib.crawl.views.EncounterView.hiding]. The session reads both
      when it accepts the round.
    - The attack is a melee attack. The weapon and the member's distance to the group after their
      `close`, if the declaration sets one, decide that, as
      [`weapon_id`][osrlib.crawl.commands.BattleDeclaration.weapon_id] describes.

    You don't need to combine the second and third conditions yourself.
    [`EncounterView.can_back_stab`][osrlib.crawl.views.EncounterView.can_back_stab] lists the members
    who meet both this round, and
    [`BattleRoundPreview.can_back_stab`][osrlib.crawl.battle.BattleRoundPreview.can_back_stab] lists
    them beside a planned round. The first and last conditions depend on the declaration, so check
    them with [`preview_battle_round`][osrlib.crawl.battle.preview_battle_round].

    A thief can close on a group and back-stab in the same round: declare `attack` with
    `move="close"` and `back_stab=True`. The session judges the back-stab at the distance the move
    will reach. So a thief reaches a group up to their encounter rate plus 5' away. That's 35' for a
    thief in leather armour under the ruleset's default `basic` encumbrance, and 45' for one in no
    armour. *Haste* doubles the rate.

    An accepted back-stab in the free round is always a back-stab. It hits the same monster an
    ordinary melee attack would. It gets +4 to hit, the defender's shield doesn't count, and its
    damage is doubled: the whole sum of the weapon's dice and the member's modifiers, not the dice
    alone. The bonus and the doubling come from the class's `back_stab` ability. Every attack roll
    the declaration makes in the round is a back-stab, even when the monsters win initiative, and
    the attack's [`AttackRolledEvent`][osrlib.core.events.AttackRolledEvent] has `back_stab` set to
    true, so your game can say so.

    A back-stab from hiding works differently, because the session rolls the thief's skills in
    secret, as the OSE SRD's "The referee should roll for hear noise, hide in shadows and move
    silently on the player’s behalf" says:

    - A hiding member's back-stab doesn't need the group's front rank, so
      `battle.declaration.not_in_front_rank` doesn't apply to it, when the session accepts the
      round or when the attack comes up. Every other melee check does, `combat.attack.out_of_reach`
      among them, so the group has to be within 5' of the member, or the declaration has to set
      `move="close"` to bring it within 5'. The attack hits the monster an ordinary melee attack
      would. Without a `close`, the member strikes from where they stand, and their place in the
      ranks doesn't change.
    - A `close` on the back-stab is part of the approach. The member closes in the party's
      movement step with the round's other moves, the move doesn't end the attempt, and the move
      silently roll at the attack is the roll for that approach. After the attack the member stands
      where the close took them, as any member who closes does.
    - When the attack comes up, before its first attack roll, the session rolls the member's move
      silently skill, which only the referee sees, in a
      [`DetectionRolledEvent`][osrlib.crawl.events.DetectionRolledEvent] of kind
      `"move_silently"`. It makes this roll for every such attack by a hiding member, whatever the
      hide in shadows roll was and whichever way the ruleset is set, so the draws are the same
      under both settings. An attack that fizzles makes no roll. A back-stab with a slow weapon,
      like a battle axe, comes up when its blow resolves, after both sides' blocks, so the session
      makes the roll then. The member is still hiding through the monsters' block before it, and the
      monsters pass over them there if their hide in shadows roll passed.
    - The attack is a back-stab when the two rolls pass the test the ruleset's
      [`back_stab_needs_both_skills`][osrlib.core.ruleset.Ruleset.back_stab_needs_both_skills]
      sets: both rolls by default, or either roll with the flag off. Then every attack roll the
      declaration makes is a back-stab, with the bonus and the doubling of the free round. Under
      *haste*, the declaration's two swings share the one move silently roll, made before the
      first, so both are back-stabs or neither is, as both are in the free round. Otherwise it's
      an ordinary melee attack. The attack's `AttackRolledEvent.back_stab` is how
      the players learn which.
    - The attempt ends when the attack comes up, whatever happens.

    A member stays hiding from the `hide` until the first of these:

    - The member's next declaration other than `hold` or `hide` comes up in its step of the round.
      A `hold` keeps the attempt, so a thief can stay hidden for several rounds. A second `hide`
      replaces it with a new hide in shadows roll. An `attack` comes up in the missile or the melee
      step, not in the movement step, so a `close` on any attack, a back-stab or an ordinary one,
      doesn't end the attempt. An attack with a slow weapon, a back-stab or an ordinary one, comes
      up when its blow resolves after both sides' blocks, so the member is still hiding through the
      monsters' block before it, and passed over there if their hide in shadows roll passed.
    - The member takes damage: a [`DamageDealtEvent`][osrlib.core.events.DamageDealtEvent] on them
      with an `amount` above 0. One with an `amount` of 0 doesn't end the attempt, because the
      member took no damage.
    - A monster or an NPC adventurer attacks the member, shoots at them, or casts a spell at them
      alone, when that action resolves.
    - The member can't act, or is confused, at the end of a round.
    - The battle ends.

    A back-stab declared from hiding whose attempt ended before the attack came up, because the
    member took damage or was attacked, stays a melee attack without the front rank check. It's an
    ordinary attack, and the session makes no move silently roll for it.

    While a member is hiding, the monsters' choice of targets reads only the hide in shadows roll,
    under both settings. When the session or a built-in policy picks one member for a monster or
    an NPC adventurer to attack, shoot at, cast at, or breathe on, it passes over a hiding member
    whose hide in shadows roll passed while it could pick another member. That covers the built-in
    policies, a confused monster's attack on the party, and a breath that hits one target. A member
    turned to stone is never another member it could pick: the session passes over statues first,
    as it does for any target, so when every other member in reach is stone, the hiding member is
    the only one it could pick. When that member is the only one it could pick, the monster finds
    them and attacks, which ends the attempt. A member
    whose roll failed has been noticed, as the OSE SRD's "If a hide in shadows or move silently
    roll fails, the referee knows that the thief has been noticed" says, and can be picked like
    any other. A policy of your own reads
    [`BattleState.hiding`][osrlib.crawl.battle.BattleState.hiding] to do the same. Hiding changes only
    the choice of a target. A group still closes on the nearest member it can see, a hiding member
    included, and an area, like a red dragon's breath, covers a hiding member as it covers anyone in
    its ranks.

    The session refuses a back-stab with the first of these that applies, in this order. Each
    of the four back-stab codes has the member's id as its `character` param.

    1. `battle.declaration.back_stab_not_attack`: the action isn't `attack`. The session checks
       this before any other check on the declaration.
    2. `battle.declaration.back_stab_no_ability`: the member's class has no `back_stab` ability.
    3. `battle.declaration.back_stab_target_aware`: the monsters aren't surprised this round, and
       the member isn't hiding.
    4. The checks of an ordinary attack on its group and weapon:
       `battle.declaration.unknown_group`, `battle.declaration.no_target`,
       `battle.declaration.weapon_not_wielded`, and `battle.declaration.item_unusable`.
    5. `battle.declaration.back_stab_not_melee`: the attack the session would resolve is a
       missile attack. That's a missile weapon like a bow, or a weapon that's both melee and
       missile, like a dagger, aimed at a group more than 5' from the member after their
       `close`.
    6. The rest of an ordinary melee attack's checks, like
       `battle.declaration.not_in_front_rank` and `combat.attack.out_of_reach`, judged after the
       round's declared moves. A hiding member's back-stab skips `not_in_front_rank`.

    A declaration that leaves this field `False` resolves exactly as it would without it. A hiding
    member's attack without it is an ordinary attack with every check, the front rank's included,
    and it ends the attempt.
    [The adaptations register](https://mmacy.github.io/osrlib-python/adaptations/) describes the
    back-stab in full."""


class ResolveBattleRound(Command):
    """Resolve one battle round from one declaration per party member able to act.

    A battle must be underway (see
    [`EngageBattle`][osrlib.crawl.commands.EngageBattle]). Each round, get a new player
    view from [`GameSession.view`][osrlib.crawl.session.GameSession.view] and read who has
    to declare from
    [`EncounterView.declarers`][osrlib.crawl.views.EncounterView.declarers]. Construct a
    [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] for each of them, and
    send them all in one command. Repeat until the session leaves `battle`. It moves to
    `traveling` on a hex or `exploring` in a dungeon when the party wins, to `encounter` when a retreat turns
    into a pursuit, and to `game_over` when every party member is dead or turned to stone.
    On a hex, when [`Ruleset.combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] is `"tactical"`, it moves to
    `tactical` at the end of a round that leaves a group that will fight within 120 feet of a member. The battle goes on
    there with [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound].
    When no member can act, `declarers` is empty: send the round with no declarations, and the
    monsters take their turns.

    A retainer who is deserting ([`RetainerView.deserting`][osrlib.crawl.views.RetainerView.deserting]) is still a
    declarer, so the round must carry a declaration for them: a `move` with `move="retreat"`, or a `hold` with no move
    when they can't move. While no player character stands, any declaration is accepted from them. Their controller is
    the referee, or their employer when [`Ruleset.referee`][osrlib.core.ruleset.Ruleset.referee] is `"absent"`. Either
    way, [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission] lets a player send the
    deserter's declaration, because the round needs it.

    The session accepts or refuses a round as a whole. It checks every declaration before
    it resolves any of them, against where the members will stand once the moves the round
    declares are made. If a single declaration is bad, the session refuses the command, and
    the result lists every rejection found. A refused round costs nothing: no random number,
    no game time, and no change to the session. Fix the declarations and send the round
    again. To check declarations before you send them, call
    [`preview_battle_round`][osrlib.crawl.battle.preview_battle_round], which runs the same
    checks without playing the round.

    Modes:
        `battle`

    Rejections:
        The round as a whole:

        - `session.command.wrong_mode` or `battle.none_active` - no battle is underway.
        - `battle.declaration.roster_mismatch` - the declarations don't name exactly the
          members in `EncounterView.declarers`, each once. The session checks this first
          and reports nothing else when it fails.
        - `battle.declaration.unknown_action` - an `action` the session doesn't
          recognize. Constructing a `BattleDeclaration` with one already fails validation.

        Each declaration, by its `action`. Every rejection of a declaration has the declaring
        member's id as its `character` param, including the kernel's `combat.attack.*` and
        `magic.cast.*` checks, so a client with several players can tell whose declaration
        to change:

        - Any action: `battle.declaration.no_mirror` when the member declares a
          `gaze_defense` of `mirror` and carries no mirror.
        - Any declaration by a member who is afraid, except a `move` with `move="retreat"`, or a `hold` with no
          move when the member can't move: `battle.declaration.member_afraid`, before every other check of the
          declaration. A frightened member flees, as the OSE SRD's *cause fear* and wand of fear say.
        - Any declaration by a retainer who is deserting while a player character stands, with the same two
          exceptions: `battle.declaration.member_deserting`, at the same point. A deserter who is also afraid gets
          `battle.declaration.member_afraid`.
        - Move declarations: `battle.declaration.missing_move`,
          `battle.declaration.unknown_group`, and `battle.declaration.cannot_move`.
        - A `move` set on an action that can't take it: `battle.declaration.cast_cannot_move`
          on a `cast`, and `battle.declaration.move_not_combinable` on a `turn_undead`, a
          `use_item`, a `give_item`, a `wake`, a `ready_item`, a `hide`, or a `hold`, and on an `attack` with a
          `fighting_withdrawal` or a `retreat`. Each has the member's id as its `character` param.
          The session checks for them after the back-stab checks and before the action's own
          checks.
        - `battle.declaration.replacement_unavailable` when a member who makes a
          `fighting_withdrawal` or a `retreat` alone names a member in `replacement_id` who
          isn't a declarer, is the withdrawing member, is withdrawing too, or was named by a
          withdrawing member earlier in marching order. It also comes back for a declaration
          in a formation move that sets `replacement_id`, because every declarer moves with
          the formation. It has the withdrawing member's id as its `character` param and the
          named id as `replacement`.
        - Attack declarations: `battle.declaration.unknown_group`,
          `battle.declaration.no_target`, `battle.declaration.weapon_not_wielded`,
          `battle.declaration.item_unusable` for a wielded magic item with no weapon stats,
          like a wand, `battle.declaration.cannot_move` for an attack that sets `move="close"` by a member
          who can't move, `battle.declaration.not_in_front_rank` for a melee attack by a
          member who won't stand in the group's front rank once the round's moves are made,
          and the checks of [`validate_attack`][osrlib.core.combat.validate_attack]:
          `combat.attack.out_of_reach`, `combat.attack.out_of_range`,
          `combat.attack.reload`, `combat.attack.attacker_incapacitated`, and
          `combat.attack.attacker_blind`. The session judges an attack at the member's own
          distance to the group, after the member's `close` if the declaration sets one, and
          `combat.attack.out_of_reach` has that distance as its `distance_feet` param.
        - A declaration that sets `ammunition_id`: `battle.declaration.ammunition_not_attack` on
          any action but `attack`, after the back-stab checks. On an attack,
          `battle.declaration.ammunition_not_carried` and `battle.declaration.not_ammunition`
          after the weapon checks, and then, with the checks of `validate_attack`,
          `combat.attack.no_launcher`, `combat.attack.wrong_ammunition`, and
          `combat.attack.ammunition_spent`.
          [`BattleDeclaration.ammunition_id`][osrlib.crawl.commands.BattleDeclaration.ammunition_id]
          says when each applies.
        - A declaration that sets `back_stab`: `battle.declaration.back_stab_not_attack` on
          any action but `attack`, before any other check. On an attack,
          `battle.declaration.back_stab_no_ability` and
          `battle.declaration.back_stab_target_aware` before the attack checks, and
          `battle.declaration.back_stab_not_melee` after the group and weapon checks and
          before the melee checks. A back-stab gets only the first of these that applies,
          and each has the member's id as its `character` param. A back-stab by a member who
          is hiding doesn't get `battle.declaration.not_in_front_rank`.
          [`BattleDeclaration.back_stab`][osrlib.crawl.commands.BattleDeclaration.back_stab]
          gives the order in full.
        - Hide declarations: `battle.declaration.hide_not_a_thief` when the member's class
          has no thief skills, `session.command.member_weakened` when *raise dead*'s weakness
          is on the member, and `battle.declaration.hide_in_front_rank` when the member will
          stand in the first row of the party's ranks toward a group still in the fight once
          the round's moves are made. The session checks them in that order, after the
          back-stab checks and the check of `move`, and each has the member's id as its
          `character` param.
          [`EncounterView.can_hide`][osrlib.crawl.views.EncounterView.can_hide] lists the
          members who can hide.
        - Cast declarations: `battle.declaration.missing_spell`,
          `battle.declaration.unknown_group`,
          `battle.declaration.invisible_target`, and the cast checks
          `magic.cast.unknown_spell`, `magic.cast.silenced_area`,
          `magic.cast.unknown_mode`, `magic.cast.unknown_target`,
          `magic.cast.not_memorized`, `magic.cast.caster_incapacitated`,
          `magic.cast.caster_restrained`, `magic.cast.anti_magic_shell`,
          `magic.cast.not_reversible`, `magic.cast.target_count`,
          `magic.cast.target_must_be_creature`, `magic.cast.out_of_range`. The range is measured
          from the caster to each target's group, or to each target member where they'll stand
          once the round's moves are made, and a touch spell reaches 5'. A touch spell on a
          monster also gets `battle.declaration.not_in_front_rank` when the caster isn't in the
          party's front rank toward the monster's group, and `combat.attack.out_of_reach` when the
          monster is beyond melee reach.
        - Turn-undead declarations: `magic.turning.not_a_turner` and
          `magic.turning.caster_incapacitated`. A turning also gets
          `battle.declaration.no_target` when no living monster is left in any group that
          hasn't fled. That never refuses a round, because a battle always has a living
          monster when the round starts. The session checks the turning again just before it
          resolves, and a turning that gets `no_target` then fails and has no effect.
        - Item declarations: `battle.declaration.item_unusable`,
          `battle.declaration.unknown_group`, `battle.declaration.no_target`,
          `battle.declaration.item_needs_group`, `items.use.not_usable`, `items.device.inert`,
          `items.scroll.spent`,
          `items.scroll.wrong_caster`, `items.scroll.no_such_spell`, `items.scroll.unknown_spell`,
          `exploration.action.requires_light`, and `combat.attack.out_of_reach`. A staff's
          strike for a charge is a melee attack, so it also gets
          `battle.declaration.not_in_front_rank` when the member won't stand in the group's
          front rank once the round's moves are made. A scroll read can also get the cast
          checks on its spell and targets (`magic.cast.not_reversible`, `magic.cast.unknown_mode`,
          `magic.cast.unknown_target`, `battle.declaration.invisible_target`, `magic.cast.target_count`,
          `magic.cast.target_must_be_creature`, `magic.cast.out_of_range`,
          `magic.cast.caster_incapacitated`, `magic.cast.caster_restrained`,
          `magic.cast.anti_magic_shell`). A thrown item can also get the `validate_attack` checks
          listed for attack declarations, and it gets `battle.declaration.item_unusable` for an
          item the member doesn't carry or can't throw before `battle.declaration.unknown_group`.
          A potion given to another member to drink gets
          `battle.declaration.target_count` for more than one id in `targets`,
          `items.use.target_not_allowed`, `items.use.target_cannot_drink`, and
          `battle.declaration.member_out_of_reach`. A staff of healing's touch gets
          `battle.declaration.target_count`, `items.use.unknown_target`,
          `items.use.target_cannot_be_healed` on a creature that's dead or turned to stone,
          `items.use.invisible_target` on another creature that's invisible,
          `items.use.target_healed_today` on a creature the staff already healed today, and
          `battle.declaration.member_out_of_reach` on another member. On a monster, it gets the
          checks of a touch spell on a monster.
          The device checks apply to an identified device. A rod, staff, or wand the party hasn't
          identified gets only `battle.declaration.unknown_group` for a named group that isn't in the
          battle or has fled, `items.use.unknown_target` for an id in `targets` that names no member and
          no creature of a group that hasn't fled, and `items.use.invisible_target` for an invisible
          creature other than the member that stands, unless no member can see its group.
        - Hand-over declarations, `give_item`: `battle.declaration.target_count` for anything
          but one id in `targets`, `exploration.give.same_member`,
          `session.command.unknown_member`, `session.command.member_incapacitated`,
          `items.curse.stuck`, `exploration.item.not_carried`, and
          `battle.declaration.member_out_of_reach`, in that order.
        - Readying declarations, `ready_item`: the rejections of
          [`ReadyItem`][osrlib.crawl.commands.ReadyItem] after its checks of the member, in its order:
          `exploration.item.not_carried`, `items.equip.not_equippable`, `items.ready.not_weapon_or_shield`, the
          class codes of `items.equip.*`, and `items.curse.stuck` for an item the readying has to put away.

    Events:
        Opening the round:
        [`BattleRoundEvent`][osrlib.crawl.events.BattleRoundEvent], a
        [`SpellDeclaredEvent`][osrlib.crawl.events.SpellDeclaredEvent] per declared
        cast, and
        [`InitiativeRolledEvent`][osrlib.core.events.InitiativeRolledEvent], which reports
        which side acts first.

        Movement: a [`MemberMovedEvent`][osrlib.crawl.events.MemberMovedEvent] each time a
        member moves by themselves, a
        [`MemberWithdrewEvent`][osrlib.crawl.events.MemberWithdrewEvent] each time a member
        who falls back alone trades places in the marching order with the member they named,
        and a [`GroupMovedEvent`][osrlib.crawl.events.GroupMovedEvent] each time a group's
        distance from the party line changes, when monsters close or run, and when the whole
        party moves in a formation move. Each of these events states the party's ranks and each
        group's front rank as the move leaves them. A
        [`PartyLineMovedEvent`][osrlib.crawl.events.PartyLineMovedEvent] reports each move of
        the party line, at the end of the movement step or right before the move of a group
        that closes behind the line. A
        [`PartyRanksChangedEvent`][osrlib.crawl.events.PartyRanksChangedEvent] follows any step
        that changes the ranks without a move, such as a death. After the moves, for each member who hides, in
        marching order, a [`HideAttemptedEvent`][osrlib.crawl.events.HideAttemptedEvent]
        followed by the referee's
        [`DetectionRolledEvent`][osrlib.crawl.events.DetectionRolledEvent] of their hide in
        shadows roll. A hiding member's back-stab adds the referee's `DetectionRolledEvent` of
        their move silently roll before its first attack roll.

        Missiles and melee:
        [`AttackRolledEvent`][osrlib.core.events.AttackRolledEvent],
        [`DamageDealtEvent`][osrlib.core.events.DamageDealtEvent],
        [`DamageAbsorbedEvent`][osrlib.core.events.DamageAbsorbedEvent],
        [`HitPointsReportedEvent`][osrlib.core.events.HitPointsReportedEvent],
        [`SavingThrowRolledEvent`][osrlib.core.events.SavingThrowRolledEvent],
        [`EquipmentDestroyedEvent`][osrlib.core.events.EquipmentDestroyedEvent],
        [`LevelDrainedEvent`][osrlib.core.events.LevelDrainedEvent] with
        [`SpellForgottenEvent`][osrlib.core.events.SpellForgottenEvent] when a drain
        costs a caster prepared spells, and
        [`DeathEvent`][osrlib.core.events.DeathEvent].

        Magic: [`SpellCastEvent`][osrlib.core.events.SpellCastEvent],
        [`TargetsSelectedEvent`][osrlib.core.events.TargetsSelectedEvent] when the
        engine picks the spell's targets,
        [`SpellDisruptedEvent`][osrlib.core.events.SpellDisruptedEvent],
        [`DeclarationFizzledEvent`][osrlib.core.events.DeclarationFizzledEvent] when a
        device use, a potion given to another member, a hand-over, a readying, or a turning fails the
        check the session makes just before it resolves, at `battle.melee.fizzled` when
        a melee attack can't resolve when it comes up, because its group has no monster left
        to strike or because of where the member stands, and at `battle.missile.fizzled` when
        a shot or a throw comes up and its group has nobody left to hit or stands beyond
        the weapon's long range,
        [`MagicDispelledEvent`][osrlib.core.events.MagicDispelledEvent],
        [`UndeadTurnedEvent`][osrlib.core.events.UndeadTurnedEvent], and the effects
        a spell leaves behind
        ([`EffectAttachedEvent`][osrlib.core.events.EffectAttachedEvent],
        [`EffectReleasedEvent`][osrlib.core.events.EffectReleasedEvent],
        [`ConditionGainedEvent`][osrlib.core.events.ConditionGainedEvent],
        [`ConditionRemovedEvent`][osrlib.core.events.ConditionRemovedEvent],
        [`HealingAppliedEvent`][osrlib.core.events.HealingAppliedEvent]).

        Items: [`ItemsGivenEvent`][osrlib.crawl.events.ItemsGivenEvent] for a hand-over,
        after an [`EffectReleasedEvent`][osrlib.core.events.EffectReleasedEvent] for each effect
        of an equipped magic item handed over,
        [`ItemReadiedEvent`][osrlib.crawl.events.ItemReadiedEvent] for a readying, after the
        effect events of the items it puts away and of the item it readies, and
        [`ItemUsedEvent`][osrlib.crawl.events.ItemUsedEvent], with
        [`ItemIdentifiedEvent`][osrlib.crawl.events.ItemIdentifiedEvent] and
        [`CurseRevealedEvent`][osrlib.crawl.events.CurseRevealedEvent] the first time an
        item is used.

        Morale: [`MoraleCheckedEvent`][osrlib.core.events.MoraleCheckedEvent],
        [`MonsterFledEvent`][osrlib.crawl.events.MonsterFledEvent] for a group that
        fails its morale check and flees, and
        [`MonstersLeftBehindEvent`][osrlib.crawl.events.MonstersLeftBehindEvent]
        when a fleeing group leaves behind members who can't move. A group that broke runs its
        full rate each round, starting in the round it breaks. In the round its move takes it
        farther than [`FLEE_EXIT_FEET`][osrlib.crawl.battle.FLEE_EXIT_FEET] from every living
        member, which can be the round it breaks, a
        [`MonsterEscapedEvent`][osrlib.crawl.events.MonsterEscapedEvent] comes right after
        that move's `GroupMovedEvent`. The group has then left the battle.

        Closing the round: the clock advances one round, and these events report what
        that changes:
        [`EffectExpiredEvent`][osrlib.core.events.EffectExpiredEvent],
        [`EffectTickedEvent`][osrlib.core.events.EffectTickedEvent],
        [`MonsterRevivedEvent`][osrlib.core.events.MonsterRevivedEvent],
        [`LightEvent`][osrlib.crawl.events.LightEvent], and
        [`ProvisionsEvent`][osrlib.crawl.events.ProvisionsEvent].

        A round that ends the battle adds a
        [`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent], after the
        `MonsterEscapedEvent` when an escape ended it. A group whose living members are all
        turned or afraid, and which stands past `FLEE_EXIT_FEET` without a move of its own,
        gets away as the battle ends, and its `MonsterEscapedEvent` comes right before the
        `BattleEndedEvent`. The events of the encounter's end follow
        ([`EncounterEndedEvent`][osrlib.crawl.events.EncounterEndedEvent],
        [`MonsterDefeatedEvent`][osrlib.crawl.events.MonsterDefeatedEvent]s, a
        [`LootDroppedEvent`][osrlib.crawl.events.LootDroppedEvent] when the slain leave
        anything on the floor, and, under the immediate XP timing,
        [`XpAwardedEvent`][osrlib.crawl.events.XpAwardedEvent] and
        [`CharacterLeveledUpEvent`][osrlib.crawl.events.CharacterLeveledUpEvent]). When every
        party member is dead or turned to stone, a
        [`GameOverEvent`][osrlib.crawl.events.GameOverEvent] follows instead.

        A round that ends with no living member able to act, because each is paralysed, asleep,
        turned to stone, or dead, while a monster that can act is still in the fight, ends the
        battle in defeat. Each paralysed or sleeping member dies, with the `dead` condition's
        [`ConditionGainedEvent`][osrlib.core.events.ConditionGainedEvent] and a
        [`DeathEvent`][osrlib.core.events.DeathEvent], a statue stays a statue, and the
        `BattleEndedEvent` with the code `battle.ended.defeat` and the `GameOverEvent` follow.

    Examples:
        A fighter and a cleric meet three goblins 30 feet away. Each round, each member in
        `declarers` plans an attack with a `close`. A member out of reach closes first, and a
        member already in reach doesn't move and attacks where they stand. When the preview
        refuses that plan, because the member can't reach the goblins this round or the front
        rank toward them is full, the member closes without attacking:

        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.events import Visibility
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.battle import preview_battle_round
        from osrlib.crawl.commands import (
            BattleDeclaration,
            EngageBattle,
            EnterDungeon,
            ResolveBattleRound,
            SessionMode,
            SpawnMonsters,
        )
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        stream = RngStreams(master_seed=1).get(CHARACTER_CREATION_STREAM)
        members = [
            create_character(
                name=name,
                class_id=class_id,
                alignment=Alignment.LAWFUL,
                ruleset=Ruleset(),
                stream=stream,
                purchases=[(weapon, 1)],
                equip_ids=[weapon],
            ).character
            for name, class_id, weapon in (("Hild", "fighter", "sword"), ("Osric", "cleric", "mace"))
        ]
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=members), adventure, seed=1)
        session.execute(EnterDungeon(dungeon_id="crypt"))
        session.execute(SpawnMonsters(template_id="goblin", count_fixed=3, distance_feet=30))
        if session.mode is SessionMode.ENCOUNTER:  # the goblins didn't attack first
            session.execute(EngageBattle())

        while session.mode is SessionMode.BATTLE:
            encounter = session.view(Visibility.PLAYER).encounter
            target = next(group for group in encounter.groups if group.count and not group.fled)
            planned = []
            for member_id in encounter.declarers:
                # With no weapon_id, the member attacks with the wielded weapon that suits the attack.
                declaration = BattleDeclaration(
                    character_id=member_id, action="attack", move="close", target_group_id=target.id
                )
                if preview_battle_round(session, [*planned, declaration]).rejections[member_id]:
                    declaration = BattleDeclaration(
                        character_id=member_id, action="move", move="close", target_group_id=target.id
                    )
                planned.append(declaration)
            result = session.execute(ResolveBattleRound(declarations=tuple(planned)))
            if not result.accepted:
                # Nothing happened. A front end shows the reasons and asks for new declarations.
                print([rejection.code for rejection in result.rejections])
                break

        assert session.battle is None  # the fight is over, won or lost
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.BATTLE})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.VARIES
    command_order_fields: ClassVar[tuple[str, ...]] = (
        "declarations[].character_id",
        "declarations[].replacement_id",
    )

    command_type: Literal["resolve_battle_round"] = "resolve_battle_round"
    declarations: tuple[BattleDeclaration, ...] = ()
    """One [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] for each member in
    [`EncounterView.declarers`][osrlib.crawl.views.EncounterView.declarers], and none for
    anyone else. The session refuses any other set of members
    with `battle.declaration.roster_mismatch`. If a single declaration is bad, the session
    refuses the whole command, not only that member's part of the round. The order of the declarations doesn't change
    who acts first, because initiative and the order of the round's phases do. It doesn't change
    where anyone moves either, because each member's move is their own."""


class TacticalDeclaration(_Model):
    """Pre-initiative choices for one party member in a tactical round.

    Include entries in [`DeclareTacticalRound.declarations`][osrlib.crawl.commands.DeclareTacticalRound.declarations]
    using options from [`preview_tactical_declaration`][osrlib.crawl.tactical.preview_tactical_declaration]; party
    members with nothing to declare need no entry and can still move and act on their turn (unless adjacent to a
    non-invisible able enemy, where moving requires a declared disengagement `move`). Frozen (`extra="ignore"`).

    Declaring `spell_id` (memorized spell) or `item_id` (magic scroll) locks out movement and non-cast actions for the
    round, though the member can end their turn without casting to retain a memorized spell. A member who becomes
    afraid, or who starts deserting while a player character stands, before their turn drops the cast, keeping the spell
    memorized, and moves as a member who declared nothing (see
    [`DeclarationDroppedEvent`][osrlib.crawl.events.DeclarationDroppedEvent]). A member who is confused when their turn
    comes, and doesn't make the round's saving throw, drops the cast too. Targets and `aim` are supplied later on
    [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction] after combatants move. Memorized spell declarations
    emit [`SpellDeclaredEvent`][osrlib.crawl.events.SpellDeclaredEvent], and taking a hit or failing a saving throw
    before casting disrupts the spell, as the OSE SRD's Combat page states: "If a spell caster loses initiative and is
    successfully attacked or fails a saving throw before their turn, the spell being cast is disrupted and fails."

    Examples:
        ```python
        from osrlib.crawl.commands import TacticalDeclaration

        backing_off = TacticalDeclaration(character_id="character-0001", move="fighting_withdrawal")
        print(backing_off.move)
        # fighting_withdrawal

        casting = TacticalDeclaration(character_id="character-0002", spell_id="sleep")
        print(casting.spell_id, casting.reversed, casting.item_id)
        # sleep False None

        guarded = TacticalDeclaration(character_id="character-0001", gaze_defense="avert_eyes")
        print(guarded.gaze_defense)
        # avert_eyes
        ```
    """

    model_config = ConfigDict(frozen=True, extra="ignore")

    character_id: str = Field(min_length=1)
    """Session ID of a living, able party member on the battlefield."""
    move: Literal["fighting_withdrawal", "retreat"] | None = None
    """Disengagement mode when starting adjacent to a non-invisible able enemy, or `None` for normal movement:

    - `"fighting_withdrawal"`: halves the member's round movement budget.
    - `"retreat"`: grants full encounter movement, forfeits attacks and door actions for the round, and gives attackers
      `+2` to hit while ignoring the member's shield.

    Enforced across all [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] calls in the round against the enemies
    adjacent at the member's first move."""
    weapon_id: str | None = None
    """Wielded weapon or magic-staff ID declared for the round, or `None`.

    Required to attack with a `slow`-quality weapon (such as a two-handed sword or crossbow) or a charged strike from a
    staff of power, striking, or wizardry, placing the member's turn after non-slow combatants, per the OSE SRD's
    Combat page: "Combatants attacking with two-handed melee weapons (and some missile weapons—as indicated in the
    equipment description) always act last in the round, as if they had lost initiative."
    """
    spell_id: str | None = Field(default=None, min_length=1)
    """Catalog ID of the memorized spell to cast (in the form set by `reversed`) or scroll spell to read from `item_id`
    (omitting `spell_id` with `item_id` set reads the scroll's first spell), or `None`."""
    reversed: bool = False
    """`True` to declare the reversed form of `spell_id`."""
    item_id: str | None = Field(default=None, min_length=1)
    """Instance ID of a carried magic scroll to read this round, or `None`."""
    gaze_defense: Literal["avert_eyes", "mirror"] | None = None
    """Defense against petrifying gazes (such as a basilisk's or medusa's, resolved against adjacent members at the
    start of the gazer's turn), combinable with any other declaration, or `None`:

    - `"avert_eyes"`: grants `averted_eyes` for the round (`-4` to the member's attacks, `+2` to the gazer's attacks on
      the member).
    - `"mirror"`: applies `-1` to the member's attacks for the round (requires carrying a `mirror`, else rejected with
      `battle.declaration.no_mirror`)."""


class DeclareTacticalRound(Command):
    """Open a tactical combat round with pre-initiative declarations and roll initiative.

    Submit this command when [`TacticalView.round_open`][osrlib.crawl.views.TacticalView.round_open] is `False` (query
    [`preview_tactical_declaration`][osrlib.crawl.tactical.preview_tactical_declaration] first for legal member
    choices). Queued reinforcements in [`TacticalBattle.waiting`][osrlib.crawl.tactical.TacticalBattle.waiting] enter
    available squares at their side's anchor. On a hex, groups in
    [`TacticalBattle.approaching`][osrlib.crawl.tactical.TacticalBattle.approaching] that reached 120 feet in an earlier
    round enter with them. The other approaching groups then come nearer, and one that reaches 120 feet now enters next
    round. After that, [`roll_initiative`][osrlib.core.combat.roll_initiative] determines turn order (keeping
    fixed-timing monsters such as zombies in their fixed slot, and skipping monster turns in round 1 if surprised), and
    any monster turns that precede the first acting party member resolve immediately inside this call. Advance party
    turns afterward with [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant],
    [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction], and
    [`EndTacticalTurn`][osrlib.crawl.commands.EndTacticalTurn].

    A confused member can declare anything, because the declaration comes before the round's saving throw. The OSE
    SRD's Confusion page gives a subject of 2+1 HD or greater the save each round, "acting with free will that round
    if they make the save". A member who fails it, or gets none, has their declaration voided, and the session takes
    their turn by the spell's behaviour table: they stay out of
    [`TacticalView.acting`][osrlib.crawl.views.TacticalView.acting] and attack or do nothing. When every member who can
    act is in that state, the round plays through to its end inside this command.

    Modes:
        `tactical`

    Rejections:
        Member-specific rejections include the offending member's ID in `params["character"]`.

        - `session.command.wrong_mode` - session is not in `tactical` mode.
        - `tactical.round.already_open` - a round is already active; finish remaining turns with `EndTacticalTurn`.
        - `tactical.declaration.unknown_member` - `character_id` matches no party member on the battlefield.
        - `tactical.declaration.duplicate` - two entries target the same `character_id`.
        - `magic.cast.caster_incapacitated` - spell or scroll declared for an incapacitated member (`condition` param).
        - `combat.attack.attacker_incapacitated` - `weapon_id` declared for an incapacitated member (`condition` param).
        - `tactical.actor.cannot_act` - `gaze_defense` declared for an incapacitated member.
        - `battle.declaration.member_afraid` - a spell, a scroll, a weapon, or a `fighting_withdrawal` declared for
          a member who is afraid, or a `retreat` for one who is afraid and can't move. A frightened member flees, so
          the only `move` they declare is a `retreat`.
        - `battle.declaration.member_deserting` - the same declarations for a retainer who is deserting and isn't
          afraid, while a player character stands. A deserter flees as a frightened member does.
        - `battle.declaration.weapon_not_wielded` - `weapon_id` is not wielded by the member (`item` param).
        - `battle.declaration.no_mirror` - `gaze_defense="mirror"` declared without a carried mirror.
        - `tactical.declaration.not_in_melee` - `move` declared when no non-invisible able enemy is adjacent.
        - `tactical.declaration.cannot_move` - `move` declared for an immobilized member (paralyzed, petrified, asleep,
          or webbed).
        - `battle.declaration.cast_cannot_move` - declaration combines a spell or scroll with `move`.
        - `tactical.declaration.cast_with_weapon` - declaration combines a spell or scroll with `weapon_id`.
        - `magic.cast.unknown_spell` - the game lacks the spell's definition or a memorized cast names a
          spell from another adventure whose ID is hidden from the players.
        - `magic.cast.not_reversible` - `reversed=True` set on a non-reversible spell.
        - `magic.cast.not_memorized` - member has no memorized copy of `spell_id` in the requested form.
        - `tactical.declaration.not_a_scroll` - `item_id` is not a carried magic scroll (`item` param).

    Events:
        [`TacticalRoundEvent`][osrlib.crawl.events.TacticalRoundEvent] (`tactical.round.opened`),
        [`SavingThrowRolledEvent`][osrlib.core.events.SavingThrowRolledEvent] per confused combatant that saves,
        [`SpellDeclaredEvent`][osrlib.crawl.events.SpellDeclaredEvent] per memorized cast,
        [`CombatantPlacedEvent`][osrlib.crawl.events.CombatantPlacedEvent] per combatant that enters the field,
        [`GroupApproachedEvent`][osrlib.crawl.events.GroupApproachedEvent] per approaching group that comes nearer, and
        [`TacticalInitiativeRolledEvent`][osrlib.crawl.events.TacticalInitiativeRolledEvent], followed by
        [`TacticalTurnEvent`][osrlib.crawl.events.TacticalTurnEvent] and any leading monster turns
        ([`CombatantMovedEvent`][osrlib.crawl.events.CombatantMovedEvent], attacks, and round/battle end events up to
        [`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent]). A round that ends with no living member able to
        act, because each is paralysed, asleep, turned to stone, or dead, while a monster that can act is still on the
        field, ends the battle in defeat: each paralysed or sleeping member dies, with a
        [`DeathEvent`][osrlib.core.events.DeathEvent], a statue stays a statue, and the `BattleEndedEvent` with the
        code `battle.ended.defeat` and a [`GameOverEvent`][osrlib.crawl.events.GameOverEvent] follow. When no member
        can act, send the round with no declarations, and it plays through to its end inside this command.

    Examples:
        A fighter meets a goblin in a 40-foot hall, moves two squares east, ends the turn, and receives the goblin's
        closing move in the same command result:

        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.tactical import Battlefield
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import (
            DeclareTacticalRound,
            EndTacticalTurn,
            EngageBattle,
            EnterDungeon,
            MoveCombatant,
            SetBattlefield,
            SpawnMonsters,
        )
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession
        from osrlib.messages import format_message

        rules = Ruleset(combat_mode="tactical")
        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hero = create_character(
            name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=stream
        ).character
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), light="daylight")
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hero]), adventure, seed=2, ruleset=rules)
        session.execute(EnterDungeon(dungeon_id="crypt"))
        session.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=40))
        hall = Battlefield(width=8, height=1)
        session.execute(SetBattlefield(battlefield=hall, party_anchor=(0, 0), monster_anchor=(7, 0)))
        session.execute(EngageBattle())
        print(session.mode.value)
        result = session.execute(DeclareTacticalRound())
        for event in result.events:
            print(format_message(event))
        step = MoveCombatant(character_id="character-0001", path=((0, 0), (1, 0), (2, 0)))
        print(format_message(session.execute(step).events[0]))
        for event in session.execute(EndTacticalTurn()).events:
            print(format_message(event))
        # tactical
        # Round 1 begins on the battlefield.
        # Initiative (side): party 3, monsters 2. Order: character-0001, monster-0001.
        # character-0001 may act.
        # character-0001 moves to (2, 0), facing east.
        # character-0001 is done for the round.
        # The goblin monster-0001 may act.
        # The goblin monster-0001 moves to (3, 0), facing west.
        # The goblin monster-0001 is done for the round.
        # Round 1 ends.
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TACTICAL})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.VARIES
    command_order_fields: ClassVar[tuple[str, ...]] = ("declarations[].character_id",)

    command_type: Literal["declare_tactical_round"] = "declare_tactical_round"
    declarations: tuple[TacticalDeclaration, ...] = Field(default=(), max_length=64)
    """Pre-initiative [`TacticalDeclaration`][osrlib.crawl.commands.TacticalDeclaration] entries for members making a
    declaration this round (any order; omit members with nothing to declare)."""


class MoveCombatant(Command):
    """Move a party member along a grid `path`, optionally exiting the battlefield across `exit`.

    Build `path` (and `exit`) from [`preview_tactical_turn`][osrlib.crawl.tactical.preview_tactical_turn] via
    [`TacticalTurnPreview.path`][osrlib.crawl.tactical.TacticalTurnPreview.path], or validate a player-drawn route with
    [`GameSession.preview`][osrlib.crawl.session.GameSession.preview]. Cardinal steps cost `2` movement points and
    diagonal steps cost `3` ([`check_path`][osrlib.core.tactical.check_path]) against the member's round budget from
    [`movement_points`][osrlib.core.tactical.movement_points] (doubled under *haste*, spendable across multiple calls):

    - Diagonal steps cannot cut corners past walls or blocked squares.
    - Members can pass through living allies' squares without stopping on them, cannot enter visible enemies' squares,
      and halt immediately upon stepping adjacent to a visible able enemy (requiring a declared `"fighting_withdrawal"`
      or `"retreat"` in [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound] to move out of melee).
    - During a withdrawal or retreat, no step can decrease movement-point distance to any enemy adjacent at the member's
      first move of the round, and every move must end non-adjacent to all of them.
    - Stepping onto an invisible enemy's square stops the member on the last unoccupied square before it, spends the
      movement walked so far, skips `exit`, and emits
      [`CombatantBlockedEvent`][osrlib.crawl.events.CombatantBlockedEvent] instead of leaking the creature via a
      rejection.
    - On map-derived battlefields, pre-validation inspects actual terrain only up to the first step onto or diagonally
      past a square outside [`TacticalView.seen`][osrlib.crawl.views.TacticalView.seen]. Beyond that boundary,
      pre-validation rejects only what `TacticalView` already shows (`walls` not in `exits`, `blocked`, cut corners
      around them, non-adjacent steps, visible enemies, continuing past enemy adjacency, or stopping on an ally). Legal
      unseen steps execute until hidden terrain blocks a step, charging that refused step's cost and emitting
      `CombatantBlockedEvent`.
    - Stepping into a 10-foot cell with burning oil (`1d8` damage) or a *web* (entangling and halting on the first
      square) triggers the cell hazard, and any movement ends spell concentration and updates facing to the final step.
    - Setting `exit` crosses an exit edge touching the final square (costing `2` points, ending the turn, and triggering
      party flight once every remaining member on the grid is immobilized).

    Modes:
        `tactical`

    Rejections:
        - `session.command.wrong_mode` - session is not in `tactical` mode.
        - `tactical.round.not_open` - no round is active; submit `DeclareTacticalRound` first.
        - `tactical.actor.unknown` - `character_id` matches no combatant in the battle.
        - `tactical.actor.monster` - `character_id` belongs to a monster.
        - `tactical.actor.cannot_act` - member is dead, paralyzed, petrified, or asleep.
        - `tactical.actor.left_field` - member already exited the battlefield.
        - `tactical.actor.waiting` - member is waiting off-grid to enter.
        - `tactical.actor.not_on_field` - member is not placed, waiting, or exited.
        - `tactical.turn.not_yours` - member is not in `TacticalView.acting`.
        - `session.command.member_confused` - member is confused and didn't make the round's saving throw, so the
          session takes their turn.
        - `tactical.turn.finished` - member's turn is already complete this round.
        - `tactical.move.cannot_move` - member is entangled in a *web*.
        - `tactical.move.casting` - member declared a spell or scroll read this round.
        - `tactical.move.in_melee` - member starts adjacent to a visible able enemy without a declared disengagement.
        - `tactical.move.wrong_start` - `path[0]` is not the member's current square.
        - `tactical.move.no_steps` - `path` has length `1` and `exit` is `None`.
        - `tactical.move.illegal_step` - a step violates terrain or occupancy (`step` index and
          [`MoveProblem`][osrlib.core.tactical.MoveProblem] `problem` in `params`).
        - `tactical.move.over_budget` - `path` (plus `exit` if set) exceeds remaining movement (`step` and `left` in
          `params`).
        - `tactical.move.nearer_enemy` - withdrawal or retreat steps closer to an initial adjacent enemy (`step` and
          `enemy` in `params`).
        - `tactical.move.no_clear_path` - withdrawal or retreat finishes adjacent to an initial enemy (`enemy` param).
        - `tactical.move.no_exit` - `exit` does not touch `path[-1]` or `path[-1]` lies outside `TacticalView.seen`.

    Events:
        [`TacticalTurnEvent`][osrlib.crawl.events.TacticalTurnEvent] when starting the turn,
        [`CombatantMovedEvent`][osrlib.crawl.events.CombatantMovedEvent] for squares walked,
        [`CombatantBlockedEvent`][osrlib.crawl.events.CombatantBlockedEvent] if halted by unseen terrain or an invisible
        creature, hazard and concentration events, and (when `exit` is crossed)
        [`CombatantLeftEvent`][osrlib.crawl.events.CombatantLeftEvent], turn-end `TacticalTurnEvent`, subsequent monster
        turns, and party flight ([`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent] and
        [`EvasionEvent`][osrlib.crawl.events.EvasionEvent] or pursuit).

    Examples:
        ```python
        from osrlib.crawl.commands import MoveCombatant

        # Two squares east, then out through the exit on the east side of (2, 0).
        leave = MoveCombatant(character_id="character-0001", path=((0, 0), (1, 0), (2, 0)), exit="3,0:west")
        print(leave.path[-1], leave.exit)
        # (2, 0) 3,0:west
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TACTICAL})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["move_combatant"] = "move_combatant"
    character_id: str = Field(min_length=1)
    """Session ID of the moving party member."""
    path: tuple[tuple[StrictInt, StrictInt], ...] = Field(min_length=1, max_length=512)
    """Ordered `(x, y)` coordinates starting at the member's current square (`1..512` entries; pass `(current_square,)`
    with `exit` set to exit without stepping elsewhere)."""
    exit: str | None = None
    """Exit edge key from [`edge_key`][osrlib.core.tactical.edge_key] (or
    [`exits_from`][osrlib.core.tactical.exits_from]) touching `path[-1]`, or `None` to remain on the battlefield."""


class EndTacticalTurn(Command):
    """End a party member's turn (or all acting party turns), or delay a turn under individual initiative.

    Pass `character_id` to end one member's turn, or omit `character_id` (`None`) to end all turns in
    [`TacticalView.acting`][osrlib.crawl.views.TacticalView.acting] at once. Any monster turns that follow resolve
    immediately inside this call. Under `Ruleset.individual_initiative`, pass `character_id` with `delay=True` before
    moving or acting to move that member to the end of the round's initiative order (allowed once per member per round).

    Modes:
        `tactical`

    Rejections:
        - `session.command.wrong_mode` - session is not in `tactical` mode.
        - `tactical.round.not_open` - no round is active; submit `DeclareTacticalRound` first.
        - `tactical.turn.delay_side_initiative` - `delay=True` submitted under side initiative.
        - `tactical.turn.delay_needs_actor` - `delay=True` submitted with `character_id=None`.
        - `tactical.turn.nobody_acting` - `character_id=None` submitted while `TacticalView.acting` is empty.
        - `tactical.actor.unknown` - `character_id` matches no combatant in the battle.
        - `tactical.actor.monster` - `character_id` belongs to a monster.
        - `tactical.actor.cannot_act` - member is dead, paralyzed, petrified, or asleep.
        - `tactical.actor.left_field` - member already exited the battlefield.
        - `tactical.actor.waiting` - member is waiting off-grid to enter.
        - `tactical.actor.not_on_field` - member is not placed, waiting, or exited.
        - `tactical.turn.not_yours` - member is not in `TacticalView.acting`.
        - `session.command.member_confused` - member is confused and didn't make the round's saving throw, so the
          session takes their turn.
        - `tactical.turn.finished` - member's turn is already complete this round.
        - `tactical.turn.already_delayed` - member already delayed once this round.
        - `tactical.turn.already_acting` - member has already moved or acted this turn and can no longer delay.

    Events:
        [`TacticalTurnEvent`][osrlib.crawl.events.TacticalTurnEvent] for ended, delayed, and newly started turns,
        followed by any monster turns ([`CombatantMovedEvent`][osrlib.crawl.events.CombatantMovedEvent] and actions),
        round-end [`TacticalRoundEvent`][osrlib.crawl.events.TacticalRoundEvent], and
        [`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent] if the battle concludes.

    Examples:
        ```python
        from osrlib.crawl.commands import EndTacticalTurn

        wait = EndTacticalTurn(character_id="character-0002", delay=True)
        everyone = EndTacticalTurn()
        print(wait.delay, everyone.character_id)
        # True None
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TACTICAL})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.VARIES
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["end_tactical_turn"] = "end_tactical_turn"
    character_id: str | None = Field(default=None, min_length=1)
    """Party member ID whose turn ends or delays, or `None` to end the turns of all members in `TacticalView.acting`."""
    delay: bool = False
    """`True` to move `character_id` to the end of the round's initiative order instead of ending their turn."""


class TacticalAction(_Model):
    """Action payload wrapped by [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction].

    Populate fields from [`preview_tactical_turn`][osrlib.crawl.tactical.preview_tactical_turn] (`attacks`,
    `body_attacks`, `doors`, `magic`, and `can_hide`). Shares field names and B/X resolution rules with
    [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration], adding `door_side`, `aim`, and `toward` for grid
    doors and area placement. Frozen (`extra="ignore"`).

    Examples:
        ```python
        from osrlib.crawl.commands import TacticalAction

        swing = TacticalAction(character_id="character-0001", action="attack", targets=("monster-0001",))
        print(swing.action, swing.targets, swing.back_stab)
        # attack ('monster-0001',) False

        fire_ball = TacticalAction(
            character_id="character-0002", action="cast", spell_id="fire_ball", spell_mode="damage", aim=(9, 4)
        )
        print(fire_ball.spell_id, fire_ball.aim)
        # fire_ball (9, 4)
        ```
    """

    model_config = ConfigDict(frozen=True, extra="ignore")

    character_id: str = Field(min_length=1)
    """Session ID of the acting party member."""
    action: Literal[
        "attack",
        "hide",
        "hold",
        "open_door",
        "close_door",
        "cast",
        "turn_undead",
        "use_item",
        "give_item",
        "wake",
        "ready_item",
    ]
    """Action kind:

    - `"attack"`: melee or missile weapon attack against the single target in `targets` (adjacent for melee, or `> 5'`
      within long range and line of sight for missiles; attacks on corpses in `TacticalView.bodies` auto-hit without a
      roll).
    - `"hide"`: roll hide in shadows when not adjacent to a visible able enemy.
    - `"hold"`: end the turn without acting.
    - `"open_door"` / `"close_door"`: open or close the door on `door_side` of the member's square.
    - `"cast"`: cast the spell declared in
      [`TacticalDeclaration.spell_id`][osrlib.crawl.commands.TacticalDeclaration.spell_id].
    - `"turn_undead"`: present a holy symbol to visible undead on the grid.
    - `"use_item"`: read a declared scroll, drink or administer a potion, activate a wand/staff/rod (`aim`/`toward` or
      `targets`), or throw an oil or holy-water flask at a monster or corpse in `targets`.
    - `"give_item"`: transfer `item_id` to an adjacent party member in `targets`.
    - `"wake"`: shake awake an adjacent party member in `targets` who is asleep from a *sleep* spell.
    - `"ready_item"`: ready the weapon or shield `item_id` names from the member's pack, as
      [`ReadyItem`][osrlib.crawl.commands.ReadyItem] does in an encounter, putting the shield away for a two-handed
      weapon, or the shield already worn and every wielded two-handed weapon away for a shield. It ends the member's
      turn, as a `"use_item"` does, and runs in the `"spells"` phase.
      [`TacticalTurnPreview.magic`][osrlib.crawl.tactical.TacticalTurnPreview.magic] lists one option for each weapon
      and shield in the pack. With
      [`Ruleset.readying_takes_action`][osrlib.core.ruleset.Ruleset.readying_takes_action] off, as
      [`EncounterView.readying_takes_action`][osrlib.crawl.views.EncounterView.readying_takes_action] shows, send a
      `ReadyItem` during the member's turn instead to ready for free, keeping the action and the movement. The action
      stays legal then and still ends the turn, and
      [`EncounterView.ready_items`][osrlib.crawl.views.EncounterView.ready_items] judges the command."""
    targets: tuple[str, ...] = Field(default=(), max_length=64)
    """Target combatant IDs (`1` ID for `"attack"`, thrown flasks, charged staff strikes, *sleep*, `"give_item"`,
    `"wake"`, and administered potions; `"attack"`, thrown flasks, and damaging spells also accept corpses from
    [`TacticalView.bodies`][osrlib.crawl.views.TacticalView.bodies]; ignored by `"hide"`, `"hold"`, `"ready_item"`, and
    door actions)."""
    weapon_id: str | None = None
    """Wielded weapon ID for `"attack"`, or `None` to select the first wielded weapon matching target distance.

    As in an abstract battle, a thrown weapon leaves the member's hand until the battle ends. The member recovers
    it if the party holds the field. If the party flees, the weapon stays in the pile where the battle took place."""
    ammunition_id: str | None = None
    """Ammunition stack ID for missile attacks (from
    [`TacticalAttackOption.ammunition_id`][osrlib.crawl.tactical.TacticalAttackOption.ammunition_id]), or `None` for
    plain ammunition."""
    back_stab: bool = False
    """`True` to attempt a thief back-stab (`+4` to hit and double damage; accepted on a surprise free round, from
    hiding, or from the rear arc of an engaged foe when
    [`Ruleset.back_stab_engaged_foe`][osrlib.core.ruleset.Ruleset.back_stab_engaged_foe] is `True`)."""
    door_side: Direction | None = None
    """Cardinal side (`NORTH`, `EAST`, `SOUTH`, or `WEST`) of the member's square holding the door for `"open_door"` and
    `"close_door"` (ignored by other actions)."""
    spell_id: str | None = None
    """Catalog ID of the spell being cast or read from a scroll (must match the member's `TacticalDeclaration` for
    `"cast"`)."""
    spell_mode: str | None = None
    """Selected spell mode key from
    [`TacticalMagicOption.spell_mode`][osrlib.crawl.tactical.TacticalMagicOption.spell_mode]."""
    reversed: bool = False
    """`True` when casting the reversed form (must match the member's `TacticalDeclaration` for `"cast"`)."""
    item_id: str | None = None
    """Magic-item instance ID or mundane gear catalog ID for `"use_item"`, `"give_item"`, and `"ready_item"`."""
    aim: tuple[StrictInt, StrictInt] | None = None
    """Placement coordinate `(x, y)` for aimed area spells and devices (see
    [`TacticalAimRule`][osrlib.crawl.tactical.TacticalAimRule]): center point for spheres/cubes (such as *fire ball*,
    *web*, *confusion*, and *haste*), origin point for point-targeted lines, or direction point for user-originating
    cones (`None` for caster-centered areas)."""
    toward: tuple[StrictInt, StrictInt] | None = None
    """Direction coordinate `(x, y)` (distinct from `aim`) for `line` areas originating at `aim`, such as *lightning
    bolt* (`None` for other shapes)."""


class TakeTacticalAction(Command):
    """Execute one party member's turn action in a tactical battle and end that member's turn.

    Resolves [`TacticalAction`][osrlib.crawl.commands.TacticalAction] immediately on the grid after any prior
    [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] calls:

    - **Melee and missile attacks**: melee reaches the eight adjacent squares
      ([`adjacent`][osrlib.core.tactical.adjacent]), negating shields from the target's rear arc
      ([`in_rear_arc`][osrlib.core.tactical.in_rear_arc]) and turning the target toward its first melee attacker since
      its last turn started; missiles and thrown flasks require range `> 5'` and
      [`has_line_of_sight`][osrlib.core.tactical.has_line_of_sight].
    - **Spells, items, and undead turning**: `"cast"` and scroll reads resolve the member's
      [`TacticalDeclaration`][osrlib.crawl.commands.TacticalDeclaration], checking grid range and line of sight for
      targeted spells, [`area_squares`][osrlib.core.tactical.area_squares] and
      [`Ruleset.aoe_friendly_fire`][osrlib.core.ruleset.Ruleset.aoe_friendly_fire] for areas, and adjacency for touch,
      potions, `"give_item"`, and `"wake"`. A `"ready_item"` readies a weapon or shield from the pack with the checks
      and the result of [`ReadyItem`][osrlib.crawl.commands.ReadyItem].
    - **Doors**: `"open_door"` and `"close_door"` apply [`OpenDoor`][osrlib.crawl.commands.OpenDoor] /
      [`CloseDoor`][osrlib.crawl.commands.CloseDoor] checks on map-derived battlefields (keyed locks require the acting
      member to carry the key; stuck doors cannot be forced in combat; single-target open-trigger traps fire on the
      opener) and update the grid via [`DerivedField.open_door`][osrlib.crawl.tactical.DerivedField.open_door]. Under
      `tactical_side_turns="phases"`, door actions stay in `"movement"` so allies acting afterward can walk through.

    Modes:
        `tactical`

    Rejections:
        - `session.command.wrong_mode` - session is not in `tactical` mode.
        - `tactical.round.not_open` - no round is active; submit `DeclareTacticalRound` first.
        - Actor and turn codes listed on [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant].
        - `tactical.action.casting` - member declared a spell or scroll read, and `action` is neither that cast/read nor
          `"hold"`.
        - `tactical.cast.undeclared` - `"cast"` or scroll read was not declared in `TacticalDeclaration` (or uses a
          different `reversed` form).
        - `tactical.cast.disrupted` - member's declared spell was disrupted earlier this round.
        - `tactical.phase.passed` - under `"phases"`, [`TacticalRound.phase`][osrlib.crawl.tactical.TacticalRound.phase]
          has already advanced past this action's phase.
        - `tactical.action.retreating` - member declared `"retreat"` and cannot attack or operate doors.
        - `battle.declaration.member_afraid` - frightened member attempted a door action instead of retreating.
        - `battle.declaration.member_deserting` - deserting retainer attempted an action while a player character
          stands. A deserter takes no action on the grid then: they move, or they end their turn.
        - `tactical.door.supplied_field` - door action attempted on a custom `SetBattlefield` map or on a hex.
        - `tactical.door.no_side` - door action omitted `door_side`.
        - `exploration.door.no_door` - no known door sits on `door_side` (returned for walls and undiscovered secret
          doors).
        - Door state rejections from `OpenDoor` / `CloseDoor`: `exploration.door.already_open`,
          `exploration.door.held`, `exploration.door.stuck`, `exploration.door.gate_refused`,
          `exploration.door.locked`, `exploration.door.already_closed`, and `exploration.door.wedged`.
        - `tactical.action.no_target` / `tactical.action.too_many_targets` - `"attack"`, thrown flask, staff strike, or
          *sleep* did not pass exactly one target ID.
        - `tactical.target.unknown` - target ID matches no non-invisible living monster, placed party member, or (for
          `"attack"`, thrown flasks, *raise dead*, and *neutralize poison*) valid corpse on the battlefield.
        - `tactical.action.not_adjacent` - melee attack, melee corpse blow, or staff strike targets a non-adjacent
          square.
        - `tactical.action.missile_adjacent` - missile attack or thrown flask targets an adjacent square.
        - `tactical.action.out_of_sight` - missile attack, thrown flask, or targeted spell lacks line of sight.
        - `tactical.action.slow_weapon_undeclared` - slow weapon or charged staff strike was not declared in
          `TacticalDeclaration.weapon_id`.
        - `tactical.aim.missing`, `tactical.aim.off_field`, `tactical.aim.blocked`, `tactical.aim.out_of_sight`,
          `tactical.aim.no_direction`, and `tactical.aim.out_of_range` - invalid area `aim` or `toward` coordinates.
        - Action-specific [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] rejections such as
          `battle.declaration.weapon_not_wielded`, `battle.declaration.back_stab_target_aware`,
          `combat.attack.out_of_range`, `battle.declaration.hide_in_front_rank`, `magic.cast.out_of_range`,
          `magic.cast.silenced_area`, `battle.declaration.member_out_of_reach`, and `items.device.inert`.
        - The rejections of [`ReadyItem`][osrlib.crawl.commands.ReadyItem] after its checks of the member, for a
          `"ready_item"`, such as `items.ready.not_weapon_or_shield` and `items.curse.stuck`.

    Events:
        [`CombatantFacedEvent`][osrlib.crawl.events.CombatantFacedEvent] for any orientation changes, followed by
        resolution events ([`AttackRolledEvent`][osrlib.core.events.AttackRolledEvent],
        [`SpellCastEvent`][osrlib.core.events.SpellCastEvent],
        [`HideAttemptedEvent`][osrlib.crawl.events.HideAttemptedEvent], door/trap events, and
        [`SpellDisruptedEvent`][osrlib.core.events.SpellDisruptedEvent] on hit casters), then turn-ending
        [`TacticalTurnEvent`][osrlib.crawl.events.TacticalTurnEvent] and any subsequent monster turns, round end, or
        battle end.

    Examples:
        ```python
        from osrlib.crawl.commands import TacticalAction, TakeTacticalAction

        shot = TakeTacticalAction(
            action=TacticalAction(character_id="character-0002", action="attack", targets=("monster-0003",))
        )
        print(shot.action.action, shot.action.targets)
        # attack ('monster-0003',)

        door = TacticalAction(character_id="character-0001", action="open_door", door_side="east")
        opening = TakeTacticalAction(action=door)
        print(opening.action.action, opening.action.door_side.value)
        # open_door east

        bolt = TakeTacticalAction(
            action=TacticalAction(
                character_id="character-0004",
                action="cast",
                spell_id="lightning_bolt",
                spell_mode="damage",
                aim=(6, 2),
                toward=(11, 2),
            )
        )
        print(bolt.action.aim, bolt.action.toward)
        # (6, 2) (11, 2)
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.TACTICAL})
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.VARIES
    command_order_fields: ClassVar[tuple[str, ...]] = ("action.character_id",)

    command_type: Literal["take_tactical_action"] = "take_tactical_action"
    action: TacticalAction
    """Action specification to validate and resolve."""


class SetBattlefield(Command):
    """Referee: stage or replace an encounter's tactical map with a custom battlefield.

    Supplies a [`Battlefield`][osrlib.core.tactical.Battlefield] in place of the dungeon-derived map from
    [`derive_field`][osrlib.crawl.tactical.derive_field], or of the
    [`open_field`][osrlib.crawl.tactical.open_field] on a hex, and places combatants deterministically via
    [`place_combatants`][osrlib.crawl.tactical.place_combatants] with zero RNG draws:

    - In `encounter` mode, or in `battle` mode on a hex, with
      [`Ruleset.combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] set to `"tactical"`: stores the map on the
      encounter for when the fight reaches the grid.
    - In `tactical` mode before the grid's first round is declared (and before any monster surprise round on it):
      replaces the map and re-places all combatants immediately. Groups still approaching on a hex keep their distance.

    Custom battlefields have no underlying dungeon cells, doors, or cell hazards, so fleeing across an exit leaves the
    party on its current dungeon cell without directional pursuit. On a hex, the party can run for a day and end on
    another hex, and that day of flight discards the map.

    Modes:
        `encounter`, `tactical`. Under a tactical ruleset, battle too. The class's allowed modes leave battle out,
        because an abstract ruleset refuses the command there.

    Rejections:
        - `session.command.wrong_mode` - session is in any other mode, or in `battle` mode with
          `Ruleset.combat_mode` set to `"abstract"`.
        - `tactical.field.abstract` - session is in `encounter` mode, and `Ruleset.combat_mode` is `"abstract"`.
        - `tactical.field.round_declared` - submitted in `tactical` mode after `DeclareTacticalRound` opened the grid's
          first round or a monster surprise round ran on it.
        - `tactical.field.bad_anchor` - `party_anchor` or `monster_anchor` is out of bounds or blocked (`anchor` param
          is `"party"` or `"monsters"`).
        - `tactical.field.same_anchors` - `party_anchor` equals `monster_anchor`.

    Events:
        [`BattlefieldSetEvent`][osrlib.crawl.events.BattlefieldSetEvent], plus in `tactical` mode one
        [`CombatantPlacedEvent`][osrlib.crawl.events.CombatantPlacedEvent] per placed combatant.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield
        from osrlib.crawl.commands import SetBattlefield

        # A hall 40' by 10' with a pillar in the middle and a way out at the west end.
        hall = Battlefield(width=8, height=2, blocked=((4, 0),), exits=("0,0:west", "0,1:west"))
        command = SetBattlefield(battlefield=hall, party_anchor=(1, 0), monster_anchor=(7, 1))
        print(command.battlefield.width, command.monster_anchor)
        # 8 (7, 1)
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.ENCOUNTER, SessionMode.TACTICAL})
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    @classmethod
    def allowed_modes_under(cls, ruleset: Ruleset) -> frozenset[SessionMode]:
        """`encounter` and `tactical`, and with `combat_mode="tactical"` also `battle`, on the way to the grid."""
        if ruleset.combat_mode != "tactical":
            return cls.allowed_modes
        return cls.allowed_modes | {SessionMode.BATTLE}

    command_type: Literal["set_battlefield"] = "set_battlefield"
    battlefield: Battlefield
    """Custom [`Battlefield`][osrlib.core.tactical.Battlefield] for the fight."""
    party_anchor: tuple[StrictInt, StrictInt]
    """Unblocked in-bounds `(x, y)` anchor square where the party forms ranks facing `monster_anchor`."""
    monster_anchor: tuple[StrictInt, StrictInt]
    """Unblocked in-bounds `(x, y)` anchor square around which monsters are placed (distinct from `party_anchor`)."""


class GrantItem(Command):
    """Referee: give an item to a member or place it on the ground.

    Use it to hand out a reward, a found item, a starting kit, or a potion the party buys
    from a shop your game runs. The command charges nothing. To charge a price, also send
    [`RemoveCoins`][osrlib.crawl.commands.RemoveCoins]. This command is legal in every mode except `returning`.

    The session creates a magic item the same way it creates treasure. The item arrives
    unidentified.
    [`instantiate_magic_item`][osrlib.core.treasure.instantiate_magic_item] rolls whatever the
    item's page leaves to chance, like a wand's charges, on
    [`TREASURE_STREAM`][osrlib.core.treasure.TREASURE_STREAM]. A mundane grant makes no draws.
    To grant a spell scroll with the spells you choose, list them in `spell_ids`, and the scroll
    draws none for its spells.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.grant.no_floor` - a grant in town needs a recipient.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.unknown_item` - `item_id` matches no item in the session's
          [`effective_equipment`][osrlib.crawl.session.GameSession.effective_equipment]
          catalog or the magic item catalog.
        - `session.command.scroll_spells` - `spell_ids` can't go on the item. The `item` param
          names the item and the `reason` param says why: `not_a_scroll` when the item isn't a
          spell scroll, `spell_count` when the number of spells isn't the number the scroll
          holds, `unknown_spell` when a spell isn't in the session's
          [`effective_spells`][osrlib.crawl.session.GameSession.effective_spells] catalog,
          `spell_list` when a spell is on neither the magic-user nor the cleric list, and
          `mixed_lists` when the spells come from both. The session checks them in that order.

    Events:
        A grant to the ground emits [`LootDroppedEvent`][osrlib.crawl.events.LootDroppedEvent]
        with code `exploration.loot.placed`. A direct grant emits
        [`ItemAcquiredEvent`][osrlib.crawl.events.ItemAcquiredEvent] with `origin="grant"`.
        Both list a catalog ID for each mundane item and an instance ID for each magic item in `item_ids`.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["grant_item"] = "grant_item"
    character_id: str | None = Field(default=None, exclude_if=is_none)
    """Omit to add the grant to the pile on the party's hex or dungeon cell.

    To give it directly to a member, pass [`MemberView.id`][osrlib.crawl.views.MemberView.id].
    A grant in town always needs a recipient. In a trigger or quest, use
    [`CharacterSpec.id`][osrlib.crawl.adventure.CharacterSpec.id] or a selector such as
    [`"@first"`][osrlib.crawl.triggers.FIRST_LIVING_SELECTOR] for the first living member whose
    pack the players can see."""
    item_id: str
    """Which item to create, by id. The session looks first in its
    [`effective_equipment`][osrlib.crawl.session.GameSession.effective_equipment] catalog. That
    catalog has the built-in ids from [`load_equipment`][osrlib.data.load_equipment] (see the
    [equipment id index](https://mmacy.github.io/osrlib-python/reference/content-ids/equipment/))
    and the ids the adventure bundles. Then it looks in the magic item catalog from
    [`load_magic_items`][osrlib.data.load_magic_items] (see the
    [magic item id index](https://mmacy.github.io/osrlib-python/reference/content-ids/magic-items/))."""
    quantity: int = Field(default=1, ge=1, le=1_000)
    """How many to place, from 1 to 1,000, counted as single items rather than as purchase lots.
    `quantity=6` grants six torches, the same number one lot of torches from
    [`PurchaseEquipment`][osrlib.crawl.commands.PurchaseEquipment] delivers. For a magic
    item, it's the number of separate magic items to create, each with its own instance id
    and its own rolls. `quantity=2` of a bundle of arrows +1 grants two bundles. To grant more
    than 1,000, send the command again."""
    spell_ids: tuple[str, ...] = Field(default=(), max_length=7)
    """The spells on a granted spell scroll, in the order the scroll lists them, or empty, the
    default, to roll them. The OSE SRD's page on scrolls says "The referee may choose the spells or
    may roll for them randomly." A spell can appear more than once. The item has to be a spell
    scroll, the number of spells has to be the number it holds, and the spells have to be in the
    session's spell catalog and all on the magic-user list or all on the cleric list, which makes
    the scroll arcane or divine. The session refuses anything else with
    `session.command.scroll_spells`, and [`validate_adventure`][osrlib.crawl.adventure.validate_adventure]
    refuses it in a consequence or a reward. With `quantity` above 1, every scroll gets these spells.

    The scroll arrives unidentified, and the player view hides its spells until it's identified,
    exactly as it hides rolled ones."""


class GrantCoins(Command):
    """Referee: give coins to a member or place them on the ground.

    Use it to pay out a reward. This command is legal in every mode except `returning`.
    Set `coins` for a fixed sum or `coins_dice` for a rolled amount. Setting both or neither fails validation.

    A rolled grant draws its dice from [`ADJUDICATION_STREAM`][osrlib.crawl.session.ADJUDICATION_STREAM], the stream
    [`RollDice`][osrlib.crawl.commands.RollDice] uses, after every check has passed, so a refused grant draws nothing
    and the rules' streams draw as they would without the command. The command log records the command with its
    expression, and a replay executes it at the same place in that stream, so it rolls the same coins. A grant with
    `coins` draws nothing.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.grant.no_floor` - a grant in town needs a recipient.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `items.coins.nothing_named` - `coins` has no coins. As a trigger's consequence or a
          quest's reward, the interpreter drops the refused grant with a note.

    Events:
        For a rolled grant, only the referee sees the initial
        [`DiceRolledEvent`][osrlib.crawl.events.DiceRolledEvent] with the expression and dice.
        Players see the coins and their value in a [`LootDroppedEvent`][osrlib.crawl.events.LootDroppedEvent]
        with code `exploration.loot.placed` for a pile or an
        [`ItemAcquiredEvent`][osrlib.crawl.events.ItemAcquiredEvent] with `origin="grant"` for a member.

    Examples:
        ```python
        from osrlib.crawl.commands import GrantCoins
        from osrlib.crawl.triggers import FIRST_LIVING_SELECTOR

        idol = GrantCoins(character_id=FIRST_LIVING_SELECTOR, coins_dice="1d6x100", denomination="gp")
        print(idol.coins, idol.coins_dice, idol.denomination)
        # None 1d6x100 gp
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["grant_coins"] = "grant_coins"
    character_id: str | None = Field(default=None, exclude_if=is_none)
    """Omit to add the grant to the pile on the party's hex or dungeon cell.

    To give it directly to a member, pass [`MemberView.id`][osrlib.crawl.views.MemberView.id].
    A grant in town always needs a recipient. In a trigger or quest, use
    [`CharacterSpec.id`][osrlib.crawl.adventure.CharacterSpec.id] or a selector such as
    [`"@first"`][osrlib.crawl.triggers.FIRST_LIVING_SELECTOR] for the first living member whose
    pack the players can see."""
    coins: Coins | None = None
    """The coins to grant by denomination, or `None` when `coins_dice` rolls them. A direct grant can
    overload a member. Omit `character_id` to let the party take what fits using
    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure]."""
    coins_dice: str | None = None
    """How many coins of `denomination` to grant, as a dice expression such as `"1d6x100"` or `"3d6"`, or `None` when
    `coins` states them. The session rolls it when the command runs, and a roll below 1 counts as 1. A malformed
    expression, one that can roll more than 1,000,000, and one that can't roll above 0, such as `"1d4-10"`, fail
    validation when you construct the command. Only the referee sees the expression."""
    denomination: Literal["cp", "sp", "ep", "gp", "pp"] = "gp"
    """The coins `coins_dice` counts: `"cp"`, `"sp"`, `"ep"`, `"gp"`, the default, or `"pp"`. A grant with `coins`
    doesn't read it."""

    @field_validator("coins_dice")
    @classmethod
    def _coins_dice_bounded(cls, value: str | None) -> str | None:
        return value if value is None else _bounded_dice(value, _GRANT_COINS_LIMIT, "a grant of coins is")

    @model_validator(mode="after")
    def _coins_or_dice(self) -> GrantCoins:
        if (self.coins is None) == (self.coins_dice is None):
            raise ValueError("exactly one of coins or coins_dice is required")
        return self


class GrantValuable(Command):
    """Referee: give a gem or piece of jewellery to a member or place it on the ground.

    Use this for a reward such as a pearl worth 100 gp. The new
    [`ValuableInstance`][osrlib.core.items.ValuableInstance] has its own ID and counts toward encumbrance once carried.
    The grant costs nothing, takes no time, and awards no XP itself. A piece placed on the ground counts as new
    treasure when the party picks it up. A direct grant to a player character during a trip counts toward
    the return award if the party brings it home.

    With `value_gp` set, the command draws nothing. With `value_gp` left `None`, the session rolls the value on the
    OSE SRD's tables, as treasure generation does: a gem on the d20 Gem Values table (10, 50, 100, 500, or 1,000 gp),
    and jewellery at 3d6 x 100 gp. The roll draws from
    [`TREASURE_STREAM`][osrlib.core.treasure.TREASURE_STREAM], as a granted magic item's rolls do, after every check
    has passed.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.grant.no_floor` - a grant in town needs a recipient.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.valuable_id` - `id` can't name a valuable. The `reason` param is `item_id` when an item in
          the equipment or magic-item catalog has it, and `instance_id` when it's shaped like an instance id the
          session gives out, such as `"valuable-0002"`.

    Events:
        A grant to the ground emits [`LootDroppedEvent`][osrlib.crawl.events.LootDroppedEvent]
        with code `exploration.loot.placed`. A direct grant emits
        [`ItemAcquiredEvent`][osrlib.crawl.events.ItemAcquiredEvent] with `origin="grant"` and
        any authored `id` in `valuable_authored_ids`. Both events include the instance ID in `item_ids`,
        the kind in `item_names`, and any name and phrase in `valuable_names` and `valuable_phrases`.

    Examples:
        ```python
        from osrlib.crawl.commands import GrantValuable
        from osrlib.crawl.triggers import FIRST_LIVING_SELECTOR

        pearl = GrantValuable(character_id=FIRST_LIVING_SELECTOR, kind="gem", name="Black pearl", value_gp=100)
        rolled = GrantValuable(character_id=FIRST_LIVING_SELECTOR, kind="jewellery")
        print(pearl.value_gp, rolled.value_gp)
        # 100 None
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["grant_valuable"] = "grant_valuable"
    character_id: str | None = Field(default=None, exclude_if=is_none)
    """Omit to add the grant to the pile on the party's hex or dungeon cell.

    To give it directly to a member, pass [`MemberView.id`][osrlib.crawl.views.MemberView.id].
    A grant in town always needs a recipient. In a trigger or quest, use
    [`CharacterSpec.id`][osrlib.crawl.adventure.CharacterSpec.id] or a selector such as
    [`"@first"`][osrlib.crawl.triggers.FIRST_LIVING_SELECTOR] for the first living member whose
    pack the players can see."""
    kind: Literal["gem", "jewellery"]
    """Whether the piece is a gem or jewellery. It picks the table a rolled value comes from and the weight a piece
    with no `weight_coins` has, and the players see it as the piece's name in `item_names`."""
    name: str = Field(default="", max_length=200)
    """The name the players see, such as `"Black pearl"`, at most 200 characters, or empty for a piece named only by its
    kind, as a rolled one is. It works as [`ValuableSpec.name`][osrlib.crawl.dungeon.ValuableSpec.name] does, and the
    player view and the event show it."""
    phrase: str = Field(default="", max_length=200)
    """What to call the piece in the middle of a sentence, such as `"the hermit's pearl"`, at most 200 characters, or
    empty for the phrase osrlib makes from `name`. It works as
    [`ValuableSpec.phrase`][osrlib.crawl.dungeon.ValuableSpec.phrase] does, and the players see it."""
    value_gp: StrictInt | None = Field(default=None, ge=0, le=1_000_000)
    """What the piece is worth in gold pieces, a whole number from 0 to 1,000,000, or `None`, the default, to roll it on
    the tables for `kind`. It sells for this much in town. Once the member carries the piece, the players see its
    value in the inventory's `valuables`, as they see the value of a piece taken from a cache. The
    `ItemAcquiredEvent` for the grant doesn't include it."""
    weight_coins: StrictInt | None = Field(default=None, ge=0, le=10_000)
    """What the piece weighs in coins, a whole number from 0 to 10,000, or `None`, the default, for the weight the
    treasure encumbrance rows give its kind: 1 coin for a gem and 10 for a piece of jewellery, as for a rolled piece."""
    id: str = Field(default="", max_length=200)
    """The id you give the piece, like `"signet_ring"`, at most 200 characters, so a trigger, a condition, or a removal
    can name it, as [`ValuableSpec.id`][osrlib.crawl.dungeon.ValuableSpec.id] names a piece placed in a cache. Empty,
    the default, for a piece nothing names. The member's piece has it in
    [`authored_id`][osrlib.core.items.ValuableInstance.authored_id].

    In a consequence or a reward, [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] holds it to the
    rules of `ValuableSpec.id`, so two grants need two ids, even when only one of them can ever run: no cache valuable
    and no other `GrantValuable` in the adventure has it, no item in the
    equipment or magic-item catalog has it, and it isn't shaped like an instance id. One command can still make several
    pieces with one id: `"@party"` gives each member one, and a repeatable trigger grants another each time. Then a
    condition holds while any member carries one of them, and a removal takes one.

    The serialized command has the key only when it's set."""

    @model_serializer(mode="wrap")
    def _omit_unset_id(self, handler: SerializerFunctionWrapHandler):
        # A grant with no id serializes as it did before the field existed, so command logs, saves, adventure
        # documents, and golden files don't change. No return annotation, so pydantic keeps the fields' schema.
        dumped = handler(self)
        if not self.id:
            dumped.pop("id", None)
        return dumped


class RemoveItem(Command):
    """Referee: take an item away from a member, the inverse of [`GrantItem`][osrlib.crawl.commands.GrantItem].

    Use it when your game takes something the party has: armour a shop buys back, a quest
    item used up when the quest completes, or an offering left on an altar. The item is
    destroyed, not dropped, so the party can't pick it back up. When your game pays for the
    item, also send [`GrantCoins`][osrlib.crawl.commands.GrantCoins]. This command is legal in
    every mode except `returning`.

    Name the item in `item_id`, by one of three kinds of id. A mundane item, like a torch, has a
    catalog id, and a member can carry several units of it. Set `quantity` to the number of units
    to take. A magic item or a valuable has an instance id, which names one item, so `quantity`
    stays 1. A gem or piece of jewellery that the adventure placed or granted with an
    authored id, a [`ValuableSpec.id`][osrlib.crawl.dungeon.ValuableSpec.id] or a
    [`GrantValuable.id`][osrlib.crawl.commands.GrantValuable.id], can also be named by that id, which is how a
    trigger or a quest in the adventure document takes it, since the document can't know its instance id. A valuable is
    one object, so `quantity` stays 1 for an authored id too.

    The session takes an equipped item off before it removes it. Any effect the item attached
    ends, as it would with [`UnequipItem`][osrlib.crawl.commands.UnequipItem]. A revealed
    curse doesn't stop the removal, because a curse stops only the bearer from taking the item
    off. The command makes no draws and takes no time.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `items.remove.not_carried` - the member doesn't carry `quantity` units of
          `item_id`, or `item_id` is an instance id or a valuable's authored id and `quantity` isn't 1.

    Events:
        [`ItemsRemovedEvent`][osrlib.crawl.events.ItemsRemovedEvent] with the removed
        items. It lists a valuable by its instance id, even when the command named it by its authored id. When an
        equipped magic item's effects end, their events come first.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["remove_item"] = "remove_item"
    character_id: str
    """The member who loses the item, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]. A command you issue yourself has a
    member id here, and the session refuses any other value with `session.command.unknown_member`.
    A consequence or a reward in an adventure document has a selector instead, because the
    session assigns member ids when it starts. `"@party"` takes the item from every living
    member, `"@first"` from the first living member, and `"@carrier"` from the first living
    member in marching order who carries it. The trigger and quest interpreter replaces the
    selector with member ids before it issues the command.

    With `"@carrier"`, `item_id` can also be a magic item's catalog id. The interpreter then replaces
    it, too, with the instance id of the item it takes, as
    [`CARRIER_SELECTOR`][osrlib.crawl.triggers.CARRIER_SELECTOR] describes.

    A consequence or a reward can also name one of the adventure's characters by
    [`CharacterSpec.id`][osrlib.crawl.adventure.CharacterSpec.id], for a companion, as
    [`PARTY_SELECTOR`][osrlib.crawl.triggers.PARTY_SELECTOR] describes."""
    item_id: str
    """Which item to take. A mundane item's catalog id, like `"torch"`, takes units from the
    member's pack first and then from what the member has equipped. A magic item's or a
    valuable's instance id, like `"magic-item-0003"` or `"valuable-0002"`, takes that one
    item. The session refuses a magic item's catalog id with `items.remove.not_carried`,
    because two copies of a magic item can differ. Read instance ids from the member's
    inventory in the referee view. In a trigger's consequences or a quest's rewards, write the
    catalog id with `"@carrier"`, or with a companion's [`CharacterSpec.id`][osrlib.crawl.adventure.CharacterSpec.id],
    which picks the instance.

    A valuable's authored id, the [`ValuableSpec.id`][osrlib.crawl.dungeon.ValuableSpec.id] or
    [`GrantValuable.id`][osrlib.crawl.commands.GrantValuable.id] the adventure gave it, like `"abbot_seal_ring"`, takes
    the piece the member carries with that [`authored_id`][osrlib.core.items.ValuableInstance.authored_id]. Write it
    this way in a trigger's consequences or a quest's rewards, with `"@carrier"` to take the piece from whoever has
    it."""
    quantity: int = Field(default=1, ge=1)
    """How many units of a mundane item to take. It has to be 1 for an instance id and for a valuable's authored id,
    because each names one object. [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] refuses an
    authored removal of a valuable with a larger quantity, and the session refuses one you issue with
    `items.remove.not_carried`."""


class RemoveCoins(Command):
    """Referee: take coins out of a member's purse, the inverse of [`GrantCoins`][osrlib.crawl.commands.GrantCoins].

    Use it to charge a price, a toll, or a bribe. Set exactly one of two fields:

    - `coins` takes exactly the coins you name. It doesn't make change between denominations, so a member who has gold
      but no silver can't pay 5 sp this way.
    - `value_cp` takes a value in copper pieces from whatever coins the member carries, and makes change. The purse
      pays with its smallest coins first and takes the change back as the fewest coins, as
      [`CoinPurse.spend`][osrlib.core.items.CoinPurse.spend] does for a purchase. A member with 10 gp who pays
      `value_cp=50`, the value of 5 sp, pays 1 gp and gets 1 ep back. Write a toll in an adventure document this
      way, because you can't know which coins the party will carry.

    Change can leave the member carrying more coins than before, because the fewest coins worth the change can
    outnumber the coins paid. Each coin weighs 1, so a payment can add weight, and it can make a bag of holding take
    treasure and identify it, as any command can that leaves more than 600 coins of treasure outside the member's
    identified bags.

    This command is legal in every mode except `returning`. It makes no draws and takes no time.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `items.coins.insufficient` - the purse has fewer coins of some denomination than
          `coins` asks for.
        - `items.coins.insufficient_value` - the purse is worth less than `value_cp`.
        - `items.coins.nothing_named` - `coins` has no coins.

    Events:
        [`ItemsRemovedEvent`][osrlib.crawl.events.ItemsRemovedEvent] with the coins that left the purse, and, for a
        payment by `value_cp`, the change that came back.

    Examples:
        ```python
        from osrlib.crawl.commands import RemoveCoins

        toll = RemoveCoins(character_id="@first", value_cp=50)  # 5 sp, paid from any coins
        print(toll.model_dump(mode="json", exclude={"source"}))
        # {'command_type': 'remove_coins', 'character_id': '@first', 'coins': None, 'value_cp': 50}
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["remove_coins"] = "remove_coins"
    character_id: str
    """The member whose purse pays, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]. A command you issue yourself has a
    member id here, and the session refuses any other value with `session.command.unknown_member`.
    A consequence or a reward in an adventure document has a party selector instead,
    `"@party"` for every living member or `"@first"` for the first living member, because the
    session assigns member ids when it starts. The trigger and quest interpreter replaces the selector
    with member ids before it issues the command.

    A consequence or a reward can also name one of the adventure's characters by
    [`CharacterSpec.id`][osrlib.crawl.adventure.CharacterSpec.id], for a companion, as
    [`PARTY_SELECTOR`][osrlib.crawl.triggers.PARTY_SELECTOR] describes."""
    coins: Coins | None = None
    """The coins to take, by denomination, or `None` when `value_cp` sets the price. The purse must have at least
    this many coins of each denomination."""
    value_cp: int | None = Field(default=None, ge=1, le=100_000_000)
    """The price in copper pieces, from 1 to 100,000,000 (1,000,000 gp), or `None` when `coins` names the coins. A gold
    piece is 100 cp, a silver piece 10 cp, and an electrum piece 50 cp. The purse must be worth at least this much,
    and it makes change."""

    @model_validator(mode="after")
    def _coins_or_value(self) -> RemoveCoins:
        if (self.coins is None) == (self.value_cp is None):
            raise ValueError("set exactly one of coins or value_cp")
        return self


class SetCarryingTreasure(Command):
    """Referee: record whether a member is carrying a significant amount of treasure, for basic encumbrance.

    The OSE SRD's basic encumbrance sets the movement rate from the armour worn "and whether they are carrying a
    significant amount of treasure (as judged by the referee)". This command records that judgment in
    [`Character.carrying_treasure`][osrlib.core.character.Character.carrying_treasure]. While it's true, the member
    moves at the "Carrying Treasure" rate: 90' unarmoured, 60' in light armour, and 30' in heavy armour. osrlib has no
    weight threshold for the judgment and never sets it by itself, so send this command when your referee, or a rule
    of your game, decides. The judgment doesn't change the maximum load: a member carrying more than 1,600 coins
    of treasure can't move either way.

    Under detailed encumbrance and with encumbrance off, the session records the judgment and the movement rate
    doesn't change, because those options don't read it. The judgment is part of the character, so it stays in a
    save and comes back with [`load_game`][osrlib.persistence.load_game]. Setting the value the member already has
    changes nothing and emits no event. This command is legal in every mode except `returning`.
    It makes no draws and takes no time.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_member` - `character_id` matches no party member.

    Events:
        [`CarryingTreasureSetEvent`][osrlib.crawl.events.CarryingTreasureSetEvent] when the judgment changes.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["set_carrying_treasure"] = "set_carrying_treasure"
    character_id: str
    """The member the judgment is about, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""
    carrying: bool
    """True when the member is carrying a significant amount of treasure, and false to clear the judgment.
    Read the current judgment from
    [`EncumbranceView.carrying_treasure`][osrlib.crawl.views.EncumbranceView.carrying_treasure]."""


class DamageMember(Command):
    """Referee: deal damage to a party member, for a ruling that osrlib doesn't model.

    Use it for a fall into a pit that isn't an authored trap, a trap you roll by hand, a blow from something the game
    doesn't simulate, or a penalty that the OSE SRD leaves "at the referee's discretion". Send the damage in `amount`,
    or have the session roll it with `amount_dice`. Set exactly one of the two.

    The damage goes through [`deal_damage`][osrlib.core.combat.deal_damage], as a trap's or a spell's damage does, so
    everything that follows damage follows from it: a member at 0 hit points dies, the session records the death
    with the cause `damage`, a destructive source destroys what the dead member carried, and the session ends in
    `game_over` when nobody is left standing. The member's damage reductions that count each die don't apply,
    because the command has no dice, so apply a *resist fire* in your ruling. The command checks no immunity.

    The players see the damage as they see any damage with no attacker, such as a trap's: a player-visible
    [`DamageDealtEvent`][osrlib.core.events.DamageDealtEvent] with `attacker_id` set to `None`. The events
    don't identify the referee as the cause, and the command has no field for a reason. Read the command's `source`
    from [`GameSession.command_log`][osrlib.crawl.session.GameSession.command_log] when you need to know.

    In a battle, damage above 0 ends the member's attempt to hide, as it does in a round. A death can change the
    party's ranks, and then a [`PartyRanksChangedEvent`][osrlib.crawl.events.PartyRanksChangedEvent] states the new
    ranks after the damage's events, as it does after any command sent between rounds that changes them. When the
    damage leaves nobody standing, a [`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent] with the code
    `battle.ended.defeat` comes before the [`GameOverEvent`][osrlib.crawl.events.GameOverEvent].

    In a tactical battle with a round open, the session settles the turn order after this command, as it does
    after every accepted command. When the damage kills the member whose turn it is, the turn passes on, and the
    monsters' turns that follow run inside this command. When nobody left in the round can act, the round ends
    inside this command: the clock advances a round, and the end-of-round rules run. The events of those turns
    and of the round's end follow the command's own.

    The command takes no time. It draws nothing, except that `amount_dice` draws its dice from
    [`ADJUDICATION_STREAM`][osrlib.crawl.session.ADJUDICATION_STREAM], and that when a destructive source kills a
    member who carries magic items and the ruleset's
    [`magic_item_death_save`][osrlib.core.ruleset.Ruleset.magic_item_death_save] is on, each item's saving throw
    draws from [`ADJUDICATION_STREAM`][osrlib.crawl.session.ADJUDICATION_STREAM], the stream `RollDice` uses, so
    the rules' streams draw as they would without the command. The items save versus death. The command is legal
    in every mode except `returning`.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `party.member.dead` - the member is already dead.

    Events:
        With `amount_dice`, a referee-visible [`DiceRolledEvent`][osrlib.crawl.events.DiceRolledEvent] first. Then
        the events of [`deal_damage`][osrlib.core.combat.deal_damage]: a
        [`DamageDealtEvent`][osrlib.core.events.DamageDealtEvent] and a player-visible
        [`HitPointsReportedEvent`][osrlib.core.events.HitPointsReportedEvent], then the events of the death when the
        damage kills, and an [`EquipmentDestroyedEvent`][osrlib.core.events.EquipmentDestroyedEvent] when a
        destructive source killed a member who carried something. In a battle, a
        [`PartyRanksChangedEvent`][osrlib.crawl.events.PartyRanksChangedEvent] follows when the ranks changed.

    Examples:
        ```python
        from osrlib.core.monsters import Element
        from osrlib.crawl.commands import DamageMember

        fall = DamageMember(character_id="character-0001", amount=4)
        brazier = DamageMember(character_id="character-0002", amount=3, element=Element.FIRE)
        print(fall.amount, brazier.element)
        # 4 fire
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["damage_member"] = "damage_member"
    character_id: str
    """The member who takes the damage, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. A consequence or a
    reward in an adventure document has a party selector instead, `"@party"` for every living member or `"@first"`
    for the first living member, as a grant has. With `"@party"`, the interpreter issues one command for each living
    member, in marching order, and each rolls its own `amount_dice`.

    A consequence or a reward can also name one of the adventure's characters by
    [`CharacterSpec.id`][osrlib.crawl.adventure.CharacterSpec.id], for a companion, as
    [`PARTY_SELECTOR`][osrlib.crawl.triggers.PARTY_SELECTOR] describes."""
    amount: int | None = Field(default=None, ge=1, le=1_000)
    """The damage, from 1 to 1,000 hit points, or `None` when `amount_dice` rolls it. A member whose hit points it
    takes to 0 dies. Set exactly one of `amount` and `amount_dice`."""
    amount_dice: str | None = None
    """The damage as a dice expression, such as `"1d6"` for a falling stone or `"2d6"`, or `None` when `amount` states
    it. The session rolls it on [`ADJUDICATION_STREAM`][osrlib.crawl.session.ADJUDICATION_STREAM] after every check
    has passed, and a roll below 1 counts as 1. A referee-visible
    [`DiceRolledEvent`][osrlib.crawl.events.DiceRolledEvent] with the dice comes before the damage's events, and the
    players see the damage, not the dice. A malformed expression, one that can roll more than 1,000, and one that
    can't roll above 0 fail validation when the command is constructed. The total is dealt as one amount, so a
    damage reduction that counts each die doesn't apply, as for `amount`."""
    element: Element | None = None
    """The damage's element, such as `fire` or `acid`, or `None` for physical damage. Fire and acid count against the
    regeneration of a member who wears a ring of regeneration, so that ring can't heal the damage. The element is in
    the `DamageDealtEvent`'s `keys`."""
    destructive: bool = False
    """True when a kill destroys what the member carried, as a dragon's breath does. The member's mundane items and
    coins are destroyed, and each magic item saves versus death when the ruleset's `magic_item_death_save` is on. An
    item that saves goes to the pile on the party's dungeon cell or hex."""

    @field_validator("amount_dice")
    @classmethod
    def _amount_dice_bounded(cls, value: str | None) -> str | None:
        return value if value is None else _bounded_dice(value, _HARM_LIMIT, "the damage is")

    @model_validator(mode="after")
    def _amount_or_dice(self) -> DamageMember:
        if (self.amount is None) == (self.amount_dice is None):
            raise ValueError("exactly one of amount or amount_dice is required")
        return self


class HealMember(Command):
    """Referee: restore a party member's hit points, for healing from a source outside the rules catalogue.

    Use it for a healing spring, a blessing, or another ruling that gives back hit points. The healing goes through
    [`apply_healing`][osrlib.core.combat.apply_healing], as a potion's or a cure spell's does, up to the member's
    maximum. A member at full hit points heals 0, and the command is still accepted.

    The conditions that block healing still apply, and the session refuses the command when one would block it, so
    nothing changes. A dead member can't be healed this way. Bring the member back with *raise dead* or remove the
    member. A `weakened` member, such as one just raised from the dead, heals nothing from any source, and a
    `diseased` member heals nothing from a `magical` source.

    The players see the healing as they see any healing: a player-visible
    [`HealingAppliedEvent`][osrlib.core.events.HealingAppliedEvent]. The events don't identify the referee as
    the cause. The command takes no time, and it draws nothing unless `amount_dice` rolls the healing, which draws
    from [`ADJUDICATION_STREAM`][osrlib.crawl.session.ADJUDICATION_STREAM]. It's legal in every mode except `returning`.
    Set exactly one of `amount` and `amount_dice`.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `party.member.dead` - the member is dead.
        - `party.heal.blocked` - a condition blocks the healing. The `reason` param is `weakened`, or `diseased` for
          `magical` healing.

    Events:
        With `amount_dice`, a referee-visible [`DiceRolledEvent`][osrlib.crawl.events.DiceRolledEvent] first. Then a
        [`HealingAppliedEvent`][osrlib.core.events.HealingAppliedEvent] with the hit points restored, then a
        player-visible [`HitPointsReportedEvent`][osrlib.core.events.HitPointsReportedEvent].
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["heal_member"] = "heal_member"
    character_id: str
    """The member who heals, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. A consequence or a reward in an
    adventure document has a party selector instead, `"@party"` for every living member or `"@first"` for the first
    living member. With `"@party"`, the interpreter issues one command for each living member, in marching order, and
    each rolls its own `amount_dice`.

    A consequence or a reward can also name one of the adventure's characters by
    [`CharacterSpec.id`][osrlib.crawl.adventure.CharacterSpec.id], for a companion, as
    [`PARTY_SELECTOR`][osrlib.crawl.triggers.PARTY_SELECTOR] describes."""
    amount: int | None = Field(default=None, ge=1, le=1_000)
    """The hit points to restore, from 1 to 1,000, or `None` when `amount_dice` rolls them. Healing past the member's
    maximum stops at the maximum. Set exactly one of `amount` and `amount_dice`."""
    amount_dice: str | None = None
    """The hit points to restore as a dice expression, such as `"1d6+1"`, or `None` when `amount` states them. The
    session rolls it on [`ADJUDICATION_STREAM`][osrlib.crawl.session.ADJUDICATION_STREAM] after every check has
    passed, so a refused healing draws nothing, and a roll below 1 counts as 1. A referee-visible
    [`DiceRolledEvent`][osrlib.crawl.events.DiceRolledEvent] with the dice comes before the healing's events, and the
    players see the healing, not the dice. A malformed expression, one that can roll more than 1,000, and one that
    can't roll above 0 fail validation when the command is constructed."""
    healing_source: Literal["magical", "natural"] = "magical"
    """The kind of healing: `"magical"`, the default, for anything instant, or `"natural"` for rest. A `diseased`
    member heals nothing from `"magical"` healing, and a cursed scroll's slow healing halves it. The value is the
    `source` of the `HealingAppliedEvent`.

    osrlib 2.18.0 named this field `source`, which took the place of the field that records who issued the command.
    The command still reads that form, and a `source` of `"magical"` or `"natural"` is never kept as the issuer. Sent
    without `healing_source`, it's read as the kind of healing. Sent beside `healing_source`, it's dropped, and
    `healing_source` gives the kind. Either way the issuer is `None`. The interpreter's stamps start `trigger:` or
    `quest:`, so neither word is ever one of its stamps, and a stamp of your own that is exactly `"magical"` or
    `"natural"` is read as the kind of healing."""

    @model_validator(mode="before")
    @classmethod
    def _read_the_2_18_0_form(cls, data: object) -> object:
        """A `source` of `"magical"` or `"natural"` is the kind of healing, as osrlib 2.18.0 wrote it."""
        if isinstance(data, Mapping) and data.get("source") in ("magical", "natural"):
            data = dict(data)
            kind = data.pop("source")
            data.setdefault("healing_source", kind)
        return data

    @field_validator("amount_dice")
    @classmethod
    def _amount_dice_bounded(cls, value: str | None) -> str | None:
        return value if value is None else _bounded_dice(value, _HARM_LIMIT, "the healing is")

    @model_validator(mode="after")
    def _amount_or_dice(self) -> HealMember:
        if (self.amount is None) == (self.amount_dice is None):
            raise ValueError("exactly one of amount or amount_dice is required")
        return self


REFEREE_CONDITIONS: tuple[Condition, ...] = (
    Condition.PARALYSED,
    Condition.ASLEEP,
    Condition.BLIND,
    Condition.CHARMED,
    Condition.PETRIFIED,
    Condition.DISEASED,
    Condition.LYCANTHROPY_INCUBATION,
    Condition.POISONED,
    Condition.SILENCED,
    Condition.ENTANGLED,
    Condition.AFRAID,
    Condition.FEEBLEMINDED,
    Condition.INVISIBLE,
    Condition.WEAKENED,
)
"""The conditions a referee can set on a member with [`SetMemberCondition`][osrlib.crawl.commands.SetMemberCondition]
and clear with [`ClearMemberCondition`][osrlib.crawl.commands.ClearMemberCondition], in the order
[`Condition`][osrlib.core.effects.Condition] declares them.

Read it to build a referee's condition menu. Constructing either command with a condition that isn't here fails
validation, and the JSON Schema of each command's `condition` field lists these values and no others, so a client
that builds its form from the schema gets the same list. `SetMemberCondition`'s summary says what each one does to a
member, and why a referee can't set the others."""


def _settable_condition(value: Condition) -> Condition:
    if value not in REFEREE_CONDITIONS:
        allowed = ", ".join(sorted(condition.value for condition in REFEREE_CONDITIONS))
        raise ValueError(f"a referee can't set {value.value!r} by hand; the conditions a referee sets are {allowed}")
    return value


def _list_referee_conditions(json_schema: JsonSchemaValue, handler: GetJsonSchemaHandler) -> JsonSchemaValue:
    """Make a condition command's `condition` property list `REFEREE_CONDITIONS` alone, in place of every condition."""
    prop = handler.resolve_ref_schema(json_schema)["properties"]["condition"]
    prop.pop("$ref", None)
    prop.update(type="string", enum=[condition.value for condition in REFEREE_CONDITIONS])
    return json_schema


class ApplyHazard(Command):
    """Referee: strike members of the party with a trap's effect, with no trap: a curse, a gout of flame, a thorn.

    Use it as a trigger's consequence for "whoever touches the idol must save versus spells or be cursed". The effect
    is a [`TrapEffect`][osrlib.crawl.dungeon.TrapEffect], so it can call for a saving throw, deal damage, kill by
    poison, give a condition for a time, and leave a [`LastingModifier`][osrlib.crawl.dungeon.LastingModifier] that a
    [`LiftModifier`][osrlib.crawl.commands.LiftModifier] takes off later. For plain damage with no save, use
    [`DamageMember`][osrlib.crawl.commands.DamageMember]. For a hazard that springs once, on a chance in six, put a
    [`TrapSpec`][osrlib.crawl.dungeon.TrapSpec] on the area or the feature instead. A
    `custom` feature's trap springs when the party works the feature.

    The effect resolves as a sprung trap's does, on
    [`EXPLORATION_STREAM`][osrlib.crawl.session.EXPLORATION_STREAM], for each member in the order `character_ids` names
    them: the saving throw, then what a failed or passed save leaves of the kill, the damage, the fall, the condition,
    and the lasting modifier. The durations of the last two roll on
    [`EFFECTS_STREAM`][osrlib.core.effects.EFFECTS_STREAM]. A deal of damage makes no attack roll. It takes no time.

    An effect with a [`transition`][osrlib.crawl.dungeon.TrapEffect.transition] moves the whole party when a member
    fails the save, or always when there is no save, and then the arrival's own checks run, as after a trap's chute. The
    game accepts one only in a dungeon, while exploring or in an encounter with calm monsters, ones that are
    `indifferent` or `friendly`. That encounter ends as `departed` before the party moves, as when a trap's chute moves
    it. An [`EndEncounter`][osrlib.crawl.commands.EndEncounter] later in the same trigger then ends the encounter the
    party landed in, or is dropped with a note when it landed in none. For a move with no save and no harm, use
    [`PlaceParty`][osrlib.crawl.commands.PlaceParty]. As a quest's reward, one that moves the party is dropped with a
    note when the quest completes in town, on a hex, in front of monsters that aren't calm, or in a victory.

    In a trigger's consequence, an entry of `character_ids` is a selector:
    [`ACTOR_SELECTOR`][osrlib.crawl.triggers.ACTOR_SELECTOR], `"@actor"`, for the member who did what the trigger
    matched, [`FIRST_LIVING_SELECTOR`][osrlib.crawl.triggers.FIRST_LIVING_SELECTOR], `"@first"`, or
    [`PARTY_SELECTOR`][osrlib.crawl.triggers.PARTY_SELECTOR], `"@party"`. An entry can also be the
    [`id`][osrlib.crawl.adventure.CharacterSpec.id] of one of the adventure's characters, for that companion. The
    interpreter sends one command for all of them, so the players read the text once. It passes over a dead or petrified
    member, as a trap does, and a companion who isn't in the party.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`. An effect
        that moves the party requires a dungeon and either `exploring` or `encounter` with calm monsters.

    Rejections:
        - `session.command.wrong_mode` - the effect has a `transition`, and the party is neither exploring a dungeon nor
          in a dungeon encounter with calm monsters.
        - `session.command.unknown_member` - an entry of `character_ids` matches no party member.
        - `party.member.dead` - a member it names is dead.
        - `party.member.petrified` - a member it names is turned to stone, which no trap harms.
        - `session.command.unknown_location` - the effect's `transition` leads to a dungeon or a level that doesn't
          exist.
        - `session.command.out_of_bounds` - the effect's `transition` leads to a cell off the level's grid.

    Events:
        A [`HazardAppliedEvent`][osrlib.crawl.events.HazardAppliedEvent] with the author's `text`. Then, for each
        member, a [`SavingThrowRolledEvent`][osrlib.core.events.SavingThrowRolledEvent] when the effect calls for a
        save, the events of the kill, the damage, or the condition, and a
        [`LastingModifierEvent`][osrlib.crawl.events.LastingModifierEvent] for a modifier it leaves. Then the events of
        the move, when there is one, after the [`EncounterEndedEvent`][osrlib.crawl.events.EncounterEndedEvent] of an
        encounter it leaves.

    Examples:
        ```python
        from osrlib.core.combat import SaveCategory
        from osrlib.core.effects import ModifierSpec
        from osrlib.core.spells import SaveSpec
        from osrlib.crawl.commands import ApplyHazard
        from osrlib.crawl.dungeon import LastingModifier, TrapEffect
        from osrlib.crawl.triggers import ACTOR_SELECTOR, FeatureUsedPattern, TriggerSpec

        curse = LastingModifier(
            id="idol_curse",
            label="The idol's curse",
            modifiers=(ModifierSpec(kind="attack_bonus", value=-2),),
        )
        touch = TriggerSpec(
            id="touch-the-idol",
            when=FeatureUsedPattern(dungeon_id="crypt", level_number=1, feature_id="idol"),
            consequences=(
                ApplyHazard(
                    character_ids=(ACTOR_SELECTOR,),
                    effect=TrapEffect(save=SaveSpec(category=SaveCategory.SPELLS, on_save="negates"), modifier=curse),
                    text="The idol's eyes flare.",
                ),
            ),
            repeatable=True,
        )
        print(touch.consequences[0].command_type)
        # apply_hazard
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["apply_hazard"] = "apply_hazard"
    character_ids: tuple[str, ...] = Field(min_length=1)
    """The members it strikes, each once, by [`MemberView.id`][osrlib.crawl.views.MemberView.id], in the order they
    roll. In an adventure document, selectors and the ids of the adventure's characters instead."""
    effect: TrapEffect
    """What it does to each of them. See [`TrapEffect`][osrlib.crawl.dungeon.TrapEffect]."""
    text: str = ""
    """What the players read, such as "The idol's eyes flare." The
    [`HazardAppliedEvent`][osrlib.crawl.events.HazardAppliedEvent] has it in `narrative`, as a sprung trap's event has
    the trap's [`sprung_text`][osrlib.crawl.dungeon.TrapSpec.sprung_text]. It comes before the saving throws, so write
    what happens whoever saves. Empty means the players read only the results."""

    @field_validator("character_ids")
    @classmethod
    def _each_member_once(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _distinct_members(value)


class LiftModifier(Command):
    """Referee: take a lasting modifier off members of the party, such as the curse an idol laid.

    Use it as a trigger's consequence for the shrine, the cleric, or the brazier that ends what a hazard began. It names
    a [`LastingModifier`][osrlib.crawl.dungeon.LastingModifier] by its authored
    [`id`][osrlib.crawl.dungeon.LastingModifier.id], whichever trap or
    [`ApplyHazard`][osrlib.crawl.commands.ApplyHazard] laid it. An
    [`EffectActiveCondition`][osrlib.crawl.gates.EffectActiveCondition] with the same id in the use's
    [`shown_when`][osrlib.crawl.dungeon.FeatureUseSpec.shown_when] offers the cure only while someone needs it.

    In a trigger's consequence, each entry of `character_ids` is a selector, as in an `ApplyHazard`: `"@actor"`,
    `"@first"`, or `"@party"`, or the [`id`][osrlib.crawl.adventure.CharacterSpec.id] of one of the adventure's
    characters. The interpreter leaves out the members who don't carry the modifier, and when nobody it
    names carries it, it drops the command with a note. A modifier stays on a member who dies, so `"@party"` and
    `"@actor"` reach a dead member who carries it. `"@first"` is the first living member, who may not carry it.

    The command draws nothing and takes no time. It's legal in every mode except `returning`.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_member` - an entry of `character_ids` matches no party member.
        - `party.modifier.not_carried` - a member it names doesn't carry the modifier.

    Events:
        For each member, a [`LastingModifierEvent`][osrlib.crawl.events.LastingModifierEvent] with the code
        `party.modifier.lifted`, after the ledger's referee-visible
        [`EffectReleasedEvent`][osrlib.core.events.EffectReleasedEvent].

    Examples:
        ```python
        from osrlib.crawl.commands import LiftModifier
        from osrlib.crawl.triggers import PARTY_SELECTOR

        blessing = LiftModifier(character_ids=(PARTY_SELECTOR,), modifier_id="idol_curse")
        print(blessing.model_dump(mode="json", exclude_defaults=True))
        # {'character_ids': ['@party'], 'modifier_id': 'idol_curse'}
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["lift_modifier"] = "lift_modifier"
    character_ids: tuple[str, ...] = Field(min_length=1)
    """The members to take it off, each once, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. In an adventure
    document, selectors and the ids of the adventure's characters instead."""
    modifier_id: str = Field(min_length=1)
    """The authored [`LastingModifier.id`][osrlib.crawl.dungeon.LastingModifier.id].
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports an id that no trap and no `ApplyHazard` in
    the adventure lays."""

    @field_validator("character_ids")
    @classmethod
    def _each_member_once(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _distinct_members(value)


def _distinct_members(value: tuple[str, ...]) -> tuple[str, ...]:
    if len(set(value)) != len(value):
        raise ValueError("character_ids names a member twice")
    return value


class SetMemberCondition(Command):
    """Referee: put a condition on a party member, for a ruling such as "paralysed until I say otherwise".

    The session attaches an effect to the member in the
    [`EffectsLedger`][osrlib.core.effects.EffectsLedger] that grants the condition, so the condition works as it
    does from any other cause, and every rule that reads it reads it. Set `rounds` for a duration, after which the
    effect expires and the condition goes, or leave it `None` and the condition lasts until
    [`ClearMemberCondition`][osrlib.crawl.commands.ClearMemberCondition] or a cure ends it. A cure that ends the
    condition, such as *cure disease* on a `diseased` member, ends the referee's effect too. *Dispel magic* doesn't.

    These are the conditions a referee can set, and what each one does to a member:

    - `paralysed` and `asleep`: the member can't attack, cast, or move, and a melee attack on them hits
      automatically. A bladed hit kills a sleeper. A battle round that ends with no living member able to act, while
      a monster that can act is still in the fight, ends in defeat, and the paralysed and sleeping members die.
    - `petrified`: the member is a statue, can't act, and their other effects stop running. A party with nobody
      standing but statues has fallen, and the session ends in `game_over`.
    - `blind`: the member can't attack, and a gaze doesn't affect them.
    - `silenced` and `feebleminded`: the member can't cast.
    - `weakened`: as *raise dead* leaves a character. The member can't attack, cast, turn undead, or
      use a thief skill, listens and searches at the chance any class has, moves at half rate, and no
      healing restores their hit points.
    - `entangled`: the member can't move, and can still attack and cast.
    - `invisible`: in a battle, the monsters can't pick the member as a target. The effect has the kind of the
      *invisibility* spell, `invisibility`, so it ends when the member attacks or casts, as the spell's does.
    - `diseased`: magical healing doesn't heal the member.
    - `afraid`: no rule reads it for a party member, so it records your ruling for the players to see. The fear
      isn't magical, so *remove fear* ends it with no saving throw.
    - `charmed`, `poisoned`, and `lycanthropy_incubation`: no rule reads these for a party member, so they record
      your ruling for the players to see, and a cure that lifts the condition, such as *neutralize poison*, ends it.

    A referee can't set `dead`, because a death comes from damage: send
    [`DamageMember`][osrlib.crawl.commands.DamageMember]. Nor `confused`, whose behaviour in a battle comes from an
    effect's table that a referee's effect doesn't have, `exhausted`, whose penalties come from the pursuit's effect
    rather than from the condition, `turned`, which a cleric's turning puts on an undead monster, or
    `averted_eyes`, which a member chooses in a battle declaration. Constructing the command with one of those fails
    validation.

    The players see the condition as they see it from any other cause: a player-visible
    [`ConditionGainedEvent`][osrlib.core.events.ConditionGainedEvent], and the effect in
    [`PlayerView.effects`][osrlib.crawl.views.PlayerView.effects] with the condition's name as its
    kind. The events and the views don't identify the referee as the cause. The command draws nothing and takes no
    time, and it's legal in every mode except `returning`.

    Condition events are per effect. Each `ConditionGainedEvent` and
    [`ConditionRemovedEvent`][osrlib.core.events.ConditionRemovedEvent] has the `effect_id` of the effect that gave or
    took back the condition, and a member has the condition while any effect gives it. So setting `paralysed` on a
    member whom a ghoul already paralysed emits a `ConditionGainedEvent` for the referee's effect, and the member
    stays paralysed when either effect ends. The events don't say whether the member still has the condition, so
    read that from the member's `conditions` in the view after the command.

    In a tactical battle with a round open, the session settles the turn order after this command, as it does
    after every accepted command. When the condition leaves the member whose turn it is unable to act, as
    `paralysed`, `asleep`, and `petrified` do, the turn passes on, and the monsters' turns that follow run inside
    this command. When nobody left in the round can act, the round ends inside this command: the clock advances a
    round, and the end-of-round rules run. The events of those turns and of the round's end follow the command's
    own.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `party.member.dead` - the member is dead.
        - `party.condition.already_set` - a referee's effect already gives the member this condition. Clear it first
          to set a new duration.

    Events:
        A referee-visible [`EffectAttachedEvent`][osrlib.core.events.EffectAttachedEvent], then a
        [`ConditionGainedEvent`][osrlib.core.events.ConditionGainedEvent] with the referee's effect's `effect_id`,
        whether or not the member already had the condition from another effect.

    Examples:
        ```python
        from osrlib.core.effects import Condition
        from osrlib.crawl.commands import SetMemberCondition

        held = SetMemberCondition(character_id="character-0001", condition=Condition.PARALYSED, rounds=6)
        print(held.condition, held.rounds)
        # paralysed 6
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["set_member_condition"] = "set_member_condition"
    character_id: str
    """The member who gains the condition, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""
    condition: Condition
    """The condition to set, one of [`REFEREE_CONDITIONS`][osrlib.crawl.commands.REFEREE_CONDITIONS]. The command's
    summary says what each one does, and constructing the command with any other condition fails validation."""
    rounds: int | None = Field(default=None, ge=1, le=241_920)
    """How long the condition lasts, in rounds, from 1 to 241,920 (28 days), or `None`, the default, for as long as
    the referee's effect runs. A turn is 60 rounds and a day 8,640."""

    @classmethod
    def __get_pydantic_json_schema__(cls, schema: CoreSchema, handler: GetJsonSchemaHandler, /) -> JsonSchemaValue:
        """Return the command's JSON Schema, whose `condition` lists only the conditions a referee can set."""
        return _list_referee_conditions(super().__get_pydantic_json_schema__(schema, handler), handler)

    @field_validator("condition")
    @classmethod
    def _condition_a_referee_sets(cls, value: Condition) -> Condition:
        return _settable_condition(value)


class ClearMemberCondition(Command):
    """Referee: end a condition that [`SetMemberCondition`][osrlib.crawl.commands.SetMemberCondition] put on a member.

    The session releases the referee's effect that gives the member the condition. It releases nothing else: a
    condition that a spell, a monster, a trap, or the engine gave the member stays, because a referee's ruling
    shouldn't end a rule's effect. So the member can still have the condition afterwards. To end those, use the
    rules' cures. The command draws nothing and takes no time, and it's legal in every mode except `returning`.

    The players see the condition end as they see it end from any other cause: a player-visible
    [`ConditionRemovedEvent`][osrlib.core.events.ConditionRemovedEvent] with the referee's effect's `effect_id`. The
    event is per effect, as every condition event is, so it comes even when another effect still gives the member
    the condition, and the member still has it. Read the member's `conditions` in the view after the command to
    know whether the condition is gone.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `party.condition.not_set` - the member doesn't have this condition from an effect the referee set, because
          the referee set none, or it expired, or a cure ended it. The `reason` param is `not_held` when the member
          doesn't have the condition at all, and `other_cause` when another effect gives it, which this command
          doesn't end.

    Events:
        A referee-visible [`EffectReleasedEvent`][osrlib.core.events.EffectReleasedEvent], then a
        [`ConditionRemovedEvent`][osrlib.core.events.ConditionRemovedEvent] with the referee's effect's `effect_id`.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["clear_member_condition"] = "clear_member_condition"
    character_id: str
    """The member whose condition ends, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""
    condition: Condition
    """The condition to end, one of [`REFEREE_CONDITIONS`][osrlib.crawl.commands.REFEREE_CONDITIONS], the conditions
    `SetMemberCondition` can set. Constructing the command with any other condition fails validation."""

    @classmethod
    def __get_pydantic_json_schema__(cls, schema: CoreSchema, handler: GetJsonSchemaHandler, /) -> JsonSchemaValue:
        """Return the command's JSON Schema, whose `condition` lists only the conditions a referee can set."""
        return _list_referee_conditions(super().__get_pydantic_json_schema__(schema, handler), handler)

    @field_validator("condition")
    @classmethod
    def _condition_a_referee_sets(cls, value: Condition) -> Condition:
        return _settable_condition(value)


class AddMember(Command):
    """Referee: add a character to the party during play.

    Use it to bring a new character into a running game: a replacement for a character who
    died, a prisoner the party set free, or an adventurer the party meets in town. Build the
    character with [`create_character`][osrlib.core.character.create_character], the way you
    build a starting party member, and send it here in `town`, `traveling`, or `exploring`.

    The session gives the new member an id and puts them at the back of the marching order, so
    the front rank doesn't change. To move them, send
    [`ReorderParty`][osrlib.crawl.commands.ReorderParty], which is legal in the same modes. The
    session logs the command, so a saved game and a replay both have the new member.

    The new id has the form `character-NNNN` and is unique in the party. It's never the id of a
    member who left with [`RemoveMember`][osrlib.crawl.commands.RemoveMember]. Read it from the
    event, and pass it as the `character_id` of later commands. The session adds a copy of
    `character`, not the object you pass. Your object stays as it was, with no id. Read the new
    member with [`GameSession.member`][osrlib.crawl.session.GameSession.member].

    The character must be fresh:

    - The character can't have a condition or a stat modifier, `dead` included. Each one comes
      from an effect in the game that applied it, and this session can't end an effect it
      doesn't track.
    - The character can't carry a magic item or a valuable. Each has an instance id from the
      game that created it, which could match an id this session hands out. Mundane gear and
      coins are fine. Give magic items afterwards with
      [`GrantItem`][osrlib.crawl.commands.GrantItem], which creates them with this session's
      ids.

    The coins the new member brings earn no experience, because the party didn't find them as
    treasure, and the member's leaving with them later changes no award either, as
    [`treasure_baselines_cp`][osrlib.crawl.session.GameSession.treasure_baselines_cp] describes. Adding a member
    makes no draws and takes no time.

    New members on the road or in a dungeon join the open [`Expedition`][osrlib.crawl.states.Expedition].
    A member who joins during a stop in town must go back out with the party to share in that trip.

    To help a fallen party, first use [`PlaceParty`][osrlib.crawl.commands.PlaceParty] to bring it to town.
    You can then add a rescuer, such as a magic-user who can cast *stone to flesh*. The party can continue
    only after one of the members in [`PartyState.fallen`][osrlib.crawl.states.PartyState.fallen] stands again.

    Modes:
        `town`, `traveling`, `exploring`

    Rejections:
        - `session.command.wrong_mode` - an encounter or a battle is open, or the session
          has ended.
        - `party.add.id_assigned` - the character's `id` isn't `None`. The character has an
          id from another game, or is already a member.
        - `party.add.under_effects` - the character has a condition, like `dead` or
          `asleep`, or a stat modifier.
        - `party.add.carries_instances` - the character carries a magic item or a valuable,
          equipped or not.
        - `party.add.item_over_limit` - an item the character carries is longer than an adventure
          can bundle: its template has more than
          [`MAX_TEMPLATE_LENGTH`][osrlib.crawl.adventure.MAX_TEMPLATE_LENGTH] characters as JSON, or an
          id or a name in it has more than 200.
        - `party.full` - the party has [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members, 100, the
          dead included. The rejection has the number as `members` and the most as `limit`.

        The session checks in this order and reports the first that fails.

    Events:
        [`MemberAddedEvent`][osrlib.crawl.events.MemberAddedEvent] with the new member's id,
        name, class, and level.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["add_member"] = "add_member"
    character: Character
    """The character who joins. Build it with
    [`create_character`][osrlib.core.character.create_character] and pass its `character`. It
    needs `id` set to `None`, no conditions or stat modifiers, and no magic items or valuables.
    Constructing the command copies the character. A change you make
    to your object afterwards doesn't reach the command, and the command log records the
    character as you sent it. The member who joins gets the display names of the session's catalog
    on each item template the character's stacks embed, as
    [`ItemInstance.template`][osrlib.core.items.ItemInstance.template] describes, while the
    command keeps the templates it arrived with."""

    @field_validator("character", mode="after")
    @classmethod
    def _own_the_character(cls, value: Character) -> Character:
        return value.model_copy(deep=True)


class RemoveMember(Command):
    """Referee: take a member out of the party for good.

    Use it when a character leaves play: one who died too long ago for *raise dead*, or a character the player retires.
    A retainer who quits or is dismissed, and a companion the story takes away, leave by their own commands:
    [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers],
    [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer], and [`LeaveParty`][osrlib.crawl.commands.LeaveParty]. A
    deserting retainer leaves by themselves once no encounter is open and a player character stands, after a failed
    [`CheckLoyalty`][osrlib.crawl.commands.CheckLoyalty] or a check the session rolls in great danger. The players take
    out a dead member, or retire a character, with [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind] in town. To bring
    in a replacement, send [`AddMember`][osrlib.crawl.commands.AddMember] as well. The member can be in any state:
    alive, dead, turned to stone, or asleep. The other members keep their marching order.

    Name another member in `give_to` to keep what the leaving member carries in the party.
    Every item and all the coins go to that member: mundane gear, magic items, gems, and
    jewellery. Equipped items arrive unequipped in their pack, and an equipped magic item's
    effects end, as with [`GiveItems`][osrlib.crawl.commands.GiveItems]. A cursed item moves
    too, even when its curse is revealed, because the curse holds only its wearer, and the wearer
    has left. It arrives with its curse hidden again, as *remove curse* leaves an item, so the
    new owner can drop it or give it away. If they put it on, the curse is revealed again.
    Without `give_to`, everything the member carries leaves the game with them.

    Without `give_to`, the game refuses to remove a member who carries an item required here or in an unfinished
    adventure listed in [`PartyState.needed`][osrlib.crawl.states.PartyState.needed]. The current adventure
    depends on an item when its catalog id appears in a
    [`HasItemCondition`][osrlib.crawl.gates.HasItemCondition], an
    [`ItemAcquiredPattern`][osrlib.crawl.triggers.ItemAcquiredPattern], or a
    [`TreasureSoldPattern`][osrlib.crawl.triggers.TreasureSoldPattern] anywhere in the adventure.
    That means the gate of a door, a stair, or a passage, a trigger, or any clause of a quest except its
    [`failure`][osrlib.crawl.quests.QuestSpec.failure]. A door's
    [`DoorSpec.key_item_id`][osrlib.crawl.dungeon.DoorSpec.key_item_id] counts too. The
    session matches ids the way a `HasItemCondition` does. Mundane items, magic items, and the
    adventure's own items all count, equipped or not. A gem or piece of jewellery counts the same way when its
    [`authored_id`][osrlib.core.items.ValuableInstance.authored_id] appears there. An item counts even when another
    member carries the same item too. When the session refuses, send the command again and name a
    member in `give_to` to take everything, the item included.

    Some parts of an adventure can't matter again, and they stop protecting their items. A quest
    that [`GameSession.quests`][osrlib.crawl.session.GameSession.quests] shows as `completed` or `failed`
    protects nothing. A trigger protects nothing once it has fired, which means its id is in
    `GameSession.fired_triggers`, unless it's `repeatable`. In a quest that is still open, the
    [`activation`][osrlib.crawl.quests.QuestSpec.activation] stops protecting its items once the quest is active, and
    an objective stops once it's complete, and so does its
    [`reveal_when`][osrlib.crawl.quests.ObjectiveSpec.reveal_when] once it's revealed. A gate and a door's
    key always protect their item, because the party can come back to the door. An item named only
    in a keyed encounter's [`requires`][osrlib.crawl.dungeon.KeyedEncounter.requires] protects
    nothing, because it decides only whether the room's monsters are home. A quest that needs those
    monsters can still become unfinishable when the member who carries the item leaves, so name the
    item in the quest's own clauses if the quest depends on it.

    The session also drops what it tracks about the member. The effects on them end without
    events, and their death record, their food and water counts, and the record of when they
    last prepared spells are deleted. An effect the member cast on another member lasts its full
    duration. A burning lantern given to `give_to` arrives burning, with the time it has left,
    because a lantern's light goes with the lantern, and so does a torch burning in the member's
    hand, as a `GiveItems` of it would. Each is listed in
    [`ItemsGivenEvent.lit_item_ids`][osrlib.crawl.events.ItemsGivenEvent.lit_item_ids]. The sword
    +1, light and the sword +1, flaming arrive burning too. Without `give_to`, every light the
    member carries leaves with them. Each light still burning on the member after the hand-over,
    such as a burning torch when there's no `give_to` or a light spell, gets a
    [`LightEvent`][osrlib.crawl.events.LightEvent] at `exploration.light.left_party` after the
    [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent], so a client that follows the
    party's light from events knows the light is gone. A light that moves to `give_to` with its item
    keeps burning and gets no such event.

    The member's id is retired. The session never gives it to another member, so an old event
    that names it can't be mistaken for a new member. A replacement that joins with `AddMember`
    gets a new id. The session refuses the old id in later commands with
    `session.command.unknown_member`.

    The party earns experience for the treasure it brings back, so in a dungeon the removal takes off
    [`treasure_snapshot_cp`][osrlib.crawl.session.GameSession.treasure_snapshot_cp] only what the member brought on
    the delve: the smaller of what they carry as they leave and their entry in
    [`treasure_baselines_cp`][osrlib.crawl.session.GameSession.treasure_baselines_cp]. Coin the member brought
    from town changes nobody's award, and treasure found in the dungeon that leaves the game with them earns no
    experience. With `give_to`, nothing leaves the party, so the snapshot stays as it was and everything handed over
    counts as it did before.

    A retainer works for one employer, so removing a member removes their retainers too, living and dead. Each
    retainer leaves as the named member does, after them and in marching order: `give_to` takes what the retainer
    carries, or it leaves the game, and the session drops what it tracks about them and retires their id. To keep a
    retainer in the party, give them another employer with [`SetRetainer`][osrlib.crawl.commands.SetRetainer], or
    make them a player character with [`MakePlayerCharacter`][osrlib.crawl.commands.MakePlayerCharacter], before
    you remove the employer. A companion the leaving member controlled stays in the party. With
    [`Ruleset.companion_control`][osrlib.core.ruleset.Ruleset.companion_control] at `"player"`, they pass to the
    first living player character in marching order, and otherwise they go to the referee. The
    record of a retainer or a companion who leaves is deleted with them. A retainer or a companion
    who dies stays a member, with their record, until you remove them.

    Removing a member makes no draws and takes no time. The command is legal only in `town`, `traveling`,
    and `exploring`, like `AddMember`. The session never removes the last member who stands, which
    means one who is neither dead nor turned to stone, because a party with nobody standing has
    lost the game. To replace a player's last standing character, add the new character with
    `AddMember` first, and then remove the old one.

    Modes:
        `town`, `traveling`, `exploring`

    Rejections:
        - `session.command.wrong_mode` - an encounter or a battle is open, or the session
          has ended.
        - `session.command.unknown_member` - `character_id` or `give_to` matches no party
          member.
        - `party.remove.same_member` - `give_to` names the member who leaves.
        - `party.remove.recipient_leaves` - `give_to` names a retainer of the member who leaves, who leaves with
          them. The rejection includes the retainer's id as `character` and the leaving member's as `employer`.
        - `session.command.member_incapacitated` - the `give_to` member can't act, because
          they're dead, asleep, paralysed, or turned to stone.
        - `party.remove.last_standing` - no member would be left standing once the member and their retainers
          have gone. That includes removing the only member.
        - `party.remove.carries_quest_item` - `give_to` is `None`, and the member or one of their retainers carries
          an item the adventure depends on, or a gem or piece of jewellery whose authored id the adventure names. The
          rejection includes the carrier's id as `character` and the item's catalog id, or the piece's authored id,
          as `item`. The session checks the named member first and then their retainers in marching order. When a
          carrier has more than one such thing, it names the first item in the order that
          [`Inventory.all_instances`][osrlib.core.items.Inventory.all_instances] lists them, and then the first such
          piece in `valuables`.

        The session checks in this order and reports the first that fails.

    Events:
        With `give_to`, an [`EffectReleasedEvent`][osrlib.core.events.EffectReleasedEvent]
        for each effect of an equipped magic item, then an
        [`ItemsGivenEvent`][osrlib.crawl.events.ItemsGivenEvent] with what moved, when
        anything did. Then a [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent]
        with the member's id and name, and a [`LightEvent`][osrlib.crawl.events.LightEvent] for each light that
        left with them. The same events follow for each retainer who leaves with the member, in marching order,
        with the employer's id in
        [`MemberRemovedEvent.removed_with`][osrlib.crawl.events.MemberRemovedEvent.removed_with]. Last, a
        [`ControlChangedEvent`][osrlib.crawl.events.ControlChangedEvent] for each companion the member controlled,
        whose controller is now another player character, or `None` for the referee.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["remove_member"] = "remove_member"
    character_id: str
    """The member who leaves, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. They can
    be alive, dead, asleep, or turned to stone."""
    give_to: str | None = None
    """The member who takes everything the leaving member carries, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]. Leave it `None` to let it all leave the
    game with the member. The session refuses `None` when the member carries an item the
    adventure depends on. The member named here has to be able to act."""


class GrantControl(Command):
    """Referee: give a player the orders of a retainer or a companion.

    Every retainer and companion has a controller: a player character, whose player gives the member's orders, or
    nobody, which means the referee gives them. osrlib has no model of players, so you name a character, and a
    client that seats players seats the member with that character's player. Use this command to hand a companion
    to the player who volunteers to run them, and to give a retainer back to their employer after a
    [`RevokeControl`][osrlib.crawl.commands.RevokeControl] took them.

    A companion can go to any player character. A retainer can go only to their employer, because a retainer
    follows the character who hired them. A player character's control doesn't change, because that character's
    player plays them. The controller can be dead, since the player of a dead character is still at the table.

    The session doesn't enforce control, because it can't tell who sent a command, so it goes on accepting an
    order for any member. It reports each member's controller in
    [`MemberView.controller_id`][osrlib.crawl.views.MemberView.controller_id], and a server calls
    [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission] to refuse a player's
    order to a member the referee runs. The command draws nothing and takes no time.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_member` - `member_id` or `character_id` matches no party member. The rejection
          has the id as `character`.
        - `party.control.player_character` - `member_id` names a player character, whose control doesn't change.
        - `party.control.controller_not_player_character` - `character_id` names a retainer or a companion, and
          only a player character can control another member. The rejection has that member's `kind`.
        - `party.control.not_employer` - `member_id` names a retainer, and `character_id` isn't their employer.
          The rejection has the employer's id as `employer`.
        - `party.control.unchanged` - `character_id` already controls the member.

        The session checks in this order and reports the first that fails.

    Events:
        A [`ControlChangedEvent`][osrlib.crawl.events.ControlChangedEvent] with the member, the new controller,
        and the one before.

    Examples:
        ```python
        from osrlib.crawl.commands import GrantControl

        hand_over = GrantControl(member_id="character-0005", character_id="character-0002")
        print(hand_over.member_id, hand_over.character_id)
        # character-0005 character-0002
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["grant_control"] = "grant_control"
    member_id: str
    """The retainer or companion whose orders change hands, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""
    character_id: str
    """The player character whose player gives the member's orders from now on, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]. For a retainer, it must be the retainer's employer."""


class RevokeControl(Command):
    """Referee: take the orders of a retainer or a companion back from a player.

    The member's controller becomes nobody, which means the referee gives the member's orders. Use it when a
    companion stops doing what the players say, such as a guide who won't go past the bridge, and to run a
    retainer yourself for a while. [`GrantControl`][osrlib.crawl.commands.GrantControl] gives the orders back. A
    player character's control doesn't change.

    With [`Ruleset.referee`][osrlib.core.ruleset.Ruleset.referee] set to `"absent"`, there's no referee to take the
    orders, so a companion goes back to the first living player character in marching order. A retainer stays with
    their employer.

    The session doesn't play the member itself, and it goes on accepting an order for any member, as
    `GrantControl` describes. So after this command the member still needs a declaration in each battle round, and
    a server that can tell a player from the referee takes that declaration from the referee. The command draws
    nothing and takes no time.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_member` - `member_id` matches no party member.
        - `party.control.player_character` - `member_id` names a player character, whose control doesn't change.
        - `party.control.unchanged` - the referee already gives the member's orders, or, with no referee, the
          player character they would go to already controls them.

        The session checks in this order and reports the first that fails.

    Events:
        A [`ControlChangedEvent`][osrlib.crawl.events.ControlChangedEvent] with the member, `None` as the new
        controller, and the controller before. With no referee, the new controller is a player character.

    Examples:
        ```python
        from osrlib.crawl.commands import RevokeControl

        take_back = RevokeControl(member_id="character-0005")
        print(take_back.command_type, take_back.member_id)
        # revoke_control character-0005
        ```

        [`GameSession.ordered_members`][osrlib.crawl.session.GameSession.ordered_members] has an example that
        executes one.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["revoke_control"] = "revoke_control"
    member_id: str
    """The retainer or companion whose orders the command takes from a player, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""


class SetRetainer(Command):
    """Referee: make a party member a retainer, or change a retainer's record.

    A retainer is a member with a [`RetainerRecord`][osrlib.crawl.party.RetainerRecord]: an employer, a loyalty
    score, a wage, and shares of treasure and experience. Use this command to take any member into a character's
    service, which is how a companion who wants pay becomes a retainer, and to rule on a retainer already in the
    party: raise their loyalty after the party saved them, change their wage, clear what they're owed, or set
    and clear `deserting` when you rule that a retainer flees or stays after all. Every field except
    `member_id` is optional, and a field you leave `None` keeps its value.

    To make a retainer of a member who isn't one, name the employer. The fields you leave `None` then start at
    these values:

    - `loyalty`: the score the Charisma table gives the employer, from
      [`starting_loyalty`][osrlib.core.retainers.starting_loyalty]. The OSE SRD says
      "Loyalty is determined by the hiring character’s CHA".
    - `wage_cp_per_day` and `treasure_share_pct`: 100 and 50, the SRD's example of a standard rate, "a fee of 1gp
      per day plus a half share of treasure".
    - `xp_share_pct`: the ruleset's [`retainer_xp_pct`][osrlib.core.ruleset.Ruleset.retainer_xp_pct], 50 by
      default.
    - `owed_cp`: 0, and `deserting`: false.

    The new retainer's controller is the employer, so the employer's player gives their orders. A companion who
    becomes a retainer loses the companion record, and its experience share with it. A player character who
    becomes a retainer gives up every companion they controlled. With
    [`Ruleset.companion_control`][osrlib.core.ruleset.Ruleset.companion_control] at `"player"`, each passes to the
    first living player character in marching order, and otherwise each goes to the referee.

    The employer has to be a player character, because the SRD sets its limit on retainers "per PC", so a retainer
    or a companion employs nobody, and a member who employs retainers can't become one. Nothing else is checked:
    this is a ruling, so it isn't bound by the employer's
    [`retainer_limit`][osrlib.crawl.party.Party.retainer_limit] or to the rule that a retainer is of the
    employer's level or lower, and the employer can be dead.

    Naming a new employer for a member who already is a retainer moves them to that character's service. Their
    controller follows when it was the old employer, and stays the referee when the referee had it. The command
    draws nothing and takes no time. A command that would change nothing in a retainer's record is refused, as
    [`GrantControl`][osrlib.crawl.commands.GrantControl] and
    [`MakePlayerCharacter`][osrlib.crawl.commands.MakePlayerCharacter] refuse theirs.

    The session acts on `deserting`, as
    [`RetainerRecord.deserting`][osrlib.crawl.party.RetainerRecord.deserting] describes. Setting it has the
    retainer flee while a player character stands: in a battle they declare only a retreat, and they leave the party,
    with what they carry, at the end of the first command after which no encounter is open. With no encounter open,
    that's this command. While no player character stands, they stay and take orders as before, still deserting. So
    set `deserting=True` in town, on the road, or while exploring to make the retainer leave. Clearing it during an
    encounter keeps a retainer who failed a loyalty check. The command leaves the controller as it is, so give a
    kept retainer's orders back to the employer with `GrantControl`.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_member` - `member_id` or `employer_id` matches no party member. The rejection
          has the id as `character`.
        - `party.retainer.own_employer` - `employer_id` names the member themself.
        - `party.retainer.employer_not_player_character` - `employer_id` names a retainer or a companion. The
          rejection has that member's `kind`.
        - `party.retainer.unchanged` - the member is a retainer already, and every field the command sets has the
          value in their record, or the command sets none.
        - `party.retainer.no_employer` - the member isn't a retainer yet, and `employer_id` is `None`.
        - `party.retainer.employs_retainers` - the member isn't a retainer yet and employs retainers.
          Make those retainers player characters, or move them to another employer, first.

        The session checks in this order and reports the first that fails.

    Events:
        A [`MemberKindChangedEvent`][osrlib.crawl.events.MemberKindChangedEvent] when the member wasn't a
        retainer. A [`RetainerSetEvent`][osrlib.crawl.events.RetainerSetEvent] with the record's
        player-visible fields when the member wasn't a retainer or any of those fields changed. A
        [`ControlChangedEvent`][osrlib.crawl.events.ControlChangedEvent] when the member's controller changed. A
        referee-visible [`LoyaltyChangedEvent`][osrlib.crawl.events.LoyaltyChangedEvent] when the member wasn't a
        retainer or the loyalty score changed. Then a `ControlChangedEvent` for each companion the member
        controlled, in the order of the party's companion records. When the command leaves a deserter who can
        leave at once, the events of the departure follow, ending in a
        [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] with the reason `deserted`.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import SetRetainer
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        rules = Ruleset()
        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        fighter = dict(class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=stream)
        hild, osric = (create_character(name=name, **fighter).character for name in ("Hild", "Osric"))
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hild, osric]), adventure, seed=7)

        # Osric enters Hild's service for 2 gp a day. The players see three of the four events.
        hire = SetRetainer(member_id="character-0002", employer_id="character-0001", wage_cp_per_day=200)
        result = session.execute(hire)
        print([event.event_type for event in result.events])
        # ['member_kind_changed', 'retainer_set', 'control_changed', 'loyalty_changed']
        print([event.visibility.value for event in result.events])
        # ['player', 'player', 'player', 'referee']
        record = session.party.retainer_record("character-0002")
        print(record.wage_cp_per_day, record.treasure_share_pct, record.xp_share_pct)
        # 200 50 50

        # A later ruling changes one field and leaves the rest.
        session.execute(SetRetainer(member_id="character-0002", owed_cp=400))
        print(session.party.retainer_record("character-0002").owed_cp)
        # 400
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["set_retainer"] = "set_retainer"
    member_id: str
    """The member who becomes a retainer, or the retainer whose record changes, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""
    employer_id: str | None = None
    """The player character the retainer works for, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. It's
    required for a member who isn't a retainer yet. `None`, the default, keeps a retainer's employer."""
    loyalty: int | None = Field(default=None, ge=2, le=12)
    """The retainer's loyalty score, from 2 to 12. `None`, the default, keeps a retainer's score, and gives a new
    retainer the score for the employer's Charisma."""
    wage_cp_per_day: int | None = Field(default=None, ge=0, le=100_000_000)
    """The retainer's daily fee, in copper pieces, from 0 to 100,000,000. `None`, the default, keeps a retainer's
    wage, and gives a new retainer 100, which is 1 gp a day."""
    treasure_share_pct: int | None = Field(default=None, ge=0, le=100)
    """The retainer's share of treasure, as a percentage of a player character's share, from 0 to 100. `None`, the
    default, keeps a retainer's share, and gives a new retainer 50, a half share."""
    xp_share_pct: int | None = Field(default=None, ge=0, le=100)
    """How much of each experience award the retainer keeps, as a percentage from 0 to 100. `None`, the default,
    keeps a retainer's percentage, and gives a new retainer the ruleset's
    [`retainer_xp_pct`][osrlib.core.ruleset.Ruleset.retainer_xp_pct]."""
    owed_cp: int | None = Field(default=None, ge=0, le=100_000_000)
    """Pay that has come due and hasn't been paid, in copper pieces, from 0 to 100,000,000. `None`, the default,
    keeps what a retainer is owed, and a new retainer is owed 0."""
    deserting: bool | None = None
    """Whether the retainer is deserting. Send `True` to rule that they flee and leave, which they do while a player
    character stands, and `False` to rule that they stay. `None`, the default, keeps a retainer's state, and a new
    retainer isn't deserting."""


class MakePlayerCharacter(Command):
    """Referee: make a retainer or a companion a player character.

    The session deletes the member's retainer or companion record, and from then on the member is a player
    character: a player gives their orders, they take a full share of every experience award, and they
    have no employer, wage, or loyalty score. Use it to give a player whose character died a retainer or a
    companion to play. The member keeps their place in the marching order, their sheet, and everything they
    carry.

    The session deletes what a retainer was owed with the record, so pay it first when it matters. The command is a
    ruling, so no rule about who may take over a retainer applies to it. It draws nothing and takes no time.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_member` - `member_id` matches no party member.
        - `party.kind.unchanged` - the member is already a player character.

        The session checks in this order and reports the first that fails.

    Events:
        A [`MemberKindChangedEvent`][osrlib.crawl.events.MemberKindChangedEvent] with the kind the member was,
        then a [`ControlChangedEvent`][osrlib.crawl.events.ControlChangedEvent] that gives the member's orders to
        the member's player.

    Examples:
        ```python
        from osrlib.crawl.commands import MakePlayerCharacter

        promote = MakePlayerCharacter(member_id="character-0005")
        print(promote.command_type, promote.member_id)
        # make_player_character character-0005
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["make_player_character"] = "make_player_character"
    member_id: str
    """The retainer or companion who becomes a player character, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""


class SetReputation(Command):
    """Referee: set a party member's reputation as an employer.

    A character's reputation is the modifier it gives the hiring roll of every
    [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] the character makes: 0, -1, or -2. The OSE SRD's
    Retainers page says "A penalty of -1 or -2 may be applied, if the hiring PC has a bad reputation", and leaves
    what earns one to the referee. osrlib's rule is 1 for each retainer who leaves the character with pay still
    owed, to -2 at worst. The session applies that rule itself when a retainer leaves with
    [`RetainerRecord.owed_cp`][osrlib.crawl.party.RetainerRecord.owed_cp] above 0: one who deserts, quits after
    [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers], or is let go with a
    [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer]. Use this command for every other ruling: to give a
    bad name to a character who left a retainer to die, or to clear one that the character has made amends for.

    The players see the reputation as
    [`MemberView.reputation`][osrlib.crawl.views.MemberView.reputation]. The command draws nothing and takes no
    time. Any member can be named, and the reputation of a retainer or a companion does nothing until they become a
    player character, because only a player character hires.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `party.reputation.unchanged` - the member's reputation is already `reputation`.

    Events:
        A [`ReputationChangedEvent`][osrlib.crawl.events.ReputationChangedEvent] with the reputation now and before.

    Examples:
        ```python
        from osrlib.crawl.commands import SetReputation

        ruling = SetReputation(character_id="character-0001", reputation=-1)
        print(ruling.command_type, ruling.reputation)
        # set_reputation -1
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["set_reputation"] = "set_reputation"
    character_id: str
    """The member whose reputation is set, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""
    reputation: int = Field(ge=-2, le=0)
    """The reputation to set: 0 for none, or -1 or -2 for a bad one. The value is the modifier to the member's
    hiring rolls, and the SRD allows no penalty beyond -2."""


class SetHiringIllWill(Command):
    """Referee: set or clear the ill will that makes hiring in the town harder.

    When an applicant answers an [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] with ill will, the OSE
    SRD's Retainers page gives "a –1 penalty to further hiring reaction rolls made in the same settlement or
    area", and the session applies it to every later offer in the town. The SRD doesn't say when the ill will
    ends, so the session never ends it. Use this command to end it when you rule that the town has forgotten, or
    to set it when the party has given the town another reason to think badly of it.

    The players see the state as
    [`PlayerView.town_hiring_ill_will`][osrlib.crawl.views.PlayerView.town_hiring_ill_will]. The command draws
    nothing and takes no time.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `town.hiring.ill_will_unchanged` - the town's ill will is already as `ill_will` states.

    Events:
        An [`IllWillChangedEvent`][osrlib.crawl.events.IllWillChangedEvent].

    Examples:
        ```python
        from osrlib.crawl.commands import SetHiringIllWill

        forgiven = SetHiringIllWill(ill_will=False)
        print(forgiven.command_type, forgiven.ill_will)
        # set_hiring_ill_will False
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["set_hiring_ill_will"] = "set_hiring_ill_will"
    ill_will: bool
    """Whether hiring rolls in the town have the penalty of 1: `True` to set it, `False` to clear it."""


class CheckLoyalty(Command):
    """Referee: roll a retainer's loyalty check now, and have the retainer desert if it fails.

    Use it when you rule that a retainer is in "unexpectedly great danger", the OSE SRD's words for when a
    retainer checks loyalty: the party walks into a dragon's lair, a retainer is ordered across a rotten bridge, or
    a spell has just dropped the fighter in front of them. The session rolls 2d6 against the retainer's loyalty
    score with [`check_loyalty`][osrlib.core.retainers.check_loyalty], on the `"loyalty"` stream, and the check
    passes on a roll at or under the score plus `modifier`.

    A retainer who passes carries on, and the players learn nothing. A retainer who fails deserts, exactly as one who
    fails a check the session rolls itself: the session sets
    [`RetainerRecord.deserting`][osrlib.crawl.party.RetainerRecord.deserting] and gives the retainer's orders to the
    referee, or leaves them with the employer when [`Ruleset.referee`][osrlib.core.ruleset.Ruleset.referee] is
    `"absent"`. While a player character stands, the only declaration it accepts from the retainer in a battle is a
    retreat, and the retainer leaves the party, with what they carry, at the end of the first command after which no
    encounter is open. With no encounter open, that's this command. While every player character is dead or turned to
    stone, the retainer stays and takes orders as before, so the players can go on. To keep a retainer who failed, clear
    `deserting` with [`SetRetainer`][osrlib.crawl.commands.SetRetainer] before the encounter ends, and give the orders
    back with [`GrantControl`][osrlib.crawl.commands.GrantControl].

    The session rolls its own checks when a retainer's employer falls and when half the party has fallen in a
    battle, while [`Ruleset.retainer_peril_checks`][osrlib.core.ruleset.Ruleset.retainer_peril_checks] is on.
    This command is for every other danger, and for every check at a table that turns the flag off. It's independent
    of the session's own checks: it rolls whenever you send it, and it doesn't count as one of the two checks a
    battle makes. The command is for a check in peril. The SRD's other loyalty check, after an adventure, isn't
    this command.

    A retainer who is asleep, paralysed, or turned to stone can check, because the ruling is yours, and one who
    fails leaves once they can walk and a player character stands. The command takes no time.

    An adventure can issue the command as a trigger's consequence or a quest's reward, with
    [`RETAINERS_SELECTOR`][osrlib.crawl.triggers.RETAINERS_SELECTOR] as the `member_id`. Each retainer who is
    alive and isn't deserting then checks, in marching order, and a party with no such retainer checks nothing.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`

    Rejections:
        - `session.command.wrong_mode` - the session has ended.
        - `session.command.unknown_member` - `member_id` matches no party member.
        - `party.loyalty.not_a_retainer` - the member is a player character or a companion, who has no loyalty
          score. The rejection includes the member's `kind`.
        - `party.member.dead` - the retainer is dead.
        - `party.loyalty.already_deserting` - the retainer is deserting already.

        The session checks in this order and reports the first that fails. A refused command rolls nothing.

    Events:
        A referee-only [`LoyaltyCheckedEvent`][osrlib.core.events.LoyaltyCheckedEvent] with the roll, the score, the
        modifier, and the cause `ruling`. After a failed check, a
        [`RetainerSetEvent`][osrlib.crawl.events.RetainerSetEvent] with `deserting` set, and then, when a player had the
        retainer's orders, a [`ControlChangedEvent`][osrlib.crawl.events.ControlChangedEvent] with the code
        `session.retainer.deserting`. With no encounter open and a player character standing, the events of the
        retainer's departure follow, ending in a [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] with the
        reason `deserted`.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import CheckLoyalty, SetRetainer
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        rules = Ruleset()
        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        fighter = dict(class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=stream)
        hild, osric = (create_character(name=name, **fighter).character for name in ("Hild", "Osric"))
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hild, osric]), adventure, seed=7)
        session.execute(SetRetainer(member_id="character-0002", employer_id="character-0001"))

        # A check with a bonus of 2. Only the referee sees the roll, and Osric stays.
        result = session.execute(CheckLoyalty(member_id="character-0002", modifier=2))
        check = result.events[0]
        print(check.visibility.value, check.cause, check.roll, check.loyalty + check.modifier, check.passed)
        # referee ruling 5 9 True

        # A check at -12 always fails. Osric deserts, and leaves at once because no encounter is open.
        result = session.execute(CheckLoyalty(member_id="character-0002", modifier=-12))
        print([event.event_type for event in result.events])
        # ['loyalty_checked', 'retainer_set', 'control_changed', 'member_removed']
        print(result.events[2].code, result.events[3].reason.value)
        # session.retainer.deserting deserted
        print([member.name for member in session.party.members])
        # ['Hild']
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {
            SessionMode.TOWN,
            SessionMode.TRAVELING,
            SessionMode.EXPLORING,
            SessionMode.ENCOUNTER,
            SessionMode.BATTLE,
            SessionMode.TACTICAL,
        }
    )
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["check_loyalty"] = "check_loyalty"
    member_id: str = Field(min_length=1)
    """The retainer who checks, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. In an adventure's
    consequence, write [`RETAINERS_SELECTOR`][osrlib.crawl.triggers.RETAINERS_SELECTOR] instead."""
    modifier: StrictInt = Field(default=0, ge=-12, le=12)
    """What to add to the loyalty score for this check, from -12 to 12. A positive number makes the check easier
    to pass, and a negative number makes it harder. The SRD specifies none, so the size is your ruling. The score
    itself doesn't change. The default is 0."""


class JoinParty(Command):
    """Referee: bring one of the adventure's characters into the party as a companion.

    A companion is a person the story puts in the party: a guide, a rescued prisoner, or someone the party
    escorts. The adventure lists the people who can join in
    [`Adventure.characters`][osrlib.crawl.adventure.Adventure.characters], and this command names one by their
    [`id`][osrlib.crawl.adventure.CharacterSpec.id]. An author writes it as one of a trigger's consequences or as a
    quest's reward, and a referee sends it directly. To free a prisoner the adventure keys in a room as a monster,
    a trigger sends an [`EndEncounter`][osrlib.crawl.commands.EndEncounter] and then this command.

    The session builds the character, gives them a member id, and puts them at the back of the marching order, so
    the front rank doesn't change. They join as a companion, with a
    [`CompanionRecord`][osrlib.crawl.party.CompanionRecord] that has the character's
    [`xp_share_pct`][osrlib.crawl.adventure.CharacterSpec.xp_share_pct].
    [`Ruleset.companion_control`][osrlib.core.ruleset.Ruleset.companion_control] decides who gives their orders:
    the referee, by default, or the first living player character in marching order. Read the new id and the
    controller from the event. A companion takes no pay and no share of treasure, and counts against no
    character's limit of retainers.

    The session builds the character with [`generate_npc_adventurer`][osrlib.core.npc.generate_npc_adventurer]
    from what the adventure states and rolls the rest on the `npc_party` stream, in this order: the alignment d6,
    unless the adventure states the alignment; the six ability scores, 3d6 each, unless it states them; the hit
    die of each level, which it rolls even when the adventure states the hit points; and, for a spell caster, one
    draw for each memorization slot. They join at full hit points, with the experience points of their level's
    threshold, no coins, and the gear the adventure lists or their class's standard kit. Joining takes no time.

    Each character can join once. [`GameSession.joined_characters`][osrlib.crawl.session.GameSession.joined_characters]
    records which member each character became, even after they leave or die. A companion
    who dies stays in the party as a body.

    `GameSession` refuses a direct `JoinParty` during an encounter or battle. When a trigger or
    quest reward issues it during a fight, [`HoldUntilEncounterEnds`][osrlib.crawl.commands.HoldUntilEncounterEnds]
    keeps it until no encounter is open. The companion can join then if the command is still legal.

    Modes:
        `town`, `traveling`, `exploring`

    Rejections:
        - `session.command.wrong_mode` - an encounter or a battle is open, or the session has ended.
        - `party.join.unknown_character` - `character_ref` is the id of none of the adventure's characters. The
          rejection has the id as `character_ref`.
        - `party.join.already_joined` - the character has joined in this session already. The rejection has the
          id as `character_ref` and the member they became as `character`.
        - `party.full` - the party has [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members, 100, the
          dead included. The rejection has the number as `members` and the most as `limit`.

        The session checks in this order and reports the first that fails.

    Events:
        A [`MemberAddedEvent`][osrlib.crawl.events.MemberAddedEvent] with the new member's id, name, class, and
        level, the kind `companion`, and the controller. When the referee controls the companion, the event also
        has the class the players see, and the players' copy has that class and no level.

    Examples:
        ```python
        from osrlib.crawl.commands import JoinParty

        freed = JoinParty(character_ref="the-prisoner", source="trigger:cell-door")
        print(freed.command_type, freed.character_ref)
        # join_party the-prisoner
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["join_party"] = "join_party"
    character_ref: str = Field(min_length=1)
    """The [`id`][osrlib.crawl.adventure.CharacterSpec.id] of the character who joins, one of the adventure's
    [`characters`][osrlib.crawl.adventure.Adventure.characters]. It's the id the author wrote, not a member id:
    the session gives the companion a member id when they join. In an adventure document,
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports an id that names no character."""


class LeaveParty(Command):
    """Referee: take a companion who joined from the adventure's characters out of the party.

    Use it when the story takes a companion away: a guide who goes no further than the bridge, or an envoy the
    party has brought home. An author writes it as one of a trigger's consequences or as a quest's reward, with the
    same [`id`][osrlib.crawl.adventure.CharacterSpec.id] the [`JoinParty`][osrlib.crawl.commands.JoinParty] named,
    and a referee sends it directly. The companion can be alive, dead, asleep, or turned to stone. They don't come
    back: the session refuses a second `JoinParty` for the same character.

    The companion leaves with their own gear, which is the mundane equipment they carry, worn and in hand
    included. What they carry for the party stays in it: every coin, gem, piece of jewellery, and magic item, and
    any item the adventure depends on, as [`RemoveMember`][osrlib.crawl.commands.RemoveMember] counts them. Those
    pass to the first other member in marching order who can act, or, when nobody else can act, to the first who is
    neither dead nor turned to stone. They arrive unequipped in that member's pack, as they do after a
    `RemoveMember` with `give_to`, so nothing the party found, and nothing it needs to finish the adventure, leaves
    the game. A lantern or a torch burning in the companion's hand leaves with them.

    The companion leaves through the path every departure takes. The session deletes their record, ends the
    effects on them, drops what it tracks about them, and retires their id, exactly as `RemoveMember` describes.
    The [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] has the
    [`reason`][osrlib.crawl.events.MemberRemovedEvent.reason] `left`. Leaving makes no draws and takes no time.

    The command applies only to a member who is still a companion. A referee who has made the companion a retainer
    or a player character has taken them out of the adventure's hands, so the session refuses the command for them,
    and a referee removes them with `RemoveMember`.

    `GameSession` refuses a direct `LeaveParty` during an encounter or battle. When a trigger or
    quest reward issues it during a fight, [`HoldUntilEncounterEnds`][osrlib.crawl.commands.HoldUntilEncounterEnds]
    keeps it until no encounter is open. The companion can leave then if the command is still
    legal. The last member still standing can't leave.

    Modes:
        `town`, `traveling`, `exploring`

    Rejections:
        - `session.command.wrong_mode` - an encounter or a battle is open, or the session has ended.
        - `party.leave.unknown_character` - `character_ref` is the id of none of the adventure's characters. The
          rejection has the id as `character_ref`.
        - `party.leave.not_in_party` - the character isn't in the party: they never joined, or they have left
          already. The rejection has the id as `character_ref`.
        - `party.leave.not_companion` - the member the character became is a retainer or a player character now.
          The rejection has the member's id as `character` and their `kind`.
        - `party.remove.last_standing` - no other member is standing, which means neither dead nor turned to
          stone. The rejection has the member's id as `character`.

        The session checks in this order and reports the first that fails.

    Events:
        An [`EffectReleasedEvent`][osrlib.core.events.EffectReleasedEvent] for each effect of an equipped magic
        item that stays, then an [`ItemsGivenEvent`][osrlib.crawl.events.ItemsGivenEvent] with what stayed in the
        party, when anything did. Then a [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] with the
        member's id and name, the reason `left`, and in `given_to` the member who took what stayed. Last, a
        [`LightEvent`][osrlib.crawl.events.LightEvent] for each light that left with the companion.

    Examples:
        ```python
        from osrlib.crawl.commands import LeaveParty

        parted = LeaveParty(character_ref="marsh-guide", source="trigger:the-bridge")
        print(parted.command_type, parted.character_ref)
        # leave_party marsh-guide
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["leave_party"] = "leave_party"
    character_ref: str = Field(min_length=1)
    """The [`id`][osrlib.crawl.adventure.CharacterSpec.id] of the character who leaves, one of the adventure's
    [`characters`][osrlib.crawl.adventure.Adventure.characters]: the id a `JoinParty` named, not the member id
    the session gave them. In an adventure document,
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports an id that names no character."""


class TakeControl(Command):
    """Give the orders of a companion that a player controls to another player's character.

    Use it to let the players settle among themselves who runs a companion. A companion always joins with a
    controller, because a command resolves at once and the session can't wait for the players to answer "who
    takes them?". Under [`Ruleset.companion_control`][osrlib.core.ruleset.Ruleset.companion_control] `"player"`
    that controller is the first living player character in marching order. A client with several players asks
    them, and sends this command for the one who volunteers. The session asks no consent of the player who has the
    companion now, and it can't, because it knows characters and not players. A game that wants consent asks for it
    before it sends the command. One person who plays the whole party has no need of this command, because it moves
    a companion between two characters the same person plays.

    The session accepts the command only for a companion a player already controls. A companion the referee
    controls stays the referee's: a referee hands one over with
    [`GrantControl`][osrlib.crawl.commands.GrantControl] and takes one back with
    [`RevokeControl`][osrlib.crawl.commands.RevokeControl]. It doesn't apply to a retainer, whose controller is
    their employer, or to a player character, who gives their own orders. The new controller is a player
    character, who can be dead, since the player of a dead character is still at the table.

    The companion's sheet stays in [`PlayerView.party`][osrlib.crawl.views.PlayerView.party], with the new
    controller in [`MemberView.controller_id`][osrlib.crawl.views.MemberView.controller_id]. The session doesn't
    enforce control, as `GrantControl` describes. The command orders `character_id`, the character who takes the
    companion, so [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission] returns
    that character, and a server that knows which player plays which character accepts the command only from that
    character's player. It draws nothing and takes no time.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`

    Rejections:
        - `session.command.wrong_mode` - the session has ended.
        - `session.command.unknown_member` - `member_id` or `character_id` matches no party member. The rejection
          has the id as `character`.
        - `party.control.player_character` - `member_id` names a player character, whose control doesn't change.
        - `party.control.retainer` - `member_id` names a retainer, whose controller is their employer. The
          rejection has the employer's id as `employer`.
        - `party.control.referee_controls` - `member_id` names a companion the referee controls.
        - `party.control.controller_not_player_character` - `character_id` names a retainer or a companion, and
          only a player character can control another member. The rejection has that member's `kind`.
        - `party.control.unchanged` - `character_id` already controls the companion.

        The session checks in this order and reports the first that fails.

    Events:
        A [`ControlChangedEvent`][osrlib.crawl.events.ControlChangedEvent] with the companion, the new
        controller, and the one before.

    Examples:
        ```python
        from osrlib.crawl.commands import TakeControl

        volunteer = TakeControl(character_id="character-0002", member_id="character-0005")
        print(volunteer.character_id, volunteer.member_id)
        # character-0002 character-0005
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {
            SessionMode.TOWN,
            SessionMode.TRAVELING,
            SessionMode.EXPLORING,
            SessionMode.ENCOUNTER,
            SessionMode.BATTLE,
            SessionMode.TACTICAL,
        }
    )
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["take_control"] = "take_control"
    character_id: str
    """The player character whose player gives the companion's orders from now on, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""
    member_id: str
    """The companion whose orders change hands, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. A player
    has to control them already."""


class ChooseClass(Command):
    """Have a normal human who has gained experience take an adventuring class, at level 1.

    A normal human is a member of the class `"normal_human"` at level 0: a person with no adventuring class, such
    as a porter hired as a retainer. The OSE SRD's Retainers page says "When a normal human (i.e. a retainer of
    level 0 with no character class) gains XP, they must choose an adventuring character class." A normal human
    keeps the experience they're awarded, and from their first point the session accepts this command for them.
    Send it in town, on the road, or while exploring, when the player has picked the class.

    Until then the normal human plays on at level 0, with the normal human's saving throws and attack rolls, and
    their experience keeps adding up. The session blocks nothing while the choice waits, because osrlib can't
    choose for the player, and waiting gains the normal human nothing: experience they have past one point short
    of the class's second level is lost when they choose.

    [`PlayerView.class_choice_rejections`][osrlib.crawl.views.PlayerView.class_choice_rejections] lists each
    normal human in the party with the rejection the session gives each class now, so a client can build the
    screen from the view. A normal human is human, so the classes open to them are the cleric, the fighter, the
    magic-user, and the thief: the dwarf, the elf, and the halfling are classes of their own races.

    The member keeps their name, id, ability scores, alignment, conditions, and everything they carry, and they
    keep their kind, so a retainer stays a retainer with the same terms. The session calls
    [`choose_class`][osrlib.core.character.choose_class], which has osrlib's rulings on the rest:

    - The member is level 1 in the class, and keeps their experience up to one point short of the class's second
      level.
    - The session rolls the class's first-level hit die with the CON modifier on the `advancement` stream, as it
      rolls the hit die of a level gained. When the roll beats the member's maximum hit points, both their maximum
      and their current hit points rise by the difference. Otherwise their hit points stay as they are.
    - An item the member wears or wields that the class can't use goes into their pack. A magic item's worn
      effects end as they would with [`UnequipItem`][osrlib.crawl.commands.UnequipItem].
    - A magic-user starts with a spell book of one first-level spell, named in `spell_ids`.

    The command takes no game time. A refused command rolls nothing and changes nothing.

    The session accepts this command for any member, as it accepts every order. A referee chooses the class of a
    normal human the referee runs by sending the same command. A server that seats players refuses a player's
    `ChooseClass` for a member the player doesn't control, with
    [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission].

    Modes:
        `town`, `traveling`, `exploring`

    Rejections:
        - `session.command.wrong_mode` - the party is in an encounter or a battle, or the session has ended.
        - `session.command.unknown_member` - `character_id` matches no party member.
        - `session.command.member_incapacitated` - the member is dead, paralysed, petrified, or asleep.
        - `session.command.member_confused` - the member is confused, and can't be told to do anything.
        - `creation.class.unknown` - `class_id` names no built-in class. The rejection has the id as `class`.
        - `creation.class.not_level_zero` - the member isn't a normal human: they have an adventuring class
          already.
        - `creation.class.no_experience` - the member has no experience points yet.
        - `creation.class.level_zero_class` - `class_id` is `"normal_human"`, which isn't an adventuring class.
        - `creation.class.race_mismatch` - the class is of another race, like the dwarf.
        - `creation.class.requirements_not_met` - a score is below the class's minimum, once for each.
        - `items.curse.stuck` - the member wears or wields an item the class can't use, and its curse is revealed,
          so it can't come off.
        - `magic.book.not_arcane`, `magic.book.unknown_spell`, `magic.book.wrong_list`, `magic.book.duplicate`,
          and `magic.book.capacity_mismatch` - `spell_ids` isn't a starting spell book for the class: one
          first-level spell for a magic-user, and none for every other class.

        The session checks in this order and reports the first that fails, except that it reports every unmet
        requirement, and every fault in the spell book, together.

    Events:
        A [`ClassChosenEvent`][osrlib.crawl.events.ClassChosenEvent] with the class, the experience kept, the hit
        points gained, and the items put away.

    Examples:
        ```python
        from osrlib.core.abilities import AbilityScore
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import Character
        from osrlib.core.events import Visibility
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import ChooseClass
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        sheet = {"race": "human", "scores": {ability: 12 for ability in AbilityScore}, "alignment": Alignment.LAWFUL}
        hild = Character(name="Hild", class_id="fighter", level=2, xp=2000, max_hp=12, current_hp=12, **sheet)
        odo = Character(name="Odo", class_id="normal_human", level=0, xp=250, max_hp=3, current_hp=3, **sheet)
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        party = Party(members=[hild, odo])
        session = GameSession.new(party, adventure, seed=17)

        choices = session.view(Visibility.PLAYER).class_choice_rejections["character-0002"]
        print([class_id for class_id, rejections in choices.items() if not rejections])
        # ['cleric', 'fighter', 'magic_user', 'thief']

        result = session.execute(ChooseClass(character_id="character-0002", class_id="thief"))
        print([event.code for event in result.events])
        # ['session.member.class_chosen']
        odo = session.member("character-0002")
        print(odo.class_id, odo.level, odo.xp, odo.max_hp)
        # thief 1 250 3
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.PLAY
    command_order: ClassVar[CommandOrder | None] = CommandOrder.MEMBER
    command_order_fields: ClassVar[tuple[str, ...]] = ("character_id",)

    command_type: Literal["choose_class"] = "choose_class"
    character_id: str
    """The normal human who takes the class, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""
    class_id: str
    """The class they take, as a built-in class id: `"cleric"`, `"fighter"`, `"magic_user"`, or `"thief"` for a
    normal human. [`PlayerView.class_choice_rejections`][osrlib.crawl.views.PlayerView.class_choice_rejections]
    lists every class with the reason the session would refuse it."""
    spell_ids: tuple[str, ...] = Field(default=(), max_length=100)
    """The spells of a magic-user's starting spell book, by spell id: exactly one first-level magic-user spell,
    as at character creation, such as `("sleep",)`. Leave it empty for every other class. It takes at most 100
    ids."""


class AwardXP(Command):
    """Referee: give one character experience points, apart from the XP the session awards.

    Use it for a quest reward or for any other XP you grant. This command is legal in
    every mode except `returning`, so you can grant an adventure's rewards after the
    session has ended. The class's prime-requisite bonus or penalty applies to the award,
    and the award can raise the character a level. A normal human, at level 0, gains no level: they keep the
    experience and take a class with [`ChooseClass`][osrlib.crawl.commands.ChooseClass].

    A retainer or a companion keeps only part of an award, as they do of the experience the session awards: the
    percentage [`Party.xp_share_pct`][osrlib.crawl.party.Party.xp_share_pct] returns for them, rounded down, before
    the class's adjustment. The rest is lost. To give one of them an exact amount, send a larger award, or change
    the percentage of a retainer with [`SetRetainer`][osrlib.crawl.commands.SetRetainer] first.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_member` - `character_id` matches no party member.

    Events:
        [`XpAwardedEvent`][osrlib.crawl.events.XpAwardedEvent] with the award, the percentage
        the member kept, the adjusted award, and the level after. When the award reaches the next level, a
        [`CharacterLeveledUpEvent`][osrlib.crawl.events.CharacterLeveledUpEvent]
        follows with the levels, the hit points gained, and the new title.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["award_xp"] = "award_xp"
    character_id: str
    """The member who receives the experience, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id]. A command you issue yourself has a
    member id here, and the session refuses any other value with `session.command.unknown_member`.
    A consequence or a reward in an adventure document has a party selector instead,
    `"@party"` for every living member or `"@first"` for the first living member, because the
    session assigns member ids when it starts. The trigger and quest interpreter replaces the selector
    with member ids before it issues the command.

    A consequence or a reward can also name one of the adventure's characters by
    [`CharacterSpec.id`][osrlib.crawl.adventure.CharacterSpec.id], for a companion, as
    [`PARTY_SELECTOR`][osrlib.crawl.triggers.PARTY_SELECTOR] describes."""
    amount: int = Field(ge=0)
    """The award before the member's share and the class's prime-requisite adjustment. B/X grants at most one level
    per award. XP that would raise the character two levels stops one point short of the
    second level, and the rest is lost. Send another award to raise the character further."""


class SetFlag(Command):
    """Referee: set a session flag, like one that records your ruling that the crypt's curse is lifted.

    A flag is a named value you store in the session. This command is legal in
    every mode except `returning`. Flags are saved with the session. Your code and
    listeners read them from the referee view. To test one in an adventure document, use a
    [`FlagEqualsCondition`][osrlib.crawl.gates.FlagEqualsCondition], like the condition on
    a door that opens once the curse is lifted.

    Something the players do themselves, such as pulling a lever, is a feature's
    [`use`][osrlib.crawl.dungeon.FeatureSpec.use] that they work with
    [`UseFeature`][osrlib.crawl.commands.UseFeature], and a trigger on a
    [`FeatureUsedPattern`][osrlib.crawl.triggers.FeatureUsedPattern] says what it does. Such a trigger can
    set a flag here to record that it happened.

    Each write records the clock's round in
    [`GameSession.flag_rounds`][osrlib.crawl.session.GameSession.flag_rounds], and restarts any
    [`TimeElapsedPattern`][osrlib.crawl.triggers.TimeElapsedPattern] count from the flag, even a write of the value
    the flag already holds.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        None.

    Events:
        [`FlagSetEvent`][osrlib.crawl.events.FlagSetEvent] with the key and value.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["set_flag"] = "set_flag"
    key: str = Field(min_length=1)
    """The flag's name: any non-empty string you choose. Keep a name the same between releases
    of your game, because saves contain the flags and adventure documents refer to them by name."""
    value: str | int | bool
    """What the flag is set to: a string, an integer, or a boolean. Setting a flag that's
    already set replaces its value. To compare this value in an adventure document, use a
    [`FlagEqualsCondition`][osrlib.crawl.gates.FlagEqualsCondition]. So a door that opens
    once the curse is lifted is a flag set here, and a gate on the door that tests it."""


class IncrementFlag(Command):
    """Referee: add to a session flag that holds a count, like the skeletons the party has destroyed.

    The session adds `by` to the flag's value and stores the sum. A flag that was never written
    counts as 0, so the first increment stores `by`. Use it as a trigger's consequence to count
    events one at a time, and test the count with a
    [`FlagAtLeastCondition`][osrlib.crawl.gates.FlagAtLeastCondition]. The guide
    [Gates, triggers, and quests](https://mmacy.github.io/osrlib-python/guides/gates-triggers-quests/)
    shows two triggers that count the skeletons the party destroys in a crypt and react when the
    count reaches eight.

    Like [`SetFlag`][osrlib.crawl.commands.SetFlag], this command is legal in every mode except `returning`.
    Each accepted increment records the clock's round in
    [`GameSession.flag_rounds`][osrlib.crawl.session.GameSession.flag_rounds], and restarts any
    [`TimeElapsedPattern`][osrlib.crawl.triggers.TimeElapsedPattern] count from the flag, as a `SetFlag` does. A
    refused increment records nothing.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.flag_not_a_count` - the flag holds a string or a `bool`, not a whole
          number. The rejection includes the flag's key.
        - `session.command.flag_count_limit` - the new count would be more than 1,000,000, the
          largest count a `FlagAtLeastCondition` can test. The rejection includes the flag's
          key and the limit, and the flag keeps its count.

    Events:
        [`FlagSetEvent`][osrlib.crawl.events.FlagSetEvent] with the key and the new count, so a
        [`FlagSetPattern`][osrlib.crawl.triggers.FlagSetPattern] reacts to an increment as it does to a
        `SetFlag`.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import IncrementFlag, SetFlag
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        rules = Ruleset()
        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hero = create_character(
            name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=stream
        ).character
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hero]), adventure, seed=7)

        session.execute(IncrementFlag(key="crypt.skeletons_destroyed"))
        session.execute(IncrementFlag(key="crypt.skeletons_destroyed", by=2))
        print(session.flags)
        # {'crypt.skeletons_destroyed': 3}

        session.execute(SetFlag(key="crypt.curse", value="lifted"))
        refused = session.execute(IncrementFlag(key="crypt.curse"))
        print(refused.rejections[0].code)
        # session.command.flag_not_a_count
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["increment_flag"] = "increment_flag"
    key: str = Field(min_length=1)
    """The flag's name. The flag has to be unset or hold an `int`."""
    by: StrictInt = Field(default=1, ge=1, le=1_000_000)
    """How much to add, from 1 to 1,000,000. It has to be an `int`: a `bool` or a string fails
    validation. The default is 1."""


class RollFlag(Command):
    """Referee: roll dice and store the total in a session flag, so later conditions can read the result.

    Use it as a trigger's consequence for a module's "one of three rumours" or "on a 1 or 2 this, otherwise that".
    The players choose an act, a trigger rolls `"1d3"` into a flag, and other triggers, gates, and `shown_when`
    conditions test the flag. Test for one result with a
    [`FlagEqualsCondition`][osrlib.crawl.gates.FlagEqualsCondition], and for a result or higher with a
    [`FlagAtLeastCondition`][osrlib.crawl.gates.FlagAtLeastCondition]. For a chance that decides whether one trigger
    fires, with no result to keep, set
    [`TriggerSpec.chance_in_six`][osrlib.crawl.triggers.TriggerSpec.chance_in_six] instead.

    Every run rolls again and replaces what the flag held. For a result that has to stay, send the command from a
    trigger that fires once. The session draws the dice from
    [`ADJUDICATION_STREAM`][osrlib.crawl.session.ADJUDICATION_STREAM], the stream
    [`RollDice`][osrlib.crawl.commands.RollDice] uses, so the roll never changes what the rules draw, and a replay
    rolls the same. The command is legal in every mode except `returning`. It records the clock's
    round in [`GameSession.flag_rounds`][osrlib.crawl.session.GameSession.flag_rounds], as
    [`SetFlag`][osrlib.crawl.commands.SetFlag] does.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        None.

    Events:
        [`DiceRolledEvent`][osrlib.crawl.events.DiceRolledEvent] with the dice, then
        [`FlagSetEvent`][osrlib.crawl.events.FlagSetEvent] with the key and the total, so a
        [`FlagSetPattern`][osrlib.crawl.triggers.FlagSetPattern] reacts to the roll. Both have referee visibility.

    Examples:
        ```python
        from osrlib.crawl.commands import RollFlag

        rumour = RollFlag(key="innkeeper.rumour", expression="1d3")
        print(rumour.model_dump(mode="json", exclude_defaults=True))
        # {'key': 'innkeeper.rumour', 'expression': '1d3'}
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["roll_flag"] = "roll_flag"
    key: str = Field(min_length=1)
    """The name of the flag to store the total in. The total is an `int`, and it replaces whatever the flag held."""
    expression: str
    """The roll, in the notation [`parse`][osrlib.core.dice.parse] accepts, like `"1d3"` or `"2d6+1"`. The flag gets
    the total as rolled, which can be 0 or less for an expression such as `"1d4-4"`. An expression that doesn't parse,
    or that can roll more than 1,000,000, the largest count a `FlagAtLeastCondition` can test, fails validation when
    the command is constructed."""

    @field_validator("expression")
    @classmethod
    def _expression_stays_a_count(cls, value: str) -> str:
        return _bounded_dice(value, _ROLL_FLAG_LIMIT, "a flag's roll is", minimum=None)


class SpawnMonsters(Command):
    """Referee: create monsters at a distance from the party, in a new encounter or the open one.

    Use this command for a scripted ambush or for reinforcements, such as the animals a lycanthrope
    summons. The party must be in a dungeon or on the road. Set exactly one of `count_dice` and
    `count_fixed`, or constructing the command fails validation.

    On a wilderness hex, give the actual distance in feet. When the party wins, play
    resumes in `traveling` on the same hex. Slain monsters leave their treasure in the pile there.

    The monsters roll their hit points. For a creature the adventure states hit points for, such as
    a named villain who comes to a noise, set `hit_points` as well as `count_fixed`.

    When no encounter is open, the command opens one with the monsters. When an encounter
    or a battle is open, the monsters join it as one new group at `distance_feet`, or nearer
    when the encounter's space is smaller:

    - The group rolls no surprise and no reaction. It shares the encounter's surprise and its
      stance, which is the monsters' reaction to the party. So when the party surprised the
      monsters already there, and they can't act for a round, the new group can't act either.
    - The command takes no time and runs no round. The new group can act no sooner than the next round.
    - In `tactical`, a monster can act only once it enters the field. The session tries to place monsters in
      [`TacticalBattle.waiting`][osrlib.crawl.tactical.TacticalBattle.waiting] before initiative each round.
      On a hex, a group more than 120 feet away joins
      [`TacticalBattle.approaching`][osrlib.crawl.tactical.TacticalBattle.approaching] first. It has to reach
      120 feet and wait at least one round for entry.
    - In `battle` on a hex, when [`Ruleset.combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] is `"tactical"`, a
      group that will fight and is within 120 feet of a living member moves the battle to the grid, and the session
      enters `tactical`.
    - No group can join a dungeon or wilderness chase. On a hex, the referee can add a group again
      once the party stops or the pursuers catch up.

    Modes:
        `exploring`, `traveling`, `encounter`, `battle`, `tactical`

    Rejections:
        - `session.command.wrong_mode` - the party is in town, or the session has ended.
        - `session.command.unknown_monster` - `template_id` matches no monster.
        - `encounter.spawn.mid_pursuit` - the monsters are pursuing the party, and no
          new group can join during a pursuit.

    Events:
        [`MonstersSpawnedEvent`][osrlib.crawl.events.MonstersSpawnedEvent] comes first.

        When the command opens an encounter, the encounter's opening follows: an
        [`EffectAttachedEvent`][osrlib.core.events.EffectAttachedEvent] for each monster that
        regenerates, like a troll,
        [`SurpriseRolledEvent`][osrlib.crawl.events.SurpriseRolledEvent]s,
        [`EncounterStartedEvent`][osrlib.crawl.events.EncounterStartedEvent], the
        reaction roll, and a
        [`StanceChangedEvent`][osrlib.crawl.events.StanceChangedEvent]. On a hex, the party can try to evade attackers
        before battle unless only the party is surprised outside forest or jungle, or you set `stance="attacks"`.
        A group with morale 2 flees as battle opens, with a
        [`MonsterFledEvent`][osrlib.crawl.events.MonsterFledEvent] followed right away by a
        [`MonsterEscapedEvent`][osrlib.crawl.events.MonsterEscapedEvent].

        When the monsters join an open encounter, an `EffectAttachedEvent` for each monster
        that regenerates follows instead, then an
        [`EncounterGroupJoinedEvent`][osrlib.crawl.events.EncounterGroupJoinedEvent], which
        the players see. When the group joins a battle and its morale score is 2, it gets away
        at once, because a monster with that score won't fight. A `MonsterFledEvent` and then
        a `MonsterEscapedEvent` follow. When the group brings a battle on a hex to the grid, the session emits a
        [`BattlefieldSetEvent`][osrlib.crawl.events.BattlefieldSetEvent], a
        [`CombatantPlacedEvent`][osrlib.crawl.events.CombatantPlacedEvent] for each living combatant it places,
        then a [`GroupApproachedEvent`][osrlib.crawl.events.GroupApproachedEvent] for each approaching group
        with a living monster.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.EXPLORING, SessionMode.TRAVELING, SessionMode.ENCOUNTER, SessionMode.BATTLE, SessionMode.TACTICAL}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["spawn_monsters"] = "spawn_monsters"
    template_id: str
    """Which monster to spawn, from the session's
    [`effective_monsters`][osrlib.crawl.session.GameSession.effective_monsters] catalog: either
    a built-in id from [`load_monsters`][osrlib.data.load_monsters] (see the
    [monster id index](https://mmacy.github.io/osrlib-python/reference/content-ids/monsters/))
    or one the adventure bundles."""
    count_dice: str | None = None
    """How many to spawn, as a dice expression like `"2d6"`, rolled on the session's
    [`ENCOUNTER_STREAM`][osrlib.crawl.session.ENCOUNTER_STREAM]. Use it when the number should
    depend on the seed, and use `count_fixed` when it shouldn't. Set exactly one of the two. A
    malformed expression fails validation when the command is constructed, so the session never
    sees it, and so does an expression that can roll more than 100, like `"1d100+1"` or
    `"11d10"`. A roll below 1 counts as 1. For more than 100 monsters, send the command again
    while the encounter is open, and the new group joins it. The session refuses that second
    command during a pursuit."""
    count_fixed: int | None = Field(default=None, ge=1, le=100)
    """How many to spawn, as an exact number from 1 to 100. Use it when the author chose the
    number. Set exactly one of this and `count_dice`. For more than 100 monsters, send the
    command again while the encounter is open, and the new group joins it. The session refuses
    that second command during a pursuit."""
    distance_feet: int = Field(ge=0)
    """How far away the monsters appear, in feet. On a hex, 450 puts them 150 yards away.

    On an existing grid, this distance doesn't determine the entry square. On a hex, a group more than 120 feet
    away joins [`TacticalBattle.approaching`][osrlib.crawl.tactical.TacticalBattle.approaching] first.
    Other reinforcements queue for the next round. See
    [`TacticalBattle.waiting`][osrlib.crawl.tactical.TacticalBattle.waiting] for where they enter.

    In a dungeon, a new encounter opens at this distance, and
    a group that joins an open encounter starts at it, unless the space around the party is
    smaller. The session caps the distance at that space, as it caps a rolled one: a keyed
    area's extent from the party's cell when the encounter is the area's, and otherwise the
    party's longest straight line of sight. So 60 feet in a room 20 feet across puts the
    monsters 20 feet away, and the encounter reports 20. The cap draws nothing. The distance
    determines whether missiles reach, how long closing in takes, and whether the party can
    outrun the monsters. B/X uses 2d6 times 10 feet for a wandering dungeon encounter, so a number in
    that range is typical. `0` puts them right next to the party, unless they join a battle on a grid."""
    stance: ReactionResult | None = None
    """The monsters' reaction, used instead of a reaction roll, as
    [`KeyedEncounter.stance`][osrlib.crawl.dungeon.KeyedEncounter.stance] sets it for a keyed room. Set
    it to `"attacks"` to start a battle immediately, even on a hex. `None`, the default,
    rolls the reaction. It applies when the command opens an encounter. A group that joins an open
    encounter shares that encounter's stance, so the session doesn't read it then. The players see the
    stance as they see any stance, once the encounter opens."""
    aware: bool = False
    """Whether the monsters expect the party, so they can't be surprised, as
    [`KeyedEncounter.aware`][osrlib.crawl.dungeon.KeyedEncounter.aware] sets it. It applies when the
    command opens an encounter. The players see only the surprise rolls the session makes."""
    party_aware: bool = False
    """Whether the party already knows the monsters are there, so the party can't be surprised, as
    [`KeyedEncounter.party_aware`][osrlib.crawl.dungeon.KeyedEncounter.party_aware] sets it. It applies
    when the command opens an encounter, and then the session rolls no surprise for the party."""
    stance_fixed: bool = False
    """Whether `stance` holds for the whole encounter, as
    [`KeyedEncounter.stance_fixed`][osrlib.crawl.dungeon.KeyedEncounter.stance_fixed] sets it. It
    requires `stance`, and it applies when the command opens an encounter."""
    hit_points: tuple[Annotated[int, Field(ge=1, le=_MAX_STATED_HIT_POINTS)], ...] | None = None
    """Each monster's hit points, in spawn order, as
    [`KeyedMonster.hit_points`][osrlib.crawl.dungeon.KeyedMonster.hit_points] gives a keyed line's. Each value is
    from 1 to 999 and can be more than the Hit Dice could roll. Nothing is rolled for them. It requires
    `count_fixed` and has one value for each monster, or constructing the command fails validation. It applies
    both when the command opens an encounter and when the group joins an open one. `None`, the default, rolls
    the hit points, or takes the template's fixed number. The serialized command has the key only when it's set."""

    @field_validator("count_dice")
    @classmethod
    def _dice_must_parse(cls, value: str | None) -> str | None:
        return value if value is None else _bounded_dice(value, _SPAWN_LIMIT, "a spawn creates", minimum=None)

    @model_validator(mode="after")
    def _dice_or_fixed(self) -> SpawnMonsters:
        if (self.count_dice is None) == (self.count_fixed is None):
            raise ValueError("exactly one of count_dice or count_fixed is required")
        if self.stance_fixed and self.stance is None:
            raise ValueError("stance_fixed needs a stance to keep")
        if self.hit_points is not None:
            if self.count_fixed is None:
                raise ValueError("hit_points needs count_fixed, because the number of monsters has to be known")
            if len(self.hit_points) != self.count_fixed:
                raise ValueError(
                    f"hit_points has {len(self.hit_points)} values for count_fixed={self.count_fixed} monsters"
                )
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_hit_points(self, handler: SerializerFunctionWrapHandler):
        # A spawn with no stated hit points serializes as it did before the field existed, so command logs, saves,
        # adventure documents, and golden files don't change. No return annotation, so pydantic keeps the schema
        # the fields give.
        dumped = handler(self)
        if self.hit_points is None:
            dumped.pop("hit_points", None)
        return dumped


class SpawnNpcParty(Command):
    """Referee: generate a party of NPC adventurers and open an encounter with them.

    Use this command in a dungeon or on the road when there's no open encounter. The game
    generates characters with classes, levels and gear. On a hex, give `distance_feet` in feet,
    just as you would in a dungeon. Only [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters]
    can add a group to an open encounter.

    Set `count_fixed` for a band of an exact size, `count_dice` to roll the size, or neither
    to roll the B/X number for `party_kind`. Setting both fails validation.

    Modes:
        `exploring`, `traveling`

    Rejections:
        - `session.command.wrong_mode` - the party is in town, an encounter or a battle is
          open, or the session has ended.

    Events:
        [`NpcPartySpawnedEvent`][osrlib.crawl.events.NpcPartySpawnedEvent], which lists the
        NPC party at referee visibility, then the encounter's opening, as for
        [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters].
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset({SessionMode.EXPLORING, SessionMode.TRAVELING})
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["spawn_npc_party"] = "spawn_npc_party"
    party_kind: Literal["basic", "expert"]
    """Which table to build the party from: `basic` for low-level adventurers, or `expert` for
    higher-level ones. Either kind of party's group in the encounter has the label `"adventurer"`
    and the plural `"adventurers"`."""
    count_dice: str | None = None
    """How many adventurers, as a dice expression rolled on the session's
    [`ENCOUNTER_STREAM`][osrlib.crawl.session.ENCOUNTER_STREAM]. A malformed expression fails
    validation when the command is constructed, and so does an expression that can roll more
    than 100, like `"1d100+1"`. A roll below 1 counts as 1. Don't set it together with
    `count_fixed`.

    When both this and `count_fixed` are `None`, the default, the engine rolls the B/X number
    for `party_kind`: 1d4+4 for `basic` and 1d6+3 for `expert`."""
    count_fixed: int | None = Field(default=None, ge=1, le=100)
    """How many adventurers, as an exact number from 1 to 100. Use it when the adventure's
    author chose the size of the band. The session rolls nothing for the size. Don't set it
    together with `count_dice`. A band has at most 100 adventurers, whether you set this or
    `count_dice`. The command can't add adventurers to an open encounter, so a larger band
    isn't possible."""
    distance_feet: int = Field(ge=0)
    """How far away the NPC party appears, in feet, on the same terms as
    [`SpawnMonsters.distance_feet`][osrlib.crawl.commands.SpawnMonsters.distance_feet]."""

    @field_validator("count_dice")
    @classmethod
    def _dice_must_parse(cls, value: str | None) -> str | None:
        return value if value is None else _bounded_dice(value, _SPAWN_LIMIT, "a spawn creates", minimum=None)

    @model_validator(mode="after")
    def _dice_or_fixed(self) -> SpawnNpcParty:
        if self.count_dice is not None and self.count_fixed is not None:
            raise ValueError("set at most one of count_dice or count_fixed")
        return self


class EndEncounter(Command):
    """Referee: close the open encounter when the party talks its way past or walks away.

    Use it when the party pays a toll, bluffs the guards, or walks away from monsters that let
    it go. The session closes the encounter the same way it does when the party wins or gets
    away. Play resumes in `traveling` on the same hex or `exploring` in a dungeon.

    - Monsters that were slain earlier in the encounter, or that fled, are still fleeing, or
      were turned, count as defeated and are worth experience. So does each afraid member of a
      group whose living members are all turned or afraid, because that group retreats as a whole.
      The session applies the same rule however the encounter ends.
    - Slain monsters leave their treasure in the pile where the party stands. Monsters that fled, were
      turned, or retreat with such a group take theirs with them.
    - Monsters still standing aren't defeated and are worth no experience.
    - Effects on the encounter's monsters end.
    - The clock advances, so the encounter costs at least one turn.

    In `battle` and `tactical`, the command closes the battle too, so `session.battle` is `None` afterward. It
    emits no [`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent], because the
    `EncounterEndedEvent` closes both. To know the fight is over, check the session's mode.

    The monsters keyed to an area of the adventure that are still standing stay in the area, and
    remember how the encounter ended. The outcome `"parley"` makes a truce that lasts: the group is
    left `indifferent`, or `friendly` when that was its stance, even after a fight. The party can then
    walk past it, and meet it again with [`Approach`][osrlib.crawl.commands.Approach]. The outcome
    `"departed"` leaves the group at its stance, or hostile when the party fought it, and a group
    that isn't `indifferent` or `friendly` meets the party again the next time it walks in. The party
    stays where it is. To clear the area, set `resolve_area` to
    `True`, which marks the area resolved and forgets its monsters. The command is legal only while
    an encounter is open. To resolve an area at any other time, send
    [`ResolveArea`][osrlib.crawl.commands.ResolveArea].

    Set `outcome` to `"parley"` when the two sides came to terms, or `"departed"` when one side
    left the other. It has no default.

    An adventure document can contain this command as an authored consequence, so a trigger
    can close the encounter. For example, a trigger can close the encounter and resolve the
    area when a flag records that the party paid the toll, or when a
    [`ParleyAnsweredPattern`][osrlib.crawl.triggers.ParleyAnsweredPattern] matches a friendly answer.
    The interpreter runs a trigger after the command that fired it is done, so when that command
    already closed the encounter, the session refuses this one and the interpreter drops it with a
    note.

    Modes:
        `encounter`, `battle`, `tactical`

    Rejections:
        - `session.command.wrong_mode` or `encounter.none_active` - no encounter is open.

    Events:
        A [`MonsterFledEvent`][osrlib.crawl.events.MonsterFledEvent] for each group of turned or
        afraid members that breaks away from a group that still has a member who is neither, such
        as one restored from an older save. Then a
        [`MonsterDefeatedEvent`][osrlib.crawl.events.MonsterDefeatedEvent] for each monster
        that counts as defeated, a [`LootDroppedEvent`][osrlib.crawl.events.LootDroppedEvent]
        when the slain leave anything on the floor, the events of effects ending on the
        encounter's monsters, and the experience award when the ruleset awards it immediately.
        Then the [`EncounterEndedEvent`][osrlib.crawl.events.EncounterEndedEvent] with the
        command's `outcome`, and the events of the clock advance.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.ENCOUNTER, SessionMode.BATTLE, SessionMode.TACTICAL}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["end_encounter"] = "end_encounter"
    outcome: Literal["parley", "departed"]
    """How the encounter ended, as the `outcome` of the
    [`EncounterEndedEvent`][osrlib.crawl.events.EncounterEndedEvent]. Use `"parley"` when the
    party and the monsters came to terms, like a toll paid or a bluff believed. Use
    `"departed"` when one side left the other, like a party that walks away from monsters
    that let it go, or a pursuit that you call off."""
    resolve_area: bool = False
    """Whether to mark the area the encounter came from as resolved, so its keyed monsters don't
    appear when the party next walks in and no longer guard its treasure caches. With `False`, the
    default, the area stays unresolved, and the monsters still standing stay there and guard its
    caches. A wandering or spawned encounter didn't come from an area, so the flag does
    nothing for it."""


class SetDoorState(Command):
    """Referee: change the state of a door on any level of any dungeon.

    Use it when your game logic opens, closes, reveals, or unlocks a door, like a
    lever that opens a portcullis, or holds it or locks it by magic. The door in the adventure document never changes.
    What changes is its state in play: whether it stands open, is wedged, has been found, has
    been unlocked, has been freed from sticking, and is held or wizard-locked. A field you leave
    `None` leaves the current value unchanged. The door doesn't have to be next to the party. This
    command is legal in every mode except `returning`.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_location` - `dungeon_id` matches no dungeon, or
          `level_number` matches no level in it.
        - `session.command.no_door` - the edge on that side of that cell isn't a door,
          or the cell is off the level's grid.

    Events:
        A [`DoorEvent`][osrlib.crawl.events.DoorEvent] at referee visibility when the
        door opens or closes, and one for each hold or wizard lock it places or removes, and otherwise none.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["set_door_state"] = "set_door_state"
    dungeon_id: str
    """Which dungeon the door is in, by
    [`DungeonSpec.id`][osrlib.crawl.dungeon.DungeonSpec]. It doesn't have to be the dungeon the
    party is in."""
    level_number: int = Field(ge=1)
    """Which level of that dungeon, counting from 1."""
    x: int
    """The cell's x coordinate on that level's grid."""
    y: int
    """The cell's y coordinate on that level's grid."""
    direction: Direction
    """Which of the cell's four sides the door is on. Two cells share each edge, so naming a
    cell's north side and naming its northern neighbour's south side set the same door. The
    session refuses an edge with no door with `session.command.no_door`."""
    open: bool | None = None
    """Whether the door stands open. `None`, the default, leaves it as it is. A change emits a
    [`DoorEvent`][osrlib.crawl.events.DoorEvent] at referee visibility, and setting the value
    the door already has emits nothing."""
    wedged: bool | None = None
    """Whether a spike holds the door. `None` leaves it as it is. A wedged door doesn't swing
    shut behind the party, and [`CloseDoor`][osrlib.crawl.commands.CloseDoor] can't close it."""
    discovered: bool | None = None
    """Whether the party has found the door. `None` leaves it as it is. Setting it to `True`
    makes a secret door visible without a search, and `False` hides it again. Revealing a
    secret door gives every member their `room_traps` search back on both cells the door
    joins, as finding it with [`Search`][osrlib.crawl.commands.Search] does. Hiding a discovered
    secret door again gives every member their `secret_doors` search back on both cells, so the
    party can look for it again."""
    unlocked: bool | None = None
    """Whether the lock has been undone. `None` leaves it as it is. Setting it to `True` lets
    [`OpenDoor`][osrlib.crawl.commands.OpenDoor] open a locked door without a thief picking the
    lock."""
    unstuck: bool | None = None
    """Whether a stuck door has been freed for good. `None` leaves it as it is. Setting it to `True` lets
    [`OpenDoor`][osrlib.crawl.commands.OpenDoor] open a door whose
    [`DoorSpec.stuck`][osrlib.crawl.dungeon.DoorSpec.stuck] is true, and `False` makes a freed door stick again once
    it's shut. It works whether or not
    [`Ruleset.forced_doors_stay_unstuck`][osrlib.core.ruleset.Ruleset.forced_doors_stay_unstuck] is on, and it can't
    make a door stick that the adventure didn't write as stuck. Opening the door with `open` doesn't free it, so set
    both for a door that stays free. Setting it emits no event."""
    held_turns: int | None = Field(default=None, ge=0, le=100_000)
    """Hold the door shut for this many turns from now, as *hold portal* does, or `0` to end a hold. `None` leaves it
    as it is. The party doesn't know of a hold you set on a door that isn't held already, so the door plays as a
    stuck door, as [`DoorState.held_until_round`][osrlib.crawl.dungeon.DoorState.held_until_round] describes, and the
    player view doesn't show the hold. A hold you set over one the party knows of stays known. A member at least 3
    levels above `hold_caster_level` breaks the hold with [`ForceDoor`][osrlib.crawl.commands.ForceDoor]. A new hold
    emits a [`DoorEvent`][osrlib.crawl.events.DoorEvent] at `exploration.door.held`, and ending
    one emits `exploration.door.hold_ended`, both at referee visibility."""
    hold_caster_level: int | None = Field(default=None, ge=1, le=36)
    """The caster level of the hold that `held_turns` sets, from 1 to 36. `None` with a positive `held_turns` reads as
    level 1. The session refuses it without a positive `held_turns`."""
    wizard_lock_level: int | None = Field(default=None, ge=0, le=36)
    """Lock the door by magic, as *wizard lock* does, with a caster of this level, or `0` to lift a wizard lock. `None`
    leaves it as it is. A lock you set has no caster in the party, so only a magic-using member at least 3 levels
    above this level passes it, and the party doesn't know of it until a member passes it. Setting a lock emits a
    [`DoorEvent`][osrlib.crawl.events.DoorEvent] at `exploration.door.wizard_locked`, and lifting one emits
    `exploration.door.wizard_lock_lifted`, both at referee visibility. You can lift the lock an adventure wrote in
    [`DoorSpec.wizard_lock_level`][osrlib.crawl.dungeon.DoorSpec.wizard_lock_level]."""

    @model_validator(mode="after")
    def _hold_level_needs_a_hold(self) -> Self:
        if self.hold_caster_level is not None and not self.held_turns:
            raise ValueError("hold_caster_level needs a positive held_turns")
        return self


class SetTrapState(Command):
    """Referee: arm, disarm, or spring a room trap or a treasure trap on any level of any dungeon.

    Use it to record a ruling the rules can't model: a pressure plate wedged with a spike, a
    tripwire cut from a distance, a trap reset by the dungeon's keepers, or a trap a monster sprang
    before the party arrived. Name the trap by the level it's on and by its area, for a room trap,
    or by its cache, for a treasure trap. The trap doesn't have to be near the party. The command
    rolls nothing, spends no time, and resolves no trap effect. This command is legal in every mode except `returning`.

    Set `state` to one of these:

    - `"disarmed"`: the trap never springs. A room trap no longer rolls when the party enters its
      area or opens one of its doors, and a treasure trap no longer rolls when the party opens its
      cache. A disarmed treasure trap is in the state a thief's
      [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap] leaves it in.
    - `"sprung"`: the trap has gone off and never springs again. It's in the state a trap that doesn't
      reset is in after its spring roll succeeds, but no effect resolves and no one is hit. A room trap
      with [`TrapSpec.resets`][osrlib.crawl.dungeon.TrapSpec.resets] set stays sprung too, until this
      command arms it, so a referee can rule that a resetting trap has jammed.
    - `"armed"`: the trap is ready to spring again, and it rolls on the next entry, door opening, or
      [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure].

    The player view shows, for each trap the party knows of, the state the party last learned, from a
    spring, a find, a removal, or a referee ruling it witnessed, and it shows nothing about a trap the
    party doesn't know of. The party knows of a trap once it has found the trap, seen it spring, or
    removed it. So a ruling that the party witnesses, the default, on a trap it knows of changes
    what the players see at once:

    - Disarming or springing it shows `"removed"` or `"sprung"` in its `trap_state`.
    - Arming it makes the party forget it, so its `trap_state` shows nothing and a found room trap
      rolls again. The attempts the members spent on it come back: each member's `room_traps`
      [`Search`][osrlib.crawl.commands.Search] on the cells the party knows lie at the room trap,
      which are the area's walked cells, the cells of each edge where the party found the trap from
      outside or a door sprang it, and their neighbours across an open side or a known door,
      and each thief's [`InspectTreasure`][osrlib.crawl.commands.InspectTreasure] and
      `RemoveTreasureTrap` on the treasure trap. A thief whose removal failed gets another roll.

    A ruling on a trap the party doesn't know of changes nothing the players can see, and no
    attempt comes back, whether or not the party witnesses it. A search or an inspection can't find a
    trap this command disarmed or sprang, as neither can find a trap that has sprung.

    To change a known trap in secret, such as keepers who reset a pit the party sprang, set `witnessed`
    to `False`. The trap's true state changes, and play resolves from it: a re-armed pit rolls when the
    party next walks in. Nothing the players see changes. The player view and the refusals of
    `RemoveTreasureTrap` go on answering from what the party last learned, which
    [`DungeonState.trap_beliefs`][osrlib.crawl.dungeon.DungeonState.trap_beliefs] records, no attempt comes
    back, and the party keeps where it found the trap. The party learns the true state when it meets
    the trap: the trap springs, a member who hasn't tried finds it with a `Search` or an
    `InspectTreasure`, a thief's `RemoveTreasureTrap` reaches it, or a witnessed `SetTrapState` rules on
    it. A pass over the trap that doesn't spring shows the party nothing new, because the spring roll
    is the referee's. Arming a trap the party has found, without the party seeing it, changes nothing, because
    the trap is armed already and the party still knows where it is. Arming a trap that the party found and then saw
    removed or sprung, without the party seeing it, makes it a trap the party hasn't found: it springs when the party
    triggers it, and a member who hasn't tried can find it, as for a trap the party never knew of. When a thief's
    `InspectTreasure` finds it again, the party learns that it was armed again, so the thieves'
    `RemoveTreasureTrap` attempts on it come back.

    Setting the state the trap already has changes nothing and emits no event. There are two
    exceptions. `"armed"` on an armed trap that the party knows of, one it has found or one that resets
    and has sprung in play, which armed itself again: the party forgets it, the attempts come back,
    and the command emits its event. And a witnessed ruling on a trap whose state changed without the
    party seeing it: the party learns the trap's true state, an arming gives back the attempts as
    above, and the command emits its event.

    An adventure document can contain this command as an authored consequence, so a trigger can
    set a trap's state when a flag is set.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_location` - `dungeon_id` matches no dungeon, or
          `level_number` matches no level in it.
        - `session.command.unknown_area` - `area_id` matches no area on that level.
        - `session.command.unknown_feature` - `feature_id` matches no feature on that level.
        - `session.command.no_trap` - the area or the feature has no trap.

    Events:
        A [`TrapStateSetEvent`][osrlib.crawl.events.TrapStateSetEvent] at referee visibility when
        the state changes, and otherwise none.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["set_trap_state"] = "set_trap_state"
    dungeon_id: str
    """Which dungeon the trap is in, by [`DungeonSpec.id`][osrlib.crawl.dungeon.DungeonSpec]. It
    doesn't have to be the dungeon the party is in."""
    level_number: int = Field(ge=1)
    """Which level of that dungeon, counting from 1."""
    area_id: str | None = None
    """The [`AreaSpec.id`][osrlib.crawl.dungeon.AreaSpec] of the area whose room trap to set, or
    `None` to name a treasure trap with `feature_id` instead. Set exactly one of the two."""
    feature_id: str | None = None
    """The [`FeatureSpec.id`][osrlib.crawl.dungeon.FeatureSpec] of the cache whose treasure trap to
    set, as the adventure document writes it, or `None` to name a room trap with `area_id`
    instead. It's the authored id, not the `feature:` handle that the player view shows."""
    state: Literal["armed", "disarmed", "sprung"]
    """The state to put the trap in: `"armed"`, `"disarmed"`, or `"sprung"`. It has no default."""
    witnessed: bool = True
    """Whether the party sees the change. Leave it `True` for a ruling the table watches, such as a party wedging a
    pressure plate: the player view shows the trap's new state at once. Set it `False` for a change made out of the
    party's sight, such as keepers who reset a pit the party sprang: the player view and the refusals go on showing
    what the party last learned until the party meets the trap again. It matters only for a trap the party knows of,
    because a ruling on a trap the party doesn't know of shows the players nothing either way."""

    @model_validator(mode="after")
    def _area_or_feature(self) -> SetTrapState:
        if (self.area_id is None) == (self.feature_id is None):
            raise ValueError("set exactly one of area_id or feature_id")
        return self


class SetHiddenState(Command):
    """Referee: set a hidden cache or a hidden transition found, or hidden again, on any level of any dungeon.

    Use it when the party learns of a hidden thing without searching for it, such as from a gnome who shows the party
    the loose flagstone, or stairs that appear when the party turns a statue. Name a cache whose
    [`FeatureSpec.hidden`][osrlib.crawl.dungeon.FeatureSpec.hidden] is set by its `feature_id`, or a transition whose
    [`TransitionSpec.hidden`][osrlib.crawl.dungeon.TransitionSpec.hidden] is set by its cell, with `side` for a
    passage. The thing doesn't have to be near the party. The command rolls nothing and spends no time. This command
    is legal in every mode except `returning`.

    With `found=True`, the thing is found, as a [`Search`][osrlib.crawl.commands.Search] for `secret_doors` that finds
    it leaves it: the player view shows it from then on, and the commands that use it accept it. With `found=False`, a
    thing the party has found is hidden again, and the player view stops showing it. Each member then gets back their
    `secret_doors` search on every cell where a search finds it, so the party can look for it again. Setting the state
    the thing already has changes nothing and emits no event, so hiding a thing the party never found changes nothing
    the players can see, and no search comes back.

    An adventure document can contain this command as an authored consequence, so a trigger can reveal a hidden thing
    when a flag is set.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_location` - `dungeon_id` matches no dungeon, or
          `level_number` matches no level in it.
        - `session.command.unknown_feature` - `feature_id` matches no feature on that level.
        - `session.command.no_transition` - no transition stands on the cell, or no passage on its `side`.
        - `session.command.not_hidden` - the feature or the transition isn't hidden.

    Events:
        A [`HiddenStateSetEvent`][osrlib.crawl.events.HiddenStateSetEvent] at referee visibility when the state
        changes, and otherwise none.

    Examples:
        ```python
        from osrlib.crawl.commands import SetHiddenState

        flagstone = SetHiddenState(dungeon_id="crypt", level_number=1, feature_id="flagstone", found=True)
        shaft = SetHiddenState(dungeon_id="crypt", level_number=1, x=2, y=3, found=True)
        print(flagstone.command_type, shaft.feature_id)
        # set_hidden_state None
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["set_hidden_state"] = "set_hidden_state"
    dungeon_id: str
    """Which dungeon the hidden thing is in, by [`DungeonSpec.id`][osrlib.crawl.dungeon.DungeonSpec]. It doesn't have
    to be the dungeon the party is in."""
    level_number: int = Field(ge=1)
    """Which level of that dungeon, counting from 1."""
    feature_id: str | None = None
    """The [`FeatureSpec.id`][osrlib.crawl.dungeon.FeatureSpec] of the hidden cache, as the adventure document writes
    it, or `None` to name a transition with `x` and `y` instead. It's the authored id, not a `feature:` handle. Set
    either this or `x` and `y`."""
    x: int | None = None
    """The x coordinate of the cell a hidden transition stands on, or `None` when `feature_id` refers to a cache."""
    y: int | None = None
    """The y coordinate of the cell a hidden transition stands on, or `None` when `feature_id` refers to a cache."""
    side: Direction | None = None
    """The side of the cell a hidden passage stands on, or `None` for stairs, a trapdoor, or a chute on the cell, which
    the party takes with [`UseStairs`][osrlib.crawl.commands.UseStairs]."""
    found: bool
    """`True` to set the thing found, or `False` to hide it again. It has no default."""

    @model_validator(mode="after")
    def _feature_or_cell(self) -> SetHiddenState:
        if self.feature_id is not None:
            if self.x is not None or self.y is not None or self.side is not None:
                raise ValueError("name a cache with feature_id or a transition with x and y, not both")
        elif self.x is None or self.y is None:
            raise ValueError("name a cache with feature_id, or a transition with both x and y")
        return self


class PlaceParty(Command):
    """Referee: move the party straight to a dungeon cell, to a town, or to a hex of a setting's map.

    Use this for a teleport, a trapdoor you handle yourself, or a rescue. The move takes no game time.
    Close any encounter first with [`EndEncounter`][osrlib.crawl.commands.EndEncounter], or defer a return
    that ends the trip with [`HoldUntilEncounterEnds`][osrlib.crawl.commands.HoldUntilEncounterEnds].

    A dungeon placement switches to `exploring`, marks the cell explored, and opens a trip if needed.
    If the trip was already open, members who joined in town now take part. The party skips the usual
    entry checks for location effects, treasure, traps, and encounters. Place the party outside a keyed
    room if its monsters should guard the cache. A party placed inside can loot it before meeting them.
    Doors swing shut behind the party as on a step or a change of level. Entry triggers fire only when
    the placement crosses into the dungeon, level, area, or town they name.

    A town placement switches to `town` and leaves the trip open by default. Set
    [`ends_expedition`][osrlib.crawl.commands.PlaceParty.ends_expedition] to settle it on arrival.
    A completed concluding quest can then win the adventure.

    To place the party on a dry hex, pass `location=PartyLocation(kind="wilderness")` and `hex="0303"`.
    This switches to `traveling` and opens a trip if needed. To send the party to a specific town, pass
    `location=PartyLocation(kind="town", town_id="bell")`. Omit `town_id` for the home town.

    This is the only command that can resume play from `game_over`. Bring the party to town for
    *raise dead* with [`PurchaseHealing`][osrlib.crawl.commands.PurchaseHealing], or restore a member
    where the party fell before placing it in a dungeon.

    Modes:
        `town`, `traveling`, `exploring`, `game_over`

    Rejections:
        - `session.command.wrong_mode` - an encounter or a battle is open, or the session
          is in `victory` or `left`.
        - `party.fallen` - restore a fallen member before placing the party in a dungeon or on a hex.
        - `session.command.unknown_location` - the location matches no dungeon, or no
          level in it. On a map, the setting has no such town. Without one, the location names a town or a hex.
        - `session.command.out_of_bounds` - the position is off the level's grid, or `hex` is off the map or on water.

    Events:
        - [`DoorEvent`][osrlib.crawl.events.DoorEvent]s with code `exploration.door.swung_shut` for the doors
          that close behind the party.
        - [`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent] with `location_kind` `"dungeon"`
          when the party comes from town, the road, or another dungeon, or `"level"` when it comes from another level
          of the same dungeon. Either one has `via` set to `"placed"`, so the log shows that the referee moved the
          party rather than that it took the stairs.
        - [`PartyMovedEvent`][osrlib.crawl.events.PartyMovedEvent] with the code `exploration.party.placed`, the
          destination cell, and the facing, when the party stays on the level it was on.
        - [`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent] with `location_kind` `"area"` when
          the destination cell is in an area the party wasn't in.
        - [`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent] with `location_kind` `"town"` for a
          placement in a different town from the current location, or `"wilderness"` when leaving town or a dungeon
          for a hex. A [`HexReachedEvent`][osrlib.crawl.events.HexReachedEvent] and a
          [`HexEnteredEvent`][osrlib.crawl.events.HexEnteredEvent] follow a move to a different wilderness hex or a
          placement outdoors from a dungeon.
        - [`BearingsFoundEvent`][osrlib.crawl.events.BearingsFoundEvent] when the party was lost. The party knows
          where a referee puts it.
        - The events of [`EndExpedition`][osrlib.crawl.commands.EndExpedition] if the placement settles a trip,
          including [`AdventureCompletedEvent`][osrlib.crawl.events.AdventureCompletedEvent] if the party wins.
          A town placement can also win the adventure after a rescue with no trip open.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING, SessionMode.GAME_OVER}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["place_party"] = "place_party"
    location: PartyLocation
    """Where the party ends up. A [`PartyLocation`][osrlib.crawl.dungeon.PartyLocation] with
    `kind="town"` has no other fields, except that on a setting's map its `town_id` names the town. Without one the
    party goes to the adventure's home town. One with `kind="wilderness"` puts the party on the road, on `hex`. One with
    `kind="dungeon"` needs the dungeon id, the level number, the cell, and the facing, all four together, or
    constructing it fails validation. The session refuses a position off the level's grid with
    `session.command.out_of_bounds`."""
    ends_expedition: bool = False
    """Set to `True` for a return that settles the trip, such as a teleport out of a collapsing tomb.
    Only a town destination accepts `True`. The default, `False`, allows a temporary stay. A fallen party
    arrives with the trip still open in either case. If a trigger or reward sends this command during
    combat, the engine defers it only when this field is true."""
    hex: HexAddress | None = Field(default=None, exclude_if=not_)
    """Four-digit address of a dry hex, such as `"0204"`. Construction raises `ValueError` if you omit it for a
    `"wilderness"` location or supply it for another kind. Serialized commands omit it when unset."""

    @model_validator(mode="after")
    def _ends_only_at_home(self) -> PlaceParty:
        if self.ends_expedition and self.location.kind != "town":
            raise ValueError("only a placement in town can set ends_expedition")
        if (self.hex is not None) != (self.location.kind == "wilderness"):
            raise ValueError("a placement in the wilderness needs a hex, and no other placement takes one")
        return self


class HoldUntilEncounterEnds(Command):
    """Referee: defer a change of companions or a return to town until no encounter is open.

    During an encounter or battle, wrap [`JoinParty`][osrlib.crawl.commands.JoinParty],
    [`LeaveParty`][osrlib.crawl.commands.LeaveParty], or a [`PlaceParty`][osrlib.crawl.commands.PlaceParty]
    with [`ends_expedition`][osrlib.crawl.commands.PlaceParty.ends_expedition] set. Sending one directly
    gets `session.command.wrong_mode`. Write the command itself in a trigger or reward. The engine wraps
    it for you. Holding a command takes no time and draws no dice.

    [`GameSession.held_commands`][osrlib.crawl.session.GameSession.held_commands] preserves the order across
    saves. If the party escapes straight into another encounter, the commands wait through that one too.
    The command that closes the last encounter runs them in order before listeners see its events.
    Each must pass its usual checks then. A refusal produces a referee-only
    [`NoteRecordedEvent`][osrlib.crawl.events.NoteRecordedEvent]. If the party falls first, the engine
    drops the whole list and records one note per command.

    Modes:
        `encounter`, `battle`, `tactical`

    Rejections:
        - `session.command.wrong_mode` - no encounter is open. Send the command itself.

    Events:
        A [`CommandHeldEvent`][osrlib.crawl.events.CommandHeldEvent], for the referee, with the held command's
        type and the character reference, or `None` for a return to town.

    Examples:
        ```python
        from osrlib.crawl.commands import HoldUntilEncounterEnds, LeaveParty

        held = HoldUntilEncounterEnds(command=LeaveParty(character_ref="marsh-guide"), source="trigger:the-bridge")
        print(held.command_type, held.command.command_type)
        # hold_until_encounter_ends leave_party
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.ENCOUNTER, SessionMode.BATTLE, SessionMode.TACTICAL}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["hold_until_encounter_ends"] = "hold_until_encounter_ends"
    command: Annotated[JoinParty | LeaveParty | PlaceParty, Field(discriminator="command_type")]
    """The command to run, including its original `source`. A
    [`PlaceParty`][osrlib.crawl.commands.PlaceParty] without `ends_expedition=True` fails validation."""

    @field_validator("command")
    @classmethod
    def _placement_ends_expedition(cls, command: JoinParty | LeaveParty | PlaceParty) -> Command:
        if isinstance(command, PlaceParty) and not command.ends_expedition:
            raise ValueError("a held placement has to set ends_expedition")
        return command


class AdvanceTime(Command):
    """Referee: move the game clock forward.

    Use it for a week of travel or a referee's "an hour later". This command is legal in every mode except
    `returning`. You can advance the clock even after the party dies.
    The clock sets the deadline for raising the dead. Effects expire and the party eats provisions as usual.
    The referee decides on encounters, so the advance never brings one. A wilderness check that comes due
    [waits][osrlib.crawl.states.DayCheck] for the party's next march or rest.
    The time doesn't count toward the party's rest.

    The clock moves by exactly `n` of `unit` from wherever it stands. A turn is 60 rounds and a day 8,640, so one turn
    sent at round 61 ends at round 121, partway through a turn, as it started. This differs from the commands that
    cost a turn, such as [`Search`][osrlib.crawl.commands.Search], which first finish the turn in progress.

    Set exactly one of `n`, for a fixed span, and `n_dice`, for a rolled one such as a module's "1d4 turns pass", or
    constructing the command fails validation. A rolled span draws its dice from
    [`ADJUDICATION_STREAM`][osrlib.crawl.session.ADJUDICATION_STREAM], the stream
    [`RollDice`][osrlib.crawl.commands.RollDice] uses, so the rules' streams draw as they would without the roll. The
    command log records the command with its expression, and a replay rolls the same span. A span with `n` draws
    nothing for its length.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        None.

    Events:
        For a rolled span, a referee-visible [`DiceRolledEvent`][osrlib.crawl.events.DiceRolledEvent] with the
        expression and the dice comes first. Then the events of the time passing: effects that expire, a
        [`LightEvent`][osrlib.crawl.events.LightEvent] for each light that burns out, a
        [`DawnDuskEvent`][osrlib.crawl.events.DawnDuskEvent] for each dawn and dusk, a
        [`TimeElapsedEvent`][osrlib.crawl.events.TimeElapsedEvent] for each mark of the adventure's
        [`TimeElapsedPattern`][osrlib.crawl.triggers.TimeElapsedPattern]s, and
        [`ProvisionsEvent`][osrlib.crawl.events.ProvisionsEvent]s, each day's followed by a
        [`WagePaidEvent`][osrlib.crawl.events.WagePaidEvent] for each retainer's wage. Then a
        [`TimeAdvancedEvent`][osrlib.crawl.events.TimeAdvancedEvent] with the span and the clock's new
        total.

    Examples:
        ```python
        from osrlib.core.clock import TimeUnit
        from osrlib.crawl.commands import AdvanceTime

        delay = AdvanceTime(n_dice="1d4", unit=TimeUnit.TURN)
        print(delay.n, delay.n_dice, delay.unit.value)
        # None 1d4 turn
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["advance_time"] = "advance_time"
    n: int | None = Field(default=None, ge=0)
    """How many of `unit` to advance, up to 28 days of game time: 28 days, 4,032 turns, or
    241,920 rounds, or `None` when `n_dice` rolls the span. A larger `n` for its `unit` fails validation when the
    command is constructed, so the session never sees it. For more time, send the command again. `0` is
    legal, advances nothing, and still emits the `TimeAdvancedEvent`. Set exactly one of `n` and `n_dice`."""
    n_dice: str | None = None
    """How many of `unit` to advance as a dice expression, such as `"1d4"` for "1d4 turns pass", or `None` when `n`
    states the span. The session rolls it when the command runs, and a roll below 1 counts as 1. A malformed
    expression, one that can roll more than 28 days of game time in `unit`, and one that can't roll above 0, such as
    `"1d4-10"`, fail validation when the command is constructed, with an error whose `loc` ends in `n_dice`. The
    [module page][osrlib.crawl.commands] describes the errors every dice field shares. The players see what the time
    passing does, and never the expression or the roll."""
    unit: TimeUnit
    """Which unit `n` or `n_dice` counts: rounds, turns, or days. A B/X turn is 10 minutes, or 60 rounds,
    and a day is 144 turns. Effects expire across the whole time whichever unit you pick, and
    the party eats provisions at each day boundary the time crosses."""

    @field_validator("n_dice")
    @classmethod
    def _n_dice_must_parse(cls, value: str | None) -> str | None:
        if value is not None:
            _command_dice(value)
        return value

    @model_validator(mode="after")
    def _within_limit(self) -> AdvanceTime:
        if (self.n is None) == (self.n_dice is None):
            raise ValueError("exactly one of n or n_dice is required")
        limit = _ADVANCE_DAYS_LIMIT * ROUNDS_PER_DAY // _ROUNDS_PER_UNIT[self.unit]
        if self.n_dice is not None:
            # The limit depends on `unit`, so the check waits for both fields. An error raised here has the command's
            # location, so it goes in a ValidationError of its own, whose location pydantic adds to the command's.
            try:
                _bounded_dice(self.n_dice, limit, f"a span of {self.unit.value}s is")
            except PydanticCustomError as error:
                line = InitErrorDetails(type=error, loc=("n_dice",), input=self.n_dice)
                raise ValidationError.from_exception_data(type(self).__name__, [line]) from error
        elif self.n is not None and self.n > limit:
            raise ValueError(f"advance at most {_ADVANCE_DAYS_LIMIT} days of game time in one command")
        return self


class RollDice(Command):
    """Referee: roll dice through the session, so the roll is seeded, logged, and replayed.

    Use it when the referee decides a chance outcome that osrlib doesn't model, like a
    puzzle, a bluff, or whether a frayed rope holds. A roll made through the session is
    logged, replayed, and reported as an event, unlike a roll you make yourself.
    This command is legal in every mode except `returning`. The session draws the roll
    from the separate
    [`ADJUDICATION_STREAM`][osrlib.crawl.session.ADJUDICATION_STREAM], so a referee's roll
    never changes what any other stream draws. A malformed `expression` fails validation with
    pydantic's `ValidationError` when the command is constructed, as a malformed `count_dice` on
    [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] does, so it never reaches the
    session and makes no random roll.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        None.

    Events:
        [`DiceRolledEvent`][osrlib.crawl.events.DiceRolledEvent] with the
        expression, the total, and each die's result. The event has referee visibility.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["roll_dice"] = "roll_dice"
    expression: str
    """The roll, in the notation [`parse`][osrlib.core.dice.parse] accepts, like `"1d20"`,
    `"3d6+2"`, or `"2d6+1x10"`. A malformed expression fails validation when the command is
    constructed rather than coming back as a rejection, so it never reaches the session and
    draws nothing."""

    @field_validator("expression")
    @classmethod
    def _expression_must_parse(cls, value: str) -> str:
        _command_dice(value)
        return value


class MarkTriggerFired(Command):
    """Referee: record that a trigger has fired.

    A trigger is an authored rule for commands to issue when something happens in play.
    The trigger and quest interpreter
    ([`Interpreter`][osrlib.crawl.interpreter.Interpreter]) issues this command for each
    trigger it fires, and a listener you write or an LLM referee can issue it too. The
    interpreter marks a trigger before it issues the trigger's consequences, so it reads the
    mark and doesn't fire a once-only trigger again. The mark survives save,
    load, and replay like the rest of the session's state. This command is legal in
    every mode except `returning`.

    Marking a trigger that's already marked is accepted and changes no state, but it's
    still logged. The session's state records whether a trigger has fired, and the command
    log records each firing.

    Any `trigger_id` is accepted, because a mark needs no authored trigger behind it, so you
    can mark ids from any of your game's systems. The quest commands are different:
    [`ActivateQuest`][osrlib.crawl.commands.ActivateQuest] and the other quest commands
    accept only the ids of quests the adventure defines.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        None.

    Events:
        A [`TriggerFiredEvent`][osrlib.crawl.events.TriggerFiredEvent] with the
        trigger id and the `narrative` text, for every mark. The event has referee
        visibility.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["mark_trigger_fired"] = "mark_trigger_fired"
    trigger_id: str = Field(min_length=1)
    """Which trigger fired. Any non-empty id is accepted, so you can mark firings from your
    systems with ids you choose. The session's state records each id once, which is what
    the interpreter checks for a trigger that fires once, and the command log records every mark."""
    narrative: str | None = Field(default=None, min_length=1)
    """The referee's text about this firing, included on the
    [`TriggerFiredEvent`][osrlib.crawl.events.TriggerFiredEvent], which has referee
    visibility. Players don't see it. To give the players a line about what happened, issue
    an [`AddJournalEntry`][osrlib.crawl.commands.AddJournalEntry]. Leave it `None` when there's
    nothing to say. An empty string fails validation."""
    speaker: str | None = Field(default=None, min_length=1)
    """Who the firing's text is attributed to, such as `"the bronze sentinel"`, or `None` for no
    one. The [`Interpreter`][osrlib.crawl.interpreter.Interpreter] copies the trigger's
    [`NarrativeBlock.speaker`][osrlib.crawl.narrative.NarrativeBlock.speaker] here, and the
    [`TriggerFiredEvent`][osrlib.crawl.events.TriggerFiredEvent] includes it. An empty string fails
    validation."""
    name: str | None = Field(default=None, min_length=1, max_length=200)
    """The referee's label for the trigger, or `None`. The
    [`Interpreter`][osrlib.crawl.interpreter.Interpreter] copies the trigger's
    [`TriggerSpec.name`][osrlib.crawl.triggers.TriggerSpec.name] here, and the referee-only
    [`TriggerFiredEvent`][osrlib.crawl.events.TriggerFiredEvent] includes it. An empty string fails
    validation."""


class AddJournalEntry(Command):
    """Referee: add a line of story text to the session's journal.

    The journal is the party's record of the adventure, in the order the party discovered
    things. Entries are only ever added: none is rewritten, and none is rebuilt from other
    state, so an entry stays after whatever caused it is gone. Each entry is stamped with
    the game clock's time when it's added, and
    [`PlayerView.journal`][osrlib.crawl.views.PlayerView.journal] returns the entries as they
    were written. This command is legal in every mode except `returning`, so you
    can add a closing line after the adventure has ended.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        None.

    Events:
        [`JournalEntryAddedEvent`][osrlib.crawl.events.JournalEntryAddedEvent] with
        the text and the clock time.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["add_journal_entry"] = "add_journal_entry"
    text: str = Field(min_length=1)
    """The line to add, as the players will read it. The session stamps it with the clock time,
    adds it to the end of the journal, and returns it unchanged in
    [`PlayerView.journal`][osrlib.crawl.views.PlayerView.journal]. Entries are never rewritten,
    so write the line you want kept."""
    speaker: str | None = Field(default=None, min_length=1)
    """Who speaks the line, such as `"Sister Halda"`, or `None` for no one. The players read it: the
    [`JournalEntryAddedEvent`][osrlib.crawl.events.JournalEntryAddedEvent] and the stored
    [`JournalEntry`][osrlib.crawl.states.JournalEntry] include it. The
    [`Interpreter`][osrlib.crawl.interpreter.Interpreter] copies a trigger's
    [`NarrativeBlock.speaker`][osrlib.crawl.narrative.NarrativeBlock.speaker] here with its `journal`
    line. An empty string fails validation."""


class RecordNote(Command):
    """Referee: write a note into the logs, with no effect on the game.

    The note becomes an event at referee visibility and changes nothing else. Use it for a
    record from your code, like an authored consequence that was dropped, or for a
    referee's notes. The trigger and quest interpreter issues it to record what it dropped
    and why. This command is legal in every mode except `returning`.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        None.

    Events:
        [`NoteRecordedEvent`][osrlib.crawl.events.NoteRecordedEvent] with the text.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["record_note"] = "record_note"
    text: str = Field(min_length=1)
    """The note to record. It goes into the log as an event at referee visibility and changes no
    state. To give the players a line to read, issue an
    [`AddJournalEntry`][osrlib.crawl.commands.AddJournalEntry] instead."""


class ActivateQuest(Command):
    """Referee: put one of the adventure's quests into play.

    This is the first of the quest commands, which change an adventure's quest state:
    [`ActivateQuest`][osrlib.crawl.commands.ActivateQuest],
    [`RevealObjective`][osrlib.crawl.commands.RevealObjective],
    [`CompleteObjective`][osrlib.crawl.commands.CompleteObjective],
    [`CompleteQuest`][osrlib.crawl.commands.CompleteQuest], and
    [`FailQuest`][osrlib.crawl.commands.FailQuest]. Each quest has a status that
    moves from `inactive` to `active`, then to `completed` or `failed`, and never back. Each of its objectives
    is either hidden or revealed, and either complete or not. The session stores this state,
    and only the quest commands change it, so a replay of the command log rebuilds it.

    The quest commands accept only the quest and objective ids that the adventure's
    [`QuestSpec`][osrlib.crawl.quests.QuestSpec]s define, and refuse any other id, because
    the player view gets a quest's name, offer, and objectives from its spec.
    [`MarkTriggerFired`][osrlib.crawl.commands.MarkTriggerFired] is different and
    accepts any trigger id.

    Issue the quest commands yourself when you run the quests in your code. To have the
    quests run from the rules in the adventure instead, register an
    [`Interpreter`][osrlib.crawl.interpreter.Interpreter].

    When the quest's author wrote an `offer` text in its narrative, an accepted activation
    adds that text to the journal, and the event includes it. No
    [`JournalEntryAddedEvent`][osrlib.crawl.events.JournalEntryAddedEvent] follows, because
    the quest's event already includes the text. Only an `inactive` quest can be activated.
    This command is legal in every mode except `returning`.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_quest` - `quest_id` matches no quest of the
          adventure.
        - `session.command.quest_state` - the quest is already active, completed, or
          failed. The rejection includes the quest id and its current state.

    Events:
        [`QuestActivatedEvent`][osrlib.crawl.events.QuestActivatedEvent] with the
        quest id, the quest's name, and the offer text.

    Examples:
        A game runs one quest from start to finish itself: it activates the quest,
        completes its objective, and completes the quest, which ends the adventure.

        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.events import Visibility
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import ActivateQuest, CompleteObjective, CompleteQuest
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.narrative import NarrativeBlock
        from osrlib.crawl.party import Party
        from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
        from osrlib.crawl.session import GameSession
        from osrlib.crawl.triggers import DungeonEnteredPattern, ItemAcquiredPattern
        from osrlib.messages import format_message

        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hero = create_character(
            name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=stream
        ).character
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        find = ObjectiveSpec(
            id="find", name="Find the relic", when=TriggerClause(pattern=ItemAcquiredPattern(item_id="holy_water"))
        )
        relic = QuestSpec(
            id="relic",
            name="The Lost Relic",
            activation=TriggerClause(pattern=DungeonEnteredPattern(dungeon_id="crypt")),
            objectives=(find,),
            concludes_adventure=True,
            narrative=NarrativeBlock(offer="The abbot wants the relic back.", completion="The relic is home."),
        )
        adventure = Adventure(
            name="A First Delve",
            town=TownSpec(name="Startingdale"),
            dungeons=(crypt,),
            quests=(relic,),
        )
        session = GameSession.new(Party(members=[hero]), adventure, seed=7)

        result = session.execute(ActivateQuest(quest_id="relic"))
        print([format_message(event) for event in result.events])
        # ['A new quest: The Lost Relic. The abbot wants the relic back.']
        print([objective.state for objective in session.view(Visibility.PLAYER).quests[0].objectives])
        # ['incomplete']

        session.execute(CompleteObjective(quest_id="relic", objective_id="find"))
        result = session.execute(CompleteQuest(quest_id="relic"))
        print([event.code for event in result.events], session.mode)
        # ['session.quest.completed', 'session.adventure.completed'] victory
        print([entry.text for entry in session.view(Visibility.PLAYER).journal])
        # ['The abbot wants the relic back.', 'The relic is home.']

        # Quest state only moves forward, so a second activation is refused.
        print(session.execute(ActivateQuest(quest_id="relic")).rejections[0].code)
        # session.command.quest_state
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["activate_quest"] = "activate_quest"
    quest_id: str = Field(min_length=1)
    """Which quest to put into play, by
    [`QuestSpec.id`][osrlib.crawl.quests.QuestSpec] from the adventure's quests. The session
    refuses an id that matches no quest spec with `session.command.unknown_quest`."""


class RevealObjective(Command):
    """Referee: show the players a hidden objective of an active quest.

    A hidden objective is missing from the player view until it's revealed or completed.
    Completing an objective reveals it, so an objective the party finishes before anyone
    announces it needs no reveal. The command accepts only the ids the adventure's quest
    specs define, as [`ActivateQuest`][osrlib.crawl.commands.ActivateQuest] describes, and
    the `ActivateQuest` example shows a quest from start to finish.

    When the objective's author wrote an `offer` text in its narrative, an accepted reveal
    adds that text to the journal, and the event includes it. No
    [`JournalEntryAddedEvent`][osrlib.crawl.events.JournalEntryAddedEvent] follows,
    because the objective's event already includes the text. This command is legal in
    every mode except `returning`.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_quest` - `quest_id` matches no quest of the
          adventure.
        - `session.command.unknown_objective` - `objective_id` matches no objective of
          that quest.
        - `session.command.quest_state` - the quest isn't active, or the objective
          is already revealed or already complete. The rejection includes the quest
          id and the state that caused the refusal.

    Events:
        [`ObjectiveRevealedEvent`][osrlib.crawl.events.ObjectiveRevealedEvent] with
        the quest id, the objective id, and the objective's offer text.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["reveal_objective"] = "reveal_objective"
    quest_id: str = Field(min_length=1)
    """Which quest the objective belongs to, by
    [`QuestSpec.id`][osrlib.crawl.quests.QuestSpec]. The quest has to be active already."""
    objective_id: str = Field(min_length=1)
    """Which objective to show the players, by
    [`ObjectiveSpec.id`][osrlib.crawl.quests.ObjectiveSpec] within that quest. The session
    refuses an objective that's already revealed or complete with `session.command.quest_state`."""


class CompleteObjective(Command):
    """Referee: mark one objective of an active quest complete.

    Completing a hidden objective also reveals it, in one step, with no separate
    [`RevealObjective`][osrlib.crawl.commands.RevealObjective]. The command accepts only the
    ids the adventure's quest specs define, as
    [`ActivateQuest`][osrlib.crawl.commands.ActivateQuest] describes, and the `ActivateQuest`
    example shows a quest from start to finish.

    Completing the last objective a quest needs doesn't complete the quest. Send
    [`CompleteQuest`][osrlib.crawl.commands.CompleteQuest] for that, so whoever runs the
    quests decides when the quest is done. When the objective's author wrote a `progress`
    text in its narrative, an accepted completion adds that text to the journal, and the
    event includes it. No
    [`JournalEntryAddedEvent`][osrlib.crawl.events.JournalEntryAddedEvent] follows.
    This command is legal in every mode except `returning`.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_quest` - `quest_id` matches no quest of the
          adventure.
        - `session.command.unknown_objective` - `objective_id` matches no objective of
          that quest.
        - `session.command.quest_state` - the quest isn't active, or the objective
          is already complete. The rejection includes the quest id and the state
          that caused the refusal.

    Events:
        [`ObjectiveCompletedEvent`][osrlib.crawl.events.ObjectiveCompletedEvent] with
        the quest id, the objective id, and the objective's progress text.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["complete_objective"] = "complete_objective"
    quest_id: str = Field(min_length=1)
    """Which quest the objective belongs to, by
    [`QuestSpec.id`][osrlib.crawl.quests.QuestSpec]. The quest has to be active."""
    objective_id: str = Field(min_length=1)
    """Which objective is complete, by
    [`ObjectiveSpec.id`][osrlib.crawl.quests.ObjectiveSpec] within that quest. A hidden
    objective is revealed as it completes, so it needs no separate
    [`RevealObjective`][osrlib.crawl.commands.RevealObjective]."""


class CompleteQuest(Command):
    """Referee: mark an active quest complete, optionally granting its rewards.

    Use this when the party earns a quest in a way its objectives don't cover. The command checks the
    quest ID and status, but leaves the objectives and completion rule to the referee. See
    [`ActivateQuest`][osrlib.crawl.commands.ActivateQuest] for a complete example. If the quest has
    completion text, the engine adds it to the journal and includes it in the completion event.

    For a concluding quest, [`QuestSpec.wins_on`][osrlib.crawl.quests.QuestSpec.wins_on] determines when
    the party wins.

    - `"return"` (default) requires a town that counts under
      [`Ruleset.winning_town`][osrlib.core.ruleset.Ruleset.winning_town] and no open trip.
    - `"completion"` ends an open fight as [`EndEncounter`][osrlib.crawl.commands.EndEncounter] with
      `outcome="departed"` would, then settles the trip and wins where the party stands.

    If the party has fallen, including during the turn that ends the fight, the quest stays complete.
    Victory waits for a rescue and a return to town with no trip open. A quest can complete in a terminal mode
    without changing that mode. The party can win the adventure only once.

    The [`Interpreter`][osrlib.crawl.interpreter.Interpreter] checks the completion rule and sends rewards
    separately. For a referee ruling, set `grant_rewards=True` to pay them within this command. Each reward
    runs in order with selectors expanded. The engine processes deaths, identifies filled bags, and runs
    commands released by the end of an encounter before trying the next reward.

    The log records only this command. A replay pays the rewards again from it. Listeners see all the events
    together after the last reward. With separate commands, triggers can fire between rewards and change
    the order of dice rolls. If you omit rewards, you can issue them individually later. A second completion
    always fails.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_quest` - `quest_id` matches no quest of the
          adventure.
        - `session.command.quest_state` - the quest is inactive, already completed, or
          failed. The rejection includes the quest id and its current state.

    Events:
        [`QuestCompletedEvent`][osrlib.crawl.events.QuestCompletedEvent] includes the quest ID, name, and any
        completion text. There is no separate [`JournalEntryAddedEvent`][osrlib.crawl.events.JournalEntryAddedEvent].
        Events for any encounter that ends and any trip that settles follow. A win produces
        [`AdventureCompletedEvent`][osrlib.crawl.events.AdventureCompletedEvent]. With `grant_rewards=True`,
        rewards run afterwards. Each refused reward produces a
        [`NoteRecordedEvent`][osrlib.crawl.events.NoteRecordedEvent] for the referee.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["complete_quest"] = "complete_quest"
    quest_id: str = Field(min_length=1)
    """Which quest to complete, by
    [`QuestSpec.id`][osrlib.crawl.quests.QuestSpec]. It has to be active, and that's the only
    check: whoever issues the command decides whether the objectives are done."""
    grant_rewards: bool = False
    """Whether the session also pays the quest's authored
    [`QuestSpec.rewards`][osrlib.crawl.quests.QuestSpec.rewards], as the interpreter does after
    a completion it decides. `False`, the default, completes the quest with no rewards. The
    interpreter never sets it, because it issues the rewards as commands of their own."""


class FailQuest(Command):
    """Referee: fail an active quest, so it pays nothing and can't be completed.

    The [`Interpreter`][osrlib.crawl.interpreter.Interpreter] issues this command when an event
    matches the quest's [`failure`][osrlib.crawl.quests.QuestSpec.failure] clause. Issue it yourself
    when you rule that the party has lost its chance in a way the clause doesn't cover, or for a
    quest with no clause. An adventure document can't contain it as a consequence, because an
    author writes the clause instead.

    The quest must be active, and that's the only check. The quest's status becomes `failed`, which
    is final: no quest command changes the quest or its objectives after that, and
    [`CompleteQuest`][osrlib.crawl.commands.CompleteQuest] is refused, `grant_rewards` or not. The
    objectives stay as they were, and the session pays none of the quest's rewards. The players
    still see the quest in [`PlayerView.quests`][osrlib.crawl.views.PlayerView.quests], with the
    status `failed`.

    When the quest's author wrote a `failure` text in its narrative, the failure adds that text to
    the journal, and the event includes it. No
    [`JournalEntryAddedEvent`][osrlib.crawl.events.JournalEntryAddedEvent] follows.

    Failing a quest whose spec sets `concludes_adventure` doesn't end the session or change its
    mode. The command draws no dice and spends no time. It's legal in every mode except `returning`.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_quest` - `quest_id` matches no quest of the
          adventure.
        - `session.command.quest_state` - the quest is inactive, completed, or already
          failed. The rejection includes the quest id and its current state.

    Events:
        [`QuestFailedEvent`][osrlib.crawl.events.QuestFailedEvent] with the quest id, the
        quest's name, and the failure text.

    Examples:
        The referee rules that the party took too long, and the quest is lost:

        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.events import Visibility
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import CompleteQuest, FailQuest
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.narrative import NarrativeBlock
        from osrlib.crawl.party import Party
        from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
        from osrlib.crawl.session import GameSession
        from osrlib.crawl.triggers import ItemAcquiredPattern
        from osrlib.messages import format_message

        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hero = create_character(
            name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=stream
        ).character
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        find = ObjectiveSpec(id="find", when=TriggerClause(pattern=ItemAcquiredPattern(item_id="holy_water")))
        relic = QuestSpec(
            id="relic",
            name="The Lost Relic",
            objectives=(find,),
            narrative=NarrativeBlock(
                offer="The abbot wants the relic back.", failure="The abbot has buried his hopes with the relic."
            ),
        )
        town = TownSpec(name="Startingdale")
        adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,), quests=(relic,))
        session = GameSession.new(Party(members=[hero]), adventure, seed=7)

        result = session.execute(FailQuest(quest_id="relic"))
        print([format_message(event) for event in result.events])
        # ['Quest failed: The Lost Relic. The abbot has buried his hopes with the relic.']
        print([(quest.name, quest.status) for quest in session.view(Visibility.PLAYER).quests])
        # [('The Lost Relic', 'failed')]

        # A failed quest can't be completed.
        refused = session.execute(CompleteQuest(quest_id="relic", grant_rewards=True))
        print(refused.rejections[0].code, refused.rejections[0].params["state"])
        # session.command.quest_state failed
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["fail_quest"] = "fail_quest"
    quest_id: str = Field(min_length=1)
    """Which quest to fail, by [`QuestSpec.id`][osrlib.crawl.quests.QuestSpec]. It has to be active."""


class ResolveArea(Command):
    """Referee: clear a keyed area of its monsters, whether or not the party has met them.

    Use it when something elsewhere in the adventure sends the monsters away: the party bargained with
    their master, the monsters left to hunt, or you rule that they gave up their treasure. Name the area
    by its level and id. It doesn't have to be near the party, and the party doesn't have to have entered
    it. The command marks the area resolved, as an [`EndEncounter`][osrlib.crawl.commands.EndEncounter]
    with `resolve_area=True` does, and forgets the monsters the area had recorded in
    [`DungeonState.keyed_groups`][osrlib.crawl.dungeon.DungeonState.keyed_groups]. From then on no
    monsters spawn when the party enters the area, and its treasure caches and its lair hoard, if the
    session has rolled it, are no longer guarded. The session rolls a lair hoard only when the monsters
    first spawn, so resolving a lair whose monsters the party never met leaves no lair hoard at all. To
    leave treasure behind in a room you clear this way, put a `treasure_cache` feature in it. The
    recorded monsters stay in `session.monsters`, as slain monsters do, and nothing else refers to
    them. The command rolls nothing and spends no time. It's legal in every mode except `returning`.

    A trigger on the area's own entry that sends it for that area is refused with
    `session.area.encounter_open` when the party finds the monsters home, because their encounter
    opened in the same command. When the area's
    [`KeyedEncounter.requires`][osrlib.crawl.dungeon.KeyedEncounter.requires] finds them away, no
    encounter opens, and the trigger resolves the area. For monsters that are there only while
    something holds, use `requires`.

    Resolving an area that is already resolved is accepted, changes nothing, and emits no event, so a
    repeatable trigger can send it.

    An adventure document can contain this command as an authored consequence, so a trigger can clear a
    room before the party reaches it, such as when a flag records that the party freed the prisoners.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        - `session.command.unknown_location` - `dungeon_id` matches no dungeon, or `level_number`
          matches no level in it.
        - `session.command.unknown_area` - `area_id` matches no area on that level.
        - `session.area.no_encounter` - the area has no keyed encounter to resolve.
        - `session.area.encounter_open` - the encounter open now came from this area. Close it with
          `EndEncounter`, whose `resolve_area` resolves the area as it closes.

    Events:
        An [`AreaResolvedEvent`][osrlib.crawl.events.AreaResolvedEvent] at referee visibility when
        the area wasn't resolved, and otherwise none.

    Examples:
        ```python
        from osrlib.crawl.commands import ResolveArea

        command = ResolveArea(dungeon_id="crypt", level_number=1, area_id="guardroom")
        print(command.command_type, command.area_id)
        # resolve_area guardroom
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["resolve_area"] = "resolve_area"
    dungeon_id: str
    """Which dungeon the area is in, by [`DungeonSpec.id`][osrlib.crawl.dungeon.DungeonSpec]. It doesn't
    have to be the dungeon the party is in."""
    level_number: int = Field(ge=1)
    """Which level of that dungeon, counting from 1."""
    area_id: str
    """The [`AreaSpec.id`][osrlib.crawl.dungeon.AreaSpec] of the area to resolve, as the adventure
    document writes it."""


class SetGroupMorale(Command):
    """Referee: set the morale score a monster group checks against, or clear your ruling.

    Use it for a morale question only you can judge: whether wolves still count as a large pack, whether a
    spawned or wandering band has its leader with it, or whether the losing side's courage holds. The OSE SRD's
    Morale page says "In combat, the referee decides whether monsters or NPCs surrender or run away", and the
    monster pages give scores that hold only in a situation, such as a kobold's "6 (8 with chieftain)". An author
    states the situation of a keyed encounter's monsters with
    [`KeyedMonster.leader_line`][osrlib.crawl.dungeon.KeyedMonster.leader_line] and
    [`KeyedEncounter.in_lair`][osrlib.crawl.dungeon.KeyedEncounter.in_lair]. A group that a
    [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] adds, a wandering group, and a band of NPC adventurers
    have no such fields, so this command is how you rule on them.

    The command sets the group's
    [`EncounterGroup.morale_ruling`][osrlib.crawl.encounter.EncounterGroup.morale_ruling]. While it holds, every
    morale check the group makes uses this score, instead of its template's score and whichever alternate the
    battle would apply. A spell's morale modifier still applies, as the SRD's adjustments do, except at a score of
    2 or 12. A score of 12 means the group never checks. A score of 2 means the group won't fight, so in a battle it
    runs at once, a ruling made during an encounter sends it running when the battle starts, and the group doesn't
    pursue a party that runs, so a ruling made during a chase drops the group from it.
    The ruling doesn't undo a check already made. A group that has held two checks fights on, because the SRD says
    "If a monster makes two successful morale checks in an encounter, it will fight until killed", and a group
    already running keeps running. A group that splits off this one in a battle, such as its afraid members, keeps
    the ruling. Set `score` to `None` to clear it, so the group checks at its own score again. The ruling ends with
    the encounter. The command rolls nothing and spends no time.

    Modes:
        `encounter`, `battle`, `tactical`

    Rejections:
        - `session.command.wrong_mode` or `encounter.none_active` - no encounter is open.
        - `encounter.group.unknown` - `group_id` names no group of the open encounter, or one that has fled.

    Events:
        A [`GroupMoraleSetEvent`][osrlib.crawl.events.GroupMoraleSetEvent] at referee visibility. In a battle, a
        ruling of 2 on a group that hasn't fled is followed by its
        [`MonsterFledEvent`][osrlib.crawl.events.MonsterFledEvent] and
        [`MonsterEscapedEvent`][osrlib.crawl.events.MonsterEscapedEvent]. A ruling that ends the battle, because no
        group is left to fight, is followed by the events of the battle's end.

    Examples:
        ```python
        from osrlib.crawl.commands import SetGroupMorale

        command = SetGroupMorale(group_id="group-0002", score=8)
        print(command.command_type, command.score)
        # set_group_morale 8
        ```
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = frozenset(
        {SessionMode.ENCOUNTER, SessionMode.BATTLE, SessionMode.TACTICAL}
    )
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["set_group_morale"] = "set_group_morale"
    group_id: str = Field(min_length=1)
    """The [`EncounterGroup.id`][osrlib.crawl.encounter.EncounterGroup.id] of a group of the open encounter."""
    score: int | None = Field(ge=2, le=12)
    """The morale score the group checks against from now on, from 2 to 12, or `None` to clear your ruling. It has
    no default, so a command that clears a ruling says so."""


class ConcludeRest(Command):
    """Referee: report that a rest of several days has ended.

    The session writes this command itself, as the last step of a [`Rest`][osrlib.crawl.commands.Rest] with `days`
    above 1, and you have no reason to send it. It puts the rest's ending in
    [`GameSession.command_log`][osrlib.crawl.session.GameSession.command_log], after the one-day rests, so
    [`replay_game`][osrlib.persistence.replay_game] gives the same events as the original game. It draws no dice, takes
    no time, and changes no state. The session doesn't check its fields against the game, so a copy you send reports
    whatever you put in it.

    Modes:
        `town`, `traveling`, `exploring`, `encounter`, `battle`, `tactical`, `game_over`, `victory`, `left`

    Rejections:
        None.

    Events:
        A [`RestEndedEvent`][osrlib.crawl.events.RestEndedEvent] with the same `reason`, `days`, `days_asked`, and
        `rounds_total`.
    """

    allowed_modes: ClassVar[frozenset[SessionMode]] = Command.allowed_modes | {SessionMode.TRAVELING}
    command_kind: ClassVar[CommandKind] = CommandKind.REFEREE
    command_order: ClassVar[CommandOrder | None] = None

    command_type: Literal["conclude_rest"] = "conclude_rest"
    reason: Literal["completed", "interrupted", "death", "changed", "food", "water"]
    """Why the rest ended, as [`RestEndedEvent.reason`][osrlib.crawl.events.RestEndedEvent.reason] defines it."""
    # The limit is `clock._ADVANCE_DAYS_LIMIT`, written out because the reference page shows these lines.
    days: StrictInt = Field(ge=0, le=28)
    """How many full days the party rested, at most `days_asked`."""
    days_asked: StrictInt = Field(ge=2, le=28)
    """How many days the `Rest` asked for."""
    rounds_total: StrictInt = Field(ge=0)
    """The round on the party's clock when the rest ended."""

    @model_validator(mode="after")
    def _no_more_days_than_asked(self) -> ConcludeRest:
        if self.days > self.days_asked:
            raise ValueError(f"a rest of {self.days_asked} days can't have lasted {self.days}")
        return self


ALL_COMMAND_CLASSES: tuple[type[Command], ...] = (
    MoveParty,
    TurnParty,
    ReorderParty,
    OpenDoor,
    CloseDoor,
    ForceDoor,
    WedgeDoor,
    ListenAtDoor,
    PickLock,
    Search,
    InspectTreasure,
    RemoveTreasureTrap,
    TakeTreasure,
    DropItems,
    GiveItems,
    LightSource,
    ExtinguishSource,
    EquipItem,
    UnequipItem,
    Rest,
    PrepareSpells,
    LearnSpell,
    CastSpell,
    UseItem,
    UseStairs,
    EnterDungeon,
    TravelToTown,
    PurchaseEquipment,
    SellTreasure,
    PurchaseHealing,
    Parley,
    Evade,
    EngageBattle,
    Wait,
    TurnUndead,
    ResolveBattleRound,
    GrantItem,
    GrantCoins,
    AwardXP,
    SetFlag,
    SpawnMonsters,
    SpawnNpcParty,
    SetDoorState,
    PlaceParty,
    AdvanceTime,
    IdentifyItem,
    RollDice,
    MarkTriggerFired,
    AddJournalEntry,
    RecordNote,
    ActivateQuest,
    RevealObjective,
    CompleteObjective,
    CompleteQuest,
    EndEncounter,
    RemoveItem,
    RemoveCoins,
    AddMember,
    RemoveMember,
    ExchangeCoins,
    SetCarryingTreasure,
    SetTrapState,
    TakeItems,
    SetPartyColumns,
    DamageMember,
    HealMember,
    SetMemberCondition,
    ClearMemberCondition,
    SetHiddenState,
    IncrementFlag,
    ResolveArea,
    GrantValuable,
    SetGroupMorale,
    WakeMember,
    DeclareTacticalRound,
    MoveCombatant,
    EndTacticalTurn,
    SetBattlefield,
    TakeTacticalAction,
    UseFeature,
    ReadyItem,
    GrantControl,
    RevokeControl,
    SetRetainer,
    MakePlayerCharacter,
    SeekRetainers,
    OfferRetainer,
    SetReputation,
    SetHiringIllWill,
    CheckLoyalty,
    JoinParty,
    LeaveParty,
    TakeControl,
    HoldUntilEncounterEnds,
    SettleRetainers,
    DismissRetainer,
    PromoteRetainer,
    ChooseClass,
    FailQuest,
    RollFlag,
    PartWays,
    Approach,
    ConcludeRest,
    ApplyHazard,
    LiftModifier,
    LeaveBehind,
    RollRecruit,
    EnrolRecruit,
    EndExpedition,
    LeaveAdventure,
    Rejoin,
    CarryOn,
    ResumeAdventure,
    SetOut,
    Travel,
    EnterTown,
    LeaveDungeon,
)
"""Every command class, in a fixed order. These are the members of the
[`AnyCommand`][osrlib.crawl.commands.AnyCommand] union.

Iterate it to build something that covers every command without naming each class: a
tool definition for an agent framework, a request router, a table of what the current
mode accepts (call each class's `allowed_modes_under` with the session's ruleset), or a test
that walks every command. The order stays the same between releases, and new commands are
added at the end, so an
index into this tuple always refers to the same class.

To turn a serialized mapping back into a command, call
[`parse_command`][osrlib.crawl.commands.parse_command] rather than searching this tuple
yourself."""

AnyCommand = Annotated[
    Union[*ALL_COMMAND_CLASSES],
    Field(discriminator="command_type"),
]
"""The type of any command: a union of every command class, discriminated by `command_type`.

Annotate a field, a parameter, or a request body with it when the value arrives as data
and could be any command. Pydantic reads `command_type` and validates the data against
that one class, so a web handler annotated `command: AnyCommand` gets the right model,
and an error that lists the right class's fields, with no dispatch table in your handler.
A `command_type` that matches no class fails validation. To skip an unknown
`command_type` instead, call [`parse_command`][osrlib.crawl.commands.parse_command] on the
mapping.

The union's members, in order, are
[`ALL_COMMAND_CLASSES`][osrlib.crawl.commands.ALL_COMMAND_CLASSES]. The union's JSON
Schema is published as
[`commands.json`](https://mmacy.github.io/osrlib-python/reference/commands/commands.json),
which an agent framework can load as tool definitions. `TypeAdapter(AnyCommand).json_schema()`
returns the same schema, in which each property's `description` is the docstring of its field."""

CONSEQUENCE_COMMAND_CLASSES: tuple[type[Command], ...] = (
    GrantItem,
    GrantCoins,
    AwardXP,
    SetFlag,
    SpawnMonsters,
    SpawnNpcParty,
    SetDoorState,
    PlaceParty,
    AdvanceTime,
    EndEncounter,
    RemoveItem,
    RemoveCoins,
    SetTrapState,
    SetHiddenState,
    IncrementFlag,
    ResolveArea,
    DamageMember,
    HealMember,
    GrantValuable,
    CheckLoyalty,
    JoinParty,
    LeaveParty,
    RollFlag,
    ApplyHazard,
    LiftModifier,
)
"""The referee commands an adventure document may contain as authored consequences, in a
fixed order.

An authored consequence is a command listed in the adventure for the interpreter to issue
when a trigger fires, or to grant as a quest reward. A document that contains any other
command type there fails to load, and [`ConsequenceCommand`][osrlib.crawl.commands.ConsequenceCommand]
is the type that enforces that.

The other referee commands are left out for these reasons:

- [`MarkTriggerFired`][osrlib.crawl.commands.MarkTriggerFired],
  [`AddJournalEntry`][osrlib.crawl.commands.AddJournalEntry],
  [`RecordNote`][osrlib.crawl.commands.RecordNote],
  [`ActivateQuest`][osrlib.crawl.commands.ActivateQuest],
  [`RevealObjective`][osrlib.crawl.commands.RevealObjective],
  [`CompleteObjective`][osrlib.crawl.commands.CompleteObjective],
  [`CompleteQuest`][osrlib.crawl.commands.CompleteQuest], and
  [`FailQuest`][osrlib.crawl.commands.FailQuest] are the commands the trigger and
  quest interpreter issues to record what it does. It marks triggers, adds journal entries,
  records notes, and changes quest state for the author, so an authored copy would record
  the same thing twice.
- [`IdentifyItem`][osrlib.crawl.commands.IdentifyItem] refers to a magic item by its instance
  id, which the session assigns during play, so no document can contain one.
- [`SetGroupMorale`][osrlib.crawl.commands.SetGroupMorale] refers to an encounter group by its id, which the
  session assigns when the encounter opens, so no document can contain one. An author states a keyed group's
  situation with [`KeyedMonster.leader_line`][osrlib.crawl.dungeon.KeyedMonster.leader_line] and
  [`KeyedEncounter.in_lair`][osrlib.crawl.dungeon.KeyedEncounter.in_lair] instead.
- [`ConcludeRest`][osrlib.crawl.commands.ConcludeRest] is what the session writes at the end of a rest of several
  days, so an authored copy would report a rest that didn't happen.
- An adventure document can't use the result of [`RollDice`][osrlib.crawl.commands.RollDice],
  so an authored roll would only use up draws from the adjudication stream. An author writes a
  [`RollFlag`][osrlib.crawl.commands.RollFlag], which stores the total in a flag.
- [`AddMember`][osrlib.crawl.commands.AddMember] takes a whole character, which the session can't build from
  a document. An adventure puts a person in the party with [`JoinParty`][osrlib.crawl.commands.JoinParty], which
  names one of its [`characters`][osrlib.crawl.adventure.Adventure.characters].
- [`RemoveMember`][osrlib.crawl.commands.RemoveMember] takes a player's character out of the
  game, which is a decision for your game, not for an adventure. It can also name a member to
  take the leaving member's goods, and no selector can name that member. An adventure takes away a companion it
  brought in with [`LeaveParty`][osrlib.crawl.commands.LeaveParty].
- [`SetCarryingTreasure`][osrlib.crawl.commands.SetCarryingTreasure] records a referee's judgment of what one
  member carries at the moment, which an adventure written before play can't make.
- [`SetMemberCondition`][osrlib.crawl.commands.SetMemberCondition] and
  [`ClearMemberCondition`][osrlib.crawl.commands.ClearMemberCondition] set and clear a referee's ruling on one
  member, which an adventure written before play can't make.
- [`SetRetainer`][osrlib.crawl.commands.SetRetainer],
  [`MakePlayerCharacter`][osrlib.crawl.commands.MakePlayerCharacter],
  [`GrantControl`][osrlib.crawl.commands.GrantControl], and
  [`RevokeControl`][osrlib.crawl.commands.RevokeControl] each name one member and, for an employer or a
  controller, a second, and no selector can name either. An adventure also can't know which character would
  employ a retainer.
- [`HoldUntilEncounterEnds`][osrlib.crawl.commands.HoldUntilEncounterEnds] is what the interpreter sends for an
  authored `JoinParty`, `LeaveParty`, or `PlaceParty` with `ends_expedition` during a fight, so an author writes that
  command itself.
- [`SetReputation`][osrlib.crawl.commands.SetReputation] names one member, and no selector can name them.
  [`SetHiringIllWill`][osrlib.crawl.commands.SetHiringIllWill] records a referee's judgment of how the town
  regards the party at the moment, which an adventure written before play can't make.

In an authored consequence, the `character_id` of a grant, a removal, an award, a `DamageMember`, or a
`HealMember` is a selector, never a member id, because the session assigns member ids when it starts. The
selectors are `"@party"` and `"@first"`, and a [`RemoveItem`][osrlib.crawl.commands.RemoveItem]
can also use `"@carrier"`. Each of them can use `"@actor"` in a trigger whose pattern names a member, and so can the
`character_ids` of an [`ApplyHazard`][osrlib.crawl.commands.ApplyHazard] or a
[`LiftModifier`][osrlib.crawl.commands.LiftModifier], which take a tuple of selectors. The `member_id` of a
[`CheckLoyalty`][osrlib.crawl.commands.CheckLoyalty] is the selector `"@retainers"`. See
[`osrlib.crawl.triggers`][osrlib.crawl.triggers] for the selectors. A `JoinParty` or a `LeaveParty` names its character
by the id the adventure gave them, which is the same in every session."""

ConsequenceCommand = Annotated[
    GrantItem
    | GrantCoins
    | AwardXP
    | SetFlag
    | SpawnMonsters
    | SpawnNpcParty
    | SetDoorState
    | PlaceParty
    | AdvanceTime
    | EndEncounter
    | RemoveItem
    | RemoveCoins
    | SetTrapState
    | SetHiddenState
    | IncrementFlag
    | ResolveArea
    | DamageMember
    | HealMember
    | GrantValuable
    | CheckLoyalty
    | JoinParty
    | LeaveParty
    | RollFlag
    | ApplyHazard
    | LiftModifier,
    Field(discriminator="command_type"),
]
"""The type of an authored consequence: a union of the classes in
[`CONSEQUENCE_COMMAND_CLASSES`][osrlib.crawl.commands.CONSEQUENCE_COMMAND_CLASSES],
discriminated by `command_type`.

The union is written out class by class, rather than built from the tuple, so a static
type checker can read it. A field annotated with it accepts only those commands: data
that names any other `command_type` fails validation, with no extra validator needed."""


@cache
def _any_command_adapter() -> TypeAdapter:
    return TypeAdapter(AnyCommand)


@cache
def _known_command_types() -> frozenset[str]:
    return frozenset(variant.model_fields["command_type"].default for variant in ALL_COMMAND_CLASSES)


def parse_command(data: Mapping[str, object]) -> Command | None:
    """Parse one serialized command, skipping unknown command types.

    Call this on a command that arrived as data rather than as a Python object: an entry
    of a saved command log, a request body, or a queue message. Pass the command it
    returns to [`GameSession.execute`][osrlib.crawl.session.GameSession.execute].

    An unknown `command_type` comes back as `None` rather than an exception, so an older
    engine can read a log from a newer one: skip the `None`s and replay the rest. A
    malformed payload with a `command_type` this engine has a class for raises instead, because the
    sender meant a command this engine has and got it wrong.

    To have pydantic parse commands inside a model or a web framework, annotate the value
    with [`AnyCommand`][osrlib.crawl.commands.AnyCommand] instead. Validation through that
    type fails on an unknown `command_type` rather than skipping it.

    Args:
        data: One serialized command, like the dict a command's `model_dump(mode="json")`
            returns or a decoded JSON object. A mapping with no `command_type` key counts as
            unknown.

    Returns:
        The command, or `None` when its `command_type` is unknown.

    Raises:
        osrlib.errors.ContentValidationError: If the command type is known but the payload is
            malformed. The message includes pydantic's description of each of the first 20 bad
            fields. Fix the payload. Parsing the same payload again fails the same way. It's also
            raised when `data` isn't a mapping, such as a JSON array or number, and when it has a key
            of more than 200 characters with many values under it.

    Examples:
        ```python
        from osrlib.crawl.commands import SetFlag, parse_command

        wire = SetFlag(key="portcullis_open", value=True).model_dump(mode="json")
        assert wire == {
            "command_type": "set_flag",
            "source": None,
            "key": "portcullis_open",
            "value": True,
        }

        command = parse_command(wire)
        assert command == SetFlag(key="portcullis_open", value=True)

        # A command type this engine doesn't know is skipped, not an error.
        assert parse_command({"command_type": "teleport_party"}) is None
        ```
    """
    if not isinstance(data, Mapping):
        raise ContentValidationError(f"a serialized command must be a mapping, not {type(data).__name__}")
    command_type = data.get("command_type")
    if not isinstance(command_type, str) or command_type not in _known_command_types():
        return None
    if problem := _costly_keys_problem(data):
        raise ContentValidationError(f"malformed command: {problem}")
    try:
        return _any_command_adapter().validate_python(data)
    except ValidationError as error:
        raise ContentValidationError(f"malformed command: {_parse_problems(error)}") from error

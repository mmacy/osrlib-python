# Putting a module's text in an adventure

A printed adventure module has text for two audiences: the boxed text the referee reads aloud to the players, and the key, background, and notes that only the referee reads. An osrlib [`Adventure`][osrlib.crawl.adventure.Adventure] has a field for each, so a front end shows the players what they may read and never has to guess which text is which. Use this page when you write an adventure document by hand, convert a printed module into one, or build a front end that shows one.

## Who reads each field

Three field names tell you who reads the text in them, wherever they appear in the adventure document:

- **`description`** is text the players read as written: a room's boxed text, a level's first impression, the town as the party sees it. The player view shows the adventure's and the town's from the start, a dungeon's once the party has entered it, a level's once it's on the party's map, a room's once the party has entered it, and a feature's once the feature is in view.
- **`referee_notes`** is text only the referee reads: what a room's key says, what a level's rooms have in common, who an NPC is and what they want. It's in the adventure document and nowhere else. No player view and no event includes it. It can hold secrets, so the players learn a fact from it only when the party finds it out in play, such as on a search or by asking an NPC.
- **`guidance`** is direction for a narrator that uses a language model: the mood of a place, what to say, and what never to say. It's instructions, not content, so a narrator follows it and never tells it to the players, and the player view doesn't include it either. [LLM referees](../front-ends/llm-referees.md#narrate-authored-content) explains how a narrator uses it beside the referee's text.

Other text fields don't follow this naming. The `name` of the adventure, the town, a dungeon, a level, or a room is for the players. `hooks` are for whoever your front end shows them to. A [`DescriptionVariant`][osrlib.crawl.dungeon.DescriptionVariant]'s `text` and a feature's [`description_emptied`][osrlib.crawl.dungeon.FeatureSpec.description_emptied] are for the players, like the `description` they replace. A [`RefereeSection`][osrlib.crawl.adventure.RefereeSection]'s `title` and `text` and a [`RosterEntry`][osrlib.crawl.adventure.RosterEntry]'s `name` are for the referee. Apart from its `guidance`, a [`NarrativeBlock`][osrlib.crawl.narrative.NarrativeBlock]'s beats reach the players, except a trigger's `fired` beat, which goes on a referee-only event. The table in the next section names the reader of each.

osrlib never reads `description`, `referee_notes`, or `guidance`. No rule depends on them, and no random draw changes because of them.

A client finds each kind of text in a different place:

- **Player text** is in the [`PlayerView`][osrlib.crawl.views.PlayerView] that [`GameSession.view`][osrlib.crawl.session.GameSession.view] returns for `Visibility.PLAYER`, so a client on the far side of a network gets it without the adventure document. The table in the next section names each view field.
- **Referee text and narrator guidance** are in the adventure document: `session.adventure` in your own process, or [`RefereeView.adventure`][osrlib.crawl.views.RefereeView.adventure] in the referee view. A save contains the document, so the text survives a save and a load. Never send the referee view or the document to a player's client, as [Views and visibility](views-and-visibility.md#enforce-visibility-on-the-server) explains.

## Where each part of a module goes

| Part of a printed module | Field | Who reads it | Where a client finds it |
| --- | --- | --- | --- |
| The title | [`Adventure.name`][osrlib.crawl.adventure.Adventure.name] | Players | `PlayerView.adventure_name` |
| The cover blurb, or an introduction for the players | [`Adventure.description`][osrlib.crawl.adventure.Adventure.description] | Players | `PlayerView.adventure_description` |
| The hooks, and rumours that give the party a reason to go | [`Adventure.hooks`][osrlib.crawl.adventure.Adventure.hooks], one string each | Players, before play as well | The adventure document |
| The party the module is written for, such as "4 to 6 characters of levels 1 to 3" | [`Adventure.party`][osrlib.crawl.adventure.Adventure.party], a [`PartySpec`][osrlib.crawl.adventure.PartySpec] | Whoever picks the party | The adventure document |
| The line that credits the author or publisher | [`Adventure.author`][osrlib.crawl.adventure.Adventure.author] | Anyone | The adventure document |
| What the module is adapted from | [`Adventure.based_on`][osrlib.crawl.adventure.Adventure.based_on] | Anyone | The adventure document |
| The license page or copyright notice | [`Adventure.license_notice`][osrlib.crawl.adventure.Adventure.license_notice] | Anyone | The adventure document |
| The edition or printing | [`Adventure.document_version`][osrlib.crawl.adventure.Adventure.document_version] | Anyone | The adventure document |
| The cover picture | [`Adventure.cover`][osrlib.crawl.adventure.Adventure.cover], the relative name of a file beside the document | Anyone | The adventure document has the name, and your client finds the file |
| The referee's headed sections: background, synopsis, notes on running the adventure (scaling advice included), the approach to the site, the aftermath, and any other | [`Adventure.referee_sections`][osrlib.crawl.adventure.Adventure.referee_sections], one [`RefereeSection`][osrlib.crawl.adventure.RefereeSection] each, in the author's order | Referee | The adventure document, or `RefereeView.adventure` |
| The roster of NPCs, factions, or rival groups, with what each one wants and knows | [`Adventure.roster`][osrlib.crawl.adventure.Adventure.roster], one [`RosterEntry`][osrlib.crawl.adventure.RosterEntry] each | Referee | The adventure document, or `RefereeView.adventure` |
| The town as the party sees it | [`TownSpec.name`][osrlib.crawl.adventure.TownSpec.name] and [`TownSpec.description`][osrlib.crawl.adventure.TownSpec.description] | Players | `PlayerView.town_name` and `PlayerView.town_description` |
| What the town reads as once the adventure's state changes, such as after the villain is dead | [`TownSpec.description_when`][osrlib.crawl.adventure.TownSpec.description_when], one [`DescriptionVariant`][osrlib.crawl.dungeon.DescriptionVariant] each, in the order tried | Players | `PlayerView.town_description`, which shows the text that is current when the view is built |
| What the module tells the referee about the town | [`TownSpec.referee_notes`][osrlib.crawl.adventure.TownSpec.referee_notes] | Referee | The adventure document, or `RefereeView.adventure` |
| A place in the town that serves the party | [`TownServiceSpec.name`][osrlib.crawl.adventure.TownServiceSpec.name] and [`TownServiceSpec.description`][osrlib.crawl.adventure.TownServiceSpec.description] | Players | `PlayerView.town_offered_services` |
| A person or a place in the town the players can do something with | [`FeatureSpec.description`][osrlib.crawl.dungeon.FeatureSpec.description] of a feature in [`TownSpec.features`][osrlib.crawl.adventure.TownSpec.features] | Players | `PlayerView.town_features` |
| The words of a letter, or what an inscription says | [`GearTemplate.description`][osrlib.core.items.GearTemplate.description], and the same field of the other item templates | Players | The item's `template` in `MemberView.inventory`, for whoever carries it |
| A dungeon's name, and the text the players read when they arrive | [`DungeonSpec.name`][osrlib.crawl.dungeon.DungeonSpec.name] and [`DungeonSpec.description`][osrlib.crawl.dungeon.DungeonSpec.description] | Players | [`DungeonNameView`][osrlib.crawl.views.DungeonNameView] in `PlayerView.dungeons`, once the party has entered |
| A dungeon's introduction for the referee, and what all its levels share | [`DungeonSpec.referee_notes`][osrlib.crawl.dungeon.DungeonSpec.referee_notes] | Referee | The adventure document, or `RefereeView.adventure` |
| A level's name, such as "The Catacombs", and the text the players read when they first arrive | [`LevelSpec.name`][osrlib.crawl.dungeon.LevelSpec.name] and [`LevelSpec.description`][osrlib.crawl.dungeon.LevelSpec.description] | Players | [`ExploredLevelView.name`][osrlib.crawl.views.ExploredLevelView.name] and [`ExploredLevelView.description`][osrlib.crawl.views.ExploredLevelView.description] in `PlayerView.explored`, once the level is on the party's map |
| A level's introduction for the referee, and what its rooms share: walls, ceilings, doors, light, and hazards | [`LevelSpec.referee_notes`][osrlib.crawl.dungeon.LevelSpec.referee_notes] | Referee | The adventure document, or `RefereeView.adventure` |
| A room's key label, such as "12", and its name | [`AreaSpec.id`][osrlib.crawl.dungeon.AreaSpec.id] and [`AreaSpec.name`][osrlib.crawl.dungeon.AreaSpec.name] | Players | [`EnteredAreaView`][osrlib.crawl.views.EnteredAreaView] in `ExploredLevelView.areas`, once the party has entered |
| A room's read-aloud text | [`AreaSpec.description`][osrlib.crawl.dungeon.AreaSpec.description] | Players | `EnteredAreaView.description` |
| What the room reads as once the adventure's state changes, such as after its monsters have fled | [`AreaSpec.description_when`][osrlib.crawl.dungeon.AreaSpec.description_when], one `DescriptionVariant` each, in the order tried | Players | `EnteredAreaView.description`, which shows the text that is current when the view is built |
| The rest of a room's key: what the monsters want and know, what a search turns up, how a trick works | [`AreaSpec.referee_notes`][osrlib.crawl.dungeon.AreaSpec.referee_notes] | Referee | The adventure document, or `RefereeView.adventure` |
| What the creatures are doing when the party meets them, such as heaving a cart out of the mud | [`KeyedEncounter.description`][osrlib.crawl.dungeon.KeyedEncounter.description], with [`KeyedEncounter.description_when`][osrlib.crawl.dungeon.KeyedEncounter.description_when] for how it changes | Players | [`EncounterStartedEvent.description`][osrlib.crawl.events.EncounterStartedEvent.description], [`EncounterView.description`][osrlib.crawl.views.EncounterView.description], and `EnteredAreaView.groups_description` for a group the party left indifferent or friendly |
| A fixture or a cache in a room, as the party sees it | [`FeatureSpec.description`][osrlib.crawl.dungeon.FeatureSpec.description] on a feature in `AreaSpec.features` | Players | [`MapFeatureView.description`][osrlib.crawl.views.MapFeatureView.description], once the feature is in view |
| What a fixture or a cache reads as once the adventure's state changes, such as after the party has taken the lantern | [`FeatureSpec.description_when`][osrlib.crawl.dungeon.FeatureSpec.description_when], one `DescriptionVariant` each, in the order tried | Players | `MapFeatureView.description`, which shows the text that is current when the view is built |
| The words on the button for a fixture the party can work, such as "Pull the lever" | [`FeatureUseSpec.label`][osrlib.crawl.dungeon.FeatureUseSpec.label] on the feature's `use`, or on each of its `uses` | Players | [`FeatureUseView.label`][osrlib.crawl.views.FeatureUseView.label], and [`FeatureUsedEvent.label`][osrlib.crawl.events.FeatureUsedEvent.label] when the party works it |
| What the party reads when its fixture won't work, or when it does, such as "The lever is rusted fast" | The `refusal` and `success` beats of the use's gate, a [`GateSpec`][osrlib.crawl.gates.GateSpec] in [`FeatureUseSpec.requires`][osrlib.crawl.dungeon.FeatureUseSpec.requires] | Players | The `refusal` param of the `exploration.feature.gate_refused` rejection, and `FeatureUsedEvent.narrative`, as [Pulling a lever](gates-triggers-quests.md#pulling-a-lever) shows |
| What a person answers, or what happens each time the party does an act, and what the party reads when it can't pay the act's price | The `success` and `refusal` beats of [`FeatureUseSpec.narrative`][osrlib.crawl.dungeon.FeatureUseSpec.narrative] | Players | `FeatureUsedEvent.narrative`, and the `refusal` param of the `exploration.feature.cannot_pay` rejection, as [Offering several acts](gates-triggers-quests.md#offering-several-acts) shows |
| What a treasure cache reads as once the party has emptied it | [`FeatureSpec.description_emptied`][osrlib.crawl.dungeon.FeatureSpec.description_emptied] | Players | `MapFeatureView.description`, in place of the description and every variant |
| What the referee knows about that fixture or cache | [`FeatureSpec.referee_notes`][osrlib.crawl.dungeon.FeatureSpec.referee_notes] | Referee | The adventure document, or `RefereeView.adventure` |
| New monsters | [`Adventure.monsters`][osrlib.crawl.adventure.Adventure.monsters], one [`MonsterTemplate`][osrlib.core.monsters.MonsterTemplate] each | The rules | [Bundling custom monsters with an adventure](authoring-custom-content.md#bundling-custom-monsters-with-an-adventure) |
| What the party sees when it meets a new monster | [`MonsterTemplate.player_intro`][osrlib.core.monsters.MonsterTemplate.player_intro] | Players | [`EncounterGroupView.intro`][osrlib.crawl.views.EncounterGroupView.intro], and the events that report the meeting |
| What the referee knows about a new monster | [`MonsterTemplate.intro`][osrlib.core.monsters.MonsterTemplate.intro] | Referee | The adventure document, or `RefereeView.adventure` |
| The wandering monster table, on the die the module prints | [`WanderingSpec.table`][osrlib.crawl.dungeon.WanderingSpec.table] on the level, an [`EncounterTable`][osrlib.core.tables.EncounterTable], or a [`WanderingTable`][osrlib.crawl.dungeon.WanderingTable] when a row depends on the adventure, which a type checker asks for | The rules | [A wandering table on any die](#a-wandering-table-on-any-die) |
| How often to check for wandering monsters, such as "1 in 6 every 2 turns" | [`WanderingSpec.chance_in_six`][osrlib.crawl.dungeon.WanderingSpec.chance_in_six] and [`WanderingSpec.interval_turns`][osrlib.crawl.dungeon.WanderingSpec.interval_turns] | The rules | The adventure document |
| A line the players read when something happens, such as an NPC speaking as a door opens | A beat on a [`NarrativeBlock`][osrlib.crawl.narrative.NarrativeBlock] | Players | The event for that moment, as [Gates, triggers, and quests](gates-triggers-quests.md#which-beat-goes-where) describes |

A `description` stays in the player view after the party has seen it, so a client decides when to show it, such as the first time a level appears in `PlayerView.explored`. A room's, a feature's, and the town's description can follow the adventure's state, as [Change a description as the adventure changes](#change-a-description-as-the-adventure-changes) shows. Without a variant, a `FeatureSpec.description` is in view before anyone opens the cache and after the party empties it, so write what the party sees from outside it. [Describe a treasure cache for the players](authoring-custom-content.md#describe-a-treasure-cache-for-the-players) shows how.

A check frequency in hours converts to turns: a turn is 10 minutes, so "every hour" is `interval_turns=6`.

### Parts with no field of their own

Some parts of a module have no field of their own. Handle each one this way:

- **A rumour table**: list each rumour in `Adventure.hooks`. The players may read `hooks`, so write which rumours are false in a `RefereeSection`, such as one of kind `"running"` or `"other"`.
- **What an NPC knows**: write it in the roster entry's `referee_notes`.
- **A handout the players read**: give it to them as the `journal` beat of a trigger that fires when they find it. The document contains no images, and `cover` is the name of a file.
- **Pregenerated characters**: the adventure document has no field for characters. A session takes its party separately, in [`GameSession.new`][osrlib.crawl.session.GameSession.new], and [`generate_party`][osrlib.crawl.party_generation.generate_party] rolls one that suits `Adventure.party`.
- **New magic items**: an adventure can't bundle magic items. [`Adventure.items`][osrlib.crawl.adventure.Adventure.items] takes weapons, armour, gear, and ammunition. A cache's `magic_item_ids` takes built-in magic items, and its [`magic_items`][osrlib.crawl.dungeon.FeatureSpec.magic_items] takes a built-in item with details you state, such as a scroll's spells.
- **Wandering monsters by distance travelled or by room entered**: the session checks by time alone. For a check each time the party enters a room, write a repeatable trigger with an [`AreaEnteredPattern`][osrlib.crawl.triggers.AreaEnteredPattern], a [`chance_in_six`][osrlib.crawl.triggers.TriggerSpec.chance_in_six], and a [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] consequence.

A trigger runs only while an [`Interpreter`][osrlib.crawl.interpreter.Interpreter] is registered on the session, as [Gates, triggers, and quests](gates-triggers-quests.md#scripting-the-dungeon-with-triggers) describes.

### What the model refuses

A converter should check two models before it builds them, because each raises `ValueError` for text it can't take. The `Adventure` also refuses a line break in `author`, `based_on`, or `document_version`, a control character in those or in `license_notice` (which can have newlines, tabs, and Windows line endings), and a `cover` that isn't a plain relative path:

- A [`RefereeSection`][osrlib.crawl.adventure.RefereeSection]'s `kind` is one of `"background"`, `"synopsis"`, `"running"`, `"approach"`, `"aftermath"`, or `"other"`, the default. Its `text` can't be empty, but its `title` can.
- A [`RosterEntry`][osrlib.crawl.adventure.RosterEntry] needs an `id` and a `name` that aren't empty, and its `kind` is `"npc"`, the default, or `"faction"`. The `id` has to be unique in the roster, and an `Adventure` with two entries that share an id is refused.

## A complete example

This adventure sets each `description`, `referee_notes`, and `guidance` field, the level's name, the hooks, the party, the referee's sections, the roster, and a wandering table on a d6. It sets no narrative beats, which [Gates, triggers, and quests](gates-triggers-quests.md#which-beat-goes-where) covers. The party enters the dungeon and walks into the first room. The player view then shows the dungeon's, the level's, the room's, and the cache's player text, while the referee's text and the narrator's guidance are in the referee view's copy of the document and in neither the player view nor any event:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.events import Visibility
from osrlib.core.items import Coins
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import MonsterEncounterEntry
from osrlib.crawl.adventure import Adventure, PartySpec, RefereeSection, RosterEntry, TownSpec, validate_adventure
from osrlib.crawl.commands import EnterDungeon, MoveParty
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DungeonSpec,
    Edge,
    EdgeKind,
    FeatureSpec,
    LevelSpec,
    WanderingRow,
    WanderingSpec,
    WanderingTable,
)
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.data import load_equipment, load_monsters

# The module's wandering table, rolled on a d6 as it prints it.
cellar_table = WanderingTable(
    id="mire_cellars",
    label="The flooded cellars",
    min_level=1,
    max_level=1,
    dice="1d6",
    rows=tuple(
        WanderingRow(
            roll=low,
            roll_max=high,
            name=name,
            entry=MonsterEncounterEntry(kind="monster", monster_ids=(monster_id,)),
            count_dice=count,
        )
        for low, high, name, monster_id, count in [
            (1, 3, "Giant rats", "giant_rat", "2d4"),
            (4, 5, "Kobolds", "kobold", "1d6"),
            (6, None, "Goblins", "goblin", "1d4"),
        ]
    ),
)

# Room 1 of the key: the boxed text goes in description, and the rest of the key in referee_notes.
bell_chamber = AreaSpec(
    id="1",
    name="The fallen bell",
    description="A great bronze bell lies on its side in knee-deep water. Scratches cover its lip.",
    referee_notes="The scratches are a kobold tally of goblins slain. The bell rope is coiled inside the bell.",
    cells=((1, 0),),
    features=(
        FeatureSpec(
            id="tribute_sack",
            kind="treasure_cache",
            description="A rotten sack wedged under the bell's rim.",
            referee_notes="The kobolds' tribute to the bell, which they worship.",
            coins=Coins(sp=80),
        ),
    ),
)
cellars = LevelSpec(
    number=1,
    width=2,
    height=1,
    entrance=(0, 0),
    edges={"1,0:west": Edge(kind=EdgeKind.OPEN)},
    areas=(bell_chamber,),
    wandering=WanderingSpec(table=cellar_table),
    name="The flooded cellars",
    description="Black water covers the flagstones, and the air smells of rust and mud.",
    referee_notes="Every room is flooded to the knee. Movement is halved, and a dropped item is lost.",
    guidance="Keep the cellars cold and quiet. Never say how deep the water gets past the bell.",
)
abbey = DungeonSpec(
    id="abbey",
    name="The Abbey in the Mire",
    description="A bell tower leans out of the marsh, its door half under water.",
    referee_notes="The abbey sank a century ago. Only the cellars stand above the mud.",
    levels=(cellars,),
)
adventure = Adventure(
    name="The Abbey in the Mire",
    description="An abbey swallowed by the marsh, and a bell that still rings beneath it.",
    hooks=("The village headman pays 50 gp to learn why the bell rings at night.",),
    party=PartySpec(min_level=1, max_level=2, min_size=4, max_size=6),
    referee_sections=(
        RefereeSection(kind="background", title="The sinking", text="The monks rang the bell as the abbey sank."),
        RefereeSection(kind="running", title="Running the cellars", text="Kobolds and goblins fight over the bell."),
    ),
    roster=(
        RosterEntry(
            id="mudfoots",
            name="The Mudfoot kobolds",
            kind="faction",
            referee_notes="They worship the bell and ring it at night. They know the goblins' lair.",
        ),
    ),
    town=TownSpec(
        name="Marshend",
        description="A village of stilt houses at the edge of the marsh.",
        referee_notes="The headman rang the bell himself as a boy, and he knows the abbey's way in.",
        travel_turns={"abbey": 3},
    ),
    dungeons=(abbey,),
)
validate_adventure(adventure, load_monsters(), load_equipment())

creation = RngStreams(master_seed=3).get(CHARACTER_CREATION_STREAM)
hero = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=creation)
session = GameSession.new(Party(members=[hero.character]), adventure, seed=3)
events = list(session.execute(EnterDungeon(dungeon_id="abbey")).events)
events += session.execute(MoveParty(direction=Direction.EAST)).events

# The players' text for each place the party has reached.
view = session.view(Visibility.PLAYER)
print(view.dungeons[0].description)
# A bell tower leans out of the marsh, its door half under water.
level = view.explored[0]
print(level.name, "|", level.description)
# The flooded cellars | Black water covers the flagstones, and the air smells of rust and mud.
print(level.areas[0].description)
# A great bronze bell lies on its side in knee-deep water. Scratches cover its lip.
print(level.features[0].description)
# A rotten sack wedged under the bell's rim.

# The referee's text is in the adventure document that the referee view contains.
document = session.view(Visibility.REFEREE).adventure
print(document.dungeons[0].levels[0].referee_notes)
# Every room is flooded to the knee. Movement is halved, and a dropped item is lost.
print([section.title for section in document.referee_sections])
# ['The sinking', 'Running the cellars']
print(document.roster[0].name)
# The Mudfoot kobolds

# None of the referee's text or the narrator's guidance is in the player view or in any event.
referee_text = [
    adventure.town.referee_notes,
    abbey.referee_notes,
    cellars.referee_notes,
    cellars.guidance,
    bell_chamber.referee_notes,
    bell_chamber.features[0].referee_notes,
    *(section.text for section in adventure.referee_sections),
    *(entry.referee_notes for entry in adventure.roster),
]
player_json = view.model_dump_json()
events_json = "".join(event.model_dump_json() for event in events)
assert not any(text in player_json or text in events_json for text in referee_text)
```

A [`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent] identifies the place by ids and names alone. On an area entry it has the area's id, the area's `name` in `area_name`, the level number, and the dungeon's id. On a level or dungeon entry it has the dungeon's id and the dungeon's `name` in `display_name`, with the level number, but never the level's `name`. On a town entry it has the town's `name`. It never contains a `description` or `referee_notes`. To show a room's read-aloud text when the party walks in, read it from the player view that you build after the command.

## Change a description as the adventure changes

A room, a feature, a keyed encounter, and the town read the same every time unless you give them variants. A referee describes a room as it is now, so write a variant for each state the players can find it in. Each of [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec], [`FeatureSpec`][osrlib.crawl.dungeon.FeatureSpec], [`KeyedEncounter`][osrlib.crawl.dungeon.KeyedEncounter], and [`TownSpec`][osrlib.crawl.adventure.TownSpec] has a `description_when`, a tuple of [`DescriptionVariant`][osrlib.crawl.dungeon.DescriptionVariant]s, each with a `condition` and a `text`. The condition is any [`ConditionSpec`][osrlib.crawl.gates.ConditionSpec] that a gate takes: a flag, an item the party carries, an effect, the time of day, a trap's state, or whether an area's monsters are calm, present, or gone. A [`TrapStateCondition`][osrlib.crawl.gates.TrapStateCondition] with `state="sprung"` makes a room read as one with an open pit from the moment the party falls in, with no trigger. It reads what the party knows of the trap, so a variant never gives away a trap nobody has met.

The players read the `text` of the first variant, in the order you write them, whose condition holds when the view is built. When none holds, they read `description`. A variant replaces the description whole, and two variants never combine, so write each one as the complete text for its state. To make one state win over another, put it first.

A treasure cache has a second field, [`description_emptied`][osrlib.crawl.dungeon.FeatureSpec.description_emptied], for the moment the party has emptied it. A non-empty `description_emptied` is the whole description of an emptied cache, in place of `description` and of every variant. It needs no flag, because the session already knows that the cache is empty. A feature of any other kind is refused with a `ValueError` if it sets `description_emptied`.

The rules for a variant, from the models, from `validate_adventure`, and from how to write one:

- A variant's `text` can't be empty.
- A `has_item` condition can't set `consumes=True`, because reading a description is not an attempt and there is nothing to charge. The model refuses it, as it refuses one in a trigger's conditions.
- [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports a `has_item` condition whose item is in neither catalog, with the place of the variant, as it does for a keyed encounter's `requires`. It doesn't check flag keys.
- A variant is player text, so it follows the rules of `description`: write what the players see, and keep what the referee alone knows in `referee_notes`. The condition never reaches a player view or an event.

The session reads the conditions when it builds a view. The read draws no dice, spends no time, and changes nothing. A view shows the text that is current when the view is built, so build a new view after each command. An event records the moment it was emitted and never contains the description of a room, a feature, or the town. An open encounter is the exception: its text is chosen as it opens, and the `EncounterStartedEvent` and the view show that text until it ends. The referee view's copy of the adventure shows `description`, `description_when`, and `description_emptied` as you wrote them.

In this adventure, the guardroom's description changes when a flag says the guards fled, and the strongbox's changes when the party empties it. Each `print` shows what the players read in a view built at that moment:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.events import Visibility
from osrlib.core.items import Coins
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import EnterDungeon, MoveParty, SetFlag, TakeTreasure
from osrlib.crawl.dungeon import (
    AreaSpec,
    DescriptionVariant,
    Direction,
    DungeonSpec,
    Edge,
    EdgeKind,
    FeatureSpec,
    LevelSpec,
    WanderingSpec,
)
from osrlib.crawl.gates import FlagEqualsCondition
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.data import load_equipment, load_monsters

# The guardroom reads one way until the guards flee, and another after. The strongbox reads as a locked box
# until the party empties it, and then as an open one. Each variant is a complete description, not an addition.
guardroom = AreaSpec(
    id="guardroom",
    name="The guardroom",
    description="Four guards sit at a table, dicing. A brazier glows in the corner.",
    description_when=(
        DescriptionVariant(
            condition=FlagEqualsCondition(key="guards", value="fled"),
            text="Four stools lie overturned beside a cold brazier.",
        ),
    ),
    cells=((1, 0),),
    features=(
        FeatureSpec(
            id="strongbox",
            kind="treasure_cache",
            description="An iron strongbox stands under the table, its lid shut.",
            description_emptied="An iron strongbox stands under the table, its lid thrown back.",
            coins=Coins(gp=40),
        ),
    ),
)
level = LevelSpec(
    number=1,
    width=2,
    height=1,
    entrance=(0, 0),
    edges={"1,0:west": Edge(kind=EdgeKind.OPEN)},
    areas=(guardroom,),
    wandering=WanderingSpec(chance_in_six=0),
)
adventure = Adventure(
    name="The Sacked Gatehouse",
    town=TownSpec(name="Startingdale", travel_turns={"gatehouse": 1}),
    dungeons=(DungeonSpec(id="gatehouse", name="The Gatehouse", levels=(level,)),),
)
validate_adventure(adventure, load_monsters(), load_equipment())

rng = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
hero = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=rng)
session = GameSession.new(Party(members=[hero.character]), adventure, seed=7)
assert session.execute(EnterDungeon(dungeon_id="gatehouse")).accepted
assert session.execute(MoveParty(direction=Direction.EAST)).accepted


def read_room() -> tuple[str, str]:
    """The room's text and the strongbox's text, as the players read them in a view built now."""
    (explored,) = session.view(Visibility.PLAYER).explored
    return explored.areas[0].description, explored.features[0].description


# Before the guards flee, the players read the plain descriptions.
print(*read_room(), sep="\n")
# Four guards sit at a table, dicing. A brazier glows in the corner.
# An iron strongbox stands under the table, its lid shut.

# The referee, or a trigger, sets the flag. No other command runs, and the next view reads differently.
assert session.execute(SetFlag(key="guards", value="fled")).accepted
print(*read_room(), sep="\n")
# Four stools lie overturned beside a cold brazier.
# An iron strongbox stands under the table, its lid shut.

# The party empties the strongbox, and its text is description_emptied.
(explored,) = session.view(Visibility.PLAYER).explored
assert session.execute(TakeTreasure(feature_id=explored.features[0].id)).accepted
print(*read_room(), sep="\n")
# Four stools lie overturned beside a cold brazier.
# An iron strongbox stands under the table, its lid thrown back.

# The referee view's copy of the adventure shows each field as written.
document = session.view(Visibility.REFEREE).adventure
print(document.dungeons[0].levels[0].areas[0].description)
# Four guards sit at a table, dicing. A brazier glows in the corner.
```

The player view's [`EnteredAreaView.description`][osrlib.crawl.views.EnteredAreaView.description], [`MapFeatureView.description`][osrlib.crawl.views.MapFeatureView.description], and [`PlayerView.town_description`][osrlib.crawl.views.PlayerView.town_description] carry the current text. A flag that a [`TriggerSpec`][osrlib.crawl.triggers.TriggerSpec] sets with a [`SetFlag`][osrlib.crawl.commands.SetFlag] consequence changes them the same way, as [Gates, triggers, and quests](gates-triggers-quests.md#scripting-the-dungeon-with-triggers) describes.

## A wandering table on any die

The built-in wandering monster tables are rolled on a d20, with one row for each result. A printed module often rolls its own table on another die, such as a d6, 2d6, or d100, with rows that cover ranges like "5-9". Enter the table as printed:

- Set [`EncounterTable.dice`][osrlib.core.tables.EncounterTable.dice] to the module's dice expression, such as `"2d6"`. The default is `"1d20"`.
- Give each row the lowest total it covers in `roll` and the highest in [`EncounterTableRow.roll_max`][osrlib.core.tables.EncounterTableRow.roll_max]. Leave `roll_max` as `None` for a row that covers one total.

The session's wandering check rolls the level's table on the wandering stream with [`roll_encounter_row`][osrlib.core.tables.roll_encounter_row], which rolls the table's dice on the stream it's given and returns the row that covers the total. [`stock_area`][osrlib.crawl.stocking.stock_area] and [`stock_level`][osrlib.crawl.stocking.stock_level] roll a table the same way. To look up a total you rolled yourself, call [`EncounterTable.row_for_roll`][osrlib.core.tables.EncounterTable.row_for_roll]. A row covers a range, so `rows[roll - 1]` finds the row for a roll only on a table of single rows that starts at 1, like the built-in tables.

```python
from pydantic import ValidationError

from osrlib.core.rng import RngStreams
from osrlib.core.tables import EncounterTable, EncounterTableRow, MonsterEncounterEntry, roll_encounter_row


def row(low: int, high: int | None, name: str, monster_id: str, count: str | int) -> EncounterTableRow:
    """One printed row: the totals it covers, what appears, and how many."""
    entry = MonsterEncounterEntry(kind="monster", monster_ids=(monster_id,))
    if isinstance(count, int):
        return EncounterTableRow(roll=low, roll_max=high, name=name, entry=entry, count_fixed=count)
    return EncounterTableRow(roll=low, roll_max=high, name=name, entry=entry, count_dice=count)


# "Wandering monsters (roll 2d6): 2-4 giant rats, 5-9 kobolds, 10-11 goblins, 12 a ghoul."
cellar_table = EncounterTable(
    id="cellars",
    label="The flooded cellars",
    min_level=1,
    max_level=1,
    dice="2d6",
    rows=(
        row(2, 4, "Giant rats", "giant_rat", "2d4"),
        row(5, 9, "Kobolds", "kobold", "1d6"),
        row(10, 11, "Goblins", "goblin", "1d4"),
        row(12, None, "Ghoul", "ghoul", 1),
    ),
)

# Look up a total you rolled yourself.
print(cellar_table.row_for_roll(7).name, cellar_table.row_for_roll(12).name)
# Kobolds Ghoul

# Or roll the table's dice on a stream and take the row in one call.
stream = RngStreams(master_seed=8).get("wandering")
print([roll_encounter_row(cellar_table, stream).name for _ in range(5)])
# ['Kobolds', 'Kobolds', 'Kobolds', 'Ghoul', 'Kobolds']

# A table that leaves a total uncovered is refused when you build it.
try:
    EncounterTable(id="gap", label="Gap", min_level=1, dice="2d6", rows=cellar_table.rows[1:])
except ValidationError as error:
    refusal = error.errors()[0]["msg"]
print(refusal)
# Value error, table 'gap' rows must cover 2d6 totals 2-12 in order, but no row covers 2

# A total the dice can't roll has no row.
try:
    cellar_table.row_for_roll(1)
except ValueError as error:
    refusal = str(error)
print(refusal)
# table 'cellars' is rolled on 2d6, which can't roll 1
```

The model refuses a table it can't roll:

- The dice expression has no modifier and no multiplier, such as `+1` or `×10`, and its highest total is 100 or less. Each die is one of the sizes in [`ALLOWED_SIDES`][osrlib.core.dice.ALLOWED_SIDES], so `"1d7"` is refused.
- The rows are in order of `roll` and cover every total the dice can roll exactly once, from the lowest, which is the number of dice, to the highest, with no gap and no overlap.
- A row's `roll` and `roll_max` are from 1 to 100, and `roll_max` isn't below `roll`.
- A row creates at most 100 monsters: its `count_fixed` is from 1 to 100, and its `count_dice` can't roll more than 100.

[`validate_adventure`][osrlib.crawl.adventure.validate_adventure] also checks that every row's monster ids are in the built-in catalog or in `Adventure.monsters`.

`roll_encounter_row` draws once from the stream for each die, so a 2d6 table makes two draws and a table on the default `"1d20"` makes one.

A table that you give to `WanderingSpec.table` is stored as a [`WanderingTable`][osrlib.crawl.dungeon.WanderingTable], so a module whose creature can be killed, such as the ogre from room 12, can set a [`requires`][osrlib.crawl.dungeon.WanderingRow.requires] condition on its row. [Take a creature off the wandering table](authoring-custom-content.md#take-a-creature-off-the-wandering-table) shows how, and what a check does when the row is absent.

## Content packs

A [`ContentPackEntry`][osrlib.crawl.content_pack.ContentPackEntry] is one room's content without its cells, for moving a finished room from one adventure to another. It has the content fields of an [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec], each with the same name and type: `name`, `description`, `description_when`, `referee_notes`, `encounter`, `trap`, `treasure`, and `features`. The room's readers are the same as on an area: the players read `description`, and only the referee reads `referee_notes`.

osrlib has no function that applies a pack. A tool that applies one picks an area the target adventure already has and copies the entry's fields onto it by name, the referee's notes included:

```python
from osrlib.crawl.content_pack import ContentPackEntry
from osrlib.crawl.dungeon import AreaSpec

entry = ContentPackEntry(
    id="fallen-bell",
    name="The fallen bell",
    description="A great bronze bell lies on its side in knee-deep water.",
    referee_notes="The bell rope is coiled inside the bell.",
)
target = AreaSpec(id="12", cells=((4, 2), (5, 2)))

# Every field the entry and the area share, except the entry's own id.
content_fields = (ContentPackEntry.model_fields.keys() & AreaSpec.model_fields.keys()) - {"id"}
filled = AreaSpec.model_validate({**target.model_dump(), **entry.model_dump(include=content_fields)})
print(filled.id, filled.cells, filled.referee_notes)
# 12 ((4, 2), (5, 2)) The bell rope is coiled inside the bell.
```

## Where next

- [Building an adventure](../getting-started/building-an-adventure.md) - laying out the grid, the keyed areas, and the levels that this text belongs to.
- [Carrying a party between adventures](carrying-a-party.md) - distinguishing items from different adventures by ID.
- [Views and visibility](views-and-visibility.md) - everything the player view shows and what it leaves out.
- [LLM referees](../front-ends/llm-referees.md) - giving a narrator the referee's text and its guidance.
- [Authoring custom classes, spells, monsters, and items](authoring-custom-content.md) - the new monsters and items a module brings.

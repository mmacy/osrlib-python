# Phase 19 plan: module text

Phase 19 of [the osrlib spec](spec.md) gives the adventure document a place for each kind of text a printed module contains, and a wandering table on any die. The maintainer approved the design on 2026-12-04, with the `referee_sections` list and the wandering table change both in. The release is 2.22.0. The scope is osrlib alone. bxapi, bxvtt, osr-forge, osr-editor, and osr-web adopt the fields in their own work, and their current usage is evidence here, never a constraint.

## Goal

An osrlib adventure document can hold the text a printed old-school module contains, and each piece of that text says who reads it. Today the document has a place for what the players read and almost no place for what the referee reads, so authors and converters fold referee text into fields the players see, or into fields meant for something else.

## Evidence

The maintainer's adventure guide, a survey kept outside this repository, measured 212 old-school adventures and read 30 of them by hand. These are the conventions the document can't hold today:

| Convention in print | Share | Where it goes today |
| --- | --- | --- |
| A key's description for the referee | 72% of 140 sampled keys | `AreaSpec.description`, which the players read. Read-aloud text, in 42% of keys, goes to the same field. |
| Background or history | 24 of 30 | Nowhere. osr-forge mines it for hooks and drops the rest. |
| Notes on running the adventure | 21 of 30 | Nowhere. |
| A summary of the adventure or the site | 20 of 30 | `Adventure.description`, which the players read. |
| A block on what a whole site shares | 13 of 30 | `LevelSpec.guidance`, which is meant for instructions to a narrating model. |
| Parts or levels with their own introduction | 12 of 30 | Nowhere. `DungeonSpec` has a name only, and `LevelSpec` has no name. |
| A roster of NPCs, factions, or opposing groups | 11 of 30 | Nowhere. |
| A section on the journey to the site | 11 of 30 | Nowhere. |
| A section on what happens afterwards | 10 of 30 | Nowhere. |
| A wandering table on a die other than d20 | 16 of the 16 tables that print a die | `EncounterTable` takes exactly 20 rows for a d20. |

The consumers show the same gaps:

- Both of bxvtt's sample adventures describe their factions and NPCs in a level's `guidance`. The Drowned Bell's level 1 guidance says who the Red Thumb goblins and the Drain Folk kobolds are, what each wants, and what the kobolds know.
- bxvtt's adventure tools take a wandering table as ranges, expand it into 20 single d20 rows, and refuse a table that doesn't cover 1 to 20.
- osr-forge issue 144 says "osrlib has no referee-only field on an area, so that case needs a decision in osrlib before osr-forge can split the text."

## Design rules

1. **A convention gets a field when the evidence clears a bar.** The bar is a third of the 30 adventures read by hand, a third of the sampled keys, or a need that a consumer has already recorded. With 30 adventures a share can be off by 18 points, so the bar is a rule of thumb, and "Left out" below lists what fell under it.
2. **Each text field is written for one reader.** `description` is text the players read as written. `referee_notes` is text only the referee reads. `guidance` stays what it is: instructions to a narrating model. A front end never has to guess.
3. **Every place has the same three fields.** A dungeon, a level, an area, and the town each have a `name`, a `description`, and `referee_notes`.
4. **The text is inert.** osrlib never reads it. No event includes it, no rule depends on it, and no draw moves. The wandering table change is the one exception, and it has its own section.
5. **Everything is additive.** Every new field has a default, an existing document loads unchanged, and `SCHEMA_VERSION` stays 4. The release is 2.22.0.
6. **Referee text never reaches a player.** A new player-read field is added to the player view, because a client on the wire has no adventure document. A referee-only field is in the document alone, which the referee view already includes.

## New fields

### Places

| Field | Reader | Holds |
| --- | --- | --- |
| `AreaSpec.referee_notes: str = ""` | Referee | What the key tells the referee about the room. |
| `ContentPackEntry.referee_notes: str = ""` | Referee | The same, for a pack entry. osrlib has no function that applies a pack, so a tool that applies one copies the field to the area with the entry's other content fields. |
| `LevelSpec.name: str = ""` | Players | The level's name, like "The Catacombs". |
| `LevelSpec.description: str = ""` | Players | Text to show when the party first arrives on the level. |
| `LevelSpec.referee_notes: str = ""` | Referee | The level's introduction, and what its rooms share: walls, ceilings, doors, hazards. |
| `DungeonSpec.description: str = ""` | Players | Text to show when the party arrives at the dungeon. |
| `DungeonSpec.referee_notes: str = ""` | Referee | The dungeon's introduction, and what its levels share. |
| `TownSpec.referee_notes: str = ""` | Referee | What the referee reads about the town. |

The docstring of `AreaSpec.description` changes to say that it is the room's read-aloud text and that the referee's text belongs in `referee_notes`. The docstring of `LevelSpec.guidance` changes to point module text at `referee_notes`. Neither field changes its behavior.

### Referee sections on the adventure

A printed module opens and closes with headed sections for the referee, and the guide found no settled order for them. The document stores them as a list in the author's order.

```python
class RefereeSection(_Model):
    kind: Literal["background", "synopsis", "running", "approach", "aftermath", "other"] = "other"
    title: str = ""
    text: str = Field(min_length=1)

class Adventure(_Model):
    referee_sections: tuple[RefereeSection, ...] = ()
```

The kinds are the sections the guide measured at or over the bar: background (24 of 30), running notes (21), synopsis (20), approach (11), and aftermath (10). Scaling advice (6 of 30) is a `running` section. `other` holds any headed section that fits none of them, so a converter never drops one or forces it into the wrong field. Two sections can share a kind. Hooks keep their own field.

A list holds a referee's guide of any number of headed parts, in order, where four named strings would not.

### Roster

```python
class RosterEntry(_Model):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    kind: Literal["npc", "faction"] = "npc"
    referee_notes: str = ""

class Adventure(_Model):
    roster: tuple[RosterEntry, ...] = ()
```

The whole roster is referee-only. `referee_notes` says who the entry is, what it wants, and what it knows. Entry ids are unique within the roster, and the model refuses a repeat the way `Adventure` refuses a repeated dungeon id. Nothing else in the document refers to a roster entry yet. A link from an entry to a monster template, or from a quest's speaker to an entry, can be added later without breaking a document.

### Wandering tables on any die

This is the one change that touches a rule.

- `EncounterTable.dice: str = "1d20"`. A dice expression with no modifier and no multiplier whose highest total is 100 or less, like `"1d6"`, `"2d6"`, or `"1d100"`.
- `EncounterTableRow.roll_max: int | None = None`. The highest total the row covers. `None` means the row covers `roll` alone. The upper bound of `roll` rises from 20 to 100.
- The table's rows have to be in order and cover every total its dice can roll, with no gap and no overlap. A table with the default dice and 20 single rows passes exactly as it does today.
- `EncounterTable.row_for_roll(roll)` returns the row for a roll. The docstrings that say "take `rows[roll - 1]`" change to name it.
- `roll_encounter_row(table, stream)` rolls the table's dice and returns the row with `row_for_roll`. The session's wandering check, `stock_area`, and `stock_level` call it on the stream they use today. A `1d20` table draws one `randbelow(20)`, as it does today, so no golden file changes. A test proves that with a fixed seed.
- The built-in tables don't change.

A printed table's check frequency in hours or days already converts to `interval_turns`. Checks by distance or by area entered (2 of 20) stay out.

## Views

- `ExploredLevelView.name` and `ExploredLevelView.description`, from the level, for every level on the party's map.
- `DungeonNameView.description`, from the dungeon, for every dungeon the party has entered.
- No referee-only field is added to any player view or event. A test builds a player view of an adventure with every new referee field set and asserts that none of the text appears in its JSON.

## Validation

- `validate_adventure` needs no new reference checks, because the new text refers to nothing.
- `find_unknown_fields` reads the models, so it knows the new fields without a change. A test confirms it.
- The wandering table's rows are checked by the model, and `validate_adventure` still checks that every row's monster ids resolve.

## Left out

| Convention | Share | Why |
| --- | --- | --- |
| A rumour table | 1 of 30 | Rare. `hooks` holds rumours today. |
| A players' introduction | 8 of 30 | Under the bar. `Adventure.description` holds it. |
| Lists of what an NPC knows | 8 of 30 | Under the bar. A roster entry's `referee_notes` holds it. |
| A printed key label, like "A1" | 78% of 205 | `AreaSpec.id` holds it. A separate label is worth a look when osr-forge moves to osrlib 2.x, because forge turns the label into the id and loses its spelling. |
| Handouts | 10 of 30 | Most are images, and the document has no assets. A trigger's journal line gives the players a text handout today. |
| New magic items | 8 of 30 | They need rules, not a text field. |
| Pregenerated characters, treasure totals, a series note | 4 of 30 each | Rare. |
| A table of contents, a notation key, an index | | Apparatus of a printed book. |

## Chunks

The phase is built as two code chunks in parallel and a docs chunk after them. Everything is additive within `SCHEMA_VERSION` 4, and the release is 2.22.0.

- **Module text** (branch `module-text`): the place fields, `RefereeSection`, `RosterEntry`, the view fields, their tests and docstrings, the `docs/spec.md` changes for the whole phase, this record as `docs/phase-19-plan.md`, and the changelog bullets.
- **Encounter table dice** (branch `encounter-table-dice`): the wandering table change, the regenerated `encounter_tables.json`, its tests and docstrings, and its changelog bullet.
- **Guide** (branch `module-text-guide`, after both merge): a guide page that maps each part of a printed module to its field and its reader, and the getting-started tutorial, the views guide, and the LLM referee page brought up to date.

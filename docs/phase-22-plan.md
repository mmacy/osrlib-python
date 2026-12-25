# Phase 22 plan: campaigns

**Status: design. Nothing here is built yet.** [Decided](#decided) lists the rulings the maintainer made on 2026-12-24. The rest is the design that follows from them, and it had two rounds of critical review.

This design lets one party play through a series of adventures, and later travel overland between them on a hex map. It covers the maintainer's three steps: separate party state from adventure state in `GameSession`, then campaigns with no map, then the setting and overland travel. The first two steps are complete enough to plan from. The third is a sketch that shows what the first two must leave room for.

The code was read at `c375ca83` (2.38.0). [What was tested](#what-was-tested) says which claims were run and which were only reasoned out.

## The design in brief

- **A session is built from separate pieces of state.** `PartyState` goes where the party goes. `SettingState` holds what towns remember. `AdventureState` holds what play has changed in one adventure. `GameSession` holds one of each, plus what belongs to the run itself, such as its seed, its mode, and its logs.
- **The attributes games read today stay.** `session.flags`, `session.clock`, `session.monsters`, and the rest become properties that read and write the state objects.
- **There's one clock and one set of id counters, and the party carries both.** Days, durations, and ids continue from one adventure to the next. Time passes only where the party is.
- **An adventure is won where its author says.** By default that's when the party is back in town after the concluding quest. An author can say instead that completing the quest wins it, wherever the party stands. Either way, winning settles the trip and pays its experience. Adventures written before 3.0 keep winning where they win now.
- **A total party kill ends the campaign,** unless another of its characters is away in town and can carry on. A fallen party itself goes on only if somebody who fell is brought back. Newcomers can't take over from it.
- **`Campaign` is a document above a series of sessions.** It opens a session on an adventure, takes the state back when the session ends, and never rolls dice, moves the clock, or runs commands. All play happens inside a `GameSession`.
- **Authored content gets a qualified name when it leaves its adventure.** A `silver-key` from the adventure `mines` becomes `@mines/silver-key` elsewhere, so it can't open another adventure's gate by accident. It gets its own name back when the party returns.
- **It ships as 3.0 with schema 6.** The save becomes three nested blocks and the run, and older saves migrate.

## Decided

- **A campaign is one party** going through several prepared adventures. Its members can all change over time. `GameSession` keeps its name, and a game can still start from a party and an adventure with no campaign.
- **The setting is its own optional document.** Towns stay on its map after their adventure ends, and the campaign remembers what changed in them.
- **The author says where an adventure is won.** Back in town is the default for a new adventure. A published one keeps ending where it does now, and pays the experience for its last trip.
- **A total party kill ends the campaign,** and new characters start a new one at 1st level. They can't take over a fallen party, in a campaign or in a single adventure. Bringing back somebody who fell is the only rescue.
- **A character who was away in town can carry on** when everybody else dies. What the dead carried is lost, except for what an unfinished adventure still needs.
- **The order of work** is to separate the party's state from the adventure's, then campaigns with no map, then the setting and overland travel. The first step can be a major version.

## Words

| Word | Meaning here |
| --- | --- |
| Session | One evening at the table. |
| `GameSession` | One party's run through one adventure. Players may take several evenings over it. |
| Run | One entry in a campaign's history: a `GameSession` that was opened and then closed. |
| Expedition, or trip | One trip from town to a dungeon or other location and back. |
| Campaign | One party going through several adventures in a setting. Its members can all change over time. |
| Setting | The world the adventures take place in. It's an optional document of its own, and arrives in step 3. |
| Key | The short name a campaign knows an adventure by, such as `mines`. |
| Hand-off | Splitting an ended session into the state the party takes and the state that stays. |

## The shape

```text
Campaign                        prepared content            what play has changed
├── id, ruleset
├── party_state  ─────────────  Party                       PartyState
├── setting      ─────────────  Setting (step 3)            SettingState
│                                                             └── towns: {key: TownState}
├── adventures
│   ├── "mines"  ─────────────  Adventure                   AdventureState
│   └── "tomb"   ─────────────  Adventure                   not played yet
└── runs                        run 1: mines, left on day 9
                                run 2: tomb, open

GameSession                     one Adventure (and, in step 3, the Setting)
├── party_state, setting_state, adventure_state
└── the run: seed, streams, ruleset, mode, encounter, battle, held commands, logs, opening
```

Prepared content is frozen, as it is today, and state sits beside it. A game that has no campaign uses the same `GameSession` with the same blocks. It starts from a party and an adventure, and nothing else is required.

### What each block holds

Every field of today's save has exactly one place:

| Block | Fields | Why they belong together |
| --- | --- | --- |
| `PartyState` | `party`, `clock`, `start_hour`, `allocator`, `ledger`, `player_effect_ids`, `death_records`, `deprivation`, `reputation`, `turns_since_rest`, `sleep_count`, `last_prepared_sleep`, `provisions_day`, `expedition`, `fallen`, `needed`, `items`, `spells` | They describe the people, or they count time, which passes where the people are. |
| `Expedition` | `members`, `treasure_snapshot_cp`, `treasure_baselines_cp`, `wages_cp`, `defeated_monsters` | They exist only during a trip. `party_state.expedition` is `None` at any other time. |
| `SettingState` | `towns`, a mapping from a key to its `TownState` | Towns outlast adventures. Step 3 adds explored hexes and anything else the world remembers. |
| `TownState` | `applicants`, `ill_will`, `departed_candidates`, `recruit`, `items`, `spells` | The SRD ties an applicant's ill will to "the same settlement or area", not to an employer. |
| `AdventureState` | `key`, `opened_round`, `marked_round`, `left_round`, `concluded_by`, `concluded_round`, `won_round`, `dungeon`, `monsters`, `npcs`, `flags`, `flag_rounds`, `fired_triggers`, `quests`, `journal`, `joined_characters`, `listener_state`, `alerted_areas`, `heard_areas`, `odometer_thirds`, `wandering_counter`, `noise_since_check`, `parked_effects` and their player ids, `items`, `spells` | They refer to this adventure's content, or to its places. |
| The run | `master_seed`, `streams`, `ruleset`, `player_handle_key`, `mode`, `encounter`, `battle`, `held_commands`, `command_log`, `event_log`, `opening` | They describe this playthrough and never go to the next one. |

Some of these fields move or are new, and each needs a reason:

- **`items` and `spells`** are definitions of authored content that came from another adventure. Each of the three states carries the ones it uses, so each is complete by itself.
- **`fallen`** names the members the party had when nobody was left standing. See [When everybody falls](#when-everybody-falls).
- **`Expedition.members`** names everyone who has been on the trip, because only they share what it earned.
- **`needed`** lists, for each adventure that hasn't been won, the authored items it still depends on. See [What an unfinished adventure still needs](#what-an-unfinished-adventure-still-needs).
- **`reputation` leaves `HiringState`.** A bad reputation belongs to the employer and follows them to the next town. Applicants and ill will belong to the town. `session.hiring` and `RefereeView.hiring` still show the two together.
- **`start_hour` moves to the party.** The hour of the day is worked out from the round and the hour at round 0. Reading that hour from the current adventure would make the time jump when a new adventure opens. `Adventure.start_hour` sets it when the clock starts, and is ignored after that. The hours of dawn and dusk stay with the adventure.
- **`appears_as` goes on `CompanionRecord`.** A companion can be shown to players under a false class. The view looks that up through the current adventure's characters, so in the next adventure it would show the true one. Joining copies the disguise onto the record.
- **The rounds in `AdventureState`** anchor its time. They're explained under [Returning to an adventure](#returning-to-an-adventure).

### Rules that hold throughout

1. **Time runs only where the party is.** Nothing outside a session moves the clock.
2. **One number line for the whole campaign.** Rounds are absolute, so the days since a death keep counting for *raise dead* in the next adventure, and a curse with 20 days left still has 20.
3. **Ids are never reused.** The counters go with the party, so `character-0005`, `valuable-0012`, and `effect-0031` each mean one thing for the life of the campaign.
4. **Randomness belongs to a run.** Each session gets its own seed from the game. No seed, stream position, or handle key is part of any state that is handed on.
5. **A trip is open whenever the party is in a dungeon.** So what it finds and defeats there is always counted.
6. **A state document is complete by itself.** It contains a definition of every authored item or spell it mentions that isn't in the built-in catalogs or its own adventure.

## Step 1: a session made of states

### In memory

`PartyState`, `Expedition`, `SettingState`, `TownState`, and `AdventureState` are pydantic models in a new module, `osrlib/crawl/states.py`. The small records they use, such as `DeathRecord` and `QuestState`, move there with them, and `osrlib.crawl.session` keeps exporting the old names.

`GameSession` holds the three states and forwards today's attributes to them. One table in `session.py` declares every forward, so a field is defined in its block and named once more in that table. Today a new field has to be added by hand in four places.

Because the parts of a trip live in one optional record, some impossible states can't be written any more. For example, wages can't be counted when no trip is open, which `load_game` has to check for today.

**`session.hiring` becomes a read-only view,** because it now joins two blocks. An assignment to it, or a change to one of its lists, raises an error rather than being lost. That breaks a game that edits it, so nothing in this step ships before 3.0.

A test compares `vars(session)` with the forwards, the run's fields, and a short list of named scratch fields. A new attribute that belongs to none of them fails the test, so nobody can add state that a save or a hand-off forgets.

### In a save

The payload becomes the three blocks and the run:

```json
{
  "party_state": {"party": {}, "clock": {"rounds": 420}, "start_hour": 8, "expedition": null},
  "setting_state": {"towns": {"mines": {"ill_will": true}}},
  "adventure_state": {"key": "mines", "opened_round": 0, "dungeon": {}, "flags": {}},
  "adventure": {},
  "run": {"master_seed": 7, "ruleset": {}, "mode": "town", "command_log": [], "opening": {}}
}
```

`load_game` validates each block with the same model and the same checks that a document holding only that block uses, so a party that arrives alone is checked exactly as strictly as one inside a save. The checks that look across blocks, such as the id counters, stay in `load_game`.

`RefereeView` and `PlayerView` keep their current flat fields. `RefereeView` promises today that its dump is the save payload without the secrets, and that promise ends, because a view is for reading and a save is for storing.

### Migrating a schema 5 save

`migrate_5_to_6` works on the JSON, like the steps before it. It sorts the flat fields into the blocks and works out what a schema 5 save doesn't say:

- **Treasure baselines.** A schema 5 save leaves out each member's baseline when a load can work it out. The migration writes them all.
- **A missing trip.** A referee's `PlaceParty` could put a party in a dungeon with no trip open. The migration opens one that starts from what the party carries now, so nothing is awarded for the past and new treasure counts.
- **Rounds.** `opened_round` is 0 and `marked_round` is the save's own round, as are `concluded_round` and `won_round` for a save in `victory`. Such a save stays won.
- **Disguises.** `appears_as` comes from the save's adventure, through `joined_characters`.
- **Where the adventure is won.** Each concluding quest in the save's adventure gets `wins_on="completion"`, as [Adventures from before 3.0](#adventures-from-before-30) explains.
- **Who was on the trip, and who fell.** The members of an open trip are the whole party, because an old save doesn't say who joined late. When nobody in the party stands and the save isn't in `victory`, `fallen` names everyone in it.

It also repairs identities. A party that came to a session with magic items kept their ids, while the session counted from 1 again, so an ordinary save can contain two things called `magic-item-0001`. The repair follows how the engine already reads such a save, so play goes on as it would have:

1. Raise each counter past every id in use.
2. Where two magic items or valuables share an id, the first keeps it, and each of the others gets a new id. First means first in the order the engine looks an id up: the members in marching order, then everything else, and within one member the item list, the worn armour, the shield, what's wielded, and the rings. The migration names those fields itself. It can't go by the order of the keys in the JSON, which means nothing.
3. A sword's light effect and a declaration in an open tactical round name an item together with the member who has it. When that member's item gets a new id, the reference changes with it.
4. Keep an effect id recorded on a worn item only when that effect is on the wearer, is of a kind that wearing an item attaches, and isn't already claimed by another item. Any other record is a leftover from an earlier session, and points at somebody else's effect.
5. Keep a condition or a modifier that names an effect only when the ledger has that effect, on that creature, and the effect grants it. Two members can name one effect, when one of them brought a blindness from an earlier session and the other was blinded in this one. Left alone, the first would stay blind for good, because the effect only ever ends for its target. A statue gets a new petrification of its own instead, so it stays a statue.

After this, every reference has one meaning, so no save has to be refused or barred from a hand-off for having duplicates. The events in an old log keep the ids they were written with.

Two tests cover the parts that are easy to get wrong. One migrates the same save with the keys of each inventory in a different order, and expects the same ids. The other migrates a save with two members on one effect, lets the effect run out, and expects neither to be blind, both in that session and after a hand-off.

A malformed save is refused with `ContentValidationError`, whichever step finds the problem.

### The opening

A save today doesn't contain the party it started with, so a replay needs that party from somewhere else. A session will keep its **opening**, taken once as JSON when the session is built: the party, setting, and adventure states, the key, the seed, the ruleset, a digest of the adventure, and, in a campaign, the campaign's id and the run's number.

- `replay_session(document)` rebuilds a session from a save. `replay_game` stays for logs kept without a save.
- A campaign recognizes its own session by its opening.
- A migrated save has no opening, and only `replay_game` can replay it.

It adds about the size of the party to a save, plus the adventure's state when the party is returning to an adventure. A replay is exact only for what the save knows. A game that registers its own monster action policy, or that changes a session directly, has to do the same again before it replays. Listeners don't run in a replay, as they don't today.

### Trips

A trip opens when the party enters a dungeon, by any route, and stays open until something settles it. Settling pays the experience for treasure and defeated monsters, makes the retainers' shares due, and clears the record. That code comes out of `_handle_travel_to_town` into one function that every caller uses.

| What settles a trip | When |
| --- | --- |
| Walking home | `TravelToTown`, as today. |
| `EndExpedition` | A new play command, legal in town while a trip is open. It means "we're home, and this trip is over." |
| `PlaceParty` with `ends_expedition=True` | A new field, false by default. An author uses it when a trigger or a reward brings the party home. |
| Winning where the party stands | See [Winning](#winning). |

**Being placed in town doesn't settle a trip by itself.** A referee can put a fallen party in town for *raise dead* and then put it back where it was, and it's one trip throughout, with nothing lost. Settling on arrival would pay a party whose members are all dead, which is to say nobody.

While a trip is open in town, `EnterDungeon` and `LeaveAdventure` are refused with `town.expedition.open`. The players answer with `EndExpedition`, and are paid. This fixes #1009, where the next `EnterDungeon` threw the open trip away. `PlayerView` gets a field that says a trip is open, so a game can offer the command.

`PlaceParty` from town into a dungeon opens a trip if none is open. Today it doesn't, and the treasure from such a trip earns nothing.

**Only those who were on the trip share in it.** `Expedition.members` starts with everyone in the party, and gains anyone who joins in the dungeon or goes back in with the others. Somebody recruited in town while the trip is open isn't on it. They get no experience from it, they don't make anyone's share smaller, and a retainer hired then is owed none of its treasure. A member who died on the trip and was brought back before it settled gets a share, as a survivor.

### Winning

A quest with `concludes_adventure` gets one more field that says when completing it wins the adventure:

| `wins_on` | The adventure is won |
| --- | --- |
| `"return"`, the default | When the concluding quest is complete, the party is in town, and no trip is open. |
| `"completion"` | The moment the concluding quest completes, wherever the party is. |

**With `"return"`, play goes on after the quest completes.** The party finishes the fight, loads the treasure, and walks home. The trip settles, and then the session goes to `victory`. A party that falls on the way home has lost: the quest stays complete, but nothing was won. The SRD awards experience to characters "who survive an adventure and return to safety".

**With `"completion"`, the author is saying that this place is safety.** The quest completes, and then four things happen in order:

1. An open encounter or battle ends, the way `EndEncounter` with the outcome `departed` ends it. Monsters already slain or routed are recorded and count toward the award, what the slain carried drops to the floor, the encounter costs its usual turn, and the survivors stay in their area. Today the fight is only thrown away, and those defeats with it.
2. If that turn leaves nobody standing, the party has fallen and nothing is won.
3. The trip settles where the party stands.
4. The session goes to `victory`.

The quest's rewards follow, so coin given as a reward isn't counted as treasure, just as when a quest completes on arriving in town.

No new way to name a place is needed, because the quest's own objectives already do that. An objective can wait for an area, a level, a dungeon, the town, a used feature, a defeated monster, a flag, or a span of time, and its conditions can ask for more, such as carrying the idol. "Reach the hermit's chapel with the idol" is an `AreaEnteredPattern` with a `HasItemCondition`, on a quest that wins on completion. When an author wants to pay for a deed in one place and win in another, the first quest's reward sets a flag that activates the concluding one.

`concluded_by` and `concluded_round` record the quest, and `won_round` the win. An adventure is won once. `AdventureCompletedEvent` moves to the moment of winning and is emitted once. When two quests conclude an adventure, the first to complete is the one recorded, unless a later one wins on completion before the party gets home.

`validate_adventure` refuses `wins_on="completion"` on a quest that doesn't conclude the adventure, because it would do nothing.

**An adventure with no way home** has two answers. The author can make it winnable on the spot, or bring the party back with a `PlaceParty` reward that has `ends_expedition` set. `review_adventure` gets a new finding for a concluding quest that wins on return when nothing can bring the party back to town.

**A return reward that comes due during a fight waits for the fight to end.** `PlaceParty` is refused in an encounter or a battle, and the quest may well complete in one, when the dragon falls and its guards don't. The engine already holds an authored `JoinParty` or `LeaveParty` until the encounter closes, with `HoldUntilEncounterEnds`. That command now takes a `PlaceParty` with `ends_expedition` as well, from a reward or a trigger. The party finishes the fight, and the command that closes the encounter carries it home, settles the trip, and wins. If the party falls first, the held placement is dropped, as every held command is. A `PlaceParty` without `ends_expedition` is still refused in a fight and dropped with a note, so no existing adventure plays differently.

### Adventures from before 3.0

**An adventure written before schema 6 keeps winning on completion, as it does today.** Its author wrote it for an engine that ended there. At least one real adventure depends on it, because its rewards would start a battle if play went on. One that ends in a place with no way back couldn't be won at all. What does change is that the last trip is paid, which #1004 reports as lost.

The document's schema number tells the two apart. `check_document` is the function applications already call to open an adventure document, so the upgrade goes there: for the kind `adventure` at schema 5 or earlier, it writes `wins_on="completion"` on each concluding quest of the payload it returns. A save's embedded adventure gets the same from `migrate_5_to_6`, through the same function. An application that reads adventures this way needs no change.

- `"return"` is the default for a quest built in Python or written in a schema 6 document that doesn't say.
- An editor that opens an old adventure and saves it writes the field out, so the adventure still wins where it did.
- A payload that's validated without its envelope has no schema number, so it's read as a new one. The upgrade guide has to say so.

### Ending a session

A session ends in one of three terminal modes:

| Mode | How it's reached | The trip |
| --- | --- | --- |
| `victory` | The adventure is won. | Settled. |
| `left`, which is new | `LeaveAdventure`, in town with no trip open. | None is open. |
| `game_over` | Nobody is left standing, or `LeaveAdventure` gives up on a rescue. | Lost, unless somebody who fell is brought back. |

`LeaveAdventure` is a play command with the party's order. It's logged, so a replay ends the same way, and it emits an event that players can see. It never refuses because of unpaid retainers: debts are on the retainers' records, go with them, and are settled in the next town before the party can set out.

A save from an earlier release can be in `victory` with its trip still open. Handing it off closes the trip with no award, because an award can roll hit points for a new level and a hand-off rolls nothing.

### When everybody falls

When nobody in the party is left standing, the session goes to `game_over` and `party_state.fallen` records who the members were. **The record is what makes a wipe stick.** It's part of the party's state, so it lasts through a placement, a save, and a hand-off. In step 1, only one thing clears it: somebody named in it stands again.

The rescue stays. From `game_over`, a referee or an authored trigger can place the party in town. There, *raise dead* or *stone to flesh* can bring somebody back, and newcomers can still join to help, because a magic-user who joins may be the one who casts the spell. Once a fallen member stands, the party goes on as before: it can end its trip and be paid, or be put back where it was.

Until then, the orders that would carry on are refused with `party.fallen`:

- `EnterDungeon` and `EndExpedition`.
- `PlaceParty` into a dungeon. A referee who wants to undo a wipe where it happened restores a member first, which `ClearMemberCondition` can do for a statue in `game_over`, or goes by way of town.

Nor can the adventure be won in the meantime. A concluding quest can still complete, but the win waits until somebody is brought back and the trip is settled. A `PlaceParty` with `ends_expedition` puts a fallen party in town and leaves its trip open. A newcomer who falls too doesn't change the record, and raising that newcomer doesn't clear it.

**`LeaveAdventure` gives up.** In town, with nobody brought back, it's accepted even though the trip is open. The session goes back to `game_over`, and the trip is lost. This is how a game ends a rescue that failed.

The rule is the same with or without a campaign. A `PartyState` with `fallen` set can't start another session. `PlayerView` gets a field that says the party has fallen, so a game can explain why these commands are refused.

### Handing off

`session.hand_off(key=None)` returns a `Handoff` with a `party_state`, a `setting_state`, and an `adventure_state`. It works on copies and leaves the session as it was. `check_hand_off` returns coded rejections, and `hand_off` raises `ValueError` when there are any:

| Code | Refused because |
| --- | --- |
| `session.hand_off.still_playing` | The session isn't in a terminal mode. |
| `session.hand_off.reserved_id` | The adventure has an authored id in the qualified form. Only a save from an earlier release can. |

It does four things.

**It takes the party out of the place.** The party may be standing in a dungeon, if the adventure was won there. In the adventure's state, its location becomes the town, and doors that were held open swing shut, as when a party walks out. No time passes. So a party that comes back always starts in that adventure's town.

**It separates the effects.** Effects on members stay in the party's ledger. Effects on monsters, doors, and cells go to `adventure_state.parked_effects`.

**It qualifies authored names,** and **it collects definitions.** The next two sections cover these.

### Names outside an adventure

An adventure's bundled items, bundled spells, authored valuables, and lasting modifiers have ids that are unique only inside that adventure. On the way out, each becomes `@<key>/<id>`. On the way back into the same adventure, it becomes the plain id again. This is a rename at the boundary, so no gate, command, or pile needs to know about it. A display name never changes.

**The form can't be forged.** A key matches `[a-z0-9][a-z0-9_-]{0,39}`, and a qualified name is `@`, a key, a slash, and an id. One function decides whether a name has that form, and everything uses it: the walk, the definitions, and `validate_adventure`, which refuses an authored id in it. An `@` alone means nothing. An author may call an item `@key`, and outside its adventure it's `@mines/@key`. A test hands off an adventure whose ids all start with `@`, and tries its key on another adventure's `@key` lock. A 3.0 engine still loads and plays an old save whose adventure has such an id, and refuses only to hand it off. The qualifier doesn't count toward the 200-character limit on ids, so a valid id stays valid outside its adventure.

**The rename has to reach every place a name can be,** and missing one is a silent bug. The places are data: one table lists each model and field that holds an authored name, and one walk applies it to any state. The table covers these:

- The ids of item and spell definitions, and names inside them: the weapon an ammunition is `fired_by`, and the effect kinds a spell gives or cures.
- Items on people and floors, a valuable's `authored_id`, and a magic item's base item.
- Spell books, memorized spells, and the spells on scrolls.
- Effect kinds, in the ledger and in a spell's parameters. A spell's effect has the spell's id as its kind, and a curse with the id `hex` has the kind `lasting_modifier:hex`, which becomes `lasting_modifier:@mines/hex`.

Effect kinds that the engine or a built-in spell uses, such as `silence`, mean the same everywhere and are never qualified. An adventure's own spell that makes silence makes the ordinary kind.

Two tests guard the table. One builds an adventure in which every authored id has the same unusual prefix, plays until each kind of content is in use, hands off, and searches the JSON for that prefix without a qualifier. The other lists every string field in the models a state can contain, and fails when a new one hasn't been marked as an authored name or as something else.

### Definitions that travel

Each state gets the definitions of the foreign content it uses, wherever that is: on a member, on an applicant, in a pile, or on a monster. The collection follows what a definition depends on:

- A weapon brings the ammunition that can be fired from it, even when nobody has any. The engine decides whether a weapon needs ammunition by looking for ammunition that names it, so without that a foreign bow would shoot for free.
- An effect brings the spell that made it, so the players still see its name.

A definition that nothing refers to any more is dropped.

**The session keeps these definitions apart from what's on offer.** `effective_equipment` and `effective_spells` stay public and mean what they mean today: the built-in catalogs and this adventure. Shops, new recruits, a referee's grants, and the lists of spells to learn read those, so foreign content is never offered. The carried definitions are private to the engine, which uses them to resolve what's already in play.

**A player can't use a guess to learn what's carried.** If the party has an unidentified scroll with `@mines/glow`, a `CastSpell` for that id has to be refused exactly as one for a spell that doesn't exist. So a carried spell can be named only once the player view shows it. One function works out the ids the view shows, and both the view and the commands use it. It has to be the same function: the view hides a referee's companion's spell book and effects, for example, and a second copy of that rule would miss one. A character can always prepare from their own book, foreign spells included.

A test covers this with pairs of games that differ only in the secret. It sends the same guesses to both, and compares every rejection, every player event, and the whole player view.

### What an unfinished adventure still needs

Today the party can't sell or send away an item that its adventure still depends on, such as the gem that opens a gate. In the next adventure nothing would stop it, and the first adventure could never be finished. So `hand_off` records those items in `party_state.needed` under the adventure's key, and the same checks read it: selling, dismissing a retainer, and removing a member. The entry goes away when the adventure is won or while it's being played, when the adventure's own check takes over.

### Starting from a hand-off

`GameSession.new` stays the one way to start:

```python
GameSession.new(
    party,                      # Party | PartyState
    adventure,
    *,
    seed,
    ruleset=None,
    player_handle_key=None,
    key=None,                   # defaults to adventure.id, then a slug of its name
    setting_state=None,
)
```

Given a `PartyState`, the session continues its clock, counters, effects, and hour. New, loaded, continued, and replayed sessions all go through one internal function that attaches states to a run, so they can't drift apart.

**A plain `Party` starts clean.** Its members can bring ids and leftovers from an earlier game, so `new` does the following:

- It starts each counter past every id the party already uses (#969), and gives duplicates new ids by the migration's rule.
- It drops conditions, modifiers, and item records that name an effect, because the ledger that held the effect is gone. It then attaches the effects of worn items again (#1005).
- It attaches a new petrification to a statue, because dropping that condition would turn it back into a person. Death isn't an effect, and stays.

A game that wants every effect to survive passes a `PartyState`.

`GameSession.check_new` takes the same arguments and returns coded rejections. It's empty exactly when `new` accepts the party and the adventure. A malformed argument, such as a handle key that's too short, is still a `ValueError` from both:

| Code | Refused because |
| --- | --- |
| `session.start.adventure_invalid` | `validate_adventure` refuses the adventure. Call it for the details. |
| `session.start.party_invalid` | The party has too many members, two members with one id, or an item over a limit. |
| `session.start.party_fallen` | A `PartyState` is of a party that fell, and nobody was brought back. |
| `session.start.expedition_open` | The party is in the middle of a trip. Step 3 may relax this. |
| `session.start.key_in_use` | The key was passed explicitly, the start is a fresh one, and the party carries content qualified with that key. With no `key`, the session takes the next free one, such as `mines-2`. |

`new` raises `StartRefused` with the same rejections. It's a subclass of `ContentValidationError`, which `new` raises today, so existing callers still catch it.

### The party document

`save_party_state` and `load_party_state` read and write a `PartyState` in the usual envelope, with the kind `party_state`. It has no seed, stream position, or handle key, so a game server can keep it and a player can move it between games. A document from outside is checked like a save, and a bad one raises `ContentValidationError`.

**Its size needs a limit of its own.** Nothing in the engine limits how many items a party has: two grants made a valid party with 2,000 potions, which is 454 KB. `load_party_state` refuses a document with more than `MAX_PARTY_STATE_ITEMS` separate items and valuables, 5,000 to begin with, or a little over 1 MB at that rate. The limit is only for documents from outside. A campaign's own party isn't refused between adventures, because it would have no way to get rid of anything.

`party_to_document` stays as it is. It writes characters, while a `PartyState` is a party in the middle of its life.

### Work in step 1

Each item is one pull request. All of them ship together as 3.0.

1. **State blocks and forwards.** Includes the read-only `hiring` and the test that finds stray attributes. The golden files don't change.
2. **Schema 6.** The nested save, and the migration with its identity repair.
3. **Trips, winning, and falling.** `EndExpedition`, `PlaceParty.ends_expedition` and holding it, `Expedition.members`, `wins_on` with the upgrade of older adventures, `fallen`, and the finding in `review_adventure`. Fixes #1004 and #1009. The readings of "return to safety" go in the adaptations register.
4. **The opening.** With `replay_session`.
5. **Names and definitions.** The table, the walk, the private definitions, and the secrecy rule, with the three tests described above.
6. **Leaving and handing off.** `LeaveAdventure`, `hand_off`, `needed`, `PartyState` in `new`, the clean start, `check_new`, the party document, and the companion's disguise. Fixes #969, #978, and #1005.

Later items add their fields to schema 6, which isn't final until the release. #671 and #976 also want a schema bump, but they have designs of their own, and this release neither needs them nor waits for them.

After step 1, a game without campaigns can already take a party from one adventure to the next, which is what #912 asks for.

## Step 2: campaigns

### The document

`Campaign` is a pydantic model in `osrlib/crawl/campaign.py`, saved with the kind `campaign`:

| Field | Meaning |
| --- | --- |
| `id` | Given by the game, and unique among its campaigns. osrlib makes no random ids. |
| `name` | What the players call it. |
| `ruleset` | Used for every session it opens. It can be replaced while no run is open. |
| `party_state` | The party at rest. |
| `setting_state` | The towns. |
| `adventures` | In order, each with a `key`, the `Adventure`, and its `AdventureState`, or `None` before it's played. |
| `runs` | In order, each with a `number`, the adventure's key, a digest of its opening, the rounds it opened and closed, and its `outcome`: `won`, `left`, `fallen`, or `abandoned`. |

Whether an adventure is new, unfinished, or won isn't stored. It follows from its state. So does whether the campaign is over.

The campaign contains whole adventures, so one document is a complete backup. It also holds referee secrets, so players see `campaign.view(...)` instead.

### Playing

```python
campaign = Campaign.start("The Long Road", party, id="game-31", ruleset=rules)
campaign.add_adventure(mines, key="mines")
campaign.add_adventure(tomb, key="tomb")

session = campaign.open("mines", seed=seed)   # a GameSession, played as any other
session.register_listener(Interpreter(session))
...
session.execute(LeaveAdventure())
campaign.close(session)

session = campaign.open("tomb", seed=other_seed)
```

- **`open`** builds a session from copies of the campaign's state and adds a run. `check_open(key)` returns the rejections of `check_new`, plus `campaign.over`, `campaign.run.open`, and `campaign.adventure.unknown`.
- **`close`** takes an ended session, hands it off, and puts the three states back. `check_close(session)` returns the rejections of `check_hand_off`, plus `campaign.run.mismatch`. `close` works out everything before it changes anything, so a refused `close` leaves the campaign as it was.
- **`abandon`** gives up the open run, for a session that was lost. The campaign still has the state it opened with, because a run in progress never touches it. The run stays in the history as `abandoned` and its number isn't used again, so its session can't be closed later if it turns up.

While a run is open, the session's save and the campaign are two documents. A server stores the campaign after `open` and after `close`, and the session as often as it likes. If it crashes in between, the campaign still says which run is open.

**`close` accepts a session only if the digest of its opening is the one the open run recorded.** The opening includes the campaign's id, the run's number, the adventure, the ruleset, the seed, and the three states. That refuses a session that was already closed, one from an abandoned run, and one from another campaign that began in exactly the same way.

The campaign has no commands and no log. Anything that takes time, rolls dice, or needs a record happens in a session. Between adventures, the party shops, heals, hires, trains, and rests in the town of the adventure it's leaving or the one it's starting.

**The next adventure always starts in its own town,** wherever the last one was won. With no map there's no distance to cover, so no time passes in between. A game that wants a journey to take a week sends `AdvanceTime` once the next session is open. Treasure won in a dungeon can be sold in the next town, and retainers whose shares came due there are paid before the party sets out.

### When the party falls

The session ends in `game_over`, and [the rule from step 1](#when-everybody-falls) decides whether it can go on from there. If somebody who fell is brought back, it's the same party and the same run. If not, the only way for the session to end is in `game_over`, so a newcomer can't win, leave, or hand on the dead party's gold.

`close` then records the run as `fallen`. **The campaign is over when `party_state.fallen` is still set after that.** `check_open` returns `campaign.over` from then on, and the campaign can still be read. Players start again with new characters, at 1st level, in a new campaign. Nothing passes to it from the old one: no gold, no items, no reputation, and no memory in the towns.

The campaign isn't over if another of its characters was away in town. [When only those away are left](#when-only-those-away-are-left) covers that.

`abandon` is for a session that was lost, and osrlib can't tell whether the party fell in it. A game could use it to undo a wipe, just as it could restore an older file. One that wants death to count doesn't offer that.

A party of statues falls like any other. The campaign goes by the record the session made and makes no second judgement about who can still act, so the two can't disagree.

### Towns

Each adventure's town is a place of its own, and its `TownState` is kept under the adventure's key. It remembers its applicants, its ill will, and who has already turned the party down, so a party that comes back finds it as it left it. An applicant who carries another adventure's sword brings its definition, which is why `TownState` has `items` and `spells`.

The current adventure's `TownSpec` supplies the services, prices, and descriptions. After an adventure ends, its adventure and its flags are both still in the campaign, so step 3 can work out how its town looks now, with nothing extra stored.

Two adventures can't share a town until step 3. Each would bring its own services, prices, and named candidates for one town, and neither would have the last word. The setting will.

### Returning to an adventure

`campaign.open` on an adventure with a state returns to it, through an `adventure_state` parameter that `GameSession.new` gains in this step. Doors, piles, maps, quests, and dead monsters are as they were, and survivors in a keyed room have healed for the days that passed, which the engine already works out from the round the fight ended. An adventure that was won can be visited again, but not won again, and that visit ends by leaving.

An adventure can have triggers such as "ten days after play begins, the ritual is finished". Three rounds in its state make them work:

- **`opened_round`** is when the party first opened the adventure. A pattern with no `since_flag` counts from it. Counting from round 0 would fire every such trigger as soon as a second adventure opened.
- **`left_round`** is when the party last left.
- **`marked_round`** is the round up to which its marks have been reported.

**What happened while the party was away has to be settled before it does anything.** A returned session starts in a new mode, `returning`, in which the only play command is `ResumeAdventure`. The game registers its listeners and then sends it. It does this in order:

1. Runs the parked effects through the days away, so durations end, a hurt troll regenerates, and effects that are still going rejoin the ledger.
2. Ends any holds on doors that are overdue.
3. Reports the marks that were missed, in the order they fell.
4. Puts the session in `town` mode.

It's one logged command, so a replay repeats it. Any other play command is refused with `session.command.wrong_mode` and changes nothing, so a party can't reach a dungeon next to town before the ritual is finished, and can't rewrite the flag that a missed mark counts from.

A one-time mark is always reported. A repeating one is reported once, as its latest occurrence, because reporting each missed patrol of a year away would run hundreds of triggers in one command. A one-time pattern and a repeating one with the same period are kept apart in matching as well as in reporting. Each missed mark says which of the two it's for, and a pattern matches only its own. Otherwise a one-time mark and a repeating one that both fell in the same absence would each match, and a trigger would fire twice. A test puts a one-time and a repeating trigger on the same period, stays away for three periods, and expects each to fire once.

To play the same adventure again from the start, add it again under another key.

### Characters who are away

Today a member who leaves the party is gone, along with their effects and records. In a campaign, players miss evenings and characters recover from wounds. `PartyState.away` holds a `MemberRecord` for each member who left in town: the character, their effects, their deprivation, reputation, and death record, the round they left, and the town they're in.

`LeaveBehind` writes the record. A new `Rejoin` command, legal in town, brings the member back under the same id, puts their effects back in the ledger, and heals them for the full days they rested. The healing uses `natural_healing` with the ledger, one day at a time, so a character with mummy rot heals ten times more slowly, as the SRD says. With no map there's no distance between towns, so `Rejoin` works in any of them until step 3 makes the place matter.

One method takes a member's whole record out of a `PartyState`, and removal, the away list, and their tests all use it.

### When only those away are left

Suppose everybody on a trip dies while Ana's character is recovering in town. The run has ended as `fallen`, the dead stay dead, and what they carried is lost. But the campaign has somebody who can carry on.

**`CarryOn` makes the characters in town the party.** It's a new play command, legal only in `game_over`, that names one or more characters who are away. At least one of them has to be able to stand. It does this in order:

1. Everybody in the fallen party leaves it, with their effects, their records, and everything they carried. That includes statues, and newcomers who had joined for a rescue that failed.
2. The characters named come back as `Rejoin` brings them, healed for the days they rested. Anyone not named stays away and can rejoin later.
3. `fallen` is emptied, and the trip is dropped unpaid.

The session stays in `game_over`, so the run still ends as `fallen`. When it's closed, the campaign has a party that can act, so `open` works again. The next session starts in a town, where those characters hire and enrol new companions with the commands that exist today. They can go on to another adventure, or back to the one where the others died, where everything is as it was left.

This happens in the session and not in `close`, because healing rolls dice, and a campaign rolls none. A replay repeats it like any other command. A game that has tried a rescue in town and given up sends `LeaveAdventure` first, which returns to `game_over`.

**A game can't end the campaign by forgetting them.** While `fallen` is set and somebody who is away can stand, `check_close` returns `campaign.party.can_carry_on` with their ids.

**Nobody rejoins a fallen party.** While `fallen` is set, `Rejoin` is refused with `party.fallen`. Otherwise a character who came back to help with a rescue would be stuck in a party that can't go on.

**A newcomer can't use this to take over.** While `fallen` is set, `LeaveBehind` and `RemoveMember` take a member out for good and write no away record. Otherwise somebody recruited after the wipe could step out of the party with the dead party's gold and then carry on as the one who was away. Only player characters can be away and able to stand, because `LeaveBehind` already refuses a retainer or a companion who stands.

**What an unfinished adventure needs isn't lost with the rest.** The dead may have been carrying the key to a gate, or the idol that a quest is about. Losing it would leave an adventure that can never be finished, which the engine avoids everywhere else: when a member leaves for any reason, what the adventure depends on passes to somebody who stays. So before the dead leave, `CarryOn` takes out what the current adventure needs and what `party_state.needed` lists for the others:

- If the party lies in a dungeon, those items go in a pile where it fell. Somebody has to go back for them. An item from a third adventure can lie there too, because a pile carries the definitions of what's in it, and it's protected again as soon as it's picked up.
- If the party is in town, because it fell there or was carried there, those items pass to the first character named.

Nothing else is spared. When nobody is away and the campaign is over, none of this happens.

### What players see

`campaign.view(visibility)` returns a `CampaignView`: the name, the day and hour, the members, who is away, the runs so far, whether the campaign is over, and the adventures the party has opened. Adventures it hasn't opened are for the referee only.

Members appear as the same `MemberView` a session shows. The view attaches a copy of the party to an empty stand-in adventure and reads the player view from it, so there's no second set of rules about what a player may know of an unidentified ring. `party_state.view(...)` does the same for a party with no campaign.

### Work in step 2

1. **The campaign.** The document, `add_adventure`, `open`, `close`, `abandon`, their checks, the towns, and the end when a party falls.
2. **Returning.** `adventure_state` in `new`, the `returning` mode, and `ResumeAdventure`.
3. **The view.**
4. **Away characters.** `away`, `MemberRecord`, `Rejoin`, and `CarryOn`. The tests include a newcomer who leaves a fallen party and then tries to carry on.

All of it is additive in schema 6, so it can ship in 3.x releases. The hand-off in step 1 already returns an `AdventureState`, so the second item adds no new data.

## Step 3: a sketch of the setting

`Setting` is a document with an id, a name, a hex region, towns, a calendar's dawn and dusk, encounter tables, and its own bundled items, spells, and monsters. Content that several adventures share belongs to the setting, and its ids are never qualified.

**The setting has the last word on a shared town.** It holds the town's one `TownSpec`, with its services, prices, and candidates, and is validated as a whole. An adventure based there uses that town in place of its own, and one `TownState` serves them all. What an adventure changes in a shared town, through its flags, needs a rule that's still to be designed.

The campaign, not the setting, says where each adventure goes: which hexes its dungeon entrances are on, and which of the setting's towns its town is. A published adventure can then be placed in any setting without being edited.

**Travel happens in a `GameSession`.** Wilderness travel has commands, dice, encounters, rations, and events, and a session already has all of those. It gets a third kind of place, a new mode for travel, and the setting next to its adventure.

- **During an adventure,** the party travels from its town to its dungeon hex by hex in that adventure's session.
- **Between adventures,** the campaign opens a session on a stand-in adventure that has no dungeons and is based in the town the party is in. `Adventure.dungeons` has to allow being empty.
- **After winning away from town,** the party is on the hex of the place where it won, with its trip settled. The journey from there begins a new trip.
- **On reaching another adventure's site,** the party leaves the current session and opens that adventure's. The trip may still be open then, because it runs from town to town and not from adventure to adventure.

#1001 proposes a region on `Adventure`. In this design the region belongs to `Setting`, and an adventure can bundle a setting, so a hex crawl can still be one document that plays with no campaign.

### Why the first two steps don't block this

| Step 3 needs | What steps 1 and 2 leave ready |
| --- | --- |
| Several towns in one session, some of them shared | `setting_state.towns` is a mapping from the start, and each `TownState` carries its own definitions. |
| A trip that crosses from one adventure to another | `expedition` is a record on the party. `check_new` refuses an open one with one code, which can be lifted. |
| A session with no dungeon | Nothing in a session's setup needs one. Only `Adventure`'s own validation does. |
| Explored hexes and things left on them | `SettingState` is the place for them. |
| The party's position on the map | A field added to `PartyState`. The run records which adventure the party was last in. |
| Winning at a place on the map | A hex pattern for objectives, next to the ones for areas and towns. `wins_on` doesn't change. |
| Flags that several adventures share | Flags on `SettingState`, with a scope on the commands and conditions that use them. This is undecided. |

Wilderness encounters and battles, piles outside dungeons, and mounts are #1001's own work and don't depend on this design.

## Answers to the requests on #912

| Request | Answer |
| --- | --- |
| Leaving works from `victory`, and `terminal` stays truthful | A session in any terminal mode can be handed off, and `left` is terminal. |
| A pure export, or else a logged command | Both: a logged command ends the session, and then a pure function exports. |
| A check that agrees with the real call | `check_new`, `check_hand_off`, `check_open`, and `check_close`. |
| A self-contained document with a stated size bound | `party_state`, with an explicit limit on what `load_party_state` accepts. The existing limits don't give one. |
| No seed, stream position, or key | Rule 4. |
| A player-safe summary made by the engine | `party_state.view(...)`. |
| Ids kept, or a mapping | Kept. |
| A stated relation to the ruleset | The ruleset belongs to the run. A campaign supplies its own. |
| One party in, with no merging | Yes. |
| The number of members without loading | The length of `payload.party.members`. |
| Full checks on an uploaded document | The same as a save's block, raising `ContentValidationError`. |

## Compatibility

- **Starting a game is unchanged.** `GameSession.new(party, adventure, seed=...)` does what it did, apart from the clean start and a more specific exception.
- **Reading a session is unchanged.** The flat attributes, the views, the events, and the codes keep their shapes.
- **Winning changes for new adventures only.** In one written for 3.0, a concluding quest that completes in the dungeon doesn't end the game there unless its author says so. An older adventure ends where it did, and now pays for its last trip.
- **A wiped party can't be replaced.** In 2.x, once a referee has placed a fallen party in town, a new character can join, leave the dead behind, and play on. That stops, in a game with no campaign too. The adaptations register describes the old way and has to change.
- **A trip can be open in town,** after a `PlaceParty`. A game that uses such placements has to offer `EndExpedition`, or set `ends_expedition` on the placement.
- **`session.hiring` can be read but no longer edited,** and `RefereeView` no longer matches the save.
- **Schema 6 applies to every kind of document,** because osrlib has one schema number. An adventure written by 3.0 is refused by a 2.x engine, which matters for tools that publish adventures to older games.
- **`CLAUDE.md` calls entity ids session-scoped.** With this design they're unique across a campaign, so that line needs a change.

## What was turned down

- **Keeping the flat session and sorting its fields only at the boundary.** It needs less change now, but each new field would have to be sorted by hand, and the save, the hand-off, and the party document would each need their own list. The trial below showed that the nested form costs little.
- **One long `GameSession` that swaps adventures.** One log would cover years of play, and a replay would have to go through all of it. The mode, the encounter, the streams, and the log all belong to one run.
- **Commands and a clock on the campaign.** That would make two places where time can pass and two logs to keep in order.
- **Storing where an item came from instead of renaming it.** Every gate, command, pile, and view that compares ids would have to compare the source as well, and missing one would be a silent bug.
- **Refusing an adventure whose ids clash with something the party carries.** Authors who don't know each other will choose the same obvious ids, and the players couldn't fix it.
- **A field that names the place where an adventure is won.** Objectives already name places, and a second way to do it could disagree with them.
- **Giving older adventures the new default.** It's one rule instead of two, but at least one real adventure would play differently, and one with no way back couldn't be won.
- **Recording a wipe only in how the session ended.** Everything that happens before the session closes would escape it, and that's where a newcomer could take over.
- **Settling an open trip inside `EnterDungeon`.** Shares would come due in the same command that sets out, and that command refuses to set out while they're unpaid.
- **Shipping the state blocks in a 2.x release.** `session.hiring` can't stay writable once it's in two places, and a write that does nothing is worse than an error.
- **Reporting missed marks with whatever command comes first.** That command would already have acted on the world as it was before the marks.

## What was tested

The tests used throwaway copies of the package at 2.38.0, outside the repository. An unchanged copy passes 23,527 tests of the fast suite. Four others fail there only because the copy isn't a Git repository.

| Question | Result |
| --- | --- |
| Can the state be nested without disturbing the engine? | Yes. With only the state objects and forwards, 23,532 tests pass, 8 fail, and no golden file changes. Two of the 8 set wages with no trip open, which can't be written any more. The other 6 want docstrings and exports. |
| What does the rest of the design disturb? | An earlier prototype had most of what follows and still wrote a flat save. With it, 23,509 tests pass, 83 fail, and 4 can't start. All of them come from intended changes: tests that list every command and mode, that expect victory in the dungeon, that set out again after a rescue without ending the trip, or that compare `hiring` with a list, and one golden file that records a win. |
| Does `migrate_5_to_6` keep a game the same? | Yes. All 42 saves in `tests/saves`, 34 of them at schema 4, were loaded by 2.38.0 and by the prototype. Each was then played with the same script, 897 commands in all, of which 410 were accepted. State, player view, events, and stream positions matched in every one. |
| Does it repair duplicate ids? | Yes. In a save made by 2.38.0 with ordinary commands, two items were `magic-item-0001` and a ring pointed at another member's blindness. After the migration the ids were different, and taking the ring off left the blindness. A light on one of two swords with the same id stayed with the member the engine had given it to. A tactical declaration that names a duplicate was checked on a small made-up payload. |
| What does it do with a damaged save? | 4,000 schema 5 and older saves, each with one value removed or replaced at random, all either loaded (731) or were refused with `ContentValidationError` (3,269). |
| Do qualified names reach everything? | Yes, for an adventure whose authored ids all share a prefix. None of its 31 uses in the party's and the town's state was left unqualified. Going out and coming back gave the same state. In a second adventure with all the same ids, the first one's bow still needed ammunition, its curse neither opened a gate nor could be lifted by the local curse's id, its cure ended its own ward, and a scroll left on the floor still worked after leaving and returning. A 200-character id became 242 characters and loaded. |
| Is a carried secret safe from guesses? | Yes. In pairs of games that differed only in the spell on an unidentified scroll, or in a referee's companion's book or effect, every answer and every whole player view was the same. The guesses covered casting, preparing, learning, buying, reading, a new recruit, and a battle, and for the scroll a tactical battle as well. The first version leaked a hidden companion's effect, because it had its own copy of the view's rule. |
| Is an adventure won where the author says? | Yes. It was won on the walk home, on completion in the dungeon, on entering an area, and on reaching town with an existing `TownEnteredPattern` quest. Each paid the experience and emitted one event. The campaign went on to the next adventure's town and back. A party that fell after the quest and before town didn't win. |
| What happens when a quest wins in the middle of a fight? | With one of four goblins slain, the award counted that goblin, under both award timings. The three others were still in their area when the party came back. |
| Can an author bring the party home? | Yes. A `PlaceParty` reward with `ends_expedition` won the adventure and paid, and one on a trigger paid. When the quest completed during a battle, the placement was held, survived a save and a load, and won when the fight ended. When the party fell first, it was dropped. |
| Do older adventures end where they did? | Yes, as far as it was tested. A script opened seven real adventures in 2.38.0 and the prototype, gave the party the items and flags their concluding quests wait for, and walked home. Five were won, two of them in the dungeon, and two didn't get as far as the quest. All seven ended in the same mode with the same experience in both. None was played through. A made-up adventure that ends in a sealed room was won. Another made-up one was won in the dungeon when stamped schema 3 or 5, and played on when stamped 6. |
| Does a wipe stick? | Yes. With everybody dead and placed in town, by a referee or by an authored trigger, a newcomer could join but couldn't end the trip, set out, be placed in the dungeon, or win. That held after a save and a load. `LeaveAdventure` ended the run as `fallen` and the campaign with it, and a fallen `PartyState` couldn't start a session. Raising a member who had fallen let the party go back in on the same trip and win. |
| Does the award match the trip? | Yes. Somebody recruited in town got no experience and made nobody's share smaller, and a retainer hired there was owed nothing. Somebody who joined in the dungeon, or went back in with the party, shared as the others did. |
| Do placements keep a trip's experience? | Yes. A party placed in town and back in the dungeon was paid once for both halves when it walked home. A fallen party placed in town and restored was paid by `EndExpedition`. A party placed in a dungeon from town was paid. On the unchanged copy, the same steps paid nothing after a placement in either direction. |
| Does a campaign recognize its own session? | Yes. It refused one closed twice, one from an abandoned run with the same seed, one from a second campaign that began identically, and one still in play. A refusal changed nothing. |
| Does returning settle what was missed? | Yes. `ResumeAdventure` reported the one-time mark and the latest repeating one, and a parked regeneration had healed its troll. Every other command was refused first. |
| Can a session be replayed from its opening? | Yes, for a first run, a second adventure, and a returned-to one. |
| Does a party of statues end the campaign? | Yes. |
| Does a plain party start clean? | Yes. Its counters started past its ids, an old blindness was dropped, a statue stayed a statue, and a worn ring worked and came off without touching anything else. |
| Does a disguise cross into the next adventure? | Yes. |
| Do retainers cross with their debts? | Yes. A retainer owed a share from the first adventure kept the party from setting out in the second until `SettleRetainers` paid them. |
| Can a trip cross adventures, and can a session have no dungeon? | Yes to both, once `Adventure` accepts having none. |
| Does a party at rest look the same as in play? | Yes. The members' views were identical except for the qualified ids. |
| What does an opening cost? | 0.04 ms for a party of 3.7 KB. |

The known defects #969, #1004, #1005, #1008, and #1009 were reproduced on the unchanged copy.

Eight adventure files with a concluding quest, from applications built on osrlib, were read to see how adventures end today. Five end in town. Three complete in the dungeon, and are the kind that the upgrade to `"completion"` protects.

### What wasn't tested

- **The suite against the nested save.** With the whole prototype in place, 956 tests fail, because about 100 test files read or edit the flat payload or compare golden saves. The failures were grouped by cause and the unusual ones were read, but they weren't all looked at. Three of them test that newcomers can replace a wiped party or play on from where it fell, which this design ends. The comparison of the 42 saves is the better evidence.
- **Damaged schema 6 saves.** The prototype still checks a save by flattening it again, and one test found a wrong type that it doesn't refuse properly. The real `load_game` has to validate block by block.
- **The slow tier,** on anything after the first prototype.
- **`party_state` documents from outside,** `load_party_state`, and its limit.
- **Away characters, `Rejoin`, and `CarryOn`.**
- **Four rules the prototype doesn't follow yet.** It takes any id that starts with `@` for a qualified one. Its migration leaves two members on one effect, and orders a member's items by the keys in the JSON. After time away, a one-time and a repeating trigger with the same period can both match one mark. The design says what each should do and names a test for it.
- **Doors that swing shut at the hand-off,** when a party wins in a dungeon. The prototype moves the party out but leaves the doors.
- **The new finding in `review_adventure`,** the refusal of a useless `wins_on`, and `check_new`.
- **The test that lists every string field.** The prototype's table was made by reading the models.
- **Any wilderness rule, and any application built on osrlib.**

## What is least certain

1. **Renaming content at the boundary.** It's simple for the engine, but it depends on one table knowing every place an authored name can be. The two tests are what make it safe, so they belong in the same pull request as the table.
2. **An open trip in town.** It's the price of letting a referee send a party home for *raise dead* and back. A game that doesn't know about `EndExpedition` will find that its party can't set out again after such a placement.
3. **Items held for an adventure nobody goes back to.** While an adventure isn't won, the party can't sell what it needs. That's today's rule carried further, and a campaign may want a way to give up on an adventure for good.
4. **Reporting a missed repeating mark once.** An adventure that counts days with a repeating trigger will count too few after an absence.
5. **Travel between adventures in a stand-in adventure.** It reuses everything a session has, but an adventure with nothing in it is a sign that travel might deserve a better name when step 3 is designed.

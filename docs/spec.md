# osrlib specification

A Python library implementing the 1981 B/X (Basic/Expert) rules, as restated in the Old-School Essentials System Reference Document (SRD), for turn-based, grid-based dungeon crawlers in the style of the original Bard's Tale. By default a battle is an abstract battle: combat without a map, which tabletop players call theatre of the mind. osrlib tracks the party's ranks and each monster group's distance from the party in feet. By the game's choice, a battle is fought on a tactical grid of 5' squares in the style of SSI's Gold Box games instead. Games built on osrlib are primarily text-based, but the library itself is presentation-agnostic.

## Vision

osrlib is the rules authority and game-state engine; the game supplies presentation, input, and content. A developer should be able to build a complete B/X dungeon crawler by writing only UI code and adventure content, while a developer who wants just the math (an attack roll, a reaction table, a treasure hoard) can use the kernel à la carte.

Target consumers, all first-class:

- A FastAPI backend serving a web or mobile crawler
- A local TUI (e.g. Textual) or terminal game
- An LLM-driven referee or narrator that consumes structured events and drives the engine with commands
- Scripts and simulations (balance testing, mass combat statistics, content validation)

## Design principles

**Headless, sans-I/O core.** The library never renders, prompts, sleeps, or touches the network. Every interaction is a synchronous function call. Async, HTTP, and terminal front ends are thin wrappers the game owns.

**Deterministic by construction.** All randomness flows through named RNG streams forked from the session's master seed (see the determinism contract). The same seed plus the same command sequence on the same engine version always produces the same game, which enables golden-file testing, replays, and bug reproduction.

**Commands in, events out.** Game state changes only via commands (`MoveParty`, `Attack`, `CastSpell`, `SearchForTraps`). Every rules resolution emits typed events (`AttackRolled`, `MoraleFailed`, `TrapSprung`, `TorchExpired`). Events are the single feed for UI text, LLM narration, logging, and replays.

**Fully serializable.** The entire game state round-trips to JSON. Save/load, FastAPI responses, and mid-session snapshots are the same mechanism.

**Data-driven rules content.** Monsters, spells, classes, equipment, and treasure tables are compiled from the SRD markdown in `srd/` into validated, typed data shipped with the package. Rules *procedures* are code; rules *content* is data.

**Layered.** `osrlib.core` (kernel) has no dependency on `osrlib.crawl` (framework). Games may use either layer.

**Faithful with documented adaptations.** Mechanics follow the SRD rules-as-written. Where the tabletop game assumes a human referee or doesn't map to a CRPG, the library provides a default adaptation behind a `Ruleset` configuration flag, and every deviation is documented in `docs/adaptations.md`.

## Class and race strategy

Classic Fantasy first: the seven B/X classes (Cleric, Dwarf, Elf, Fighter, Halfling, Magic-User, Thief), where race-as-class is the model. The data model is designed Advanced-ready from day one:

- A character has a `character_class` and a `race` field; in Classic play, race is implied by class (Dwarf class ⇒ dwarf race) and populated automatically.
- Class definitions are pure data (requirements, prime requisites, hit dice, progression table, allowed armour/weapons, class abilities), so Advanced classes are additive data rather than a redesign.
- Rules variants that differ between Classic and Advanced hang off the `Ruleset` config.

## Architecture

```text
osrlib/
├── core/                # rules kernel: pure mechanics, no game loop
│   ├── dice.py          # dice expression parser/roller (see dice expressions)
│   ├── rng.py           # named PCG64 streams forked from a master seed
│   ├── clock.py         # time units (round, turn, day), game clock, tick scheduling
│   ├── events.py        # event base class + kernel event types
│   ├── ruleset.py       # Ruleset model: optional-rule, adaptation, and house-rule flags
│   ├── abilities.py     # ability scores, modifiers, checks, prime requisite rules
│   ├── classes.py       # class definitions, level progression, XP, leveling & drain
│   ├── character.py     # PC model: scores, class, HP, inventory, spells, conditions
│   ├── combat.py        # attack matrix, damage & immunities, initiative, morale,
│   │                    # saving throws, range bands, targeting, healing & death
│   ├── spells.py        # spell data model, memorization, casting, disruption
│   ├── effects.py       # timed effects and conditions: spell durations, potions,
│   │                    # poison, disease, light sources, regeneration,
│   │                    # petrification, location-bound areas (oil pools, webs)
│   ├── monsters.py      # monster stat blocks, special-ability & category tags,
│   │                    # NA/treasure refs
│   ├── creature.py      # Creature, Combatant, and Caster: the protocols the rules read
│   │                    # a character or a monster instance through
│   ├── items.py         # weapons (qualities, materials), armour, gear, magic items,
│   │                    # encumbrance
│   ├── treasure.py      # treasure types A-V, hoard generation, coin/gem/magic rolls
│   ├── dungeon_design.py # the SRD's dungeon setting table and example room traps
│   ├── tactical.py      # battlefield geometry: 5' squares, facing, step and path costs,
│   │                    # reachability, line of sight, rear arc, area shapes on squares
│   └── tables.py        # attack matrix, turning undead, reaction, other lookups
├── data/                # generated SRD data (JSON) + typed loaders
├── errors.py            # exception hierarchy: OsrlibError → SaveVersionError, ...
├── crawl/               # framework layer: the dungeon crawl game loop
│   ├── events.py        # crawl event types (subclass the core base)
│   ├── party.py         # marching order, shared resources, party-level actions
│   ├── adventure.py     # adventure container: dungeons, base town, scenario metadata
│   ├── dungeon.py       # multi-level grid model: cells, walls, doors, stairs,
│   │                    # keyed areas, traps, features, explored flags, Direction
│   ├── exploration.py   # exploration turn loop: wandering monster checks, fatigue,
│   │                    # rest, provisions, and the exploring commands' handler table
│   ├── _movement.py …   # the exploring and town command handlers, one private module
│   │                    # per concern: movement, doors, searching, light, items,
│   │                    # spells, town, and the helpers they share
│   ├── encounter.py     # encounter procedure: surprise, distance, reaction,
│   │                    # evasion & pursuit
│   ├── battle.py        # combat state machine and the rules both combat modes share:
│   │                    # initiative, spell disruption, monster action policy, morale,
│   │                    # flee/TPK outcomes; the abstract battle's round sequence
│   ├── tactical.py      # the tactical battle: state models, battlefield derivation and
│   │                    # placement, turn order, preview (handlers in _tactical_* modules)
│   ├── session.py       # GameSession: command dispatch, event log, listeners,
│   │                    # flags, RNG, clock
│   ├── stocking.py      # authoring: stock one room or a whole level from the SRD tables
│   └── generation.py    # authoring: generate a level, a dungeon, or a whole adventure
└── persistence.py       # save/load: JSON schema, versioning, migrations
```

Supporting directories outside the package:

```text
srd/                     # the scraped OSE SRD markdown (input to the compiler)
tools/srd_compile/       # SRD markdown → JSON compiler (dev-time only, not shipped)
tests/                   # pytest suites, golden-seed scenario tests
docs/                    # specs, adaptations, developer docs
examples/                # TUI crawler (Phase 5) and FastAPI wrapper (Phase 6)
```

## The command/event model

`GameSession` is the single entry point for a running game:

```python
session = GameSession.new(party=party, adventure=adventure, seed=42, ruleset=Ruleset())
result = session.execute(MoveParty(direction=Direction.NORTH))
for event in result.events:
    ...  # render text, feed an LLM narrator, send over the wire
```

- Commands and events are typed models with stable JSON schemas, so a FastAPI layer can expose them directly and an LLM can be given the schemas as tool definitions.
- The command set spans in-fiction commands (`MoveParty`, `Attack`, `CastSpell`) and referee-level commands (`GrantItem`, `AwardXP`, `SetFlag`, `SpawnMonsters`), the surface a game's own logic, module scripting, the library's trigger/quest interpreter, or an LLM referee drives. Referee commands are logged and replayed like any other.
- `execute()` returns a `CommandResult` envelope: `accepted`, a structured `rejection` reason when refused, and the events. In-fiction invalid commands (moving through a wall, casting an unmemorized spell) are rejected, not raised, so front ends can surface them as in-fiction feedback.
- Command validation is a pure pre-phase: a rejected command consumes no RNG draws, no clock time, and mutates nothing, and it is excluded from the command log. Replays contain accepted commands only.
- Kernel functions, called à la carte, hold the same line for their own arguments: each one checks its arguments before its first draw and raises `ValueError` from the call, so a refused call costs no draws, no clock time, and no state, rather than drawing its way to a plausible result on an argument it should have refused.
- Out-of-fiction failures (corrupt saves, unknown schema versions, malformed content, programmer misuse) raise typed exceptions from `errors.py` (`OsrlibError` → `SaveVersionError`, `ContentValidationError`, ...), which wrappers map to HTTP statuses or crash reports.
- Event emission is return-based, not a bus: kernel functions return event lists, and the session appends them to its log. Registered listeners (e.g. a game's quest tracker) then run in registration order; events a listener emits are appended to the end of the same `CommandResult`, so log order is deterministic. Listeners observe and annotate only: they never mutate game state directly; a game reacts to listener events by executing ordinary (logged) commands. Listener state is part of session state, snapshotted into saves, never re-derived from the log.
- Events carry structured fields, stable entity IDs, and a message code, dotted snake_case namespaced by subsystem (`combat.attack.hit`, `exploration.torch.expired`), never baked English prose. A default English message formatter (pure string templating, no I/O) ships outside the event models, so front ends can localize and LLM narrators get facts rather than canned text.
- Events carry a visibility level (`player` or `referee`), because B/X hides some rolls by design: the referee rolls hide in shadows, move silently, and hear noise on the player's behalf, and the player shouldn't know the outcome until it matters. Front ends filter on it; an LLM referee sees everything while player-facing narration doesn't.
- The kernel is also callable without a session for à la carte use (`combat.attack_roll(...)`, `treasure.generate(TreasureType.D, rng)`).

## Reading state

`execute()` mutates; a projection API reads. Front ends must be able to render without replaying the event log. A client connecting mid-session or a TUI redrawing after load asks the session directly:

```python
view = session.view(Visibility.PLAYER)
```

The player view is a safe projection: party status, explored map cells, entered dungeons and areas, known features and transitions, known active effects, active quests (id, name, display narrative with the block's speaker attribution beside it, since a wire client holds no adventure document to resolve one from, and visible objectives with their ids, display names, and states), and the journal. When areas overlap, the first area in `LevelSpec.areas` owns a shared cell, matching `LevelSpec.area_at`. An area enters only when the party walks an owned cell. An entered area exposes its authored id, name, description, only those owned cells the party walked, and the `trap_state` of its room trap once the party knows of the trap (it has found the trap, seen it spring, or removed it), so a room whose trap the party hasn't met looks the same as a room without one. Every `trap_state` is the state the party last learned, from a spring, a find, a removal, or a referee ruling it witnessed: a `SetTrapState` with `witnessed=False` changes the trap's true state, which play reads, and `DungeonState.trap_beliefs` records what the party believes until it meets the trap again. A referee's `SetTrapState` can disarm a room trap, so an area or a door can show `"removed"`. A visible door's `EdgeView.trap_state` is the state of an open-trigger room trap of an area on either side of the door, set only when the party found the trap through that door with a search, sprang it by opening that door, or walked the trapped area's cell beside that door. `DungeonState.trap_doors` records the doors of the first two cases. A trapped area's other doors stay `None`, and the field names no area. A `MapFeatureView` exposes a stable `feature:` handle, public kind, description, safe location, a `trap_state` limited to `"found"`, `"sprung"`, or `"removed"`, and `emptied`, true for an authored treasure cache the party has emptied, which stays listed under its handle. A feature's `area_id` names the entered area that lists it, or for a generated cache the entered area that owns its cell, and never an area the party hasn't entered. The handle is HMAC-SHA-256 over a length-prefixed tuple of dungeon id, level number, and authored feature id or generated cache key, with separate domains for those two identity types. Individual dungeon, area, and feature ids may contain colons. Validation requires every canonical `"{dungeon}:{level}:{id}"` area and feature reference to occur once, so repeated definitions and colon-delimited component collisions both fail. New sessions and loaded saves fail closed before they can use ambiguous state. A server adapter supplies an independent key of at least 32 bytes. Omitting the key derives a deterministic pseudonym from the master seed, which is not confidential from someone who knows or can guess that seed. A generated lair cache appears only after the party resolves its keyed encounter. Feature commands resolve only current-location authored features and available generated caches. `PlayerView.features_here` lists the handles of the treasure caches among those candidates, from the same resolution the commands run, and is empty unless the mode is exploring. A custom feature with a use shows its authored label as `MapFeatureView.use_label` wherever the view lists it, and while the mode is exploring, `MapFeatureView.use_rejections` gives the rejections a `UseFeature` of it gets now, from the command's own check: one tuple for the party, empty on every other feature and in every other mode. `FeatureUsedEvent.feature_handle` is the used feature's `feature:` handle, and its authored `feature_id`, which the interpreter matches, is blank in the player copy. An ambiguous legacy raw id rejects, and an id that starts with `feature:` never falls back to a raw id. A feature with no trap and a cache with an unfound trap give the same `exploration.feature.unknown` response to trap removal. The map feature list never exposes a raw internal id. `TrapEvent.feature_id` is the `feature:` handle of the cache whose treasure trap the event is about, and `SearchCompletedEvent.feature_ids` lists the handles of the construction tricks a search found, so a client joins either event to `MapFeatureView.id`. A handle reaches an event only from a command acting where the party stands, so the view built after that command lists the feature under the same handle. `PlayerView.emptied_caches` retains its existing fully qualified raw references, and a client reads `MapFeatureView.emptied` to tell which listed cache is emptied. `PlayerView.can_travel_to_town` is true only while the mode is exploring, the current level has an entrance, the party stands on it, and the party can walk. The player view names every item id it shows, a mundane stack's catalog id and a magic item's or valuable's instance id, in `item_names` and `item_names_plural`, read from the template a carried stack embeds, which the session gives the catalog's display names when it starts, loads a save, or adds a member, and from the session's catalog for a pile, and a pile lists each thing's id and count in `PileView.contents`. An unidentified magic item is named by its category mask or its base, like "potion" or "arrow with a faint aura", never by its true name or template id, and a valuable by its kind. An identified spell scroll's inventory entry lists the ids of the spells left on it in `spells`, in the order a `UseItem` reads them, and `spell_names` and `spell_modes` cover those ids. An unidentified scroll lists none, and in play, reading the scroll or a referee's `IdentifyItem` are the only ways it becomes identified. A gem or piece of jewellery that an author named, unlike one rolled on the treasure tables, also has that name in `valuable_names` under its instance id. Each of those pieces also has, under the same id in `valuable_phrases`, what to call it in the middle of a sentence, with its article and its case: its author's `phrase`, or a phrase made from the name when the author set none. `PlayerView.supplies` summarizes the living members' light and food in rounds and days: the longest time left on a timed light that burns now, whether a light with no duration burns, the unlit torches and the lantern oil carried, whether the party holds what a `LightSource` for a carried torch or lantern needs (decided by the carrying check the command applies, whatever the mode), the ration counts, the days before the first member goes short eating from their own pack, the days the rations last shared evenly, and the members who go short first. `PlayerView.town_healing_rejections` gives, in the town mode, for each member, the dead included, and each service, the rejections that a `PurchaseHealing` gets after its funds check when no temple cleric level can perform the service, and an empty tuple when one can, for each service's first usage. `town_healing_caster_levels` gives the lowest such level, and `town_healing_funds_gp` gives the whole gold pieces the party's purses can pay toward a fee, from the function the funds check uses. `town_healing_mode_rejections` gives the same answer as `town_healing_rejections` for each usage of a service the temple sells in more than one usage, keyed further by the usage's key, and `town_healing_mode_names` gives those usages' display names. The view and the command call the same checks, so they can't disagree. While the mode is exploring, `EdgeView.listen_rejections` and `EdgeView.pick_lock_rejections` give, for each door on a side of the party's cell and each member, the dead included, the rejections that a `ListenAtDoor` or a `PickLock` toward that door gets, `PlayerView.search_rejections` gives those of a `Search` of the party's cell for each member and kind, and `MapFeatureView.inspect_rejections` and `MapFeatureView.remove_trap_rejections` give those of an `InspectTreasure` and a `RemoveTreasureTrap` for each cache in `features_here`. Each map comes from the check the command makes, and each is empty on every other edge and feature and in every other mode. The pick-lock check the view makes reads a door's authored lock only once play has shown it to the players: the door stands open, the party opened it (`opened_by_party`), or `DoorState.known_not_locked` records that an accepted `OpenDoor`, `ForceDoor` attempt, or `CloseDoor`, or a thief's pick, showed the party that the door has no lock. Every other door counts as locked unless its state is `unlocked`, so the map never reveals that a door has no lock before play has shown the players. `PlayerView.spell_modes` and `reversed_spell_modes` give, for each spell id in `spell_names` and `reversed_spell_names`, the usages of the normal form and of the reverse from the session's catalog: each usage's key and display name, whether it's manual, what a manual usage is aimed at (nothing, the caster, a creature, or an object or place, from the spell's page), its targeting mode, the fewest and most targets the cast checks accept, whether a target may be a cell reference, whether a battle declaration names a group, and whether the usage takes one target per missile, with the number for a scroll reading. `spell_ranges` and `reversed_spell_ranges` give each form's `RangeSpec`, `spell_range_texts` and `reversed_spell_range_texts` give each form's printed range line, and each `MemberView` gives in `mode_missile_counts` and `reversed_mode_missile_counts` how many missiles the member's cast of each missile usage of a listed spell shoots, and in `missile_counts` and `reversed_missile_counts` the count of each spell's first missile usage. The player view never contains unexplored geometry, cache contents, hidden trap or construction data, a transition destination or gate, monster HP, referee-only roll outcomes, session flags, hidden objectives, gate or trigger wiring, the player-handle key, or the master seed.

Generated caches record whether they came from an area, a lair, or a legacy save with no provenance. A legacy cache stays hidden and refuses commands when any keyed encounter in an area containing its parsed cell remains unresolved. Malformed or unresolvable legacy cell references fail closed. After resolution establishes safety, the old cache becomes available.

`Visibility.REFEREE` returns the save groups for LLM referees, debugging, and tests. `RefereeView` has one typed field per save group except the master seed, RNG stream states, and player-handle key, plus `feature_handles`, which the session derives from the key: each authored feature's and generated cache's save reference mapped to its player handle, so a referee tool can send the `feature_id` the players do. A full save stores a supplied key as hex and includes all referee state. Treat that save as a server or referee artifact rather than a player export.

Each `EncounterGroupView` includes a `members` tuple of frozen `EncounterMemberView` entries in the group's existing order, including dead and fled members and NPC adventurers. Each entry contains only `id` and `status`. The id is the creature's existing session id, so it matches events and survives save/load or a group split without another mapping. The status is `"defeated"` when the member is dead, `"fled"` when it is alive in a group that has left the encounter, and `"alive"` otherwise. A group that is running but hasn't left still has `"alive"` members. No entry reports HP, individual conditions, or referee statistics. `members` defaults to an empty tuple when parsing a view without the field. Existing group fields keep their meanings.

During a chase, `EncounterGroupView.pursuing` is true for each group that the next chase round counts as a pursuer, from the same check the round runs, and false outside a chase and in a battle. A group that hasn't fled reads `pursuing` false when a condition stops it pursuing, such as sleep, paralysis, fear, turning, or a web, when its members are all dead, when it's running after a failed morale check with `fleeing` true, or when it dropped out and is more than 120' behind. Every group's distance and visible conditions already appear in the encounter view during a chase, whether or not the party can see the group, so the flag reveals nothing more. A view without the field validates with it false.

In a tactical battle, `EncounterView.tactical` shows the battlefield squares the party has seen, with the walls, exits, doors, *webs*, and burning-oil pools that touch them, the square and facing of each member and of each monster the party can see, whose turn it is, the phase under `phases`, each member's declaration for the open round, the members who delayed, the declared and disrupted casters, the NPC adventurers the players saw declare a spell, the fallen bodies on seen squares, and each member's movement budget left. A front end that loads a save in the middle of a round draws the round from the view alone. On a field built from the map its squares are numbered on the dungeon level and it gives no field size. There the seen squares are those of the cells in the party's map memory, those the members, the seen monsters, and the bodies are on, and those along each open line of sight from a member to such a monster or body, which show only while the line is open and never join the map memory. The view also lists as a wall each side of a seen square where the ground ends, in rock or at the field's end, so a front end can tell solid rock from ground the party hasn't seen. `MoveCombatant` refuses a step across a side the view lists as a wall, and a refusal never depends on ground the view doesn't show. It is `None` in an abstract battle and outside a battle, and while it is set the abstract battle's fields of the encounter view are empty. Three pure preview functions in `osrlib.crawl.tactical` give the choices the session accepts, from the same checks the commands run, and change nothing: `preview_tactical_declaration` gives what each member may declare before a round, the gaze guards included, `preview_tactical_turn` gives the squares a member can reach with their path costs and planned paths, the exits, the attacks at monsters and at bodies, the doors, and the magic actions open to them, and `preview_tactical_area` gives the squares an aimed area covers and the creatures it takes. `GameSession.preview` returns the rejections any command would get, by running it on a copy of the session made through a save and a load. The tactical view and the previews never show a square the party hasn't seen, a combatant it can't see, or a monster's hit points.

Use roster ids in `BattleDeclaration.targets` to select individual enemies for spells or scrolls before any combat event names them. An explicit enemy target must be alive in a current encounter group that hasn't fled. An unknown, out-of-encounter, dead, or fled enemy gets `magic.cast.unknown_target` with the supplied id in `target`, and the whole round is refused without randomness, elapsed time, events, or state changes. Existing spell-mode eligibility, range, touch, front-rank, and visibility checks still apply. Party member targets keep their existing checks. A cell target has to name a cell of the level the party stands on, as outside a battle. Group-targeted area and Hit Dice budget spells still use `target_group_id`.

Outside a battle, a command names as a target only a creature the party can act on now: a party member in any state, or a creature in a group of the open encounter that hasn't fled. `CastSpell` is legal only in `town` and `exploring`, where no encounter is open, so its creature targets are party members. A `UseItem` scroll read or staff of healing in `encounter` mode can also name a creature of the open encounter. A scroll's spell can't name a dead creature of the encounter, as in a battle, and a staff of healing refuses a dead creature with `items.use.target_cannot_be_healed`, as in a battle. Any other id gets the code an id that matches nothing gets, `magic.cast.unknown_target` for a spell or a scroll and `items.use.unknown_target` for a device, with the same params. So a monster or an NPC adventurer of an encounter that has ended, a monster of a group that fled, and a monster spawned into no encounter all get the answer a never-existing id gets, and the refusal costs no randomness, time, or state. The battle's staff of healing gives a creature outside the encounter `items.use.unknown_target` before it checks whether the creature is dead. After the unknown-target check, a scroll read refuses an invisible monster or NPC adventurer of the open encounter with `magic.cast.invisible_target`, and a staff of healing refuses one with `items.use.invisible_target`. An invisible party member is still a target outside a battle, because an ally cooperates with the caster. In a battle, an invisible combatant can't be targeted: a `cast` or scroll declaration refuses any invisible target with `battle.declaration.invisible_target`, and a staff of healing's touch refuses any invisible creature other than its user, a member included, with `items.use.invisible_target`. A cell target of `CastSpell`, a scroll read, or a battle cast has to name, in the canonical `cell:{dungeon}:{level}:{x},{y}` form, a cell of the level the party stands on. A reference that doesn't parse, names no cell of the adventure, or names a cell of another level or another dungeon gets `magic.cast.unknown_target` with the reference in `target`, and with the party in town every cell reference gets it. The refusal costs no randomness, time, or state.

Full game state, referee-visibility events, the master seed, and a supplied player-handle key are server-side secrets: a backend forwards views and player-visible events to clients, never raw state.

## Determinism contract

Determinism is a public API guarantee, not an implementation detail:

- Randomness comes from named streams forked from the master seed by stable string keys (`"combat"`, `"treasure"`, `"wandering"`, ...). Adding draws to one subsystem never shifts results in another, so a spell-rules fix doesn't invalidate treasure golden files.
- Streams are PCG64 generators implemented in `core/rng.py`, not `random.Random`, whose distribution methods aren't guaranteed stable across Python versions. A stream's seed material is `SHA-256(master_seed_bytes + b":" + stream_key_utf8)`, so stream identity depends only on the master seed and the key string. Draw order within a stream is part of the compatibility contract.
- Entity instance IDs (each of the 1d8 trolls) are session-scoped and monotonic (`monster-0007`), assigned in spawn order, never UUIDs, because IDs appear in events and saves.
- Any iteration on an event-emitting path happens in a defined order; sets and other order-unstable structures are banned there.
- Simultaneous effect resolution follows the canonical tick order (see time, resources, and effects).

The exact engine version (package version) is stamped into saves and replays; identical outcomes are guaranteed only under an identical engine version.

The dungeon generator's output is stable only within one engine version: the same arguments and stream states give an identical document, but a later version may lay out or stock the same seed differently, and no golden file checks generated output. A save embeds its adventure, so a saved game never depends on regenerating one.

## Dice expressions

`dice.py` accepts `NdS` with an optional `+M`/`-M` modifier and an optional `×K` multiplier (`x` and `*` accepted as ASCII aliases): `3d6`, `1d6+1`, `1d4-1`, `2d6×10`. Die sizes S ∈ {2, 3, 4, 6, 8, 10, 12, 20, 100}, `N` defaults to 1 when omitted, and `d%` is an alias for `d100`. Anything else raises `ContentValidationError`. Every roll draws from an explicitly passed RNG stream.

## Time, resources, and effects

The kernel owns time as a first-class concept; the framework decides when it passes.

- `core.clock` defines the round (10 seconds), the turn (10 minutes), and the day as its units, and a `GameClock` that advances in those units and drives everything time-dependent.
- `core.effects` is a lifecycle engine for anything with a duration or a periodic tick: spell effects, potion effects, poison and disease, burning light sources, and ongoing monster abilities like troll regeneration. An effect declares its duration, tick behavior, stacking rule, and expiry outcome; as the clock advances, the engine resolves ticks and expirations and emits events (`SpellExpired`, `TorchExpired`, `PoisonTick`).
- Tick order is canonical: at each time-step boundary, expirations resolve first, then periodic ticks; simultaneous effects resolve in attachment order, tie-broken by effect ID. Whether troll regeneration or poison resolves first on the same round is defined, not incidental.
- The engine also owns named conditions, including indefinite and permanent states: paralysed or helpless, asleep, blind, charmed, petrified (recoverable, because stone is not dead), diseased, exhausted, lycanthropy incubation, and the averted-eyes stance against gaze attacks. Averting eyes costs −4 to hit and gives the gazer +2 to hit the member. A carried mirror is the other stance, at −1 to hit. A gazer petrified by its reflection stays `manual`-tagged prose. Conditions expose combat hooks, not mere labels: a helpless target is hit automatically and takes rolled damage, and a sleeping creature dies to a blade.
- Effects attach to creatures, items, or locations: a burning oil pool or a *web* occupies cells and ticks on whatever enters or stands in them.
- Consumables deplete through the same mechanism: lighting a torch attaches a 6-turn effect, a lantern flask burns for 24 turns, and rations and water are consumed daily. B/X leaves starvation and thirst to the referee, so consumption is tracked by default while deprivation penalties are a documented adaptation behind a `Ruleset` option.
- The crawl layer advances the clock (movement, searching, and resting cost exploration turns; battles cost rounds). Kernel-only users drive the clock directly.

This split keeps spell durations, poison ticks, and torch timers testable without a dungeon, while guaranteeing the exploration loop and combat rounds share one consistent timeline.

## The adventure model

A session runs an adventure, not a dungeon: the party, clock, active effects, and event log outlive any one location, so the container hierarchy is explicit.

- An **adventure** is one or more dungeons plus a base town and scenario metadata (name, description, hooks). The base town anchors the XP rule's "survive and return to safety" and safe day-level rest. The rules source is the XP-awarding procedure; the SRD's base-town page is a referee checklist, not mechanics. In 1.0 the town is a marker offering the services the SRD names, selling treasure (recovered gp becomes XP) and healing, plus the equipment lists; it is not a simulated town.
- A **dungeon** is one or more **levels**, the SRD's term for the deeper and deeper floors joined by stairs, trapdoors, and chutes. The level number is rules-visible: it keys the wandering encounter tables, scales unguarded treasure, and sets the danger expectation (1 HD monsters on level 1, 2 HD on level 2, and so on).
- A **level** is a grid of 10' cells (the SRD's typical mapping scale, fixed as the cell size here) with wall and door edges.
- A **passage** joins two cells that a printed map shows side by side but that the document can't put side by side: the floors of two levels that meet, or two halves of one map laid out apart. It's a transition the party walks through instead of taking with `UseStairs`. A passage stands on one side of its cell, and that side is a wall in the level's edges. A `MoveParty` from the cell across that side lands the party on the passage's destination, and every other move treats the side as the wall it is. A passage leads one way, so a way through in both directions is two passages, each the other's *partner*.
- A **keyed area** (a room or cave) is a named region over cells, matching the SRD's numbered-area convention. Areas carry content bindings (monsters, treasure, traps, specials, description IDs) and area-oriented procedures (searching, room vs. treasure traps, keyed encounters) resolve against them; an adventure may also carry custom `MonsterTemplate`s of its own, which join the shipped catalog for its sessions everywhere the engine resolves template ids, with colliding ids rejected at validation, never overridden. Areas annotate the grid; cells remain the single source of spatial truth.
- An adventure may also bundle **item templates**: the same weapon, armour, gear, and ammunition template models the equipment catalog ships, discriminated on the `item_type` field they already carry. Bundled templates join the shipped catalog for the adventure's sessions everywhere the engine resolves item ids, under the same contract as bundled monsters: colliding ids rejected at validation, never overridden. This is the item-identity surface for authored objects: a quest key or temple idol is an authored gear item, placed in caches, granted, and observed by catalog id through machinery that already speaks catalog ids. The town's shop is the one surface they do not reach: it stocks the shipped equipment lists, and bundled items enter play through caches and grants. Bundled item ids are adventure-scoped by construction: content-pack features reference the shipped catalog only, and pack insertion validates item references against the target adventure's effective catalog. A placed valuable can carry an authored id (`ValuableSpec.id`), which the carried `ValuableInstance` keeps as `authored_id`, so a MacGuffin with a sale value is a named valuable that `ItemAcquiredPattern`, `HasItemCondition`, and `RemoveItem` name by that id. Validation keeps one namespace: an authored valuable id is unique among the adventure's valuables and appears in neither the effective equipment catalog nor the magic-item catalog. An `ItemAcquiredEvent` carries each acquired piece's authored id in `valuable_authored_ids`, keyed by instance id, and `ItemAcquiredPattern` matches on it, so the match reads the event alone. Every other event lists a valuable by its instance id, and every command except `RemoveItem` names it by its instance id. In a session, an authored valuable id names the valuable alone: `has_item`, a toll, `@carrier`, `RemoveItem`, and `ItemAcquiredPattern` ignore an item that has the same catalog id.
- An adventure may also bundle **spell templates**, the same `SpellTemplate` model the spell catalog ships. Bundled templates join the shipped catalog for the adventure's sessions everywhere a session looks up a spell id (preparing, learning, casting, a battle's `cast` declaration, scrolls, NPC casting, the temple), under the same contract as bundled monsters: colliding ids rejected at validation, never overridden. Treasure scrolls and NPC adventurers roll their spells from the shipped catalog only. `create_character` takes an optional spell catalog for a caster's starting book, because it runs before a session exists. A spell id on a character that the session's catalog lacks stays on the character, and the spell commands refuse it with their `unknown_spell` codes.
- An adventure holds the **text** of a printed module, and each text field is written for one reader. A `description` is text the players read as written. A `referee_notes` field is text only the referee reads. A level's `guidance` stays instructions for a narrating model. Every place has the same three fields: a dungeon, a level, an area, and the town each have a name, a description, and referee notes. An area's description is its read-aloud text, and what the key tells the referee goes in its `referee_notes`. A content pack entry has `referee_notes` too, and a tool that applies a pack copies them to the area the entry fills, because osrlib has no function that applies a pack. The adventure stores the module's headed sections for the referee (background, synopsis, running notes, approach, aftermath, or any other) as `referee_sections`, a list in the author's order, and its NPCs and factions as `roster`, whose entry ids are unique and whose text is in each entry's `referee_notes`. The text is inert: osrlib never reads it, no event includes it, no rule depends on it, and no draw moves. The player view shows the player text of each place the party has reached (a level's name and description for every level on its map, and a dungeon's description for every dungeon it has entered), because a client on the wire has no adventure document. Referee text is in the document alone, which the referee view includes, so it never reaches a player.

Movement between levels and dungeons happens through commands like any other movement; the session persists across all of it.

## Authored gates, triggers, and quests

An adventure can be won, and its content can be wired (the lever that opens the portcullis, the key that fits the lock, the idol the temple pays for) without the game writing code. Three layers: mechanics are two primitives, gates and triggers, with quests composed from both; narrative is authored text attached to those mechanical objects; presentation is whoever renders that text. The two primitives live at different depths of the engine, and that layering is a design commitment:

- **Gates are in-engine command-legality checks**, evaluated exactly the way `locked` is. They mutate nothing, so replay is unaffected.
- **The trigger/quest interpreter is a library-shipped listener that games register**: the documented extension contract, not a new in-session system. Everything the interpreter does lands in the command log as ordinary commands, and all quest, trigger, and journal state is engine-owned session state mutated only by those commands, so a replay, which runs with no listeners, rebuilds it exactly by re-executing the log. The interpreter holds no state the engine cannot reconstruct.

**Conditions.** A condition is a deterministic predicate over session state, evaluated live at the moment the gated thing is attempted: level-triggered, not edge-triggered, so a key dropped or sold stops opening doors and evaluation never drifts from the truth. Conditions form a discriminated union that grows additively; future kinds (NPC-related among them) arrive as new variants. The vocabulary:

- `has_item(item_id, consumes=False)`: some party member's carried inventory holds an item with that catalog id (equipment or magic item); any member's carried inventory is the whole test. With `consumes=True`, one instance (from the first holder in marching order) is removed when the gated command succeeds. Consumption is an effect of the successful command, reported through its events, never a side effect of evaluation, which stays pure.
- `flag_equals(key, value)`: a session flag holds a value.
- `effect_active(kind)`: an active effect of that kind is attached to a party member, letting authors choose between carrying the talisman and invoking it.

**Gates.** A gate is an optional `requires` condition on a door spec, a level-placed transition spec, or a custom feature's use (`FeatureUseSpec`); failing it makes operating the door, taking the transition, or working the feature with `UseFeature` an illegal command. A gate guards an attempt, so only commands gate: a trap-effect transition (a chute or slide) is a forced relocation, not something the party attempts, and never carries `requires`. Gates and locks are orthogonal layers, deliberately not unified: `locked` is SRD-grounded, stateful, edge-triggered mechanics (thief skill rolls, per-character lockouts, overlay mutation on success), a gate is a stateless authored predicate, and merging them would force dice and character state into the condition union. The composition rules:

- A door carrying both requires both: lock and condition must each be satisfied. `OpenDoor` and `ForceDoor` check the lock after the hold, the stuck check, and the gate, so no refusal before it shows the players whether the door has a lock.
- `PickLock` addresses only the lock. A thief is not a universal quest bypass. `SetDoorState` rewrites the door's state overlay only and never touches `requires`; specs stay immutable.
- A door standing open admits passage without a gate check. Triggers open gated doors by setting them open, not by clearing the gate; if the door closes again, the gate re-applies.
- A gate refusal is a command rejection with its own codes (`exploration.door.gate_refused`, `exploration.transition.gate_refused`, `exploration.feature.gate_refused`), distinct from `exploration.door.locked`, carrying the gate's authored refusal text. Success text rides the normal door and transition events, and the `FeatureUsedEvent` of a use, as an optional authored beat.
- A pack entry's features carry their conditions with them: a feature's use gate and its description variants. A pack's validation checks no condition, because a condition's item and flag references belong to the adventure the pack is placed into, and `validate_adventure` resolves them there. Packs place no doors and no level transitions, and the one transition spec a pack can carry (inside a trap effect's slide) never gates by the attempt rule above. One further gate site is designed but deferred: trap-bypass conditions.

**Triggers.** A trigger is an authored binding from an observable event pattern, optionally further gated by conditions, to referee-command consequences, edge-triggered where gates are level-triggered. The observables are existing events (location entered, feature used, item acquired, monster defeated, flag set, dawn or dusk, turns passing, encounter started, parley answered, stance changed, encounter ended); the consequence surface is the existing referee command vocabulary. The semantics:

- Once-only by default; `repeatable` is the authored opt-in. Fired-state is engine session state, so once-only survives save/load and rebuilds under replay.
- Deterministic ordering: triggers matching one event fire in document order, a trigger's consequences execute in authored order, and all consequences of a batch execute before any subsequent player command.
- Bounded cascades: events produced by a player command are depth 0, events produced by a trigger's consequences are one deeper than the events that fired it, and triggers match events of depth 4 or less. Truncation records a referee-visibility note. Flag-chains are legitimate wiring. The bound is the runtime guarantee, and a cycle is suspicious authoring for an editor lint, not invalid content.
- Rejected consequences are dropped and recorded as referee-visibility notes: no retry and no queue, because deferred consequences firing later would be undebuggable. (A triggered ambush can collide with a wandering encounter opened by the same movement; the spawn drops and the note says so.)
- Trigger-granted treasure follows the normal valuation rules at the moment it lands: granted mid-dungeon it counts in the next return delta, granted at town it earns no treasure XP. Authored XP belongs in `AwardXP`.
- A consequence addresses characters through party selectors, never a literal id. Validation rejects a document that contains a character id, because character ids are allocated per session and a document can't know one. `@party` expands to one command for each living member, in marching order. `@first` expands to one command for the first living member. `@carrier`, on `RemoveItem` only, expands to one command for the first living member who carries the item. The selectors expand as the commands issue, so the log stays concrete and replays exactly.
- A consequence can be any referee command except these. The lifecycle commands are the interpreter's vocabulary and are never authored. `IdentifyItem` takes session-scoped item instance ids, which a document can't know, as with character ids. `RollDice` makes a draw whose result an authored construct can't read, so an authored roll would do nothing except shift the adjudication stream. `AddMember` takes a whole character, and an adventure document contains no characters. `RemoveMember` takes a player's character out of the game, which is the game's decision rather than the adventure's, and no selector can name the member who takes the leaving member's goods.
- An optional chance in six (1 to 5) makes a trigger fire on only some of its matches. The interpreter rolls it last, after the pattern, the fired-state, the conditions, and the cascade bound have all let the trigger fire, by issuing a logged `RollDice` stamped with the trigger, so a replay draws the same and a trigger with no chance draws nothing. A failed roll leaves the trigger unfired.
- Dawn and dusk emit a referee-visibility event wherever the party is, at each boundary the clock passes, so a trigger can fire at nightfall underground. The players learn of the change from the daylight only on a level open to the sky.
- Monster-defeat events emit at battle end, so "the portcullis opens mid-fight as the boss falls" is not authorable; stated so authors' expectations are set.

**The interpreter and the command log.** The interpreter observes events, decides, and acts exclusively by issuing commands: anything it merely remembered would be lost to a replay. Quest, trigger, and journal state live in the engine session, mutated only by a small family of lifecycle referee commands the interpreter issues (authors author quest and trigger specs, never these commands): `MarkTriggerFired` records fired-state before a trigger's consequences issue; `ActivateQuest`, `RevealObjective`, `CompleteObjective`, and `CompleteQuest` advance quest state, emit the player-visible events carrying the authored narrative, and append journal entries; `AddJournalEntry` gives one-off triggers a journal voice; `RecordNote` has no state effect and emits a referee-visibility event, the mechanism behind dropped-consequence and truncation records. These are ordinary logged, replayed commands. The base command model gains an optional `source` field, ignored by execution, which the interpreter stamps with the owning trigger or quest id, so "why did the party get 500 XP" is answerable from the log alone.

**Quests.** A quest spec composes the primitives: id, name, and narrative; an activation trigger (a quest with none is active from session start: it stands active in the first player view, with no activation event and no offer journal beat behind it, because there is no command channel before the first command; there is no accept/decline: a B/X module frames the objective, it does not negotiate, and the offer beat displays at activation); objectives, each an authored trigger plus narrative and an optional display name (defaulting empty so a document written before the field existed loads unchanged, with everything that shows a label (the view, the lifecycle events, the default formatter) falling back to the objective's id), optionally hidden until a reveal trigger fires or the objective completes; rewards as referee commands issued immediately on completion, in authored order, before any subsequent player command; a completion rule of all objectives or any; and an optional marker that completing this quest concludes the adventure.

**The journal.** An appended, event-sourced list in session state, never derived on demand: appending preserves order of discovery, keeps beats whose source state has since changed, gives quest-less triggers a journal voice. Derivation is foreclosed anyway, because consumers cannot evaluate quest state. Entries append when beats land: quest activation, objective reveal and completion, quest completion, and any trigger whose narrative carries a journal form. A quest beat's entry *is* the display text it showed, appended verbatim (the journal is the transcript of what the table was told), while the separately authored journal form is the voice of carriers whose display beat the players never see, a trigger's referee-visibility fired text above all. The journal persists in saves and ships verbatim in the player view.

**Narrative blocks.** Every mechanical object (quest, objective, gate, trigger) carries an optional narrative block with three audiences: display beats a deterministic renderer shows verbatim (offer, progress, and completion for quests; refusal and success for gates; fired text for triggers); a journal form; and LLM guidance that is never displayed verbatim. Guidance lives on the narrative block uniformly, plus one ambient guidance slot per dungeon level for steering that attaches to no mechanical object; it applies while its carrier is in play (quest active, gate encountered, trigger fired, level occupied) and is trusted as content, the same posture as description prose, which already flows into narration. A `speaker` attribution stays free prose; a typed NPC reference arrives additively if NPC entities ever land, and prose is never retrofitted into a reference.

**Visibility.** Player-visible events carry authored text; the wiring that produced them (flags, conditions, trigger internals) stays referee-only, because content wiring is the game's secret. Authored text on an event is content data in a structured field, not a violation of the no-baked-prose rule: events still carry message codes and never engine-baked English. Quest lifecycle, journal-entry, and adventure-completed events are player-visible; trigger-fired and note events are referee-visibility, as flag-set events already are.

**Victory and session end.** Completing a quest marked as concluding emits a player-visible adventure-completed event carrying the authored completion narrative and transitions the session to `victory`, a terminal mode mirroring game-over: play commands are illegal, referee commands remain legal except those that would resume play (teleporting the party, spawning an encounter), which is also what lets rewards land after the transition. The session concludes rather than continuing: the adventure module is the playable unit, campaign continuity is a non-goal, and a post-victory mode can arrive additively later where shipping "continue" first and tightening later could not. The same work closes an existing terminal-state gap: a non-battle party wipe (trap, deprivation) routes to game-over instead of leaving the session exploring forever.

**Validation.** `validate_adventure` resolves every authored reference: item ids in conditions, caches, and consequences against the effective catalog; monster, area, and dungeon/level references in triggers; the same references in every quest clause (activation, an objective's completion, a hidden objective's reveal) and in every reward. Quest and objective ids are checked where they are used rather than where they are written: no document authors a lifecycle command, because the authored-consequence type forecloses it at parse, so the four lifecycle commands resolve their ids against the adventure's quest specs at execution and reject an id no spec holds. Advisory analysis beyond hard reference checks (flag reads with no writer, trigger cycles, reachability) is authoring-tool territory, not engine validation.

**Unknown fields.** Loading an adventure document ignores a field that the models don't define, so a document written for a newer osrlib loads in an older one. `find_unknown_fields` takes the raw document and returns the path of each such field and the model that doesn't define it, as warnings for an authoring tool to show before a save. It walks the models' schemas, so it covers fields added later, and it never refuses a document.

Everything above is additive within the current `schema_version`: new optional fields, new event types, new save-state blocks, and the new session-mode value (see persistence, replay, and versioning for the enum-value rule).

Out of scope by decision, not omission: NPC entities and dialogue, branching narrative, quest accept/decline, post-victory play, procedurally generated quests, quest content in content packs, and campaign continuity. `Adventure.hooks` stays inert rumor prose: town color in a different register from quest offers, with no mechanical linkage from a rumor to a quest id.

## Procedural dungeon generation

A game client can ask osrlib for a fresh dungeon each time a game starts, with no author involved. The generator is an authoring tool beside `osrlib.crawl.stocking`, not part of play: it reads no session, emits no events, and returns the existing document types, so a generated dungeon is an ordinary adventure document that validates, saves, and plays like a hand-written one. No document format is new, and no serialized model gains a field, so the generator is additive within the current `schema_version`.

It has three layers, and a client uses any of them alone or together: geometry only, stocking only (on a hand-drawn level too), geometry then stocking, or the whole adventure end to end.

| Layer | Home | Public surface | Returns |
| --- | --- | --- | --- |
| Geometry | `osrlib.crawl.generation` | `LayoutSettings`, `GeneratedLevel`, `GeneratedDungeon`, `generate_level`, `generate_dungeon` | a `GeneratedLevel` or a `GeneratedDungeon`: a `LevelSpec` or a `DungeonSpec` whose rooms are `AreaSpec`s with no content, with the ids of the hidden rooms |
| Stocking | `osrlib.crawl.stocking` | `SlideLanding`, `StockedRoom`, `StockedLevel`, `stock_level`, plus a table argument on `roll_room_contents` and `stock_area` | a `StockedLevel`: the stocked `LevelSpec` and a row for each area |
| Adventure | `osrlib.crawl.generation` | `GeneratedAdventure`, `generate_adventure` | a `GeneratedAdventure`: a validated `Adventure`, the dungeon setting, the stocking rows, the hidden rooms, and the lairs |

Each geometry and stocking function draws only from the `RngStream`s its caller passes, and `generate_adventure` draws only from streams it derives from its seed. Each one checks its arguments before its first draw and raises `ValueError` for a bad one, so a refused call leaves every stream where it was. Within one engine version, the same arguments and the same stream states give an identical document, field for field and in the same order. Across versions there is no such promise (see the determinism contract). No function iterates a set or any other order-unstable structure on the way to a draw or to its output.

The end-to-end layer follows the SRD's "Designing a Dungeon" procedure: choose the setting (step 1), map the dungeon (step 3), and stock it (step 4). Step 2, choosing monsters, happens when stocking rolls on the encounter tables. The SRD gives no procedure for step 3, so the layout below is osrlib's, and `docs/adaptations.md` records it with every other value osrlib chooses where the SRD is silent: the door odds, the hidden rooms, the lair on each level, the treasure in hidden rooms, and the room trap values listed under "Room traps".

**The layout.** The layout builds one level at a time by accretion: it starts from the level's arrival cell and repeatedly attaches a new piece to a wall of something already built, so every piece is connected when it is placed. Then it adds loop connections, rolls the doors, puts the stairs down where the path from the arrival cell is longest, and adds dead-end passages and alcoves last. The paragraphs from here through "Numbering and output order" specify the whole procedure.

**Layout vocabulary.** The layout procedure uses these terms:

- **Rock**: a cell that is neither room nor corridor. Every cell starts as rock.
- **Floor**: every cell that is room or corridor.
- **Room**: a keyed area, which is an `AreaSpec` whose cells join edge to edge with every edge between two of its cells open. A room's number is its key.
- **Corridor**: a cell outside every room that has an open edge or a door. Corridors are one cell wide.
- **Connection**: an open edge or a door on a cell. A corridor cell's connections are its *degree*, and a corridor cell of degree 3 or more is a *junction*.
- **Site**: a floor cell and one of its four sides, where the cell on that side is on the grid and is rock. A site is where a piece attaches, and the rock cell is the site's *front cell*. Cells of a hidden room have no sites. The site list contains every site in scan order.
- **Piece**: a group of cells placed in one step and joined to a site by a door or an open edge.
- **Exit**: a connection on a room's boundary, between one of its cells and a cell outside it.
- **Plain door**: a door that is neither locked nor secret. It can be stuck.
- **Loop connection**: a door or a passage that joins two parts of the level that were already connected. Only a loop connection's door can be locked or, apart from a hidden room's door, secret.
- **Hidden room**: a room joined to the level by exactly one secret door, with no other exit.
- **Alcove**: a space of one or two cells off a room, behind a door or an open edge. It is corridor, not a room, so it has no number and no key.
- **Bump**: one or two cells pushed out of a room's wall when the room is shaped. A bump is part of the room.
- **Tile**: one square of a fixed tiling of the grid into 2 by 2 blocks, starting at cell `(0, 0)`. A tile is *untouched* while all four of its cells are rock. An odd last row or column belongs to no tile.
- **Path**: the shortest route between two cells. Its length is its number of steps, one for each connection crossed. Each stage that measures a path says which connections the path can cross.
- **Exit limit**: a room of up to 9 cells takes at most 3 exits from growth and the last stage, a room of 10 to 25 cells at most 4, and a larger room at most 6.

The procedure uses these conventions for its draws. Every draw is `stream.randbelow(n)` on the stream the caller passes. A *d100 at `p`* passes when `randbelow(100) < p`. A *coin* is `randbelow(2)`. A *shuffle* of a list of `n` items is a Fisher-Yates pass: for each `i` from 0 to `n - 2`, draw `j = i + randbelow(n - i)` and swap items `i` and `j`. A *random member* of a list is the item at `randbelow(len(list))`. Scan order is by `y`, then `x`, then side north, east, south, west, and the procedure gathers every candidate list in scan order before it shuffles or draws from it. The draws happen in the order the procedure describes its steps. The spec doesn't fix that order any further, because osrlib doesn't promise the same output for a seed across versions and no golden file checks generated output.

**Layout settings.** `LayoutSettings` is a frozen model in `osrlib.crawl.generation`, and documents never serialize it. Every integer field is strict, so a bool is refused. The door odds are whole percentages, because their defaults aren't sixths, and their names end in `_chance_pct` as `TreasureEntry.chance_pct` does. A field whose default is `None` takes the value in the "Default" column, worked out from `room_count`.

| Field | Type and range | Default | Meaning |
| --- | --- | --- | --- |
| `style` | `Literal["accretion"]` | `"accretion"` | The layout style. One style exists, so another style can be added as a new value without a breaking change. |
| `width`, `height` | int, 12 to 100 | 30, 30 | The level's grid, in cells. |
| `room_count` | int, 1 or more | 13 | The rooms on each level, hidden rooms included. |
| `hidden_rooms` | int, 0 to `room_count // 4`, or `None` | `room_count // 12` | The hidden rooms wanted on each level. They count toward `room_count`. A level can have fewer (see the guarantees). |
| `loops` | int, 0 to `room_count`, or `None` | `max(2, (3 * room_count + 5) // 10)` | The loop connections wanted. The level gets fewer when too few places qualify. |
| `loop_min_path` | int, 4 to `width * height` | 12 | The shortest path, in cells, between the two sides of a wall that qualifies it for a loop door. |
| `wings` | int, 0 to `room_count // 3`, or `None` | `room_count // 10` | The wings wanted. The level gets fewer when a wing doesn't fit. |
| `dead_end_passages` | int, 0 to 8, or `None` | 1 or 2, drawn | The dead-end passages that the last stage adds. Growth can leave others. |
| `alcoves` | int, 0 to `room_count`, or `None` | `room_count // 12` | The alcoves wanted. |
| `stuck_door_chance_pct` | int, 0 to 100 | 14 | The chance in 100 that a door with a corridor cell on at least one side is stuck. |
| `stuck_door_between_rooms_chance_pct` | int, 0 to 100 | 6 | The chance in 100 that a door between two rooms is stuck. |
| `locked_door_chance_pct` | int, 0 to 100 | 17 | The chance in 100 that a loop connection's door is locked. |
| `secret_door_chance_pct` | int, 0 to 100 | 10 | The chance in 100 that a loop connection's door is secret. |

The door odds are osrlib's, because the SRD says only "Doors are common in many dungeons, some hidden, some obvious, some locked, and some stuck." Stuck doors are uncommon by default, so a party forces a door now and then rather than on most routes.

With the defaults, the three preset level sizes get these counts:

| Level | Hidden rooms | Loops wanted | Wings | Alcoves |
| --- | --- | --- | --- | --- |
| 30 by 30, 13 rooms | 1 | 4 | 1 | 1 |
| 32 by 32, 17 rooms | 1 | 5 | 1 | 1 |
| 40 by 40, 25 rooms | 2 | 8 | 2 | 2 |

The layout is tuned for about 60 grid cells per room. It accepts as few as 36, but a level that dense is mostly rooms, with few corridors.

**The up-front check.** The model's validation is the up-front check, so a set of settings that can't be laid out can't be constructed, and pydantic's `ValidationError`, a `ValueError`, reports it. The model refuses settings unless all of these hold:

- Every field has the type and range in the table.
- `width * height` is at least `36 * room_count`.
- `locked_door_chance_pct + secret_door_chance_pct` is at most 100.

A level whose settings pass this check is always laid out, and the guarantees below explain why.

**Stage 1: arrival.** With `arrival="edge"`, draw a side of the grid (`randbelow(4)`, over north, east, south, and west), a depth of `randbelow(3)` cells in from that side, and a position along the side of `3 + randbelow(L - 6)`, where `L` is the side's length, so the arrival cell is at least three cells from that side's corners. A passage of `1 + randbelow(3)` cells leads from the arrival cell, straight away from that side. With `arrival="anywhere"`, the arrival cell is at `x = 4 + randbelow(width - 8)` and `y = 4 + randbelow(height - 8)`, and the passage leads in the direction `randbelow(4)`. The arrival cell and its passage are corridor, and the passage follows the rules for a new corridor cell under "Rules against snakes, blocks, tangles, and hubs".

**Stage 2: growth.** Growth places every room that isn't hidden, `room_count - hidden_rooms` of them, in a series of attempts. Each attempt chooses a kind of piece and a site, plans the piece, and places it only if the whole piece fits in rock, keeps the tile rule (see "The room count is exact"), and passes the rules against snakes, blocks, tangles, and hubs. A failed attempt changes nothing on the level, but its draws still advance the stream.

Growth picks a site in one of two ways. Both consider only sites whose cell is of the kind the piece wants (a room, a corridor, or either), whose room has fewer exits than its exit limit, and whose corridor cell isn't a junction. *Open rock ahead* is the count of rock cells in the window 7 cells deep and 7 wide directly in front of the site, and *far rock* is the count of rock cells in a square box of side `2h + 1` centred `r` cells in front of the site.

- *Frontier pick* (`top`, `r`, `h`): score every eligible site that has at least 12 cells of open rock ahead by open rock ahead plus far rock, sort the scores from high to low with ties in scan order, and take a random member of the first `top`. Unless a step says otherwise, `r` is 8 and `h` is 6.
- *Sampled pick* (`k`, `far`): draw random members of the site list until `k` eligible sites have been drawn or `4k` draws have been made, score each eligible one by open rock ahead plus `randbelow(14)` plus `far` times far rock (with `r` 8 and `h` 6) divided by 4, rounded down, and take the first with the highest score.

Growth runs in this order:

1. **The first room.** The first attempt is a room on a corridor at a sampled pick (`k` 6, `far` 0) among the corridor sites.
2. **The spine.** While fewer than `max(2, 3 * room_count // 10)` rooms are placed and fewer than 12 attempts in a row have failed, each attempt is a long passage with a room, at a frontier pick of any site with `top` set to 3 plus the failures in a row, `r` 10, and `h` 8. The spine spreads the level across the grid before the space near the arrival cell fills in.
3. **Wings.** Each later attempt first tries a wing, while fewer wings are placed than `wings`, fewer than `30 * wings` wing tries have been made, and at least 3 rooms are still owed. When the wing fails, the attempt goes on to the next step.
4. **Suites.** When a suite is open, the attempt places a small-class room on the suite's anchor room at a sampled pick (`k` 4, `far` 0) among the anchor's sites, and the suite has one room fewer to go whether or not it is placed. When it is placed, a d100 at 40 makes it the new anchor.
5. **Rows.** Otherwise, while fewer rows are placed than `max(1, room_count // 10)`, a d100 at 10 makes the attempt a row.
6. **Infill.** Otherwise, draw `randbelow(100)`. Below 28, the attempt is a room on a room, at a sampled pick (`k` 6, `far` 1) among room sites. From 28 to 57, it is a room on a corridor, at the same sampled pick among corridor sites. From 58 to 87, it is a passage with a room from a room, at a frontier pick among room sites with `top` set to 8 plus twice the failures in a row. From 88 up, it is a passage with a room from a corridor, at the same frontier pick among corridor sites. When the piece is placed, a d100 at 40 opens a suite of `1 + randbelow(2)` more rooms anchored on the room the piece placed.

The pieces:

- **Room on a room, room on a corridor.** Draw a room size and fit a room against the site, joined by a door. Where the site is a corridor cell of degree 1 and the corridor runs straight into the site (the cell's connection is on the side opposite the site), a d100 at 25 makes the join an open edge instead.
- **Passage with a room.** A passage runs from the site straight ahead for up to `2 + randbelow(5)` cells, or `3 + randbelow(5)` in the spine, stopping early where the next cell breaks a corridor rule. Fewer than 2 cells fails the attempt. On a d100 at 50 it then turns left or right (a coin) and runs up to `2 + randbelow(5)` more cells, and that leg is dropped when it is shorter than 2. Then draw a room size and fit a room at the far end, trying three sides of the end cell: straight ahead, then right, then left, or on a d100 at 30, a random one of the two sides first, then ahead, then the other side. The room can't use the passage's cells, and the tile rule counts the passage's cells with the room's. The passage joins the site by a door when the site is a room and by an open edge when it is a corridor. The room joins the end cell by a door, or by an open edge on a d100 at 15 when it lies straight ahead.
- **Dead-end passage.** When no room fits at the end of a passage, the passage is kept as a dead end when growth has left fewer dead ends than `max(1, room_count // 6)`, the passage has at most 4 cells, the tile rule holds, and a d100 at 40 passes. The attempt then succeeds without placing a room.
- **Row.** At a sampled pick (`k` 6, `far` 0) among corridor sites, with at least 2 rooms still owed: draw the row's direction along the corridor (a coin for left or right of the site's side), a room width and depth of `2 + randbelow(2)` each, a door offset of `randbelow(width)`, and a count of `min(owed, 2 + randbelow(3))` rooms. Room `i` lies on the site's side of the corridor, along the `width` cells that start `i * width` cells from the site's cell in the row's direction, and runs `depth` cells out from them. Every cell it runs along must be corridor, and every cell of the room must be rock. The row stops at the first room that fails, and it needs at least 2 rooms. Each room has its own door to the corridor, at the same offset.
- **Wing.** A block of three to six rooms, described under stage 3.

Room sizes come from a size class, drawn as `randbelow(100)`, or `randbelow(70)` for a suite room so that a suite room is never large or a hall:

| Roll | Class | Width by height |
| --- | --- | --- |
| below 10 | small | 2 by 2 |
| 10 to 67 | ordinary | `2 + randbelow(4)` by `2 + randbelow(4)`, and when that is fewer than 6 cells, one side (a coin) becomes 3 |
| 68 to 90, or above 90 once the level has `max(1, room_count // 9)` halls | large | `4 + randbelow(3)` by `4 + randbelow(4)`, swapped on a coin |
| above 90 | hall | `6 + randbelow(3)` by `7 + randbelow(4)`, swapped on a coin |

An ordinary or a large room then grows by one cell on one side (a coin) on a d100 at `g`, where `g` is `(width * height / room_count - 40) * 3 / 2` rounded down and held between 0 and 60. So a room grows only when the grid has more than 40 cells per room.

To fit a room against a site, try the room's rectangle at each offset along the site's wall, in shuffled order, with the site's front cell in the rectangle's near side. Take the first offset where the rectangle lies on the grid, every cell is rock, and the piece doesn't exclude any of its cells. When no offset fits, shrink the longer side by one (on a tie, a coin picks the side) and try again, at most 8 sizes and never below 2 by 2. A placed room then gets its shape:

- On a room of at least 3 by 3, a d100 at 42 cuts corners: shuffle the four corners, and cut two of them when the room is at least 4 by 4 and a d100 at 30 passes, otherwise one. Each cut is a block of `1 + randbelow(max(1, width // 2))` by `1 + randbelow(max(1, height // 2))` cells at its corner, skipped when it holds the cell the room is joined through. The cut room is used only if its cells still join edge to edge and number at least 4, which makes an L, a T, or a Z.
- Otherwise, on a room of 6 cells or more, a d100 at 16 adds a bump: a side (`randbelow(4)`), a length of `1 + randbelow(2)` cells, and a random position along that side. The bump is used only if its cells are rock.

A room never has fewer than 4 cells.

**Stage 3: wings.** A wing fills a rectangular block with rooms that share walls and are joined door to door, so it looks like one building. Its room count is `min(owed, 3 + randbelow(4))`, and its block is `w` by `h`, each drawn from the range for that count: 5 to 7 cells for three rooms, 6 to 8 for four, 7 to 9 for five, and 8 to 10 for six. Its site is a frontier pick among corridor sites on a d100 at 50 and among all sites otherwise, with `top` set to 6 plus the wing tries made so far, and the block is fitted against the site as a room is, without shrinking.

- **Three rooms.** One L-shaped room wraps around a corner block, and a wall splits the corner block into two rooms. When `w` is at least 6 and either `h` is under 6 or a coin passes, the corner block is `4 + randbelow(w - 5)` wide and `2 + randbelow(min(3, h - 3))` tall, split by a north-south wall `2 + randbelow(blockwidth - 3)` cells from its west side. Otherwise, when `h` is under 6, the wing fails, and when it isn't, the same rule applies with width and height swapped and an east-west wall. Two coins put the corner block at the west or east side and the north or south side of the block.
- **Four to six rooms.** Four arms turn around a centre, as in a pinwheel, and the block needs `w` and `h` of at least 6. The centre is `cw = 2 + randbelow(min(2, w - 5))` by `ch = 2 + randbelow(min(2, h - 5))` cells, with its west side at `a = 2 + randbelow(w - cw - 3)` and its north side at `c = 2 + randbelow(h - ch - 3)`. With `b = a + cw` and `d = c + ch`, the arms are these half-open rectangles: north from `(0, 0)` to `(b, c)`, east from `(b, 0)` to `(w, d)`, south from `(a, d)` to `(w, h)`, and west from `(0, c)` to `(a, h)`. On a d100 at 55, one random arm is stepped: it loses `1 + randbelow(2)` cells at its outer end (the north arm at its west end, the east arm at its north end, the south arm at its east end, the west arm at its south end) when it keeps a length of at least 3. With four rooms, the centre joins a random arm. With five, the centre is a room. With six, the arm with the longest side (on a tie, the first in north, east, south, west order) is also split across that side, `2 + randbelow(length - 3)` cells from its start, when that side is at least 5 cells. A coin then mirrors the wing from west to east.

These two layouts rule out three shapes. No room is one cell wide, because every arm and every split leaves at least 2 cells each way. No wall runs the full width of the block, because each arm's wall stops at the next arm. No more than two rooms of the same width lie in a line, because only a split arm or a split corner block makes such a pair. A stepped arm gives the block a stepped outline.

The wing fails when any of its rooms has fewer than 4 cells or the site's front cell isn't in a room. Otherwise it is joined to its site by a door into the room that contains the front cell. Inside the wing, doors go on a random spanning tree of the rooms that share walls: start a list with the entry room, and until the list is empty, remove a random member, shuffle the rooms that share a wall with it, and give each one not yet joined a door on a random edge of the shared wall and add it to the list. On a d100 at 60, one more pair of the wing's rooms that share a wall with no door in it gets a door on a random edge of that wall. That door is a loop connection, and it doesn't count toward `loops`.

**Stage 4: hidden rooms.** Hidden rooms are placed after every other room, so nothing is ever attached to one. Each gets at most 40 tries. A try takes a sampled pick (`k` 4, `far` 0) among room sites on a d100 at 70 and among corridor sites otherwise, and fits a plain rectangle of `2 + randbelow(2)` by `2 + randbelow(2)` cells against it, with no shaping. The try fails unless, with the new room in place, at least one untouched tile is still reachable for each hidden room owed after it (see "The room count is exact"). The room joins its site through one secret door, which is never stuck or locked. When every try fails, the fallback places the room. Every later stage ignores hidden rooms: they get no loop doors, no connecting passages, no stairs, no alcoves, and no dead-end passages. A hidden room is therefore a dead end and never lies on the way to anything.

**Stage 5: loops.** Loops are added in two passes, up to `loops` in all. Both passes measure paths through every connection except a hidden room's secret door, on the level as it stands, so each loop added shortens later paths.

1. **Connecting passages.** From each floor cell that isn't in a hidden room, look east and then south along up to 7 rock cells for the first cell that isn't rock. A candidate is such a run of 2 to 7 rock cells that ends at a floor cell outside every hidden room. Shuffle the candidates and try them in that order, adding at most `min(loops, max(1, room_count // 5))` passages and measuring at most 60. A candidate is skipped without a measurement when any of its cells is no longer rock, a corridor cell lies one or two cells to either side of any of its cells, either end is a junction, or both ends are in the same room. It qualifies when the path between its ends is at least `loop_min_path + 2` steps plus twice the candidate's length. The passage joins its start by a door when the start is a room and by an open edge otherwise, so the passage is always reachable. It joins its far end by a loop door when that end is a room and by an open edge otherwise.
2. **Doors in shared walls.** A candidate pair is two rooms, or a room and one corridor cell, outside every hidden room, that share a wall with no connection in it. For each pair, in the scan order of its first shared edge, draw one random edge of the shared wall. Shuffle those edges, then move every edge with a room side of 6 cells or more and exactly one exit to the front, keeping the order otherwise. Try them in that order until `loops` loop connections are placed or the two passes together have measured `4 * room_count + 40` paths. An edge is skipped without a measurement when either side is a junction. It gets a loop door when the path between its two sides is at least `loop_min_path` steps.

**Stage 6: doors.** Every door placed so far, except a hidden room's, is rolled once, in the order of its edge key (see "Numbering and output order"). Each roll is a d100 for stuck, at `stuck_door_between_rooms_chance_pct` when both sides of the door are room cells and at `stuck_door_chance_pct` otherwise. A loop door then draws `r = randbelow(100)`: below `locked_door_chance_pct` it is locked, and below `locked_door_chance_pct + secret_door_chance_pct` it is otherwise secret and not stuck. Every die is rolled whatever the chance, 0 and 100 included, so the door rolls always make the same draws, and changing only the stuck odds changes nothing on the map but the doors. Locked and secret doors block the path that numbers the rooms, places the stairs, and decides where the last dead-end passages and alcoves attach, so changing those odds can change the room numbers, the stairs cell, those last pieces, and the draws they make. A door placed by a later stage is rolled the same way when it is placed, and none of those is a loop door. A hidden room's door is secret and nothing else. A door is an `Edge` of kind `door` with a `DoorSpec` whose `kind` is `"secret"` or `"normal"`, with `locked` and `stuck` from the roll, and every other `DoorSpec` field keeps its default.

**Stage 7: stairs down.** The stairs go where the path from the arrival cell is longest, through open edges and plain doors only. Scan every floor cell, apart from the arrival cell and hidden rooms. A corridor cell of degree 1 is a candidate scored by the length of its path. Each rock cell beside the scanned cell that has no corridor cell beside it, other than the scanned cell, is a candidate scored by the length of the scanned cell's path plus 1, plus 2 more when the rock cell's other three sides are rock or off the grid. The highest score wins, and the first in scan order wins a tie, with a cell's own candidacy before its sides'. A rock candidate becomes a passage that starts there and runs up to `randbelow(3)` cells more, straight on, joined by a door when it leaves a room and by an open edge otherwise, and the stairs are on its last cell. If the level has no candidate at all, the stairs go on the corridor cell, other than the arrival cell, with the longest path.

**Stage 8: dead-end passages and alcoves.** Dead-end passages are added last, so no loop or stairs can use them. Their number is `dead_end_passages`, or `1 + randbelow(2)` when that is `None`. The candidates are the sites, apart from the arrival cell's and the stairs cell's, on corridor cells of degree exactly 2 and on rooms below their exit limit, in two lists, each shuffled. Each of at most 80 tries takes the next site from the corridor list when only it has sites left or when both do and a d100 at 65 passes, and otherwise from the room list. A corridor site whose degree is no longer 2 is skipped. The passage runs straight for up to 5 cells, stopping before the first cell that breaks a corridor rule or has a floor cell beside it other than the cell before it. It needs at least 2 cells, and it is cut to `2 + randbelow(n - 1)` of its `n` cells. When it has 3 or more cells, a d100 at 35 bends it at its end: it turns left or right (a coin) and runs up to 2 more cells by the same rule, keeping `1 + randbelow(m)` of the `m` it found. It joins its site by a door when the site is a room and by an open edge otherwise.

Alcoves follow, up to `alcoves` of them. The candidates are the room sites of rooms below their exit limit, shuffled, and a room gets at most one alcove. Each of at most 80 tries runs `1 + randbelow(2)` cells straight out by the same rule and needs at least one. It joins the room by an open edge on a d100 at 30 and by a door otherwise.

**Rules against snakes, blocks, tangles, and hubs.** Growth by accretion is prone to four failures, and these rules prevent them.

- **Against one long snake.** Sites are scored by the rock they face, so growth branches toward open rock instead of extending the newest piece. Suites and rows attach several rooms to one place.
- **Against one solid block.** The spine places its rooms at the ends of long passages into unexplored rock before infill begins, and passages with rooms remain a large share of infill.
- **Against corridor tangles.** A new corridor cell must be rock, must not lie beside any corridor cell or any cell of its own passage except the cell it continues from, and must not have a corridor cell two cells to either side of its direction of travel, which would leave two parallel corridors one rock cell apart. A planned passage is rejected when more than 3 of its cells lie beside a room cell other than the cell each one continues from. Each leg of a passage is at least 2 cells, except the arrival passage and the stairs passage.
- **Against hub rooms.** No piece attaches to a room at its exit limit or to a junction, so growth never gives a corridor cell four connections, and the last stage follows the same limits. Loop connections skip junctions but ignore the exit limits, so a room can end with more exits than its limit.

**The room count is exact.** Growth stops when `room_count - hidden_rooms` rooms are placed, and the hidden-room stage stops when `room_count` rooms are placed. No piece places more rooms than are still owed, because a row and a wing are cut down to the rooms remaining.

A piece is placed only if, afterward, the number of untouched tiles is at least the number of rooms still owed, hidden rooms included. This is the tile rule. The arrival cell and its passage touch at most three tiles, and the up-front check leaves far more tiles than rooms, so the rule holds when growth begins.

The fallback places one room with no draw, and it depends on the tile rule. Growth calls it after 60 failed attempts in a row and when its attempts run out. The fallback searches outward through rock from the floor, breadth first, seeded with the rock cells beside floor cells outside hidden rooms in scan order, and takes the first untouched tile it reaches as a 2 by 2 room. Such a tile exists because the rule guarantees one for each room owed, and the search reaches it because every region of rock borders the floor. When the tile lies against the floor, the room joins it by a door. When it doesn't, the fallback digs a corridor to it along the route the search took, joined to the floor by a door when it starts at a room and by an open edge otherwise, and the room joins the corridor by a door. Every cell of that route was reached before any untouched tile, so the route touches no untouched tile, the placement uses exactly one tile for one room, and the rule still holds afterward.

A hidden room can't be a site, so rock that only a hidden room borders is lost to later hidden rooms. A hidden room is therefore placed only if, with it in place, at least one untouched tile for each hidden room still owed is reachable through rock from something that isn't a hidden room. For a hidden room, the fallback takes the first of its nearest 12 tiles that passes that test, with the room joined by a secret door. If none passes, it places the room as an ordinary room, and the level has one hidden room fewer than the setting. This isn't expected on a grid that passes the up-front check, but nothing rules it out, so a level can have fewer hidden rooms than `hidden_rooms`. The hidden room ids in the result are the hidden rooms the level actually has, so read them from the result instead of assuming their count.

**It always finishes.** Every loop in the procedure has a fixed cap:

- Growth makes at most `60 * room_count + 100` attempts, plus at most `room_count` fallback placements.
- Each hidden room gets at most 40 tries before the fallback places it.
- The connecting-passage pass measures at most 60 paths, and the shared-wall pass stops when the two together have measured `4 * room_count + 40`.
- Dead-end passages and alcoves get at most 80 tries each.
- A sampled pick makes at most `4k` draws, and fitting a room tries at most 8 sizes.

Each attempt, fallback placement, and path measurement costs at most a fixed number of passes over the grid and one sort of the sites, so the total work is bounded by a constant times `room_count * A * log(A)`, where `A` is `width * height`. Nothing retries without a bound, and a hang would be a crash.

**Geometry guarantees.** Each of these follows from the procedure, and each is tested as a property over seeds:

- The level passes `validate_adventure` when wrapped in an adventure.
- Every room that isn't hidden, and every stair, is reachable from the arrival cell through open edges and plain doors. Every piece that growth, the fallback, the stairs stage, and the last stage place is joined to the floor by an open edge or a plain door when it is placed, and never to a hidden room. A connecting passage has a plain door or an open edge at its start. Locked and secret doors stand only on loop connections, which join cells that were already connected, and on hidden rooms. So a locked door is never the only way to anything, and a secret door is the only way only to a hidden room. A stuck door can be on the only way, because forcing it is the SRD's procedure for getting through.
- Every hidden room is reachable once secret doors count, because its one secret door joins it to a cell that the previous guarantee covers.
- The arrival cells, the entrance and every stair landing, are corridor cells outside every room. The arrival cell is made corridor before any room exists, a room is only ever made from rock, and the stairs cell is an existing corridor cell or a rock cell that the stairs stage makes corridor.
- No edge is written on the level's outer boundary (issue #670). An edge is written only between two cells on the grid: two cells of one room, consecutive cells of a corridor, or a site's cell and its front cell, which the procedure has checked is on the grid.
- No room has fewer than 4 cells.
- The level has exactly `room_count` rooms, and the hidden room ids name every room that is hidden.
- The same settings, arguments, and stream state give an identical result.

**Numbering and output order.** The rooms that aren't hidden are numbered from 1 in order of distance from the arrival cell. A room's distance is the length of the path to its nearest cell, through open edges and plain doors. The hidden rooms take the numbers after them, in order of their own distance, on a path that also crosses each hidden room's secret door. So a client that shows room numbers never gives a hidden room away through a gap in the numbers near the entrance. Within each group, a tie goes to the room whose first cell has the smaller `y`, then the smaller `x`. Room `n` is the `AreaSpec` whose `id` is `"{n}"`, the key number as a string. Its `name` is `"{n}"`, or `"{level}-{n}"` in a dungeon of more than one level, where `level` is the level's number. Its `cells` are sorted by `y`, then `x`, so its first cell, where the session puts a lair hoard, is the leftmost cell of its top row. Its other content fields keep their defaults. No two rooms share a cell. `LevelSpec.areas` lists the rooms in number order. `LevelSpec.edges` has one entry for each open edge and each door, keyed by `edge_key`, in ascending order of the key cell's `y`, then `x`, then side, with `north` before `west`. Walls have no entry. `LevelSpec.transitions` lists the up stairs first, then the down stairs. Every other `LevelSpec` field keeps its default.

**`GeneratedLevel`.** A frozen model in `osrlib.crawl.generation`, which documents never serialize. It has three fields:

- `level`: the `LevelSpec`.
- `stairs_down`: the cell the stairs stage chose, as a `Position`. `generate_dungeon` puts the down stairs there. On a level you use alone, it is where you can put a way down of your own.
- `hidden_room_ids`: the ids of the level's hidden rooms, in number order. It can be shorter than `hidden_rooms`.

**`generate_level`.**

```python
def generate_level(
    settings: LayoutSettings,
    *,
    stream: RngStream,
    number: int = 1,
    arrival: Literal["edge", "anywhere"] = "edge",
) -> GeneratedLevel
```

It lays out one level, numbered `number`, with its `entrance` on the arrival cell and no transitions. Use `"edge"` for a level the party enters from town and `"anywhere"` for a level the party enters by stairs. It raises `ValueError` when `number` is below 1 or `arrival` is neither value.

**`GeneratedDungeon`.** A frozen model with `dungeon`, the `DungeonSpec`, and `hidden_room_ids`, one tuple of hidden room ids for each level, top first.

**`generate_dungeon`.**

```python
def generate_dungeon(
    settings: LayoutSettings,
    *,
    dungeon_id: str,
    streams: Sequence[RngStream],
    top_level: int = 1,
    name: str = "",
) -> GeneratedDungeon
```

It lays out one level for each stream, numbered from `top_level` down, each from its own stream, so a level's layout never depends on another's draws. Level `top_level + i` lays out exactly as `generate_level(settings, stream=streams[i], number=top_level + i, arrival=a)` would, where `a` is `"edge"` for the top level and `"anywhere"` for every level below it. Then `generate_dungeon` changes three things. Only the top level keeps its `entrance`. Each level with a level below gets one `stairs_down` transition on its `stairs_down` cell, leading to the arrival cell of the level below, facing that landing's facing. Each level with a level above gets a `stairs_up` transition on its arrival cell, leading to the `stairs_down` cell of the level above, facing that landing's facing. A landing's facing is its first side, in the order north, east, south, west, that has a connection. Every landing has one, because the arrival cell and the stairs cell are corridor cells. With more than one level, each room's name takes its level as a prefix. The dungeon's `id` is `dungeon_id`, its `name` is `name`, and `levels` lists the levels top first. Each level has one stair down in this version. It raises `ValueError` when `dungeon_id` is empty, `streams` is empty, the same stream object appears in `streams` more than once, or `top_level` is below 1.

A dungeon whose top level isn't 1 validates and plays: `EnterDungeon` puts the party on the first level in `levels` that has an entrance, and the level's number selects its wandering table and its unguarded treasure, so a dungeon for higher-level characters can start on the deeper tables.

**Room contents table.** `roll_room_contents(stream, *, table: StockingTable | None = None)` rolls on `table` when given and on the compiled table otherwise, with the same draws. `stock_area` gains `contents_table: StockingTable | None = None`, which it passes on as that table. Its draws and their order don't change, because that order is part of the determinism contract. The room-contents odds are an authoring setting, not a rule of play, so `Ruleset` has no flag for them.

**Room traps.** The SRD's six example room traps compile through `tools/srd_compile` into the shipped data, because SRD-derived values are OGL data, not constants in MIT code. A new module `osrlib.core.dungeon_design` holds the models, since `osrlib.core.tables` and `osrlib.core.treasure` can't import `SaveSpec` without an import cycle. `DungeonDesignTables` has `settings`, the six rows of the "Dungeon Setting" table, and `room_traps`, the six examples in the SRD's order. The new data file is `src/osrlib/data/dungeon_design.json`, its loader is `osrlib.data.load_dungeon_design_tables()`, its compiler module is `tools/srd_compile/dungeon_design.py`, and its overrides file is `tools/srd_compile/overrides/dungeon_design.json`.

A `DungeonSettingRow` has `roll` (1 to 6), `id`, and `name`, the SRD's text. The ids are `crypt_or_tomb_complex`, `natural_caverns`, `settlement`, `subterranean_delving`, `temple`, and `tower_or_fortification`: the name's words before any parenthesis, lowercased and joined with underscores.

A `RoomTrapExample` has `roll` (1 to 6), `id`, `name` (the SRD's bold name), `affects` (`"triggerer"` or `"party"`), `damage_dice`, `save` (a `SaveSpec` or `None`), `kills`, `poison`, `fall_feet`, and `slide` (whether it sends the party to the level below). The parser fills a field from a clause it recognizes, and it raises on any clause it doesn't. An override fills a field the SRD's words leave open, with a `reason` that says the value is osrlib's, and the compiler raises if, after overrides, an example has no `affects` or a falling clause with no `fall_feet`.

| Example | SRD text | Compiled values | Values that are osrlib's |
| --- | --- | --- | --- |
| `falling_block` | "Inflicts 1d10 damage (save versus petrification to avoid)." | `damage_dice="1d10"`, `save` paralysis with `on_save="negates"` | `affects="triggerer"`, one block on one victim |
| `gas` | "Poisonous gas fills the room (save versus poison or die)." | `kills=True`, `poison=True`, `save` death, `affects="party"` from "fills the room" | none |
| `mist` | "Harmless; looks like poison gas." | no effect fields | `affects="party"`, as the gas it looks like |
| `pit` | "Opens up beneath characters' feet, inflicting falling damage on any who fall in" | falling, `affects="party"` from "beneath characters' feet" | `fall_feet=10`, so 1d6 by the SRD's falling rule |
| `scything_blade` | "Swings from the ceiling, attacking for 1d8 damage." | `damage_dice="1d8"`, no save | `affects="triggerer"` |
| `slide` | "Opens up beneath characters' feet, sending them to a lower level." | `slide=True`, `affects="party"` | the landing, which the caller supplies |

`TrapEffect` expresses five of the six exactly. It can't express the scything blade's attack roll, because a trap makes no attack roll. The blade compiles to automatic 1d8 damage, under the SRD's general rule that "Damage inflicted by a triggered trap is usually automatic, without an attack roll", and `docs/adaptations.md` records that, together with the choice of the room trap examples for trap rooms and every value in the last column. The mist has no effect fields, so it springs and harms no one, and the report's example id lets the client describe it.

Stocking turns an example into `TrapSpec(kind="room", trigger="enter", affects=example.affects, effect=...)`, with `chance_in_six` and `resets` at their defaults (the SRD's 2-in-6, and a trap that springs once). The effect takes `damage_dice`, `save`, `kills`, `poison`, and `fall_feet` from the example. A slide's effect has `transition=TransitionSpec(kind="chute", position=<the area's first cell>, to_dungeon_id=..., to_level_number=..., to_position=..., to_facing=...)` from the `SlideLanding`.

**Stocking models.** All three are frozen and live in `osrlib.crawl.stocking`. None is a field of an adventure document or a save.

- `SlideLanding`: where a slide trap drops the party. `dungeon_id` (non-empty), `level_number` (1 or more), `position`, and `facing`.
- `StockedRoom`: one row of the report. `area_id`; `stocked`, the `StockedArea` that `stock_area` returned, or `None` when the area already had content and the function left it alone; and `trap_example`, the `RoomTrapExample` id on a trap room, else `None`.
- `StockedLevel`: `level`, the stocked `LevelSpec`, and `rooms`, one `StockedRoom` for each area in `LevelSpec.areas` order, so a client can line the rows up with the areas.

**`stock_level`.**

```python
def stock_level(
    level: LevelSpec,
    *,
    catalog: MonsterCatalog,
    stream: RngStream,
    table: EncounterTable | None = None,
    contents_table: StockingTable | None = None,
    slide_landing: SlideLanding | None = None,
    trap_examples: tuple[str, ...] | None = None,
) -> StockedLevel
```

It stocks every area of any valid level in `LevelSpec.areas` order, whether the generator drew it or you drew it by hand, in an editor, or with a model. A test stocks a level that the generator didn't make. An area that already has an `encounter`, a `treasure`, a `trap`, or any `features` keeps them, draws nothing, and gets a row with `stocked=None`. For each other area it calls `stock_area(level.number, catalog=catalog, stream=stream, table=table, contents_table=contents_table)` and applies the result:

- A monster room gets the `encounter`. A monster room whose roll produced an NPC party gets nothing on the area, because a keyed encounter can't hold one, and the row contains the `npc_party` marker.
- An empty room with treasure gets the unguarded `treasure`.
- A trap room keeps its unguarded `treasure` when it rolled one and gets a room trap. After `stock_area`'s draws for that room, one draw, `randbelow(len(eligible))`, picks the example from the eligible list: the examples in SRD order whose ids are in `trap_examples` (all six when it is `None`), with `slide` left out when `slide_landing` is `None`. Treasure traps are out of this version.
- A special room gets no content, and its row's `contents` is `"special"`, for the client to design.

The new `LevelSpec` equals the old one except for those three fields of the stocked areas. Before its first draw it raises `ValueError` when the encounter table it would roll on (`table`, or the compiled table for `level.number`) lists a monster id that `catalog` lacks, the check `stock_area` makes, when `slide_landing.level_number` isn't greater than `level.number`, when `trap_examples` is empty or holds an id that isn't one of the six, or when the eligible list would be empty because `trap_examples` allows only the slide and there is no landing. The `trap_examples` limit exists for a client that wants to leave out an example: the gas is save or die for the whole party, which a client for new players may not want. It doesn't check the landing's cell against a level it can't see, and `validate_adventure` checks it once the levels are in an adventure.

**Size presets.** `generate_adventure` takes a size, and each size is a private preset of `LayoutSettings` and a level count. Every field the table doesn't name keeps its default.

| Size | Levels | Grid | Rooms per level | Rooms in all |
| --- | --- | --- | --- | --- |
| `small` | 1 | 30 by 30 | 13 | 13 |
| `medium` | 2 | 32 by 32 | 17 | 34 |
| `large` | 3 | 40 by 40 | 25 | 75 |

Each preset gives the layout about 60 cells of grid per room, the density it is tuned for.

**Streams.** `StreamName` in `core/rng.py`, where every stream name lives, gains `GENERATION_SETTING = "generation_setting"`, `GENERATION_LAYOUT = "generation_layout"`, and `GENERATION_STOCKING = "generation_stocking"`. No session draws from them. `generate_adventure` makes each stream with `RngStream.from_seed_material(seed, key)`. The setting's key is `"generation_setting"`. Level `n`'s layout key is `"generation_layout:{n}"`, and its stocking key is `"generation_stocking:{n}"`, with `n` the level's number. So a stocking setting never changes the map, one level's draws never change another level, and passing a setting draws nothing at all.

**`generate_adventure`.**

```python
def generate_adventure(
    *,
    name: str,
    town: TownSpec,
    seed: int,
    size: Literal["small", "medium", "large"] = "small",
    top_level: int = 1,
    setting: str | None = None,
    dungeon_id: str = "dungeon",
    contents_table: StockingTable | None = None,
    trap_examples: tuple[str, ...] | None = None,
    lairs: bool = True,
) -> GeneratedAdventure
```

It runs the SRD's steps in this order:

1. The setting: the row whose `id` is `setting`, or, when `setting` is `None`, the row for `randbelow(6) + 1` on the setting stream. It changes nothing mechanical in this version.
2. The map: `generate_dungeon` with the size's preset, `dungeon_id`, `name` as the dungeon's name, `top_level`, and one layout stream for each level.
3. The stock, level by level, top first, with each level's draws on that level's stocking stream:
    1. The lair, when `lairs` is true. The lair is the room farthest from the level's arrival cell that isn't hidden, which is the highest-numbered room that isn't hidden. The eligible rows are the rows of the compiled encounter table for the level's number that have a monster entry, where `plan_treasure_ref(template.treasure)` gives lair treasure for every monster id the entry lists. Every compiled table has such rows, and a test checks that. One draw, `randbelow(len(eligible))`, picks the row. The count follows as `stock_area` rolls it (the row's `count_fixed`, or its `count_dice` rolled, and at least 1), then `select_encounter_individuals` picks the individuals. The room gets `KeyedEncounter(monsters=..., hoard=True, in_lair=True)`. The SRD's room dice alone leave a level without a room that reads as its goal, so the lair is osrlib's choice and goes in `docs/adaptations.md`.
    2. The rooms: `stock_level` with `load_monsters()` as the catalog, the compiled encounter table for the level's number, `contents_table`, and `trap_examples`. It leaves the lair alone, because the lair already has an encounter. A level with a level below gets a `SlideLanding` from its `stairs_down` transition: that transition's `to_dungeon_id`, `to_level_number`, `to_position`, and `to_facing`, so a slide lands on the up stairs below.
    3. The hidden rooms' treasure. A hidden room always contains treasure. Each hidden room that has no `treasure` gets `treasure=AreaTreasureSpec(unguarded=True)`, even when its monsters have `hoard=True`, because a hoard can roll nothing: a monster such as a wolf keeps no lair treasure type, and every entry of a treasure type is a percentage chance. The session rolls the SRD's unguarded treasure for the level when the party first enters. This step draws nothing. The SRD says nothing about treasure in hidden rooms, so this is osrlib's choice and goes in `docs/adaptations.md`.
4. The NPC parties: for each row with an `npc_party`, in level order then row order, a `TriggerSpec` with `id` `"npc-party-{level}-{area_id}"`, `when=AreaEnteredPattern(dungeon_id=dungeon_id, level_number=level, area_id=area_id)`, and one consequence, `SpawnNpcParty(party_kind=kind, count_fixed=count, distance_feet=feet)`. Here `feet` is 10 times one less than the longer side of the bounding box of the area's cells, the far side of the room. The trigger keeps the defaults: no conditions, no chance, no narrative, and not `repeatable`, so it fires on the party's first entry. The session plays triggers only when an `Interpreter` is registered, so a client that wants the NPC parties registers one.
5. The adventure: `Adventure(name=name, town=town, party=PartySpec(min_level=top_level, max_level=<the bottom level's number>), dungeons=(dungeon,), triggers=...)`, with every other field at its default. The party range is the top and bottom level numbers, because the SRD matches a monster's Hit Dice to the dungeon level ("Normally, 1 HD monsters live in the 1st level of a dungeon, 2 HD monsters in the 2nd level, and so on."), so a party of level-1 characters belongs on level 1. The `description`, `hooks`, area descriptions, and `guidance` stay empty, because osrlib writes no prose. The adventure has no quests and no triggers other than the NPC party spawns.
6. The check: `validate_adventure(adventure, load_monsters(), load_equipment())`. A generated adventure that fails it, or that validates and then makes a session raise, is a crash.

It returns `GeneratedAdventure`, a frozen model with these fields. The last three have one entry for each level, top first.

- `adventure`: the validated `Adventure`.
- `setting`: the `DungeonSettingRow`.
- `levels`: the `StockedLevel` for each level, whose `level` is the adventure's level.
- `hidden_room_ids`: the ids of each level's hidden rooms, as `GeneratedDungeon` reports them. A level can have fewer hidden rooms than its preset asks for, and this field gives the actual ones.
- `lair_room_ids`: the id of each level's lair, or `None` for every level when `lairs` is false.

Before any draw it raises `ValueError` when `name` isn't a string, `seed` is outside 0 to `2**128 - 1`, `size` isn't one of the three, `top_level` is below 1, `setting` is neither `None` nor a setting id, `dungeon_id` is empty, `town.travel_turns` names a dungeon other than `dungeon_id`, `contents_table` is neither `None` nor a `StockingTable`, or `trap_examples` is empty, holds an id that isn't one of the six, or allows only the slide, which the bottom level can't hold.

**Out of this version.** The generator makes no quests, no treasure traps, and one stair down per level, and the dungeon setting changes nothing mechanical. Issue #688 lists the ideas deferred from this version, each of which can be added without a breaking change.

## Extension points

The library implements B/X; game-design systems with no SRD basis (achievements, story progression, dialogue, and anything beyond the authored quest surface) belong to the game. What the library owes them is deterministic, serializable hooks:

- **Event listeners.** Games register listeners on the session; they run in registration order after each command, may emit their own events (appended to the same `CommandResult`), and persist their state through the session's listener-state store, which is snapshotted into saves. Saves containing game-registered listener state are portable only to that game, which owns its migration.
- **Session flags.** A string-keyed, serialized flag store on the session, mutated through commands and readable by dungeon content (a lever in room 3 opens the portcullis in room 12) and game logic alike. Flag changes emit events like everything else.

A quest tracker is the canonical proof of this surface: the Phase 5 example crawler implements its fetch quest in its own game code (listeners, flags, referee commands), demonstrating that games need no library changes for game-design systems. The authored quest layer rides that proof rather than replacing it: the library's interpreter is an ordinary listener driving ordinary logged commands, first-party only because every adventure wants one. Phase 15 retires the example's hand-rolled listener by authoring the same quest as adventure data.

## Persistence, replay, and versioning

A save file contains the full game state (including registered listener state and session flags), the accepted-command log, the event log, the master seed, the `schema_version`, and the exact engine version.

- A saved game restores from state alone; the logs are records, not dependencies. The event log may therefore be compacted (save = state + optional log tail) without affecting correctness.
- A replay is seed + accepted-command log, and is valid only under the same engine version: any rules change may legitimately alter outcomes, and replaying under a different engine version is an explicit, detectable error rather than silent divergence.
- Replays reproduce engine state exactly with or without listeners, because listeners never mutate game state: their reactions were issued as ordinary commands and are already in the log. Re-registering an observe-only listener during a replay reproduces its state too; a listener that reacts by issuing commands (the interpreter above all) must not be registered during a replay, because the log already carries every command it issued live and a second issuer would issue them again.
- A standing test guarantees that `load(save)` and `replay(seed, commands)` produce identical state for every golden scenario.
- A tactical round spans many commands, so a save can fall in the middle of one. `BattleState.grid` contains the battlefield, every combatant's square and facing, and a `TacticalRound` with everything that the round needs from one command to the next: the order, who has acted, declared and disrupted casts, retreats, gaze defenses, and the side's phase. A game saved and loaded at any command boundary continues exactly as the uninterrupted game, and a replay from the seed and the command log reaches the same state.

Schema versioning: saves, commands, and events share a single monotonically increasing integer `schema_version`, independent of the package version.

- Within a version, changes are additive only: new event types, new message codes on an existing event type, new optional fields, and new values of serialized enums. An older artifact never contains the new value, and a newer artifact failing on an older reader is the same accepted risk as a new event type. Renames, removals, semantic changes, and changes to existing wire values bump the version.
- Loading an older save runs ordered migrations (chained n → n+1). Loading a save newer than the library understands fails fast with a clear error.
- Consumers must ignore unknown event types, unknown message codes, and unknown fields, so additive growth never breaks a front end or narrator built against an older schema. A load keeps an event it can't type, whether for its type or for its code, as the raw record, and the next save writes it back.
- Session metadata exposes the library's `schema_version`, so a front end can handshake and detect a mismatch it can't tolerate.

## SRD data pipeline

`tools/srd_compile/` parses the markdown files in `srd/` into JSON checked into `osrlib/data/`. The scrape is consistently structured, which makes this tractable:

- **Monsters** (~200 stat blocks): stat-block tables (AC, HD, attacks, THAC0, movement, saves, morale, alignment, XP, number appearing, treasure type) plus bulleted special abilities. Numeric fields are fully parsed (including forms like `6+3*` HD and dual `4 [15]` AC); special abilities are captured as structured tags plus original prose. Breath weapons carry their shape, area, and effect, including non-damage forms like the sea dragon's save-or-die spittle. Counts come from stat blocks, not files: variant monsters (Beetle, Fire; Snake, Pit Viper) live as sections inside combined pages, and every stat block gets its own resolvable ID so encounter tables can reference variants directly.
- **Spells** (~130 Classic): level, class list, duration, range, targeting (self, single, up-to-N, HD budget, area shape and size, gaze), and effect prose; mechanical effects get structured tags where automatable.
- **Classes** (7): requirement tables, full level progression tables (XP, HD, THAC0, five save categories, spell slots), the thief skill progression table (d% skills plus hear noise), and allowed armour/weapons and class abilities.
- **Equipment and magic items**: weapons (cost, weight, damage, qualities, material: silver matters), armour, adventuring gear, mounts, vehicles; magic item generation tables plus per-item mechanics from the individual item pages.
- **Tables**: attack matrix, turning undead, reaction, morale, treasure types, ability modifiers, the language list, encounter tables by dungeon level (whose number-appearing values override the monster description's), dungeon stocking and unguarded-treasure tables by dungeon level, the dungeon setting table and the example room traps, NPC adventurer class/level and alignment tables.

Pipeline rules:

- Output is deterministic and diff-reviewable; regeneration is a one-command `uv run` task, and CI regenerates and fails on any diff so `srd/`, the compiler, and `osrlib/data/` cannot silently drift.
- Bad or ambiguous parses are corrected by patch files in `tools/srd_compile/overrides/`, merged after parsing with provenance recorded in the output (e.g. the dungeon encounter table's "Basic Adventures" typo for Basic Adventurers). `osrlib/data/` is never hand-edited.
- Adventure-bundled monster, item, and spell templates are adventure data, not SRD data: the shipped catalogs stay frozen and generated, and bundled templates never merge into them. They join per-session through the adventure document that carries them.
- Every generated file validates against the typed models at build time; tests assert entry counts and spot-check known values (e.g. Troll is AC 4 [15], HD 6+3*).
- Where prose can't be mechanized (e.g. referee-judgment abilities), the data keeps the prose and a `manual` tag so games and narrators can still present it.

## Rules scope

The kernel implements B/X procedures rules-as-written:

- Ability scores 3d6, with 4d6 drop lowest as a `Ruleset` house rule, modifiers, prime requisite XP bonuses/penalties; the sub-par test on a roll (every score 8 or less, or two or more 5 or less), which osrlib reports and never acts on; the creation-time adjustment step (lower STR/INT/WIS two-for-one into a prime requisite, floor 9, class restrictions such as thieves keeping STR); ability checks (1d20, equal-or-under succeeds, ±4 easy/hard modifiers; natural 1 succeeds, natural 20 fails, inverted from attack rolls) and STR-based open-doors checks
- Character creation, starting gold and equipment, alignment, languages; optional re-roll of 1 or 2 starting hp as a `Ruleset` flag, and maximum first-level hp as a `Ruleset` house rule that throws the same dice
- The attack matrix shipped as data (its clamping differs from plain THAC0 arithmetic, which becomes the `Ruleset` variant); natural 20 always hits, natural 1 always misses, minimum 1 damage on a hit; descending and ascending AC both supported
- Combat round sequence: declaration, side initiative (individual as option), movement, missile, magic, melee; slow weapons act last; weapon qualities executed in resolution: two-handed (no shield), brace and charge doubling, optional reload, and splash weapons: burning oil (must be lit; creatures with fire attacks are immune) and holy water (harms only undead), dousing the target for two rounds as a timed effect; unarmed attacks (1d2)
- Range bands with missile modifiers (+1 short, −1 long, impossible beyond long); melee only at 5' or less; fighting withdrawal (half speed) and retreat (attacker gains +2 and ignores the shield)
- A shared targeting model for spells, breath weapons, and thrown weapons: self; single target; up to N targets, where N may be rolled (*hold person* takes 1d4 of a group) and a mode may carry its own save modifier (its single-target form imposes −2); HD budgets (sleep's 2d8 HD: weakest first, sub-1 HD rounded up to 1, fixed hit-point bonuses dropped); geometric areas (radius, line, cone, cloud); and gaze: per-round exposure to each engaged combatant unless averting eyes. Each affected target resolves its own save when the effect allows one (sleep grants none), with half-damage-on-save carried in the effect's data
- Damage-type and weapon-material resolution: silver-or-magic-only, magic-only, and fire/acid-only immunities as monster tags checked at damage time, with weapon material and enchantment on items; immunities are graded: immune outright, or automatic save against similar attack forms (a red dragon ignores burning oil and auto-saves against *fire ball*); the optional 5+ HD counts-as-magical rule as a `Ruleset` flag
- Saving throws (death, wands, paralysis/petrification, breath, spells)
- Damage, healing, and death: death at 0 hp or less, natural healing (1d3 hp per full day of uninterrupted rest: an interrupted day heals nothing), instantaneous magical healing that combines with natural, and slowed-healing modifiers (mummy curse, disease); falling damage (1d6 per 10')
- Equipment destruction when death comes from a destructive attack (lightning bolt, dragon breath), with magic items saving to survive on the owner's save values plus the item's own combat bonus (the SRD makes this save referee-optional; it defaults on behind a `Ruleset` flag)
- Energy drain: level loss as the symmetric counterpart of leveling, with HP, saves, THAC0, and spell slots recomputed, XP set halfway between the old and new levels, and the drained-to-zero terminal state
- Morale (2d6 vs ML at first death and half-side casualties; ML 2 or less never fights, ML 12 or more never checks, two passed checks end checking), NPC/monster reaction (2d6, CHA-modified)
- Spell memorization and casting for divine and arcane casters; spell disruption (a declared caster who is hit or fails a save before acting loses the spell as if cast, and so does a caster whose declaration the magic phase judges again and refuses); turning undead
- Thief skills as a percentile subsystem (climb sheer surfaces, find/remove treasure traps, hide in shadows, move silently, open locks, pick pockets; hear noise on d6), plus back-stab, read languages, and scroll use
- Demi-human class abilities: infravision, detection checks (secret doors, construction tricks, room traps), ghoul-paralysis immunity, halfling hiding (2-in-6 in dungeons, 90% outdoors) and missile/AC/initiative bonuses
- Monster category tags consumed by targeting and effects: person (human-like, up to 4+1 HD, the *charm person*/*hold person* domain), undead (turning target, mind-effect immunities, exempt from *sleep*), enchanted. *Sleep* itself is not person-limited: it takes any living creature within its HD bounds
- XP: 1 gp = 1 XP for recovered treasure; monsters by HD plus special-ability asterisk bonuses, where "defeated" includes routed, outsmarted, or captured; awards divided evenly among survivors; a single award raises a character at most one level (excess XP stops 1 shy of the second)
- Encumbrance (none/basic/detailed as `Ruleset` options), movement rates
- Game clock and timed effects: spell durations, poison, disease, potion effects, light sources, conditions
- Treasure generation, magic items, gems and jewellery

The crawl framework implements the dungeon adventuring procedures:

- Exploration turns (10 minutes) and combat rounds (10 seconds) on a shared clock
- Adventure structure: adventures containing multi-level dungeons with keyed areas, and the base town anchoring return-to-safety and safe rest
- Grid dungeon model: 10' square cells with wall/door edges, stairs and level transitions, party position and facing (Bard's Tale first-person convention), explored/visible flags for the front end; movement rates convert from feet (120'/turn exploring = 12 cells)
- Movement rates, light sources and durations (torch 6 turns, lantern 24), rest requirements, rations and water consumption
- Searching for secret doors and traps and listening at doors (X-in-6, race/class-modified); forcing stuck doors on the STR open-doors chance; thief skills plug into the same procedures (open locks, hear noise), preserving the B/X split between room traps (anyone searches) and treasure traps (thief-only find/remove)
- Trap triggering: 2-in-6 chance when the triggering action occurs unless the trap's `chance_in_six` sets its own, damage automatic (no attack roll); a room trap with `resets` set arms itself again after it springs
- NPC adventuring parties as encounter-table entries (Basic/Expert Adventurers): generated by the SRD procedure: composition dice, class/level and alignment tables, treasure types U+V shared among the group, and (Expert parties only) a 5%-per-NPC-level chance per suitable magic-item sub-table with unusable rolls discarded, from the same character model as PCs, then handled as an encounter side like any monster group. High-Level party types appear only on wilderness tables and defer with wilderness; employing NPCs (retainers) remains out of scope
- Wandering monster checks with modifiers for noise, light, and hiding, rolled on the encounter tables for each dungeon level. The encounter procedure covers surprise, encounter distance, reaction, and parley. Monsters can't be surprised by a party carrying light in darkness, or by a party that failed to force a door. Encounter distance is 2d6×10', which is 2d6 cells, capped at the longest straight sight line from the party's cell, since RAW rolls it only "if there is uncertainty".
- Combat space, by default (`combat_mode="abstract"`), has no map (the Bard's Tale convention): each monster group has a distance in feet from the party, built on the kernel's range bands, and each party member has their own distance forward of the party line. Party combat ranks toward a group derive from each member's distance to it, then the round they got there, then marching order, and corridor width caps combatants fighting abreast (2 to 3 in a 10' passage). Both are documented adaptations behind `Ruleset` knobs
- Area-of-effect resolution against that combat space: geometric shapes map deterministically to groups and party ranks (how many of a group a 20'-radius *fire ball* catches, which ranks a breath weapon reaches), including friendly fire when an area overlaps a melee, a documented adaptation with `Ruleset` knobs
- Monster actions resolve through a pluggable action policy: the default follows scripted patterns where the SRD defines them (a dragon opens with breath, then breath or melee with equal chance, three breaths per day) and otherwise picks attacks by range; games and LLM referees can substitute a policy per encounter side
- Evasion and pursuit: evasion only before combat begins, speed comparison, pursuit in rounds at running speed, dropped-treasure and food distractions (3-in-6 for intelligent monsters), running exhaustion after 30 rounds (−2 to attacks, damage, and AC until rested 3 turns)
- Battle state machine wrapping kernel combat: declared spells tracked for disruption, a cast or scroll-read declaration judged again in the magic phase before it resolves, a member who closes and attacks in the same round, a fighting withdrawal or retreat that moves the formation when every declarer makes it and otherwise moves back only the member who makes it, monster groups that close on the nearest member they can see and strike only the members within their reach, morale checks, fleeing and pursuit outcomes, and victory or a total party kill (TPK)
- The tactical battlefield, with `combat_mode="tactical"`: a grid of 5' squares, so a 10' cell is two by two squares, with walls as thin edges between squares and blocked squares. The session derives the field by flooding from the party's cell through open edges and open doors: it takes a keyed room whole, follows a corridor for the encounter distance plus 30', and spans at most 64 cells each way. The squares of a derived field are numbered on the level, two to a cell. Where the flood stops at open floor or an open door the edge is an exit, a closed door on the boundary is a door exit, and a secret door the party hasn't found is a wall. A referee command can hand the open encounter an explicit `Battlefield` instead. Placement takes no draws: the monsters' anchor is the square at the rolled encounter distance in the party's line of sight, inside the area's cells for a keyed encounter, and each side keeps to the squares nearer its own anchor by walking cost. The party forms ranks in marching order behind its anchor, as many abreast as `Party.columns` and the space allow, the monsters fill their ground by walking cost from their anchor, and everyone faces the other side's anchor. A combatant with no room waits off the field and enters when a later round opens. Every combatant occupies one square, whatever its size, a documented limit. Positions end with the battle, and the party stands on its cell as one body again
- The tactical round: `DeclareTacticalRound` declares spells and scroll reads, melee movement for members next to an enemy, gaze defenses, and the weapon that decides slowness, and then initiative is rolled. Under side initiative, `tactical_side_turns` orders the side's block: `phases` moves the side forward through movement, missiles, spells, and melee, so no member moves after another has attacked, and `combatants` gives each member a whole turn in the order the player chooses. Under individual initiative every combatant takes a whole turn in the rolled order, and `EndTacticalTurn(delay=True)` moves the actor to the end of the order, once a round and before the actor has moved or acted. A slow actor's whole turn comes last, and monster groups with a fixed place keep it. `MoveCombatant` moves the actor along a path, `TakeTacticalAction` takes one action structured like a battle declaration, and `EndTacticalTurn` ends the turn. Monster turns run inside the player's commands through a private tactical policy that draws only from the monster-action stream, and a registered `ActionPolicy` is ignored in a tactical battle
- Tactical movement and melee: a straight step costs 2 points and a diagonal step 3, against a budget of the encounter rate in feet times 2/5, and the same measure gives missile and spell range. A diagonal step can't cut a wall corner, an ally's square can be crossed but not stopped in, and an enemy's square blocks. Melee reaches the eight neighbouring squares, and a missile needs a target that isn't adjacent. A combatant next to an able enemy moves only by a declared fighting withdrawal (half rate) or retreat (full rate, no action, attackers +2 and ignoring the shield), never nearer an enemy it stood next to at its first move of the round and ending out of their reach, and a mover who steps next to an enemy stops there. There are no attacks of opportunity and no guarding. A member on a square that touches a door opens or closes it as the turn's action, with `OpenDoor`'s or `CloseDoor`'s checks, except that nobody forces a stuck door in battle. A monster opens a door by the chase's door test, planning its path as if every door it can open stood open, and a field follows the dungeon's door states. A combatant that crosses an exit leaves the fight; when every able member has left, the pursuit begins through the exit with helpless members carried, and a group that fails morale runs for the nearest exit and has fled when every living monster of it has left the field
- Facing and the back-stab on the grid: facing is state, never a command, in eight directions. A combatant faces the way it steps and the target it attacks, and a melee attack turns its target toward the attacker until the target's next turn, unless the attack came from the target's rear arc, the three squares behind it. A melee attack from the rear arc ignores the target's shield, for any attacker. A thief's rear-arc melee attack on a target that another combatant has struck in melee since the target's last turn is a back-stab under `back_stab_engaged_foe`. The surprise free round and the hide in shadows and move silently route back-stab as they do in an abstract battle
- Areas on the grid: single-target and up-to-N spells check range and line of sight between squares, and areas map to squares by geometry, with `aoe_friendly_fire` keeping its meaning. A declared caster doesn't move and takes no other action, keeps the spell if it takes no action at all, and loses the spell at once when an attack hits it or it fails a saving throw before the cast. *Sleep* takes the aimed group's creatures in range and sight; *confusion* and *haste* fill their count nearest the centre first, ties in spawn order; a cone or a line aims at any square other than its user's; *bless* reads "not in melee" as "not next to an enemy"; an area anchored on its caster is centred on the caster's square; *lightning bolt* doesn't bounce; and an effect anchored to a 10' cell covers that cell's four squares, so a *web* or a burning-oil pool catches or burns whoever steps into its cell
- Monsters on the grid: a breath weapon starts at the breather's square as a cone, a line, or a cloud, aimed at the square of a member it sees that catches the most members it sees and the fewest of its own side, with no draw, and the sea dragon's spittle is a 20' cloud centred within 100'. A breath with no range in the data, such as the hellhound's, takes one member in the breather's line of sight. A petrifying gaze reaches the members on the eight squares next to the gazer at the start of its turn, except those whose `TacticalDeclaration.gaze_defense` averts their eyes or uses a mirror. A curse made together, such as the sprites', is led by the monster whose turn it is and ends the turns of the others who join. An NPC band follows `NpcPartyPolicy`'s rules measured on the grid: its casters declare before initiative and can be disrupted, a cure's target holds its square until the cure comes, and NPCs shoot, drink potions, wake sleeping band members, and back-stab by the engaged-foe route. A running group uses no special ability. A fallen monster's body stays on its square, shown in `TacticalView.bodies`, where a member can strike it from a neighbouring square or shoot or throw a flask at it in range and sight, with no attack roll, and a regenerating monster gets up on that square or the nearest free one, or waits off a full field. In both modes a creature's invisibility ends once its attack action has resolved, or when it breathes, joins a curse, or casts
- XP awarded at adventure end per RAW (survive and return to safety), with an immediate-award `Ruleset` adaptation for continuous CRPG play
- Procedural dungeon generation as an authoring tool: the SRD's "Designing a Dungeon" steps, with osrlib's layout for the mapping step, the stocking tables for each room, the example room traps for trap rooms, and osrlib's lair and hidden-room treasure (see procedural dungeon generation)

Out of scope for 1.0 (tracked for later): wilderness and sea adventuring, strongholds and domain play, hirelings/retainers as full NPCs, magical research, Advanced Fantasy content. Generated quests stay out of scope with the authored layer's other exclusions.

## The Ruleset

`core/ruleset.py` defines the `Ruleset` model: every SRD optional rule, every documented adaptation, and every house rule is a named flag with a default. A house rule is a change the SRD doesn't print, and its default is the SRD's procedure, so `Ruleset()` is the SRD as written. The 1.0 flag set, with the flags added since:

- `variable_weapon_damage` (default on): SRD optional rule; off means every weapon deals 1d6
- `individual_initiative` (default off): DEX-modified individual initiative instead of side-based
- `thac0_arithmetic` (default off): replace the attack-matrix lookup with THAC0 subtraction
- `encumbrance` (default `basic`): `none` / `basic` / `detailed`
- `weapon_reload` (default off): SRD optional rule: crossbows fire every other round
- `hp_reroll_at_first_level` (default off): re-roll starting hp results of 1 to 2
- `max_hp_at_first_level` (default off), a house rule: a first-level character's hit die counts as its maximum. The dice are still thrown, so the starting gold roll after them doesn't change
- `ability_score_method` (default `3d6`), a house rule: `3d6` per the SRD, or `4d6_drop_lowest`, which throws four d6 per ability and drops the lowest. NPC adventurers always roll 3d6
- `hd5_counts_as_magical` (default off): SRD optional rule: 5+ HD monsters bypass magic-only immunity
- `magic_item_death_save` (default on): the referee-optional save for magic items on destructive death
- `deprivation_penalties` (default off): adaptation: penalties for going without food/water
- `xp_award_timing` (default `on_return`): `on_return` per RAW, or `immediate` for continuous CRPG play
- `aoe_friendly_fire` (default on), an adaptation knob: areas overlapping a melee catch friends
- `formation_width_limit` (default on), an adaptation knob: the width of the space the party stands in caps combatants fighting abreast
- `failed_trap_removal_springs` (default on), an adaptation knob: a thief's failed treasure-trap removal springs the trap on the thief. Off, the trap stays armed for `TakeTreasure`'s spring roll
- `back_stab_needs_both_skills` (default on), an adaptation knob: a thief who hides in battle back-stabs from hiding only when both the hide in shadows and the move silently rolls pass. Off, either roll is enough. The session makes both rolls under either setting
- `combat_mode` (default `abstract`), an adaptation knob: `abstract` fights every battle without a map, tracking each monster group's distance from the party in feet, and `tactical` fights it on a grid of 5' squares built from the dungeon map. The choice is made in `start_battle`, so every way a battle opens follows it
- `tactical_side_turns` (default `phases`), an adaptation knob for tactical battles under side initiative: `phases` moves the side's block forward through movement, missiles, spells, and melee, as the SRD orders a side's actions, and `combatants` gives each member a whole turn in the order the player chooses. Individual initiative ignores it
- `back_stab_engaged_foe` (default on), an adaptation knob for tactical battles: a thief's melee attack from a target's rear arc is a back-stab when another combatant has struck the target in melee since the target's last turn. Off, a rear-arc attack only ignores the shield, and the surprise free round and hiding stay the thief's routes to a back-stab
- `readying_takes_action` (default on), an adaptation knob: readying a carried weapon or shield in a fight takes the member's action, as a `ReadyItem` in an encounter, which takes the round, and as the `ready_item` declaration and tactical action in a battle. Off, readying is free: `ReadyItem` is also legal in `battle` and `tactical` and takes no time, a declarer readies between an abstract battle's rounds, and on a grid a member in `TacticalView.acting` readies before their action and keeps the action and the movement. A confused member can't ready for free. The player view shows the flag in `EncounterView.readying_takes_action`

Flags are read at resolution time, so a `Ruleset` is fixed for the life of a session (it participates in saves and replays).

## Technology decisions

- **Python ≥ 3.14**, packaged with `uv`, linted/formatted with `ruff`, tested with `pytest`.
- **Pydantic v2** for all models (commands, events, game state, SRD data). Rationale: validation at the data pipeline boundary, native JSON Schema for the FastAPI/LLM consumers, fast serialization. The kernel stays import-light otherwise.
- **SRD data models are frozen.** Play spawns mutable instances from templates (a per-encounter monster from its stat block), so shared data can never be damaged by combat.
- **`GameSession` is not thread-safe by contract.** Wrappers serialize commands per session; the Phase 6 FastAPI example demonstrates a per-session lock.
- **Hot-path discipline.** À la carte kernel functions return plain values; full event-model construction happens under a session. If profiling shows event construction dominating mass simulations, `model_construct` is the sanctioned fast lane.
- **Synchronous API only.** No async facade in-package; async front ends (FastAPI, etc.) wrap the sync `GameSession`, and example usage will be documented.
- No runtime dependencies beyond pydantic if we can help it.

## Testing strategy

- **Golden-seed scenarios**: scripted command sequences with fixed seeds asserting event streams. Assertions are scoped per RNG stream (enabled by the determinism contract) so a spell change doesn't invalidate treasure goldens, and the comparator applies the schema rule: unknown event types and fields are ignored, so additive changes don't break goldens.
- **Save/replay equivalence**: for every golden scenario, `load(state + logs)` equals `replay(seed, commands)`.
- **Abstract battle characterization**: a session command-log golden covers the abstract battle's rules. It merges before any refactor of `battle.py` for the tactical mode and stays the same byte for byte, so a change that alters the default battle fails it.
- **Tactical goldens**: two scripted battles, the milestone battle and a monsters battle, each played under side initiative with each `tactical_side_turns` value and under individual initiative, in `tests/goldens/phase20_tactical_*.json`. `tests/generate_tactical_goldens.py` writes them, and `tests/test_tactical_goldens.py` replays each run's command log and asserts the referee's event stream, the players' copy, the transcript, the streams, the clock, and the final state byte for byte.
- **Tactical save points**: each golden run saved and loaded at every command boundary plays on identically to the straight run, and a replay from the seed and the commands equals both. The fuzzed command sequences include the tactical commands.
- **Geometry properties**: property tests over `osrlib.core.tactical`: a path's cost is the sum of its step costs, the shortest path between two squares is the same on every call, line of sight is symmetric, the reachable squares are exactly those whose shortest path fits the budget, a diagonal step never cuts a wall corner, and every shape covers only squares on the field. A refused call raises `ValueError` and changes nothing.
- **Migration round-trips**: a save written at version n, migrated to n+1, equals a natively created n+1 save.
- **Statistical tests**: chi-square checks over large N for treasure types, reaction rolls, and wandering encounters, so generator bugs that preserve types but skew distributions get caught.
- **Property and invariant tests**: dice parser, encumbrance math, combat invariants (HP within bounds, dead creatures don't act), and fuzzed command sequences: schema-valid random commands must never raise, only reject.
- **Data validation**: generated SRD data validates against models; count and spot-check assertions guard the compiler.
- **Table fidelity tests**: attack matrix, saves, turning, thief skills, and progression tables asserted against the SRD values directly.
- **Example game as integration test**: the `examples/` TUI crawler doubles as an end-to-end smoke test.
- **Generator properties**: each guarantee of procedural dungeon generation is a property test over seeds, capped at a few hundred cases in all: each value of each setting once, plus the combinations that plausibly interact, never the full product. A test checks a refused call by comparing each stream's exported state before and after. A smoke test starts a session on generated adventures and walks them (enter, move, open and force doors, take stairs) without an exception. A test stocks a level that the generator didn't make. No golden file checks a generated dungeon, because output may change between versions.
- **Layout quality floors**: a small set of tests lays out a level with `generate_level` and the `"edge"` arrival for each of a fixed list of 20 seeds at each of the three preset sizes and checks three measures against floors, so a change that turns the layout back into a chain or a grid fails. The floors guard against regression and aren't targets: each sits well below what the layout achieves, and a change that lowers a measure but stays above its floor passes. The measures count every room as one node and every corridor cell as one node, joined by each open edge or door between two different nodes.
    - The share of rooms with two or more exits, over all the levels at a size, is at least 60 percent. The layout achieves about 78 percent.
    - The median number of independent loops (joins minus nodes plus one) is at least 2, 3, and 5 at the small, medium, and large sizes. The layout achieves 4, 5, and 9.
    - The median path length from the arrival cell to the stairs-down cell, through open edges and plain doors, is at least 25, 30, and 38 cells at the three sizes. The layout achieves 39, 46, and 58.

## Licensing

The OSE SRD is Open Game Content under the Open Game License 1.0a (Necrotic Gnome). The repository must:

- Ship the OGL 1.0a text and a correct Section 15 copyright notice alongside the generated data
- Keep library code under its own license (MIT) with the OGL applying to the SRD-derived data
- Avoid implying endorsement; "Old-School Essentials" is a Necrotic Gnome trademark, so compatibility statements must follow their license terms

## Roadmap

Each phase ends with working, tested, documented code.

**Phase 0: scaffolding and contracts.** uv project layout, ruff/pytest/CI, OGL licensing files; `dice` (the expression grammar above), `rng` (PCG64 named streams), and `clock` as the first real code. The determinism contract, event-emission rules, and `schema_version`/engine-version stamping are locked in this phase so every later model obeys them from birth.

**Phase 1: characters.** SRD compiler for classes, ability tables, and equipment; ability scores with the adjustment step, class definitions, character creation, inventory and encumbrance, XP/leveling. Milestone: roll and equip a legal 1st-level party of all seven classes, serialize it with version stamps, level it up.

**Phase 2: combat kernel.** Monster compiler with variant stat blocks and category/immunity tags; attack matrix as data, damage with weapon-material and graded-immunity resolution, range bands, the targeting model (single, multi, HD budget, area, gaze), initiative, saves, morale, damage/healing/death, energy drain, and the effects engine with the core condition set (poison, paralysis, petrification). Milestone: deterministic scripted battles (a party versus 1d8 trolls with regeneration ticking, and a wight fight that drains a level) resolved entirely through kernel calls with full event streams.

**Phase 3: magic.** Spell compiler; memorization, casting, disruption, turning undead; spell durations ride the effects engine; the subset of spells with automatable mechanics wired to real effects, the rest exposed as tagged prose. Milestone: cleric and magic-user play through combat using spells, including a disrupted casting, a *sleep* resolved by HD budget, and a *fire ball* resolved per-target against an explicitly supplied target list (geometry-to-target mapping arrives with Phase 4's combat space).

**Phase 4: the crawl.** Adventure container, multi-level dungeon grid with keyed areas, party, exploration turn loop, light, provisions, and time, searching, trap triggering, wandering monsters with noise/light modifiers (encounter tables re-roll NPC-adventurer entries until Phase 5), encounter procedure, evasion/pursuit/exhaustion, the abstract battle's state machine with the default monster action policy, `GameSession` command/event API with views, save/load with migrations. Milestone: a scripted delve: enter from town, explore two dungeon levels, spring a trap, fight, flee with dropped treasure (hand-placed via keyed-area content; generated hoards arrive in Phase 5), rest, return to safety, replayable from seed + commands and restorable from a save.

**Phase 5: treasure and the loop closed.** Treasure generation, magic items, NPC adventuring parties for the encounter tables (they need treasure types and magic items, hence this phase), end-of-adventure XP awards, the `examples/` TUI crawler. Milestone: a playable minimal dungeon crawl from character creation to leveling up, including a simple fetch quest implemented in the example's own game code on the listener/flags extension surface, proving games don't need library changes for game-design systems.

**Phase 6: API freeze.** API polish (the last free-rename window): the public-surface census, the naming and signature sweep, the import contract, a typing gate, the FastAPI wrapper example beside the Phase 5 TUI as the second front-end proof, and Advanced Fantasy groundwork validated against the data model. After this phase the public surface is final.

**Phase 7: documentation.** The docstring overhaul to shippable new-user quality: development-history language and reviewer-directed rationale purged, runnable examples on the entry points and one cross-seam quickstart (character → adventure → session → events → save), every command documenting its modes, rejection codes, and emitted events, named types with cross-references replacing duck-typed `object` prose, and module docstrings that orient. On top of it, the documentation site (mkdocs-material + mkdocstrings, strict builds) with guides and walk-throughs for both example front ends, the command/event JSON Schema reference, and the README rewrite.

**Phase 8: release.** Release engineering (version 1.0.0, the changelog, packaging audits, the tag-driven trusted-publishing workflow) and publication to PyPI as `osrlib`.

**Phase 9: adventure-bundled monsters.** Adventure documents carry custom monster templates, resolved everywhere the engine resolves template ids; released as 1.2.0.

Phases 10 to 15 deliver authored gates, triggers, and quests (see that section). The dependency chain is 10 → 11 → 14 → 15; phases 12 and 13 are order-independent before their consumers (12 before 15, 13 before 14).

**Phase 10: adventure-bundled items.** Adventure documents carry item templates that join the equipment catalog for their sessions everywhere the engine resolves item ids, mirroring the Phase 9 monster contract; `validate_adventure` resolves item references (caches, grants) against the effective catalog. Milestone: a bundled gear item placed in a treasure cache is taken, granted, and observed by catalog id, and a colliding id is rejected at validation.

**Phase 11: conditions, gates, and narrative blocks.** The condition union (`has_item` with consume-on-success, `flag_equals`, `effect_active`), `requires` on door and level-placed transition specs with the gate-refusal rejection codes and the lock-composition rules, and the narrative-block model in its full three-audience shape, defined at first use and reused unchanged by later phases; `validate_adventure` grows condition item-id checks. Milestone: a golden scenario in which a key-gated door refuses with authored text while consuming no draws and no time, opens once any member carries the key, a toll transition consumes on success, a locked-and-gated door requires both, and a door set open by referee command admits passage until it closes.

**Phase 12: terminal modes.** `SessionMode.VICTORY` with its command-legality rules, and non-battle party wipes routing to `GAME_OVER` (the terminal-state machinery opened once for both changes); victory becomes reachable in Phase 15. Milestone: a trap or deprivation wipe ends the session in game-over, and mode-legality tests hold for victory.

**Phase 13: journal and lifecycle commands.** The engine substrate with no interpreter: the optional `source` field on commands, session-state blocks for trigger fired-marks and the journal, `MarkTriggerFired`, `AddJournalEntry`, and `RecordNote` with their events, the journal in the player view, and persistence of the new blocks. Milestone: save/load and replay rebuild journal and fired-marks exactly, with no listeners registered, and `source` survives the command log.

**Phase 14: triggers and the interpreter.** The trigger spec, authored triggers on the adventure document, and the library-shipped interpreter listener: document-order matching, once-only fired-state, the depth-4 cascade bound with truncation notes, and dropped-consequence recording; `validate_adventure` grows trigger reference checks. Milestone: the lever-opens-portcullis scenario authored as data replays identically with no listeners, and a trigger spawn colliding with an open encounter drops and records its note.

**Phase 15: quests, victory, and the authored example.** The quest spec, the quest lifecycle commands with their state and player-visible events, adventure completion into victory, active quests in the player view, the per-level ambient guidance slot, and quest/objective reference validation; the example TUI crawler registers the interpreter, authors its fetch quest as adventure data, and deletes its hand-rolled listener. Closing deliverable: file the osr-forge issue recording that its overrides schema has no quest surface; quest authoring stays native-project-only until osr-forge grows one in its own repo against this settled schema. Milestone: the crawler's fetch quest (activation, objective completion matched on the idol's catalog id, reward, journal beats, victory) runs end to end as authored data and replays clean.

**Phase 16: documentation refresh.** The technical-writer pass over the post-phase-15 documentation: the staleness sweep, the authored layer's move from the getting-started tutorial into a guides-level home, the front-end walkthroughs brought into the interpreter era, the front-door and vocabulary pass, and the docstring linkage pass. Milestone: a developer who has never seen the repository finds, learns, and correctly uses gates, triggers, and quests from the published site alone, and no published sentence contradicts the shipped library.

**Phase 17: passages.** A passage is a transition the party walks through. The phase adds the `passage` kind and its `side` to `TransitionSpec`, `LevelSpec.passage_at`, the passage branch of `MoveParty`, and the `validate_adventure` refusals. `transition_at` and `UseStairs` ignore passages, and the player view shows a passage's side as open. Passages ship in osrlib 2.0. Milestone: a party crosses a passage pair between two levels and a pair within one level, both ways. A gated passage refuses at no cost and takes its toll when the party passes, and a saved game with passages loads back and replays.

**Phase 18: procedural dungeon generation.** The three layers of procedural dungeon generation, built in three chunks. Geometry and stocking share no code and can be built in parallel. Adventure depends on both. Each chunk's pull request includes its tests, its API reference pages, and a changelog bullet, and everything is additive within the current `schema_version`.

- **Geometry**: `osrlib.crawl.generation` with `LayoutSettings`, `GeneratedLevel`, `GeneratedDungeon`, `generate_level`, and `generate_dungeon`; the property tests for the geometry guarantees, the refused-call checks, and the layout quality floors; and the `docs/adaptations.md` entries for the layout, the door odds, and the hidden rooms.
- **Stocking**: `osrlib.core.dungeon_design` with `DungeonSettingRow`, `RoomTrapExample`, and `DungeonDesignTables`; the compiler module, its overrides, `dungeon_design.json`, and `load_dungeon_design_tables`; the `table` argument of `roll_room_contents` and the `contents_table` argument of `stock_area`; `SlideLanding`, `StockedRoom`, `StockedLevel`, and `stock_level` with its `trap_examples` limit, with tests on hand-drawn levels; and the `docs/adaptations.md` entries for the room trap examples.
- **Adventure**: the three `StreamName` members, the size presets, `GeneratedAdventure`, and `generate_adventure` with the lair on each level and the treasure in hidden rooms; the session smoke test over generated adventures; the `docs/adaptations.md` entries for the lair and the hidden-room treasure; and the guide page under `docs/guides/` for the three layers, with the README's module table.

Milestone: a client generates a small, a medium, and a large adventure from seeds, each validates, and a session walks each one from the entrance through doors and down every stair without an exception. Each level has its lair, every hidden room holds treasure, and the layout quality floors pass. Generating the same arguments twice gives identical documents, a refused call moves no stream, and `stock_level` stocks a hand-drawn level's empty rooms and leaves its authored ones alone.

**Phase 19: module text.** An adventure document holds the text a printed old-school module contains, and each text field is written for one reader. The phase is built as two code chunks in parallel and a guide after them. Everything is additive within `schema_version` 4, and the release is 2.22.0. `docs/phase-19-plan.md` records the evidence and the design.

- **Module text**: `referee_notes` on `AreaSpec`, `ContentPackEntry`, `LevelSpec`, `DungeonSpec`, and `TownSpec`; `name` and `description` on `LevelSpec`, and `description` on `DungeonSpec`; `RefereeSection` and `Adventure.referee_sections`; `RosterEntry` and `Adventure.roster`; and the player view's `ExploredLevelView.name`, `ExploredLevelView.description`, and `DungeonNameView.description`. osrlib reads none of the text.
- **Encounter table dice**: `EncounterTable.dice` and `EncounterTableRow.roll_max`, so a wandering table can roll any dice expression with no modifier and no multiplier whose highest total is 100 or less, with rows that cover every total exactly once; `EncounterTable.row_for_roll`, which finds a roll's row; and `roll_encounter_row`, which the session's wandering check, `stock_area`, and `stock_level` call to roll a table. A `1d20` table draws exactly as before.
- **Guide**: a guide page that maps each part of a printed module to its field and its reader, and the getting-started tutorial, the views guide, and the LLM referee page brought up to date.

Milestone: an adventure with every new text field set loads, validates, saves, and plays. Its player view shows each level's and dungeon's player text once the party reaches it, and no referee text appears in any player view, event, or rejection. A wandering table on `2d6` validates and rolls, a `1d20` table makes the same draws as before with no golden file changed, and an adventure written before the phase loads unchanged.

**Phase 20: tactical combat.** A game that sets `Ruleset.combat_mode` to `tactical` fights every battle on a grid of 5' squares built from the dungeon map, in the style of SSI's Gold Box games, where each combatant has a square and a facing and acts on its own turn. The abstract battle stays the default and doesn't change in behavior. The phase is built in chunks after this spec change, each a pull request with its tests, its `docs/adaptations.md` entries, and its changelog bullet. Everything is additive within `schema_version` 4, and the release is 2.23.0. `docs/phase-20-plan.md` records the SRD basis of each ruling and the design.

- **Characterization**: a session command-log golden covering the abstract battle's rules, with no source change. It runs in parallel with the kernel geometry.
- **Seams**: the geometry the abstract battle's rules helpers read becomes an interface with an abstract and a grid implementation; three resolvers come out of the round handler (a party attack on a named target, a breath on named targets, and one member's magic); the start of a flight is factored out of the ending check; and the door lookups take a position and a direction. Every golden, save fixture, and battle test stays unchanged.
- **Kernel geometry**: `osrlib.core.tactical` with `Battlefield`, squares, an eight-way `Facing`, step and path costs, reachability, deterministic shortest paths, line of sight, the rear arc, and the squares each spell, breath, and wand shape covers, with property tests. It runs in parallel with the characterization.
- **Field**: battlefield derivation from the dungeon map, the reader of door states, the anchors, and placement in `osrlib.crawl.tactical`, as pure functions with property tests over generated levels. It follows the kernel.
- **Skeleton**: `combat_mode`, `SessionMode.TACTICAL`, `BattleState.grid`, the explicit-field referee command, `DeclareTacticalRound`, `MoveCombatant`, `EndTacticalTurn`, initiative, `tactical_side_turns` with both orderings for both sides, monsters that move, exits and flight into the pursuit, save checks, and a minimal view. It follows the seams and the field.
- **Attacks**: `TakeTacticalAction` with melee and missile attacks, facing, the rear arc, the three back-stab routes with `back_stab_engaged_foe`, fighting withdrawal and retreat, hiding, and monster melee and shots.
- **Magic**: casting, turning undead, using and giving items, and waking a member, with shape placement and line-of-sight targeting.
- **Monsters**: NPC party declarations and turns, breath, gaze, curses, morale flight to an exit, shaken groups splitting, fallen monsters' bodies on the grid, and the end of a monster's invisibility when it attacks, in both modes.
- **Doors**: the open-door action, door exits, monsters opening doors, and the pursuit's door check for open edges.
- **Preview**: the three preview functions, `GameSession.preview`, and the complete `EncounterView.tactical`.
- **Docs**: a guide page for tactical battles, the adaptations register sweep, and the guides and front-end pages that describe battles brought up to date.

Milestone: under side initiative with each `tactical_side_turns` value, and under individual initiative, a party meets goblins in a room off a corridor. The fighter strikes, the thief back-stabs from the rear arc with `AttackRolledEvent.back_stab` set, a *fire ball* catches creatures by geometry, a declared caster who is hit loses the spell, a group fails morale and leaves by an exit, and the party opens a door and flees into a pursuit. Under `phases` a move after the side's first attack is refused at no cost, and under `combatants` a second member can't start until the first member's turn ends. A tactical battle saved at every command boundary plays on as the uninterrupted run and replays from its seed and commands, and no golden of the abstract battle changes.

# osrlib specification

A Python library implementing the 1981 B/X (Basic/Expert) rules, as restated in the Old-School Essentials System Reference Document (SRD), for turn-based, grid-based dungeon crawlers in the style of the original Bard's Tale. Games built on osrlib are primarily text-based, but the library itself is presentation-agnostic.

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
│   ├── battle.py        # combat state machine: side initiative, round sequence,
│   │                    # range track, spell disruption, monster action policy,
│   │                    # morale, flee/TPK outcomes
│   └── session.py       # GameSession: command dispatch, event log, listeners,
│                        # flags, RNG, clock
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

The player view is a safe projection: party status, explored map cells, entered dungeons and areas, known features and transitions, known active effects, active quests (id, name, display narrative with the block's speaker attribution beside it, since a wire client holds no adventure document to resolve one from, and visible objectives with their ids, display names, and states), and the journal. When areas overlap, the first area in `LevelSpec.areas` owns a shared cell, matching `LevelSpec.area_at`. An area enters only when the party walks an owned cell. An entered area exposes its authored id, name, description, only those owned cells the party walked, and the `trap_state` of its room trap once the party knows of the trap (it has found the trap, seen it spring, or removed it), so a room whose trap the party hasn't met looks the same as a room without one. Every `trap_state` is the state the party last learned, from a spring, a find, a removal, or a referee ruling it witnessed: a `SetTrapState` with `witnessed=False` changes the trap's true state, which play reads, and `DungeonState.trap_beliefs` records what the party believes until it meets the trap again. A referee's `SetTrapState` can disarm a room trap, so an area or a door can show `"removed"`. A visible door's `EdgeView.trap_state` is the state of an open-trigger room trap of an area on either side of the door, set only when the party found the trap through that door with a search, sprang it by opening that door, or walked the trapped area's cell beside that door. `DungeonState.trap_doors` records the doors of the first two cases. A trapped area's other doors stay `None`, and the field names no area. A `MapFeatureView` exposes a stable `feature:` handle, public kind, description, safe location, a `trap_state` limited to `"found"`, `"sprung"`, or `"removed"`, and `emptied`, true for an authored treasure cache the party has emptied, which stays listed under its handle. A feature's `area_id` names the entered area that lists it, or for a generated cache the entered area that owns its cell, and never an area the party hasn't entered. The handle is HMAC-SHA-256 over a length-prefixed tuple of dungeon id, level number, and authored feature id or generated cache key, with separate domains for those two identity types. Individual dungeon, area, and feature ids may contain colons. Validation requires every canonical `"{dungeon}:{level}:{id}"` area and feature reference to occur once, so repeated definitions and colon-delimited component collisions both fail. New sessions and loaded saves fail closed before they can use ambiguous state. A server adapter supplies an independent key of at least 32 bytes. Omitting the key derives a deterministic pseudonym from the master seed, which is not confidential from someone who knows or can guess that seed. A generated lair cache appears only after the party resolves its keyed encounter. Feature commands resolve only current-location authored features and available generated caches. `PlayerView.features_here` lists the handles of the treasure caches among those candidates, from the same resolution the commands run, and is empty unless the mode is exploring. An ambiguous legacy raw id rejects, and an id that starts with `feature:` never falls back to a raw id. A feature with no trap and a cache with an unfound trap give the same `exploration.feature.unknown` response to trap removal. The map feature list never exposes a raw internal id. `TrapEvent.feature_id` is the `feature:` handle of the cache whose treasure trap the event is about, and `SearchCompletedEvent.feature_ids` lists the handles of the construction tricks a search found, so a client joins either event to `MapFeatureView.id`. A handle reaches an event only from a command acting where the party stands, so the view built after that command lists the feature under the same handle. `PlayerView.emptied_caches` retains its existing fully qualified raw references, and a client reads `MapFeatureView.emptied` to tell which listed cache is emptied. `PlayerView.can_travel_to_town` is true only while the mode is exploring, the current level has an entrance, the party stands on it, and the party can walk. The player view names every item id it shows, a mundane stack's catalog id and a magic item's or valuable's instance id, in `item_names` and `item_names_plural`, read from the template a carried stack embeds, which the session gives the catalog's display names when it starts, loads a save, or adds a member, and from the session's catalog for a pile, and a pile lists each thing's id and count in `PileView.contents`. An unidentified magic item is named by its category mask or its base, like "potion" or "arrow with a faint aura", never by its true name or template id, and a valuable by its kind. An identified spell scroll's inventory entry lists the ids of the spells left on it in `spells`, in the order a `UseItem` reads them, and `spell_names` and `spell_modes` cover those ids. An unidentified scroll lists none, and in play, reading the scroll or a referee's `IdentifyItem` are the only ways it becomes identified. A gem or piece of jewellery that an author named, unlike one rolled on the treasure tables, also has that name in `valuable_names` under its instance id. Each of those pieces also has, under the same id in `valuable_phrases`, what to call it in the middle of a sentence, with its article and its case: its author's `phrase`, or a phrase made from the name when the author set none. `PlayerView.supplies` summarizes the living members' light and food in rounds and days: the longest time left on a timed light that burns now, whether a light with no duration burns, the unlit torches and the lantern oil carried, whether the party holds what a `LightSource` for a carried torch or lantern needs (decided by the carrying check the command applies, whatever the mode), the ration counts, the days before the first member goes short eating from their own pack, the days the rations last shared evenly, and the members who go short first. `PlayerView.town_healing_rejections` gives, in the town mode, for each member, the dead included, and each service, the rejections that a `PurchaseHealing` gets after its funds check when no temple cleric level can perform the service, and an empty tuple when one can, for each service's first usage. `town_healing_caster_levels` gives the lowest such level, and `town_healing_funds_gp` gives the whole gold pieces the party's purses can pay toward a fee, from the function the funds check uses. `town_healing_mode_rejections` gives the same answer as `town_healing_rejections` for each usage of a service the temple sells in more than one usage, keyed further by the usage's key, and `town_healing_mode_names` gives those usages' display names. The view and the command call the same checks, so they can't disagree. While the mode is exploring, `EdgeView.listen_rejections` and `EdgeView.pick_lock_rejections` give, for each door on a side of the party's cell and each member, the dead included, the rejections that a `ListenAtDoor` or a `PickLock` toward that door gets, `PlayerView.search_rejections` gives those of a `Search` of the party's cell for each member and kind, and `MapFeatureView.inspect_rejections` and `MapFeatureView.remove_trap_rejections` give those of an `InspectTreasure` and a `RemoveTreasureTrap` for each cache in `features_here`. Each map comes from the check the command makes, and each is empty on every other edge and feature and in every other mode. The pick-lock check the view makes reads a door's authored lock only once play has shown it to the players: the door stands open, the party opened it (`opened_by_party`), or `DoorState.known_not_locked` records that an accepted `OpenDoor`, `ForceDoor` attempt, or `CloseDoor`, or a thief's pick, showed the party that the door has no lock. Every other door counts as locked unless its state is `unlocked`, so the map never reveals that a door has no lock before play has shown the players. `PlayerView.spell_modes` and `reversed_spell_modes` give, for each spell id in `spell_names` and `reversed_spell_names`, the usages of the normal form and of the reverse from the session's catalog: each usage's key and display name, whether it's manual, what a manual usage is aimed at (nothing, the caster, a creature, or an object or place, from the spell's page), its targeting mode, the fewest and most targets the cast checks accept, whether a target may be a cell reference, whether a battle declaration names a group, and whether the usage takes one target per missile, with the number for a scroll reading. `spell_ranges` and `reversed_spell_ranges` give each form's `RangeSpec`, `spell_range_texts` and `reversed_spell_range_texts` give each form's printed range line, and each `MemberView` gives in `mode_missile_counts` and `reversed_mode_missile_counts` how many missiles the member's cast of each missile usage of a listed spell shoots, and in `missile_counts` and `reversed_missile_counts` the count of each spell's first missile usage. The player view never contains unexplored geometry, cache contents, hidden trap or construction data, a transition destination or gate, monster HP, referee-only roll outcomes, session flags, hidden objectives, gate or trigger wiring, the player-handle key, or the master seed.

Generated caches record whether they came from an area, a lair, or a legacy save with no provenance. A legacy cache stays hidden and refuses commands when any keyed encounter in an area containing its parsed cell remains unresolved. Malformed or unresolvable legacy cell references fail closed. After resolution establishes safety, the old cache becomes available.

`Visibility.REFEREE` returns the save groups for LLM referees, debugging, and tests. `RefereeView` has one typed field per save group except the master seed, RNG stream states, and player-handle key, plus `feature_handles`, which the session derives from the key: each authored feature's and generated cache's save reference mapped to its player handle, so a referee tool can send the `feature_id` the players do. A full schema 4 save stores a supplied key as hex and includes all referee state. Treat that save as a server or referee artifact rather than a player export.

Each `EncounterGroupView` includes a `members` tuple of frozen `EncounterMemberView` entries in the group's existing order, including dead and fled members and NPC adventurers. Each entry contains only `id` and `status`. The id is the creature's existing session id, so it matches events and survives save/load or a group split without another mapping. The status is `"defeated"` when the member is dead, `"fled"` when it is alive in a group that has left the encounter, and `"alive"` otherwise. A group that is running but hasn't left still has `"alive"` members. No entry reports HP, individual conditions, or referee statistics. `members` defaults to an empty tuple when parsing a view without the field. Existing group fields keep their meanings.

During a chase, `EncounterGroupView.pursuing` is true for each group that the next chase round counts as a pursuer, from the same check the round runs, and false outside a chase and in a battle. A group that hasn't fled reads `pursuing` false when a condition stops it pursuing, such as sleep, paralysis, fear, turning, or a web, when its members are all dead, when it's running after a failed morale check with `fleeing` true, or when it dropped out and is more than 120' behind. Every group's distance and visible conditions already appear in the encounter view during a chase, whether or not the party can see the group, so the flag reveals nothing more. A view without the field validates with it false.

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
- An adventure may also bundle **item templates**: the same weapon, armour, gear, and ammunition template models the equipment catalog ships, discriminated on the `item_type` field they already carry. Bundled templates join the shipped catalog for the adventure's sessions everywhere the engine resolves item ids, under the same contract as bundled monsters: colliding ids rejected at validation, never overridden. This is the item-identity surface for authored objects: a quest key or temple idol is an authored gear item, placed in caches, granted, and observed by catalog id through machinery that already speaks catalog ids. The town's shop is the one surface they do not reach: it stocks the shipped equipment lists, and bundled items enter play through caches and grants. Bundled item ids are adventure-scoped by construction: content-pack features reference the shipped catalog only, and pack insertion validates item references against the target adventure's effective catalog. Named valuables stay id-less generic treasure (a MacGuffin is an authored item in a cache, not a valuable), keeping the catalog the single item-identity namespace.
- An adventure may also bundle **spell templates**, the same `SpellTemplate` model the spell catalog ships. Bundled templates join the shipped catalog for the adventure's sessions everywhere a session looks up a spell id (preparing, learning, casting, a battle's `cast` declaration, scrolls, NPC casting, the temple), under the same contract as bundled monsters: colliding ids rejected at validation, never overridden. Treasure scrolls and NPC adventurers roll their spells from the shipped catalog only. `create_character` takes an optional spell catalog for a caster's starting book, because it runs before a session exists. A spell id on a character that the session's catalog lacks stays on the character, and the spell commands refuse it with their `unknown_spell` codes.

Movement between levels and dungeons happens through commands like any other movement; the session persists across all of it.

## Authored gates, triggers, and quests

An adventure can be won, and its content can be wired (the lever that opens the portcullis, the key that fits the lock, the idol the temple pays for) without the game writing code. Three layers: mechanics are two primitives, gates and triggers, with quests composed from both; narrative is authored text attached to those mechanical objects; presentation is whoever renders that text. The two primitives live at different depths of the engine, and that layering is a design commitment:

- **Gates are in-engine command-legality checks**, evaluated exactly the way `locked` is. They mutate nothing, so replay is unaffected.
- **The trigger/quest interpreter is a library-shipped listener that games register**: the documented extension contract, not a new in-session system. Everything the interpreter does lands in the command log as ordinary commands, and all quest, trigger, and journal state is engine-owned session state mutated only by those commands, so a replay, which runs with no listeners, rebuilds it exactly by re-executing the log. The interpreter holds no state the engine cannot reconstruct.

**Conditions.** A condition is a deterministic predicate over session state, evaluated live at the moment the gated thing is attempted: level-triggered, not edge-triggered, so a key dropped or sold stops opening doors and evaluation never drifts from the truth. Conditions form a discriminated union that grows additively; future kinds (NPC-related among them) arrive as new variants. The vocabulary:

- `has_item(item_id, consumes=False)`: some party member's carried inventory holds an item with that catalog id (equipment or magic item); any member's carried inventory is the whole test. With `consumes=True`, one instance (from the first holder in marching order) is removed when the gated command succeeds. Consumption is an effect of the successful command, reported through its events, never a side effect of evaluation, which stays pure.
- `flag_equals(key, value)`: a session flag holds a value.
- `effect_active(kind)`: an active effect of that kind is attached to a party member, letting authors choose between carrying the talisman and invoking it.

**Gates.** A gate is an optional `requires` condition on a door spec or a level-placed transition spec; failing it makes operating the door or taking the transition an illegal command. A gate guards an attempt, so only commands gate: a trap-effect transition (a chute or slide) is a forced relocation, not something the party attempts, and never carries `requires`. Gates and locks are orthogonal layers, deliberately not unified: `locked` is SRD-grounded, stateful, edge-triggered mechanics (thief skill rolls, per-character lockouts, overlay mutation on success), a gate is a stateless authored predicate, and merging them would force dice and character state into the condition union. The composition rules:

- A door carrying both requires both: lock and condition must each be satisfied. `OpenDoor` and `ForceDoor` check the lock after the hold, the stuck check, and the gate, so no refusal before it shows the players whether the door has a lock.
- `PickLock` addresses only the lock. A thief is not a universal quest bypass. `SetDoorState` rewrites the door's state overlay only and never touches `requires`; specs stay immutable.
- A door standing open admits passage without a gate check. Triggers open gated doors by setting them open, not by clearing the gate; if the door closes again, the gate re-applies.
- A gate refusal is a command rejection with its own codes (`exploration.door.gate_refused`, `exploration.transition.gate_refused`), distinct from `exploration.door.locked`, carrying the gate's authored refusal text. Success text rides the normal door and transition events as an optional authored beat.
- Gates stay off specs that content packs embed, because a gate on pack-embeddable content would carry dangling item and flag references into arbitrary target adventures. Packs place no doors and no level transitions, and the one transition spec a pack can carry (inside a trap effect's slide) never gates by the attempt rule above, so no gate rides in a pack. Two further gate sites are designed but deferred with that pack interaction: trap-bypass conditions and condition-keyed description variants, the latter engine-resolved at emission time and shipped as text, because consumers cannot evaluate conditions by construction.

**Triggers.** A trigger is an authored binding from an observable event pattern, optionally further gated by conditions, to referee-command consequences, edge-triggered where gates are level-triggered. The observables are existing events (location entered, item acquired, monster defeated, flag set, dawn or dusk); the consequence surface is the existing referee command vocabulary. The semantics:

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
- **Tables**: attack matrix, turning undead, reaction, morale, treasure types, ability modifiers, the language list, encounter tables by dungeon level (whose number-appearing values override the monster description's), dungeon stocking and unguarded-treasure tables by dungeon level, NPC adventurer class/level and alignment tables.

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
- Combat space as an abstract per-group range track (the Bard's Tale convention) built on the kernel's range bands, with a separate place on it for each party member. Party combat ranks toward a group derive from each member's distance to it, then the round they got there, then marching order, and corridor width caps combatants fighting abreast (2 to 3 in a 10' passage). Both are documented adaptations behind `Ruleset` knobs
- Area-of-effect resolution against that combat space: geometric shapes map deterministically to groups and party ranks (how many of a group a 20'-radius *fire ball* catches, which ranks a breath weapon reaches), including friendly fire when an area overlaps a melee, a documented adaptation with `Ruleset` knobs
- Monster actions resolve through a pluggable action policy: the default follows scripted patterns where the SRD defines them (a dragon opens with breath, then breath or melee with equal chance, three breaths per day) and otherwise picks attacks by range; games and LLM referees can substitute a policy per encounter side
- Evasion and pursuit: evasion only before combat begins, speed comparison, pursuit in rounds at running speed, dropped-treasure and food distractions (3-in-6 for intelligent monsters), running exhaustion after 30 rounds (−2 to attacks, damage, and AC until rested 3 turns)
- Battle state machine wrapping kernel combat: declared spells tracked for disruption, a cast or scroll-read declaration judged again in the magic phase before it resolves, a member who closes and attacks in the same round, a fighting withdrawal or retreat that moves the formation when every declarer makes it and otherwise moves back only the member who makes it, monster groups that close on the nearest member they can see and strike only the members within their reach, morale checks, fleeing and pursuit outcomes, and victory or a total party kill (TPK)
- XP awarded at adventure end per RAW (survive and return to safety), with an immediate-award `Ruleset` adaptation for continuous CRPG play

Out of scope for 1.0 (tracked for later): wilderness and sea adventuring, strongholds and domain play, hirelings/retainers as full NPCs, magical research, procedural dungeon generation (the SRD stocking tables ship as data; the generator that consumes them comes later), Advanced Fantasy content.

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
- **Migration round-trips**: a save written at version n, migrated to n+1, equals a natively created n+1 save.
- **Statistical tests**: chi-square checks over large N for treasure types, reaction rolls, and wandering encounters, so generator bugs that preserve types but skew distributions get caught.
- **Property and invariant tests**: dice parser, encumbrance math, combat invariants (HP within bounds, dead creatures don't act), and fuzzed command sequences: schema-valid random commands must never raise, only reject.
- **Data validation**: generated SRD data validates against models; count and spot-check assertions guard the compiler.
- **Table fidelity tests**: attack matrix, saves, turning, thief skills, and progression tables asserted against the SRD values directly.
- **Example game as integration test**: the `examples/` TUI crawler doubles as an end-to-end smoke test.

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

**Phase 4: the crawl.** Adventure container, multi-level dungeon grid with keyed areas, party, exploration turn loop, light, provisions, and time, searching, trap triggering, wandering monsters with noise/light modifiers (encounter tables re-roll NPC-adventurer entries until Phase 5), encounter procedure, evasion/pursuit/exhaustion, the range-track battle state machine with the default monster action policy, `GameSession` command/event API with views, save/load with migrations. Milestone: a scripted delve: enter from town, explore two dungeon levels, spring a trap, fight, flee with dropped treasure (hand-placed via keyed-area content; generated hoards arrive in Phase 5), rest, return to safety, replayable from seed + commands and restorable from a save.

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

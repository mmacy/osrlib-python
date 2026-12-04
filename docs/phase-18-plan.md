# Phase 18 plan: procedural dungeon generation

Phase 18 of [the osrlib spec](spec.md) adds a generator that gives a game client a new dungeon each time a game starts, with no author involved. The spec's "Procedural dungeon generation" section is the design. The generator is an authoring tool beside `osrlib.crawl.stocking`: it reads no session, emits no events, and returns the existing document types, so a generated dungeon validates, saves, and plays like a hand-written one. No serialized model gains a field, so the phase is additive within the current `schema_version`.

## Chunks

The phase was a spec pull request, three chunks, and a guide.

- **Spec**, pull request 687: the "Procedural dungeon generation" section, which names every public function and model of the three layers with their arguments, defaults, guarantees, and refusals, and the Phase 18 roadmap entry. Issue 688 lists the ideas deferred from this version.
- **Stocking**, pull request 689: `osrlib.core.dungeon_design` with `DungeonDesignTables`, `DungeonSettingRow`, and `RoomTrapExample`, compiled from the SRD's "Designing a Dungeon" page into `dungeon_design.json` and loaded by `load_dungeon_design_tables`; a table argument on `roll_room_contents` and `contents_table` on `stock_area`; and `SlideLanding`, `StockedRoom`, `StockedLevel`, and `stock_level` in `osrlib.crawl.stocking`, with the `trap_examples` limit. Pull request 693 makes all three refuse a table that isn't a `StockingTable` before their first draw.
- **Geometry**, pull request 690: `osrlib.crawl.generation` with `LayoutSettings`, `GeneratedLevel`, `GeneratedDungeon`, `generate_level`, and `generate_dungeon`, and the adaptations entries for the layout, the door odds, and the hidden rooms.
- **Adventure**, pull request 691: `GeneratedAdventure` and `generate_adventure`, the private size presets, the `generation_setting`, `generation_layout`, and `generation_stocking` stream names, and the adaptations entries for the lair and the hidden-room treasure.
- **Guide**, pull request 695: the "Generating dungeons" guide page, its links from the site navigation, the home page, the README, and "Building an adventure", and this record.

Geometry and stocking share no code, so they were built in parallel. Adventure depends on both.

## Decisions

- **Three layers, each usable alone.** A client can call the layout alone, the stocking alone (on a hand-drawn level too), the layout then the stocking, or `generate_adventure` for the whole adventure.
- **The layout is osrlib's.** The SRD's "Designing a Dungeon" procedure has the referee map the dungeon but gives no procedure for it. osrlib's layout grows each level outward from its arrival cell by accretion. It uses the suite's map vocabulary: floor, room, corridor, open edge, path, and hidden room.
- **Every set of settings that can be built lays out.** `LayoutSettings` checks the grid size against the room count and the door odds against each other when it is built, and every loop in the layout has a fixed cap, so `generate_level` always returns.
- **Door odds are whole percentages.** Their defaults aren't sixths, so the fields end in `_chance_pct`, as `TreasureEntry.chance_pct` does. Only a loop connection's door can be locked or secret, so neither is ever the only way to anything but a hidden room.
- **Hidden rooms are numbered last.** A gap in the numbers near the entrance never gives one away. A crowded level can end up with fewer hidden rooms than its settings ask for, so `GeneratedLevel` and `GeneratedAdventure` report the actual ones.
- **The example room traps are compiled data.** SRD-derived values are OGL data, not constants in MIT code, so the six examples compile through `tools/srd_compile`. Their models live in the new `osrlib.core.dungeon_design`, because `osrlib.core.tables` and `osrlib.core.treasure` can't import `SaveSpec` without an import cycle. The values the SRD leaves open are overrides with reasons, and the scything blade deals automatic damage, because a trap makes no attack roll.
- **A client can leave out trap examples.** The gas is save or die for the whole party, which a client for new players may not want, so `stock_level` and `generate_adventure` take `trap_examples`.
- **The room-contents odds are an authoring setting.** A client passes its own `StockingTable`, and `Ruleset` has no flag for them, because they aren't a rule of play.
- **A lair on each level, on by default.** The SRD's room dice alone leave a level without a room that reads as its goal, so `generate_adventure` keys a lair in each level's farthest room that isn't hidden.
- **Every hidden room holds treasure.** A hidden room with no treasure gets the unguarded treasure for its level. A hidden room whose monsters have a hoard gets it too, because a hoard can roll nothing.
- **Separate streams for each level's layout and stocking.** `generate_adventure` derives each stream from the seed, so a stocking setting never changes the map, and one level's draws never change another level.
- **No promise across versions.** The same arguments give the same output within one engine version. No golden file checks generated output, so the layout can change in a later version. A save embeds its adventure, so a saved game never depends on regenerating.

## Verification

- `tests/test_dungeon_design_data.py` checks the compiled traps and settings against the SRD, and `tests/test_stock_level.py` checks `stock_level` on hand-drawn levels, each room kind, the trap draw, and each refusal leaving the stream unmoved.
- `tests/test_generation.py` checks each geometry guarantee as a property over seeds, `tests/test_generation_quality.py` checks the layout quality floors, and `tests/test_generation_smoke.py` walks generated dungeons in a session.
- `tests/test_generate_adventure.py` checks each size, top levels, settings, the lair, the hidden rooms, the NPC party triggers, determinism, and every refusal, and `tests/test_generate_adventure_smoke.py` walks small, medium, and large adventures through doors, encounters, traps, and every stair.
- The guide's examples run under `tests/test_docs_examples.py`, and `tests/test_docs_example_output.py` checks their printed output, including the rendered map.

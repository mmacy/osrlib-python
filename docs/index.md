# osrlib

osrlib is a Python library that implements the classic 1981 B/X (Basic/Expert) fantasy adventure game rules for turn-based, grid-based dungeon crawlers. The party explores a dungeon map one cell at a time, as in the original *Bard's Tale*, and fights in one of two combat modes:

- **Abstract battle** (the default): Combat without a map, as in *The Bard's Tale*. The party stands in ranks, osrlib tracks each monster group's distance from the party in feet, and one command resolves each round.
- **Tactical battle**: Turn-based combat on a grid of 5-foot squares, in the style of SSI's Gold Box games. osrlib builds the battlefield from the dungeon map, and each combatant has a square and a facing, and moves and attacks on their turn. To fight a dungeon's battles this way, start the session with [`Ruleset(combat_mode="tactical")`][osrlib.core.ruleset.Ruleset.combat_mode].

Both modes use the same B/X rules for attacks, damage, saving throws, spells, and morale. [Tactical combat](guides/tactical-combat.md) compares the two.

The rules come from the [Old-School Essentials System Reference Document](https://web.archive.org/web/20260611045813/https://oldschoolessentials.necroticgnome.com/srd/index.php/%E2%A7%BCOpen_Game_License%E2%A7%BD), an Open Game Content restatement of the B/X rules.

osrlib runs in memory with no UI or I/O: you pass typed commands in, it resolves the rules and updates game state, and your application handles rendering, player input, storage, and networking. Sessions are deterministic, so executing the same commands from the same starting state and master seed under the same engine version produces the same game state and events every time.

With osrlib, you can:

- **Write adventures**: Bundle custom monsters, items, and spells with an adventure, gate doors and stairs behind conditions, define triggers and quests on the adventure, and register the built-in [`Interpreter`][osrlib.crawl.interpreter.Interpreter] listener to evaluate triggers and advance quests to a `victory` ending.
- **Check an adventure before play**: Call [`review_adventure`][osrlib.crawl.review.review_adventure] to find a last quest the party can't complete, a trigger that waits for a flag nothing sets, or a note only a referee would read.
- **Generate dungeons and parties**: Generate a stocked dungeon from a seed with [`generate_adventure`][osrlib.crawl.generation.generate_adventure] when you want a new one each time a game starts, and roll a ready-made party with [`generate_party`][osrlib.crawl.party_generation.generate_party].
- **Play with or without a referee**: A person or a language model can referee the game, or you can set [`Ruleset(referee="absent")`][osrlib.core.ruleset.Ruleset.referee] for one person playing alone or friends who share the party. The players then give every member's orders, including those of retainers and companions.

You can use osrlib in several ways:

- **Web or mobile backends**: Serve game sessions over HTTP (for example, with FastAPI) using the generated JSON Schemas for commands and events.
- **Terminal or desktop games**: Drive [`GameSession`][osrlib.crawl.session.GameSession] synchronously in process from a local interface.
- **LLM referees and narrators**: Pass structured events to a language model and execute the typed commands it returns.
- **Scripts and simulations**: Call functions in `osrlib.core` directly for balance testing, combat statistics, or content validation without starting a session.

## Installation

osrlib requires Python 3.14 or later, and its only runtime dependency is [pydantic](https://docs.pydantic.dev/). Install [osrlib from PyPI](https://pypi.org/project/osrlib/) with `uv`:

```sh
uv add osrlib
```

Or install with `pip`:

```sh
pip install osrlib
```

## Where to start

- [Quickstart](getting-started/quickstart.md): Roll a party, build a two-cell dungeon, execute commands, format events, and save and load a session.
- [Building an adventure](getting-started/building-an-adventure.md): Lay out a dungeon grid with doors and a keyed encounter, review the models for features, traps, treasure, and transitions, validate the adventure, and review it for problems that validation doesn't catch.
- [Generating dungeons](guides/dungeon-generation.md): Generate a stocked, playable dungeon from a seed, read what the dice put in each room, and use the layout and the stocking on their own.
- [Tactical combat](guides/tactical-combat.md): Compare the abstract and tactical battles, fight on a grid of 5-foot squares, and build a front end's turn loop from the previews.
- [Gates, triggers, and quests](guides/gates-triggers-quests.md): Gate doors and transitions behind conditions, react to play events with triggers, and define quests that end in `victory`.
- [Retainers and companions](guides/retainers-and-companions.md): Hire, pay, and lose retainers, add companions from an adventure, enforce who gives each member's orders on a server, [play with no referee](guides/retainers-and-companions.md#play-with-no-referee), and [replace characters who die](guides/retainers-and-companions.md#when-characters-die).
- [Guides](guides/sessions-commands-events.md): Work with the command and event loop, player and referee visibility, deterministic saves and replay, standalone `osrlib.core` functions, custom listeners and flags, custom content catalogs, and ruleset options.
- [Front-end walk-throughs](front-ends/tui-crawler.md) and [LLM referees](front-ends/llm-referees.md): Inspect the TUI, tactical battle, and FastAPI example applications, or connect an LLM agent to commands and events.
- [Reference](reference/api/index.md): Look up every public symbol, command, event, rejection code, message code, RNG stream, and content ID.
- [Changelog on GitHub](https://github.com/mmacy/osrlib-python/blob/main/CHANGELOG.md): Review release notes for each version.

## What things are called

osrlib uses specific API names for common RPG and game-engine concepts:

| Common concept | osrlib term | Where to learn more |
| --- | --- | --- |
| A quest or adventure log | the journal | [Listeners and flags](guides/listeners-and-flags.md#lifecycle-commands-fired-marks-the-journal-and-notes) |
| A scripted event | a trigger | [Gates, triggers, and quests](guides/gates-triggers-quests.md#scripting-the-dungeon-with-triggers) |
| A door or stair requiring an item or condition | a gate | [Gates, triggers, and quests](guides/gates-triggers-quests.md#gating-a-door-or-a-stair) |
| Narrative text attached to an authored event | beats on a narrative block | [Gates, triggers, and quests](guides/gates-triggers-quests.md#which-beat-goes-where) |
| State safe to show to players | the player view | [Views and visibility](guides/views-and-visibility.md) |
| Combat without a map, with ranks and distances | the abstract battle | [Tactical combat](guides/tactical-combat.md) |
| Grid combat with squares, facing, and turns | the tactical battle | [Tactical combat](guides/tactical-combat.md) |
| A random dungeon made for each new game | a generated adventure | [Generating dungeons](guides/dungeon-generation.md) |
| Seedable random rolls | named streams and draws | [Determinism, saves, and replay](guides/determinism-saves-replay.md) |
| A save file | a stamped save document | [Determinism, saves, and replay](guides/determinism-saves-replay.md#saves) |
| A hired follower who adventures with the party | a retainer | [Retainers and companions](guides/retainers-and-companions.md) |
| A character who travels with the party for the story | a companion | [Retainers and companions](guides/retainers-and-companions.md#companions-in-an-adventure) |
| A win condition | a concluding quest and `victory` | [Gates, triggers, and quests](guides/gates-triggers-quests.md#the-completion-rule-and-the-ending) |

## Licensing

Library code is licensed under the MIT license, and compiled game data is Open Game Content under the Open Game License 1.0a. See [Licensing](licensing.md) for full license terms and the Section 15 copyright notice.

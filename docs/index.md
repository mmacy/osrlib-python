# osrlib

osrlib is a Python library for building turn-based dungeon crawlers with the 1981 B/X (Basic/Expert) fantasy adventure rules. You can play with or without a referee.

The party explores a dungeon grid one cell at a time, as in the original *Bard's Tale*. Choose how the party fights in dungeons and on wilderness hexes.

- **Abstract battle (default).** As in *The Bard's Tale*, the party fights in ranks without a battle map. osrlib tracks each monster group's distance from the party in feet. One command resolves the entire round.
- **Tactical battle.** Fight on a grid of 5-foot squares, as in SSI's Gold Box games. Dungeon fights start on the grid. On a wilderness hex, the party fights in ranks until a group willing to fight comes within 120 feet of a member. The battle then moves to an open field where osrlib tracks each combatant's position and facing. Combatants can move and attack on their turns. To use this mode, start the session with [`Ruleset(combat_mode="tactical")`][osrlib.core.ruleset.Ruleset.combat_mode].

Both modes use the same B/X rules for attacks, damage, saving throws, spells, and morale. See [Tactical combat](guides/tactical-combat.md) for a side-by-side comparison.

The rules come from the [Old-School Essentials System Reference Document](https://web.archive.org/web/20260611045813/https://oldschoolessentials.necroticgnome.com/srd/index.php/%E2%A7%BCOpen_Game_License%E2%A7%BD), an Open Game Content restatement of the B/X rules.

Your application sends typed commands to an in-memory session. osrlib applies the rules and updates the game state. You handle player input, rendering, storage, and networking.

Each random roll draws from a named stream derived from a master seed. With the same engine version, starting state, and seed, the same sequence of commands produces the same game state and events.

You can write an adventure yourself or generate one for each new game.

- **Write adventures.** Bundle custom monsters, items, and spells with an adventure. Use gates to set conditions for opening doors or using stairs. Define quests and use triggers to script responses to game events. Register the built-in [`Interpreter`][osrlib.crawl.interpreter.Interpreter] listener to evaluate triggers and advance quests to a `victory` ending.
- **[Draw a hex map](guides/settings-and-hex-maps.md).** Define terrain, routes, towns, encounter zones, and monsters in a setting. Choose a home town and dungeon entrances for each adventure you place there.
- **[Travel overland](guides/overland-travel.md).** Walk from town to a dungeon, camp on the road, and bring the party home by a different route.
- **Check an adventure before play.** Call [`review_adventure`][osrlib.crawl.review.review_adventure] to spot problems such as a final quest the party can't complete, a trigger that depends on a flag the adventure never sets, or referee notes in a game without a referee.
- **Generate dungeons and parties.** Pass a seed to [`generate_adventure`][osrlib.crawl.generation.generate_adventure] to create a stocked dungeon. Roll a party with [`generate_party`][osrlib.crawl.party_generation.generate_party].
- **Play with or without a referee.** A person or a language model can referee the game. For solo play or a group that shares control of the party, set [`Ruleset(referee="absent")`][osrlib.core.ruleset.Ruleset.referee]. The players then control every party member, including retainers and companions.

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
- [Building an adventure](getting-started/building-an-adventure.md): Lay out a dungeon grid with doors and a keyed encounter. Explore the models for features, traps, treasure, and transitions. Validate the adventure, then check for problems that validation misses.
- [Generating dungeons](guides/dungeon-generation.md): Generate a stocked dungeon from a seed in one call and see what the dice put in each room. You can also generate the layout and populate rooms separately.
- [Tactical combat](guides/tactical-combat.md): Compare combat modes and fight on a grid of 5-foot squares. Build a turn loop that previews each member's legal moves and attacks.
- [Gates, triggers, and quests](guides/gates-triggers-quests.md): Gate doors and transitions behind conditions, react to play events with triggers, and define quests that end in `victory`.
- [Retainers and companions](guides/retainers-and-companions.md): Hire, pay, and lose retainers or add companions from an adventure. Set limits on who can issue orders on a server. Learn how to [play with no referee](guides/retainers-and-companions.md#play-with-no-referee) or [replace characters who die](guides/retainers-and-companions.md#when-characters-die).
- [Carrying a party between adventures](guides/carrying-a-party.md) - Start another adventure with the same party, clock, effects, and retainers.
- [Campaigns](guides/campaigns.md) - Play several adventures on one map, share flags between them, and save the party's progress.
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
| The same party in another adventure | a hand-off | [Carrying a party between adventures](guides/carrying-a-party.md) |
| One party's adventures and their outcomes | a campaign | [Campaigns](guides/campaigns.md) |
| A save file | a stamped save document | [Determinism, saves, and replay](guides/determinism-saves-replay.md#saves) |
| A hired follower who adventures with the party | a retainer | [Retainers and companions](guides/retainers-and-companions.md) |
| A character who travels with the party for the story | a companion | [Retainers and companions](guides/retainers-and-companions.md#companions-in-an-adventure) |
| A win condition | a concluding quest and `victory` | [Gates, triggers, and quests](guides/gates-triggers-quests.md#the-completion-rule-and-the-ending) |

## Licensing

Library code is licensed under the MIT license, and compiled game data is Open Game Content under the Open Game License 1.0a. See [Licensing](licensing.md) for full license terms and the Section 15 copyright notice.

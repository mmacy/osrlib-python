# osrlib

osrlib is a Python library for building turn-based dungeon crawlers with the 1981 B/X (Basic/Expert) fantasy adventure rules. You can play with or without a referee.

The party explores a dungeon grid one cell at a time, as in the original *Bard's Tale*. Choose how the party fights in dungeons and on wilderness hexes.

- **Abstract battle (default).** As in *The Bard's Tale*, the party fights in ranks without a battle map. osrlib tracks each monster group's distance from the party in feet. One command resolves the entire round.
- **Tactical battle.** Fight on a grid of 5-foot squares, as in SSI's Gold Box games. Dungeon fights start on the grid. On a wilderness hex, the party fights in ranks until a group willing to fight comes within 120 feet of a member. The battle then moves to an open field where osrlib tracks each combatant's position and facing. Combatants can move and attack on their turns. To use this mode, start the session with `Ruleset(combat_mode="tactical")`.

Both modes use the same B/X rules for attacks, damage, saving throws, spells, and morale. See [Tactical combat](https://mmacy.github.io/osrlib-python/guides/tactical-combat/) for a side-by-side comparison.

The rules come from the [Old-School Essentials System Reference Document](https://web.archive.org/web/20260611045813/https://oldschoolessentials.necroticgnome.com/srd/index.php/%E2%A7%BCOpen_Game_License%E2%A7%BD) (SRD), an Open Game Content restatement of the B/X rules.

Your application sends typed commands to an in-memory session. osrlib applies the rules and updates the game state. You handle player input, rendering, storage, and networking.

Each random roll draws from a named stream derived from a master seed. With the same engine version, starting state, and seed, the same sequence of commands produces the same game state and events.

Use `osrlib.core` to roll characters, resolve attacks, or roll treasure without starting a session. Shared top-level modules provide the compiled SRD data and functions for formatting messages and converting sessions to and from JSON-compatible saves. For a full dungeon crawl, `osrlib.crawl` manages the session and applies the B/X rules.

- **Write adventures.** Use `osrlib.crawl` to bundle custom monsters, items, and spells with an adventure. Use gates to set conditions for opening doors or using stairs. Define quests and use triggers to script responses to game events. You can also include a credit for the author, a license notice, a version, and the cover image filename.
- **[Draw a hex map](https://mmacy.github.io/osrlib-python/guides/settings-and-hex-maps/).** Define terrain, routes, towns, encounter zones, and monsters in a setting. Choose a home town and dungeon entrances for each adventure you place there.
- **[Travel overland](https://mmacy.github.io/osrlib-python/guides/overland-travel/).** Walk from town to a dungeon, camp on the road, and bring the party home by a different route.
- **Check an adventure before play.** Call `review_adventure` from `osrlib.crawl.review` to spot problems such as a final quest the party can't complete, a trigger that depends on a flag the adventure never sets, or referee notes in a game without a referee.
- **Generate dungeons and parties.** Use `osrlib.crawl.generation` to create a stocked dungeon from a new seed each time a game starts. Roll a party with `osrlib.crawl.party_generation`.
- **Play with or without a referee.** A person or a language model can referee the game. For solo play or a group that shares control of the party, set `Ruleset(referee="absent")`. The players then control every party member, including retainers and companions.

You can use osrlib in several ways:

- **Web or mobile backends**: Serve game sessions over HTTP (for example, with FastAPI) using the generated Pydantic JSON Schemas for commands and events.
- **Terminal or desktop games**: Drive `GameSession` synchronously in process from a local interface.
- **LLM referees and narrators**: Pass structured events to a language model and execute the typed commands it returns.
- **Scripts and simulations**: Call functions in `osrlib.core` directly for character generation, combat statistics, or content validation without starting a session (see [Determinism, saves, and replay](#determinism-saves-and-replay) for a standalone dice roll and [Using the rules without a session](https://mmacy.github.io/osrlib-python/guides/rules-without-a-session/)).

## Installation

Upgrade all readers before writing documents with osrlib 4.0. Earlier versions can't read schema 7. Follow [Upgrading to osrlib 4.0](https://mmacy.github.io/osrlib-python/guides/upgrading-to-4/) to update your event handlers and cache displays. If you use tactical combat on a hex map, follow the same guide to update your battle loop and replay older fights.

Moving from 2.x? Start with [Upgrading to osrlib 3.0](https://mmacy.github.io/osrlib-python/guides/upgrading-to-3/) before writing new saves or adventures.

osrlib requires Python 3.14 or later, and its only runtime dependency is [pydantic](https://docs.pydantic.dev/). Public APIs follow semantic versioning.

In an existing [uv](https://docs.astral.sh/uv/) project (run `uv init` first in a new directory), install [osrlib from PyPI](https://pypi.org/project/osrlib/):

```sh
uv add osrlib
```

Or install into an active virtual environment with `pip`:

```sh
python -m pip install osrlib
```

## Quickstart

osrlib does not re-export names at the package root, so import each class or function from the module that defines it. Save the example below as `quickstart.py` to roll a party, move one cell east through a dungeon, print the movement message, and round-trip the session through JSON:

```python
import json

from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EnterDungeon, MoveParty, SessionMode
from osrlib.crawl.dungeon import Direction, DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.events import player_copy
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game

# Roll two 1st-level characters; every random draw comes from a named, seeded stream.
rules = Ruleset()
creation = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
fighter = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=creation)
cleric = create_character(name="Osric", class_id="cleric", alignment=Alignment.LAWFUL, ruleset=rules, stream=creation)
party = Party(members=[fighter.character, cleric.character])

# The smallest adventure: a town and a one-corridor dungeon, two cells joined west-east.
crypt = DungeonSpec(
    id="crypt",
    name="The Old Crypt",
    levels=(LevelSpec(number=1, width=2, height=1, entrance=(0, 0), edges={"1,0:west": Edge(kind=EdgeKind.OPEN)}),),
)
town = TownSpec(name="Startingdale", travel_turns={"crypt": 1})
adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,))

# A session starts in town; entering the dungeon switches it to exploring.
session = GameSession.new(party, adventure, seed=7, ruleset=rules)
session.execute(EnterDungeon(dungeon_id="crypt"))
assert session.mode is SessionMode.EXPLORING

# Commands in, events out: send the players their copy of each event.
result = session.execute(MoveParty(direction=Direction.EAST))
assert result.accepted
copies = [player_copy(event) for event in result.events]
lines = [format_message(copy) for copy in copies if copy is not None]
print(lines[0])
# The party moves to (1, 0), facing east.

# The whole session round-trips through JSON.
document = save_game(session)
restored = load_game(json.loads(json.dumps(document)))
assert save_game(restored) == document
```

Run `quickstart.py` with `uv`:

```sh
uv run quickstart.py
```

Or run it with the Python interpreter from your activated virtual environment:

```sh
python quickstart.py
```

Running the script prints `The party moves to (1, 0), facing east.` and checks that the restored session serializes identically to the saved JSON. When adapting this snippet, keep these details in mind:

- **Map edges and travel.** Unlisted cell boundaries are walls. Setting `"1,0:west"` to `EdgeKind.OPEN` opens the west wall of `(1, 0)`, which is the shared boundary crossed when moving east from `entrance=(0, 0)`. `"crypt"` in `travel_turns={"crypt": 1}` matches `DungeonSpec(id="crypt", ...)` and `EnterDungeon(dungeon_id="crypt")`, advancing the clock by `1` ten-minute exploration turn on entry.
- **Session streams vs. creation streams.** `GameSession.new(..., seed=7)` creates a fresh set of session RNG streams from `seed`, separate from the `creation` stream used before play. If rolled ability scores miss a class's minimums, `create_character` advances `stream` and raises `ValueError`. Retry with the same `stream` instance so the next attempt draws fresh rolls.
- **Player visibility and command rejections.** Pass each event to `player_copy`. Skip the event if the function returns `None` (referee only). Otherwise, show players the copy, which clears IDs that could reveal hidden information. Render screens from `session.view(Visibility.PLAYER)` instead of reading `session` attributes directly. If a rule blocks a command, such as walking into a wall, `result.accepted` is `False` and `result.rejections` lists `Rejection` objects with a `code` and `params`. The session state, RNG streams, and clock stay unchanged.
- **Replay.** Pass the same `document` to `replay_session` from `osrlib.persistence` to run the commands again. You don't need to save the starting party separately.

For a step-by-step walkthrough of this program, see the [Quickstart guide](https://mmacy.github.io/osrlib-python/getting-started/quickstart/).

## Start with a ready-made party

To start with a full party instead of building each character, replace the two `create_character` calls in the quickstart with one call to `generate_party` from `osrlib.crawl.party_generation`. It rolls six characters of mixed classes, buys their gear, memorizes their spells, and lists them in marching order:

```python
from osrlib.core.character import CHARACTER_CREATION_STREAM
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.party import Party
from osrlib.crawl.party_generation import generate_party

creation = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
rolled = generate_party(ruleset=Ruleset(), stream=creation)
party = Party(members=list(rolled.characters))
print([member.class_id for member in party.members])
# ['cleric', 'dwarf', 'halfling', 'fighter', 'thief', 'magic_user']
```

## Determinism, saves, and replay

osrlib never calls Python's `random` module. Every random draw comes from a named PCG64 stream (`RngStream`) managed by `RngStreams`. Calling `streams.get("treasure")` repeatedly on the same `RngStreams` instance returns the same stateful stream, advancing on each roll without shifting other streams such as `"combat"`. Creating a new `RngStreams` with the same `master_seed` reproduces the sequence from the first draw:

```python
from osrlib.core.dice import roll
from osrlib.core.rng import RngStreams

treasure_a = RngStreams(master_seed=42).get("treasure")
rolls_a = [roll("2d6×10", treasure_a).total for _ in range(3)]
print(rolls_a)
# [60, 80, 100]

treasure_b = RngStreams(master_seed=42).get("treasure")
rolls_b = [roll("2d6×10", treasure_b).total for _ in range(3)]
assert rolls_a == rolls_b
```

**To resume play**, use `save_game` and `load_game`.

Store the whole JSON-compatible dictionary from `save_game`, including its `schema_version` and `engine_version`. The [schema 7 save payload](https://mmacy.github.io/osrlib-python/guides/determinism-saves-replay/#read-the-save-payload) groups the current party, town, and explored dungeon under `party_state`, `setting_state`, and `adventure_state`. The `adventure` block includes the setting and placement used for play, if any. The `run` block includes the seed, RNG stream positions, `command_log`, and optional `event_log`.

Pass the dictionary to `load_game` to upgrade older saves and resume play without rerunning commands. Register your event listeners and custom monster AI policies (`action_policies`) again before the next command.

**To reproduce a bug**, call `replay_session(document)` with the whole save. It starts from `GameSession.opening`, the state before the first command, and runs the accepted commands in order. The opening adds roughly the size of the starting party to the save and appears in neither view.

Use the same osrlib version for replay. Both replay functions use built-in monster policies and skip direct edits. They repeat commands that listeners issued, but omit private listener state and events that listeners returned directly.

**For a single hand-off**, pass `session.hand_off().party_state` to `GameSession.new` after victory or after the party uses `LeaveAdventure` in town or on the road. To continue an open trip, pass the same map and the hand-off's `setting_state` too. To store the party between adventures, use `save_party_state` and `load_party_state` from `osrlib.persistence`.

**For a series of adventures**, use [`Campaign`](https://mmacy.github.io/osrlib-python/guides/campaigns/) to open and close each game. Pass a setting to [play on one map](https://mmacy.github.io/osrlib-python/guides/campaigns/#play-on-a-map) and switch adventures without ending the trip. Store the campaign with `save_campaign` and the open game with `save_game`.

**For a separate command log or a save from before 3.0**, use `replay_game` with the original seed, starting party document, adventure, ruleset, and commands. Older saves have no opening, even after migration. See [how to record the starting party](https://mmacy.github.io/osrlib-python/guides/determinism-saves-replay/#replay-from-a-seed-and-command-log).

## Documentation

The [documentation site](https://mmacy.github.io/osrlib-python/) includes guides, walkthroughs, and a reference for every public symbol, command, event, rejection code, message code, RNG stream, and content ID.

- **[Building an adventure](https://mmacy.github.io/osrlib-python/getting-started/building-an-adventure/)**. Lay out a dungeon grid with doors and a keyed encounter. Add features, traps, treasure, and transitions. Credit the author, validate the adventure, then check for problems that validation misses.
- **[Authoring custom classes, spells, monsters, and items](https://mmacy.github.io/osrlib-python/guides/authoring-custom-content/)**. Define and validate custom content. Bundle spells, monsters, and items with an adventure.
- **[Putting a module's text in an adventure](https://mmacy.github.io/osrlib-python/guides/module-text/)**. Convert a printed module by placing boxed text, the key, and referee notes in the appropriate fields. Check which fields players can read.
- **[Sessions, commands, and events](https://mmacy.github.io/osrlib-python/guides/sessions-commands-events/)**. Run the command and event loop, see which commands each session mode allows, handle rejections, serialize data to JSON, and read the event log.
- **[Views and visibility](https://mmacy.github.io/osrlib-python/guides/views-and-visibility/)**. Build player and referee views, render maps and character sheets, and filter events before showing them to players.
- **[Carrying a party between adventures](https://mmacy.github.io/osrlib-python/guides/carrying-a-party/)**. Finish or leave an adventure and start another with the same party, clock, effects, equipment, and retainers.
- **[Campaigns](https://mmacy.github.io/osrlib-python/guides/campaigns/)**. Play two adventures, resume a saved run, and recover from a lost game.
- **[Determinism, saves, and replay](https://mmacy.github.io/osrlib-python/guides/determinism-saves-replay/)**. Save and load sessions, upgrade older saves, and replay a game from a save or a separate command log.
- **[Tactical combat](https://mmacy.github.io/osrlib-python/guides/tactical-combat/)**. Compare combat modes and see how movement, attacks, and spell areas work on the battlefield. Build a turn loop that previews each member's legal moves and attacks.
- **[Generating dungeons](https://mmacy.github.io/osrlib-python/guides/dungeon-generation/)**. Generate a stocked dungeon from a seed in one call and see what the dice put in each room. You can also generate the layout and populate rooms separately.
- **[Gates, triggers, and quests](https://mmacy.github.io/osrlib-python/guides/gates-triggers-quests/)**. Set conditions on doors and transitions, script responses to events, and register the built-in `Interpreter` listener to advance quests to a `victory` ending.
- **[Listeners and flags](https://mmacy.github.io/osrlib-python/guides/listeners-and-flags/)**. Register listeners to inspect events and run commands. Use flags to store information that only the referee can see.
- **[Retainers and companions](https://mmacy.github.io/osrlib-python/guides/retainers-and-companions/)**. Hire, pay, and lose retainers or add companions from an adventure. Set limits on who can issue orders on a server. Learn how to [play with no referee](https://mmacy.github.io/osrlib-python/guides/retainers-and-companions/#play-with-no-referee) or [replace characters who die](https://mmacy.github.io/osrlib-python/guides/retainers-and-companions/#when-characters-die).
- **[Using the rules without a session](https://mmacy.github.io/osrlib-python/guides/rules-without-a-session/)**. Call `osrlib.core` functions directly for combat, character creation, spells, and treasure.
- **Connect a UI, HTTP server, or LLM**. [The TUI crawler](https://mmacy.github.io/osrlib-python/front-ends/tui-crawler/), [The tactical battle](https://mmacy.github.io/osrlib-python/front-ends/tactical-battle/), and [The FastAPI pattern](https://mmacy.github.io/osrlib-python/front-ends/fastapi-pattern/) walk through the terminal and HTTP applications in `examples/`. [LLM referees](https://mmacy.github.io/osrlib-python/front-ends/llm-referees/) shows how to connect an LLM agent to commands and events.
- **Configure B/X rule options and adaptations**. [Ruleset options](https://mmacy.github.io/osrlib-python/guides/ruleset-options/) lists configurable rule flags on `Ruleset`, and the [Adaptations register](https://mmacy.github.io/osrlib-python/adaptations/) documents how osrlib resolves ambiguous B/X rules and tabletop referee procedures.

## Contributing

Development requires Python 3.14 or later and [uv](https://docs.astral.sh/uv/). Clone the repository, install the development, documentation, and example dependencies with `uv sync`, and run the CI checks:

```sh
git clone https://github.com/mmacy/osrlib-python.git
cd osrlib-python
uv sync
uv run ruff format --check
uv run ruff check
uv run pyright
uv run pytest --slow
uv run mkdocs build --strict
```

### SRD data pipeline

The compiler in `tools/srd_compile/` parses the scraped SRD markdown in `srd/` and writes the validated JSON data files in `src/osrlib/data/`. Do not edit `srd/` or `src/osrlib/data/` by hand. After changing compiler code or overrides, regenerate the data files and commit the updated files in `src/osrlib/data/` with your change:

```sh
uv run python -m tools.srd_compile
```

CI runs this command and fails if `src/osrlib/data/` has uncommitted changes. Put parser corrections in `tools/srd_compile/overrides/` with a non-empty `reason` field; the compiler applies them during generation and records each modified field path in the entry's `overrides_applied` list.

## Licensing

osrlib's Open Game Content comes from the Old-School Essentials System Reference Document (SRD), which Necrotic Gnome published under the Open Game License 1.0a before 2026. The `srd/` directory is a copy of the SRD as Necrotic Gnome published it under that license. The SRD's former address now serves a 2026 rules reference, which isn't Open Game Content, and osrlib includes none of it. [`LICENSE-OGL.md`](https://github.com/mmacy/osrlib-python/blob/main/LICENSE-OGL.md) contains the license with its complete Section 15 copyright notice, and the wheel includes an identical copy in `osrlib/data/`.

As section 8 of the Open Game License requires, these portions of osrlib are Open Game Content:

- The SRD files in the repository's `srd/` directory.
- The game data files (`*.json`) in the `osrlib/data/` package directory, which osrlib compiles from `srd/`.
- Passages quoted from the SRD, wherever they appear in osrlib. Quoted passages appear in docstrings, documentation pages, compiler overrides and string constants, tests and saved test fixtures, and the changelog.
- The documentation site's reference pages that list content ids, which osrlib generates from the game data files.

Everything else in osrlib isn't Open Game Content. That includes the library code, the tools, and the prose that osrlib's contributors wrote, all licensed under the MIT license. The MIT license text is in the `LICENSE` file at the root of the repository and in the wheel's `.dist-info/licenses/` directory.

osrlib is an independent project and is not affiliated with or endorsed by Necrotic Gnome. "Old-School Essentials" is a trademark of Necrotic Gnome, used here only to identify the source document. osrlib makes no claim of compatibility.

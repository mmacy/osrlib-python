# Quickstart

osrlib requires Python 3.14 or later. Install [osrlib from PyPI](https://pypi.org/project/osrlib/) with `uv`:

```sh
uv add osrlib
```

Or install with `pip`:

```sh
pip install osrlib
```

To run every step together with imports included, copy [the complete program](#the-complete-program).

## Roll the party

Call [`create_character`][osrlib.core.character.create_character] with a `class_id` from [`load_classes`][osrlib.data.load_classes] (see [the class id index][classes-index]) and a named stream from [`RngStreams`][osrlib.core.rng.RngStreams], so using the same master seed reproduces the same rolls. `create_character` rolls 1st-level ability scores, checks the class requirements, rolls hit points and starting gold, and returns a [`CharacterCreationResult`][osrlib.core.character.CharacterCreationResult] whose `.character` attribute you pass to [`Party`][osrlib.crawl.party.Party]. The result's `ability_rolls.sub_par` is true when the scores as rolled are sub-par, so that a referee may let the player discard the character and start again. osrlib only reports the fact, and `create_character` never rerolls sub-par scores. If the rolled scores miss the class minimums, `create_character` raises `ValueError` after advancing `stream`, so retry with that same `stream` instance rather than creating a new `RngStreams`:

```{.python .no-run}
# Roll two 1st-level characters; every random draw comes from a named, seeded stream.
rules = Ruleset()
creation = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
fighter = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=creation)
cleric = create_character(name="Osric", class_id="cleric", alignment=Alignment.LAWFUL, ruleset=rules, stream=creation)
party = Party(members=[fighter.character, cleric.character])
```

### Start with a ready-made party

To play at once with a full party, call [`generate_party`][osrlib.crawl.party_generation.generate_party] instead. It rolls six characters of mixed classes, buys each one's gear with their starting gold, and lists them in marching order. Their spells are already memorized, so a magic-user can cast on the first day. Pass an adventure's [`party`][osrlib.crawl.adventure.Adventure.party] as `party_spec` to get the number and level of characters the adventure is written for. First-level hit points follow the [`Ruleset`][osrlib.core.ruleset.Ruleset]: `max_hp_at_first_level` gives every character the most their hit die can, and `hp_reroll_at_first_level` rolls a 1 or a 2 again. Turn one of them on to make a new party harder to kill:

```python
from osrlib.core.character import CHARACTER_CREATION_STREAM
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import PartySpec
from osrlib.crawl.party import Party
from osrlib.crawl.party_generation import generate_party

rules = Ruleset(max_hp_at_first_level=True)
creation = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
rolled = generate_party(ruleset=rules, stream=creation, party_spec=PartySpec(min_level=1, max_level=3))
party = Party(members=list(rolled.characters))
print([(member.class_id, member.max_hp) for member in party.members])
# [('cleric', 4), ('dwarf', 8), ('halfling', 6), ('fighter', 5), ('thief', 5), ('magic_user', 5)]
```

Pass the same `rules` to [`GameSession.new`][osrlib.crawl.session.GameSession.new] when you start the session.

When some players bring a character, pass those characters as `members`, and the function rolls only the rest, of the classes the party lacks. Pass `count` and `level` to choose them yourself, and `names` to name the characters.

## Build the adventure

Combine a [`TownSpec`][osrlib.crawl.adventure.TownSpec] and one or more [`DungeonSpec`][osrlib.crawl.dungeon.DungeonSpec] instances into an [`Adventure`][osrlib.crawl.adventure.Adventure]. In [`LevelSpec`][osrlib.crawl.dungeon.LevelSpec], cell boundaries default to solid walls unless listed in `edges`: setting `"1,0:west"` to `Edge(kind=EdgeKind.OPEN)` opens the west boundary of cell `(1, 0)`, connecting `entrance=(0, 0)` to `(1, 0)` (see [Building an adventure](building-an-adventure.md)):

```{.python .no-run}
# The smallest adventure: a town and a one-corridor dungeon, two cells joined west-east.
crypt = DungeonSpec(
    id="crypt",
    name="The Old Crypt",
    levels=(LevelSpec(number=1, width=2, height=1, entrance=(0, 0), edges={"1,0:west": Edge(kind=EdgeKind.OPEN)}),),
)
town = TownSpec(name="Startingdale", travel_turns={"crypt": 1})
adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,))
```

## Start the session and move

Call [`GameSession.new`][osrlib.crawl.session.GameSession.new] with your party, adventure, master seed, and [`Ruleset`][osrlib.core.ruleset.Ruleset] to start a [`GameSession`][osrlib.crawl.session.GameSession] in `town`. Execute [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] to travel to the dungeon entrance and switch `session.mode` to `SessionMode.EXPLORING`:

```{.python .no-run}
# A session starts in town; entering the dungeon switches it to exploring.
session = GameSession.new(party, adventure, seed=7, ruleset=rules)
session.execute(EnterDungeon(dungeon_id="crypt"))
assert session.mode is SessionMode.EXPLORING
```

Advance play by passing commands to [`GameSession.execute`][osrlib.crawl.session.GameSession.execute]. When a command is legal, `result.accepted` is `True`, the session updates state, and `result.events` lists the typed events for that action. Events contain structured fields, a `visibility`, and a message `code` rather than English prose. Before you show an event to players, pass it to [`player_copy`][osrlib.crawl.events.player_copy], which returns `None` for a referee-only event and blanks the authored ids a player event can contain (see [Views and visibility](../guides/views-and-visibility.md)), and call [`format_message`][osrlib.messages.format_message] for a default English sentence or render the event fields directly in your UI:

```{.python .no-run}
# Commands in, events out: send the players their copy of each event.
result = session.execute(MoveParty(direction=Direction.EAST))
assert result.accepted
copies = [player_copy(event) for event in result.events]
lines = [format_message(copy) for copy in copies if copy is not None]
print(lines[0])
# The party moves to (1, 0), facing east.
```

If a rule blocks the command (such as moving into a wall), `result.accepted` is `False`, `result.rejections` lists the structured [`Rejection`][osrlib.core.validation.Rejection] codes, and session state, RNG streams, and the clock remain unchanged.

## Save and load

Call [`save_game`][osrlib.persistence.save_game] to serialize the session (including the adventure, party, explored dungeon state, and RNG stream positions) to a JSON-compatible dict, and call [`load_game`][osrlib.persistence.load_game] to restore a running session from the decoded JSON:

```{.python .no-run}
# The whole session round-trips through JSON.
document = save_game(session)
restored = load_game(json.loads(json.dumps(document)))
assert save_game(restored) == document
```

To reproduce a bug, pass the same document to [`replay_session`][osrlib.persistence.replay_session]. It starts from the opening, the state before the first command, and runs the logged commands again. For an older save without an opening or a separate command log, see [Determinism, saves, and replay](../guides/determinism-saves-replay.md).

## The complete program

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
from osrlib.persistence import load_game, replay_session, save_game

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
assert save_game(replay_session(document)) == document
```

## Where next

- [Building an adventure](building-an-adventure.md) - laying out dungeon grids, edges, doors, keyed areas, traps, and treasure.
- [Gates, triggers, and quests](../guides/gates-triggers-quests.md) - gating doors and stairs, reacting to events with triggers, and defining quests.
- [Sessions, commands, and events](../guides/sessions-commands-events.md) - handling session modes, command rejections, JSON parsing, and the event log.
- [Carrying a party between adventures](../guides/carrying-a-party.md) - starting another adventure with the party you rolled.
- [Determinism, saves, and replay](../guides/determinism-saves-replay.md) - saving sessions, migrating older saves, and replaying a save or a separate command log.
- [The TUI crawler](../front-ends/tui-crawler.md) - walking through a complete terminal dungeon crawler built on osrlib.

# The barrow crawler

Play a short dungeon crawl from character creation to leveling up. The crawler uses osrlib and the Python standard library. Every turn goes through `GameSession.execute`.

## Running it

```sh
uv run python -m examples.tui_crawler
```

Create four adventurers at the prompts, then try these commands.

```text
enter                # travel from town into the barrow
move e               # move a cell (n/s/e/w)
fight                # engage and auto-resolve battle rounds
take idol_shrine     # empty a cache (or `take pile` for dropped loot)
take cache-0001      # generated hoards are caches in the state overlay
stairs               # take the stairs on this cell
use character-0001 magic-item-0001   # drink, read, or activate a magic item
rest turn            # rest (turn / night / day)
town                 # return to town from the entrance
endtrip              # finish an open trip in town after a teleport
sell all             # sell carried valuables at full value
give character-0001 character-0002 550  # hand coin to a companion (coin weighs!)
heal character-0002 cure_light_wounds   # buy a temple service
status               # party summary, active and failed quests included
journal              # the party's journal, in order of discovery
quit
```

To replay a transcript with a fixed party and seed, run this command.

```sh
uv run python -m examples.tui_crawler --seed 39 --script examples/tui_crawler/scripts/milestone.txt
```

That transcript follows the party on two trips. On the first, the party loots a goblin lair, fights rival adventurers, earns XP on the walk home, and does business in town. On the second it brings home the Jade Idol, wins the adventure, and earns the temple's reward. `tests/test_example_crawler.py` runs this script as an integration test.

If you adapt the crawler for an adventure that teleports the party to town with an open trip, use `endtrip` before shopping. The `town` command already settles the trip when the party walks home.

## The quest, as adventure data

`content.py` defines the Jade Idol as a `GearTemplate`, puts it in the shrine cache, and defines the quest with `QuestSpec`.

- Crossing the barrow's threshold activates the quest and adds the offer to the party's journal.
- The first objective requires picking up `jade-idol`. The second requires entering town with it.
- `concludes_adventure=True` and the default `wins_on="return"` mean the party wins in town once the quest is complete and the trip has ended.
- The temple then pays 200 gp to the lead survivor, grants XP to the party, and sets `quest.idol` to `"recovered"`.

`__main__.py` registers `Interpreter(session)` to match the clauses and issue commands with `source="quest:the-idol"`. To write your own listener, see [Listeners and flags](https://mmacy.github.io/osrlib-python/guides/listeners-and-flags/).

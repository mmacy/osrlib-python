# Using the rules without a session

Use `osrlib.core` directly when you want to roll dice, resolve combat, generate treasure, or query B/X tables from a script, combat simulator, or content validator without creating an adventure or a [`GameSession`][osrlib.crawl.session.GameSession]. `osrlib.core` never imports `osrlib.crawl`. Catalogs, templates (`MonsterTemplate`, `ClassDefinition`, `SpellTemplate`), and `Ruleset` are frozen models, whereas spawned combatants (`Character` and `MonsterInstance`) are mutable instances that combat and advancement functions update in place.

Create an [`RngStreams`][osrlib.core.rng.RngStreams] instance from a master seed and pass an explicit stream to each function that rolls dice. The [RNG streams reference](../reference/rng-streams.md) lists the standard stream names. You can also supply a name of your choice. The same master seed and stream name always produce the same sequence of draws.

## Parse and roll dice

Write dice expressions as `NdS` (`N` dice of `S` sides), with an optional `+M` or `-M` modifier and an optional `×K` multiplier (`x` and `*` also work as ASCII aliases for `×`). `N` defaults to `1`, `d%` is an alias for `d100`, and `S` must be one of `2`, `3`, `4`, `6`, `8`, `10`, `12`, `20`, or `100`.

osrlib evaluates `(sum of dice + modifier) × multiplier`, applying the modifier *before* the multiplier in accordance with B/X treasure tables (so `2d6+1×10` evaluates `(2d6 + 1) × 10` rather than `2d6 + 10`). Call [`parse`][osrlib.core.dice.parse] to validate a string into a [`DiceExpression`][osrlib.core.dice.DiceExpression], and call [`roll`][osrlib.core.dice.roll] with a stream to get a [`RollResult`][osrlib.core.dice.RollResult] containing both `rolls` and `total` (you can also pass a raw string such as `"3d6"` directly to `roll`):

```{.python .no-run}
# The dice grammar: NdS, an optional +/-modifier, an optional x multiplier. The
# modifier applies before the multiplier -- (sum of dice + modifier) x multiplier.
expression = parse("2d6+1×10")
assert (expression.count, expression.sides, expression.modifier, expression.multiplier) == (2, 6, 1, 10)

# Bring your own RngStreams -- no session, no crawl import anywhere in this file.
streams = RngStreams(master_seed=2026)
rolled = roll(expression, streams.get("scratch"))
assert rolled.total == (sum(rolled.rolls) + 1) * 10
```

## Create combatants and resolve an attack

Call [`create_character`][osrlib.core.character.create_character] with a [`Ruleset`][osrlib.core.ruleset.Ruleset] and a stream to roll a character, and call [`spawn_monster`][osrlib.core.monsters.spawn_monster] with a [`MonsterTemplate`][osrlib.core.monsters.MonsterTemplate] from [`load_monsters`][osrlib.data.load_monsters] (see [the monster id index][monsters-index]) and a unique ID from [`IdAllocator`][osrlib.core.monsters.IdAllocator] to instantiate a monster.

Pass both combatants and an [`AttackContext`][osrlib.core.combat.AttackContext] to [`resolve_attack`][osrlib.core.combat.resolve_attack] (`attack=None` resolves an unarmed strike). `resolve_attack` runs the attack roll, weapon-immunity check, and damage roll, and deducts any damage from `defender.current_hp` in place, so do not subtract `attack.damage` a second time:

```{.python .no-run}
rules = Ruleset()

# Character creation is a kernel function too: no Party or GameSession required.
hero = create_character(
    name="Thistle",
    class_id="fighter",
    alignment=Alignment.LAWFUL,
    ruleset=rules,
    stream=streams.get(CHARACTER_CREATION_STREAM),
).character

# Spawn a monster from the compiled catalog and resolve one unarmed attack against it.
allocator = IdAllocator()
goblin_template = load_monsters().get("goblin")
goblin = spawn_monster(goblin_template, id=allocator.allocate("monster"), stream=streams.get(MONSTER_SPAWN_STREAM))
hp_before = goblin.current_hp
attack = resolve_attack(hero, goblin, None, context=AttackContext(), ruleset=rules, stream=streams.get(COMBAT_STREAM))
if attack.attack_roll.hit:
    assert attack.damage is not None and attack.damage >= 1
    assert goblin.current_hp == hp_before - attack.damage
else:
    assert attack.damage is None
    assert goblin.current_hp == hp_before
```

`resolve_attack` returns an [`AttackResult`][osrlib.core.combat.AttackResult] whose `events` field contains typed kernel events. Inspect them directly or pass them to [`format_message`][osrlib.messages.format_message].

For the abstract part of a [fight on a wilderness hex](overland-travel.md#read-distances-in-feet), pass the actual distance in feet and set `range_scale=3` on `AttackContext` for missiles or [`CastContext`][osrlib.core.spells.CastContext] for spells. For example, `AttackContext(distance_feet=450, range_scale=3)` puts a target at the limit of a short bow's long range. On the grid use the default `range_scale=1`. Use the original catalog ranges with these contexts. A `GameSession` sets the scale for you.

## Generate treasure by type

Call [`generate_treasure`][osrlib.core.treasure.generate_treasure] with a B/X treasure-type letter selecting a hoard table (see [the treasure type index][treasure-types-index]), a `tier` (`"basic"` or `"expert"` for magic-item subtables, which `GameSession` derives from the highest living party level), an RNG stream, and an `IdAllocator`:

```{.python .no-run}
# Roll a treasure type letter's contents directly -- no dungeon, no keyed area.
treasure = generate_treasure("A", tier="basic", stream=streams.get(TREASURE_STREAM), allocator=allocator)
assert treasure.coins.value_cp >= 0
```

`generate_treasure` rolls coins, gems, jewellery, and magic items in table order and returns a [`GeneratedTreasure`][osrlib.core.items.GeneratedTreasure] (`coins`, with `value_cp` giving total coin value in copper pieces, `valuables`, and `magic_items`) with distinct IDs assigned from `allocator`.

## Look up combat tables

Functions in [`osrlib.core.tables`][osrlib.core.tables] perform pure table lookups without touching an RNG stream, so you can roll dice separately or feed fixed totals in tests. For example, [`reaction_result`][osrlib.core.tables.reaction_result] resolves a 2d6 total against [`ReactionTable`][osrlib.core.tables.ReactionTable] from [`load_combat_tables`][osrlib.data.load_combat_tables] into a [`ReactionResult`][osrlib.core.tables.ReactionResult] (such as `HOSTILE` or `FRIENDLY`):

```{.python .no-run}
# A reaction roll composed from two lower-level kernel pieces: 2d6, then the table.
total = roll("2d6", streams.get("encounter")).total
reaction = reaction_result(load_combat_tables().reaction, total)
assert 2 <= total <= 12
assert reaction in ReactionResult
```

When you don't need to supply or inspect the raw roll separately, call [`roll_reaction`][osrlib.core.combat.roll_reaction] or [`check_morale`][osrlib.core.combat.check_morale] in `osrlib.core.combat`, which roll 2d6 and look up the table result in one step.

## The complete program

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.combat import COMBAT_STREAM, AttackContext, resolve_attack
from osrlib.core.dice import parse, roll
from osrlib.core.monsters import MONSTER_SPAWN_STREAM, IdAllocator, spawn_monster
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult, reaction_result
from osrlib.core.treasure import TREASURE_STREAM, generate_treasure
from osrlib.data import load_combat_tables, load_monsters

# The dice grammar: NdS, an optional +/-modifier, an optional x multiplier. The
# modifier applies before the multiplier -- (sum of dice + modifier) x multiplier.
expression = parse("2d6+1×10")
assert (expression.count, expression.sides, expression.modifier, expression.multiplier) == (2, 6, 1, 10)

# Bring your own RngStreams -- no session, no crawl import anywhere in this file.
streams = RngStreams(master_seed=2026)
rolled = roll(expression, streams.get("scratch"))
assert rolled.total == (sum(rolled.rolls) + 1) * 10

rules = Ruleset()

# Character creation is a kernel function too: no Party or GameSession required.
hero = create_character(
    name="Thistle",
    class_id="fighter",
    alignment=Alignment.LAWFUL,
    ruleset=rules,
    stream=streams.get(CHARACTER_CREATION_STREAM),
).character

# Spawn a monster from the compiled catalog and resolve one unarmed attack against it.
allocator = IdAllocator()
goblin_template = load_monsters().get("goblin")
goblin = spawn_monster(goblin_template, id=allocator.allocate("monster"), stream=streams.get(MONSTER_SPAWN_STREAM))
hp_before = goblin.current_hp
attack = resolve_attack(hero, goblin, None, context=AttackContext(), ruleset=rules, stream=streams.get(COMBAT_STREAM))
if attack.attack_roll.hit:
    assert attack.damage is not None and attack.damage >= 1
    assert goblin.current_hp == hp_before - attack.damage
else:
    assert attack.damage is None
    assert goblin.current_hp == hp_before

# Roll a treasure type letter's contents directly -- no dungeon, no keyed area.
treasure = generate_treasure("A", tier="basic", stream=streams.get(TREASURE_STREAM), allocator=allocator)
assert treasure.coins.value_cp >= 0

# A reaction roll composed from two lower-level kernel pieces: 2d6, then the table.
total = roll("2d6", streams.get("encounter")).total
reaction = reaction_result(load_combat_tables().reaction, total)
assert 2 <= total <= 12
assert reaction in ReactionResult
```

## Plan a day in the wilderness

Use [`osrlib.core.wilderness`][osrlib.core.wilderness] to work out how far a party can march and what it might meet. Pass the slowest member's base movement rate in feet. Allow 360 rounds per hour and six miles per hex.

Four adventurers plan an eight-hour march through jungle at a base rate of 90 feet. With this seed they meet five wyverns. Assume neither side is surprised and the wyverns pursue at their flying rate of 240 feet.

```python
from osrlib.core import wilderness as wild
from osrlib.core.dice import roll
from osrlib.core.rng import RngStreams, StreamName

terrain = wild.Terrain.JUNGLE
rules = wild.TERRAIN_RULES[terrain]
rounds = wild.rounds_to_leave(terrain, rate=90)
whole_hexes, remaining = divmod(8 * 360, rounds)
parts = wild.crossed_after(terrain, rate=90, rounds=remaining)
print(6 * (whole_hexes + parts / wild.HEX_PARTS), rules.lost_in_six)
# 9.0 3

streams = RngStreams(42)
print(wild.roll_losing_direction(terrain, streams.get(wild.TRAVEL_STREAM)))
# (1, -1)

stream = streams.get(wild.WILDERNESS_STREAM)
die, met = wild.roll_encounter_check(rules.encounter_in_six, stream)
assert met
row = wild.roll_wilderness_encounter(terrain, stream)
assert row.name == "Wyvern" and row.count_dice == "1d6"
count = roll(row.count_dice, stream).total
chance = wild.evasion_chance(terrain, fleeing=4, pursuers=count, fleeing_rate=90, pursuit_rate=240)
die, escaped = wild.roll_evasion(chance, streams.get(StreamName.ENCOUNTER))
print(row.name, count, chance, die, escaped)
# Wyvern 5 90 16 True
```

The party can cover 9 miles, or one and a half hexes. The chance of losing direction is 3 in 6. The referee rolled a 1, so the party veers one hex side to the left (`-1`). The party has a 90% chance to evade the wyverns and gets away on a roll of 16.

[`crossed_after`][osrlib.core.wilderness.crossed_after] measures progress through the last hex in equal parts. Pass `crossed=parts` to [`rounds_to_leave`][osrlib.core.wilderness.rounds_to_leave] when the party resumes.

If the encounter roll returns a [`HighLevelPartyRow`][osrlib.core.npc.HighLevelPartyRow], pass the whole row to [`generate_high_level_party`][osrlib.core.npc.generate_high_level_party] to create the leader and followers.

## Where next

- [Sessions, commands, and events](sessions-commands-events.md) - running `GameSession` with managed RNG streams.
- [Carrying a party between adventures](carrying-a-party.md) - preserving the party's clock and ID counters.
- [Determinism, saves, and replay](determinism-saves-replay.md) - seed and stream guarantees built on `RngStreams`.
- [The API reference](../reference/api/index.md) - module-by-module reference for `osrlib.core`.

# RNG streams

Every random draw in osrlib comes from a named stream, and every stream is forked from the session's master seed. Given the same master seed and the same stream key, a stream produces the same sequence of draws, and it produces that sequence no matter what any other stream does. Drawing a hundred rolls from the treasure stream never changes what the combat stream yields next. That per-key independence is what makes deterministic replays and saved games reliable. Two sessions built from the same seed replay identically, and adding new draws to one subsystem never shifts another subsystem's rolls.

Each stream is identified by a plain string key, like `"combat"` or `"treasure"`. [`StreamName`][osrlib.core.rng.StreamName] defines those keys, and every constant in the table below is one of its members, so a key has one spelling in the library. Draw with a member rather than a string you type out: [`RngStreams.get`][osrlib.core.rng.RngStreams.get] forks a new stream for any string, so if you mistype a key, you get plausible numbers from a new stream instead of an error.

Code that uses the kernel functions directly (standalone, outside of a running game) passes an explicit stream into each function call. A [`GameSession`][osrlib.crawl.session.GameSession] does this for you: it builds an `RngStreams` container from the session's master seed and passes the correctly named stream to each kernel function that needs one, so you don't need to touch a stream during ordinary play.

The table below lists every key, the constant for it, and what it governs.

| Stream key | Constant | Governs |
| --- | --- | --- |
| `"character_creation"` | [`CHARACTER_CREATION_STREAM`][osrlib.core.character.CHARACTER_CREATION_STREAM] | Character creation: ability scores, first-level hit points, starting gold. |
| `"advancement"` | [`ADVANCEMENT_STREAM`][osrlib.core.character.ADVANCEMENT_STREAM] | In-play advancement: level-up hit point rolls, and the hit points lost to energy drain. |
| `"combat"` | [`COMBAT_STREAM`][osrlib.core.combat.COMBAT_STREAM] | Battle resolution: attack rolls, damage rolls, saving throws, morale checks, initiative, reaction rolls, and a thief's hide in shadows and move silently rolls in a battle. |
| `"effects"` | [`EFFECTS_STREAM`][osrlib.core.effects.EFFECTS_STREAM] | Draws inside the effects engine: onset and duration dice, revival delays. |
| `"monster_spawn"` | [`MONSTER_SPAWN_STREAM`][osrlib.core.monsters.MONSTER_SPAWN_STREAM] | Monster spawning: hit point rolls when a monster instance is created. |
| `"npc_party"` | [`NPC_PARTY_STREAM`][osrlib.core.npc.NPC_PARTY_STREAM] | NPC adventuring-party generation: composition, class and level, ability scores, hit points, spell picks. Also the alignment, ability scores, hit points, and spell picks of a companion who joins through `JoinParty`. |
| `"magic"` | [`MAGIC_STREAM`][osrlib.core.spells.MAGIC_STREAM] | Spell resolution: targeting, damage, cast-time forced saves, dispel survival rolls, turning undead. |
| `"treasure"` | [`TREASURE_STREAM`][osrlib.core.treasure.TREASURE_STREAM] | Treasure generation: presence rolls, quantity dice, per-item resolution, magic item rolls. |
| `"hiring"` | [`HIRING_STREAM`][osrlib.core.retainers.HIRING_STREAM] | Hiring retainers: an applicant's reaction to an offer, with every roll a "Roll again" result calls for. |
| `"loyalty"` | [`LOYALTY_STREAM`][osrlib.core.retainers.LOYALTY_STREAM] | Retainers' loyalty checks. |
| `"travel"` | [`TRAVEL_STREAM`][osrlib.core.wilderness.TRAVEL_STREAM] | Whether the party loses its way, which way it veers, and how many people it feeds by foraging. |
| `"wilderness"` | [`WILDERNESS_STREAM`][osrlib.core.wilderness.WILDERNESS_STREAM] | The hour and result of a wilderness encounter check, and the group that it brings. |
| `"wandering"` | [`WANDERING_STREAM`][osrlib.crawl.session.WANDERING_STREAM] | Dungeon wandering checks, group counts and variant picks. |
| `"encounter"` | [`ENCOUNTER_STREAM`][osrlib.crawl.session.ENCOUNTER_STREAM] | Surprise, distance, and reaction rolls, dungeon distractions, evasion and pursuit on a hex, and group counts for monsters or NPC parties spawned by command. |
| `"exploration"` | [`EXPLORATION_STREAM`][osrlib.crawl.session.EXPLORATION_STREAM] | Exploration: forcing doors, listening, searching, traps, tinder, and thief skill checks outside a battle. |
| `"monster_action"` | [`MONSTER_ACTION_STREAM`][osrlib.crawl.session.MONSTER_ACTION_STREAM] | Monster action policy during battle: which action a monster group takes each round, which target it picks, and which attack routine a monster uses when it has a free choice. |
| `"adjudication"` | [`ADJUDICATION_STREAM`][osrlib.crawl.session.ADJUDICATION_STREAM] | The referee's ad-hoc adjudication rolls: freeform dice commanded through the seeded session. |
| `"recruit"` | [`RECRUIT_STREAM`][osrlib.crawl.session.RECRUIT_STREAM] | A new player character the players find in town: ability scores, first-level hit points, starting gold. |
| `"generation_setting"` | [`StreamName.GENERATION_SETTING`][osrlib.core.rng.StreamName.GENERATION_SETTING] | Dungeon generation: the dungeon setting d6, when you pass no setting. |
| `"generation_layout"` | [`StreamName.GENERATION_LAYOUT`][osrlib.core.rng.StreamName.GENERATION_LAYOUT] | Dungeon generation: each level's layout, on a stream of its own. |
| `"generation_stocking"` | [`StreamName.GENERATION_STOCKING`][osrlib.core.rng.StreamName.GENERATION_STOCKING] | Dungeon generation: each level's lair and room contents, on a stream of its own. |

## Character streams

Character creation and in-play advancement are split into two separate streams so that changing one never disturbs the other's draws.

The [`CHARACTER_CREATION_STREAM`][osrlib.core.character.CHARACTER_CREATION_STREAM] (key `"character_creation"`) covers one-time creation draws: rolling ability scores, first-level hit points, and starting gold. The ability scores take 18 d6 draws with the default `"3d6"` method and 24 with the `"4d6_drop_lowest"` house rule of `Ruleset.ability_score_method`, so the hit die and the gold that follow come from different draws under the two methods. The `max_hp_at_first_level` house rule changes no draw.

[`generate_party`][osrlib.crawl.party_generation.generate_party] takes one stream for everything it rolls, usually this one, and draws from it in this order:

1. For each new character in turn, their ability scores, their gold, and one draw for their name. Once the 40 names run out, there's no draw for a name.
2. For each character in the same order, a hit die for each level that has one, and then one draw for each spell.

A character's first three rolls therefore don't depend on how many characters you ask for, their level, the characters already in the party, or the hit point options. When the name they drew is taken, by a member, a name you give, or a character rolled earlier, they get the first free name on the list with no draw. That can be a name a later character drew, who then gets the next free one.

The [`ADVANCEMENT_STREAM`][osrlib.core.character.ADVANCEMENT_STREAM] (key `"advancement"`) covers hit point rolls when a character levels up during play, and the hit point rolls for the levels or Hit Dice that energy drain takes away.

## Combat and effects streams

The [`COMBAT_STREAM`][osrlib.core.combat.COMBAT_STREAM] (key `"combat"`) covers the battle-resolution kernel: attack rolls, damage rolls, saving throws, morale checks, initiative, and reaction rolls made in combat. It also covers the two thief skills a battle rolls: hide in shadows when a thief's `hide` declaration resolves, and move silently when that thief's back-stab from hiding comes up.

The [`EFFECTS_STREAM`][osrlib.core.effects.EFFECTS_STREAM] (key `"effects"`) is separate from combat and covers draws internal to the effects engine: rolled onset and duration dice for conditions like poison or paralysis, and revival delays. Because effects have a separate stream, a change to how battle resolves never shifts which round an effect ticks or expires.

## Monster and NPC streams

The [`MONSTER_SPAWN_STREAM`][osrlib.core.monsters.MONSTER_SPAWN_STREAM] (key `"monster_spawn"`) covers hit point rolls at the moment a monster instance is spawned from its template.

The [`NPC_PARTY_STREAM`][osrlib.core.npc.NPC_PARTY_STREAM] (key `"npc_party"`) covers generating an NPC adventuring party through the same character-creation kernel player characters use: the shared alignment, each member's class and level, ability scores, hit points, and spell picks. An NPC party's treasure and any Expert-class magic items are generated on the treasure stream instead, since they are treasure procedures. A [`JoinParty`][osrlib.crawl.commands.JoinParty] draws from this stream too, for whatever the adventure's [`CharacterSpec`][osrlib.crawl.adventure.CharacterSpec] leaves unstated: a d6 for the alignment, 3d6 for each ability score, the hit dice, which are rolled even when the hit points are stated, and a spell caster's spell picks. A game in which no character joins and no NPC party appears never creates the stream.

## Magic stream

The [`MAGIC_STREAM`][osrlib.core.spells.MAGIC_STREAM] (key `"magic"`) covers every draw made while resolving a spell: targeting, damage dice, touch-attack rolls, cast-time forced saving throws, dispel-survival rolls, and both rolls involved in turning undead. Durations rolled when an effect attaches, and saves rolled later when that effect ticks (like a charm spell's periodic re-save), draw from the effects stream instead, following the same convention as the rest of the effects engine.

## Treasure stream

The [`TREASURE_STREAM`][osrlib.core.treasure.TREASURE_STREAM] (key `"treasure"`) covers treasure generation end to end, in the order a treasure entry is printed: whether a treasure type is present at all, how much of it there is, and the resolution of each individual coin hoard, gem, piece of jewellery, or magic item. The session also uses this stream to roll the details of a magic item granted with [`GrantItem`][osrlib.crawl.commands.GrantItem], like a wand's charges.

## Retainer streams

The [`HIRING_STREAM`][osrlib.core.retainers.HIRING_STREAM] (key `"hiring"`) covers the reaction roll for an applicant when a character offers to hire them as a retainer: the 2d6 of [`roll_hiring_reaction`][osrlib.core.retainers.roll_hiring_reaction], and every further 2d6 that a "Roll again" result calls for. The roll is separate from the encounter stream's monster reaction rolls, so hiring in town never changes how the next monsters react.

The [`LOYALTY_STREAM`][osrlib.core.retainers.LOYALTY_STREAM] (key `"loyalty"`) covers the 2d6 of each retainer's loyalty check, which [`check_loyalty`][osrlib.core.retainers.check_loyalty] rolls. A retainer checks loyalty in place of morale, and the check has a separate stream from combat, so a check made in the middle of a battle never changes the battle's attack, damage, or morale rolls.

osrlib doesn't write a stream to a save until something first asks for it: [`RngStreams.get`][osrlib.core.rng.RngStreams.get] creates the stream, whether or not anything then draws from it, and a save lists every stream that exists. A caller should ask for these two streams only when it makes the roll, and never for a command it refuses or in a game with no retainers. A game that never hires a retainer then saves and replays exactly as it did before these two streams existed.

## Wilderness streams

Pass [`TRAVEL_STREAM`][osrlib.core.wilderness.TRAVEL_STREAM] to [`RngStreams.get`][osrlib.core.rng.RngStreams.get] for direction and foraging rolls. Use [`WILDERNESS_STREAM`][osrlib.core.wilderness.WILDERNESS_STREAM] for the daily encounter check so that a change in navigation leaves the next encounter roll alone. Roll distance, evasion, and pursuit on [`StreamName.ENCOUNTER`][osrlib.core.rng.StreamName.ENCOUNTER], as the game does. Then a check that the players never see can't change a chase.

For a high-level NPC party, [`roll_wilderness_encounter`][osrlib.core.wilderness.roll_wilderness_encounter] rolls the number of followers in each role on the wilderness stream. [`generate_high_level_party`][osrlib.core.npc.generate_high_level_party] uses `npc_party` for the members and `treasure` for magic items and the party's treasure. See [Plan a day in the wilderness](../guides/rules-without-a-session.md#plan-a-day-in-the-wilderness) for a complete example of a march and an encounter.

## Crawl-session streams

The dungeon-crawl loop has separate streams, defined in `osrlib.crawl.session` beside [`GameSession`][osrlib.crawl.session.GameSession] rather than in a kernel module, since they only make sense in the context of a running session.

The [`WANDERING_STREAM`][osrlib.crawl.session.WANDERING_STREAM] (key `"wandering"`) covers the dungeon wandering-monster check, how many monsters appear, and which variant appears when a wandering table entry has more than one.

The [`ENCOUNTER_STREAM`][osrlib.crawl.session.ENCOUNTER_STREAM] (key `"encounter"`) covers surprise, distance, and reaction rolls everywhere. In a dungeon it also covers distraction checks. On a hex it also covers evasion, the direction of flight, and whether pursuers catch up. It also covers the group-size roll when a command spawns a monster group or NPC party with dice rather than a fixed count.

The [`EXPLORATION_STREAM`][osrlib.crawl.session.EXPLORATION_STREAM] (key `"exploration"`) covers the rest of dungeon exploration: forcing doors, listening at doors, searching for secret doors or traps, disarming or triggering traps, lighting tinder, and thief skill checks like picking locks. A thief's skill rolls in a battle come from the combat stream instead.

The [`MONSTER_ACTION_STREAM`][osrlib.crawl.session.MONSTER_ACTION_STREAM] (key `"monster_action"`) covers the action policy that drives monster groups during battle: which action a group takes on its turn, which target it selects, and which attack routine a monster uses when its stat block offers a free choice. A monster with only one routine to choose from makes no draw for it. Because the policy has a separate stream, swapping in a different monster action policy never shifts the combat stream's attack and damage rolls.

The [`ADJUDICATION_STREAM`][osrlib.crawl.session.ADJUDICATION_STREAM] (key `"adjudication"`) covers the referee's ad-hoc rolls for freeform adjudication: dice commanded through the seeded session to resolve a chance outcome the content model can't express, like whether a frayed rope holds. Because these rolls have a separate stream, an ad-hoc referee roll never changes the draws of any other stream. The outcomes of encounters, combat, and exploration stay the same under replay, however many adjudication rolls the referee makes in between them.

The [`RECRUIT_STREAM`][osrlib.crawl.session.RECRUIT_STREAM] (key `"recruit"`) covers a new player character the players find in town. [`RollRecruit`][osrlib.crawl.commands.RollRecruit] rolls the ability scores, and [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit] later rolls the hit points and the gold. The stream is separate from character creation, which usually rolls the starting characters, so a recruit isn't a copy of one of them when the party and the session have the same seed. Like the two retainer streams, it's in a save only once the players have used it.

## Generation streams

[`generate_adventure`][osrlib.crawl.generation.generate_adventure] draws from three streams of its own, and no session draws from them, so they have no `*_STREAM` constant. It doesn't use an `RngStreams` container. It makes each stream with [`RngStream.from_seed_material`][osrlib.core.rng.RngStream.from_seed_material] from the seed you pass and a key:

- `"generation_setting"` rolls the dungeon setting d6. When you pass a setting, nothing draws from it.
- `"generation_layout:{n}"` lays out level `n`, where `n` is the level's number, such as `"generation_layout:2"`.
- `"generation_stocking:{n}"` stocks level `n`: its lair first, then its rooms.

Each level has its own layout stream and its own stocking stream, so a stocking argument never changes the map, and one level's draws never change another level. The same arguments give the same adventure within one osrlib version, but a later version can generate a different adventure from the same seed.

## Stream independence in practice

The following example creates two independent `RngStreams` containers from the same master seed and shows that the `"combat"` stream produces the same sequence in both, even after one of the containers draws from an unrelated `"treasure"` stream:

```python
from osrlib.core.rng import RngStreams

streams_a = RngStreams(master_seed=42)
streams_b = RngStreams(master_seed=42)

combat_a = streams_a.get("combat")
combat_b = streams_b.get("combat")

# Same master seed and same stream key always yield the same draw sequence.
assert combat_a.next_uint64() == combat_b.next_uint64()

# Drawing from an unrelated stream doesn't perturb the combat stream's sequence.
streams_a.get("treasure").next_uint64()
assert combat_a.next_uint64() == combat_b.next_uint64()
```

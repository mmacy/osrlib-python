"""Decide whether and how a fight starts: surprise, distance, reaction, parley, evasion, pursuit.

An encounter is the part of play between the moment the party and a group of monsters notice
each other and the first blow. The functions in this module open an encounter, run it round by
round, and close it. They work on a [`GameSession`][osrlib.crawl.session.GameSession] whose party
is in a dungeon or on a wilderness hex, with creatures the game has already spawned. When a fight starts,
[`osrlib.crawl.battle`][osrlib.crawl.battle] takes over. Battles are abstract unless the ruleset's
[`combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] is `"tactical"`. In that case, a dungeon battle uses the grid
of 5-foot squares that [`osrlib.crawl.tactical`][osrlib.crawl.tactical] describes, and so does a battle on a hex once
the sides are within 120 feet of each other. The encounter's rules, surprise, distance, reaction, and the chase after a
party that runs, are the same in both modes. The distance places the monsters on the grid, and a party that flees a
tactical battle across an exit starts the same chase as one that retreats from an abstract battle. In a dungeon, the
chase starts from the cell inside that exit.

[`start_encounter`][osrlib.crawl.encounter.start_encounter] opens an encounter and puts the
session in `encounter` mode. From there, you drive it with the encounter commands:

- [`Parley`][osrlib.crawl.commands.Parley] and [`Wait`][osrlib.crawl.commands.Wait] each take
  one encounter round (10 seconds of game time), and then the monsters act according to their
  stance, their attitude toward the party, described below. In a dungeon chase,
  `Wait` runs a round of pursuit. On a hex it stops the flight.
- [`Evade`][osrlib.crawl.commands.Evade] ends the encounter, or starts a chase when the monsters
  pursue.
- [`TurnUndead`][osrlib.crawl.commands.TurnUndead] ends the encounter when every monster is
  turned or destroyed, and otherwise starts a battle.
- [`ReadyItem`][osrlib.crawl.commands.ReadyItem] readies a weapon or a shield from a member's pack,
  and normally takes one encounter round.
- [`PartWays`][osrlib.crawl.commands.PartWays] takes one encounter round and ends the encounter
  with calm monsters, those whose stance is `"indifferent"` or `"friendly"`.
- [`UseFeature`][osrlib.crawl.commands.UseFeature] works a feature, such as a lever, in front of calm
  monsters. It takes one encounter round, or the feature's own turns.
- [`EngageBattle`][osrlib.crawl.commands.EngageBattle] starts a battle.
- [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield], a referee command, stores a battlefield
  of your own in [`EncounterState.supplied_field`][osrlib.crawl.encounter.EncounterState.supplied_field]
  for a tactical battle that follows.
- [`EndEncounter`][osrlib.crawl.commands.EndEncounter] ends the encounter whatever the stance, with
  the outcome you give it. It's a referee command, one your game logic issues rather than a player.

[`end_encounter`][osrlib.crawl.encounter.end_encounter] closes the encounter and puts the session
back in `traveling` on the same hex or `exploring` in a dungeon. A keyed group remembers how the
encounter ended. One left hostile meets the party
hostile on its next visit. One left calm, or that came to terms with the party, stays calm. It opens no
encounter the next time the party walks in, and [`Approach`][osrlib.crawl.commands.Approach] opens one
when the party goes up to it.

You rarely call `start_encounter` yourself. The session opens an encounter the same way for the
[`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] and
[`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty] commands, for the wandering-monster
check, and when the party enters a keyed area, an [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec]
the adventure describes, that has monsters. Call it directly when your own
code decides that a group has just come into view. When you send a `SpawnMonsters` while an
encounter is open, the session doesn't open another encounter. The new group joins the open
encounter without rolling surprise or reaction. During a chase the game refuses reinforcements.

Each group has a [`label`][osrlib.crawl.encounter.EncounterGroup.label] and a
[`label_plural`][osrlib.crawl.encounter.EncounterGroup.label_plural] to show the players, like
"goblin" and "goblins". The label is display text. To tell what kind of creature a group is, read
[`EncounterGroupView.family_id`][osrlib.crawl.views.EncounterGroupView.family_id] in the player view.

You follow the encounter through events from
[`osrlib.crawl.events`][osrlib.crawl.events]:

- A [`SurpriseRolledEvent`][osrlib.crawl.events.SurpriseRolledEvent] for each side.
- An [`EncounterStartedEvent`][osrlib.crawl.events.EncounterStartedEvent] with the number of
  monsters, the distance, and each group's description.
- A [`StanceChangedEvent`][osrlib.crawl.events.StanceChangedEvent] with the opening stance, and
  again each time the stance changes, with its `cause`.
- A [`ParleyAnsweredEvent`][osrlib.crawl.events.ParleyAnsweredEvent] for each
  [`Parley`][osrlib.crawl.commands.Parley], whether or not the stance changes.
- An [`EncounterRoundPassedEvent`][osrlib.crawl.events.EncounterRoundPassedEvent] for each round the
  party spends on a [`Wait`][osrlib.crawl.commands.Wait] outside a chase, unless the encounter ends there.
- An [`EncounterGroupJoinedEvent`][osrlib.crawl.events.EncounterGroupJoinedEvent] each time a
  `SpawnMonsters` adds a group to the open encounter.
- [`EvasionEvent`][osrlib.crawl.events.EvasionEvent] and
  [`PursuitEvent`][osrlib.crawl.events.PursuitEvent] during a dungeon chase, with an
  [`ExhaustionEvent`][osrlib.crawl.events.ExhaustionEvent] at the round limit. On a hex, a failed evasion
  leads to a [`FlightEvent`][osrlib.crawl.events.FlightEvent] for each completed day of flight.
- A [`MonsterDefeatedEvent`][osrlib.crawl.events.MonsterDefeatedEvent] for each slain or routed
  monster when the encounter closes.
- A [`LootDroppedEvent`][osrlib.crawl.events.LootDroppedEvent] when the slain drop treasure or gear
  in the pile where the party stands.
- An [`EncounterEndedEvent`][osrlib.crawl.events.EncounterEndedEvent] with the outcome.

The encounter events state the instance ids of the encounter's creatures and its keyed area, so an
adventure's triggers can react to a meeting after the command that changed it is done, as the
encounter patterns in [`osrlib.crawl.triggers`][osrlib.crawl.triggers] do.

The reaction roll is reported as a
[`ReactionRolledEvent`][osrlib.core.events.ReactionRolledEvent] that only the referee sees.
`start_encounter` also reports an [`EffectAttachedEvent`][osrlib.core.events.EffectAttachedEvent]
for each monster that regenerates, like a troll. Only the referee sees those too.

The stance is the monsters' current attitude toward the party, set by the reaction roll on 2d6 as the
encounter opens. The OSE SRD leaves what each result means in play to a human referee, so osrlib
applies these rules:

- 2 or less: the monsters attack. On a hex the party can try to evade first, unless only the party is surprised
  outside forest or jungle.
- 3 to 5, hostile: the monsters attack at the end of the next encounter round, unless the party
  has started to evade or a parley has improved the stance.
- 6 to 8, uncertain: the monsters wait. At the end of each encounter round, osrlib rolls the
  reaction again with no modifier, except in a round in which they answered a parley.
- 9 to 11, indifferent: the monsters let the party be. It can part from them, parley, or work a feature.
- 12 or more: the monsters are friendly, and the party has the same choices.

A [`Parley`][osrlib.crawl.commands.Parley] rolls the reaction with the speaker's CHA modifier, and the
stance moves one step toward the result. It never takes a stance below uncertain, so talk alone turns no
group hostile. An item used on the monsters outside a battle that damages or kills one, puts a condition on
one, or makes one roll a saving throw is an attack, and turns them hostile.

Only attacking and hostile monsters pursue a party that evades. The OSE SRD leaves pursuit to the
referee, so basing it on the reaction is an adaptation: a place where osrlib chooses one
interpretation of a rule the SRD leaves open. The
[adaptations register](https://mmacy.github.io/osrlib-python/adaptations/) lists each one.

In a dungeon, when `start_encounter` rolls the distance, it rolls 2d6 × 10 feet and caps the result at the
longest straight line of sight from the party's cell. In a room, that's the room's span. In a
corridor, it's the length of the corridor, whatever the light. The SRD calls for the roll only
"if there is uncertainty", and osrlib treats the walls around the party as settling that
uncertainty. A distance you pass in `distance_feet` is capped the same way, so it's the farthest
the group can be, and no group appears farther away than the space around the party allows.

The members of this module, in the order you're likely to need them:

- [`start_encounter`][osrlib.crawl.encounter.start_encounter] opens an encounter on a session.
- [`EncounterState`][osrlib.crawl.encounter.EncounterState] is the encounter's state in
  `session.encounter`, with an [`EncounterGroup`][osrlib.crawl.encounter.EncounterGroup] for each
  monster group, a [`PursuitState`][osrlib.crawl.encounter.PursuitState] during a dungeon chase and a
  [`FlightState`][osrlib.crawl.encounter.FlightState] for flight on a hex.
- [`end_encounter`][osrlib.crawl.encounter.end_encounter] closes the encounter.
- [`PURSUIT_ROUND_CAP`][osrlib.crawl.encounter.PURSUIT_ROUND_CAP] is the round at which a dungeon chase
  ends.

Typical usage:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EnterDungeon, Parley, SessionMode, SpawnMonsters
from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession

rules = Ruleset()
draw = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
hild = create_character(
    name="Hild",
    class_id="fighter",
    alignment=Alignment.LAWFUL,
    ruleset=rules,
    stream=draw,
).character
level = LevelSpec(
    number=1,
    width=2,
    height=1,
    entrance=(0, 0),
    edges={"1,0:west": Edge(kind=EdgeKind.OPEN)},
)
crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
town = TownSpec(name="Startingdale", travel_turns={"crypt": 1})
adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,))
session = GameSession.new(Party(members=[hild]), adventure, seed=7)
session.execute(EnterDungeon(dungeon_id="crypt"))

# Spawning a group opens the encounter, which rolls surprise and reaction here.
session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30))
assert session.mode is SessionMode.ENCOUNTER
assert session.encounter.stance == "indifferent"  # seed 7 rolls a reaction of 10 on 2d6
# The two-cell level gives a sight line of 10 feet, so the 30 feet asked for is capped at 10.
assert session.encounter.groups[0].distance_feet == 10

# Parley takes one encounter round and rolls the reaction again with Hild's CHA modifier.
result = session.execute(Parley(character_id=hild.id))
assert result.accepted
assert session.encounter.round == 1
```
"""

from operator import not_
from typing import Any, get_args

from pydantic import ConfigDict, Field, ValidationInfo, field_validator

from osrlib.core.combat import _scaled_feet, cannot_move, effective_hd, incapacitated, roll_reaction
from osrlib.core.effects import Condition, has_condition, regeneration_definition
from osrlib.core.events import Event, UndeadTurnedEvent, Visibility
from osrlib.core.frozen import _Model
from osrlib.core.items import Coins, _item_name_fields
from osrlib.core.monsters import MonsterInstance, MonsterTemplate, _regular_plural
from osrlib.core.spells import MAGIC_STREAM, _turns_undead, turn_undead, validate_turn_undead
from osrlib.core.tables import ReactionResult
from osrlib.core.validation import Rejection
from osrlib.core.wilderness import roll_encounter_distance
from osrlib.crawl import _party_location, _party_members
from osrlib.crawl._arrival import _CALM_STANCES, _walkers
from osrlib.crawl._group_fields import _group_fields
from osrlib.crawl._stated_hit_points import _referee_companion_ids
from osrlib.crawl.commands import (
    Approach,
    Command,
    CommandKind,
    DropItems,
    EngageBattle,
    Evade,
    Parley,
    PartWays,
    SessionMode,
    TurnUndead,
    Wait,
)
from osrlib.crawl.dungeon import Direction, Position, TreasureBundle
from osrlib.crawl.events import (
    BattleEndedEvent,
    EncounterEndedEvent,
    EncounterGroupJoinedEvent,
    EncounterRoundPassedEvent,
    EncounterStartedEvent,
    EvasionEvent,
    ExhaustionEvent,
    ItemsDroppedEvent,
    MonsterDefeatedEvent,
    ParleyAnsweredEvent,
    PursuitEvent,
    StanceChangedEvent,
    SurpriseRolledEvent,
)
from osrlib.crawl.party import _anyone_standing
from osrlib.crawl.states import DefeatedMonsterRecord
from osrlib.crawl.tactical import SuppliedField
from osrlib.data import load_monsters

__all__ = [
    "EncounterGroup",
    "EncounterState",
    "FlightState",
    "PURSUIT_ROUND_CAP",
    "PursuitState",
    "end_encounter",
    "start_encounter",
]

PURSUIT_ROUND_CAP = 30
"""The dungeon chase round at which the pursuers give up and the party gets away, exhausted.

A chase usually ends before this round. Either the gap closes to 5 feet and the pursuers catch
the party, which starts a battle, or treasure or food the party drops distracts them. When the
party runs exactly as fast as its pursuers, the gap stays the same unless the nearest pursuer drops out,
and this cap ends the chase.
At the cap, every living member who isn't already exhausted gets the exhausted condition (-2 to
attack and damage rolls, and attackers get +2 to hit them), with an
[`ExhaustionEvent`][osrlib.crawl.events.ExhaustionEvent]. The session then emits a
[`PursuitEvent`][osrlib.crawl.events.PursuitEvent] with the code `encounter.pursuit.escaped` and
closes the encounter with the outcome `"escaped"`.

The cap isn't a ruleset setting, so every dungeon chase uses the same cap. To end a chase sooner, send
[`EndEncounter`][osrlib.crawl.commands.EndEncounter] with the outcome `"departed"`.
"""


class EncounterGroup(_Model):
    """One monster group in an encounter: its members, its distance, and the treasure it carries.

    You get these from `session.encounter.groups`. The session creates them when an encounter
    opens, or when a [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] adds a group to it. It
    updates them during the battle, and loading a save restores them, so you don't construct one
    yourself. Much of a fight works by group instead of by monster. When a group fails its morale
    check, the whole group flees at once. A party member's attack names its target group in the
    `target_group_id` of a [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration].
    """

    model_config = ConfigDict(validate_assignment=True)

    id: str
    """The group's id, like `group-0001`. The session assigns it, and it's unique within the
    session. A battle declaration's `target_group_id` refers to this id."""
    label: str
    """What to call one member of the group in a sentence, like `"goblin"` or `"giant centipede"`.

    A group the session makes from monster templates gets their
    [`display_name`][osrlib.core.monsters.MonsterTemplate.display_name]: a keyed group, a group from
    [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters], and a wandering group. A wandering group
    whose members come from more than one family gets the encounter table row's name instead. A party of
    NPC adventurers is `"adventurer"`. A group you open with
    [`start_encounter`][osrlib.crawl.encounter.start_encounter] gets the label you pass.

    It's display text, so don't match on its words. To tell what kind of creature a group is, read
    [`EncounterGroupView.family_id`][osrlib.crawl.views.EncounterGroupView.family_id]."""
    label_plural: str = Field(default="", validate_default=True)
    """What to call two or more members of the group, like `"goblins"` or `"wolves"`.

    It comes from where `label` comes from: the templates'
    [`display_name_plural`][osrlib.core.monsters.MonsterTemplate.display_name_plural], or
    `"adventurers"`. A wandering group whose label is the encounter table row's name gets the row's name
    here too, because the author of a row with several kinds of creature writes its name for the whole
    band, like `"Tomb guardians"`. A label you pass to
    [`start_encounter`][osrlib.crawl.encounter.start_encounter] gets the templates' plural when it's
    their display name. Any other label you pass gets the regular English ending that
    `display_name_plural` describes, and so does a group loaded from a save that has no plural."""
    monster_ids: list[str] = Field(min_length=1)
    """The members' ids in the order they were spawned. Pass an id to
    [`GameSession.combatant`][osrlib.crawl.session.GameSession.combatant] to get the monster. Dead
    members stay in the list, so check each monster for the dead condition to find the living
    ones."""
    distance_feet: int = Field(ge=0)
    """The distance between the party line and this group, in feet. The party line is where the party
    stood when the encounter opened. In abstract combat, each member stands at their own advance from that
    line, in [`BattleState.advance_feet`][osrlib.crawl.battle.BattleState.advance_feet], and monsters
    close at their encounter movement rate until they're within
    [`MELEE_RANGE_FEET`][osrlib.crawl.battle.MELEE_RANGE_FEET] of the nearest member they can see, or
    within 120 feet before a battle on a hex moves to the grid. A
    routed group moves away. When every member the monsters can see has fallen back behind the line,
    the line moves back to the foremost of them, and every group's distance grows by the same amount,
    as `BattleState.advance_feet` describes.

    Once the grid opens, this value stays at the distance the group had then or when it joined the battle later.
    For current positions, read [`BattleState.grid`][osrlib.crawl.battle.BattleState.grid]. For a group still
    off the field on a hex, check [`TacticalBattle.approaching`][osrlib.crawl.tactical.TacticalBattle.approaching].
    The player view reports the current distance in
    [`EncounterGroupView.distance_feet`][osrlib.crawl.views.EncounterGroupView.distance_feet].

    In a dungeon pursuit, the party runs as one body, and this is the group's distance from the party. A
    pursuing group's distance changes each round as
    [`PursuitState.gap_feet`][osrlib.crawl.encounter.PursuitState.gap_feet] describes. A group that
    doesn't pursue stands where it is, so its distance grows by the party's running rate each round.
    A device used during the chase measures its reach from this distance. On a hex, if pursuit continues after
    a day of flight, the session rolls a new encounter distance for all pursuers. If they catch the party,
    the distance is 5 feet."""
    fleeing: bool = False
    """True once the group fails a morale check and turns to run.

    The party can still attack a fleeing group within reach until it gets away. On a grid, only monsters on
    the field can be targets. A group still approaching or waiting to enter is out of reach."""
    fled: bool = False
    """True once the group has escaped.

    In abstract combat, a running group escapes beyond [`FLEE_EXIT_FEET`][osrlib.crawl.battle.FLEE_EXIT_FEET]
    in a dungeon or three times that distance on a hex. A group whose living monsters are all turned or afraid
    also escapes if it's past that limit when the battle ends, even if it didn't move. Outside battle, such a
    group escapes at the end of the encounter round. A group that refuses to fight at morale 2 escapes at once.

    On the field, the group escapes when its last living monster crosses an exit. On a hex, the session also
    checks runners more than 120 feet from the nearest living member when the grid opens, then checks runners
    still approaching before they move. A runner escapes off the field only if its running rate is positive
    and at least one living monster can move. Immobile monsters stay behind in a separate group.

    The session refuses any battle declaration aimed at an escaped group, including a move to close, with
    `battle.declaration.unknown_group`.

    The session emits a [`MonsterEscapedEvent`][osrlib.crawl.events.MonsterEscapedEvent] for the
    group in the command result in which this becomes true, and in no other result. For a group
    that runs past the limit, the event comes right after the group's
    [`GroupMovedEvent`][osrlib.crawl.events.GroupMovedEvent]. For a group of morale 2, it comes
    right after the group's [`MonsterFledEvent`][osrlib.crawl.events.MonsterFledEvent]. For a group
    marked fled as the battle ends, it comes right before the
    [`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent]. For a group that gets away outside a
    battle, it comes at the close of the encounter round."""
    morale_ruling: int | None = Field(default=None, ge=2, le=12)
    """The morale score a referee's [`SetGroupMorale`][osrlib.crawl.commands.SetGroupMorale] set for the group, from
    2 to 12, or `None`, the default, when no ruling holds. While it's set, the group checks morale at this score
    instead of its template's, whatever the template's alternates say, and a ruling of 2 sends the group out of the
    battle as a group of morale 2 runs. A group that splits off this one in a battle keeps the ruling. The ruling
    lasts until the referee clears it or the encounter ends, because the next encounter makes new groups. The
    players never see it: they see the group stand or run."""
    morale_checks_held: int = Field(default=0, ge=0, le=2)
    """How many morale checks the group has held in this encounter, from 0, the default, to 2. The OSE SRD says "If a
    monster makes two successful morale checks in an encounter, it will fight until killed", so at 2 the group makes
    no further morale check, a morale score of 2 doesn't send it out of a battle, and it pursues a party that runs as
    it otherwise would. The count lasts for the whole encounter, through every battle the party fights with the group
    and every chase between them, and a group that splits off this one keeps its count. A save from 2.18.0 or before
    loads with the count its open battle recorded in
    [`BattleState.morale`][osrlib.crawl.battle.BattleState.morale]. The players never see it: they see the group
    stand or run."""
    member_treasure: dict[str, TreasureBundle] = {}
    """The treasure each member carries, keyed by monster id. The session rolls it when it spawns the
    monster, from the treasure types for individuals (P through T). When the encounter closes, a slain
    member's treasure drops on the party's cell or hex, and a routed member takes its treasure away."""
    group_treasure: TreasureBundle | None = None
    """The treasure the group shares, rolled at spawn from the treasure types for groups (U and V), or
    None when the group has none. It drops on the party's cell or hex only when every member is slain. If
    any member routed, the group's treasure goes with the runners. When a turning or a fear effect
    catches only some members of a group, the group's treasure stays with the members who fight on."""

    @field_validator("label_plural")
    @classmethod
    def _plural_defaults_to_regular_ending(cls, value: str, info: ValidationInfo) -> str:
        return value or _regular_plural(info.data.get("label", ""))


class PursuitState(_Model):
    """The gap between the party and its pursuers in a dungeon, updated each round.

    Read it from `session.encounter.pursuit`. It's None until a chase starts. A chase starts when the
    party evades with [`Evade`][osrlib.crawl.commands.Evade] and an attacking or hostile group runs
    at least as fast as the party. It also starts when the whole party retreats from a battle and a
    group that is still able and willing to follow runs at least as fast as the party. When the party
    runs faster than every such group, the party gets away at once and no chase starts. A group whose
    running rate is 0 never pursues. During a chase, the session
    rejects [`Parley`][osrlib.crawl.commands.Parley] and
    [`TurnUndead`][osrlib.crawl.commands.TurnUndead], and [`Wait`][osrlib.crawl.commands.Wait] runs
    one round of the chase. [`EngageBattle`][osrlib.crawl.commands.EngageBattle] turns the party to
    fight, and each group stands where the chase has left it.
    """

    model_config = ConfigDict(validate_assignment=True)

    round: int = 0
    """The number of chase rounds run so far. The first round sets it to 1. The party escapes when it
    reaches [`PURSUIT_ROUND_CAP`][osrlib.crawl.encounter.PURSUIT_ROUND_CAP]."""
    gap_feet: int = Field(ge=0)
    """The distance between the party and its nearest pursuer, in feet. It starts at the distance of the
    nearest pursuing group. When the pursuit follows a retreat from a battle, it starts at the smallest
    distance from any living member to any group that can follow, after the retreat's move, because
    members can stand at different distances from the monsters. That retreat also sets each
    group's [`distance_feet`][osrlib.crawl.encounter.EncounterGroup.distance_feet] to its distance from
    the nearest standing member, because the party runs as one body from then on.

    Each round, every pursuing group's `distance_feet` grows by the party's running rate and shrinks by
    the group's own running rate, and this field becomes the smallest of them. Every pursuer runs at
    least as fast as the party, so no pursuer's distance grows. A group that stops pursuing, or that the
    party now outruns, stays where it is, and the gap is measured to the pursuers that remain. When the
    party runs faster than every group left in the chase, it gets away at the start of that round with
    `encounter.pursuit.escaped`. At 5 feet
    or less, the pursuers catch the party, and a battle starts. The groups that reached the party stand
    at 5 feet, and every other group stays as far behind as the chase left it. When the nearest pursuer
    stops pursuing and the next one is farther back, the gap grows to that group's distance."""
    pursuer_ids: list[str] | None = None
    """The ids of the groups that pursued the party in the last round, or at the start of the chase
    before its first round. A group that has stopped pursuing joins the chase again only while it
    stands within the escape limit of 120 feet, so the session
    reads this to tell a pursuer from a group that has dropped out.

    It's None in a chase saved by an engine that didn't record it. That engine kept the gap here and
    left each group at the encounter's starting distance, so
    [`load_game`][osrlib.persistence.load_game] moves every group that hasn't fled to `gap_feet`, and
    the next round counts every group able and willing to pursue as a pursuer.

    This field records the latest round. The player view's
    [`EncounterGroupView.pursuing`][osrlib.crawl.views.EncounterGroupView.pursuing] gives the answer
    for the next round, from the check that round runs. The two can differ: after a referee's
    [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime] ends the condition that stopped a group
    pursuing, this list leaves the group out while its flag is true, and in a restored chase this
    field is None while the flags are set."""


class FlightState(_Model):
    """Progress of a wilderness chase, in days.

    Read [`EncounterState.flight`][osrlib.crawl.encounter.EncounterState.flight] after a failed
    [`Evade`][osrlib.crawl.commands.Evade] or a retreat from battle on a hex. Each failed attempt costs
    another day. For the players' next choices, check
    [`EncounterView.evade_rejections`][osrlib.crawl.views.EncounterView.evade_rejections].
    Dungeon chases use [`PursuitState`][osrlib.crawl.encounter.PursuitState].
    """

    model_config = ConfigDict(validate_assignment=True)

    days: int = Field(ge=1)
    """How many days the party has run from this encounter's monsters."""
    caught: bool = False
    """Whether the pursuers caught up or the party stopped to face them. The party can still talk or fight,
    but can't evade again while the threat remains."""


class EncounterState(_Model):
    """An open encounter: the monster groups, the stance, the surprise result, and any chase.

    You get this from `session.encounter`, which is None whenever no encounter is open. A save
    contains it with the session, so a saved game restores in the middle of an encounter. Read it to show the
    encounter, and change it only through commands: the session's encounter and battle commands
    update its fields.
    """

    model_config = ConfigDict(validate_assignment=True)

    kind: str
    """How the encounter started: `"wandering"` from a wandering-monster check in a dungeon or on the road, `"keyed"`
    from an area the adventure placed monsters in, or `"spawned"` from a referee command."""
    campfire: bool = Field(default=False, exclude_if=not_)
    """Whether a fire lights this wilderness encounter. A night or day in camp has a fire. A one-turn rest has none.

    When true, the fire lights the party and groups within 30 feet of the party line, or of the party's anchor on
    a grid, unless darkness suppresses it. The fire goes out when the encounter ends or the party flees."""
    area_ref: str | None = None
    """The keyed area's reference, when `kind` is `"keyed"`. When every one of the area's monsters is
    slain or routed, [`end_encounter`][osrlib.crawl.encounter.end_encounter] marks the area's
    encounter resolved, so entering the area again doesn't start another fight. Otherwise it keeps
    the survivors in [`DungeonState.keyed_groups`][osrlib.crawl.dungeon.DungeonState.keyed_groups],
    and they're there the next time the party walks in. A group that a
    [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] added isn't the area's. When the party gets
    past the monsters some other way, [`EndEncounter`][osrlib.crawl.commands.EndEncounter] with
    `resolve_area=True` marks it resolved too."""
    groups: list[EncounterGroup] = Field(min_length=1)
    """The monster groups, each an [`EncounterGroup`][osrlib.crawl.encounter.EncounterGroup], in the
    order they were spawned. There's always at least one."""
    stance: str | None = None
    """The monsters' current attitude toward the party, as a
    [`ReactionResult`][osrlib.core.tables.ReactionResult] value: `"attacks"`, `"hostile"`,
    `"uncertain"`, `"indifferent"`, or `"friendly"`. It's None only while the encounter opens,
    before the reaction is rolled."""
    round: int = 0
    """The number of encounter rounds run so far. [`Wait`][osrlib.crawl.commands.Wait],
    [`Parley`][osrlib.crawl.commands.Parley], and the other commands that take a round each add one. A chase counts
    its rounds in `pursuit` instead."""
    started_round: int
    """The session clock's round count when the encounter opened.
    [`end_encounter`][osrlib.crawl.encounter.end_encounter] uses it to make the encounter cost at
    least one turn."""
    party_surprised: bool = False
    """True when the party was surprised. It loses a round only if the monsters were ready."""
    monsters_surprised: bool = False
    """True when the monsters lost the surprise roll. When both sides are surprised, neither side gains
    anything."""
    monsters_skip_rounds: int = 0
    """The rounds the monsters still have to sit out because they were surprised. Each round they sit
    out reduces it by one. A battle that starts while any remain gives the party a free round. On a hex, monsters
    that attack start the battle once the round has passed."""
    party_skip_rounds: int = Field(default=0, ge=0, exclude_if=not_)
    """The rounds that a party surprised in a forest or jungle still has to lose. While it's 1, the party can give
    one order: [`Evade`][osrlib.crawl.commands.Evade] has its chance. Any other order that takes a round comes too
    late, so the monsters take their free round and nothing else comes of it. Elsewhere, the monsters take that round
    before the party's first order. Saves omit this field when it's 0."""
    hostile_deadline: int | None = None
    """The encounter round at which hostile monsters attack. The session sets it each time the stance
    becomes hostile, and it's None until then. It applies only while the stance is hostile, so once a
    parley improves the stance, the deadline no longer applies. A parley that leaves the monsters hostile
    doesn't move it."""
    evading: bool = False
    """True during a dungeon evasion. While it's True, hostile monsters don't attack at
    `hostile_deadline`."""
    pursuit: PursuitState | None = None
    """The [`PursuitState`][osrlib.crawl.encounter.PursuitState] while a chase is on, or None. A chase on a hex is in
    `flight` instead."""
    flight: FlightState | None = Field(default=None, exclude_if=not_)
    """The [`FlightState`][osrlib.crawl.encounter.FlightState] once the party has run from these monsters for a day in
    the open, or None. Saves omit this field when it's None."""
    stance_fixed: bool = False
    """True when the stance holds for the whole encounter, so a [`Parley`][osrlib.crawl.commands.Parley]
    rolls no reaction and the monsters answer with the stance they keep. The session sets it from
    [`KeyedEncounter.stance_fixed`][osrlib.crawl.dungeon.KeyedEncounter.stance_fixed] or
    [`SpawnMonsters.stance_fixed`][osrlib.crawl.commands.SpawnMonsters.stance_fixed]. The player view
    doesn't show it. An encounter saved by osrlib 2.17.0 or earlier has it False."""
    description: str = ""
    """What the players read about what the creatures are doing as the party meets them, or the empty string.

    It's the text that [`KeyedEncounter.description`][osrlib.crawl.dungeon.KeyedEncounter.description] and its variants
    gave as the encounter opened, and it stays the same until the encounter ends. It's empty for a wandering or
    spawned encounter, and in an encounter saved before the field existed."""
    fought: bool = False
    """True once blows have been struck in this encounter: a battle has opened, whichever side started it.

    An attack outside a battle, as with a wand, sets it too. When a parley or a new reaction roll then brings the group
    to `"indifferent"` or `"friendly"` outside a battle, the group forgives the attack, and the field is False again.
    `stance` can stay what it was when the party starts a battle, so this field is what tells a group that is still
    calm from one that the party has fought.

    When a keyed encounter ends after a fight, the area remembers its survivors as hostile in
    [`KeyedGroupState.stance`][osrlib.crawl.dungeon.KeyedGroupState.stance], whatever `stance` says, unless the
    outcome is `"parley"`. For an encounter saved before the field existed, [`load_game`][osrlib.persistence.load_game]
    sets it when the save has an open battle. A chase in such a save that followed a battle looks the same as one that
    didn't, so there it's False."""
    joined: bool = False
    """True once a [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] has added a group to this encounter.

    Calm monsters from a wandering check go their way when the party waits. A group that the referee added is there for
    the referee's reason, so with one in the encounter, a [`Wait`][osrlib.crawl.commands.Wait] sends nobody away. It's
    False in an encounter saved before the field existed."""
    entered_from: Position | None = None
    """The cell the party stepped in from when a keyed encounter opened, or None.

    It's set only when a [`MoveParty`][osrlib.crawl.commands.MoveParty] step from a cell outside the
    keyed area opened the encounter, so it always names a cell outside the area. When the encounter ends
    because the party evaded or escaped a chase, [`end_encounter`][osrlib.crawl.encounter.end_encounter]
    moves the party back to this cell. It's None for a wandering or spawned encounter, for a party that
    arrived in the area by a stair, a passage, a slide, or the way in from town, for an encounter that
    a step between two cells of the area opened (after a [`PlaceParty`][osrlib.crawl.commands.PlaceParty]
    into the area, or on a save from osrlib 2.16.0 or earlier), and in an encounter saved by osrlib 2.16.0
    or earlier. Then a party that gets away stays where it is."""
    fled_through: Direction | None = None
    """The side of the party's cell with the door the party fled through, from
    [`Evade.through`][osrlib.crawl.commands.Evade.through], or None.

    While it's set, each round of the chase reads that door, and when the encounter ends because the party
    evaded or escaped, [`end_encounter`][osrlib.crawl.encounter.end_encounter] moves the party to the cell
    beyond the door instead of back to `entered_from`. It goes back to None when the pursuers catch the party
    or the party turns to fight with [`EngageBattle`][osrlib.crawl.commands.EngageBattle], because the party
    then stands where the flight began. An encounter saved before the field existed loads with it None."""
    supplied_field: SuppliedField | None = None
    """The battlefield a referee supplied for the encounter's tactical battles with
    [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield], or None.

    While it's set, a tactical battle the encounter opens is fought on it instead of on a battlefield built from the
    dungeon map, and a battle that opens again after a pursuit catches the party is fought on it too. On a hex, the
    battle is fought on it once it moves to the grid, and a day of flight clears it, because the party ends the day
    somewhere else. It ends with the encounter. An encounter saved before tactical battles existed loads with it
    None."""


def _monsters_still_surprised(state: EncounterState) -> bool:
    """Return whether surprise still counts for the monsters when the party decides whether to evade.

    When both sides were surprised, neither gains an advantage. Otherwise the monsters recover after
    the round they miss.
    """
    return state.monsters_surprised if state.party_surprised else state.monsters_skip_rounds > 0


def _forgive_if_calm(state: EncounterState) -> None:
    """Clear `fought` when talk or a reaction roll outside a battle has brought an attacked group to a calm stance.

    The monsters show the players a calm stance, so the party can part from them and act in front of them, and the area
    remembers them as calm (see the adaptations register).
    """
    if state.stance in _CALM_STANCES:
        state.fought = False


def _calm(state: EncounterState) -> bool:
    """Whether the open encounter's monsters are calm: indifferent or friendly, not fought, and not in pursuit.

    `PartWays`, `Wait`, `UseFeature`, and the `keyed_group` condition all ask this, so they can't disagree. The call
    reads state and takes no draw.
    """
    return state.pursuit is None and not state.fought and state.stance in _CALM_STANCES


def _monsters(session, state: EncounterState | None = None) -> list:
    state = state or session.encounter
    return [session.combatant(monster_id) for group in state.groups for monster_id in group.monster_ids]


_ADVENTURER_LABELS = ("adventurer", "adventurers")
"""The label and plural of a party of NPC adventurers."""


def _shown_template(session, combatant) -> MonsterTemplate | None:
    """Return the template whose names, family, and categories the players are shown for a creature.

    It's `None` for an NPC adventurer. A monster whose template sets
    [`appears_as`][osrlib.core.monsters.MonsterTemplate.appears_as] is shown as the template that names, from the
    session's catalog, while its disguise holds: until it dies, and never again once its `disguise_ended` is set.
    Every other monster is shown as its own template, and so is a disguised one whose `appears_as` names no template
    of the catalog, which only a creature your code spawned outside the catalog can have, because a session refuses
    an adventure whose template names one. The player view, the labels of the groups the session makes, and the
    events that report a group's family all read this function, so they can't show the same creature differently.
    The rules read the creature's own template. The call reads state and takes no draw.
    """
    if not isinstance(combatant, MonsterInstance):
        return None
    template = combatant.template
    if template.appears_as is None or combatant.disguise_ended or has_condition(combatant, Condition.DEAD):
        return template
    return _apparent_template(session, template)


def _apparent_template(session, template: MonsterTemplate) -> MonsterTemplate:
    """Return the template a disguised one appears as, or `template` itself when the catalog has no such template."""
    try:
        return session.effective_monsters.get(template.appears_as or "")
    except ValueError:
        return template


def _group_labels(session, instances: list, row_name: str = "") -> tuple[str, str]:
    """Return the label and plural the session gives a group it makes, as `EncounterGroup.label` describes.

    A party of NPC adventurers gets `_ADVENTURER_LABELS`. A group of monsters from one family gets the
    first member's display names, which every form of a family shares. A group from more than one
    family gets `row_name` for both, because only a wandering monster row makes one. Each monster counts as the
    template the players are shown (see `_shown_template`), so a disguised group is labelled as what it appears to be.
    """
    templates = [_shown_template(session, instance) for instance in instances if isinstance(instance, MonsterInstance)]
    shown = [template for template in templates if template is not None]
    if not shown:
        return _ADVENTURER_LABELS
    first = shown[0]
    if all(template.family_id == first.family_id for template in shown):
        return first.display_name, first.display_name_plural
    return row_name, row_name


def _member_kind(combatant) -> tuple[str | None, tuple[str, ...]]:
    """Return a group member's own family id and categories, which the rules read. An NPC adventurer is a person.

    A disguised monster's own kind is its template's, not what the players see (see `_shown_kind`).
    """
    if isinstance(combatant, MonsterInstance):
        return combatant.template.family_id, combatant.template.categories
    return None, ("person",)


def _shown_kind(session, combatant) -> tuple[str | None, tuple[str, ...]]:
    """Return the family id and categories the players are shown for a group member (see `_shown_template`)."""
    template = _shown_template(session, combatant)
    if template is None:
        return None, ("person",)
    return template.family_id, template.categories


def _group_kind(session, group) -> tuple[str | None, tuple[str, ...]]:
    """Return the family id and the categories that the player view shows for a group.

    The family is the one every member shows, or `None` when the members show more than one family or include an NPC
    adventurer. The categories are those every member shows. Both describe every member the players saw, so the dead
    count too, as what they are once their disguise has ended (see `_shown_kind`).
    [`EncounterGroupView`][osrlib.crawl.views.EncounterGroupView] reads its `family_id` and `categories` from here,
    and the events that report a group's creatures to the players read the same family.
    """
    kinds = [_shown_kind(session, session.combatant(monster_id)) for monster_id in group.monster_ids]
    first_family, first_categories = kinds[0]
    family_id = first_family if all(family == first_family for family, _ in kinds) else None
    categories = tuple(category for category in first_categories if all(category in other for _, other in kinds))
    return family_id, categories


def _group_intro(session, group) -> str:
    """Return the description the players are shown for a group: what its first creature's shown template gives them.

    It's the empty string for a party of NPC adventurers, for a template with no text for the players (see
    `_player_text`), and for a group whose label isn't one of the names of the creature the text describes, because
    the text would then undo the label. So a group of bandits labelled "pilgrim" has none. Neither does a group of
    several families, whatever its label and its creatures' order, because the text would describe only some of them.
    Each creature counts there as the family it was labelled by, so a disguised one that dies doesn't take the text
    from the others. A disguised creature gives the text of the template it appears as (see `_shown_template`). Once it
    has died, it gives its own, under the label that the group got from the disguise.
    [`EncounterGroupView.intro`][osrlib.crawl.views.EncounterGroupView.intro] and
    [`EncounterStartedEvent.group_intros`][osrlib.crawl.events.EncounterStartedEvent.group_intros], and
    [`EncounterGroupJoinedEvent.intro`][osrlib.crawl.events.EncounterGroupJoinedEvent.intro] read this function, so
    they never differ. The call reads state and takes no draw.
    """
    creatures = [session.combatant(monster_id) for monster_id in group.monster_ids]
    creature = creatures[0]
    template = _shown_template(session, creature)
    if template is None or len({_labelled_family(session, member) for member in creatures}) > 1:
        return ""
    text, described = _player_text(template)
    if template is creature.template and template.appears_as is not None:
        described = (*described, _apparent_template(session, template))
    return text if any(group.label.casefold() in _names(candidate) for candidate in described) else ""


def _labelled_family(session, combatant) -> str | None:
    """Return the family a creature shows while any disguise holds, dead or alive. An NPC adventurer has none."""
    if not isinstance(combatant, MonsterInstance):
        return None
    template = combatant.template
    return (template if template.appears_as is None else _apparent_template(session, template)).family_id


def _player_text(template: MonsterTemplate) -> tuple[str, tuple[MonsterTemplate, ...]]:
    """Return the text a template gives the players, and the templates of the creatures that the text describes.

    The text is the template's `player_intro`, or, for a built-in template without one, its `intro`. The `intro` of any
    other template is written for the referee, so it's never returned: a template is built in when its id is, and the
    `intro` comes from the built-in catalog and not from `template`, which your code can have changed. A session
    refuses an adventure that bundles a built-in id. Reading the catalog also gives a creature in an older save, whose
    copy of its template has no `player_intro`, the text the catalog has now.

    A `player_intro` that is word for word a built-in template's was copied with the rest of that template, so it
    describes the built-in creature, whatever the copy is called. The forms of a creature share their text, so it can
    describe several templates.
    """
    built_in = load_monsters().monsters
    if template.player_intro:
        copied_from = tuple(candidate for candidate in built_in if candidate.player_intro == template.player_intro)
        return template.player_intro, copied_from or (template,)
    for candidate in built_in:
        if candidate.id == template.id:
            return candidate.player_intro or candidate.intro, (candidate,)
    return "", ()


def _names(template: MonsterTemplate) -> frozenset[str]:
    """Return every name of a template's creature that can label a group of them, casefolded.

    A label that your code passes to [`start_encounter`][osrlib.crawl.encounter.start_encounter] can be the template's
    id or its printed name, and a save from before templates had display names has the printed name as the label.
    """
    names = (template.id, template.name, template.display_name, template.display_name_plural)
    return frozenset(name.casefold() for name in names)


def _creature_template_id(combatant) -> str:
    """Return the id that records what a creature is: its own template's id, or `npc:<class_id>` for an NPC adventurer.

    It's the real template, never the one a disguised creature appears as, because it's for the referee's records and
    the adventure's patterns, never for the players. `MonsterDefeatedEvent.template_id` and the encounter patterns'
    `template_id` read it.
    """
    if getattr(combatant, "definition", None) is not None:
        return f"npc:{combatant.class_id}"
    return combatant.template.id


def _encounter_facts(state: EncounterState) -> dict[str, Any]:
    """The encounter's creatures and keyed area, as the encounter events state them for the patterns to read.

    `monster_ids` lists every creature in the encounter's groups, group by group, the dead and the fled included. The
    events carry these facts because the interpreter reads a command's events after the command is done, when the
    encounter can have closed or another can have opened. The call takes no draw.
    """
    return {
        "monster_ids": tuple(monster_id for group in state.groups for monster_id in group.monster_ids),
        "area_ref": state.area_ref,
    }


def _shown_families(session) -> dict[str, str | None]:
    """Return the family the player view shows for each group of the open encounter, keyed by group id.

    A command that can kill creatures takes this before it resolves, so the events it emits before a
    [`MonsterRevealedEvent`][osrlib.crawl.events.MonsterRevealedEvent] name each group as it appeared (see
    `_group_kind`). The call reads state and takes no draw.
    """
    state = session.encounter
    if state is None:
        return {}
    return {group.id: _group_kind(session, group)[0] for group in state.groups}


def _with_turning_groups(
    session, events: list[Event], candidates: list, families: dict[str, str | None]
) -> list[Event]:
    """Fill each turning outcome's `group_ids`, and set its `family_id` to what the player view showed for them.

    The kernel's `turn_undead` knows each kind's template and not the groups, so the session adds them where it
    emits the event. An outcome's groups are the encounter's groups, in order, that had a creature of that kind among
    the `candidates` the turning reached. Its family is the family every one of those groups showed before the
    turning, from `families` (see `_shown_families`), or `None` when they showed different families. A turning that
    destroys disguised undead ends their disguise, and the `MonsterRevealedEvent` comes after this event, so the
    outcome names the family the players saw until then.
    """
    state = session.encounter
    if state is None:
        return events
    reached = {candidate.id for candidate in candidates}
    filled: list[Event] = []
    for event in events:
        if not isinstance(event, UndeadTurnedEvent):
            filled.append(event)
            continue
        outcomes = []
        for outcome in event.types:
            groups = [
                group
                for group in state.groups
                if any(
                    monster_id in reached
                    and getattr(getattr(session.combatant(monster_id), "template", None), "id", None)
                    == outcome.template_id
                    for monster_id in group.monster_ids
                )
            ]
            shown = {families.get(group.id) for group in groups}
            family_id = shown.pop() if len(shown) == 1 else None
            outcomes.append(
                outcome.model_copy(update={"group_ids": tuple(group.id for group in groups), "family_id": family_id})
            )
        filled.append(event.model_copy(update={"types": tuple(outcomes)}))
    return filled


def _plural_of(session, label: str, instances: list) -> str:
    """Return the plural for a label passed to `start_encounter`, as `EncounterGroup.label_plural` describes.

    A monster counts as the template the players are shown (see `_shown_template`).
    """
    for instance in instances:
        template = _shown_template(session, instance)
        if template is not None and template.display_name == label:
            return template.display_name_plural
    return _regular_plural(label)


def start_encounter(
    session,
    *,
    groups: list[tuple[str, list]],
    kind: str,
    area_ref: str | None = None,
    distance_feet: int | None = None,
    monsters_roll_surprise: bool = True,
    monsters_aware: bool = False,
    party_aware: bool = False,
    pinned_stance: ReactionResult | None = None,
    campfire: bool = False,
) -> list[Event]:
    """Open an encounter on a session: roll surprise, distance, and reaction, and act on the result.

    Call this when your own code decides a monster group has come into view. First spawn the
    monsters with [`GameSession.spawn`][osrlib.crawl.session.GameSession.spawn], which adds them to
    the session, then pass them here as `(label, instances)` pairs. Read `session.encounter`, an
    [`EncounterState`][osrlib.crawl.encounter.EncounterState], to show the encounter. An
    attacking stance usually starts a battle immediately. On a hex, the party gives an order first unless only the
    party is surprised outside forest or jungle, or you set `pinned_stance` to `ReactionResult.ATTACKS`.
    Check `session.battle` and `session.mode`. From there, drive the encounter with the encounter commands, like
    [`Parley`][osrlib.crawl.commands.Parley] and [`Wait`][osrlib.crawl.commands.Wait].
    [`end_encounter`][osrlib.crawl.encounter.end_encounter] closes it.

    For a referee encounter on the party's cell or hex, execute
    [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] instead. That command rolls the number of
    monsters, spawns them, and opens the encounter for you, and the session records it in the
    command log. Call this function when you need an argument the command doesn't have, such as
    `campfire=True` for a fire that lights the party during a wilderness encounter. Neither this function nor
    `GameSession.spawn` is a command, so the session doesn't record them in the command log. If you
    call them during play, the game still saves and loads, but
    [`replay_game`][osrlib.persistence.replay_game] won't reproduce the encounter.

    Each side rolls a d6 for surprise, unless something rules the roll out.

    The monsters are surprised on a 1 or 2. They don't roll in these cases:

    - `monsters_roll_surprise` is False. The session passes this for wandering monsters other
      than an NPC party in a dungeon, because the SRD has them arrive "moving in the direction of the
      party". On the road they roll.
    - `monsters_aware` is True. The session passes this for a keyed area marked aware, and for an
      area the party alerted by failing to force a door.
    - The party carries a light or has a visible campfire in the dark. On a level lit by daylight
      ([`LevelSpec.light`][osrlib.crawl.dungeon.LevelSpec.light]), the party's light gives nothing
      away, so the monsters roll.

    The party is surprised on a 1 or 2. When the party is unlit and some living member
    lacks infravision, it's surprised on 1 to 3. That's an adaptation, a place where osrlib
    chooses one interpretation of a rule the SRD leaves open. The
    [adaptations register](https://mmacy.github.io/osrlib-python/adaptations/) lists it as the
    blind-party adaptation. A party on a level lit by daylight is lit. The party doesn't roll when
    `party_aware` is True, which the session
    passes after a successful listen.

    A surprised party faces a basilisk's petrifying gaze as the encounter opens:

    - It applies to a monster whose `surprise` ability has `meets_gaze`, as the basilisk's does.
    - Every living party member is affected once. Each saves versus paralysis or turns to stone.
    - It happens at any distance and whatever the stance, even when the monsters are surprised
      too.
    - A battle that opens from this encounter doesn't repeat it.

    The gaze can leave no member standing, so that every member is dead or petrified. Then no
    round runs. With an attacking stance, the battle that opens ends in defeat at once, before the
    monsters' free round. With any other stance, the encounter stops at the stance. A command that
    opens the encounter, like [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters], then ends the
    session in `game_over`.

    A monster whose template has the `regeneration` ability, like a troll or a thoul, starts to
    regenerate when this function opens its encounter, and heals in each round that passes.
    [`end_encounter`][osrlib.crawl.encounter.end_encounter] stops the regeneration, so a troll
    that's still dead when the encounter closes stays dead.

    Args:
        session (osrlib.crawl.session.GameSession): The running session, in a dungeon or on the road
            with no open encounter.
        groups: One `(label, instances)` pair per monster group. `label` is the group's
            [`label`][osrlib.crawl.encounter.EncounterGroup.label], what to call one member in a
            sentence, like `"goblin"`. Pass the template's
            [`display_name`][osrlib.core.monsters.MonsterTemplate.display_name] to name the monsters as
            the session would, and the group gets the template's plural too. Any other label gets the
            regular English plural ending, and a label that isn't one of the monsters' names leaves the
            group with no description in
            [`EncounterGroupView.intro`][osrlib.crawl.views.EncounterGroupView.intro].
            `instances` are monster or NPC instances the session has already spawned, as
            [`GameSession.spawn`][osrlib.crawl.session.GameSession.spawn] returns them.
        kind: How the encounter started: `"wandering"`, `"keyed"`, or `"spawned"`. The function stores
            it in [`EncounterState.kind`][osrlib.crawl.encounter.EncounterState.kind].
        area_ref: The keyed area's reference, when `kind` is `"keyed"`. When the party slays or
            routs every monster, the session marks that area's encounter resolved.
        distance_feet: Starting distance for every group in feet. With `None` on a hex, the function rolls
            [`roll_encounter_distance`][osrlib.core.wilderness.roll_encounter_distance], and a hex has no space cap.
            With `None` in a dungeon, it rolls 2d6 × 10 on the encounter stream. In a dungeon, given or
            rolled, the distance is capped at the space around the party: a keyed area's extent from the
            party's cell for a `"keyed"` encounter, and otherwise the longest line of sight from the
            party's cell. The cap draws nothing.
        monsters_roll_surprise: False for wandering monsters in a dungeon. Leave it true for NPC parties
            and wandering monsters outdoors.
        monsters_aware: True when the monsters already expect intruders. They then don't roll for
            surprise.
        party_aware: True when the party has heard the monsters, for example by listening at a door.
            The party then doesn't roll for surprise.
        pinned_stance: A stance to use instead of rolling the reaction, as a
            [`ReactionResult`][osrlib.core.tables.ReactionResult]. The function doesn't roll a
            reaction or spend a random draw on one. Pass `ReactionResult.ATTACKS` to start a battle at once.
        campfire: Set to `True` on a wilderness hex to light the party and groups within 30 feet
            of the party line, or of the party's anchor on a grid. Defaults to `False`. Darkness can
            suppress the firelight.

    Returns:
        The opening events, in the order they happened:

        - An [`EffectAttachedEvent`][osrlib.core.events.EffectAttachedEvent] for each monster that
          regenerates.
        - A [`SurpriseRolledEvent`][osrlib.crawl.events.SurpriseRolledEvent] for the monsters, and
          one for the party.
        - The [`EncounterStartedEvent`][osrlib.crawl.events.EncounterStartedEvent].
        - When a surprised party faces a gaze, like a basilisk's, each member's saving throw, and
          the petrification of each member who fails it.
        - The [`ReactionRolledEvent`][osrlib.core.events.ReactionRolledEvent], unless you passed
          `pinned_stance` or all the monsters always attack on sight.
        - The [`StanceChangedEvent`][osrlib.crawl.events.StanceChangedEvent], with `cause="opened"`.
        - The events of anything the stance or surprise starts, which can include a battle and its
          first round. When the gaze left nobody standing, a battle ends as it opens, and no round
          runs.

    Raises:
        ValueError: If an encounter is already open, the party is in town, a dungeon encounter
            specifies a campfire, `campfire` isn't a boolean, a wilderness encounter has an
            `area_ref` or starts outside `traveling`, or the
            game has ended in `game_over`, `victory`, or `left`. The session is left as it was, with no
            draws taken and no time passed. To add monsters to the open encounter, execute
            [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters].

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.tables import ReactionResult
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import EnterDungeon, SessionMode
        from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec
        from osrlib.crawl.encounter import start_encounter
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        rules = Ruleset()
        draw = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hild = create_character(
            name="Hild",
            class_id="fighter",
            alignment=Alignment.LAWFUL,
            ruleset=rules,
            stream=draw,
        ).character
        level = LevelSpec(
            number=1,
            width=2,
            height=1,
            entrance=(0, 0),
            edges={"1,0:west": Edge(kind=EdgeKind.OPEN)},
        )
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        town = TownSpec(name="Startingdale", travel_turns={"crypt": 1})
        adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,))
        session = GameSession.new(Party(members=[hild]), adventure, seed=7)
        session.execute(EnterDungeon(dungeon_id="crypt"))

        # Spawn the instances, then run the encounter procedure over them with a stance fixed in advance.
        goblins = session.spawn("goblin", 2)
        events = start_encounter(
            session,
            groups=[("goblin", goblins)],
            kind="spawned",
            distance_feet=30,
            pinned_stance=ReactionResult.INDIFFERENT,
        )
        assert [type(event).__name__ for event in events] == [
            "SurpriseRolledEvent",
            "SurpriseRolledEvent",
            "EncounterStartedEvent",
            "StanceChangedEvent",
        ]
        assert session.mode is SessionMode.ENCOUNTER
        assert session.encounter.stance == "indifferent"
        assert session.encounter.groups[0].monster_ids == ["monster-0001", "monster-0002"]
        assert session.encounter.groups[0].label_plural == "goblins"
        ```
    """
    return _open_encounter(
        session,
        groups=[(label, _plural_of(session, label, instances), instances) for label, instances in groups],
        kind=kind,
        area_ref=area_ref,
        distance_feet=distance_feet,
        monsters_roll_surprise=monsters_roll_surprise,
        monsters_aware=monsters_aware,
        party_aware=party_aware,
        pinned_stance=pinned_stance,
        campfire=campfire,
    )


def _open_encounter(
    session,
    *,
    groups: list[tuple[str, str, list]],
    kind: str,
    area_ref: str | None = None,
    distance_feet: int | None = None,
    monsters_roll_surprise: bool = True,
    monsters_aware: bool = False,
    party_aware: bool = False,
    pinned_stance: ReactionResult | None = None,
    stance_fixed: bool = False,
    description: str = "",
    campfire: bool = False,
) -> list[Event]:
    """Open an encounter as `start_encounter` describes, with each group given as `(label, plural, instances)`.

    The session opens every encounter it starts through this function, with the labels that
    `_group_labels` gives the groups it makes. The distance, rolled or supplied, is capped by
    `_space_capped_feet`.
    """
    from osrlib.crawl import _flight
    from osrlib.crawl import battle as battle_module
    from osrlib.crawl.session import ENCOUNTER_STREAM

    if session.encounter is not None:
        raise ValueError("an encounter is already open on the session")
    if session.mode.terminal:
        raise ValueError(f"the session has ended in {session.mode.value}")
    outdoors = session.dungeon_state.location.kind == "wilderness"
    if not outdoors and session.dungeon_state.location.kind != "dungeon":
        raise ValueError("the party is not in a dungeon")
    if outdoors and (session.mode is not SessionMode.TRAVELING or area_ref is not None):
        raise ValueError("a wilderness encounter needs a traveling party and no dungeon area")
    if not isinstance(campfire, bool):
        raise ValueError("campfire must be a boolean")
    if campfire and not outdoors:
        raise ValueError("a campfire requires a wilderness encounter")
    stream = session.streams.get(ENCOUNTER_STREAM)
    opened = [instance for _, _, instances in groups for instance in instances]
    # Whoever pins a stance decides when the fight starts. Otherwise a party outdoors has time to run.
    decides_first = outdoors and pinned_stance is None
    if pinned_stance is None and opened and all(_always_attacks(instance) for instance in opened):
        # Monsters that always attack skip the reaction roll. The party can still evade on a hex.
        pinned_stance, stance_fixed = ReactionResult.ATTACKS, True
    events: list[Event] = _attach_regeneration(session, opened)
    lit, _ = session.party_light()
    if campfire and not session._darkness_on_party():
        lit = True
    # "Characters or monsters that carry a light in a dark environment are usually unable to surprise opponents".
    # Daylight isn't a dark environment, so on a daylit level the party's light gives nothing away.
    light_gives_party_away = lit and not _party_location._daylight(session)

    monsters_surprised = False
    if not monsters_roll_surprise or monsters_aware or light_gives_party_away:
        events.append(SurpriseRolledEvent(side="monsters", threshold=2, roll=None, surprised=False))
    else:
        monster_roll = stream.randbelow(6) + 1
        monsters_surprised = monster_roll <= 2
        events.append(
            SurpriseRolledEvent(side="monsters", threshold=2, roll=monster_roll, surprised=monsters_surprised)
        )

    party_surprised = False
    party_threshold = 2
    if not lit and not all(session.member_has_infravision(member) for member in session.party.living_members()):
        party_threshold = 3
    if party_aware:
        events.append(SurpriseRolledEvent(side="party", threshold=party_threshold, roll=None, surprised=False))
    else:
        party_roll = stream.randbelow(6) + 1
        party_surprised = party_roll <= party_threshold
        events.append(
            SurpriseRolledEvent(side="party", threshold=party_threshold, roll=party_roll, surprised=party_surprised)
        )

    if distance_feet is None and outdoors:
        distance_feet = roll_encounter_distance(surprised=party_surprised or monsters_surprised, stream=stream)
    elif distance_feet is None:
        rolled_tens: int = stream.randbelow(6) + 1 + stream.randbelow(6) + 1
        distance_feet = rolled_tens * 10
    distance_feet = _space_capped_feet(session, distance_feet, kind=kind, area_ref=area_ref)

    group_models = [_new_group(session, label, plural, instances, distance_feet) for label, plural, instances in groups]
    state = EncounterState(
        kind=kind,
        campfire=campfire,
        area_ref=area_ref,
        groups=group_models,
        started_round=session.clock.rounds,
        party_surprised=party_surprised,
        monsters_surprised=monsters_surprised,
        stance_fixed=stance_fixed,
        description=description,
    )
    # Both sides surprised is momentary confusion, with no advantage either way (rules as written).
    both = party_surprised and monsters_surprised
    if monsters_surprised and not both:
        state.monsters_skip_rounds = 1
    session.encounter = state
    session.mode = SessionMode.ENCOUNTER
    events.append(
        EncounterStartedEvent(
            monster_name=group_models[0].label,
            monster_name_plural=group_models[0].label_plural,
            count=sum(len(group.monster_ids) for group in group_models),
            distance_feet=distance_feet,
            party_surprised=party_surprised,
            monsters_surprised=monsters_surprised,
            group_labels=tuple(group.label for group in group_models),
            group_labels_plural=tuple(group.label_plural for group in group_models),
            group_counts=tuple(len(group.monster_ids) for group in group_models),
            group_intros=tuple(_group_intro(session, group) for group in group_models),
            description=description,
            **_encounter_facts(state),
        )
    )
    if party_surprised:
        # "Characters surprised by a basilisk meet its gaze": every member meets it once, here, whether
        # or not the monsters are surprised too and whatever the stance turns out to be. The monsters'
        # free round, when they get one, doesn't repeat it.
        events.extend(battle_module._surprise_gazes(session, opened))

    if pinned_stance is not None:
        stance = pinned_stance
    else:
        reaction = roll_reaction(stream=stream)
        events.extend(reaction.events)
        stance = reaction.result
    state.stance = stance.value
    events.append(StanceChangedEvent(stance=stance.value, cause="opened", **_encounter_facts(state)))

    attacks, hostile = stance is ReactionResult.ATTACKS, stance is ReactionResult.HOSTILE
    ambushed = party_surprised and not both
    if ambushed and (hostile or (attacks and decides_first)) and _flight._under_cover(session):
        # Dense woodland "may give a surprised side a 10% chance of evasion", so the party can try before they act.
        state.party_skip_rounds = 1
    if attacks and not (decides_first and (not ambushed or state.party_skip_rounds)):
        # A surprise advantage becomes a free battle round for either side: the
        # round the surprised monsters would have sat out is the party's free
        # round, and a surprised party gives the monsters theirs.
        party_free = state.monsters_skip_rounds > 0
        state.monsters_skip_rounds = 0
        events.extend(battle_module.start_battle(session, party_free_round=party_free, monsters_free_round=ambushed))
        return events
    if not _anyone_standing(session.party):
        # The surprise gaze turned the last members standing to stone, so no round runs against
        # statues, and the command that opened the encounter ends the session in `game_over`. An
        # attacking stance's battle, above, ends in defeat as it opens, before the monsters' free round.
        return events
    if hostile:
        state.hostile_deadline = 1 + state.monsters_skip_rounds
    if ambushed and not state.party_skip_rounds:
        # The surprised party can't act this round: the monsters act once
        # before the party's first command, and a battle that opens in that
        # round begins with the monsters' free round.
        events.extend(_end_of_round(session, party_lost_beat=True))
    return events


def _space_capped_feet(session, distance_feet: int, *, kind: str, area_ref: str | None) -> int:
    """Cap an encounter distance at the space around the party, so no group appears farther away than it allows.

    The rules as written call for 2d6 × 10' only "if there is uncertainty". Otherwise "the situation in which
    the encounter occurs" fixes the distance, and the walls around the party are that situation. A keyed
    encounter's space is its area, so the cap is the area's extent from the party's cell. Any other encounter's
    space is what the party can see from its cell, so the cap is the longest straight sight line: a corridor
    allows the full 120 feet, but a twenty-foot room can't hold a group eighty feet away. Outside a dungeon
    there's no cap.

    A rolled distance and a supplied one are capped alike, so a referee's or an author's distance is a ceiling,
    and a group that joins an open encounter is capped by that encounter's space. The cap reads only the map and
    draws nothing from any stream, so the draw sequence is the same with or without it.
    """
    from osrlib.crawl import _arrival, _light

    area = _party_area(session) if kind == "keyed" else None
    if area is not None and _party_location._area_ref(session, area.id) == area_ref:
        ceiling = _arrival._area_extent_feet(area, _party_location._position(session))
    else:
        ceiling = _light._sight_line_feet(session)
    return distance_feet if ceiling is None else min(distance_feet, ceiling)


def _always_attacks(instance) -> bool:
    """Return whether a monster's template says it always attacks. An NPC adventurer has no template, so it doesn't."""
    template = getattr(instance, "template", None)
    return bool(getattr(template, "always_attacks", False))


def _new_group(session, label: str, plural: str, instances: list, distance_feet: int) -> EncounterGroup:
    """Form a group before surprise can start a fight, including what wilderness monsters carry."""
    group = EncounterGroup(
        id=session.allocator.allocate("group"),
        label=label,
        label_plural=plural,
        monster_ids=[instance.id for instance in instances],
        distance_feet=distance_feet,
    )
    if session.dungeon_state.location.kind == "wilderness":
        from osrlib.crawl._treasure import _generate_carried_treasure

        monsters = [instance for instance in instances if isinstance(instance, MonsterInstance)]
        if monsters:
            group.member_treasure, group.group_treasure = _generate_carried_treasure(session, monsters)
    return group


def _join_encounter(session, *, instances: list, distance_feet: int) -> list[Event]:
    """Add one group to the open encounter between rounds, without opening the encounter again.

    The group rolls no surprise and no reaction. It shares the encounter's stance and surprise, and
    in a battle, the battle's round. The function resolves nothing and doesn't advance the clock, so
    the group first acts in the next encounter or battle round. A monster that regenerates starts to
    regenerate as it joins. In a battle, a group whose morale score is 2 runs at once, as it would
    have at the start of the battle.

    Returns:
        An [`EffectAttachedEvent`][osrlib.core.events.EffectAttachedEvent] for each monster that
        regenerates, the [`EncounterGroupJoinedEvent`][osrlib.crawl.events.EncounterGroupJoinedEvent],
        and, when the group runs at once, a [`MonsterFledEvent`][osrlib.crawl.events.MonsterFledEvent]
        followed by a [`MonsterEscapedEvent`][osrlib.crawl.events.MonsterEscapedEvent].
    """
    events = _attach_regeneration(session, instances)
    label, plural = _group_labels(session, instances)
    distance_feet = _space_capped_feet(
        session, distance_feet, kind=session.encounter.kind, area_ref=session.encounter.area_ref
    )
    group = _new_group(session, label, plural, instances, distance_feet)
    session.encounter.groups.append(group)
    session.encounter.joined = True
    events.append(
        EncounterGroupJoinedEvent(
            group_id=group.id,
            label=label,
            label_plural=plural,
            count=len(group.monster_ids),
            distance_feet=distance_feet,
            monster_ids=tuple(group.monster_ids),
            intro=_group_intro(session, group),
        )
    )
    if session.battle is not None:
        from osrlib.crawl import battle as battle_module

        battle_module._note_side_triggers(session, group)
        events.extend(battle_module._flee_if_unwilling(session, group))
        from osrlib.crawl import _tactical_battle, _tactical_hex

        _tactical_battle._note_arrivals(session, group)
        events.extend(_tactical_hex._close_in(session))
    return events


def _attach_regeneration(session, instances: list) -> list[Event]:
    """Attach the regeneration effect to each instance whose template has the `regeneration` ability.

    The effect lasts until [`end_encounter`][osrlib.crawl.encounter.end_encounter] releases it with
    the rest of the encounter's effects. Attaching it uses no random draws, so the encounter's rolls
    are the same whether or not its monsters regenerate.
    """
    events: list[Event] = []
    for instance in instances:
        template = getattr(instance, "template", None)
        ability = template.ability("regeneration") if template is not None else None
        if ability is None:
            continue
        _, attach_events = session.ledger.attach(
            regeneration_definition(ability.params),
            instance.id,
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
        )
        events.extend(attach_events)
    return events


def _all_slain(session) -> bool:
    """Whether every monster of the open encounter is dead."""
    return all(
        has_condition(session.combatant(monster_id), Condition.DEAD)
        for group in session.encounter.groups
        for monster_id in group.monster_ids
    )


def _none_left(session) -> bool:
    """Whether nobody in the open encounter is left to meet: each group has got away or has no living member."""
    from osrlib.crawl.battle import _living_monsters

    return all(group.fled or not _living_monsters(session, group) for group in session.encounter.groups)


def _end_if_none_left(session) -> list[Event]:
    """End the open encounter with the outcome `"victory"` when its monsters are all slain or gone, outside a battle.

    Play outside a battle can kill the last monster without a blow: a wand or a scroll the party uses, an effect that
    runs out while time passes, or sunlight that destroys a vampire at the end of a round. Play can also drive the last
    monsters off, when a wand of fear frightens them and they run (see `_run_off`). Nobody is left to meet, so the
    encounter ends there through [`end_encounter`][osrlib.crawl.encounter.end_encounter], and the party gets the
    experience for each slain or routed monster as it does after a battle. The session calls this after every command
    whose events killed a monster, a command's round calls it before the round runs when nobody is left, and the end
    of a round calls it after any monster dies in the round, so a handler that goes on after the round finds the
    encounter closed. The function does nothing when no encounter is open, when a monster that hasn't got away still
    lives, or in a battle, whose end check counts the deaths and the groups that got away. It also does nothing when
    nobody in the party is alive, because the session's check for a lost party ends that game instead.
    """
    state = session.encounter
    if state is None or session.battle is not None or not session.party.living_members():
        return []
    if not _none_left(session):
        return []
    return end_encounter(session, "victory")


def _run_off(session) -> list[Event]:
    """Send each group that runs from the party out of the encounter, outside a battle, and return the events.

    A group runs when its living members are all turned or afraid, or when it failed a morale check, as `_group_runs` in
    the battle code decides. The OSE SRD's Wand of Fear page says its subjects "will flee from the wielder of the wand
    at maximum speed for 30 rounds". In a battle, such a group moves its full rate away each round and is gone past the
    escape limit (120 feet in a dungeon, 360 feet on a hex) or, on a grid, runs for an exit. Outside a battle, the group
    leaves as the encounter round closes. Its members who can't move stay behind as a group of their own, and the
    runners are marked fled with a [`MonsterEscapedEvent`][osrlib.crawl.events.MonsterEscapedEvent]. A group with no
    living member able to move stays where it is until one of them can. A group that has got away counts as routed when
    the encounter ends (see the adaptations register). The call draws nothing.
    """
    from osrlib.crawl import battle as battle_module

    events: list[Event] = []
    for group in list(session.encounter.groups):
        events.extend(battle_module._run_clear(session, group))
    return events


def _end_of_round(
    session, *, party_lost_beat: bool = False, waited: bool = False, answered: bool = False
) -> list[Event]:
    """Close one encounter round: the clock advances and the monsters act according to their stance.

    A round that leaves nobody alive, like a poison killing the last member as
    the clock advances, ends there: the monsters take no action, the reaction
    isn't rolled again, and no battle opens. A battle with a dead party would
    end in defeat on its first check, and the party didn't die in a battle.
    A round in which sunlight destroys the last monster ends the encounter in
    victory, and the round ends there too. Unless the monsters are surprised, each
    group that runs from the party gets away as the round closes (see `_run_off`),
    and when that leaves nobody to meet, the encounter ends in victory before the
    monsters' stance acts. On a hex, attackers that sat out this round open the battle as it closes.

    Args:
        session (osrlib.crawl.session.GameSession): The running session.
        party_lost_beat: True when this is the round the surprised party loses.
            A battle opening here starts with the monsters' free round. A round with
            `party_skip_rounds` left counts as one.
        waited: True when the party spent the round on a `Wait`. The round then reports itself to the players with
            an `EncounterRoundPassedEvent`, before the monsters act on their stance.
        answered: True when the monsters answered a parley this round. The answer is their reaction for the round, so
            an uncertain group rolls no second one, and talk alone never opens a battle with it.
    """
    state = session.encounter
    if state is None or session.battle is not None:
        return []
    from osrlib.crawl import _flight
    from osrlib.crawl import battle as battle_module

    state.round += 1
    party_lost_beat = party_lost_beat or state.party_skip_rounds > 0
    state.party_skip_rounds = 0
    if state.flight is not None:
        # The SRD: "If the fleeing group decides to stop fleeing, it is caught".
        state.flight.caught = True
    events = battle_module._round_passes(session)
    if session.encounter is None or not session.party.living_members():
        # The round ended the encounter, as when sunlight destroys the last monster, or left nobody alive.
        return events
    if waited:
        assert state.stance is not None, "an open encounter has a stance once its opening is done"
        events.append(EncounterRoundPassedEvent(round=state.round, stance=state.stance, **_encounter_facts(state)))
    if state.monsters_skip_rounds > 0:
        state.monsters_skip_rounds -= 1
        if state.stance == ReactionResult.ATTACKS.value and session.dungeon_state.location.kind == "wilderness":
            # The party had this round to run in. In a dungeon, attackers fight from the start.
            events.extend(battle_module.start_battle(session))
        return events
    # A group that runs gets away as the round closes, and an encounter with nobody left ends before the monsters'
    # stance can act.
    events.extend(_run_off(session))
    if _none_left(session):
        return [*events, *end_encounter(session, "victory")]
    from osrlib.crawl.session import ENCOUNTER_STREAM

    if state.stance == ReactionResult.ATTACKS.value:
        events.extend(battle_module.start_battle(session, monsters_free_round=party_lost_beat))
    elif state.stance == ReactionResult.HOSTILE.value:
        if not state.evading and state.hostile_deadline is not None and state.round >= state.hostile_deadline:
            events.extend(battle_module.start_battle(session, monsters_free_round=party_lost_beat))
    elif state.stance == ReactionResult.UNCERTAIN.value and not answered:
        reaction = roll_reaction(stream=session.streams.get(ENCOUNTER_STREAM))
        events.extend(reaction.events)
        if reaction.result.value != state.stance:
            state.stance = reaction.result.value
            _forgive_if_calm(state)
            events.append(StanceChangedEvent(stance=state.stance, cause="reroll", **_encounter_facts(state)))
            if reaction.result is ReactionResult.ATTACKS and party_lost_beat and _flight._under_cover(session):
                state.party_skip_rounds = 1
            elif reaction.result is ReactionResult.ATTACKS:
                events.extend(battle_module.start_battle(session, monsters_free_round=party_lost_beat))
            elif reaction.result is ReactionResult.HOSTILE:
                state.hostile_deadline = state.round + 1
    return events


def _pass_round(session, *, bait: str | None = None, waited: bool = False) -> list[Event]:
    """Spend the round a party command took in an encounter: a pursuit round in a pursuit, an encounter round otherwise.

    [`Wait`][osrlib.crawl.commands.Wait], [`DropItems`][osrlib.crawl.commands.DropItems],
    [`GiveItems`][osrlib.crawl.commands.GiveItems], [`TakeItems`][osrlib.crawl.commands.TakeItems],
    [`WakeMember`][osrlib.crawl.commands.WakeMember], [`ReadyItem`][osrlib.crawl.commands.ReadyItem], a
    [`UseFeature`][osrlib.crawl.commands.UseFeature] that takes no turns, and
    [`UseItem`][osrlib.crawl.commands.UseItem] each take one round in an encounter. During a dungeon pursuit,
    that round is a round of the chase, so the party keeps running and the gap changes as `_pursuit_round` works it
    out. On a hex, taking a round stops the flight. When the command closed the encounter, no round passes. When the
    command killed the last monster that hadn't got away, the encounter ends with the outcome `"victory"` in place
    of the round. Before the round, the call splits off the members that the command frightened, as
    `_split_off_shaken` does in a battle.

    Args:
        session (osrlib.crawl.session.GameSession): The running session, in `encounter` mode.
        bait: What a drop scattered for the pursuers, `"treasure"` or `"food"`, or None. It matters only during
            a pursuit.
        waited: True for a `Wait`, whose encounter round reports itself (see `_end_of_round`). A round of a pursuit
            reports itself with its `PursuitEvent`.
    """
    if session.encounter is None:
        return []
    if _none_left(session):
        # The command killed the last monster that hadn't got away: nobody is left to react, chase, or attack, so the
        # encounter ends in victory before the round runs.
        return _end_if_none_left(session)
    from osrlib.crawl.battle import _split_off_shaken

    # A wand of fear or a scroll of *cause fear* used outside a battle can frighten some of a group, and the
    # frightened members break away before the round runs, as they do in a battle.
    events = _split_off_shaken(session)
    if session.encounter.pursuit is not None:
        return [*events, *_pursuit_round(session, dropped_kind=bait)]
    return [*events, *_end_of_round(session, waited=waited)]


def _carry_out_ambushed(session, command: Command, handler) -> tuple[list[Rejection], list[Event]]:
    """Carry out a command while a party surprised in a forest or jungle still has a round to lose.

    `Evade` has its chance first. Any other order that takes time comes too late, whatever it is: the monsters take
    their free round, and nothing else comes of the order. The order runs on a copy of the session to learn whether
    it would be refused, or takes no time, as when readying is free. A referee's command is carried out as always.
    """
    if isinstance(command, Evade) or command.command_kind is not CommandKind.PLAY:
        return handler(session, command)
    trial = session._copy()
    rejections, _ = handler(trial, command)
    if rejections:
        return rejections, []
    if trial.mode is SessionMode.ENCOUNTER and trial.clock.rounds == session.clock.rounds:
        return handler(session, command)
    return [], _pass_round(session, waited=isinstance(command, Wait))


# ---------------------------------------------------------------------- command handlers


def _handle_wait(session, command: Wait) -> tuple[list[Rejection], list[Event]]:
    state = session.encounter
    if state is None:
        return [Rejection(code="encounter.none_active")], []
    if command.until_pursuit_ends and state.pursuit is None:
        return [Rejection(code="encounter.wait.no_pursuit")], []
    if state.kind == "wandering" and not state.joined and _calm(state) and not _none_left(session):
        # Wandering monsters are on their way somewhere, so calm ones go when the party lets them. A group the referee
        # added isn't, so an encounter with one goes on.
        return [], _part(session)
    return [], _pass_round(session, waited=True)


def _part(session) -> list[Event]:
    """Pass one round, and then end the encounter as `departed`: the party and calm monsters leave each other be.

    The party stays where it is, a wandering or spawned group is gone, and a keyed group stays in its area, as
    `end_encounter` leaves them. When the round itself ends the encounter, as when sunlight destroys the last monster,
    or leaves nobody in the party alive, the call stops there.
    """
    from osrlib.crawl import battle as battle_module

    session.encounter.round += 1
    events = battle_module._round_passes(session)
    if session.encounter is None or not session.party.living_members():
        return events
    return [*events, *end_encounter(session, "departed")]


def _handle_part_ways(session, command: PartWays) -> tuple[list[Rejection], list[Event]]:
    state = session.encounter
    if state is None:
        return [Rejection(code="encounter.none_active")], []
    if state.pursuit is not None:
        return [Rejection(code="encounter.part_ways.mid_pursuit")], []
    if not _calm(state):
        return [Rejection(code="encounter.part_ways.not_calm", params={"stance": state.stance or ""})], []
    return [], _part(session)


def _handle_approach(session, command: Approach) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl import _arrival

    calm = _arrival._calm_group_here(session)
    if calm is None:
        return [Rejection(code="encounter.approach.no_calm_group")], []
    if _nobody_able_to_act(session):
        return [Rejection(code="encounter.approach.nobody_able_to_act")], []
    return [], _arrival._approach_keyed(session, *calm)


def _take_as_attack(session) -> list[Event]:
    """Turn the monsters hostile because the party attacked them outside a battle, as with a wand.

    `_attacked_monsters` decides what counts. They attack at the end of this encounter round, or when their surprise
    ends. An attack moves a fixed stance too, as a failed turning does. Monsters that are hostile already, in a
    chase, or all dead or gone only have the fight noted.
    """
    state = session.encounter
    state.fought = True
    if (
        state.pursuit is not None
        or state.stance in (ReactionResult.ATTACKS.value, ReactionResult.HOSTILE.value)
        or _none_left(session)
    ):
        return []
    state.stance = ReactionResult.HOSTILE.value
    state.hostile_deadline = state.round + 1 + state.monsters_skip_rounds
    return [StanceChangedEvent(stance=state.stance, cause="attacked", **_encounter_facts(state))]


def _spend_act_turns(session, turns: int) -> list[Event]:
    """Pass the turns of an act the party takes in front of calm monsters, with no wandering-monster check.

    The checks stop while an encounter is open, and any surprise is long over by the end. Each turn counts toward the
    party's next required rest, as it does when the party acts with no encounter open. A monster that sunlight
    threatens saves each round, as it does in every round of an encounter. The clock stops where the turns end, unless
    the encounter closes on the way and its own minimum time runs past that, and at the turn in which the last member
    dies.
    """
    from osrlib.core.clock import ROUNDS_PER_TURN
    from osrlib.crawl import battle as battle_module
    from osrlib.crawl import exploration

    start = session.clock.rounds
    session.encounter.monsters_skip_rounds = 0
    events: list[Event] = []
    for turn in range(1, turns + 1):
        end = start + turn * ROUNDS_PER_TURN
        sunlit, _ = battle_module._sunlit_rounds(session, max(0, end - session.clock.rounds))
        events.extend(sunlit)
        while session.clock.rounds < end and session.party.living_members():
            step = min(end - session.clock.rounds, ROUNDS_PER_TURN - session.clock.rounds % ROUNDS_PER_TURN)
            events.extend(session.advance_rounds(step))
        if not session.party.living_members():
            break
        session.turns_since_rest += 1
        events.extend(exploration.check_fatigue(session))
    return [*events, *_end_if_none_left(session)]


_STANCE_ORDER: tuple[ReactionResult, ...] = tuple(ReactionResult)
"""The rows of the reaction table from worst to best, the scale a parley moves the stance along."""


def _parleyed_stance(stance: str, rolled: ReactionResult) -> str:
    """Return the stance after a parley whose roll names the row `rolled`: one step from `stance` toward that row.

    A parley never takes a stance below `uncertain`, so an uncertain group stays uncertain, and a hostile one stays
    hostile, whatever lower row the roll names.
    """
    now = _STANCE_ORDER.index(ReactionResult(stance))
    target = _STANCE_ORDER.index(rolled)
    if target > now:
        return _STANCE_ORDER[now + 1].value
    if target < now and now > _STANCE_ORDER.index(ReactionResult.UNCERTAIN):
        return _STANCE_ORDER[now - 1].value
    return stance


def _handle_parley(session, command: Parley) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl.session import ENCOUNTER_STREAM

    state = session.encounter
    if state is None:
        return [Rejection(code="encounter.none_active")], []
    if state.pursuit is not None:
        return [Rejection(code="encounter.parley.mid_pursuit")], []
    member, rejections = _party_members._member_able(session, command.character_id)
    if rejections:
        return rejections, []
    events: list[Event] = []
    before = state.stance
    assert before is not None, "an open encounter has a stance once its opening is done"
    if not state.stance_fixed:
        # Any number of parleys, each a fresh roll with the speaker's CHA, and each moves the stance at most one step
        # (see the adaptations register). A fixed stance rolls nothing, and the monsters answer with the stance they
        # keep.
        reaction = roll_reaction(modifier=member.npc_reaction_modifier, stream=session.streams.get(ENCOUNTER_STREAM))
        events.extend(reaction.events)
        state.stance = _parleyed_stance(before, reaction.result)
        _forgive_if_calm(state)
    changed = state.stance != before
    if changed and state.stance == ReactionResult.HOSTILE.value:
        # Only an attacking group that the party talked down gets here. It still attacks unless it's talked down again.
        state.hostile_deadline = state.round + 1 + state.monsters_skip_rounds
    events.append(
        ParleyAnsweredEvent(character_id=member.id, stance=state.stance, changed=changed, **_encounter_facts(state))
    )
    if changed:
        events.append(StanceChangedEvent(stance=state.stance, cause="parley", **_encounter_facts(state)))
    # A group that stays hostile keeps the deadline it had: talk neither puts its attack off nor brings it on.
    events.extend(_end_of_round(session, answered=True))
    return [], events


_EVADE_DROPS: tuple[str, ...] = get_args(Evade.model_fields["drop"].annotation)
"""Every value [`Evade.drop`][osrlib.crawl.commands.Evade.drop] can take, in the order the command declares them."""


def _evade_rejections(
    session,
    drop: str,
    through: Direction | None = None,
    spike: bool = False,
    door_spell: str | None = None,
    caster_id: str | None = None,
) -> list[Rejection]:
    """Return the rejections that an `Evade` with `drop` gets from its handler now.

    `_handle_evade` and the player view's `EncounterView.evade_rejections` both call this, so the view and the
    command can't disagree. The check reads whether an encounter is open, whether a pursuit is running, whether any
    living member can act, whether a member who stands is entangled, the purses and packs of the living members whose
    goods the drop scatters (`_evasion_droppers`), and whether a member who stands would carry too much to move once
    the drop is made. A companion the referee controls keeps their goods, so the drop doesn't lighten them. A statue
    doesn't run, so it's neither entangled nor overloaded for this check, as a dead member's body isn't. With
    `through`, it then reads the door on that side of the party's cell, with `spike`, whether `_spike_carrier`
    finds iron spikes, and with `door_spell`, the checks a `CastSpell` of that spell makes of `caster_id` and the
    spell. The player view shows each of these, so the answer reveals nothing hidden from the players, except that the
    overload of a companion the referee controls depends on a pack the players don't see (#855). The check leaves out
    the mode gate, because the session refuses an `Evade` outside the `encounter` mode with
    `session.command.wrong_mode` before the handler runs. The call draws nothing and changes nothing.

    Args:
        session (osrlib.crawl.session.GameSession): The running session.
        drop: An [`Evade.drop`][osrlib.crawl.commands.Evade.drop] value.
        through: An [`Evade.through`][osrlib.crawl.commands.Evade.through] value.
        spike: An [`Evade.spike`][osrlib.crawl.commands.Evade.spike] value.
        door_spell: An [`Evade.door_spell`][osrlib.crawl.commands.Evade.door_spell] value.
        caster_id: An [`Evade.caster_id`][osrlib.crawl.commands.Evade.caster_id] value.

    Returns:
        The rejections, or an empty list when the handler would accept the command.
    """
    state = session.encounter
    if state is None:
        return [Rejection(code="encounter.none_active")]
    if state.pursuit is not None:
        return [Rejection(code="encounter.evade.already_evading")]
    living = session.party.living_members()
    if _nobody_able_to_act(session):
        # A party with nobody able to act is forced to stop, so it can't run (see the adaptations register).
        return [Rejection(code="encounter.evade.nobody_able_to_act")]
    entangled = _entangled_member(session)
    if entangled is not None:
        # The others can't carry a member out of a web, so the party can't run while one who stands is caught in it.
        return [
            Rejection(code="encounter.evade.cannot_move", params={"character": entangled.id, "reason": "entangled"})
        ]
    hidden = _referee_companion_ids(session)
    droppers = [member for member in living if member.id not in hidden]
    if drop == "treasure" and not any(member.inventory.purse.total_coins for member in droppers):
        return [Rejection(code="encounter.evade.nothing_to_drop", params={"drop": "treasure"})]
    if drop == "food" and not any(
        _party_members._find_item(member, "rations_standard") or _party_members._find_item(member, "rations_iron")
        for member in droppers
    ):
        return [Rejection(code="encounter.evade.nothing_to_drop", params={"drop": "food"})]
    # A companion the referee controls keeps their goods when the party scatters its own, as `_evasion_droppers` says.
    overloaded = next(
        (
            member
            for member in _walkers(session)
            if _overloaded_after_drop(session, member, "none" if member.id in hidden else drop)
        ),
        None,
    )
    if overloaded is not None:
        # The first overloaded member who stands, in marching order, is named, so a client can say whose pack to
        # lighten. A statue doesn't run, so its load doesn't count (see the adaptations register).
        return [
            Rejection(code="encounter.evade.cannot_move", params={"character": overloaded.id, "reason": "overloaded"})
        ]
    if session.dungeon_state.location.kind == "wilderness":
        from osrlib.crawl import _flight

        if rejections := _flight._rejections(session):
            return rejections
    if through is not None:
        rejections = _flight_door_rejections(session, through, spike)
        if rejections or door_spell is None or caster_id is None:
            return rejections
        from osrlib.crawl import _spells

        return _spells._flight_cast_rejections(session, caster_id, door_spell, _flight_door_ref(session, through))
    return []


def _flight_door_ref(session, direction: Direction) -> str:
    """The [`door_ref`][osrlib.crawl.dungeon.door_ref] of the door on the `direction` side of the party's cell."""
    from osrlib.crawl.dungeon import door_ref

    location = session.dungeon_state.location
    return door_ref(location.dungeon_id, location.level_number, location.position, direction)


def _flight_door_rejections(session, through: Direction, spike: bool) -> list[Rejection]:
    """Return why the party can't flee through the door on its `through` side, or an empty list.

    The door must be one the party knows of, it must stand open, and it must not be wedged, so the party can shut
    it. With `spike`, a living member the referee doesn't control must carry iron spikes. A door the party doesn't
    know of gets the code a wall gets, as with [`CloseDoor`][osrlib.crawl.commands.CloseDoor]. The call draws nothing
    and changes nothing.
    """
    from osrlib.crawl import _doors

    known = (
        _doors._known_door(session, _party_location._position(session), through)
        if session.dungeon_state.location.kind == "dungeon"
        else None
    )
    if known is None:
        return [Rejection(code="exploration.door.no_door", params={"direction": through.value})]
    _, door = known
    if not door.open:
        return [Rejection(code="encounter.evade.door_shut", params={"direction": through.value})]
    if door.wedged:
        return [Rejection(code="exploration.door.wedged")]
    if spike and _spike_carrier(session) is None:
        return [Rejection(code="exploration.door.no_spike")]
    return []


def _spike_carrier(session):
    """Whose spike the party spends on a door: the first living member in marching order who carries one, or None.

    `WedgeDoor` and an `Evade` with a spike both take it from this member. Each is the party's decision and orders no
    one member, so a member the referee controls is passed by: their goods aren't the players' to spend.
    """
    from osrlib.crawl import _control

    return next(
        (
            member
            for member in session.party.living_members()
            if member.inventory.carried_item("iron_spikes") is not None
            and not _control._referee_controls(session, member.id)
        ),
        None,
    )


def _nobody_able_to_act(session) -> bool:
    """Whether no living member can choose what the party does: each is paralysed, petrified, asleep, or confused.

    The incapacitated states are the test that `session.command.member_incapacitated` and the battle's declarers use.
    A confused member counts too, because the OSE SRD's Confusion page says its subjects "become unable to control
    their actions". `Evade` and `EngageBattle` refuse such a party, and during a pursuit it's forced to stop. The call
    reads state and takes no draw.
    """
    return all(
        incapacitated(member) or has_condition(member, Condition.CONFUSED) for member in session.party.living_members()
    )


def _entangled_member(session):
    """The first member who stands, in marching order, who is caught in a *web*, or None.

    The others can't carry that member out of the web, so the party can't run while one is caught. A statue caught in a
    web doesn't stop the party, because the party brings a statue along as it brings a dead member's body (see
    the adaptations register).
    """
    return next((member for member in _walkers(session) if has_condition(member, Condition.ENTANGLED)), None)


def _overloaded_after_drop(session, member, drop: str) -> bool:
    """Whether `member` would carry too much to move once an `Evade` with `drop` has scattered its bait.

    `_handle_evade` makes the drop before it compares the two sides' rates, so a member whose coins put them over the
    maximum load can run once `"treasure"` has emptied the purse. A member who can't carry heavy items is overloaded
    past their lower limit too (see `_party_members._over_heavy_limit`), as they are for the party's walk. The check
    works on a copy of the member's inventory and changes nothing.
    """

    def overloaded(carrier) -> bool:
        return carrier.movement_rate(session.ruleset) == 0 or _party_members._over_heavy_limit(session, carrier)

    if not overloaded(member):
        return False
    if drop == "none":
        return True
    after = member.model_copy(update={"inventory": member.inventory.model_copy(deep=True)})
    if drop == "treasure":
        purse = after.inventory.purse
        purse.pp = purse.gp = purse.ep = purse.sp = purse.cp = 0
    elif drop == "food":
        if _party_members._consume_item(after, "rations_standard") is None:
            _party_members._consume_item(after, "rations_iron")
    return overloaded(after)


def _evasion_droppers(session) -> list:
    """The living members, in marching order, whose goods an `Evade` scatters: all but a companion the referee runs.

    The players can't see such a companion's pack, so the party's drop leaves it alone, as an unnamed
    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure] passes them by. The companion keeps their coins and
    rations, nothing of theirs is named in an `ItemsDroppedEvent`, and `_evade_rejections` asks only the others
    whether the party has something to drop.
    """
    hidden = _referee_companion_ids(session)
    return [member for member in session.party.living_members() if member.id not in hidden]


def _handle_evade(session, command: Evade) -> tuple[list[Rejection], list[Event]]:
    rejections = _evade_rejections(
        session, command.drop, command.through, command.spike, command.door_spell, command.caster_id
    )
    if rejections:
        return rejections, []
    state = session.encounter
    assert state is not None, "_evade_rejections refuses an Evade without an open encounter"
    dropped_kind = None if command.drop == "none" else command.drop
    state.evading = True
    events: list[Event] = []
    if dropped_kind == "treasure":
        # When the party flees, it scatters its coin (see the adaptations register):
        # every living member's purse empties onto the trail, and the coins can't be
        # recovered.
        for member in _evasion_droppers(session):
            purse = member.inventory.purse
            if purse.total_coins:
                scattered = Coins(pp=purse.pp, gp=purse.gp, ep=purse.ep, sp=purse.sp, cp=purse.cp)
                events.append(
                    ItemsDroppedEvent(character_id=member.id, coins_gp_value=scattered.value_gp, coins=scattered)
                )
                purse.pp = purse.gp = purse.ep = purse.sp = purse.cp = 0
    elif dropped_kind == "food":
        for member in _evasion_droppers(session):
            ration = _party_members._consume_item(member, "rations_standard") or _party_members._consume_item(
                member, "rations_iron"
            )
            if ration is not None:
                events.append(
                    ItemsDroppedEvent(
                        character_id=member.id,
                        item_ids=(_party_members._consumed_item_id(ration),),
                        **_item_name_fields([ration]),
                    )
                )

    if session.dungeon_state.location.kind == "wilderness":
        from osrlib.crawl import _flight

        state.evading = False
        return [], [*events, *_flight._run(session)]
    if command.through is not None:
        events.extend(_shut_flight_door(session, command.through))
        state.fled_through = command.through

    hostile = state.stance in (ReactionResult.ATTACKS.value, ReactionResult.HOSTILE.value)
    pursuers = _keeping_pace(session, state.groups) if hostile else []
    if not pursuers:
        events.append(EvasionEvent(code="encounter.evasion.succeeded"))
        events.extend(end_encounter(session, "evaded"))
        return [], events
    events.append(EvasionEvent(code="encounter.evasion.pursuit"))
    state.pursuit = PursuitState(
        gap_feet=min(group.distance_feet for group in pursuers), pursuer_ids=[group.id for group in pursuers]
    )
    at_door = command.spike or command.door_spell is not None
    events.extend(_pursuit_round(session, dropped_kind=dropped_kind, at_door=at_door))
    if command.through is not None and session.encounter is state and state.pursuit is not None:
        # The party spent the round at the door and nobody caught it, so the spike goes in and the spell is cast.
        if command.spike:
            events.extend(_wedge_flight_door(session, command.through))
        if command.door_spell is not None and command.caster_id is not None:
            from osrlib.crawl import _spells

            events.extend(
                _spells._flight_cast(
                    session, command.caster_id, command.door_spell, _flight_door_ref(session, command.through)
                )
            )
    return [], events


def _shut_flight_door(session, direction: Direction) -> list[Event]:
    """Shut the open door the party flees through, as a `CloseDoor` would, and return its event."""
    from osrlib.crawl import _doors
    from osrlib.crawl.events import DoorEvent

    known = _doors._known_door(session, _party_location._position(session), direction)
    if known is None:  # unreachable: `_flight_door_rejections` found the door
        return []
    stored = _doors._materialize_door(session, _party_location._position(session), direction)
    stored.open = False
    _doors._learn_not_locked(known[0], stored)
    x, y = _party_location._position(session)
    return [DoorEvent(code="exploration.door.closed", x=x, y=y, direction=direction.value)]


def _wedge_flight_door(session, direction: Direction) -> list[Event]:
    """Wedge the door the party fled through shut with a spike, as a `WedgeDoor` would, and return the events."""
    from osrlib.crawl import _doors
    from osrlib.crawl.events import DoorEvent, ItemConsumedEvent

    carrier = _spike_carrier(session)
    if carrier is None:  # unreachable: `_flight_door_rejections` found a carrier, and the round can't take the spikes
        return []
    spike = _party_members._consume_item(carrier, "iron_spikes")
    if spike is None:  # unreachable: the carrier was found by the same lookup
        raise ValueError(f"{carrier.name} carries no iron spikes")
    _doors._materialize_door(session, _party_location._position(session), direction).wedged = True
    x, y = _party_location._position(session)
    return [
        ItemConsumedEvent(
            character_id=carrier.id, item_id=_party_members._consumed_item_id(spike), **_item_name_fields([spike])
        ),
        DoorEvent(code="exploration.door.wedged", x=x, y=y, direction=direction.value),
    ]


def _engage_rejections(session) -> list[Rejection]:
    """Return the rejections that an `EngageBattle` gets from its handler now, after the check for an encounter.

    `_handle_engage_battle` and the player view's `EncounterView.engage_rejections` both call this. A party in which
    no living member can choose what to do, because each is paralysed, petrified, asleep, or confused (see
    `_nobody_able_to_act`), can't choose to fight, so it gets `encounter.engage.nobody_able_to_act`, and only `Wait`
    passes the round. A party in which nobody stands, because every member is dead or turned to stone, is accepted,
    and the battle that opens ends at once in defeat, as it did before. The player view shows each member's
    conditions, so the answer reveals nothing hidden. The call draws nothing and changes nothing.
    """
    if _nobody_able_to_act(session) and _anyone_standing(session.party):
        return [Rejection(code="encounter.engage.nobody_able_to_act")]
    return []


def _handle_engage_battle(session, command: EngageBattle) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl import battle as battle_module

    state = session.encounter
    if state is None:
        return [Rejection(code="encounter.none_active")], []
    rejections = _engage_rejections(session)
    if rejections:
        return rejections, []
    # The party gets a free round only if the monsters were surprised: the
    # round they would have sat out becomes the party's free round.
    party_free = state.monsters_skip_rounds > 0
    state.monsters_skip_rounds = 0
    if state.pursuit is not None:
        # Turning to fight mid-chase: each group stands where the chase has left it, and no nearer than melee range.
        for group in state.groups:
            group.distance_feet = max(5, group.distance_feet)
        state.pursuit = None
        # The party fights where its flight began, so it no longer leaves by the door it named.
        state.fled_through = None
    return [], battle_module.start_battle(session, party_free_round=party_free)


def _turn_undead_rejections(session, character_id: str) -> tuple[Any, list[Rejection]]:
    """Return the member a `TurnUndead` names and why the session would refuse it, or the member and no rejection.

    `_handle_turn_undead` and the player view's `EncounterView.turn_undead_rejections` both call this, so the view and
    the command can't disagree. The checks read the encounter and the member alone, never the monsters, so a refusal
    never tells the players which monsters are undead. The member is `None` when the command is refused. The call
    reads state and takes no draw.
    """
    state = session.encounter
    if state is None:
        return None, [Rejection(code="encounter.none_active")]
    if state.pursuit is not None:
        return None, [Rejection(code="encounter.turning.mid_pursuit")]
    # A class is a permanent fact, so a living member whose class can't turn undead gets `magic.turning.not_a_turner`
    # before the check of whether they can act. A dead member and an unknown id get the refusals of `_member_able`.
    living = _party_members._living_member(session, character_id)
    if living is not None and not _turns_undead(living.definition):
        return None, validate_turn_undead(living, living.definition)
    member, rejections = _party_members._member_able(session, character_id)
    if rejections:
        return None, rejections
    turning_rejections = validate_turn_undead(member, member.definition)
    if turning_rejections:
        return None, turning_rejections
    return member, []


def _handle_turn_undead(session, command: TurnUndead) -> tuple[list[Rejection], list[Event]]:
    member, rejections = _turn_undead_rejections(session, command.character_id)
    if rejections:
        return rejections, []
    state = session.encounter
    definition = member.definition
    from osrlib.crawl import battle as battle_module

    # A wand fired in an earlier encounter round can leave a dead monster in a group, and a dead
    # monster isn't present to be turned.
    candidates = battle_module._turning_candidates(session)
    families = _shown_families(session)
    result = turn_undead(
        member,
        definition,
        candidates,
        ledger=session.ledger,
        clock=session.clock,
        allocator=session.allocator,
        registry=session.registry(),
        stream=session.streams.get(MAGIC_STREAM),
    )
    events = _with_turning_groups(session, list(result.events), candidates, families)
    neutralized = all(
        has_condition(monster, Condition.DEAD) or has_condition(monster, Condition.TURNED) for monster in candidates
    )
    if neutralized:
        events.extend(battle_module._round_passes(session))
        if session.encounter is not None:
            events.extend(end_encounter(session, "turned"))
        return [], events
    # Presenting the symbol is an aggressive act: surviving unturned monsters
    # attack (see the adaptations register), and battle begins at once.
    state.stance = ReactionResult.ATTACKS.value
    events.append(StanceChangedEvent(stance=state.stance, cause="turn_failed", **_encounter_facts(state)))
    events.extend(battle_module._round_passes(session))
    if session.encounter is None or not session.party.living_members():
        # If the round that followed the turning attempt ended the encounter, as when sunlight destroys the last
        # monster, or left nobody alive, no battle opens. The stance change still applies, because it happened
        # while the party was alive and the monsters stood.
        return [], events
    events.extend(battle_module.start_battle(session))
    return [], events


def _handle_drop_during_encounter(session, command: DropItems) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl import _items

    state = session.encounter
    if state is None:
        return [Rejection(code="encounter.none_active")], []
    member, rejections = _party_members._member_able(session, command.character_id, afraid_may_act=True)
    if rejections:
        return rejections, []
    rejections = _items._validate_carried(member, command.item_ids, command.coins)
    if rejections:
        return rejections, []
    # Drops scatter during a dungeon pursuit. On a hex, the party stops to drop goods in a pile.
    events = _items._apply_drop(session, member, command, to_pile=state.pursuit is None)
    bait = None
    if command.coins.total_coins > 0:
        bait = "treasure"
    elif any(item_id in ("rations_standard", "rations_iron") for item_id in command.item_ids):
        bait = "food"
    events.extend(_pass_round(session, bait=bait))
    return [], events


# ---------------------------------------------------------------------- pursuit


def _party_run_rate(session) -> int:
    """Running: full movement rate in feet per round (rules as written), of the slowest member who stands.

    The members who can act carry the ones who are paralysed, petrified, or asleep at the party's rate (see the
    adaptations register). A statue doesn't run, so its rate, its load, and its *haste* and *web* don't count, as a dead
    member's body doesn't. A party with no living member able to act, or with a member who stands caught in a *web*, is
    forced to stop, so its rate is 0. `Evade` refuses such a party, so the party gets this rate for those reasons only
    during a chase. In a dungeon the pursuers close the gap. On a hex they catch the party. The rate doubles when
    every member who stands is hasted, as the battle's formation move does, because the OSE SRD's Haste page says
    "Subjects’ maximum movement rates are doubled".
    """
    from osrlib.crawl import exploration
    from osrlib.crawl.battle import _party_move_multiplier

    if _nobody_able_to_act(session) or _entangled_member(session) is not None:
        return 0
    return _scaled_feet(
        exploration.exploration_rate(session), _party_location._range_scale(session)
    ) * _party_move_multiplier(session)


def _group_can_pursue(session, group: EncounterGroup) -> bool:
    """Whether any of the group's living members can actually give chase.

    Pursuit is running: a group whose living members are all asleep, paralysed,
    petrified, or webbed in place has nobody able to follow, and the party's
    flight from it succeeds. So does a flight from a group whose running rate is
    0, such as a yellow mould, because it can't move at all.
    """
    from osrlib.crawl.battle import _group_run_rate

    return _group_run_rate(session, group) > 0 and any(
        not has_condition(combatant, Condition.DEAD) and not cannot_move(combatant)
        for combatant in (session.combatant(monster_id) for monster_id in group.monster_ids)
    )


def _group_pursues(session, group: EncounterGroup) -> bool:
    """Whether the group gives chase to a party that runs: the one test for a pursuer.

    A group pursues when it hasn't fled, isn't fleeing after a failed morale check, has a living member who is neither
    turned nor afraid, has a living member able to move, and has a morale score other than 2, its template's or a
    referee's ruling. The SRD says "A score of 2: Means the monster will not fight", so such a group doesn't chase,
    unless it has held two morale checks in the encounter (see `_held_twice`), because then it "will fight until
    killed".
    `_handle_evade` and `_pursuit_round` ask this, and so does the battle when the party retreats from it.
    """
    from osrlib.crawl.battle import _group_morale_score, _held_twice

    return _group_able_to_pursue(session, group) and (_group_morale_score(session, group) != 2 or _held_twice(group))


def _group_able_to_pursue(session, group: EncounterGroup) -> bool:
    """Whether the group could give chase, going only by what the players can see: `_group_pursues` without morale."""
    from osrlib.crawl.battle import _group_all_shaken

    return (
        not group.fled
        and not group.fleeing
        and not _group_all_shaken(session, group)
        and _group_can_pursue(session, group)
    )


def _start_flight(session, distances: dict[str, int], *, fled_through: Direction | None) -> list[Event]:
    """End the battle and resolve the party's retreat as a dungeon or wilderness evasion.

    The party retreats in formation or leaves the grid through an exit. In a dungeon, `distances` maps each group
    ID to its distance in feet from the nearest standing member in abstract combat or to the exit on the grid.
    [`EncounterState.fled_through`][osrlib.crawl.encounter.EncounterState.fled_through] records the exit direction
    `fled_through`, or `None`. The chase checks the door there, and a party that escapes leaves through it.

    Only willing pursuers that can keep pace give chase in a dungeon (see `_keeping_pace`). If none can, the
    party escapes. Otherwise play resumes in `encounter` mode with a
    [`PursuitState`][osrlib.crawl.encounter.PursuitState]. Each group still in the encounter starts at its
    distance in `distances`, and the nearest pursuer sets the gap. This check takes no random draw.

    On a hex, `_flight._run` ignores the gaps and exit direction. Even slower groups and groups still approaching
    can pursue. The party escapes automatically if nobody pursues. Otherwise it rolls for wilderness evasion
    and runs for up to a day on a failure.

    Returns:
        `battle.ended.fled` followed by any events from evasion, pursuit, or the end of the encounter.
    """
    state = session.encounter
    from osrlib.crawl import _tactical_monsters

    _tactical_monsters._close_battle(session, party_holds=False)
    if session.dungeon_state.location.kind == "wilderness":
        from osrlib.crawl import _flight

        # Whatever the monsters thought of the party before the fight, they chase it now. The fight is past surprise.
        session.mode = SessionMode.ENCOUNTER
        state.party_surprised = state.monsters_surprised = False
        ended = BattleEndedEvent(code="battle.ended.fled")
        return [ended, *_take_as_attack(session), *_flight._run(session)]
    state.fled_through = fled_through
    pursuers = _keeping_pace(session, state.groups)
    if not pursuers:
        return [
            BattleEndedEvent(code="battle.ended.fled"),
            EvasionEvent(code="encounter.evasion.succeeded"),
            *end_encounter(session, "evaded"),
        ]
    session.mode = SessionMode.ENCOUNTER
    state.evading = True
    # The party runs as one from here, so each group's distance becomes its distance from the nearest standing
    # member, and the chase measures from there.
    for group in state.groups:
        if not group.fled:
            group.distance_feet = distances[group.id]
    gap = min(distances[group.id] for group in pursuers)
    state.pursuit = PursuitState(gap_feet=gap, pursuer_ids=[group.id for group in pursuers])
    return [BattleEndedEvent(code="battle.ended.fled")]


def _keeping_pace(session, groups) -> list[EncounterGroup]:
    """The groups of `groups` that pursue the running party and run at least as fast as it does.

    This is the SRD's dungeon evasion rule, "Fleeing side faster: The evasion automatically succeeds, unless the
    fleeing side is forced to stop." and "Fleeing side not faster: A pursuit occurs.", applied to each group: a group
    pursues when `_group_pursues` says it can and will, and the party outruns it when `_party_run_rate` is more than
    the group's `_group_run_rate`. An empty list means the party gets away. `_handle_evade`, the battle's retreat, and
    every round of a chase through `_chase_pursuers` ask this, so the three can't disagree. A party forced to stop has
    the rate 0 and outruns nobody. The call draws nothing and changes nothing.
    """
    from osrlib.crawl.battle import _group_run_rate

    run = _party_run_rate(session)
    return [group for group in groups if _group_pursues(session, group) and _group_run_rate(session, group) >= run]


def _group_intelligent(session, group: EncounterGroup) -> bool:
    """Whether a group counts as intelligent for the distraction roll.

    A monster group reads its template's `intelligent` marker. When the
    template leaves it `None`, the treasure type stands in: the group counts
    as intelligent when its treasure entry lists letters. NPC adventuring
    parties count as intelligent whatever their treasure letters, because
    they are people.
    """
    combatant = session.combatant(group.monster_ids[0])
    if getattr(combatant, "definition", None) is not None:
        return True
    template = combatant.template
    if template.intelligent is not None:
        return template.intelligent
    return bool(template.treasure.letters)


def _restore_chase_distances(state: EncounterState) -> None:
    """Move every group of a chase saved without `pursuer_ids` to the saved gap, as the engine that wrote it assumed.

    That engine kept the gap in `PursuitState.gap_feet` alone and left each group at the encounter's starting
    distance. [`load_game`][osrlib.persistence.load_game] calls this, so the first command after the load, such as
    `EngageBattle`, a device use, or a read of the player view, measures from the gap. A chase this engine writes
    always records `pursuer_ids`, so the call changes nothing in its saves. It draws nothing.
    """
    pursuit = state.pursuit
    if pursuit is None or pursuit.pursuer_ids is not None:
        return
    for group in state.groups:
        if not group.fled:
            group.distance_feet = pursuit.gap_feet


def _chase_pursuers(session, pursuit: PursuitState) -> list[EncounterGroup]:
    """The groups that pursue the party this round of the chase.

    A group pursues when `_keeping_pace` counts it: it can and will pursue, and the party doesn't outrun it. A group
    that didn't pursue last round rejoins only within the escape limit, because the SRD's
    pursuit rules say that "Most monsters will stop pursuing if they lose sight of characters". A group that pursued
    last round keeps pursuing at any distance while it keeps pace.

    In a chase restored from a save without `pursuer_ids`, which `_restore_chase_distances` has already
    moved to the gap, every group that `_keeping_pace` counts pursues. The player view asks this once per build for
    `EncounterGroupView.pursuing`, so the view and the next round agree. The call draws nothing and changes nothing.
    """
    from osrlib.crawl.battle import FLEE_EXIT_FEET

    state = session.encounter
    pacing = _keeping_pace(session, state.groups)
    if pursuit.pursuer_ids is None:
        return pacing
    return [group for group in pacing if group.id in pursuit.pursuer_ids or group.distance_feet <= FLEE_EXIT_FEET]


def _run_chase_round(
    session, pursuers: list[EncounterGroup], *, at_door: bool = False, pursuers_at_door: bool = False
) -> None:
    """Move every group that hasn't fled by one round of the chase, measured from the party's new place.

    The party runs at `_party_run_rate`, and each pursuing group runs at its own `_group_run_rate`, so each pursuing
    group's distance grows by the party's rate and shrinks by the group's, down to 0. A group that doesn't pursue
    stands where it is, so its distance grows by the party's rate. With `at_door`, the party spends the round
    wedging the door it flees through or casting a spell on it, and doesn't run, so its rate is 0 for the round.
    With `pursuers_at_door`, every pursuer spends the round breaking a *hold portal* on that door, so each one stands
    where it is, as a group that doesn't pursue does. The call draws nothing.
    """
    from osrlib.crawl.battle import _group_run_rate

    run = 0 if at_door else _party_run_rate(session)
    pursuing = set() if pursuers_at_door else {group.id for group in pursuers}
    for group in session.encounter.groups:
        if group.fled:
            continue
        if group.id in pursuing:
            group.distance_feet = max(0, group.distance_feet + run - _group_run_rate(session, group))
        else:
            group.distance_feet += run


def _pursuit_round(session, *, dropped_kind: str | None = None, at_door: bool = False) -> list[Event]:
    """Run one pursuit round: distraction, the gap update, and the outcomes that end the chase.

    If nobody in the party is alive after the round's clock advance, the round
    ends there: nobody is running, so the function rolls no distraction die,
    doesn't update the gap, and starts no battle. If sunlight destroys the encounter's
    last monster at the round's end, the encounter ends in victory there,
    because the party hasn't escaped anyone. If no group still pursues the
    party and keeps pace with it, as `_chase_pursuers` decides, the party escapes
    at once, with no distraction roll and no exhaustion. That covers a chase in
    which the party now runs faster than every pursuer left in it. When the
    party fled through a door, `_door_check` reads it next, and a door that
    stops every pursuer ends the chase with `encounter.pursuit.blocked`, before
    any distraction roll. A held door that a pursuer breaks keeps every pursuer
    at the door for the round. Otherwise `_run_chase_round` moves every group,
    and the gap becomes the nearest pursuer's distance. With `at_door`, the
    party spends the round at the door it flees through: the door isn't read,
    and the party doesn't run.
    """
    from osrlib.crawl.session import ENCOUNTER_STREAM

    state = session.encounter
    pursuit = state.pursuit
    from osrlib.crawl import battle as battle_module

    pursuit.round += 1
    events = battle_module._round_passes(session)
    if session.encounter is None or not session.party.living_members():
        # The round ended the encounter, as when sunlight destroys the last pursuer, or left nobody alive.
        return events
    pursuers = _chase_pursuers(session, pursuit)
    pursuit.pursuer_ids = [group.id for group in pursuers]
    if not pursuers:
        # Nobody is left to give chase, because every pursuer is asleep, paralysed, afraid, otherwise out of the chase,
        # or slower than the party, so the party gets away at once. A chase that ends early doesn't exhaust the party.
        events.append(PursuitEvent(code="encounter.pursuit.escaped", round=pursuit.round, gap_feet=pursuit.gap_feet))
        events.extend(end_encounter(session, "escaped"))
        return events
    door_outcome = "open"
    if state.fled_through is not None and not at_door:
        door_outcome, door_events = _door_check(session, state.fled_through, pursuers)
        events.extend(door_events)
        if door_outcome == "blocked":
            # The door stops every pursuer, so the chase ends here, with no distraction roll and no exhaustion.
            events.append(
                PursuitEvent(code="encounter.pursuit.blocked", round=pursuit.round, gap_feet=pursuit.gap_feet)
            )
            events.extend(end_encounter(session, "escaped"))
            return events
    if dropped_kind is not None:
        matches = any(_group_intelligent(session, group) == (dropped_kind == "treasure") for group in pursuers)
        if matches:
            distraction_roll = session.streams.get(ENCOUNTER_STREAM).randbelow(6) + 1
            if distraction_roll <= 3:
                events.append(
                    PursuitEvent(code="encounter.pursuit.distracted", round=pursuit.round, gap_feet=pursuit.gap_feet)
                )
                events.extend(end_encounter(session, "escaped"))
                return events
    _run_chase_round(session, pursuers, at_door=at_door, pursuers_at_door=door_outcome == "broken")
    pursuit.gap_feet = min(group.distance_feet for group in pursuers)
    if pursuit.gap_feet <= 5:
        events.append(PursuitEvent(code="encounter.pursuit.caught", round=pursuit.round, gap_feet=pursuit.gap_feet))
        from osrlib.crawl import battle as battle_module

        # Only the pursuers that reached the party stand at 5'. Every other group stays as far behind as the chase
        # left it (see the adaptations register).
        for group in state.groups:
            group.distance_feet = max(5, group.distance_feet)
        state.pursuit = None
        # The battle is fought where the flight began, so the party no longer leaves by the door it named.
        state.fled_through = None
        events.extend(battle_module.start_battle(session))
        return events
    if pursuit.round >= PURSUIT_ROUND_CAP:
        events.extend(_attach_exhaustion(session))
        events.append(PursuitEvent(code="encounter.pursuit.escaped", round=pursuit.round, gap_feet=pursuit.gap_feet))
        events.extend(end_encounter(session, "escaped"))
        return events
    events.append(PursuitEvent(code="encounter.pursuit.round", round=pursuit.round, gap_feet=pursuit.gap_feet))
    return events


def _door_check(session, direction: Direction, pursuers: list[EncounterGroup]) -> tuple[str, list[Event]]:
    """Read the door the party fled through for one round of the chase, and return its outcome and events.

    The OSE SRD's Monsters and Doors rule says "Monsters that live in the dungeon can usually open doors (even stuck
    doors), unless they are blocked, magically closed, or wedged shut with spikes." The outcome is one of these:

    - `"blocked"`: the door stops every pursuer. A shut door does when it's wedged, when it's under a *wizard lock*
      and no pursuing group passes the lock, or when it's held by a *hold portal* and no pursuing group can break the
      hold.
    - `"broken"`: a pursuing group breaks the door's hold. The OSE SRD's *Hold Portal* page says "Creatures with at
      least 3 Hit Dice more than the caster can open the held portal with one round of effort", so every pursuer
      spends the round at the door, because they all stand behind it. The hold ends, the door opens, and a referee
      `DoorEvent` at `exploration.door.hold_broken` names the creature that broke it (see `_hold_breaker`). A player
      `DoorEvent` at `exploration.door.opened` follows it, with no `character_id`, because the player view shows the
      door open and no longer held from then on.
    - `"open"`: the door doesn't slow the pursuers. A plain or stuck shut door, or one whose *wizard lock* a pursuing
      group passes (see `_wizard_lock_passing_npc`), costs them nothing: they open it, and it stays open, with a
      player `DoorEvent` at `exploration.door.opened`, because the player view shows the door open from then on. An
      open door does nothing.

    A stuck door the pursuers open is freed for good under the ruleset's `forced_doors_stay_unstuck`, as one the party
    forces is. Whether a door sticks never changes the outcome.

    No player event names a pursuer or says why the door held or gave way. The call draws nothing. When the side the
    party fled through has no door, as when it left a tactical battle across open floor, the outcome is `"open"`
    with no event.
    """
    from osrlib.crawl import _doors
    from osrlib.crawl.dungeon import EdgeKind
    from osrlib.crawl.events import DoorEvent

    edge = _party_location._level(session).edge(_party_location._position(session), direction)
    if edge.kind is not EdgeKind.DOOR:
        return "open", []
    door = _doors._door_state(session, _party_location._position(session), direction)
    if door.open:
        return "open", []
    if door.wedged:
        return "blocked", []
    if (
        door.wizard_lock_level is not None
        and _wizard_lock_passing_npc(session, pursuers, door.wizard_lock_level) is None
    ):
        return "blocked", []
    x, y = _party_location._position(session)
    if _doors._held(session, door):
        breaker = _hold_breaker(session, pursuers, door.hold_caster_level or 1)
        if breaker is None:
            return "blocked", []
        stored = _doors._materialize_door(session, _party_location._position(session), direction)
        _doors._end_hold(stored)
        stored.open = True
        stored.opened_by_party = False
        _doors._work_loose(session, edge, stored)
        broken = DoorEvent(
            code="exploration.door.hold_broken",
            x=x,
            y=y,
            direction=direction.value,
            character_id=breaker.id,
            visibility=Visibility.REFEREE,
        )
        return "broken", [broken, DoorEvent(code="exploration.door.opened", x=x, y=y, direction=direction.value)]
    stored = _doors._materialize_door(session, _party_location._position(session), direction)
    stored.open = True
    stored.opened_by_party = False
    _doors._work_loose(session, edge, stored)
    return "open", [DoorEvent(code="exploration.door.opened", x=x, y=y, direction=direction.value)]


def _able_pursuers(session, pursuers: list[EncounterGroup]):
    """The living members of the pursuing groups who can move, group by group in the encounter's order."""
    for group in pursuers:
        for monster_id in group.monster_ids:
            combatant = session.combatant(monster_id)
            if not cannot_move(combatant):
                yield combatant


def _hold_breaker(session, pursuers: list[EncounterGroup], caster_level: int):
    """The first pursuer who can break a *hold portal* of a caster of `caster_level`, or None.

    The OSE SRD's *Hold Portal* page says "Creatures with at least 3 Hit Dice more than the caster can open the held
    portal with one round of effort." The count is [`effective_hd`][osrlib.core.combat.effective_hd]: a monster
    counts the Hit Dice it has left without the hit point bonus, so a 4+1 HD monster counts as 4, and an NPC
    adventurer counts its level. The creature must be a living pursuer able to move whose count is at least
    `caster_level` plus 3. The call reads only.
    """
    for combatant in _able_pursuers(session, pursuers):
        if _breaks_hold(combatant, caster_level):
            return combatant
    return None


def _breaks_hold(combatant, caster_level: int) -> bool:
    """Whether `combatant` has the Hit Dice to break a *hold portal* of a caster of `caster_level`.

    The test of `_hold_breaker` for one creature. A tactical battle's monster opening a door asks it of the one monster
    at the door.
    """
    return effective_hd(combatant) >= caster_level + 3


def _wizard_lock_passing_npc(session, pursuers: list[EncounterGroup], lock_level: int):
    """The first pursuing NPC adventurer who passes a *wizard lock* of a caster of `lock_level`, or None.

    The OSE SRD's *Wizard Lock* page says "Magic-using characters 3 or more levels higher than the caster of wizard
    lock may pass." As for the party's `_doors._wizard_lock_passer`, a magic-using character is one whose class casts
    arcane spells. The NPC must be a living pursuer able to move. A monster is never one, whatever its Hit Dice. The
    call reads only.
    """
    for combatant in _able_pursuers(session, pursuers):
        if _passes_wizard_lock(combatant, lock_level):
            return combatant
    return None


def _passes_wizard_lock(combatant, lock_level: int) -> bool:
    """Whether `combatant` is an NPC adventurer who passes a *wizard lock* of a caster of `lock_level`.

    The test of `_wizard_lock_passing_npc` for one creature. A tactical battle's monster opening a door asks it of the
    one monster at the door.
    """
    from osrlib.core.spells import caster_profile

    definition = getattr(combatant, "definition", None)
    if definition is None:
        return False
    profile = caster_profile(definition)
    return profile is not None and profile.kind == "arcane" and combatant.level >= lock_level + 3


def _attach_exhaustion(session) -> list[Event]:
    from osrlib.crawl import exploration

    events: list[Event] = []
    attached = False
    for member in session.party.living_members():
        if session.ledger.active_on(member.id, exploration.EXHAUSTED_KIND):
            continue
        _, attach_events = session.ledger.attach(
            exploration.EXHAUSTED_DEFINITION,
            member.id,
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
        )
        events.extend(attach_events)
        attached = True
    if attached:
        events.append(ExhaustionEvent(code="encounter.exhaustion.gained"))
    return events


# ---------------------------------------------------------------------- conclusion


def _drop_loot(session, state: EncounterState) -> list[Event]:
    """Add the slain combatants' treasure to the local pile and report what dropped.

    The drop pile is how the party picks it up. Routed monsters flee with theirs,
    and a group whose members routed or fled keeps its shared bundle.
    """
    from osrlib.crawl import _hauling
    from osrlib.crawl._party_location import _pile_site
    from osrlib.crawl.dungeon import DroppedItem, DropPile

    if _pile_site(session) is None:
        return []
    dropped: list[TreasureBundle] = []
    npc_spoils: list = []
    for group in state.groups:
        any_routed = group.fled or group.fleeing
        for monster_id in group.monster_ids:
            combatant = session.combatant(monster_id)
            if combatant is None:
                continue
            if has_condition(combatant, Condition.DEAD):
                bundle = group.member_treasure.pop(monster_id, None)
                if bundle is not None and not bundle.empty:
                    dropped.append(bundle)
                if getattr(combatant, "definition", None) is not None:
                    # A defeated NPC's kit and magic items are the loot: victory over
                    # an Expert party is where the campaign's magic items come from.
                    npc_spoils.append(combatant)
            elif has_condition(combatant, Condition.TURNED) or any_routed:
                any_routed = True
        if group.group_treasure is not None and not group.group_treasure.empty and not any_routed:
            living = [
                session.combatant(monster_id)
                for monster_id in group.monster_ids
                if session.combatant(monster_id) is not None
            ]
            all_defeated = all(has_condition(member, Condition.DEAD) for member in living)
            if all_defeated:
                dropped.append(group.group_treasure)
                group.group_treasure = None
    loot = DropPile()
    coins: list[Coins] = []
    for bundle in dropped:
        coins.append(bundle.coins)
        loot.valuables.extend(bundle.valuables)
        loot.magic_items.extend(bundle.magic_items)
    for npc in npc_spoils:
        inventory = npc.inventory
        for instance in inventory.all_instances():
            if hasattr(instance, "instance_id"):
                loot.magic_items.append(instance)
                continue
            existing = next((entry for entry in loot.items if entry.item_id == instance.template.id), None)
            if existing is None:
                loot.items.append(DroppedItem(item_id=instance.template.id, quantity=instance.quantity))
            else:
                existing.quantity += instance.quantity
        loot.valuables.extend(inventory.valuables)
        coins.append(
            Coins(**{denomination: getattr(inventory.purse, denomination) for denomination in _hauling._DENOMINATIONS})
        )
        inventory.items = []
        inventory.wielded = []
        inventory.rings = []
        inventory.valuables = []
        inventory.worn_armour = None
        inventory.shield = None
        purse = inventory.purse
        purse.pp = purse.gp = purse.ep = purse.sp = purse.cp = 0
    loot.coins = Coins(
        **{denomination: sum(getattr(lot, denomination) for lot in coins) for denomination in _hauling._DENOMINATIONS}
    )
    if not (loot.items or loot.valuables or loot.magic_items or loot.coins.total_coins):
        return []
    return [_hauling._place_loot(session, loot, code="encounter.loot.dropped")]


def end_encounter(session, outcome: str) -> list[Event]:
    """Close the open encounter: record defeats, drop loot, release effects, and advance the clock.

    You seldom call this yourself. The session calls it when the party wins a battle, evades,
    escapes a chase, or turns every monster, and outside a battle when the last monster that hasn't
    got away dies or runs off. When the party talks its way past or walks away, send
    [`EndEncounter`][osrlib.crawl.commands.EndEncounter] instead. That command calls this function,
    and the session records the command in the command log, so
    [`replay_game`][osrlib.persistence.replay_game] reproduces the close. The session doesn't
    record a direct call to this function, so a replay of the game stays in the encounter.

    An encounter must be open when you call it. If `session.encounter` is None, the function raises
    `ValueError` before it changes anything or draws from a random number stream. When it
    returns, `session.encounter` is None. If play was in `encounter`, `battle` or `tactical`, it
    resumes in `traveling` on the same hex or `exploring` in a dungeon.

    A battle on the encounter ends with it, so when it returns, `session.battle` is None too. The
    function emits no [`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent] for that battle.
    The [`EncounterEndedEvent`][osrlib.crawl.events.EncounterEndedEvent] reports the end of both.

    Every monster that ended slain or routed gets a
    [`MonsterDefeatedEvent`][osrlib.crawl.events.MonsterDefeatedEvent] and a record in
    `session.defeated_monsters` with its experience value. Routed covers four cases: a monster
    that fled, one that's still fleeing, one a cleric turned, and an afraid member of a group whose
    living members are all turned or afraid, because that group retreats as a whole. The rule is the
    same for every outcome, so a party that frightens a group and then evades gets the experience for
    it. Before it decides the outcomes, the function splits the turned and afraid members off any group
    that still has a living member who is neither, with a
    [`MonsterFledEvent`][osrlib.crawl.events.MonsterFledEvent] for each new group, as a battle round
    does, so those members are routed too. The function records a defeated NPC adventurer with the
    template id `npc:<class_id>`.

    Treasure carried by slain monsters joins the pile on the current dungeon cell or hex, which
    [`PlayerView.piles`][osrlib.crawl.views.PlayerView.piles] shows and
    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure] picks up. A slain NPC adventurer drops all
    its equipment, coins, and magic items too. A
    [`LootDroppedEvent`][osrlib.crawl.events.LootDroppedEvent] lists what went into the pile. When
    nothing drops, there's no `LootDroppedEvent`. Routed monsters take their treasure with them. Next,
    every effect still active on any of the encounter's monsters ends, because the encounter is
    over. That includes a slain troll's pending revival.

    For a keyed encounter, the area's monsters that are neither slain nor routed stay in
    [`DungeonState.keyed_groups`][osrlib.crawl.dungeon.DungeonState.keyed_groups] with the treasure
    they carry and the stance they had. A group the party fought is remembered as hostile, unless `outcome` is
    `"parley"`: the two sides came to terms, so the group is at least indifferent. The encounter opens with
    the group the next time the party walks into the area, unless it's indifferent or friendly. When
    none is left, the function marks the area resolved. A group that joined the encounter from a
    [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] isn't the area's, so it neither stays nor
    keeps the area unresolved. When `outcome` is `"evaded"` or `"escaped"` and the area isn't
    resolved, the party goes back to the cell it stepped in from,
    [`EncounterState.entered_from`][osrlib.crawl.encounter.EncounterState.entered_from], with a
    [`PartyMovedEvent`][osrlib.crawl.events.PartyMovedEvent] at the end of the returned events. The
    move takes no time and runs no arrival checks. A party with no such cell stays where it is. A room trap whose
    [`TrapSpec.trigger`][osrlib.crawl.dungeon.TrapSpec.trigger] is `"leave"` rolls before the move, and a spring that
    moves the party, leaves no one standing, or leaves the party unable to walk cancels it.

    When `outcome` is `"evaded"` or `"escaped"` and the party fled through a door, as
    [`EncounterState.fled_through`][osrlib.crawl.encounter.EncounterState.fled_through] records, the party goes to the
    cell beyond that door instead, keyed area or not. The leave trap rolls first, and then the party arrives as a
    [`MoveParty`][osrlib.crawl.commands.MoveParty] step there would: the reveal, the area entry, the cell's effects,
    the area's treasure and trap checks, and the area's own encounter, which can open at once and put the session
    back in `encounter` mode. The move adds no time.

    When [`Ruleset.xp_award_timing`][osrlib.core.ruleset.Ruleset.xp_award_timing] is
    `XpAwardTiming.IMMEDIATE`, the party gets the experience for the defeated monsters here, and
    the function clears `session.defeated_monsters`. Otherwise, the records stay until the party
    returns to town.

    An encounter costs at least one turn (60 rounds). When it closes, the clock advances in two
    steps:

    1. The clock moves to the start of a turn: the current round if it starts a turn, or else
       the start of the next turn.
    2. If that's less than 60 rounds after the encounter opened, the clock moves on to 60
       rounds after the opening round instead. That can be partway through a turn.

    Wandering-monster checks don't run during the encounter. The turn the encounter costs also
    covers any part of a turn the party had spent walking, so `session.odometer_thirds`
    resets to 0.

    Args:
        session (osrlib.crawl.session.GameSession): The running session, with `session.encounter` set.
        outcome: The outcome recorded on the
            [`EncounterEndedEvent`][osrlib.crawl.events.EncounterEndedEvent] and shown in its default
            message text. The session passes `"victory"`, `"evaded"`, `"escaped"`, or `"turned"`,
            and [`EndEncounter`][osrlib.crawl.commands.EndEncounter] passes `"parley"` or
            `"departed"`. osrlib doesn't check the value, so you can pass any label.

    Returns:
        A [`MonsterFledEvent`][osrlib.crawl.events.MonsterFledEvent] for each group split off, the
        [`MonsterDefeatedEvent`][osrlib.crawl.events.MonsterDefeatedEvent]s, the
        [`LootDroppedEvent`][osrlib.crawl.events.LootDroppedEvent] when anything drops, the events of
        effects ending, the experience award when the ruleset awards it immediately, the
        [`EncounterEndedEvent`][osrlib.crawl.events.EncounterEndedEvent], which names every creature the
        encounter held, and the events of the
        clock advance after it, and, for a party that got away from a keyed area, the events of its
        move back out. For a party that got away through a door, the events of its move beyond the door come last
        instead: the leave trap's, the `PartyMovedEvent`, and the arrival's, which can include the opening of the
        next area's encounter.

    Raises:
        ValueError: If no encounter is open on the session. The session is left as it was, with no
            draws taken and no time passed.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import EndEncounter, EnterDungeon, SessionMode, SpawnMonsters
        from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        rules = Ruleset()
        draw = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hild = create_character(
            name="Hild",
            class_id="fighter",
            alignment=Alignment.LAWFUL,
            ruleset=rules,
            stream=draw,
        ).character
        level = LevelSpec(
            number=1,
            width=2,
            height=1,
            entrance=(0, 0),
            edges={"1,0:west": Edge(kind=EdgeKind.OPEN)},
        )
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        town = TownSpec(name="Startingdale", travel_turns={"crypt": 1})
        adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,))
        session = GameSession.new(Party(members=[hild]), adventure, seed=7)
        session.execute(EnterDungeon(dungeon_id="crypt"))
        session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30))
        opened_at = session.clock.rounds

        # The party talks its way clear. The command runs end_encounter and is logged.
        result = session.execute(EndEncounter(outcome="parley"))
        assert [event.code for event in result.events] == ["encounter.ended"]
        assert result.events[0].outcome == "parley"
        assert session.encounter is None
        assert session.mode is SessionMode.EXPLORING
        assert session.clock.rounds == opened_at + 60  # a turn is 60 rounds, and an encounter costs at least one
        ```
    """
    from osrlib.core.clock import ROUNDS_PER_TURN
    from osrlib.crawl.battle import _split_off_shaken
    from osrlib.crawl.session import _take_defeats

    state = session.encounter
    if state is None:
        raise ValueError("no encounter is open on the session")
    # Turned or afraid members of a group that isn't wholly shaken break away before the outcomes are decided, so
    # they're routed however the encounter ends, a session restored from an older save included.
    events: list[Event] = _split_off_shaken(session)
    from osrlib.crawl import _tactical_monsters

    _tactical_monsters._close_battle(session, party_holds=outcome not in _GOT_AWAY)
    settled, standing = _settle_groups(session, state.groups)
    events.extend(settled)
    events.extend(_drop_loot(session, state))
    events.extend(_release_left_behind(session, state.groups))
    from osrlib.core.ruleset import XpAwardTiming

    if session.ruleset.xp_award_timing is XpAwardTiming.IMMEDIATE and session.defeated_monsters:
        # In immediate mode, the monster XP is divided and awarded at the end of
        # each encounter, and the defeated-monster records are cleared, because
        # no return award will use them.
        pool = sum(record.xp for record in _take_defeats(session))
        events.extend(session.award_immediate_xp(pool))
    events.append(EncounterEndedEvent(outcome=outcome, **_encounter_facts(state)))
    boundary = -(-session.clock.rounds // ROUNDS_PER_TURN) * ROUNDS_PER_TURN
    target = max(boundary, state.started_round + ROUNDS_PER_TURN)
    if target > session.clock.rounds:
        events.extend(session.advance_rounds(target - session.clock.rounds))
    if state.area_ref is not None:
        _record_keyed_survivors(session, state, standing, not standing, truce=outcome == "parley")
    session.encounter = None
    session.odometer_thirds = 0
    if session.mode in (SessionMode.ENCOUNTER, SessionMode.BATTLE, SessionMode.TACTICAL):
        session.mode = (
            SessionMode.TRAVELING if _party_location._location(session).kind == "wilderness" else SessionMode.EXPLORING
        )
    if outcome in _GOT_AWAY and state.fled_through is not None:
        events.extend(_leave_through_door(session, state.fled_through))
    elif (
        outcome in _GOT_AWAY
        and state.area_ref is not None
        and state.area_ref not in session.dungeon_state.resolved_encounters
    ):
        events.extend(_leave_keyed_area(session, state))
    return events


def _settle_groups(session, groups: list[EncounterGroup]) -> tuple[list[Event], set[str]]:
    """Record each slain or routed monster of these groups, and return the events and the ids of the rest."""
    from osrlib.crawl.battle import _group_all_shaken
    from osrlib.crawl.session import _record_defeat

    events: list[Event] = []
    standing: set[str] = set()
    for group in groups:
        # A group whose living members are all turned or afraid retreats as a whole, so each of them is routed, as
        # a member of a group that failed morale is (see the adaptations register).
        running = group.fled or group.fleeing or _group_all_shaken(session, group)
        for monster_id in group.monster_ids:
            combatant = session.combatant(monster_id)
            monster_outcome = None
            if has_condition(combatant, Condition.DEAD):
                monster_outcome = "slain"
            elif has_condition(combatant, Condition.TURNED) or running:
                monster_outcome = "routed"
            if monster_outcome is None:
                standing.add(monster_id)
                continue
            template_id = _creature_template_id(combatant)
            if getattr(combatant, "definition", None) is not None:
                # A defeated NPC adventurer is worth the XP of a monster with Hit Dice
                # equal to its level, recorded under `npc:<class_id>` (see the
                # adaptations register).
                from osrlib.core.npc import npc_defeat_xp

                xp = npc_defeat_xp(combatant.level)
            else:
                xp = combatant.template.xp
            record = DefeatedMonsterRecord(
                monster_id=combatant.id,
                template_id=template_id,
                outcome=monster_outcome,
                xp=xp,
            )
            _record_defeat(session, record)
            events.append(
                MonsterDefeatedEvent(
                    monster_id=combatant.id,
                    template_id=template_id,
                    outcome=monster_outcome,
                    xp=xp,
                    family_id=_group_kind(session, group)[0],
                    group_id=group.id,
                    **_group_fields(session, group, "group_"),
                )
            )
    return events, standing


_GOT_AWAY = frozenset({"evaded", "escaped"})
"""The outcomes of an encounter that the party ended by running from the monsters."""


def _record_keyed_survivors(
    session, state: EncounterState, standing: set[str], all_defeated: bool, *, truce: bool = False
) -> None:
    """Keep the keyed area's monsters still standing in `DungeonState.keyed_groups`, or resolve the area.

    Only the monsters the record listed when the encounter opened are the area's, so a group that a referee's
    `SpawnMonsters` added doesn't stay in the area and doesn't keep it unresolved. Each surviving group keeps its
    order, the treasure its survivors carry, and the group's bundle, and the record notes the round the encounter
    ended for the survivors' natural healing, and the stance the area remembers. With `truce`, the two sides came to
    terms, so the group is at least indifferent, even after a fight. An encounter saved by osrlib 2.16.0 or earlier has
    no record, so the area is resolved only when every monster in the encounter is defeated, as in that release.
    """
    from osrlib.crawl.dungeon import KeyedGroupState

    dungeon_state = session.dungeon_state
    area_ref = state.area_ref
    if _party_area_ref(session) == area_ref:
        # The check for the area has run for this stay, an encounter restored from an older save included.
        from osrlib.crawl import _arrival

        _arrival._set_entry_checked(session, _party_area(session), met=True)
    record = dungeon_state.keyed_groups.get(area_ref)
    if record is None:
        if all_defeated and area_ref not in dungeon_state.resolved_encounters:
            dungeon_state.resolved_encounters.append(area_ref)
        return
    stance = ReactionResult(state.stance) if state.stance is not None else None
    if truce:
        if stance not in _CALM_STANCES:
            stance = ReactionResult.INDIFFERENT
    elif state.fought and stance is not ReactionResult.ATTACKS:
        # A fight makes the survivors hostile, whatever stance the party attacked them in.
        stance = ReactionResult.HOSTILE
    # A group keeps the line its monsters came from. Groups only split, never merge, so its monsters share one line.
    ours = {monster_id: kept.line for kept in record for monster_id in kept.monster_ids}
    kept_groups = []
    for group in state.groups:
        survivors = [monster_id for monster_id in group.monster_ids if monster_id in ours and monster_id in standing]
        if not survivors:
            continue
        kept_groups.append(
            KeyedGroupState(
                monster_ids=survivors,
                member_treasure={
                    monster_id: group.member_treasure[monster_id]
                    for monster_id in survivors
                    if monster_id in group.member_treasure
                },
                group_treasure=group.group_treasure,
                ended_round=session.clock.rounds,
                line=ours[survivors[0]],
                stance=stance,
            )
        )
    if kept_groups:
        dungeon_state.keyed_groups[area_ref] = kept_groups
        return
    del dungeon_state.keyed_groups[area_ref]
    if area_ref not in dungeon_state.resolved_encounters:
        dungeon_state.resolved_encounters.append(area_ref)


def _abandon_encounter(session) -> list[Event]:
    """Close the open encounter and its battle when the party has fallen, with none of the rewards of a victory.

    No experience is recorded, nothing drops, and no time passes, because no member stands to earn, take, or spend
    any of it. The monsters' effects end, as they do with every encounter, so a troll stops regenerating once the
    party is gone. A keyed area keeps its monsters that are neither slain nor routed, with their treasure and the
    round, as `end_encounter` keeps them, so a referee who resumes play finds the same monsters there. The function
    returns the events of the effects ending. With no encounter open, it closes the battle, if any, and returns no
    events.
    """
    from osrlib.crawl import _tactical_monsters
    from osrlib.crawl.battle import _group_all_shaken

    _tactical_monsters._close_battle(session, party_holds=False)
    state = session.encounter
    if state is None:
        return []
    standing: set[str] = set()
    for group in state.groups:
        running = group.fled or group.fleeing or _group_all_shaken(session, group)
        for monster_id in group.monster_ids:
            combatant = session.combatant(monster_id)
            if combatant is None or running:
                continue
            if not has_condition(combatant, Condition.DEAD) and not has_condition(combatant, Condition.TURNED):
                standing.add(monster_id)
    events: list[Event] = []
    events.extend(_release_left_behind(session, state.groups))
    if state.area_ref is not None:
        _record_keyed_survivors(session, state, standing, all_defeated=False)
    session.encounter = None
    return events


def _release_left_behind(session, groups: list[EncounterGroup]) -> list[Event]:
    """End effects on these groups' creatures and on the encounter's wilderness site, returning the referee's events.

    The creatures leave play with the encounter, so their effects end. The players don't watch that happen: the
    creatures are dead, gone, or left behind, and an effect's end could show them a condition they never saw, such as
    the invisibility of a creature in a group the members couldn't see (#602). So every event the release reports is the
    referee's. The call takes no draw.
    """
    events: list[Event] = []
    targets = [monster_id for group in groups for monster_id in group.monster_ids]
    if session.dungeon_state.location.kind == "wilderness":
        site = _party_location._effect_site(session)
        if site is not None:
            targets.append(site)
    for target in targets:
        for effect in list(session.ledger.active_on(target)):
            for event in session.ledger.release(effect.effect_id, session.registry()):
                events.append(event.model_copy(update={"visibility": Visibility.REFEREE}))
    return events


def _party_area(session):
    """The area the party stands in, or None in a corridor or outside a dungeon."""
    from osrlib.crawl._party_location import _level, _position

    if session.dungeon_state.location.kind != "dungeon":
        return None
    return _level(session).area_at(_position(session))


def _party_area_ref(session) -> str | None:
    """The area reference of the area the party stands in, or None in a corridor or outside a dungeon."""
    from osrlib.crawl._party_location import _area_ref, _level, _position

    if session.dungeon_state.location.kind != "dungeon":
        return None
    area = _level(session).area_at(_position(session))
    return None if area is None else _area_ref(session, area.id)


def _way_back(session, state: EncounterState):
    """The cell a party that gets away by no door goes back to, as far as the party knows, or None when it stays put.

    It's the cell the party stepped in from, while the party still stands in the encounter's area, next to that cell,
    and the cell is outside the area. It doesn't read whether the edge between them is still passable or whether a
    trap springs as the party leaves, so `_leave_keyed_area` checks those. `EncounterView.evade_returns_to` shows it.
    """
    from osrlib.crawl._party_location import _level
    from osrlib.crawl.dungeon import Direction, step

    location = session.dungeon_state.location
    target = state.entered_from
    if target is None or _party_area_ref(session) != state.area_ref:
        return None
    level = _level(session)
    if not level.in_bounds(target) or level.area_at(target) is level.area_at(location.position):
        return None
    return target if any(step(location.position, side) == target for side in Direction) else None


def _leave_keyed_area(session, state: EncounterState) -> list[Event]:
    """Move a party that got away from a keyed area's monsters back to the cell it stepped in from.

    The party goes back only while it still stands in the area, the cell it came from is next to it and outside
    the area, and the edge between them is still open, so a party that arrived by a stair, a passage, or a slide
    stays where it is. A trap of the area that springs when the party leaves rolls first, and the party stays where
    the trap left it when the trap moved it, left no one standing, or left the party unable to walk. The move reports
    a `PartyMovedEvent` and the area entry of the cell it lands on, doors left behind swing shut, and nothing else
    runs: no time passes, and no trap, treasure roll, or encounter checks for the cell it lands on. The party faces
    the way it went.
    """
    from osrlib.crawl._arrival import _boundary_events, _swing_shut
    from osrlib.crawl._movement import _step_passable
    from osrlib.crawl.dungeon import Direction, PartyLocation, step
    from osrlib.crawl.events import PartyMovedEvent

    target = _way_back(session, state)
    if target is None:
        return []
    location = session.dungeon_state.location
    old_area = _party_area(session)
    direction = next(side for side in Direction if step(location.position, side) == target)
    if not _step_passable(session, direction):
        return []
    from osrlib.crawl import _arrival

    leave_events, cancelled = _arrival._leave_trap_check(session, location.dungeon_id, location.level_number, target)
    if cancelled:
        return leave_events
    session.dungeon_state.location = PartyLocation(
        kind="dungeon",
        dungeon_id=location.dungeon_id,
        level_number=location.level_number,
        position=target,
        facing=direction,
    )
    _arrival._set_entry_checked(session, _party_area(session), opens=False)
    events: list[Event] = [
        *leave_events,
        PartyMovedEvent(code="exploration.party.moved", x=target[0], y=target[1], facing=direction.value),
    ]
    events.extend(_boundary_events(session, old_area, target))
    events.extend(_swing_shut(session.dungeon_state))
    return events


def _leave_through_door(session, direction: Direction) -> list[Event]:
    """Move a party that got away through a door to the cell beyond it, as a step there would.

    A trap of the area that springs when the party leaves rolls first, and the party stays where the trap left it
    when the trap moved it, left no one standing, or left the party unable to walk. The party then stands on the cell
    beyond the door, facing away from it, and its arrival runs what a `MoveParty` step into that cell runs, from
    `_movement._arrive`: the reveal, the area entry, doors swinging shut, the cell's effects, the area's treasure and
    trap checks, and the area's own encounter, which can open at once. The door stays as the flight left it, because
    the party passed it before it shut. The step adds no time, because the encounter's turn covers it.
    """
    from osrlib.crawl import _arrival, _movement
    from osrlib.crawl.dungeon import PartyLocation, step
    from osrlib.crawl.events import PartyMovedEvent

    location = session.dungeon_state.location
    if location.kind != "dungeon":
        return []
    position = location.position
    target = step(position, direction)
    level = session.adventure.dungeon(location.dungeon_id).level(location.level_number)
    if not level.in_bounds(target):
        return []
    leave_events, cancelled = _arrival._leave_trap_check(session, location.dungeon_id, location.level_number, target)
    if cancelled:
        return leave_events
    old_area = level.area_at(position)
    session.dungeon_state.location = PartyLocation(
        kind="dungeon",
        dungeon_id=location.dungeon_id,
        level_number=location.level_number,
        position=target,
        facing=direction,
    )
    events: list[Event] = [
        *leave_events,
        PartyMovedEvent(code="exploration.party.moved", x=target[0], y=target[1], facing=direction.value),
    ]
    events.extend(_movement._arrive(session, position, old_area))
    return events


_HANDLERS = {
    Approach: _handle_approach,
    PartWays: _handle_part_ways,
    Parley: _handle_parley,
    Evade: _handle_evade,
    EngageBattle: _handle_engage_battle,
    Wait: _handle_wait,
    TurnUndead: _handle_turn_undead,
}
"""The encounter commands this module handles, keyed by command class.

[`GameSession`][osrlib.crawl.session.GameSession] merges this map into its private handler table
the first time it dispatches a command, alongside the exploration, battle, and referee maps. There's
no registration point here: the only documented way to run a command is
[`GameSession.execute`][osrlib.crawl.session.GameSession.execute], which picks the handler, checks that
the command is legal in the current mode, and does the bookkeeping for the command log, the listeners, and
the up-front validation that a handler alone would skip.

Each value takes `(session, command)` and returns a `(rejections, events)` pair.
[`DropItems`][osrlib.crawl.commands.DropItems] isn't among them even though it works during an
encounter: [`osrlib.crawl.exploration`][osrlib.crawl.exploration] handles that command and forwards it
here when an encounter is open.
"""

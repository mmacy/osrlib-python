"""Run a battle: the state and rules both combat modes share, and the round of an abstract battle.

A battle follows an encounter from [`osrlib.crawl.encounter`][osrlib.crawl.encounter] when a fight
starts. The game opens a battle when monsters attack, when pursuers catch the party in a dungeon,
or when the party executes [`EngageBattle`][osrlib.crawl.commands.EngageBattle]. Don't call
[`start_battle`][osrlib.crawl.battle.start_battle] in normal play. To start a fight, execute
`EngageBattle`. In either combat mode, `session.battle` then contains a
[`BattleState`][osrlib.crawl.battle.BattleState], and the rules here resolve every blow, saving
throw, spell, morale check, and ending.

[`Ruleset.combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] selects how combat runs:

- `"abstract"` (default) resolves combat without a map, in the style of *The Bard's Tale* and
  *Wizardry*: the session tracks party ranks and monster-group distances in feet in `battle` mode
  ([`SessionMode.BATTLE`][osrlib.crawl.commands.SessionMode.BATTLE]), and a registered
  [`ActionPolicy`][osrlib.crawl.battle.ActionPolicy] can choose monster actions.
- `"tactical"` runs combat on a 5-foot square grid in the style of SSI's Gold Box games.
  The session enters `tactical` mode, [`BattleState.grid`][osrlib.crawl.battle.BattleState.grid]
  stores the [`TacticalBattle`][osrlib.crawl.tactical.TacticalBattle], and rounds advance via
  [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound],
  [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant],
  [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction], and
  [`EndTacticalTurn`][osrlib.crawl.commands.EndTacticalTurn]. Grid models, battlefield derivation,
  and player previews live in [`osrlib.crawl.tactical`][osrlib.crawl.tactical]. Registered
  `ActionPolicy` callbacks are ignored on the grid. See
  [Tactical combat](https://mmacy.github.io/osrlib-python/guides/tactical-combat/).

On a wilderness hex, an abstract battle triples movement rates and missile and spell ranges.
Distances stay in feet. Areas and the 5-foot reach of melee and touch spells stay the same.

Under `"tactical"`, a battle on a hex starts as an abstract battle in `battle` mode, unless a group that
will fight is already within 120 feet of a member. Until then, a move to close stops 120 feet from such
a group. Once one is that near, the same battle moves to an open grid in `tactical` mode, with the
rates and ranges of a dungeon, and stays there until it ends. Check the session's mode after every
command in a battle.

The rest of this description is the abstract battle's. Each round of an abstract battle is one
[`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] command, with
one [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] for each living party member who
can act. A declaration's
[`action`][osrlib.crawl.commands.BattleDeclaration.action] is `attack`, `cast`, `turn_undead`,
`move`, `use_item`, `give_item`, `wake`, `ready_item`, `hide`, or `hold`.

The battle reference uses these terms:

- **Marching order** is the order of the party's members, front first, as
  [`Party.members`][osrlib.crawl.party.Party.members] lists them.
  [`ReorderParty`][osrlib.crawl.commands.ReorderParty] changes it outside a fight.
- **Distance** in an abstract battle is measured from the **party line**, in the style of The
  Bard's Tale: each monster group has a distance in feet from that line, the place where the party
  stood when the encounter opened. Each member has an **advance**, their place in feet forward of that
  line, in [`BattleState.advance_feet`][osrlib.crawl.battle.BattleState.advance_feet]. When every
  member the monsters can see has fallen back behind the line, the line moves back to the foremost
  of them, as `advance_feet` describes. A member's
  distance to a group is the group's distance minus the member's advance, and
  [`member_distance_feet`][osrlib.crawl.battle.member_distance_feet] works it out. A member and a
  group can fight in melee at [`MELEE_RANGE_FEET`][osrlib.crawl.battle.MELEE_RANGE_FEET] or less.
- **Ranks** are the rows the party fights in. The ranks toward a group are the living members
  sorted by their distance to it, nearest first. Members at the same distance stand in the order
  they got there, then in marching order. Only the members of the **front rank** toward a group
  who stand within 5' of it can fight it in melee, and
  [`group_front_rank`][osrlib.crawl.battle.group_front_rank] lists them. Under the
  [`Ruleset`][osrlib.core.ruleset.Ruleset] option `formation_width_limit`, which is on by
  default, the party stands three abreast on a wilderness hex. In a dungeon the width is the space divided by
  [`FIGHTER_FRONTAGE_FEET`][osrlib.crawl.battle.FIGHTER_FRONTAGE_FEET]. That's two members side by
  side in a ten-foot corridor, and in a room, as many as the room's shorter side allows. With the
  option off, every member at the same distance stands in one rank. A party that chose its
  [`Party.columns`][osrlib.crawl.party.Party.columns] stands no wider than that, wherever the
  space allows more.
- The **monsters' front rank** in each group is its first living monsters in the group's order, up to
  the formation width. Party members can strike this rank in every group. In a dungeon it also
  determines which enemies can strike back. A sleeping monster there keeps its place.
- On a hex, enemies able to attack share places to strike the party in encounter order. Count the
  members in the row facing the group and add four. Five enemies can reach a member who closes
  alone. The party can strike every enemy with a place as well as each group's front rank.
  With `formation_width_limit` off, every living monster is in its group's front rank and
  there's no limit on how many enemies can strike.
- The **formation** is the party moving as one body. A `fighting_withdrawal` or a `retreat` that
  every declarer makes is a formation move. Every other move is the declaring member's alone. A confused
  declarer who doesn't make the round's confusion save doesn't count, and goes with the formation.
- A **declarer** is a party member who has to declare an action this round. Every living member
  who can act is one, and
  [`EncounterView.declarers`][osrlib.crawl.views.EncounterView.declarers] lists them.
- **Surprise** gives one side a free round, a round in which the other side doesn't act. The
  session rolls for surprise when the encounter opens.
- A group's **morale score** is a number from 2 to 12, the `morale` field of the monster's
  template. When the OSE SRD calls for a morale check, the session rolls 2d6 against it. On a
  roll over the score, the group fails its morale check and flees. A group with a score of 2
  never fights.
- A **concentration spell** lasts only while its caster keeps concentrating on it.
- A declaration **fizzles** when it fails and has no effect. That happens when the session checks
  it again just before it resolves, and it no longer passes. A fizzled cast still loses its spell,
  as a disrupted one does.
- A **pursuit** can follow a retreat. A dungeon chase runs in rounds. Read
  [`EncounterState.pursuit`][osrlib.crawl.encounter.EncounterState.pursuit] for the gap.
  On a hex, each failed evasion costs a day. Read
  [`EncounterState.flight`][osrlib.crawl.encounter.EncounterState.flight] for the days spent running and
  whether the pursuers caught up.
- A **draw** is one random number taken from a **stream**, one of the session's named sequences
  of random numbers ([`RngStreams`][osrlib.core.rng.RngStreams]). Because the streams are
  separate, one part of the game never changes the dice another part gets.
- The **effects ledger** ([`EffectsLedger`][osrlib.core.effects.EffectsLedger]) is the session's
  record of timed effects, like a spell's, and the conditions they put on creatures.

Several of these rules are adaptations, places where osrlib commits to one reading of a rule the
OSE SRD leaves open. Measuring each group's distance, and each member's advance, from one party
line is one. The
[adaptations register](https://mmacy.github.io/osrlib-python/adaptations/) lists each one.

The referee can use [`EndEncounter`][osrlib.crawl.commands.EndEncounter] to close both the battle and
the encounter. In that case, [`EncounterEndedEvent`][osrlib.crawl.events.EncounterEndedEvent] marks both
endings and the session skips [`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent]. Moving to the
grid continues the same battle.

Otherwise, a battle ends in one of three ways.

- Every party member is dead or turned to stone. The battle and the encounter close, and the
  session moves to `game_over`.
- Every monster group is dead or has fled out of the fight. The battle ends in victory, and
  [`end_encounter`][osrlib.crawl.encounter.end_encounter] closes the encounter.
- The party retreats in formation, or at least one member crosses a grid exit and nobody who can
  move remains on the field. If the party gets away, the encounter closes. A chase can return play to `encounter`.
  On a hex, the same command can resolve a full day of flight. Even after capture the party can
  try [`Parley`][osrlib.crawl.commands.Parley] before battle resumes.

You follow the battle through events from [`osrlib.crawl.events`][osrlib.crawl.events]:

- [`BattleStartedEvent`][osrlib.crawl.events.BattleStartedEvent] when the battle opens, with every
  member's advance and each group's distance and members. An abstract battle opens with a
  [`PartyRanksChangedEvent`][osrlib.crawl.events.PartyRanksChangedEvent] for the opening ranks.
- [`BattlefieldSetEvent`][osrlib.crawl.events.BattlefieldSetEvent] when the grid opens, even after
  several abstract rounds.
- [`BattleRoundEvent`][osrlib.crawl.events.BattleRoundEvent] at the start of each `ResolveBattleRound`.
- [`TacticalRoundEvent`][osrlib.crawl.events.TacticalRoundEvent] with `tactical.round.opened` when a grid
  round starts and `tactical.round.ended` when it finishes. A battle can end mid-round.
- [`SpellDeclaredEvent`][osrlib.crawl.events.SpellDeclaredEvent] for each spell declared that
  round.
- [`MemberMovedEvent`][osrlib.crawl.events.MemberMovedEvent] when a member closes on a group or
  falls back by themselves.
- [`MemberWithdrewEvent`][osrlib.crawl.events.MemberWithdrewEvent] when a member who falls back
  alone trades places in the marching order with the member they named.
- [`HideAttemptedEvent`][osrlib.crawl.events.HideAttemptedEvent] when a thief tries to hide in
  shadows. It doesn't say whether the thief was noticed.
- [`GroupMovedEvent`][osrlib.crawl.events.GroupMovedEvent] when a group's distance from the party
  line changes.
- [`PartyLineMovedEvent`][osrlib.crawl.events.PartyLineMovedEvent] when the party line moves back,
  which changes every advance and every group's distance by the same amount.
- `PartyRanksChangedEvent` when the party's ranks or a group's front rank change without a move,
  as when a member dies, right after the events of the step that changed them.
- [`MonsterFledEvent`][osrlib.crawl.events.MonsterFledEvent] when a group fails its morale check
  and flees, and when the turned and afraid members of a group split off as a new group and flee.
- [`MonsterEscapedEvent`][osrlib.crawl.events.MonsterEscapedEvent] when a running group gets away
  and leaves the battle, right after the `GroupMovedEvent` that takes it past
  [`FLEE_EXIT_FEET`][osrlib.crawl.battle.FLEE_EXIT_FEET] times the battle's range scale.
  A group with a morale score of 2 gets away as it enters the battle, so its `MonsterEscapedEvent` comes right after its
  `MonsterFledEvent`. A group whose living members are all turned or afraid, and which stands
  past that limit without a move of its own when the battle ends, gets away as the battle
  ends, so its `MonsterEscapedEvent` comes right before the `BattleEndedEvent`.
- [`MonstersLeftBehindEvent`][osrlib.crawl.events.MonstersLeftBehindEvent] for helpless members a
  fleeing group leaves behind.
- `BattleEndedEvent` with victory, defeat, or flight.
  When an escape leaves no group fighting, the `BattleEndedEvent` comes after the
  `MonsterEscapedEvent`.

Between them come the events of the rule functions in [`osrlib.core`][osrlib.core]: attacks,
damage, saving throws, initiative, and morale.

A round follows the OSE SRD's combat sequence:

1. The party declares. Before anything happens, the session works out where each member's declared
   move would put them, and judges every declaration against those places. A member who closes and
   attacks in the same declaration is judged at the distance the close leaves them. If any
   declaration fails, the session refuses the whole round, and nothing changes.
2. The spells being cast are announced, and NPC adventurers choose their actions.
3. Initiative decides which side acts first. A monster group whose stat block fixes its initiative
   takes its turn apart from the side's roll: a pit viper's group before the party and the other
   monsters, and a zombie's group after them.
4. On the party's turn, the session resolves movement, then missile attacks, then magic, then
   melee. In the movement step, the members who fall back alone move first and the members who
   close move next, each in marching order. A fighting withdrawal or a retreat that every declarer
   makes moves the whole formation instead, by moving the groups back. The members who declared
   `hide` then hide, in marching order. Each missile attack and each
   spell is measured from where its member stands after the movement step. A melee attack resolves
   only if the member is within 5' of the group and in its front rank when the attack comes up,
   or if the group is running and the member was within 5' of it when the round was accepted. A
   back-stab from hiding needs no place in the front rank.
5. On the monsters' turn, the session checks each group's morale, then resolves the actions each
   group's policy chose, in order. A group that closes stops within 5' of the nearest member it can
   see, or 120' from them before a battle on a hex moves to the grid. Once within 5', its monsters
   can attack in the same round. A monster's melee attack resolves only when
   the monster has a place to strike, and only against a member in the party's front
   rank toward the group who stands within 5' of it.
6. An attack with a weapon that has the `slow` quality comes last, after both sides have acted. So does a
   staff's strike for a charge, because a staff is slow.

Every rule is a function in
[`osrlib.core.combat`][osrlib.core.combat] or [`osrlib.core.spells`][osrlib.core.spells], like
[`roll_initiative`][osrlib.core.combat.roll_initiative],
[`resolve_attack`][osrlib.core.combat.resolve_attack], and
[`cast_spell`][osrlib.core.spells.cast_spell]. To resolve one rule without a session, call those
functions directly, as
[Using the rules without a session](https://mmacy.github.io/osrlib-python/guides/rules-without-a-session/)
shows.

Each member moves by themselves. A member can close on a group and attack it in the same round,
and can fall back alone with a fighting withdrawal or a retreat, as
[`BattleDeclaration.move`][osrlib.crawl.commands.BattleDeclaration.move] describes. A group closes
until it's within reach of the nearest member it can see, so the members in front keep the
monsters off the members behind them. To check a round's declarations before you send them, call
[`preview_battle_round`][osrlib.crawl.battle.preview_battle_round]. To draw the battle and offer
each member their choices, read the player view's
[`EncounterView`][osrlib.crawl.views.EncounterView]: each member's advance, each group's distance
from each member, who can reach each group in melee, and which groups each member can see. Two
members reach each other when their advances differ by 5' or less. A member has to reach another to
hand them an item, to give them a potion to drink, or to touch them with a staff of healing or a
touch spell. A touch on a monster follows the rule for melee: the member has to stand in the party's
front rank toward the monster's group. The monster must be in its group's front rank or have
a place to strike the party on a hex.

During a round, the session also applies these rules without a command for them:

- A caster who declared a spell loses it if an attack hits them, or they fail a saving throw,
  between initiative and their turn to act.
- A declared melee attack that can't resolve when it comes up fizzles with a
  [`DeclarationFizzledEvent`][osrlib.core.events.DeclarationFizzledEvent] at
  `battle.melee.fizzled`. That happens when its group has no living monster left to strike, or when
  the member stands out of reach or out of the group's front rank.
- A declared shot, thrown weapon, or thrown flask whose group has nobody left to hit when it comes
  up, or now stands beyond the weapon's long range, fizzles with a `DeclarationFizzledEvent` at
  `battle.missile.fizzled`. So does a shot that has no unit of ammunition left to fire when it comes up. The member
  spends no ammunition and keeps the flask.
- Each monster group checks morale when the OSE SRD calls for it. The calls are by side, the first
  death on the monsters' side and half of it incapacitated, and the side is every group in the
  encounter. When one holds, each group checks once for it with its own morale score.
- The game skips a `melee` by any monster without a place to strike, whatever the group's policy
  chose. A confused monster needs a place too. Any monster or NPC adventurer of the group can breathe,
  gaze, shoot, cast, or drink a potion, as the party's back ranks can shoot and cast. A monster shoots
  with a ranged routine, such as a giant's boulder, at a member of the first row toward its group.
- A monster or NPC adventurer that can't act when its action comes up doesn't act, whatever its
  policy chose. That happens to an NPC adventurer put to sleep after the NPCs chose their actions
  at the start of the round.
- When a monster's attack hits, the session applies the effects the attack lists: paralysis,
  poison, mummy rot, energy drain, petrification, and the spitting cobra's blindness. Each effect
  gets the saving throw the OSE SRD gives for it, if any. The adaptations register lists the
  effects the session leaves to the referee. When a hit has one of those, a referee-visibility
  [`HitEffectDueEvent`][osrlib.crawl.events.HitEffectDueEvent] names the monster, the target, and
  the effect's tag, so the referee knows that a ruling is due.
- A petrifying gaze, like the basilisk's or the medusa's, reaches each member in the gazer's
  group's front rank who stands within 5' of it, once a round. The gaze takes no attack roll.
  [`resolve_gaze`][osrlib.core.combat.resolve_gaze] skips a member who is averting their eyes,
  is blind, or is incapacitated. A member can avert their eyes, or fight by watching a mirror,
  through
  [`BattleDeclaration.gaze_defense`][osrlib.crawl.commands.BattleDeclaration.gaze_defense]. The
  session then applies that choice's penalties to the member's attack rolls that round.
- When basilisks surprise the party within 30 feet and aren't friendly, front-rank members meet
  the group's gaze once. The basilisks don't gaze again in the monsters' free round that follows.
- Turned undead and afraid monsters attack no one. When a cleric turns only some of a group, or a
  fear effect frightens only some of it, the turned and afraid monsters split off as a new group
  and flee. The rest fight on.
- A thief who hides is hiding until the attempt ends. The monsters pass over a thief whose hide in
  shadows roll passed while they can pick another member, and the thief can back-stab from hiding, as
  [`BattleDeclaration.back_stab`][osrlib.crawl.commands.BattleDeclaration.back_stab] describes.
- A member's invisibility ends when the member attacks, throws, turns undead, or uses an item for an
  attack or a cast: a spell read from a scroll, a protection scroll's circle, or a rod's, staff's, or
  wand's power, whether the session resolves it or leaves it to the referee. A use where nothing happens,
  a treasure map, a cursed scroll, a potion, and a sword's light leave it.
  [`cast_spell`][osrlib.core.spells.cast_spell] ends it when the member casts. A monster's or an NPC
  adventurer's invisibility ends the same way, when it attacks, breathes, joins a curse, or casts. An
  attack ends it once the whole action has resolved, so every swing, routine, and shot of the action is
  made unseen, for a member as for a monster.
- Each attack on a target protected by *mirror image* removes one image instead, and no attack
  roll is made.
- A scroll of protection keeps some monsters from attacking the party in melee. Its protection
  ends when a party member attacks in melee a monster that it keeps out. The session applies it,
  and *protection from evil*'s melee ban, to every `melee` a policy chooses, so a policy of your
  own can't get past either one.
- A caster maintains one concentration spell at a time. Its effects end when the caster declares
  anything other than `cast` or `hold`, when the caster's next spell is disrupted or fizzles, or
  when the caster casts another concentration spell. A `turn_undead` declaration ends them even
  when the turning doesn't resolve.
- The session picks the targets of a party member's area spell without a roll. The area fills
  with the target group's living members in the order they were spawned, as many as the area's
  size and the rank width allow. Under the `Ruleset` option `aoe_friendly_fire`, which is on by
  default, an area cast at a group also catches the members in that group's front rank who stand
  within 5' of it, while the area has room. An area that deals damage then also covers each fallen
  creature of the group that the damage still counts against, such as a troll's body under a *fire
  ball*, outside the area's capacity. A member's area spell that names no group is centred on
  the party instead, on a member, and covers the members whose ranks lie within its reach of the
  centre's rank, as [`BattleDeclaration.target_group_id`][osrlib.crawl.commands.BattleDeclaration.target_group_id]
  describes. An area aimed at the party, like a dragon's breath,
  covers the ranks toward the breathing group from the front. A rank at the same distance as the
  rank in front of it counts as 10' deeper, and a rank farther away starts at its own distance,
  so the area reaches as many ranks as its size covers.

An action policy chooses what each monster group does each round.
[`ScriptedPolicy`][osrlib.crawl.battle.ScriptedPolicy] is the default for monsters, and
[`NpcPartyPolicy`][osrlib.crawl.battle.NpcPartyPolicy] is the default for a party of NPC
adventurers. To give a group tactics of your own, write an
[`ActionPolicy`][osrlib.crawl.battle.ActionPolicy] and register it in
[`GameSession.action_policies`][osrlib.crawl.session.GameSession.action_policies] under the group's
id. A policy draws only from the
[`MONSTER_ACTION_STREAM`][osrlib.crawl.session.MONSTER_ACTION_STREAM], so your policy never changes
an attack or damage roll. When the ruleset is set to roll initiative for each combatant, each side
still acts together, and the side with the best single roll acts first, because the OSE SRD's
combat sequence runs per side.

The members of this module, in the order you're likely to need them:

- [`start_battle`][osrlib.crawl.battle.start_battle] opens a battle on the session's encounter.
  The session calls it for you.
- [`BattleState`][osrlib.crawl.battle.BattleState] is the battle's state in `session.battle`.
- [`ActionPolicy`][osrlib.crawl.battle.ActionPolicy] is the interface for a policy that chooses a
  monster group's actions, and [`MonsterAction`][osrlib.crawl.battle.MonsterAction] is one chosen
  action.
- [`ScriptedPolicy`][osrlib.crawl.battle.ScriptedPolicy] and
  [`NpcPartyPolicy`][osrlib.crawl.battle.NpcPartyPolicy] are the default policies.
- [`member_distance_feet`][osrlib.crawl.battle.member_distance_feet] and
  [`group_front_rank`][osrlib.crawl.battle.group_front_rank] report how far a member stands from a
  group and who can fight it in melee, for a policy of your own.
- [`preview_battle_round`][osrlib.crawl.battle.preview_battle_round] judges a round's planned
  declarations without playing the round, and returns a
  [`BattleRoundPreview`][osrlib.crawl.battle.BattleRoundPreview].
- [`MELEE_RANGE_FEET`][osrlib.crawl.battle.MELEE_RANGE_FEET],
  [`FLEE_EXIT_FEET`][osrlib.crawl.battle.FLEE_EXIT_FEET],
  [`FIGHTER_FRONTAGE_FEET`][osrlib.crawl.battle.FIGHTER_FRONTAGE_FEET], and
  [`NPC_PARTY_MORALE`][osrlib.crawl.battle.NPC_PARTY_MORALE] are the fixed values the battle
  rules use.

Typical usage:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.events import Visibility
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    BattleDeclaration,
    EngageBattle,
    EnterDungeon,
    ResolveBattleRound,
    SessionMode,
    SpawnMonsters,
)
from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession

rules = Ruleset()
draw = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
members = [
    create_character(
        name=name,
        class_id="fighter",
        alignment=Alignment.LAWFUL,
        ruleset=rules,
        stream=draw,
        purchases=[("sword", 1)],
        equip_ids=["sword"],
    ).character
    for name in ("Hild", "Osric")
]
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
session = GameSession.new(Party(members=members), adventure, seed=7)
session.execute(EnterDungeon(dungeon_id="crypt"))

# Spawn a group already within reach, then choose to fight it.
session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=5))
session.execute(EngageBattle())
assert session.mode is SessionMode.BATTLE
assert session.battle.round == 0

# One command is one round: a declaration for each member the round expects, from the player view.
encounter = session.view(Visibility.PLAYER).encounter
group_id = encounter.groups[0].id
declarations = tuple(
    BattleDeclaration(character_id=member_id, action="attack", target_group_id=group_id, weapon_id="sword")
    for member_id in encounter.declarers
)
result = session.execute(ResolveBattleRound(declarations=declarations))
assert result.accepted
assert session.battle.round == 1
assert result.events[0].code == "battle.round.started"
assert "combat.initiative.rolled" in [event.code for event in result.events]
```
"""

import math
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from fractions import Fraction
from typing import Any, Literal, NamedTuple, Protocol, cast

from pydantic import ConfigDict, Field, SerializerFunctionWrapHandler, model_serializer

from osrlib.core._params import _flag_param, _names_param, _optional_whole_number_param, _whole_number_param
from osrlib.core.character import ADVANCEMENT_STREAM
from osrlib.core.classes import thief_skill_check
from osrlib.core.combat import (
    COMBAT_STREAM,
    AttackContext,
    DamageSource,
    MoraleTracker,
    Participant,
    SaveCategory,
    TargetingMode,
    _ammunition_rejections,
    _range_band_modifier,
    _scaled_feet,
    alignments_differ,
    attack_facet,
    cannot_move,
    check_immunity,
    damage_roll,
    damage_source_for,
    deal_damage,
    incapacitated,
    morale_modifier,
    morale_triggers,
    resolve_attack,
    resolve_breath,
    resolve_energy_drain,
    resolve_gaze,
    resolve_splash_attack,
    roll_initiative,
    saving_throw,
    splash_douse_definition,
    validate_attack,
    validate_breath,
)
from osrlib.core.creature import Creature
from osrlib.core.dice import _highest_total, _lowest_total, parse, roll
from osrlib.core.effects import (
    _DEFAULT_INFRAVISION_FEET,
    _DEFAULT_LIGHT_FEET,
    _WARD_BANDS,
    EFFECTS_STREAM,
    Condition,
    EffectDefinition,
    _behaviour_bands,
    _confusion_behaviour_dice,
    _confusion_resave_category,
    _confusion_resave_hd_min,
    _infravision_range_feet,
    _light_radius_feet,
    _melee_bar_categories,
    grant_condition,
    has_condition,
    kill,
    remove_condition,
)
from osrlib.core.events import (
    AttackRolledEvent,
    ConditionGainedEvent,
    ConditionRemovedEvent,
    DamageAbsorbedEvent,
    DamageDealtEvent,
    DeathEvent,
    DeclarationFizzledEvent,
    EquipmentDestroyedEvent,
    Event,
    LevelDrainedEvent,
    MirrorImageDestroyedEvent,
    SavingThrowRolledEvent,
    SpellDisruptedEvent,
    Visibility,
)
from osrlib.core.frozen import _Model
from osrlib.core.items import (
    AnyInstance,
    Coins,
    GearTemplate,
    ItemInstance,
    MagicItemCategory,
    MagicItemInstance,
    Material,
    WeaponQuality,
    WeaponTemplate,
    _ammunition_template,
    _drains_remaining,
    _enchanted_weapon,
    _fires_ammunition,
    _goods_name_fields,
    _GoodsNameFields,
    _item_name_fields,
    _mundane_weapon_id,
    _scroll_spells,
    magic_item_template,
)
from osrlib.core.monsters import (
    AttackRoutine,
    MonsterAbility,
    MonsterAttack,
    MonsterInstance,
    MonsterTemplate,
    MovementMode,
    RoutineUse,
    _area_extent_feet,
    _attack_penalty_bonus,
    _disease_definition,
    _hit_effect_ability,
    _initiative_terms,
    _missiles_left,
    _paralysis_definition,
    _poison_onset,
    _settle_breath,
    _spares_elves,
    _spend_missile,
)
from osrlib.core.spells import (
    MAGIC_STREAM,
    SpellCatalog,
    SpellTemplate,
    cast_spell,
    disrupt_casting,
    pop_mirror_image,
    turn_undead,
    validate_cast,
    validate_turn_undead,
)
from osrlib.core.validation import Rejection
from osrlib.crawl import _light, _party_location, _party_members, _peril, _readying, _spells, _waking
from osrlib.crawl._arrival import _walkers
from osrlib.crawl._group_fields import _group_fields, _living_count
from osrlib.crawl._hand_off import _began_with_a_return
from osrlib.crawl._names import _qualified_id
from osrlib.crawl._party_location import _range_scale
from osrlib.crawl._stated_hit_points import _referee_companion_ids
from osrlib.crawl.adventure import _equipment_ids
from osrlib.crawl.commands import BattleDeclaration, ResolveBattleRound, SessionMode
from osrlib.crawl.dungeon import Direction, EdgeKind, Position
from osrlib.crawl.events import (
    BattleEndedEvent,
    BattleRoundEvent,
    BattleStartedEvent,
    DetectionRolledEvent,
    FallenStruckEvent,
    GroupMovedEvent,
    HideAttemptedEvent,
    HitEffectDueEvent,
    JointSpellEvent,
    MemberMovedEvent,
    MemberWithdrewEvent,
    MonsterDisintegratedEvent,
    MonsterEscapedEvent,
    MonsterFledEvent,
    MonstersLeftBehindEvent,
    PartyLineMovedEvent,
    PartyRanksChangedEvent,
    SpellDeclaredEvent,
)
from osrlib.crawl.party import _anyone_standing, _stands
from osrlib.crawl.tactical import TacticalBattle
from osrlib.data import load_equipment

__all__ = [
    "ActionPolicy",
    "BattleCandidate",
    "BattleCandidateJudgement",
    "BattlePeril",
    "BattleRoundPreview",
    "BattleState",
    "FIGHTER_FRONTAGE_FEET",
    "FLEE_EXIT_FEET",
    "MELEE_RANGE_FEET",
    "MonsterAction",
    "NPC_PARTY_MORALE",
    "NpcPartyPolicy",
    "ScriptedPolicy",
    "group_front_rank",
    "member_distance_feet",
    "preview_battle_round",
    "start_battle",
]


def _int_param(params: Mapping[str, Any], key: str, default: int = 0) -> int:
    """Read an integer param out of schema-validated data whose union type the type checker can't index by key name."""
    return int(params.get(key, default))


MELEE_RANGE_FEET = 5
"""The distance, in feet, at which a party member and a monster group are close enough to fight in melee.

A member who closes on a group stops at this distance from it, not at zero. A group that closes
stops at this distance from the nearest member it can see. The session rejects a melee attack
declared by a member who would be farther from the group with `combat.attack.out_of_reach`, and
every melee attack resolves at this distance. When pursuing monsters catch the party, the battle
starts with every group at this distance and every member on the party line.

An abstract battle has no distance between this and zero, so treat the value as fixed: the session uses
it for every reach and range check in a battle. A party member attacks a group farther away only
with a missile weapon, and [`validate_attack`][osrlib.core.combat.validate_attack] checks the
distance against that weapon's ranges.
"""

FLEE_EXIT_FEET = 120
"""The escape distance in feet for a routed group in an abstract battle in a dungeon. On a wilderness hex it's 360
feet. In a tactical battle, a routed group escapes across an exit instead.

A group that fails a morale check turns and runs its full movement rate each round. Once it
stands beyond the limit for this battle from every living party member, as
[`member_distance_feet`][osrlib.crawl.battle.member_distance_feet] measures each one, the session
marks the group fled. It emits a [`MonsterEscapedEvent`][osrlib.crawl.events.MonsterEscapedEvent]
in the same round, right after the [`GroupMovedEvent`][osrlib.crawl.events.GroupMovedEvent] of the
move that took the group that far. Until then, the party can still close on it or shoot at it. The distance is
measured from the members, not from the party line, so a member who closed on the group keeps it
in the battle longer, and a move of the party line never pushes a group out.

A fled group takes no further action. The session refuses every declaration aimed at it with
`battle.declaration.unknown_group`. A battle in which every group has fled or died ends in
victory.

A group whose living members are all afraid or turned, but which didn't fail a morale check, also
counts as gone for ending the battle once it's beyond that limit from every living member.
It can get there without a move of its own: a group turned 130 feet away in a dungeon, or a group
the party leaves behind by falling back before the group's next move. When the battle ends with
such a group, the session marks it fled and emits its `MonsterEscapedEvent` right before the
[`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent]. The group then ends the encounter as
it would have after a move of its own took it out: its members are routed, they count for the
experience award, and they keep their treasure.
"""


class BattlePeril(_Model):
    """What a battle records for its retainers' loyalty checks: who began it, and which checks have been rolled.

    You get this from [`BattleState.peril`][osrlib.crawl.battle.BattleState.peril], which is `None` in a battle
    of a party with no retainers. The session rolls a retainer's loyalty check once in a battle for each of two
    causes, which [`LoyaltyCheckCause`][osrlib.crawl.party.LoyaltyCheckCause] names, and this model is how it knows
    what it has rolled. It's saved with the battle, so a game saved and loaded between two commands of a battle
    rolls each check once. Read it to show a referee which checks are behind a retainer. The session writes every
    field, so don't write to it yourself.
    """

    model_config = ConfigDict(validate_assignment=True)

    began: list[str] = []
    """The ids of the members who began the battle, in marching order: every member who was able to act when it
    opened, so not dead, paralysed, turned to stone, or asleep. The `half_fallen` check counts how many of them are
    any of those four now, so members who were down before the battle never make its opening a cause. A member who
    joined later isn't here, and a member who has left the party since no longer counts. In a battle that opened
    before the party had a retainer, the list is the members who could act when the first member became one."""
    employers_fallen: list[str] = []
    """The ids of the members with a retainer who have been killed or turned to stone during the battle, in the
    order they fell. Each living retainer of one of them checks for `employer_fell`, while the employer is still
    down."""
    checked: dict[str, list[str]] = {}
    """The causes each retainer has checked for in this battle, as
    [`LoyaltyCheckCause`][osrlib.crawl.party.LoyaltyCheckCause] values keyed by the retainer's member id. A retainer
    checks once for each cause, so one who is here for a cause doesn't check for it again, whether they passed or
    failed. A retainer who was deserting when a cause arose is here for it with no roll, so a referee who then keeps
    them isn't overruled by that check. A retainer who couldn't act when a cause arose isn't here for it, and checks
    once they can act."""


class BattleState(_Model):
    """A battle in progress: the round count and what the session tracks from one round to the next.

    You get this from `session.battle`, which is None whenever no battle is running. A battle
    doesn't replace the encounter. The monster groups, their distances, and their treasure stay on
    `session.encounter`, and this model contains only what the fight adds. It's saved with the
    session, so a saved game resumes in the middle of a battle. Read it to show the battle. The
    session updates every field as it resolves each round.

    To change a fight while it runs, execute a referee command from
    [`osrlib.crawl.commands`][osrlib.crawl.commands] instead of writing to this model. Referee
    commands are allowed in `battle` mode, so a referee can grant an item, award experience, set a
    flag, or advance the clock during a fight. The command log records the command, so a replay
    reproduces the change. [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] adds a group that can
    act from the next round in abstract combat. On a grid, each monster must enter the field before it can act.

    [`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty] and
    [`PlaceParty`][osrlib.crawl.commands.PlaceParty] aren't legal in `battle`, so the session refuses
    them with `session.command.wrong_mode`. An NPC party can't join a fight, and you can't move the
    party out of one.
    """

    model_config = ConfigDict(validate_assignment=True)

    range_scale: Literal[1, 3] = Field(default=1, exclude_if=lambda scale: scale == 1)
    """Multiplier for movement and missile and spell ranges, 1 in a dungeon and 3 on a wilderness hex.

    [`start_battle`][osrlib.crawl.battle.start_battle] sets it from the party's location. It becomes 1 when a battle on
    a hex moves to the grid. Both views already include the multiplier. Use their distances in feet directly. Areas,
    melee and touch reach stay unchanged."""
    round: int = 0
    """Number of the current or most recent round, or 0 before the first round starts.

    [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] advances the count in abstract combat.
    On the grid, [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound] advances it before
    anyone takes a turn. A free round for the monsters counts as round 1. The count continues when a battle
    on a hex moves to the grid."""
    started_round: int
    """The session clock's round count when the battle opened."""
    monsters_hold_rounds: int = 0
    """The rounds in which the monsters still can't act because the party surprised them.

    In each round while this is above zero, the monsters do nothing, and the count goes down by one."""
    morale: MoraleTracker = MoraleTracker()
    """The [`MoraleTracker`][osrlib.core.combat.MoraleTracker] for this battle. It counts each group's
    passed morale checks, and a group that has passed two doesn't check again."""
    morale_acted: dict[str, list[str]] = {}
    """The morale triggers each group has already checked for, keyed by group id. The triggers are the
    monster side's, counted over every group in the encounter, and a group checks once per trigger per
    battle, so a group that checked when the side's first monster died doesn't check again for the same
    reason. A group that splits off another starts with that group's list, and a group that a spawn adds
    to the battle starts with the triggers that already held on the side."""
    fought_in_melee: list[str] = []
    """The ids of the monsters and NPC adventurers whose melee action has come up in this battle, in that order.

    A morale alternate whose condition is `"in melee"`, the driver ant's, reads it with
    `melee_engagements`: a group is engaged in melee once one of its own members has made a melee attack, or a party
    member has made one on it. A save from osrlib 2.17.0 or earlier loads with it empty."""
    attack_rounds: dict[str, int] = {}
    """The number of rounds in which each group attacked, keyed by group id. A group with no entry hasn't attacked.

    A round counts when a melee attack, a monster's shot, a breath, or an NPC adventurer's shot of the group comes up
    in the group's turn, the monsters' free round after a surprise included. A shot isn't a melee attack, so it
    doesn't count for `fought_in_melee`. The giant shrew's initiative reads it: "Always win
    initiative in the round of their first attack. +1 to initiative in the round of their second attack." A save
    from osrlib 2.17.0 or earlier loads with it empty."""
    fired_last_round: list[str] = []
    """The ids of the party members who, in the last round, fired a weapon that has to be reloaded.
    [`validate_attack`][osrlib.core.combat.validate_attack] reads it to apply the reload rule under the
    ruleset's `weapon_reload` flag, so the session rejects a second shot in a row."""
    thrown_weapons: list[tuple[str, int, AnyInstance]] = Field(
        default_factory=list, exclude_if=lambda weapons: not weapons
    )
    """Thrower ID, index in the wielded list, and weapon, in the order party members and NPC adventurers threw them.

    The weapons are out of their inventories until the battle ends. Each side that holds the field recovers its
    weapons. The rest stay in the pile on the cell or hex where the battle took place. Saves omit an empty list."""
    melee_engagements: dict[str, list[str]] = {}
    """For each party member id, the monsters that member has attacked in melee. When *protection from
    evil* bars a monster from attacking a character, the monster can attack that character anyway once
    it's on this list, as the spell's text in the SRD says."""
    concentration: dict[str, list[str]] = {}
    """For each caster id, the effect ids of the concentration spell that caster maintains. A caster
    maintains one at a time. The effects end when any of these happens:

    - The caster declares an action other than `cast` or `hold`. A `turn_undead` counts.
    - The caster's next spell is disrupted or fizzles.
    - The caster casts another concentration spell."""
    advance_feet: dict[str, int] = {}
    """How far each party member stands forward of the party line, in feet, keyed by member id.

    The party line is where the party stood when the encounter opened. Each group's
    [`distance_feet`][osrlib.crawl.encounter.EncounterGroup.distance_feet] is measured from it. A member
    with no entry stands on the line, at zero. A positive advance is toward the monsters, and a negative
    one is behind the line. A member's distance to a group is the group's distance minus the member's
    advance, and [`member_distance_feet`][osrlib.crawl.battle.member_distance_feet] works it out for you.

    The session changes it in the party's movement step. A member's `close` raises their advance, and a
    `fighting_withdrawal` or a `retreat` the member makes alone lowers it. A formation move leaves every
    advance as it is and moves the groups instead.

    The party line moves back when the party has fallen back behind it. At the end of the party's
    movement step, when every living member who isn't invisible stands behind the line, the session
    moves the line back to the foremost of them. Every member's advance and every group's distance grow
    by the same number of feet, so no distance between a member and a group changes, and a
    [`PartyLineMovedEvent`][osrlib.crawl.events.PartyLineMovedEvent] reports it. The views show the
    moved values. The foremost members then stand on the line, at zero, and a group can close on them
    as usual, because a group's distance never goes below zero.
    When every living member is invisible, the line stays where it is.

    The line also moves back when a group closes on a member who stands behind it and the group's
    stopping point would be behind the line. That happens when a member the group can see still
    stands forward of the line, so the movement step left the line where it was. The line moves back
    by the shortfall in the same way, with a `PartyLineMovedEvent` right before the group's
    `GroupMovedEvent`, and the group then stands on the line.

    Every member starts a battle on the line, and the
    advances end with the battle, so the party stands on its cell as one body again once the fight is
    over. A save written mid-battle keeps them, and a save from before they existed loads with every
    member on the line."""
    arrived_round: dict[str, int] = {}
    """The battle round in which each member reached their current advance, keyed by member id.

    A member with no entry has stood where they are since the battle opened, which counts as round
    zero. The session uses it to order members who stand at the same distance from a group: the member
    who got there in an earlier round stands in front, and marching order settles a tie. So a member
    already fighting keeps their place in the front rank when others arrive beside them."""
    hiding: dict[str, bool] = {}
    """The members who are hiding, keyed by member id, each with whether their hide in shadows roll passed.

    A member enters it when their `hide` declaration resolves, and leaves it when the attempt ends, as
    [`BattleDeclaration.back_stab`][osrlib.crawl.commands.BattleDeclaration.back_stab] lists. A second
    `hide` replaces the value with the new roll's. The value is the referee's secret. The players see
    only who is hiding, in [`EncounterView.hiding`][osrlib.crawl.views.EncounterView.hiding], and learn
    how the attempt went from the back-stab's
    [`AttackRolledEvent.back_stab`][osrlib.core.events.AttackRolledEvent.back_stab].

    A member whose value is true has hidden unseen. The built-in policies pass them over while they can
    pick another member, and a policy of your own reads this to do the same. A member whose value is
    false has been noticed, and the monsters can pick them. Under the ruleset's
    [`back_stab_needs_both_skills`][osrlib.core.ruleset.Ruleset.back_stab_needs_both_skills] flag off,
    such a member can still back-stab if the move silently roll passes. Both rolls draw from the
    [`COMBAT_STREAM`][osrlib.core.combat.COMBAT_STREAM]. The field starts empty with each battle, and a
    save from before it existed loads with nobody hiding."""
    grid: TacticalBattle | None = None
    """Grid state for an active tactical battle, or `None` in an abstract battle.

    Populated when [`Ruleset.combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] is `"tactical"` and combat opens
    inside a dungeon, or a battle on a wilderness hex moves to the grid (placing the session in `tactical` mode).
    Stores the [`TacticalBattle`][osrlib.crawl.tactical.TacticalBattle] (battlefield, positions, facings, exited and
    waiting combatants, and active [`TacticalRound`][osrlib.crawl.tactical.TacticalRound]), while shared combat state
    such as `morale` and `hiding` remains on `BattleState` (`advance_feet` and `arrived_round` stay empty). Saves
    written before tactical combat existed load with `grid=None`."""
    peril: BattlePeril | None = None
    """What the battle records for its retainers' loyalty checks, as a
    [`BattlePeril`][osrlib.crawl.battle.BattlePeril], or `None` when it records nothing.

    It's set when the battle opens, or when the first member becomes a retainer during it, while the party has a
    retainer and [`Ruleset.retainer_peril_checks`][osrlib.core.ruleset.Ruleset.retainer_peril_checks] is on. A
    battle of a party with no retainers leaves it `None`, and its serialized form then has no `peril` key, so that
    battle saves as it did before osrlib had retainers. A save from before the field existed loads with `None`."""

    @model_serializer(mode="wrap")
    def _omit_no_peril(self, handler: SerializerFunctionWrapHandler):
        # A battle of a party with no retainers serializes as it did before the field existed, so the saves and
        # the golden files of such a game don't change.
        # The method has no return annotation on purpose. Pydantic builds the serialization JSON schema of a model
        # with a wrap serializer from that annotation, so `-> dict[str, Any]` would replace the schema's properties
        # with a bare object, and with none it keeps the schema the fields give.
        dumped = handler(self)
        if self.peril is None:
            dumped.pop("peril", None)
        return dumped


class MonsterAction(_Model):
    """One monster's or NPC adventurer's action for a round, as an action policy chooses it.

    An [`ActionPolicy`][osrlib.crawl.battle.ActionPolicy] returns a list of these, and the session
    resolves them in that order. The model is frozen, so to change an action, build a new one with
    `model_copy(update=...)`. The session doesn't check a policy's actions in advance. When an action
    comes up, the session skips it if it can't carry it out, and doesn't raise. That covers an action
    that's no longer possible, like a melee attack on a target that died earlier in the round, and one
    that never was, like a `"breath"` by a monster with no breath weapon. The entry for each field below
    gives the cases where the session skips an action for that field.

    Each monster or NPC carries out one action a round. The first of its actions other than a `"close"` that the
    session carries out spends its action, and the session skips every later one by it except a `"close"`, drawing
    nothing. So a `"close"` and then a `"melee"` both resolve, a second `"melee"` or `"shoot"` by the same monster
    doesn't, and a `"hold"` spends the action like any other. An action the session skips spends nothing, so a
    policy can list a fallback after an action that may not come up. One action can roll several attacks: a
    `"melee"` or a `"shoot"` rolls every attack in its routine, such as a bear's claw, claw, and bite. Under *haste*,
    a `"melee"`, a `"shoot"`, or an `"npc_shoot"` resolves twice, because the OSE SRD's Haste page says "Subjects
    may make double the normal number of attacks per round". The second attack goes to `target_id` while the session
    would still carry the action out at it. When it wouldn't, because the first attack felled the target or the target
    has left the group's reach, the second goes to the first member in marching order whom the built-in policies would
    let the monster pick for that kind of action, as a hasted party member's second swing moves to the default target.
    The session picks that member without a draw, and the second attack makes the same kinds of draw as the first.
    When there's no such member, there's no second attack.

    A `"wake"` spends the action like any other, so a monster that has carried out its action can't also wake a
    sleeper. A confused monster or NPC that acts by the confusion table this round, because it didn't make the round's
    confusion save, spends its action on the behaviour roll, whatever the roll gives, and the session skips every
    action its policy chose for it. One that made the save acts with free will and carries out one action of its
    policy's. A creature confused during the round makes the round's save at the start of its group's turn, so the
    save never gives it a second action or takes away the one it has.
    """

    model_config = ConfigDict(frozen=True)

    monster_id: str
    """The id of the monster or NPC that acts. It has to be one of the `monster_ids` of the group the
    policy is choosing for. The session skips an action with any other id, a party member's included,
    and an action by a monster or NPC that's dead, can't act, is turned, or is confused and didn't make the round's
    confusion save. A confused one that made it acts with free will that round, so its action resolves."""
    kind: str  # close | breath | melee | shoot | curse | hold | wake | npc_shoot | npc_cast | npc_drink
    """What the monster does:

    - `"close"` moves the whole group up to one encounter movement rate, the acting monster's, toward the nearest living
      member it can see. The group stops as soon as it's within
      [`MELEE_RANGE_FEET`][osrlib.crawl.battle.MELEE_RANGE_FEET] of that member, so it never moves past a member it can
      see, and it reaches that member in as many rounds as its rate needs. Before a battle on a hex moves to the grid,
      it stops 120 feet from them. An invisible member doesn't stop it, and a member turned to stone does. The move is
      toward the party line, unless the group passed the member while they were invisible. When the member stands behind
      the line and the group would stop behind it, the line moves back first, as
      [`BattleState.advance_feet`][osrlib.crawl.battle.BattleState.advance_feet] describes, so a group's distance never
      goes below zero. With no member it can see, the group moves toward the line and stops 5' from it. A group already
      within 5' of a member it can see doesn't move, and the session emits no event for it. Only the first `"close"` in
      a group's actions for a round moves the group.
    - `"melee"` attacks `target_id`. The session resolves it only if the target stands in the
      group's front rank within 5' of it when the action comes up, as
      [`group_front_rank`][osrlib.crawl.battle.group_front_rank] reports. So a `"melee"` after the
      group's `"close"` strikes when the move has brought the target within reach, and is skipped
      otherwise. The one exception is a round in which the whole party retreats as a formation.
      A member who stood in the group's front rank within 5' of it when the round was accepted
      can then be struck all round, wherever the party has moved, because the OSE SRD gives the
      opponent its attack against a retreating combatant.

      On a hex, groups in reach share places to strike in encounter order. The row facing a
      group has room for one attacker per member plus four. Enemies that can't attack take no place.
      In a dungeon, the session resolves a `"melee"` only by a monster in the monsters' front rank, the
      group's first living monsters in the group's order, as many as the formation width
      ([`EncounterView.formation_width`][osrlib.crawl.views.EncounterView.formation_width]). A
      monster keeps its place there while it lives, even when it's asleep or paralysed. So when a
      policy gives each of six skeletons in a 10' corridor a `"melee"`, the first two skeletons
      attack and the session skips the other four, in whatever order the policy returned them.
      With the ruleset's `formation_width_limit` flag off, every living monster is in the front
      rank. The session also skips a `"melee"` on a member whom a scroll of protection's ward or
      *protection from evil* keeps the monster from.
    - `"breath"` uses the monster's breath weapon on the party. The session skips it for a monster
      with no breath weapon, for one that has used its breath weapon as many times today as its
      daily limit allows, and for an NPC adventurer.
    - `"shoot"` makes a monster's ranged attack routine, the one `routine` names, at `target_id`, from where the
      group stands. Every attack in the routine has a
      [`range_feet`][osrlib.core.monsters.MonsterAttack.range_feet], such as a giant's boulder or a manticore's
      tail spikes. Any monster of the group can shoot, not only its front rank. The attack resolves at the
      target's own distance to the group, with no range bonus or penalty. The session skips a `"shoot"` by an
      NPC adventurer, one by a monster that's weakened or blind, one whose routine has an attack without a
      range, one at a target within 5' of the group or beyond the routine's range, and one with a supply of
      missiles, such as the manticore's, that has none left today.
    - `"curse"` makes the curse that several of the group's monsters make together at `target_id`, such as five
      sprites': "Five sprites can collectively curse a target (no attack roll; save versus spells)". The acting
      monster needs a `curse` ability that isn't manual, and the session takes it and the next monsters of the group
      that can join, in the group's order, until it has as many as the ability's `casters`. A monster can join while
      it can act and attack and hasn't carried out its action this round, and the curse spends every caster's
      action. No attack roll is made, the target needs no place in the group's reach, and it saves in the ability's
      `save` category. The session skips a curse by a monster with no such ability, one whose state refuses an
      attack, one at a target that isn't a living, visible party member, and one with too few monsters to join it,
      and then nobody's action is spent.
    - `"hold"` does nothing.
    - `"wake"` shakes awake the creature in `target_id`, a member of the acting monster's group whom a *sleep*
      spell put to sleep. The OSE SRD's Sleep page says "Enchanted creatures can be forcefully awakened (e.g. by
      slapping)." A group stands together at one distance from the party, so every member of it is beside the
      others. It's the acting monster's or NPC's action for the round, and any of them can wake a sleeper, not only
      the front rank.
      The session skips a `"wake"` whose target isn't a member of the group, or whose target the session would refuse
      to [`WakeMember`][osrlib.crawl.commands.WakeMember] for the same reasons: dead, turned to stone, not asleep, or
      asleep from a source other than the spell, such as an effect of your own. The waking takes no draw.
      [`NpcPartyPolicy`][osrlib.crawl.battle.NpcPartyPolicy] gives this action to an NPC with nothing else to do,
      and the default monster policy, [`ScriptedPolicy`][osrlib.crawl.battle.ScriptedPolicy], never does.
    - `"npc_shoot"`, `"npc_cast"`, and `"npc_drink"` are for NPC adventurers only, and the session
      skips them for a monster. They make a missile attack on `target_id`, cast `spell_id`, and
      drink the potion `item_id`. The session skips a shot by an NPC who wields no missile weapon.

    The session skips an action of any other kind."""
    target_id: str | None = None
    """The id of the target, for `"melee"`, `"shoot"`, `"curse"`, `"npc_shoot"`, `"wake"`, and an `"npc_cast"` of a
    spell with one target. An area spell aimed at the party, whose targets depend on the area's size and the party's
    ranks, needs none.

    The session skips a `"melee"`, a `"shoot"`, or an `"npc_shoot"` whose target isn't a living party member, and an
    `"npc_cast"` of a spell with one target whose target isn't a living creature. For an area spell that helps its
    targets, such as *resist cold* or *bless*, an id that names an NPC of the caster's own group centres the area on
    the group, so it covers the group's NPCs, and under the ruleset's `aoe_friendly_fire` the party members in melee
    with the group when the spell's page names every creature. For any other area spell, the session ignores the
    field."""
    spell_id: str | None = None
    """The spell to cast, for `"npc_cast"`. The session skips the cast when the NPC has no memorized
    copy of the spell, in its normal form, or when the NPC's class casts no spells."""
    spell_mode: str | None = None
    """Which mode of that spell to use, for `"npc_cast"`. The session skips the cast when the spell's
    normal form has no mode with this key. The session checks whether the rules allow the cast, like
    its range, when the cast resolves, and a cast they don't allow does nothing."""
    item_id: str | None = None
    """The instance id of the potion to drink, for `"npc_drink"`. The session skips the drink unless the
    NPC carries a potion with this id."""
    routine: int | None = None
    """Which of the monster's attack routines a `"melee"` or a `"shoot"` action uses, as an index into its template's
    [`attacks`][osrlib.core.monsters.MonsterTemplate.attacks]. None uses the first routine.

    You can name any routine, whatever its [`use`][osrlib.core.monsters.AttackRoutine.use]. The
    [`RoutineUse`][osrlib.core.monsters.RoutineUse] values mean this:

    - `PRIMARY` is the first routine the monster's entry lists. The session rolls its attacks.
    - `ALTERNATIVE` is a routine the monster can use in place of the first in any round, like a
      mule's bite in place of its kick. The session rolls its attacks.
    - `SITUATIONAL` is a routine for a situation osrlib doesn't model, like an elephant's trample.
      The session rolls its attacks as melee attacks. A routine whose attacks have a range, such as a giant's
      boulder, is rolled at 5' in a `"melee"` and at the target's distance in a `"shoot"`.
    - `SPECIAL` is a breath, a gaze, or a spell. The session rolls nothing for it, so the monster
      does nothing that round.

    The session also skips the `"melee"` when the template has no routine at the index, and it treats a
    negative index the same way. It skips a `"melee"` or a `"shoot"` with a routine whose attack lists the `curse`
    effect, by a monster whose `curse` ability isn't manual, such as the sprite's spell. The Sprite page says "Five
    sprites can collectively curse a target (no attack roll; save versus spells)", so the `"curse"` action is the only
    way a sprite curses, and a confused sprite that rolls an attack makes none. The skip draws nothing and spends
    nothing.

    Some routines list an attack named `gaze` or `breath`. The session never rolls those as attacks.
    It resolves a petrifying gaze once a round by itself, and a breath weapon through a `"breath"`
    action. Your game or the referee handles any other gaze or breath. An NPC adventurer fights with
    its weapon and ignores this field."""


class ActionPolicy(Protocol):
    """The interface for a policy that chooses, each round, what one monster group does.

    To give a group tactics of your own, write a class with a `choose` method that matches this
    protocol. Register an instance for a group by the group's id in
    [`GameSession.action_policies`][osrlib.crawl.session.GameSession.action_policies], a dict the
    session doesn't save. For a group with no entry there, the session uses
    [`ScriptedPolicy`][osrlib.crawl.battle.ScriptedPolicy], or
    [`NpcPartyPolicy`][osrlib.crawl.battle.NpcPartyPolicy] when its members are NPC adventurers.
    Policies are code, not saved state, so register yours again after you load a save, as you do
    listeners.

    The session passes your policy the
    [`MONSTER_ACTION_STREAM`][osrlib.crawl.session.MONSTER_ACTION_STREAM]. Take every random choice
    from that stream. The attack and damage rolls come from other streams, so your policy doesn't
    change them, and the fight stays reproducible from the same seed. Return whatever actions your
    tactics call for. The session skips an action it can't carry out, and doesn't raise. The
    [`MonsterAction`][osrlib.crawl.battle.MonsterAction] reference lists the cases, field by field.

    Whatever your policy returns, an enemy needs a place to strike in melee (see
    [`MonsterAction.kind`][osrlib.crawl.battle.MonsterAction.kind]). Your policy can't change who
    gets a place, and the session skips a `melee` by any other monster. The session also skips
    every action of a monster that can't act when the action comes up, and a `melee` on a member
    whom a ward or *protection from evil* keeps the monster from. Each monster carries out one action a round,
    besides a `close`, however many your policy returns for it (see
    [`MonsterAction`][osrlib.crawl.battle.MonsterAction]). To plan for the front rank in a dungeon, take
    the group's first living `monster_ids`, as many as the player view's
    [`EncounterView.formation_width`][osrlib.crawl.views.EncounterView.formation_width].

    The session resolves an attack on a thief who is hiding, and the attack ends the thief's attempt.
    The built-in policies pass over a thief whose hide in shadows roll passed while they can pick
    another member. To do the same, read
    [`BattleState.hiding`][osrlib.crawl.battle.BattleState.hiding].

    A policy can have a monster or an NPC shake awake a member of its group whom a *sleep* spell put to sleep, with an
    action of the kind `"wake"`. [`NpcPartyPolicy`][osrlib.crawl.battle.NpcPartyPolicy] does that for an NPC with
    nothing else to do. [`ScriptedPolicy`][osrlib.crawl.battle.ScriptedPolicy] never does, as its reference states,
    so a game whose monsters wake each other registers a policy of its own.

    To keep the default tactics and change one thing, wrap a
    [`ScriptedPolicy`][osrlib.crawl.battle.ScriptedPolicy] or a
    [`NpcPartyPolicy`][osrlib.crawl.battle.NpcPartyPolicy] and change the actions its `choose`
    returns.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.battle import MonsterAction
        from osrlib.crawl.commands import (
            BattleDeclaration,
            EngageBattle,
            EnterDungeon,
            ResolveBattleRound,
            SpawnMonsters,
        )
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
        # A corridor four cells long, so the party sees 30 feet down it.
        level = LevelSpec(
            number=1,
            width=4,
            height=1,
            entrance=(0, 0),
            edges={f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 4)},
        )
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        town = TownSpec(name="Startingdale", travel_turns={"crypt": 1})
        adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,))
        session = GameSession.new(Party(members=[hild]), adventure, seed=7)
        session.execute(EnterDungeon(dungeon_id="crypt"))
        session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30))
        session.execute(EngageBattle())

        # Monsters that hold their ground and never swing.
        class StandStillPolicy:
            def choose(self, session, group, stream):
                return [MonsterAction(monster_id=monster_id, kind="hold") for monster_id in group.monster_ids]

        # Register the policy for one group, by group id.
        group = session.encounter.groups[0]
        session.action_policies[group.id] = StandStillPolicy()

        result = session.execute(
            ResolveBattleRound(
                declarations=(BattleDeclaration(character_id=hild.id, action="hold"),),
            )
        )
        assert result.accepted
        assert group.distance_feet == 30  # the goblins never close
        assert hild.current_hp == hild.max_hp  # and never swing
        ```
    """

    def choose(self, session, group, stream) -> list[MonsterAction]:
        """Choose this round's actions for one monster group.

        The session calls this once per group per round. For a monster group, the call comes after
        the group's morale check and before the group moves or attacks. For a group of NPC
        adventurers, it comes at the start of the round, before initiative, because NPCs declare
        their spells then, as the party does. The session declares only the casts it can carry out
        then, and drops the others from the round.

        The session doesn't call it in these cases:

        - The group has fled, or has no living members.
        - A monster group is running, because it failed morale or because its living members are
          all turned or afraid.
        - [`BattleState.monsters_hold_rounds`][osrlib.crawl.battle.BattleState.monsters_hold_rounds]
          is above zero. Then the session calls it for no group.

        The session moves turned and afraid members into a separate group as soon as they become
        so, and it skips any action you choose for a member who is turned or afraid.

        Args:
            session (osrlib.crawl.session.GameSession): The running session. Read the party, the
                registry, and the effects ledger from it, and don't change it.
            group (osrlib.crawl.encounter.EncounterGroup): The group to choose for. Its
                `distance_feet` is its current distance from the party line, and its `monster_ids`
                are its members, dead ones included. Call
                [`member_distance_feet`][osrlib.crawl.battle.member_distance_feet] and
                [`group_front_rank`][osrlib.crawl.battle.group_front_rank] to learn which members it
                can reach.
            stream (osrlib.core.rng.RngStream): The
                [`MONSTER_ACTION_STREAM`][osrlib.crawl.session.MONSTER_ACTION_STREAM] stream. Take
                every random choice from it. A choice from anywhere else makes the fight differ from a
                replay of the same seed.

        Returns:
            The actions to resolve, in the order they resolve. Return an empty list for a group that
            does nothing. Leave out members that are dead, incapacitated, charmed, or confused, as the built-in
            policies do. The session skips an action for a member who is dead, can't act, is
            charmed, confused, or turned. It resolves confusion itself. A confused member makes its save for the
            round before the session asks your policy, and the built-in policies give an action to one that
            made it, because it acts with free will that round. The session resolves such an action.
        """
        ...


class ScriptedPolicy:
    """The default [`ActionPolicy`][osrlib.crawl.battle.ActionPolicy] for monsters: breathe, or close and attack.

    The session uses this policy for every monster group unless you register another one for it in
    [`GameSession.action_policies`][osrlib.crawl.session.GameSession.action_policies]. You construct
    one yourself only to wrap it in a policy of your own. Its `choose(session, group, stream)` method
    is the [`ActionPolicy`][osrlib.crawl.battle.ActionPolicy] method. It takes the running session,
    the monster group to choose for, and the stream of random numbers the session passes in, and it
    returns a list of [`MonsterAction`][osrlib.crawl.battle.MonsterAction]s.

    A monster with a breath weapon uses it while the nearest member the group can see is within the breath's length and
    its range, such as the sea dragon's 100 feet in a dungeon or 300 on a hex, and the breath would reach someone.
    A breath that hits one target, such as the hellhound's, reaches no one while every member of the first row
    toward the group is invisible. The monster then takes its next action.

    - When the breath weapon has a number of uses per day, the monster breathes if it hasn't
      breathed yet that day. After that, it breathes or attacks with equal chance while uses remain,
      which is how the OSE SRD's dragons fight.
    - When the breath weapon works on a chance in six, as the hellhound's does, the policy rolls
      that chance each round.

    Otherwise, while every member the group can see is farther than
    [`MELEE_RANGE_FEET`][osrlib.crawl.battle.MELEE_RANGE_FEET] from it, a monster with a ranged attack routine
    shoots from where the group stands, as an NPC archer does. A ranged routine is one whose every attack has a
    [`range_feet`][osrlib.core.monsters.MonsterAttack.range_feet], such as a giant's boulder, a cyclops's rock, or a
    manticore's tail spikes, whatever its `use`. The OSE SRD doesn't say when such a monster throws and when it
    closes, so osrlib reads it this way: the monster shoots when the group's close can't bring a member within its
    reach this round, or when the ranged routine's average damage is at least that of its best `PRIMARY` or
    `ALTERNATIVE` routine. Otherwise it closes and swings, so a fire giant 40' away closes and swings its 5d6
    weapon rather than throwing a 3d6 boulder, a stone giant, whose weapon and boulder both deal 3d6, throws, and a
    manticore throws its six 1d6 spikes rather than closing to claw and bite. The comparison draws nothing. The
    monster picks its target with equal chance from the first row
    of the party's ranks toward the group, leaving out invisible members and members beyond the routine's range,
    and takes a `shoot` action. Any monster of the group can shoot, not only its front rank. It doesn't shoot while
    it's weakened or blind, or when it has no missile left, as a manticore has once it throws all its spikes. A
    monster that doesn't shoot takes a `close` action. When the group's move will bring a member within reach, each
    monster that closes also takes a `melee` action in the same round, aimed at a member of the front rank the
    move will produce. Once the group is within reach, each monster picks a target at random from the group's
    front rank, the members [`group_front_rank`][osrlib.crawl.battle.group_front_rank] lists. It leaves out invisible
    members, and members whose *protection from evil* bars that monster. It passes over a thief whose
    hide in shadows roll passed, as [`BattleState.hiding`][osrlib.crawl.battle.BattleState.hiding]
    records, while a target that isn't stone is left, and finds the thief when every other target is stone or
    none is left. When no target
    is left, the monster takes a `hold` action and does nothing that round. The members behind the
    front rank are out of the group's reach. Every monster with a target gets a `melee` action, but the session
    resolves only those with room to strike (see
    [`MonsterAction.kind`][osrlib.crawl.battle.MonsterAction.kind]). The rest make no attack that
    round.

    A monster with a `curse` ability that isn't manual, such as the sprite, makes no other attack under this policy.
    Each full set of the ability's `casters` among the group's monsters that can join a curse makes one `curse` a
    round, led by the first of the set, at a member picked with equal chance from the first row of the party's ranks
    toward the group, leaving out invisible members and passing over a hiding thief while it can pick another. The
    others of the set get no action, because the curse spends theirs, and the monsters left over take a `hold`. So
    ten sprites curse twice a round, four sprites hold, and sprites never close. The policy draws once for each
    curse's target.

    The policy never wakes a monster that a *sleep* spell put to sleep. The OSE SRD's Sleep page lets creatures be
    shaken awake, but the monster data doesn't say which monsters have the wit to do it, so the choice is left to a
    policy of your own, which can give a monster a [`MonsterAction`][osrlib.crawl.battle.MonsterAction] of the kind
    `"wake"`. [`NpcPartyPolicy`][osrlib.crawl.battle.NpcPartyPolicy] does wake its sleepers.

    Among the targets left, the monster prefers members who can still fight:

    - It passes over a member turned to stone while a target that isn't stone is in reach, because
      a statue is out of the fight. When every target in reach is stone, it attacks a statue.
    - A monster whose `paralysis` ability has the param `attacks_others`, like the ghoul and the
      thoul, also passes over a paralysed member while a target that is neither paralysed nor
      stone is in reach. That's the OSE SRD's "After paralysing a target, ghouls will attack
      others". The monster still picks a paralysed member before a statue.

    The policy picks a target once a round. When an attack of the monster's routine leaves its target one these
    rules pass over, such as a member a ghoul's first claw paralyses, the routine's remaining attacks go to the first
    other member in marching order whom the rules let the monster pick, with no draw for the pick. When no such member
    is in reach, they stay on the target.

    The monster then picks which of its attack routines to use. It chooses with equal chance among
    the routines whose [`use`][osrlib.core.monsters.AttackRoutine.use] is `PRIMARY` or
    `ALTERNATIVE`, and puts the choice in
    [`MonsterAction.routine`][osrlib.crawl.battle.MonsterAction.routine]. For example, a thoul
    claws or swings a weapon, and a mule kicks or bites. For a melee, the policy never picks a `SITUATIONAL` or
    `SPECIAL` routine, such as an elephant's trample or a vampire's gaze. A situational routine with a range, such as a
    giant's boulder, is one it uses only to shoot. For a monster with only one routine to pick from, the policy
    makes no random roll.

    The OSE SRD gives a monster's missile attack one range and no bands, so a shot takes no range bonus or
    penalty. This is one of the entries in the
    [adaptations register](https://mmacy.github.io/osrlib-python/adaptations/). Once the group is within reach,
    a monster with a ranged routine fights in melee like any other, so a giant swings its weapon. Monsters under this
    policy never cast spells, because the monster data doesn't cover monster
    spellcasting, which is the referee's call.

    Write a policy of your own when you want a group to stand in a doorway and block it, aim every
    attack at one member, back off, cast, or use a situational routine when your game decides the
    situation calls for it. To keep
    these tactics and change one thing, wrap this policy and change the actions its `choose`
    returns, as the example does.
    [`NpcPartyPolicy`][osrlib.crawl.battle.NpcPartyPolicy] is the built-in policy for NPC adventurers,
    which also heals, drinks potions, casts, and shoots.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.battle import ScriptedPolicy
        from osrlib.crawl.commands import (
            BattleDeclaration,
            EngageBattle,
            EnterDungeon,
            ResolveBattleRound,
            SpawnMonsters,
        )
        from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        rules = Ruleset()
        draw = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        members = [
            create_character(
                name=name,
                class_id="fighter",
                alignment=Alignment.LAWFUL,
                ruleset=rules,
                stream=draw,
            ).character
            for name in ("Hild", "Osric")
        ]
        level = LevelSpec(number=1, width=2, height=1, entrance=(0, 0), edges={"1,0:west": Edge(kind=EdgeKind.OPEN)})
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=members), adventure, seed=7)
        session.execute(EnterDungeon(dungeon_id="crypt"))
        session.execute(SpawnMonsters(template_id="goblin", count_fixed=3, distance_feet=5))
        session.execute(EngageBattle())

        # Keep the default tactics, but aim every melee attack at the most wounded of the members picked.
        class FocusFirePolicy:
            def __init__(self) -> None:
                self.default = ScriptedPolicy()
                self.last = []

            def choose(self, session, group, stream):
                actions = self.default.choose(session, group, stream)
                targets = [session.member(action.target_id) for action in actions if action.kind == "melee"]
                if targets:
                    weakest = min(targets, key=lambda member: member.current_hp)
                    actions = [
                        action.model_copy(update={"target_id": weakest.id}) if action.kind == "melee" else action
                        for action in actions
                    ]
                self.last = actions
                return actions

        policy = FocusFirePolicy()
        session.action_policies[session.encounter.groups[0].id] = policy
        hold = tuple(BattleDeclaration(character_id=member.id, action="hold") for member in members)
        session.execute(ResolveBattleRound(declarations=hold))

        print([(action.kind, action.target_id) for action in policy.last])
        # [('melee', 'character-0001'), ('melee', 'character-0001'), ('melee', 'character-0001')]
        ```
    """

    def choose(self, session, group, stream) -> list[MonsterAction]:
        """Choose this round's actions for one monster group.

        The session calls this for you. Call it yourself only from a policy of your own that wraps
        this one, and pass on the arguments your `choose` received. A call from anywhere else draws
        from the session's stream outside any command, so a replay of the command log no longer
        matches the game.

        Args:
            session (osrlib.crawl.session.GameSession): The running session.
            group (osrlib.crawl.encounter.EncounterGroup): The group to choose for.
            stream (osrlib.core.rng.RngStream): The
                [`MONSTER_ACTION_STREAM`][osrlib.crawl.session.MONSTER_ACTION_STREAM] stream.

        Returns:
            The [`MonsterAction`][osrlib.crawl.battle.MonsterAction]s for each living monster that
            can act, in the group's member order: one action, or a `close` followed by a `melee`
            when the group's move will bring a member within reach. Incapacitated or charmed monsters get none, and
            so do confused monsters that didn't make the round's confusion save, because the session resolves
            their confusion itself.
        """
        actions: list[MonsterAction] = []
        placement = _placement(session)
        nearest = _nearest_seen_distance(session, group, placement)
        pool = _seen(session, _reachable_front_rank(group, placement))
        first_row = _passing_over_hidden(session, _first_row_seen(session, group, placement))
        arrival: list | None = None  # the targets once the group's close is made, worked out at its first close
        curse_leads, cursing = _curse_plan(session, group)
        for monster in _opponents(session, group):
            if incapacitated(monster) or _by_table(session, monster):
                continue  # the round handler resolves confusion, not the policy
            if _curse_ability(monster) is not None:
                # A curser curses with its fellows, or holds, because it has no attack to make alone.
                if monster.id in curse_leads and first_row:
                    target = first_row[stream.randbelow(len(first_row))]
                    actions.append(MonsterAction(monster_id=monster.id, kind="curse", target_id=target.id))
                elif monster.id not in cursing or not first_row:
                    actions.append(MonsterAction(monster_id=monster.id, kind="hold"))
                continue
            breath = monster.template.ability("breath_weapon")
            if (
                breath is not None
                and _breath_usable(monster, nearest, range_scale=_range_scale(session))
                and _breath_reaches(session, breath.params, group, placement)
            ):
                chance_in_six = _optional_whole_number_param(breath.params, "per_round_chance_in_six")
                uses_per_day = _optional_whole_number_param(breath.params, "uses_per_day")
                if chance_in_six is not None:
                    gate = stream.randbelow(6) + 1
                    if gate <= chance_in_six:
                        actions.append(MonsterAction(monster_id=monster.id, kind="breath"))
                        continue
                elif uses_per_day is not None:
                    if monster.breath_uses_today == 0:
                        actions.append(MonsterAction(monster_id=monster.id, kind="breath"))
                        continue
                    if monster.breath_uses_today < uses_per_day and stream.randbelow(2) == 0:
                        actions.append(MonsterAction(monster_id=monster.id, kind="breath"))
                        continue
            if nearest > MELEE_RANGE_FEET:
                if _shoots_rather_than_closes(session, monster, group, placement, arrival):
                    shot = _monster_shot(session, monster, group, first_row, stream)
                    if shot is not None:
                        actions.append(shot)
                        continue
                actions.append(MonsterAction(monster_id=monster.id, kind="close"))
                if arrival is None and not cannot_move(monster):
                    # The session moves the group by the first close of a monster that can move.
                    arrival = _seen_after_close(session, group, placement, _group_close_rate(session, group, monster))
                reachable = _reachable_targets(session, monster, arrival or [])
                targets = _preferred_targets(monster, _passing_over_hidden(session, reachable))
            else:
                reachable = _reachable_targets(session, monster, pool)
                targets = _preferred_targets(monster, _passing_over_hidden(session, reachable))
                if not targets:
                    actions.append(MonsterAction(monster_id=monster.id, kind="hold"))
                    continue
            if targets:
                target = targets[stream.randbelow(len(targets))]
                routine = _pick_routine(monster, stream)
                actions.append(MonsterAction(monster_id=monster.id, kind="melee", target_id=target.id, routine=routine))
        return actions


class NpcPartyPolicy:
    """The default [`ActionPolicy`][osrlib.crawl.battle.ActionPolicy] for a group of NPC adventurers.

    The session uses this policy for a group of NPC adventurers, rather than monsters, unless you
    register another one for it in `session.action_policies`. The OSE SRD gives no tactics for a
    party of adventurers on the other side, so osrlib supplies these. They're one of the entries in
    the [adaptations register](https://mmacy.github.io/osrlib-python/adaptations/).

    In the list below, the NPC group is the group this policy chooses for, and the player party is
    the party your players control. Each living NPC takes the first of these actions that applies:

    1. A caster with a memorized healing spell heals the NPC group's most wounded member who is
       below half their hit points: the one with the lowest ratio of current to maximum hit points.
       Of two with the same ratio, it heals the one that comes first in the group's order. It passes
       over another member who is invisible, because an invisible combatant can't be targeted, but it can heal
       itself while invisible. A caster
       who can't cast it, for example because they're silenced, takes the next action that applies.
    2. An NPC below half their hit points, in a group where no caster casts a healing spell this
       round under the first rule, drinks a healing potion they carry. This is the only item these tactics use.
    3. A caster with a memorized spell that deals damage, like *magic missile*, casts it at the
       player party. Spells the referee resolves by hand don't count. The caster picks the
       highest-level spell, with ties broken by spell id. An area spell catches the player party's
       ranks toward the NPC group from the front, as many ranks as its size covers. For a spell with
       one target, the caster picks a member at random from the first row of the player party's
       ranks toward the NPC group, leaving out invisible members and members beyond the spell's
       range. A spell that shoots more than one missile at higher levels, such as *magic missile*,
       aims every missile at that member. A caster in a stationary *silence* skips spellcasting.
       Otherwise the caster casts only a spell that
       [`validate_cast`][osrlib.core.spells.validate_cast] accepts with those targets and that
       distance, measured where everyone stands when the round starts, before the NPC group's
       close. When `validate_cast` refuses the cast at every member, for example because every
       member is beyond the spell's range, the caster takes the next action that applies.
    4. An NPC with a missile weapon shoots while every member of the player party it can see is
       farther than [`MELEE_RANGE_FEET`][osrlib.crawl.battle.MELEE_RANGE_FEET] from the NPC group.
       It picks its target at random from the first row of the player party's ranks toward the NPC
       group, leaving out invisible members and members beyond the long range of every missile
       weapon the NPC wields. The shot's range band is that member's own distance to the NPC group.
       So the members in front screen the members behind them from arrows as well as from blades.
       When no member of that row is within long range, the NPC closes instead. A weapon that fires ammunition, such
       as a bow, counts only while the NPC carries ammunition it fires, so an NPC with nothing to fire closes too.
       Each shot uses up one unit. An NPC fires enchanted ammunition first, such as an elf's arrows +1, then plain
       ammunition, then any other ammunition the weapon fires, such as silver tipped arrows. It never identifies an
       enchanted stack, so the attack event names the plain weapon.
    5. Otherwise, the NPC closes, and attacks in melee in the same round when the group's move
       brings a member within reach. It picks its target at random from the NPC group's front rank,
       the members [`group_front_rank`][osrlib.crawl.battle.group_front_rank] lists, leaving out
       invisible members. Like a monster, it passes over a member turned to stone while a target
       that isn't stone is in reach. Unlike a ghoul or a thoul, it doesn't pass over a paralysed
       member.
    6. An NPC within reach of the player party that would take no action under the fifth rule, because it has no
       member to attack or no place to strike, shakes awake
       a member of the NPC group whom a *sleep* spell put to sleep, with a
       [`MonsterAction`][osrlib.crawl.battle.MonsterAction] of the kind `"wake"`. Each NPC wakes the first sleeper in
       the group's order that no other NPC wakes this round, and an NPC with no sleeper left to wake acts under the
       fifth rule. The OSE
       SRD's Sleep page says "Enchanted creatures can be forcefully awakened (e.g. by slapping)." An NPC never gives up
       a heal, a potion, a cast, a shot, or an attack to wake a sleeper, and the choice takes no draw.

    Like a monster, an NPC who picks one member to cast at, shoot at, or attack passes over a thief
    whose hide in shadows roll passed, as
    [`BattleState.hiding`][osrlib.crawl.battle.BattleState.hiding] records, while it can pick another
    member who isn't turned to stone, and finds the thief when every other member it could pick is
    stone or none is left.

    The party's melee reaches the NPC group's first living members, up to the formation width.
    NPCs use the same places to strike as monsters (see
    [`MonsterAction.kind`][osrlib.crawl.battle.MonsterAction.kind]). Every NPC can heal, drink, cast, or shoot from
    wherever it stands, as the party's back ranks can.

    NPCs declare their spells at the start of the round. An attack that hits or a failed saving throw can disrupt an
    NPC's spell, as it can a player character's, because the OSE SRD's rule applies to both sides. When an NPC's spell
    comes up, the session checks the area, target and `validate_cast` again. A stationary *silence* that reached
    the caster makes the spell fizzle with `magic.cast.silenced_area`. A spell that something else in the round made
    illegal, such as a target member's retreat out of the spell's range, fizzles as a player character's does: the NPC
    loses the memorized copy, and a [`SpellDisruptedEvent`][osrlib.core.events.SpellDisruptedEvent] at
    `magic.cast.fizzled` states the rejection code in its `reason`. A spell whose target has died since gives
    `magic.cast.unknown_target`, and one whose target has turned invisible gives `battle.declaration.invisible_target`,
    the codes a player character's cast fizzles with. The session skips a shot or a melee attack at a member who has
    turned invisible, and the skip takes no draw. The session declares a cast that a policy of your own chooses only
    when the rules allow it as the round starts, so a cast the rules refuse then isn't declared, and the NPC keeps the
    copy. NPCs choose all their actions then, so an NPC whom the party puts to sleep, paralyses, or turns to stone
    before the NPCs act does nothing that round. Every random choice comes from the
    [`MONSTER_ACTION_STREAM`][osrlib.crawl.session.MONSTER_ACTION_STREAM].

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.battle import NpcPartyPolicy
        from osrlib.crawl.commands import (
            BattleDeclaration,
            EngageBattle,
            EnterDungeon,
            ResolveBattleRound,
            SpawnNpcParty,
        )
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
        # A corridor seven cells long, so the party sees 60 feet down it.
        corridor = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 7)}
        level = LevelSpec(number=1, width=7, height=1, entrance=(0, 0), edges=corridor)
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hild]), adventure, seed=7)
        session.execute(EnterDungeon(dungeon_id="crypt"))
        session.execute(SpawnNpcParty(party_kind="basic", distance_feet=60))
        session.execute(EngageBattle())

        # Use the default tactics, and record each round's choices for a referee screen.
        class LoggedNpcPolicy:
            def __init__(self) -> None:
                self.default = NpcPartyPolicy()
                self.log: list[list[str]] = []

            def choose(self, session, group, stream):
                actions = self.default.choose(session, group, stream)
                self.log.append([action.kind for action in actions])
                return actions

        policy = LoggedNpcPolicy()
        session.action_policies[session.encounter.groups[0].id] = policy
        session.execute(ResolveBattleRound(declarations=(BattleDeclaration(character_id=hild.id, action="hold"),)))

        # The fighters close. So do the magic-users, because a thrown dagger reaches only 30 feet. The elf's
        # bow and the halfling's sling reach past 60 feet, so they shoot.
        print(policy.log)
        # [['close', 'close', 'close', 'close', 'npc_shoot', 'npc_shoot']]
        ```
    """

    def choose(self, session, group, stream) -> list[MonsterAction]:
        """Choose this round's actions for one group of NPC adventurers.

        The session calls this for you at the start of each round. Call it yourself only from a
        policy of your own that wraps this one, and pass on the arguments your `choose` received. A
        call from anywhere else draws from the session's stream outside any command, so a replay of
        the command log no longer matches the game.

        Args:
            session (osrlib.crawl.session.GameSession): The running session.
            group (osrlib.crawl.encounter.EncounterGroup): The group to choose for.
            stream (osrlib.core.rng.RngStream): The
                [`MONSTER_ACTION_STREAM`][osrlib.crawl.session.MONSTER_ACTION_STREAM] stream.

        Returns:
            The [`MonsterAction`][osrlib.crawl.battle.MonsterAction]s for each living member that
            can act, in the group's member order: one action, or a `close` followed by a `melee`
            when the group's move will bring a member within reach. Incapacitated or charmed members get none,
            and so do confused members that didn't make the round's confusion save.
        """
        actions: list[MonsterAction] = []
        living = _opponents(session, group)
        placement = _placement(session)
        nearest = _nearest_seen_distance(session, group, placement)
        first_row = _passing_over_hidden(session, _first_row_seen(session, group, placement))
        pool = _seen(session, _reachable_front_rank(group, placement))
        arrival: list | None = None  # the targets once the group's close is made, worked out at its first close
        catalog = session._all_spells
        cures = {npc.id: _npc_cure_action(session, group, npc, living, catalog) for npc in living}
        cure_available = any(action is not None for action in cures.values())
        # The band's members whom a *sleep* spell put to sleep, in group order, for the members with nothing else to do.
        sleepers = [npc for npc in living if _waking._sleeper_rejection(session, npc) is None]
        for npc in living:
            if incapacitated(npc) or _by_table(session, npc):
                continue
            cure = cures[npc.id]
            if cure is not None:
                actions.append(cure)
                continue
            if npc.current_hp * 2 < npc.max_hp and not cure_available:
                potion = _npc_healing_potion(npc)
                if potion is not None:
                    actions.append(MonsterAction(monster_id=npc.id, kind="npc_drink", item_id=potion.instance_id))
                    continue
            offense = _npc_offensive_spell(npc, catalog)
            if offense is not None:
                spell, mode = offense
                usage = spell.mode(mode)
                target_id = None
                if usage.targeting is None or usage.targeting.mode is TargetingMode.AREA:
                    castable = not _npc_cast_rejections(session, npc, group, spell, usage, None)
                else:
                    # Only the members the cast can reach are candidates, so the draw is over the same list as
                    # before whenever every member of the row is in range.
                    candidates = [
                        member
                        for member in first_row
                        if not _npc_cast_rejections(session, npc, group, spell, usage, member)
                    ]
                    castable = bool(candidates)
                    if candidates:
                        target_id = candidates[stream.randbelow(len(candidates))].id
                if castable:
                    actions.append(
                        MonsterAction(
                            monster_id=npc.id, kind="npc_cast", target_id=target_id, spell_id=spell.id, spell_mode=mode
                        )
                    )
                    continue
            if nearest > MELEE_RANGE_FEET:
                # A shot needs a member within the long range of a missile weapon the NPC wields.
                in_range = [
                    member
                    for member in first_row
                    if _npc_wielded(
                        npc, missile=True, distance_feet=_member_distance(session, member.id, group), session=session
                    )
                    is not None
                ]
                if in_range:
                    target = in_range[stream.randbelow(len(in_range))]
                    actions.append(MonsterAction(monster_id=npc.id, kind="npc_shoot", target_id=target.id))
                    continue
                actions.append(MonsterAction(monster_id=npc.id, kind="close"))
                if arrival is None and not cannot_move(npc):
                    # The session moves the group by the first close of a member who can move.
                    arrival = _seen_after_close(session, group, placement, _group_close_rate(session, group, npc))
                reachable = _reachable_targets(session, npc, arrival or [])
                targets = _passing_over_statues(_passing_over_hidden(session, reachable))
            else:
                reachable = _reachable_targets(session, npc, pool)
                targets = _passing_over_statues(_passing_over_hidden(session, reachable))
                if sleepers and (not targets or not _has_melee_place(session, npc, group)):
                    # An NPC with no one to strike, or behind the band's front rank, whose melee the session would
                    # skip, wakes a sleeper of the band instead.
                    actions.append(MonsterAction(monster_id=npc.id, kind="wake", target_id=sleepers.pop(0).id))
                    continue
                if not targets:
                    actions.append(MonsterAction(monster_id=npc.id, kind="hold"))
                    continue
            if targets:
                target = targets[stream.randbelow(len(targets))]
                actions.append(MonsterAction(monster_id=npc.id, kind="melee", target_id=target.id))
        return actions


def _average_damage(routine: AttackRoutine) -> Fraction:
    """The routine's average damage over all its attacks, as an exact fraction. An attack with no damage counts 0.

    A dice expression's average is halfway between its lowest and highest totals. A fixed amount counts as itself,
    and a choice of fixed amounts, such as an insect swarm's 2 or 4, as their mean.
    """
    total = Fraction(0)
    for attack in routine.attacks:
        if attack.damage is not None:
            expression = parse(attack.damage)
            each = Fraction(_lowest_total(expression) + _highest_total(expression), 2)
        elif attack.fixed_damage is not None:
            each = Fraction(attack.fixed_damage)
        elif attack.fixed_damage_options:
            each = Fraction(sum(attack.fixed_damage_options), len(attack.fixed_damage_options))
        else:
            each = Fraction(0)
        total += each * attack.count
    return total


def _shoots_rather_than_closes(session, monster, group, placement: _Placement, arrival: list | None) -> bool:
    """Whether the default policy has a monster with a ranged routine shoot this round instead of closing.

    It shoots when the group's close can't bring a member within the monster's reach this round, or when its best
    ranged routine's average damage is at least its best melee routine's, among the routines `_pick_routine`
    chooses from. `arrival` is the members the group's close reaches when an earlier monster's close already decided
    the move, and None when this monster's close would make it, at its own rate. A monster with no ranged routine
    gets True, so the caller asks `_monster_shot`, which returns None for it before any draw. The call reads state
    and takes no draw.
    """
    routines = monster.template.attacks
    ranged = [routine for routine in routines if routine.use is not RoutineUse.SPECIAL and _ranged_routine(routine)]
    if not ranged:
        return True
    if arrival is None:
        if cannot_move(monster):
            return True
        arrival = _seen_after_close(session, group, placement, _group_close_rate(session, group, monster))
    if not _reachable_targets(session, monster, arrival):
        return True
    melee = [routine for routine in routines if routine.use in _PICKED_ROUTINE_USES]
    best_melee = max((_average_damage(routine) for routine in melee), default=Fraction(0))
    return max(_average_damage(routine) for routine in ranged) >= best_melee


def _monster_shot(
    session, monster, group, first_row: list, stream, geometry: _Geometry | None = None
) -> MonsterAction | None:
    """Return the default policy's `shoot` for a monster with a ranged routine, or None when it makes no shot.

    The routines it can shoot are the ones `_ranged_routine` accepts that aren't `SPECIAL`, whatever their `use`.
    The target is a member of `first_row` at whom one of them passes `_shot_rejected`, picked with equal chance, and
    then the routine is one of those that reach that member, with equal chance when there's more than one. A monster
    with no ranged routine returns None before any check, so it draws nothing here. `geometry` measures the shots,
    and defaults to the abstract battle's.
    """
    routines = [
        index
        for index, routine in enumerate(monster.template.attacks)
        if routine.use is not RoutineUse.SPECIAL and _ranged_routine(routine)
    ]
    if not routines:
        return None
    placement = geometry if geometry is not None else _placement(session)
    reaching = {
        member.id: [
            index for index in routines if not _shot_rejected(session, monster, member, group, placement, index)
        ]
        for member in first_row
    }
    targets = [member for member in first_row if reaching[member.id]]
    if not targets:
        return None
    target = targets[stream.randbelow(len(targets))]
    options = reaching[target.id]
    routine = options[0] if len(options) == 1 else options[stream.randbelow(len(options))]
    return MonsterAction(monster_id=monster.id, kind="shoot", target_id=target.id, routine=routine)


def _memorized_spell(catalog: SpellCatalog, spell_id: str) -> SpellTemplate | None:
    """Return the catalog's spell for a memorized copy, or None for a spell the catalog doesn't have.

    NPC adventurers skip copies with no definition. They can cast spells defined in another
    adventure when the game has those definitions.
    """
    try:
        return catalog.get(spell_id)
    except ValueError:
        return None


def _npc_cure_action(session, group, npc, living, catalog) -> MonsterAction | None:
    """Return the cure an NPC adventurer casts this round, or None when it casts none.

    The NPC casts its first healing spell at the group's most wounded member below half their hit points that the
    cast can name, so it passes over another member who is invisible but can heal itself while invisible (see
    `_npc_target_rejection`). It casts
    when it can act, isn't confused, and `validate_cast` accepts the cast (see `_npc_cast_rejections`). `NpcPartyPolicy`
    asks this of every member before it decides whether a wounded member drinks a potion, so a cure that a silenced,
    sleeping, or confused cleric can't cast doesn't stop the group's potions. The call reads state and takes no draw.
    """
    if incapacitated(npc) or _by_table(session, npc):
        return None
    cure = _npc_cure_spell(npc, catalog)
    wounded = [
        member
        for member in living
        if member.current_hp * 2 < member.max_hp and _npc_target_rejection(session, npc, member) is None
    ]
    if cure is None or not wounded:
        return None
    # `min` keeps the first of equal members, so a tie goes to the one first in the group's order.
    target = min(wounded, key=lambda member: member.current_hp / member.max_hp)
    spell, mode = cure
    if _npc_cast_rejections(session, npc, group, spell, spell.mode(mode), target):
        return None
    return MonsterAction(monster_id=npc.id, kind="npc_cast", target_id=target.id, spell_id=spell.id, spell_mode=mode)


def _npc_cure_spell(npc, catalog):
    """The first memorized copy of a healing spell, with its healing mode."""
    for copy in getattr(npc, "memorized_spells", ()):
        spell = _memorized_spell(catalog, copy.spell_id)
        if copy.reversed or spell is None:
            continue
        for mode in spell.modes:
            if not mode.manual and mode.effect is not None and mode.effect.kind == "heal":
                return spell, mode.key
    return None


def _npc_offensive_spell(npc, catalog):
    """The best memorized attack spell osrlib resolves without a referee: highest level first, ties by id."""
    best = None
    for copy in getattr(npc, "memorized_spells", ()):
        spell = _memorized_spell(catalog, copy.spell_id)
        if copy.reversed or spell is None:
            continue
        for mode in spell.modes:
            if mode.manual or mode.effect is None or mode.effect.kind != "damage":
                continue
            key = (-spell.level, spell.id)
            if best is None or key < best[0]:
                best = (key, spell, mode.key)
            break
    if best is None:
        return None
    return best[1], best[2]


def _npc_healing_potion(npc):
    for instance in npc.inventory.all_instances():
        if isinstance(instance, MagicItemInstance):
            template = magic_item_template(instance)
            is_heal = template.effect is not None and template.effect.kind == "healing"
            if is_heal and template.category.value == "potion":
                return instance
    return None


def _npc_wielded(npc, *, missile: bool, distance_feet: int | None = None, session=None):
    """The wielded weapon an NPC uses for a missile or a melee attack, either a template or a magic instance.

    Of the wielded weapons that make the attack, the first enchanted one comes first, then the first of the rest. A
    cursed sword counts, because the OSE SRD's Swords page says a character under its curse "will favour the sword
    and use it whenever possible". An item with no combat stats, such as a wand, is never the weapon.

    With `distance_feet`, a missile weapon counts only when the distance is within its long range, as
    `validate_attack` refuses a party member's shot past it with `combat.attack.out_of_range`. The distance is the
    target member's own distance to the NPC's group, which also sets the range band when the attack resolves (see
    `_resolve_npc_attack`). Without it, the choice doesn't depend on distance.

    For a missile attack, a weapon that needs ammunition, such as a bow, counts only while the NPC carries a unit it
    fires (see `_npc_ammunition`). So an NPC with nothing to fire doesn't shoot, and `NpcPartyPolicy` closes instead.
    The weapons that need ammunition are those `_launcher_ids` lists for `session`, or for the built-in catalog
    without one.
    """
    first = None
    for instance in npc.inventory.wielded:
        attack = instance if isinstance(instance, MagicItemInstance) else instance.template
        facet = _declaration_facet(attack)
        if facet is None:
            continue
        qualities = getattr(facet, "qualities", ())
        if missile:
            if WeaponQuality.MISSILE not in qualities:
                continue
            context = AttackContext(
                distance_feet=distance_feet, range_scale=_range_scale(session) if session is not None else 1
            )
            if _range_band_modifier(attack, context) is None:
                continue
            if _needs_ammunition(session, attack) and _npc_ammunition(npc, attack, context) is None:
                continue
        elif WeaponQuality.MELEE not in qualities and WeaponQuality.MISSILE in qualities:
            continue
        if _enchanted_weapon(instance):
            return attack
        if first is None:
            first = attack
    return first


def _preferred_targets(monster: MonsterInstance, targets: list) -> list:
    """Narrow the targets a monster can reach to the ones `ScriptedPolicy` lets it pick.

    First `_passing_over_statues` drops the statues. Then a ghoul or thoul, whose `paralysis` ability
    has `attacks_others`, also drops paralysed members while a target that is neither paralysed nor
    stone is in reach. The targets stay in order. A list with no paralysed or petrified member
    comes back unchanged, so the policy's draw over it stays the same.
    """
    targets = _passing_over_statues(targets)
    if _attacks_others(monster):
        active = [
            target
            for target in targets
            if not has_condition(target, Condition.PARALYSED) and not has_condition(target, Condition.PETRIFIED)
        ]
        if active:
            return active
    return targets


def _passing_over_hidden(session, targets: list) -> list:
    """Leave out the hiding members whose hide in shadows roll passed, while another target is left.

    `BattleDeclaration.back_stab` states the rule. The monsters haven't noticed such a member, so when the session
    or a built-in policy picks one member for a monster or an NPC adventurer to attack, shoot at, cast at, or
    breathe on, it passes them over. A member turned to stone is never another member the monster could pick,
    so when every other target is stone, only the unnoticed members come back, and the monster finds them. When
    every target is unnoticed, the whole list comes back. A member whose roll failed has been noticed and stays
    in the list. The targets stay in order, and with nobody hiding the list comes back unchanged, so a draw over
    it stays the same. The call reads state and takes no draw.
    """
    hiding = session.battle.hiding if session.battle is not None else {}
    if not hiding:
        return targets
    unnoticed = [target for target in targets if hiding.get(target.id, False)]
    if not unnoticed:
        return targets
    others = [target for target in targets if not hiding.get(target.id, False)]
    if any(not has_condition(target, Condition.PETRIFIED) for target in others):
        return others
    return unnoticed


def _passing_over_statues(targets: list) -> list:
    """Leave out the members turned to stone while a target that isn't stone is in reach.

    Both `ScriptedPolicy` and `NpcPartyPolicy` use this. When every target is stone, the whole list
    comes back, so the attacker picks a statue instead of holding. The targets stay in order.
    """
    standing = [target for target in targets if not has_condition(target, Condition.PETRIFIED)]
    return standing or targets


def _attacks_others(monster: MonsterInstance) -> bool:
    """Whether the monster turns from the members it paralyses, as the ghoul's and the thoul's entries say."""
    ability = _hit_effect_ability(monster.template, "paralysis")
    return ability is not None and _flag_param(ability.params, "attacks_others")


_PICKED_ROUTINE_USES = frozenset({RoutineUse.PRIMARY, RoutineUse.ALTERNATIVE})
"""The routine uses `ScriptedPolicy` picks among. A game's own policy picks a situational or special routine."""


def _pick_routine(monster: MonsterInstance, stream) -> int | None:
    """Pick the routine a melee action uses, with equal chance among the monster's primary and alternative routines.

    A monster with fewer than two such routines makes no random roll and gets None, which resolves its
    first routine. So the stream advances only for a monster that has a choice to make.
    """
    candidates = [
        index for index, routine in enumerate(monster.template.attacks) if routine.use in _PICKED_ROUTINE_USES
    ]
    if len(candidates) < 2:
        return None
    return candidates[stream.randbelow(len(candidates))]


def _breath_reaches(session, params: Mapping[str, Any], group, placement: _Placement) -> bool:
    """Whether a breath with these `breath_weapon` params would reach anyone, as `_resolve_breath` picks its targets.

    A breath that hits one target reaches someone while the first row toward the group has a member the monsters can
    see (see `_first_row_seen`). An area breath reaches the rows its footprint covers (see `_area_rows`), and its
    shape always has a size, because a template whose area breath has none is refused when it's built. The call reads
    state and takes no draw.
    """
    if str(params.get("targeting")) == "single":
        return bool(_first_row_seen(session, group, placement))
    return bool(_area_rows(group, placement, str(params.get("shape", "cone")), params))


def _breath_usable(monster: MonsterInstance, distance_feet: int, *, range_scale: Literal[1, 3] = 1) -> bool:
    if validate_breath(monster):
        return False
    ability = monster.template.ability("breath_weapon")
    if ability is None:  # unreachable: validate_breath rejected the tagless monster
        return False
    length_feet = _optional_whole_number_param(ability.params, "length_feet")
    return (length_feet is None or distance_feet < length_feet) and _breath_in_range(
        ability.params, distance_feet, range_scale
    )


def _breath_in_range(params: Mapping[str, Any], distance_feet: int, range_scale: Literal[1, 3]) -> bool:
    """Whether a breath with these `breath_weapon` params reaches `distance_feet`, by its `range_feet`.

    A sea dragon can spit 100 feet in a dungeon or 300 on a hex. The diameter stays at 20 feet.
    A breath with no `range_feet` has no range limit here. The distance is the nearest member the group can
    see (see `_nearest_seen_distance`). The call reads state and takes no draw.
    """
    range_feet = _optional_whole_number_param(params, "range_feet")
    return range_feet is None or distance_feet <= _scaled_feet(range_feet, range_scale)


def _living_monsters(session, group) -> list:
    """The group's living combatants, monsters or NPC adventurers alike."""
    return [
        session.combatant(monster_id)
        for monster_id in group.monster_ids
        if not has_condition(session.combatant(monster_id), Condition.DEAD)
    ]


def _opponents(session, group) -> list:
    """The living monsters and NPCs that still oppose the party, in group order.

    A charmed creature sits out the fight. It stays with its group, so it can still be caught in an area
    spell, resume fighting if the charm ends, or survive a keyed encounter.
    """
    return [monster for monster in _living_monsters(session, group) if not has_condition(monster, Condition.CHARMED)]


def _turning_candidates(session, geometry: _Geometry | None = None, turner_id: str | None = None) -> list:
    """The monsters a turning reaches: the living members of every group that hasn't fled.

    The order is the encounter's group order, then each group's monster order, so a replay passes them
    to [`turn_undead`][osrlib.core.spells.turn_undead] in the same order. With `geometry` and `turner_id`, it's those
    that `geometry.turns` says the turner's turning reaches, which in an abstract battle is all of them.
    """
    return [
        monster
        for group in session.encounter.groups
        if not group.fled
        for monster in _living_monsters(session, group)
        if geometry is None or turner_id is None or geometry.turns(session, turner_id, monster)
    ]


FIGHTER_FRONTAGE_FEET = 5
"""The width, in feet, that one combatant needs to fight side by side with the next.

In a dungeon, divide the width of the space by this number. Two members fit abreast in
a ten-foot corridor, and a room fits as many as its shorter side allows. A party that chose its
[`Party.columns`][osrlib.crawl.party.Party.columns] stands no wider than that. The session rejects a
melee attack declared by a member within reach of a group but outside its front rank with
`battle.declaration.not_in_front_rank`. The rank check doesn't apply to missile attacks, so the back
ranks can still shoot. In a dungeon each monster group's front rank is as wide as the space.
On a hex, enemies able to strike share four more places than there are members in the row facing
them, as [`MonsterAction.kind`][osrlib.crawl.battle.MonsterAction.kind] describes. Each group
still presents its own front rank to the party.

The SRD gives one number for this and leaves the rest to the referee: "The referee should judge
the number of opponents that can attack a single combatant, bearing in mind the combatant's size
and the available space around them. **10' passage:** Enough space for at most 2-3 characters to
fight side-by-side." osrlib uses the low end of that range, two in ten feet, or five feet each,
and applies it to the space the party is standing in.

Turning off `formation_width_limit` removes the cap on enemies in melee. The party still keeps
any width the players chose. On a hex each five feet across an area covers one creature, even
with the flag off.
"""


def _fighting_space(level, position: Position) -> set[Position]:
    """The cells the party can form a line across, flooded out from where it stands.

    The flood crosses open edges only. It stops at a wall. It stops at a door,
    because a doorway is a threshold rather than room to fight abreast. It stops
    between a cell of an area and a cell of no area, which is what keeps a room's
    open mouth onto a corridor from counting the corridor as part of the room.
    Corridor cells belong to no area, so the flood's connectivity is what separates
    one passage from another.

    An open edge between two areas is open floor, so the flood crosses it. An area
    is a unit of the adventure's key, such as a cell cut out of a room for a prompt
    or a trap, and the floor around it is the same room. So a room cut into several
    areas that join by open edges is one space, as wide as the room.

    Args:
        level (osrlib.crawl.dungeon.LevelSpec): The level being fought on.
        position: The cell the party occupies.

    Returns:
        The connected cells of that one space, including `position`.
    """
    keyed = level.area_at(position) is not None
    seen = {position}
    frontier = [position]
    while frontier:
        cell = frontier.pop()
        for direction in Direction:
            if level.edge(cell, direction).kind is not EdgeKind.OPEN:
                continue
            step = direction.vector
            neighbour = (cell[0] + step[0], cell[1] + step[1])
            if neighbour in seen or not level.in_bounds(neighbour):
                continue
            if (level.area_at(neighbour) is not None) is not keyed:
                continue
            seen.add(neighbour)
            frontier.append(neighbour)
    return seen


def _frontage_cells(level, position: Position) -> int:
    """How thick the party's fighting space is, in cells.

    The measure is the widest square of unbroken space that includes the party's
    cell: how much room there is here, not how far the space reaches. A passage
    one cell wide gives one however long it runs, and gives one at a crossroads
    too, where two such passages meet and the floor is still ten feet across in
    every direction. A room gives its shorter side, and an irregular cave gives
    whatever it offers around the party.

    Reach is the wrong measure and looks right on rooms: for a rectangle the
    shorter run through a cell *is* the shorter side, so measuring runs agrees
    everywhere it is tested on rooms and then reports a corridor junction as a
    fifty-foot hall.

    Args:
        level (osrlib.crawl.dungeon.LevelSpec): The level being fought on.
        position: The cell the party occupies.

    Returns:
        The square's side in cells, at least 1.
    """
    space = _fighting_space(level, position)
    x, y = position
    side = 1
    while True:
        wider = side + 1
        corners = ((left, top) for left in range(x - wider + 1, x + 1) for top in range(y - wider + 1, y + 1))
        if not any(
            all((left + dx, top + dy) in space for dx in range(wider) for dy in range(wider)) for left, top in corners
        ):
            return side
        side = wider


def _outdoor_columns(session) -> int:
    """Limit a row to the living members. Party.ranks needs a positive width even as the last member falls."""
    return min(session.party.columns or 3, max(1, len(session.party.living_members())))


def _formation_width(session) -> int | None:
    """Rank width: how many combatants fit abreast in the party's frontage.

    On a hex this is the most enemies a full row can face. A shorter row offers fewer
    places to strike (see `_has_melee_place`). With `formation_width_limit` off there's no cap.
    """
    if not session.ruleset.formation_width_limit:
        return None
    if _party_location._location(session).kind == "wilderness":
        # The squares along the row's front and the two at each end.
        return _outdoor_columns(session) + 4
    from osrlib.crawl import _light

    level = _party_location._level(session)
    position = _party_location._position(session)
    # The frontage depends only on the level and the cell, and a level is frozen. So the session stores the last
    # frontage with the level and the cell it was measured on, because a player view and a battle round measure the
    # same cell again.
    kept = session._frontage
    if kept is not None and kept[0] is level and kept[1] == position:
        cells = kept[2]
    else:
        cells = _frontage_cells(level, position)
        session._frontage = (level, position, cells)
    frontage_feet = cells * _light._CELL_FEET
    return max(1, frontage_feet // FIGHTER_FRONTAGE_FEET)


def _rank_width(session) -> int | None:
    """How many members fit in a row. On a hex the living members stand at most three abreast by default.

    In a dungeon, `_formation_width` limits both the monsters' front rank and an area's footprint.
    The party's `columns` is the width the players chose, which the SRD leaves to them ("players may decide to move in
    a two-column formation"). So a narrow line puts fewer members in front and leaves the monsters' front rank as wide
    as before. With `columns` unset, this is the space's width. With the ruleset's `formation_width_limit` flag off,
    the space has no limit, so this is `columns`, or None when that's unset too. In town there's no space to measure,
    so it's `columns`. The call reads state and takes no draw.
    """
    columns = session.party.columns
    if not session.ruleset.formation_width_limit:
        return columns
    if _party_location._location(session).kind == "wilderness":
        return _outdoor_columns(session)
    space = _formation_width(session) if _party_location._location(session).kind == "dungeon" else None
    if columns is None:
        return space
    return columns if space is None else min(space, columns)


def _party_ranks(session) -> list[list]:
    """The living members cut into rows of the rank width in marching order, ignoring where each one stands.

    These are the ranks while every member stands on the party line, as they do outside a battle. They stand in
    for the ranks toward a group only where there's no group to measure toward (see `_ranks_toward_nearest`
    and `_ally_protection_bonus`). Every rule that measures reach reads the ranks toward each group by distance
    (see `_ranks_toward`).
    """
    return session.party.ranks(_rank_width(session))


def _ally_protection_bonus(session, defender, group=None) -> int:
    """The Ring of Protection 5' Radius: a rank-mate's ring shields the defender.

    The battle space has no adjacency finer than the rank, so "allies within 5'"
    is the defender's rank toward the attacking group: the members in the same
    row of the ranks toward it (see `_ranks_toward`), who stand at the same
    distance from it. A member who has closed on the group alone has no
    rank-mate there, and a member who stays behind isn't shielded by a ring
    worn in the front rank. With no group, every member counts as standing on
    the party line, so the rows are the marching-order ranks. The wearer's +1
    is counted with the rest of its equipped items, so this bonus comes only
    from allies' rings, and multiple rings never stack.

    Args:
        session (osrlib.crawl.session.GameSession): The battle's session.
        defender: The combatant under attack. A combatant in no rank gets no
            bonus.
        group: The group the attack comes from. For an attack with no
            attacking group, like a confused member's on a fellow member, pass
            the defender's nearest group. None reads the marching-order ranks.

    Returns:
        1 when a living rank-mate wears the radius ring, else 0.
    """
    if group is None:
        rows = [[member.id for member in rank] for rank in _party_ranks(session)]
    else:
        rows = _ranks_toward(group, _placement(session))
    defender_id = getattr(defender, "id", None)
    for row in rows:
        if defender_id not in row:
            continue
        for ally_id in row:
            if ally_id == defender_id:
                continue
            for ring in session.member(ally_id).inventory.rings:
                if magic_item_template(ring).params.get("radius_rank"):
                    return 1
        return 0
    return 0


def _reachable_targets(session, monster: MonsterInstance, pool: list) -> list:
    """Filter the pool down to the members a monster or NPC adventurer may start a melee with.

    A scroll of protection's ward bars the monsters it names from melee with the whole party (see
    `_ward_bars_monster`). *Protection from evil* bars a monster with one of the categories it lists from
    starting a melee with the warded member, when the two differ in alignment. That ban breaks for a target
    who has engaged the barred creature in melee, as the rules as written say. The default policies pick
    their targets from what this returns, and the monster block checks each melee attack with it again, so
    a policy that a game supplies can't get past either protection.
    """
    state = session.battle
    if _ward_bars_monster(session, monster):
        return []
    reachable = []
    for member in pool:
        barred = False
        for effect in session.ledger.active_on(member.id):
            bars = _melee_bar_categories(effect.definition.params)
            if not bars:
                continue
            categories = set(_categories(monster))
            if categories & set(bars) and alignments_differ(monster, member):
                if monster.id not in state.melee_engagements.get(member.id, []):
                    barred = True
                    break
        if not barred:
            reachable.append(member)
    return reachable


def _identify_worn_items(session, target) -> list[Event]:
    """Identify the worn enchanted armour, shields, and rings of a party member attacked in battle.

    Only a party member's items are identified, so an NPC adventurer that a confused fellow attacks identifies
    nothing.
    """
    if target.id not in {member.id for member in session.party.members}:
        return []
    from osrlib.crawl import _magic_items

    events: list[Event] = []
    inventory = target.inventory
    worn = [slot for slot in (inventory.worn_armour, inventory.shield) if slot is not None]
    worn.extend(inventory.rings)
    for instance in worn:
        if isinstance(instance, MagicItemInstance) and (not instance.identified or not instance.cursed_revealed):
            template = magic_item_template(instance)
            if not instance.identified or (template.cursed and not instance.cursed_revealed):
                events.extend(_magic_items._identify_item_events(session, target, instance))
    return events


def _group_front_rank(session, group) -> list[MonsterInstance]:
    """The group's first living opponents, in order. A charmed monster leaves room for the next to fight."""
    width = _formation_width(session)
    living = _opponents(session, group)
    return living if width is None else living[:width]


def _monster_pool(session, group) -> list[MonsterInstance]:
    """The monsters of the group's front rank that a party member's blow without a named target can go to.

    They're the front rank (see `_group_front_rank`) without the monsters whose invisibility keeps the party from
    striking them (see `_invisible_to_party`).
    """
    return [
        monster for monster in _group_front_rank(session, group) if not _invisible_to_party(session, monster, group)
    ]


def _party_sees_group(session, group) -> bool:
    """Whether a living member can see the group now, as `EncounterGroupView.seen_by` reports it.

    The call reads state and takes no draw.
    """
    placement = _placement(session)
    return bool(_members_seeing(session, group, placement, lit=_group_lit(session, group, placement)))


def _invisible_to_party(session, creature, group) -> bool:
    """Whether the creature's invisibility keeps the party from naming or striking it, a creature of `group`.

    An invisible creature can't be targeted. In a battle, though, a group that the living members can't see shows no
    conditions in the player view, because the players can't see what such a group is doing. There, the darkness
    already hides every creature of the group, and the session accepts an attack or a spell at any of them, so
    invisibility makes no difference: an invisible creature of such a group is named, struck, and judged as a visible
    one is (#602). So a refusal, a fizzle, or the choice of whom a blow goes to never shows the players that a
    creature they can't see is invisible. A creature of a group a member can see, a party member (whose `group` is
    `None`), and any creature outside a battle, where the view has no sight model, is kept out by its invisibility.
    The call reads state and takes no draw.
    """
    if not has_condition(creature, Condition.INVISIBLE):
        return False
    return group is None or session.battle is None or _party_sees_group(session, group)


NPC_PARTY_MORALE = 9
"""The morale score a group of NPC adventurers checks against, on the usual 2 to 12 scale.

Monsters have a morale score in their stat block, but adventurers in the OSE SRD don't, so osrlib
uses the score of the Veteran, the SRD's monster entry for a low-level fighter. This is an
adaptation, a place where osrlib commits to one reading of a rule the SRD leaves open. The
[adaptations register](https://mmacy.github.io/osrlib-python/adaptations/) lists each one. With a
score of 9, a group passes the check on a 2d6 total of 9 or less, after modifiers, and fails and flees on a
higher total.

The battle code reads this value directly, so every NPC adventurer group in the game checks against
the same score, and no group can have a different one.
"""


def _group_morale_score(session, group) -> int | None:
    """The group's usual morale score: the referee's ruling while one holds, else the template's or the NPCs'."""
    if group.morale_ruling is not None:
        return group.morale_ruling
    combatant = session.combatant(group.monster_ids[0])
    if getattr(combatant, "definition", None) is not None:
        return NPC_PARTY_MORALE
    return combatant.template.morale


_DUNGEON_MOVEMENT_DESCRIPTORS = frozenset({"flying", "gliding"})
"""The descriptors of the movement modes a monster can use in a dungeon besides its mode with no descriptor.

A mode with any other descriptor needs something the dungeon doesn't have: water for `"swimming"` and `"in water"`, the
monster's own webs for `"in webs"`, or a change of form for `"in human form"`. The adaptations register lists every
descriptor in the built-in data and the reading for each.
"""


_GROUND_SWARM_TEMPLATES = frozenset({"insect_swarm_2", "insect_swarm_3", "insect_swarm_4"})
"""The built-in templates that move in their first mode although they have a flying mode.

The OSE SRD's Insect Swarm page says "A swarm may be composed of creepers (e.g. spiders, ants, centipedes) or flyers
(e.g. bees, hornets)", so whether a swarm flies depends on what it's made of, and the template doesn't say. These
templates keep the ground rate they had before the flying rule. The adaptations register gives the reading.
"""


def _monster_movement_mode(template: MonsterTemplate) -> MovementMode:
    """The movement mode a monster closes, flees, and pursues in: the fastest one it can use in a dungeon.

    The usable modes are the one with no descriptor and those whose descriptor, ignoring case, is in
    `_DUNGEON_MOVEMENT_DESCRIPTORS`. When two usable modes are equally fast, the one printed first counts. A template
    with no usable mode, such as one that only swims, moves in the first mode printed, and so does a built-in insect
    swarm, as `_GROUND_SWARM_TEMPLATES` says. `_encounter_rate`,
    `_group_run_rate`, and through it every chase rule read this, so a monster moves at one rate in a battle and a
    chase. The call draws nothing.
    """
    if template.id in _GROUND_SWARM_TEMPLATES:
        return template.movement[0]
    usable = [
        mode
        for mode in template.movement
        if mode.descriptor is None or mode.descriptor.strip().lower() in _DUNGEON_MOVEMENT_DESCRIPTORS
    ]
    if not usable:
        return template.movement[0]
    return max(usable, key=lambda mode: mode.rate_feet)


def _encounter_rate(member_or_monster, session) -> int:
    """Return feet per round before haste, tripling the usual encounter rate on a wilderness hex, except on a grid."""
    if isinstance(member_or_monster, MonsterInstance):
        rate = _monster_movement_mode(member_or_monster.template).encounter_rate_feet
    else:
        rate = _party_members._member_movement_rate(session, member_or_monster) // 3
    return _scaled_feet(rate, _range_scale(session))


def _haste_multiplier(session, entity_id: str, key: str) -> int:
    multiplier = 1
    for effect in session.ledger.active_on(entity_id):
        value = _optional_whole_number_param(effect.definition.params, key)
        if value is not None:
            multiplier = max(multiplier, value)
    return multiplier


def _curse_ability(monster):
    """The monster's `curse` ability that a battle plays, one that isn't manual, or `None`."""
    ability = monster.template.ability("curse") if isinstance(monster, MonsterInstance) else None
    return None if ability is None or ability.manual else ability


def _curse_terms_of(monster) -> tuple[int, SaveCategory]:
    """The number of casters and the save category of a curse the monster can make, which `_curse_ability` found."""
    from osrlib.core.monsters import _curse_terms

    ability = _curse_ability(monster)
    assert ability is not None, "the caller found the monster's curse"
    needed, save = _curse_terms(ability.params)
    return needed, SaveCategory(save)


def _can_join_curse(session, monster) -> bool:
    """Whether a monster can take part in its group's curse now: it acts, and its state allows an attack."""
    return (
        _curse_ability(monster) is not None
        and not incapacitated(monster)
        and not has_condition(monster, Condition.CHARMED)
        and not _by_table(session, monster)
        and not _shaken(monster)
        and not _cannot_attack(session, monster)
    )


def _curse_plan(session, group) -> tuple[frozenset[str], frozenset[str]]:
    """The monsters that lead a curse under `ScriptedPolicy`, and every monster that takes part in one.

    The group's living monsters that can join a curse (see `_can_join_curse`) make one curse for each full set of the
    ability's `casters`, in the group's order, and the first of each set leads it. So ten sprites make two curses and
    nine make one. The call draws nothing.
    """
    able = [monster for monster in _living_monsters(session, group) if _can_join_curse(session, monster)]
    if not able:
        return frozenset(), frozenset()
    needed, _ = _curse_terms_of(able[0])
    full = len(able) // needed * needed
    return frozenset(monster.id for monster in able[:full:needed]), frozenset(monster.id for monster in able[:full])


def _curse_casters(session, group, actor, spent: Collection[str]) -> list | None:
    """The monsters that curse together with `actor`, `actor` first, or `None` when too few can.

    The curse needs as many casters as its `casters` param says, the sprite's five. They're `actor` and the next
    living monsters of the group, in the group's order, that can join (see `_can_join_curse`) and haven't carried out
    their action this round. The call draws nothing.
    """
    needed, _ = _curse_terms_of(actor)
    others = [
        monster
        for monster in _living_monsters(session, group)
        if monster.id != actor.id and monster.id not in spent and _can_join_curse(session, monster)
    ]
    if len(others) < needed - 1:
        return None
    return [actor, *others[: needed - 1]]


def _resolve_curse(session, group, casters, target) -> list[Event]:
    """Resolve a curse that `casters` make together at a party member: no attack roll, and a save.

    The sprite's page says "Five sprites can collectively curse a target (no attack roll; save versus spells). The
    effect is determined by the referee". A player-visibility `JointSpellEvent` names the casters, their group, and the
    target,
    and the target saves in the ability's category on the combat stream, as a save against magic. On a failed save,
    a referee-visibility `HitEffectDueEvent` names the first caster, the target, and the `curse` effect, and the
    session applies nothing, because the referee decides the effect.
    """
    lead = casters[0]
    _, save = _curse_terms_of(lead)
    events: list[Event] = [
        JointSpellEvent(
            caster_ids=tuple(caster.id for caster in casters),
            target_id=target.id,
            ability="curse",
            group_id=group.id,
            **_group_fields(session, group),
        )
    ]
    result = saving_throw(target, save, magical=True, source=lead, stream=session.streams.get(COMBAT_STREAM))
    events.extend(result.events)
    if not result.passed:
        events.append(HitEffectDueEvent(monster_id=lead.id, target_id=target.id, attack_name="curse", effect="curse"))
    # The curse is the casters' attack, so it ends their invisibility.
    for caster in casters:
        events.extend(_break_invisibility(session, caster))
    return events


def _haste_swings(session, actor) -> int:
    """How many times a monster's or an NPC adventurer's `melee`, `shoot`, or `npc_shoot` resolves this round.

    The OSE SRD's Haste page says "Subjects may make double the normal number of attacks per round", so a hasted
    monster rolls its whole attack routine twice, and a hasted NPC adventurer strikes or shoots twice, as a hasted
    party member's attack declaration resolves twice. A breath, a cast, a drink, a curse, and a wake resolve once,
    because the page says "The number of spells a subject may cast per round is not doubled" and "The use of devices
    such as wands is also not doubled". The call draws nothing.
    """
    return _haste_multiplier(session, actor.id, "attacks_multiplier")


def _side_move_multiplier(session, combatants) -> int:
    """*Haste*'s movement multiplier for a body that moves as one: the smallest of its combatants' multipliers.

    The OSE SRD's Haste page says "Subjects’ maximum movement rates are doubled". A party or a group moves at the
    pace of its slowest member, so the doubling applies only when every combatant in `combatants` is hasted. With
    no combatant it's 1. The party's formation moves and running rate and a group's close, flight, and running rate
    all read this. The call draws nothing.
    """
    return min((_haste_multiplier(session, combatant.id, "movement_multiplier") for combatant in combatants), default=1)


def _group_close_rate(session, group, mover) -> int:
    """How far a group closes in one round: `mover`'s encounter rate, doubled when every living member is hasted.

    `mover` is the group's member whose `close` moves the group. The default policy judges a close with this rate,
    and the round moves the group by it, so the two agree. The call draws nothing.
    """
    return _encounter_rate(mover, session) * _side_move_multiplier(session, _living_monsters(session, group))


# ---------------------------------------------------------------------- positions in an abstract battle


class _Geometry(Protocol):
    """Where the combatants stand, as the rules of reach, touch, sight, and light measure it.

    The helpers that measure a distance between a member and a group, or between two members, and are otherwise free
    of the abstract battle take one of these. `_Placement` is the abstract battle's: it measures distance in feet
    from the party line, and its front rank is the party's first row toward the group.
    """

    def distance(self, member_id: str, group) -> int:
        """How far apart the member and the group stand, in feet."""
        ...

    def between(self, member_id: str, other_id: str) -> int:
        """How far apart two members stand, in feet."""
        ...

    def in_front_rank(self, member_id: str, group) -> bool:
        """Whether the member stands where they can fight the group hand to hand, once within 5' of it."""
        ...

    def reaches(self, session, member_id: str, creature, group) -> bool:
        """Whether a melee blow from the member reaches this living creature of the group."""
        ...

    def front_rows(self, session) -> frozenset[str]:
        """The ids of the members who stand where they can't hide."""
        ...

    def cast_targets(self, session, declaration: BattleDeclaration, spell, mode) -> _CastTargets | None:
        """A spell's targets, the distance its range is checked against, and its refusals, or `None` off the grid.

        `_cast_targets` asks this first, after it has found the usage. An abstract battle answers `None`, and its own
        rules for named targets, areas, and Hit Dice budgets decide. A grid answers for every usage.
        """
        ...

    def device_area(self, session, declaration: BattleDeclaration, member, template) -> _DeviceArea | None:
        """The creatures a rod's, staff's, or wand's area covers, with its refusals, or `None` off the grid."""
        ...

    def turns(self, session, member_id: str, monster) -> bool:
        """Whether the member's turning reaches this living monster of a group that hasn't fled."""
        ...

    def silenced(self, session, member_id: str) -> bool:
        """Whether the member stands in a stationary *silence*, where nobody can cast."""
        ...

    def from_campfire(self, group) -> int:
        """How far the group stands from the party's campfire, in feet."""
        ...


_CastTargets = tuple[list, int | None, list[Rejection]]
"""What `_cast_targets` returns: the targets, the distance a spell's range is checked against, and the refusals."""

_DeviceArea = tuple[list, list[Rejection]]
"""What `_Geometry.device_area` returns: the creatures a device's area covers, and the refusals."""


class _Placement(NamedTuple):
    """How far forward each member stands in an abstract battle, for the rules that measure distance, rank, and reach.

    The round handler judges declarations against one of these, and the helpers for distance, ranks, and
    reach take one. So the same code can read the battle as it stands, or as a round's declared moves
    would leave it. `_placement` builds the first, and `_projected_placement` the second.
    """

    advance_feet: Mapping[str, int]
    """Each member's advance from the party line. A member with no entry stands on the line."""
    arrived_round: Mapping[str, int]
    """The round each member reached their advance. A member with no entry has stood there since round zero."""
    order: tuple[str, ...]
    """The living members' ids, in marching order."""
    width: int | None
    """How many members a row of the party holds (see `_rank_width`), or None when nothing limits a row."""
    outdoors: bool
    """On a hex the shape of an area determines how many creatures it covers abreast."""
    group_offset_feet: int = 0
    """How much farther from the party line every group stands than its `distance_feet` says.

    It's zero for the battle as it stands. A projection adds the distance a formation move takes the party
    back, and the distance the line moves back at the end of the movement step."""

    def distance(self, member_id: str, group) -> int:
        """How far apart the member and the group stand, in feet, whichever side of the group the member is on.

        It's the size of the group's distance from the line minus the member's advance. That difference is
        negative only for a member the group has passed, which a group does only to a member it can't see. Reach,
        ranks, and ranges all measure by this, so such a member 5' past the group is within its reach.
        """
        return abs(group.distance_feet + self.group_offset_feet - self.advance_feet.get(member_id, 0))

    def between(self, member_id: str, other_id: str) -> int:
        """How far apart two members stand, in feet: the difference between their advances.

        A move of the party line changes every advance by the same amount, so it never changes this distance.
        """
        return abs(self.advance_feet.get(member_id, 0) - self.advance_feet.get(other_id, 0))

    def in_front_rank(self, member_id: str, group) -> bool:
        """Whether the member is in the party's first row toward the group while that row is within 5' of it.

        That's the row `_reachable_front_rank` gives, the only members who fight the group hand to hand.
        """
        return member_id in _reachable_front_rank(group, self)

    def reaches(self, session, member_id: str, creature, group) -> bool:
        """Whether the member can reach this creature after the declared moves."""
        return _in_melee_reach(session, creature, group, self)

    def front_rows(self, session) -> frozenset[str]:
        """The members in the first row of the party's ranks toward any group still in the fight (see `_front_rows`)."""
        return _front_rows(session, self)

    def cast_targets(self, session, declaration: BattleDeclaration, spell, mode) -> _CastTargets | None:
        """`None`: the abstract battle's own rules decide a spell's targets (see `_cast_targets`)."""
        return None

    def device_area(self, session, declaration: BattleDeclaration, member, template) -> _DeviceArea | None:
        """`None`: a device's area in an abstract battle covers a group's ranks (see `_area_candidates`)."""
        return None

    def turns(self, session, member_id: str, monster) -> bool:
        """`True`: a turning in an abstract battle reaches every living monster of a group that hasn't fled."""
        return True

    def silenced(self, session, member_id: str) -> bool:
        """Whether a stationary *silence* lies on this abstract battle's site."""
        return _spells._in_stationary_silence(session)

    def from_campfire(self, group) -> int:
        """The group's distance from the party line, where the fire burns."""
        return group.distance_feet + self.group_offset_feet


def _reach_rejection(geometry: _Geometry, member_id: str, other_id: str) -> Rejection | None:
    """Return why one member can't reach another where `geometry` puts them, or None when they can.

    Two members reach each other when their advances are within 5' of each other, the distance at which
    a member and a group can fight in melee. A member always reaches themselves. Outside a battle every member
    stands on the party line, so any member reaches any other. A potion given to another member, a hand-over, and a
    staff of healing's touch on another member take this check. A member out of reach gets
    `battle.declaration.member_out_of_reach`, with the acting member's id as `character` and the other member's id
    as `target`. The call reads state and takes no draw.
    """
    if geometry.between(member_id, other_id) <= MELEE_RANGE_FEET:
        return None
    return Rejection(code="battle.declaration.member_out_of_reach", params={"character": member_id, "target": other_id})


def _placement(session) -> _Placement:
    """Read where the party stands now. The call reads state and takes no draw.

    Outside a battle, as when a member uses a wand in `encounter` mode, every member stands on the party line.
    """
    state = session.battle
    return _Placement(
        advance_feet=dict(state.advance_feet) if state is not None else {},
        arrived_round=dict(state.arrived_round) if state is not None else {},
        order=tuple(member.id for member in session.party.living_members()),
        width=_rank_width(session),
        outdoors=_party_location._location(session).kind == "wilderness",
    )


def _projected_placement(
    session, declared: Mapping[str, BattleDeclaration], trades: Sequence[_Trade], formation: str | None
) -> _Placement:
    """Work out where the party would stand once the party's movement step makes the declared moves.

    The validation pre-phase judges every declaration against this, and
    [`preview_battle_round`][osrlib.crawl.battle.preview_battle_round] reports it. It makes the moves the
    movement step would make from the battle as it stands, with the same code:

    - A formation move takes every group back by `_formation_feet`, and moves no member.
    - Otherwise each member's own move comes from `_plan_member_moves`, the plan the movement step carries
      out: the fall-backs with their trades of marching-order places, then the closes. Each member who
      moves gets the next round as their arrival round, as the step gives them.
    - Last, the party line moves back by `_line_shift` when every member the monsters can see stands
      behind it, as `_move_line_back` moves it.

    Nothing the monsters do is in it, because the session decides that after it rolls initiative. The call
    reads state, changes nothing, and takes no draw.

    Args:
        session: A session with a running battle.
        declared: The declarations to project, keyed by member id. A member with none doesn't move.
        trades: The trades of marching-order places that `_plan_trades` planned for them.
        formation: The formation move the declarations make, or None.
    """
    state = session.battle
    advance_feet = dict(state.advance_feet)
    arrived_round = dict(state.arrived_round)
    order = [member.id for member in session.party.living_members()]
    offset = 0
    if formation is not None:
        offset = _formation_feet(session, formation)
    else:
        for step in _plan_member_moves(session, declared, trades):
            advance_feet[step.member_id] = step.advance_feet
            arrived_round[step.member_id] = state.round + 1
            if step.trade is not None:
                here, there = order.index(step.trade.member_id), order.index(step.trade.replacement_id)
                order[here], order[there] = order[there], order[here]
    shift = _line_shift(session, advance_feet)
    if shift:
        for member_id in [*advance_feet, *(member_id for member_id in order if member_id not in advance_feet)]:
            advance_feet[member_id] = advance_feet.get(member_id, 0) + shift
        offset += shift
    return _Placement(
        advance_feet=advance_feet,
        arrived_round=arrived_round,
        order=tuple(order),
        width=_rank_width(session),
        outdoors=_party_location._location(session).kind == "wilderness",
        group_offset_feet=offset,
    )


def _signed_distance(session, member_id: str, group) -> int:
    """The group's distance from the party line minus the member's advance, in the running battle.

    [`member_distance_feet`][osrlib.crawl.battle.member_distance_feet] and `MemberMovedEvent` report this
    value. It's negative for a member the group has passed. The rules measure by its size (see
    `_member_distance`).
    """
    return group.distance_feet - session.battle.advance_feet.get(member_id, 0)


def _member_distance(session, member_id: str, group) -> int:
    """How far apart the member and the group stand in the running battle, as `_Placement.distance` measures it."""
    return abs(_signed_distance(session, member_id, group))


def _nearest_member_distance(session, group) -> int:
    """How far the group stands from the nearest living member, which decides when a group that runs is gone.

    Before any member has moved, every member stands on the party line, so this is the group's own
    distance. Outside a battle, and in a session with no living member, it's the group's distance too.
    """
    living = session.party.living_members()
    if session.battle is None or not living:
        return group.distance_feet
    return min(_member_distance(session, member.id, group) for member in living)


def _seen(session, member_ids: Iterable[str]) -> list:
    """The members among `member_ids` whom the monsters can see, which leaves out invisible members, in order."""
    members = (session.member(member_id) for member_id in member_ids)
    return [member for member in members if not has_condition(member, Condition.INVISIBLE)]


def _nearest_seen_distance(session, group, placement: _Placement) -> int:
    """How far the group stands from the nearest living member it can see, which decides whether it closes.

    An invisible member doesn't count, unless every living member is invisible: then it's the nearest living
    member. Before any member has moved, every member stands on the party line, so this is the group's own
    distance. A session with no living member gives the group's distance too.
    """
    seen = [member.id for member in _seen(session, placement.order)] or list(placement.order)
    return min(
        (placement.distance(member_id, group) for member_id in seen),
        default=group.distance_feet + placement.group_offset_feet,
    )


def _first_row_seen(session, group, placement: _Placement) -> list:
    """The members of the first row toward the group whom it can see, in marching order, at any distance.

    An NPC adventurer who shoots or casts a spell at one member picks from these, as does a breath that hits one
    target, like the hellhound's. The members in front screen the members behind them. Before any member has
    moved, this is the first rank of the marching order, less its invisible members.
    """
    rows = _ranks_toward(group, placement)
    return _seen(session, rows[0]) if rows else []


def _closing_stop(session, group) -> int:
    """How near a member and this group come to each other by closing, in feet.

    It's 5 feet. Before a battle on a hex moves to the grid, it's 120 feet for a group that has a living monster and
    doesn't run, so the two sides meet on the grid (see `_tactical_hex._awaits_grid`). A member can still walk up to a
    group of the dead and strike one, so it doesn't rise again. The call reads state and takes no draw.
    """
    from osrlib.crawl import _tactical_hex

    if _tactical_hex._awaits_grid(session) and _living_monsters(session, group) and not _group_runs(session, group):
        return _tactical_hex.OPEN_FIELD_FEET
    return MELEE_RANGE_FEET


def _closing_distance(session, group, rate: int) -> int:
    """Where a group's `close` takes it, as its new distance from the party line, by the arithmetic alone.

    The group moves up to `rate` feet toward the nearest living member it can see, and stops 5' from them, or 120'
    before a battle on a hex moves to the grid (see `_closing_stop`), so it never moves past a member it can see and
    always gets that near in as many rounds as its rate needs. That's toward the party line, unless the group passed
    the member while they were invisible. A group already that near a member it can see doesn't move. With no member
    it can see, the group moves toward the line and stops as far from it. Members at the same distance on both sides
    draw the group toward the line. It reads state and takes no draw.

    Returns:
        The new distance. It's below zero when the group's stopping point is behind the line, which happens when
            the member it closes on stands behind the line. The session then moves the line back by the shortfall
            before it places the group (see `_place_closing_group`). The distances between the group and the
            members are the same either way.
    """
    distance = group.distance_feet
    stop = _closing_stop(session, group)
    advance_feet = session.battle.advance_feet
    seen = [
        advance_feet.get(member.id, 0)
        for member in session.party.living_members()
        if not has_condition(member, Condition.INVISIBLE)
    ]
    if not seen:
        return min(distance, max(distance - rate, stop))
    nearest = min(seen, key=lambda advance: (abs(distance - advance), advance > distance))
    if abs(distance - nearest) <= stop:
        return distance
    if nearest < distance:
        return max(distance - rate, nearest + stop)
    return min(distance + rate, nearest - stop)


def _place_closing_group(session, group, arrival: int) -> list[Event]:
    """Put a closing group at `arrival`, its new distance from the party line, and report the move.

    A group's distance never goes below zero. When `arrival` is behind the line, the line first moves back by the
    shortfall, as `_move_line_back` moves it: every member's advance and every group's distance grow by the same
    number of feet, so no distance between a member and a group changes, and a `PartyLineMovedEvent` reports it.
    The group then stands on the line. A `GroupMovedEvent` reports the move when the group's distance changes. The
    call takes no draw.

    Returns:
        The `PartyLineMovedEvent` when the line moved, then the `GroupMovedEvent` when the group moved.
    """
    events: list[Event] = []
    if arrival < 0:
        events.append(_shift_line_back(session, -arrival))
        arrival = 0
    if arrival == group.distance_feet:
        return events
    group.distance_feet = arrival
    events.append(
        GroupMovedEvent(
            group_id=group.id, distance_feet=arrival, **_group_fields(session, group), **_rank_fields(session)
        )
    )
    return events


def _seen_after_close(session, group, placement: _Placement, rate: int) -> list:
    """The members a group's melee would reach once its `close` at `rate` is made, less the invisible ones.

    The default policies aim a melee attack that follows a `close` at one of these. It reads state and takes no
    draw.
    """
    arrival = _closing_distance(session, group, rate)
    moved = placement._replace(group_offset_feet=placement.group_offset_feet + arrival - group.distance_feet)
    return _seen(session, _reachable_front_rank(group, moved))


def _ranks_toward(group, placement: _Placement) -> list[list[str]]:
    """The party's ranks toward one group: the living members sorted by distance and cut into rows.

    The distance is how far apart a member and the group stand, as `_Placement.distance` measures it, so a member
    the group has passed ranks by how far behind it they are. Members at the same distance stand in the order they
    got there, earliest first, and then in marching order. A row holds at most `placement.width` members and never
    mixes distances. With no width limit, a row holds every member at its distance. Each row lists its members in
    marching order. The sort key is total, so the rows are the same for the same state.

    Returns:
        The rows, nearest first, as lists of member ids. Before any member has moved, these are the
            marching-order ranks.
    """
    index = {member_id: position for position, member_id in enumerate(placement.order)}
    nearest_first = sorted(
        placement.order,
        key=lambda member_id: (
            placement.distance(member_id, group),
            placement.arrived_round.get(member_id, 0),
            index[member_id],
        ),
    )
    rows: list[list[str]] = []
    row_distance = None
    for member_id in nearest_first:
        distance = placement.distance(member_id, group)
        full = placement.width is not None and bool(rows) and len(rows[-1]) >= placement.width
        if not rows or distance != row_distance or full:
            rows.append([])
            row_distance = distance
        rows[-1].append(member_id)
    return [sorted(row, key=index.__getitem__) for row in rows]


def _reachable_front_rank(group, placement: _Placement) -> list[str]:
    """The first row toward the group when it stands within melee reach, else nobody, in marching order.

    A row never mixes distances, so the whole first row is within reach or none of it is.
    """
    rows = _ranks_toward(group, placement)
    if not rows or placement.distance(rows[0][0], group) > MELEE_RANGE_FEET:
        return []
    return rows[0]


def _melee_rejection(member_id: str, group, geometry: _Geometry, *, front_rank: bool = True) -> Rejection | None:
    """Return why a member can't fight a group hand to hand where `geometry` puts them, or None when they can.

    A member farther than 5' from the group gets `combat.attack.out_of_reach`, with that distance as
    `distance_feet`. A member within 5' who isn't in the group's front rank gets
    `battle.declaration.not_in_front_rank`, with the member's id as `character`. A melee attack and a staff's
    charged strike take these checks, in this order, and the melee step asks the same question when the attack
    comes up. A back-stab from hiding passes `front_rank=False`, which skips the second check, because a hiding
    thief strikes from where they stand. The call reads state and takes no draw.
    """
    distance = geometry.distance(member_id, group)
    if distance > MELEE_RANGE_FEET:
        return Rejection(code="combat.attack.out_of_reach", params={"distance_feet": distance})
    if front_rank and not geometry.in_front_rank(member_id, group):
        return Rejection(code="battle.declaration.not_in_front_rank", params={"character": member_id})
    return None


def _ranks_toward_nearest(session, placement: _Placement) -> list[list[str]]:
    """The party's ranks toward the nearest group, nearest row first, each row in marching order.

    The nearest group is the one that stands closest to any living member, among the groups that haven't fled and
    have a living member. When two are equally near, it's the one that comes first in the encounter's groups. If no
    group has a living member, a group that hasn't fled stands in, and then the encounter's first group. With no
    group at all, the rows are the marching-order ranks. Outside a battle every member stands on the party line,
    so the rows are the marching-order ranks there too. The player view's `EncounterView.ranks` reports the rows,
    and its `EncounterView.front_rank` reports the first, so the two always agree. The call reads state and takes
    no draw.
    """
    nearest = _facing_group(session, placement)
    if nearest is None:
        return [[member.id for member in rank] for rank in _party_ranks(session)]
    return _ranks_toward(nearest, placement)


def _facing_group(session, placement: _Placement):
    """The group the party's ranks face, as `_ranks_toward_nearest` chooses it, or None when the encounter has none.

    The call reads state and takes no draw.
    """
    groups = session.encounter.groups
    fighting = [group for group in groups if not group.fled and _living_monsters(session, group)]
    candidates = fighting or [group for group in groups if not group.fled] or list(groups[:1])
    if not candidates:
        return None
    return min(
        candidates,
        key=lambda group: min((placement.distance(member_id, group) for member_id in placement.order), default=0),
    )


def _group_front_ranks(session, placement: _Placement) -> dict[str, tuple[str, ...]]:
    """Each group's front rank within reach (see `_reachable_front_rank`), keyed by group id, in the encounter's order.

    Every group in the encounter has an entry, a group that fled among them. The player view's
    `EncounterGroupView.front_rank` and the movement events' `group_front_ranks` both read this, so the two always
    agree. The call reads state and takes no draw.
    """
    return {group.id: tuple(_reachable_front_rank(group, placement)) for group in session.encounter.groups}


def _current_rank_fields(session) -> dict:
    """The rank fields read from the battle as it stands: the values the player view would show at this moment.

    They're `ranks` and `front_rank` as in `EncounterView`, and `group_front_ranks` as each
    `EncounterGroupView.front_rank`. The call reads state and takes no draw.
    """
    placement = _placement(session)
    ranks = _ranks_toward_nearest(session, placement)
    return {
        "ranks": tuple(tuple(row) for row in ranks),
        "front_rank": tuple(ranks[0]) if ranks else (),
        "group_front_ranks": _group_front_ranks(session, placement),
    }


def _rank_fingerprint(session) -> tuple:
    """Everything the rank fields read, in a form that's cheap to build and compare.

    It's the living members in marching order with each one's advance and arrival round, the rank width, and
    each group's id, fled flag, distance, and whether it has a living member, in the encounter's order. Equal
    fingerprints mean equal rank fields, so `_ranks_check` builds the fields again only when the fingerprint
    changes. The fields can stay equal when it changes, as when a group moves without reaching anyone. The call
    reads state and takes no draw.
    """
    state = session.battle
    advance_feet = state.advance_feet if state is not None else {}
    arrived_round = state.arrived_round if state is not None else {}
    combatant = session.combatant
    members = tuple(
        (member.id, advance_feet.get(member.id, 0), arrived_round.get(member.id, 0))
        for member in session.party.living_members()
    )
    groups = tuple(
        (
            group.id,
            group.fled,
            group.distance_feet,
            any(not has_condition(combatant(monster_id), Condition.DEAD) for monster_id in group.monster_ids),
        )
        for group in session.encounter.groups
    )
    return (members, _rank_width(session), groups)


def _rank_fields(session) -> dict:
    """The rank fields a movement event includes, read after the move, and recorded as stated to the players.

    `_ranks_check` compares the battle against the values recorded here. The call takes no draw.
    """
    fields = _current_rank_fields(session)
    session._ranks_stated = (_rank_fingerprint(session), fields)
    return fields


def _state_ranks(session) -> None:
    """Record the rank fields as the players know them when a battle round starts, from the player view.

    When the fingerprint is the one recorded at the last statement, the recorded fields are still the view's, so
    they stay.
    """
    fingerprint = _rank_fingerprint(session)
    stated = session._ranks_stated
    if stated is None or stated[0] != fingerprint:
        session._ranks_stated = (fingerprint, _current_rank_fields(session))


def _ranks_check(session) -> list[Event]:
    """Report a change of the rank fields that no movement event stated, as a `PartyRanksChangedEvent`.

    The session calls this after each step of a battle command that can change who stands where, so the event
    comes right after the events of the step that caused the change. It compares the battle with the rank fields
    last stated to the players: by the player view before the round, by `BattleStartedEvent` and the event that
    follows it when a battle starts, by a movement event, or by an earlier one of these events. It builds the
    fields again only when `_rank_fingerprint` has changed since that statement, and returns an event when they
    differ. The loops over the party's members and over a group's actions skip the check after a turn that added
    no event, because such a turn did nothing. Outside a battle, it returns nothing. The call takes no draw and
    changes no game state.
    """
    stated = session._ranks_stated
    if session.battle is None or session.encounter is None or stated is None:
        return []
    fingerprint = _rank_fingerprint(session)
    stated_fingerprint, stated_fields = stated
    if fingerprint == stated_fingerprint:
        return []
    fields = _current_rank_fields(session)
    session._ranks_stated = (fingerprint, fields)
    if fields == stated_fields:
        return []
    return [PartyRanksChangedEvent(**fields)]


def _front_rows(session, placement: _Placement) -> frozenset[str]:
    """The members in the first row of the party's ranks toward any group that hasn't fled and has a living member.

    The row counts at any distance from its group. A member in it can't hide, as `BattleDeclaration.action`
    states, and the player view's `EncounterView.can_hide` leaves them out. The call reads state and takes no draw.
    """
    rows: set[str] = set()
    for group in session.encounter.groups:
        if group.fled or not _living_monsters(session, group):
            continue
        ranks = _ranks_toward(group, placement)
        if ranks:
            rows.update(ranks[0])
    return frozenset(rows)


def _hide_rejection(session, member, placement: _Geometry) -> Rejection | None:
    """Return why a member can't declare `hide` where `placement` puts them, or None when they can.

    A member whose class has no thief skills gets `battle.declaration.hide_not_a_thief`. A member weakened by *raise
    dead* gets `session.command.member_weakened`. A member in the first row toward any group still in the fight (see
    `_front_rows`) gets `battle.declaration.hide_in_front_rank`. Each has the member's id as `character`, and the
    checks come in that order. The call reads state and takes no draw.
    """
    if not member.definition.thief_skills:
        return Rejection(code="battle.declaration.hide_not_a_thief", params={"character": member.id})
    weakened = _party_members._weakened_rejection(member)
    if weakened is not None:
        return weakened
    if member.id in placement.front_rows(session):
        return Rejection(code="battle.declaration.hide_in_front_rank", params={"character": member.id})
    return None


def _infravision_feet(session, member) -> int:
    """How far the member sees by infravision, in feet, or zero when they have none.

    It's the longest `range_feet` among the member's class ability tagged `infravision` and the `infravision`
    effects on them, like the spell's. A source with no range gives `_DEFAULT_INFRAVISION_FEET`. It doesn't ask
    whether darkness or blindness stops it.
    """
    ranges = [
        _whole_number_param(ability.params, "range_feet", _DEFAULT_INFRAVISION_FEET)
        for ability in member.definition.abilities
        if ability.tag == "infravision"
    ]
    ranges.extend(
        _infravision_range_feet(effect.definition.params)
        for effect in session.ledger.active_on(member.id, "infravision")
    )
    return max(ranges, default=0)


def _group_lit(session, group, geometry: _Geometry) -> bool:
    """Whether daylight, a campfire or a light a member carries illuminates the group.

    The group is lit when a living member with a light effect on them, like a burning torch, stands within that
    light's radius of the group, measured by the member's distance from the group. A darkness effect that puts out
    the party's light, as `GameSession.party_light` reports it, leaves the group unlit. On a level lit by daylight,
    every group is lit unless such a darkness puts the light out. The same applies on a hex by day.
    A campfire reaches 30 feet from the party line or, on the grid, from the party's anchor. The call reads state
    and takes no draw.
    """
    lit, _ = session.party_light()
    if not lit:
        return False
    if _party_location._daylight(session):
        return True
    if session.encounter is not None and session.encounter.campfire:
        if geometry.from_campfire(group) <= _DEFAULT_LIGHT_FEET:
            return True
    from osrlib.crawl.session import LIGHT_EFFECT_KINDS

    for member in session.party.living_members():
        for effect in session.ledger.active_on(member.id):
            if effect.definition.kind not in LIGHT_EFFECT_KINDS:
                continue
            if geometry.distance(member.id, group) <= _light_radius_feet(effect.definition.params):
                return True
    return False


def _members_seeing(session, group, geometry: _Geometry, *, lit: bool) -> list[str]:
    """The living members who can see the group, in marching order, where `geometry` puts them.

    A member sees a lit group. A member also sees a group within their infravision's range (see
    `_infravision_feet`) when no darkness effect stops infravision, as `GameSession.party_light` reports it. A blind
    member sees nothing. The call reads state and takes no draw.
    """
    _, infravision_works = session.party_light()
    seeing = []
    for member in session.party.living_members():
        if has_condition(member, Condition.BLIND):
            continue
        if lit:
            seeing.append(member.id)
            continue
        reach = _infravision_feet(session, member) if infravision_works else 0
        if reach > 0 and geometry.distance(member.id, group) <= reach:
            seeing.append(member.id)
    return seeing


def _group_sight(session, group, geometry: _Geometry) -> tuple[bool, tuple[str, ...]]:
    """Whether the party's light reaches the group, and the living members who can see it, in marching order.

    This is the sight test of a battle: the player view's `lit` and `seen_by` come from it, and so does the visibility
    of the events about a group that the party can't see (see `_withhold_unseen`). The call reads state and takes no
    draw.
    """
    lit = _group_lit(session, group, geometry)
    return lit, tuple(_members_seeing(session, group, geometry, lit=lit))


def _unseen_creatures(session, geometry: _Geometry) -> frozenset[str]:
    """The ids of the creatures in every group of the open battle that the party can't see (see `_group_sight`).

    The sight is measured where `geometry` puts the members. It's empty when no battle is open, because outside a
    battle the player view shows every group's conditions, so a caller builds `geometry` only while a battle is
    open. The call reads state and takes no draw.
    """
    if session.battle is None or session.encounter is None:
        return frozenset()
    if session.battle.grid is not None:
        from osrlib.crawl import _tactical_battle

        return _tactical_battle._unseen_creatures(session, session.battle.grid)
    return frozenset(
        monster_id
        for group in session.encounter.groups
        if not _group_sight(session, group, geometry)[1]
        for monster_id in group.monster_ids
    )


def _withhold_unseen(session, events: list[Event], unseen_before: frozenset[str]) -> list[Event]:
    """Give the referee alone each condition event about a creature of a group that the party can't see (#618).

    In a battle the player view shows a group's conditions only while a member can see the group, so a
    `ConditionGainedEvent` or `ConditionRemovedEvent` about a creature of an unseen group has referee visibility, and
    the players' copy of a command's events agrees with the view after the command. `GameSession.execute` calls this for
    every accepted command's events before they go to the event log, so every path that changes a creature's
    conditions comes through it.

    The test is the view's after the command: a creature in a group of the open encounter counts as unseen when a
    battle is still open and the group's `seen_by` is empty. A creature in no group of an open encounter, as after the
    encounter ended, counts as unseen when it was in `unseen_before`, the `_unseen_creatures` of the session before the
    command. The `dead` condition is never withheld, because the player
    view shows each slain creature as defeated whether or not its group is seen. The call takes no draw and changes
    only the visibility of the events it withholds.
    """
    if not unseen_before and session.battle is None:
        return events
    unseen_now = (
        _unseen_creatures(session, _placement(session))
        if session.battle is not None and session.encounter is not None
        else frozenset()
    )
    present = (
        {monster_id for group in session.encounter.groups for monster_id in group.monster_ids}
        if session.encounter is not None
        else set()
    )
    shown: list[Event] = []
    for event in events:
        if (
            isinstance(event, (ConditionGainedEvent, ConditionRemovedEvent))
            and event.visibility is Visibility.PLAYER
            and event.condition != Condition.DEAD.value
            and (event.target_id in unseen_now if event.target_id in present else event.target_id in unseen_before)
        ):
            event = event.model_copy(update={"visibility": Visibility.REFEREE})
        shown.append(event)
    return shown


def _nearest_group(session, member_id: str):
    """The group nearest the member among the groups that haven't fled and have a living member.

    When two are equally near, it's the one that comes first in the encounter's groups. A battle always
    has such a group while a round runs. If none is left, the nearest group that hasn't fled stands in,
    and then the encounter's first group.
    """
    groups = session.encounter.groups
    fighting = [group for group in groups if not group.fled and _living_monsters(session, group)]
    candidates = fighting or [group for group in groups if not group.fled] or list(groups[:1])
    return min(candidates, key=lambda group: _member_distance(session, member_id, group))


def _place(state: BattleState, member_id: str, advance: int) -> None:
    """Put a member at a new advance, reached in the current round."""
    state.advance_feet[member_id] = advance
    state.arrived_round[member_id] = state.round


def _line_shift(session, advance_feet: Mapping[str, int]) -> int:
    """How far the party line moves back at the end of a movement step that leaves the members at `advance_feet`.

    It's the foremost advance among the living members who aren't invisible, when that advance is below zero,
    as a positive number of feet. It's zero when one of them stands on or forward of the line, or when every
    living member is invisible.
    """
    seen = [
        advance_feet.get(member.id, 0)
        for member in session.party.living_members()
        if not has_condition(member, Condition.INVISIBLE)
    ]
    return -max(seen) if seen and max(seen) < 0 else 0


def _move_line_back(session) -> list[Event]:
    """Move the party line back to the foremost member the monsters can see, when they all stand behind it.

    The movement step calls this at its end. When every living member who isn't invisible has an advance
    below zero, every member's advance and every group's distance grow by the foremost one's distance
    behind the line, and a `PartyLineMovedEvent` reports it. No distance between a member and a group
    changes. When every living member is invisible, or one of them stands on or forward of the line,
    nothing changes. The call takes no draw.

    Returns:
        The `PartyLineMovedEvent`, or nothing when the line stays where it is.
    """
    shift = _line_shift(session, session.battle.advance_feet)
    return [_shift_line_back(session, shift)] if shift else []


def _shift_line_back(session, feet: int) -> PartyLineMovedEvent:
    """Move the party line back by `feet`: every member's advance and every group's distance grow by that much.

    No distance between a member and a group changes. The returned event states the line's move and the advances
    and distances it leaves, as the player view lists them. The call takes no draw.
    """
    state = session.battle
    living = session.party.living_members()
    for member_id in [*state.advance_feet, *(member.id for member in living if member.id not in state.advance_feet)]:
        state.advance_feet[member_id] = state.advance_feet.get(member_id, 0) + feet
    for group in session.encounter.groups:
        group.distance_feet += feet
    return PartyLineMovedEvent(
        feet=feet,
        advance_feet={member.id: state.advance_feet.get(member.id, 0) for member in living},
        group_distance_feet={group.id: group.distance_feet for group in session.encounter.groups},
    )


def member_distance_feet(session, member_id: str, group_id: str) -> int:
    """Return how far one party member stands from one monster group, in feet, in the running battle.

    Each group's distance is measured from the party line, where the party stood when the encounter
    opened or where the line has moved back to since, and each member stands at an advance forward of
    that line, in
    [`BattleState.advance_feet`][osrlib.crawl.battle.BattleState.advance_feet]. This returns the
    group's distance minus the member's advance. Every rule that measures how far a member is from a
    group uses it: melee reach, a missile's range band, and a spell's range.

    The value is negative only for a member the group has passed, which a group does only to a member
    it can't see. The rules measure such a member by the size of the value, so a member at -5 is
    within reach of the group.

    Call it from a policy of your own (see [`ActionPolicy`][osrlib.crawl.battle.ActionPolicy]) or from
    server-side code that has the session. A client that has only the player view reads the same
    numbers from
    [`EncounterGroupView.member_distance_feet`][osrlib.crawl.views.EncounterGroupView.member_distance_feet].

    The call reads the session and changes nothing.

    Args:
        session (osrlib.crawl.session.GameSession): A session in `battle` mode.
        member_id: The member's id, as in [`MemberView.id`][osrlib.crawl.views.MemberView.id].
        group_id: The group's id, as in
            [`EncounterGroupView.id`][osrlib.crawl.views.EncounterGroupView.id].

    Returns:
        The distance in feet. At [`MELEE_RANGE_FEET`][osrlib.crawl.battle.MELEE_RANGE_FEET] or less,
            the member and the group are within reach of each other.

    Raises:
        ValueError: If no battle is running, `member_id` names no party member, or `group_id` names no
            group in the encounter. Nothing in the session changes.
    """
    if session.battle is None:
        raise ValueError("member_distance_feet needs a running battle")
    if all(member.id != member_id for member in session.party.members):
        raise ValueError(f"no party member has the id {member_id!r}")
    group = _group_by_id(session, group_id)
    if group is None:
        raise ValueError(f"no group in the encounter has the id {group_id!r}")
    return _signed_distance(session, member_id, group)


def group_front_rank(session, group_id: str) -> tuple[str, ...]:
    """Return the members who can fight one monster group hand to hand this round without moving.

    These are the members in the party's front rank toward the group who stand within
    [`MELEE_RANGE_FEET`][osrlib.crawl.battle.MELEE_RANGE_FEET] of it. Only they can declare a melee
    attack on the group, or strike it for a charge with a staff of power, striking, or wizardry,
    without a `close` first. Only they can be struck by the group's melee, and the group's
    petrifying gaze reaches only them. In a dungeon the group's front rank can strike them.
    On a hex, enemies share places as [`MonsterAction.kind`][osrlib.crawl.battle.MonsterAction.kind] describes.

    The ranks toward a group are the party's living members sorted by their distance to it, nearest
    first, and cut into rows as wide as the formation allows
    ([`PlayerView.rank_width`][osrlib.crawl.views.PlayerView.rank_width]). On a hex, the party stands
    [`Party.columns`][osrlib.crawl.party.Party.columns] abreast, three by default. In a dungeon, the
    space's width ([`EncounterView.formation_width`][osrlib.crawl.views.EncounterView.formation_width])
    can narrow the row further. A row never
    mixes distances. Among members at the same distance, the one who got there in an earlier round
    ([`BattleState.arrived_round`][osrlib.crawl.battle.BattleState.arrived_round]) stands in front, and
    marching order settles a tie. The front rank is the first row. With the ruleset's
    `formation_width_limit` flag off, a row holds every member at its distance.

    So two orders apply, one after the other. Arrival order, then marching order, decides who is in the
    front row. The returned tuple then lists the members of that row in marching order. A member who got
    there first can come after a member who arrived later, and a member who marches ahead of both can be
    left out because the row was already full.

    For the same group, the result is always the same value as
    [`EncounterGroupView.front_rank`][osrlib.crawl.views.EncounterGroupView.front_rank] in the player
    view.

    Call it from a policy of your own: the default policies pick each monster's melee target from these
    members, leaving out invisible members and members whose *protection from evil* bars that monster.
    They also pass over a thief whose hide in shadows roll passed, as
    [`BattleState.hiding`][osrlib.crawl.battle.BattleState.hiding] records, while another member is left.
    A client that has only the player view reads the same ids from
    [`EncounterGroupView.front_rank`][osrlib.crawl.views.EncounterGroupView.front_rank].

    The call reads the session and changes nothing.

    Args:
        session (osrlib.crawl.session.GameSession): A session in `battle` mode.
        group_id: The group's id, as in
            [`EncounterGroupView.id`][osrlib.crawl.views.EncounterGroupView.id].

    Returns:
        Member ids, in marching order. It's empty when no living member stands within 5' of the group,
            for example while the nearest row is still farther away.

    Raises:
        ValueError: If no battle is running, or `group_id` names no group in the encounter. Nothing in
            the session changes.
    """
    if session.battle is None:
        raise ValueError("group_front_rank needs a running battle")
    group = _group_by_id(session, group_id)
    if group is None:
        raise ValueError(f"no group in the encounter has the id {group_id!r}")
    return tuple(_reachable_front_rank(group, _placement(session)))


class BattleCandidate(_Model):
    """One action a member could declare, to be judged at each of several targets before the player picks one.

    Pass these to [`preview_battle_round`][osrlib.crawl.battle.preview_battle_round] in `candidates` to
    learn which targets each action on a battle screen's menu reaches, in one call. The preview judges
    the candidate once for each id in `target_ids`, with that id set in `target_field`, and returns a
    [`BattleCandidateJudgement`][osrlib.crawl.battle.BattleCandidateJudgement] for it. You list the
    candidates from the player view, and the session decides whether each one works, so the answers
    reveal nothing the view masks.

    Build one candidate for each choice on the menu:

    - A melee attack is an `attack` with `weapon_id`, at group ids in `target_group_id`. A blow at one
      creature of a group, living or fallen, is the same `attack` with its group in `target_group_id`,
      at the creature ids in `targets`, so the judgements say which creatures the member can strike.
    - A close and attack is the same `attack` with `move="close"`.
    - Each missile weapon the member wields is an `attack` of its own with that `weapon_id`.
    - A spell is a `cast` with `spell_id`, `spell_mode`, and `reversed`. Use `target_group_id` for a
      spell aimed at a group, and `targets` for one aimed at a member, a monster, or an NPC. Judge an
      area spell both ways: at group ids in `target_group_id`, and at member ids in `targets` for the
      area centred on that member. The judgements then show on which side the session accepts the spell.
    - A potion given to another member, or a touch with an item such as a staff of healing, is a
      `use_item` with `item_id`, at member ids in `targets`.
    - Handing over an item is a `give_item` with `item_id`, at member ids in `targets`.
    - Shaking a sleeping member awake is a `wake`, at member ids in `targets`.

    A `ready_item`, like a `turn_undead` or a `hold`, takes no target, so judge it as a planned declaration in
    `declarations`, or read [`EncounterView.ready_items`][osrlib.crawl.views.EncounterView.ready_items]. A candidate
    of one is judged as the declaration, and the readying's checks ignore the target.

    Name `weapon_id` in every `attack` candidate. When you leave it out, the session picks the
    weapon at the member's projected distance to each group, so an accepted answer doesn't say
    which weapon it judged. The judgement's `attack_kinds` still says whether that attack is a
    melee or a missile attack.

    A `fighting_withdrawal` or a `retreat` can't be a candidate, because it takes no target and can
    turn the plan into a formation move. Judge one as a planned declaration in `declarations`
    instead.

    The model is frozen.
    """

    model_config = ConfigDict(frozen=True)

    declaration: BattleDeclaration
    """The declaration to judge, complete except for its target.

    Leave the field that `target_field` names at its default: `target_group_id` at `None`, or
    `targets` empty. Its `character_id` names the member, who has to be in
    [`EncounterView.declarers`][osrlib.crawl.views.EncounterView.declarers]. The member doesn't need
    a declaration in the plan. When they have one, the candidate takes its place.

    The field that `target_field` doesn't name keeps the value you give it, and the session judges
    the declaration with both. So a `cast` candidate with `target_field="targets"` whose
    declaration also sets `target_group_id` is judged with both set, as the same declaration in the
    plan would be."""
    target_field: Literal["target_group_id", "targets"]
    """Which field of the declaration each target id goes in. With `"target_group_id"`, the id is
    the declaration's `target_group_id`. With `"targets"`, the declaration's `targets` contains
    only that id."""
    target_ids: tuple[str, ...]
    """The ids to judge the declaration at, with no id repeated: group ids from
    [`EncounterView.groups`][osrlib.crawl.views.EncounterView.groups], or the ids of members,
    monsters, or NPCs from the player view.

    An id that names nothing gets the rejection the session would give the same declaration in the
    plan, such as `battle.declaration.unknown_group`. An empty tuple is allowed, and its judgement
    has no entries."""

    def declaration_for(self, target_id: str) -> BattleDeclaration:
        """Return the declaration this candidate makes at one target.

        It's `declaration` with `target_group_id` set to `target_id`, or with `targets` set to a tuple
        that contains only `target_id`, as `target_field` says. Every other field keeps its value. The
        preview judges exactly this declaration for each entry, and you can send it in the plan once
        the player picks that target. For a spell usage that takes one target per missile, such as
        *magic missile*'s, the declaration you send names one target for each missile, and the entry
        leaves out the count rejection that this declaration alone would get (see
        [`BattleCandidateJudgement.rejections`][osrlib.crawl.battle.BattleCandidateJudgement.rejections]).

        Args:
            target_id: The id to aim at. It doesn't have to be in `target_ids`.

        Returns:
            A new [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration]. The candidate
                doesn't change.
        """
        if self.target_field == "target_group_id":
            return self.declaration.model_copy(update={"target_group_id": target_id})
        return self.declaration.model_copy(update={"targets": (target_id,)})


class BattleCandidateJudgement(_Model):
    """The session's answer for one [`BattleCandidate`][osrlib.crawl.battle.BattleCandidate] at each of its targets.

    [`BattleRoundPreview.candidates`][osrlib.crawl.battle.BattleRoundPreview.candidates] holds one for
    each candidate you passed to [`preview_battle_round`][osrlib.crawl.battle.preview_battle_round].
    Read `rejections` to enable or disable each target of the action, and show the rejection codes
    as the reason a target is disabled. Read `attack_kinds` to label an attack by how the member
    would make it. The model is frozen.
    """

    model_config = ConfigDict(frozen=True)

    candidate: BattleCandidate
    """The candidate, as you passed it."""
    rejections: dict[str, tuple[Rejection, ...]]
    """Every reason the session would refuse the candidate at each target, keyed by target id.

    There's one entry for each id in the candidate's `target_ids`, in that order. An empty tuple
    means the session would accept that declaration. Each tuple is exactly what
    [`BattleRoundPreview.rejections`][osrlib.crawl.battle.BattleRoundPreview.rejections] would hold
    for the member if you previewed the plan with their declaration replaced by
    `candidate.declaration_for(target_id)`. It has the same codes and params, and every rejection has
    the member's id as its `character` param. A rejection that doesn't depend on the target, such as
    `battle.declaration.weapon_not_wielded`, appears under every target.

    A spell usage that takes one target per missile, such as *magic missile*'s, needs exactly one
    target for each of the caster's missiles, and the SRD lets several missiles strike one target.
    So a declaration with one target is refused with `magic.cast.target_count` whenever the caster
    has more or fewer than one missile, and that rejection is about the declaration, not the
    target. For a `cast` or a scroll read with `use_item` of such a usage, at ids in `targets`, the
    entry is the plan's rejections for `candidate.declaration_for(target_id)` without
    `magic.cast.target_count`. No other check depends on how many targets the declaration names, so
    an entry says whether the target can take a missile, with the rejections that belong to it, such
    as `magic.cast.out_of_range` or `battle.declaration.invisible_target`. An entry for such a usage
    never has `magic.cast.target_count`, whatever the caster's missile count.

    An entry is about the target, not about how many targets the declaration names. For every usage,
    the entries agree with the declaration you send in two ways. A declaration whose targets are
    all accepted ids, in a number the usage takes, is accepted. A declaration that names a refused
    id beside accepted ids, in a number the usage takes, is refused with that id's rejections. A
    declaration that names too few or too many targets gets `magic.cast.target_count` in the plan's
    `rejections`."""
    attack_kinds: dict[str, Literal["melee", "missile"]] = {}
    """Whether an `attack` candidate would be a melee or a missile attack at each target, keyed by
    target id, in the order of `target_ids`.

    It's the decision the session makes when it accepts the round, at the same projected distance
    the rejections are judged at. A weapon with only the `missile` quality, such as a bow, always
    makes a missile attack, and one with only the `melee` quality, such as a sword, always makes a
    melee attack. A weapon with both, such as a dagger, makes a melee attack within 5' of the group
    and a missile attack beyond. So a close and attack with a dagger that stops short of the group
    is a missile attack: the member closes part way, then throws. With no `weapon_id`, it's the kind
    of attack the session makes with the weapon it picks.

    A target has an entry when the session's checks get as far as that decision. Every target the
    session would accept has one. A target refused by a check that comes after the decision has
    one too. Examples are a refusal for reach, for the front rank, for range, or for ammunition,
    `battle.declaration.back_stab_not_melee` with a `"missile"` entry, and
    `battle.declaration.no_mirror`. A target has no entry when the session refuses the attack before it
    decides, because the group is unknown or has fled, the group has no monster to strike, the
    weapon isn't wielded or can't attack, the member can't move for a close, or a check of
    `back_stab` or `move` that comes before the group check refuses it. A candidate that isn't an
    `attack` has no entries.

    The decision can change when the monsters act first. A group that moves before the attack
    comes up changes the distance. So a dagger judged as a throw can resolve as a melee attack, and
    a dagger judged as a melee attack can resolve as a throw. A melee attack that closes from
    beyond 5' into reach stays a melee attack wherever the member ends up. An attack with a weapon
    that has only the `missile` quality, such as a bow, stays a missile attack after a close, even
    one that takes the member within 5'.

    A judgement without `attack_kinds` parses with it empty."""


class BattleRoundPreview(_Model):
    """What a battle round would do with the declarations planned so far, worked out without playing it.

    [`preview_battle_round`][osrlib.crawl.battle.preview_battle_round] returns one. Read `rejections`
    to grey out a choice the session would refuse, and read `advance_feet` and `front_rank` to show
    where the members would stand once their declared moves are made, and `ranks` for the rows they
    would stand in. Read `can_hide` and
    `can_back_stab` to offer a member a `hide` or a back-stab the session would accept beside the
    choices already made, and read `candidates` for the answers to the candidates you passed. The
    model is frozen. A preview without `can_hide` or `can_back_stab`, like one built by osrlib
    2.7.0, parses with each of them empty, and a preview without `candidates`, like one built by
    osrlib 2.10.0, parses with it empty.
    """

    model_config = ConfigDict(frozen=True)

    rejections: dict[str, tuple[Rejection, ...]]
    """Every reason the session would refuse each planned declaration, keyed by the declaring member's
    id. There's one entry for each declaration you passed. An empty tuple means the session would
    accept that declaration.

    The codes and params are the ones
    [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] returns for the same declarations.
    `battle.declaration.roster_mismatch` never appears, because a plan with members still missing
    would always get it."""
    advance_feet: dict[str, int]
    """Where each living member would stand once the planned moves are made, keyed by member id, in feet
    forward of the party line, as in
    [`BattleState.advance_feet`][osrlib.crawl.battle.BattleState.advance_feet]. Every living member has
    an entry. A member with no planned move keeps their current advance, and a member on the line has
    zero. When the planned moves would leave every member the monsters can see behind the line, the
    values are the ones after the line moves back, as the round would leave them."""
    front_rank: dict[str, tuple[str, ...]]
    """For each group that hasn't fled, keyed by group id, the members who would stand in its front rank
    within 5' of it once the planned moves are made, in marching order. It means what
    [`EncounterGroupView.front_rank`][osrlib.crawl.views.EncounterGroupView.front_rank] means, after the
    moves."""
    ranks: tuple[tuple[str, ...], ...] = ()
    """Every row of the party's ranks toward the nearest group once the planned moves are made, nearest
    first, each row in marching order. It means what
    [`EncounterView.ranks`][osrlib.crawl.views.EncounterView.ranks] means, measured where the planned
    moves would leave the members, and the same code builds both. So when the plan makes no move,
    it's the view's `ranks`.

    The nearest group is measured after the moves too. A formation move takes every group back by the
    same distance, so it doesn't change the rows. A trade of marching-order places that a planned
    fall-back makes is in the order within each row. Nothing the monsters do is in it, because the
    session decides that after it rolls initiative. A preview built by osrlib 2.15.0 or earlier parses
    with it empty."""
    can_hide: tuple[str, ...] = ()
    """The declarers who could declare `hide` in this round beside the other planned declarations, in
    marching order. It's what [`EncounterView.can_hide`][osrlib.crawl.views.EncounterView.can_hide]
    means, judged where the members would stand once the other members' planned moves are made, as
    the session judges a `hide`. So a thief in the front rank is here once another member's planned
    `close` takes their place in it, and a thief behind the front rank isn't here once another
    member's planned fighting withdrawal leaves them in it.

    A member declares one action in a round, so each member is judged as if the `hide` took the
    place of their own planned declaration. A member's own planned move never takes them out of the
    list, and a member whose planned declaration is the `hide` is here exactly when `rejections`
    accepts it. For every declarer, membership matches what this function returns for the same plan
    with that member's declaration replaced by a `hide`: the member is here exactly when that
    preview has no rejection for them. When the plan makes no move, the list is the view's
    `can_hide`."""
    can_back_stab: tuple[str, ...] = ()
    """The declarers who could declare an `attack` with
    [`BattleDeclaration.back_stab`][osrlib.crawl.commands.BattleDeclaration.back_stab] in this round
    beside the other planned declarations, in marching order. It's what
    [`EncounterView.can_back_stab`][osrlib.crawl.views.EncounterView.can_back_stab] means, and the
    same rejection codes bound it: a member here never gets `battle.declaration.back_stab_no_ability`
    or `battle.declaration.back_stab_target_aware`, and a declarer outside it always gets one of
    them.

    The session judges every declaration of a round before any of them resolves, and neither check
    reads where the members stand, so the planned declarations don't change the list and it's
    always the view's `can_back_stab`. A member whose planned declaration is a `hide` hasn't hidden
    yet, so outside the party's free round they're here only when they were already hiding. A
    hiding member whose planned move will end the attempt when it comes up is still here."""
    candidates: tuple[BattleCandidateJudgement, ...] = ()
    """The session's answer for each candidate you passed to
    [`preview_battle_round`][osrlib.crawl.battle.preview_battle_round], in the order you passed them.
    It's empty when you passed none.

    A member declares one action in a round, so each candidate is judged as `can_hide` judges a
    `hide`: as if it took the place of the member's own planned declaration, where the other
    members' planned moves would leave the party. The member's own planned move is never made
    first, so a candidate that closes is judged from where the member stands now. For each
    candidate and each of its targets, the entry matches what this function returns for the same
    plan with that member's declaration replaced by `candidate.declaration_for(target_id)`: the
    judgement's `rejections` entry is that preview's `rejections` for the member. For a spell usage
    that takes one target per missile, the entry leaves out `magic.cast.target_count`, as
    [`BattleCandidateJudgement.rejections`][osrlib.crawl.battle.BattleCandidateJudgement.rejections]
    describes."""


def preview_battle_round(
    session,
    declarations: Iterable[BattleDeclaration],
    candidates: Iterable[BattleCandidate] = (),
    *,
    visibility: Visibility = Visibility.PLAYER,
) -> BattleRoundPreview:
    """Judge the declarations planned so far for this battle round, and show where they'd leave the party.

    A battle screen builds a round one member at a time. Call this after each choice, with every
    declaration made so far, to learn whether the session would accept each one and where each member
    would stand. For example, once Hild has planned to close and attack, and her place fills the front
    rank toward the goblins, the preview refuses Osric's close and attack with
    `battle.declaration.not_in_front_rank`. Your screen can then offer Osric a `close` without the
    attack. When the plan is complete, send it in a
    [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound].

    A declaration that acts on another member is judged where the two would stand too. That's a
    potion given to another member to drink, a `give_item`, a staff of healing's touch, and a spell
    cast at a member. So once Hild has planned to close 20' toward the goblins, the preview refuses a
    potion the cleric beside her planned to give her with `battle.declaration.member_out_of_reach`, and
    a *cure light wounds* on her with `magic.cast.out_of_range`.

    The preview runs the checks `ResolveBattleRound` runs before it plays a round, over the same
    projection of the round's declared moves, so the two agree. When `declarations` has one declaration
    for each member in [`EncounterView.declarers`][osrlib.crawl.views.EncounterView.declarers] and every
    entry in the result's `rejections` is empty, `ResolveBattleRound` accepts the same declarations.

    The projection applies each planned move as the party's movement step would: each member's
    `close`, and each `fighting_withdrawal` or `retreat` a member makes alone. A partial plan, one that
    leaves out some declarers, judges each `fighting_withdrawal` or `retreat` as that member's own move,
    even when every member in the plan makes the same one. The complete plan can turn into a formation
    move: when every declarer makes the same defensive move, the whole party moves back as one body,
    the groups move back instead of the members, and the preview of the complete plan shows that. So a
    member's projected advance can change when the last declaration is added. The order of
    `declarations` doesn't matter. The projection doesn't include anything the monsters do,
    because the session decides that after it rolls initiative. So when the monsters act first, a
    member's `close` can fall short of where the preview put them.

    The result's `can_hide` and `can_back_stab` list the members who could still declare a `hide`
    or a back-stab beside the declarations planned so far. Each member is judged as if that
    declaration took the place of their own, so a thief who has planned to close stays in
    `can_hide`, and a thief behind the front rank leaves it once another member's planned fighting
    withdrawal would put them in the front rank. Offer the choice to the members in the list, and
    call this function again once the player picks it.

    The players give no orders to a companion the referee controls and don't see that companion's sheet, which
    the answers about their choices would state: a place in either list says the companion is a thief, and a
    refused spell says what they have memorized. So by default the two lists leave such a companion out, and a
    declaration or a candidate that names them gets only a `party.control.referee_controls` rejection, as in the
    tactical previews. Their declared moves still count toward where everyone would stand, because the party sees
    the moves made. Pass `visibility=Visibility.REFEREE` for the referee's own screen, which gives that companion's
    orders, to judge every declarer. A server that shows a player the result also checks that the player gives the
    orders of each member a declaration names, as it does before it executes a command (see
    [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission]).

    To learn which targets each action on a member's menu reaches before the player picks one, pass
    the actions in `candidates`, one [`BattleCandidate`][osrlib.crawl.battle.BattleCandidate] for
    each action, with the ids to judge it at. The result's `candidates` holds a
    [`BattleCandidateJudgement`][osrlib.crawl.battle.BattleCandidateJudgement] for each one, in the
    order you passed them. Its `rejections` gives every reason the session would refuse the action
    at each target, with the codes and params the plan's own `rejections` use, so you can show them
    as the reason a target is disabled. Its `attack_kinds` says whether an attack would be a melee
    or a missile attack at each target.

    Each candidate is judged as if it took the place of the member's own planned declaration, and
    every other member's planned declaration stands, with its move made. The member's own planned
    move isn't made first, so a candidate that closes is judged from where the member stands now.
    You can pass several candidates for one member, and a candidate for a member who has no
    declaration in the plan. The entries agree exactly with the preview of the plan with the
    member's declaration replaced: for each candidate and target, the entry is what this function
    returns in `rejections` for the member when you pass that plan with
    `candidate.declaration_for(target_id)` in place of the member's declaration.

    The preview judges a candidate at each target, not by the number of targets. For a usage that takes one
    target per missile, such as *magic missile* cast by a 6th-level magic-user with three
    missiles, the entry leaves out the `magic.cast.target_count` that one target alone would get,
    so an accepted entry is a target that can take a missile. A declaration made of accepted targets, in the
    number the usage takes, is accepted, and one that names a refused target among accepted ones is
    refused with that target's rejections. The plan's `rejections` still refuse a declaration
    with too few or too many targets with `magic.cast.target_count`. See
    [`BattleCandidateJudgement.rejections`][osrlib.crawl.battle.BattleCandidateJudgement.rejections]
    for the details.

    Each entry reports only the candidate's own rejections. A candidate that changes the ranks can
    still be accepted when it would refuse another member's planned declaration. For example, a
    close by a member earlier in marching order can take the last place in the front rank toward
    the goblins, which pushes a later member's planned close and attack out of it. The candidate's
    entry is accepted, and the other member's rejection shows in the next preview, once the player
    picks the close. As for the plan, the projection doesn't include anything the monsters do, so
    when the monsters act first, a candidate's `close` can fall short of where the preview put the
    member.

    The call reads the session and changes nothing. It takes no random number and no game time, so
    calling it after every choice costs the game nothing.

    Args:
        session (osrlib.crawl.session.GameSession): A session in `battle` mode.
        declarations: The declarations planned so far, at most one for each member. Each one names a
            member in `EncounterView.declarers`. Any subset of the declarers works, including none.
            A list, a tuple, a generator, or any other iterable works, and the call reads it once.
        candidates: The actions to judge at each of their targets, in the order you want the
            answers. Each one names a member in `EncounterView.declarers`. The default, no
            candidates, gives a result with `candidates` empty and everything else unchanged. Any
            iterable works, as for `declarations`.
        visibility: Who the result is for. The default, `Visibility.PLAYER`, leaves each companion the referee
            controls out of `can_hide` and `can_back_stab`, and answers a declaration or a candidate of theirs with
            only `party.control.referee_controls`. `Visibility.REFEREE` judges every declarer. The two agree in a
            party with no such companion.

    Returns:
        A [`BattleRoundPreview`][osrlib.crawl.battle.BattleRoundPreview] with each declaration's
            rejections, each living member's projected advance, each group's projected front rank,
            who could hide or back-stab beside the plan, and the answer for each candidate.

    Raises:
        ValueError: If no battle is running, a declaration names a member who isn't in
            `EncounterView.declarers`, or two declarations name the same member. Also if a
            candidate's member isn't in `EncounterView.declarers`, its declaration already sets the
            field that `target_field` names (a `target_group_id` that isn't `None`, or a non-empty
            `targets`), its `target_ids` repeats an id, or its declaration is a `move` action with
            a `fighting_withdrawal` or a `retreat`. The message for a candidate says that it's a
            candidate and gives its zero-based position in `candidates`, the member's id, and the
            reason. Fix the call. Nothing in the session changes.
    """
    if session.battle is None:
        raise ValueError("preview_battle_round needs a running battle")
    # Read each argument once, so a generator gives the same result as a list.
    declarations = tuple(declarations)
    candidates = tuple(candidates)
    declarers = _able_declarers(session)
    declarer_ids = [member.id for member in declarers]
    seen: set[str] = set()
    for declaration in declarations:
        if declaration.character_id not in declarer_ids:
            raise ValueError(f"{declaration.character_id!r} isn't one of this round's declarers")
        if declaration.character_id in seen:
            raise ValueError(f"two declarations name {declaration.character_id!r}")
        seen.add(declaration.character_id)
    _check_candidates(candidates, declarer_ids)
    judgement = _judge_round(session, declarers, declarations)
    # Keyed in marching order, so the order of the plan never shows in the result.
    rejections = {member_id: list(judgement.rejections[member_id]) for member_id in declarer_ids if member_id in seen}
    for rejection in judgement.trade_rejections:
        rejections[str(rejection.params["character"])].append(rejection)
    projected = judgement.projected
    replacements = _Replacements(session, declarers, declarations)
    # The players' result judges nothing of a companion the referee controls, whose sheet the answers would state:
    # their declarations and candidates get only `party.control.referee_controls`, and no hide or back-stab is offered.
    # Their declared moves still count toward where everyone would stand, because the party sees them made.
    hidden = _referee_companion_ids(session) if visibility is Visibility.PLAYER else frozenset()
    offered = [member for member in declarers if member.id not in hidden]
    for member_id in rejections:
        if member_id in hidden:
            rejections[member_id] = [_referee_controls_rejection(member_id)]
    return BattleRoundPreview(
        rejections={member_id: tuple(found) for member_id, found in rejections.items()},
        advance_feet={member.id: projected.advance_feet.get(member.id, 0) for member in session.party.living_members()},
        front_rank={
            group.id: tuple(_reachable_front_rank(group, projected))
            for group in session.encounter.groups
            if not group.fled
        },
        ranks=tuple(tuple(row) for row in _ranks_toward_nearest(session, projected)),
        can_hide=tuple(member.id for member in offered if _could_hide(session, replacements, member)),
        can_back_stab=tuple(member_id for member_id in _back_stabbers(session, declarers) if member_id not in hidden),
        candidates=_judge_candidates(session, replacements, candidates, hidden),
    )


def _referee_controls_rejection(member_id: str) -> Rejection:
    """What a players' preview says about a declaration of a companion the referee controls, as the tactical ones do."""
    return Rejection(code="party.control.referee_controls", params={"character": member_id})


def _check_candidates(candidates: Sequence[BattleCandidate], declarer_ids: Sequence[str]) -> None:
    """Raise `ValueError` for the first candidate that `preview_battle_round` can't judge, before anything else.

    Each message names the candidate's zero-based position in `candidates` and its member's id, so a caller that
    passes the message on can tell a bad candidate from a bad declaration. The call reads nothing in the session.
    """
    for index, candidate in enumerate(candidates):
        declaration = candidate.declaration
        member_id = declaration.character_id
        prefix = f"candidate {index} for {member_id!r}"
        if member_id not in declarer_ids:
            raise ValueError(f"{prefix} names a member who isn't one of this round's declarers")
        if candidate.target_field == "target_group_id" and declaration.target_group_id is not None:
            raise ValueError(f"{prefix} already sets target_group_id")
        if candidate.target_field == "targets" and declaration.targets:
            raise ValueError(f"{prefix} already sets targets")
        repeated = next(
            (target_id for target_id in candidate.target_ids if candidate.target_ids.count(target_id) > 1), None
        )
        if repeated is not None:
            raise ValueError(f"{prefix} repeats the target id {repeated!r}")
        move = _declared_move(declaration)
        if move in _DEFENSIVE_MOVES:
            raise ValueError(f"{prefix} makes a {move}, which can't be a candidate")


class _Replacement:
    """The projections of a plan with one member's declaration replaced by a declaration of your choice.

    The replacement may make a `close` or no move, never a `fighting_withdrawal` or a `retreat`. Such a declaration
    changes neither the formation move, which needs every declarer to make the same defensive move, nor the trades
    of marching-order places, which only defensive moves plan and only a defensive move refuses to take part in
    (see `_formation_move` and `_plan_trades`). So the plan with the replacement has no formation move and the same
    trades as the plan without the member. `_plan_member_moves` reads the replacement only for whether it closes
    and on which group, so every replacement that makes no move has one projection, and every replacement that
    closes on the same group has one. This builds each of them once, from the code `_judge_round` uses, and
    `placement` returns the one for a declaration. The call reads state and takes no draw.
    """

    def __init__(self, session, declarers, declarations: Sequence[BattleDeclaration], member_id: str) -> None:
        self._session = session
        self._member_id = member_id
        self._others = {
            declaration.character_id: declaration
            for declaration in declarations
            if declaration.character_id != member_id
        }
        self._trades = _plan_trades(declarers, list(self._others.values()), None)[1]
        self._projections: dict[str | None, _Placement] = {}

    def placement(self, declaration: BattleDeclaration) -> _Placement:
        """Where the members would stand with `declaration` in place of the member's own declaration."""
        closes = _declared_move(declaration) == "close"
        key = declaration.target_group_id if closes else None
        projected = self._projections.get(key)
        if projected is None:
            declared = {**self._others, self._member_id: declaration} if closes else self._others
            projected = _projected_placement(self._session, declared, self._trades, None)
            self._projections[key] = projected
        return projected


class _Replacements:
    """The `_Replacement` of a plan for each member, each built the first time it's asked for."""

    def __init__(self, session, declarers, declarations: Sequence[BattleDeclaration]) -> None:
        self._session = session
        self._declarers = declarers
        self._declarations = declarations
        self._by_member: dict[str, _Replacement] = {}

    def of(self, member_id: str) -> _Replacement:
        """The projections of the plan with `member_id`'s declaration replaced."""
        replacement = self._by_member.get(member_id)
        if replacement is None:
            replacement = _Replacement(self._session, self._declarers, self._declarations, member_id)
            self._by_member[member_id] = replacement
        return replacement


def _judge_candidates(
    session, replacements: _Replacements, candidates: Sequence[BattleCandidate], hidden: frozenset[str]
) -> tuple[BattleCandidateJudgement, ...]:
    """Judge each candidate at each of its targets, in place of its member's planned declaration.

    Each entry is judged with `_judge_declaration`, the code `_judge_round` judges a planned declaration with,
    against the projection `_Replacement` gives for it. So each entry is what `_judge_round` would give the member
    for the plan with their declaration replaced by the entry's declaration, except that an entry for a usage that
    takes one target per missile leaves out `magic.cast.target_count` (see `_one_target_per_missile`). Such a
    declaration plans no trade, so it gets no trade rejection. A candidate of a member in `hidden`, a companion the
    referee controls in a players' preview, is judged at no target: each entry is `party.control.referee_controls`,
    and it has no attack kinds. The call reads state and takes no draw.
    """
    judgements = []
    for candidate in candidates:
        member_id = candidate.declaration.character_id
        if member_id in hidden:
            refused = (_referee_controls_rejection(member_id),)
            judgements.append(
                BattleCandidateJudgement(
                    candidate=candidate,
                    rejections={target_id: refused for target_id in candidate.target_ids},
                    attack_kinds={},
                )
            )
            continue
        replacement = replacements.of(member_id)
        member = session.member(member_id)
        rejections: dict[str, tuple[Rejection, ...]] = {}
        attack_kinds: dict[str, Literal["melee", "missile"]] = {}
        per_missile = _one_target_per_missile(session, candidate, member)
        for target_id in candidate.target_ids:
            declaration = candidate.declaration_for(target_id)
            judged = _judge_declaration(session, declaration, member, replacement.placement(declaration))
            found = judged.rejections
            if per_missile:
                # The count belongs to the declaration, not to the target (see `_one_target_per_missile`).
                found = [rejection for rejection in found if rejection.code != "magic.cast.target_count"]
            rejections[target_id] = tuple(found)
            if judged.missile is not None:
                attack_kinds[target_id] = "missile" if judged.missile else "melee"
        judgements.append(
            BattleCandidateJudgement(candidate=candidate, rejections=rejections, attack_kinds=attack_kinds)
        )
    return tuple(judgements)


def _one_target_per_missile(session, candidate: BattleCandidate, member) -> bool:
    """Whether a `targets` candidate casts a usage that takes one target per missile, such as *magic missile*'s.

    Such a usage needs exactly one target for each of the caster's missiles (see `validate_cast`), so a declaration
    with one target is refused with `magic.cast.target_count` whenever the caster has more or fewer than one
    missile. No other check of a cast or a scroll read depends on how many targets the declaration names, so
    `_judge_candidates` judges each entry with the target named once and leaves that rejection out. The usage is
    found as the checks find it: the `cast`'s spell and usage, or a scroll read's spell and usage, which default as
    `_validate_magic_item_declaration` defaults them. A candidate whose spell, usage, or item the session can't find
    isn't one, and its entries keep every rejection. The answer reads the usage alone, never a missile count, so
    the call costs the same whatever the count is. It reads state and takes no draw.
    """
    from osrlib.crawl import _magic_items

    declaration = candidate.declaration
    if candidate.target_field != "targets":
        return False
    spell_id, mode_key, reversed_ = declaration.spell_id, declaration.spell_mode, declaration.reversed
    reads_scroll = declaration.action == "use_item" and declaration.item_id is not None
    if reads_scroll:
        instance = member.inventory.magic_item(declaration.item_id)
        if instance is None or magic_item_template(instance).category is not MagicItemCategory.SCROLL:
            return False
        remaining = _scroll_spells(instance)
        spell_id = spell_id or (remaining[0] if remaining else None)
        if spell_id not in remaining:
            return False
    elif declaration.action != "cast":
        return False
    if spell_id is None:
        return False
    try:
        spell = session._named_spell(spell_id)
        if reads_scroll:
            mode_key = mode_key or _magic_items._first_scroll_mode(spell, reversed=reversed_)
        if mode_key is None:
            return False
        mode = spell.mode(mode_key, reversed=reversed_)
    except ValueError:
        return False
    targeting, effect = mode.targeting, mode.effect
    return (
        targeting is not None
        and targeting.mode is TargetingMode.UP_TO_N
        and effect is not None
        and "missiles_base" in effect.params
    )


def _could_hide(session, replacements: _Replacements, member) -> bool:
    """Whether the round would accept a `hide` by `member` in place of their own planned declaration.

    It judges the `hide` with `_judge_declaration` against the projection of the plan with the member's
    declaration replaced (see `_Replacement`), so the `hide` is judged where the other members' planned moves
    would leave the party, without the member's own planned declaration. A `hide` makes no move and plans no
    trade of marching-order places, so it gets no trade rejection, and the member could hide when the
    judgement gives them no rejection. The call reads state and takes no draw.
    """
    hide = BattleDeclaration(character_id=member.id, action="hide")
    return not _judge_declaration(session, hide, member, replacements.of(member.id).placement(hide)).rejections


def _back_stabbers(session, declarers) -> tuple[str, ...]:
    """The declarers whose back-stab the round wouldn't refuse for the member, in the order of `declarers`.

    Each declarer is judged by `_fleeing_rejection` and `_back_stab_rejection` on a bare-handed `attack` that
    sets `back_stab`, the first checks `_check_declaration` runs, so the list is who passes
    `battle.declaration.member_afraid`, `battle.declaration.member_deserting`,
    `battle.declaration.back_stab_no_ability`, and `battle.declaration.back_stab_target_aware`, the checks that
    read the member and not the declaration.
    None of them reads where the members stand, so the round's planned moves don't change the list.
    [`EncounterView.can_back_stab`][osrlib.crawl.views.EncounterView.can_back_stab] and
    [`BattleRoundPreview.can_back_stab`][osrlib.crawl.battle.BattleRoundPreview.can_back_stab] both come
    from here. The call reads state and takes no draw.
    """
    stabs = (
        (member, BattleDeclaration(character_id=member.id, action="attack", back_stab=True)) for member in declarers
    )
    return tuple(
        member.id
        for member, stab in stabs
        if (_fleeing_rejection(session, stab, member) or _back_stab_rejection(session, stab, member)) is None
    )


# ---------------------------------------------------------------------- start and end


def start_battle(session, *, party_free_round: bool = False, monsters_free_round: bool = False) -> list[Event]:
    """Start a battle on the session's open encounter and put the session in `battle` or `tactical` mode.

    Don't call this in normal play. Execute [`EngageBattle`][osrlib.crawl.commands.EngageBattle]
    instead, and the session calls this for you. It also calls this when the monsters attack and
    when pursuing monsters catch the party. The command works out which side surprised the other,
    and the command log records it, so a replay of the log reproduces the fight. A direct call
    changes the session outside any command, so a replay doesn't reproduce it. Call this only from
    code that runs outside the session's commands, like a test of combat.

    The session needs an open encounter, because the battle uses that encounter's groups and their
    distances, and it must not have a battle open already. When this function returns, the session
    is in `battle` mode, or in `tactical` mode when the battle opens on a grid, and `session.battle` contains a
    [`BattleState`][osrlib.crawl.battle.BattleState]. From there, each round in `battle` mode is one
    [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] command, and each round in `tactical` mode opens
    with [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound].

    A group with a morale score of 2 never fights, so it flees as soon as the battle starts. That
    can end the battle before any round. When a cleric turned only part of a group, the turned
    monsters split off as a new group, which flees from the first round.

    A side that surprised the other gets one free round, in which the other side doesn't act:

    - The monsters' free round runs inside this call, before the party can act.
    - On the party's free round, the monsters don't act in the first round, which you resolve
      with the first `ResolveBattleRound`, or play on the grid.
      [`BattleState.monsters_hold_rounds`][osrlib.crawl.battle.BattleState.monsters_hold_rounds]
      counts the rounds in which the monsters still don't act.

    Args:
        session (osrlib.crawl.session.GameSession): The running session, with `session.encounter` set.
        party_free_round: True when the monsters were surprised. The monsters then don't act in the
            first round.
        monsters_free_round: True when the party was surprised. The monsters then act once inside
            this call, before the party declares anything.

    Returns:
        The opening events: the [`BattleStartedEvent`][osrlib.crawl.events.BattleStartedEvent], the
        [`PartyRanksChangedEvent`][osrlib.crawl.events.PartyRanksChangedEvent] that states the ranks as an abstract
        battle opens or the [`BattlefieldSetEvent`][osrlib.crawl.events.BattlefieldSetEvent] and placements of a grid, a
        [`MonsterFledEvent`][osrlib.crawl.events.MonsterFledEvent] followed by a
        [`MonsterEscapedEvent`][osrlib.crawl.events.MonsterEscapedEvent] for each group that ran at once (on a hex under
        `combat_mode="tactical"`, these come before the ranks or the grid), the events of the monsters' free round,
        including the clock advancing one round, and a [`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent] when
        the opening alone ends the battle.

    Raises:
        ValueError: If no encounter is open on the session, or if a battle is already open on it. The
            session is left as it was, with no draws taken and no time passed.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.battle import start_battle
        from osrlib.crawl.commands import EnterDungeon, SessionMode, SpawnMonsters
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

        # The goblins were surprised, so the party gets the first round free.
        events = start_battle(session, party_free_round=True)
        assert [event.code for event in events] == ["battle.started", "battle.ranks.changed"]
        assert session.mode is SessionMode.BATTLE
        assert session.battle.round == 0
        assert session.battle.monsters_hold_rounds == 1
        ```
    """
    if session.encounter is None:
        raise ValueError("no encounter is open on the session")
    if session.battle is not None:
        raise ValueError("a battle is already open on the session")
    from osrlib.crawl import _tactical_battle, _tactical_hex

    state = BattleState(
        started_round=session.clock.rounds,
        monsters_hold_rounds=1 if party_free_round else 0,
        range_scale=_range_scale(session),
    )
    session.battle = state
    session.encounter.fought = True
    if session.encounter.flight is not None:
        # However the fight starts, a party that was running has stopped.
        session.encounter.flight.caught = True
    # The members who begin the battle are counted before anyone falls in it, for the retainers' loyalty checks.
    _peril._open_battle(session)
    tactical = _tactical_battle._fights_on_grid(session)
    session.mode = SessionMode.TACTICAL if tactical else SessionMode.BATTLE
    living = session.party.living_members()
    groups = session.encounter.groups
    events: list[Event] = [
        BattleStartedEvent(
            advance_feet={member.id: 0 for member in living},
            group_distance_feet={group.id: group.distance_feet for group in groups},
            group_member_ids={group.id: tuple(group.monster_ids) for group in groups},
        )
    ]
    if tactical:
        # A battle on the grid has squares instead of ranks, so it states where everyone stands instead.
        events.extend(_tactical_battle._open_field(session))
    # On a hex the groups that won't fight leave before anyone asks whether the battle starts on the grid, and the
    # ranks are stated only if it doesn't.
    awaits_grid = _tactical_hex._awaits_grid(session)
    if not tactical and not awaits_grid:
        # Nothing about the ranks is stated yet, so the check states them right after the battle starts.
        session._ranks_stated = (None, None)
        events.extend(_ranks_check(session))
    for group in session.encounter.groups:
        events.extend(_flee_if_unwilling(session, group))
    events.extend(_split_off_shaken(session))
    if not tactical and not awaits_grid:
        events.extend(_ranks_check(session))
    end_events = _check_ends(session, party_retreating=False)
    if end_events is not None:
        return [*events, *end_events]
    if awaits_grid:
        events.extend(_tactical_hex._close_in(session))
        if state.grid is None:
            session._ranks_stated = (None, None)
            events.extend(_ranks_check(session))
    if monsters_free_round and state.grid is not None:
        from osrlib.crawl import _tactical_turns

        events.extend(_tactical_turns._free_round(session))
    elif monsters_free_round:
        events.extend(_confusion_saves(session, party=False))
        events.extend(_monster_block(session, free_round=True))
        session._free_will = frozenset()
        session._confusion_checked = frozenset()
        state.round += 1
        events.extend(_round_passes(session))
        events.extend(_ranks_check(session))
        events.extend(_slay_helpless_party(session))
        end_events = _check_ends(session, party_retreating=False)
        if end_events is not None:
            events.extend(end_events)
        events.extend(_tactical_hex._close_in(session))
    return events


def _flee_if_unwilling(session, group) -> list[Event]:
    """Send a group whose morale score is 2 out of the battle, because the SRD says it won't fight.

    The group runs as it enters the battle: when the battle starts, or when a referee's spawn adds
    it to a battle that's already running, and at once when a referee's ruling sets its score to 2 during a battle.
    It gets away at once, so the `MonsterEscapedEvent` comes right after its `MonsterFledEvent`. A group that has held
    two morale checks in the encounter stays (see `_held_twice`), because the SRD says "If a monster makes two
    successful morale checks in an encounter, it will fight until killed".
    """
    if group.fled or _group_morale_score(session, group) != 2 or _held_twice(group):
        return []
    _mark_fled(session, group)
    fields = _group_fields(session, group)
    return [
        MonsterFledEvent(code="battle.side.fled", group_id=group.id, **fields),
        MonsterEscapedEvent(group_id=group.id, **fields),
    ]


def _mark_fled(session, group) -> None:
    """Record that a group has left the fight. A group on its way to the grid stops approaching it."""
    group.fled = True
    grid = session.battle.grid if session.battle is not None else None
    if grid is not None and group.id in grid.approaching:
        grid.approaching = {key: feet for key, feet in grid.approaching.items() if key != group.id}


def _check_ends(session, *, party_retreating: bool) -> list[Event] | None:
    """Return the end-of-battle events when a terminal state holds, else `None`.

    Defeat ends the battle and its encounter with no rewards, through `_abandon_encounter`: the monsters' effects
    end, and a keyed area keeps its survivors. Defeat holds when no member stands,
    which means every member is dead or petrified. At a round's end `_slay_helpless_party` runs first, so a party in
    which nobody can act is slain and then found lost here. The session's check for a lost party makes
    the transition to `game_over` and posts the ending event, so a party lost to a
    blade trap and a party lost to ogres end the same way.
    """
    from osrlib.crawl import encounter as encounter_module

    if not _anyone_standing(session.party):
        return [BattleEndedEvent(code="battle.ended.defeat"), *encounter_module._abandon_encounter(session)]
    groups = session.encounter.groups
    # A charmed survivor neither keeps the battle open nor counts as having fled. On the grid its last
    # uncharmed companion may already have crossed an exit, leaving the group itself still on the field.
    grid = session.battle.grid
    left = {entry.id for entry in grid.left} if grid is not None else set()
    done = all(
        group.fled
        or not any(monster.id not in left for monster in _opponents(session, group))
        or _all_routed(session, group)
        for group in groups
    )
    if done:
        # A wholly turned or afraid group past FLEE_EXIT_FEET has got away too, even when its own move never took it
        # out, so it ends the battle marked fled, as it would have after its next move. On the grid that's a group
        # whose living monsters have all left by an exit while another of it died on the field.
        escaped: list[Event] = []
        for group in groups:
            if not group.fled and _all_routed(session, group):
                group.fled = True
                escaped.append(MonsterEscapedEvent(group_id=group.id, **_group_fields(session, group)))
        return [
            *escaped,
            BattleEndedEvent(code="battle.ended.victory"),
            *encounter_module.end_encounter(session, "victory"),
        ]
    if party_retreating:
        # The chase starts from the standing member nearest a pursuer, so read the positions before the battle
        # ends. A statue doesn't run, so it doesn't count.
        standing = [member for member in session.party.members if _stands(member)]
        distances = {
            group.id: min(_member_distance(session, member.id, group) for member in standing) for group in groups
        }
        return encounter_module._start_flight(session, distances, fled_through=None)
    return None


def _slay_helpless_party(session) -> list[Event]:
    """At the end of a battle round, slay a party in which nobody can act while a monster that can act is in the fight.

    The OSE SRD's carcass crawler: "Paralysed victims will be devoured, if the crawler is left in peace." osrlib
    applies that to every monster and NPC adventurer, and to sleeping members as well as paralysed ones. When no living
    member can act, because each is paralysed, petrified, or asleep (see
    [`incapacitated`][osrlib.core.combat.incapacitated]), and `_monster_can_act_on` finds a monster that can, every
    paralysed or sleeping member dies through [`kill`][osrlib.core.effects.kill], and a statue stays a statue. Nobody
    is left standing then, so the end check that follows ends the battle in defeat, and the session ends in
    `game_over` as it does for every lost battle.

    A confused member acts by the behaviour table and an entangled one can still fight, so neither is helpless. How
    long a condition has left doesn't matter: a condition that runs out as the round's clock moves is gone before
    this runs, because each caller runs it after `_round_passes`. The call draws nothing.

    Returns:
        The events of the deaths, or nothing when a member can act or no monster that can act is in the fight.
    """
    if session.battle is None or session.encounter is None:
        return []
    living = session.party.living_members()
    if any(not incapacitated(member) for member in living) or not _monster_can_act_on(session):
        return []
    events: list[Event] = []
    for member in living:
        if not has_condition(member, Condition.PETRIFIED):
            events.extend(kill(member))
    return events


def _monster_can_act_on(session) -> bool:
    """Whether a monster or NPC adventurer that can act is still in the battle, to do what it likes to a helpless party.

    It is alive, uncharmed, and able to act. A sleeping, paralysed, or petrified monster doesn't count, and a
    confused one does. It isn't running: its group hasn't fled and isn't fleeing after a failed morale check, and the
    monster itself isn't turned or afraid (see `_shaken`). On the grid it also stands on the battlefield, so a monster
    that has left by an exit or is still waiting to enter doesn't count. A monster the party's surprise holds for a
    round counts, because it's in the fight and acts in the next round. The call reads state and draws nothing.
    """
    from osrlib.crawl import _tactical_battle

    grid = session.battle.grid
    present = _tactical_battle._present(session, grid) if grid is not None else None
    for group in session.encounter.groups:
        if group.fled or group.fleeing:
            continue
        for monster in _opponents(session, group):
            if incapacitated(monster) or _shaken(monster):
                continue
            if present is None or monster.id in present:
                return True
    return False


def _all_routed(session, group) -> bool:
    living = _living_monsters(session, group)
    grid = session.battle.grid if session.battle is not None else None
    if grid is not None:
        # On the grid a group is gone once every living monster of it has crossed an exit, however the last one on
        # the field stopped being there.
        left = {entry.id for entry in grid.left}
        return bool(living) and all(monster.id in left for monster in living)
    return (
        bool(living)
        and all(_shaken(monster) for monster in living)
        and _nearest_member_distance(session, group) > _scaled_feet(FLEE_EXIT_FEET, _range_scale(session))
    )


# ---------------------------------------------------------------------- declarations


def _able_declarers(session) -> list:
    return [member for member in session.party.living_members() if not incapacitated(member)]


def _find_wielded(session, member, weapon_id: str | None):
    """Return the wielded attack for a declaration: a mundane template or a magic instance.

    A torch burning on the member is in their hand, because lighting a torch uses up the item and leaves a light
    effect on the member. So `"torch"` finds the torch template while a torch burns, with or without an unlit torch
    in the member's wielded slots (see `_light._burning_torches`). Once the light is out, the member holds that torch
    no longer.
    """
    if weapon_id is None:
        return None
    for instance in member.inventory.wielded:
        if isinstance(instance, MagicItemInstance):
            if instance.instance_id == weapon_id:
                return instance
        elif instance.template.id == weapon_id:
            return instance.template
    if weapon_id == "torch" and _light._burning_torches(session, member.id):
        torch = load_equipment().get("torch")
        return torch if isinstance(torch, GearTemplate) else None
    return None


def _with_default_weapon(session, declaration: BattleDeclaration, member, placement: _Geometry) -> BattleDeclaration:
    """Fill in the weapon of an `attack` that has none, by the rules `BattleDeclaration.weapon_id` gives.

    An improvised weapon here is a mundane gear item whose stats come from its `combat` facet, like a
    torch. The round handler calls this once, when it accepts the round, so the rest of the round
    reads the chosen weapon as if the player had named it. The member's distance to the group in
    `placement` decides between a melee and a missile weapon, and a missile weapon's reach. The
    pre-phase passes the projection of the round's declared moves, so a member who closes into reach
    with a dagger strikes with it, and a member who stays back throws it.

    Returns:
        The declaration with `weapon_id` set to a magic weapon's instance id or a mundane weapon's
        catalog id. The declaration unchanged when it isn't an `attack`, already has a weapon, aims at
        a group that's gone or fled, or the member wields nothing that suits the attack.
    """
    if declaration.action != "attack" or declaration.weapon_id is not None:
        return declaration
    group = _group_by_id(session, declaration.target_group_id)
    if group is None or group.fled:
        return declaration
    distance = placement.distance(member.id, group)
    stack = _named_ammunition(declaration, member)
    chosen = _default_launcher_id(session, member, stack, distance) if stack is not None else None
    if chosen is None:
        chosen = _default_weapon_id(session, member, distance)
    if chosen is None:
        return declaration
    return declaration.model_copy(update={"weapon_id": chosen})


def _default_launcher_id(session, member, stack: ItemInstance | MagicItemInstance, distance: int) -> str | None:
    """The wielded weapon that fires `stack`, plain or enchanted, for an `attack` that names it and no weapon, or None.

    It's the first wielded weapon, in the order the member equipped them, that fires the stack and whose long range
    reaches `distance`, or the first that fires it when none reaches. With none, `_with_default_weapon` chooses as it
    does for an attack that names no ammunition, and the attack's ammunition check refuses the round. The call reads
    state and takes no draw.
    """
    launchers = [held for held in member.inventory.wielded if _fires_ammunition(held, stack)]
    for held in launchers:
        facet = _declaration_facet(held if isinstance(held, MagicItemInstance) else held.template)
        ranges = getattr(facet, "missile_ranges", None)
        if ranges is None or distance <= _scaled_feet(ranges.long.max_feet, _range_scale(session)):
            return _held_weapon_id(held)
    return _held_weapon_id(launchers[0]) if launchers else None


def _held_weapon_id(held) -> str:
    """The id a declaration names a wielded item by: a magic item's instance id, a mundane item's catalog id."""
    return held.instance_id if isinstance(held, MagicItemInstance) else held.template.id


def _default_weapon_id(session, member, distance: int) -> str | None:
    """The wielded weapon a member attacks with at `distance` when no weapon is named, or None for unarmed.

    Within 5' it's the first wielded weapon with the `melee` quality. Farther away it's the first wielded weapon with
    the `missile` quality whose long range reaches `distance`, or the first missile weapon when none reaches. Farther
    away, a weapon that needs ammunition, such as a bow, counts only while the member carries plain ammunition it
    fires, so a member with a dagger and a bow with no arrows throws the dagger. When no missile weapon is armed, the
    choice is made among them all, and the shot's ammunition check refuses the round. A true
    weapon comes before an improvised one, a mundane gear item whose stats come from its `combat` facet, such as a
    torch. A burning torch that the member lit from a stack they wielded, whose light has the `in_hand` param, is an
    improvised weapon after the wielded ones, so a member who lit their last wielded torch still swings it. A torch
    lit from the pack is swung only when the declaration names `"torch"` (see `_find_wielded`).
    Splash gear is never chosen. `_with_default_weapon` and a confused member's blow (see
    `_confused_party_overrides`) both choose this way. The call reads state and takes no draw.

    Returns:
        A magic weapon's instance id, a mundane weapon's catalog id, or None when the member wields nothing that suits
        the attack.
    """
    missile = distance > MELEE_RANGE_FEET
    wanted = WeaponQuality.MISSILE if missile else WeaponQuality.MELEE
    weapons, improvised = [], []
    for held in member.inventory.wielded:
        is_magic = isinstance(held, MagicItemInstance)
        facet = _declaration_facet(held if is_magic else held.template)
        qualities = getattr(facet, "qualities", ())
        if wanted in qualities and WeaponQuality.SPLASH not in qualities:
            kind = improvised if not is_magic and isinstance(held.template, GearTemplate) else weapons
            kind.append((held.instance_id if is_magic else held.template.id, facet))
    if not missile and "torch" not in [weapon_id for weapon_id, _ in improvised]:
        if any(
            effect.definition.params.get("in_hand") is True for effect in _light._burning_torches(session, member.id)
        ):
            improvised.append(("torch", getattr(load_equipment().get("torch"), "combat", None)))
    suitable = weapons + improvised
    if not suitable:
        return None
    if missile:
        # A weapon that needs ammunition counts only while the member has plain ammunition for it. With none armed,
        # the choice falls back to every missile weapon, and the shot's ammunition check refuses the round.
        armed = [
            (weapon_id, facet)
            for weapon_id, facet in suitable
            if (held := _find_wielded(session, member, weapon_id)) is None
            or not _needs_ammunition(session, held)
            or _plain_unit(member, held) is not None
        ]
        suitable = armed or suitable
        for weapon_id, facet in suitable:
            ranges = getattr(facet, "missile_ranges", None)
            if ranges is None or distance <= _scaled_feet(ranges.long.max_feet, _range_scale(session)):
                return weapon_id
    return suitable[0][0]


def _declaration_facet(weapon):
    """The combat stats behind a declaration: a facet, a template, or a magic base."""
    if isinstance(weapon, MagicItemInstance):
        from osrlib.core.combat import attack_facet

        return attack_facet(weapon)
    return getattr(weapon, "combat", weapon)


def _is_missile_declaration(weapon, distance_feet: int) -> bool:
    if weapon is None:
        return False
    facet = _declaration_facet(weapon)
    qualities = getattr(facet, "qualities", ())
    if WeaponQuality.MISSILE not in qualities:
        return False
    return WeaponQuality.MELEE not in qualities or distance_feet > MELEE_RANGE_FEET


def _group_by_id(session, group_id: str | None):
    if group_id is None:
        return None
    for group in session.encounter.groups:
        if group.id == group_id:
            return group
    return None


def _sole_target(
    declaration: BattleDeclaration, member_id: str, *, required: bool
) -> tuple[str | None, list[Rejection]]:
    """Return the one id in `targets` that a potion, a staff of healing, or a hand-over acts on, as a pair.

    The pair is `(target_id, rejections)`. A potion and a staff of healing act on at most one creature, and an
    empty `targets` means the declaring member, so `target_id` is None then. A hand-over has no default recipient,
    so `_hand_over` passes `required=True`, and the declaration needs exactly one id. Any other number of ids gets
    `battle.declaration.target_count`, with the declaring member's id as `character`, 1 as `expected`, and the
    number of ids given as `supplied`. The target is None when there are rejections.
    """
    supplied = len(declaration.targets)
    if supplied == 1:
        return declaration.targets[0], []
    if supplied == 0 and not required:
        return None, []
    return None, [
        Rejection(
            code="battle.declaration.target_count",
            params={"character": member_id, "expected": 1, "supplied": supplied},
        )
    ]


_DEFENSIVE_MOVES = ("fighting_withdrawal", "retreat")
"""The SRD's two ways out of melee, which a member makes either with the formation or alone.

When every declarer makes the same one, the whole formation makes it. Otherwise each one moves its
member back alone. `close` isn't here, because a `close` is always the declaring member's own.
"""


class _Trade(NamedTuple):
    """A trade of marching-order places that a member falling back alone asked for, planned for the movement step."""

    member_id: str
    """The member who falls back alone."""
    replacement_id: str
    """The member they named, who takes their place in the marching order."""
    move: str
    """`fighting_withdrawal` or `retreat`, which picks the event's code."""


def _declared_move(declaration: BattleDeclaration) -> str | None:
    """The move a declaration makes in the party's movement step, or None when it makes none.

    A `move` action makes its `move`, and an `attack` that sets `move="close"` makes the close before the
    attack. No other action moves its member, because the pre-phase refuses any other action that sets a
    move (see `_combination_rejection`).
    """
    if declaration.action == "move":
        return declaration.move
    if declaration.action == "attack" and declaration.move == "close":
        return "close"
    return None


def _combination_rejection(declaration: BattleDeclaration) -> Rejection | None:
    """Return why a declaration's `move` can't go with its action, or None when it can.

    A `move` action takes any move, and an `attack` takes a `close`. A `cast` that sets any move gets
    `battle.declaration.cast_cannot_move`, because the OSE SRD says "The spell caster cannot move and cast a
    spell in the same round". A `turn_undead`, a `use_item`, a `give_item`, a `wake`, a `ready_item`, a `hide`, or a
    `hold` that sets any move, and an `attack` with a `fighting_withdrawal` or a `retreat`, get
    `battle.declaration.move_not_combinable`.
    Both have the member's id as `character`. The call takes no draw.
    """
    if declaration.move is None or declaration.action == "move":
        return None
    if declaration.action == "attack" and declaration.move == "close":
        return None
    if declaration.action == "cast":
        return Rejection(code="battle.declaration.cast_cannot_move", params={"character": declaration.character_id})
    return Rejection(code="battle.declaration.move_not_combinable", params={"character": declaration.character_id})


def _formation_move(declarations: Sequence[BattleDeclaration]) -> str | None:
    """Return the defensive move the whole formation makes this round, or `None` when it makes none.

    The formation makes a `fighting_withdrawal` or a `retreat` when every declaration is that same
    move, including a round with one declarer. Dead and incapacitated members don't declare, so they
    don't count. Any other defensive move is a member's move alone.
    """
    moves = [declaration.move if declaration.action == "move" else None for declaration in declarations]
    first = moves[0] if moves else None
    if first in _DEFENSIVE_MOVES and all(move == first for move in moves):
        return first
    return None


def _plan_trades(
    declarers, declarations: Sequence[BattleDeclaration], formation: str | None
) -> tuple[list[Rejection], list[_Trade]]:
    """Judge each `replacement_id`, and plan the trades of marching-order places for the movement step.

    `BattleDeclaration.replacement_id` gives the rules. A member who falls back alone names nobody or
    names one member. The named member has to be another declarer who isn't falling back too, and nobody
    earlier in marching order may have named them already, or the withdrawing member gets
    `battle.declaration.replacement_unavailable`. Their rank, their rate, their action, and whether they
    can move don't matter, because the trade moves nobody.

    In a formation move, every declarer moves with the party, so a declaration that sets
    `replacement_id` gets `battle.declaration.replacement_unavailable`. A `replacement_id` on any other
    declaration is ignored.

    A dry run passes the declarations planned so far, which can leave out some declarers. A declarer with
    no declaration yet isn't falling back, as far as the plan says, so naming one is no fault.

    The checks read state and take no draw, so a refused round costs nothing.

    Args:
        declarers: The living, able members who have to declare this round, in marching order.
        declarations: The round's declarations, at most one per declarer.
        formation: The formation move the declarations make, or None.

    Returns:
        The rejections, in marching order, and the trades, in marching order of the members who fall
            back. The trades stand only when there are no rejections.
    """
    by_id = {declaration.character_id: declaration for declaration in declarations}
    rejections: list[Rejection] = []
    if formation is not None:
        for member in declarers:
            replacement_id = by_id[member.id].replacement_id
            if replacement_id is not None:
                rejections.append(
                    Rejection(
                        code="battle.declaration.replacement_unavailable",
                        params={"character": member.id, "replacement": replacement_id},
                    )
                )
        return rejections, []
    declarer_ids = [member.id for member in declarers]
    named: set[str] = set()
    trades: list[_Trade] = []
    for member in declarers:
        declaration = by_id.get(member.id)
        move = _declared_move(declaration) if declaration is not None else None
        if declaration is None or move not in _DEFENSIVE_MOVES or declaration.replacement_id is None:
            continue
        replacement_id = declaration.replacement_id
        claimed = replacement_id in named
        named.add(replacement_id)
        named_declaration = by_id.get(replacement_id)
        if (
            claimed
            or replacement_id == member.id
            or replacement_id not in declarer_ids
            or (named_declaration is not None and _declared_move(named_declaration) in _DEFENSIVE_MOVES)
        ):
            rejections.append(
                Rejection(
                    code="battle.declaration.replacement_unavailable",
                    params={"character": member.id, "replacement": replacement_id},
                )
            )
            continue
        trades.append(_Trade(member_id=member.id, replacement_id=replacement_id, move=move))
    return rejections, trades


def _back_stab_rejection(session, declaration: BattleDeclaration, member, *, unaware: bool = False) -> Rejection | None:
    """Return the first back-stab check a declaration fails before its action's own checks, or `None`.

    A declaration without `back_stab` passes. Otherwise the checks run in this order, and each
    rejection has the member's id as its `character` param:

    1. `battle.declaration.back_stab_not_attack`: the action isn't `attack`.
    2. `battle.declaration.back_stab_no_ability`: the member's class has no `back_stab` ability.
    3. `battle.declaration.back_stab_target_aware`: the monsters aren't held by the party's surprise,
       so [`BattleState.monsters_hold_rounds`][osrlib.crawl.battle.BattleState.monsters_hold_rounds]
       is zero, and the member isn't in
       [`BattleState.hiding`][osrlib.crawl.battle.BattleState.hiding].

    The pre-phase reads `monsters_hold_rounds` before the monster block of the round spends it, so a
    back-stab accepted in the free round stays a back-stab for every attack roll of that round. The check
    reads only whether the member is hiding, never how the hide in shadows roll went, so a refusal
    reveals nothing the referee keeps from the players.

    A tactical battle passes `unaware` when the grid makes the target unaware another way, which skips the third
    check (see `_tactical_actions`).
    """
    if not declaration.back_stab:
        return None
    params = {"character": member.id}
    if declaration.action != "attack":
        return Rejection(code="battle.declaration.back_stab_not_attack", params=params)
    if not any(ability.tag == "back_stab" for ability in member.definition.abilities):
        return Rejection(code="battle.declaration.back_stab_no_ability", params=params)
    if not unaware and session.battle.monsters_hold_rounds <= 0 and member.id not in session.battle.hiding:
        return Rejection(code="battle.declaration.back_stab_target_aware", params=params)
    return None


def _ammunition_action_rejection(declaration: BattleDeclaration, member) -> Rejection | None:
    """Return `battle.declaration.ammunition_not_attack` for ammunition named on an action other than `attack`.

    It returns None for any other declaration. It comes after the back-stab checks. The call reads the declaration
    alone and takes no draw.
    """
    if declaration.ammunition_id is None or declaration.action == "attack":
        return None
    return Rejection(code="battle.declaration.ammunition_not_attack", params={"character": member.id})


def _ammunition_item_rejection(declaration: BattleDeclaration, member) -> Rejection | None:
    """Why an `attack` can't name the item in its `ammunition_id`, before the kernel's checks, or None.

    The id is an enchanted stack's instance id or a mundane item's catalog id. It has to name an item the member has,
    or the attack gets `battle.declaration.ammunition_not_carried`, and the item has to be ammunition, or it gets
    `battle.declaration.not_ammunition`. Both have the member's id as `character` and the id as `item`. Whether the
    weapon fires the stack and whether any units are left are the checks of
    [`validate_attack`][osrlib.core.combat.validate_attack]. The player view shows an item's mundane base and its count
    whether or not it's identified, so neither refusal reveals anything. The call reads state and takes no draw.
    """
    if declaration.ammunition_id is None:
        return None
    params = {"character": member.id, "item": declaration.ammunition_id}
    stack = member.inventory.magic_item(declaration.ammunition_id)
    if stack is None:
        carried = [
            instance
            for instance in member.inventory.all_instances()
            if isinstance(instance, ItemInstance) and instance.template.id == declaration.ammunition_id
        ]
        if not carried:
            return Rejection(code="battle.declaration.ammunition_not_carried", params=params)
        stack = carried[0]
    if _ammunition_template(stack) is None:
        return Rejection(code="battle.declaration.not_ammunition", params=params)
    return None


def _named_ammunition(declaration: BattleDeclaration, member) -> ItemInstance | MagicItemInstance | None:
    """The ammunition an `attack` names in `ammunition_id`, or None when it names none the member has.

    An enchanted stack is found by its instance id. Plain ammunition is found by its catalog id, as the first stack
    with that id in the member's carried items.
    """
    if declaration.ammunition_id is None:
        return None
    stack = member.inventory.magic_item(declaration.ammunition_id)
    if stack is not None:
        return stack if _ammunition_template(stack) is not None else None
    for item in member.inventory.items:
        if (
            isinstance(item, ItemInstance)
            and item.template.id == declaration.ammunition_id
            and _ammunition_template(item) is not None
        ):
            return item
    return None


def _launcher_ids(session) -> frozenset[str]:
    """Return the IDs of weapons that require ammunition.

    Look for local weapon IDs in the ammunition templates' `fired_by` lists in
    [`GameSession.effective_equipment`][osrlib.crawl.session.GameSession.effective_equipment].
    Without a `GameSession`, use only the built-in catalog. For a weapon from another adventure,
    use the ammunition definitions saved with it, even when the party has no ammunition left. The
    same rule applies when a party returns with a weapon it supplied on its first visit.
    """
    catalog = load_equipment() if session is None else session.effective_equipment
    launchers = frozenset(weapon_id for template in catalog.ammunition for weapon_id in template.fired_by)
    if session is None or session._all_equipment is catalog:
        return launchers
    # Foreign ammunition can't make a local throwing weapon require ammunition. A weapon that a plain party brought has
    # a local name in this adventure, though no catalog defines it. Until the party's first return, it fires without
    # ammunition as it did in 3.0, so an older log replays the same.
    own = _equipment_ids(catalog) if _began_with_a_return(session) else None
    return launchers.union(
        weapon_id
        for template in session._all_equipment.ammunition
        for weapon_id in template.fired_by
        if _qualified_id(weapon_id) or (own is not None and weapon_id not in own)
    )


def _needs_ammunition(session, weapon) -> bool:
    """Whether a shot with `weapon`, a template or a magic instance, fires ammunition, as `_launcher_ids` says."""
    weapon_id = _mundane_weapon_id(weapon)
    return weapon_id is not None and weapon_id in _launcher_ids(session)


def _plain_unit(member, weapon) -> ItemInstance | None:
    """The plain ammunition a shot that names none fires, or None when the member has none for `weapon`.

    It's the first stack in the member's carried items of mundane ammunition with the `standard` material that the
    weapon fires. It's never a silver or other non-standard stack, and never an enchanted one, so a player spends
    those only by naming them in `ammunition_id`. The call reads state and takes no draw.
    """
    for item in member.inventory.items:
        if isinstance(item, MagicItemInstance):
            continue
        base = _ammunition_template(item)
        if base is not None and base.material is Material.STANDARD and _fires_ammunition(weapon, item):
            return item
    return None


def _no_ammunition_rejection(session, declaration: BattleDeclaration, member, weapon) -> Rejection | None:
    """Return `battle.declaration.no_ammunition` for a shot with nothing to fire, or None.

    A shot from a weapon that needs ammunition (see `_needs_ammunition`) that names no `ammunition_id` fires plain
    ammunition (see `_plain_unit`). When the member carries none that the weapon fires, the shot is refused, with the
    member's id as `character` and the weapon's catalog id or instance id as `weapon`. A shot that names ammunition
    gets the kernel's checks instead. The call reads state and takes no draw.
    """
    if declaration.ammunition_id is not None or not _needs_ammunition(session, weapon):
        return None
    if _plain_unit(member, weapon) is not None:
        return None
    weapon_id = weapon.instance_id if isinstance(weapon, MagicItemInstance) else weapon.id
    return Rejection(code="battle.declaration.no_ammunition", params={"character": member.id, "weapon": weapon_id})


def _stabs_from_hiding(session, declaration: BattleDeclaration, member_id: str) -> bool:
    """Whether a declaration is a back-stab from hiding, as the pre-phase judges it.

    It is when the declaration sets `back_stab`, the monsters aren't held by the party's surprise, and the member is
    in `BattleState.hiding`. A back-stab in the free round is never one from hiding, and it takes every melee check.
    A back-stab from hiding skips `battle.declaration.not_in_front_rank` when the round is accepted and when the
    attack comes up, and the session decides at the attack whether it's a back-stab (see `_back_stab_from_hiding`).
    The call reads state and takes no draw.
    """
    state = session.battle
    stab = declaration.action == "attack" and declaration.back_stab
    return stab and state.monsters_hold_rounds <= 0 and member_id in state.hiding


def _validate_declaration(
    session, declaration: BattleDeclaration, member, *, placement: _Geometry | None = None
) -> list[Rejection]:
    """Judge one declaration against the state it refers to, and return every reason it cannot stand.

    This runs in the validation pre-phase, where a rejection refuses the whole command. It runs again
    in the magic phase, just before a `cast`, a `turn_undead`, a `use_item` of a magic item, a
    `give_item`, or a `ready_item` resolves, because the phases in between can change what these checks
    read. A staff's strike for a charge isn't judged again here, because it resolves after both sides' blocks
    with a melee attack's checks (see `_party_attacks`). It reads state and takes no draw, so the second run
    costs nothing and changes nothing.

    `_handle_resolve_battle_round` fills in a missing `weapon_id` with `_with_default_weapon` before it
    calls this.

    The checks measure each member's distance to a group, and read the ranks toward it, from
    `placement`. The pre-phase passes the projection of every move the round declares (see
    `_projected_placement`). So an attack that closes is judged where the close will leave the member,
    and a melee attack against the ranks that every declared move, trade, and move of the party line
    will produce. Without `placement`, as in the magic phase, the checks read the battle as it stands. A
    melee attack and a staff's charged strike take the checks of `_melee_rejection`:
    `combat.attack.out_of_reach` for a member farther than 5' from the group, and
    `battle.declaration.not_in_front_rank` for a member within 5' who isn't in its front rank. A touch
    on a monster, with a touch spell or a staff of healing, takes the checks of `_touch_rejection`.

    A potion given to another member, a staff of healing used on another member, and a `give_item` need
    the two members within reach of each other where `placement` puts them (see `_reach_rejection`).
    A `cast` at a member measures the distance between the caster and that member the same way.

    A declaration that sets a `move` its action can't take gets the rejection of
    `_combination_rejection`, after the back-stab checks and before the action's own checks. An attack
    that closes, by a member who can't move, gets `battle.declaration.cannot_move` after the group and
    weapon checks.

    A `turn_undead` names no group. It reaches every living monster in every group that hasn't fled,
    undead or not, which `_party_magic` passes to [`turn_undead`][osrlib.core.spells.turn_undead].
    After the checks of [`validate_turn_undead`][osrlib.core.spells.validate_turn_undead], a turning
    with no such monster left gets `battle.declaration.no_target`, with the member's id as the
    `character` param. Only the magic phase's second run can meet that. The check doesn't ask
    whether any monster is undead, so a refusal never tells the player which monsters are undead.

    A declaration that sets `back_stab` gets the back-stab checks of `_back_stab_rejection` before
    any other check. On an attack, `battle.declaration.back_stab_not_melee` comes after the group and
    weapon checks and before the melee checks, as
    [`BattleDeclaration.back_stab`][osrlib.crawl.commands.BattleDeclaration.back_stab] gives the order.
    A back-stab from hiding (see `_stabs_from_hiding`) skips `battle.declaration.not_in_front_rank`.

    A `hide` takes the checks of `_hide_rejection` against `placement`, after the back-stab checks and the
    check of `move`.
    """
    return _check_declaration(session, declaration, member, placement=placement)[0]


def _check_declaration(
    session, declaration: BattleDeclaration, member, *, placement: _Geometry | None = None
) -> tuple[list[Rejection], bool | None]:
    """Judge one declaration as `_validate_declaration` does, and say whether an `attack` is a missile attack.

    The second item is the pre-phase's decision between a missile and a melee attack (see `_check_attack`), or
    None when the checks refuse the declaration before they make it, or when the declaration isn't an `attack`.
    """
    refused = _declaration_rejection(session, declaration, member)
    if refused is not None:
        return [refused], None
    if declaration.action == "attack":
        return _check_attack(session, declaration, member, placement or _placement(session))
    return _check_action(session, declaration, member, placement), None


def _declaration_rejection(
    session, declaration: BattleDeclaration, member, *, unaware: bool = False
) -> Rejection | None:
    """The first of the checks every declaration takes before its action's own checks, or `None` when it passes them.

    They're `_fleeing_rejection`, `_back_stab_rejection`, `_ammunition_action_rejection`, and `_combination_rejection`,
    in that order. `unaware` passes to `_back_stab_rejection`. The call reads state and takes no draw.
    """
    return (
        _fleeing_rejection(session, declaration, member)
        or _back_stab_rejection(session, declaration, member, unaware=unaware)
        or _ammunition_action_rejection(declaration, member)
        or _combination_rejection(declaration)
    )


def _fleeing_rejection(session, declaration: BattleDeclaration, member) -> Rejection | None:
    """Return why a member who flees can't make this declaration, or None when they can or aren't fleeing.

    A member who is afraid (see `_afraid`) flees: the OSE SRD's *cause fear* makes its target "flee for the duration",
    and a wand of fear's creatures "flee from the wielder of the wand at maximum speed". So does a retainer who is
    deserting while a player character stands (see `_peril._flees_service`): the SRD says a retainer who fails a
    loyalty check in peril "will likely flee". So the only declaration the session accepts from either is a `move`
    with `move="retreat"`, the run at full rate, or a `hold` with no move when they can't move, as a member caught in
    a *web* can't. Anything else gets `battle.declaration.member_afraid`, or `battle.declaration.member_deserting` for
    a deserter who isn't afraid, with the member's id as `character`, before every other check. The call reads state
    and takes no draw.
    """
    refusal = _flight_refusal(session, member)
    if refusal is None:
        return None
    if cannot_move(member):
        allowed = declaration.action == "hold" and declaration.move is None
    else:
        allowed = declaration.action == "move" and declaration.move == "retreat"
    return None if allowed else refusal


def _flight_refusal(session, member) -> Rejection | None:
    """The refusal a battle gives an action of a member who flees, or `None` for a member who isn't fleeing.

    Fear comes first, because it's the older rule, so a frightened deserter is refused as any frightened member is.
    The abstract round and the grid's door actions both refuse with it. The call reads state and takes no draw.
    """
    if _party_members._afraid(member):
        return Rejection(code="battle.declaration.member_afraid", params={"character": member.id})
    if _peril._flees_service(session, member.id):
        return Rejection(code="battle.declaration.member_deserting", params={"character": member.id})
    return None


def _check_attack(
    session, declaration: BattleDeclaration, member, placement: _Geometry
) -> tuple[list[Rejection], bool | None]:
    """Run an `attack`'s own checks against `placement`, and say whether it's a missile attack.

    The checks come in this order: the group, a monster in its reachable rank, the weapon, whether a member who
    closes can move, then the decision between a missile and a melee attack, then the checks of that kind, which for
    a shot end with whether the member has anything to fire (see `_no_ammunition_rejection`). The decision is
    `_is_missile_declaration` for the weapon at the member's distance to the group in `placement`. The second item
    is that decision, or None when an earlier check refuses the attack. The call reads state and takes no draw.
    """
    state = session.battle
    group = _group_by_id(session, declaration.target_group_id)
    if group is None or group.fled:
        return [Rejection(code="battle.declaration.unknown_group", params={"character": member.id})], None
    if declaration.targets:
        defender, refused = _named_target(session, declaration, member, group)
        if refused is not None:
            return [refused], None
    else:
        pool = _monster_pool(session, group)
        if not pool:
            return [Rejection(code="battle.declaration.no_target", params={"group": group.id})], None
        defender = pool[0]
    weapon = _find_wielded(session, member, declaration.weapon_id)
    if declaration.weapon_id is not None:
        if weapon is None:
            return [
                Rejection(code="battle.declaration.weapon_not_wielded", params={"item": declaration.weapon_id})
            ], None
        if _declaration_facet(weapon) is None:
            # A wielded wand, or another magic item with no base weapon, has no damage to roll. Every
            # magic staff has a base, so a player can't tell one unidentified staff from another by it.
            return [Rejection(code="battle.declaration.item_unusable", params={"item": declaration.weapon_id})], None
    refused = _ammunition_item_rejection(declaration, member)
    if refused is not None:
        return [refused], None
    if declaration.move == "close" and cannot_move(member):
        return [Rejection(code="battle.declaration.cannot_move", params={"character": member.id})], None
    distance = placement.distance(member.id, group)
    missile = _is_missile_declaration(weapon, distance)
    if declaration.back_stab and missile:
        return [Rejection(code="battle.declaration.back_stab_not_melee", params={"character": member.id})], missile
    if not missile:
        front_rank = not _stabs_from_hiding(session, declaration, member.id)
        out_of_place = _melee_rejection(member.id, group, placement, front_rank=front_rank)
        if out_of_place is not None:
            return [out_of_place], missile
    if declaration.targets and not has_condition(defender, Condition.DEAD):
        refused = _living_target_rejection(session, member, defender, group, missile=missile, geometry=placement)
        if refused is not None:
            return [refused], missile
    context = AttackContext(
        range_scale=_range_scale(session),
        distance_feet=distance if missile else MELEE_RANGE_FEET,
        fired_last_round=member.id in state.fired_last_round,
        ammunition=_named_ammunition(declaration, member),
    )
    combat_facet = getattr(weapon, "combat", None)
    attack = combat_facet if combat_facet is not None else weapon
    rejections = validate_attack(member, defender, attack, context, ruleset=session.ruleset)
    if missile:
        empty = _no_ammunition_rejection(session, declaration, member, weapon)
        if empty is not None:
            rejections.append(empty)
    return rejections, missile


def _named_target(session, declaration: BattleDeclaration, member, group) -> tuple[Any, Rejection | None]:
    """Return the creature an `attack` or a thrown flask names in `targets`, or why the session refuses it.

    The one id names a creature of the group in `target_group_id`. A living creature is the target of the blow
    instead of the group's first living, visible monster, once `_living_target_rejection` accepts it. In a battle that
    is still running, a fallen creature's body can be struck too, whether or not the creature can get back up (see
    `_strike_fallen`). The refusals here all have the code `battle.declaration.unknown_target`, with the member's id
    as `character` and a `reason`:

    - `"count"` when `targets` holds more than one id, with the number of ids as `supplied`.
    - `"not_in_group"` when the id isn't a creature of `group`, such as a party member's id, a creature of another
      group, or an id that matches nothing, with the id as `target`.
    - `"back_stab"` when the declaration sets `back_stab` and names a fallen creature, because a back-stab needs a
      living target that doesn't expect it.

    A fallen creature can be struck whether or not it's invisible, because the player view doesn't show a fallen
    creature's conditions, and a refusal for its invisibility would tell the players what the view hides. The checks
    read state and take no draw, and they come in the same order whether or not a fallen creature can get back up,
    so a refusal reveals nothing about that.

    Returns:
        `(creature, None)` for a creature the declaration names, or `(None, rejection)`.
    """
    if len(declaration.targets) != 1:
        params = {"character": member.id, "reason": "count", "supplied": len(declaration.targets)}
        return None, Rejection(code="battle.declaration.unknown_target", params=params)
    target_id = declaration.targets[0]
    creature, found = _party_members._actable_target(session, target_id)
    if creature is None or found is None or found.id != group.id:
        return None, Rejection(
            code="battle.declaration.unknown_target",
            params={"character": member.id, "target": target_id, "reason": "not_in_group"},
        )
    if declaration.back_stab and has_condition(creature, Condition.DEAD):
        return None, Rejection(
            code="battle.declaration.unknown_target",
            params={"character": member.id, "target": target_id, "reason": "back_stab"},
        )
    return creature, None


def _living_target_rejection(
    session, member, creature, group, *, missile: bool, geometry: _Geometry | None = None
) -> Rejection | None:
    """Why a member can't strike the living creature their declaration names, or None when they can.

    The member has to see the creature. An invisible creature gets `battle.declaration.invisible_target`,
    with its id as `target`, unless the members can't see its group (see `_invisible_to_party`).
    A missile reaches any member of the group at the group's range, which `validate_attack` checks.
    A melee blow must reach the creature where `geometry` puts it (see `_in_melee_reach` for abstract
    battles). Otherwise the refusal is `battle.declaration.unknown_target`, with the member's id as
    `character`, the creature's id as `target`, and the reason `"out_of_reach"`.
    """
    params = {"character": member.id, "target": creature.id}
    if _invisible_to_party(session, creature, group):
        return Rejection(code="battle.declaration.invisible_target", params={"target": creature.id})
    reached = (
        geometry.reaches(session, member.id, creature, group)
        if geometry is not None
        else _in_melee_reach(session, creature, group)
    )
    if not missile and not reached:
        return Rejection(code="battle.declaration.unknown_target", params={**params, "reason": "out_of_reach"})
    return None


def _declared_target(session, declaration: BattleDeclaration):
    """The creature an accepted `attack` or thrown flask names in `targets`, or None when it names none.

    The pre-phase proved that the one id names a creature of the declaration's group. The call reads state and takes
    no draw.
    """
    if declaration.action not in ("attack", "use_item") or len(declaration.targets) != 1:
        return None
    return session.registry().get(declaration.targets[0])


def _named_still_there(session, named, group, *, missile: bool) -> bool:
    """Whether the living creature a declaration named can still take the blow: alive, in its group, and visible.

    A melee blow must still reach the creature (see `_in_melee_reach`). The call reads state and takes no draw.
    """
    return (
        not has_condition(named, Condition.DEAD)
        and named.id in group.monster_ids
        and not _invisible_to_party(session, named, group)
        and (missile or _in_melee_reach(session, named, group))
    )


def _named_fizzle_reason(session, member_id: str, group, named, *, missile: bool) -> str | None:
    """Why a blow at the creature a declaration names can't come up now, or None when it can.

    The SRD's Combat page says "Players must inform the referee if they intend to cast a spell or move when in melee.
    Other actions need not be declared.", so a blow isn't bound to the monster its declaration named the way a cast
    is bound to its target. The pre-phase recorded in `session._struck_alive` the members whose declaration named a
    living creature. When that creature has died, left its group, turned invisible, or, for a melee blow, moved
    out of reach (see `_named_still_there`), the blow goes to the group's first living, visible monster of the reachable
    rank, as an unnamed blow does, and fizzles with `battle.declaration.no_target` only when there's none. A blow at a
    fallen creature fizzles with `battle.declaration.unknown_target` when the body has got up. Every blow fizzles with
    `battle.declaration.unknown_group` when the group has run out of the battle. The member's own place is checked
    after this, as for any attack. The call reads state and takes no draw.
    """
    if group is None or group.fled:
        return "battle.declaration.unknown_group"
    if named is None:
        return "battle.declaration.unknown_target"
    if member_id in session._struck_alive:
        if _named_still_there(session, named, group, missile=missile) or _monster_pool(session, group):
            return None
        return "battle.declaration.no_target"
    if not has_condition(named, Condition.DEAD):
        return "battle.declaration.unknown_target"
    return None


def _named_or_default(session, member_id: str, named, group, *, missile: bool):
    """The creature a blow lands on: the named one while it can still take it, else the default, or None for nobody.

    The default is the group's first living, visible monster of the reachable rank, as an unnamed blow takes.
    """
    if (
        named is not None
        and member_id in session._struck_alive
        and _named_still_there(session, named, group, missile=missile)
    ):
        return named
    pool = _monster_pool(session, group)
    return pool[0] if pool else None


def _strike_fallen(session, member, body, group, weapon, context: AttackContext, *, missile: bool) -> list[Event]:
    """Resolve one blow at a fallen creature: no attack roll, then the weapon's damage through `deal_damage`.

    A body can't defend itself, so the blow lands without a roll, and it makes no `AttackRolledEvent`. A
    `FallenStruckEvent` reports it, then the damage, or a `DamageAbsorbedEvent` when the creature can't be harmed by
    the weapon. Damage at 0 hit points changes nothing lasting, except that fire or acid adds to a regenerating
    creature's `nonregen_damage`, as `deal_damage` describes, and enough of it kills the creature for good.

    The blow doesn't identify a magic weapon, because it makes no attack roll. An unidentified magic weapon deals the
    damage of the mundane weapon underneath, so the damage event's keys and amount say nothing about the enchantment.
    The mundane weapon's damage source has no element. An identified flaming sword whose flame burns deals fire, as
    `_flame_context` describes, and a sword whose command has lit it is always identified, because the command
    identifies it. The blow applies no on-hit effect, such as the energy-drain sword's, and
    engages nobody for *protection from evil*. The call draws the damage roll from the combat stream.
    """
    attack = attack_facet(weapon) if isinstance(weapon, MagicItemInstance) and not weapon.identified else weapon
    context = _flame_context(session, attack, context)
    item_id = _struck_item_id(weapon)
    # A weapon is never a valuable, so the event takes only the item names.
    names = _fizzled_item_names(session, member.id, item_id)
    events: list[Event] = [
        FallenStruckEvent(
            character_id=member.id,
            target_id=body.id,
            group_id=group.id,
            **_group_fields(session, group, "group_"),
            item_id=item_id,
            missile=missile,
            item_names=names["item_names"],
            item_names_plural=names["item_names_plural"],
        )
    ]
    events.extend(_fallen_damage(session, member, body, attack, context))
    return events


def _struck_item_id(weapon) -> str | None:
    """The id a declaration names `weapon` by: a magic instance's id, a mundane template's catalog id, or None."""
    if weapon is None:
        return None
    if isinstance(weapon, MagicItemInstance):
        return weapon.instance_id
    return weapon.id


def _fallen_damage(session, member, body, attack, context: AttackContext) -> list[Event]:
    """Roll `attack`'s damage at a fallen creature and deal it, or report that the creature is immune to it."""
    ruleset = session.ruleset
    stream = session.streams.get(COMBAT_STREAM)
    source = _blow_source(session, member, attack, context)
    if check_immunity(body, source, ruleset=ruleset, attacker=member):
        keys = source.keys if source.element is None else (*source.keys, source.element)
        return [DamageAbsorbedEvent(target_id=body.id, attacker_id=member.id, keys=keys)]
    damage = damage_roll(member, attack, context=context, ruleset=ruleset, stream=stream, defender=body)
    if damage.total <= 0:
        return []
    return deal_damage(
        body,
        damage.total,
        source=source,
        attacker_id=member.id,
        rolls=damage.rolls,
        clock=session.clock,
        ruleset=ruleset,
        stream=stream,
    )


def _check_action(session, declaration: BattleDeclaration, member, placement: _Geometry | None) -> list[Rejection]:
    """Run the own checks of a declaration that isn't an `attack`, as `_validate_declaration` describes them."""
    if declaration.action == "hold":
        return []
    if declaration.action == "hide":
        hidden = _hide_rejection(session, member, placement or _placement(session))
        return [] if hidden is None else [hidden]
    if declaration.action == "move":
        if declaration.move is None:
            return [Rejection(code="battle.declaration.missing_move", params={"character": member.id})]
        if declaration.move == "close":
            group = _group_by_id(session, declaration.target_group_id)
            if group is None or group.fled:
                return [Rejection(code="battle.declaration.unknown_group", params={"character": member.id})]
        if cannot_move(member):
            return [Rejection(code="battle.declaration.cannot_move", params={"character": member.id})]
        return []
    if declaration.action == "use_item":
        magic = member.inventory.magic_item(declaration.item_id) if declaration.item_id else None
        if magic is not None:
            return _validate_magic_item_declaration(session, declaration, member, magic, placement=placement)
        # The item is judged before the group, so a player who names an item the member can't throw is told
        # about the item, not sent looking for a group.
        instance = _party_members._find_item(member, declaration.item_id) if declaration.item_id else None
        facet = getattr(instance.template, "combat", None) if instance is not None else None
        if instance is None or facet is None or WeaponQuality.SPLASH not in facet.qualities:
            # Only a splash weapon, like holy water or a flask of oil, is thrown. A torch is swung.
            return [Rejection(code="battle.declaration.item_unusable", params={"item": declaration.item_id or ""})]
        group = _group_by_id(session, declaration.target_group_id)
        if group is None or group.fled:
            return [Rejection(code="battle.declaration.unknown_group", params={"character": member.id})]
        if declaration.targets:
            defender, refused = _named_target(session, declaration, member, group)
            if refused is None and not has_condition(defender, Condition.DEAD):
                refused = _living_target_rejection(session, member, defender, group, missile=True)
            if refused is not None:
                return [refused]
        else:
            pool = _monster_pool(session, group)
            if not pool:
                return [Rejection(code="battle.declaration.no_target", params={"group": group.id})]
            defender = pool[0]
        distance = (placement or _placement(session)).distance(member.id, group)
        context = AttackContext(range_scale=_range_scale(session), distance_feet=distance, lit=True)
        return validate_attack(member, defender, instance.template, context, ruleset=session.ruleset)
    if declaration.action == "give_item":
        return _hand_over(session, declaration, member, placement or _placement(session))[1]
    if declaration.action == "wake":
        return _wake_declaration(session, declaration, member, placement or _placement(session))[1]
    if declaration.action == "ready_item":
        # Readying reads only the member's own gear, never where anyone stands.
        return _readying._ready_rejections(member, declaration.item_id).rejections
    if declaration.action == "turn_undead":
        rejections = validate_turn_undead(member, member.definition)
        if rejections:
            return rejections
        if not _turning_candidates(session, placement, member.id):
            return [Rejection(code="battle.declaration.no_target", params={"character": member.id})]
        return []
    if declaration.action == "cast":
        if declaration.spell_id is None or declaration.spell_mode is None:
            return [Rejection(code="battle.declaration.missing_spell", params={"character": member.id})]
        try:
            spell = session._named_spell(declaration.spell_id)
        except ValueError:
            return [Rejection(code="magic.cast.unknown_spell", params={"spell": declaration.spell_id})]
        placement = placement or _placement(session)
        if placement.silenced(session, member.id):
            return [Rejection(code="magic.cast.silenced_area", params={"caster": member.id})]
        targets, distance, rejections = _cast_targets(session, declaration, spell, placement)
        if rejections:
            return rejections
        from osrlib.core.spells import caster_profile

        profile = caster_profile(member.definition)
        if profile is None:
            # A member with no casting profile can never have a memorized copy.
            return [
                Rejection(code="magic.cast.not_memorized", params={"spell": spell.id, "reversed": declaration.reversed})
            ]
        return validate_cast(
            member,
            spell,
            declaration.spell_mode,
            profile=profile,
            reversed=declaration.reversed,
            targets=targets,
            context=_spells._cast_context(session, targets, in_combat=True, distance_feet=distance),
            ledger=session.ledger,
        )
    return [Rejection(code="battle.declaration.unknown_action", params={"action": declaration.action})]


def _cast_targets(
    session, declaration: BattleDeclaration, spell, placement: _Geometry
) -> tuple[list, int | None, list[Rejection]]:
    """Resolve a cast declaration's targets: explicit ids, the area footprint, or a group's living members.

    An `area` mode takes the group's living members that fit the area footprint, measured from the
    caster, then the members of the group's front rank within 5' of it when `aoe_friendly_fire`
    applies (see `_area_candidates`). The usage's `area_scope` decides which of those it takes: a
    usage whose page names allies, such as *bless*, has nobody to help in a monster group and gets
    `battle.declaration.area_for_allies`, with the group's id as `group`, after the group check, and
    one whose page names enemies, such as *blight*, takes the group's monsters and no member. An
    `area` mode with no `target_group_id` is centred on a party member instead (see
    `_party_area_targets`). An `hd_budget` mode with a `target_group_id` and no
    `targets` takes the group's living members in spawn order, and the kernel spends the budget on
    them weakest first. With no area, like *sleep*'s, that's every living member, so a front end that
    has only the player view's group ids can still cast *sleep*. With an area, like *death spell*'s,
    it's the members the footprint takes. When both fields are set, the cast uses `targets`. A group
    that isn't in the encounter, or has fled, gets `battle.declaration.unknown_group`.

    The distance it returns, which the spell's range is checked against, is measured in `placement`. It's
    the caster's own distance to the group, or the largest distance from the caster to a target: to the
    group a targeted monster or NPC adventurer belongs to, or to a targeted member. So a touch spell on a
    member who closes away from the caster this round is out of range. The pre-phase passes the projection
    of the round's declared moves, and the magic phase the battle as it stands. A caster can't move in the
    round they cast, and neither a trade nor a move of the party line changes a distance, so the caster's
    distance to a group is the same in both. A declaration with only cell references gives no distance.

    A touch spell on a monster within 5' of the caster takes the checks of `_touch_rejection`. A touch spell on a
    monster farther away is left to the spell's range check, which refuses it with `magic.cast.out_of_range`.

    An explicit enemy id must name a living member of a current group that hasn't fled. An unknown,
    dead, out-of-encounter, or fled enemy gets `magic.cast.unknown_target` before the visibility or
    reach checks. A `damage` usage, such as *magic missile*'s or the reversed *cure light wounds*', can also name
    a fallen creature of a group that hasn't fled, whether or not it can get back up or is invisible. A touch on a
    body takes only the caster's checks of `_melee_rejection`, because a body has no place in its group's front
    rank. A cell reference that doesn't name a cell of the level the party stands on gets
    `magic.cast.unknown_target` too (see `_party_members._spell_cell`). Party member targets retain their
    existing checks. A scroll declaration uses the same target lookup, and so do `CastSpell` and a scroll read
    with `UseItem` outside a battle (see `_party_members._named_spell_target`).

    A reversed declaration of a spell with no reversed form gets `magic.cast.not_reversible`, as `validate_cast`
    gives it, before the mode lookup, because the lookup would call the missing form's usage an unknown mode.
    """
    if declaration.reversed and spell.reversed_form is None:
        return [], None, [Rejection(code="magic.cast.not_reversible", params={"spell": spell.id})]
    try:
        mode = spell.mode(declaration.spell_mode, reversed=declaration.reversed)
    except ValueError:
        return [], None, [Rejection(code="magic.cast.unknown_mode", params={"mode": declaration.spell_mode or ""})]
    supplied = placement.cast_targets(session, declaration, spell, mode)
    if supplied is not None:
        return supplied
    track = cast(_Placement, placement)  # only the abstract battle's placement leaves the targets to these rules
    targeting = mode.targeting
    if targeting is not None and (
        targeting.mode is TargetingMode.AREA
        or (
            targeting.mode is TargetingMode.HD_BUDGET
            and not declaration.targets
            and declaration.target_group_id is not None
        )
    ):
        if targeting.mode is TargetingMode.AREA and declaration.target_group_id is None:
            return _party_area_targets(session, declaration, mode, track)
        group = _group_by_id(session, declaration.target_group_id)
        if group is None or group.fled:
            unknown = Rejection(code="battle.declaration.unknown_group", params={"character": declaration.character_id})
            return [], None, [unknown]
        scope = _area_scope(mode) if targeting.mode is TargetingMode.AREA else "all"
        if scope == "allies":
            # The page names allies only, so the group holds nobody the spell can help.
            refused = Rejection(
                code="battle.declaration.area_for_allies",
                params={"character": declaration.character_id, "group": group.id},
            )
            return [], None, [refused]
        if targeting.mode is TargetingMode.AREA or targeting.shape is not None:
            candidates = _area_candidates(
                session,
                group,
                targeting.shape,
                targeting.dimensions,
                caster_id=declaration.character_id,
                friendly_fire=scope == "all",
                damage_element=_damage_element(mode) if targeting.mode is TargetingMode.AREA else None,
            )
        else:
            candidates = _living_monsters(session, group)
        return candidates, track.distance(declaration.character_id, group), []
    touch = spell.range_spec_for(reversed=declaration.reversed).kind == "touch"
    return _named_cast_targets(session, declaration, track, touch=touch, damaging=_deals_damage(mode))


def _named_cast_targets(
    session, declaration: BattleDeclaration, geometry: _Geometry, *, touch: bool, damaging: bool
) -> tuple[list, int | None, list[Rejection]]:
    """Resolve the targets a cast names in `targets`, as `_cast_targets` returns them, and the distance to the farthest.

    `touch` says the spell's range is touch, and `damaging` that its usage deals damage, so it can name a fallen
    creature. The distance is measured in `geometry`: to the group a targeted monster or NPC adventurer belongs to, or
    to a targeted member. A touch on a monster within 5' takes the checks of `_touch_rejection`, and a touch on a
    body takes only the caster's checks of `_melee_rejection`. `_cast_targets` gives the rest of the rules. The call
    reads state and takes no draw.
    """
    targets: list = []
    distance: int | None = None
    for target_ref in declaration.targets:
        entity, group = _party_members._actable_target(session, target_ref) if damaging else (None, None)
        if entity is None or group is None or not has_condition(entity, Condition.DEAD):
            entity, group, refused = _party_members._named_spell_target(
                session, target_ref, in_battle=True, caster_id=declaration.character_id
            )
        else:
            # A body is a target whether or not it's invisible, because the view doesn't show its conditions.
            refused = None
        if refused is not None:
            return [], None, [refused]
        targets.append(entity)
        if isinstance(entity, str):
            continue
        if group is None:
            distance = max(distance or 0, geometry.between(declaration.character_id, target_ref))
            continue
        reach = geometry.distance(declaration.character_id, group)
        distance = max(distance or 0, reach)
        # A touch beyond 5' fails the spell's range check in `validate_cast`, with `magic.cast.out_of_range`.
        if touch and reach <= MELEE_RANGE_FEET:
            if has_condition(cast(Creature, entity), Condition.DEAD):
                # A body lies where it fell, so only the caster's own place counts, as for a blow at it.
                refused = _melee_rejection(declaration.character_id, group, geometry)
            else:
                refused = _touch_rejection(session, declaration.character_id, entity, group, geometry)
            if refused is not None:
                return [], None, [refused]
    return targets, distance, []


def _party_area_targets(session, declaration: BattleDeclaration, mode, placement: _Placement):
    """Resolve an area cast that names no group: an area centred on a party member, as `_cast_targets` returns it.

    The centre is the one member named in `targets`, or the caster when `targets` is empty, and the area covers
    what `_party_area` gives. The distance the spell's range is checked against is the caster's distance to the
    centre. These refusals come in this order:

    - More than one id gets `magic.cast.target_count`, with the mode's key as `mode`, 1 as `expected`, and the
      number of ids as `supplied`.
    - An id that isn't a party member gets `magic.cast.unknown_target`, after the checks of
      `_party_members._named_spell_target`, so an invisible member other than the caster gets
      `battle.declaration.invisible_target`.
    - A usage whose area is the caster's own, one with the `includes_caster` param such as *protection from evil
      10' radius*, whose range is "10’ around the caster", is always centred on the caster. Another member's id gets
      `battle.declaration.area_around_caster`, with that id as `target`.

    The call reads state and takes no draw.
    """
    caster_id = declaration.character_id
    if len(declaration.targets) > 1:
        refused = Rejection(
            code="magic.cast.target_count",
            params={"mode": declaration.spell_mode or "", "expected": 1, "supplied": len(declaration.targets)},
        )
        return [], None, [refused]
    centre_id = declaration.targets[0] if declaration.targets else caster_id
    entity, group, refused = _party_members._named_spell_target(session, centre_id, in_battle=True, caster_id=caster_id)
    if refused is None and (group is not None or isinstance(entity, str) or centre_id not in placement.order):
        refused = Rejection(code="magic.cast.unknown_target", params={"target": centre_id})
    params = mode.effect.params if mode.effect is not None else {}
    if refused is None and centre_id != caster_id and _flag_param(params, "includes_caster"):
        refused = Rejection(code="battle.declaration.area_around_caster", params={"target": centre_id})
    if refused is not None:
        return [], None, [refused]
    targeting = mode.targeting
    targets = _party_area(
        session,
        centre_id,
        targeting.shape,
        targeting.dimensions,
        placement,
        scope=_area_scope(mode),
        excludes_in_melee=_flag_param(params, "excludes_in_melee"),
    )
    return targets, placement.between(caster_id, centre_id), []


def _area_span_feet(shape: str | None, dimensions: Mapping[str, Any], gap_feet: int) -> int:
    """The deterministic footprint span: diameter, length, or reach-limited length.

    A documented adaptation (see the
    [adaptations register](https://mmacy.github.io/osrlib-python/adaptations/)):
    the OSE SRD leaves how
    an area effect covers a group of creatures to the referee, so osrlib maps shape
    and dimensions to a span in feet here, deterministically.
    """
    extent = _area_extent_feet(shape, dimensions)
    return max(0, extent - gap_feet) if shape == "cone" else extent


def _outdoor_area_width(shape: str | None, dimensions: Mapping[str, Any]) -> int:
    """How many creatures fit abreast across an area on a hex, at five feet each."""
    if shape in ("sphere", "cube") or "side_feet" in dimensions or "diameter_feet" in dimensions:
        feet = _area_extent_feet(shape, dimensions)
    else:
        key = "end_width_feet" if shape == "cone" and "end_width_feet" in dimensions else "width_feet"
        # A custom breath can specify its length alone. Count one creature across without a usable width.
        try:
            feet = _whole_number_param(dimensions, key)
        except ValueError:
            return 1
    return max(1, feet // FIGHTER_FRONTAGE_FEET)


def _area_scope(mode) -> str:
    """The creatures an `area` usage's page names, from its `area_scope` param: `"allies"`, `"enemies"`, or `"all"`.

    A usage with no `area_scope`, such as one an adventure bundles, has the scope `"all"`.
    """
    params = mode.effect.params if mode.effect is not None else {}
    return str(params.get("area_scope", "all"))


def _area_candidates(
    session,
    group,
    shape: str | None,
    dimensions: Mapping[str, Any],
    *,
    caster_id: str | None = None,
    friendly_fire: bool = True,
    damage_element: str | None = None,
) -> list:
    """Fill the capacity of a party member's area aimed at a group, in stable spawn order, then add friendly fire.

    An area that deals damage passes its element in `damage_element`. After the living creatures and the friendly
    fire, the area then also covers each fallen creature of the group that the damage still counts against, as
    `combat._damage_counts` decides for a flask's second die: a troll's body under a *fire ball*, and never an
    ordinary corpse or a fallen troll under a *lightning bolt*. Bodies lie on the floor under the creatures still
    standing, so they take no place of the area's capacity, and a fallen party member is never one. A body makes no
    saving throw.

    A cone's gap, the stretch it crosses before it reaches the group, is the distance from the member it comes
    from, `caster_id`, to the group. Without `caster_id`, it's the group's distance from the party line. Under the
    ruleset's `aoe_friendly_fire`, the area then catches the members of the group's front rank who stand within 5'
    of it, in marching order, while it has room (see `_reachable_front_rank`). A spell whose page names only
    enemies, *blight*'s "enemies within a 20’ square area", passes `friendly_fire=False`, so it catches no member. A
    caster who stands back is never inside their own area. Outside a battle, every member stands on the line. The
    call reads state and takes no draw.
    """
    placement = _placement(session)
    gap = group.distance_feet if caster_id is None else placement.distance(caster_id, group)
    span = _area_span_feet(shape, dimensions, gap)
    width = _outdoor_area_width(shape, dimensions) if placement.outdoors else _formation_width(session)
    capacity = 10**9 if width is None else math.ceil(span / 10) * width
    candidates: list = list(_living_monsters(session, group))[:capacity]
    if friendly_fire and session.ruleset.aoe_friendly_fire:
        for member_id in _reachable_front_rank(group, placement):
            if len(candidates) >= capacity:
                break
            candidates.append(session.member(member_id))
    if damage_element is not None:
        from osrlib.core.combat import _damage_counts

        for monster_id in group.monster_ids:
            body = session.combatant(monster_id)
            if has_condition(body, Condition.DEAD) and _damage_counts(body, damage_element):
                candidates.append(body)
    return candidates


def _deals_damage(mode) -> bool:
    """Whether a spell usage deals damage, as *magic missile*'s and the reversed *cure light wounds*' do.

    Such a usage can name a fallen creature, in an abstract battle and on the grid, and its area covers the bodies its
    damage still counts against.
    """
    return mode.effect is not None and mode.effect.kind == "damage"


def _damage_element(mode) -> str | None:
    """The element of a spell usage's damage, like *fire ball*'s `fire`, or None when it deals none or has none."""
    effect = mode.effect
    if effect is None or not _deals_damage(mode):
        return None
    element = effect.params.get("element")
    return element if isinstance(element, str) else None


def _area_rows(group, placement: _Placement, shape: str | None, dimensions: Mapping[str, Any]) -> list[str]:
    """The members an area aimed at the party from a group covers, by the footprint rule, nearest row first.

    The rows are the ranks toward the group (see `_ranks_toward`), cut to the area's own width on a hex.
    The first row's depth is its own distance, which
    is the gap a cone crosses before it reaches the party. Each later row is at least 10' deeper than the row in
    front of it, as a cell is deep, and no shallower than its own distance, so depth never goes down. The area covers
    the rows in order from the front while a row's depth is less than the span past the first row (see
    `_area_span_feet`), and stops at the first row it doesn't reach. So a cone covers the rows that start nearer the
    group than its length, and never a farther row past a nearer one. Before any member has moved, every row stands
    at the group's distance, so the area covers `ceil(span / 10)` rows from the front, as it always has. The call
    reads state and takes no draw.

    Returns:
        Member ids, row by row, each row in marching order.
    """
    if placement.outdoors:
        placement = placement._replace(width=_outdoor_area_width(shape, dimensions))
    rows = _ranks_toward(group, placement)
    if not rows:
        return []
    depths = _row_depths(rows, group, placement)
    front = depths[0]
    span = _area_span_feet(shape, dimensions, front)
    covered: list[str] = []
    for row, depth in zip(rows, depths, strict=True):
        if depth - front >= span:
            break
        covered.extend(row)
    return covered


def _row_depths(rows: Sequence[Sequence[str]], group, placement: _Placement) -> list[int]:
    """Each row's depth from `group`, in feet, by the footprint rule that `_area_rows` describes.

    The first row's depth is its own distance from the group. Each later row is at least 10' deeper than the row in
    front of it, as a cell is deep, and no shallower than its own distance. With no group, as when the encounter has
    none, the first row stands at 0'. The call reads state and takes no draw.
    """
    depths: list[int] = []
    depth: int | None = None
    for row in rows:
        own = placement.distance(row[0], group) if group is not None else 0
        depth = own if depth is None else max(depth + 10, own)
        depths.append(depth)
    return depths


def _party_area(
    session,
    centre_id: str,
    shape: str | None,
    dimensions: Mapping[str, Any],
    placement: _Placement,
    *,
    scope: str = "all",
    excludes_in_melee: bool = False,
):
    """The creatures an area centred on a party member covers: members by their rows, then monsters in melee.

    The rows are the party's ranks toward the nearest group, cut to the area's own width on a hex, at the depths
    `_row_depths` gives them. The area reaches half its extent from the centre's row each way: a sphere's radius, or
    half of a square's side or a line's length (see `_area_extent_feet`). It covers every living member of each row
    whose depth is within that reach of the centre's row, so a 10' radius centred on a member covers their row and
    the rows 10' in front and behind. An area aimed at a group covers `ceil(span / 10)` rows from the front instead
    (see `_area_rows`), so a 10' radius covers two rows there and reaches three rows here.

    `scope` is the usage's `area_scope`, which says which creatures the spell's page names:

    - `"all"`, as *resist cold*'s "All creatures within range": the covered members, and under the ruleset's
      `aoe_friendly_fire` a row of each group fighting a covered member when the monsters, 5' beyond that member,
      are within reach too. On a hex that row is as wide as the area. That's the mirror of
      the friendly fire an area aimed at a group deals to the members fighting it. A usage with no `area_scope`, such
      as one an adventure bundles, has this scope.
    - `"allies"`, as *protection from evil 10' radius*'s "the caster and all allies within 10’": the covered members
      only. With `excludes_in_melee`, as *bless*'s "Allies ... who are not yet in melee", a member in the front rank
      of a group within 5' is left out.
    - `"enemies"`, as *blight*'s "enemies within a 20’ square area": only the monsters that `"all"` would catch.

    The call reads state and takes no draw.

    Returns:
        The covered members in marching order, then the caught monsters in the encounter's group order and each
        group's order.
    """
    nearest = _facing_group(session, placement)
    area = placement._replace(width=_outdoor_area_width(shape, dimensions)) if placement.outdoors else placement
    rows = _ranks_toward(nearest, area) if nearest is not None else [list(placement.order)]
    depths = _row_depths(rows, nearest, placement)
    depth_of = {member_id: depth for row, depth in zip(rows, depths, strict=True) for member_id in row}
    reach = _area_extent_feet(shape, dimensions) // 2
    centre = depth_of[centre_id]
    covered = {member_id for member_id, depth in depth_of.items() if abs(depth - centre) <= reach}
    in_melee = {
        member_id
        for group in session.encounter.groups
        if not group.fled and _living_monsters(session, group)
        for member_id in _reachable_front_rank(group, placement)
    }
    creatures: list = []
    if scope != "enemies":
        creatures = [
            session.member(member_id)
            for member_id in placement.order
            if member_id in covered and not (excludes_in_melee and member_id in in_melee)
        ]
    if scope == "allies" or not session.ruleset.aoe_friendly_fire:
        return creatures
    for group in session.encounter.groups:
        if group.fled:
            continue
        fighting = [member_id for member_id in _reachable_front_rank(group, placement) if member_id in covered]
        if any(
            abs(depth_of[member_id] - placement.distance(member_id, group) - centre) <= reach for member_id in fighting
        ):
            creatures.extend(
                _living_monsters(session, group)[: area.width]
                if placement.outdoors
                else _group_front_rank(session, group)
            )
    return creatures


def _validate_magic_item_declaration(
    session,
    declaration: BattleDeclaration,
    member,
    instance,
    *,
    placement: _Geometry | None = None,
    judge_contents: bool = False,
) -> list[Rejection]:
    """The `use_item` declaration widened: potions, scrolls, and devices (magic phase).

    A potion is drunk by the member whose id is the one id in `targets`, or by the member who carries it when
    `targets` is empty, with the checks of `_drinker`. Wands, staves, and rods target a group and
    resolve in the magic phase alongside casts, because they unleash magical
    effects and resolving them there keeps the missile and melee ordering clean. A staff's strike for a
    charge is the exception, because it's a blow with a slow weapon (see `_resolve_strike`).
    A staff of healing touches the creature in `targets`, or its user, with the checks of
    `_healing_touch`. A scroll read resolves in the magic phase too, through the declaration's
    spell fields.

    Its checks run twice, like a `cast`'s: in the validation pre-phase, and again in the magic phase just
    before the drink, the read, or the use resolves. A potion's second run is `_drinker`'s. A strike's second
    run is the melee step's instead (see `_party_attacks`). The checks take no draw, so the second run costs
    nothing.

    A staff whose effect is of kind `striking`, the staff of power, striking, or wizardry, strikes the group in
    `target_group_id` for a charge. A staff with other powers has the `manual_powers` param, as the staves of
    power and wizardry do, and a use of it with no `target_group_id` is one of those powers
    (`_magic_items._left_to_referee` decides). That use takes only the usability and charge checks, because the
    referee rules on the power from the staff's `manual` text. A device whose use needs a monster group, the staff of
    striking and a wand whose effect covers an area, gets `battle.declaration.item_needs_group` for a use with no
    `target_group_id`, and `battle.declaration.unknown_group` for a group that isn't in the battle or has fled.

    A device the party hasn't identified is judged only by what the players know, with the checks of
    `_unidentified_device_declaration`, unless `judge_contents` asks for the device's own checks as well. A use that
    passes the first and fails the second is accepted and does nothing (see `_masked_device_use`).

    The staff of striking is "Used as a magical melee weapon", so the strike takes a melee attack's checks of
    `_melee_rejection` against `placement`, after the fled-group check and before the target check. The
    pre-phase passes the projection of the round's declared moves, so a member who
    steps into a front rank another member leaves can strike.
    """
    from osrlib.crawl import _magic_items

    template = magic_item_template(instance)
    category = template.category
    placement = placement or _placement(session)
    if category is MagicItemCategory.POTION:
        return _drinker(session, declaration, member, instance, placement)[1]
    if category is MagicItemCategory.SCROLL:
        # The checks of what the players know come first, the same for every kind of scroll the party hasn't
        # identified. Judging the contents of an unidentified scroll, as the read comes up, follows a public re-check
        # that has already judged its targets.
        rejections = _magic_items._shown_use_rejections(
            session,
            member,
            instance,
            template,
            list if judge_contents else lambda: _unidentified_scroll_rejections(session, declaration, member),
        )
        if rejections or (not instance.identified and not judge_contents):
            return rejections
        if not _magic_items._is_spell_scroll(template):
            return []
        remaining = _scroll_spells(instance)
        definition = member.definition
        from osrlib.core.spells import caster_profile

        profile = caster_profile(definition)
        divine_scroll = instance.state.get("spell_list") == "cleric"
        if divine_scroll:
            if profile is None or profile.kind != "divine":
                return [Rejection(code="items.scroll.wrong_caster", params={"item": instance.instance_id})]
        elif profile is None or profile.kind != "arcane":
            thief_params = _magic_items._thief_scroll_use(definition)
            if thief_params is None or member.level < _whole_number_param(thief_params, "min_level", 10):
                return [Rejection(code="items.scroll.wrong_caster", params={"item": instance.instance_id})]
        # The reader's class is checked before the spell they name, as `_magic_items._read_spell_scroll` does, so a
        # member who can't read the scroll gets the same refusal whatever spell they guess.
        spell_id = declaration.spell_id or remaining[0]
        if spell_id not in remaining:
            return [Rejection(code="items.scroll.no_such_spell", params={"spell": spell_id})]
        spell = _magic_items._scroll_spell(session, spell_id, named=declaration.spell_id is not None)
        if spell is None:
            return [Rejection(code="items.scroll.unknown_spell", params={"item": instance.instance_id})]
        mode = declaration.spell_mode or _magic_items._first_scroll_mode(spell, reversed=declaration.reversed)
        targets, distance, rejections = _cast_targets(
            session, declaration.model_copy(update={"spell_id": spell_id, "spell_mode": mode}), spell, placement
        )
        if rejections:
            return rejections
        from osrlib.core.spells import validate_scroll_cast

        # The kernel's pre-check, at the scroll's caster level, so a declaration that
        # passes here cannot raise out of `cast_from_scroll` in the magic phase.
        return validate_scroll_cast(
            member,
            spell,
            mode,
            reversed=declaration.reversed,
            targets=targets,
            context=_spells._cast_context(session, targets, in_combat=True, distance_feet=distance),
            ledger=session.ledger,
        )
    if category in (MagicItemCategory.ROD, MagicItemCategory.STAFF, MagicItemCategory.WAND):
        if not instance.identified and not judge_contents:
            # A device the party hasn't identified is judged only by what the players know. Its own checks decide
            # whether the use does anything (see `_masked_device_use`).
            return _unidentified_device_declaration(session, declaration, member)
        from osrlib.core.items import usable_by_class

        definition = member.definition
        if not usable_by_class(template, definition):
            return [Rejection(code="items.use.not_usable", params={"item": instance.instance_id})]
        if template.charges_dice is not None and (instance.charges_remaining or 0) <= 0:
            return [Rejection(code="items.device.inert", params={"item": instance.instance_id})]
        effect_spec = template.effect
        if _magic_items._left_to_referee(template, strikes_a_group=declaration.target_group_id is not None):
            return []
        if effect_spec is not None and effect_spec.kind in ("damage_area", "condition_area"):
            aimed = placement.device_area(session, declaration, member, template)
            if aimed is not None:
                return aimed[1]
        if effect_spec is not None and effect_spec.kind in ("damage_area", "condition_area", "striking"):
            if declaration.target_group_id is None:
                return [
                    Rejection(
                        code="battle.declaration.item_needs_group",
                        params={"character": member.id, "item": instance.instance_id},
                    )
                ]
            group = _group_by_id(session, declaration.target_group_id)
            if group is None or group.fled:
                return [Rejection(code="battle.declaration.unknown_group", params={"character": member.id})]
            if effect_spec.kind == "striking":
                out_of_place = _melee_rejection(member.id, group, placement)
                if out_of_place is not None:
                    return [out_of_place]
                if declaration.targets:
                    return _strike_target_rejections(session, declaration, member, group, placement)
                if not _monster_pool(session, group):
                    return [Rejection(code="battle.declaration.no_target", params={"group": group.id})]
        if effect_spec is not None and effect_spec.kind == "healing":
            return _healing_touch(session, declaration, member, instance, placement)[1]
        return []
    if _magic_items._unidentified_item_answers(instance, template):
        # Any item the party hasn't identified takes the command alike (see `_magic_items._use_unidentified_item`).
        return _magic_items._shown_use_rejections(session, member, instance, template, list)
    if template.effect is not None and template.effect.kind == "light":
        # The command of the Sword +1, Light or the Sword +1, Flaming lights the sword or puts it out.
        return []
    return [Rejection(code="battle.declaration.item_unusable", params={"item": instance.instance_id})]


def _unidentified_scroll_rejections(session, declaration: BattleDeclaration, member) -> list[Rejection]:
    """Judge a `use_item` read of a spell scroll whose spells the party doesn't know, by the facts the players have.

    It's the battle's form of `_magic_items._unidentified_read_rejections`: a group the declaration names has to be
    in the battle and not fled, and each id in `targets` has to name a creature, a member, or a cell that a spell can
    name. A fallen creature counts, because some spells can be aimed at a
    body and the players don't know which spell they'll read. Nothing that depends on what the scroll holds is
    checked, so the declaration gets the same answer whatever kind of scroll it is and whatever is on it. A spell
    scroll's read is judged by its contents when it comes up (see `_resolve_scroll_cast`). The call reads state and
    takes no draw.
    """
    from osrlib.crawl import _magic_items

    if declaration.target_group_id is not None:
        group = _group_by_id(session, declaration.target_group_id)
        if group is None or group.fled:
            return [Rejection(code="battle.declaration.unknown_group", params={"character": member.id})]
    named = []
    for target_ref in declaration.targets:
        creature, group = _party_members._actable_target(session, target_ref)
        if creature is not None and group is not None and has_condition(creature, Condition.DEAD):
            continue
        named.append(target_ref)
    return _magic_items._unidentified_read_rejections(session, member, named, in_battle=True)


def _unidentified_device_declaration(session, declaration: BattleDeclaration, member) -> list[Rejection]:
    """Judge a `use_item` declaration of a device the party hasn't identified, by the facts the players have.

    A group the declaration names has to be in the battle and not fled, or the declaration gets
    `battle.declaration.unknown_group`. Then each id in `targets` takes the checks of
    `_magic_items._unidentified_device_rejections`: `items.use.unknown_target` and `items.use.invisible_target`.
    Nothing that depends on what the device is is checked, so every rod, staff, or wand gets the same answer. The call
    reads state and takes no draw.
    """
    from osrlib.crawl import _magic_items

    if declaration.target_group_id is not None:
        group = _group_by_id(session, declaration.target_group_id)
        if group is None or group.fled:
            return [Rejection(code="battle.declaration.unknown_group", params={"character": member.id})]
    return _magic_items._unidentified_device_rejections(session, member, declaration.targets, in_battle=True)


def _masked_device_use(session, declaration: BattleDeclaration, member, placement: _Geometry | None = None) -> bool:
    """Whether an accepted `use_item` declaration uses a device the party hasn't identified in a way it can't be used.

    That's a rod, staff, or wand that isn't identified, whose own checks of `_validate_magic_item_declaration`, at
    `placement` or where the members stand now, refuse the use: the member's class can't use it, it has no charges
    left, or it can't act on what the declaration names. The pre-phase accepted it on what the players know, and
    it does nothing when it comes up (see `_resolve_magic_item_use` and `_held_staff_outcome`). The round records the
    members whose use is such a use when it's accepted, in `session._masked_device_uses`. The call reads state and
    takes no draw.
    """
    if declaration.action != "use_item" or declaration.item_id is None:
        return False
    instance = member.inventory.magic_item(declaration.item_id)
    if instance is None or instance.identified:
        return False
    if magic_item_template(instance).category not in (
        MagicItemCategory.ROD,
        MagicItemCategory.STAFF,
        MagicItemCategory.WAND,
    ):
        return False
    return bool(
        _validate_magic_item_declaration(
            session, declaration, member, instance, placement=placement, judge_contents=True
        )
    )


def _strike_target_rejections(
    session, declaration: BattleDeclaration, member, group, geometry: _Geometry | None = None
) -> list[Rejection]:
    """Judge the monster a staff's charged strike names in `targets`, by the melee rules an `attack` takes.

    The checks are `_named_target`'s and `_living_target_rejection`'s for a melee blow. A fallen creature gets
    `battle.declaration.unknown_target` with the reason `"fallen"`, because a charged strike is a blow at a living
    foe, and a body can be struck with an `attack` instead. The blow's reach is measured in `geometry`, or where the
    members stand now without it. The call reads state and takes no draw.
    """
    named_creature, refused = _named_target(session, declaration, member, group)
    if refused is None and has_condition(named_creature, Condition.DEAD):
        refused = Rejection(
            code="battle.declaration.unknown_target",
            params={"character": member.id, "target": named_creature.id, "reason": "fallen"},
        )
    if refused is None:
        refused = _living_target_rejection(session, member, named_creature, group, missile=False, geometry=geometry)
    return [] if refused is None else [refused]


def _drinker(session, declaration: BattleDeclaration, carrier, instance, placement: _Geometry):
    """Return who drinks a declared potion, with every reason they can't, as a `(drinker, rejections)` pair.

    The drinker is the member whose id is the one id in `targets`, or the carrier when `targets` is empty. A
    declaration with more than one id gets `battle.declaration.target_count` (see `_sole_target`). The other
    checks are those of [`UseItem`][osrlib.crawl.commands.UseItem] (see `_magic_items._potion_drinker`), then
    reach: another member has to stand within 5' of the carrier in `placement` (see `_reach_rejection`). The
    drinker is None when there are rejections. The call reads state and takes no draw.
    """
    from osrlib.crawl import _magic_items

    target_id, rejections = _sole_target(declaration, carrier.id, required=False)
    if rejections:
        return None, rejections
    drinker, rejections = _magic_items._potion_drinker(session, carrier, instance, target_id)
    if drinker is None:
        return None, rejections
    out_of_reach = _reach_rejection(placement, carrier.id, drinker.id)
    if out_of_reach is not None:
        return None, [out_of_reach]
    return drinker, []


def _healing_touch(session, declaration: BattleDeclaration, member, instance, placement: _Geometry):
    """Return whom a declared staff of healing touches, with every reason it can't, as a `(target, rejections)` pair.

    The OSE SRD's staff "Has the power to heal those touched". The target is the creature whose id is the one
    id in `targets`, or the member using the staff when `targets` is empty. `instance` is the staff. The checks
    come in this order:

    1. `battle.declaration.target_count` for more than one id in `targets` (see `_sole_target`).
    2. The checks [`UseItem`][osrlib.crawl.commands.UseItem] makes (see `_magic_items._healing_target`):
       `items.use.unknown_target` for an id that isn't a party member's and isn't a creature's in a group of the
       encounter that hasn't fled, `items.use.target_cannot_be_healed` for a creature that's dead or turned to
       stone, `items.use.invisible_target` for another creature that's invisible, a member included (`UseItem`
       accepts an invisible member, but in a battle an invisible combatant can't be targeted), and
       `items.use.target_healed_today` for a creature the staff already healed today. A dead creature of an encounter
       that has ended gets `items.use.unknown_target`, as an id that matches nothing does.
    3. Reach. Another member has to stand within 5' of the user in `placement` (see `_reach_rejection`). A touch on
       a monster takes the checks of `_touch_rejection`.

    The target is None when there are rejections. The call reads state and takes no draw.
    """
    from osrlib.crawl import _magic_items

    target_id, rejections = _sole_target(declaration, member.id, required=False)
    if rejections:
        return None, rejections
    target, rejections = _magic_items._healing_target(session, member, instance, target_id, in_battle=True)
    if target is None or target is member:
        return target, rejections
    _, group = _party_members._actable_target(session, target.id)
    if group is None:
        refused = _reach_rejection(placement, member.id, target.id)
    else:
        refused = _touch_rejection(session, member.id, target, group, placement)
    return (None, [refused]) if refused is not None else (target, [])


def _touch_rejection(session, member_id: str, monster, group, geometry: _Geometry) -> Rejection | None:
    """Return why a member can't touch one of a group's monsters where `geometry` puts them, or None when they can.

    A touch on a monster follows the rule for melee, because the OSE SRD's touch spells say "In combat, a melee
    attack roll is required". A touch spell and a staff of healing on a monster take this check. The member takes
    the checks of `_melee_rejection` first: `combat.attack.out_of_reach` for a member farther than 5' from the group,
    and `battle.declaration.not_in_front_rank` for a member within 5' who isn't in the party's front rank toward it.
    Then a monster the member's blow doesn't reach (see `_Geometry.reaches` and, in an abstract battle,
    `_in_melee_reach`) gets `combat.attack.out_of_reach`,
    with the member's distance to the group as `distance_feet` and the monster's id as `target`. The monster can be
    an NPC adventurer. The call reads state and takes no draw.
    """
    refused = _melee_rejection(member_id, group, geometry)
    if refused is not None:
        return refused
    if not geometry.reaches(session, member_id, monster, group):
        distance = geometry.distance(member_id, group)
        return Rejection(code="combat.attack.out_of_reach", params={"distance_feet": distance, "target": monster.id})
    return None


def _hand_over(session, declaration: BattleDeclaration, giver, placement: _Geometry):
    """Return who takes a declared hand-over, with every reason they can't, as a `(recipient, rejections)` pair.

    A `give_item` declaration moves one item, or one unit of a stack, from the giver to the member whose id
    is the one id in `targets`. It gets the checks of [`GiveItems`][osrlib.crawl.commands.GiveItems], in that
    command's order, and then reach:

    1. `battle.declaration.target_count` when `targets` doesn't have exactly one id (see `_sole_target`).
    2. `exploration.give.same_member` when the recipient is the giver.
    3. `session.command.unknown_member` when the recipient isn't a party member. Then
       `session.command.member_incapacitated` when the recipient can't act. Both have the giver's id as
       `character` and the recipient's id as `target`.
    4. `items.curse.stuck` for a magic item whose curse has been revealed, and `exploration.item.not_carried`
       for an item the giver doesn't carry, or a declaration with no `item_id`. A torch burning in the giver's
       hand counts as a torch they carry, as for `GiveItems`, and goes only when no unlit torch is left.
    5. `battle.declaration.member_out_of_reach` when the two members stand farther than 5' apart in
       `placement` (see `_reach_rejection`).

    The recipient is None when there are rejections. The call reads state and takes no draw.
    """
    from osrlib.crawl import _items, _light

    recipient_id, rejections = _sole_target(declaration, giver.id, required=True)
    if recipient_id is None:
        return None, rejections
    if recipient_id == giver.id:
        return None, [Rejection(code="exploration.give.same_member", params={"character": giver.id})]
    recipient, rejections = _party_members._member_able(session, recipient_id)
    if recipient is None:
        # `_member_able` names the recipient as `character`, and a declaration's rejection names its declarer there.
        return None, [
            rejection.model_copy(update={"params": {**rejection.params, "character": giver.id, "target": recipient_id}})
            for rejection in rejections
        ]
    burning = {"torch": len(_light._burning_torches(session, giver.id))}
    rejections = _items._validate_carried(giver, (declaration.item_id or "",), Coins(), burning=burning)
    if rejections:
        return None, rejections
    out_of_reach = _reach_rejection(placement, giver.id, recipient.id)
    if out_of_reach is not None:
        return None, [out_of_reach]
    return recipient, []


def _wake_declaration(session, declaration: BattleDeclaration, waker, placement: _Geometry):
    """Return the member a declared `wake` shakes awake, with every reason it can't, as a `(sleeper, rejections)` pair.

    A `wake` gives the sleeper as the one id in `targets`. It gets `battle.declaration.target_count` when `targets`
    doesn't have exactly one id (see `_sole_target`), `session.command.unknown_member` when the id isn't a party
    member's, the sleeper's refusals of [`WakeMember`][osrlib.crawl.commands.WakeMember] (see `_sleeper_rejection`),
    and then `battle.declaration.member_out_of_reach` when the two members stand farther than 5' apart in `placement`
    (see `_reach_rejection`). The refusals of the sleeper have the waker's id as `character` and the sleeper's id as
    `target`. The sleeper is None when there are rejections. The call reads state and takes no draw.
    """
    sleeper_id, rejections = _sole_target(declaration, waker.id, required=True)
    if sleeper_id is None:
        return None, rejections
    try:
        sleeper = session.member(sleeper_id)
        refused = _waking._sleeper_rejection(session, sleeper)
    except ValueError:
        sleeper, refused = None, Rejection(code="session.command.unknown_member", params={})
    if refused is not None or sleeper is None:
        refused = refused or Rejection(code="session.command.unknown_member", params={})
        return None, [
            refused.model_copy(update={"params": {**refused.params, "character": waker.id, "target": sleeper_id}})
        ]
    out_of_reach = _reach_rejection(placement, waker.id, sleeper.id)
    if out_of_reach is not None:
        return None, [out_of_reach]
    return sleeper, []


def _resolve_wake(session, waker, declaration: BattleDeclaration, placement: _Geometry | None = None) -> list[Event]:
    """Resolve a `wake` declaration in the magic phase, with the party's item uses.

    The declaration is judged again first, where the members stand now. When the sleeper has woken or died since, or
    the two members now stand out of reach of each other, the wake fizzles with a `DeclarationFizzledEvent` at
    `battle.wake.fizzled`, with the sleeper in `target_id` and the first rejection code of the re-check in `reason`.
    Otherwise the sleeper wakes as [`WakeMember`][osrlib.crawl.commands.WakeMember] wakes them. It takes no draw. The
    reach is measured in `placement`, or where the members stand now without it.
    """
    sleeper, rejections = _wake_declaration(session, declaration, waker, placement or _placement(session))
    if sleeper is None:
        return [
            DeclarationFizzledEvent(
                code="battle.wake.fizzled",
                actor_id=waker.id,
                target_id=declaration.targets[0],
                reason=rejections[0].code,
            )
        ]
    return _waking._wake(session, waker, sleeper)


def _resolve_readying(session, member, declaration: BattleDeclaration) -> list[Event]:
    """Resolve a `ready_item` declaration in the magic phase, with the party's item uses.

    The readying is judged again first, with the checks it passed at the top of the round. A monster's blow earlier in
    the round can reveal the curse of a shield the member wears (see `_identify_worn_items`), and a cursed shield
    whose curse is revealed can't be put away. When the re-check refuses the readying now, it fizzles with a
    `DeclarationFizzledEvent` at `battle.ready.fizzled`, with the item in `item_id` and the first rejection code of the
    re-check in `reason`, and nothing changes. Otherwise the member readies the item as
    [`ReadyItem`][osrlib.crawl.commands.ReadyItem] readies it. It takes no draw either way.
    """
    readying = _readying._ready_rejections(member, declaration.item_id)
    if readying.rejections:
        return [
            DeclarationFizzledEvent(
                code="battle.ready.fizzled",
                actor_id=member.id,
                item_id=declaration.item_id,
                reason=readying.rejections[0].code,
                **_fizzled_item_names(session, member.id, declaration.item_id),
            )
        ]
    return _readying._ready(session, member, readying)


def _fizzled_item_names(session, actor_id: str, item_id: str | None) -> _GoodsNameFields:
    """Return a fizzled declaration's `item_names`, `item_names_plural`, `valuable_names`, and `valuable_phrases`.

    They name the item in the declaration's `item_id`, where it is now: with the member who declared, or with the
    member who has it now, since something earlier in the round can move it. An item that has left the party has no
    name.
    """
    if item_id is None:
        return _goods_name_fields([])
    members = sorted(session.party.members, key=lambda member: member.id != actor_id)
    held = next((item for member in members if (item := _party_members._held_item(member, item_id)) is not None), None)
    return _goods_name_fields([held] if held is not None else [])


def _member_fizzle(session, code: str, actor, declaration: BattleDeclaration, rejections: list[Rejection]) -> Event:
    """Report a potion for another member or a hand-over that the magic phase's re-check refused.

    The event is a `DeclarationFizzledEvent` at `code`, `magic.potion.fizzled` or `battle.give.fizzled`, with the
    declaration's `item_id`, the one id in its `targets` as `target_id`, and the first rejection's code as
    `reason`. The pre-phase accepted the declaration, so `targets` has exactly one id.
    """
    return DeclarationFizzledEvent(
        code=code,
        actor_id=actor.id,
        item_id=declaration.item_id,
        target_id=declaration.targets[0],
        reason=rejections[0].code,
        **_fizzled_item_names(session, actor.id, declaration.item_id),
    )


def _resolve_hand_over(
    session, giver, declaration: BattleDeclaration, placement: _Geometry | None = None
) -> list[Event]:
    """Resolve a `give_item` declaration in the magic phase, with the party's other item uses.

    The declaration is judged again first, where the members stand now. When the recipient can no longer act,
    the item has left the giver, or the two members now stand out of reach of each other, nothing changes hands.
    The hand-over fizzles with a `DeclarationFizzledEvent` at `battle.give.fizzled`, with the item in `item_id`,
    the recipient in `target_id`, and the first rejection code of the re-check in `reason`. Otherwise the item
    moves as [`GiveItems`][osrlib.crawl.commands.GiveItems] moves it, with an `ItemsGivenEvent`. The hand-over
    takes no draw either way. The reach is measured in `placement`, or where the members stand now without it.
    """
    from osrlib.crawl import _items

    recipient, rejections = _hand_over(session, declaration, giver, placement or _placement(session))
    if recipient is None:
        return [_member_fizzle(session, "battle.give.fizzled", giver, declaration, rejections)]
    # A declaration with no `item_id` has no recipient, because `_hand_over` finds no such item carried.
    return _items._apply_give(session, giver, recipient, (cast(str, declaration.item_id),), Coins())


def _resolve_magic_item_use(
    session, member, declaration: BattleDeclaration, state, placement: _Geometry | None = None
) -> list[Event]:
    """Resolve a magic-phase item declaration: drink, read, or activate.

    A potion is judged again first, where the members stand now (see `_drinker`). When the drinker is dead or
    turned to stone, or now stands out of the carrier's reach, the potion isn't used. It stays with the carrier,
    unidentified, and the use fizzles with a `DeclarationFizzledEvent` at `magic.potion.fizzled`, with the
    potion in `item_id`, the drinker in `target_id`, and the first rejection code of the re-check in `reason`.
    Only a potion given to another member can fizzle. A potion the carrier drinks needs no reach, and
    `_party_magic` skips a carrier who can no longer act.

    A read of a scroll the party hasn't identified, or of a scroll without spells, is judged again first with the
    checks it passed at the top of the round. When one fails now, the read fizzles with a `DeclarationFizzledEvent` at
    `items.scroll.fizzled`, and the scroll stays as it was. Otherwise a spell scroll is read in `_resolve_scroll_cast`,
    and any other scroll in `_magic_items._read_scroll_without_spells`.

    A use of a device the party hasn't identified that the device's own checks refused when the round was accepted,
    or refuse now, does nothing, with `items.device.unusable` (see `_masked_device_use`). It spends no charge and
    identifies nothing. Any other device use spends a charge and emits `items.device.activated`. A use the session
    leaves to the referee
    (see `_magic_items._left_to_referee`) has the device's `manual` text on that event and resolves nothing else.
    That's a device with no effect the session resolves, and a staff of power or wizardry used with no group. A
    staff's charged strike never comes here, because it's a blow with a slow weapon (see `_resolve_strike`).

    A sword's command lights the sword or puts it out. Any other item the party hadn't identified when the round was
    accepted, other than a potion, a scroll, or a device, does nothing, with `items.item.no_effect` (see
    `_magic_items._use_unidentified_item`). That holds for a worn item that a monster's attack identified earlier in
    the round too.

    Reach, targets, and areas are measured in `placement`, or where the members stand now without it.
    """
    from osrlib.crawl import _magic_items

    placement = placement or _placement(session)
    instance = member.inventory.magic_item(declaration.item_id)
    if instance is None:
        return []
    template = magic_item_template(instance)
    category = template.category
    events: list[Event] = []
    if category is MagicItemCategory.POTION:
        drinker, rejections = _drinker(session, declaration, member, instance, placement)
        if drinker is None:
            return [_member_fizzle(session, "magic.potion.fizzled", member, declaration, rejections)]
        return _magic_items._use_potion(session, member, drinker, instance, template)
    if category is MagicItemCategory.SCROLL:
        spell_scroll = _magic_items._is_spell_scroll(template)
        if not instance.identified or not spell_scroll:
            # A read of a scroll the party hasn't identified was judged by what the players know (see
            # `_unidentified_scroll_rejections`), and a read of a scroll without spells has no other checks. When one
            # of those checks fails now, the reader never reads it, so nothing is spent or identified, whatever kind
            # of scroll it is.
            public = _validate_magic_item_declaration(session, declaration, member, instance, placement=placement)
            if public:
                return [
                    DeclarationFizzledEvent(
                        code="items.scroll.fizzled",
                        actor_id=member.id,
                        item_id=instance.instance_id,
                        reason=public[0].code,
                        **_fizzled_item_names(session, member.id, instance.instance_id),
                    )
                ]
        if not spell_scroll:
            return _magic_items._read_scroll_without_spells(session, member, instance, template)
        return _resolve_scroll_cast(session, member, instance, template, declaration, placement)
    if category in (MagicItemCategory.ROD, MagicItemCategory.STAFF, MagicItemCategory.WAND):
        if member.id in session._masked_device_uses or _masked_device_use(session, declaration, member, placement):
            # The device's own checks refused the use when the round was accepted or refuse it now, and the party
            # hasn't identified it, so the use does nothing (see `_masked_device_use`).
            return _magic_items._nothing_happens(session, member, instance, "items.device.unusable")
        effect_spec = template.effect
        referee = _magic_items._left_to_referee(template, strikes_a_group=declaration.target_group_id is not None)
        events.extend(_magic_items._identify_item_events(session, member, instance))
        from osrlib.crawl.events import ItemUsedEvent

        events.append(
            ItemUsedEvent(
                code="items.device.activated",
                character_id=member.id,
                instance_id=instance.instance_id,
                **_item_name_fields([instance]),
                manual=template.manual if referee else (),
            )
        )
        if referee:
            pass  # The session resolves nothing more. The referee runs the power from the manual text.
        elif effect_spec is not None and effect_spec.kind == "healing":
            events.extend(_resolve_device_healing(session, member, instance, template, declaration, placement))
        elif effect_spec is not None and effect_spec.kind in ("damage_area", "condition_area"):
            aimed = placement.device_area(session, declaration, member, template)
            group = _group_by_id(session, declaration.target_group_id)
            if aimed is not None:
                events.extend(
                    _magic_items._device_area_events(session, member, instance, template, None, candidates=aimed[0])
                )
            elif group is not None and not group.fled:
                events.extend(_magic_items._device_area_events(session, member, instance, template, group))
        _magic_items._spend_device_charge(instance, template)
        return events
    # The pre-phase accepted any other item because it lights or because the party hadn't identified it. A monster's
    # attack can identify a worn item before the magic phase, so the use resolves by what the item does, and it always
    # reports what became of it.
    return _magic_items._use_unidentified_item(session, member, instance, template)


def _resolve_scroll_cast(
    session, member, instance, template, declaration: BattleDeclaration, placement: _Geometry | None = None
) -> list[Event]:
    """Read one spell off a scroll in the magic phase, at the scroll's caster level.

    The declaration is judged again first, before anything is spent, and a refused one still spends the
    scroll: the read itself is emitted and the spell struck off, and only then is the fizzle reported,
    because the reader did read it and the scroll is used up either way. A thief reading an arcane scroll rolls
    the printed error chance after that, and a failed roll burns the spell with nothing to report: that
    miscast is a failure of the scroll, not a refused declaration, so it emits no `magic.cast.fizzled` event.

    Targets and areas are measured in `placement`, or where the members stand now without it.
    """
    from osrlib.core.spells import cast_from_scroll
    from osrlib.crawl import _magic_items
    from osrlib.crawl.events import ItemUsedEvent

    remaining = _scroll_spells(instance)
    if not remaining:
        return []
    if not instance.identified:
        # `_resolve_magic_item_use` has checked again what the players know.
        if not _magic_items._scroll_reader_can_use(member, instance):
            return _magic_items._nothing_happens(session, member, instance, "items.scroll.unusable")
        if _validate_magic_item_declaration(
            session, declaration, member, instance, placement=placement, judge_contents=True
        ):
            return _magic_items._nothing_happens(session, member, instance, "items.scroll.misread")
    spell_id = declaration.spell_id or remaining[0]
    spell = _magic_items._scroll_spell(session, spell_id, named=declaration.spell_id is not None)
    if spell is None:
        # The declaration was refused at the top of the round for a spell the catalog lacks or no built-in class
        # casts. Neither the catalog nor the built-in classes change in a session, so nothing reaches here. A read
        # that did would spend nothing.
        return []
    mode = declaration.spell_mode or _magic_items._first_scroll_mode(spell, reversed=declaration.reversed)
    # The declaration is judged again, with the checks it passed at the top of the round,
    # because the phases before this one can change what those checks read (see the
    # adaptations register). The scroll is spent afterwards either way: the reader read it.
    rejections = _validate_magic_item_declaration(
        session, declaration, member, instance, placement=placement, judge_contents=True
    )
    left = tuple(spell_name for spell_name in remaining if spell_name != spell_id) + tuple(
        spell_id for _ in range(remaining.count(spell_id) - 1)
    )
    if left:
        instance.state = {**instance.state, "spells": left}
    else:
        _party_members._remove_instance(member, instance)
    events: list[Event] = []
    events.extend(_magic_items._identify_item_events(session, member, instance))
    events.append(
        ItemUsedEvent(
            code="items.scroll.read",
            character_id=member.id,
            instance_id=instance.instance_id,
            **_item_name_fields([instance]),
        )
    )
    if rejections:
        events.append(_fizzle_event(member.id, spell_id, reversed=declaration.reversed, reason=rejections[0].code))
        return events
    targets, distance, _ = _cast_targets(
        session,
        declaration.model_copy(update={"spell_id": spell_id, "spell_mode": mode}),
        spell,
        placement or _placement(session),
    )
    definition = member.definition
    from osrlib.core.spells import caster_profile

    profile = caster_profile(definition)
    if (profile is None or profile.kind != "arcane") and instance.state.get("spell_list") != "cleric":
        thief_params = _magic_items._thief_scroll_use(definition)
        error_pct = _whole_number_param(thief_params, "error_pct", 10) if thief_params else 10
        if session.streams.get(MAGIC_STREAM).randbelow(100) + 1 <= error_pct:
            return events
    result = cast_from_scroll(
        member,
        spell,
        mode,
        reversed=declaration.reversed,
        targets=targets,
        context=_spells._cast_context(
            session,
            targets,
            in_combat=True,
            distance_feet=distance,
            target_retreating=_cast_target_runs(session, targets),
        ),
        ledger=session.ledger,
        clock=session.clock,
        allocator=session.allocator,
        registry=session.registry(),
        ruleset=session.ruleset,
        stream=session.streams.get(MAGIC_STREAM),
        effects_stream=session.streams.get(EFFECTS_STREAM),
    )
    events.extend(_spells._kernel_events(session, spell, result, targets))
    events.extend(_spells._cast_outcomes(session, spell, result, targets))
    return events


def _strike_staff(session, member, declaration: BattleDeclaration) -> MagicItemInstance | None:
    """Return the staff a declaration strikes its group with for a charge, or None when it isn't such a strike.

    A strike is a `use_item` declaration of a staff whose effect is of kind `striking`, the staff of power,
    striking, or wizardry, with a group in `target_group_id`. A use of the staff of power or wizardry with no group
    is one of the staff's other powers, and resolves in the magic phase (see `_magic_items._left_to_referee`).

    A staff the party hasn't identified aimed at a group takes a strike's place in the round, whatever its kind, while
    its member is in `session._held_staff_uses`: it counts as slow when the round rolls initiative, and it comes up
    with the slow blows at the end of the round (see `_held_staff_outcome`). The players can't tell whether such a
    staff strikes, so the order of play and the point where its outcome comes are the same for every kind. A staff of
    a kind that doesn't strike leaves the set when its use works in the magic phase (see `_party_magic`).
    """
    if declaration.action != "use_item" or declaration.target_group_id is None:
        return None
    instance = member.inventory.magic_item(declaration.item_id or "")
    if instance is None:
        return None
    template = magic_item_template(instance)
    if not instance.identified and template.category is MagicItemCategory.STAFF:
        return instance if member.id in session._held_staff_uses else None
    effect = template.effect
    return instance if effect is not None and effect.kind == "striking" else None


def _held_staff_uses(session, by_member) -> set[str]:
    """The members whose declaration aims a staff the party hasn't identified at a group (see `_strike_staff`)."""
    held = set()
    for member, declaration in by_member.values():
        if declaration.action != "use_item" or declaration.target_group_id is None:
            continue
        instance = member.inventory.magic_item(declaration.item_id or "")
        if (
            instance is not None
            and not instance.identified
            and magic_item_template(instance).category is MagicItemCategory.STAFF
        ):
            held.add(member.id)
    return held


def _held_staff_works_now(session, member, declaration: BattleDeclaration, instance) -> bool:
    """Whether a held staff of a kind that doesn't strike works in the magic phase, where its kind resolves.

    It works when the round didn't find its use one the staff can't make (see `_masked_device_use`), and both the
    checks of what the players know and the staff's own checks pass now. A staff of a kind that strikes, the staff of
    power, striking, or wizardry, never resolves there. The call reads state and takes no draw.
    """
    effect = magic_item_template(instance).effect
    if effect is not None and effect.kind == "striking":
        return False
    if member.id in session._masked_device_uses:
        return False
    return not _validate_declaration(session, declaration, member) and not _masked_device_use(
        session, declaration, member
    )


def _held_staff_outcome(session, member, declaration: BattleDeclaration, engaged, fired, fire_damaged) -> list[Event]:
    """Resolve a held staff's use when it comes up with the slow blows at the end of the round.

    The staff is one the party hasn't identified, aimed at a group (see `_strike_staff`). Its outcome is reported here
    for every kind, so the point in the round and the event depend only on what the players can see, until a use
    that works shows them what the staff is:

    - A group that has run out of the battle gets a `DeclarationFizzledEvent` at `magic.device.fizzled` with the
      reason `battle.declaration.unknown_group`, the reason a wand aimed at such a group fizzles with.
    - A staff of a kind that strikes, whose use the round didn't find one the staff can't make, strikes when the
      melee checks pass where the member stands now (see `_melee_fizzle` and `_resolve_strike`).
    - Any other use does nothing, with `items.device.unusable`: a staff of another kind, whose use didn't work in the
      magic phase, and a strike that the round's checks or the melee checks refuse.

    Each of these ends the member's attempt to hide. Only a strike spends a charge or identifies the staff. The call
    draws only for a strike.
    """
    from osrlib.crawl import _magic_items

    instance = member.inventory.magic_item(declaration.item_id or "")
    if instance is None:
        return []
    group = _group_by_id(session, declaration.target_group_id)
    if group is None or group.fled:
        _stop_hiding(session, member.id)
        return [
            DeclarationFizzledEvent(
                code="magic.device.fizzled",
                actor_id=member.id,
                item_id=instance.instance_id,
                reason="battle.declaration.unknown_group",
                **_fizzled_item_names(session, member.id, instance.instance_id),
            )
        ]
    effect = magic_item_template(instance).effect
    if (
        effect is not None
        and effect.kind == "striking"
        and member.id not in session._masked_device_uses
        and _melee_fizzle(session, member.id, group, engaged, device_id=instance.instance_id) is None
    ):
        return _attack_comes_up(session, member, declaration, (), fired, fire_damaged)
    _stop_hiding(session, member.id)
    return _magic_items._nothing_happens(session, member, instance, "items.device.unusable")


def _resolve_strike(
    session, member, declaration: BattleDeclaration, *, target=None, behind_target: bool = False
) -> list[Event]:
    """Resolve a staff's charged strike when it comes up: a melee attack that spends one charge for 2d6 (RAW).

    The staves of power, striking, and wizardry strike this way. The SRD's staff of striking is "Used as a magical
    melee weapon", and a staff is slow, so the strike is a blow with a slow weapon. It comes up where a slow
    `attack` with the staff would, after both sides' blocks, once the melee step's checks have passed again (see
    `_party_attacks`).

    The strike is the moment the staff is used. So the identification, the `items.device.activated` event with no
    `manual` text, and the charge all come here, and the strike ends the member's invisibility, as every attack
    does. The attack roll takes the staff's attack bonus, so the staff of wizardry's +1 applies. The damage is the
    printed 2d6 alone, with no damage bonus and no Strength. Like any party melee attack, the strike gets +2
    against a group that's fleeing, counts as melee with the monster it hits or misses for *protection from evil*,
    and breaks a protection ward that bars that monster. A strike at a target under *mirror image* destroys one image
    with no attack roll and deals no damage, and it still spends the charge, as a miss does. A member who no longer
    carries the staff makes no strike, and nothing is spent. A strike that names a monster in `targets` lands on it
    while it can take the blow, as an `attack` that names one does (see `_named_or_default`).

    A tactical battle passes the creature in `target`, which it has judged on the grid, and `behind_target` when the
    member stands in the creature's rear arc, which negates the creature's shield.
    """
    from osrlib.core.combat import DamageSource, attack_roll, deal_damage
    from osrlib.crawl import _magic_items
    from osrlib.crawl.events import ItemUsedEvent

    instance = member.inventory.magic_item(declaration.item_id or "")
    group = _group_by_id(session, declaration.target_group_id)
    if instance is None or group is None or group.fled:
        return []
    if target is None:
        named_creature = _declared_target(session, declaration) if declaration.targets else None
        # The named monster while it can take the strike, and otherwise the first living, visible one of the front
        # rank.
        target = _named_or_default(session, member.id, named_creature, group, missile=False)
    if target is None:
        return []
    template = magic_item_template(instance)
    events = list(_magic_items._identify_item_events(session, member, instance))
    events.append(
        ItemUsedEvent(
            code="items.device.activated",
            character_id=member.id,
            instance_id=instance.instance_id,
            **_item_name_fields([instance]),
        )
    )
    stream = session.streams.get(COMBAT_STREAM)
    context = AttackContext(
        distance_feet=MELEE_RANGE_FEET,
        situational_modifier=_gaze_stance_modifier(member, declaration),
        defender_retreating=_group_runs(session, group),
        behind_target=behind_target,
    )
    if session.ledger.active_on(target.id, "mirror_image"):
        # The strike destroys an image with no roll, and the charge is still spent below.
        events.extend(
            pop_mirror_image(
                session.ledger, target.id, registry=session.registry(), clock=session.clock, attacker_id=member.id
            )
        )
        rolled = None
    else:
        rolled = attack_roll(member, target, instance, context=context, ruleset=session.ruleset, stream=stream)
        events.extend(rolled.events)
    if rolled is not None and rolled.hit and template.effect is not None:
        result = roll(str(template.effect.damage_dice), stream)
        source = DamageSource(keys=("magic",), magical=True, kind="device")
        events.extend(
            deal_damage(
                target,
                result.total,
                source=source,
                attacker_id=member.id,
                rolls=result.rolls,
                clock=session.clock,
                ruleset=session.ruleset,
                stream=stream,
            )
        )
    # Melee breaks the *protection from evil* ban against the creature fought, and a ward that bars it (RAW).
    engagements = session.battle.melee_engagements.setdefault(member.id, [])
    if target.id not in engagements:
        engagements.append(target.id)
    events.extend(_break_party_wards(session, target))
    _magic_items._spend_device_charge(instance, template)
    events.extend(_break_invisibility(session, member))
    return events


def _resolve_device_healing(
    session, member, instance, template, declaration: BattleDeclaration, placement: _Geometry | None = None
) -> list[Event]:
    """Heal the creature a staff of healing touches, and record the day (see `_magic_items._heal_with_device`).

    The magic phase's re-check has already judged the touch (see `_healing_touch`), so the target is the one
    the round accepted, measured where the members stand now, and the staff hasn't healed it today. A staff the
    re-check refuses fizzles before it comes here (see `_party_magic`).
    """
    from osrlib.crawl import _magic_items

    target, _ = _healing_touch(session, declaration, member, instance, placement or _placement(session))
    if target is None:
        return []
    return _magic_items._heal_with_device(session, instance, template, target)


# ---------------------------------------------------------------------- the round


class _Judgement(NamedTuple):
    """The validation pre-phase's verdict on a round's declarations, which `_judge_round` returns."""

    by_member: dict[str, tuple[Any, BattleDeclaration]]
    """Each declaring member and their declaration with its default weapon chosen, keyed by member id, in the
    order the declarations came."""
    rejections: dict[str, list[Rejection]]
    """Each declaration's own rejections, keyed by member id, in the order the declarations came."""
    trade_rejections: list[Rejection]
    """The rejections of the trades of marching-order places, in marching order. Each has the withdrawing
    member's id as `character`."""
    trades: list[_Trade]
    """The trades of marching-order places the movement step makes."""
    formation: str | None
    """The formation move the declarations make, or None."""
    projected: _Placement
    """Where the members would stand once the declared moves are made (see `_projected_placement`)."""


class _Judged(NamedTuple):
    """One declaration's verdict against a projection, which `_judge_declaration` returns."""

    declaration: BattleDeclaration
    """The declaration with its default weapon chosen."""
    rejections: list[Rejection]
    """Every reason the pre-phase refuses it, each with the declaring member's id as `character`."""
    missile: bool | None
    """Whether an `attack` is a missile attack, or None when the checks refuse it first or it isn't an `attack`."""


def _judge_declaration(session, declaration: BattleDeclaration, member, projected: _Placement) -> _Judged:
    """Judge one declaration against a projection of the round's moves, as the pre-phase judges it.

    It chooses an `attack`'s default weapon at the member's distance in `projected` (see `_with_default_weapon`),
    runs `_check_declaration`, adds the mirror check of `gaze_defense`, and names the declaring member as the
    `character` param of every rejection. `_judge_round` judges each planned declaration with it,
    `_judge_candidates` each candidate entry, and `_could_hide` each declarer's `hide`. It reads nothing about
    the other declarations except what `projected` holds. The call reads state, changes nothing, and takes no draw.
    """
    # Choose the default weapon once, here, so the round plays out as if the player had named it.
    # The command log still records the declaration as it was sent.
    chosen = _with_default_weapon(session, declaration, member, projected)
    checked, missile = _check_declaration(session, chosen, member, placement=projected)
    found = list(checked)
    if chosen.gaze_defense == "mirror" and member.inventory.carried_item(_MIRROR_ITEM_ID) is None:
        found.append(Rejection(code="battle.declaration.no_mirror", params={"character": member.id}))
    # The kernel's checks that `_check_declaration` passes through don't know who declared,
    # so the declaring member is named here, and every rejection says whose declaration it was.
    named = [
        rejection
        if "character" in rejection.params
        else rejection.model_copy(update={"params": {**rejection.params, "character": member.id}})
        for rejection in found
    ]
    return _Judged(declaration=chosen, rejections=named, missile=missile)


def _judge_round(session, declarers, declarations: Sequence[BattleDeclaration]) -> _Judgement:
    """Run the validation pre-phase's checks on a round's declarations, without the roster check.

    The round and its dry run both call this, so they judge the same declarations the same way. The
    declarations can leave out some declarers, as a dry run's plan does. A defensive move is a formation
    move only when the declarations cover every declarer and all of them make it.

    It plans the trades (see `_plan_trades`), projects every declared move (see `_projected_placement`),
    chooses each `attack`'s default weapon at the member's projected distance (see
    `_with_default_weapon`), and judges each declaration against the projection (see
    `_validate_declaration`), with the mirror check of `gaze_defense`. A declaration that sets
    `back_stab` on any action but `attack` gets `battle.declaration.back_stab_not_attack` in place of its
    trade checks.

    The call reads state, changes nothing, and takes no draw.

    Args:
        session: A session with a running battle.
        declarers: The living, able members who have to declare this round, in marching order.
        declarations: The declarations, at most one per declarer.
    """
    declared = {declaration.character_id: declaration for declaration in declarations}
    complete = sorted(declared) == sorted(member.id for member in declarers)
    formation = _formation_move(declarations) if complete else None
    trade_rejections, trades = _plan_trades(declarers, declarations, formation)
    projected = _projected_placement(session, declared, trades, formation)
    by_member: dict[str, tuple[Any, BattleDeclaration]] = {}
    rejections: dict[str, list[Rejection]] = {}
    for declaration in declarations:
        member = session.member(declaration.character_id)
        judged = _judge_declaration(session, declaration, member, projected)
        by_member[member.id] = (member, judged.declaration)
        rejections[member.id] = judged.rejections
    # A move that sets `back_stab` gets `back_stab_not_attack` in place of its own trade checks.
    back_stabbers = {
        member.id
        for member, declaration in by_member.values()
        if declaration.back_stab and declaration.action != "attack"
    }
    return _Judgement(
        by_member=by_member,
        rejections=rejections,
        trade_rejections=[
            rejection for rejection in trade_rejections if rejection.params.get("character") not in back_stabbers
        ],
        trades=trades,
        formation=formation,
        projected=projected,
    )


def _closing_melee(session, by_member, standing: _Placement, projected: _Placement) -> frozenset[str]:
    """The members whose `attack` closes from beyond 5' to within 5', so the pre-phase judged it a melee attack.

    `standing` is the battle as it stands at acceptance, and `projected` the battle once the declared
    moves are made. Such an attack stays a melee attack wherever the member ends up. When the monsters
    act first and the group runs, the member's close falls short, and the attack fizzles instead of
    turning a dagger's stab into a throw the player never declared. A member who already stands within
    5' doesn't move, so their attack is treated as an attack without a close.
    """
    closing = []
    for member, declaration in by_member.values():
        if declaration.action != "attack" or declaration.move != "close":
            continue
        group = _group_by_id(session, declaration.target_group_id)
        if group is None:
            continue
        reached = projected.distance(member.id, group)
        weapon = _find_wielded(session, member, declaration.weapon_id)
        if standing.distance(member.id, group) > MELEE_RANGE_FEET >= reached and not _is_missile_declaration(
            weapon, reached
        ):
            closing.append(member.id)
    return frozenset(closing)


def _handle_resolve_battle_round(session, command: ResolveBattleRound) -> tuple[list[Rejection], list[Event]]:
    state = session.battle
    if state is None:
        return [Rejection(code="battle.none_active")], []
    declarers = _able_declarers(session)
    declared_ids = [declaration.character_id for declaration in command.declarations]
    if sorted(declared_ids) != sorted(member.id for member in declarers):
        mismatch = Rejection(
            code="battle.declaration.roster_mismatch",
            params={"expected": tuple(member.id for member in declarers), "declared": tuple(declared_ids)},
        )
        return [mismatch], []
    standing = _placement(session)
    judgement = _judge_round(session, declarers, command.declarations)
    rejections = [
        *(rejection for found in judgement.rejections.values() for rejection in found),
        *judgement.trade_rejections,
    ]
    if rejections:
        # The session rejects the whole command and lists every rejection. Partial
        # acceptance would complicate replay (see the adaptations register).
        return rejections, []
    by_member = judgement.by_member
    declarations = [declaration for _, declaration in by_member.values()]
    trades = judgement.trades
    formation = judgement.formation
    # The members whose attack or thrown flask names a living creature, read before anything in the round kills it.
    session._struck_alive = frozenset(
        member.id
        for member, declaration in by_member.values()
        if declaration.action in ("attack", "use_item")
        and (named := _declared_target(session, declaration)) is not None
        and not has_condition(named, Condition.DEAD)
    )
    # The uses of unidentified devices that do nothing, judged where the declared moves put the members.
    session._masked_device_uses = frozenset(
        member.id
        for member, declaration in by_member.values()
        if _masked_device_use(session, declaration, member, judgement.projected)
    )
    # The unidentified staves aimed at a group, which take a strike's place in the round (see `_strike_staff`).
    session._held_staff_uses = _held_staff_uses(session, by_member)
    # The back-stabs accepted from hiding, read before anything in the round ends an attempt.
    from_hiding = frozenset(
        member.id for member, declaration in by_member.values() if _stabs_from_hiding(session, declaration, member.id)
    )

    # The gaze stances last from here to the end of the round, whichever side acts first.
    averting = _avert_eyes(by_member)
    mirrored = frozenset(
        member.id for member, declaration in by_member.values() if declaration.gaze_defense == "mirror"
    )
    _state_ranks(session)
    state.round += 1
    events: list[Event] = [BattleRoundEvent(round=state.round)]
    # Each confused combatant's save for the round comes first, so everyone knows who acts with free will.
    events.extend(_confusion_saves(session, party=True))
    by_table = frozenset(member.id for member, _ in by_member.values() if _by_table(session, member))
    if by_table:
        # A confused member who didn't save acts by the table, so their whole declaration is void, the move
        # included. The formation is the members acting with free will, and it carries the others along.
        free = [declaration for member, declaration in by_member.values() if member.id not in by_table]
        formation = _formation_move(free) if free else None
        trades = [trade for trade in trades if trade.member_id not in by_table]
        declarations = free

    # Declarations post: spells are table-visible per RAW. A voided declaration announces nothing.
    pending_casters: dict[str, object] = {}
    for member, declaration in by_member.values():
        # The pre-phase refused any cast that names no spell.
        if declaration.action == "cast" and declaration.spell_id is not None and member.id not in by_table:
            pending_casters[member.id] = declaration
            events.append(
                SpellDeclaredEvent(caster_id=member.id, spell_id=declaration.spell_id, reversed=declaration.reversed)
            )
    # NPC sides choose at declaration time: their casts post and are disruptable
    # exactly like the party's (see the adaptations register). The policy draw
    # moves to the top of the round, still on the monster_action stream.
    npc_actions = _declare_npc_actions(session, state, pending_casters, events)

    # Initiative: side blocks, party versus the monster side.
    participants = []
    for member, declaration in by_member.values():
        # A staff's charged strike is a blow with the staff, so the staff's qualities decide whether it's slow. So do
        # those of an unidentified staff aimed at a group, whether or not it strikes (see `_strike_staff`).
        weapon = (
            _find_wielded(session, member, declaration.weapon_id)
            if declaration.action == "attack"
            else _strike_staff(session, member, declaration)
        )
        facet = _declaration_facet(weapon)
        slow = facet is not None and WeaponQuality.SLOW in getattr(facet, "qualities", ())
        from osrlib.core.combat import participant_modifier

        participants.append(Participant(key=member.id, side="party", slow=slow, modifier=participant_modifier(member)))
    active_groups = [group for group in session.encounter.groups if not group.fled]
    for group in active_groups:
        place, modifier = _group_initiative(session, group)
        participants.append(Participant(key=group.id, side="monsters", modifier=modifier, fixed=place))
    initiative = roll_initiative(participants, ruleset=session.ruleset, stream=session.streams.get(COMBAT_STREAM))
    events.extend(initiative.events)
    party_first = _party_acts_first(initiative, by_member)
    always_first = frozenset(entry.key for entry in initiative.fixed if entry.place == "first")
    always_last = frozenset(entry.key for entry in initiative.fixed if entry.place == "last")

    disrupted: set[str] = set()
    acted: set[str] = set()
    fired_this_round: list[str] = []
    fire_damaged_groups: set[str] = set()
    retreating = _retreating_members(session, declarations, formation)
    # A formation retreat stays within each group's reach all round, from where the party stood at acceptance.
    retreat_reach = (
        {group.id: frozenset(_reachable_front_rank(group, standing)) for group in session.encounter.groups}
        if formation == "retreat"
        else {}
    )
    engaged = _engaged_at_acceptance(session, by_member, standing)
    closing = _closing_melee(session, by_member, standing, judgement.projected)
    # Each slow attack and each staff's charged strike, with whether it's a missile attack. The party's attack
    # steps fill it.
    slow_attacks: list[tuple[Creature, BattleDeclaration, bool]] = []
    # The members whose declaration has resolved this round, so a confusion that takes hold of them afterwards gives
    # them neither a save nor a second action (see `_late_confusion_saves` and `_confused_party_overrides`).
    party_acted: set[str] = set()

    def party_block() -> list[Event]:
        # A member confused since the round's start, by a monster side that acted first, saves before the party acts.
        block: list[Event] = _late_confusion_saves(session, session.party.living_members())
        block.extend(_party_movement(session, by_member, trades, formation))
        # A hold, a move, and a hide resolve in the movement step.
        party_acted.update(
            member.id
            for member, declaration in by_member.values()
            if declaration.action in ("hold", "move", "hide") and not _by_table(session, member)
        )
        block.extend(_ranks_check(session))
        # The movement step ends with the hides, so damage from here on ends an attempt.
        hidden_at = len(block)
        block.extend(
            _party_attacks(
                session,
                by_member,
                missile=True,
                slow_attacks=slow_attacks,
                fired=fired_this_round,
                fire_damaged=fire_damaged_groups,
                engaged=engaged,
                closing=closing,
                from_hiding=from_hiding,
                acted=party_acted,
            )
        )
        block.extend(_party_magic(session, by_member, pending_casters, disrupted, acted, state, fire_damaged_groups))
        party_acted.update(member.id for member, _ in by_member.values() if member.id in acted)
        # A member a fellow member's *confusion* caught in the magic step, whose melee or slow attack is still to come,
        # saves before the melee step. One who has acted makes no save.
        block.extend(
            _late_confusion_saves(
                session, [member for member in session.party.living_members() if member.id not in party_acted]
            )
        )
        # An area spell can catch a hiding member before the melee step reads who is hiding.
        _note_damage(session, block[hidden_at:])
        block.extend(
            _party_attacks(
                session,
                by_member,
                missile=False,
                slow_attacks=slow_attacks,
                fired=fired_this_round,
                fire_damaged=fire_damaged_groups,
                engaged=engaged,
                closing=closing,
                from_hiding=from_hiding,
                acted=party_acted,
            )
        )
        block.extend(_confused_party_overrides(session, by_member, fire_damaged_groups, acted=party_acted))
        _note_damage(session, block[hidden_at:])
        # Party hits and failed saves disrupt declared NPC casters too (the RAW
        # trigger applies to either side).
        _watch_disruption(block, pending_casters, disrupted, acted)
        return block

    # The monsters' turn comes in up to three parts: the groups that always act first, the groups that act on the
    # side's roll, and the groups that always act last (see `_MonsterTurns`).
    monsters_held = state.monsters_hold_rounds > 0
    hold_spent = False
    turns = _MonsterTurns(first=always_first, last=always_last)
    session._monster_turns = turns
    spent: set[str] = set()  # the monsters and NPCs that have carried out their action this round

    def monster_part(part: str) -> Callable[[], list[Event]]:
        def takes_turn(group_id: str) -> bool:
            return turns.takes_turn(part, group_id)

        def block() -> list[Event]:
            nonlocal hold_spent
            if monsters_held:
                # The party's surprise holds the whole monster side for the round, and the round spends it once.
                if not hold_spent:
                    state.monsters_hold_rounds -= 1
                    hold_spent = True
                return []
            return _monster_block(
                session,
                free_round=False,
                pending_casters=pending_casters,
                disrupted=disrupted,
                acted=acted,
                fire_damaged=fire_damaged_groups,
                retreating=retreating,
                retreat_reach=retreat_reach,
                npc_actions=npc_actions,
                mirrored=mirrored,
                takes_turn=takes_turn,
                spent=spent,
            )

        return block

    rolled = (party_block, monster_part("rolled")) if party_first else (monster_part("rolled"), party_block)
    blocks = (
        *((monster_part("first"),) if always_first else ()),
        *rolled,
        *((monster_part("last"),) if always_last else ()),
    )
    for block in blocks:
        if session.battle is None:
            break
        events.extend(block())
        end = _check_ends(session, party_retreating=False)
        if end is not None:
            events.extend(end)
            break

    # Slow-weapon actors act last, after both sides' blocks (see the adaptations register). A member who can't
    # act by then doesn't, and nothing reports it.
    tail = len(events)
    if session.battle is not None:
        # A slow attacker hasn't acted yet, so one confused since the party's block saves before the attack.
        events.extend(_late_confusion_saves(session, [member for member, _, _ in slow_attacks]))
        for member, declaration, missile in slow_attacks:
            if incapacitated(member) or _by_table(session, member) or _party_members._afraid(member):
                continue
            if member.id in session._held_staff_uses:
                events.extend(
                    _held_staff_outcome(session, member, declaration, engaged, fired_this_round, fire_damaged_groups)
                )
                events.extend(_ranks_check(session))
                continue
            # A slow melee attack faces the melee step's check again, where the member stands now. So does a
            # staff's charged strike, the one `use_item` declaration that comes here, and a slow shot faces the
            # missile step's check.
            strike = declaration.action == "use_item"
            group = _group_by_id(session, declaration.target_group_id)
            named = not strike and bool(declaration.targets)
            creature = _declared_target(session, declaration) if named else None
            fizzled = (
                _missile_fizzle(
                    session,
                    declaration.character_id,
                    group,
                    attack=_find_wielded(session, member, declaration.weapon_id),
                    named=named,
                    creature=creature,
                    empty=not strike
                    and _out_of_ammunition(
                        session, member, declaration, _find_wielded(session, member, declaration.weapon_id), group
                    ),
                )
                if missile
                else _melee_fizzle(
                    session,
                    declaration.character_id,
                    group,
                    engaged,
                    device_id=declaration.item_id if strike else None,
                    front_rank=declaration.character_id not in from_hiding,
                    named=named,
                    creature=creature,
                )
            )
            if fizzled is not None:
                _stop_hiding(session, declaration.character_id)
                events.append(fizzled)
                continue
            events.extend(
                _attack_comes_up(session, member, declaration, from_hiding, fired_this_round, fire_damaged_groups)
            )
            events.extend(_ranks_check(session))
        end = _check_ends(session, party_retreating=False)
        if end is not None:
            events.extend(end)

    if session.battle is not None:
        state.fired_last_round = fired_this_round
        events.extend(_round_passes(session))
        _note_damage(session, events[tail:])
        # A member who can't act, or is confused, at the end of the round stops hiding.
        for member_id in list(state.hiding):
            hider = session.member(member_id)
            if incapacitated(hider) or _by_table(session, hider):
                _stop_hiding(session, member_id)
        events.extend(_ranks_check(session))
        events.extend(_slay_helpless_party(session))
        end = _check_ends(session, party_retreating=formation == "retreat")
        if end is not None:
            events.extend(end)
    _end_averting(averting)
    session._monster_turns = None
    session._free_will = frozenset()
    session._confusion_checked = frozenset()
    from osrlib.crawl import _tactical_hex

    events.extend(_tactical_hex._close_in(session))
    return [], events


def _round_passes(session) -> list[Event]:
    """End one round of an encounter or a battle: the sunlight's saves, then the clock's round.

    Every place a round of an open encounter or battle ends goes through here: a battle round, the monsters' free
    round, an encounter round, a turning attempt's round, a pursuit round, and each round of a referee's
    [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime] while a monster stands in the sunlight. So a monster that
    sunlight destroys saves exactly once a round, whatever the round's shape and whether its group acts in it.

    Outside a battle, a round in which the last living monster dies, to sunlight or to an effect that runs out, ends
    the encounter here with the outcome `"victory"`, so every caller finds the encounter closed and stops. A caller
    checks `session.encounter` after this returns. In a battle, the battle's end check counts the deaths, as it does
    for any other kill.
    """
    events = [*_sunlight_saves(session), *session.advance_rounds(1)]
    member_ids = {member.id for member in session.party.members}
    if session.battle is None and any(
        isinstance(event, DeathEvent) and event.target_id not in member_ids for event in events
    ):
        from osrlib.crawl import encounter as encounter_module

        events.extend(encounter_module._end_if_none_left(session))
    return events


def _sunlit_monsters(session) -> list[tuple[str, str]]:
    """The `(group id, monster id)` of each monster in the open encounter that sunlight threatens now, in order.

    A monster is threatened when its template has a `sunlight` ability that isn't manual, it's alive, its group
    hasn't left the encounter, and the party stands on a level lit by daylight. The list is in the order of the
    encounter's groups and their members. Reading it draws nothing.
    """
    state = session.encounter
    if state is None or not _party_location._daylight(session):
        return []
    threatened: list[tuple[str, str]] = []
    for group in state.groups:
        if group.fled:
            continue
        for monster_id in group.monster_ids:
            monster = session.combatant(monster_id)
            template = getattr(monster, "template", None)
            ability = template.ability("sunlight") if template is not None else None
            if ability is None or ability.manual or has_condition(monster, Condition.DEAD):
                continue
            threatened.append((group.id, monster_id))
    return threatened


def _sunlight_saves(session) -> list[Event]:
    """Roll the save versus death of each monster in the open encounter that sunlight destroys, on a daylit level.

    The monsters are those `_sunlit_monsters` lists. The OSE SRD's vampire:
    "Sunlight: Save versus death each round or be disintegrated." The saves draw from the combat stream, in the
    order of the encounter's groups and their members. A failed save destroys the monster for good, with a
    `MonsterDisintegratedEvent` before the death's events. Everything else draws nothing.
    """
    events: list[Event] = []
    for group_id, monster_id in _sunlit_monsters(session):
        monster = session.combatant(monster_id)
        save = saving_throw(monster, SaveCategory.DEATH, stream=session.streams.get(COMBAT_STREAM))
        events.extend(save.events)
        if not save.passed:
            events.append(MonsterDisintegratedEvent(monster_id=monster_id, group_id=group_id))
            events.extend(kill(monster, permanent=True))
    return events


def _sunlit_rounds(session, rounds: int) -> tuple[list[Event], int]:
    """Pass up to `rounds` rounds one at a time while a monster stands in the sunlight, and return how many passed.

    A referee's [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime] calls this before it moves the clock in bulk, so a
    vampire in daylight saves each round of referee time as it does each round of play. Each round goes through
    `_round_passes`. The loop stops as soon as no monster is threatened, because
    the last one was destroyed, dusk fell, or the encounter closed, and the caller advances the rest of the span as
    it would with no such monster. In a battle, a round that leaves no monster alive ends the battle in victory.
    With no monster threatened, it passes no round and draws nothing.
    """
    events: list[Event] = []
    passed = 0
    while passed < rounds and _sunlit_monsters(session):
        step = _round_passes(session)
        passed += 1
        events.extend(step)
        if session.battle is not None and any(isinstance(event, MonsterDisintegratedEvent) for event in step):
            from osrlib.crawl import encounter as encounter_module

            if encounter_module._all_slain(session):
                events.extend(_check_ends(session, party_retreating=False) or [])
    return events, passed


class _MonsterTurns:
    """Which monster groups have taken their turn in the battle round being resolved, and in which part of it.

    A group fixed first acts in the first part, a group fixed last in the last part, and every other group in the
    part that acts on the side's roll. A group that splits off another during the round, because some of its
    members became afraid or turned or were left behind helpless, belongs to its source group's part. When the
    source has already taken its turn, the new group has taken its turn too. When it hasn't, the new group acts in
    the source's part. So no monster acts twice in a round.
    """

    def __init__(self, *, first: frozenset[str], last: frozenset[str]) -> None:
        self.first = first
        self.last = last
        self.resolved: set[str] = set()
        self.source: dict[str, str] = {}

    def note_split(self, source_id: str, group_id: str) -> None:
        """Record that `group_id` split off `source_id`, which `_split_off_shaken` and `_leave_helpless_behind` call."""
        self.source[group_id] = self.source.get(source_id, source_id)
        if source_id in self.resolved:
            self.resolved.add(group_id)

    def takes_turn(self, part: str, group_id: str) -> bool:
        """Whether the group takes its turn in `part`, `"first"`, `"rolled"`, or `"last"`, recording it if it does."""
        if group_id in self.resolved:
            return False
        root = self.source.get(group_id, group_id)
        if root in self.first:
            belongs = part == "first"
        elif root in self.last:
            belongs = part == "last"
        else:
            belongs = part == "rolled"
        if belongs:
            self.resolved.add(group_id)
        return belongs


def _note_split(session, source, group) -> None:
    """Tell the battle that `group` split off `source`.

    The round being resolved, if any, gives the new group its place in the order (see `_MonsterTurns`). A group that
    splits off one on its way to the grid is on its way too, from as far.
    """
    turns = getattr(session, "_monster_turns", None)
    if turns is not None:
        turns.note_split(source.id, group.id)
    grid = session.battle.grid if session.battle is not None else None
    if grid is not None and source.id in grid.approaching:
        grid.approaching = {**grid.approaching, group.id: grid.approaching[source.id]}


def _split_distance(session, group) -> int:
    """How far away a group that has split off stands: its approach distance on its way to the grid, or its own."""
    grid = session.battle.grid if session.battle is not None else None
    return group.distance_feet if grid is None else grid.approaching.get(group.id, group.distance_feet)


def _party_acts_first(initiative, by_member) -> bool:
    """Whether the party's block comes before the block of the monster groups that rolled.

    A group with a fixed place, like zombies that always lose, takes its turn apart from the roll, so the first key
    in the order that isn't fixed decides.
    """
    fixed = {entry.key for entry in initiative.fixed}
    for key in initiative.order:
        if key in fixed:
            continue
        return key in by_member
    return True


def _group_initiative(session, group) -> tuple[Literal["first", "last"] | None, int]:
    """A group's fixed place in the round's order, or `None`, and its modifier to an individual initiative roll.

    They come from the `initiative` ability of the template of the group's first member, through
    `_initiative_terms`, with the number of earlier rounds in which the group attacked from
    `BattleState.attack_rounds`. A group of NPC adventurers, and a monster with no such ability or a `manual` one,
    has neither. The modifier counts only under the `individual_initiative` ruleset flag, because `roll_initiative`
    reads a participant's modifier only then. The SRD's Combat page gives a monster an initiative modifier only under
    that optional rule: "The referee may determine an initiative modifier for monsters that are very fast or slow".
    """
    template = getattr(session.combatant(group.monster_ids[0]), "template", None)
    ability = template.ability("initiative") if template is not None else None
    if ability is None or ability.manual:
        return None, 0
    return _initiative_terms(ability.params, session.battle.attack_rounds.get(group.id, 0))


def _retreating_members(session, declarations: Sequence[BattleDeclaration], formation: str | None) -> frozenset[str]:
    """Return the ids of the party members a retreat exposes for the whole round.

    The OSE SRD's retreat lasts the round: "This round: ... the opponent gains a +2 bonus to all
    attacks against the retreating combatant and ignores any AC bonus due to the combatant's shield".
    The exposure starts when the round is declared, so it also applies to a side that acts before the
    party moves. A formation retreat exposes every member. Otherwise only the members who retreat
    alone are exposed.
    """
    if formation == "retreat":
        return frozenset(member.id for member in session.party.members if member.id is not None)
    return frozenset(
        declaration.character_id
        for declaration in declarations
        if declaration.action == "move" and declaration.move == "retreat"
    )


def _engaged_at_acceptance(session, by_member, placement: _Placement) -> frozenset[str]:
    """The members whose `attack` or staff's strike aims at a group within 5' of them when the round is accepted.

    `placement` is the battle as it stands at acceptance, before any of the round's moves.

    The melee step lets such a member strike a group that runs, wherever it has run since, because the
    SRD gives the attack against a retreating combatant to the opponent it was fighting. A staff's strike is a
    melee attack with the staff, so it counts the same way.
    """
    engaged = []
    for member, declaration in by_member.values():
        if declaration.action != "attack" and _strike_staff(session, member, declaration) is None:
            continue
        group = _group_by_id(session, declaration.target_group_id)
        if group is not None and placement.distance(member.id, group) <= MELEE_RANGE_FEET:
            engaged.append(member.id)
    return frozenset(engaged)


def _party_movement(session, by_member, trades: Sequence[_Trade], formation: str | None) -> list[Event]:
    """Run the party's movement step: the formation's move, or each member's own move.

    A defensive move that every declarer acting with free will makes moves the whole formation (see the
    [adaptations register](https://mmacy.github.io/osrlib-python/adaptations/), under the battle
    round). Every group's distance grows by `_formation_feet`, and no member's advance changes. A
    formation retreat moves the party off at the OSE SRD's "full encounter movement rate", and the
    pursuit begins once the battle ends.

    Otherwise each member moves alone, as `_plan_member_moves` plans it from the battle as it stands
    when the step comes: first the members who fall back, then the members who close. Either way, the
    party line then moves back when every member the monsters can see stands behind it (see
    `_move_line_back`).

    A `move` declaration comes up in this step, so it ends its member's attempt to hide. The step ends
    with the round's hides (see `_hides`), which are its only draws.

    Returns:
        The step's events.
    """
    events: list[Event] = []
    for member, declaration in by_member.values():
        if declaration.action == "move":
            _stop_hiding(session, member.id)
    if formation is not None:
        rate = _formation_feet(session, formation)
        for group in session.encounter.groups:
            if group.fled:
                continue
            group.distance_feet += rate
            events.append(
                GroupMovedEvent(
                    group_id=group.id,
                    distance_feet=group.distance_feet,
                    **_group_fields(session, group),
                    **_rank_fields(session),
                )
            )
    else:
        # A confused member acting by the behaviour table makes no move of their own (see `_by_table`).
        declared = {
            member.id: declaration for member, declaration in by_member.values() if not _by_table(session, member)
        }
        events = _members_move(session, _plan_member_moves(session, declared, trades))
    events.extend(_move_line_back(session))
    events.extend(_hides(session, by_member))
    return events


def _formation_feet(session, formation: str) -> int:
    """How far a formation move takes the party back, in feet.

    The party moves as one body at the encounter rate of its slowest member who stands, halved for a fighting
    withdrawal, and doubled by *haste* only when every member who stands has it (see `_party_move_multiplier`). A
    statue doesn't move, so it's left out, as a dead member's body is. It reads state and takes no draw.
    """
    slowest = min((_encounter_rate(member, session) for member in _walkers(session)), default=0)
    return (slowest if formation == "retreat" else slowest // 2) * _party_move_multiplier(session)


def _fall_back_feet(session, member, move: str) -> int:
    """How far a member falls back alone, in feet.

    It's half their encounter rate for a fighting withdrawal, or their full rate for a retreat, doubled by
    *haste* on them. The SRD's rates are "The combatant moves backwards at up to half their encounter
    movement rate" and "moving up to their full encounter movement rate".
    """
    rate = _encounter_rate(member, session)
    return (rate if move == "retreat" else rate // 2) * _haste_multiplier(session, member.id, "movement_multiplier")


def _close_advance(session, member, group, current: int) -> int:
    """The advance a member's `close` on a group reaches from `current`, by the arithmetic alone.

    The member moves their encounter rate, doubled by *haste* on them, and stops 5' from the group. They
    also stop short of 5' from every other group that hasn't fled and has a living member, so nobody passes
    a group. A close never takes a member back, so the result is never below `current`. It reads state
    and takes no draw.

    Before a battle on a hex moves to the grid, each group has its own stop (see `_closing_stop`), and only the
    groups between the member and the target hold the member back. A group behind the member, or beyond the target,
    doesn't, because its 120' would keep the member from a target the member can reach.
    """
    from osrlib.crawl import _tactical_hex

    between_only = _tactical_hex._awaits_grid(session)
    rate = _encounter_rate(member, session) * _haste_multiplier(session, member.id, "movement_multiplier")
    advance = min(current + rate, group.distance_feet - _closing_stop(session, group))
    for other in session.encounter.groups:
        if other is group or other.fled or not _living_monsters(session, other):
            continue
        if between_only and not current <= other.distance_feet <= group.distance_feet:
            continue
        advance = min(advance, other.distance_feet - _closing_stop(session, other))
    return max(advance, current)


class _MemberMove(NamedTuple):
    """One member's own move in the party's movement step, as `_plan_member_moves` plans it."""

    member_id: str
    """The member who moves."""
    move: str
    """`close`, `fighting_withdrawal`, or `retreat`."""
    advance_feet: int
    """The advance the member reaches."""
    group_id: str | None
    """The group a `close` moves toward, or None for a fall-back."""
    trade: _Trade | None
    """The trade of marching-order places that follows a fall-back, or None when there's none."""


def _plan_member_moves(
    session, declared: Mapping[str, BattleDeclaration], trades: Sequence[_Trade]
) -> list[_MemberMove]:
    """Plan each member's own move in the party's movement step, from the battle as it stands.

    First, in marching order, each member who makes a `fighting_withdrawal` or a `retreat` alone falls back
    as far as `_fall_back_feet` gives, below the line if need be. When they named someone in
    `replacement_id`, and the named member is alive, the two then trade places in the marching order. The
    trade moves nobody. Then, in the marching order the trades leave, each member who declares a `close`,
    with a `move` action or an `attack`, reaches the advance `_close_advance` gives.

    A member who can't move stays where they are and doesn't trade. So does a member whose rate is zero.
    A member whose close aims at a group that's gone or fled, or who already stands as near as the close
    would take them, doesn't move either.

    The movement step carries out this plan, and `_projected_placement` applies it to a copy of the
    battle. So when the party acts first, the members end the step exactly where the pre-phase judged
    their declarations. Each member's move depends only on that member and the groups, never on another
    member's move. The call reads state, changes nothing, and takes no draw.

    Returns:
        The moves, in the order the step makes them.
    """
    state = session.battle
    living = session.party.living_members()
    order = [member.id for member in living]
    by_id = {member.id: member for member in living}
    trade_of = {trade.member_id: trade for trade in trades}
    moves: list[_MemberMove] = []
    for member in living:
        declaration = declared.get(member.id)
        move = _declared_move(declaration) if declaration is not None else None
        if move is None or move not in _DEFENSIVE_MOVES or cannot_move(member):
            continue
        step = _fall_back_feet(session, member, move)
        if step <= 0:
            continue
        trade = trade_of.get(member.id)
        if trade is not None and trade.replacement_id in by_id:
            here, there = order.index(trade.member_id), order.index(trade.replacement_id)
            order[here], order[there] = order[there], order[here]
        else:
            trade = None
        advance = state.advance_feet.get(member.id, 0) - step
        moves.append(_MemberMove(member_id=member.id, move=move, advance_feet=advance, group_id=None, trade=trade))
    for member_id in order:
        member = by_id[member_id]
        declaration = declared.get(member_id)
        if declaration is None or _declared_move(declaration) != "close" or cannot_move(member):
            continue
        group = _group_by_id(session, declaration.target_group_id)
        if group is None or group.fled:
            continue
        current = state.advance_feet.get(member_id, 0)
        advance = _close_advance(session, member, group, current)
        if advance != current:
            moves.append(
                _MemberMove(member_id=member_id, move="close", advance_feet=advance, group_id=group.id, trade=None)
            )
    return moves


def _members_move(session, moves: Sequence[_MemberMove]) -> list[Event]:
    """Carry out the members' own moves that `_plan_member_moves` planned, in order, and report each one.

    Each member reaches their planned advance this round. A `MemberMovedEvent` reports each move: a close
    with the group it aims at, and a fall-back with the group nearest the member after the move (see
    `_nearest_group`). When a fall-back trades places in the marching order, the trade follows the move,
    and a `MemberWithdrewEvent` reports it.

    Returns:
        The events, in the order of the moves.
    """
    state = session.battle
    events: list[Event] = []
    for step in moves:
        _place(state, step.member_id, step.advance_feet)
        group = _group_by_id(session, step.group_id) if step.group_id is not None else None
        group = group if group is not None else _nearest_group(session, step.member_id)
        events.append(
            MemberMovedEvent(
                character_id=step.member_id,
                move=step.move,
                advance_feet=step.advance_feet,
                group_id=group.id,
                distance_feet=_signed_distance(session, step.member_id, group),
                **_group_fields(session, group, "group_"),
                **_rank_fields(session),
            )
        )
        trade = step.trade
        if trade is None:
            continue
        members = list(session.party.members)
        ids = [each.id for each in members]
        here, there = ids.index(trade.member_id), ids.index(trade.replacement_id)
        members[here], members[there] = members[there], members[here]
        session.party.members = members
        code = "battle.member.retreated" if trade.move == "retreat" else "battle.member.withdrew"
        events.append(
            MemberWithdrewEvent(
                code=code, character_id=trade.member_id, replacement_id=trade.replacement_id, **_rank_fields(session)
            )
        )
    return events


def _party_move_multiplier(session) -> int:
    """*Haste*'s movement multiplier applies only when every party member who stands is under it.

    A statue doesn't move, so it's left out, as a dead member's body is. A documented adaptation (see the
    [adaptations register](https://mmacy.github.io/osrlib-python/adaptations/)).
    """
    return _side_move_multiplier(session, _walkers(session))


def _party_attacks(
    session,
    by_member,
    *,
    missile: bool,
    slow_attacks,
    fired,
    fire_damaged,
    engaged: Collection[str],
    closing: Collection[str],
    from_hiding: Collection[str] = frozenset(),
    acted: set[str] | None = None,
) -> list[Event]:
    """Resolve the party's missile or melee attacks, and queue the slow ones for the end of the round.

    The weapon and the member's distance to the group when the step comes decide whether an attack is a
    missile or a melee attack. The exception is a member in `closing`, whose attack the pre-phase judged
    a melee attack after a close that takes them within 5' (see `_closing_melee`). Their attack stays a
    melee attack wherever they end up.

    A melee attack resolves only if the group still has a living, visible monster in its reachable rank to
    strike, and the member then stands in the group's front rank within 5' of it, as `_melee_rejection`
    judges it, or the group runs without leaving the battle and the member is in `engaged`, within 5' of
    it when the round was accepted (see `_melee_fizzle`). Otherwise the member makes no attack, and a player-visible
    `DeclarationFizzledEvent` at `battle.melee.fizzled` says why, with the group's id and the rejection
    code as its reason. That happens to a member whose group the party's missiles or spells killed earlier
    in the round, to a member whose close fell short because the group ran first, and to a member the
    pre-phase expected to step into a front rank that someone who couldn't move still holds.

    A shot, a thrown weapon, or a thrown flask resolves only if the group hasn't run out of the battle, still has a
    living, visible monster in its reachable rank, and stands within the weapon's long range (see
    `_missile_fizzle`). Otherwise the member makes no attack and spends no ammunition or flask, and a player-visible
    `DeclarationFizzledEvent` at `battle.missile.fizzled` says why, with the group's id and the rejection code as its
    reason.

    A slow attack passes these checks here and goes into `slow_attacks` with whether it's a missile attack.
    At the end of the round, a slow attack faces the same checks again where the member and the group then stand.
    An attack is slow when the weapon underneath it is, so a magic staff or an enchanted battle axe is as slow as
    the mundane one, as it is for initiative.

    A staff's charged strike (see `_strike_staff`) is a melee attack with the staff, so the melee step takes it
    with the same checks. It fizzles as a device use does, at `magic.device.fizzled` with the staff's instance id,
    so the player learns that the staff keeps its charge. Every staff is slow, so a strike that passes goes into
    `slow_attacks`, and `_resolve_strike` resolves it at the end of the round.

    An attack, a strike, or a throw ends its member's attempt to hide when it comes up here, whether it resolves or
    fizzles. A slow one ends it at the end of the round instead, when it comes up again. `from_hiding` contains the
    members whose back-stab from hiding the pre-phase accepted. Such a back-stab skips the front rank check (see
    `_melee_fizzle`) and gets the move silently roll that decides whether it's a back-stab (see `_attack_comes_up`).

    The call adds to `acted` each member whose attack or throw resolved or fizzled here. A slow attack queued for the
    end of the round hasn't come up yet, so it adds nothing.
    """
    events: list[Event] = []
    acted = acted if acted is not None else set()
    checked = 0
    for member, declaration in by_member.values():
        # A change of ranks that the previous member's attack caused comes right after that attack's events. A
        # member whose turn added no event did nothing, so there's nothing new to compare.
        if len(events) > checked:
            events.extend(_ranks_check(session))
            checked = len(events)
        # A thrown weapon is no longer wielded in the melee step. Don't read its declaration as an unarmed blow.
        if declaration.action == "attack" and member.id in acted:
            continue
        staff = _strike_staff(session, member, declaration)
        if declaration.action != "attack" and staff is None and not (declaration.action == "use_item" and missile):
            continue
        # A member frightened earlier in the round flees instead (see `_fleeing_rejection`).
        if incapacitated(member) or _by_table(session, member) or _party_members._afraid(member):
            continue
        if staff is not None and not staff.identified:
            # A held staff comes up with the slow blows, where its outcome is decided (see `_held_staff_outcome`).
            if not missile:
                slow_attacks.append((member, declaration, False))
            continue
        if declaration.action == "use_item" and staff is None:
            if member.inventory.magic_item(declaration.item_id or "") is not None:
                continue  # magic items resolve in the magic phase (see the adaptations register)
            _stop_hiding(session, member.id)
            flask = _party_members._find_item(member, declaration.item_id or "")
            thrown = _missile_fizzle(
                session,
                member.id,
                _group_by_id(session, declaration.target_group_id),
                attack=flask.template if flask is not None else None,
                item_id=declaration.item_id,
                named=bool(declaration.targets),
                creature=_declared_target(session, declaration),
            )
            events.extend(
                [thrown] if thrown is not None else _resolve_use_item(session, member, declaration, fire_damaged)
            )
            acted.add(member.id)
            continue
        group = _group_by_id(session, declaration.target_group_id)
        if group is None:
            continue
        weapon = staff or _find_wielded(session, member, declaration.weapon_id)
        is_missile = member.id not in closing and _is_missile_declaration(
            weapon, _member_distance(session, member.id, group)
        )
        if is_missile != missile:
            continue
        named = staff is None and bool(declaration.targets)
        creature = _declared_target(session, declaration) if named else None
        fizzled = (
            _missile_fizzle(
                session,
                member.id,
                group,
                attack=weapon,
                named=named,
                creature=creature,
                empty=staff is None and _out_of_ammunition(session, member, declaration, weapon, group),
            )
            if is_missile
            else _melee_fizzle(
                session,
                member.id,
                group,
                engaged,
                device_id=declaration.item_id if staff else None,
                front_rank=member.id not in from_hiding,
                named=named,
                creature=creature,
            )
        )
        if fizzled is not None:
            _stop_hiding(session, member.id)
            events.append(fizzled)
            acted.add(member.id)
            continue
        if WeaponQuality.SLOW in getattr(_declaration_facet(weapon), "qualities", ()):
            slow_attacks.append((member, declaration, is_missile))
            continue
        events.extend(_attack_comes_up(session, member, declaration, from_hiding, fired, fire_damaged))
        acted.add(member.id)
    events.extend(_ranks_check(session))
    return events


def _missile_fizzle(
    session,
    member_id: str,
    group,
    *,
    attack=None,
    item_id: str | None = None,
    named: bool = False,
    creature=None,
    empty: bool = False,
) -> DeclarationFizzledEvent | None:
    """Return the fizzle of a declared shot or throw that can't reach anyone in its group now, or None.

    The fizzle is a player-visible `DeclarationFizzledEvent` at `battle.missile.fizzled`, with the group's id and a
    reason, as a melee attack's is (see `_melee_fizzle`):

    - `battle.declaration.unknown_group` when the group ran out of the battle, the code a wand aimed at such a group
      fizzles with.
    - `battle.declaration.no_target` when the group has no living, visible monster left in its reachable rank, the
      test the pre-phase refuses a shot with.
    - `combat.attack.out_of_range` when the group now stands beyond the long range of `attack`, the weapon or the
      flask, for example because it ran from the party earlier in the round. `validate_attack` refuses a shot past
      long range with the same code before the round.
    - `battle.declaration.no_ammunition` when `empty` is true: the shot has no unit left to fire when it comes up (see
      `_shot_unit`). The session refuses a shot with nothing to fire with the same code before the round.

    With `item_id`, the declaration throws a flask of oil or holy water, and the event has the flask as `item_id`, so
    a client can tell the player that the member still has it. The member spends no ammunition and no flask. The
    call reads state and takes no draw.

    With `named`, the declaration names a creature, `creature`, in `targets`, and the group's other monsters don't
    matter. The shot fizzles with the reason `_named_fizzle_reason` gives, and the event has the creature's id as
    `target_id`.
    """
    if group is None or group.fled:
        reason = "battle.declaration.unknown_group"
    elif named and (reason := _named_fizzle_reason(session, member_id, group, creature, missile=True)) is not None:
        pass
    elif not named and not _monster_pool(session, group):
        reason = "battle.declaration.no_target"
    elif (
        attack is not None
        and _range_band_modifier(
            attack,
            AttackContext(range_scale=_range_scale(session), distance_feet=_member_distance(session, member_id, group)),
        )
        is None
    ):
        reason = "combat.attack.out_of_range"
    elif empty:
        reason = "battle.declaration.no_ammunition"
    else:
        return None
    return DeclarationFizzledEvent(
        code="battle.missile.fizzled",
        actor_id=member_id,
        item_id=item_id,
        target_id=creature.id if named and creature is not None else None,
        reason=reason,
        group_id=group.id if group is not None else None,
        **(_group_fields(session, group, "group_") if group is not None else {}),
        **_fizzled_item_names(session, member_id, item_id),
    )


def _melee_fizzle(
    session,
    member_id: str,
    group,
    engaged: Collection[str],
    *,
    device_id: str | None = None,
    front_rank: bool = True,
    named: bool = False,
    creature=None,
) -> DeclarationFizzledEvent | None:
    """Return the fizzle of a declared melee attack that can't resolve where the member stands now, or None.

    The fizzle is a player-visible `DeclarationFizzledEvent` at `battle.melee.fizzled`, with the group's id
    and a reason. With `device_id`, the attack is a staff's charged strike, and the fizzle is a device use's,
    at `magic.device.fizzled` with `device_id` as its `item_id` and the same reason. The checks come in the order
    the pre-phase makes them:

    - `battle.declaration.no_target` when the group has no living, visible monster left in its reachable
      rank, the same test the pre-phase refuses an attack with. The member gets it wherever they stand.
    - Otherwise the rejection code `_melee_rejection` gives for the battle as it stands:
      `combat.attack.out_of_reach` or `battle.declaration.not_in_front_rank`. A group that runs is the
      exception, whether it failed morale or its living members are all turned or afraid. A member in
      `engaged`, who stood within 5' of it when the round was accepted, still strikes it.
    - `combat.attack.out_of_reach` for a group that ran out of the battle, even for a member in `engaged`.
      Such a group has left the battle space, so nobody can strike it.

    A back-stab from hiding passes `front_rank=False`, which skips `battle.declaration.not_in_front_rank` as the
    pre-phase skipped it. With `named`, the attack names a creature, `creature`, in `targets`, so the group's other
    monsters don't matter, and the attack fizzles with the reason `_named_fizzle_reason` gives, with the creature's
    id as `target_id`. The call reads state and takes no draw.
    """
    named_reason = (
        _named_fizzle_reason(session, member_id, group, creature, missile=False) if named and not group.fled else None
    )
    if named_reason is not None:
        reason = named_reason
    elif not named and not _monster_pool(session, group):
        reason = "battle.declaration.no_target"
    elif group.fled:
        reason = "combat.attack.out_of_reach"
    elif _group_runs(session, group) and member_id in engaged:
        return None
    else:
        stopped = _melee_rejection(member_id, group, _placement(session), front_rank=front_rank)
        if stopped is None:
            return None
        reason = stopped.code
    if device_id is not None:
        return DeclarationFizzledEvent(
            code="magic.device.fizzled",
            actor_id=member_id,
            item_id=device_id,
            reason=reason,
            **_fizzled_item_names(session, member_id, device_id),
        )
    return DeclarationFizzledEvent(
        code="battle.melee.fizzled",
        actor_id=member_id,
        reason=reason,
        group_id=group.id,
        **_group_fields(session, group, "group_"),
        target_id=creature.id if named and creature is not None else None,
    )


def _resolve_party_attack(session, member, declaration, fired, fire_damaged) -> list[Event]:
    """Resolve a party member's attack when it comes up, once the step's checks have passed.

    That's an `attack` declaration, or a `use_item` declaration that strikes with a staff for a charge, which
    `_resolve_strike` resolves.
    """
    if declaration.action == "use_item":
        return _resolve_strike(session, member, declaration)
    state = session.battle
    group = _group_by_id(session, declaration.target_group_id)
    if group is None or group.fled:
        return []
    weapon = _find_wielded(session, member, declaration.weapon_id)
    distance = _member_distance(session, member.id, group)
    missile = _is_missile_declaration(weapon, distance)
    named = _declared_target(session, declaration) if declaration.targets else None
    if declaration.targets and _named_fizzle_reason(session, member.id, group, named, missile=missile) is not None:
        return []
    if not declaration.targets and not _monster_pool(session, group):
        return []
    body = named if named is not None and member.id not in session._struck_alive else None
    if body is not None:
        return _strike_body(
            session,
            member,
            declaration,
            weapon,
            body,
            group,
            distance_feet=distance if missile else MELEE_RANGE_FEET,
            missile=missile,
            fired=fired,
            fire_damaged=fire_damaged,
        )

    def next_target() -> tuple[Any, bool] | None:
        # The named creature while it can take the blow, as a second swing under *haste* finds it, and otherwise the
        # first living, visible monster in the reachable rank.
        target = _named_or_default(session, member.id, named, group, missile=missile)
        return None if target is None else (target, _group_runs(session, group))

    return _party_attack(
        session,
        member,
        declaration,
        weapon,
        group,
        next_target,
        distance_feet=distance if missile else MELEE_RANGE_FEET,
        missile=missile,
        situational_modifier=_gaze_stance_modifier(member, declaration),
        fired_last_round=member.id in state.fired_last_round,
        # An accepted back-stab stays one for every swing of the round, after the held turn too.
        behind_target=declaration.back_stab,
        target_unaware=declaration.back_stab,
        fired=fired,
        fire_damaged=fire_damaged,
    )


def _strike_body(
    session,
    member,
    declaration: BattleDeclaration,
    weapon,
    body,
    group,
    *,
    distance_feet: int,
    missile: bool,
    fired: list[str],
    fire_damaged: set[str],
) -> list[Event]:
    """Resolve a party member's attack at a fallen creature of `group`: each blow, then what the attack does.

    The member strikes once, or twice under *haste*, each time through `_strike_fallen`, at `distance_feet`. A shot
    with nothing left to fire isn't made. Fire or acid a blow deals marks the group in `fire_damaged`, and
    `_after_party_attack` follows the last blow, with `fired`. An abstract battle measures the distance from the ranks,
    and a tactical battle from the grid.
    """
    events: list[Event] = []
    blows: list[list[Event]] = []
    shots: list[list[Event]] = []
    swings = _haste_multiplier(session, member.id, "attacks_multiplier")
    named_stack = _named_ammunition(declaration, member)
    # Only an enchanted stack the attack names is identified by its shots (see `_after_party_attack`).
    stack = named_stack if isinstance(named_stack, MagicItemInstance) else None
    needs = missile and _needs_ammunition(session, weapon)
    context = AttackContext(range_scale=_range_scale(session), distance_feet=distance_feet)
    for _ in range(swings):
        unit = _shot_unit(session, member, declaration, weapon, context)
        if needs and unit is None:
            # A second shot under *haste* with nothing left to fire isn't made.
            break
        # A shot at a body takes no attack roll, so it doesn't identify the stack, and an unidentified stack
        # deals plain damage, as an unidentified magic weapon does (see `_strike_fallen`).
        shown = unit is not None and (not isinstance(unit, MagicItemInstance) or unit.identified)
        shot = context.model_copy(update={"ammunition": unit}) if shown else context
        blow = _strike_fallen(session, member, body, group, weapon, shot, missile=missile)
        _spend_unit(member, unit, stack, blow, shots)
        blows.append(blow)
        events.extend(blow)
        _note_fire(blow, group, fire_damaged)
        if missile and unit is None and _throw_weapon(session, member, weapon):
            break
    events.extend(
        _after_party_attack(session, member, weapon, blows, missile=missile, fired=fired, ammunition=stack, shots=shots)
    )
    return events


def _party_attack(
    session,
    member,
    declaration: BattleDeclaration,
    weapon,
    group,
    next_target: Callable[[], tuple[Any, bool] | None],
    *,
    distance_feet: int,
    missile: bool,
    situational_modifier: int,
    fired_last_round: bool,
    behind_target: bool,
    target_unaware: bool,
    fired: list[str],
    fire_damaged: set[str],
) -> list[Event]:
    """Resolve a party member's weapon attack on living creatures of `group`: each swing, then what the attack does.

    The member makes one swing, or two under *haste* (see `_haste_multiplier`). Before each swing `next_target` gives
    the creature the swing lands on and whether it's retreating, or None when nobody is left to take it, which ends
    the attack. `weapon` is what `_find_wielded` returns, and the declaration's `ammunition_id` names the stack a
    shot fires (see `_shot_unit`). The caller measures the rest from where the combatants stand and what the member
    declared: `distance_feet`, whether the attack is a missile attack, the situational modifier, whether the member
    fired a reload-quality weapon last round, and whether the attack comes from behind an unaware target. A shot with
    nothing left to fire isn't made. Each swing goes through `_party_blow`, fire or acid it deals marks the group in
    `fire_damaged` (see `_note_fire`), and `_after_party_attack` follows the last swing, with `fired`. The call
    draws each swing's rolls from the combat stream.
    """
    events: list[Event] = []
    blows: list[list[Event]] = []
    shots: list[list[Event]] = []
    named_stack = _named_ammunition(declaration, member)
    # Only an enchanted stack the attack names is identified by its shots (see `_after_party_attack`).
    stack = named_stack if isinstance(named_stack, MagicItemInstance) else None
    needs = missile and _needs_ammunition(session, weapon)
    for _ in range(_haste_multiplier(session, member.id, "attacks_multiplier")):
        chosen = next_target()
        if chosen is None:
            break
        target, retreating = chosen
        context = AttackContext(
            range_scale=_range_scale(session),
            distance_feet=distance_feet,
            situational_modifier=situational_modifier,
            fired_last_round=fired_last_round,
            defender_retreating=retreating,
            behind_target=behind_target,
            target_unaware=target_unaware,
        )
        unit = _shot_unit(session, member, declaration, weapon, context)
        if needs and unit is None:
            # A second shot under *haste* with nothing left to fire isn't made, as a second swing with no target.
            break
        if unit is not None:
            context = context.model_copy(update={"ammunition": unit})
        blow = _party_blow(session, member, target, weapon, context, missile=missile)
        _spend_unit(member, unit, stack, blow, shots)
        blows.append(blow)
        events.extend(blow)
        _note_fire(blow, group, fire_damaged)
        if missile and unit is None and _throw_weapon(session, member, weapon):
            break
    events.extend(
        _after_party_attack(session, member, weapon, blows, missile=missile, fired=fired, ammunition=stack, shots=shots)
    )
    return events


def _loaded(member, weapon, stack: ItemInstance | MagicItemInstance | None, context: AttackContext) -> bool:
    """Whether a member's next shot can fire `stack`.

    It can while the member still carries the stack, a unit is left, and the attack's weapon fires it at this
    distance, which [`validate_attack`][osrlib.core.combat.validate_attack] judges. The call reads state and takes no
    draw.
    """
    if stack is None:
        return False
    if isinstance(stack, MagicItemInstance):
        if member.inventory.magic_item(stack.instance_id) is not stack:
            return False
    elif not any(item is stack for item in member.inventory.items):
        return False
    combat_facet = getattr(weapon, "combat", None)
    attack = combat_facet if combat_facet is not None else weapon
    loaded = context.model_copy(update={"ammunition": stack})
    return not _ammunition_rejections(member, attack, loaded)


def _shot_unit(
    session, member, declaration: BattleDeclaration, weapon, context: AttackContext
) -> ItemInstance | MagicItemInstance | None:
    """The ammunition a party member's next shot fires, or None when it fires none.

    It's the stack the attack names in `ammunition_id` while `_loaded` says the shot can fire it. Otherwise, for a
    weapon that needs ammunition, it's the member's plain ammunition (see `_plain_unit`), so a named stack with no unit
    left for this shot, as under *haste* once the first shot fires its last unit, leaves a plain shot, with the same
    draws. None for a weapon that needs
    ammunition means the member has nothing left to fire. The call reads state and takes no draw.
    """
    named = _named_ammunition(declaration, member)
    if named is not None and _loaded(member, weapon, named, context):
        return named
    if weapon is None or not _needs_ammunition(session, weapon):
        return None
    plain = _plain_unit(member, weapon)
    return plain if plain is not None and _loaded(member, weapon, plain, context) else None


def _out_of_ammunition(session, member, declaration: BattleDeclaration, weapon, group) -> bool:
    """Whether a shot that comes up has nothing to fire, so it fizzles with `battle.declaration.no_ammunition`.

    It's a shot from a weapon that needs ammunition when `_shot_unit` finds no unit at the member's distance to the
    group. The call reads state and takes no draw.
    """
    if group is None or weapon is None or not _needs_ammunition(session, weapon):
        return False
    context = AttackContext(
        range_scale=_range_scale(session), distance_feet=_member_distance(session, member.id, group)
    )
    return _shot_unit(session, member, declaration, weapon, context) is None


def _throw_weapon(session, thrower, weapon) -> bool:
    """Move one thrown weapon to the field. Return whether no other copy is ready for a second throw under *haste*.

    Only a resolved missile attack that fired no ammunition comes here. A mundane weapon is a template, and the
    attack used the first matching wielded stack. Keep a magic weapon itself so identification and its ID survive.
    """
    weapon_id = weapon.instance_id if isinstance(weapon, MagicItemInstance) else weapon.id
    wielded = thrower.inventory.wielded
    index = next(i for i, item in enumerate(wielded) if _held_weapon_id(item) == weapon_id)
    held = wielded[index]
    if isinstance(held, ItemInstance) and held.quantity > 1:
        held.quantity -= 1
        thrown = ItemInstance(template=held.template)
    else:
        _party_members._remove_instance(thrower, held)
        thrown = held
    session.battle.thrown_weapons.append((thrower.id, index, thrown))
    return _find_wielded(session, thrower, weapon_id) is None


def _spend_unit(
    member,
    unit: ItemInstance | MagicItemInstance | None,
    stack: MagicItemInstance | None,
    blow: list[Event],
    shots: list[list[Event]],
) -> None:
    """Take one unit off the stack a shot fired, hit or miss.

    A plain stack whose last unit was fired leaves the member's inventory at once. An enchanted stack keeps its last
    unit's place until `_after_party_attack` identifies it and drops it. The shot's events are kept for that
    identification when the unit came from `stack`, the enchanted stack the attack names.
    """
    if unit is None:
        return
    if isinstance(unit, MagicItemInstance):
        unit.quantity -= 1
        if unit is stack:
            shots.append(blow)
        return
    if unit.quantity > 1:
        unit.quantity -= 1
    else:
        _party_members._remove_instance(member, unit)


def _party_blow(session, member, target, weapon, context: AttackContext, *, missile: bool) -> list[Event]:
    """Resolve one attack roll of a party member's weapon attack, with what the hit does beyond damage.

    `weapon` is what `_find_wielded` returns: a mundane weapon or gear template, a magic instance, or None for
    unarmed. A gear item attacks with its `combat` facet. A target under *mirror image* loses one image instead, with
    no attack roll, as the Mirror Image page's "Attacks on the caster: Destroy one of the mirror images (even if the
    attack misses)" says. A hit with a magic weapon applies its on-hit drain (see `_on_hit_drain`).

    A melee attack on a monster or an NPC adventurer engages it, which breaks the *protection from evil* ban against
    it, and breaks the party's wards that name it. `_resolve_party_attack` calls this for each swing and
    `_confused_party_overrides` for a confused member's blow. Call `_after_party_attack` once the attack's swings are
    done.
    """
    if session.ledger.active_on(target.id, "mirror_image"):
        return pop_mirror_image(
            session.ledger, target.id, registry=session.registry(), clock=session.clock, attacker_id=member.id
        )
    combat_facet = getattr(weapon, "combat", None)
    context = _flame_context(session, weapon, context)
    result = resolve_attack(
        member,
        target,
        combat_facet if combat_facet is not None else weapon,
        context=context,
        ruleset=session.ruleset,
        stream=session.streams.get(COMBAT_STREAM),
        clock=session.clock,
        source=_blow_source(session, member, weapon, context),
    )
    events = list(result.events)
    if isinstance(weapon, MagicItemInstance) and result.attack_roll.hit and not result.absorbed:
        events.extend(_on_hit_drain(session, weapon, target))
    if not missile and target.id not in {other.id for other in session.party.members}:
        # Engaging in melee breaks the *protection from evil* ban against the
        # creature actually fought (a RAW clause, and the modifiers persist).
        engagements = session.battle.melee_engagements.setdefault(member.id, [])
        if target.id not in engagements:
            engagements.append(target.id)
        # Attacking a warded monster in melee breaks the whole circle (RAW).
        events.extend(_break_party_wards(session, target))
    return events


def _blow_source(session, member, weapon, context: AttackContext) -> DamageSource:
    """The damage source of a blow with `weapon` by a member or an NPC adventurer, at a living creature or a body.

    A gear item swung as an improvised weapon deals its damage as `damage_source_for` gives it for the item, except a
    torch that isn't burning. The SRD's torch is a melee weapon ("Torch ... 1d4 ... Melee") that, "When lit, casts
    light", and the yellow mould's page says "a burning torch does 1d4 damage" against a creature that only fire
    harms. A lit torch is a light effect on its bearer, because lighting one uses up a torch from the stack, so the
    blow is fire while a torch burns on the attacker (see `_find_wielded`), and plain damage from the torch's
    `combat` facet otherwise. An NPC adventurer never lights a torch, so its torch blow is plain. Every other weapon
    deals what `damage_source_for` gives it. The call reads state and takes no draw.
    """
    if isinstance(weapon, GearTemplate) and weapon.id == "torch" and not _light._burning_torches(session, member.id):
        return damage_source_for(member, weapon.combat, context)
    return damage_source_for(member, weapon, context)


def _flame_context(session, weapon, context: AttackContext) -> AttackContext:
    """`context` with `lit` set when `weapon` is a magic weapon whose commanded flame burns, such as the flaming sword.

    The flaming sword's page says "Bursts into flames, on command. When flaming: ... Inflicts fire damage ... Grants
    an attack bonus", so while its light burns, `damage_source_for` gives its damage the fire element and the attack
    roll takes its `while_lit` versus clauses. The light sword's effect has no element and no such clauses, so its
    light changes nothing in its blows. The call reads state and takes no draw.
    """
    if isinstance(weapon, MagicItemInstance):
        from osrlib.crawl import _magic_items

        if _magic_items._sword_burns(session, weapon):
            return context.model_copy(update={"lit": True})
    return context


def _after_party_attack(
    session,
    member,
    weapon,
    blows: list[list[Event]],
    *,
    missile: bool,
    fired: list[str] | None = None,
    ammunition: MagicItemInstance | None = None,
    shots: Sequence[list[Event]] = (),
) -> list[Event]:
    """What a party member's weapon attack does once its swings are done.

    `blows` contains the events of each swing, as `_party_blow` returned them. The first attack roll with an
    enchanted weapon identifies it and reveals a curse, which sticks (see the adaptations register), so a weapon whose
    every swing only destroyed a mirror image stays unidentified. The enchanted ammunition the attack named is
    identified the same way by the first attack roll of a shot that fired it, whose events are in `shots`. A stack
    whose last unit the attack fired leaves the member's inventory, after it's identified. A shot with a
    reload-quality weapon joins `fired`.
    The attack ends the member's invisibility, as the Invisibility page says: "If the subject attacks or casts a
    spell, the invisibility is broken".
    """
    events: list[Event] = []
    rolled = any(isinstance(event, AttackRolledEvent) for blow in blows for event in blow)
    if isinstance(weapon, MagicItemInstance) and rolled:
        from osrlib.crawl import _magic_items

        events.extend(_magic_items._identify_item_events(session, member, weapon))
    if ammunition is not None and any(isinstance(event, AttackRolledEvent) for shot in shots for event in shot):
        from osrlib.crawl import _magic_items

        events.extend(_magic_items._identify_item_events(session, member, ammunition))
    _drop_spent(member, ammunition)
    if missile and weapon is not None and fired is not None:
        facet = _declaration_facet(weapon)
        if WeaponQuality.RELOAD in getattr(facet, "qualities", ()):
            fired.append(member.id)
    events.extend(_break_invisibility(session, member))
    return events


def _on_hit_drain(session, weapon: MagicItemInstance, target) -> list[Event]:
    """The energy-drain sword's on-hit drain: automatic on every hit.

    The sword has 1d4+4 drains in total, rolled when it is generated, and once those
    are spent it is a plain +1. The lost-die rolls come from the advancement stream,
    because a drain reverses advancement. The sword's entry in the OSE SRD
    sets XP to the lowest amount for the new level (`level_minimum`), where the
    wight's entry sets it halfway.
    """
    template = magic_item_template(weapon)
    if template.effect is None or template.effect.kind != "on_hit_drain":
        return []
    remaining = _drains_remaining(weapon)
    if remaining <= 0:
        return []
    weapon.state = {**weapon.state, "drains_remaining": remaining - 1}
    from osrlib.core.character import ADVANCEMENT_STREAM

    stream = session.streams.get(ADVANCEMENT_STREAM)
    levels = _int_param(template.effect.params, "levels", 1)
    if isinstance(target, MonsterInstance):
        from osrlib.core.combat import drain_monster_hd

        return drain_monster_hd(target, levels=levels, stream=stream)
    from osrlib.core.classes import drain_levels

    xp_policy = str(template.effect.params.get("xp_policy", "level_minimum"))
    return _spells._drain_character(
        session,
        target,
        lambda spells: (
            drain_levels(
                target, target.definition, levels=levels, xp_policy=xp_policy, stream=stream, spell_catalog=spells
            ).events
        ),
    )


def _party_wards(session) -> list:
    """Every live party-wide protection ward, in marching-then-attachment order."""
    return [
        effect
        for member in session.party.living_members()
        for effect in session.ledger.active_on(member.id, "protection_ward")
    ]


def _ward_bars_monster(session, monster) -> bool:
    """Whether a protection-scroll ward bars a monster from initiating melee.

    A ward bars matching monsters up to its rolled per-HD-band count (the 1-3,
    4-5, and 6+ HD bands), counted among the encounter's matching monsters in the encounter's order: its groups
    in order, and each group's monsters in order (see `_encounter_monsters`). A monster's band follows the Hit Dice
    it has left, so a drained monster counts in a lower band. The scroll of protection from elementals bars every
    elemental it matches, with no count.
    """
    wards = _party_wards(session)
    if not wards:
        return False
    for ward in wards:
        params = ward.definition.params
        if not _ward_matches(monster, params):
            continue
        if _flag_param(params, "all_affected"):
            return True
        band_key = _hd_band(monster)
        count = _whole_number_param(params, band_key)
        if count <= 0:
            continue
        matching_ids = [
            candidate.id
            for candidate in _encounter_monsters(session)
            if _ward_matches(candidate, params) and _hd_band(candidate) == band_key
        ]
        if monster.id in matching_ids[:count]:
            return True
    return False


def _ward_matches(creature, params) -> bool:
    """Whether a protection ward names the creature, by its template id or by one of its categories.

    An NPC adventurer has no template, and its one category is `person` (see `_categories`), so the wards of
    osrlib's scrolls never bar one.
    """
    template_id = getattr(getattr(creature, "template", None), "id", None)
    return template_id in _names_param(params, "bars_template_ids") or bool(
        set(_categories(creature)) & set(_names_param(params, "bars_categories"))
    )


def _categories(creature) -> tuple[str, ...]:
    """The creature's categories, as a ward and *protection from evil* read them. An NPC adventurer is a person."""
    from osrlib.crawl.encounter import _member_kind

    return _member_kind(creature)[1]


def _hd_band(creature) -> str:
    """The scroll's Hit Dice band the creature counts in. A character counts their level as their Hit Dice."""
    hd = creature.hit_dice_count if isinstance(creature, MonsterInstance) else creature.level
    low, middle, high = _WARD_BANDS
    return low if hd <= 3 else (middle if hd <= 5 else high)


def _encounter_monsters(session) -> list[MonsterInstance]:
    """The encounter's monsters, not its NPC adventurers, in the encounter's order: groups in order, then monsters."""
    if session.encounter is None:
        return []
    return [
        session.monsters[monster_id]
        for group in session.encounter.groups
        for monster_id in group.monster_ids
        if monster_id in session.monsters
    ]


def _break_party_wards(session, target) -> list[Event]:
    """Melee against a warded monster breaks the circle, and the ward releases."""
    events: list[Event] = []
    for ward in _party_wards(session):
        if _ward_matches(target, ward.definition.params):
            events.extend(session.ledger.release(ward.effect_id, session.registry()))
    return events


def _resolve_use_item(session, member, declaration, fire_damaged) -> list[Event]:
    """Resolve a thrown flask of holy water or oil at the first visible monster in the group's reachable rank.

    The flask leaves the member's pack when the throw comes up. A throw at a target under *mirror image* destroys one
    image with no attack roll, as every attack on that target does. The flask then hits nothing, so it deals no damage
    on the throw and none at the next round, because the second damage follows only a hit that deals damage. The
    throw ends the member's invisibility either way.
    """
    group = _group_by_id(session, declaration.target_group_id)
    if group is None or group.fled:
        return []
    named = _declared_target(session, declaration) if declaration.targets else None
    if declaration.targets and _named_fizzle_reason(session, member.id, group, named, missile=True) is not None:
        return []
    pool = _monster_pool(session, group)
    if not declaration.targets and not pool:
        return []
    body = named if named is not None and member.id not in session._struck_alive else None
    # One lookup removes the flask and returns it: the instance the attack
    # resolves from is the instance that left the pack.
    instance = _party_members._consume_item(member, declaration.item_id)
    if not isinstance(instance, ItemInstance) or not isinstance(instance.template, GearTemplate):
        # Unreachable: the declaration validator proved the item is splash gear
        # (holy water, a flask of burning oil) before the round ran.
        return []
    template = instance.template
    if body is not None:
        events = _throw_at_fallen(session, member, body, group, template)
        _note_fire(events, group, fire_damaged)
        events.extend(_break_invisibility(session, member))
        return events
    target = _named_or_default(session, member.id, named, group, missile=True)
    if target is None:
        return []
    return _throw_flask(
        session, member, declaration, template, target, group, _member_distance(session, member.id, group), fire_damaged
    )


def _throw_flask(
    session, member, declaration, template: GearTemplate, target, group, distance_feet: int, fire_damaged
) -> list[Event]:
    """Resolve a thrown flask's attack on a living creature `distance_feet` away, once it has left the member's pack.

    A throw at a target under *mirror image* destroys one image with no attack roll, as every attack on that target
    does. The flask then hits nothing, so it deals no damage on the throw and none at the next round. The throw ends
    the member's invisibility either way. A throw in an abstract battle and one in a tactical battle both come here.
    """
    if session.ledger.active_on(target.id, "mirror_image"):
        # The throw destroys an image with no roll. Nothing is hit, so the flask deals no damage in either round.
        events = pop_mirror_image(
            session.ledger, target.id, registry=session.registry(), clock=session.clock, attacker_id=member.id
        )
        events.extend(_break_invisibility(session, member))
        return events
    context = AttackContext(
        range_scale=_range_scale(session),
        distance_feet=distance_feet,
        situational_modifier=_gaze_stance_modifier(member, declaration),
        lit=True,
        defender_retreating=_group_runs(session, group),
    )
    result = resolve_splash_attack(
        member,
        target,
        template,
        context=context,
        ruleset=session.ruleset,
        stream=session.streams.get(COMBAT_STREAM),
        ledger=session.ledger,
        clock=session.clock,
        allocator=session.allocator,
        registry=session.registry(),
    )
    _note_fire(result.events, group, fire_damaged)
    events = list(result.events)
    events.extend(_break_invisibility(session, member))
    return events


def _throw_at_fallen(
    session, member, body, group, template: GearTemplate, *, distance_feet: int | None = None
) -> list[Event]:
    """Resolve a flask thrown at a fallen creature: no attack roll, the first damage, and the second a round later.

    The flask lands without a roll, as any blow at a body does (see `_strike_fallen`). On damage, the douse that deals
    the second round of damage attaches, as it does on any hit that deals damage. Its second die lands at the end of
    the next round only when it still counts against the body, a regenerating creature's that the element harms for
    good, such as a troll's under burning oil. An ordinary corpse takes no second die. `distance_feet` is the
    distance a tactical battle measured on the grid, or `None` to measure it from the ranks.
    """
    distance = _member_distance(session, member.id, group) if distance_feet is None else distance_feet
    context = AttackContext(range_scale=_range_scale(session), distance_feet=distance, lit=True)
    names = _item_name_fields([template])
    events: list[Event] = [
        FallenStruckEvent(
            character_id=member.id,
            target_id=body.id,
            group_id=group.id,
            **_group_fields(session, group, "group_"),
            item_id=template.id,
            missile=True,
            item_names=names["item_names"],
            item_names_plural=names["item_names_plural"],
        )
    ]
    dealt = _fallen_damage(session, member, body, template, context)
    events.extend(dealt)
    if any(event.code == "combat.damage.dealt" for event in dealt):
        _, attached = session.ledger.attach(
            splash_douse_definition(template, damage_source_for(member, template, context)),
            body.id,
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
        )
        events.extend(attached)
    return events


def _note_fire(events, group, fire_damaged) -> None:
    """Add `group` to `fire_damaged` when `events` hold fire or acid damage dealt to one of its creatures.

    The OSE SRD's troll says "Fear of fire: Morale 8 when attacked with fire or acid", so `_group_morale` reads the
    set for a fear of fire, and acid counts as fire does. The call reads the events and takes no draw.
    """
    from osrlib.core.events import DamageDealtEvent

    member_ids = set(group.monster_ids)
    for event in events:
        if (
            isinstance(event, DamageDealtEvent)
            and ("fire" in event.keys or "acid" in event.keys)
            and event.target_id in member_ids
        ):
            fire_damaged.add(group.id)


def _end_attacker_invisibility(session, attacker, events: Sequence[Event]) -> list[Event]:
    """End a monster's or an NPC adventurer's invisibility once its attack action has resolved, when it attacked.

    `events` are the action's events. The attacker attacked when one of its attacks was rolled, or popped a mirror
    image, so every swing, routine, or shot of the action is made unseen, a hasted creature's second included, and a
    kill on the first attack still ends it. An action that made no attack, such as a routine with no missile left,
    leaves it unseen. The Invisibility page says "If the subject attacks or casts a spell, the invisibility is
    broken", and a member's ends after the attack declaration has resolved too (see `_after_party_attack`).
    """
    attacked = any(
        isinstance(event, (AttackRolledEvent, MirrorImageDestroyedEvent))
        and getattr(event, "attacker_id", None) == attacker.id
        for event in events
    )
    return _break_invisibility(session, attacker) if attacked else []


def _break_invisibility(session, member) -> list[Event]:
    """End the creature's *invisibility*, a spell's, a potion's, or a ring's, as its attack or cast does.

    It releases each effect of the kind `invisibility` on the creature, a member, a monster, or an NPC adventurer.
    A creature that is invisible by nature has no such effect, so it stays unseen. The call takes no draw.
    """
    events: list[Event] = []
    for effect in list(session.ledger.active_on(member.id, "invisibility")):
        events.extend(session.ledger.release(effect.effect_id, session.registry()))
    return events


def _hides(session, by_member) -> list[Event]:
    """Resolve the round's `hide` declarations, at the end of the party's movement step, in marching order.

    A member who can't act or is confused when the step comes doesn't hide, and the session draws nothing for them.
    For each other member, the session rolls hide in shadows on the combat stream and records the result in
    `BattleState.hiding`, which replaces any attempt the member already had. The players see a `HideAttemptedEvent`,
    which doesn't say how the roll went. A `DetectionRolledEvent` of kind `"hide_in_shadows"` follows it and
    reports the roll to the referee.

    Returns:
        The events, two for each member who hides.
    """
    state = session.battle
    declared = {member.id: declaration for member, declaration in by_member.values()}
    events: list[Event] = []
    for member in session.party.living_members():
        declaration = declared.get(member.id)
        if declaration is None or declaration.action != "hide":
            continue
        if incapacitated(member) or _by_table(session, member):
            continue
        check = thief_skill_check(
            member, member.definition, "hide_in_shadows", stream=session.streams.get(COMBAT_STREAM)
        )
        state.hiding[member.id] = check.passed
        events.append(HideAttemptedEvent(character_id=member.id))
        events.append(
            DetectionRolledEvent(
                character_id=member.id,
                kind="hide_in_shadows",
                chance=check.chance,
                roll=check.roll,
                passed=check.passed,
            )
        )
    return events


def _stop_hiding(session, member_id: str) -> None:
    """End the member's attempt to hide, if they have one. The call takes no draw and emits no event."""
    session.battle.hiding.pop(member_id, None)


def _note_damage(session, events: Iterable[Event]) -> None:
    """End the attempt of each hiding member whom one of `events` deals damage to.

    Pass only events that came after the round's hides, so damage a member took before they hid doesn't end the
    attempt. A `DamageDealtEvent` with an `amount` of 0 doesn't count. The call takes no draw.
    """
    hiding = session.battle.hiding
    if not hiding:
        return
    for event in events:
        if isinstance(event, DamageDealtEvent) and event.amount > 0:
            hiding.pop(event.target_id, None)


def _back_stab_from_hiding(session, member, declaration: BattleDeclaration) -> tuple[BattleDeclaration, list[Event]]:
    """Decide, as a back-stab from hiding comes up, whether it's a back-stab, and end the member's attempt.

    A member who is still hiding rolls move silently on the combat stream, before the attack's first roll. The session
    makes the roll whatever the hide in shadows roll was and whichever way the ruleset is set, so both settings draw
    the same, and the referee sees it in a `DetectionRolledEvent` of kind `"move_silently"`. With the ruleset's
    `back_stab_needs_both_skills` flag on, the attack is a back-stab when both rolls passed. With it off, either roll
    is enough. A member whose attempt ended before the attack came up makes no roll, and the attack is ordinary.

    Returns:
        The declaration with `back_stab` set to the outcome, and the roll's event when there was a roll.
    """
    unseen = session.battle.hiding.pop(member.id, None)
    if unseen is None:
        return declaration.model_copy(update={"back_stab": False}), []
    check = thief_skill_check(member, member.definition, "move_silently", stream=session.streams.get(COMBAT_STREAM))
    rolled = DetectionRolledEvent(
        character_id=member.id, kind="move_silently", chance=check.chance, roll=check.roll, passed=check.passed
    )
    if session.ruleset.back_stab_needs_both_skills:
        stab = unseen and check.passed
    else:
        stab = unseen or check.passed
    return declaration.model_copy(update={"back_stab": stab}), [rolled]


def _attack_comes_up(
    session, member, declaration: BattleDeclaration, from_hiding: Collection[str], fired, fire_damaged
) -> list[Event]:
    """Resolve a party member's attack, or a staff's strike, that has passed its step's checks.

    The attack ends the member's attempt to hide. A back-stab from hiding, by a member in `from_hiding`, first gets
    the move silently roll that decides whether it's a back-stab (see `_back_stab_from_hiding`).
    """
    events: list[Event] = []
    if member.id in from_hiding:
        declaration, rolled = _back_stab_from_hiding(session, member, declaration)
        events.extend(rolled)
    _stop_hiding(session, member.id)
    events.extend(_resolve_party_attack(session, member, declaration, fired, fire_damaged))
    return events


def _fizzle_event(caster_id: str, spell_id: str, *, reversed: bool, reason: str) -> SpellDisruptedEvent:
    """Report a declaration the magic phase's re-check refused, at `magic.cast.fizzled`.

    `reason` is the first rejection code the re-check produced, which a front end reads to learn why the
    spell failed. A refused declaration never raises out of the round, so this event is its only result.
    """
    return SpellDisruptedEvent(
        code="magic.cast.fizzled", caster_id=caster_id, spell_id=spell_id, reversed=reversed, reason=reason
    )


def _disrupted_cast(member, spell_id: str, *, reversed: bool) -> list[Event]:
    """Report a declared cast that the round disrupted, and take the memorized copy when the caster still has it.

    The hit that disrupted the cast can also have taken the copy. An energy drain, such as a wight's, lowers the
    caster's level, and the caster forgets the spells the new level can't hold, which can include the one they
    declared. [`disrupt_casting`][osrlib.core.spells.disrupt_casting] raises for a caster with no copy of the spell,
    so a caster who has already lost it gets the same `magic.cast.disrupted` event and loses nothing more.
    """
    if any(copy.spell_id == spell_id for copy in member.memorized_spells):
        return disrupt_casting(member, spell_id, reversed=reversed)
    return [SpellDisruptedEvent(caster_id=member.id, spell_id=spell_id, reversed=reversed)]


def _fizzle_cast(session, member, spell_id: str, *, reversed: bool, reason: str, state) -> list[Event]:
    """Lose a declared cast the magic phase's re-check refused, the way a disruption loses it.

    The caster gives up the memorized copy through
    [`disrupt_casting`][osrlib.core.spells.disrupt_casting], so the declared form is what goes, and
    concentration releases as it does on any other action. A caster with no copy left to give up still
    gets the event and loses nothing more. That way, a cast whose copy an earlier phase already took,
    like an energy drain, doesn't raise here.
    """
    if any(copy.spell_id == spell_id for copy in member.memorized_spells):
        disrupt_casting(member, spell_id, reversed=reversed)
    events: list[Event] = [_fizzle_event(member.id, spell_id, reversed=reversed, reason=reason)]
    events.extend(_release_concentration(session, member.id, state))
    return events


def _party_magic(session, by_member, pending_casters, disrupted, acted, state, fire_damaged) -> list[Event]:
    """Resolve the party's magic phase: item uses, hand-overs, turning, and casts, in the order they were declared.

    Every cast, scroll read, and device use of the phase passes through here, so the phase adds to `fire_damaged`
    each group whose creature its fire or acid damaged (see `_note_fire`), as a burning blow or a thrown flask does.
    A *fire ball* at a group of trolls, from memory, a scroll, or a wand, sets off their fear of fire that round.

    A caster the round already disrupted reports `magic.cast.disrupted` and takes no further part. That
    check comes before the re-check below, so a caster who was both hit and silenced reports the
    disruption the players saw.

    A cast, a scroll read (see `_resolve_magic_item_use` and `_resolve_scroll_cast`), a device use (a wand, staff,
    or rod), and a turning are each checked again just before they resolve, with the checks they passed at the top
    of the round. One that now fails fizzles instead of resolving. The re-check takes no draw, so a declaration that
    passes it resolves with the same draws as before. A potion and a `give_item` are checked again too,
    where the members stand now. One that fails doesn't happen, and the item stays where it was. A `ready_item` is
    checked again too, and one that fails doesn't happen (see `_resolve_readying`).

    - A fizzled cast or read of an identified spell scroll reports a `SpellDisruptedEvent` at `magic.cast.fizzled`.
      The caster loses the memorized copy, or the scroll loses its spell, as with a disruption.
    - A fizzled read of any other scroll, an unidentified one or one without spells, reports a
      `DeclarationFizzledEvent` at `items.scroll.fizzled`, with the scroll as `item_id`. The reader never reads it, so
      nothing is spent or identified (see `_resolve_magic_item_use`).
    - A fizzled device use reports a `DeclarationFizzledEvent` at `magic.device.fizzled`, with the
      instance id as `item_id`. The device spends no charge, isn't identified, emits no
      `items.device.activated`, and breaks no invisibility.
    - A fizzled turning reports a `DeclarationFizzledEvent` at `magic.turning.fizzled`, with no
      `item_id`. It costs nothing and makes no random roll.
    - A potion given to another member that fizzles reports a `DeclarationFizzledEvent` at
      `magic.potion.fizzled`, and a fizzled `give_item` reports one at `battle.give.fizzled`. Each has the item
      as `item_id` and the member it was for as `target_id` (see `_resolve_magic_item_use` and
      `_resolve_hand_over`). Neither costs more than a hold.
    - A fizzled `ready_item` reports a `DeclarationFizzledEvent` at `battle.ready.fizzled`, with the item as `item_id`.
      It costs no more than a hold.

    Each fizzle event's `reason` is the first rejection code of the re-check. A fizzled device use or
    turning still releases the actor's concentration, as every declaration other than a cast or a hold
    does.

    A turning reaches only `_turning_candidates`, so a dead monster, or one in a fled group, never
    appears in the event's `types`. When the phases before it leave no candidate, the turning fizzles
    with `battle.declaration.no_target`.

    A staff's strike for a charge doesn't resolve here, because it's a blow with a slow weapon (see
    `_resolve_strike`).

    Each declaration that comes up here ends its member's attempt to hide, whether it resolves, fizzles, or is
    disrupted.
    """
    events: list[Event] = []
    checked = 0
    for member, declaration in by_member.values():
        # A change of ranks that the previous member's magic caused comes right after that magic's events.
        if len(events) > checked:
            events.extend(_ranks_check(session))
            checked = len(events)
        if declaration.action not in ("cast", "turn_undead", "use_item", "give_item", "wake", "ready_item"):
            continue
        events.extend(_member_magic(session, member, declaration, _placement(session), disrupted, acted, state))
    events.extend(_ranks_check(session))
    # Any declaration other than a cast or a hold releases the actor's concentration.
    # That includes a turning, even one that didn't resolve (see the adaptations register).
    for member, declaration in by_member.values():
        if declaration.action not in ("cast", "hold"):
            events.extend(_release_concentration(session, member.id, state))
    for group in session.encounter.groups:
        _note_fire(events, group, fire_damaged)
    return events


def _member_magic(session, member, declaration, placement: _Geometry, disrupted, acted, state) -> list[Event]:
    """Resolve one member's magic-phase declaration: a hand-over, a wake, a readying, an item use, a turning, or a cast.

    `_party_magic` calls this for each such declaration in the order they were declared, and its docstring gives the
    rules. `placement` is where the members stand as the declaration comes up, which a cast's targets and the
    distance its range is checked against are measured in (see `_cast_targets`), and so are the re-checks, a
    turning's reach, an item's targets and area, and a hand-over's or a wake's reach. A member who is caught by an
    earlier *confusion* saves first, and a member who can't act, acts by the behaviour table, or is afraid does
    nothing. A disrupted caster is one in `disrupted`. Each member who acts joins `acted`, and `state` is the
    battle's state, for concentration.

    Returns:
        The declaration's events.
    """
    events: list[Event] = []
    # A member an earlier member's *confusion* caught in this step hasn't acted yet, so they save now.
    events.extend(_late_confusion_saves(session, [member]))
    # A member frightened earlier in the round flees instead (see `_fleeing_rejection`).
    if incapacitated(member) or _by_table(session, member) or _party_members._afraid(member):
        return events
    if declaration.action == "give_item":
        _stop_hiding(session, member.id)
        events.extend(_resolve_hand_over(session, member, declaration, placement))
        acted.add(member.id)
        return events
    if declaration.action == "wake":
        _stop_hiding(session, member.id)
        events.extend(_resolve_wake(session, member, declaration, placement))
        acted.add(member.id)
        return events
    if declaration.action == "ready_item":
        _stop_hiding(session, member.id)
        events.extend(_resolve_readying(session, member, declaration))
        acted.add(member.id)
        return events
    if declaration.action == "use_item":
        if member.inventory.magic_item(declaration.item_id or "") is None:
            return events  # thrown splash gear resolved in the missile phase
        held = member.id in session._held_staff_uses
        if held and _held_staff_works_now(
            session, member, declaration, member.inventory.magic_item(declaration.item_id)
        ):
            # A held staff of a kind that doesn't strike resolves here when its use works (see `_strike_staff`).
            session._held_staff_uses.discard(member.id)
        elif _strike_staff(session, member, declaration) is not None:
            return events  # a staff's charged strike is a blow with a slow weapon (see `_resolve_strike`)
        _stop_hiding(session, member.id)
        instance = member.inventory.magic_item(declaration.item_id)
        category = magic_item_template(instance).category
        if category in (MagicItemCategory.ROD, MagicItemCategory.STAFF, MagicItemCategory.WAND):
            # Check the device use again, as a cast is checked below. A refused use never happened,
            # so it spends no charge, identifies nothing, and breaks no invisibility.
            recheck = _validate_declaration(session, declaration, member, placement=placement)
            if recheck:
                events.append(
                    DeclarationFizzledEvent(
                        code="magic.device.fizzled",
                        actor_id=member.id,
                        item_id=declaration.item_id,
                        reason=recheck[0].code,
                        **_fizzled_item_names(session, member.id, declaration.item_id),
                    )
                )
                acted.add(member.id)
                return events
        used = _resolve_magic_item_use(session, member, declaration, state, placement)
        events.extend(used)
        # A wand of fear or a scroll of *cause fear* can frighten some of a group, and they run at once.
        events.extend(_split_off_shaken(session))
        # An attack or a cast ends invisibility, and an item use counts as one when it puts a power of the item to
        # work (see `_magic_items._use_ends_invisibility`).
        from osrlib.crawl import _magic_items

        if _magic_items._use_ends_invisibility(magic_item_template(instance), used):
            events.extend(_break_invisibility(session, member))
        acted.add(member.id)
        return events
    _stop_hiding(session, member.id)  # a turning or a cast comes up here, whatever becomes of it
    if declaration.action == "turn_undead":
        # Turning resolves in the magic phase, but a hit can't disrupt it, because it's
        # a class ability, not a spell (see the adaptations register). It's still checked
        # again, and a refused turning fizzles before it draws or costs anything.
        recheck = _validate_declaration(session, declaration, member, placement=placement)
        if recheck:
            events.append(
                DeclarationFizzledEvent(code="magic.turning.fizzled", actor_id=member.id, reason=recheck[0].code)
            )
            events.extend(_release_concentration(session, member.id, state))
            acted.add(member.id)
            return events
        from osrlib.crawl.encounter import _shown_families, _with_turning_groups

        candidates = _turning_candidates(session, placement, member.id)
        families = _shown_families(session)
        result = turn_undead(
            member,
            member.definition,
            candidates,
            ledger=session.ledger,
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
            stream=session.streams.get(MAGIC_STREAM),
        )
        events.extend(_with_turning_groups(session, list(result.events), candidates, families))
        events.extend(_split_off_shaken(session))
        events.extend(_break_invisibility(session, member))
        events.extend(_release_concentration(session, member.id, state))
        acted.add(member.id)
        return events
    if member.id in disrupted:
        events.extend(_disrupted_cast(member, declaration.spell_id, reversed=declaration.reversed))
        events.extend(_release_concentration(session, member.id, state))
        acted.add(member.id)
        return events
    # The declaration is judged again, with the checks it passed at the top of the
    # round, because the phases before this one can change what those checks read
    # (see the adaptations register). Nothing is spent and nothing is drawn first.
    recheck = _validate_declaration(session, declaration, member, placement=placement)
    if recheck:
        events.extend(
            _fizzle_cast(
                session,
                member,
                declaration.spell_id,
                reversed=declaration.reversed,
                reason=recheck[0].code,
                state=state,
            )
        )
        acted.add(member.id)
        return events
    spell = session._all_spells.get(declaration.spell_id)
    targets, distance, _ = _cast_targets(session, declaration, spell, placement)
    from osrlib.core.spells import caster_profile

    profile = caster_profile(member.definition)
    if profile is None:
        return events  # declaration validation already rejected the non-caster
    result = cast_spell(
        member,
        spell,
        declaration.spell_mode,
        profile=profile,
        reversed=declaration.reversed,
        targets=targets,
        context=_spells._cast_context(
            session,
            targets,
            in_combat=True,
            distance_feet=distance,
            target_retreating=_cast_target_runs(session, targets),
        ),
        ledger=session.ledger,
        clock=session.clock,
        allocator=session.allocator,
        registry=session.registry(),
        ruleset=session.ruleset,
        stream=session.streams.get(MAGIC_STREAM),
        effects_stream=session.streams.get(EFFECTS_STREAM),
    )
    events.extend(_spells._kernel_events(session, spell, result, targets))
    # What the session adds to a cast, as on every other path a cast takes. The stationary
    # *silence* form anchors in battle too: the battle's location is the party's position
    # (see the adaptations register).
    events.extend(_spells._cast_outcomes(session, spell, result, targets))
    # A *cause fear* can frighten one member of a group, and it runs at once.
    events.extend(_split_off_shaken(session))
    events.extend(_track_concentration(session, member.id, spell, result, state))
    acted.add(member.id)
    return events


def _track_concentration(session, caster_id: str, spell, result, state) -> list[Event]:
    """Make a concentration spell the caster's only maintained one, and return the release events.

    A caster maintains one concentration spell at a time. Casting one ends the spell the caster
    already maintains, even when the new spell attaches no effect. A spell that needs no
    concentration leaves the maintained one alone.
    """
    if spell.duration_spec.kind != "concentration":
        return []
    from osrlib.core.events import EffectAttachedEvent

    events = _release_concentration(session, caster_id, state)
    effect_ids = [event.effect_id for event in result.events if isinstance(event, EffectAttachedEvent)]
    if effect_ids:
        state.concentration[caster_id] = effect_ids
    return events


def _release_concentration(session, caster_id: str, state) -> list[Event]:
    events: list[Event] = []
    for effect_id in state.concentration.pop(caster_id, []):
        if any(effect.effect_id == effect_id for effect in session.ledger.effects):
            events.extend(session.ledger.release(effect_id, session.registry()))
    return events


def _confused_party_overrides(session, by_member, fire_damaged, *, acted: Collection[str] = frozenset()) -> list[Event]:
    """A confused party member's declaration is overridden by the behavior roll.

    This mirrors the monster override. The save for the round, for anyone above 2 HD, came at the round's
    start (see `_confusion_saves`), or before the member acted when the confusion took hold during the round (see
    `_late_confusion_saves`), and a member who made it acted on their declaration, so they're skipped here. A member
    in `acted`, whose declaration resolved this round before the confusion took hold, has had their action and makes
    no roll either. For a member who acts by the table (see `_by_table`),
    `attack_caster_group` sends the member at the nearest monster group's front
    rank, picked uniformly on the combat stream, when the member could strike that group
    hand to hand as `_melee_rejection` judges it: within 5' of it and in its front rank.
    `attack_own_group` sends them at a fellow party member they can see, and `no_action`
    leaves them babbling. A member whose state refuses an attack (see `_cannot_attack`)
    makes neither attack.

    Either attack is one melee attack at 5' with the weapon `_default_weapon_id` chooses for 5', or unarmed when the
    member wields no melee weapon. It resolves through `_party_blow` and `_after_party_attack`, as an ordinary
    attack's swing does, but it's never a back-stab and *haste* doesn't double it, because confusion replaces the
    declaration those come from.
    """
    events: list[Event] = []
    checked = 0
    for member, declaration in by_member.values():
        if len(events) > checked:
            events.extend(_ranks_check(session))
            checked = len(events)
        if incapacitated(member) or not _by_table(session, member) or member.id in acted:
            continue
        stance_modifier = _gaze_stance_modifier(member, declaration)
        outcome = _confused_behaviour(session, member)
        if outcome == "attack_caster_group":
            groups = [
                group for group in session.encounter.groups if not group.fled and _living_monsters(session, group)
            ]
            if groups:
                nearest = min(groups, key=lambda group: _member_distance(session, member.id, group))
                if _melee_rejection(member.id, nearest, _placement(session)) is None:
                    pool = _monster_pool(session, nearest)
                    if pool:
                        target = pool[session.streams.get(COMBAT_STREAM).randbelow(len(pool))]
                        context = AttackContext(
                            distance_feet=MELEE_RANGE_FEET,
                            situational_modifier=stance_modifier,
                            defender_retreating=_group_runs(session, nearest),
                        )
                        blow = _confused_member_blow(session, member, target, context)
                        _note_fire(blow, nearest, fire_damaged)
                        events.extend(blow)
        elif outcome == "attack_own_group":
            fellows = [
                other
                for other in session.party.living_members()
                if other.id != member.id and not has_condition(other, Condition.INVISIBLE)
            ]
            if fellows:
                target = fellows[session.streams.get(COMBAT_STREAM).randbelow(len(fellows))]
                context = AttackContext(
                    distance_feet=MELEE_RANGE_FEET,
                    situational_modifier=stance_modifier,
                    defender_ally_ac_bonus=_ally_protection_bonus(session, target, _nearest_group(session, target.id)),
                )
                events.extend(_confused_member_blow(session, member, target, context))
    events.extend(_ranks_check(session))
    return events


def _confused_member_blow(session, member, target, context: AttackContext) -> list[Event]:
    """Resolve the one melee attack a confused party member makes, and return its events.

    The weapon is the one `_default_weapon_id` chooses for 5', or none for an unarmed blow. `context` says where the
    target stands and what shields it, which the abstract battle reads from the ranks and a tactical battle from the
    grid.
    """
    weapon = _find_wielded(session, member, _default_weapon_id(session, member, MELEE_RANGE_FEET))
    blow = _party_blow(session, member, target, weapon, context, missile=False)
    return [*blow, *_after_party_attack(session, member, weapon, [blow], missile=False)]


def _cannot_attack(session, attacker) -> bool:
    """Whether the attacker's own state refuses any attack it makes, as `validate_attack` judges it.

    That's a dead, petrified, paralysed, asleep, weakened, or blind attacker. The confusion overrides ask this after
    the behaviour roll, so a confused combatant who can't attack rolls its behaviour as every confused combatant who
    can act does, then makes no pick and no attack. The kernel's check doesn't read the defender, the weapon, or a
    context with no distance, so the call passes the attacker for the defender. It reads state and takes no draw.
    """
    return bool(validate_attack(attacker, attacker, None, AttackContext(), ruleset=session.ruleset))


# ---------------------------------------------------------------------- the monster block


def _policy_for(session, group) -> ActionPolicy:
    policies = getattr(session, "action_policies", None)
    if policies and group.id in policies:
        return policies[group.id]
    first = session.combatant(group.monster_ids[0])
    if getattr(first, "definition", None) is not None:
        return NpcPartyPolicy()
    return ScriptedPolicy()


def _in_front_rank(session, combatant, group) -> bool:
    """Whether this creature stands among its group's first living members."""
    return any(member.id == combatant.id for member in _group_front_rank(session, group))


def _in_melee_reach(session, combatant, group, placement: _Placement | None = None) -> bool:
    """The party can strike each group's front rank and every enemy with a place to strike back on a hex."""
    if _in_front_rank(session, combatant, group):
        return True
    return _party_location._location(session).kind == "wilderness" and _has_melee_place(
        session, combatant, group, placement=placement
    )


def _has_melee_place(
    session,
    combatant,
    group,
    retreat_reach: Mapping[str, Collection[str]] | None = None,
    *,
    placement: _Placement | None = None,
) -> bool:
    """Whether this enemy has room to strike the party in melee.

    In a dungeon each group fights with its own front rank. On a hex the groups in reach share
    places in encounter order. Only enemies able to attack occupy them. A member who has advanced
    alone faces five places even if the whole party would stand three abreast.
    """
    if _party_location._location(session).kind != "wilderness":
        return _in_front_rank(session, combatant, group)
    if not session.ruleset.formation_width_limit:
        return True
    placement = placement or _placement(session)
    occupied = 0
    for band in session.encounter.groups:
        if band.fled or band.fleeing:
            continue
        row = _reachable_front_rank(band, placement) or (retreat_reach or {}).get(band.id, ())
        if not row:
            continue
        for monster_id in band.monster_ids:
            if occupied >= len(row) + 4:
                break
            monster = session.combatant(monster_id)
            if _shaken(monster) or has_condition(monster, Condition.CHARMED) or _cannot_attack(session, monster):
                continue
            if monster_id == combatant.id:
                return True
            occupied += 1
        if band.id == group.id:
            break
    return False


def _resolve_melee(
    session,
    attacker,
    target,
    group,
    *,
    retreating: bool,
    routine: int | None = None,
    retarget: Callable[[Any], tuple[Any, bool, int] | None] | None = None,
) -> list[Event]:
    """Resolve a melee attack by a monster or an NPC adventurer of `group`, the way each one fights.

    An NPC adventurer attacks with its wielded weapon (see `_resolve_npc_attack`) and ignores `routine` and
    `retarget`. A monster attacks with one of its attack routines (see `_resolve_monster_melee`).
    """
    if getattr(attacker, "definition", None) is not None:
        return _resolve_npc_attack(session, attacker, target, group, missile=False, retreating=retreating)
    return _resolve_monster_melee(
        session, attacker, target, group, retreating=retreating, routine=routine, retarget=retarget
    )


class _Ready(NamedTuple):
    """What `_ready` looked up when it decided that the session can carry out a policy's action."""

    actor: Any
    """The monster or NPC adventurer that acts."""
    target: Any = None
    """The member a `melee`, a `shoot`, or an `npc_shoot` attacks, the sleeper a `wake` wakes, the potion an
    `npc_drink` drinks, or the creature in an `npc_cast`'s `target_id`. None for the other kinds, for an `npc_cast`
    with no `target_id`, and for an `npc_cast` of an area spell unless it's centred on an NPC of the caster's group
    (see `_npc_cast_ready`)."""
    spell: Any = None
    """The spell template an `npc_cast` casts."""
    mode: Any = None
    """The mode of that spell, from the `npc_cast`'s `spell_mode`."""
    profile: Any = None
    """The NPC's `CasterProfile`, for an `npc_cast`."""


def _ready(
    session,
    group,
    action: MonsterAction,
    *,
    moved: bool = False,
    retreat_reach: Mapping[str, Collection[str]] | None = None,
) -> _Ready | None:
    """Return what the session needs to carry out a policy's action as it comes up, or None when it can't.

    This is where the session decides, for every kind of action and every field, whether it carries out an action
    or skips it. `_monster_block` calls it for each action as the action comes up, and `_declare_npc_actions` calls it
    for each `npc_cast` when the NPCs declare their spells. The call reads state and takes no draw, so a skipped
    action changes no draw.

    The session carries out an action when all of these hold:

    - `monster_id` is one of the group's `monster_ids`, and that monster or NPC can act. It isn't incapacitated,
      charmed, confused without the round's save, turned, or afraid. A confused one without the save acts by its
      behaviour roll instead (see `_confused_overrides`).
    - The `kind` is one of the kinds that `MonsterAction.kind` lists. A `hold` needs nothing more.
    - A `wake` has a `target_id` that's a member of the group whom `_sleeper_rejection` passes.
    - A `close` is the first `close` of the round that moves the group (`moved` is False), by one that can move.
    - A `breath` is by a monster with a breath weapon it hasn't used up today (see `validate_breath`), whose state
      allows an attack: not weakened or blind (see `_cannot_attack`). The SRD calls a breath an attack. A breath with
      a `range_feet` needs the nearest member the group can see within that range (see `_breath_in_range`).
    - A `melee` or an `npc_shoot` is by one whose state allows an attack: not weakened or blind (see
      `_cannot_attack`). Its target isn't invisible, because an invisible combatant can't be targeted.
    - A `melee` has a `target_id` that's a living, visible party member in the group's reach (see
      `_reachable_front_rank`) or in `retreat_reach` for the group. The attacker has a place to strike (see
      `_has_melee_place`), no ward or *protection from evil* bars it from the target (see `_reachable_targets`), and a
      monster's `routine` is one it can make (see `_routine`). An NPC adventurer ignores `routine`.
    - A `shoot` is by a monster, not an NPC adventurer, at a `target_id` that's a living, visible party member, with a
      `routine` that `_shot_rejected` accepts at that member. Any monster of the group can shoot, not only its front
      rank, as an NPC adventurer can.
    - A `curse` is by a monster with a `curse` ability that isn't manual, whose state allows an attack, at a
      `target_id` that's a living, visible party member. `_monster_block` then needs the ability's other casters
      (see `_curse_casters`).
    - An `npc_shoot`, an `npc_cast`, or an `npc_drink` is by an NPC adventurer, not a monster.
    - An `npc_shoot` has a `target_id` that's a living, visible party member, and the NPC wields a missile weapon whose
      long range reaches that member.
    - An `npc_drink` has an `item_id` that's a potion the NPC carries.
    - An `npc_cast` meets the conditions in `_npc_cast_ready`.

    Args:
        session: The running session.
        group: The group whose policy chose the action.
        action: The action.
        moved: Whether a `close` has already moved the group this round.
        retreat_reach: The members each group can strike while the party retreats as a formation, keyed by group id
            (see `_monster_block`).
    """
    if action.monster_id not in group.monster_ids:
        return None
    actor = session.combatant(action.monster_id)
    if actor is None or incapacitated(actor) or has_condition(actor, Condition.CHARMED) or _by_table(session, actor):
        return None
    if _shaken(actor):
        return None
    monster = isinstance(actor, MonsterInstance)
    if action.kind == "hold":
        return _Ready(actor)
    if action.kind == "wake":
        if action.target_id is None or action.target_id not in group.monster_ids:
            return None
        sleeper = session.combatant(action.target_id)
        if sleeper is None or _waking._sleeper_rejection(session, sleeper) is not None:
            return None
        return _Ready(actor, sleeper)
    if action.kind == "close":
        return None if moved or cannot_move(actor) else _Ready(actor)
    if action.kind == "breath":
        if not monster or validate_breath(actor) or _cannot_attack(session, actor):
            return None
        breath = actor.template.ability("breath_weapon")
        nearest = _nearest_seen_distance(session, group, _placement(session))
        if breath is None or not _breath_in_range(breath.params, nearest, _range_scale(session)):
            return None
        return _Ready(actor)
    if action.kind == "melee":
        target = _visible_member(session, action.target_id)
        if (
            target is None
            or _cannot_attack(session, actor)
            or not _has_melee_place(session, actor, group, retreat_reach)
        ):
            return None
        reach = {*_reachable_front_rank(group, _placement(session)), *(retreat_reach or {}).get(group.id, ())}
        if target.id not in reach or not _reachable_targets(session, actor, [target]):
            return None
        if monster and _routine(actor, action.routine) is None:
            return None
        return _Ready(actor, target)
    if action.kind == "shoot":
        target = _visible_member(session, action.target_id)
        if (
            not monster
            or target is None
            or _shot_rejected(session, actor, target, group, _placement(session), action.routine)
        ):
            return None
        return _Ready(actor, target)
    if action.kind == "curse":
        target = _visible_member(session, action.target_id)
        if not monster or target is None or _curse_ability(actor) is None or _cannot_attack(session, actor):
            return None
        return _Ready(actor, target)
    if monster:
        return None
    if action.kind == "npc_shoot":
        target = _visible_member(session, action.target_id)
        if target is None or _cannot_attack(session, actor):
            return None
        if (
            _npc_wielded(
                actor, missile=True, distance_feet=_member_distance(session, target.id, group), session=session
            )
            is None
        ):
            return None
        return _Ready(actor, target)
    if action.kind == "npc_drink":
        potion = actor.inventory.magic_item(action.item_id) if action.item_id is not None else None
        if potion is None or magic_item_template(potion).category is not MagicItemCategory.POTION:
            return None
        return _Ready(actor, potion)
    if action.kind == "npc_cast":
        return _npc_cast_ready(session, actor, action, group)
    return None


def _named_or_default_ready(
    session,
    group,
    action: MonsterAction,
    *,
    moved: bool,
    retreat_reach: Mapping[str, Collection[str]] | None,
) -> _Ready | None:
    """Return what a hasted monster's or NPC adventurer's second `melee`, `shoot`, or `npc_shoot` needs, or None.

    The second attack goes to the action's `target_id` while `_ready` still accepts it and, for a monster's `melee`,
    while `ScriptedPolicy` would still pick it. Otherwise it goes to the default target: the first member, in marching
    order, whom the built-in policies would let the attacker pick for that kind of action and whom `_ready` accepts
    for the same action. For a `melee`, the candidates are the members in the group's reach, or in `retreat_reach`
    for it, that no ward bars the attacker from, narrowed as `ScriptedPolicy` narrows them for a monster
    (`_preferred_targets`) or as `NpcPartyPolicy` does for an NPC adventurer (`_passing_over_statues`). So a monster
    turns from a member it has just turned to stone while another member is in reach, and a ghoul or a thoul turns
    from a member it has just paralysed, as the Ghoul page says: "After paralysing a target, ghouls will attack
    others". For a `shoot` or an `npc_shoot`, the candidates are the first row toward the group that it can see.
    Both pass over a hiding member whose roll passed, as `_passing_over_hidden` says. That is the rule a hasted party
    member's second swing follows through `_named_or_default`. None means nobody can take the attack, or the
    attacker can't make it. The call reads state and takes no draw.
    """
    ready = _ready(session, group, action, moved=moved, retreat_reach=retreat_reach)
    actor = session.combatant(action.monster_id)
    if actor is None:
        return None
    placement = _placement(session)
    if action.kind == "melee":
        reachable, candidates = _melee_candidates(session, group, actor, retreat_reach)
        if ready is not None and _passed_over(ready.target, reachable, candidates):
            ready = None  # the policy would turn from this member to another in reach
    else:
        row = [
            member for member in _first_row_seen(session, group, placement) if not has_condition(member, Condition.DEAD)
        ]
        candidates = _passing_over_hidden(session, row)
    if ready is not None:
        return ready
    for member in candidates:
        if member.id == action.target_id:
            continue
        retarget = action.model_copy(update={"target_id": member.id})
        ready = _ready(session, group, retarget, moved=moved, retreat_reach=retreat_reach)
        if ready is not None:
            return ready
    return None


def _melee_candidates(session, group, actor, retreat_reach: Mapping[str, Collection[str]] | None) -> tuple[list, list]:
    """Return the members a monster's or NPC adventurer's melee can reach, and those a built-in policy would pick.

    The members in reach are the living ones it can see in the group's reach, or in `retreat_reach` for it, that no
    ward bars it from, less a hiding member whose roll passed (see `_passing_over_hidden`). The policy narrows them
    for a monster as `ScriptedPolicy` does (`_preferred_targets`) and for an NPC adventurer as `NpcPartyPolicy` does
    (`_passing_over_statues`). Both lists stay in marching order. The call reads state and takes no draw.
    """
    reach = dict.fromkeys(
        [*_reachable_front_rank(group, _placement(session)), *(retreat_reach or {}).get(group.id, ())]
    )
    living = [member for member in _seen(session, reach) if not has_condition(member, Condition.DEAD)]
    reachable = _passing_over_hidden(session, _reachable_targets(session, actor, living))
    if isinstance(actor, MonsterInstance):
        return reachable, _preferred_targets(actor, reachable)
    return reachable, _passing_over_statues(reachable)


def _passed_over(target, reachable: list, candidates: list) -> bool:
    """Whether the target is in reach and the policy's narrowing of the members in reach leaves it out."""
    return any(member.id == target.id for member in reachable) and all(member.id != target.id for member in candidates)


def _routine_retarget(
    session,
    group,
    action: MonsterAction,
    target,
    *,
    moved: bool,
    retreat_reach: Mapping[str, Collection[str]] | None,
    retreating: Collection[str],
) -> Callable[[Any], tuple[Any, bool, int] | None]:
    """Return the check a monster's melee routine makes between its attacks, for where the next attack goes.

    The check takes the routine's current target. When an attack of the routine has just left that target one the
    built-in policy would pass over at the start of a round (see `_preferred_targets`), such as a member a ghoul has
    paralysed or a member turned to stone, the check returns the member the routine's next attack goes to, whether
    that member is exposed by a retreat, and the AC bonus a rank-mate's ring gives them against `group` (see
    `_ally_protection_bonus`). That member is the one `_named_or_default_ready` gives: the first other
    member in marching order whom the policy would let the monster pick. The Ghoul page says: "After paralysing a
    target, ghouls will attack others". Otherwise the check returns None and the attacks stay where they are, as they
    do when no other member is in reach.

    The check turns the attacks only from a target that an attack of this routine has just left passed over. A
    target the policy would already pass over when the routine began, which a policy of your own can name, keeps the
    routine's attacks. A hasted monster's second routine is a separate choice: `_named_or_default_ready` makes it at
    the routine's start, and it turns from a named target that the policy would pass over at that moment, however
    the target got that way. The check reads state and takes no draw.
    """
    actor = session.combatant(action.monster_id)
    reachable, candidates = _melee_candidates(session, group, actor, retreat_reach)
    passed_at_start = {target.id} if _passed_over(target, reachable, candidates) else set()

    def turn(current) -> tuple[Any, bool, int] | None:
        if current.id in passed_at_start:
            return None
        reachable, candidates = _melee_candidates(session, group, actor, retreat_reach)
        if not _passed_over(current, reachable, candidates):
            return None
        named = action.model_copy(update={"target_id": current.id})
        ready = _named_or_default_ready(session, group, named, moved=moved, retreat_reach=retreat_reach)
        if ready is None or ready.target.id == current.id:
            return None
        _stop_hiding(session, ready.target.id)
        return (
            ready.target,
            ready.target.id in retreating,
            _ally_protection_bonus(session, ready.target, group),
        )

    return turn


def _npc_cast_ready(session, npc, action: MonsterAction, group) -> _Ready | None:
    """Return what the session needs to carry out an NPC adventurer's `npc_cast`, or None when it can't.

    The NPC has a memorized copy of the action's `spell_id` in its normal form, because a disrupted cast spends a
    memorized copy (see `disrupt_casting`). The `spell_mode` is a mode of that form, and the NPC's class casts
    spells. When the mode isn't an area mode, the `target_id`, if the action has one, names a creature the session
    knows. An area mode keeps its `target_id` only when the id names an NPC of the caster's `group` and the usage
    helps its targets (see `_area_helps`), because the area is then centred on the group (see `_npc_cast_targets`).
    Otherwise an area mode has no target. `_resolve_npc_cast` checks whether the rules allow the cast at that
    creature as it stands when the cast comes up (see `_npc_cast_rejections`), so a declared cast at a target that
    has died or turned invisible since fizzles there.
    """
    from osrlib.core.spells import caster_profile

    profile = caster_profile(npc.definition)
    if action.spell_id is None or action.spell_mode is None or profile is None:
        return None
    if not any(copy.spell_id == action.spell_id and not copy.reversed for copy in npc.memorized_spells):
        return None
    spell = session._all_spells.get(action.spell_id)
    mode = next((mode for mode in spell.modes if mode.key == action.spell_mode), None)
    if mode is None:
        return None
    area = mode.targeting is not None and mode.targeting.mode is TargetingMode.AREA
    if action.target_id is None or (area and (action.target_id not in group.monster_ids or not _area_helps(mode))):
        return _Ready(npc, None, spell, mode, profile)
    target = session.registry().get(action.target_id)
    if target is None:
        return None
    return _Ready(npc, target, spell, mode, profile)


def _living_member(session, member_id: str | None):
    """Return the party member with this id, or None when no member has it or the member is dead."""
    for member in session.party.members:
        if member.id == member_id:
            return None if has_condition(member, Condition.DEAD) else member
    return None


def _visible_member(session, member_id: str | None):
    """Return the living party member with this id, or None when there's none or the member is invisible.

    A monster's or an NPC adventurer's melee attack or shot needs a target it can see, because an invisible
    combatant can't be targeted.
    """
    member = _living_member(session, member_id)
    return None if member is None or has_condition(member, Condition.INVISIBLE) else member


def _monster_block(
    session,
    *,
    free_round: bool,
    pending_casters: dict | None = None,
    disrupted: set | None = None,
    acted: set | None = None,
    fire_damaged: set | None = None,
    retreating: Collection[str] = frozenset(),
    retreat_reach: Mapping[str, Collection[str]] | None = None,
    npc_actions: dict[str, list[MonsterAction]] | None = None,
    mirrored: Collection[str] = frozenset(),
    takes_turn: Callable[[str], bool] | None = None,
    spent: set[str] | None = None,
) -> list[Event]:
    """Resolve the monster side's block: morale, flight, gazes, and the actions each group's policy chose.

    `takes_turn`, when given, says by group id which groups act in this block. The round calls it once for each
    group in the encounter, so a block can leave a group to a later one, as the groups that always act last are.
    Without it, every group acts.

    `spent` holds the ids of the monsters and NPCs that have carried out their action this round. The round passes
    the same set to each of its parts. A monster's first action other than a `close` that the session carries out
    spends its action for the round, and the session skips every later action by it except a `close`, before
    `_ready` and without a draw. An action the session skips spends nothing. One action can roll several attacks:
    a `melee` or a `shoot` rolls every attack of its routine, and under *haste* a `melee`, a `shoot`, or an
    `npc_shoot` resolves twice (see `_haste_swings`).

    A group that runs moves its full rate away, and it's gone once it stands beyond the scaled `FLEE_EXIT_FEET`
    from the nearest living member. The group's `MonsterEscapedEvent` then comes right after the
    `GroupMovedEvent` of that move. A `close` moves the group as `_closing_distance` works it out, and
    `_place_closing_group` places it and reports the move. A `melee` resolves only on a target in
    the group's front rank within 5' of it when the action comes up (see `_reachable_front_rank`), so a
    member who stepped out of reach earlier in the round, or whom the group's close fell short of, isn't
    struck. A formation retreat is the exception, through `retreat_reach`. A `melee` also needs the monster to
    have a place to strike (see `_has_melee_place`), and it's skipped when a ward or *protection from
    evil* bars the monster from the target (see `_reachable_targets`). A monster or NPC that can't act when its
    action comes up doesn't act, whatever its policy chose.

    A `melee`, a `shoot`, or an `npc_shoot` on a hiding member ends the member's attempt when it resolves, and so does
    damage to the member (see `_note_damage`), whichever action deals it.

    The keyword arguments contain party member ids:

    - `retreating`: the members a retreat exposes this round (see `_retreating_members`). Every
      attack on one of them gets the retreat's bonuses.
    - `retreat_reach`: when the whole party retreats as a formation, each group's front rank within
      5' of it when the round was accepted, keyed by group id. A `melee` on one of these members
      resolves wherever the formation has moved since, because the SRD gives the opponent its attack
      against a retreating combatant for the whole round. It's the monster side's counterpart of the
      party's attack on a group that runs.
    - `mirrored`: the members who fight by a mirror this round. A petrifying gaze passes them by
      (see `_resolve_gazes`).
    """
    from osrlib.crawl.session import MONSTER_ACTION_STREAM

    pending_casters = pending_casters or {}
    disrupted = disrupted if disrupted is not None else set()
    acted = acted if acted is not None else set()
    fire_damaged = fire_damaged if fire_damaged is not None else set()
    retreat_reach = retreat_reach or {}
    spent = spent if spent is not None else set()
    events = _split_off_shaken(session)
    state_fought = session.battle.fought_in_melee if session.battle is not None else []
    checked = 0
    for group in list(session.encounter.groups):
        # A change of ranks that the previous group's turn caused comes right after that turn's events.
        if len(events) > checked:
            events.extend(_ranks_check(session))
            checked = len(events)
        if takes_turn is not None and not takes_turn(group.id):
            continue
        if group.fled or not _living_monsters(session, group):
            continue
        if not free_round:
            events.extend(_group_morale(session, group, fire_damaged))
        if group.fleeing or _group_all_shaken(session, group):
            if not any(not cannot_move(monster) for monster in _living_monsters(session, group)):
                # A broken side that cannot run, slept or webbed mid-flight, lies
                # where it is. Flight resumes only if someone can move again.
                continue
            events.extend(_leave_helpless_behind(session, group))
            rate = _group_run_rate(session, group)
            group.distance_feet += rate
            events.append(
                GroupMovedEvent(
                    group_id=group.id,
                    distance_feet=group.distance_feet,
                    **_group_fields(session, group),
                    **_rank_fields(session),
                )
            )
            if _nearest_member_distance(session, group) > _scaled_feet(FLEE_EXIT_FEET, _range_scale(session)):
                group.fled = True
                events.append(MonsterEscapedEvent(group_id=group.id, **_group_fields(session, group)))
            continue
        # A member confused since the round's start, by a side that acted first, saves before its group acts.
        events.extend(_late_confusion_saves(session, _opponents(session, group)))
        for monster in _living_monsters(session, group):
            if isinstance(monster, MonsterInstance):
                _settle_breath(monster, session.clock.days)
        events.extend(_resolve_gazes(session, group, free_round=free_round, mirrored=mirrored))
        _watch_disruption(events, pending_casters, disrupted, acted)
        if npc_actions is not None and group.id in npc_actions:
            actions = npc_actions[group.id]
        else:
            actions = _policy_for(session, group).choose(session, group, session.streams.get(MONSTER_ACTION_STREAM))
        events.extend(_confused_overrides(session, group, retreating=retreating))
        _note_damage(session, events)
        moved = False
        attacked = False
        # The group's gazes and confused members' actions come first.
        if len(events) > checked:
            events.extend(_ranks_check(session))
            checked = len(events)
        for action in actions:
            if action.kind != "close" and action.monster_id in spent:
                continue  # the monster has carried out its action this round
            ready = _ready(session, group, action, moved=moved, retreat_reach=retreat_reach)
            if ready is None:
                continue
            actor = ready.actor
            casters = _curse_casters(session, group, actor, spent) if action.kind == "curse" else [actor]
            if casters is None:
                continue  # too few of the group can join the curse, so nobody spends the action
            if action.kind != "close":
                spent.update(caster.id for caster in casters)
            attacked = attacked or action.kind in ("melee", "shoot", "breath", "npc_shoot", "curse")
            if action.kind == "close":
                moved = True
                arrival = _closing_distance(session, group, _group_close_rate(session, group, actor))
                events.extend(_place_closing_group(session, group, arrival))
            elif action.kind == "breath":
                events.extend(_resolve_breath(session, actor, group))
                _watch_disruption(events, pending_casters, disrupted, acted)
            elif action.kind == "curse":
                _stop_hiding(session, ready.target.id)
                events.extend(_resolve_curse(session, group, casters, ready.target))
                _watch_disruption(events, pending_casters, disrupted, acted)
            elif action.kind in ("melee", "shoot", "npc_shoot"):
                swings_from = len(events)
                for swing in range(_haste_swings(session, actor)):
                    if swing:
                        # A later swing under *haste* goes to the named target while it can take the attack, and
                        # otherwise to the first member the monster could pick, as a hasted member's swing does.
                        ready = _named_or_default_ready(
                            session, group, action, moved=moved, retreat_reach=retreat_reach
                        )
                        if ready is None:
                            break
                    exposed = ready.target.id in retreating
                    _stop_hiding(session, ready.target.id)
                    if action.kind == "melee":
                        if actor.id not in state_fought:
                            state_fought.append(actor.id)
                        retarget = None
                        if isinstance(actor, MonsterInstance):
                            retarget = _routine_retarget(
                                session,
                                group,
                                action,
                                ready.target,
                                moved=moved,
                                retreat_reach=retreat_reach,
                                retreating=retreating,
                            )
                        events.extend(
                            _resolve_melee(
                                session,
                                actor,
                                ready.target,
                                group,
                                retreating=exposed,
                                routine=action.routine,
                                retarget=retarget,
                            )
                        )
                    elif action.kind == "shoot":
                        events.extend(
                            _resolve_monster_shot(
                                session,
                                actor,
                                ready.target,
                                group,
                                _placement(session),
                                retreating=exposed,
                                routine=action.routine,
                                ally_ac_bonus=_ally_protection_bonus(session, ready.target, group),
                            )
                        )
                    else:
                        events.extend(
                            _resolve_npc_attack(session, actor, ready.target, group, missile=True, retreating=exposed)
                        )
                    _watch_disruption(events, pending_casters, disrupted, acted)
                events.extend(_end_attacker_invisibility(session, actor, events[swings_from:]))
            elif action.kind == "npc_cast":
                events.extend(_resolve_npc_cast(session, actor, group, ready, disrupted, retreating=retreating))
                acted.add(actor.id)
                _watch_disruption(events, pending_casters, disrupted, acted)
            elif action.kind == "wake":
                events.extend(_waking._wake(session, actor, ready.target, visibility=Visibility.REFEREE))
            elif action.kind == "npc_drink":
                from osrlib.crawl import _magic_items

                potion = ready.target
                events.extend(_magic_items._use_potion(session, actor, actor, potion, magic_item_template(potion)))
            _note_damage(session, events)
            # An action that didn't come up, or that added no event, changed nothing, so it needs no check.
            if len(events) > checked:
                events.extend(_ranks_check(session))
                checked = len(events)
        if attacked and session.battle is not None:
            session.battle.attack_rounds[group.id] = session.battle.attack_rounds.get(group.id, 0) + 1

    events.extend(_ranks_check(session))
    return events


def _declare_npc_actions(session, state, pending_casters: dict, events: list[Event]) -> dict[str, list[MonsterAction]]:
    """Choose NPC sides' actions at the top of the round and post their casts.

    A side that is running, because it failed morale or because its living members are all turned or afraid,
    chooses nothing. The monster block moves such a side away without asking its policy, so a cast it declared
    would post and never resolve.
    """
    from osrlib.crawl.session import MONSTER_ACTION_STREAM

    chosen: dict[str, list[MonsterAction]] = {}
    if state.monsters_hold_rounds > 0:
        return chosen
    for group in session.encounter.groups:
        if group.fled:
            continue
        first = session.combatant(group.monster_ids[0])
        if getattr(first, "definition", None) is None:
            continue
        if not _living_monsters(session, group) or group.fleeing or _group_all_shaken(session, group):
            continue
        actions = _policy_for(session, group).choose(session, group, session.streams.get(MONSTER_ACTION_STREAM))
        # An NPC declares a cast only when the rules allow it as the round starts (see `_declarable`), as a party
        # member's cast is refused before the round. The monster block checks each declared cast again when it comes
        # up, so a cast that something later in the round makes illegal fizzles then.
        chosen[group.id] = [
            action for action in actions if action.kind != "npc_cast" or _declarable(session, group, action)
        ]
        for action in chosen[group.id]:
            if action.kind == "npc_cast" and action.spell_id is not None:
                pending_casters[action.monster_id] = action
                events.append(SpellDeclaredEvent(caster_id=action.monster_id, spell_id=action.spell_id))
    return chosen


def _declarable(session, group, action: MonsterAction) -> bool:
    """Whether an NPC adventurer's `npc_cast` is declared at the start of the round.

    That's a cast `_ready` accepts and the rules allow where everything stands then, as `_npc_cast_rejections`
    judges it: the target can be named, and `validate_cast` accepts the caster's state, its memorized copy, the
    targets, and the range. So a cast by a weakened or silenced NPC, or at a target already dead, invisible, or out
    of range, is never declared, and the NPC keeps the copy, as a party member's cast that the rules refuse is
    refused before the round. `NpcPartyPolicy` picks only such casts, so the screen changes nothing it chooses. The
    call reads state and takes no draw.
    """
    ready = _ready(session, group, action)
    if ready is None:
        return False
    return not _npc_cast_rejections(session, ready.actor, group, ready.spell, ready.mode, ready.target)


def _resolve_npc_attack(
    session,
    npc,
    target,
    group,
    *,
    missile: bool,
    retreating: bool,
    ally_ac_bonus: int | None = None,
    behind_target: bool = False,
    target_unaware: bool = False,
    distance_feet: int | None = None,
) -> list[Event]:
    """An NPC adventurer's weapon attack, resolved through the kernel path the party uses.

    A missile attack resolves at the target member's own distance to the NPC's group, which sets its range band.
    A melee attack resolves at 5'. A tactical battle passes the ring bonus it measures on the grid in `ally_ac_bonus`,
    `behind_target` for a blow from the target's rear arc, `target_unaware` for a thief's back-stab, and a shot's
    distance on the grid in `distance_feet`. Without `ally_ac_bonus`, the abstract battle's ranks give it (see
    `_ally_protection_bonus`). The caller ends the NPC's invisibility once its whole attack has resolved (see
    `_end_attacker_invisibility`).
    """
    if distance_feet is not None:
        distance = distance_feet
    else:
        distance = _member_distance(session, target.id, group) if missile else MELEE_RANGE_FEET
    weapon = _npc_wielded(npc, missile=missile, distance_feet=distance if missile else None, session=session)
    events: list[Event] = []
    context = AttackContext(
        range_scale=_range_scale(session),
        distance_feet=distance,
        defender_retreating=retreating,
        defender_ally_ac_bonus=(
            _ally_protection_bonus(session, target, group) if ally_ac_bonus is None else ally_ac_bonus
        ),
        behind_target=behind_target,
        target_unaware=target_unaware,
    )
    # Another NPC may already have closed the group to 5 feet. A dagger then stabs instead of flying.
    missile = _is_missile_declaration(weapon, distance)
    stack = _npc_ammunition(npc, weapon, context)
    if stack is not None:
        context = context.model_copy(update={"ammunition": stack})
    if session.ledger.active_on(getattr(target, "id", ""), "mirror_image"):
        events.extend(
            pop_mirror_image(
                session.ledger, target.id, registry=session.registry(), clock=session.clock, attacker_id=npc.id
            )
        )
        if missile:
            _spend_npc_missile(session, npc, weapon, stack)
        return events
    result = resolve_attack(
        npc,
        target,
        weapon,
        context=context,
        ruleset=session.ruleset,
        stream=session.streams.get(COMBAT_STREAM),
        clock=session.clock,
        # An NPC adventurer never lights a torch, so a torch it wields deals plain 1d4, as `_blow_source` gives it.
        source=_blow_source(session, npc, weapon, context),
    )
    events.extend(_masked_npc_attack_names(result.events, weapon))
    if isinstance(weapon, MagicItemInstance) and result.attack_roll.hit and not result.absorbed:
        events.extend(_on_hit_drain(session, weapon, target))
    events.extend(_identify_worn_items(session, target))
    if missile:
        _spend_npc_missile(session, npc, weapon, stack)
    return events


def _npc_ammunition(npc, weapon, context: AttackContext) -> ItemInstance | MagicItemInstance | None:
    """The ammunition an NPC adventurer's shot fires, or None when it has none for the weapon.

    It's the first enchanted stack in the NPC's carried items that the shot's weapon fires and that has a unit left,
    as [`validate_attack`][osrlib.core.combat.validate_attack] judges it at the shot's distance. With none, it's the
    first plain stack the weapon fires, and then the first other mundane stack the weapon fires, such as silver tipped
    arrows, because an NPC has no player to name a stack. The choice reads state and takes no draw. An NPC never
    identifies an enchanted stack, because the players never identify an NPC's items.
    """
    if weapon is None:
        return None
    enchanted: list[ItemInstance | MagicItemInstance] = []
    plain: list[ItemInstance | MagicItemInstance] = []
    other: list[ItemInstance | MagicItemInstance] = []
    for item in npc.inventory.items:
        base = _ammunition_template(item)
        if base is None:
            continue
        if isinstance(item, MagicItemInstance):
            enchanted.append(item)
        elif base.material is Material.STANDARD:
            plain.append(item)
        else:
            other.append(item)
    for item in (*enchanted, *plain, *other):
        if not _ammunition_rejections(npc, weapon, context.model_copy(update={"ammunition": item})):
            return item
    return None


def _spend_npc_missile(session, npc, weapon, stack: ItemInstance | MagicItemInstance | None) -> None:
    """Spend the ammunition an NPC fired or put the weapon it threw on the field."""
    if stack is None:
        _throw_weapon(session, npc, weapon)
        return
    if isinstance(stack, MagicItemInstance):
        stack.quantity -= 1
        _drop_spent(npc, stack)
    elif stack.quantity > 1:
        stack.quantity -= 1
    else:
        _party_members._remove_instance(npc, stack)


def _drop_spent(holder, stack: MagicItemInstance | None) -> None:
    """Take a stack whose last unit was fired out of its holder's inventory."""
    if stack is not None and stack.quantity < 1 and holder.inventory.magic_item(stack.instance_id) is stack:
        _party_members._remove_instance(holder, stack)


def _masked_npc_attack_names(events, weapon) -> list[Event]:
    """Name an NPC's unidentified magic weapon in its attack events by the mundane weapon underneath.

    An `AttackRolledEvent` is visible to the players, and the players never identify an NPC's items, so the
    attack is made with a "Sword", not a "Sword +1" or a "Sword -1, Cursed". A party member's attack keeps the true
    name, because that attack identifies the weapon in the same command.
    """
    if not isinstance(weapon, MagicItemInstance) or weapon.identified:
        return list(events)
    from osrlib.core.combat import attack_facet

    base = attack_facet(weapon)
    name = base.name if isinstance(base, WeaponTemplate) else "weapon"
    return [
        event.model_copy(update={"attack_name": name}) if isinstance(event, AttackRolledEvent) else event
        for event in events
    ]


def _npc_cast_targets(session, npc, group, mode, target) -> tuple[list, int]:
    """Return the targets an NPC adventurer's cast takes and the distance its range is checked against.

    An area spell covers the ranks toward the NPC's group by the footprint rule (see `_area_rows`), and its range is
    checked against the nearest member's distance. An area spell whose `target` is an NPC of the group, which
    `_npc_cast_ready` allows only for a usage that helps its targets, covers the group's NPCs instead, and under
    `aoe_friendly_fire` the members in melee with the group (see `_npc_group_area`), at 0'. That's the mirror of a
    party member's area spell that names no group, which is centred on the party. A spell with one target is checked
    against the target member's own distance to the group. A spell on one of the group's NPCs is checked at 0',
    because the NPCs of a group stand together at one distance, so a cure spell, which works by touch, reaches
    any of them. A usage that takes one target per missile, such as *magic missile*'s, lists the target once for
    each missile the NPC's level gives, with `_npc_missiles`, the count `validate_cast` asks for. The OSE SRD's
    Magic Missile page says "Multiple missiles may be directed at a single target", and the NPC aims them all at the
    member its policy picked. The call reads state and takes no draw.
    """
    targeting = mode.targeting
    placement = _placement(session)
    distance = _nearest_member_distance(session, group)
    if targeting is not None and targeting.mode is TargetingMode.AREA:
        if target is not None and target.id in group.monster_ids:
            return _npc_group_area(session, group, mode), 0
        covered = _area_rows(group, placement, targeting.shape, targeting.dimensions)
        return [session.member(member_id) for member_id in covered], distance
    if target is None:
        return [], distance
    if target.id in placement.order:
        distance = placement.distance(target.id, group)
    elif target.id in group.monster_ids:
        distance = 0
    return [target] * _npc_missiles(mode, npc.level), distance


_MOST_NPC_MISSILES = 100
"""The most missiles an NPC adventurer's cast lists targets for. *Magic missile* gives a 36th-level caster 15, and the
params of a spell that an adventure bundles can state any number. `validate_cast` refuses the cast of a spell with more,
so an NPC adventurer picks another action."""


def _npc_missiles(mode, level: int) -> int:
    """How many times an NPC adventurer's cast names its target: once for each missile, or once for any other spell."""
    from osrlib.core.spells import _missile_count

    targeting = mode.targeting
    shoots = targeting is not None and targeting.mode is TargetingMode.UP_TO_N
    if not shoots or mode.effect is None or "missiles_base" not in mode.effect.params:
        return 1
    return min(_missile_count(mode.effect, level), _MOST_NPC_MISSILES)


def _area_helps(mode) -> bool:
    """Whether an `area` usage helps the creatures it covers, so an NPC adventurer can centre it on its own group.

    A usage that offers a saving throw, or whose page names only enemies (`area_scope` `"enemies"`), doesn't. A usage
    whose page names only allies (`area_scope` `"allies"`), such as *bless* or *protection from evil 10' radius*,
    does. Of the rest, a usage that gives only bonuses, such as *resist cold*, helps, and so does one that makes its
    targets invisible, such as *invisibility 10' radius*. Damage, a condition such as *web*'s, and *dispel magic*,
    which ends every spell in its area, don't. The call reads the usage and takes no draw.
    """
    effect = mode.effect
    if effect is None or mode.save is not None:
        return False
    scope = _area_scope(mode)
    if scope != "all":
        return scope == "allies"
    if effect.kind == "modifiers":
        return all(spec.value >= 0 for spec in effect.modifiers)
    return effect.kind == "condition" and effect.condition is Condition.INVISIBLE


def _npc_group_area(session, group, mode) -> list:
    """The creatures an area spell centred on an NPC adventurer's own group covers: its NPCs, then members in melee.

    The NPCs of a group stand together at one distance, so the area reaches every living one of them. A usage with
    `excludes_in_melee`, as *bless*'s "Allies ... who are not yet in melee", leaves out the NPCs of the group's front
    rank while a party member stands within 5' of the group.

    It's the mirror of an area a party member centres on the party (see `_party_area`). When the usage's
    `area_scope` is `"all"` and the ruleset's `aoe_friendly_fire` is on, the area also covers the party's front rank
    toward the group when those members stand within 5' of it (see `_reachable_front_rank`) and 5' is within the
    area's reach, half its extent. A usage whose page names allies covers only the NPCs. The call reads state and
    takes no draw.

    Returns:
        The covered NPCs in the group's order, then the covered members in marching order.
    """
    placement = _placement(session)
    npcs = list(_living_monsters(session, group))
    params = mode.effect.params if mode.effect is not None else {}
    in_melee = _reachable_front_rank(group, placement)
    if _flag_param(params, "excludes_in_melee") and in_melee:
        front = {npc.id for npc in _group_front_rank(session, group)}
        npcs = [npc for npc in npcs if npc.id not in front]
    targeting = mode.targeting
    if _area_scope(mode) != "all" or not session.ruleset.aoe_friendly_fire or targeting is None:
        return npcs
    if _area_extent_feet(targeting.shape, targeting.dimensions) // 2 < MELEE_RANGE_FEET:
        return npcs
    return [*npcs, *(session.member(member_id) for member_id in in_melee)]


def _npc_cast_rejections(session, npc, group, spell, mode, target) -> list[Rejection]:
    """Return why the rules refuse an NPC adventurer's cast with the targets and distance it resolves with.

    `NpcPartyPolicy` picks a spell only when this is empty, so it never declares a cast that can't be made, and
    `_resolve_npc_cast` checks the same thing when the cast comes up. The area and target checks come first (see
    `_npc_cast_obstacle`), and then `validate_cast`. The call reads state and takes no draw.
    """
    from osrlib.core.spells import caster_profile

    refused = _npc_cast_obstacle(session, npc, target)
    if refused is not None:
        return [refused]
    targets, distance = _npc_cast_targets(session, npc, group, mode, target)
    return validate_cast(
        npc,
        spell,
        mode.key,
        profile=caster_profile(npc.definition),
        targets=targets,
        context=_spells._cast_context(session, targets, in_combat=True, distance_feet=distance),
        ledger=session.ledger,
    )


def _npc_cast_obstacle(session, npc, target) -> Rejection | None:
    """Check the caster's location and target both at declaration and when the NPC casts."""
    from osrlib.crawl._tactical_magic import _silenced

    grid = session.battle.grid if session.battle is not None else None
    silenced = _silenced(session, grid, npc.id) if grid is not None else _spells._in_stationary_silence(session)
    if silenced:
        return Rejection(code="magic.cast.silenced_area", params={"caster": npc.id})
    return _npc_target_rejection(session, npc, target)


def _npc_target_rejection(session, npc, target) -> Rejection | None:
    """Return why `npc`'s cast can't name `target` now, or None when it can.

    These are the checks a party member's cast declaration takes in a battle (see
    `_party_members._named_spell_target`), from the NPC's side, where the party members are the enemy:

    - A dead target gets `magic.cast.unknown_target`, as a dead monster does on the party's side. So does a creature
      of the encounter whose group has fled.
    - An invisible target gets `battle.declaration.invisible_target`, whichever side it's on. The NPC can name
      itself while invisible, as a party member can.

    The rejection's `target` param is the target's id. It returns None for an area spell with no target. An area spell
    centred on an NPC of the caster's group takes the same checks for that NPC. The call reads state and takes no
    draw.
    """
    if target is None:
        return None
    if has_condition(target, Condition.DEAD):
        return Rejection(code="magic.cast.unknown_target", params={"target": target.id})
    return _party_members._named_spell_target(session, target.id, in_battle=True, caster_id=npc.id, by_npc=True)[2]


def _resolve_npc_cast(
    session,
    npc,
    group,
    ready: _Ready,
    disrupted: set,
    *,
    retreating: Collection[str] = frozenset(),
    placed: tuple[list, int] | None = None,
) -> list[Event]:
    """Resolve (or disrupt) an NPC's declared cast through the character kernel.

    `ready` is what `_npc_cast_ready` found for the cast: the spell, its mode, the creature in its `target_id`, and
    the NPC's caster profile. `_npc_cast_targets` gives the targets and the distance the spell's range is checked
    against. A touch spell's attack on a member in `retreating` gets the retreat's +2, as every attack on that member
    does.

    The session declared the cast only when `_npc_cast_rejections` accepted it (see `_declarable`), but something
    earlier in the round can change what the checks read, such as a target member who stepped out of range, died, or
    turned invisible, or a target NPC the party killed. Then the cast fizzles, as a party member's does in the
    magic phase: the NPC loses the memorized copy, and a `SpellDisruptedEvent` at `magic.cast.fizzled` gives the first
    rejection code in `reason`.

    A tactical battle passes the targets and the distance it found on the grid in `placed`, in place of the ranks'.
    """
    from osrlib.core.spells import cast_spell

    spell, mode, target, profile = ready.spell, ready.mode, ready.target, ready.profile
    if npc.id in disrupted:
        return disrupt_casting(npc, spell.id, reversed=False)
    targets, distance = placed if placed is not None else _npc_cast_targets(session, npc, group, mode, target)
    context = _spells._cast_context(
        session,
        targets,
        in_combat=True,
        distance_feet=distance,
        target_retreating=target is not None and target.id in retreating,
    )
    refused = _npc_cast_obstacle(session, npc, target)
    rejections = (
        [refused]
        if refused is not None
        else validate_cast(
            npc, spell, mode.key, profile=profile, targets=targets, context=context, ledger=session.ledger
        )
    )
    if rejections:
        disrupt_casting(npc, spell.id, reversed=False)
        return [_fizzle_event(npc.id, spell.id, reversed=False, reason=rejections[0].code)]
    if target is not None:
        # A spell cast at a hiding member ends the attempt.
        _stop_hiding(session, target.id)
    result = cast_spell(
        npc,
        spell,
        mode.key,
        profile=profile,
        targets=targets,
        context=context,
        ledger=session.ledger,
        clock=session.clock,
        allocator=session.allocator,
        registry=session.registry(),
        ruleset=session.ruleset,
        stream=session.streams.get(MAGIC_STREAM),
        effects_stream=session.streams.get(EFFECTS_STREAM),
    )
    # What the session adds to a cast, as on the party's cast paths. A member's save against an NPC's *silence*
    # leaves the stationary area at the encounter site (see the adaptations register).
    return [
        *_spells._kernel_events(session, spell, result, targets),
        *_spells._cast_outcomes(session, spell, result, targets),
    ]


def _group_all_shaken(session, group) -> bool:
    living = _living_monsters(session, group)
    return bool(living) and all(_shaken(monster) for monster in living)


def _cast_target_runs(session, targets) -> bool:
    """Whether a party cast's first target is a monster in a group that runs (see `_group_runs`).

    A touch spell resolves on its first target, so that's the one the touch attack's retreat bonus depends on.
    """
    target_id = getattr(targets[0], "id", targets[0]) if targets else None
    group = next((group for group in session.encounter.groups if target_id in group.monster_ids), None)
    return group is not None and _group_runs(session, group)


def _group_runs(session, group) -> bool:
    """Whether a group runs from the party: it failed morale, or its living members are all turned or afraid.

    A group that runs is a retreating combatant for every attack on it, which then sets
    `AttackContext.defender_retreating`: the OSE SRD's Combat page gives "a +2 bonus to all attacks against the
    retreating combatant" and ignores its shield.
    """
    return group.fleeing or _group_all_shaken(session, group)


def _group_run_rate(session, group) -> int:
    """How far a group runs in one round at full speed, in feet: when it flees a battle, and in a chase.

    A monster group runs at the full rate of the mode `_monster_movement_mode` picks from its stat block, which its
    monsters share. An NPC adventurer group runs at the movement rate of its slowest living member, as the party runs at
    its slowest member's, and a group with no living member has 0. Either rate doubles when every living member is
    hasted, as `_side_move_multiplier` reads it. The call draws nothing.
    """
    combatant = session.combatant(group.monster_ids[0])
    living = _living_monsters(session, group)
    if getattr(combatant, "definition", None) is not None:
        rate = min(_party_members._member_movement_rate(session, member) for member in living) if living else 0
    else:
        rate = _monster_movement_mode(combatant.template).rate_feet
    return _scaled_feet(rate, _range_scale(session)) * _side_move_multiplier(session, living)


def _leave_helpless_behind(session, group) -> list[Event]:
    """Split a fleeing group's immobile living members into a stay-behind group.

    Fleeing is movement, and a member who cannot move cannot run. The runners keep
    the original group, its flags, and the shared group bundle they carry off
    ("routed ones flee with theirs"). The helpless become a fresh non-fleeing
    group where the group fled from, at the current distance, with their individual
    treasure bundles still on them. Dead members also stay in the runners' group
    record, because the code that classifies the outcome and drops loot reads
    the `dead` condition before any group flag, so that code sees no change.
    """
    from osrlib.crawl.encounter import EncounterGroup

    left_ids = [monster.id for monster in _living_monsters(session, group) if cannot_move(monster)]
    if not left_ids:
        return []
    stay_behind = EncounterGroup(
        id=session.allocator.allocate("group"),
        label=group.label,
        label_plural=group.label_plural,
        monster_ids=left_ids,
        distance_feet=group.distance_feet,
    )
    for monster_id in left_ids:
        bundle = group.member_treasure.pop(monster_id, None)
        if bundle is not None:
            stay_behind.member_treasure[monster_id] = bundle
    group.monster_ids = [monster_id for monster_id in group.monster_ids if monster_id not in set(left_ids)]
    session.encounter.groups.append(stay_behind)
    _inherit_morale(session, group, stay_behind)
    _note_split(session, group, stay_behind)
    return [
        MonstersLeftBehindEvent(
            group_id=stay_behind.id,
            source_group_id=group.id,
            label=stay_behind.label,
            label_plural=stay_behind.label_plural,
            count=len(left_ids),
            monster_ids=tuple(left_ids),
            distance_feet=_split_distance(session, stay_behind),
            source_count=_living_count(session, group),
        )
    ]


def _run_clear(session, group) -> list[Event]:
    """Take a group that runs out of the encounter at once, and return the events.

    Its living members who can't move stay behind as a group of their own (see `_leave_helpless_behind`). A group
    that doesn't run, that has got away, or that has no living member able to move stays, and the list is empty. The
    call draws nothing.
    """
    living = _living_monsters(session, group)
    if group.fled or not _group_runs(session, group) or all(cannot_move(monster) for monster in living):
        return []
    events = _leave_helpless_behind(session, group)
    _mark_fled(session, group)
    return [*events, MonsterEscapedEvent(group_id=group.id, **_group_fields(session, group))]


def _shaken(combatant) -> bool:
    """Whether a monster or NPC adventurer is turned or afraid, so it runs from the party and harms no one.

    Fear is `_afraid`, the one test the party's side reads too (see `_fleeing_rejection`). The two sides differ on
    purpose in what the fear makes them do: a monster's group splits and the frightened members run out of the
    fight, while a party member, whom a player controls, has to declare a retreat each round and stays in it.
    """
    return has_condition(combatant, Condition.TURNED) or _party_members._afraid(combatant)


def _split_off_shaken(session) -> list[Event]:
    """Move the turned and afraid members of each group that isn't wholly shaken into a new group.

    The OSE SRD's turned undead "flee from the cleric's presence if possible, and will not harm
    the cleric", and creatures caught by a wand of fear "will flee from the wielder of the wand at
    maximum speed". A group whose living members are all turned or afraid already runs as a whole, so
    this splits only a group that still has a living member who is neither turned nor afraid.

    The turned and afraid members of such a group become one new group at the same distance, with
    the same label. Each one takes the treasure it carries, because monsters that flee take their
    treasure with them. The group's shared bundle stays with the members who fight on, so it drops
    only when they're all slain. The new group's living members are all shaken, so it runs as a
    whole: the monster block moves it away, and leaves behind a member who can't move, and a pursuit
    doesn't count it as a pursuer. The members who fight on stay in the original group, so its id
    and its registered policy don't change. Dead members stay in the original group's record, as in
    `_leave_helpless_behind`. When the turning or the fear on a member of the new group ends, the
    member stays in the new group, which fights or pursues again as a group of its own once a
    living member is neither turned nor afraid. The split draws nothing.

    The session calls this when a battle starts, after each turning, device use, scroll, and cast
    in the party's magic phase, at the top of each monster block, before each encounter round or
    pursuit round that a party command takes outside a battle, and at the start of `end_encounter`.
    The monster block's call catches a group that becomes partly shaken later, like a group of
    turned and afraid members after the fear on one of them ends. The call in `end_encounter`
    catches a partly shaken group in a session restored from an older save.
    """
    from osrlib.crawl.encounter import EncounterGroup

    events: list[Event] = []
    for group in list(session.encounter.groups):
        if group.fled or group.fleeing or _group_all_shaken(session, group):
            continue
        shaken_ids = [monster.id for monster in _living_monsters(session, group) if _shaken(monster)]
        if not shaken_ids:
            continue
        runners = EncounterGroup(
            id=session.allocator.allocate("group"),
            label=group.label,
            label_plural=group.label_plural,
            monster_ids=shaken_ids,
            distance_feet=group.distance_feet,
        )
        for monster_id in shaken_ids:
            bundle = group.member_treasure.pop(monster_id, None)
            if bundle is not None:
                runners.member_treasure[monster_id] = bundle
        group.monster_ids = [monster_id for monster_id in group.monster_ids if monster_id not in set(shaken_ids)]
        session.encounter.groups.append(runners)
        _inherit_morale(session, group, runners)
        _note_split(session, group, runners)
        events.append(
            MonsterFledEvent(
                code="battle.side.fled",
                group_id=runners.id,
                source_group_id=group.id,
                monster_ids=tuple(shaken_ids),
                distance_feet=_split_distance(session, runners),
                **_group_fields(session, runners),
                source_count=_living_count(session, group),
            )
        )
    return events


def _side_members(session, *, leaving_out: str | None = None) -> list:
    """The members of the monsters' side, for its morale triggers: every member of every group in the encounter.

    The side is what initiative treats as the monsters' side, so a group of NPC adventurers is on it too. A group
    that has fled, a group that split off afraid or turned, and a group that joined the battle by a spawn all count,
    and so do their dead. A member of a fled group counts as not incapacitated. `leaving_out` names a group whose
    members don't count.
    """
    return [
        session.combatant(monster_id)
        for group in session.encounter.groups
        if group.id != leaving_out
        for monster_id in group.monster_ids
    ]


def _note_side_triggers(session, group) -> None:
    """Record, for a group that joins a running battle, the side's triggers that already hold without it.

    "The first time one of their number is killed in battle" happened before the group came, so the group doesn't
    check for it. A trigger that first holds after the group has joined, it checks as every other group does.
    """
    state = session.battle
    held = morale_triggers(_side_members(session, leaving_out=group.id))
    if state is not None and held:
        state.morale_acted[group.id] = held


def _held_twice(group) -> bool:
    """Whether a group has held two morale checks in this encounter, so it fights until killed.

    The OSE SRD says "If a monster makes two successful morale checks in an encounter, it will fight until killed".
    The count is [`EncounterGroup.morale_checks_held`][osrlib.crawl.encounter.EncounterGroup.morale_checks_held],
    which lasts for the whole encounter, so it holds in every battle with the group and in a chase between them. Such
    a group makes no further check, and a morale score of 2 doesn't send it away or stop it pursuing. The call draws
    nothing.
    """
    return group.morale_checks_held >= 2


def _inherit_morale(session, source, group) -> None:
    """Give a group that splits off `source` the morale record of `source`: the triggers checked and the checks held.

    Its members made those checks as part of `source`, so they don't check again for the same trigger, and two
    checks held before the split still count toward the SRD's "Two successes". It keeps the referee's ruling on
    `source` too (see `EncounterGroup.morale_ruling`).
    """
    group.morale_ruling = source.morale_ruling
    group.morale_checks_held = source.morale_checks_held
    state = session.battle
    if state is None:
        return
    if source.id in state.morale_acted:
        state.morale_acted[group.id] = list(state.morale_acted[source.id])
    if source.id in state.morale.passed:
        state.morale.passed[group.id] = state.morale.passed[source.id]


def _engaged_in_melee(session, group) -> bool:
    """Whether a group counts as engaged in melee, for a morale alternate whose condition is `"in melee"`.

    The driver ant's entry says "Attack relentlessly, once they are engaged in melee (morale 12)." A group is engaged
    once one of its monsters has made a melee attack in this battle (`BattleState.fought_in_melee`), once a party
    member has made a melee attack on one of its monsters (`BattleState.melee_engagements`), or while it stands
    within 5' of a living member. The records are by monster, so a group that splits off keeps them.
    """
    members = set(group.monster_ids)
    if members.intersection(session.battle.fought_in_melee):
        return True
    if any(members.intersection(fought) for fought in session.battle.melee_engagements.values()):
        return True
    return _nearest_member_distance(session, group) <= MELEE_RANGE_FEET


def _pack_holds(session, template_id: str) -> bool:
    """Whether a pack is still large enough for a morale alternate whose condition is `"in larger packs"`.

    The wolf's entry says "Packs of 4 or more wolves have morale 8. If the pack is reduced to less than 50% of its
    original size, this morale bonus is lost." The pack is every member of the monster side with the template, in
    every group of the encounter, and its original size counts the dead. It holds while the pack started with 4 or
    more, and the members that are neither dead nor in a fled group are at least half that start.
    """
    pack = [
        (group, session.combatant(monster_id))
        for group in session.encounter.groups
        for monster_id in group.monster_ids
        if getattr(getattr(session.combatant(monster_id), "template", None), "id", None) == template_id
    ]
    standing = sum(1 for group, member in pack if not group.fled and not has_condition(member, Condition.DEAD))
    return len(pack) >= 4 and standing * 2 >= len(pack)


_LEADER_CONDITIONS = frozenset({"with leader", "with king", "with chieftain", "in sight of leader or chieftain"})
"""The morale alternate conditions that hold while the group's keyed leader stands (see `_led`).

The OSE SRD's orc, dwarf, and elf have "with leader", the goblin and the hobgoblin "with king", the kobold "with
chieftain", and the gnome "in sight of leader or chieftain". osrlib reads the gnome's "in sight of" as the leader's
presence in the encounter, because an abstract battle has no line of sight between monsters.
"""


def _keyed_line(session, group) -> tuple[Any, int] | None:
    """The keyed encounter and the line index that `group`'s monsters came from, or `None` for a group of no line.

    A group of a keyed area's encounter finds its line in the area's record, `DungeonState.keyed_groups`, by its
    first monster. A group that a spawn added, a wandering group, and a record from an older save have no line.
    """
    from osrlib.crawl._feature_handles import _area_at_ref

    area_ref = session.encounter.area_ref
    if area_ref is None:
        return None
    record = session.dungeon_state.keyed_groups.get(area_ref)
    if not record:
        return None
    first = group.monster_ids[0]
    kept = next((kept for kept in record if first in kept.monster_ids), None)
    parsed = _area_at_ref(session, area_ref)
    if kept is None or kept.line is None or parsed is None or parsed[2].encounter is None:
        return None
    return parsed[2].encounter, kept.line


def _led(session, group) -> bool:
    """Whether a group's keyed leader still stands, for a morale alternate in `_LEADER_CONDITIONS`.

    The group's line has to name a `KeyedMonster.leader_line`. The leader stands while a monster of that line, by
    the area's record, isn't dead and is in a group of the encounter that hasn't fled and doesn't run, by the test
    `_group_runs` makes: a group that failed morale, or whose living members are all turned or afraid, runs. The call
    draws nothing.
    """
    keyed = _keyed_line(session, group)
    if keyed is None:
        return False
    encounter, line = keyed
    leader_line = encounter.monsters[line].leader_line
    if leader_line is None:
        return False
    record = session.dungeon_state.keyed_groups[session.encounter.area_ref]
    leaders = {monster_id for kept in record if kept.line == leader_line for monster_id in kept.monster_ids}
    return any(
        monster_id in leaders and not has_condition(session.combatant(monster_id), Condition.DEAD)
        for other in session.encounter.groups
        if not other.fled and not _group_runs(session, other)
        for monster_id in other.monster_ids
    )


def _in_lair(session, group) -> bool:
    """Whether a group is met in its lair, for a morale alternate whose condition is `"in lair"`.

    That holds for a group of a keyed area's own monsters when the area's encounter sets `KeyedEncounter.in_lair`. A
    group that a spawn added has no line in the area's record, so it isn't. The call draws nothing.
    """
    keyed = _keyed_line(session, group)
    return keyed is not None and keyed[0].in_lair


def _morale_score_now(session, group, fire_damaged) -> int:
    """The score a group checks morale against now: a referee's ruling, an alternate whose condition holds, or its own.

    A ruling (`EncounterGroup.morale_ruling`) overrides the template's score and every alternate. Otherwise the
    alternates of the template of the group's first monster are read in their order, and the last one whose
    condition holds wins. The conditions the battle decides are fear of fire (fire or acid damaged the group this
    round, see `_note_fire`), `"in melee"` (see `_engaged_in_melee`), `"in larger packs"` (see `_pack_holds`), the
    leader conditions in `_LEADER_CONDITIONS` (see `_led`), and `"in lair"` (see `_in_lair`). An alternate with any
    other condition doesn't apply. The call draws nothing.
    """
    score = _group_morale_score(session, group)
    assert score is not None, "_group_morale checks the group has a score"
    if group.morale_ruling is not None:
        return score
    first = session.combatant(group.monster_ids[0])
    for alternate in getattr(getattr(first, "template", None), "morale_alternates", ()):
        if "fire" in alternate.condition and group.id in fire_damaged:
            score = alternate.score
        elif alternate.condition == "in melee" and _engaged_in_melee(session, group):
            score = alternate.score
        elif alternate.condition == "in larger packs" and _pack_holds(session, first.template.id):
            score = alternate.score
        elif alternate.condition in _LEADER_CONDITIONS and _led(session, group):
            score = alternate.score
        elif alternate.condition == "in lair" and _in_lair(session, group):
            score = alternate.score
    return score


def _group_morale(session, group, fire_damaged) -> list[Event]:
    """Check a group's morale automatically, running the kernel's triggers through the per-battle tracker.

    The tracker starts each battle from the checks the group has held in the encounter
    (`EncounterGroup.morale_checks_held`), and each check it counts goes back to that field, so a group that held two
    checks in an earlier battle of the same encounter makes no check (see `_held_twice`).

    The triggers are the monster side's, counted over every group in the encounter (see `_side_members`), and each
    group checks once for each trigger with its own morale score and modifier. A group with no member awake, or one
    that's running, checks later, as below.

    The score comes from `_morale_score_now`: a referee's ruling, or an alternate whose condition holds, such as
    fear of fire, `"in melee"`, `"in larger packs"`, a leader's presence, or the lair, or else the template's. The
    spell morale modifier applies under the usual morale-modifier rule.

    A group that's already running makes no check, whether it failed morale or its
    living members are all turned or afraid. Its triggers stay pending. If the fear
    on its members ends and it stops running, it checks them then.
    """
    state = session.battle
    score = _group_morale_score(session, group)
    if score is None or group.fleeing or _group_all_shaken(session, group):
        return []
    if all(incapacitated(member) for member in _opponents(session, group)):
        # Nobody can decide whether to keep fighting. Leave the triggers pending until an opponent can act.
        return []
    triggers = morale_triggers(_side_members(session))
    acted = state.morale_acted.setdefault(group.id, [])
    events: list[Event] = []
    for trigger in triggers:
        if trigger in acted:
            continue
        acted.append(trigger)
        effective = _morale_score_now(session, group, fire_damaged)
        first = session.combatant(group.monster_ids[0])
        modifier = morale_modifier(first)
        if group.morale_checks_held > state.morale.passed.get(group.id, 0):
            # The group held these checks in an earlier battle of the same encounter.
            state.morale.passed[group.id] = group.morale_checks_held
        result = state.morale.check(group.id, effective, modifier=modifier, stream=session.streams.get(COMBAT_STREAM))
        if result is None:
            continue
        group.morale_checks_held = state.morale.passed.get(group.id, 0)
        events.extend(result.events)
        if not result.held:
            group.fleeing = True
            events.append(MonsterFledEvent(code="battle.side.fled", group_id=group.id, **_group_fields(session, group)))
            break
    return events


def _confused_overrides(session, group, *, retreating: Collection[str] = frozenset()) -> list[Event]:
    """The confusion check the round handler runs each round: the 2d6 behavior roll of each member acting by the table.

    The group's members can be monsters or NPC adventurers. Their save for the round came at the round's start
    (see `_confusion_saves`), on the magic stream, and one that made it acts by its policy, so it's skipped here.
    The behavior roll (see `_confused_behaviour`) and its pick of a
    target in its group run on the combat stream. The round handler makes these rolls,
    distinct from the ledger's tick-time effects. A confused monster's attack on a party member in
    `retreating` gets the retreat's +2 and ignores the shield, as every attack on that member does.

    A confused member who can't act makes no roll, as a confused party member makes none. One whose state refuses an
    attack, such as a weakened or blind one, rolls its behaviour and then makes no pick and no attack (see
    `_cannot_attack`). Only a confused member with a place to strike can attack the party (see
    `_has_melee_place`). One without a place that rolls
    an attack on the party makes no pick and attacks no one. An attack on another member of the group
    needs no place in the front rank, and it picks among the group's other living, visible members. The pick of a
    party member passes over a thief hiding unseen while it can pick another member (see `_passing_over_hidden`), and
    an attack on a hiding member ends the attempt.

    The behaviour roll is the monster's action for the round, whatever it gives. The call runs at the start of the
    group's turn, before any of the group's actions, and `_ready` skips every action a policy chose for a monster that
    acts by the table, so the roll is the only thing such a monster does that round.
    """
    events: list[Event] = []
    for monster in _opponents(session, group):
        if incapacitated(monster) or not _by_table(session, monster):
            continue
        outcome = _confused_behaviour(session, monster)
        if outcome == "attack_caster_group":
            if not _has_melee_place(session, monster, group):
                continue
            pool = _seen(session, _reachable_front_rank(group, _placement(session)))
            targets = _passing_over_hidden(session, _reachable_targets(session, monster, pool))
            if targets:
                target = targets[session.streams.get(COMBAT_STREAM).randbelow(len(targets))]
                _stop_hiding(session, target.id)
                blow = _resolve_melee(session, monster, target, group, retreating=target.id in retreating)
                events.extend(blow)
                events.extend(_end_attacker_invisibility(session, monster, blow))
        elif outcome == "attack_own_group":
            fellows = [
                other
                for other in _living_monsters(session, group)
                if other.id != monster.id and not has_condition(other, Condition.INVISIBLE)
            ]
            if fellows:
                target = fellows[session.streams.get(COMBAT_STREAM).randbelow(len(fellows))]
                blow = _resolve_melee(session, monster, target, group, retreating=False)
                blow.extend(_end_attacker_invisibility(session, monster, blow))
                events.extend(_blow_unseen(session, group, blow))
        # no_action: the confused creature babbles.
    return events


_BLOW_EVENTS = (
    AttackRolledEvent,
    DamageDealtEvent,
    DamageAbsorbedEvent,
    MirrorImageDestroyedEvent,
    SavingThrowRolledEvent,
    EquipmentDestroyedEvent,
    LevelDrainedEvent,
)
"""The events of a blow that `_blow_unseen` gives the referee alone: the attack, what it did, and the saves it
called for."""


def _blow_unseen(session, group, events: list[Event]) -> list[Event]:
    """Give the referee alone the events of a blow between two creatures of `group` when the party can't see the group.

    A confused creature that attacks a fellow does so where the players can see it only while a member sees the
    group (see `_group_sight`), so its attack, damage, and saving throw events are the referee's when no member does
    (#618). A death the blow causes stays with the players, because the player view shows each slain creature as
    defeated. Condition events follow the rule of `_withhold_unseen`. The call takes no draw.
    """
    if _group_sight(session, group, _placement(session))[1]:
        return events
    return [
        event.model_copy(update={"visibility": Visibility.REFEREE})
        if isinstance(event, _BLOW_EVENTS) and event.visibility is Visibility.PLAYER
        else event
        for event in events
    ]


def _confused_behaviour(session, creature) -> str:
    """Roll what a creature acting by the confusion table does this round, and return the outcome.

    The dice and the table are the effect's params, and the roll is on the combat stream. An abstract battle and a
    tactical one both make the roll here, for party members, monsters, and NPC adventurers, and each finds the target
    of an attack by its own geometry. Two kinds of creature can't make the attack they roll, so they get `no_action`:
    one whose state refuses an attack (see `_cannot_attack`), and a sprite, whose only attack is the curse it can't
    make alone. Both still make the roll. A creature whose condition has no effect behind it has no table, so it gets
    `no_action` and no roll.
    """
    effects = _confusion_effects(session, creature)
    if not effects:
        return "no_action"
    params = effects[0].definition.params
    total = roll(_confusion_behaviour_dice(params), session.streams.get(COMBAT_STREAM)).total
    outcome = _behaviour_outcome(params, total)
    if outcome in ("attack_caster_group", "attack_own_group"):
        jointly = (
            isinstance(creature, MonsterInstance)
            and bool(creature.template.attacks)
            and _worked_jointly(creature, creature.template.attacks[0])
        )
        if jointly or _cannot_attack(session, creature):
            return "no_action"
    return outcome


def _confusion_effects(session, creature) -> list:
    """The effects that confuse the creature, in the order they were attached. The first one's params rule."""
    return [
        effect for effect in session.ledger.active_on(creature.id) if effect.definition.condition is Condition.CONFUSED
    ]


def _confusion_round(session):
    """The open round of a tactical battle, which records the round's confusion saves, or `None` in any other case.

    A tactical round is saved between commands, so it stores who has settled the round's save and who made it. An
    abstract round resolves inside one command, so the session's `_confusion_checked` and `_free_will` hold them.
    """
    grid = session.battle.grid if session.battle is not None else None
    return grid.round if grid is not None else None


def _has_free_will(session, creature_id: str | None) -> bool:
    """Whether a confused creature made this round's saving throw. The call reads state and takes no draw."""
    round_ = _confusion_round(session)
    return creature_id in (session._free_will if round_ is None else round_.free_will)


def _confusion_settled(session, creature_id: str) -> bool:
    """Whether a creature's confusion save for this round has been settled, made or not. The call takes no draw."""
    round_ = _confusion_round(session)
    return creature_id in (session._confusion_checked if round_ is None else round_.confusion_checked)


def _by_table(session, creature) -> bool:
    """Whether a confused creature acts by the confusion behaviour table this round, not by its own will.

    That's a confused creature who didn't make this round's saving throw (see `_confusion_saves`), either because the
    save failed or because the creature gets none. A creature that made it acts with free will for the round, as the
    OSE SRD's Confusion page says. Between rounds, every confused creature acts by the table. The call reads state and
    takes no draw.
    """
    return has_condition(creature, Condition.CONFUSED) and not _has_free_will(session, getattr(creature, "id", None))


def _confusion_saves(session, *, party: bool) -> list[Event]:
    """Make each confused combatant's saving throw for the round, at the round's start, and record who made it.

    The OSE SRD's Confusion page says "Subjects of 2+1 HD or greater: May save versus spells each round to resist the
    spell's effect, acting with free will that round if they make the save." Both sides take the save by this one
    rule, before anyone acts or chooses, so a monster's policy and an NPC's declaration already know who acts freely.
    The saves come in marching order for the party when `party` is true, then in each acting group's order, on the
    magic stream. A group acts when it hasn't fled, isn't running, and isn't held by the party's surprise. A creature
    makes the save when it's confused, can act, and qualifies by `_confusion_resaves`. A save that passes gives free
    will for this round only: the effect stays, and the creature saves again next round, until the spell's duration
    runs out. The ids of those who passed go in `session._free_will`, which `_by_table` reads and the round handler
    clears when the round ends.

    Every party member and monster that is confused now goes in `session._confusion_checked`, whether or not it
    saved, so `_late_confusion_saves` gives a save later in the round only to a creature the confusion takes hold of
    after this point.
    """
    combatants: list = list(session.party.living_members()) if party else []
    state = session.battle
    if state is None or state.monsters_hold_rounds == 0:
        for group in session.encounter.groups:
            if group.fled or group.fleeing or _group_all_shaken(session, group):
                continue
            combatants.extend(_opponents(session, group))
    session._free_will = frozenset()
    everyone = [
        *session.party.members,
        *(session.combatant(i) for g in session.encounter.groups for i in g.monster_ids),
    ]
    session._confusion_checked = frozenset(
        creature.id for creature in everyone if has_condition(creature, Condition.CONFUSED)
    )
    return _confusion_round_saves(session, combatants)


def _late_confusion_saves(session, creatures) -> list[Event]:
    """Give the round's confusion save to each creature that became confused during the round and hasn't acted yet.

    The OSE SRD's Confusion page gives the save "each round", so a combatant that the confusion takes hold of after
    the round's start (see `_confusion_saves`), such as a party member confused by an NPC adventurer whose side acted
    first, makes the round's save before it acts, by the same rule, and acts with free will that round if it makes
    it. The SRD doesn't say when such a creature saves, so the timing is osrlib's reading: the round handler calls
    this with the creatures about to act at the start of the party's block, before each member's magic in the magic
    step, after the magic step for the members whose declaration hasn't resolved, at the start of each monster
    group's turn, and before the slow attacks at the end of the round. A creature that has already acted that round
    isn't among them and needs no save. Each creature gets at most one save a round,
    because the call records it as settled (see `_confusion_settled`). A tactical battle makes every confusion save
    here, the ones at the round's start included (see `_tactical_confusion`). The saves draw on the magic stream, so
    only a round in which confusion takes hold before a confused creature of 2+1 HD or more acts makes a draw it
    didn't make before.
    """
    fresh = [
        creature
        for creature in creatures
        if has_condition(creature, Condition.CONFUSED) and not _confusion_settled(session, creature.id)
    ]
    if not fresh:
        return []
    round_ = _confusion_round(session)
    if round_ is None:
        session._confusion_checked = session._confusion_checked | {creature.id for creature in fresh}
    else:
        round_.confusion_checked = [*round_.confusion_checked, *(creature.id for creature in fresh)]
    return _confusion_round_saves(session, fresh)


def _confusion_round_saves(session, creatures) -> list[Event]:
    """Make the round's confusion save for each creature in order, and record those who pass.

    They go in `session._free_will`, or in the open round of a tactical battle (see `_confusion_round`).
    A creature makes the save when it's confused, can act, and qualifies by `_confusion_resaves`, on the magic stream.
    """
    events: list[Event] = []
    free: list[str] = []
    for creature in creatures:
        if incapacitated(creature):
            continue
        effects = _confusion_effects(session, creature)
        if not effects or not _confusion_resaves(creature, effects[0].definition.params):
            continue
        save = saving_throw(
            creature,
            _confusion_resave_category(effects[0].definition.params),
            magical=True,
            stream=session.streams.get(MAGIC_STREAM),
        )
        events.extend(save.events)
        if save.passed:
            free.append(creature.id)
    round_ = _confusion_round(session)
    if round_ is None:
        session._free_will = session._free_will.union(free)
    elif free:
        round_.free_will = [*round_.free_will, *free]
    return events


def _confusion_resaves(confused, params: Mapping[str, Any]) -> bool:
    """Whether a confused creature gets a saving throw this round to shake off the confusion.

    A monster qualifies by the Hit Dice it has left, so a drained monster can lose the re-save. A monster of 2 HD
    with a bonus to its Hit Dice qualifies too when the params say so. A character, a party member or an NPC
    adventurer, counts their level as their Hit Dice.
    """
    resave_min = _confusion_resave_hd_min(params)
    template = getattr(confused, "template", None)
    if template is None:
        return confused.level >= resave_min
    hd_count = confused.hit_dice_count
    return hd_count >= resave_min or (
        _flag_param(params, "resave_at_hd_count_2_with_bonus") and hd_count == 2 and template.hit_dice.modifier > 0
    )


def _behaviour_outcome(params, total: int) -> str:
    for low, high, outcome in _behaviour_bands(params):
        if low <= total <= high:
            return outcome
    return "no_action"


_UNROLLED_ATTACK_NAMES = frozenset({"gaze", "breath"})
"""Attack names that battle never rolls as attacks, in any routine.

`_resolve_gazes` resolves a petrifying gaze once a round, and a `"breath"` action resolves a breath
weapon. The referee handles any other gaze or breath.
"""


def _resolve_monster_melee(
    session,
    monster,
    target,
    group,
    *,
    retreating: bool,
    routine: int | None = None,
    retarget: Callable[[Any], tuple[Any, bool, int] | None] | None = None,
) -> list[Event]:
    """Resolve one of a monster's attack routines at 5', with what each hit does beyond damage.

    `group` is the monster's group, which decides the target's rank-mates for a ring of protection (see
    `_ally_protection_bonus`). `routine` is an index into the template's `attacks`. None resolves the first
    routine, as a confused monster's attack does. An index out of range, negative included, resolves nothing, and
    so does a `SPECIAL` routine. `retarget`, when given, can move the routine's later attacks to another member (see
    `_routine_retarget`). See `_resolve_routine` for the rest.
    """
    chosen = _routine(monster, routine)
    if chosen is None:
        return []
    return _resolve_routine(
        session,
        monster,
        target,
        chosen,
        distance_feet=MELEE_RANGE_FEET,
        retreating=retreating,
        # Only a monster that hates the sun reads the members' places for the penalty.
        sun_penalty=_sun_penalty(session, monster, group, _placement(session)) if _hates_the_sun(monster) else 0,
        ally_ac_bonus=_ally_protection_bonus(session, target, group),
        retarget=retarget,
    )


def _resolve_monster_shot(
    session,
    monster,
    target,
    group,
    geometry: _Geometry,
    *,
    retreating: bool,
    routine: int | None,
    ally_ac_bonus: int,
) -> list[Event]:
    """Resolve a monster's ranged attack routine against one target, at the target's own distance to the group.

    The distance and the light that decides the sun penalty are measured in `geometry`, and `ally_ac_bonus` is the AC
    bonus a rank-mate's ring gives the target (see `_ally_protection_bonus`). `_ready` has checked the routine and the
    target (see `_shot_rejected`). See `_resolve_routine` for the rest.
    """
    chosen = _routine(monster, routine)
    if chosen is None:
        return []
    return _resolve_routine(
        session,
        monster,
        target,
        chosen,
        distance_feet=geometry.distance(target.id, group),
        retreating=retreating,
        sun_penalty=_sun_penalty(session, monster, group, geometry),
        ally_ac_bonus=ally_ac_bonus,
    )


def _resolve_routine(
    session,
    monster,
    target,
    chosen: AttackRoutine,
    *,
    distance_feet: int,
    retreating: bool,
    sun_penalty: int,
    ally_ac_bonus: int,
    retarget: Callable[[Any], tuple[Any, bool, int] | None] | None = None,
    behind_target: bool = False,
) -> list[Event]:
    """Resolve each attack of one routine at `distance_feet`, with what each hit does.

    The caller measures what depends on where the combatants stand. `sun_penalty` is the monster's attack penalty in
    daylight (see `_sun_penalty`), and `ally_ac_bonus` is the AC bonus a rank-mate's ring gives `target` (see
    `_ally_protection_bonus`). The attacks go to `target`. When `retarget` is given, the routine asks it before each
    attack after the first, and the attack and the ones after it go to the member it returns, exposed by a retreat
    or not and with the ring bonus it gives that member (see `_routine_retarget`). An attack in
    `_UNROLLED_ATTACK_NAMES` takes no attack roll. Past 5', an attack with a `range_feet` is a missile, so it takes
    no range modifier and doesn't hit a helpless target automatically (see `resolve_attack`), and one with
    `small_missile` is stopped by *protection from normal missiles*. Within 5' it's a blow in melee. An attack with a
    `supply` spends one missile for each attack it makes, an attack on a mirror image included, and makes no more
    once the supply is out. The attacks stop when their target dies. `behind_target` says the attacks come from
    behind, so the target's shield doesn't count, as a tactical battle's rear arc gives it.
    """
    events: list[Event] = []
    first = True
    for attack in chosen.attacks:
        if attack.name in _UNROLLED_ATTACK_NAMES:
            continue
        for _ in range(attack.count):
            if has_condition(target, Condition.DEAD):
                return events
            if retarget is not None and not first:
                turned = retarget(target)
                if turned is not None:
                    target, retreating, ally_ac_bonus = turned
            first = False
            if attack.supply is not None:
                left = _missiles_left(monster, session.clock.days)
                if left is None or left < 1:
                    break
                _spend_missile(monster, session.clock.days)
            if session.ledger.active_on(getattr(target, "id", ""), "mirror_image"):
                # Each incoming attack pops an image instead of resolving (RAW).
                events.extend(
                    pop_mirror_image(
                        session.ledger,
                        target.id,
                        registry=session.registry(),
                        clock=session.clock,
                        attacker_id=monster.id,
                    )
                )
                continue
            context = AttackContext(
                range_scale=_range_scale(session),
                distance_feet=distance_feet,
                situational_modifier=_gazer_bonus(monster, target) + sun_penalty + _attack_penalty(monster),
                defender_retreating=retreating,
                defender_ally_ac_bonus=ally_ac_bonus,
                monster_missile=attack.small_missile and distance_feet > MELEE_RANGE_FEET,
                attacker_large=_template_large(monster),
                behind_target=behind_target,
            )
            result = resolve_attack(
                monster,
                target,
                attack,
                context=context,
                ruleset=session.ruleset,
                stream=session.streams.get(COMBAT_STREAM),
                clock=session.clock,
            )
            events.extend(result.events)
            if result.attack_roll.hit and not result.absorbed:
                events.extend(_apply_hit_effects(session, monster, target, attack))
            events.extend(_identify_worn_items(session, target))
    return events


def _template_large(monster) -> bool:
    """Whether a monster's template says it's larger than human-sized (see `MonsterTemplate.large`).

    An NPC adventurer is a character, and characters are human-sized or smaller, so it's never large.
    """
    template = getattr(monster, "template", None)
    return bool(getattr(template, "large", False))


def _routine(monster: MonsterInstance, routine: int | None) -> AttackRoutine | None:
    """Return the attack routine a monster's melee makes, or None when the session rolls nothing for it.

    `routine` is an index into the template's `attacks`, and None means the first routine. The session rolls nothing
    for an index out of range, negative included, for a `SPECIAL` routine, or for a curse the monster makes only with
    its fellows (see `_worked_jointly`).
    """
    routines = monster.template.attacks
    index = 0 if routine is None else routine
    if not 0 <= index < len(routines) or routines[index].use is RoutineUse.SPECIAL:
        return None
    if _worked_jointly(monster, routines[index]):
        return None
    return routines[index]


def _worked_jointly(monster: MonsterInstance, routine: AttackRoutine) -> bool:
    """Whether a routine is the curse the monster works only with its fellows, so the session rolls nothing for it.

    That's a routine with an attack whose `effects` list `curse`, by a monster whose `curse` ability isn't manual, as
    the sprite's "1 × spell (curse)" is. The Sprite page says "Five sprites can collectively curse a target (no attack
    roll; save versus spells)", so a lone sprite's attack roll with the spell isn't play. The `curse` action is the
    only way the curse is made. The call draws nothing.
    """
    return _curse_ability(monster) is not None and any("curse" in attack.effects for attack in routine.attacks)


def _ranged_routine(chosen: AttackRoutine | None) -> bool:
    """Whether every attack of the routine has a `range_feet`, so the monster can make it from where it stands."""
    return chosen is not None and all(attack.range_feet is not None for attack in chosen.attacks)


def _shot_rejected(session, monster, target, group, geometry: _Geometry, routine: int | None) -> bool:
    """Whether the session refuses a monster's `shoot` with this routine at this target, as the action comes up.

    The routine is one `_routine` resolves and `_ranged_routine` accepts, the target stands farther than 5' from the
    group in `geometry`, and each attack in it passes `validate_attack` at that distance: the monster isn't weakened
    or blind, and the target stands within the attack's `range_feet`. An attack with a `supply` needs a missile left
    today. A shot can come up within 5' when another monster's close moved the group first, and the session skips it
    then, because an attack within 5' is a blow in melee. The call reads state and takes no draw.
    """
    chosen = _routine(monster, routine)
    if not _ranged_routine(chosen):
        return True
    assert chosen is not None
    distance = geometry.distance(target.id, group)
    if distance <= MELEE_RANGE_FEET:
        return True
    context = AttackContext(range_scale=_range_scale(session), distance_feet=distance)
    for attack in chosen.attacks:
        if validate_attack(monster, target, attack, context, ruleset=session.ruleset):
            return True
        if attack.supply is not None and (_missiles_left(monster, session.clock.days) or 0) < 1:
            return True
    return False


_HULL_DAMAGE_SUFFIX = "_hull_damage"
"""The ending of an attack effect's tag that damages a vessel's hull, such as the giant squid's `1d10_hull_damage`.

A hit on a creature emits no `HitEffectDueEvent` for it, because only a ship has a hull.
"""

_HIT_EFFECT_KINDS = frozenset({"paralysis", "poison", "disease", "energy_drain", "petrification", "blindness"})
"""The attack effects battle applies when a monster hits. The adaptations register lists the others."""


def _apply_hit_effects(session, monster, target, attack: MonsterAttack) -> list[Event]:
    """Apply each effect a monster's attack lists to the target the attack hit, or say that it's the referee's.

    The effects apply once for each hit, so a target hit by two paralysing claws saves twice. A dead
    or petrified target takes none of them. For an effect the session doesn't apply (see `_hit_ability`), other than
    damage to a ship's hull (see `_HULL_DAMAGE_SUFFIX`), a referee-visibility `HitEffectDueEvent` names the monster,
    the target, the attack, and the effect's tag, and nothing is drawn.
    """
    events: list[Event] = []
    for kind in attack.effects:
        if has_condition(target, Condition.DEAD) or has_condition(target, Condition.PETRIFIED):
            break
        ability = _hit_ability(monster, kind)
        if ability is not None:
            events.extend(_apply_hit_effect(session, monster, target, kind, ability.params))
        elif kind.endswith(_HULL_DAMAGE_SUFFIX):
            continue  # damage to a vessel's hull, and a creature has no hull
        else:
            events.append(
                HitEffectDueEvent(monster_id=monster.id, target_id=target.id, attack_name=attack.name, effect=kind)
            )
    return events


def _hit_ability(monster, kind: str) -> MonsterAbility | None:
    """Return the ability that contains an attack effect's parameters, or None when battle doesn't apply the effect.

    Battle applies a kind in `_HIT_EFFECT_KINDS` through the first ability with its tag that isn't manual and has
    the `touch` vector or no vector (see `_hit_effect_ability`). The basilisk has two `petrification` abilities.
    `_resolve_gazes` uses the one with the `gaze` vector, and a hit uses the other.
    """
    if kind not in _HIT_EFFECT_KINDS:
        return None
    return _hit_effect_ability(monster.template, kind)


def _apply_hit_effect(session, monster, target, kind: str, params: Mapping[str, Any]) -> list[Event]:
    """Apply one attack effect to the target, with the save the SRD gives for it.

    - `energy_drain` takes levels or Hit Dice through `resolve_energy_drain`. There's no save.
    - `disease` gives the target the disease in the ability's `kind` param, like mummy rot. There's no
      save, and only magic removes it.
    - `paralysis` makes the target save versus paralysis or be paralysed for the ability's duration.
      When the ability's `unaffected` list includes `elf`, a character whose class has
      `ghoul_paralysis_immunity` rolls no save and isn't paralysed.
    - `petrification` makes the target save versus paralysis, the category for petrification, or turn
      to stone.
    - `poison` makes the target save versus death, with the ability's `save_modifier`, or die. The
      target dies at once, or when the onset in the ability's params runs out.
    - `blindness`, the spitting cobra's spit, makes the target save versus death, the category for
      poison, or be blinded for good. The effect is permanent and isn't dispellable, and a target
      that's already blind saves again but gains nothing more.

    A target monster that's immune to the effect's condition rolls no save and takes nothing.
    Saves draw from the combat stream, rolled durations and onsets from the effects stream, and
    energy drain from the advancement stream.
    """
    if kind == "energy_drain":
        stream = session.streams.get(ADVANCEMENT_STREAM)
        if isinstance(target, MonsterInstance):
            return resolve_energy_drain(monster, target, stream=stream)
        return _spells._drain_character(
            session,
            target,
            lambda spells: resolve_energy_drain(monster, target, stream=stream, spell_catalog=spells),
        )
    if kind == "disease":
        return _attach_hit_effect(session, target, _disease_definition(params))
    category = SaveCategory.PARALYSIS
    modifier = 0
    condition: Condition
    definition: EffectDefinition | None
    if kind == "paralysis":
        if _spared_by_ghoul_immunity(target, params):
            return []
        condition = Condition.PARALYSED
        definition = _paralysis_definition(params)
    elif kind == "petrification":
        condition = Condition.PETRIFIED
        definition = EffectDefinition(kind="petrification", condition=condition, permanent=True)
    elif kind == "blindness":
        category = SaveCategory.DEATH
        condition = Condition.BLIND
        definition = EffectDefinition(kind="blindness", condition=condition, permanent=True, stacking="ignore")
    else:
        category = SaveCategory.DEATH
        modifier = _whole_number_param(params, "save_modifier")
        condition = Condition.POISONED
        definition = _poison_onset(params)
    defenses = getattr(getattr(target, "template", None), "defenses", None)
    if defenses is not None and condition in defenses.condition_immunities:
        return []
    save = saving_throw(target, category, modifier=modifier, source=monster, stream=session.streams.get(COMBAT_STREAM))
    events = list(save.events)
    if save.passed:
        return events
    if definition is None:
        # Only a poison with no onset gets here, so the death is a poison death.
        events.extend(kill(target, poison=kind == "poison"))
    else:
        events.extend(_attach_hit_effect(session, target, definition))
    return events


def _spared_by_ghoul_immunity(target, params: Mapping[str, Any]) -> bool:
    """Return whether the target is an elf and the paralysis ability's `unaffected` list includes elves.

    The elf's immunity is a class ability, `ghoul_paralysis_immunity`, so this function reads it from
    the character's class. The `unaffected` list also includes `larger_than_ogre`, but osrlib has no
    model of size, so no creature is spared for its size.
    """
    if not _spares_elves(params):
        return False
    definition = getattr(target, "definition", None)
    return definition is not None and any(ability.tag == "ghoul_paralysis_immunity" for ability in definition.abilities)


def _attach_hit_effect(session, target, definition: EffectDefinition) -> list[Event]:
    _, events = session.ledger.attach(
        definition,
        target.id,
        clock=session.clock,
        allocator=session.allocator,
        registry=session.registry(),
        stream=session.streams.get(EFFECTS_STREAM),
    )
    return events


def _petrifying_gaze(monster) -> MonsterAbility | None:
    """Return the monster's petrifying gaze, like the basilisk's or the medusa's, or None when it has none."""
    template = getattr(monster, "template", None)
    if template is None:
        return None
    for ability in template.abilities:
        if ability.tag == "petrification" and ability.params.get("vector") == "gaze" and not ability.manual:
            return ability
    return None


def _surprise_gaze(monster) -> bool:
    """Whether characters the monster surprises meet its gaze, as the basilisk's `surprise` ability says."""
    template = getattr(monster, "template", None)
    ability = template.ability("surprise") if template is not None else None
    return ability is not None and not ability.manual and _flag_param(ability.params, "meets_gaze")


def _resolve_gazes(session, group, *, free_round: bool, mirrored: Collection[str]) -> list[Event]:
    """Turn each gazer's petrifying gaze on the party, once a round.

    A gaze takes no attack roll and no action. Each uncharmed gazer that can act uses it
    before its group acts, whatever the policy then chooses for it. While the gazer's group is in
    melee, the gaze reaches the party's front rank, except the members in `mirrored`.
    `resolve_gaze` skips a character who is averting their eyes, is blind, or is incapacitated. It
    rolls a save versus paralysis on the combat stream for each of the others.

    The party's front rank here is the group's front rank within 5' of it (see `_reachable_front_rank`).
    While no member stands within 5' of the group, nobody meets the gaze.

    When the party was surprised, `_surprise_gazes` settled the basilisk's gaze at the opening.
    So in the monsters' free round (`free_round`), a gazer whose `surprise` ability has `meets_gaze`
    doesn't gaze again.
    """
    if not _reachable_front_rank(group, _placement(session)):
        return []
    events: list[Event] = []
    for monster in _opponents(session, group):
        if incapacitated(monster) or _petrifying_gaze(monster) is None:
            continue
        if free_round and session.encounter.party_surprised and _surprise_gaze(monster):
            continue
        front = _reachable_front_rank(group, _placement(session))
        engaged = [session.member(member_id) for member_id in front if member_id not in mirrored]
        events.extend(_gaze(session, monster, engaged))
    return events


def _surprise_gazes(session, monsters: Iterable) -> list[Event]:
    """Resolve one gaze against the surprised party's front rank for all the basilisks it met.

    The OSE SRD says "Characters surprised by a basilisk meet its gaze." osrlib uses the first able
    gazer in encounter order and the party's marching ranks. `resolve_gaze` skips blind or incapacitated
    members. The caller has already checked stance and distance.
    """
    for monster in monsters:
        if not incapacitated(monster) and _surprise_gaze(monster) and _petrifying_gaze(monster) is not None:
            ranks = _party_ranks(session)
            return _gaze(session, monster, ranks[0]) if ranks else []
    return []


def _gaze(session, monster, engaged: list) -> list[Event]:
    return resolve_gaze(
        monster,
        engaged,
        stream=session.streams.get(COMBAT_STREAM),
        ledger=session.ledger,
        clock=session.clock,
        allocator=session.allocator,
        registry=session.registry(),
    )


_AVERT_EYES_PENALTY = -4
"""The attack roll penalty for fighting with averted eyes, the basilisk's and the medusa's "-4 penalty to-hit"."""

_GAZER_BONUS_AGAINST_AVERTED = 2
"""A gazer's attack bonus against a creature averting its eyes: "the basilisk gains a +2 bonus to attack"."""

_HATE_THE_SUN_PENALTY = -1
"""The attack roll penalty for an orc or a goblin in daylight: "Hate the sun: -1 to-hit in full daylight"."""

_MIRROR_PENALTY = -1
"""The attack roll penalty for fighting by a mirror: "Fighting by looking in a mirror incurs a -1 penalty to attack"."""

_MIRROR_ITEM_ID = "mirror"
"""The equipment catalog's mirror, which a member has to carry to fight by one."""


def _avert_eyes(by_member) -> list:
    """Give each member who declared `avert_eyes` the `averted_eyes` condition, and return those members.

    The condition has no effect behind it, so the grant makes no random roll, and this drops its event.
    A member who already has `averted_eyes` with no effect id, which only the host game can give, isn't
    returned, so `_end_averting` leaves that condition alone.
    """
    return [
        member
        for member, declaration in by_member.values()
        if declaration.gaze_defense == "avert_eyes" and grant_condition(member, Condition.AVERTED_EYES, None)
    ]


def _end_averting(averting) -> None:
    """Take back the `averted_eyes` condition `_avert_eyes` gave, at the end of the round, again without an event."""
    for member in averting:
        remove_condition(member, Condition.AVERTED_EYES, None)


def _gaze_stance_modifier(member, declaration: BattleDeclaration) -> int:
    """The penalty a member's gaze stance puts on every attack roll they make this round.

    Averting the eyes costs −4 and fighting by a mirror costs −1, whatever the attack is aimed at,
    because the SRD gives both penalties without naming a target.
    """
    if has_condition(member, Condition.AVERTED_EYES):
        return _AVERT_EYES_PENALTY
    if declaration.gaze_defense == "mirror":
        return _MIRROR_PENALTY
    return 0


def _gazer_bonus(monster, target) -> int:
    """A gazer's bonus to attack a target averting its eyes, from the monster's `averting_eyes` ability.

    Only a monster whose entry gives the bonus gains it, so an ogre beside a basilisk gains nothing.
    """
    template = getattr(monster, "template", None)
    ability = template.ability("averting_eyes") if template is not None else None
    if ability is None or ability.manual or not has_condition(target, Condition.AVERTED_EYES):
        return 0
    return _GAZER_BONUS_AGAINST_AVERTED


def _attack_penalty(monster) -> int:
    """The amount a monster's `attack_penalty` ability adds to each of its attack rolls, or 0 when it has none.

    The cyclops's page says "-2 penalty on all hit rolls, due to limited depth perception", so its club and its
    thrown rock both take -2. A `manual` ability adds nothing. The call reads state and takes no draw.
    """
    template = getattr(monster, "template", None)
    ability = template.ability("attack_penalty") if template is not None else None
    if ability is None or ability.manual:
        return 0
    return _attack_penalty_bonus(ability.params)


def _sun_penalty(session, monster, group, geometry: _Geometry) -> int:
    """The attack roll penalty for a monster that hates the sun, from its `hate_the_sun` ability, in daylight.

    Only a monster whose `hate_the_sun` ability isn't manual takes it. It stands in daylight, the SRD's "full
    daylight", in either of these cases:

    - The level's `light` is `"daylight"`.
    - A light as bright as daylight reaches it, such as the cleric's *continual light*, whose page says
      "creatures that suffer attack penalties in daylight are affected". That's such a light on the monster itself,
      or on a living member who stands within the light's radius of the monster's `group`, measured in `geometry`
      as `_group_lit` measures it. A darkness effect that puts out the party's light, as
      `GameSession.party_light` reports it, puts out the members' lights here too.

    The call reads state and takes no draw.
    """
    if not _hates_the_sun(monster):
        return 0
    if _party_location._daylight(session) or _in_bright_light(session, monster, group, geometry):
        return _HATE_THE_SUN_PENALTY
    return 0


def _hates_the_sun(monster) -> bool:
    """Whether the monster has a `hate_the_sun` ability that isn't manual, so `_sun_penalty` can apply to it."""
    template = getattr(monster, "template", None)
    ability = template.ability("hate_the_sun") if template is not None else None
    return ability is not None and not ability.manual


def _in_bright_light(session, monster, group, geometry: _Geometry) -> bool:
    """Whether a light as bright as daylight is on the monster, or on a living member within its radius of `group`.

    The member's distance to the group is measured in `geometry`.
    """
    from osrlib.crawl.session import LIGHT_EFFECT_KINDS

    def bright(effect) -> bool:
        return effect.definition.kind in LIGHT_EFFECT_KINDS and effect.definition.params.get("brightness") == "daylight"

    if any(bright(effect) for effect in session.ledger.active_on(monster.id)):
        return True
    if not session.party_light()[0]:
        return False
    return any(
        bright(effect) and geometry.distance(member.id, group) <= _light_radius_feet(effect.definition.params)
        for member in session.party.living_members()
        for effect in session.ledger.active_on(member.id)
    )


def _resolve_breath(session, monster, group) -> list[Event]:
    """A breath weapon against the party, resolved through the deterministic rank-coverage footprint.

    A breath that hits one target, like the hellhound's, picks with equal chance from the first row toward the
    group, at any distance, leaving out invisible members (see `_first_row_seen`). The pick passes over a thief
    hiding unseen while it can pick another member (see `_passing_over_hidden`), and a breath at a hiding member
    ends the attempt. The pick is on the monster-action stream. An area breath covers the ranks toward the group
    from the front, by distance (see `_area_rows`), a hiding member's rank included.
    """
    params = monster.template.ability("breath_weapon").params
    placement = _placement(session)
    if str(params.get("targeting")) == "single":
        from osrlib.crawl.session import MONSTER_ACTION_STREAM

        pool = _passing_over_hidden(session, _first_row_seen(session, group, placement))
        if not pool:
            return []
        target = pool[session.streams.get(MONSTER_ACTION_STREAM).randbelow(len(pool))]
        _stop_hiding(session, target.id)
        targets = [target]
    else:
        shape = str(params.get("shape", "cone"))
        targets = [session.member(member_id) for member_id in _area_rows(group, placement, shape, params)]
        if not targets:
            return []
    return _breathe_on(session, monster, targets)


def _breathe_on(session, monster, targets: list) -> list[Event]:
    """Resolve a monster's breath weapon on `targets`, the creatures its caller found the breath reaches.

    The caller picks the targets and calls this only with at least one target. Whether the breath ends a hiding
    target's attempt is the caller's rule: `_resolve_breath` ends it for a single-target breath and not for an area.
    Each target saves against the breath through `resolve_breath`, on the combat stream. A breath limited to so many
    uses a day records today as the day the monster breathed.
    """
    events = resolve_breath(
        monster, targets, ruleset=session.ruleset, stream=session.streams.get(COMBAT_STREAM), clock=session.clock
    )
    if monster.template.ability("breath_weapon").params.get("uses_per_day") is not None:
        monster.breath_day = session.clock.days
    # A breath is an attack, so it ends the monster's invisibility.
    events.extend(_break_invisibility(session, monster))
    return events


def _watch_disruption(events, pending_casters, disrupted, acted) -> None:
    """The RAW disruption trigger, as the round handler detects it: a hit or a failed save before the caster acts."""
    for event in events:
        target = getattr(event, "defender_id", None) or getattr(event, "target_id", None)
        if target not in pending_casters or target in acted or target in disrupted:
            continue
        if isinstance(event, AttackRolledEvent) and event.code in ("combat.attack.hit", "combat.attack.auto_hit"):
            disrupted.add(target)
        elif isinstance(event, SavingThrowRolledEvent) and event.code == "combat.save.failed":
            disrupted.add(target)


_HANDLERS = {
    ResolveBattleRound: _handle_resolve_battle_round,
}
"""The battle commands this module handles, keyed by command class.

[`GameSession`][osrlib.crawl.session.GameSession] merges this map into its private handler table
the first time it dispatches a command, alongside the exploration, encounter, and referee maps. There
is no registration point here: the only documented way to run a command is
[`GameSession.execute`][osrlib.crawl.session.GameSession.execute], which picks the handler, runs the
mode gate, and records the command log, calls the listeners, and runs the validation-phase checks a
handler alone would skip.

The value takes `(session, command)` and returns a `(rejections, events)` pair. Battle has one command
because a round is resolved as a whole: every party member declares, and the round handler runs both sides
in the SRD's phase order.
"""

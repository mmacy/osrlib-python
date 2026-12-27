"""The house rules for a game, as one frozen set of flags.

[`Ruleset`][osrlib.core.ruleset.Ruleset] is the entry point and almost the whole module.
Build one at the start of a game, pass it to
[`GameSession.new`][osrlib.crawl.session.GameSession.new] or, away from a session, to
each kernel function that takes a `ruleset` argument. The model is frozen, so a game
uses one ruleset from start to finish. The rules functions read its flags on every
call, so there's no setup step. A save contains the ruleset, so a loaded game uses the
rules it began with.

`Ruleset()` with no arguments gives you the SRD rules as written. Each flag is an optional
rule, an adaptation, or a house rule. An optional rule is an alternative the SRD prints
beside its default procedure. An adaptation is a default osrlib chooses for a decision that
the tabletop game leaves to a human referee. A program that runs without a referee has to
make that decision. A house rule changes a procedure in a way the SRD doesn't print, and
it's off unless you turn it on.
Three flags pick among alternatives instead of switching one behavior on and off: the two
enum flags, [`EncumbranceMode`][osrlib.core.ruleset.EncumbranceMode] and
[`XpAwardTiming`][osrlib.core.ruleset.XpAwardTiming], and the string flag
`ability_score_method`.

Each flag is a field of [`Ruleset`][osrlib.core.ruleset.Ruleset], documented there and in
[the ruleset options guide](https://mmacy.github.io/osrlib-python/guides/ruleset-options/)
with what each flag changes in play.
[The adaptations register](https://mmacy.github.io/osrlib-python/adaptations/) lists each
default osrlib supplies for a decision the tabletop game leaves to a referee, with the
reasoning behind each one.

Typical usage:

```python
from osrlib.core.ruleset import EncumbranceMode, Ruleset, XpAwardTiming

# The SRD as written.
rules = Ruleset()
assert rules.variable_weapon_damage is True
assert rules.encumbrance is EncumbranceMode.BASIC
assert rules.xp_award_timing is XpAwardTiming.ON_RETURN

# A game that pays experience out as it's earned and tracks no encumbrance.
house_rules = Ruleset(xp_award_timing=XpAwardTiming.IMMEDIATE, encumbrance=EncumbranceMode.NONE)
assert house_rules.variable_weapon_damage is True
```
"""

# Code reads every flag here. Don't add a flag before the code that reads it exists.
# Adding a flag with a default doesn't require a schema_version bump.

from collections.abc import Mapping
from typing import Any, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from osrlib.core._descriptions import _StrEnum
from osrlib.core.frozen import _Model

__all__ = [
    "EncumbranceMode",
    "Ruleset",
    "XpAwardTiming",
]


class XpAwardTiming(_StrEnum):
    """When a party receives the experience points it has earned.

    Set it on [`Ruleset.xp_award_timing`][osrlib.core.ruleset.Ruleset]. The choice affects
    the game's pacing. With `ON_RETURN`, survivors earn XP at the end of each trip.
    With `IMMEDIATE`, the party earns XP as it goes, which suits a game with no trip home.

    Saved games contain the lowercase values, and they stay fixed within a
    `schema_version`, the version stamp that identifies a serialized model's format.
    """

    ON_RETURN = "on_return"
    """Award XP for defeated monsters and recovered treasure when the party reaches safety.

    Usually the trip ends in town. An adventure can also end the trip where the party completes
    a concluding quest. Treasure lost or spent before the trip ends reduces the gain.
    """

    IMMEDIATE = "immediate"
    """Award experience as it's earned: monsters at the end of each encounter, treasure as it's picked up.

    This is an adaptation for continuous play, where the party may never make a trip
    home. The party gets nothing extra when it reaches town, and dropping treasure doesn't
    take the experience back.
    """


class EncumbranceMode(_StrEnum):
    """Which system osrlib uses to track what the party carries, and how much it slows them down.

    Set it on [`Ruleset.encumbrance`][osrlib.core.ruleset.Ruleset]. The weights and the
    movement rates are in [`osrlib.core.items`][osrlib.core.items], and
    [`movement_rate_feet`][osrlib.core.items.movement_rate_feet] reads this choice.

    Saved games contain the lowercase values, and they stay fixed within a
    `schema_version`, the version stamp that identifies a serialized model's format.
    """

    NONE = "none"
    """Track nothing: every character moves at the base rate of 120 feet per turn, whatever they carry."""

    BASIC = "basic"
    """Set movement rate from worn armour, and from whether the character carries a significant amount of treasure.

    This is the SRD's default and the mode `Ruleset()` uses. A character whose tracked
    weight passes the maximum load can't move at all. The SRD leaves "a significant amount of
    treasure" to the referee, so osrlib has no weight threshold for it. In a session, a referee
    records the judgment with [`SetCarryingTreasure`][osrlib.crawl.commands.SetCarryingTreasure].
    """

    DETAILED = "detailed"
    """Total the coin weight of armour, gear, and treasure, and set movement rate from banded weight thresholds.

    It counts more than `BASIC` does. The maximum load is the same, and past it the
    character can't move.
    """


class Ruleset(_Model):
    """The rules for a game: one flag per decision osrlib lets you make.

    Build one at the start of a game and pass it to
    [`GameSession.new`][osrlib.crawl.session.GameSession.new], or to each kernel function
    that takes a `ruleset` argument. `Ruleset()` gives you the SRD rules as written, so pass
    only the flags you want to change. The model is frozen, so you can't change a ruleset
    mid-game. Saves and replays contain it, so a resumed game uses the rules it started with. An
    unknown field name raises a pydantic `ValidationError`, so a misspelled flag fails
    instead of doing nothing.

    Each flag is one of three kinds. An optional rule is an alternative the SRD prints
    beside its standard procedure, and osrlib's default is the book's. An adaptation is a
    default osrlib supplies where the tabletop game leaves the decision to a human
    referee. A house rule is a change the SRD doesn't print, and its default is the SRD's
    procedure. [The adaptations register](https://mmacy.github.io/osrlib-python/adaptations/)
    gives the reasoning behind each one.

    Examples:
        ```python
        from osrlib.core.ruleset import Ruleset

        rules = Ruleset(individual_initiative=True, hp_reroll_at_first_level=True)
        assert rules.individual_initiative is True

        # The rest keep the book's defaults.
        assert rules.thac0_arithmetic is False
        assert rules.magic_item_death_save is True
        ```
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _players_run_companions_without_a_referee(cls, data: Any) -> Any:
        # The decision reads the input and stores the resolved value, so a dumped ruleset loads as the same ruleset.
        if isinstance(data, Mapping) and data.get("referee") == "absent" and "companion_control" not in data:
            return {**data, "companion_control": "player"}
        return data

    @model_validator(mode="after")
    def _an_absent_referee_controls_nobody(self) -> Self:
        if self.referee == "absent" and self.companion_control == "referee":
            raise ValueError('companion_control "referee" needs a referee, and referee is "absent"')
        return self

    hp_reroll_at_first_level: bool = False
    """Reroll a first-level hit die that comes up 1 or 2. An optional rule, off by default.

    Turn it on and osrlib rerolls the raw die until it shows 3 or more, before the CON
    modifier is added, so a first-level character starts with at least 3 hit points before
    that modifier.
    """

    max_hp_at_first_level: bool = False
    """Count a first-level character's hit die as its maximum. A house rule, off by default.

    The SRD doesn't print this rule. Its character creation has you roll the class's hit die. Turn
    the flag on and a first-level character's hit points are the hit die's size plus the CON
    modifier, and at least 1, so a fighter with CON 7 starts with 8 - 1 = 7.
    [`roll_hit_points`][osrlib.core.character.roll_hit_points] still throws the dice it throws with
    the flag off, so the creation stream ends in the same place and the starting gold roll after it is
    the same. With `hp_reroll_at_first_level` also on, a die showing 1 or 2 is still thrown again and
    [`HitPointRoll.rolls`][osrlib.core.character.HitPointRoll.rolls] lists every die, but the
    reroll can't change the hit points. The flag affects only the hit points rolled at character
    creation. [`level_up`][osrlib.core.classes.level_up] rolls each later level's hit die as usual.
    """

    ability_score_method: Literal["3d6", "4d6_drop_lowest"] = "3d6"
    """How a new character's ability scores are rolled. `"3d6"` by default, the SRD's method.

    `"4d6_drop_lowest"` is a house rule, not an SRD rule. With it, each ability throws four d6 and
    the lowest die doesn't count, so the score is the sum of the other three, from 3 to 18.
    [`create_character`][osrlib.core.character.create_character] passes the method to
    [`roll_ability_scores`][osrlib.core.character.roll_ability_scores], and the result lists the
    dropped die of each ability in
    [`AbilityScoreRolls.dropped`][osrlib.core.character.AbilityScoreRolls.dropped]. The method
    affects only the characters you create. The NPC adventurers that encounters generate always
    roll 3d6.
    """

    encumbrance: EncumbranceMode = EncumbranceMode.BASIC
    """Which system tracks carried weight and sets movement rate. Basic by default.

    See [`EncumbranceMode`][osrlib.core.ruleset.EncumbranceMode] for what each mode
    counts, and [`osrlib.core.items`][osrlib.core.items] for the weights and rates it
    reads.
    """

    variable_weapon_damage: bool = True
    """Let each weapon deal the damage its description lists. An optional rule, on by default.

    Turn it off and every weapon deals 1d6, and so does every piece of gear swung as one,
    which is the SRD's baseline combat system. The exception is a character wearing a
    girdle of giant strength, whose weapon attacks deal 2d8. With the flag on, the girdle
    doubles weapon damage instead. Either way, an unarmed attack deals 1d2, and monsters
    deal the damage printed in their descriptions.
    """

    individual_initiative: bool = False
    """Roll initiative for each combatant instead of once per side. An optional rule, off by default.

    Turn it on and every participant rolls a separate 1d6. A character adds its DEX
    modifier, and a halfling also adds its class initiative bonus. The tabletop game
    leaves a monster's initiative modifier to the referee, so you pass one to
    [`participant_modifier`][osrlib.core.combat.participant_modifier], and it's 0 if you
    don't.
    """

    thac0_arithmetic: bool = False
    """Work out the attack target number by subtraction instead of reading the attack matrix.

    An optional rule, off by default. Turn it on and the number to roll is `THAC0 − AC`
    with no clamping. The SRD's ascending-armour-class procedure is the same arithmetic,
    so this one flag covers both. Every number in the matrix is within 2 to 20, and the
    subtraction has no such limit, so the two differ only when `THAC0 − AC` falls outside that
    range.
    """

    weapon_reload: bool = False
    """Stop a weapon with the reload quality, mainly the crossbow, from firing two rounds running.

    An optional rule, off by default. Turn it on and the attack validator refuses the shot
    when the combat context you pass shows the weapon fired last round. In a session, the
    battle code records what fired each round. Without a session, you set that in the
    context yourself.
    """

    hd5_counts_as_magical: bool = False
    """Let big monsters hurt creatures that only silver or magic weapons can harm. An optional rule, off by default.

    The SRD prints this among its invulnerability rules. Turn it on, and a monster with 5 or
    more Hit Dice gets past such a defense. So does a monster that has the same kind of
    defense itself. A monster that energy drain has taken Hit Dice from counts only the Hit
    Dice it has left. osrlib applies the rule only where the defense is limited to silver
    and magic, as the rule is worded. It reads "another invulnerable monster" as a monster
    with such a defense.
    """

    magic_item_death_save: bool = True
    """Give a dead character's magic items a saving throw against the effect that killed their owner.

    An optional rule the SRD leaves to the referee, on by default. It applies when a
    destructive source, like a breath weapon or *disintegrate*, kills a character and
    destroys their equipment. osrlib rolls a save for each magic item in the dead
    character's inventory, using the owner's save values against the source's category
    and adding the item's best combat bonus. An item that saves isn't destroyed. Turn the
    flag off and every item is destroyed.
    """

    xp_award_timing: XpAwardTiming = XpAwardTiming.ON_RETURN
    """When the party receives earned experience. On return by default, which is the tabletop rule.

    See [`XpAwardTiming`][osrlib.core.ruleset.XpAwardTiming]. The immediate setting is an
    adaptation, and it suits a game whose party never goes home.
    """

    deprivation_penalties: bool = False
    """Attach mechanical penalties to going without food or water. An adaptation, off by default.

    The tabletop rules leave starvation penalties to the referee. osrlib tracks the party's
    food and water either way, so this flag changes only what happens once they run out.
    Turn it on and osrlib applies this schedule, which it bases on the SRD's examples:

    - After one full day without food or water, −1 to attack rolls, and the character needs
      rest twice as often, so fatigue sets in after three turns without rest instead of six.
    - After two days, movement rate also halves.
    - From the third day on, the character also loses 1d4 hit points each day.

    Hunger and thirst don't add together: the longer of the two counts.
    [The adaptations register](https://mmacy.github.io/osrlib-python/adaptations/) has the
    reasoning.
    """

    aoe_friendly_fire: bool = True
    """Let an area effect cast at a monster group in melee catch the party members fighting it.

    An adaptation, on by default. Turn it off and an area effect aimed at a monster group
    never counts party members among its targets, so a fireball is safe to cast at
    monsters the party is fighting in melee. The flag also governs the mirror case: with it on, an
    area spell that a member centres on the party in a battle, and whose page names every creature in
    its area or only enemies, catches the monsters in melee with a member it reaches, when they stand
    within its reach. With it off, such an area catches no monster.
    """

    formation_width_limit: bool = True
    """Limit how many combatants can fight side by side in an abstract battle.

    An adaptation, on by default. In a dungeon the cap is the party's frontage, the width of the space
    it fights across, divided by the five feet one combatant needs. Each dungeon cell is
    ten feet wide, so two may fight side by side in a one-cell corridor and four in a room
    two cells across. The SRD notes that two or three characters can fight side by side
    in a ten-foot passage, and osrlib uses the lower number.

    On a wilderness hex, enemy groups in melee share four more places than there are members in the
    row facing them. The default row holds up to three members, so seven enemies can strike a full row
    and five can strike a member alone. Turn the flag off to remove the cap in both locations.
    The party still keeps any width chosen with [`SetPartyColumns`][osrlib.crawl.commands.SetPartyColumns].
    """

    failed_trap_removal_springs: bool = True
    """Spring a treasure trap on the thief who fails to remove it. An adaptation, on by default.

    The SRD says a thief may try only once to remove a treasure trap, and it doesn't say what
    a failure does. Turn the flag off and a failed
    [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap] leaves the trap armed.
    The party still knows where it is. That thief can't try again, another thief in the
    party can, and the trap still gets its chance to spring when someone takes the
    treasure.
    """

    back_stab_engaged_foe: bool = True
    """Allow a thief in a tactical battle to back-stab from the rear arc of an engaged foe. An adaptation (`True` by
    default).

    The OSE SRD's thief page says "When attacking an unaware opponent from behind, a thief receives a +4 bonus to hit
    and doubles any damage dealt." When `True`, a melee attack with `back_stab=True` on
    [`TacticalAction`][osrlib.crawl.commands.TacticalAction] from the target's rear arc (tested by
    [`in_rear_arc`][osrlib.core.tactical.in_rear_arc]) qualifies as a back-stab whenever another combatant has
    attacked that target in melee since the target's last turn started, hit or miss. When `False`, a grid back-stab
    requires the party's surprise round or a hiding thief, matching abstract combat. Ignored unless `combat_mode` is
    `"tactical"`. See [the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/).
    """

    back_stab_needs_both_skills: bool = True
    """Require both of a hiding thief's skill rolls for a back-stab. An adaptation, on by default.

    A thief can hide during a battle with a `hide` declaration and then back-stab from hiding, as
    [`BattleDeclaration.back_stab`][osrlib.crawl.commands.BattleDeclaration.back_stab] describes.
    The session rolls the thief's hide in shadows skill when the hide resolves, and move silently
    when the back-stab comes up. With the flag on, the attack is a back-stab only when both rolls
    passed. Turn it off and either roll passing is enough. The session makes both rolls under
    either setting, so the flag changes no draw. The monsters' choice of targets reads the hide in
    shadows roll alone under either setting.

    The SRD says hide in shadows "Requires the thief to be motionless—attacking or moving while
    hiding is not possible", and that with move silently "A thief may attempt to sneak past
    enemies unnoticed". Neither setting is the rules as written.
    [The adaptations register](https://mmacy.github.io/osrlib-python/adaptations/) has the
    reasoning.
    """

    combat_mode: Literal["abstract", "tactical"] = "abstract"
    """Choose whether battles can use a grid of 5-foot squares. An adaptation.

    With `"abstract"` (the default), every battle runs in `battle` mode. The session tracks party ranks and monster
    group distances in feet, in the style of *The Bard's Tale* and *Wizardry* (see
    [`osrlib.crawl.battle`][osrlib.crawl.battle]). Send one
    [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] per round for the whole party.

    With `"tactical"`, dungeon battles start on the grid at any distance. On a wilderness hex with `"tactical"`,
    the grid opens when a group willing to fight is within 120 feet of a living party member. A hex battle can
    start on the grid or begin in `battle` mode and move to the grid later. Check the session's mode after every
    command. By default, the session builds the grid from the dungeon map in a dungeon and uses an open field
    on a hex. The referee can supply a battlefield in either location with
    [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield].

    On the grid, the session runs in [`SessionMode.TACTICAL`][osrlib.crawl.commands.SessionMode.TACTICAL].
    As in SSI's Gold Box games, each combatant on the field occupies a square and faces one of eight directions.
    Use [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound],
    [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant],
    [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction], and
    [`EndTacticalTurn`][osrlib.crawl.commands.EndTacticalTurn]. See
    [Tactical combat](https://mmacy.github.io/osrlib-python/guides/tactical-combat/).

    Both modes apply the same B/X combat rules. See
    [the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/).
    """

    tactical_side_turns: Literal["phases", "combatants"] = "phases"
    """Select how party members share a turn in a tactical battle under side initiative. An adaptation.

    Applies only when `combat_mode` is `"tactical"` and `individual_initiative` is `False`:

    - `"phases"` (default): advances the party's turn monotonically through the OSE SRD combat phases (`"movement"`,
      `"missiles"`, `"spells"`, `"melee"`). Unfinished members can act in any order within the current phase, and
      taking a later-phase action closes earlier phases for the rest of that run.
    - `"combatants"`: gives one member a complete turn (movement, then an action or
      [`EndTacticalTurn`][osrlib.crawl.commands.EndTacticalTurn]) before another member on the side may act.

    Ignored when `individual_initiative` is `True`, where each combatant acts in rolled initiative order. See
    [the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/).
    """

    readying_takes_action: bool = True
    """Make readying a weapon or a shield in a fight take the member's action for the round. An adaptation, on by
    default.

    The SRD has no rule for changing weapons in a fight, so osrlib supplies one, and tables rule it both ways. With
    the flag on, a member readies a carried weapon, piece of gear with a combat use, or shield as their action: a
    [`ReadyItem`][osrlib.crawl.commands.ReadyItem] in an encounter, which takes the round, a `ready_item`
    [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] in an abstract battle, and a `ready_item`
    [`TacticalAction`][osrlib.crawl.commands.TacticalAction] on a grid. The session refuses a `ReadyItem` in a battle
    with `session.command.wrong_mode`.

    Turn it off and readying is free: `ReadyItem` is also legal in a battle and takes no time anywhere. To ready for
    free, send `ReadyItem` in any of the three modes:

    - In an encounter, the readying passes no round, during a pursuit too.
    - In an abstract battle, a member in
      [`EncounterView.declarers`][osrlib.crawl.views.EncounterView.declarers] readies between rounds, and then
      declares any action for the round, such as an attack with the weapon just readied.
    - In a tactical battle, a member in [`TacticalView.acting`][osrlib.crawl.views.TacticalView.acting] readies
      during their own turn, before their action, and keeps both their action and their movement. Once they've taken
      their action, or ended their turn, they can't ready again until their next turn.

    The `ready_item` declaration and tactical action stay legal with the flag off, and each still takes the member's
    action. A confused member can't ready for free in a battle, because the readying would come before the round's
    confusion roll. Either way, a readying draws no dice. A player client reads the flag from
    [`EncounterView.readying_takes_action`][osrlib.crawl.views.EncounterView.readying_takes_action], and
    [`EncounterView.ready_items`][osrlib.crawl.views.EncounterView.ready_items] lists each member's choices for the
    way a readying is sent now. See
    [the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/).
    """

    retainer_xp_pct: int = Field(default=50, ge=0, le=100)
    """Set how much of each experience award a newly hired retainer keeps, as a percentage from 0 to 100. An
    adaptation, 50 by default.

    The default is the SRD's rule. Its Retainers page says "Because retainers are generally not directly involved in
    decision making, instead following instructions from PCs, XP they receive is penalised by –50%". A table that
    gives retainers a full share of experience sets 100.

    The number is the [`xp_share_pct`][osrlib.crawl.party.RetainerRecord.xp_share_pct] a new
    [`RetainerRecord`][osrlib.crawl.party.RetainerRecord] gets when the command that writes it names no other, as a
    referee's [`SetRetainer`][osrlib.crawl.commands.SetRetainer] with `xp_share_pct` unset does. Each retainer's
    record then has its own number, so the flag doesn't change a retainer already in the party. The session
    divides an award evenly over the living members and gives a retainer this percentage of their share, rounded
    down, before the class's experience modifier applies. It draws nothing, so the flag changes no draw. A
    companion's share is on the companion's record, which doesn't read this flag. See
    [the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/).
    """

    retainer_peril_checks: bool = True
    """Have the session roll a retainer's loyalty check itself when the retainer is in great danger. An adaptation,
    on by default.

    The SRD's Retainers page has a loyalty check made "In situations of unexpectedly great danger", and leaves the
    situations to the referee. With the flag on, the session counts two: a retainer's employer is killed or turned
    to stone, in a battle or out of one, and half of the members who began a battle are dead, paralysed, turned to
    stone, or asleep. It rolls each check with [`check_loyalty`][osrlib.core.retainers.check_loyalty], on the
    `"loyalty"` stream, once for each retainer in a battle for each of the two, and a retainer who fails deserts.

    Set `False` at a table whose referee calls every loyalty check. The session then rolls none of its own, and a
    referee's [`CheckLoyalty`][osrlib.crawl.commands.CheckLoyalty] or an adventure's trigger rolls each one. The
    flag changes nothing else: a retainer who fails a check that a command called for deserts under either setting.
    A game with no retainers makes no loyalty draw under either setting. See
    [the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/).
    """

    companion_control: Literal["referee", "player"] = "referee"
    """Select who gives a companion's orders when the companion joins the party. An adaptation, `"referee"` by
    default.

    A companion is a person the story puts in the party, such as a guide or a rescued prisoner, who joins with
    [`JoinParty`][osrlib.crawl.commands.JoinParty]. The SRD has no rule for one, so osrlib supplies the choice:

    - `"referee"` (default): the companion joins with no controller, which means the referee gives their orders.
      The players see only what the party can observe of them, in
      [`PlayerView.companions`][osrlib.crawl.views.PlayerView.companions].
    - `"player"`: the companion joins under the first living player character in marching order, and that
      character's player gives their orders and sees their whole sheet. When no player character is alive, the
      companion joins under the first player character in marching order, because the player of a dead character
      is still at the table. When the party has no player character at all, the companion joins under the referee.

    The session doesn't play a companion itself, so a game with no referee sets
    [`referee`][osrlib.core.ruleset.Ruleset.referee] to `"absent"`, which sets this field to `"player"`. The flag is
    read when a companion joins, and when the player character who controls one leaves the party or becomes a
    retainer: with `"player"` the companion then passes to another player character by the same rule, and with
    `"referee"` they go to the referee. It changes no draw. At other times a player's
    [`TakeControl`][osrlib.crawl.commands.TakeControl] moves a companion the players control to another player
    character, and a referee's [`GrantControl`][osrlib.crawl.commands.GrantControl] and
    [`RevokeControl`][osrlib.crawl.commands.RevokeControl] move any companion. See
    [the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/).
    """

    referee: Literal["present", "absent"] = "present"
    """State whether a referee runs this table: `"present"`, the default, or `"absent"`. An adaptation.

    The SRD's game has a referee, who plays everyone the players don't. Set `"absent"` for one person playing alone,
    or for friends who each run some of the party. The players then give the orders of every member:

    - A companion joins under the first living player character in marching order, as with `companion_control` set to
      `"player"`. A companion or a retainer never goes to a referee, whatever command moves them. When the party has no
      player character left, a companion waits with no controller, and goes to the next player character the party gets.
    - A deserting retainer keeps taking orders from their employer's player until they leave. The session still
      accepts only a retreat for them in a battle while a player character stands.
    - The players see every member's whole sheet, so
      [`CharacterSpec.appears_as`][osrlib.crawl.adventure.CharacterSpec.appears_as] has no effect.

    It changes no draw and no rule of play. It doesn't change what a command does either: the session refuses no
    referee command for it, because the interpreter that runs an adventure's triggers sends those, and the session
    can't tell who sent a command.

    `Ruleset(referee="absent")` is enough: when you leave `companion_control` out, it becomes `"player"`. The ruleset
    stores that value, so its `model_dump` has both and loads as the same ruleset. Building a ruleset with `"absent"`
    and `companion_control="referee"` raises a pydantic `ValidationError`, because the two contradict each other. So
    does a `model_copy` that sets only `referee`, because the copy already has a `companion_control`: update both. See
    [the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/).
    """

    retainer_adventure_checks: bool = True
    """Have [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] roll each retainer's loyalty check after an
    adventure. An adaptation, on by default.

    The SRD's Retainers page has a retainer check loyalty "After an adventure", and says "If the roll fails, the
    retainer will not work for the PC again". With the flag on, the settlement rolls the check with
    [`check_loyalty`][osrlib.core.retainers.check_loyalty], on the `"loyalty"` stream, for each retainer who came
    back from the adventure, and a retainer who fails quits. At a loyalty of 7, the score an average Charisma gives,
    the check fails 15 times in 36.

    Set `False` at a table that doesn't use the check. The settlement then pays what is owed and any bonuses, raises
    or lowers each retainer's loyalty by 1 for a bonus or for pay still owed, and rolls nothing, so no retainer
    quits. A game with no retainers makes no loyalty draw under either setting. See
    [the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/).
    """

    forced_doors_stay_unstuck: bool = False
    """Keep a stuck door unstuck for good once it has been opened in play. An adaptation, off by default.

    The SRD says that doors the adventurers open "are likely to swing shut after they pass", and doesn't say whether a
    stuck door sticks again when it does. With the flag off, it does, so the party has to force it again each time it
    comes back through, unless it wedges the door open with a spike.

    Turn it on and the first opening frees the door. It still swings shut behind the party, and from then on
    [`OpenDoor`][osrlib.crawl.commands.OpenDoor] opens it with no roll and no noise, and
    [`ForceDoor`][osrlib.crawl.commands.ForceDoor] is refused with `exploration.door.not_stuck`, as at a door that was
    never stuck. A `ForceDoor` that opens the door frees it, and so does a *knock*, or a monster that opens it in a
    chase or a tactical battle. A referee or a trigger that opens it with
    [`SetDoorState`][osrlib.crawl.commands.SetDoorState] doesn't, so a portcullis written as a stuck door is stuck
    again once it drops, unless something else has freed it.

    The session records a freed door in [`DoorState.unstuck`][osrlib.crawl.dungeon.DoorState.unstuck], and a referee
    can free a door or make it stick again with
    [`SetDoorState.unstuck`][osrlib.crawl.commands.SetDoorState.unstuck] under either setting. The flag changes only
    whether a door sticks: a lock, a gate, or a *hold portal* still keeps a freed door shut, and pursuers open a stuck
    door as easily as a free one. See
    [the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/).
    """

    winning_town: Literal["home", "any"] = Field(default="home", exclude_if=lambda value: value == "home")
    """Which town the party must reach to win on return.

    With [`QuestSpec.wins_on`][osrlib.crawl.quests.QuestSpec.wins_on] set to `"return"`, the party must complete
    the concluding quest and finish the trip. By default (`"home"`), it must reach the town in
    [`AdventurePlacement.town`][osrlib.crawl.adventure.AdventurePlacement.town]. Choose `"any"` to allow victory
    in any town on the map. Either way, entering any town settles the trip and awards XP under the default rules.

    Without a map there is only one town. Serialized rulesets omit the default. See
    [the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/#winning_town-default-home).
    """

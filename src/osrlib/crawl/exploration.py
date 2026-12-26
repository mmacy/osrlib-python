"""The rules behind the exploring and town commands, and the per-turn checks for fatigue, food, and wandering monsters.

A party gives these commands while it explores a dungeon, in `exploring` mode, or visits town, in
`town` mode: moving, doors, searching, traps, treasure, items, light, rest, spells, shopping, and
temple healing. On the road (`traveling`), the party can rest, manage gear and light, and use spells and items.
[`DropItems`][osrlib.crawl.commands.DropItems] and [`UseItem`][osrlib.crawl.commands.UseItem] also
work in `encounter` mode, so the party can drop or use gear while monsters stand in front of it, and
[`ReadyItem`][osrlib.crawl.commands.ReadyItem] works only there, to ready a weapon or a shield from a member's pack.

The command handlers are private, so you don't call one yourself. Build one of the command models in
[`osrlib.crawl.commands`][osrlib.crawl.commands], like [`MoveParty`][osrlib.crawl.commands.MoveParty],
[`Search`][osrlib.crawl.commands.Search], or [`Rest`][osrlib.crawl.commands.Rest], and pass it to
[`GameSession.execute`][osrlib.crawl.session.GameSession.execute]. The session returns a
[`CommandResult`][osrlib.crawl.commands.CommandResult]. It contains either
[`Rejection`][osrlib.core.validation.Rejection] models that give the reason the session refused the
command, or the event models of [`osrlib.crawl.events`][osrlib.crawl.events] that record what happened. The
session checks a command before it runs any of it, so for a refused command it rolls no dice,
changes no state, and spends no game time.

The public functions here are the checks the session runs as time passes, rather than in answer to a
command:

- [`exploration_rate`][osrlib.crawl.exploration.exploration_rate] takes the session and returns the
  party's movement rate in feet per turn.
- [`wandering_interval`][osrlib.crawl.exploration.wandering_interval] takes the session and returns
  how many turns pass between wandering-monster checks on the party's level.
- [`check_fatigue`][osrlib.crawl.exploration.check_fatigue] attaches the penalty for going too long
  without rest, and returns its events.
- [`consume_provisions`][osrlib.crawl.exploration.consume_provisions] feeds and waters the party for
  one day, and returns its events.
- [`wandering_check`][osrlib.crawl.exploration.wandering_check] rolls one wandering-monster check,
  and returns its events and whether an encounter opened.

[`GameSession.advance_turns`][osrlib.crawl.session.GameSession.advance_turns] and
[`GameSession.advance_rounds`][osrlib.crawl.session.GameSession.advance_rounds] run the last three
on their schedules, so if you move time by executing commands, you don't call them. Call
`exploration_rate` and `wandering_interval` to show the party's numbers on a status display. Call
the other three yourself only when you advance `GameSession.clock` directly instead of through those
methods, because each one changes the session.

The constants cover what those checks attach and what the temple sells.
[`FATIGUE_KIND`][osrlib.crawl.exploration.FATIGUE_KIND],
[`EXHAUSTED_KIND`][osrlib.crawl.exploration.EXHAUSTED_KIND], and
[`DEPRIVATION_KIND`][osrlib.crawl.exploration.DEPRIVATION_KIND] are the effect kinds of the
penalties for going without rest, running from a long chase, and going without food or water.
[`EXHAUSTED_DEFINITION`][osrlib.crawl.exploration.EXHAUSTED_DEFINITION] is the exhaustion effect
itself, and [`HEALING_SERVICES`][osrlib.crawl.exploration.HEALING_SERVICES] is the temple's
standard price list.

The session counts movement on its odometer,
[`GameSession.odometer_thirds`][osrlib.crawl.session.GameSession.odometer_thirds], in thirds of a
foot. A step into a cell the party hasn't explored costs 30 units, and a step into an explored one
costs 10, which is the SRD's rule that the party crosses familiar ground three times as fast. When
the total reaches three times the party's exploration rate, the clock advances one turn and the
odometer goes back to zero. At the base rate of 120 feet a turn, a turn passes after 12 steps into
unexplored cells, or 36 into explored ones. An action that takes a turn, like a search, advances the
clock a whole turn and sets the odometer back to zero.

The session draws the rolls for a trap from
[`EXPLORATION_STREAM`][osrlib.crawl.session.EXPLORATION_STREAM]: the spring check (a d6 roll equal to
or under the trap's [`TrapSpec.chance_in_six`][osrlib.crawl.dungeon.TrapSpec.chance_in_six], 2 by
default, springs the trap), the saving throws, the damage, and the number of darts or other
missiles. It rolls the duration of a condition a trap attaches on
[`EFFECTS_STREAM`][osrlib.core.effects.EFFECTS_STREAM] instead, like every other effect's duration.

Typical usage:

```python
from osrlib.core.abilities import AbilityScore
from osrlib.core.alignment import Alignment
from osrlib.core.character import Character
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EnterDungeon, MoveParty
from osrlib.crawl.dungeon import Direction, DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.exploration import exploration_rate
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession

hero = Character(
    name="Hild",
    class_id="fighter",
    race="human",
    level=1,
    xp=0,
    scores={ability: 12 for ability in AbilityScore},
    alignment=Alignment.LAWFUL,
    max_hp=8,
    current_hp=8,
)
level = LevelSpec(number=1, width=2, height=1, entrance=(0, 0), edges={"1,0:west": Edge(kind=EdgeKind.OPEN)})
adventure = Adventure(
    name="A First Delve",
    town=TownSpec(name="Startingdale"),
    dungeons=(DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,)),),
)
session = GameSession.new(Party(members=[hero]), adventure, seed=7)
session.execute(EnterDungeon(dungeon_id="crypt"))

moved = session.execute(MoveParty(direction=Direction.EAST))
assert [event.code for event in moved.events] == ["exploration.party.moved"]

blocked = session.execute(MoveParty(direction=Direction.EAST))  # the level is two cells wide
assert not blocked.accepted
assert blocked.rejections[0].code == "exploration.move.blocked"

print(exploration_rate(session))
# 120
```
"""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Literal

from osrlib.core.clock import ROUNDS_PER_TURN
from osrlib.core.combat import DamageSource, deal_damage, natural_healing
from osrlib.core.dice import roll
from osrlib.core.effects import EFFECTS_STREAM, Condition, EffectDefinition, ModifierSpec, has_condition
from osrlib.core.events import Event
from osrlib.core.items import MagicItemInstance
from osrlib.core.npc import HighLevelPartyRow
from osrlib.core.tables import EncounterTableRow, roll_encounter_row, select_encounter_individuals
from osrlib.core.validation import Rejection
from osrlib.core.wilderness import TRAVEL_STREAM, roll_foraging
from osrlib.crawl._arrival import _walkers
from osrlib.crawl._doors import (
    _handle_close_door,
    _handle_force_door,
    _handle_listen_at_door,
    _handle_open_door,
    _handle_pick_lock,
    _handle_wedge_door,
)
from osrlib.crawl._feature_use import _handle_use_feature
from osrlib.crawl._hauling import _handle_take_treasure
from osrlib.crawl._items import (
    _handle_drop_items,
    _handle_equip_item,
    _handle_give_items,
    _handle_take_items,
    _handle_unequip_item,
)
from osrlib.crawl._light import _handle_extinguish_source, _handle_light_source
from osrlib.crawl._magic_items import _handle_use_item
from osrlib.crawl._movement import (
    _handle_enter_dungeon,
    _handle_move_party,
    _handle_reorder_party,
    _handle_set_party_columns,
    _handle_travel_to_town,
    _handle_turn_party,
    _handle_use_stairs,
)
from osrlib.crawl._odometer import _spend_turn
from osrlib.crawl._party_location import _daylight, _level, _location
from osrlib.crawl._party_members import _consume_item, _find_item, _member_movement_rate
from osrlib.crawl._readying import _handle_ready_item
from osrlib.crawl._search import _handle_inspect_treasure, _handle_remove_treasure_trap, _handle_search
from osrlib.crawl._spells import _handle_cast_spell, _handle_learn_spell, _handle_prepare_spells
from osrlib.crawl._town import (
    _handle_exchange_coins,
    _handle_purchase_equipment,
    _handle_purchase_healing,
    _handle_sell_treasure,
)
from osrlib.crawl._treasure import (
    _assign_carried,
    _field_high_level_party,
    _field_npc_party,
    _generate_carried_treasure,
)
from osrlib.crawl._waking import _handle_wake_member
from osrlib.crawl.commands import (
    CastSpell,
    CloseDoor,
    DropItems,
    EnterDungeon,
    EquipItem,
    ExchangeCoins,
    ExtinguishSource,
    ForceDoor,
    GiveItems,
    HealingService,
    InspectTreasure,
    LearnSpell,
    LightSource,
    ListenAtDoor,
    MoveParty,
    OpenDoor,
    PickLock,
    PrepareSpells,
    PurchaseEquipment,
    PurchaseHealing,
    ReadyItem,
    RemoveTreasureTrap,
    ReorderParty,
    Rest,
    Search,
    SellTreasure,
    SessionMode,
    SetPartyColumns,
    TakeItems,
    TakeTreasure,
    TravelToTown,
    TurnParty,
    UnequipItem,
    UseFeature,
    UseItem,
    UseStairs,
    WakeMember,
    WedgeDoor,
)
from osrlib.crawl.dungeon import WanderingRow
from osrlib.crawl.events import FatigueEvent, ForagingEvent, ProvisionsEvent, RestedEvent, WanderingCheckEvent
from osrlib.crawl.states import DeprivationState
from osrlib.data import load_encounter_tables

__all__ = [
    "DEPRIVATION_KIND",
    "EXHAUSTED_DEFINITION",
    "EXHAUSTED_KIND",
    "FATIGUE_KIND",
    "HEALING_SERVICES",
    "check_fatigue",
    "consume_provisions",
    "exploration_rate",
    "wandering_check",
    "wandering_interval",
]

FATIGUE_KIND = "fatigue"
"""The effect kind of the penalty for going too long without rest.

Pass it with a member's id to
[`EffectsLedger.active_on`][osrlib.core.effects.EffectsLedger.active_on] to ask whether that member
is fatigued: `session.ledger.active_on(member.id, FATIGUE_KIND)` returns the active effects, and an
empty list means the member is rested. Use that query for a status display.
[`check_fatigue`][osrlib.crawl.exploration.check_fatigue] makes the same query before it attaches
anything. The effect applies −1 to attack rolls and −1 to damage rolls and has no duration. In play,
a [`Rest`][osrlib.crawl.commands.Rest] releases it once the party has rested one full turn, even if a
wandering monster interrupts the rest later.
"""

EXHAUSTED_KIND = "exhausted"
"""The effect kind of the penalty for running from a long chase.

Query it the same way as [`FATIGUE_KIND`][osrlib.crawl.exploration.FATIGUE_KIND]. A party that keeps
running until a chase lasts [`PURSUIT_ROUND_CAP`][osrlib.crawl.encounter.PURSUIT_ROUND_CAP] rounds
gets away and is exhausted, and three turns of [`Rest`][osrlib.crawl.commands.Rest] clear it.
[`EXHAUSTED_DEFINITION`][osrlib.crawl.exploration.EXHAUSTED_DEFINITION] is the effect attached
under this kind.
"""

DEPRIVATION_KIND = "deprivation"
"""The effect kind of the penalty for going without food or water.

Query it the same way as [`FATIGUE_KIND`][osrlib.crawl.exploration.FATIGUE_KIND]. Nothing attaches
under this kind unless
[`Ruleset.deprivation_penalties`][osrlib.core.ruleset.Ruleset.deprivation_penalties] is on, because
the penalties for going hungry or thirsty are optional.
[`consume_provisions`][osrlib.crawl.exploration.consume_provisions] keeps the day counts it depends
on either way, in `session.deprivation`. The effect applies −1 to attack rolls. It attaches on the
first day a member goes without food or water, and is released on the first day they have both.
"""

_FATIGUE_DEFINITION = EffectDefinition(
    kind=FATIGUE_KIND,
    stacking="ignore",
    modifiers=(
        ModifierSpec(kind="attack_bonus", value=-1),
        ModifierSpec(kind="damage_bonus", value=-1),
    ),
)

EXHAUSTED_DEFINITION = EffectDefinition(
    kind=EXHAUSTED_KIND,
    condition=Condition.EXHAUSTED,
    stacking="ignore",
    modifiers=(
        ModifierSpec(kind="attack_bonus", value=-2),
        ModifierSpec(kind="damage_bonus", value=-2),
        ModifierSpec(kind="attack_penalty_of_attackers", value=2),
    ),
)
"""The exhaustion effect: −2 to attack rolls, −2 to damage rolls, and 2 points worse armour class.

The session attaches it to every living member who isn't already exhausted when a chase lasts
[`PURSUIT_ROUND_CAP`][osrlib.crawl.encounter.PURSUIT_ROUND_CAP] rounds and the party gets away, and
three turns of [`Rest`][osrlib.crawl.commands.Rest] release it. Attach this same definition with
[`EffectsLedger.attach`][osrlib.core.effects.EffectsLedger.attach] when your own code exhausts a
member. A second definition of your own would leave a member under two penalties at once. To ask
whether a member is exhausted, query [`EXHAUSTED_KIND`][osrlib.crawl.exploration.EXHAUSTED_KIND]
rather than this object.

The definition grants [`Condition.EXHAUSTED`][osrlib.core.effects.Condition] and stacks as `ignore`,
so attaching it to a member who is already exhausted does nothing. It has no duration, so it stays
until something releases it: in play, rest does, and time alone doesn't. The worse armour class is
an `attack_penalty_of_attackers` modifier of +2, so attackers of an exhausted creature get +2 to
hit, which is the same as descending armour class 2 points worse.
"""

_DEPRIVATION_DEFINITION = EffectDefinition(
    kind=DEPRIVATION_KIND,
    stacking="ignore",
    modifiers=(ModifierSpec(kind="attack_bonus", value=-1),),
)


# ---------------------------------------------------------------------- time and cadence


def exploration_rate(session) -> int:
    """Return the party's exploration rate in feet per turn.

    A party moves at the pace of its slowest walking member, so that member's movement rate is the
    party's. A walking member is a living member who isn't petrified: the party brings a statue along
    as it brings a dead member's body, so the statue's rate and load don't count. Read it to show how
    far the party moves in a turn, or to find out whether the party can move at all. A rate of 0 means
    that a walking member is carrying too much to move, or that no member walks. In the first case the
    session refuses a
    [`MoveParty`][osrlib.crawl.commands.MoveParty] with `exploration.move.cannot_move` and the
    reason `overloaded`, until the member lightens the load with
    [`DropItems`][osrlib.crawl.commands.DropItems] or [`GiveItems`][osrlib.crawl.commands.GiveItems].
    In the second case the session refuses it with the reason `no_living_member` when no member is
    living, and with the `character` param naming the first statue when every living member is petrified.
    A weakened member, as *raise dead* leaves its subject, "cannot carry heavy items", so their
    load limit is lower: under basic encumbrance they can't move while carrying treasure the
    referee judges significant, and under detailed encumbrance they can't move past 800 coins,
    the top of the band before the heaviest. Under detailed encumbrance, the party lifts that stop
    by dropping the load or handing it to another member. Under basic encumbrance, the stop lasts
    until the referee clears the judgment with
    [`SetCarryingTreasure`][osrlib.crawl.commands.SetCarryingTreasure], a treasure drop on an
    `Evade` included.

    Each member's rate is their rate for their load, from
    [`Character.movement_rate`][osrlib.core.character.Character.movement_rate], slowed in one order:
    halved while the member is `weakened`, as *raise dead* leaves them, then halved again under the
    `deprivation_penalties` ruleset flag for a member two or more days into the worse of their food
    and water tracks. A slowed member slows the whole party. *Haste* doesn't double this rate. The
    player view's `MemberView.movement_rate_feet` gives each member's slowed rate.

    You don't spend the rate yourself. The session counts each step against it on an odometer and
    advances the clock a turn when the odometer fills. The rate changes as the party's load does,
    so read it again after anything that changes what the party carries.

    Args:
        session (osrlib.crawl.session.GameSession): The running session.

    Returns:
        The slowest walking member's movement rate in feet per turn, or 0 when no member walks.

    Examples:
        ```python
        from osrlib.core.abilities import AbilityScore
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import Character
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import EnterDungeon
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.exploration import exploration_rate
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        hero = Character(
            name="Hild",
            class_id="fighter",
            race="human",
            level=1,
            xp=0,
            scores={ability: 12 for ability in AbilityScore},
            alignment=Alignment.LAWFUL,
            max_hp=8,
            current_hp=8,
        )
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        adventure = Adventure(
            name="A First Delve",
            town=TownSpec(name="Startingdale"),
            dungeons=(DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,)),),
        )
        session = GameSession.new(Party(members=[hero]), adventure, seed=7)
        session.execute(EnterDungeon(dungeon_id="crypt"))

        print(exploration_rate(session))
        # 120
        ```
    """
    return min((_member_movement_rate(session, member) for member in _walkers(session)), default=0)


def _fatigue_threshold(session) -> int:
    """Six unrested turns, or three when any living member is a day deprived and the flag is on."""
    if session.ruleset.deprivation_penalties:
        for member in session.party.living_members():
            state = session.deprivation.get(member.id)
            if state is not None and state.worst >= 1:
                return 3
    return 6


def check_fatigue(session) -> list[Event]:
    """Attach the fatigue penalty once the party has gone too long without a rest.

    The SRD's dungeon rule is that a party rests one turn in every six, and a party that presses on
    takes −1 to attack rolls and −1 to damage rolls until it does. This is the check for that rule.
    It reads the session's `turns_since_rest` counter. When the counter has reached the threshold, it
    attaches the fatigue effect to every living member who isn't fatigued already.

    [`GameSession.advance_turns`][osrlib.crawl.session.GameSession.advance_turns] calls this for
    every turn that passes while the session is in `exploring` mode, except a turn spent resting, so
    if you move time by executing commands, you don't call it. Call it yourself when you
    move the clock some other way. To ask whether the party is already fatigued, query
    [`FATIGUE_KIND`][osrlib.crawl.exploration.FATIGUE_KIND] against `session.ledger` instead of
    calling this. A [`Rest`][osrlib.crawl.commands.Rest] releases the effect and sets the counter back
    to zero once the party has rested one full turn, even if a wandering monster interrupts the rest
    later.

    The threshold is six unrested turns, or three when the `deprivation_penalties` ruleset flag is
    on and some living member has gone a full day without food or water.

    Args:
        session (osrlib.crawl.session.GameSession): The running session.

    Returns:
        The attachment events, closed by a [`FatigueEvent`][osrlib.crawl.events.FatigueEvent] with
        code `exploration.fatigue.gained`, when at least one member gained the effect on this call.
        The list is empty before the threshold, and empty when every living member is already
        fatigued, so calling this again during the same unrested stretch attaches nothing. A member
        who joins an already-tired party gains the effect on the next call.

    Examples:
        ```python
        from osrlib.core.abilities import AbilityScore
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import Character
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import EnterDungeon
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec, WanderingSpec
        from osrlib.crawl.exploration import FATIGUE_KIND, check_fatigue
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        hero = Character(
            name="Hild",
            class_id="fighter",
            race="human",
            level=1,
            xp=0,
            scores={ability: 12 for ability in AbilityScore},
            alignment=Alignment.LAWFUL,
            max_hp=8,
            current_hp=8,
        )
        # chance_in_six=0 keeps a wandering monster from interrupting the six turns.
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), wandering=WanderingSpec(chance_in_six=0))
        adventure = Adventure(
            name="A First Delve",
            town=TownSpec(name="Startingdale"),
            dungeons=(DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,)),),
        )
        session = GameSession.new(Party(members=[hero]), adventure, seed=7)
        session.execute(EnterDungeon(dungeon_id="crypt"))

        # advance_turns runs the check itself, so the fatigue event is already in its events.
        events, interrupted = session.advance_turns(6)
        assert not interrupted
        assert "exploration.fatigue.gained" in [event.code for event in events]
        assert session.ledger.active_on(hero.id, FATIGUE_KIND)

        print(check_fatigue(session))
        # []
        ```
    """
    if session.turns_since_rest < _fatigue_threshold(session):
        return []
    events: list[Event] = []
    attached = False
    for member in session.party.living_members():
        # Per member, not per party: someone who joined partway through the unrested
        # stretch, or who lost the effect some other way, is as tired as everyone else.
        if session.ledger.active_on(member.id, FATIGUE_KIND):
            continue
        _, attach_events = session.ledger.attach(
            _FATIGUE_DEFINITION,
            member.id,
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
        )
        events.extend(attach_events)
        attached = True
    if not attached:
        return []
    events.append(FatigueEvent(code="exploration.fatigue.gained"))
    return events


def _clear_fatigue(session) -> list[Event]:
    events: list[Event] = []
    cleared = False
    for member in session.party.members:
        for effect in list(session.ledger.active_on(member.id, FATIGUE_KIND)):
            events.extend(session.ledger.release(effect.effect_id, session.registry()))
            cleared = True
    session.turns_since_rest = 0
    if cleared:
        events.append(FatigueEvent(code="exploration.fatigue.recovered"))
    return events


def _credit_exhaustion_rest(session, rest_turns: int) -> list[Event]:
    """Credit rest turns against running exhaustion, which three full turns clear."""
    events: list[Event] = []
    recovered = False
    for member in session.party.members:
        for effect in list(session.ledger.active_on(member.id, EXHAUSTED_KIND)):
            effect.state["rest_turns"] = effect.state.get("rest_turns", 0) + rest_turns
            if effect.state["rest_turns"] >= _EXHAUSTION_REST_TURNS:
                events.extend(session.ledger.release(effect.effect_id, session.registry()))
                recovered = True
    if recovered:
        from osrlib.crawl.events import ExhaustionEvent

        events.append(ExhaustionEvent(code="encounter.exhaustion.recovered"))
    return events


def consume_provisions(session) -> list[Event]:
    """Feed and water every living member for one day, and report who went short.

    Each marching day adds one chance to forage. At a meal outside town, roll for one pending day.
    Add any food found to the rations in the party's packs to decide who eats. When food runs short, feed the
    members who have gone longest without food first, breaking ties in marching order. Among those who eat,
    give foraged food to members without rations first, then to the others in marching order. Discard any surplus.

    Each remaining eater takes a ration from their own pack if possible. Otherwise use the pack with the most
    rations left, breaking ties in marching order. Use standard rations before iron ones. One waterskin supplies
    everyone and never runs out. In town, cancel pending foraging rolls. Each member eats their own ration if
    they have one, and the town feeds everyone else and provides water.

    Ignore dead members' packs. Petrified members neither eat nor drink. Their supplies don't count, they get
    no event, and their days without food and water stay unchanged.

    [`GameSession.advance_rounds`][osrlib.crawl.session.GameSession.advance_rounds] calls this each
    time the clock crosses into a new day, and every command that passes time goes through it, so
    if you move time by executing commands, you don't call this. Call it yourself when you
    move the clock some other way.

    `session.deprivation` maps each member's id to a
    [`DeprivationState`][osrlib.crawl.states.DeprivationState] that counts the days in a row the
    member has gone without food and without water. A day with food sets the food count back to
    zero, and a day without adds one, and the same goes for water. This function keeps the counts
    however the ruleset is set, so you can show a hunger indicator without turning the penalties on.
    When [`Ruleset.deprivation_penalties`][osrlib.core.ruleset.Ruleset.deprivation_penalties] is on,
    the member also takes penalties from the counts: −1 to attack rolls and fatigue twice as fast
    from one day, half movement from two, and 1d4 damage a day from three. Food and water don't add
    up: the worse of the two counts sets the penalty. The SRD gives examples rather than a schedule,
    so osrlib chose this one and records it in the
    [adaptations register](https://mmacy.github.io/osrlib-python/adaptations/), with the order in
    which the party shares its rations.

    Args:
        session (osrlib.crawl.session.GameSession): The running session.

    Returns:
        A [`ForagingEvent`][osrlib.crawl.events.ForagingEvent] if the party foraged, then
        one [`ProvisionsEvent`][osrlib.crawl.events.ProvisionsEvent] per living member who isn't
        petrified, per resource, food then water, in marching order, coded
        `exploration.provisions.consumed` or `exploration.provisions.short`. A food event's
        `from_id` names the companion whose ration the member ate, when it wasn't their own.
        Under the flag, each member's pair is followed by the events of the deprivation schedule:
        the effect attaching or releasing, and the damage from the third day on.

    Examples:
        ```python
        from osrlib.core.abilities import AbilityScore
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import Character
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import EnterDungeon
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.exploration import consume_provisions
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        hero = Character(
            name="Hild",
            class_id="fighter",
            race="human",
            level=1,
            xp=0,
            scores={ability: 12 for ability in AbilityScore},
            alignment=Alignment.LAWFUL,
            max_hp=8,
            current_hp=8,
        )
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        adventure = Adventure(
            name="A First Delve",
            town=TownSpec(name="Startingdale"),
            dungeons=(DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,)),),
        )
        session = GameSession.new(Party(members=[hero]), adventure, seed=7)
        session.execute(EnterDungeon(dungeon_id="crypt"))

        events = consume_provisions(session)  # Hild carries no rations and no waterskin
        print([(event.code, event.kind) for event in events])
        # [('exploration.provisions.short', 'food'), ('exploration.provisions.short', 'water')]

        assert session.deprivation[hero.id].worst == 1
        ```
    """
    members = _provisioned_members(session)
    in_town = _location(session).kind == "town"
    foraged, events = _forage(session) if members else (0, [])
    # The whole day's plan comes first, so the events below follow marching order whatever pass fed a member.
    meals = _plan_meals(session, members, in_town, foraged)
    watered = in_town or any(_carries_water(member) for member in members)
    for member in members:
        state = session.deprivation.get(member.id)
        if state is None:
            state = DeprivationState()
            session.deprivation[member.id] = state
        if member.id in meals or in_town:
            from_id = None
            if (meal := meals.get(member.id)) is not None:
                source, item_id = meal
                _consume_item(source, item_id)
                if source is not member:
                    from_id = source.id
            state.food_days = 0
            events.append(
                ProvisionsEvent(
                    code="exploration.provisions.consumed", character_id=member.id, kind="food", from_id=from_id
                )
            )
        else:
            state.food_days += 1
            events.append(ProvisionsEvent(code="exploration.provisions.short", character_id=member.id, kind="food"))
        if watered:
            state.water_days = 0
            events.append(ProvisionsEvent(code="exploration.provisions.consumed", character_id=member.id, kind="water"))
        else:
            state.water_days += 1
            events.append(ProvisionsEvent(code="exploration.provisions.short", character_id=member.id, kind="water"))
        if session.ruleset.deprivation_penalties:
            events.extend(_sync_deprivation(session, member, state))
    return events


def _forage(session) -> tuple[int, list[Event]]:
    """Return the number of meals found and any foraging event for this meal.

    The party forages once for each marching day. A meal in town needs nothing from the wilds.
    """
    journey = session.party_state.journey
    if journey is None or not journey.forages:
        return 0, []
    if _location(session).kind == "town":
        journey.forages = 0
        return 0, []
    journey.forages -= 1
    die, people = roll_foraging(session.streams.get(TRAVEL_STREAM))
    code = "travel.foraging.found" if people else "travel.foraging.nothing"
    return people, [ForagingEvent(code=code, roll=die, people=people)]


def _plan_meals(session, members: list, in_town: bool, foraged: int) -> dict[str, tuple | None]:
    """Who eats today and which pack supplies each ration.

    An entry of `None` means the member eats foraged food. In town, members without entries eat at the town's expense.
    Outside town only members with entries eat.
    """
    stocks = {member.id: _ration_counts(member) for member in members}
    meals: dict[str, tuple | None] = {}
    if in_town:
        eaters = members
    else:
        rations = sum(sum(stock.values()) for stock in stocks.values())
        eaters = _food_eaters(members, rations + foraged, session.deprivation)
        empty_first = sorted(eaters, key=lambda eater: any(stocks[eater.id].values()))
        meals = {eater.id: None for eater in empty_first[:foraged]}
    for member in eaters:
        if member.id not in meals and any(stocks[member.id].values()):
            meals[member.id] = (member, _take_ration(stocks[member.id]))
    if in_town:
        return meals
    for member in eaters:
        if member.id in meals:
            continue
        # max() keeps the first of equal packs, which is the first in marching order.
        donor = max(members, key=lambda candidate: sum(stocks[candidate.id].values()))
        meals[member.id] = (donor, _take_ration(stocks[donor.id]))
    return meals


def _take_ration(stock: dict[str, int]) -> str:
    """Count one ration out of a pack's stock, standard before iron, and return its item id."""
    item_id = "rations_standard" if stock["rations_standard"] else "rations_iron"
    stock[item_id] -= 1
    return item_id


_RATION_ITEMS: tuple[str, ...] = ("rations_standard", "rations_iron")
"""The items a member eats, in the order a pack gives them."""


def _ration_counts(member) -> dict[str, int]:
    """The member's carried rations by item id, standard and iron, as the player view's supplies count them."""
    counts = dict.fromkeys(_RATION_ITEMS, 0)
    for instance in member.inventory.all_instances():
        if isinstance(instance, MagicItemInstance):
            continue
        if instance.template.id in counts:
            counts[instance.template.id] += instance.quantity
    return counts


def _food_eaters(members: list, rations: int, deprivation: Mapping) -> list:
    """Choose who eats outside town, in marching order.

    When food runs short, prioritize the longest hungry, then marching order. The player view uses the same
    rule to forecast shortages from packed rations alone. The actual meal can include foraged food.

    Args:
        members: The provisioned members, in marching order.
        rations: Number of meals available from all sources included in this calculation.
        deprivation: Each member's `DeprivationState` by id. A member with no entry has gone 0 days without food.

    Returns:
        The members who eat, in marching order.
    """
    if rations >= len(members):
        return list(members)

    def hunger(index: int) -> tuple[int, int]:
        state = deprivation.get(members[index].id)
        return (-(state.food_days if state is not None else 0), index)

    chosen = sorted(sorted(range(len(members)), key=hunger)[:rations])
    return [members[index] for index in chosen]


def _provisioned_members(session) -> list:
    """The members the daily provisions step feeds and waters: the living members who aren't petrified, in order.

    A petrified member is stone with their equipment, as the OSE SRD's *flesh to stone* "Transforms a living creature
    (including equipment) into stone", so the step leaves the statue, its rations, and its deprivation counts as they
    were. Only these members' packs feed and water the party, so a statue's rations and waterskin and a dead member's
    pack are never drawn on. The player view's food and water fields in `SuppliesView` count the same members.
    """
    return [member for member in session.party.living_members() if not has_condition(member, Condition.PETRIFIED)]


def _carries_water(member) -> bool:
    """Whether the member carries a waterskin: the check `consume_provisions` makes of each provisioned member.

    One waterskin waters the whole party, so the daily step and the player view's `SuppliesView.water_short_ids` both
    ask whether this holds for any provisioned member, and the view and the daily check can't disagree.
    """
    return _find_item(member, "waterskin") is not None


def _sync_deprivation(session, member, state) -> list[Event]:
    """Apply the deprivation schedule: −1 attack at one day, 1d4/day at three."""
    events: list[Event] = []
    active = session.ledger.active_on(member.id, DEPRIVATION_KIND)
    if state.worst >= 1 and not active:
        _, attach_events = session.ledger.attach(
            _DEPRIVATION_DEFINITION,
            member.id,
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
        )
        events.extend(attach_events)
    elif state.worst == 0 and active:
        for effect in list(active):
            events.extend(session.ledger.release(effect.effect_id, session.registry()))
    if state.worst >= 3:
        result = roll("1d4", session.streams.get(EFFECTS_STREAM))
        events.extend(
            deal_damage(
                member,
                result.total,
                source=DamageSource(kind="deprivation"),
                rolls=result.rolls,
                clock=session.clock,
            )
        )
    return events


# ---------------------------------------------------------------------- wandering


def wandering_interval(session) -> int:
    """Return how many turns pass between wandering-monster checks on the level the party is on.

    Each dungeon level has an interval, set in its
    [`WanderingSpec`][osrlib.crawl.dungeon.WanderingSpec]. The default is two turns, as in the SRD.
    The session counts turns against this number. When the count reaches it, the session runs
    [`wandering_check`][osrlib.crawl.exploration.wandering_check] and starts counting again. Read it
    to show how often the checks come, or to run checks on the same schedule from a clock of your
    own.

    Args:
        session (osrlib.crawl.session.GameSession): The running session.

    Returns:
        The interval in turns for the level the party is on. Outside a dungeon it's 1000000000, a
            number the turn counter never reaches. The daily check on the road uses
            [`Journey.check`][osrlib.crawl.states.Journey.check] instead.

    Examples:
        ```python
        from osrlib.core.abilities import AbilityScore
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import Character
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import EnterDungeon
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.exploration import wandering_interval
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        hero = Character(
            name="Hild",
            class_id="fighter",
            race="human",
            level=1,
            xp=0,
            scores={ability: 12 for ability in AbilityScore},
            alignment=Alignment.LAWFUL,
            max_hp=8,
            current_hp=8,
        )
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        adventure = Adventure(
            name="A First Delve",
            town=TownSpec(name="Startingdale"),
            dungeons=(DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,)),),
        )
        session = GameSession.new(Party(members=[hero]), adventure, seed=7)

        print(wandering_interval(session))  # the session starts in town
        # 1000000000

        session.execute(EnterDungeon(dungeon_id="crypt"))
        print(wandering_interval(session))
        # 2
        ```
    """
    if _location(session).kind != "dungeon":
        return 10**9
    return _level(session).wandering.interval_turns


def wandering_check(session, *, resting: bool = False) -> tuple[list[Event], bool]:
    """Check for wandering monsters in a dungeon and open an encounter if any appear.

    On a hex, use [`Travel`][osrlib.crawl.commands.Travel] or [`Rest`][osrlib.crawl.commands.Rest].
    The game checks for encounters as time passes and reports each check to the referee in an
    [`EncounterCheckEvent`][osrlib.crawl.events.EncounterCheckEvent].

    [`GameSession.advance_turns`][osrlib.crawl.session.GameSession.advance_turns] calls this every
    [`wandering_interval`][osrlib.crawl.exploration.wandering_interval] turns while the session is in
    `exploring` mode, so if you move time by executing commands, you don't call it. Call it
    yourself to run the checks from a clock of your own, or to make an extra check the rules don't
    schedule.

    Every check clears the session's noise flag, because the noise has now counted for a check.

    When monsters come, the check also changes these:

    - It spawns the monsters into the session and opens an encounter.
    - It puts the session in `encounter` mode, or in `battle` mode when the monsters attack at
      once. The session then refuses the exploring commands and accepts the encounter commands.
    - When `advance_turns` made the call, it passes no more time.

    The chance in six starts from the level's chance and changes like this:

    - +1 for noise since the last check.
    - +1 for light as bright as daylight, except on a level that daylight lights already
      ([`LevelSpec.light`][osrlib.crawl.dungeon.LevelSpec.light]).
    - −1 while the party hides. Resting alone doesn't count. The OSE SRD lowers the chance only
      for a party that rests quietly in an out-of-the-way place, which it calls hiding. To have
      the party hide, send a [`Rest`][osrlib.crawl.commands.Rest] with `hidden` set.

    The chance is limited to the range 0 to 6. When it's 0, the check makes no random roll and
    reports that no monsters came. On a level whose
    [`WanderingSpec.enabled`][osrlib.crawl.dungeon.WanderingSpec.enabled] is `False`, the chance is 0
    whatever the noise and light, and `advance_turns` doesn't call this function at all.

    A row of the level's own table can depend on the adventure's state. When the row the check rolls is a
    [`WanderingRow`][osrlib.crawl.dungeon.WanderingRow] whose
    [`requires`][osrlib.crawl.dungeon.WanderingRow.requires] condition doesn't hold, the row is absent: the check
    finds nothing that time. It doesn't roll the table again for another row, it rolls no count dice, it
    spawns nothing, it opens no encounter, and it returns False. Its draws are the d6 and the roll on the table,
    the same two a present row makes before its count, so the condition never adds a draw. The check's
    [`WanderingCheckEvent`][osrlib.crawl.events.WanderingCheckEvent] has `encounter` false and
    [`absent_row`][osrlib.crawl.events.WanderingCheckEvent.absent_row] set to the row's name. The built-in
    tables have no conditions, so a level without a table of its own never has an absent row.

    The check, the roll on the encounter table, and the number of monsters use
    [`WANDERING_STREAM`][osrlib.crawl.session.WANDERING_STREAM], one of the session's named
    random number streams. The monsters and the encounter that follows use their own streams.

    Args:
        session (osrlib.crawl.session.GameSession): The running session.
        resting: True while the party rests quietly in an out-of-the-way place, which the OSE SRD
            calls hiding. It applies the −1 to the chance. A plain rest passes False.

    Returns:
        The check's events, and True when an encounter opened. The events start with one
        [`WanderingCheckEvent`][osrlib.crawl.events.WanderingCheckEvent] that contains the chance and
        the roll, with `roll` set to None when the chance was 0. When monsters come, the encounter's opening
        events follow it, after an
        [`NpcPartySpawnedEvent`][osrlib.crawl.events.NpcPartySpawnedEvent] when the monsters are an
        NPC party.

    Raises:
        ValueError: If the party isn't in a dungeon. The call changes nothing before it raises. To check first, test
            that `session.dungeon_state.location.kind` is `"dungeon"`.

    Examples:
        ```python
        from osrlib.core.abilities import AbilityScore
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import Character
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import EnterDungeon
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.exploration import wandering_check
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        hero = Character(
            name="Hild",
            class_id="fighter",
            race="human",
            level=1,
            xp=0,
            scores={ability: 12 for ability in AbilityScore},
            alignment=Alignment.LAWFUL,
            max_hp=8,
            current_hp=8,
        )
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        adventure = Adventure(
            name="A First Delve",
            town=TownSpec(name="Startingdale"),
            dungeons=(DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,)),),
        )
        session = GameSession.new(Party(members=[hero]), adventure, seed=7)
        session.execute(EnterDungeon(dungeon_id="crypt"))

        events, encountered = wandering_check(session)
        check = events[0]
        print((check.chance, check.roll, encountered))  # 1 in 6, rolled a 4, nothing came
        # (1, 4, False)
        ```
    """
    from osrlib.crawl.session import WANDERING_STREAM

    level = _level(session)
    if not level.wandering.enabled:
        # The level turns its checks off, so the noise since the last check has nothing to raise.
        session.noise_since_check = False
        return [WanderingCheckEvent(chance=0, roll=None, encounter=False)], False
    chance = level.wandering.chance_in_six
    if session.noise_since_check:
        chance += 1
    if session.bright_light() and not _daylight(session):
        # The SRD raises the chance for "bright light sources in a dark environment", and daylight isn't dark.
        chance += 1
    if resting:
        chance -= 1
    chance = max(0, min(6, chance))
    session.noise_since_check = False
    stream = session.streams.get(WANDERING_STREAM)
    if chance == 0:
        return [WanderingCheckEvent(chance=0, roll=None, encounter=False)], False
    check_roll = stream.randbelow(6) + 1
    hit = check_roll <= chance
    if not hit:
        return [WanderingCheckEvent(chance=chance, roll=check_roll, encounter=False)], False
    table = level.wandering.table or load_encounter_tables().for_level(level.number)
    row = roll_encounter_row(table, stream)
    if isinstance(row, WanderingRow) and row.requires is not None and not session._condition_holds(row.requires):
        # The row is absent: its creature is gone, so the check finds nothing. The d6 and the table roll are the
        # draws a present row makes too, and nothing rolls after them.
        absent = WanderingCheckEvent(chance=chance, roll=check_roll, encounter=False, absent_row=row.name)
        return [absent], False
    events: list[Event] = [WanderingCheckEvent(chance=chance, roll=check_roll, encounter=True)]
    # Wandering monsters know the dungeon, so nothing surprises them there.
    events.extend(_meet(session, row, stream, kind="wandering", monsters_roll_surprise=False))
    return events, True


def _meet(
    session, row: EncounterTableRow, stream, *, kind: str, monsters_roll_surprise: bool, campfire: bool = False
) -> list[Event]:
    """Generate the group for a dungeon or wilderness table row and open the encounter.

    Use the calling check's stream for counts and variants. NPC parties can be surprised even when other
    wandering monsters can't. A visible light in the dark still gives the party away.
    """
    from osrlib.crawl import encounter as encounter_module

    if row.count_fixed is not None:
        count = row.count_fixed
    else:
        assert row.count_dice is not None  # the row model guarantees exactly one of the two
        count = roll(row.count_dice, stream).total
    count = max(1, count)
    entry = row.entry
    if entry.kind == "npc_party":
        # NPC parties use the normal reaction roll and can parley.
        if isinstance(row, HighLevelPartyRow):
            # The expert party kind alone doesn't specify the leader's and followers' classes and levels.
            party, bundle, npc_events = _field_high_level_party(session, row)
        else:
            party, bundle, npc_events = _field_npc_party(session, entry.party_kind, count)
        events: list[Event] = list(npc_events)
        events.extend(
            encounter_module._open_encounter(
                session,
                groups=[(*encounter_module._group_labels(session, party.members), party.members)],
                kind=kind,
                monsters_roll_surprise=True,
                campfire=campfire,
            )
        )
        _assign_carried(session, [({}, bundle)])
        return events
    template_ids = select_encounter_individuals(entry, count, stream)
    instances = []
    for template_id in template_ids:
        instances.extend(session.spawn(template_id, 1))
    # On a hex, a group's treasure comes with the group as the encounter opens.
    carried = [] if session.mode is SessionMode.TRAVELING else [_generate_carried_treasure(session, instances)]
    events = encounter_module._open_encounter(
        session,
        groups=[(*encounter_module._group_labels(session, instances, row_name=row.name), instances)],
        kind=kind,
        monsters_roll_surprise=monsters_roll_surprise,
        campfire=campfire,
    )
    if carried:
        _assign_carried(session, carried)
    return events


# ---------------------------------------------------------------------- rest


_REST_TURNS: Mapping[Literal["turn", "night", "day"], int] = MappingProxyType({"turn": 1, "night": 48, "day": 144})
"""How many turns each kind of rest takes, shortest first. The player view's `rests` reads it too."""

_EXHAUSTION_REST_TURNS = 3
"""The turns of rest that clear exhaustion. The OSE SRD's Evasion and Pursuit page says "The penalties for exhaustion
last until characters have rested for three full turns."
"""


def _handle_rest(session, command: Rest) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl._travel import _camp_rounds, _count_rest, _make_waiting_check, _pass_outdoors

    turns = _REST_TURNS[command.kind]
    start = session.clock.rounds
    rested: int | None = None
    if session.mode is SessionMode.TRAVELING:
        rounds = _camp_rounds(session, command.kind)
        turns = rounds // ROUNDS_PER_TURN
        # A party that stops for a turn lights no fire.
        campfire = command.kind != "turn"
        resting_events, met = _make_waiting_check(session, campfire=campfire)
        rested = 0
        if not met:
            passage = _pass_outdoors(session, rounds, until_death=True, checks=True, campfire=campfire)
            resting_events.extend(passage.events)
            rested, met = passage.rounds, passage.cut == "met"
        interrupted = met or rested < rounds
    elif turns == 1:
        resting_events, interrupted = _spend_turn(session, resting=True, hidden=command.hidden)
    else:
        resting_events, interrupted = session.advance_turns(turns, resting=True, hidden=command.hidden)
    events = list(resting_events)
    if turns > 1:
        session.odometer_thirds = 0
    if interrupted:
        # The wandering check is the first step of a turn, so every whole turn that passed before it is a full turn
        # rested. On the road a death or an encounter ends the rest, and every whole turn before it counts. Those turns
        # still clear fatigue and count toward recovery from exhaustion, but an interrupted rest isn't sleep and heals
        # nobody.
        rested_turns = (session.clock.rounds - start if rested is None else rested) // ROUNDS_PER_TURN
        if rested_turns:
            events.extend(_clear_fatigue(session))
            events.extend(_credit_exhaustion_rest(session, rested_turns))
        events.append(RestedEvent(code="exploration.rest.interrupted", kind=command.kind))
        return [], events
    events.extend(_clear_fatigue(session))
    events.extend(_credit_exhaustion_rest(session, turns))
    if command.kind != "turn":
        session.sleep_count += 1
        events.extend(_count_rest(session, command.kind))
    if command.kind == "day":
        for member in session.party.living_members():
            hurt = member.current_hp < member.max_hp
            healing = natural_healing(member, session.streams.get(EFFECTS_STREAM), ledger=session.ledger)
            # A member at full hit points has nothing to report. The roll still happens, so a rest draws the same
            # numbers whatever the party's hit points are.
            if hurt:
                events.extend(healing)
    events.append(RestedEvent(code="exploration.rest.rested", kind=command.kind))
    return [], events


# ---------------------------------------------------------------------- town services

HEALING_SERVICES: Mapping[HealingService, tuple[str, int]] = MappingProxyType(
    {
        "cure_light_wounds": ("cure_light_wounds", 25),
        "cure_serious_wounds": ("cure_serious_wounds", 100),
        "cure_disease": ("cure_disease", 150),
        "neutralize_poison": ("neutralize_poison", 150),
        "remove_curse": ("remove_curse_c", 200),
        "raise_dead": ("raise_dead", 1500),
    }
)
"""The temple's healing services: each service name mapped to its spell id and its standard price in gold pieces.

The keys are the [`HealingService`][osrlib.crawl.commands.HealingService] values that
[`PurchaseHealing`][osrlib.crawl.commands.PurchaseHealing] accepts in its `service` field. The
spell id is the spell the temple casts, which is why *remove curse* maps to `remove_curse_c`, the
cleric's version of that spell rather than the magic-user's.

A town charges the standard price for a service unless the adventure sets a different price for
that service in [`TownSpec.healing_prices`][osrlib.crawl.adventure.TownSpec.healing_prices]. To show a
town's price list, or to check the party's gold against a price before you send the command, read
[`PlayerView.town_healing_prices`][osrlib.crawl.views.PlayerView.town_healing_prices], which gives
what the party's town charges for every service.

The SRD's town rules don't list temple services, so osrlib chose these names and prices and records
the choice in [the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/). Every
service is available in any town with a temple. A town has one unless its author listed the town's
[`offered_services`][osrlib.crawl.adventure.TownSpec.offered_services] without it.

The mapping is read-only, so assigning or deleting an entry raises `TypeError`.

```python
from osrlib.crawl.exploration import HEALING_SERVICES

print(HEALING_SERVICES["remove_curse"])
# ('remove_curse_c', 200)
```
"""


_HANDLERS = {
    MoveParty: _handle_move_party,
    TurnParty: _handle_turn_party,
    ReorderParty: _handle_reorder_party,
    SetPartyColumns: _handle_set_party_columns,
    OpenDoor: _handle_open_door,
    CloseDoor: _handle_close_door,
    ForceDoor: _handle_force_door,
    WedgeDoor: _handle_wedge_door,
    ListenAtDoor: _handle_listen_at_door,
    PickLock: _handle_pick_lock,
    Search: _handle_search,
    InspectTreasure: _handle_inspect_treasure,
    RemoveTreasureTrap: _handle_remove_treasure_trap,
    TakeTreasure: _handle_take_treasure,
    DropItems: _handle_drop_items,
    GiveItems: _handle_give_items,
    LightSource: _handle_light_source,
    ExtinguishSource: _handle_extinguish_source,
    EquipItem: _handle_equip_item,
    UnequipItem: _handle_unequip_item,
    Rest: _handle_rest,
    PrepareSpells: _handle_prepare_spells,
    LearnSpell: _handle_learn_spell,
    CastSpell: _handle_cast_spell,
    UseItem: _handle_use_item,
    UseStairs: _handle_use_stairs,
    EnterDungeon: _handle_enter_dungeon,
    TravelToTown: _handle_travel_to_town,
    PurchaseEquipment: _handle_purchase_equipment,
    SellTreasure: _handle_sell_treasure,
    PurchaseHealing: _handle_purchase_healing,
    ExchangeCoins: _handle_exchange_coins,
    TakeItems: _handle_take_items,
    WakeMember: _handle_wake_member,
    ReadyItem: _handle_ready_item,
    UseFeature: _handle_use_feature,
}
"""The command classes this module handles, each mapped to the function that handles it.

`_handle_rest` is in this module, because a rest clears the fatigue that `check_fatigue` attaches. The other handlers
are in the private modules beside this one, one module for each kind of command, like `_movement` for `MoveParty`
and `_doors` for `OpenDoor`.

[`GameSession`][osrlib.crawl.session.GameSession] merges this mapping into its private handler
table the first time it dispatches a command, alongside the encounter, battle, and referee mappings.
There is no registration point here: the table is private to this module, and the only documented
way to run a command is [`GameSession.execute`][osrlib.crawl.session.GameSession.execute], which
picks the handler, runs the mode check, and does the logging and bookkeeping a handler alone would
skip.
"""

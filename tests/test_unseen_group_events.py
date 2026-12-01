"""The players' events tell of a group's conditions only while a member can see the group (#618).

Since #594 a battle's player view shows a group's conditions only while a member can see it, as `seen_by` reports. In
2.18.0 the condition events still went to the players: a cleric with no light who turned skeletons in a dark hall
sent the players a `condition_gained` for each skeleton, and a board built from those events showed conditions the
view hid. Now a `ConditionGainedEvent` or `ConditionRemovedEvent` about a creature of a group that the party can't
see has referee visibility, so the players' events take a board from the view before a command to the view after it.
A blow between two creatures of such a group goes to the referee too. A death stays with the players, and so does the
result of the party's own turning.
"""

from collections import Counter, defaultdict

from osrlib.core.effects import Condition, EffectDefinition
from osrlib.core.events import (
    AttackRolledEvent,
    ConditionGainedEvent,
    ConditionRemovedEvent,
    DamageDealtEvent,
    Event,
    UndeadTurnedEvent,
    Visibility,
)
from osrlib.core.spells import MemorizedSpell, memorize_spells
from osrlib.crawl.commands import (
    BattleDeclaration,
    Command,
    EngageBattle,
    EnterDungeon,
    ResolveBattleRound,
    SessionMode,
    SpawnMonsters,
)
from osrlib.crawl.events import player_copy
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.data import load_classes, load_spells
from positions_fixtures import HILD, OSRIC, attach, battle, character, hall, hold_monsters

CONDITION_EVENTS = (ConditionGainedEvent, ConditionRemovedEvent)


class Board:
    """What a client knows of each creature's conditions from the players' copy of the events alone."""

    def __init__(self) -> None:
        self.held: defaultdict[str, Counter[str]] = defaultdict(Counter)
        self.dead: set[str] = set()

    def start(self, game: GameSession) -> Board:
        """Take the conditions the player view shows before the first command, creature by creature."""
        for group in game.view(Visibility.PLAYER).encounter.groups:
            if group.seen_by:
                for member in group.members:
                    for active in game.combatant(member.id).conditions:
                        self.held[member.id][active.condition.value] += 1
        return self

    def apply(self, events) -> None:
        for event in events:
            copy = player_copy(event)
            if isinstance(copy, ConditionGainedEvent):
                if copy.condition == Condition.DEAD.value:
                    self.dead.add(copy.target_id)
                else:
                    self.held[copy.target_id][copy.condition] += 1
            elif isinstance(copy, ConditionRemovedEvent):
                if copy.condition == Condition.DEAD.value:
                    self.dead.discard(copy.target_id)
                else:
                    self.held[copy.target_id][copy.condition] -= 1

    def counts(self, group) -> dict[str, int]:
        """The group's condition counts as the board has them, over the living members the view lists."""
        tally: Counter[str] = Counter()
        for member in group.members:
            if member.id in self.dead:
                continue
            tally.update(condition for condition, records in self.held[member.id].items() if records > 0)
        return dict(tally)


def agrees(game: GameSession, board: Board) -> None:
    view = game.view(Visibility.PLAYER)
    if view.encounter is None:
        return
    for group in view.encounter.groups:
        assert board.counts(group) == dict(group.condition_counts), (group.id, group.seen_by)


def send(game: GameSession, board: Board, command: Command) -> list[Event]:
    """Execute the command, apply its events to the board, and check the board against the view after it."""
    result = game.execute(command)
    assert result.accepted, [rejection.code for rejection in result.rejections]
    board.apply(result.events)
    agrees(game, board)
    return list(result.events)


def dark_hall(seed: int, first: str, *, spells: tuple[str, ...] = ()) -> GameSession:
    """bxvtt's party of two with no gear, so no light and no infravision, in a dark 2 by 2 hall."""
    members = [character("First", first, level=1, hp=8), character("Hild", "fighter", level=1, hp=8)]
    if spells:
        members[0].spell_book = spells
        memorize_spells(
            members[0], load_classes().get(first), load_spells(), [MemorizedSpell(spell_id=s) for s in spells]
        )
    return GameSession.new(Party(members=members), hall(), seed=seed)


def play_repro(game: GameSession, template_id: str, count: int, declare) -> list[Event]:
    """Spawn the group 25' away, engage, and resolve rounds while the battle lasts, checking after every command."""
    board = Board()
    events = send(game, board, EnterDungeon(dungeon_id="crypt"))
    events += send(game, board, SpawnMonsters(template_id=template_id, count_fixed=count, distance_feet=25))
    if game.mode is SessionMode.ENCOUNTER:
        events += send(game, board, EngageBattle())
    for round_number in range(3):
        if game.mode is not SessionMode.BATTLE:
            break
        declarers = game.view(Visibility.PLAYER).encounter.declarers
        first = game.party.members[0]
        declarations = tuple(
            declare(game, first, round_number)
            if member_id == first.id
            else BattleDeclaration(character_id=member_id, action="hold")
            for member_id in declarers
        )
        events += send(game, board, ResolveBattleRound(declarations=declarations))
    return events


def turning(game, cleric, round_number):
    return BattleDeclaration(character_id=cleric.id, action="turn_undead")


def sleep_once(game, caster, round_number):
    if round_number:
        return BattleDeclaration(character_id=caster.id, action="hold")
    return BattleDeclaration(
        character_id=caster.id,
        action="cast",
        spell_id="sleep",
        spell_mode="hd_budget",
        target_group_id=game.encounter.groups[0].id,
    )


def test_turning_skeletons_in_the_dark_tells_the_players_only_what_the_view_shows():
    """bxvtt's repro: on seed 6 the turned skeletons get away, and on seed 10 the turning splits the group."""
    for seed in (6, 10):
        game = dark_hall(seed, "cleric")
        events = play_repro(game, "skeleton", 6, turning)

        turned = [event for event in events if isinstance(event, CONDITION_EVENTS) and event.condition == "turned"]
        assert turned, f"precondition: seed {seed} turns skeletons"
        assert all(event.visibility is Visibility.REFEREE for event in turned)
        # The result of the cleric's own attempt is the player's, as the SRD's Cleric page has the player roll it.
        outcomes = [event for event in events if isinstance(event, UndeadTurnedEvent)]
        assert outcomes and all(event.visibility is Visibility.PLAYER for event in outcomes)
        assert any(event.affected_ids for event in outcomes) and any(
            outcome.group_ids for event in outcomes for outcome in event.types
        )


def test_sleep_cast_at_goblins_in_the_dark_tells_the_players_only_what_the_view_shows():
    """The reviewer's repro: *sleep* cast at goblins that the party can't see."""
    game = dark_hall(1, "magic_user", spells=("sleep",))
    events = play_repro(game, "goblin", 4, sleep_once)

    asleep = [event for event in events if isinstance(event, ConditionGainedEvent) and event.condition == "asleep"]
    assert asleep, "precondition: the sleep takes a goblin"
    assert all(event.visibility is Visibility.REFEREE for event in asleep)


def test_a_seen_group_still_tells_the_players_of_its_conditions():
    """With a torch lighting the goblins 20' away, the sleep's events reach the players, as before."""
    game = battle(roster=(("Wren", "magic_user"), HILD), count=4, distance=20, light=True, spells={"Wren": ("sleep",)})
    board = Board()
    assert game.view(Visibility.PLAYER).encounter.groups[0].seen_by, "precondition: the torch lights the goblins"
    wren, hild = game.party.members
    declarations = (sleep_once(game, wren, 0), BattleDeclaration(character_id=hild.id, action="hold"))
    events = send(game, board, ResolveBattleRound(declarations=declarations))

    asleep = [event for event in events if isinstance(event, ConditionGainedEvent) and event.condition == "asleep"]
    assert asleep and all(event.visibility is Visibility.PLAYER for event in asleep)


def unseen_world(*, timed: bool) -> GameSession:
    """Three goblins in the dark 40' away, held still. With `timed`, one is asleep for two rounds."""
    game = battle(roster=(HILD, OSRIC), count=3, distance=40)
    hold_monsters(game)
    if timed:
        nap = EffectDefinition(kind="sleep", condition=Condition.ASLEEP, duration_unit="round", duration_amount=2)
        attach(game, nap, game.encounter.groups[0].monster_ids[0])
    return game


def test_an_unseen_goblin_waking_looks_the_same_to_the_players_as_one_never_asleep():
    """Two worlds that differ only in whether a goblin of the unseen group sleeps give the players the same."""
    napping, awake = unseen_world(timed=True), unseen_world(timed=False)
    assert not napping.view(Visibility.PLAYER).encounter.groups[0].seen_by, "precondition: nobody sees the goblins"
    removed = []
    for _ in range(4):
        results = []
        for game in (napping, awake):
            result = game.execute(
                ResolveBattleRound(
                    declarations=tuple(
                        BattleDeclaration(character_id=member.id, action="hold") for member in game.party.members
                    )
                )
            )
            assert result.accepted
            results.append(result)
        copies = [[player_copy(event) for event in result.events] for result in results]
        assert [c for c in copies[0] if c is not None] == [c for c in copies[1] if c is not None]
        assert napping.view(Visibility.PLAYER) == awake.view(Visibility.PLAYER)
        removed += [event for event in results[0].events if isinstance(event, ConditionRemovedEvent)]
    assert removed, "precondition: the nap ends while the battle lasts"
    assert all(event.visibility is Visibility.REFEREE for event in removed)


def test_a_group_seen_by_the_end_of_the_command_tells_the_players_of_conditions_it_gained():
    """The test is the view's after the command: a sleep cast in the round Hild carries the torch to the goblins."""
    game = battle(roster=(HILD, ("Wren", "magic_user")), count=4, distance=40, light=True, spells={"Wren": ("sleep",)})
    hold_monsters(game)
    board = Board()
    assert not game.view(Visibility.PLAYER).encounter.groups[0].seen_by, (
        "precondition: the goblins are beyond the light"
    )
    hild, wren = game.party.members
    group_id = game.encounter.groups[0].id
    declarations = (
        sleep_once(game, wren, 0),
        BattleDeclaration(character_id=hild.id, action="move", move="close", target_group_id=group_id),
    )
    events = send(game, board, ResolveBattleRound(declarations=declarations))

    after = game.view(Visibility.PLAYER).encounter.groups[0]
    assert after.seen_by, "precondition: Hild's torch reaches them now"
    asleep = [event for event in events if isinstance(event, ConditionGainedEvent) and event.condition == "asleep"]
    assert asleep and all(event.visibility is Visibility.PLAYER for event in asleep)
    assert board.counts(after) == dict(after.condition_counts) == {"asleep": len(asleep)}


CONFUSED_AT_FELLOWS = EffectDefinition(
    kind="confusion",
    condition=Condition.CONFUSED,
    permanent=True,
    params={
        "behaviour_dice": "1d6",
        "behaviour_table": ("1-6:attack_own_group",),
        "resave_category": "spells",
        "resave_hd_min_count": 99,
    },
)


def fellows_battle(*, light: bool) -> tuple[GameSession, list[Event]]:
    """A round in which a confused goblin attacks its fellows, 20' from a party with or without a torch."""
    game = battle(roster=(HILD, OSRIC), count=3, distance=20, light=light)
    hold_monsters(game)
    attacker = game.encounter.groups[0].monster_ids[0]
    attach(game, CONFUSED_AT_FELLOWS, attacker)
    result = game.execute(
        ResolveBattleRound(
            declarations=tuple(
                BattleDeclaration(character_id=member.id, action="hold") for member in game.party.members
            )
        )
    )
    assert result.accepted
    blows = [event for event in result.events if isinstance(event, AttackRolledEvent) and event.attacker_id == attacker]
    assert blows, "precondition: the confused goblin strikes a fellow"
    return game, list(result.events)


def test_a_blow_between_creatures_of_an_unseen_group_is_the_referees():
    game, events = fellows_battle(light=False)
    assert not game.view(Visibility.PLAYER).encounter.groups[0].seen_by, "precondition: nobody sees the goblins"
    monsters = set(game.encounter.groups[0].monster_ids)
    blow = [
        event
        for event in events
        if isinstance(event, (AttackRolledEvent, DamageDealtEvent)) and getattr(event, "attacker_id", None) in monsters
    ]
    assert blow and all(event.visibility is Visibility.REFEREE for event in blow)
    # A death stays with the players, because the view shows the slain goblin as defeated.
    for event in events:
        if isinstance(event, ConditionGainedEvent) and event.condition == Condition.DEAD.value:
            assert event.visibility is Visibility.PLAYER


def test_a_blow_between_creatures_of_a_seen_group_reaches_the_players():
    game, events = fellows_battle(light=True)
    assert game.view(Visibility.PLAYER).encounter.groups[0].seen_by, "precondition: the torch lights the goblins"
    attacks = [event for event in events if isinstance(event, AttackRolledEvent)]
    assert attacks and all(event.visibility is Visibility.PLAYER for event in attacks)


def petrified_in_round(*, light: bool) -> tuple[GameSession, Board, list[Event]]:
    """Confused cockatrices peck their fellows 20' from the party until one is turned to stone."""
    game = battle(roster=(HILD, OSRIC), template_id="cockatrice", count=4, distance=20, light=light)
    hold_monsters(game)
    for monster_id in game.encounter.groups[0].monster_ids:
        attach(game, CONFUSED_AT_FELLOWS, monster_id)
    board = Board().start(game)
    for _ in range(12):
        hold = tuple(BattleDeclaration(character_id=member.id, action="hold") for member in game.party.members)
        events = send(game, board, ResolveBattleRound(declarations=hold))
        if any(isinstance(event, ConditionGainedEvent) and event.condition == "petrified" for event in events):
            return game, board, events
    raise AssertionError("precondition: a beak turns a cockatrice to stone")


def test_a_creature_of_an_unseen_group_turned_to_stone_is_the_referees_as_the_view_has_it():
    """The view shows a statue of an unseen group as standing and shows none of its conditions, so the event agrees."""
    game, board, events = petrified_in_round(light=False)
    stone = [event for event in events if isinstance(event, ConditionGainedEvent) and event.condition == "petrified"]
    group = game.view(Visibility.PLAYER).encounter.groups[0]
    assert not group.seen_by
    statue = next(member for member in group.members if member.id == stone[0].target_id)
    assert statue.status == "alive" and "petrified" not in group.condition_counts
    assert all(event.visibility is Visibility.REFEREE for event in stone)


def test_a_creature_of_a_seen_group_turned_to_stone_is_shown_to_the_players():
    game, board, events = petrified_in_round(light=True)
    stone = [event for event in events if isinstance(event, ConditionGainedEvent) and event.condition == "petrified"]
    assert game.view(Visibility.PLAYER).encounter.groups[0].condition_counts.get("petrified")
    assert all(event.visibility is Visibility.PLAYER for event in stone)


def test_a_group_unseen_by_the_end_of_the_command_keeps_conditions_it_gained_from_the_players():
    """A sleep cast in the round Hild carries the torch away from the goblins goes to the referee alone."""
    game = battle(roster=(HILD, ("Wren", "magic_user")), count=4, distance=20, light=True, spells={"Wren": ("sleep",)})
    hold_monsters(game)
    board = Board().start(game)
    assert game.view(Visibility.PLAYER).encounter.groups[0].seen_by, "precondition: the torch lights the goblins"
    hild, wren = game.party.members
    declarations = (
        BattleDeclaration(character_id=hild.id, action="move", move="retreat"),
        sleep_once(game, wren, 0),
    )
    events = send(game, board, ResolveBattleRound(declarations=declarations))

    assert not game.view(Visibility.PLAYER).encounter.groups[0].seen_by, "precondition: the torch has left them"
    asleep = [event for event in events if isinstance(event, ConditionGainedEvent) and event.condition == "asleep"]
    assert asleep and all(event.visibility is Visibility.REFEREE for event in asleep)


def test_a_disguised_creature_slain_in_an_unseen_group_still_shows_the_players_its_death_and_reveal():
    """The death's `dead` condition event and the `MonsterRevealedEvent` after it stay with the players in the dark."""
    from osrlib.crawl.events import MonsterRevealedEvent
    from test_disguise import world as disguise_world

    game = disguise_world("goblin_doppelganger", count=1, light=False)
    hold_monsters(game)
    assert not game.view(Visibility.PLAYER).encounter.groups[0].seen_by, "precondition: nobody sees the doppelganger"
    monster_id = game.encounter.groups[0].monster_ids[0]
    game.combatant(monster_id).current_hp = 1
    hild = game.party.members[0].id
    board = Board()
    for _ in range(30):
        declarations = tuple(
            BattleDeclaration(character_id=member.id, action="attack", target_group_id="group-0001", move="close")
            if member.id == hild
            else BattleDeclaration(character_id=member.id, action="hold")
            for member in game.party.living_members()
        )
        events = send(game, board, ResolveBattleRound(declarations=declarations))
        if any(isinstance(event, MonsterRevealedEvent) for event in events):
            break
    else:
        raise AssertionError("precondition: Hild killed the doppelganger")

    copies = [copy for copy in (player_copy(event) for event in events) if copy is not None]
    death = next(
        index
        for index, copy in enumerate(copies)
        if isinstance(copy, ConditionGainedEvent) and copy.target_id == monster_id and copy.condition == "dead"
    )
    assert isinstance(copies[death + 1], MonsterRevealedEvent), "the players get the reveal right after the death"


def test_a_group_that_goes_dark_when_the_torchbearer_dies_keeps_the_rounds_conditions_from_the_players():
    """Sight is judged after the command, so a sleep that lands before the only torch falls is the referee's.

    Nim carries the party's only torch and has 1 hit point. Wren's *sleep* takes gnolls of a lit group, and then a gnoll
    kills Nim in the same round, so the group is dark once the round has resolved. One gnoll was asleep before the
    round, which the view showed, so the board starts with it.
    """
    from osrlib.core.events import DeathEvent
    from osrlib.crawl.commands import SetGroupMorale
    from positions_fixtures import NIM

    game = battle(
        roster=(NIM, ("Wren", "magic_user")),
        template_id="gnoll",
        count=16,
        distance=5,
        adventure=hall(),
        light=True,
        spells={"Wren": ("sleep",)},
        first_seed=5,
    )
    nim, wren = game.party.members
    nim.current_hp = 1
    group_id = game.encounter.groups[0].id
    assert game.execute(SetGroupMorale(group_id=group_id, score=12)).accepted, "the gnolls stay to fight"
    attach(
        game,
        EffectDefinition(kind="sleep", condition=Condition.ASLEEP, permanent=True),
        game.encounter.groups[0].monster_ids[0],
    )
    before = game.view(Visibility.PLAYER).encounter.groups[0]
    assert before.seen_by and dict(before.condition_counts) == {"asleep": 1}, "precondition: the torch lights them"
    board = Board().start(game)

    declarations = (
        BattleDeclaration(character_id=nim.id, action="hold"),
        BattleDeclaration(
            character_id=wren.id, action="cast", spell_id="sleep", spell_mode="hd_budget", target_group_id=group_id
        ),
    )
    result = game.execute(ResolveBattleRound(declarations=declarations))
    assert result.accepted, result.rejections
    events = list(result.events)
    monsters = set(game.encounter.groups[0].monster_ids)
    asleep = [i for i, e in enumerate(events) if isinstance(e, ConditionGainedEvent) and e.target_id in monsters]
    death = next(i for i, e in enumerate(events) if isinstance(e, DeathEvent) and e.target_id == nim.id)
    assert asleep and asleep[0] < death, "precondition: the sleep lands before Nim falls"
    after = game.view(Visibility.PLAYER).encounter.groups[0]
    assert after.seen_by == (), "precondition: the group is dark once the round has resolved"

    group_events = [e for e in events if isinstance(e, CONDITION_EVENTS) and e.target_id in monsters]
    assert all(event.visibility is Visibility.REFEREE for event in group_events)
    board.apply(events)
    assert board.counts(after) == {"asleep": 1}, "the board keeps what the view showed before the round"
    assert dict(after.condition_counts) == {}

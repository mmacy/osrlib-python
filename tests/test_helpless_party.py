"""A battle ends in defeat when nobody in the party can act and a monster that can act is still in the fight (#773).

**The gap.** A carcass crawler's tentacles paralyse and do no damage. Once every member was paralysed, nobody could
act, nobody died, and the battle never ended: a tactical round could always be declared, the crawler paralysed the
party again, and the next round did the same, for as long as a client sent rounds.

**The ruling.** The OSE SRD's carcass crawler: "Paralysed victims will be devoured, if the crawler is left in peace."
osrlib applies it to every monster and to sleeping members too. At the end of a battle round in which no living member
can act, because each is dead, paralysed, petrified, or asleep, and a monster that can act is still in the fight, the
paralysed and sleeping members are slain. A statue stays a statue. Nobody is left standing, so the battle ends in
defeat and the session in `game_over`, through the path that ends every other lost battle.

**What doesn't end.** A confused member acts by the behaviour table, so a party with one is not helpless. Monsters that
are all asleep, or all running, leave nobody to devour the party, so the battle goes on.

Saves are forced where a test needs paralysis to land: a `save_bonus` of -20 makes every save fail. Other states are
set with referee commands or by attaching effects. The one seed scan looks for an opening in which the crawler
surprises the party, and fails loudly when it finds none. Each test asserts its own preconditions. No test counts
`condition_gained` events or `conditions` entries, which a repeated paralysing hit may add more than once.
"""

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core.character import party_to_document
from osrlib.core.clock import TimeUnit
from osrlib.core.combat import incapacitated
from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.events import DeathEvent, Visibility
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.crawl import battle as battle_module
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.commands import (
    BattleDeclaration,
    ClearMemberCondition,
    DamageMember,
    DeclareTacticalRound,
    EndTacticalTurn,
    EngageBattle,
    EnterDungeon,
    ResolveBattleRound,
    SessionMode,
    SetBattlefield,
    SetMemberCondition,
    SpawnMonsters,
    SpawnNpcParty,
    Wait,
)
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_confused_party import confuse
from test_monster_tactics import ALWAYS_FAIL, _force_saves
from test_tactical_battle import ROOM, lit

ABSTRACT = Ruleset()
PHASES = Ruleset(combat_mode="tactical")
COMBATANTS = Ruleset(combat_mode="tactical", tactical_side_turns="combatants")
INDIVIDUAL = Ruleset(combat_mode="tactical", individual_initiative=True)
TACTICAL = [PHASES, COMBATANTS, INDIVIDUAL]
TACTICAL_IDS = ["phases", "combatants", "individual"]
EVERY_MODE = [ABSTRACT, *TACTICAL]
EVERY_MODE_IDS = ["abstract", *TACTICAL_IDS]

ROSTER = (("Brakk", "fighter"), ("Sable", "thief"), ("Wynn", "cleric"))
"""The issue's party: a fighter, a thief, and a cleric, all first level."""

FIGHTER, THIEF, CLERIC = (f"character-000{number}" for number in range(1, 4))
MEMBERS = (FIGHTER, THIEF, CLERIC)

MAX_ROUNDS = 15
"""Rounds a test plays while it waits for the crawler to paralyse the party and the battle to end."""


# ---------------------------------------------------------------------- setup


def _session(ruleset: Ruleset, seed: int = 5) -> GameSession:
    """The issue's party in the delve, lit, with nothing wandering."""
    session = GameSession.new(build_party(ROSTER), build_adventure(wandering_chance=0), seed=seed, ruleset=ruleset)
    assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
    lit(session)
    assert [member.id for member in session.party.members] == list(MEMBERS)
    return session


def _encounter(session: GameSession, template: str = "carcass_crawler", count: int = 1) -> None:
    """Open a hostile encounter 20' away that nobody is surprised in, on the explicit room in tactical mode."""
    instances = session.spawn(template, count)
    encounter_module.start_encounter(
        session,
        groups=[(template, instances)],
        kind="spawned",
        distance_feet=20,
        monsters_roll_surprise=False,
        party_aware=True,
        pinned_stance=ReactionResult.HOSTILE,
    )
    assert session.mode is SessionMode.ENCOUNTER
    if session.ruleset.combat_mode == "tactical":
        placed = session.execute(SetBattlefield(battlefield=ROOM, party_anchor=(2, 1), monster_anchor=(9, 1)))
        assert placed.accepted, placed.rejections


def _battle(ruleset: Ruleset, template: str = "carcass_crawler", count: int = 1, seed: int = 5) -> GameSession:
    """A battle against `count` of `template`, before its first round."""
    session = _session(ruleset, seed)
    _encounter(session, template, count)
    assert session.execute(EngageBattle()).accepted
    assert session.mode is _battle_mode(ruleset)
    return session


def _battle_mode(ruleset: Ruleset) -> SessionMode:
    return SessionMode.TACTICAL if ruleset.combat_mode == "tactical" else SessionMode.BATTLE


def _monsters(session: GameSession) -> list:
    return [session.combatant(monster_id) for group in session.encounter.groups for monster_id in group.monster_ids]


def _attach_to_monster(session: GameSession, monster, definition: EffectDefinition) -> None:
    effect, _ = session.ledger.attach(
        definition, monster.id, clock=session.clock, allocator=session.allocator, registry=session.registry()
    )
    assert effect is not None


def _paralyse(session: GameSession, *member_ids: str) -> list:
    events = []
    for member_id in member_ids:
        result = session.execute(SetMemberCondition(character_id=member_id, condition="paralysed"))
        assert result.accepted, result.rejections
        events.extend(result.events)
    return events


def _tough(session: GameSession) -> None:
    """Give every member enough hit points that no blow in a few rounds can kill them."""
    for member in session.party.members:
        member.max_hp = member.current_hp = 400


# ---------------------------------------------------------------------- playing rounds


def _round(session: GameSession) -> list:
    """Play one round with every member who can act holding, or ending their turns, and return its events."""
    if session.mode is SessionMode.BATTLE:
        able = [member for member in session.party.living_members() if not incapacitated(member)]
        declarations = tuple(BattleDeclaration(character_id=member.id, action="hold") for member in able)
        result = session.execute(ResolveBattleRound(declarations=declarations))
        assert result.accepted, result.rejections
        return list(result.events)
    assert session.mode is SessionMode.TACTICAL, f"precondition: the battle is still running, not {session.mode}"
    result = session.execute(DeclareTacticalRound(declarations=()))
    assert result.accepted, result.rejections
    events = list(result.events)
    for _ in range(20):
        if session.mode is not SessionMode.TACTICAL or session.battle.grid.round is None:
            break
        acting = session.view(Visibility.PLAYER).encounter.tactical.acting
        assert acting, "precondition: an open round waits on a member who can act"
        ended = session.execute(EndTacticalTurn(character_id=acting[0]))
        assert ended.accepted, ended.rejections
        events.extend(ended.events)
    return events


def _play_until_over(session: GameSession) -> list:
    """Play rounds until the session leaves the battle, and return every round's events."""
    events: list = []
    for _ in range(MAX_ROUNDS):
        if session.mode not in (SessionMode.BATTLE, SessionMode.TACTICAL):
            return events
        events.extend(_round(session))
    raise AssertionError(f"the battle never ended: still in {session.mode.value} after {MAX_ROUNDS} rounds")


# ---------------------------------------------------------------------- assertions


def _member_deaths(events) -> list[str]:
    members = set(MEMBERS)
    return [event.target_id for event in events if isinstance(event, DeathEvent) and event.target_id in members]


def _assert_devoured(
    session: GameSession, events, *, statues: tuple[str, ...] = (), dead_before: tuple[str, ...] = ()
) -> None:
    """The ending: the paralysed and the sleeping slain, statues kept, defeat, then `game_over` last and once."""
    assert session.mode is SessionMode.GAME_OVER, f"the session should have ended, but it is in {session.mode.value}"
    assert session.battle is None and session.encounter is None
    codes = [event.code for event in events]
    assert codes[-1] == "session.game_over"
    assert codes.count("session.game_over") == 1
    assert events[-1].cause == "party_fallen"
    assert "battle.ended.defeat" in codes
    assert codes.index("battle.ended.defeat") < codes.index("session.game_over")
    for member in session.party.members:
        if member.id in statues:
            assert has_condition(member, Condition.PETRIFIED)
            assert not has_condition(member, Condition.DEAD)
            assert member.id not in session.death_records
        else:
            assert has_condition(member, Condition.DEAD), member.id
            assert member.id in session.death_records
    slain = [member_id for member_id in MEMBERS if member_id not in statues and member_id not in dead_before]
    assert sorted(set(_member_deaths(events))) == sorted(slain)
    # The views agree: the session is over, and no round or battle is left open.
    player = session.view(Visibility.PLAYER)
    assert player.mode == "game_over"
    assert player.encounter is None
    referee = session.view(Visibility.REFEREE)
    assert referee.mode == "game_over"
    # Nothing can be played: the round that looped before is refused now.
    before = save_game(session)
    refused = session.execute(DeclareTacticalRound(declarations=()))
    assert not refused.accepted
    assert [rejection.code for rejection in refused.rejections] == ["session.command.wrong_mode"]
    assert save_game(session) == before


def _assert_fights_on(session: GameSession, events) -> None:
    assert session.mode is _battle_mode(session.ruleset)
    assert _member_deaths(events) == []
    assert "session.game_over" not in [event.code for event in events]


# ---------------------------------------------------------------------- the issue's fight


def _paralysed_by(events) -> set[str]:
    """The members who gained `paralysed` in these events, however many times each."""
    return {
        event.target_id
        for event in events
        if event.code == "effects.condition.gained"
        and getattr(event, "condition", None) == Condition.PARALYSED.value
        and event.target_id in MEMBERS
    }


class TestTheCrawlerDevoursAParalysedParty:
    @pytest.mark.parametrize("ruleset", TACTICAL, ids=TACTICAL_IDS)
    def test_the_issues_fight_ends_in_defeat(self, ruleset):
        session = _battle(ruleset)
        for member in session.party.members:
            _force_saves(session, member, ALWAYS_FAIL)
        events = _play_until_over(session)
        # The crawler did it: its tentacles paralysed every member, and none took a point of damage.
        assert _paralysed_by(events) == set(MEMBERS)
        assert not any(event.code == "combat.damage.dealt" and event.target_id in MEMBERS for event in events)
        _assert_devoured(session, events)

    def test_the_issues_fight_in_an_abstract_battle_ends_when_the_last_member_falls_helpless(self):
        session = _battle(ABSTRACT)
        for member in session.party.members:
            _force_saves(session, member, ALWAYS_FAIL)
        events = []
        for _ in range(4):
            events.extend(_round(session))
        # In the delve's corridor the party stands two abreast, so the crawler reaches the front rank and paralyses
        # it, and the cleric behind can still act, so the battle goes on.
        assert _paralysed_by(events) == {FIGHTER, THIEF}
        assert not incapacitated(session.member(CLERIC))
        _assert_fights_on(session, events)
        _paralyse(session, CLERIC)
        _assert_devoured(session, _round(session))

    @pytest.mark.parametrize("ruleset", EVERY_MODE, ids=EVERY_MODE_IDS)
    def test_a_party_paralysed_between_rounds_falls_at_the_next_rounds_end(self, ruleset):
        session = _battle(ruleset)
        _round(session)
        events = _paralyse(session, *MEMBERS)
        # The referee's paralysis between rounds doesn't end the battle by itself: the ending comes at a round's end.
        _assert_fights_on(session, events)
        _assert_devoured(session, _round(session))

    @pytest.mark.parametrize("ruleset", TACTICAL, ids=TACTICAL_IDS)
    def test_a_party_paralysed_mid_round_falls_as_that_round_ends(self, ruleset):
        session = _battle(ruleset)
        # The party's surprise holds the crawler for the round, so the round waits on a member.
        session.battle.monsters_hold_rounds = 1
        opened = session.execute(DeclareTacticalRound(declarations=()))
        assert opened.accepted
        assert session.battle.grid.round is not None
        assert session.view(Visibility.PLAYER).encounter.tactical.acting
        events = _paralyse(session, *MEMBERS)
        _assert_devoured(session, events)

    @pytest.mark.parametrize("ruleset", EVERY_MODE, ids=EVERY_MODE_IDS)
    def test_a_sleeping_party_is_slain_too(self, ruleset):
        session = _battle(ruleset)
        for member_id in MEMBERS:
            assert session.execute(SetMemberCondition(character_id=member_id, condition="asleep")).accepted
        _assert_devoured(session, _round(session))

    @pytest.mark.parametrize("ruleset", EVERY_MODE, ids=EVERY_MODE_IDS)
    def test_any_monster_devours_a_helpless_party(self, ruleset):
        session = _battle(ruleset, template="goblin", count=2)
        _tough(session)
        _paralyse(session, *MEMBERS)
        _assert_devoured(session, _round(session))

    @pytest.mark.parametrize("ruleset", EVERY_MODE, ids=EVERY_MODE_IDS)
    def test_a_member_whose_paralysis_ends_with_the_round_saves_the_party(self, ruleset):
        session = _battle(ruleset)
        _paralyse(session, FIGHTER, THIEF)
        # The cleric's paralysis lasts one round, so it runs out as the round's clock moves, before the check.
        result = session.execute(SetMemberCondition(character_id=CLERIC, condition="paralysed", rounds=1))
        assert result.accepted
        session.battle.monsters_hold_rounds = 1
        events = _round(session)
        assert not has_condition(session.member(CLERIC), Condition.PARALYSED)
        _assert_fights_on(session, events)

    def test_the_ending_draws_nothing(self):
        session = _battle(PHASES)
        _round(session)
        _paralyse(session, *MEMBERS)
        streams = session_state(session)["run"]["rng_streams"]
        events = battle_module._slay_helpless_party(session)
        assert sorted(set(_member_deaths(events))) == sorted(MEMBERS)
        assert session_state(session)["run"]["rng_streams"] == streams


# ---------------------------------------------------------------------- who is helpless


class TestWhoIsHelpless:
    @pytest.mark.parametrize("ruleset", EVERY_MODE, ids=EVERY_MODE_IDS)
    def test_a_confused_member_keeps_the_party_in_the_fight(self, ruleset):
        session = _battle(ruleset, template="goblin", count=2)
        _tough(session)
        _paralyse(session, FIGHTER, THIEF)
        confuse(session, CLERIC)
        assert has_condition(session.member(CLERIC), Condition.CONFUSED)
        events = []
        for _ in range(3):
            events.extend(_round(session))
        _assert_fights_on(session, events)

    @pytest.mark.parametrize("ruleset", EVERY_MODE, ids=EVERY_MODE_IDS)
    def test_an_entangled_member_keeps_the_party_in_the_fight(self, ruleset):
        session = _battle(ruleset)
        _paralyse(session, FIGHTER, THIEF)
        assert session.execute(SetMemberCondition(character_id=CLERIC, condition="entangled")).accepted
        session.battle.monsters_hold_rounds = 1
        _assert_fights_on(session, _round(session))

    @pytest.mark.parametrize("ruleset", EVERY_MODE, ids=EVERY_MODE_IDS)
    def test_a_statue_stays_a_statue_and_the_paralysed_are_slain(self, ruleset):
        session = _battle(ruleset)
        assert session.execute(SetMemberCondition(character_id=FIGHTER, condition="petrified")).accepted
        _paralyse(session, THIEF, CLERIC)
        assert session.mode is _battle_mode(ruleset)
        _assert_devoured(session, _round(session), statues=(FIGHTER,))

    @pytest.mark.parametrize("ruleset", EVERY_MODE, ids=EVERY_MODE_IDS)
    def test_the_dead_and_the_paralysed_fall_together(self, ruleset):
        session = _battle(ruleset)
        assert session.execute(DamageMember(character_id=FIGHTER, amount=1000)).accepted
        assert has_condition(session.member(FIGHTER), Condition.DEAD)
        _paralyse(session, THIEF, CLERIC)
        _assert_devoured(session, _round(session), dead_before=(FIGHTER,))


# ---------------------------------------------------------------------- the monsters that can devour


class TestNobodyToDevourTheParty:
    @pytest.mark.parametrize("ruleset", EVERY_MODE, ids=EVERY_MODE_IDS)
    def test_sleeping_monsters_devour_nobody(self, ruleset):
        session = _battle(ruleset, template="goblin", count=2)
        for monster in _monsters(session):
            _attach_to_monster(
                session, monster, EffectDefinition(kind="test_sleep", condition=Condition.ASLEEP, permanent=True)
            )
        _paralyse(session, *MEMBERS)
        events = []
        for _ in range(3):
            events.extend(_round(session))
        _assert_fights_on(session, events)

    @pytest.mark.parametrize("ruleset", EVERY_MODE, ids=EVERY_MODE_IDS)
    def test_running_monsters_devour_nobody(self, ruleset):
        session = _battle(ruleset, template="goblin", count=2)
        _paralyse(session, *MEMBERS)
        session.encounter.groups[0].fleeing = True
        events = _round(session)
        assert _member_deaths(events) == []
        assert session.mode is not SessionMode.GAME_OVER
        assert "session.game_over" not in [event.code for event in events]

    @pytest.mark.parametrize("ruleset", EVERY_MODE, ids=EVERY_MODE_IDS)
    def test_afraid_monsters_devour_nobody(self, ruleset):
        session = _battle(ruleset, template="goblin", count=2)
        for monster in _monsters(session):
            _attach_to_monster(
                session,
                monster,
                EffectDefinition(
                    kind="test_fear", condition=Condition.AFRAID, duration_unit=TimeUnit.TURN, duration_amount=6
                ),
            )
        _paralyse(session, *MEMBERS)
        events = _round(session)
        assert _member_deaths(events) == []
        assert session.mode is not SessionMode.GAME_OVER

    @pytest.mark.parametrize("ruleset", EVERY_MODE, ids=EVERY_MODE_IDS)
    def test_one_awake_monster_among_sleepers_is_enough(self, ruleset):
        session = _battle(ruleset, template="goblin", count=2)
        _tough(session)
        sleeper = _monsters(session)[0]
        _attach_to_monster(
            session, sleeper, EffectDefinition(kind="test_sleep", condition=Condition.ASLEEP, permanent=True)
        )
        _paralyse(session, *MEMBERS)
        _assert_devoured(session, _round(session))

    @pytest.mark.parametrize("ruleset", EVERY_MODE, ids=EVERY_MODE_IDS)
    def test_npc_adventurers_devour_a_helpless_party(self, ruleset):
        session = _session(ruleset)
        result = session.execute(SpawnNpcParty(party_kind="basic", count_fixed=2, distance_feet=20))
        assert result.accepted, result.rejections
        if session.mode is SessionMode.ENCOUNTER:
            assert session.execute(EngageBattle()).accepted
        assert session.mode is _battle_mode(ruleset)
        assert all(getattr(creature, "definition", None) is not None for creature in _monsters(session))
        _tough(session)
        _paralyse(session, *MEMBERS)
        _assert_devoured(session, _play_until_over(session))


# ---------------------------------------------------------------------- a battle that opens on a helpless party


class TestABattleOpensOnAHelplessParty:
    @pytest.mark.parametrize("ruleset", EVERY_MODE, ids=EVERY_MODE_IDS)
    def test_a_hostile_group_attacks_at_its_deadline_and_the_first_round_ends_it(self, ruleset):
        session = _session(ruleset)
        _encounter(session)
        _paralyse(session, *MEMBERS)
        assert session.mode is SessionMode.ENCOUNTER
        opened = []
        for _ in range(5):
            result = session.execute(Wait())
            assert result.accepted, result.rejections
            opened.extend(result.events)
            if session.mode is not SessionMode.ENCOUNTER:
                break
        assert "battle.started" in [event.code for event in opened]
        assert session.mode is _battle_mode(ruleset)
        # Nobody can declare, and the round can still be advanced: an empty round plays, and its end slays the party.
        _assert_devoured(session, _round(session))

    @pytest.mark.parametrize("ruleset", EVERY_MODE, ids=EVERY_MODE_IDS)
    def test_the_monsters_free_round_ends_it_in_the_opening_command(self, ruleset):
        for seed in range(1, 80):
            session = _session(ruleset, seed)
            _paralyse(session, *MEMBERS)
            result = session.execute(
                SpawnMonsters(
                    template_id="carcass_crawler",
                    count_fixed=1,
                    distance_feet=5,
                    stance=ReactionResult.ATTACKS,
                    aware=True,
                )
            )
            assert result.accepted, result.rejections
            surprise = [
                event for event in result.events if event.code == "encounter.surprise.rolled" and event.side == "party"
            ]
            if surprise and surprise[0].surprised:
                break
        else:
            raise AssertionError("precondition: no seed surprised the party")
        events = list(result.events)
        assert "battle.started" in [event.code for event in events]
        _assert_devoured(session, events)


# ---------------------------------------------------------------------- saves and replays


class TestSaveAndReplay:
    @pytest.mark.parametrize("ruleset", EVERY_MODE, ids=EVERY_MODE_IDS)
    def test_a_save_just_before_the_ending_loads_and_ends_the_same_way(self, ruleset):
        session = _battle(ruleset)
        _round(session)
        _paralyse(session, *MEMBERS)
        loaded = load_game(save_game(session))
        assert loaded.mode is _battle_mode(ruleset)
        original = _round(session)
        restored = _round(loaded)
        _assert_devoured(session, original)
        _assert_devoured(loaded, restored)
        assert [event.model_dump() for event in restored] == [event.model_dump() for event in original]
        assert session_state(loaded) == session_state(session)

    def test_a_replay_ends_the_same_way(self):
        members = build_party(ROSTER).members
        party_document = party_to_document(members)
        session = GameSession.new(Party(members=members), build_adventure(wandering_chance=0), seed=5, ruleset=PHASES)
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        lit(session)
        spawned = session.execute(
            SpawnMonsters(
                template_id="carcass_crawler",
                count_fixed=1,
                distance_feet=20,
                stance=ReactionResult.HOSTILE,
                party_aware=True,
            )
        )
        assert spawned.accepted, spawned.rejections
        assert session.execute(EngageBattle()).accepted
        _paralyse(session, *MEMBERS)
        _assert_devoured(session, _play_until_over(session))

        replayed = replay_game(session.master_seed, party_document, session.adventure, PHASES, session.command_log)

        assert replayed.mode is SessionMode.GAME_OVER
        assert [event.model_dump(mode="json") for event in replayed.event_log] == [
            event.model_dump(mode="json") for event in session.event_log
        ]
        assert session_state(replayed) == session_state(session)


def test_a_cure_between_rounds_puts_the_party_back_in_the_fight():
    session = _battle(PHASES)
    _round(session)
    _paralyse(session, *MEMBERS)
    assert session.execute(ClearMemberCondition(character_id=FIGHTER, condition="paralysed")).accepted
    session.battle.monsters_hold_rounds = 1
    _assert_fights_on(session, _round(session))

"""The morale score a group checks against: a keyed leader, a lair, and a referee's ruling (issue #545).

The OSE SRD gives some monsters a morale score that holds only in a situation: an orc's "6 (8 with leader)", a
goblin's "7 (9 with king)", a kobold's "6 (8 with chieftain)", a gnome's "8 (10 in sight of leader or chieftain)",
and a roc's "10 (12 in lair)". An author states the situation of a keyed encounter with `KeyedMonster.leader_line`
and `KeyedEncounter.in_lair`, and a referee rules on any group with `SetGroupMorale`.
"""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_party
from osrlib.core.effects import kill
from osrlib.core.events import Visibility
from osrlib.core.tables import ReactionResult
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    BattleDeclaration,
    EndEncounter,
    EngageBattle,
    EnterDungeon,
    MoveParty,
    ResolveBattleRound,
    SessionMode,
    SetGroupMorale,
    SpawnMonsters,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DungeonSpec,
    Edge,
    EdgeKind,
    KeyedEncounter,
    KeyedGroupState,
    KeyedMonster,
    LevelSpec,
)
from osrlib.crawl.events import GroupMoraleSetEvent, player_copy
from osrlib.crawl.session import GameSession
from osrlib.data import load_monsters
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game

AREA = "crypt:1:den"
SAVE_2_17_0 = Path(__file__).parent / "saves" / "keyed_kobolds_2.17.0.json"
"""A battle with four kobolds and their chieftain in a keyed den, saved by osrlib 2.17.0 from `main` before #545."""


def _adventure(encounter: KeyedEncounter) -> Adventure:
    """A corridor of three cells whose last cell is the keyed den."""
    edges = {"1,0:west": Edge(kind=EdgeKind.OPEN), "2,0:west": Edge(kind=EdgeKind.OPEN)}
    den = AreaSpec(id="den", name="Den", cells=((2, 0),), encounter=encounter)
    level = LevelSpec(number=1, width=3, height=1, entrance=(0, 0), edges=edges, areas=(den,))
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    return Adventure(name="A", town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}), dungeons=(crypt,))


def _encounter(lines, **fields) -> KeyedEncounter:
    return KeyedEncounter(
        monsters=tuple(lines), stance=ReactionResult.ATTACKS, aware=True, party_aware=True, distance_feet=10, **fields
    )


def _enter(session: GameSession) -> None:
    session.execute(MoveParty(direction=Direction.EAST))
    session.execute(MoveParty(direction=Direction.EAST))
    assert session.encounter is not None and session.encounter.area_ref == AREA


def _keyed_session(lines, *, seed=5, battle=True, **fields) -> GameSession:
    session = GameSession.new(build_party(), _adventure(_encounter(lines, **fields)), seed=seed)
    for member in session.party.members:
        member.max_hp = member.current_hp = 900
    assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
    _enter(session)
    if battle:
        if session.mode is SessionMode.ENCOUNTER:
            assert session.execute(EngageBattle()).accepted
        assert session.mode is SessionMode.BATTLE
        session.battle.monsters_hold_rounds = 0
    return session


def _hold(session) -> tuple[BattleDeclaration, ...]:
    from osrlib.core.combat import incapacitated

    return tuple(
        BattleDeclaration(character_id=member.id, action="hold")
        for member in session.party.living_members()
        if not incapacitated(member)
    )


def _round(session):
    result = session.execute(ResolveBattleRound(declarations=_hold(session)))
    assert result.accepted, [rejection.code for rejection in result.rejections]
    return result.events


def _checks(events, group) -> list[int]:
    """The scores of the morale checks `group` made."""
    return [event.score for event in events if event.code.startswith("combat.morale.") and event.subject == group.id]


def _base_and_alternate(template_id: str) -> tuple[int, int, str]:
    template = load_monsters().get(template_id)
    (alternate,) = template.morale_alternates
    return template.morale, alternate.score, alternate.condition


LED = ["orc", "dwarf_monster", "elf_monster", "goblin", "hobgoblin", "kobold", "gnome"]
LAIRS = ["small_roc", "large_roc", "giant_roc"]


class TestTheLink:
    def test_a_line_can_name_another_as_its_leader(self):
        encounter = _encounter(
            [
                KeyedMonster(template_id="orc", count_fixed=4, leader_line=1),
                KeyedMonster(template_id="orc", count_fixed=1),
            ]
        )
        assert encounter.monsters[0].leader_line == 1
        assert encounter.monsters[1].leader_line is None

    def test_a_chain_of_leaders_is_legal(self):
        encounter = _encounter(
            [
                KeyedMonster(template_id="kobold", count_fixed=4, leader_line=1),
                KeyedMonster(template_id="kobold", count_fixed=2, leader_line=2),
                KeyedMonster(template_id="kobold", count_fixed=1),
            ]
        )
        assert [line.leader_line for line in encounter.monsters] == [1, 2, None]

    def test_a_line_that_leads_itself_is_refused(self):
        with pytest.raises(ValidationError, match="names itself"):
            _encounter([KeyedMonster(template_id="orc", count_fixed=4, leader_line=0)])

    def test_a_leader_that_is_no_line_is_refused(self):
        with pytest.raises(ValidationError, match="leader_line 2"):
            _encounter(
                [
                    KeyedMonster(template_id="orc", count_fixed=4, leader_line=2),
                    KeyedMonster(template_id="orc", count_fixed=1),
                ]
            )

    def test_a_loop_of_leaders_is_refused(self):
        with pytest.raises(ValidationError, match="loop"):
            _encounter(
                [
                    KeyedMonster(template_id="orc", count_fixed=4, leader_line=1),
                    KeyedMonster(template_id="orc", count_fixed=1, leader_line=0),
                ]
            )

    def test_the_link_is_bounded(self):
        with pytest.raises(ValidationError):
            KeyedMonster(template_id="orc", count_fixed=1, leader_line=-1)
        with pytest.raises(ValidationError):
            KeyedMonster(template_id="orc", count_fixed=1, leader_line=100)

    def test_a_document_with_a_loop_is_refused_when_it_loads(self):
        good = _adventure(
            _encounter(
                [
                    KeyedMonster(template_id="orc", count_fixed=4, leader_line=1),
                    KeyedMonster(template_id="orc", count_fixed=1),
                ]
            )
        )
        document = good.model_dump(mode="json")
        document["dungeons"][0]["levels"][0]["areas"][0]["encounter"]["monsters"][1]["leader_line"] = 0
        with pytest.raises(ValidationError, match="loop"):
            Adventure.model_validate(document)

    def test_the_defaults_change_nothing(self):
        encounter = _encounter([KeyedMonster(template_id="orc", count_fixed=4)])
        assert encounter.monsters[0].leader_line is None
        assert encounter.in_lair is False


class TestALeader:
    """Every built-in monster whose alternate needs a leader, king, or chieftain."""

    @pytest.mark.parametrize("template_id", LED)
    def test_followers_check_at_the_alternate_while_the_leader_stands(self, template_id):
        base, alternate, condition = _base_and_alternate(template_id)
        assert condition in {"with leader", "with king", "with chieftain", "in sight of leader or chieftain"}
        session = _keyed_session(
            [
                KeyedMonster(template_id=template_id, count_fixed=4, leader_line=1),
                KeyedMonster(template_id=template_id, count_fixed=1),
            ]
        )
        followers, leader = session.encounter.groups
        kill(session.combatant(followers.monster_ids[0]))
        events = _round(session)
        assert _checks(events, followers)[:1] == [alternate]
        assert _checks(events, leader)[:1] == [base]

    @pytest.mark.parametrize("template_id", LED)
    def test_followers_check_at_their_own_score_once_the_leader_falls(self, template_id):
        base, _, _ = _base_and_alternate(template_id)
        session = _keyed_session(
            [
                KeyedMonster(template_id=template_id, count_fixed=4, leader_line=1),
                KeyedMonster(template_id=template_id, count_fixed=1),
            ]
        )
        followers, leader = session.encounter.groups
        kill(session.combatant(leader.monster_ids[0]))
        assert _checks(_round(session), followers)[:1] == [base]

    @pytest.mark.parametrize("template_id", LED)
    def test_a_band_with_no_link_checks_at_its_own_score(self, template_id):
        base, _, _ = _base_and_alternate(template_id)
        session = _keyed_session(
            [KeyedMonster(template_id=template_id, count_fixed=4), KeyedMonster(template_id=template_id, count_fixed=1)]
        )
        followers, _ = session.encounter.groups
        kill(session.combatant(followers.monster_ids[0]))
        assert _checks(_round(session), followers)[:1] == [base]

    def test_a_leader_of_another_kind_leads(self):
        # Goblins led by a hobgoblin: the leader is whatever monster the author keyed.
        session = _keyed_session(
            [
                KeyedMonster(template_id="goblin", count_fixed=4, leader_line=1),
                KeyedMonster(template_id="hobgoblin", count_fixed=1),
            ]
        )
        goblins, _ = session.encounter.groups
        kill(session.combatant(goblins.monster_ids[0]))
        assert _checks(_round(session), goblins)[:1] == [9]

    def test_a_leader_that_runs_leads_no_longer(self):
        session = _keyed_session(
            [
                KeyedMonster(template_id="kobold", count_fixed=4, leader_line=1),
                KeyedMonster(template_id="kobold", count_fixed=1),
            ]
        )
        kobolds, chieftain = session.encounter.groups
        # The referee rules that the chieftain won't fight, so he runs.
        result = session.execute(SetGroupMorale(group_id=chieftain.id, score=2))
        assert result.accepted and chieftain.fled
        kill(session.combatant(kobolds.monster_ids[0]))
        assert _checks(_round(session), kobolds)[:1] == [6]

    def test_a_template_with_no_leader_alternate_ignores_the_link(self):
        session = _keyed_session(
            [
                KeyedMonster(template_id="hobgoblin", count_fixed=1),
                KeyedMonster(template_id="gnoll", count_fixed=4, leader_line=0),
            ]
        )
        _, gnolls = session.encounter.groups
        kill(session.combatant(gnolls.monster_ids[0]))
        assert _checks(_round(session), gnolls)[:1] == [load_monsters().get("gnoll").morale]

    def test_a_group_a_spawn_adds_has_no_leader(self):
        session = _keyed_session(
            [
                KeyedMonster(template_id="orc", count_fixed=4, leader_line=1),
                KeyedMonster(template_id="orc", count_fixed=1),
            ]
        )
        assert session.execute(SpawnMonsters(template_id="orc", count_fixed=3, distance_feet=10)).accepted
        followers, _, spawned = session.encounter.groups
        kill(session.combatant(followers.monster_ids[0]))
        events = _round(session)
        assert _checks(events, followers)[:1] == [8]
        assert _checks(events, spawned)[:1] == [6]


class TestTheRecord:
    def _lines(self):
        return [
            KeyedMonster(template_id="orc", count_fixed=4, leader_line=1),
            KeyedMonster(template_id="orc", count_fixed=1),
        ]

    def test_the_record_keeps_each_groups_line(self):
        session = _keyed_session(self._lines())
        assert [group.line for group in session.dungeon_state.keyed_groups[AREA]] == [0, 1]

    def test_the_survivors_keep_their_line_on_the_next_visit(self):
        session = _keyed_session(self._lines())
        assert session.execute(EndEncounter(outcome="departed")).accepted
        assert [group.line for group in session.dungeon_state.keyed_groups[AREA]] == [0, 1]
        session.execute(MoveParty(direction=Direction.WEST))
        session.execute(MoveParty(direction=Direction.EAST))
        assert session.encounter is not None
        if session.mode is SessionMode.ENCOUNTER:
            session.execute(EngageBattle())
        session.battle.monsters_hold_rounds = 0
        assert [group.line for group in session.dungeon_state.keyed_groups[AREA]] == [0, 1]
        followers, _ = session.encounter.groups
        kill(session.combatant(followers.monster_ids[0]))
        assert _checks(_round(session), followers)[:1] == [8]

    def test_a_group_that_split_off_keeps_its_line(self):
        from osrlib.core.effects import EffectDefinition
        from positions_fixtures import attach

        session = _keyed_session(self._lines())
        followers, leader = session.encounter.groups
        held, chief = followers.monster_ids[0], leader.monster_ids[0]
        # The followers break and run, and leave a paralysed fellow behind as a group of its own.
        attach(session, EffectDefinition(kind="hold_person", condition="paralysed", duration_rounds=60), held)
        followers.fleeing = True
        _round(session)
        assert [group.monster_ids for group in session.encounter.groups][-1] == [held]
        assert session.execute(EndEncounter(outcome="departed")).accepted
        kept = {group.monster_ids[0]: group.line for group in session.dungeon_state.keyed_groups[AREA]}
        assert kept == {chief: 1, held: 0}

    def test_the_line_survives_a_save(self):
        session = _keyed_session(self._lines())
        restored = load_game(save_game(session))
        assert [group.line for group in restored.dungeon_state.keyed_groups[AREA]] == [0, 1]

    def test_a_save_with_a_line_the_area_lacks_is_refused(self):
        session = _keyed_session(self._lines())
        document = save_game(session)
        document["payload"]["adventure_state"]["dungeon"]["keyed_groups"][AREA][0]["line"] = 5
        with pytest.raises(Exception, match="line 5"):
            load_game(document)

    def test_a_save_from_before_the_link_loads_and_plays(self):
        session = load_game(json.loads(SAVE_2_17_0.read_text(encoding="utf-8")))
        assert [group.line for group in session.dungeon_state.keyed_groups[AREA]] == [None, None]
        assert [group.morale_ruling for group in session.encounter.groups] == [None, None]
        assert session.adventure.dungeons[0].levels[0].areas[0].encounter.in_lair is False
        kobolds, _ = session.encounter.groups
        session.battle.monsters_hold_rounds = 0
        kill(session.combatant(kobolds.monster_ids[0]))
        assert _checks(_round(session), kobolds)[:1] == [6]

    def test_a_record_has_no_line_by_default(self):
        assert KeyedGroupState(monster_ids=["monster-0001"]).line is None


class TestALair:
    @pytest.mark.parametrize("template_id", LAIRS)
    def test_rocs_in_their_lair_fight_to_the_death(self, template_id):
        base, alternate, condition = _base_and_alternate(template_id)
        assert (condition, alternate) == ("in lair", 12)
        session = _keyed_session([KeyedMonster(template_id=template_id, count_fixed=2)], in_lair=True)
        (rocs,) = session.encounter.groups
        kill(session.combatant(rocs.monster_ids[0]))
        events = _round(session)
        assert _checks(events, rocs)[:1] == [12]
        assert [event.code for event in events if event.code.startswith("combat.morale.")][:1] == [
            "combat.morale.exempt"
        ]

    @pytest.mark.parametrize("template_id", LAIRS)
    def test_rocs_away_from_their_lair_check_at_their_own_score(self, template_id):
        base, _, _ = _base_and_alternate(template_id)
        session = _keyed_session([KeyedMonster(template_id=template_id, count_fixed=2)])
        (rocs,) = session.encounter.groups
        kill(session.combatant(rocs.monster_ids[0]))
        assert _checks(_round(session), rocs)[:1] == [base]

    def test_a_roc_a_spawn_adds_isnt_in_the_lair(self):
        session = _keyed_session([KeyedMonster(template_id="small_roc", count_fixed=2)], in_lair=True)
        assert session.execute(SpawnMonsters(template_id="small_roc", count_fixed=2, distance_feet=10)).accepted
        _, spawned = session.encounter.groups
        kill(session.combatant(spawned.monster_ids[0]))
        assert _checks(_round(session), spawned)[:1] == [8]

    def test_a_lair_without_a_lair_alternate_changes_nothing(self):
        session = _keyed_session([KeyedMonster(template_id="orc", count_fixed=3)], in_lair=True)
        (orcs,) = session.encounter.groups
        kill(session.combatant(orcs.monster_ids[0]))
        assert _checks(_round(session), orcs)[:1] == [6]


class TestTheRefereesRuling:
    def _spawned(self, template_id="goblin", count=4, *, battle=True):
        session = _keyed_session([KeyedMonster(template_id="orc", count_fixed=1)], battle=False)
        assert session.execute(EndEncounter(outcome="departed")).accepted
        assert session.execute(SpawnMonsters(template_id=template_id, count_fixed=count, distance_feet=10)).accepted
        if battle:
            if session.mode is SessionMode.ENCOUNTER:
                session.execute(EngageBattle())
            session.battle.monsters_hold_rounds = 0
        return session, session.encounter.groups[0]

    def test_a_ruling_sets_the_score_a_group_checks_at(self):
        session, goblins = self._spawned()
        result = session.execute(SetGroupMorale(group_id=goblins.id, score=10))
        assert result.accepted
        assert list(result.events) == [GroupMoraleSetEvent(group_id=goblins.id, score=10)]
        kill(session.combatant(goblins.monster_ids[0]))
        assert _checks(_round(session), goblins)[:1] == [10]

    def test_a_ruling_overrides_an_alternate(self):
        session = _keyed_session(
            [
                KeyedMonster(template_id="kobold", count_fixed=4, leader_line=1),
                KeyedMonster(template_id="kobold", count_fixed=1),
            ]
        )
        kobolds, _ = session.encounter.groups
        assert session.execute(SetGroupMorale(group_id=kobolds.id, score=5)).accepted
        kill(session.combatant(kobolds.monster_ids[0]))
        assert _checks(_round(session), kobolds)[:1] == [5]

    def test_clearing_the_ruling_restores_the_groups_own_score(self):
        session, goblins = self._spawned()
        assert session.execute(SetGroupMorale(group_id=goblins.id, score=10)).accepted
        result = session.execute(SetGroupMorale(group_id=goblins.id, score=None))
        assert list(result.events) == [GroupMoraleSetEvent(group_id=goblins.id, score=None)]
        assert goblins.morale_ruling is None
        kill(session.combatant(goblins.monster_ids[0]))
        assert _checks(_round(session), goblins)[:1] == [7]

    def test_a_ruling_of_12_never_checks(self):
        session, goblins = self._spawned()
        assert session.execute(SetGroupMorale(group_id=goblins.id, score=12)).accepted
        kill(session.combatant(goblins.monster_ids[0]))
        events = _round(session)
        assert [event.code for event in events if event.code.startswith("combat.morale.")][:1] == [
            "combat.morale.exempt"
        ]

    def test_a_ruling_of_2_in_a_battle_sends_the_group_away(self):
        session, goblins = self._spawned()
        assert session.execute(SpawnMonsters(template_id="orc", count_fixed=2, distance_feet=10)).accepted
        result = session.execute(SetGroupMorale(group_id=goblins.id, score=2))
        assert [event.code for event in result.events] == [
            "battle.morale.ruled",
            "battle.side.fled",
            "battle.side.escaped",
        ]
        assert goblins.fled
        assert session.mode is SessionMode.BATTLE
        # The group leaves with its label and living count, as the players' view shows it.
        shown = next(group for group in session.view(Visibility.PLAYER).encounter.groups if group.id == goblins.id)
        for event in result.events[1:]:
            assert (event.label, event.label_plural, event.count) == (shown.label, shown.label_plural, shown.count)
            assert shown.label and shown.count

    def test_a_ruling_of_2_that_leaves_nobody_ends_the_battle(self):
        session, goblins = self._spawned()
        result = session.execute(SetGroupMorale(group_id=goblins.id, score=2))
        codes = [event.code for event in result.events]
        assert codes[:3] == ["battle.morale.ruled", "battle.side.fled", "battle.side.escaped"]
        assert "battle.ended.victory" in codes
        assert session.mode is SessionMode.EXPLORING

    def test_a_ruling_of_2_in_an_encounter_runs_when_the_battle_starts(self):
        session, goblins = self._spawned(battle=False)
        if session.mode is not SessionMode.ENCOUNTER:
            pytest.skip("precondition: the encounter opened without a battle")
        result = session.execute(SetGroupMorale(group_id=goblins.id, score=2))
        assert [event.code for event in result.events] == ["battle.morale.ruled"]
        assert not goblins.fled
        engaged = session.execute(EngageBattle())
        assert "battle.side.fled" in [event.code for event in engaged.events]

    def test_a_group_that_splits_off_keeps_the_ruling(self):
        from osrlib.core.effects import EffectDefinition
        from positions_fixtures import attach

        session, goblins = self._spawned()
        assert session.execute(SetGroupMorale(group_id=goblins.id, score=10)).accepted
        attach(session, EffectDefinition(kind="fear", condition="afraid", duration_rounds=60), goblins.monster_ids[0])
        _round(session)
        assert len(session.encounter.groups) == 2
        assert [group.morale_ruling for group in session.encounter.groups] == [10, 10]

    def test_the_ruling_survives_a_save(self):
        session, goblins = self._spawned()
        assert session.execute(SetGroupMorale(group_id=goblins.id, score=9)).accepted
        restored = load_game(save_game(session))
        assert restored.encounter.groups[0].morale_ruling == 9

    def test_the_ruling_ends_with_the_encounter(self):
        session = _keyed_session([KeyedMonster(template_id="orc", count_fixed=3)])
        (orcs,) = session.encounter.groups
        assert session.execute(SetGroupMorale(group_id=orcs.id, score=11)).accepted
        assert session.execute(EndEncounter(outcome="departed")).accepted
        session.execute(MoveParty(direction=Direction.WEST))
        session.execute(MoveParty(direction=Direction.EAST))
        assert [group.morale_ruling for group in session.encounter.groups] == [None]

    def test_the_event_is_the_referees(self):
        session, goblins = self._spawned()
        event = session.execute(SetGroupMorale(group_id=goblins.id, score=8)).events[0]
        assert player_copy(event) is None
        assert format_message(event) == f"Referee: group {goblins.id} now checks morale at 8."

    def test_the_score_is_bounded(self):
        with pytest.raises(ValidationError):
            SetGroupMorale(group_id="group-0001", score=1)
        with pytest.raises(ValidationError):
            SetGroupMorale(group_id="group-0001", score=13)
        with pytest.raises(ValidationError):
            SetGroupMorale(group_id="group-0001")  # clearing the ruling is said outright


class TestRefusals:
    def test_outside_an_encounter_it_is_refused(self):
        session = _keyed_session([KeyedMonster(template_id="orc", count_fixed=1)], battle=False)
        assert session.execute(EndEncounter(outcome="departed")).accepted
        before = save_game(session)
        result = session.execute(SetGroupMorale(group_id="group-0001", score=8))
        assert [rejection.code for rejection in result.rejections] == ["session.command.wrong_mode"]
        assert save_game(session) == before

    def test_an_unknown_group_is_refused_and_changes_nothing(self):
        session = _keyed_session([KeyedMonster(template_id="orc", count_fixed=3)])
        before = save_game(session)
        result = session.execute(SetGroupMorale(group_id="group-9999", score=8))
        assert [(rejection.code, dict(rejection.params)) for rejection in result.rejections] == [
            ("encounter.group.unknown", {"group": "group-9999"})
        ]
        assert save_game(session) == before

    def test_a_fled_group_is_refused(self):
        session = _keyed_session(
            [KeyedMonster(template_id="orc", count_fixed=3), KeyedMonster(template_id="orc", count_fixed=3)]
        )
        first, _ = session.encounter.groups
        assert session.execute(SetGroupMorale(group_id=first.id, score=2)).accepted
        before = save_game(session)
        result = session.execute(SetGroupMorale(group_id=first.id, score=8))
        assert [rejection.code for rejection in result.rejections] == ["encounter.group.unknown"]
        assert save_game(session) == before


class TestThePlayersSeeNothing:
    """Two worlds that differ only in the hidden fact show the players the same thing until a group stands or runs."""

    def _worlds(self, seed, **fact):
        lines = [
            KeyedMonster(template_id="kobold", count_fixed=4, leader_line=fact.get("leader")),
            KeyedMonster(template_id="kobold", count_fixed=1),
        ]
        return _keyed_session(lines, seed=seed, in_lair=fact.get("lair", False))

    @pytest.mark.parametrize("seed", range(6))
    def test_a_leader_link_and_a_lair_show_nothing_before_a_check(self, seed):
        worlds = [self._worlds(seed), self._worlds(seed, leader=1, lair=True)]
        for _ in range(3):
            results = [world.execute(ResolveBattleRound(declarations=_hold(world))) for world in worlds]
            copies = [[player_copy(event) for event in result.events] for result in results]
            assert copies[0] == copies[1]
            assert [world.view(Visibility.PLAYER) for world in worlds][0] == [
                world.view(Visibility.PLAYER) for world in worlds
            ][1]
            if worlds[0].mode is not SessionMode.BATTLE:
                break
        reloaded = [load_game(save_game(world)) for world in worlds]
        assert reloaded[0].view(Visibility.PLAYER) == reloaded[1].view(Visibility.PLAYER)

    @pytest.mark.parametrize("seed", range(6))
    def test_a_ruling_shows_nothing_and_draws_nothing(self, seed):
        worlds = [self._worlds(seed), self._worlds(seed)]
        ruled = worlds[1].execute(SetGroupMorale(group_id=worlds[1].encounter.groups[0].id, score=11))
        assert [player_copy(event) for event in ruled.events] == [None]
        assert worlds[0].view(Visibility.PLAYER) == worlds[1].view(Visibility.PLAYER)
        states = [save_game(world)["payload"]["run"]["rng_streams"] for world in worlds]
        assert states[0] == states[1]


def test_every_alternate_condition_in_the_data_is_decided_by_a_fact():
    decided = {
        "fear of fire",
        "in melee",
        "in larger packs",
        "with leader",
        "with king",
        "with chieftain",
        "in sight of leader or chieftain",
        "in lair",
    }
    conditions = {
        alternate.condition for template in load_monsters().monsters for alternate in template.morale_alternates
    }
    assert conditions == decided


SAVE_2_18_0_HELD_TWO = Path(__file__).parent / "saves" / "wolves_held_two_2.18.0.json"
"""A battle in which eight wolves have held two morale checks, saved by osrlib 2.18.0 from the `v2.18.0` tag."""


def _morale_checks(events, group) -> list:
    return [event for event in events if event.code.startswith("combat.morale.") and event.subject == group.id]


def _wolves_that_held_two_checks():
    """A battle in which eight wolves on 1 hit point hold two morale checks through play, as two fighters cut them down.

    The battle starts at 5', so the side's first death and then half the side incapacitated each make the pack check.
    """
    from test_battle import hold_all
    from test_pursuit_rates import battle

    session = battle(1, ("normal_wolf", 8), distance=5)
    for member in session.party.members:
        member.max_hp = member.current_hp = 900
    (wolves,) = session.encounter.groups
    for monster_id in wolves.monster_ids:
        session.combatant(monster_id).current_hp = 1
    attackers = session.party.members[:2]
    for _ in range(12):
        if wolves.morale_checks_held == 2:
            return session, wolves
        assert session.mode is SessionMode.BATTLE and not wolves.fleeing, "precondition: the wolves hold"
        attacks = tuple(
            BattleDeclaration(character_id=member.id, action="attack", target_group_id=wolves.id)
            for member in attackers
        )
        assert session.execute(ResolveBattleRound(declarations=hold_all(session, extra=attacks))).accepted
    raise AssertionError("precondition: the wolves hold two checks")


def _retreat_into_a_chase(session, group):
    from test_pursuit_rates import retreat

    assert session.execute(retreat(session)).accepted
    assert session.encounter is not None and session.encounter.pursuit is not None, "precondition: a chase"
    assert group.id in session.encounter.pursuit.pursuer_ids, "precondition: the group chases"


class TestTwoHeldChecks:
    """ "If a monster makes two successful morale checks in an encounter, it will fight until killed"."""

    def test_the_count_is_on_the_group(self):
        session, wolves = _wolves_that_held_two_checks()
        assert session.battle.morale.passed[wolves.id] == 2

    def test_a_ruling_of_2_leaves_a_group_that_held_two_checks(self):
        session, wolves = _wolves_that_held_two_checks()
        result = session.execute(SetGroupMorale(group_id=wolves.id, score=2))
        assert [event.code for event in result.events] == ["battle.morale.ruled"]
        assert not wolves.fled

    def test_a_ruling_makes_no_further_check(self):
        session, wolves = _wolves_that_held_two_checks()
        assert session.execute(SetGroupMorale(group_id=wolves.id, score=3)).accepted
        living = [monster_id for monster_id in wolves.monster_ids if session.combatant(monster_id).current_hp > 0]
        kill(session.combatant(living[0]))
        assert _morale_checks(_round(session), wolves) == []
        assert not wolves.fleeing

    def test_the_count_lasts_into_the_next_battle_of_the_encounter(self):
        session, wolves = _wolves_that_held_two_checks()
        _retreat_into_a_chase(session, wolves)
        assert wolves.morale_checks_held == 2
        assert session.execute(EngageBattle()).accepted
        # The side's first death and half the side incapacitated hold again in the new battle, and the pack makes no
        # check for them.
        assert _morale_checks(_round(session), wolves) == []
        assert session.battle.morale.passed[wolves.id] == 2

    def test_a_ruling_of_2_in_the_chase_neither_stops_the_chase_nor_sends_them_off(self):
        from osrlib.crawl.commands import Wait

        session, wolves = _wolves_that_held_two_checks()
        _retreat_into_a_chase(session, wolves)
        assert session.execute(SetGroupMorale(group_id=wolves.id, score=2)).accepted
        assert "encounter.pursuit.escaped" not in [event.code for event in session.execute(Wait()).events]
        if session.mode is SessionMode.ENCOUNTER:
            engaged = session.execute(EngageBattle())
            assert engaged.accepted
            assert "battle.side.fled" not in [event.code for event in engaged.events]
        assert not wolves.fled

    def test_a_group_that_splits_off_keeps_the_count(self):
        from osrlib.core.effects import Condition, EffectDefinition
        from positions_fixtures import attach

        session, wolves = _wolves_that_held_two_checks()
        living = [monster_id for monster_id in wolves.monster_ids if session.combatant(monster_id).current_hp > 0]
        fear = EffectDefinition(kind="probe_fear", condition=Condition.AFRAID, duration_unit="round", duration_amount=1)
        attach(session, fear, living[0])
        _round(session)
        (runners,) = [group for group in session.encounter.groups if living[0] in group.monster_ids]
        assert runners.id != wolves.id
        assert runners.morale_checks_held == 2

    def test_the_count_survives_a_save(self):
        session, wolves = _wolves_that_held_two_checks()
        restored = load_game(save_game(session))
        assert restored.encounter.groups[0].morale_checks_held == 2

    def test_a_save_from_2_18_0_keeps_its_count(self):
        document = json.loads(SAVE_2_18_0_HELD_TWO.read_text(encoding="utf-8"))
        assert "morale_checks_held" not in json.dumps(document)
        session = load_game(document)
        (wolves,) = session.encounter.groups
        assert wolves.morale_checks_held == 2
        assert save_game(load_game(save_game(session))) == save_game(session)
        _retreat_into_a_chase(session, wolves)
        assert session.execute(EngageBattle()).accepted
        assert _morale_checks(_round(session), wolves) == []

    def test_a_new_group_has_held_none(self):
        session, _ = _wolves_that_held_two_checks()
        assert session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30)).accepted
        assert session.encounter.groups[-1].morale_checks_held == 0


class TestRunningLeaders:
    def test_an_afraid_leader_leads_no_longer(self):
        from osrlib.core.effects import Condition, EffectDefinition
        from positions_fixtures import attach

        session = _keyed_session(
            [
                KeyedMonster(template_id="orc", count_fixed=4, leader_line=1),
                KeyedMonster(template_id="orc", count_fixed=1),
            ],
            seed=3,
        )
        followers, leader = session.encounter.groups
        attach(
            session,
            EffectDefinition(kind="probe_fear", condition=Condition.AFRAID, duration_unit="round", duration_amount=10),
            leader.monster_ids[0],
        )
        kill(session.combatant(followers.monster_ids[0]))
        assert _checks(_round(session), followers)[:1] == [6]

    def test_a_leader_line_refuses_a_boolean(self):
        with pytest.raises(ValidationError):
            KeyedMonster(template_id="orc", count_fixed=1, leader_line=True)


class TestMorale2AndPursuit:
    def test_a_group_ruled_to_2_stops_chasing(self):
        from osrlib.crawl.commands import Evade, Wait
        from test_pursuit_rates import encounter

        session = encounter(3, ("normal_wolf", 2), distance=200)
        (wolves,) = session.encounter.groups
        session.execute(Evade(drop="none"))
        assert session.encounter is not None and session.encounter.pursuit is not None, "precondition: the wolves chase"
        assert wolves.id in session.encounter.pursuit.pursuer_ids
        assert session.execute(SetGroupMorale(group_id=wolves.id, score=2)).accepted
        codes = [event.code for event in session.execute(Wait()).events]
        assert "encounter.pursuit.escaped" in codes

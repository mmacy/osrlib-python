"""Persistence tests: save/load equality, load-equals-replay, migrations, versions."""

import copy
import json
import math
from pathlib import Path

import pytest

from crawl_fixtures import RITE_KEY, build_adventure, build_party, schema_five_delve
from osrlib import persistence
from osrlib.core.character import party_to_document
from osrlib.core.clock import TimeUnit
from osrlib.core.effects import Condition, has_condition, kill
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.commands import (
    AdvanceTime,
    AwardXP,
    BattleDeclaration,
    DeclareTacticalRound,
    EngageBattle,
    EnterDungeon,
    ForceDoor,
    GrantItem,
    LearnSpell,
    LeaveAdventure,
    LightSource,
    MoveParty,
    ResolveBattleRound,
    RollDice,
    SessionMode,
    SetFlag,
    SpawnMonsters,
    UnequipItem,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.events import (
    AdventureCompletedEvent,
    AdventureXpAwardEvent,
    GameOverEvent,
    ItemAcquiredEvent,
    parse_any_event,
)
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import GameSession
from osrlib.errors import ContentValidationError, ReplayVersionError, SaveVersionError
from osrlib.messages import format_message
from osrlib.persistence import (
    MIGRATIONS,
    load_game,
    migrate_4_to_5,
    migrate_5_to_6,
    migrate_6_to_7,
    replay_game,
    replay_session,
    save_game,
    session_state,
)
from osrlib.versioning import SCHEMA_VERSION, engine_version
from test_battle import hold_all

SEED = 424_242

ABSTRACT_BATTLE_2_23_0 = Path(__file__).parent / "saves" / "abstract_battle_2.23.0.json"
"""A save that osrlib 2.23.0 wrote at schema 4, in an abstract battle after one round of holds."""


def drive_session(*, ruleset: Ruleset | None = None) -> tuple[GameSession, list]:
    session = GameSession.new(build_party(), build_adventure(), seed=SEED, ruleset=ruleset)
    commands = [
        GrantItem(character_id="character-0001", item_id="torch", quantity=6),
        GrantItem(character_id="character-0001", item_id="tinder_box"),
        SetFlag(key="lever", value=True),
        AwardXP(character_id="character-0002", amount=333),
        EnterDungeon(dungeon_id="delve"),
        LightSource(character_id="character-0001", item_id="torch"),
        MoveParty(direction=Direction.EAST),
        MoveParty(direction=Direction.EAST),
        ForceDoor(direction=Direction.SOUTH, character_id="character-0001"),
    ]
    accepted = []
    for command in commands:
        if session.execute(command).accepted:
            accepted.append(command)
    return session, accepted


class TestSaveLoad:
    def test_save_load_state_equality_rng_streams_included(self):
        session, _ = drive_session()
        document = json.loads(json.dumps(save_game(session)))
        restored = load_game(document)
        assert session_state(restored) == session_state(session)

    def test_saves_are_self_contained(self):
        session, _ = drive_session()
        document = save_game(session)
        assert document["kind"] == "save"
        assert document["schema_version"] == SCHEMA_VERSION
        assert document["engine_version"] == engine_version()
        assert set(document["payload"]) == {"party_state", "setting_state", "adventure_state", "adventure", "run"}
        assert document["payload"]["adventure"]["name"] == "The Test Delve"
        assert document["payload"]["run"]["master_seed"] == SEED
        assert document["payload"]["run"]["command_log"]  # always present

    def test_old_save_without_player_handle_key_uses_seed_fallback(self):
        session, _ = drive_session()
        document = save_game(session)
        document["payload"]["run"].pop("player_handle_key", None)

        restored = load_game(document)

        assert restored._player_handle_key is None
        assert "player_handle_key" not in save_game(restored)["payload"]["run"]

    def test_event_log_optional_saves_restore_correctly(self):
        session, _ = drive_session()
        compact = save_game(session, include_event_log=False)
        assert "event_log" not in compact["payload"]["run"]
        restored = load_game(compact)
        assert restored.event_log == []
        # State (sans logs) still matches.
        full = session_state(session, include_event_log=False)
        again = session_state(restored, include_event_log=False)
        assert full == again

    def test_loaded_session_continues_identically(self):
        session, _ = drive_session()
        restored = load_game(json.loads(json.dumps(save_game(session))))
        next_command = ForceDoor(direction=Direction.SOUTH, character_id="character-0001")
        first = session.execute(next_command)
        second = restored.execute(next_command)
        assert first.accepted == second.accepted
        assert [event.code for event in first.events] == [event.code for event in second.events]
        assert session_state(restored) == session_state(session)

    def test_newer_schema_fails_fast(self):
        session, _ = drive_session()
        document = save_game(session)
        document["schema_version"] = SCHEMA_VERSION + 1
        with pytest.raises(SaveVersionError):
            load_game(document)

    def test_npc_encounter_survives_save_and_load(self):
        # NPC adventurers are session state: a save taken mid-encounter restores
        # the roster, the combatant lookups, and a battle that can keep running.
        from osrlib.crawl.commands import BattleDeclaration, EngageBattle, ResolveBattleRound, SpawnNpcParty

        session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=31)
        session.execute(GrantItem(character_id="character-0001", item_id="torch", quantity=6))
        session.execute(GrantItem(character_id="character-0001", item_id="tinder_box"))
        session.execute(EnterDungeon(dungeon_id="delve"))
        assert session.execute(SpawnNpcParty(party_kind="basic", count_dice="1d3", distance_feet=30)).accepted
        assert session.npcs
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert session_state(restored) == session_state(session)
        assert set(restored.npcs) == set(session.npcs)
        group = restored.encounter.groups[0]
        for npc_id in group.monster_ids:
            assert restored.combatant(npc_id) is not None
        if restored.mode.value == "encounter":
            assert restored.execute(EngageBattle()).accepted
        declarations = tuple(
            BattleDeclaration(character_id=member.id, action="move", move="close", target_group_id=group.id)
            for member in restored.party.living_members()
        )
        assert restored.execute(ResolveBattleRound(declarations=declarations)).accepted


class TestReplay:
    def test_load_equals_replay(self):
        session, accepted = drive_session()
        party_document = party_to_document(build_party().members)
        replayed = replay_game(SEED, party_document, build_adventure(), Ruleset(), accepted)
        assert session_state(replayed) == session_state(session)

    def test_replay_accepts_serialized_commands(self):
        session, accepted = drive_session()
        party_document = party_to_document(build_party().members)
        serialized = [command.model_dump(mode="json") for command in accepted]
        replayed = replay_game(SEED, party_document, build_adventure(), Ruleset(), serialized)
        assert session_state(replayed) == session_state(session)

    def test_adjudication_roll_survives_save_load_and_replay(self):
        session = GameSession.new(build_party(), build_adventure(), seed=SEED)
        accepted = [
            command
            for command in (RollDice(expression="3d6"), RollDice(expression="1d20+2"))
            if session.execute(command).accepted
        ]
        assert session.event_log[-1].code == "adjudication.dice_rolled"
        # The roll is on the reproducible trajectory: a save/load round trip preserves it...
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert session_state(restored) == session_state(session)
        # ...and a replay of the command log reproduces the same rolls exactly.
        party_document = party_to_document(build_party().members)
        replayed = replay_game(SEED, party_document, build_adventure(), Ruleset(), accepted)
        assert session_state(replayed) == session_state(session)

    def test_replay_reproduces_a_learned_spell(self):
        session = GameSession.new(build_party(), build_adventure(), seed=SEED)
        commands = [
            AwardXP(character_id="character-0004", amount=2500),  # level 2 opens a book slot
            LearnSpell(character_id="character-0004", spell_id="charm_person"),
        ]
        accepted = [command for command in commands if session.execute(command).accepted]
        assert session.member("character-0004").spell_book == ("sleep", "charm_person")
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert restored.member("character-0004").spell_book == ("sleep", "charm_person")
        party_document = party_to_document(build_party().members)
        replayed = replay_game(SEED, party_document, build_adventure(), Ruleset(), accepted)
        assert replayed.member("character-0004").spell_book == ("sleep", "charm_person")
        assert session_state(replayed) == session_state(session)

    def test_replay_under_a_different_engine_version_raises(self):
        party_document = party_to_document(build_party().members)
        with pytest.raises(ReplayVersionError):
            replay_game(
                SEED,
                party_document,
                build_adventure(),
                Ruleset(),
                [],
                recorded_engine_version="0.0.0-other",
            )

    def test_replay_under_the_same_engine_version_is_legal(self):
        party_document = party_to_document(build_party().members)
        replay_game(SEED, party_document, build_adventure(), Ruleset(), [], recorded_engine_version=engine_version())

    def test_unknown_command_type_in_the_log_raises(self):
        party_document = party_to_document(build_party().members)
        with pytest.raises(ContentValidationError):
            replay_game(SEED, party_document, build_adventure(), Ruleset(), [{"command_type": "cast_wish"}])


class TestOpening:
    def test_standalone_schema_six_opening_without_campaign_fields_still_plays_and_replays(self):
        game = GameSession.new(build_party(), build_adventure(), seed=7)
        document = save_game(game)
        opening = document["payload"]["run"]["opening"]
        document["schema_version"] = 6
        assert not {"campaign_id", "run_number"} & opening.keys()
        loaded = load_game(document)
        assert loaded.execute(LeaveAdventure()).accepted and game.execute(LeaveAdventure()).accepted
        assert save_game(loaded) == save_game(game) == save_game(replay_session(save_game(loaded)))
        opening["run_number"] = 1
        with pytest.raises(ContentValidationError, match="campaign_id"):
            load_game(document)

    def test_replay_session_rebuilds_the_run_from_the_save_alone(self):
        session, _ = drive_session()
        document = json.loads(json.dumps(save_game(session)))
        replayed = replay_session(document)
        assert session_state(replayed) == session_state(session)
        # A load keeps the opening, so a resumed game replays from the same start.
        assert save_game(load_game(document)) == document

    def test_a_migrated_save_has_no_opening(self):
        migrated = load_game(schema_five_delve())
        assert migrated.opening is None
        with pytest.raises(ContentValidationError, match="replay_game"):
            replay_session(save_game(migrated))

    def test_a_misshapen_opening_does_not_load(self):
        document = save_game(drive_session()[0])
        del document["payload"]["run"]["opening"]["party_state"]
        with pytest.raises(ContentValidationError, match="opening"):
            load_game(document)

    @pytest.mark.parametrize(
        "damage",
        [
            lambda opening: opening.update(party_state={}),
            lambda opening: opening.update(ruleset={"combat_mode": 7}),
            lambda opening: opening.update(seed=-1),
            lambda opening: opening.update(key="elsewhere"),
            lambda opening: opening.update(adventure_digest="0" * 64),
        ],
        ids=["state", "ruleset", "seed", "key", "digest"],
    )
    def test_replay_refuses_an_opening_it_cannot_use(self, damage):
        document = save_game(drive_session()[0])
        damage(document["payload"]["run"]["opening"])
        load_game(document)  # Play doesn't depend on the opening, so the save still loads.
        with pytest.raises(ContentValidationError):
            replay_session(document)

    @pytest.mark.parametrize(
        "change",
        [
            lambda opening: opening.update(seed=opening["seed"] + 1),
            lambda opening: opening["ruleset"].update(max_hp_at_first_level=True),
            lambda opening: (
                opening.update(key="elsewhere"),
                opening["adventure_state"].update(key="elsewhere"),
                opening["setting_state"].update(towns={"elsewhere": {}}),
            ),
        ],
        ids=["seed", "ruleset", "key"],
    )
    def test_replay_refuses_an_opening_that_disagrees_with_its_save(self, change):
        document = save_game(drive_session()[0])
        change(document["payload"]["run"]["opening"])
        with pytest.raises(ContentValidationError, match="isn't the save's"):
            replay_session(document)

    def test_a_loaded_opening_is_saved_as_json(self):
        document = save_game(drive_session()[0])
        opening = document["payload"]["run"]["opening"]
        opening["later_field"] = {"a set"}
        opening["limits"] = [math.inf, math.nan]
        saved = save_game(load_game(document))
        restored = json.loads(json.dumps(saved))["payload"]["run"]["opening"]
        assert restored["later_field"] == ["a set"]
        limit, missing = restored["limits"]
        assert limit == math.inf and math.isnan(missing)


class TestMigrations:
    def test_version_1_save_migrates_forward(self):
        # The framework's first honest exercise (the synthetic-only test retired
        # with it): a real version-1 save document (the version-1 envelope and
        # the recovered-treasure ledger the version carried) loads through the
        # whole shipped chain, starting with the 1 → 2 step that drops the ledger.
        document = schema_five_delve()
        document["schema_version"] = 1
        document["payload"]["recovered_treasure"] = [{"source_ref": "delve:1:chest", "gp_value": 200}]
        restored = load_game(document)
        assert not hasattr(restored, "recovered_treasure")
        assert save_game(restored)["schema_version"] == SCHEMA_VERSION

    def test_version_2_dead_treasure_trigger_migrates_to_3(self):
        # Schema 3 narrowed TrapSpec: treasure+enter (dead but legal before)
        # is rewritten to "open" on load rather than bricking the save.
        document = schema_five_delve()
        document["schema_version"] = 2
        doctored = [
            feature["trap"]
            for dungeon in document["payload"]["adventure"]["dungeons"]
            for level in dungeon["levels"]
            for area in level["areas"]
            for feature in area["features"]
            if feature.get("trap")
        ]
        assert doctored  # the delve's chest carries its needle trap
        for trap in doctored:
            trap["trigger"] = "enter"
        restored = load_game(document)
        chest = next(
            feature
            for area in restored.adventure.dungeon("delve").level(1).areas
            for feature in area.features
            if feature.trap is not None
        )
        assert chest.trap.trigger == "open"
        assert save_game(restored)["schema_version"] == SCHEMA_VERSION

    def test_every_old_schema_version_has_a_migration_step(self):
        assert sorted(MIGRATIONS) == list(range(1, SCHEMA_VERSION))

    def test_missing_migration_step_raises(self, monkeypatch):
        session, _ = drive_session()
        document = save_game(session)
        document["schema_version"] = SCHEMA_VERSION - 1
        monkeypatch.setattr(persistence, "MIGRATIONS", {})
        with pytest.raises(ContentValidationError, match=f"no migration from schema version {SCHEMA_VERSION - 1}"):
            load_game(document)

    def test_current_version_needs_no_migration(self, monkeypatch):
        session, _ = drive_session()
        document = save_game(session)
        monkeypatch.setattr(persistence, "MIGRATIONS", {})
        assert save_game(load_game(document)) == document


class TestModeNeedsWhatItSaysIsOpen:
    """A save whose mode says an encounter or a battle is open must have it (#257)."""

    @staticmethod
    def _in_encounter() -> GameSession:
        session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=7)
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        assert session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=60)).accepted
        assert session.encounter is not None
        return session

    def test_a_save_taken_mid_encounter_loads(self):
        session = self._in_encounter()
        document = save_game(session)
        assert save_game(load_game(document)) == document

    def test_a_save_taken_mid_battle_loads(self):
        session = self._in_encounter()
        if session.battle is None:
            assert session.execute(EngageBattle()).accepted
        assert session.mode is SessionMode.BATTLE
        document = save_game(session)
        assert save_game(load_game(document)) == document

    def test_encounter_mode_with_no_encounter_is_refused(self):
        session, _ = drive_session()
        document = save_game(session)
        document["payload"]["run"]["mode"] = "encounter"
        with pytest.raises(ContentValidationError, match="mode is 'encounter', and the save has no open encounter"):
            load_game(document)

    def test_an_encounter_that_starts_after_the_clock_is_refused(self):
        # Closing such an encounter ran the clock on by the trillion rounds it lay ahead, and play hung.
        document = save_game(self._in_encounter())
        document["payload"]["run"]["encounter"]["started_round"] = 1_000_000_000_000
        with pytest.raises(
            ContentValidationError, match="the encounter started at round 1000000000000, after the clock"
        ):
            load_game(document)

    def test_battle_mode_with_no_battle_is_refused(self):
        session = self._in_encounter()
        assert session.battle is None  # this seed's goblins don't attack at once
        document = save_game(session)
        document["payload"]["run"]["mode"] = "battle"
        with pytest.raises(ContentValidationError, match="mode is 'battle', and the save has no open battle"):
            load_game(document)

    def test_battle_mode_with_nothing_open_reports_both(self):
        session, _ = drive_session()
        document = save_game(session)
        document["payload"]["run"]["mode"] = "battle"
        with pytest.raises(ContentValidationError) as caught:
            load_game(document)
        assert str(caught.value).splitlines()[1:] == [
            "mode is 'battle', and the save has no open encounter",
            "mode is 'battle', and the save has no open battle",
        ]


class TestUnknownEventPreservation:
    def test_unknown_event_types_round_trip_losslessly(self):
        session, _ = drive_session()
        document = save_game(session)
        alien = {"event_type": "from_the_future", "code": "future.thing", "visibility": "player", "payload": 7}
        document["payload"]["run"]["event_log"].append(alien)
        restored = load_game(document)
        assert restored.event_log[-1] == alien
        # And it reserializes losslessly.
        again = save_game(restored)
        assert again["payload"]["run"]["event_log"][-1] == alien


class TestSchemaFourRetiresWithdraw:
    """Schema 4 removes `withdraw` from `BattleDeclaration.move`, a value the resolver never acted on.

    Removing a wire value is a schema bump by the spec's rule, and the migration records what
    happened in every round that logged one: the member held.
    """

    def test_the_library_migrates_three(self):
        assert 3 in MIGRATIONS

    def test_a_logged_withdraw_declaration_loads_as_a_hold(self):
        document = schema_five_delve()
        document["schema_version"] = 3
        document["payload"]["command_log"].append(
            {
                "command_type": "resolve_battle_round",
                "declarations": [
                    {"character_id": "character-0001", "action": "move", "move": "withdraw"},
                    {"character_id": "character-0002", "action": "move", "move": "retreat"},
                ],
            }
        )
        restored = load_game(document)
        declared = [(d.action, d.move) for d in restored.command_log[-1].declarations]
        assert declared == [("hold", None), ("move", "retreat")]
        assert save_game(restored)["schema_version"] == SCHEMA_VERSION


class TestSchemaFiveRenamesTheAbstractBattle:
    """Schema 5 renames the default `combat_mode` value `"range_track"` to `"abstract"`.

    Renaming a wire value is a schema bump by the spec's rule, and the migration rewrites the old
    value in a schema 4 save's ruleset, so a game saved in that mode loads and plays on.
    """

    def test_the_library_migrates_four_through_five(self):
        assert 4 in MIGRATIONS and MIGRATIONS[5] is migrate_5_to_6

    def schema_four(self, combat_mode: str | None) -> dict:
        document = schema_five_delve()
        document["schema_version"] = 4
        if combat_mode is None:
            del document["payload"]["ruleset"]["combat_mode"]
        else:
            document["payload"]["ruleset"]["combat_mode"] = combat_mode
        return document

    def legacy_session(self, ruleset: Ruleset | None = None) -> GameSession:
        """Play the same commands with the information a 2.38.0 save could keep."""
        session, _ = drive_session(ruleset=ruleset)
        session.opening = None  # A migrated save has none.
        door = session.dungeon_state.doors["delve:1:2,1:north"]
        assert door.known_stuck  # The last shove failed. Older saves didn't record that observation.
        door.known_stuck = False
        return session

    def test_a_range_track_ruleset_loads_as_abstract_and_plays_on(self):
        session = self.legacy_session()
        restored = load_game(self.schema_four("range_track"))
        assert restored.ruleset.combat_mode == "abstract"
        assert session_state(restored) == session_state(session)
        command = MoveParty(direction=Direction.WEST)
        assert restored.execute(command).accepted == session.execute(command).accepted
        assert session_state(restored) == session_state(session)
        assert save_game(restored)["schema_version"] == SCHEMA_VERSION

    @pytest.mark.parametrize("combat_mode", ["tactical", None], ids=["tactical", "absent"])
    def test_a_ruleset_without_the_old_value_loads_unchanged(self, combat_mode):
        ruleset = Ruleset(combat_mode="tactical") if combat_mode else Ruleset()
        session = self.legacy_session(ruleset)
        document = self.schema_four(combat_mode)
        payload = copy.deepcopy(document["payload"])
        assert migrate_4_to_5(payload) == payload
        restored = load_game(document)
        assert restored.ruleset == ruleset
        assert session_state(restored) == session_state(session)

    def test_a_save_in_the_middle_of_an_abstract_battle_loads_and_plays_on(self):
        session = self.legacy_session()
        assert session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=10)).accepted
        assert session.execute(EngageBattle()).accepted
        assert session.mode is SessionMode.BATTLE
        hold = ResolveBattleRound(
            declarations=tuple(
                BattleDeclaration(character_id=member.id, action="hold") for member in session.party.living_members()
            )
        )
        assert session.execute(hold).accepted
        # The same commands under 2.38.0, with the old name for abstract combat restored.
        battle = Path(__file__).parent / "saves" / "abstract_battle_2.38.0.json"
        document = json.loads(battle.read_text(encoding="utf-8"))
        document["schema_version"] = 4
        document["payload"]["ruleset"]["combat_mode"] = "range_track"
        restored = load_game(document)
        assert restored.mode is SessionMode.BATTLE
        assert session_state(restored) == session_state(session)
        original, reloaded = session.execute(hold), restored.execute(hold)
        assert reloaded.accepted and original.accepted
        assert reloaded.events == original.events
        assert session_state(restored) == session_state(session)

    def test_the_migration_leaves_its_argument_as_it_was(self):
        payload = self.schema_four("range_track")["payload"]
        before = copy.deepcopy(payload)
        migrated = migrate_4_to_5(payload)
        assert payload == before
        assert migrated["ruleset"]["combat_mode"] == "abstract"

    def test_a_save_written_by_2_23_0_in_an_abstract_battle_loads_and_plays_on(self):
        document = json.loads(ABSTRACT_BATTLE_2_23_0.read_text(encoding="utf-8"))
        assert (document["schema_version"], document["engine_version"]) == (4, "2.23.0")
        assert document["payload"]["ruleset"]["combat_mode"] == "range_track"
        restored = load_game(document)
        assert restored.ruleset.combat_mode == "abstract"
        assert restored.mode is SessionMode.BATTLE
        hold = ResolveBattleRound(
            declarations=tuple(
                BattleDeclaration(character_id=member.id, action="hold")
                for member in restored.party.members
                if member.current_hp > 0
            )
        )
        assert restored.execute(hold).accepted
        assert save_game(restored)["schema_version"] == SCHEMA_VERSION


class TestABattleOnAHex:
    def test_a_save_written_by_3_2_0_in_yards_moves_to_the_grid_when_it_plays_on(self):
        path = Path(__file__).parent / "saves" / "hex_battle_3.2.0.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        assert (document["schema_version"], document["engine_version"]) == (6, "3.2.0")
        session = load_game(document)
        assert (session.mode, session.battle.grid) == (SessionMode.BATTLE, None)
        near, far = session.encounter.groups
        assert (near.distance_feet, far.distance_feet) == (180, 640)
        assert session.execute(ResolveBattleRound(declarations=hold_all(session))).accepted
        assert session.mode is SessionMode.TACTICAL
        assert session.battle.grid.approaching == {far.id: 580}
        assert session_state(load_game(save_game(session))) == session_state(session)

        def refused(match: str, edit) -> None:
            broken = save_game(session)
            edit(broken["payload"]["run"]["battle"]["grid"])
            with pytest.raises(ContentValidationError, match=match):
                load_game(broken)

        refused("approaching", lambda grid: grid["approaching"].update({near.id: 200}))
        refused("approaching", lambda grid: grid["approaching"].update({"group-9999": 200}))
        refused("approaching", lambda grid: grid["approaching"].update({far.id: 119}))
        refused("opened_after", lambda grid: grid.update(opened_after=99))
        session.battle.monsters_hold_rounds = 1
        assert session.execute(DeclareTacticalRound()).accepted
        opened = session.battle.round
        refused("the round being played on the grid", lambda grid: grid.update(opened_after=opened))
        kill(session.combatant(near.monster_ids[0]))
        refused("no place for", lambda grid: grid["positions"].pop(near.monster_ids[0]))
        refused("already on the field, waiting", lambda grid: grid["waiting"].append(far.monster_ids[0]))


class TestSchemaSix:
    def test_a_placement_opens_a_trip_at_current_worth_and_keeps_town_history(self):
        document = schema_five_delve()
        old = document["payload"]
        old["treasure_snapshot_cp"] = None
        old["adventure"]["start_hour"] = 13
        old["hiring"] = {"reputation": {"character-0001": -2}, "ill_will": True}
        pack = old["party"]["members"][0]["inventory"]
        pack["purse"]["gp"] = 5
        pack["valuables"] = [{"instance_id": "valuable-0012", "kind": "gem", "value_gp": 2}]
        loaded = load_game(document)
        assert loaded.treasure_snapshot_cp == 700
        assert loaded.treasure_baselines_cp["character-0001"] == 700
        assert loaded.party_state.reputation == {"character-0001": -2}
        assert loaded.party_state.start_hour == 13
        assert loaded.setting_state.towns["the-test-delve"].ill_will
        assert loaded.allocator.allocate("valuable") == "valuable-0013"

    @pytest.mark.parametrize(("target", "bearer"), [(0, 1), (1, 1), (2, 2)])
    def test_item_ids_follow_inventory_lookup_order_even_if_the_json_keys_are_reversed(self, target, bearer):
        old = schema_five_delve()["payload"]
        members = old["party"]["members"]
        fighter, holder, other, reader = members
        key = "magic-item-0001"

        def item(template):
            return {"instance_type": "magic_item", "template_id": template, "instance_id": key}

        fighter["inventory"].update(items=[item("potion_of_healing")], wielded=[item("axe_plus_1")])
        holder["inventory"].update(
            items=[item("potion_of_healing")],
            worn_armour=item("armour_plus_1"),
            shield=item("shield_plus_1"),
            wielded=[item("sword_plus_1_flaming")],
            rings=[item("ring_of_regeneration")],
            valuables=[{"instance_id": "valuable-0003", "kind": "gem", "value_gp": 1} for _ in range(2)],
        )
        other["inventory"]["wielded"] = [item("sword_plus_1_light")]
        reader["inventory"]["items"] = [item("spell_scroll_1"), item("potion_of_healing")]
        old["ledger"]["effects"] = [
            {
                "effect_id": "effect-0005",
                "target_ref": members[target]["id"],
                "attached_round": 0,
                "definition": {"kind": "light", "params": {"source": "sword", "instance_id": key}},
            }
        ]
        declarations = {
            fighter["id"]: {"character_id": fighter["id"], "weapon_id": key},
            reader["id"]: {"character_id": reader["id"], "item_id": key},
        }
        old["battle"] = {"grid": {"round": {"declarations": declarations}}}
        old["event_log"].append({"instance_id": key})
        before = copy.deepcopy(old)
        migrated = migrate_5_to_6(old)
        assert old == before
        for member in members:
            member["inventory"] = dict(reversed(member["inventory"].items()))
        assert migrate_5_to_6(old) == migrated

        party = migrated["party_state"]
        town = migrated["setting_state"]["towns"]["the-test-delve"]
        for block in (party, town, migrated["adventure_state"]):
            assert block["items"] == block["spells"] == []
        packs = [member["inventory"] for member in party["party"]["members"]]
        assert packs[0]["items"][0]["instance_id"] == key
        assert packs[0]["wielded"][0]["instance_id"] == "magic-item-0002"
        pack = packs[1]
        items = [*pack["items"], pack["worn_armour"], pack["shield"], *pack["wielded"], *pack["rings"]]
        assert [item["instance_id"] for item in items] == [f"magic-item-{n:04d}" for n in range(3, 8)]
        assert [v["instance_id"] for v in pack["valuables"]] == ["valuable-0003", "valuable-0004"]
        light = party["ledger"]["effects"][0]
        assert light["target_ref"] == members[bearer]["id"]
        assert light["definition"]["params"]["instance_id"] == packs[bearer]["wielded"][0]["instance_id"]
        pending = migrated["run"]["battle"]["grid"]["round"]["declarations"]
        assert pending[fighter["id"]]["weapon_id"] == "magic-item-0002"
        assert pending[reader["id"]]["item_id"] == "magic-item-0009"
        assert migrated["run"]["event_log"] == before["event_log"]

    def test_only_the_regeneration_ring_claims_and_releases_regeneration(self):
        document = schema_five_delve()
        old = document["payload"]
        member = old["party"]["members"][0]
        member["inventory"]["rings"] = [
            {"template_id": template, "instance_id": f"magic-item-{n:04d}", "state": {"effect_ids": ["effect-0001"]}}
            for n, template in enumerate(("ring_of_weakness", "ring_of_regeneration"), start=1)
        ]
        old["ledger"]["effects"] = [
            {
                "effect_id": "effect-0001",
                "target_ref": member["id"],
                "definition": {"kind": "regeneration"},
                "attached_round": 0,
            }
        ]
        game = load_game(document)
        weakness, regeneration = game.party.members[0].inventory.rings
        assert not weakness.state
        assert regeneration.state["effect_ids"] == ("effect-0001",)
        assert game.execute(UnequipItem(character_id=member["id"], item_id=regeneration.instance_id)).accepted
        assert not game.ledger.effects

    def test_a_timestamp_in_a_member_id_is_not_an_allocator_counter(self):
        document = schema_five_delve()
        old = document["payload"]
        old["party"]["members"][0]["id"] = "character-1735142400000"
        game = load_game(document)
        assert game.party.members[0].id == "character-1735142400000"
        assert game.allocator.counters["character"] == old["allocator"]["counters"]["character"]

    @pytest.mark.parametrize(
        "path",
        [
            "party_state.clock",
            "party_state.expedition.defeated_monsters",
            "setting_state.towns",
            "setting_state.towns.the-test-delve.ill_will",
            "adventure_state.listener_state",
            "run.battle",
        ],
    )
    def test_a_missing_saved_field_cannot_reset_state_to_a_new_games_default(self, path):
        document = save_game(drive_session()[0])
        block = document["payload"]
        *parents, field = path.split(".")
        for name in parents:
            block = block[name]
        del block[field]
        with pytest.raises(ContentValidationError, match=field):
            load_game(document)

    def test_only_the_target_stays_blind_until_the_effect_ends(self):
        document = schema_five_delve()
        old = document["payload"]
        first, second, *_ = old["party"]["members"]
        for member in (first, second):
            member["conditions"] = [{"condition": "blind", "effect_id": "effect-0001"}]
        old["ledger"]["effects"] = [
            {
                "effect_id": "effect-0001",
                "target_ref": second["id"],
                "definition": {"kind": "blindness", "condition": "blind"},
                "attached_round": old["clock_rounds"],
                "expires_round": old["clock_rounds"] + 1,
            }
        ]
        game = load_game(document)
        a, b, *_ = game.party.members
        assert not has_condition(a, Condition.BLIND) and has_condition(b, Condition.BLIND)
        assert game.execute(AdvanceTime(n=1, unit=TimeUnit.ROUND)).accepted
        assert not any(has_condition(m, Condition.BLIND) for m in (a, b))

    def test_a_statue_gets_its_own_effect_and_stale_item_claims_and_modifiers_go(self):
        document = schema_five_delve()
        old = document["payload"]
        first, second, *_ = old["party"]["members"]
        first["conditions"] = [{"condition": "petrified", "effect_id": "effect-0042"}]
        first["stat_modifiers"] = [{"kind": "attack_bonus", "effect_id": "effect-0001"}]
        ring = {
            "instance_type": "magic_item",
            "template_id": "ring_of_regeneration",
            "instance_id": "magic-item-0001",
            "state": {"effect_ids": ["effect-0001", "effect-0002"]},
        }
        first["inventory"]["rings"] = [copy.deepcopy(ring)]
        second["inventory"]["rings"] = [copy.deepcopy(ring), copy.deepcopy(ring)]
        old["ledger"]["effects"] = [
            {
                "effect_id": "effect-0001",
                "target_ref": second["id"],
                "definition": {"kind": "regeneration"},
                "attached_round": 0,
            },
            {
                "effect_id": "effect-0002",
                "target_ref": second["id"],
                "definition": {"kind": "light"},
                "attached_round": 0,
            },
        ]
        loaded = load_game(document)
        a, b, *_ = loaded.party.members
        assert not a.stat_modifiers
        assert a.conditions[0].effect_id == "effect-0043"
        assert loaded.ledger.effects[-1].target_ref == a.id
        assert loaded.ledger.effects[-1].definition.condition is Condition.PETRIFIED
        assert not a.inventory.rings[0].state
        assert b.inventory.rings[0].state == {"effect_ids": ("effect-0001",)}
        assert not b.inventory.rings[1].state

    @staticmethod
    def barrow(name: str) -> dict:
        """A save that 2.38.0 wrote of the adventure in `build_barrow_adventure`, after the party found 80 gp in it."""
        path = Path(__file__).parent / "saves" / f"barrow_{name}_2.38.0.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        assert (document["schema_version"], document["engine_version"]) == (5, "2.38.0")
        return document

    def test_a_save_mid_trip_wins_where_it_did_and_pays_for_the_trip(self):
        session = load_game(self.barrow("mid_trip"))
        party = [member.id for member in session.party.members]
        assert session.party_state.expedition.members == party
        assert (session.party_state.fallen, session.adventure_state.concluded_by) == ([], None)
        session.register_listener(Interpreter(session))
        events = session.execute(SetFlag(key=RITE_KEY, value="spoken")).events
        # The next command won the game in 2.38.0, in the dungeon, and paid nothing for the 80 gp.
        assert session.mode is SessionMode.VICTORY and session.dungeon_state.location.kind == "dungeon"
        assert [event.treasure_xp for event in events if isinstance(event, AdventureXpAwardEvent)] == [80]
        assert sum(isinstance(event, AdventureCompletedEvent) for event in events) == 1

    def test_a_save_in_victory_stays_won(self):
        document = self.barrow("won")
        for member in document["payload"]["party"]["members"]:
            member["conditions"] = [{"condition": "dead"}]
        session = load_game(document)
        state, now = session.adventure_state, session.clock.rounds
        assert session.mode is SessionMode.VICTORY
        assert (state.concluded_by, state.concluded_round, state.won_round) == ("the-idol", now, now)
        assert session.party_state.expedition is not None
        assert session.party_state.fallen == []

    @pytest.mark.parametrize("mode", ["game_over", "town"])
    def test_a_party_with_nobody_standing_has_fallen(self, mode):
        document = schema_five_delve()
        old = document["payload"]
        old["mode"] = mode
        if mode == "town":
            old["dungeon_state"]["location"] = {"kind": "town"}
        members = old["party"]["members"]
        for member, condition in zip(members, ("dead", "petrified", "dead", "dead"), strict=True):
            member["conditions"] = [{"condition": condition}]
        assert load_game(document).party_state.fallen == [member["id"] for member in members]
        members[1]["conditions"] = []
        assert load_game(document).party_state.fallen == []

    def test_a_companion_keeps_their_disguise_and_the_adventure_opened_at_round_0(self):
        """The view found the disguise through the adventure's characters, which the next adventure doesn't have."""
        document = schema_five_delve()
        old = document["payload"]
        guide = old["party"]["members"][1]["id"]
        old["adventure"]["characters"] = [
            {"id": "guide", "name": "Brenna", "class_id": "thief", "level": 1, "appears_as": "fighter"}
        ]
        old["joined_characters"] = {"guide": guide}
        old["party"]["companions"] = [{"member_id": guide, "controller_id": None, "xp_share_pct": 50}]
        session = load_game(document)
        assert [record.appears_as for record in session.party.companions] == ["fighter"]
        assert (session.adventure_state.opened_round, session.adventure_state.left_round) == (0, None)

    def test_migration_identifies_a_malformed_wielded_item(self):
        document = schema_five_delve()
        document["payload"]["party"]["members"][0]["inventory"]["wielded"] = [None]
        with pytest.raises(ContentValidationError, match=r"inventory\.wielded\.0"):
            load_game(document)

    @pytest.mark.parametrize(("field", "bad"), [("inventory", []), ("conditions", {}), ("stat_modifiers", "")])
    def test_invalid_member_field_during_migration_is_a_content_error(self, field, bad):
        document = schema_five_delve()
        document["payload"]["party"]["members"][0][field] = bad
        with pytest.raises(ContentValidationError):
            load_game(document)


class TestSchemaSeven:
    @pytest.fixture
    def purchase_and_fall(self):
        path = Path(__file__).parent / "saves" / "purchase_and_fall_3.2.0.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        assert (document["schema_version"], document["engine_version"]) == (6, "3.2.0")
        return document

    def test_game_over_loses_only_the_reason(self, purchase_and_fall):
        payload = purchase_and_fall["payload"]
        original = copy.deepcopy(payload)
        old = original["run"]["event_log"][-1]
        assert old["reason"] == "the party has fallen"
        migrated = migrate_6_to_7(payload)
        assert payload == original
        assert migrated["run"]["event_log"][-1] == {key: value for key, value in old.items() if key != "reason"}
        event = load_game(purchase_and_fall).event_log[-1]
        assert event == GameOverEvent(cause="party_fallen")
        assert "reason" not in event.model_dump()

    def test_purchase_expands_each_lot_in_command_order(self, purchase_and_fall):
        old = purchase_and_fall["payload"]["run"]["event_log"][0]
        assert old["item_ids"] == ["torch", "sword", "torch"]
        loaded = load_game(purchase_and_fall)
        event = loaded.event_log[0]
        assert isinstance(event, ItemAcquiredEvent) and event == parse_any_event(old)
        assert event.item_ids == ("torch",) * 6 + ("sword",) + ("torch",) * 6
        assert dict(event.item_quantities) == {"torch": 12, "sword": 1}
        migrated = migrate_6_to_7(purchase_and_fall["payload"])
        assert migrated["run"]["event_log"][0] == event.model_dump(mode="json")
        upgraded = save_game(loaded)
        assert upgraded["schema_version"] == 7
        assert upgraded["payload"]["run"]["command_log"] == purchase_and_fall["payload"]["run"]["command_log"]
        assert save_game(load_game(upgraded)) == upgraded

    def test_resaved_purchases_expand_once_per_logged_command(self):
        # The same buyer placed the same order twice in 2.18.0. Then 3.2.0 loaded and saved the game.
        path = Path(__file__).parent / "saves" / "purchase_2.18.0_resaved_3.2.0.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        assert (document["schema_version"], document["engine_version"]) == (6, "3.2.0")
        lots = ["torch", "sword", "torch", "arrows"]
        for record in document["payload"]["run"]["event_log"]:
            assert record["item_ids"] == lots and record["item_quantities"] == {}
            standalone = parse_any_event(record)
            assert isinstance(standalone, ItemAcquiredEvent) and standalone.item_ids == tuple(lots)

        loaded = load_game(document)
        assert len(loaded.event_log) == 2
        for event in loaded.event_log:
            assert isinstance(event, ItemAcquiredEvent)
            assert event.item_ids == ("torch",) * 6 + ("sword",) + ("torch",) * 6 + ("arrows",) * 20
            assert dict(event.item_quantities) == {"torch": 12, "sword": 1, "arrows": 20}
            assert format_message(event) == "character-0001 acquires 12 torches, a sword, and 20 arrows."
        upgraded = save_game(loaded)
        assert save_game(load_game(upgraded)) == upgraded

    def test_listener_purchases_survive_migration_and_reload(self):
        # A shop listener returned these five events when SetFlag set "sold" in 3.2.0.
        path = Path(__file__).parent / "saves" / "listener_purchases_3.2.0.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        assert (document["schema_version"], document["engine_version"]) == (6, "3.2.0")
        log = document["payload"]["run"]["event_log"]
        assert [(e["item_ids"], e["item_quantities"]) for e in log if e.get("origin") == "purchase"] == [
            (["arrows"], {"arrows": 100}),
            (["arrows", "arrows"], {"arrows": 25}),
            (["torch", "magic-item-0003"], {"torch": 6}),
            ([], {"torch": 6}),
            (["torch"] * 6, {}),
        ]
        upgraded = save_game(load_game(document))
        assert upgraded["payload"]["run"]["event_log"] == log
        assert save_game(load_game(upgraded)) == upgraded

    def test_replay_recreates_the_migrated_events_from_the_commands(self, purchase_and_fall):
        assert session_state(replay_session(purchase_and_fall)) == session_state(load_game(purchase_and_fall))

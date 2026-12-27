"""State blocks and the GameSession attributes that refer to their fields."""

import copy
import heapq
import json
import pickle

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core.effects import ActiveCondition, Condition
from osrlib.core.events import Visibility
from osrlib.core.items import ItemInstance
from osrlib.core.ruleset import Ruleset, XpAwardTiming
from osrlib.crawl.commands import (
    EndEncounter,
    EnterDungeon,
    PlaceParty,
    RollRecruit,
    SeekRetainers,
    SetFlag,
    SetMemberCondition,
    SetReputation,
    SpawnMonsters,
    TravelToTown,
)
from osrlib.crawl.dungeon import Direction, PartyLocation
from osrlib.crawl.events import AdventureXpAwardEvent, XpAwardedEvent
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import _FORWARDS, GameSession
from osrlib.crawl.states import (
    AdventureState,
    DefeatedMonsterRecord,
    Expedition,
    PartyState,
    SettingState,
    TownState,
    _adventure_key,
)
from osrlib.errors import ContentValidationError
from osrlib.persistence import _OPTIONAL_STATE_FIELDS, _check_party_state, _Run, load_game, save_game

LEAD = "character-0001"

SEED = 7
"""The first search with this seed finds three applicants in the test adventure."""

BLOCKS = {
    "party_state": PartyState,
    "party_state.expedition": Expedition,
    "setting_state": SettingState,
    "_town_state": TownState,
    "adventure_state": AdventureState,
}
"""Paths from GameSession to each state model."""

THE_RUN = {
    "adventure",
    "battle",
    "command_log",
    "encounter",
    "event_log",
    "held_commands",
    "master_seed",
    "mode",
    "opening",
    "ruleset",
    "streams",
    "_player_handle_key",
}
"""Attributes of the run that GameSession stores outside the state blocks."""

SCRATCH = {
    # Built from the adventure and the shipped catalogs.
    "_adventure_index",
    "_all_equipment",
    "_all_spells",
    "_carried_spells",
    "_authored_pieces",
    "_day_hours",
    "_entry_hexes",
    "_equipment_catalog",
    "_hex_views",
    "_missile_effects",
    "_monster_catalog",
    "_placed",
    "_spell_catalog",
    "_spell_mode_views",
    "_spells_by_id",
    "_time_marks",
    "_valuable_ids",
    # Worked out from the state, and worked out again when it changes or when a save loads.
    "_frontage",
    "_held_door_refs",
    "_member_facts",
    "_spell_lists",
    # Used while one command or one battle round runs.
    "_commands_begun",
    "_confusion_checked",
    "_executing",
    "_free_will",
    "_held_staff_uses",
    "_death_rounds",
    "_masked_device_uses",
    "_monster_turns",
    "_ranks_stated",
    "_rolled_traps",
    "_bodies_laid",
    "_struck_alive",
    # Code, which a game registers again after a load.
    "_handlers",
    "_listener_calls",
    "action_policies",
    "listeners",
}
"""Temporary values, caches, and registered code excluded from saves."""

NO_FORWARD = {
    ("party_state", "items"),
    ("party_state", "spells"),
    ("_town_state", "items"),
    ("_town_state", "spells"),
    ("adventure_state", "items"),
    ("adventure_state", "spells"),
    ("party_state", "away"),
    ("party_state", "expedition"),
    ("party_state", "fallen"),
    ("party_state", "journey"),
    ("party_state", "needed"),
    ("party_state", "provisions_day"),
    ("party_state", "reputation"),
    ("party_state", "start_hour"),
    ("party_state.expedition", "members"),
    ("setting_state", "regions"),
    ("setting_state", "towns"),
    ("_town_state", "applicants"),
    ("_town_state", "departed_candidates"),
    ("_town_state", "ill_will"),
    ("_town_state", "met_candidates"),
    ("adventure_state", "concluded_by"),
    ("adventure_state", "concluded_round"),
    ("adventure_state", "dungeon"),
    ("adventure_state", "key"),
    ("adventure_state", "left_round"),
    ("adventure_state", "opened_round"),
    ("adventure_state", "parked_effects"),
    ("adventure_state", "parked_player_effect_ids"),
    ("adventure_state", "won_round"),
}
"""Fields outside _FORWARDS, including those read through the hiring and dungeon_state properties."""


def new_session(**fields) -> GameSession:
    return GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=SEED, **fields)


def played_session() -> GameSession:
    """Populate all three blocks and leave an encounter open."""
    session = new_session()
    session.register_listener(Interpreter(session))
    for member in session.party.members:
        member.inventory.purse.gp += 100
    for command in (
        SeekRetainers(),
        SetReputation(character_id=LEAD, reputation=-1),
        RollRecruit(),
        EnterDungeon(dungeon_id="delve"),
        SetFlag(key="gate_raised", value=True),
        SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30),
    ):
        assert session.execute(command).accepted, command
    assert len(session.hiring.applicants) == 3
    return session


def slay_goblins(session: GameSession, count: int = 2) -> list:
    """Kill the goblins and return the events from closing the encounter."""
    assert session.execute(SpawnMonsters(template_id="goblin", count_fixed=count, distance_feet=30)).accepted
    for monster in session.monsters.values():
        monster.current_hp = 0
        monster.conditions = (ActiveCondition(condition=Condition.DEAD),)
    result = session.execute(EndEncounter(outcome="departed"))
    assert result.accepted
    return list(result.events)


def place_in_delve(session: GameSession) -> None:
    """Move the party from town into the dungeon as a referee, which opens a trip as walking there does."""
    location = PartyLocation(kind="dungeon", dungeon_id="delve", level_number=1, position=(0, 0), facing=Direction.EAST)
    assert session.execute(PlaceParty(location=location)).accepted


class TestEveryAttributeHasOnePlace:
    def test_a_session_stores_only_the_blocks_the_run_and_named_scratch_fields(self):
        # Account for new attributes in a state block, the run, or the list of temporary fields.
        session = played_session()
        session.view(Visibility.PLAYER)
        session.view(Visibility.REFEREE)
        assert set(vars(session)) == {"party_state", "setting_state", "adventure_state"} | THE_RUN | SCRATCH

    def test_every_field_of_a_block_has_a_forward_or_is_named_here(self):
        forwarded = [(forward.block, forward.field) for forward in _FORWARDS.values()]
        fields = {(block, field) for block, model in BLOCKS.items() for field in model.model_fields}
        assert len(set(forwarded)) == len(forwarded)
        assert set(forwarded) | NO_FORWARD == fields
        assert not set(forwarded) & NO_FORWARD

    def test_every_saved_field_is_required_or_has_a_reason_to_be_optional(self):
        required = {
            PartyState: {
                "party",
                "clock",
                "start_hour",
                "allocator",
                "ledger",
                "death_records",
                "deprivation",
                "reputation",
                "turns_since_rest",
                "sleep_count",
                "last_prepared_sleep",
                "provisions_day",
                "expedition",
                "fallen",
                "needed",
            },
            Expedition: {"members", "treasure_snapshot_cp", "treasure_baselines_cp", "wages_cp", "defeated_monsters"},
            SettingState: {"towns"},
            TownState: {"applicants", "ill_will", "departed_candidates", "recruit"},
            AdventureState: {
                "key",
                "opened_round",
                "left_round",
                "parked_effects",
                "parked_player_effect_ids",
                "concluded_by",
                "concluded_round",
                "won_round",
                "dungeon",
                "monsters",
                "npcs",
                "flags",
                "listener_state",
                "alerted_areas",
                "heard_areas",
                "odometer_thirds",
                "wandering_counter",
                "noise_since_check",
            },
        }
        assert required.keys() == set(BLOCKS.values())
        for model, fields in required.items():
            optional = _OPTIONAL_STATE_FIELDS.get(model, frozenset())
            assert fields.isdisjoint(optional)
            assert fields | optional == model.model_fields.keys(), model.__name__
        assert {name for name, field in _Run.model_fields.items() if not field.is_required()} == {
            "player_handle_key",
            "held_commands",
            "opening",  # Migrated saves have no record of the starting state.
            "event_log",
        }

    def test_the_class_declares_every_forward(self):
        # The declarations are what a type checker and the reference pages read.
        assert set(GameSession.__annotations__) == set(_FORWARDS)

    def test_a_forward_reads_and_writes_the_field_in_its_block(self):
        session = played_session()
        session.flags["torches"] = 3
        session.wandering_counter = 1
        session.adventure_wages_cp = 40
        assert session.flags is session.adventure_state.flags
        assert session.adventure_state.flags == {"gate_raised": True, "torches": 3}
        assert session.adventure_state.wandering_counter == 1
        assert session.party_state.expedition is not None
        assert session.party_state.expedition.wages_cp == 40
        assert session.town_recruit is not None
        assert session.town_recruit is session.setting_state.towns["the-test-delve"].recruit

    def test_a_copy_of_a_session_has_blocks_of_its_own(self):
        session = played_session()
        for other in (copy.deepcopy(session), pickle.loads(pickle.dumps(played_session()))):
            assert save_game(other) == save_game(session)
            other.flags["torches"] = 3
            assert "torches" not in session.flags


class TestEachBlockStandsAlone:
    @pytest.mark.parametrize(("prefix", "count"), [("character", -1), ("effect", 0), ("player-effect", 0)])
    def test_a_party_alone_rejects_the_same_invalid_counters_as_a_save(self, prefix, count):
        session = new_session()
        assert session.execute(SetMemberCondition(character_id=LEAD, condition="blind")).accepted
        document = save_game(session)
        party = document["payload"]["party_state"]
        assert party["allocator"]["counters"][prefix] > 0
        party["allocator"]["counters"][prefix] = count
        with pytest.raises(ContentValidationError, match=f"counter of '{prefix}'") as alone:
            _check_party_state(PartyState.model_validate(party))
        with pytest.raises(ContentValidationError) as saved:
            load_game(document)
        assert str(alone.value) == str(saved.value)

    @pytest.mark.parametrize("block", ["party_state", "setting_state", "adventure_state"])
    def test_a_block_dumps_and_validates_by_itself(self, block):
        state = getattr(played_session(), block)
        dumped = json.loads(json.dumps(state.model_dump(mode="json")))
        assert type(state).model_validate(dumped).model_dump(mode="json") == dumped


class TestTheTrip:
    def test_no_trip_is_open_in_town_and_its_attributes_read_empty(self):
        session = new_session()
        assert session.party_state.expedition is None
        assert session.treasure_snapshot_cp is None
        assert session.treasure_baselines_cp == {}
        assert session.adventure_wages_cp == 0
        assert session.defeated_monsters == []
        session.execute(EnterDungeon(dungeon_id="delve"))
        assert session.party_state.expedition is not None
        session.execute(TravelToTown())
        assert session.party_state.expedition is None

    @pytest.mark.parametrize("attribute", ["treasure_snapshot_cp", "treasure_baselines_cp", "defeated_monsters"])
    def test_a_write_with_no_trip_open_raises(self, attribute):
        session = new_session()
        with pytest.raises(ValueError, match="no trip is open"):
            setattr(session, attribute, getattr(session, attribute))

    def test_the_empty_attributes_cannot_be_changed_in_place(self):
        session = new_session()
        with pytest.raises(TypeError):
            session.treasure_baselines_cp[LEAD] = 5
        with pytest.raises(TypeError):
            session.defeated_monsters.append(None)

    def test_the_empty_attributes_are_not_shared_between_sessions(self):
        # A C function such as `heappush` writes to a list without calling the methods that refuse a change.
        record = DefeatedMonsterRecord(monster_id="monster-0001", template_id="goblin", outcome="slain", xp=5)
        session = new_session()
        heapq.heappush(session.defeated_monsters, record)
        dict.__setitem__(session.treasure_baselines_cp, LEAD, 5)
        for game in (session, new_session()):
            assert (game.defeated_monsters, game.treasure_baselines_cp) == ([], {})

    def test_a_party_the_referee_placed_is_still_paid_for_its_kills(self):
        session = new_session()
        place_in_delve(session)
        worth = session.party_valuation_cp()
        slay_goblins(session)
        loaded = load_game(json.loads(json.dumps(save_game(session))))
        for game in (session, loaded):
            assert [record.xp for record in game.defeated_monsters] == [5, 5]
            assert game.treasure_snapshot_cp == worth
            events = game.execute(TravelToTown()).events
            (award,) = [event for event in events if isinstance(event, AdventureXpAwardEvent)]
            assert (award.monster_xp, award.treasure_xp) == (10, 0)
            assert game.party_state.expedition is None

    def test_an_immediate_award_takes_the_kills_and_leaves_the_trip_open(self):
        session = new_session(ruleset=Ruleset(xp_award_timing=XpAwardTiming.IMMEDIATE))
        place_in_delve(session)
        events = slay_goblins(session)
        assert [event.award for event in events if isinstance(event, XpAwardedEvent)] == [2, 2, 2, 2]
        assert session.party_state.expedition is not None
        assert session.defeated_monsters == []


class TestATownsApplicants:
    def test_a_load_leaves_the_item_names_of_another_town_as_saved(self):
        session = new_session()
        assert session.execute(SeekRetainers()).accepted
        applicant = session.hiring.applicants[0]
        torch = session.effective_equipment.get("torch")
        renamed = torch.model_copy(update={"display_name": "other torch"})
        applicant.character.inventory.items.append(ItemInstance(template=renamed, quantity=1))
        document = save_game(session)
        towns = document["payload"]["setting_state"]["towns"]
        towns["elsewhere"] = copy.deepcopy(towns[session.adventure_state.key])

        loaded = load_game(document).setting_state.towns

        def name(town: str) -> str:
            return loaded[town].applicants[0].character.inventory.items[-1].template.display_name

        assert (name(session.adventure_state.key), name("elsewhere")) == (torch.display_name, "other torch")

    def test_a_refused_assignment_keeps_the_applicants_the_town_had(self):
        town = played_session()._town_state
        before = list(town.applicants)
        with pytest.raises(ValueError, match="share an id"):
            town.applicants = [before[0], before[0]]
        assert town.applicants == before


class TestHiringIsReadOnly:
    def test_no_part_of_it_can_be_changed(self):
        session = played_session()
        before = session.hiring.model_dump(mode="json")
        assert before["reputation"] == {LEAD: -1}
        with pytest.raises(AttributeError):
            session.hiring = session.hiring
        with pytest.raises(ValueError, match="frozen"):
            session.hiring.ill_will = True
        for change in (
            lambda: session.hiring.applicants.clear(),
            lambda: session.hiring.applicants.append(session.hiring.applicants[0]),
            lambda: session.hiring.departed_candidates.append("old-tam"),
            lambda: session.hiring.reputation.pop(LEAD),
            lambda: session.hiring.reputation.update({LEAD: -2}),
        ):
            with pytest.raises(TypeError, match="can't be changed"):
                change()
        with pytest.raises(TypeError, match="can't be changed"):
            session.hiring.reputation[LEAD] = -2
        assert session.hiring.model_dump(mode="json") == before

    def test_the_referee_view_has_a_plain_copy(self):
        session = played_session()
        hiring = session.view(Visibility.REFEREE).hiring
        assert hiring == session.hiring
        assert (type(hiring.applicants), type(hiring.reputation)) == (list, dict)
        assert hiring.applicants[0] is not session.hiring.applicants[0]


class TestTheAdventuresKey:
    @pytest.mark.parametrize(
        ("name", "key"),
        [
            ("The Mines of Ash", "the-mines-of-ash"),
            ("  Élan's Tomb (Part 2)!", "elan-s-tomb-part-2"),
            ("_hidden_ Vault", "hidden_-vault"),
            ("x" * 39 + " y", "x" * 39),
            ("深淵", "adventure"),
        ],
    )
    def test_it_is_a_slug_of_the_name(self, name, key):
        assert _adventure_key(name) == key
        assert AdventureState(key=key).key == key

    def test_the_town_is_filed_under_it(self):
        session = new_session()
        assert session.adventure_state.key == _adventure_key(session.adventure.name)
        assert list(session.setting_state.towns) == [session.adventure_state.key]

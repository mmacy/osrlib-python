"""The referee view is a flat, typed snapshot that omits the seed, streams and private keys."""

from crawl_fixtures import build_adventure, build_party
from osrlib.core.clock import TimeUnit
from osrlib.core.events import Visibility
from osrlib.crawl._feature_handles import _session_feature_handles
from osrlib.crawl.adventure import CharacterSpec
from osrlib.crawl.commands import (
    AddJournalEntry,
    AdvanceTime,
    EnterDungeon,
    GrantItem,
    JoinParty,
    LightSource,
    SessionMode,
    SetFlag,
    SetHiringIllWill,
    SpawnMonsters,
)
from osrlib.crawl.session import GameSession
from osrlib.crawl.views import RefereeView, build_referee_view
from osrlib.persistence import session_state

WITHHELD = ("master_seed", "rng_streams", "player_handle_key", "player_effect_ids")
"""The save keys a referee view never contains."""

WRITTEN_ONCE_FILLED = (
    "hiring",
    "journey",
    "joined_characters",
    "held_commands",
    "winning_quests",
    "adventure_wages_cp",
    "town_recruit",
)
"""The fields the referee view omits until they hold something."""


def played_session(player_handle_key: bytes | None = None) -> GameSession:
    """A session with something in every group a referee reads: a flag, a beat, a lit torch, a goblin."""
    session = GameSession.new(
        build_party(),
        build_adventure(wandering_chance=0),
        seed=11,
        player_handle_key=player_handle_key,
    )
    session.execute(GrantItem(character_id="character-0001", item_id="torch", quantity=6))
    session.execute(GrantItem(character_id="character-0001", item_id="tinder_box"))
    session.execute(EnterDungeon(dungeon_id="delve"))
    for _ in range(20):
        lit = session.execute(LightSource(character_id="character-0001", item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            break
    session.execute(SetFlag(key="secret_wiring", value=True))
    session.execute(AddJournalEntry(text="The lever grinds.", source="trigger:lever-east"))
    spawned = session.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=30))
    assert spawned.accepted, [rejection.code for rejection in spawned.rejections]
    assert session.mode is SessionMode.ENCOUNTER
    return session


class TestTheRefereeViewIsTyped:
    def test_the_dump_keeps_its_flat_fields(self):
        session = played_session()
        session.heard_areas.append("delve:1:room_a")
        session.party_state.reputation = {"character-0001": -1}
        blocks = session_state(session)
        party = blocks["party_state"]
        trip = party["expedition"]
        state = blocks["adventure_state"]
        town = blocks["setting_state"]["towns"][state["key"]]
        run = blocks["run"]
        expected = {
            **{key: run[key] for key in ("ruleset", "mode", "encounter", "battle", "command_log", "event_log")},
            **{key: party[key] for key in ("party", "allocator", "ledger", "death_records", "deprivation")},
            # A save leaves the list out while nobody is away.
            "away": [],
            **{key: trip[key] for key in ("defeated_monsters", "treasure_snapshot_cp", "treasure_baselines_cp")},
            **{
                key: state[key]
                for key in ("flags", "flag_rounds", "fired_triggers", "journal", "quests", "listener_state")
            },
            "adventure": blocks["adventure"],
            "clock_rounds": party["clock"]["rounds"],
            "dungeon_state": state["dungeon"],
            "monsters": list(state["monsters"].values()),
            "npcs": list(state["npcs"].values()),
            "hiring": {
                "applicants": town["applicants"],
                "departed_candidates": town["departed_candidates"],
                "ill_will": town["ill_will"],
                "reputation": party["reputation"],
            },
            "exploration": {
                **{
                    key: party[key]
                    for key in ("turns_since_rest", "sleep_count", "last_prepared_sleep", "provisions_day")
                },
                **{
                    key: state[key]
                    for key in (
                        "odometer_thirds",
                        "wandering_counter",
                        "noise_since_check",
                        "alerted_areas",
                        "heard_areas",
                    )
                },
            },
            "feature_handles": _session_feature_handles(session),
            "clear_member_condition_rejections": {member["id"]: {} for member in party["party"]["members"]},
        }
        view = build_referee_view(session)
        assert RefereeView.model_fields.keys() == expected.keys() | set(WRITTEN_ONCE_FILLED)
        assert view.model_dump(mode="json") == expected
        assert view.joined_characters == state["joined_characters"]
        assert view.held_commands == tuple(run.get("held_commands", []))
        assert view.town_recruit == town["recruit"]
        assert view.adventure_wages_cp == trip["wages_cp"]

    def test_an_omitted_group_is_in_the_dump_once_it_is_set(self):
        guide = CharacterSpec(id="guide", name="Brenna", class_id="fighter")
        adventure = build_adventure(wandering_chance=0).model_copy(update={"characters": (guide,)})
        session = GameSession.new(build_party(), adventure, seed=11)
        assert "joined_characters" not in build_referee_view(session).model_dump(mode="json")
        assert session.execute(JoinParty(character_ref="guide")).accepted
        view = build_referee_view(session)
        dumped = view.model_dump(mode="json")
        assert view.joined_characters == {"guide": "character-0005"}
        assert RefereeView.model_validate(dumped).joined_characters == view.joined_characters

    def test_each_group_is_omitted_while_empty_and_present_once_set_whatever_the_other_holds(self):
        # One serializer leaves out every empty group, so each group's presence follows its own state only.
        guide = CharacterSpec(id="guide", name="Brenna", class_id="fighter")
        adventure = build_adventure(wandering_chance=0).model_copy(update={"characters": (guide,)})
        session = GameSession.new(build_party(), adventure, seed=11)

        def present() -> set[str]:
            dumped = build_referee_view(session).model_dump(mode="json")
            return set(WRITTEN_ONCE_FILLED) & set(dumped)

        assert present() == set()
        assert session.execute(JoinParty(character_ref="guide")).accepted
        assert present() == {"joined_characters"}
        assert session.execute(SetHiringIllWill(ill_will=True)).accepted
        assert present() == {"joined_characters", "hiring"}
        fresh = GameSession.new(build_party(), adventure, seed=11)
        assert fresh.execute(SetHiringIllWill(ill_will=True)).accepted
        session = fresh
        assert present() == {"hiring"}

    def test_session_view_and_the_builder_agree(self):
        session = played_session()
        assert session.view(Visibility.REFEREE) == build_referee_view(session)

    def test_the_groups_are_the_sessions_own_models(self):
        session = played_session()
        view = build_referee_view(session)
        assert view.mode is SessionMode.ENCOUNTER
        assert view.flags == {"secret_wiring": True}
        assert view.journal[-1].text == "The lever grinds."
        assert isinstance(view.monsters[0].current_hp, int)
        assert view.monsters[0].template.id == "goblin"
        assert view.party.members[0].id == "character-0001"
        assert view.encounter is not None and tuple(view.encounter.groups[0].monster_ids) == (view.monsters[0].id,)
        assert view.battle is None
        assert view.clock_rounds == session.clock.rounds
        assert isinstance(view.exploration.odometer_thirds, int)
        assert view.exploration.odometer_thirds == session.odometer_thirds
        assert view.exploration.provisions_day == session.party_state.provisions_day
        assert view.dungeon_state.explored == session.dungeon_state.explored
        assert view.command_log[-1].command_type == "spawn_monsters"
        assert [event.code for event in view.event_log] == [event.code for event in session.event_log]

    def test_the_view_is_a_snapshot(self):
        session = played_session()
        view = build_referee_view(session)
        rounds_before = view.clock_rounds
        session.execute(SetFlag(key="later", value=1))
        session.execute(AdvanceTime(n=1, unit=TimeUnit.TURN))
        session.party.members[0].current_hp -= 1
        session.monsters[view.monsters[0].id].current_hp = 0
        assert view.flags == {"secret_wiring": True}
        assert view.clock_rounds == rounds_before
        assert view.party.members[0].current_hp == session.party.members[0].current_hp + 1
        assert view.monsters[0].current_hp > 0

    def test_the_seed_and_the_streams_stay_out(self):
        session = played_session()
        blob = build_referee_view(session).model_dump_json()
        for key in WITHHELD:
            assert key not in blob

    def test_an_explicit_player_handle_key_stays_out_of_the_referee_view(self):
        key = bytes(range(32))
        session = played_session(key)
        blob = build_referee_view(session).model_dump_json()

        assert "player_handle_key" not in blob
        assert key.hex() not in blob

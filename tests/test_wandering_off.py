"""A level can turn its wandering-monster checks off (#494).

The OSE SRD's dungeon procedure says "Wandering monsters: The referee makes checks as applicable." and "A check is
typically rolled once every two turns in the dungeon." A level with `WanderingSpec(enabled=False)` is one where no
check applies: the session rolls nothing and emits no `WanderingCheckEvent` there, and the noise of a forced door ends
at the check interval instead of following the party to the next level.
"""

import json
from pathlib import Path

import pytest

import positions_fixtures as pf
from osrlib.core.events import Visibility
from osrlib.crawl import exploration
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EnterDungeon, ForceDoor, Rest, UseStairs
from osrlib.crawl.dungeon import (
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    LevelSpec,
    TransitionSpec,
    WanderingSpec,
)
from osrlib.crawl.events import WanderingCheckEvent
from osrlib.crawl.party import Party
from osrlib.crawl.session import WANDERING_STREAM, GameSession
from osrlib.persistence import load_game, save_game

OLD_SAVE = Path(__file__).parent / "saves" / "level_settings_2.16.0.json"
"""A save written by osrlib 2.16.0: a fighter and a thief on a one-level site at 0 in 6, just after a forced door."""

STUCK_DOOR = {"1,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec(stuck=True))}
"""A stuck door east of the entrance, so `ForceDoor` makes noise there."""


def _session(*levels: LevelSpec, seed: int = 1) -> GameSession:
    adventure = Adventure(
        name="A",
        town=TownSpec(name="T", travel_turns={"site": 1}),
        dungeons=(DungeonSpec(id="site", name="S", levels=levels),),
    )
    party = Party(members=[pf.character("Hild", "fighter"), pf.character("Tam", "thief")])
    session = GameSession.new(party, adventure, seed=seed)
    assert session.execute(EnterDungeon(dungeon_id="site")).accepted
    return session


def _off_level(**fields) -> LevelSpec:
    return LevelSpec(
        number=1,
        width=2,
        height=1,
        entrance=(0, 0),
        edges=STUCK_DOOR,
        wandering=WanderingSpec(enabled=False, **fields),
    )


def _checks(events) -> list[WanderingCheckEvent]:
    return [event for event in events if isinstance(event, WanderingCheckEvent)]


def _wandering_state(session: GameSession) -> object:
    return session.streams.get(WANDERING_STREAM).export_state()


def _noise(session: GameSession) -> bool:
    return session.view(Visibility.REFEREE).exploration.noise_since_check


def test_the_default_runs_the_checks():
    assert WanderingSpec().enabled is True


def test_a_forced_door_on_a_level_with_checks_off_brings_no_check_and_no_draw():
    for seed in range(1, 20):
        session = _session(_off_level(chance_in_six=6), seed=seed)
        before = _wandering_state(session)
        forced = session.execute(ForceDoor(character_id=pf.named(session, "Hild"), direction=Direction.EAST))
        assert forced.accepted
        events = list(forced.events)
        for _ in range(6):
            rested = session.execute(Rest(kind="turn"))
            assert rested.accepted
            events.extend(rested.events)
        assert _checks(events) == [], "a level with checks off reports no check, even at 6 in 6 after noise"
        assert session.encounter is None
        assert _wandering_state(session) == before, "the level's checks take no draw"


def test_forcing_a_door_on_a_level_with_checks_off_makes_no_noise():
    session = _session(_off_level())
    forced = session.execute(ForceDoor(character_id=pf.named(session, "Hild"), direction=Direction.EAST))
    assert forced.accepted
    assert not _noise(session), "no check follows, so the session records no noise"


@pytest.mark.parametrize("turns_before_the_stairs", [0, 2])
def test_the_noise_of_a_forced_door_does_not_raise_the_next_levels_chance(turns_before_the_stairs):
    stairs = TransitionSpec(
        kind="stairs_down", position=(0, 0), to_dungeon_id="site", to_level_number=2, to_position=(0, 0),
        to_facing=Direction.NORTH,
    )  # fmt: skip
    upper = LevelSpec(
        number=1,
        width=2,
        height=1,
        entrance=(0, 0),
        edges=STUCK_DOOR,
        transitions=(stairs,),
        wandering=WanderingSpec(enabled=False),
    )
    lower = LevelSpec(number=2, width=1, height=1, wandering=WanderingSpec(chance_in_six=0))
    session = _session(upper, lower)
    session.execute(ForceDoor(character_id=pf.named(session, "Hild"), direction=Direction.EAST))
    for _ in range(turns_before_the_stairs):
        session.execute(Rest(kind="turn"))
    assert session.execute(UseStairs()).accepted
    events = []
    for _ in range(2):
        events.extend(session.execute(Rest(kind="turn")).events)
    assert [(check.chance, check.roll) for check in _checks(events)] == [(0, None)]


def test_an_edited_save_with_noise_on_a_level_with_checks_off_clears_it_at_the_interval():
    document = json.loads(OLD_SAVE.read_text())
    level = document["payload"]["adventure"]["dungeons"][0]["levels"][0]
    level["wandering"]["enabled"] = False
    session = load_game(document)
    assert session.noise_since_check, "precondition: the save holds the noise of a forced door"
    events = []
    for _ in range(2):
        events.extend(session.execute(Rest(kind="turn")).events)
    assert _checks(events) == []
    assert not _noise(session)


def test_a_direct_call_reports_a_chance_of_zero_and_draws_nothing():
    session = _session(_off_level(chance_in_six=6))
    session.execute(ForceDoor(character_id=pf.named(session, "Hild"), direction=Direction.EAST))
    before = _wandering_state(session)
    events, encountered = exploration.wandering_check(session)
    assert [(check.chance, check.roll, check.encounter) for check in _checks(events)] == [(0, None, False)]
    assert len(events) == 1
    assert not encountered
    assert _wandering_state(session) == before
    assert not session.noise_since_check


def test_the_player_view_does_not_show_the_setting():
    session = _session(_off_level())
    text = session.view(Visibility.PLAYER).model_dump_json()
    assert '"enabled"' not in text


def test_a_level_written_without_the_field_runs_its_checks():
    document = json.loads(LevelSpec(number=1, width=1, height=1, entrance=(0, 0)).model_dump_json())
    del document["wandering"]["enabled"]
    assert LevelSpec.model_validate(document).wandering.enabled


def test_checks_on_a_level_with_the_field_set_true_match_the_default():
    def play(wandering: WanderingSpec) -> dict:
        session = _session(
            LevelSpec(number=1, width=2, height=1, entrance=(0, 0), edges=STUCK_DOOR, wandering=wandering)
        )
        session.execute(ForceDoor(character_id=pf.named(session, "Hild"), direction=Direction.EAST))
        for _ in range(6):
            session.execute(Rest(kind="turn"))
        document = save_game(session)
        document["payload"].pop("adventure")
        return document

    assert play(WanderingSpec()) == play(WanderingSpec(enabled=True))


def test_a_2_16_0_save_loads_with_checks_on_and_its_noise_counts():
    document = json.loads(OLD_SAVE.read_text())
    assert document["engine_version"] == "2.16.0"
    session = load_game(document)
    assert session.adventure.dungeon("site").level(1).wandering.enabled
    assert session.noise_since_check
    events = []
    for _ in range(2):
        events.extend(session.execute(Rest(kind="turn")).events)
    assert [check.chance for check in _checks(events)] == [1], "the 2.16.0 rule: noise raises 0 in 6 to 1 in 6"

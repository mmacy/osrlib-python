"""The referee's "carrying treasure" judgment as a command (issue 506).

Under basic encumbrance the OSE SRD sets the movement rate from the armour worn "and whether they are carrying a
significant amount of treasure (as judged by the referee)". The session had no command that set
`Character.carrying_treasure`, so a running game never used the "Carrying Treasure" column. `SetCarryingTreasure`
records the judgment.
"""

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core.character import party_to_document
from osrlib.core.events import Visibility
from osrlib.core.items import Coins
from osrlib.core.ruleset import EncumbranceMode, Ruleset
from osrlib.crawl.commands import (
    EnterDungeon,
    EquipItem,
    GrantCoins,
    GrantItem,
    MoveParty,
    SetCarryingTreasure,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.events import CarryingTreasureSetEvent
from osrlib.crawl.session import GameSession, SessionMode
from osrlib.crawl.views import MemberView, PlayerView
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game
from test_battle import battle_session
from test_terminal_modes import trap_wipe_session

FIGHTER, THIEF = "character-0001", "character-0002"
ROSTER = (("Brakk", "fighter"), ("Sable", "thief"))


def _session(ruleset: Ruleset | None = None) -> GameSession:
    session = GameSession.new(
        build_party(ROSTER), build_adventure(wandering_chance=0), seed=5, ruleset=ruleset or Ruleset()
    )
    _accept(session, GrantItem(character_id=THIEF, item_id="leather"))
    _accept(session, EquipItem(character_id=THIEF, item_id="leather"))
    return session


def _accept(session: GameSession, command):
    result = session.execute(command)
    assert result.accepted, result.rejections
    return result


def _member(session: GameSession, character_id: str) -> MemberView:
    view = session.view(Visibility.PLAYER)
    assert isinstance(view, PlayerView)
    return next(member for member in view.party if member.id == character_id)


def test_the_referees_judgment_slows_the_thief_under_basic_encumbrance():
    """The reproduction from issue 506: treasure slowed nobody until the load passed the maximum."""
    session = _session()
    _accept(session, EnterDungeon(dungeon_id="delve"))
    _accept(session, GrantCoins(character_id=THIEF, coins=Coins(gp=1400)))
    assert _member(session, THIEF).movement_rate_feet == 90

    result = _accept(session, SetCarryingTreasure(character_id=THIEF, carrying=True))

    (event,) = result.events
    assert isinstance(event, CarryingTreasureSetEvent)
    assert (event.character_id, event.carrying, event.visibility) == (THIEF, True, Visibility.PLAYER)
    assert format_message(event) == f"{THIEF} is now carrying a significant amount of treasure."
    thief = _member(session, THIEF)
    assert thief.movement_rate_feet == 60  # light armour, carrying treasure
    assert thief.encumbrance.carrying_treasure is True
    _accept(session, MoveParty(direction=Direction.EAST))

    cleared = _accept(session, SetCarryingTreasure(character_id=THIEF, carrying=False))

    assert format_message(cleared.events[0]) == f"{THIEF} is no longer carrying a significant amount of treasure."
    assert _member(session, THIEF).movement_rate_feet == 90


def test_the_judgment_does_not_lift_the_maximum_load():
    session = _session()
    _accept(session, GrantCoins(character_id=THIEF, coins=Coins(gp=1800)))

    _accept(session, SetCarryingTreasure(character_id=THIEF, carrying=False))

    assert _member(session, THIEF).movement_rate_feet == 0


def test_setting_the_judgment_it_already_has_is_accepted_and_reports_nothing():
    session = _session()

    result = _accept(session, SetCarryingTreasure(character_id=THIEF, carrying=False))

    assert result.events == ()
    assert session.command_log[-1] == SetCarryingTreasure(character_id=THIEF, carrying=False)


@pytest.mark.parametrize("mode", [EncumbranceMode.DETAILED, EncumbranceMode.NONE])
def test_the_judgment_is_recorded_and_has_no_effect_outside_basic_encumbrance(mode):
    session = _session(Ruleset(encumbrance=mode))
    rate = _member(session, THIEF).movement_rate_feet

    result = _accept(session, SetCarryingTreasure(character_id=THIEF, carrying=True))

    assert len(result.events) == 1
    assert _member(session, THIEF).encumbrance.carrying_treasure is True
    assert _member(session, THIEF).movement_rate_feet == rate


def test_an_unknown_member_is_refused_and_nothing_changes():
    session = _session()
    before = save_game(session)

    result = session.execute(SetCarryingTreasure(character_id="character-0099", carrying=True))

    assert not result.accepted
    assert [(r.code, dict(r.params)) for r in result.rejections] == [
        ("session.command.unknown_member", {"character": "character-0099"})
    ]
    assert save_game(session) == before


def test_the_command_is_legal_in_every_mode_but_returning():
    assert SetCarryingTreasure.allowed_modes == frozenset(SessionMode) - {SessionMode.RETURNING}


def test_the_judgment_is_accepted_in_a_battle():
    session = battle_session()
    assert session.mode is SessionMode.BATTLE

    result = _accept(session, SetCarryingTreasure(character_id=THIEF, carrying=True))

    assert [event.carrying for event in result.events] == [True]
    assert session.member(THIEF).carrying_treasure is True
    assert session.mode is SessionMode.BATTLE


def test_the_judgment_is_accepted_after_the_game_is_over():
    session, _ = trap_wipe_session()
    assert session.mode is SessionMode.GAME_OVER

    result = _accept(session, SetCarryingTreasure(character_id=THIEF, carrying=True))

    assert [event.carrying for event in result.events] == [True]
    assert _member(session, THIEF).encumbrance.carrying_treasure is True
    assert session.mode is SessionMode.GAME_OVER


def test_the_judgment_survives_a_save_and_a_replay():
    party = build_party(ROSTER)
    document = party_to_document(party.members)
    session = GameSession.new(party, build_adventure(wandering_chance=0), seed=5)
    _accept(session, GrantItem(character_id=THIEF, item_id="leather"))
    _accept(session, EquipItem(character_id=THIEF, item_id="leather"))
    _accept(session, SetCarryingTreasure(character_id=THIEF, carrying=True))

    restored = load_game(save_game(session))
    replayed = replay_game(5, document, session.adventure, session.ruleset, session.command_log)

    for game in (restored, replayed):
        assert _member(game, THIEF).encumbrance.carrying_treasure is True
        assert _member(game, THIEF).movement_rate_feet == 60

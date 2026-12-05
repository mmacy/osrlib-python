"""Who reads the module text in play: the player view shows the player text of each place the party has reached, and
no referee text ever reaches a player.

The player view shows a level's `name` and `description` for every level on the party's map, and a dungeon's
`description` for every dungeon the party has entered. The referee-only fields, every `referee_notes`, the
adventure's `referee_sections`, and its `roster`, are in the adventure document alone, which the referee view
includes. osrlib reads none of the text, so these tests are guards: they fail if a later change shows referee text to
the players, or stops showing the player text.
"""

import json

from crawl_fixtures import build_party
from module_text_fixtures import (
    CELLAR_DESCRIPTION,
    CELLAR_NAME,
    CORRIDOR_DESCRIPTION,
    CORRIDOR_NAME,
    CRYPT_DESCRIPTION,
    REFEREE_MARKERS,
    TOWER_DESCRIPTION,
    build_module_text_adventure,
)
from osrlib.core.events import Visibility
from osrlib.crawl.commands import EnterDungeon, MoveParty, Search, UseStairs
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.session import GameSession
from osrlib.crawl.views import PlayerView
from osrlib.persistence import load_game, save_game


def new_session() -> GameSession:
    return GameSession.new(build_party(), build_module_text_adventure(), seed=7)


def assert_no_referee_text_reaches_a_player(session: GameSession, views: list[PlayerView]) -> None:
    """No referee marker is in any player view built so far or in any event the session has emitted."""
    texts = [view.model_dump_json() for view in views]
    texts.append(session.view(Visibility.PLAYER).model_dump_json())
    texts.extend(event.model_dump_json() for event in session.event_log)
    for marker in REFEREE_MARKERS:
        for text in texts:
            assert marker not in text, marker


def assert_the_referee_reads_every_marker(session: GameSession) -> None:
    referee = session.view(Visibility.REFEREE)
    adventure_json = referee.adventure.model_dump_json()
    for marker in REFEREE_MARKERS:
        assert marker in adventure_json, marker


def level_texts(view: PlayerView) -> dict[tuple[str, int], tuple[str, str]]:
    return {(level.dungeon_id, level.level_number): (level.name, level.description) for level in view.explored}


def dungeon_texts(view: PlayerView) -> dict[str, str]:
    return {dungeon.id: dungeon.description for dungeon in view.dungeons}


class TestRefereeTextNeverReachesAPlayer:
    def test_a_short_session_shows_no_referee_text(self):
        session = new_session()
        views = [session.view(Visibility.PLAYER)]

        assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
        views.append(session.view(Visibility.PLAYER))
        for _ in range(3):  # into the vault, onto the stairs
            assert session.execute(MoveParty(direction=Direction.EAST)).accepted
            views.append(session.view(Visibility.PLAYER))
        assert any(area.id == "vault" for level in views[-1].explored for area in level.areas)

        searched = session.execute(Search(character_id="character-0001", kind="room_traps"))
        views.append(session.view(Visibility.PLAYER))
        for rejection in searched.rejections:
            for marker in REFEREE_MARKERS:
                assert marker not in rejection.model_dump_json(), marker

        assert session.execute(UseStairs()).accepted
        views.append(session.view(Visibility.PLAYER))
        refused = session.execute(MoveParty(direction=Direction.EAST))
        assert not refused.accepted
        for rejection in refused.rejections:
            for marker in REFEREE_MARKERS:
                assert marker not in rejection.model_dump_json(), marker

        assert_no_referee_text_reaches_a_player(session, views)
        assert_the_referee_reads_every_marker(session)

    def test_a_loaded_save_shows_no_referee_text(self):
        session = new_session()
        assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert_no_referee_text_reaches_a_player(restored, [])
        assert_the_referee_reads_every_marker(restored)


class TestPlayerTextOfPlacesReached:
    def test_in_town_the_view_shows_no_level_or_dungeon(self):
        view = new_session().view(Visibility.PLAYER)
        assert view.explored == ()
        assert view.dungeons == ()
        for text in (CORRIDOR_NAME, CORRIDOR_DESCRIPTION, CRYPT_DESCRIPTION, TOWER_DESCRIPTION):
            assert text not in view.model_dump_json()

    def test_the_view_shows_the_level_and_dungeon_the_party_has_reached(self):
        session = new_session()
        assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
        view = session.view(Visibility.PLAYER)

        assert level_texts(view) == {("crypt", 1): (CORRIDOR_NAME, CORRIDOR_DESCRIPTION)}
        assert dungeon_texts(view) == {"crypt": CRYPT_DESCRIPTION}
        dumped = view.model_dump_json()
        assert CELLAR_NAME not in dumped
        assert CELLAR_DESCRIPTION not in dumped
        assert TOWER_DESCRIPTION not in dumped

    def test_a_level_appears_with_its_text_once_the_party_reaches_it(self):
        session = new_session()
        assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
        for _ in range(3):
            assert session.execute(MoveParty(direction=Direction.EAST)).accepted
        assert ("crypt", 2) not in level_texts(session.view(Visibility.PLAYER))

        assert session.execute(UseStairs()).accepted
        view = session.view(Visibility.PLAYER)
        assert level_texts(view) == {
            ("crypt", 1): (CORRIDOR_NAME, CORRIDOR_DESCRIPTION),
            ("crypt", 2): (CELLAR_NAME, CELLAR_DESCRIPTION),
        }
        assert dungeon_texts(view) == {"crypt": CRYPT_DESCRIPTION}

    def test_a_level_without_text_shows_empty_strings(self):
        session = new_session()
        assert session.execute(EnterDungeon(dungeon_id="tower")).accepted
        view = session.view(Visibility.PLAYER)
        assert level_texts(view) == {("tower", 1): ("", "")}
        assert dungeon_texts(view) == {"tower": TOWER_DESCRIPTION}

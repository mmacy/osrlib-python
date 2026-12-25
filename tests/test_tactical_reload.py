"""A save taken in the middle of a tactical round loads after the round's declarations lost what they named.

A member declares a spell, a scroll read, a slow weapon, or a gaze guard when the round opens, and the turns that
follow can take what the declaration names before the member's own turn: a death that destroys equipment destroys
the scroll or moves it to a drop pile, and a referee's `RemoveItem` takes it from a living member. The round plays on,
because the read refuses at the member's turn, and a save taken there loads and plays the rest of the round to the
same events as the session that was never saved. Each test checks that against the session that was never saved.
"""

import json

import pytest

from osrlib.core.events import Visibility
from osrlib.core.items import MagicItemInstance
from osrlib.crawl.commands import (
    DamageMember,
    DeclareTacticalRound,
    EndTacticalTurn,
    GrantItem,
    RemoveItem,
    SetMemberCondition,
    TacticalAction,
    TacticalDeclaration,
    TakeTacticalAction,
)
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game, session_state
from test_crawl_properties import FUZZ_RULESETS, tactical_battle_session
from test_tactical_battle import ALL_RULESETS, FIGHTER, INDIVIDUAL, MAGIC_USER, RULESET_IDS, THIEF, monster_ids
from test_tactical_magic import magic_session

SCROLL = "magic-item-9002"
"""The magic-user's scroll of *sleep*."""


def reloaded(session):
    """The session as `load_game` restores it from the session's own save."""
    restored = load_game(json.loads(json.dumps(save_game(session))))
    assert session_state(restored) == session_state(session)
    return restored


def play_out(session) -> list:
    """Play the open round to its end, and return what each command did.

    The magic-user tries the declared read once on their turn, and every member then ends their turn. Each entry is
    the command's rejection codes and its events as JSON.
    """
    played = []
    tried = False
    for _ in range(20):
        if session.battle is None or session.battle.grid is None or session.battle.grid.round is None:
            return played
        acting = session.view(Visibility.PLAYER).encounter.tactical.acting
        if MAGIC_USER in acting and not tried:
            tried = True
            read = TacticalAction(
                character_id=MAGIC_USER,
                action="use_item",
                item_id=SCROLL,
                spell_id="sleep",
                spell_mode="hd_budget",
                targets=(monster_ids(session)[0],),
            )
            command = TakeTacticalAction(action=read)
        else:
            command = EndTacticalTurn(character_id=acting[0])
        result = session.execute(command)
        played.append(
            ([rejection.code for rejection in result.rejections], [event.model_dump_json() for event in result.events])
        )
    raise AssertionError("the round never ended")


def plays_on_after_a_load(session) -> list:
    """Load the session's save, and check that it plays the rest of the round as the session does."""
    restored = reloaded(session)
    expected = play_out(session)
    assert play_out(restored) == expected
    assert session_state(restored) == session_state(session)
    return expected


def scroll_session(ruleset, seed: int):
    """A tactical battle in which the magic-user carries an identified scroll of *sleep*."""
    session = magic_session(ruleset, seed=seed)
    session.member(MAGIC_USER).inventory.items.append(
        MagicItemInstance(
            instance_id=SCROLL,
            template_id="spell_scroll_1",
            identified=True,
            state={"spell_list": "magic_user", "spells": ("sleep",)},
        )
    )
    return session


def declare(session, member_id: str, **fields) -> None:
    result = session.execute(
        DeclareTacticalRound(declarations=(TacticalDeclaration(character_id=member_id, **fields),))
    )
    assert result.accepted, result.rejections


def test_a_scroll_reader_slain_by_a_breath_before_their_turn_leaves_a_save_that_loads():
    """The fuzz's falsifying example: under individual initiative a white dragon's breath kills the magic-user, whose
    scroll saves and goes to the drop pile, before the magic-user's turn. The save loaded with `not_a_scroll` before.
    """
    session = tactical_battle_session(67, FUZZ_RULESETS[3], True, False, False, foes="white_dragon")
    result = session.execute(
        DeclareTacticalRound(declarations=(TacticalDeclaration(character_id="character-0004", item_id=SCROLL),))
    )
    assert result.accepted, result.rejections
    round_ = session.battle.grid.round
    assert "character-0004" not in round_.finished
    assert session.member("character-0004").inventory.magic_item(SCROLL) is None
    plays_on_after_a_load(session)


@pytest.mark.parametrize("destructive", [True, False], ids=["destroying", "sparing"])
def test_a_scroll_reader_killed_before_their_turn_leaves_a_save_that_loads(destructive):
    session = scroll_session(INDIVIDUAL, seed=7)
    declare(session, MAGIC_USER, item_id=SCROLL)
    assert MAGIC_USER not in session.view(Visibility.PLAYER).encounter.tactical.acting
    assert session.execute(DamageMember(character_id=MAGIC_USER, amount=99, destructive=destructive)).accepted
    assert MAGIC_USER not in session.battle.grid.round.finished
    assert (session.member(MAGIC_USER).inventory.magic_item(SCROLL) is None) is destructive
    plays_on_after_a_load(session)


@pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
def test_a_save_after_a_referee_takes_a_declared_scroll_loads_and_the_read_refuses(ruleset):
    session = scroll_session(ruleset, seed=5)
    declare(session, MAGIC_USER, item_id=SCROLL)
    assert session.execute(RemoveItem(character_id=MAGIC_USER, item_id=SCROLL)).accepted
    played = plays_on_after_a_load(session)
    assert ["battle.declaration.item_unusable"] in [codes for codes, _ in played]


@pytest.mark.parametrize(
    ("member_id", "fields", "command"),
    [
        (MAGIC_USER, {"spell_id": "sleep"}, DamageMember(character_id=MAGIC_USER, amount=99, destructive=True)),
        (MAGIC_USER, {"spell_id": "sleep"}, SetMemberCondition(character_id=MAGIC_USER, condition="petrified")),
        (MAGIC_USER, {"item_id": SCROLL}, SetMemberCondition(character_id=MAGIC_USER, condition="asleep")),
        (THIEF, {"gaze_defense": "avert_eyes"}, DamageMember(character_id=THIEF, amount=99, destructive=True)),
        (THIEF, {"gaze_defense": "mirror"}, RemoveItem(character_id=THIEF, item_id="mirror")),
        (THIEF, {"gaze_defense": "mirror"}, DamageMember(character_id=THIEF, amount=99, destructive=True)),
        (FIGHTER, {"weapon_id": "sword"}, RemoveItem(character_id=FIGHTER, item_id="sword")),
        (FIGHTER, {"weapon_id": "sword"}, DamageMember(character_id=FIGHTER, amount=99, destructive=True)),
    ],
    ids=[
        "spell-destroying-death",
        "spell-petrified",
        "scroll-asleep",
        "avert-eyes-destroying-death",
        "mirror-taken",
        "mirror-destroying-death",
        "slow-weapon-taken",
        "slow-weapon-destroying-death",
    ],
)
def test_a_save_after_a_declaration_loses_what_it_named_loads(member_id, fields, command):
    """Under individual initiative the member's turn comes after the change, and the save between them loads."""
    session = scroll_session(INDIVIDUAL, seed=7)
    assert session.execute(GrantItem(character_id=THIEF, item_id="mirror")).accepted
    declare(session, member_id, **fields)
    assert member_id not in session.view(Visibility.PLAYER).encounter.tactical.acting
    assert session.execute(command).accepted
    assert member_id not in session.battle.grid.round.finished
    plays_on_after_a_load(session)


def test_a_save_whose_declared_scroll_is_a_carried_wand_is_refused():
    session = scroll_session(INDIVIDUAL, seed=7)
    session.member(MAGIC_USER).inventory.items.append(
        MagicItemInstance(instance_id="magic-item-9003", template_id="wand_of_cold", identified=True)
    )
    declare(session, MAGIC_USER, item_id=SCROLL)
    document = json.loads(json.dumps(save_game(session)))
    document["payload"]["run"]["battle"]["grid"]["round"]["declarations"][MAGIC_USER]["item_id"] = "magic-item-9003"
    with pytest.raises(ContentValidationError, match="not_a_scroll"):
        load_game(document)

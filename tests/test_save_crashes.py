"""A save that no session could have written is refused when it loads, where it used to load and then crash.

A server that keeps saves for its players can be sent one that was made by hand. Each save here loaded in osrlib 2.37.0.
Then a view, or the next commands, raised an undocumented exception or never came back.
"""

import copy
import functools

import pytest

from crawl_fixtures import build_party
from osrlib.core.items import Coins
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    AddMember,
    EngageBattle,
    EnterDungeon,
    MoveParty,
    ResolveBattleRound,
    SpawnMonsters,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    AreaTreasureSpec,
    Direction,
    DungeonSpec,
    Edge,
    EdgeKind,
    GeneratedCache,
    LevelSpec,
    TrapEffect,
    TrapSpec,
    edge_key,
)
from osrlib.crawl.session import GameSession
from osrlib.errors import ContentValidationError
from osrlib.persistence import _MOST_IDS, load_game, save_game

HUGE = 10**4300 - 1
"""The largest number JSON text can hold for Python. One more has too many digits for Python to write as text."""


def _keep() -> Adventure:
    trap = TrapSpec(kind="room", trigger="enter", effect=TrapEffect(damage_dice="1d4"))
    level = LevelSpec(
        number=1,
        width=8,
        height=1,
        entrance=(0, 0),
        edges={edge_key((x, 0), Direction.EAST): Edge(kind=EdgeKind.OPEN) for x in range(7)},
        areas=(
            AreaSpec(id="hall", cells=((0, 0),), trap=trap),
            AreaSpec(id="vault", cells=((1, 0),), treasure=AreaTreasureSpec(letters=("A",))),
        ),
    )
    return Adventure(name="A", town=TownSpec(name="T"), dungeons=(DungeonSpec(id="d", levels=(level,)),))


def _exploring() -> GameSession:
    session = GameSession.new(build_party(), _keep(), seed=1)
    assert session.execute(EnterDungeon(dungeon_id="d")).accepted
    return session


@functools.cache
def _saved(mode: str) -> dict:
    session = _exploring()
    if mode != "exploring":
        spawn = SpawnMonsters(
            template_id="goblin", count_fixed=2, distance_feet=30, stance="uncertain", party_aware=True
        )
        assert session.execute(spawn).accepted
        if mode == "battle" and session.mode.value == "encounter":
            assert session.execute(EngageBattle()).accepted
        assert session.mode.value == mode
    return save_game(session)


def _edited(mode: str, edit) -> dict:
    document = copy.deepcopy(_saved(mode))
    edit(document["payload"])
    return document


def _group(payload: dict) -> dict:
    return payload["encounter"]["groups"][0]


def _trap_door(ref: str):
    def edit(payload: dict) -> None:
        payload["dungeon_state"].update(
            explored={"d:1": [[0, 0]]}, found_traps=["d:1:hall"], trap_doors={"d:1:hall": [ref]}
        )

    return edit


def _count(prefix: str, count: int):
    return lambda payload: payload["allocator"]["counters"].update({prefix: count})


def _member_named_as_the_group(payload: dict) -> None:
    payload["party"]["members"][3]["id"] = _group(payload)["id"]


REFUSED = {
    # The player view raised `ValueError` for the door that the party met the trap at.
    "a trap door that is no door": ("exploring", _trap_door("d:1"), "trap_doors"),
    "a trap door on no side": ("exploring", _trap_door("d:1:0,0:up"), "trap_doors"),
    # The player view raised `ValueError` once the party went to town, and `EngageBattle` opened a second battle.
    "an encounter while exploring": ("encounter", lambda p: p.update(mode="exploring"), "has an open encounter"),
    "an encounter in town": (
        "encounter",
        lambda p: (p.update(mode="town"), p["dungeon_state"].update(location={"kind": "town"})),
        "has an open encounter",
    ),
    "a battle in an encounter": ("battle", lambda p: p.update(mode="encounter"), "has an open battle"),
    # The player view answers for each number of columns, so it never came back.
    "a party of many columns": ("exploring", lambda p: p["party"].update(columns=10**9), "party columns"),
    # The next battle round raised `ValueError` for two participants with one key.
    "two groups with one id": (
        "battle",
        lambda p: p["encounter"]["groups"].append(copy.deepcopy(_group(p))),
        "two groups with the id",
    ),
    "a monster in a group twice": (
        "battle",
        lambda p: _group(p)["monster_ids"].append(_group(p)["monster_ids"][0]),
        "which a group names already",
    ),
    "a member with a group's id": ("battle", _member_named_as_the_group, "which a party member has"),
    # `Parley` and `EndEncounter` raised `ValueError` for a stance that is no reaction result.
    "a stance that is no stance": ("encounter", lambda p: p["encounter"].update(stance="zz"), "stance"),
    "no stance": ("encounter", lambda p: p["encounter"].update(stance=None), "stance"),
    # A view, or the next save, raised `ValueError`, because Python refuses to write a number with so many digits.
    "an explored cell too far off to write": (
        "exploring",
        lambda p: p["dungeon_state"].update(explored={"d:1": [[HUGE, 0]]}),
        r"dungeon_state.explored.d:1.0.0 is a number of more than 1,000 digits",
    ),
    "a purse too full to write": (
        "exploring",
        lambda p: p["party"]["members"][0]["inventory"]["purse"].update(gp=HUGE),
        "more than 1,000 digits",
    ),
    "a number written as text": (
        "exploring",
        lambda p: p.update(treasure_snapshot_cp="9" * 4000),
        "treasure_snapshot_cp is a number of more than 1,000 digits",
    ),
    # The next member raised `ValueError`, because the number of the id has too many digits (#968).
    "a huge id counter": ("exploring", _count("character", HUGE), "allocator.counters.character is a number"),
    "an id counter past the limit": ("exploring", _count("monster", _MOST_IDS + 1), "'monster' ids is out of range"),
    "a negative id counter": ("exploring", _count("effect", -1), "'effect' ids is out of range"),
    # The next group took the id of the one in the encounter, and the battle round raised `ValueError`.
    "a group counter behind": ("encounter", _count("group", 0), "already has 'group-0001'"),
    # The next monster took the place of a living one, and the session wrote a save that it couldn't load.
    "a monster counter behind": ("encounter", _count("monster", 1), "already has 'monster-0002'"),
}


@pytest.mark.parametrize(("mode", "edit", "message"), REFUSED.values(), ids=REFUSED)
def test_a_save_that_no_session_could_have_written_is_refused(mode, edit, message):
    load_game(_saved(mode))  # The same save without the edit loads.
    with pytest.raises(ContentValidationError, match=message):
        load_game(_edited(mode, edit))


def test_a_counter_at_the_limit_still_gives_the_next_id():
    session = load_game(_edited("exploring", _count("character", _MOST_IDS)))
    member = build_party().members[0]
    assert session.execute(AddMember(character=member)).accepted
    assert session.party.members[-1].id == f"character-{_MOST_IDS + 1}"


def test_a_monster_id_with_more_digits_than_a_counter_can_have_still_loads():
    def edit(payload: dict) -> None:
        long = "monster-" + "9" * 14
        payload["monsters"][0]["id"] = long
        _group(payload)["monster_ids"][0] = long

    load_game(_edited("encounter", edit))


def test_a_group_that_joins_after_a_load_fights_under_an_id_of_its_own():
    session = load_game(_saved("battle"))
    assert session.execute(SpawnMonsters(template_id="orc", count_fixed=1, distance_feet=40)).accepted
    ids = [group.id for group in session.encounter.groups]
    assert len(set(ids)) == 2
    session.execute(ResolveBattleRound())


def test_a_new_cache_never_takes_the_place_of_one_a_caller_put_in_the_state():
    session = _exploring()
    placed = GeneratedCache(cell_ref="cell:d:1:7,0", coins=Coins(gp=5), origin="area")
    session.dungeon_state.generated_caches["cache-0001"] = placed
    session = load_game(save_game(session))
    assert session.execute(MoveParty(direction=Direction.EAST)).accepted
    caches = session.dungeon_state.generated_caches
    assert caches["cache-0001"].coins == Coins(gp=5)
    assert list(caches) == ["cache-0001", "cache-0002"]


def test_a_party_past_a_hundred_members_can_still_stand_abreast():
    """A session's own save always loads, so the limit on the columns is never below the number of members."""
    session = _exploring()
    session.party.columns = 100
    assert load_game(save_game(session)).party.columns == 100


def test_a_message_about_each_monster_of_a_group_cuts_the_groups_long_id():
    def edit(payload: dict) -> None:
        _group(payload).update(id="g" * 50_000, monster_ids=[f"monster-{index}" for index in range(9000, 9900)])

    with pytest.raises(ContentValidationError, match="which is no monster or NPC in the save") as caught:
        load_game(_edited("encounter", edit))
    assert len(str(caught.value)) < 400 * 900

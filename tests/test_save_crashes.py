"""A save that no session could have written is refused when it loads, where it used to load and then crash.

A server that keeps saves for its players can be sent one that was made by hand. Each save here loaded in osrlib 2.37.0.
Then a view, or the next commands, raised an undocumented exception or never came back.
"""

import copy
import functools

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_party
from osrlib.core.effects import EffectDefinition
from osrlib.core.items import Coins, ItemInstance
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.battle import _npc_missiles
from osrlib.crawl.commands import (
    AddMember,
    DropItems,
    EngageBattle,
    EnterDungeon,
    MoveParty,
    ResolveBattleRound,
    SpawnMonsters,
    TakeTreasure,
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
from osrlib.crawl.events import ItemsLeftBehindEvent
from osrlib.crawl.session import GameSession
from osrlib.data import load_equipment, load_spells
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
    return payload["run"]["encounter"]["groups"][0]


def _trap_door(ref: str):
    def edit(payload: dict) -> None:
        payload["adventure_state"]["dungeon"].update(
            explored={"d:1": [[0, 0]]}, found_traps=["d:1:hall"], trap_doors={"d:1:hall": [ref]}
        )

    return edit


def _count(prefix: str, count: int):
    return lambda payload: payload["party_state"]["allocator"]["counters"].update({prefix: count})


def _member_named_as_the_group(payload: dict) -> None:
    _group(payload)["id"] = payload["party_state"]["party"]["members"][3]["id"]


REFUSED = {
    # The player view raised `ValueError` for the door that the party met the trap at.
    "a trap door that is no door": ("exploring", _trap_door("d:1"), "trap_doors"),
    "a trap door on no side": ("exploring", _trap_door("d:1:0,0:up"), "trap_doors"),
    # The player view raised `ValueError` once the party went to town, and `EngageBattle` opened a second battle.
    "an encounter while exploring": ("encounter", lambda p: p["run"].update(mode="exploring"), "has an open encounter"),
    "an encounter in town": (
        "encounter",
        lambda p: (p["run"].update(mode="town"), p["adventure_state"]["dungeon"].update(location={"kind": "town"})),
        "has an open encounter",
    ),
    "a battle in an encounter": ("battle", lambda p: p["run"].update(mode="encounter"), "has an open battle"),
    # The player view answers for each number of columns, so it never came back.
    "a party of many columns": (
        "exploring",
        lambda p: p["party_state"]["party"].update(columns=10**9),
        "party columns",
    ),
    # The next battle round raised `ValueError` for two participants with one key.
    "two groups with one id": (
        "battle",
        lambda p: p["run"]["encounter"]["groups"].append(copy.deepcopy(_group(p))),
        "two groups with the id",
    ),
    "a monster in a group twice": (
        "battle",
        lambda p: _group(p)["monster_ids"].append(_group(p)["monster_ids"][0]),
        "which a group names already",
    ),
    "a member with a group's id": ("battle", _member_named_as_the_group, "which a party member has"),
    # `Parley` and `EndEncounter` raised `ValueError` for a stance that is no reaction result.
    "a stance that is no stance": ("encounter", lambda p: p["run"]["encounter"].update(stance="zz"), "stance"),
    "no stance": ("encounter", lambda p: p["run"]["encounter"].update(stance=None), "stance"),
    # A view, or the next save, raised `ValueError`, because Python refuses to write a number with so many digits.
    "an explored cell too far off to write": (
        "exploring",
        lambda p: p["adventure_state"]["dungeon"].update(explored={"d:1": [[HUGE, 0]]}),
        r"adventure_state.dungeon.explored.d:1.0.0 is a number of more than 1,000 digits",
    ),
    "a purse too full to write": (
        "exploring",
        lambda p: p["party_state"]["party"]["members"][0]["inventory"]["purse"].update(gp=HUGE),
        "more than 1,000 digits",
    ),
    # An event lists an id for each item of a stack, so a dropped stack used all the memory there is.
    "a stack of a trillion": (
        "exploring",
        lambda p: p["adventure_state"]["dungeon"].update(
            piles={"cell:d:1:0,0": {"items": [{"item_id": "torch", "quantity": 10**12}]}}
        ),
        "its stacks hold more than 1,000,000 items, counting adventure_state.dungeon.piles.cell:d:1:0,0.items.0",
    ),
    "a number written as text": (
        "exploring",
        lambda p: p["party_state"]["expedition"].update(treasure_snapshot_cp="9" * 4000),
        "treasure_snapshot_cp is a number of more than 1,000 digits",
    ),
    # A battle raised `ValueError`, because a combatant needs an id.
    "a monster with an empty id": (
        "encounter",
        lambda p: p["adventure_state"]["monsters"]["monster-0001"].update(id=""),
        "a monster in the save",
    ),
    "a member with an empty id": (
        "exploring",
        lambda p: p["party_state"]["party"]["members"][0].update(id=""),
        "has no id",
    ),
    "a group with an empty id": ("encounter", lambda p: _group(p).update(id=""), "an encounter group has an empty id"),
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
        monsters = payload["adventure_state"]["monsters"]
        monsters[long] = monsters.pop(_group(payload)["monster_ids"][0])
        monsters[long]["id"] = long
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


def test_a_party_of_100_columns_loads_and_one_of_101_is_refused():
    saved = _saved("exploring")
    saved["payload"]["party_state"]["party"]["columns"] = 100
    assert load_game(saved).party.columns == 100
    saved["payload"]["party_state"]["party"]["columns"] = 101
    with pytest.raises(ContentValidationError, match="party columns"):
        load_game(saved)


def test_a_message_about_each_monster_of_a_group_cuts_the_groups_long_id():
    def edit(payload: dict) -> None:
        _group(payload).update(id="g" * 50_000, monster_ids=[f"monster-{index}" for index in range(9000, 9900)])

    with pytest.raises(ContentValidationError, match="which is no monster or NPC in the save") as caught:
        load_game(_edited("encounter", edit))
    assert len(str(caught.value)) < 400 * 900


def test_an_item_that_nothing_defines_stays_in_the_pile():
    """A save from before 3.0 can have such a pile, because a pile kept no definition of what a character brought."""
    party = build_party()
    letter = load_equipment().get("torch").model_copy(update={"id": "reeves_letter", "name": "Letter"})
    leader = party.members[0]
    leader.inventory.items[:] = [
        ItemInstance(template=letter, quantity=1),
        ItemInstance(template=load_equipment().get("rope"), quantity=1),
    ]
    session = GameSession.new(party, _keep(), seed=1)
    assert session.execute(EnterDungeon(dungeon_id="d")).accepted
    assert leader.id is not None
    assert session.execute(DropItems(character_id=leader.id, item_ids=("reeves_letter", "rope"))).accepted
    document = save_game(session)
    assert [item["id"] for item in document["payload"]["adventure_state"].pop("items")] == ["reeves_letter"]
    session = load_game(document)
    events = session.execute(TakeTreasure(feature_id="pile")).events
    (left,) = [event for event in events if isinstance(event, ItemsLeftBehindEvent)]
    assert left.item_ids == ("reeves_letter",)
    (pile,) = session.dungeon_state.piles.values()
    assert [(entry.item_id, entry.quantity) for entry in pile.items] == [("reeves_letter", 1)]
    assert session.view("player")


def test_a_creature_attacks_at_most_a_hundred_times_a_round():
    """Each attack is resolved on its own, so a battle round with a trillion of them never ended."""
    assert EffectDefinition(kind="haste", params={"attacks_multiplier": 100})
    with pytest.raises(ValidationError, match="attacks_multiplier param can't be above 100"):
        EffectDefinition(kind="haste", params={"attacks_multiplier": 10**12})


def test_an_npcs_cast_lists_at_most_a_hundred_targets():
    """The cast names the target once for each missile, so a bundled spell's count used all the memory there is."""
    mode = load_spells().get("magic_missile").modes[0]
    assert [_npc_missiles(mode, level) for level in (1, 6, 36)] == [1, 3, 15]
    assert mode.effect is not None
    storm = mode.effect.model_copy(update={"params": {**mode.effect.params, "missiles_base": 10**20}})
    assert _npc_missiles(mode.model_copy(update={"effect": storm}), 1) == 100

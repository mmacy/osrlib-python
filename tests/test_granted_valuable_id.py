"""A `GrantValuable` can give its piece an authored id (#811)."""

import pytest

from crawl_fixtures import build_party
from osrlib.core.events import Visibility
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import EnterDungeon, GrantValuable, RemoveItem, SetFlag
from osrlib.crawl.dungeon import DungeonSpec, FeatureSpec, LevelSpec, ValuableSpec
from osrlib.crawl.gates import HasItemCondition
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import (
    CARRIER_SELECTOR,
    DungeonEnteredPattern,
    FlagSetPattern,
    ItemAcquiredPattern,
    TriggerSpec,
)
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game

SIGNET = GrantValuable(character_id="@first", kind="jewellery", name="Signet ring", value_gp=50, id="signet")


def adventure(*triggers: TriggerSpec, features: tuple[FeatureSpec, ...] = ()) -> Adventure:
    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), features=features)
    return Adventure(
        name="A", town=TownSpec(name="T"), dungeons=(DungeonSpec(id="d", levels=(level,)),), triggers=triggers
    )


def entered(trigger_id: str, *consequences) -> TriggerSpec:
    return TriggerSpec(id=trigger_id, when=DungeonEnteredPattern(dungeon_id="d"), consequences=consequences)


def play(*triggers: TriggerSpec) -> GameSession:
    document = adventure(*triggers)
    validate_adventure(document, load_monsters(), load_equipment())
    session = GameSession.new(build_party(), document, seed=5)
    session.register_listener(Interpreter(session))
    assert session.execute(EnterDungeon(dungeon_id="d")).accepted
    return session


def test_a_granted_piece_can_be_matched_and_tested_for():
    session = play(
        entered("reward", SIGNET),
        TriggerSpec(
            id="seen",
            when=ItemAcquiredPattern(item_id="signet"),
            conditions=(HasItemCondition(item_id="signet"),),
            consequences=(SetFlag(key="seen", value=True),),
        ),
    )
    assert [piece.authored_id for piece in session.party.members[0].inventory.valuables] == ["signet"]
    assert session.flags.get("seen") is True
    assert "signet" in session.valuable_ids
    view = session.view(Visibility.PLAYER)
    assert [piece["authored_id"] for piece in view.party[0].inventory["valuables"]] == ["signet"]
    assert session_pieces(load_game(save_game(session))) == ["signet"]


def session_pieces(session: GameSession) -> list[str]:
    return [piece.authored_id for member in session.party.members for piece in member.inventory.valuables]


def test_a_removal_takes_a_granted_piece_from_its_carrier():
    session = play(
        entered("reward", SIGNET, SetFlag(key="given", value=True)),
        TriggerSpec(
            id="taken",
            when=FlagSetPattern(key="given"),
            consequences=(RemoveItem(character_id=CARRIER_SELECTOR, item_id="signet"),),
        ),
    )
    assert session_pieces(session) == []


def test_party_gives_each_member_a_piece_with_the_id_and_a_removal_takes_one():
    grant = SIGNET.model_copy(update={"character_id": "@party"})
    session = play(entered("reward", grant, RemoveItem(character_id=CARRIER_SELECTOR, item_id="signet")))
    assert session_pieces(session) == ["signet"] * (len(session.party.members) - 1)


@pytest.mark.parametrize(
    ("valuable_id", "problem"),
    [("torch", "item id in the equipment catalog"), ("valuable-0002", "form of an instance id")],
)
def test_validation_refuses_an_id_that_names_something_else(valuable_id, problem):
    grant = SIGNET.model_copy(update={"id": valuable_id})
    with pytest.raises(ContentValidationError, match=problem):
        validate_adventure(adventure(entered("reward", grant)), load_monsters(), load_equipment())


@pytest.mark.parametrize(
    "triggers",
    [(entered("one", SIGNET), entered("two", SIGNET)), (entered("one", SIGNET, SIGNET),)],
)
def test_validation_refuses_two_grants_of_one_id(triggers):
    with pytest.raises(ContentValidationError, match="not unique"):
        validate_adventure(adventure(*triggers), load_monsters(), load_equipment())


def test_validation_refuses_a_grant_with_a_placed_valuables_id():
    cache = FeatureSpec(
        id="chest",
        kind="treasure_cache",
        cell=(0, 0),
        valuables=(ValuableSpec(id="signet", kind="gem", name="Stone", value_gp=10),),
    )
    with pytest.raises(ContentValidationError, match="not unique"):
        validate_adventure(adventure(entered("one", SIGNET), features=(cache,)), load_monsters(), load_equipment())


@pytest.mark.parametrize(
    ("valuable_id", "reason"),
    [("torch", "item_id"), ("ring_of_protection", "item_id"), ("magic-item-0001", "instance_id")],
)
def test_the_session_refuses_a_command_id_that_names_something_else(valuable_id, reason):
    session = GameSession.new(build_party(), adventure(), seed=5)
    command = GrantValuable(character_id="character-0001", kind="gem", id=valuable_id)
    before = save_game(session)["payload"]["rng"] if "rng" in save_game(session)["payload"] else None
    result = session.execute(command)
    assert [(item.code, item.params["reason"]) for item in result.rejections] == [
        ("session.command.valuable_id", reason)
    ]
    assert session.party.members[0].inventory.valuables == []
    assert before is None or save_game(session)["payload"]["rng"] == before


def test_a_grant_with_no_id_serializes_as_before():
    assert "id" not in GrantValuable(character_id="@first", kind="gem").model_dump()
    assert SIGNET.model_dump()["id"] == "signet"

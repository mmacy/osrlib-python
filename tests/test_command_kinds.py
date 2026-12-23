"""Tests for the kind and the order of each command: the two class attributes a server and a client read.

The contract these tests state:

- Every command class sets `command_kind` and `command_order` itself, and the base class has no default for either, so
  no command can be added without a decision about who sends it and whom it orders.
- A referee command orders nobody, so its order is `None`. A play command's order is one of three values.
- `command_order_fields` has the paths to the fields that decide whom a command orders. Each resolves on the class, and
  the members they name are the ones `ordered_members` returns, except where the class says the session has to be read.
"""

import types
import typing

import pytest
from hypothesis import HealthCheck, given, settings
from pydantic import BaseModel

from osrlib.crawl.commands import (
    ALL_COMMAND_CLASSES,
    Command,
    CommandKind,
    CommandOrder,
    ResolveBattleRound,
    Search,
    SellTreasure,
    TakeTacticalAction,
)
from test_add_member import new_session
from test_crawl_properties import command_strategy
from test_member_control import with_member_ids

WITH_A_FIELD = [cls for cls in ALL_COMMAND_CLASSES if cls.command_order_fields]


def resolves(model: type[BaseModel], path: str) -> bool:
    """Whether one path of `command_order_fields` leads to an id, or a list of ids, on the model's own fields."""
    kind: object = model
    for step in path.split("."):
        name = step.removesuffix("[]")
        if not (isinstance(kind, type) and issubclass(kind, BaseModel) and name in kind.model_fields):
            return False
        kind = kind.model_fields[name].annotation
        if typing.get_origin(kind) in (types.UnionType, typing.Union):
            (kind,) = [arg for arg in typing.get_args(kind) if arg is not type(None)]
        if (typing.get_origin(kind) is tuple) != step.endswith("[]"):
            return False
        if step.endswith("[]"):
            kind = typing.get_args(kind)[0]
    return kind is str


def ids_at(document: dict, path: str) -> list[str]:
    """The ids at a path of a command's JSON, read as a client in another language would read them."""
    found: list = [document]
    for step in path.split("."):
        found = [value[step.removesuffix("[]")] for value in found]
        if step.endswith("[]"):
            found = [entry for entries in found for entry in entries]
    return [value for value in found if value is not None]


def named(**attributes) -> set[str]:
    """The names of the command classes whose attributes have the given values."""
    return {
        command_class.__name__
        for command_class in ALL_COMMAND_CLASSES
        if all(getattr(command_class, name, None) == value for name, value in attributes.items())
    }


class TestEveryCommandDecides:
    @pytest.mark.parametrize("name", ["command_kind", "command_order"])
    def test_the_base_class_has_no_default(self, name):
        assert not hasattr(Command, name)

    @pytest.mark.parametrize("command_class", ALL_COMMAND_CLASSES, ids=lambda cls: cls.__name__)
    def test_every_class_sets_both_itself(self, command_class):
        assert isinstance(vars(command_class).get("command_kind"), CommandKind), "set command_kind on the class"
        assert "command_order" in vars(command_class), "set command_order on the class"
        if command_class.command_kind is CommandKind.REFEREE:
            assert command_class.command_order is None
        else:
            assert isinstance(command_class.command_order, CommandOrder)

    @pytest.mark.parametrize("command_class", ALL_COMMAND_CLASSES, ids=lambda cls: cls.__name__)
    def test_none_is_a_field(self, command_class):
        class_attributes = {"command_kind", "command_order", "command_order_fields", "town_service"}
        assert all(hasattr(command_class, name) for name in class_attributes)
        assert not class_attributes & set(command_class.model_fields)
        assert not class_attributes & set(command_class.model_json_schema()["properties"])

    @pytest.mark.parametrize("command_class", ALL_COMMAND_CLASSES, ids=lambda cls: cls.__name__)
    def test_a_referee_command_s_summary_says_so(self, command_class):
        says_referee = (command_class.__doc__ or "").startswith("Referee:")
        assert says_referee == (command_class.command_kind is CommandKind.REFEREE)

    @pytest.mark.parametrize("name", sorted(named(command_order=CommandOrder.MEMBER)))
    def test_a_member_command_names_the_member_in_character_id(self, name):
        (command_class,) = [cls for cls in ALL_COMMAND_CLASSES if cls.__name__ == name]
        assert command_class.model_fields["character_id"].is_required()


class TestTheOrderField:
    """`command_order_fields` is a hint for an interface, so it has to resolve and to agree with `ordered_members`."""

    @pytest.mark.parametrize("command_class", ALL_COMMAND_CLASSES, ids=lambda cls: cls.__name__)
    def test_it_is_set_exactly_where_a_field_decides(self, command_class):
        has_field = command_class.command_order in (CommandOrder.MEMBER, CommandOrder.VARIES)
        assert bool(command_class.command_order_fields) == has_field
        assert ("command_order_fields" in vars(command_class)) == has_field

    @pytest.mark.parametrize("command_class", WITH_A_FIELD, ids=lambda cls: cls.__name__)
    def test_it_resolves_on_the_class(self, command_class):
        assert all(resolves(command_class, path) for path in command_class.command_order_fields)

    def test_a_path_that_names_no_field_doesn_t_resolve(self):
        assert not resolves(Search, "member_id")
        assert not resolves(ResolveBattleRound, "declarations.character_id")
        assert not resolves(TakeTacticalAction, "action[].character_id")

    def test_the_paths_that_aren_t_character_id(self):
        paths = {cls.__name__: cls.command_order_fields for cls in WITH_A_FIELD}
        assert {name: path for name, path in paths.items() if path != ("character_id",)} == {
            "DismissRetainer": ("member_id",),
            "PromoteRetainer": ("member_id",),
            "TakeTreasure": ("recipient_id",),
            "Evade": ("caster_id",),
            "ResolveBattleRound": ("declarations[].character_id", "declarations[].replacement_id"),
            "DeclareTacticalRound": ("declarations[].character_id",),
            "TakeTacticalAction": ("action.character_id",),
            "SellTreasure": ("item_ids[]",),
        }
        assert paths["EndTacticalTurn"] == ("character_id",)

    @pytest.mark.parametrize(
        "command_class", [cls for cls in WITH_A_FIELD if cls is not SellTreasure], ids=lambda cls: cls.__name__
    )
    def test_the_members_it_names_are_the_ones_the_session_answers_with(self, command_class):
        command = with_member_ids(command_class)
        document = command.model_dump(mode="json")
        named_ids = [name for path in command_class.command_order_fields for name in ids_at(document, path)]
        session = new_session()
        members = {member.id for member in session.party.members}
        assert session.ordered_members(command) == tuple(
            member_id for member_id in dict.fromkeys(named_ids) if member_id in members
        )


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(command=command_strategy(include_pending=True))
def test_fuzzed_commands_order_the_members_at_the_path(command):
    paths = type(command).command_order_fields
    if not paths or isinstance(command, SellTreasure):
        return
    session = new_session()
    members = {member.id for member in session.party.members}
    named_ids = dict.fromkeys(name for path in paths for name in ids_at(command.model_dump(mode="json"), path))
    assert session.ordered_members(command) == tuple(member_id for member_id in named_ids if member_id in members)

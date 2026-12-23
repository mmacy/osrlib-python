"""Tests for the kind and the order of each command: the two class attributes a server and a client read.

The contract these tests state:

- Every command class sets `command_kind` and `command_order` itself, and the base class has no default for either, so
  no command can be added without a decision about who sends it and whom it orders.
- A referee command orders nobody, so its order is `None`. A play command's order is one of three values.
"""

import pytest

from osrlib.crawl import _control
from osrlib.crawl.commands import ALL_COMMAND_CLASSES, Command, CommandKind, CommandOrder


def named(**attributes) -> set[str]:
    """The names of the command classes whose attributes have the given values."""
    return {
        command_class.__name__
        for command_class in ALL_COMMAND_CLASSES
        if all(getattr(command_class, name) == value for name, value in attributes.items())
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
    def test_neither_is_a_field(self, command_class):
        assert not {"command_kind", "command_order"} & set(command_class.model_fields)
        assert not {"command_kind", "command_order"} & set(command_class.model_json_schema()["properties"])

    @pytest.mark.parametrize("command_class", ALL_COMMAND_CLASSES, ids=lambda cls: cls.__name__)
    def test_a_referee_command_s_summary_says_so(self, command_class):
        says_referee = (command_class.__doc__ or "").startswith("Referee:")
        assert says_referee == (command_class.command_kind is CommandKind.REFEREE)

    @pytest.mark.parametrize("name", sorted(named(command_order=CommandOrder.MEMBER)))
    def test_a_member_command_names_the_member_in_character_id(self, name):
        (command_class,) = [cls for cls in ALL_COMMAND_CLASSES if cls.__name__ == name]
        assert command_class.model_fields["character_id"].is_required()


class TestTheAttributesMatchTheListsTheyReplace:
    def test_each_set_is_the_same(self):
        assert named(command_kind=CommandKind.REFEREE) == set(_control._REFEREE_COMMANDS)
        assert named(command_order=CommandOrder.PARTY) == set(_control._PARTY_COMMANDS)
        assert named(command_order=CommandOrder.MEMBER) == set(_control._MEMBER_COMMANDS)

    def test_the_counts(self):
        assert len(ALL_COMMAND_CLASSES) == 102
        assert len(named(command_kind=CommandKind.PLAY)) == 55
        assert len(named(command_kind=CommandKind.REFEREE)) == 47
        assert len(named(command_order=CommandOrder.PARTY)) == 20
        assert len(named(command_order=CommandOrder.MEMBER)) == 27
        assert len(named(command_order=CommandOrder.VARIES)) == 8

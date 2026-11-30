"""The conditions a referee sets and clears, as a client reads them before it sends a command.

`REFEREE_CONDITIONS` is the one list of the conditions `SetMemberCondition` and `ClearMemberCondition` accept: the
commands' validator reads it, their JSON Schemas list it, and `SetMemberCondition`'s summary names it (issue #632).
"""

import re

import pytest
from pydantic import TypeAdapter, ValidationError

from osrlib.core.effects import Condition
from osrlib.crawl.commands import (
    REFEREE_CONDITIONS,
    AnyCommand,
    ClearMemberCondition,
    SetMemberCondition,
    parse_command,
)

CONDITION_COMMANDS = (SetMemberCondition, ClearMemberCondition)
REFEREE_VALUES = [condition.value for condition in REFEREE_CONDITIONS]

FIGHTER, SECOND, THIRD, FOURTH = "character-0001", "character-0002", "character-0003", "character-0004"


def _named_conditions(text: str) -> set[str]:
    """The condition values that a stretch of docstring names in code spans."""
    values = {condition.value for condition in Condition}
    return {name for name in re.findall(r"`([a-z_]+)`", text) if name in values}


class TestOneListOfConditions:
    @pytest.mark.parametrize("command_class", CONDITION_COMMANDS)
    @pytest.mark.parametrize("mode", ["validation", "serialization"])
    def test_the_schema_lists_the_conditions_the_command_accepts(self, command_class, mode):
        prop = command_class.model_json_schema(mode=mode)["properties"]["condition"]
        assert prop["enum"] == REFEREE_VALUES
        assert prop["type"] == "string"
        assert prop["description"], "the field keeps its docstring"

    @pytest.mark.parametrize("command_class", CONDITION_COMMANDS)
    def test_the_union_schema_lists_them_too(self, command_class):
        schema = TypeAdapter(AnyCommand).json_schema()
        assert schema["$defs"][command_class.__name__]["properties"]["condition"]["enum"] == REFEREE_VALUES

    @pytest.mark.parametrize("command_class", CONDITION_COMMANDS)
    @pytest.mark.parametrize("condition", list(Condition))
    def test_the_command_accepts_a_condition_exactly_when_the_list_has_it(self, command_class, condition):
        if condition in REFEREE_CONDITIONS:
            command = command_class.model_validate({"character_id": FIGHTER, "condition": condition.value})
            assert command.condition is condition, "the value stays a Condition member"
            assert parse_command(command.model_dump(mode="json")) == command
        else:
            with pytest.raises(ValidationError):
                command_class.model_validate({"character_id": FIGHTER, "condition": condition.value})

    def test_the_summary_names_the_list_and_the_rest(self):
        doc = SetMemberCondition.__doc__ or ""
        settable = doc[doc.index("These are the conditions a referee can set") : doc.index("A referee can't set")]
        refused = doc[doc.index("A referee can't set") : doc.index("Constructing the command with one of those")]
        assert _named_conditions(settable) == set(REFEREE_VALUES)
        assert _named_conditions(refused) == {condition.value for condition in Condition} - set(REFEREE_VALUES)

    def test_the_list_has_no_repeats_and_follows_the_enum(self):
        assert len(set(REFEREE_CONDITIONS)) == len(REFEREE_CONDITIONS)
        order = list(Condition)
        assert list(REFEREE_CONDITIONS) == sorted(REFEREE_CONDITIONS, key=order.index)

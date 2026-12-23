"""What pydantic reports for a command's dice expression that can't be used (#705).

The contract these tests state, for every command field that takes a dice expression:

- An expression `parse` refuses has the error `type` `dice_invalid`, with no `ctx`.
- One that parses and whose highest total the field doesn't accept has `dice_out_of_range`, with that total as
  `highest` and the bounds as `limit` and `minimum` in `ctx`.
- The error's `loc` ends in the field, `AdvanceTime.n_dice` included, although its limit depends on `unit`.
- The error is JSON data, so a server can return `errors()` as it is.
"""

import json

import pytest
from pydantic import TypeAdapter, ValidationError

from crawl_fixtures import build_adventure
from osrlib.core.clock import TimeUnit
from osrlib.crawl.commands import ALL_COMMAND_CLASSES, AdvanceTime, AnyCommand, parse_command
from osrlib.errors import ContentValidationError

ANY_COMMAND: TypeAdapter = TypeAdapter(AnyCommand)

FIELDS = {
    "grant_coins": ("coins_dice", {"character_id": "c", "denomination": "gp"}, 1_000_000, 1),
    "damage_member": ("amount_dice", {"character_id": "c"}, 1_000, 1),
    "heal_member": ("amount_dice", {"character_id": "c"}, 1_000, 1),
    "spawn_monsters": ("count_dice", {"template_id": "goblin", "distance_feet": 30}, 100, None),
    "spawn_npc_party": ("count_dice", {"party_kind": "basic", "distance_feet": 30}, 100, None),
    "advance_time": ("n_dice", {"unit": "turn"}, 4_032, 1),
    "roll_dice": ("expression", {}, None, None),
    "roll_flag": ("expression", {"key": "k"}, 1_000_000, None),
}
"""Each command with a dice field: the field, the command's other fields, the most it takes, and the least."""

BOUNDED = [command_type for command_type, (_, _, limit, _) in FIELDS.items() if limit is not None]


def errors_of(command_type: str, expression: str) -> list[dict]:
    field, others, _, _ = FIELDS[command_type]
    with pytest.raises(ValidationError) as caught:
        ANY_COMMAND.validate_python({"command_type": command_type, field: expression, **others})
    errors = caught.value.errors()
    assert json.loads(json.dumps(errors)) == json.loads(caught.value.json(include_url=False)), "the same data"
    return errors


def test_the_table_names_every_dice_field_of_every_command():
    found = {
        (command.model_fields["command_type"].default, name)
        for command in ALL_COMMAND_CLASSES
        for name in command.model_fields
        if "dice" in name or name == "expression"
    }
    assert found == {(command_type, field) for command_type, (field, *_) in FIELDS.items()}


@pytest.mark.parametrize("command_type", FIELDS)
@pytest.mark.parametrize(
    ("expression", "message"),
    [
        ("abc", "invalid dice expression: 'abc'"),
        ("", "invalid dice expression: ''"),
        # Braces are how pydantic writes a value into a message, so they must come through as they are.
        ("{highest}d6", "invalid dice expression: '{highest}d6'"),
        ("2d7", "die size must be one of [2, 3, 4, 6, 8, 10, 12, 20, 100]: '2d7'"),
        # The notation has at most 999 dice and no die of 1,000 sides, so these have no total to be out of range.
        ("1000d1000", "invalid dice expression: '1000d1000'"),
        ("1000d6", "invalid dice expression: '1000d6'"),
        ("1d6x1000000", "invalid dice expression: '1d6x1000000'"),
    ],
)
def test_an_expression_that_cannot_be_read_is_dice_invalid(command_type, expression, message):
    field = FIELDS[command_type][0]
    assert errors_of(command_type, expression) == [
        {"type": "dice_invalid", "loc": (command_type, field), "msg": message, "input": expression}
    ]


@pytest.mark.parametrize("command_type", BOUNDED)
def test_an_expression_that_rolls_too_high_is_dice_out_of_range(command_type):
    field, _, limit, minimum = FIELDS[command_type]
    (error,) = errors_of(command_type, "999d100x100")
    assert (error["type"], error["loc"], error["input"]) == ("dice_out_of_range", (command_type, field), "999d100x100")
    assert error["ctx"] == {"highest": 9_990_000, "limit": limit, "minimum": minimum}


@pytest.mark.parametrize("command_type", BOUNDED)
def test_an_expression_that_never_rolls_above_0_is_dice_out_of_range_except_for_a_spawn(command_type):
    field, others, limit, minimum = FIELDS[command_type]
    if minimum is None:
        ANY_COMMAND.validate_python({"command_type": command_type, field: "1d4-10", **others})
        return
    (error,) = errors_of(command_type, "1d4-10")
    assert (error["type"], error["loc"]) == ("dice_out_of_range", (command_type, field))
    assert error["ctx"] == {"highest": -6, "limit": limit, "minimum": minimum}
    assert "can roll at most -6, and" in error["msg"]


@pytest.mark.parametrize(
    ("command_type", "expression", "message"),
    [
        ("grant_coins", "100d100x101", "'100d100x101' can roll 1010000, and a grant of coins is at most 1,000,000"),
        ("damage_member", "100d100", "'100d100' can roll 10000, and the damage is at most 1,000"),
        ("heal_member", "100d100", "'100d100' can roll 10000, and the healing is at most 1,000"),
        ("spawn_monsters", "1d100+1", "'1d100+1' can roll 101, and a spawn creates at most 100"),
        ("spawn_npc_party", "11d10", "'11d10' can roll 110, and a spawn creates at most 100"),
        ("advance_time", "100d100", "'100d100' can roll 10000, and a span of turns is at most 4,032"),
        ("heal_member", "1d4-4", "'1d4-4' can roll at most 0, and the healing is at least 1"),
    ],
)
def test_the_messages(command_type, expression, message):
    assert [error["msg"] for error in errors_of(command_type, expression)] == [message]


def test_a_roll_takes_any_total():
    ANY_COMMAND.validate_python({"command_type": "roll_dice", "expression": "999d100x999999"})
    ANY_COMMAND.validate_python({"command_type": "roll_dice", "expression": "1d4-10"})


class TestASpan:
    @pytest.mark.parametrize(("unit", "limit"), [("round", 241_920), ("turn", 4_032), ("day", 28)])
    def test_the_limit_is_the_unit_s(self, unit, limit):
        AdvanceTime.model_validate({"n_dice": f"1d2+{limit - 2}", "unit": unit})
        with pytest.raises(ValidationError) as caught:
            AdvanceTime.model_validate({"n_dice": f"1d2+{limit - 1}", "unit": unit})
        (error,) = caught.value.errors()
        assert (error["type"], error["loc"]) == ("dice_out_of_range", ("n_dice",))
        assert error["ctx"] == {"highest": limit + 1, "limit": limit, "minimum": 1}

    def test_a_copy_reports_the_field_too(self):
        span = AdvanceTime(n_dice="1d4", unit=TimeUnit.TURN)
        with pytest.raises(ValidationError) as caught:
            span.model_copy(update={"n_dice": "100d100"})
        assert [(error["type"], error["loc"]) for error in caught.value.errors()] == [
            ("dice_out_of_range", ("n_dice",))
        ]

    def test_bad_dice_are_reported_beside_a_missing_unit(self):
        with pytest.raises(ValidationError) as caught:
            AdvanceTime.model_validate({"n_dice": "abc"})
        assert [(error["type"], error["loc"]) for error in caught.value.errors()] == [
            ("dice_invalid", ("n_dice",)),
            ("missing", ("unit",)),
        ]


def test_a_consequence_reports_the_field_where_it_is_in_the_document():
    document = build_adventure().model_dump(mode="json")
    document["triggers"] = [
        {
            "id": "roof",
            "when": {"pattern_type": "flag_set", "key": "roof"},
            "consequences": [
                {"command_type": "set_flag", "key": "fallen", "value": True},
                {"command_type": "advance_time", "n_dice": "100d100", "unit": "turn"},
            ],
        }
    ]
    with pytest.raises(ValidationError) as caught:
        type(build_adventure()).model_validate(document)
    (error,) = caught.value.errors()
    assert error["loc"] == ("triggers", 0, "consequences", 1, "advance_time", "n_dice")
    assert (error["type"], error["ctx"]["limit"]) == ("dice_out_of_range", 4_032)


def test_parse_command_still_raises_its_own_error_from_pydantic_s():
    with pytest.raises(ContentValidationError, match="malformed command") as caught:
        parse_command({"command_type": "roll_dice", "expression": "abc"})
    cause = caught.value.__cause__
    assert isinstance(cause, ValidationError)
    assert [error["type"] for error in cause.errors()] == ["dice_invalid"]

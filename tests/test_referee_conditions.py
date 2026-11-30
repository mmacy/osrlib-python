"""The conditions a referee sets and clears, as a client reads them before it sends a command.

`REFEREE_CONDITIONS` is the one list of the conditions `SetMemberCondition` and `ClearMemberCondition` accept: the
commands' validator reads it, their JSON Schemas list it, and `SetMemberCondition`'s summary names it (issue #632).
`RefereeView.clear_member_condition_rejections` gives, for each member and each condition the member has, the
rejections `ClearMemberCondition` gets, from the command's own check, so the view and the command agree (issue #628).
"""

import re

import pytest
from pydantic import TypeAdapter, ValidationError

from crawl_fixtures import build_adventure, build_party
from osrlib.core.clock import TimeUnit
from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.events import Visibility
from osrlib.crawl.commands import (
    REFEREE_CONDITIONS,
    AnyCommand,
    ClearMemberCondition,
    DamageMember,
    EnterDungeon,
    SetMemberCondition,
    parse_command,
)
from osrlib.crawl.session import GameSession
from osrlib.crawl.views import RefereeView
from osrlib.persistence import load_game, save_game
from positions_fixtures import attach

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


def _other_cause(condition: Condition) -> EffectDefinition:
    """An effect a rule might attach, such as a ghoul's touch, that gives the condition and isn't the referee's."""
    return EffectDefinition(
        kind=f"rule_{condition.value}", condition=condition, duration_unit=TimeUnit.TURN, duration_amount=6
    )


def _session() -> GameSession:
    """A party whose members have conditions from the referee, from another cause, from both, and from death."""
    session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=5)
    assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
    # The fighter: two conditions the referee set.
    assert session.execute(SetMemberCondition(character_id=FIGHTER, condition=Condition.PARALYSED)).accepted
    assert session.execute(SetMemberCondition(character_id=FIGHTER, condition=Condition.BLIND, rounds=30)).accepted
    # The second member: a condition from another cause only, and one a referee can't set.
    attach(session, _other_cause(Condition.ASLEEP), SECOND)
    attach(session, _other_cause(Condition.CONFUSED), SECOND)
    # The third member: the same condition from the referee and from another cause.
    attach(session, _other_cause(Condition.SILENCED), THIRD)
    assert session.execute(SetMemberCondition(character_id=THIRD, condition=Condition.SILENCED)).accepted
    # The fourth member: a condition the referee set, then death.
    assert session.execute(SetMemberCondition(character_id=FOURTH, condition=Condition.ENTANGLED)).accepted
    assert session.execute(DamageMember(character_id=FOURTH, amount=1_000)).accepted
    return session


def _map(session: GameSession) -> dict[str, dict[str, tuple]]:
    view = session.view(Visibility.REFEREE)
    assert isinstance(view, RefereeView)
    return view.clear_member_condition_rejections


def _other_cause_rejection(member_id: str, condition: Condition) -> list[dict]:
    return [
        {
            "code": "party.condition.not_set",
            "params": {"character": member_id, "condition": condition.value, "reason": "other_cause"},
        }
    ]


def _dumped(rejections) -> list[dict]:
    return [rejection.model_dump(mode="json") for rejection in rejections]


class TestTheRefereeViewSaysWhatClearingDoes:
    def test_each_member_has_an_entry_for_each_condition_a_referee_can_set(self):
        session = _session()
        answers = _map(session)
        assert list(answers) == [member.id for member in session.party.members]
        assert answers[FIGHTER] == {"paralysed": (), "blind": ()}
        assert list(answers[SECOND]) == ["asleep"], "confused isn't a condition the command accepts"
        assert _dumped(answers[SECOND]["asleep"]) == _other_cause_rejection(SECOND, Condition.ASLEEP)
        assert answers[THIRD] == {"silenced": ()}
        assert answers[FOURTH] == {"entangled": ()}, "a dead member has an entry, and dead has no key"

    def test_a_condition_from_both_causes_clears_the_referees_effect_and_stays(self):
        session = _session()
        result = session.execute(ClearMemberCondition(character_id=THIRD, condition=Condition.SILENCED))
        assert result.accepted
        assert has_condition(session.member(THIRD), Condition.SILENCED), "the other cause still gives it"
        assert _dumped(_map(session)[THIRD]["silenced"]) == _other_cause_rejection(THIRD, Condition.SILENCED)

    def test_the_view_answers_as_the_command_does_for_every_member_and_condition_across_a_save(self):
        session = _session()
        saved = save_game(session)
        answers = _map(session)
        assert _map(load_game(saved)) == answers
        for member in session.party.members:
            held = {record.condition for record in member.conditions}
            for condition in REFEREE_CONDITIONS:
                game = load_game(saved)
                result = game.execute(ClearMemberCondition(character_id=member.id, condition=condition))
                if condition.value in answers[member.id]:
                    expected = answers[member.id][condition.value]
                    assert result.accepted is (expected == ())
                    assert tuple(result.rejections) == expected
                else:
                    assert condition not in held
                    assert [(r.code, r.params["reason"]) for r in result.rejections] == [
                        ("party.condition.not_set", "not_held")
                    ]

    def test_the_answers_follow_play(self):
        session = _session()
        assert session.execute(ClearMemberCondition(character_id=FIGHTER, condition=Condition.PARALYSED)).accepted
        assert _map(session)[FIGHTER] == {"blind": ()}

    def test_a_view_built_without_the_map_validates_with_it_empty(self):
        dumped = _map_free_dump(_session())
        assert RefereeView.model_validate(dumped).clear_member_condition_rejections == {}


def _map_free_dump(session: GameSession) -> dict:
    view = session.view(Visibility.REFEREE)
    dumped = view.model_dump()
    del dumped["clear_member_condition_rejections"]
    return dumped

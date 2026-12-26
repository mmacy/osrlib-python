"""`review_adventure`: what can't be finished, never happens, or needs a referee, before play starts (issue #911).

Each check runs both ways: a small adventure with the problem gets that one finding, and the nearest one without it gets
none. Then every adventure document in the repository goes through the review, and what fuzzed play reaches is checked
against what the review says can happen.
"""

import importlib
import inspect
import json
from pathlib import Path
from typing import get_args

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import crawl_fixtures
from companion_fixtures import hold_adventure
from crawl_fixtures import build_party
from module_text_fixtures import build_module_text_adventure
from osrlib.core.combat import SaveCategory
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import ReversedForm, SaveSpec
from osrlib.core.tables import MonsterEncounterEntry
from osrlib.crawl import review as review_module
from osrlib.crawl.adventure import (
    Adventure,
    AdventurePlacement,
    CharacterSpec,
    RefereeSection,
    RetainerCandidate,
    RosterEntry,
    Setting,
    SettingTown,
    SitePlacement,
    TownRetainers,
    TownServiceSpec,
    TownSpec,
    find_unknown_fields,
    validate_adventure,
)
from osrlib.crawl.commands import (
    ApplyHazard,
    Command,
    CommandKind,
    ConsequenceCommand,
    EndEncounter,
    GrantItem,
    GrantValuable,
    IncrementFlag,
    JoinParty,
    PlaceParty,
    ResolveArea,
    RollFlag,
    SetDoorState,
    SetFlag,
    SpawnMonsters,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    DescriptionVariant,
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    FeatureSpec,
    FeatureUseSpec,
    KeyedEncounter,
    KeyedMonster,
    LevelSpec,
    MagicItemSpec,
    PartyLocation,
    PriceItemSpec,
    PriceSpec,
    TransitionSpec,
    TrapEffect,
    TrapSpec,
    ValuableSpec,
    WanderingRow,
    WanderingSpec,
    WanderingTable,
    edge_key,
)
from osrlib.crawl.gates import (
    AnyOfCondition,
    ConditionSpec,
    FlagAtLeastCondition,
    FlagEqualsCondition,
    GateSpec,
    HasItemCondition,
    KeyedGroupCondition,
    MemberCondition,
    TimeOfDayCondition,
    TrapStateCondition,
)
from osrlib.crawl.generation import generate_adventure
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.party import MemberKind
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.region import HexSpec, RegionSpec, RouteSpec, ZoneSpec
from osrlib.crawl.review import ROUTE_SEARCH_LIMIT, FindingCode, ReviewFinding, ReviewSeverity, review_adventure
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import (
    AreaEnteredPattern,
    EncounterEndedPattern,
    EncounterStartedPattern,
    FeatureUsedPattern,
    FlagSetPattern,
    ItemAcquiredPattern,
    LevelEnteredPattern,
    MemberDiedPattern,
    MemberJoinedPattern,
    MemberLeftPattern,
    MonsterDefeatedPattern,
    StanceChangedPattern,
    TimeElapsedPattern,
    TownEnteredPattern,
    TreasureSoldPattern,
    TriggerPattern,
    TriggerSpec,
)
from osrlib.data import load_equipment, load_monsters, load_spells
from osrlib.errors import ContentValidationError
from osrlib.messages import _FINDINGS, format_finding
from test_crawl_properties import command_strategy, leaky_quest_adventure, with_characters

REPO = Path(__file__).resolve().parent.parent
MONSTERS = load_monsters()
EQUIPMENT = load_equipment()
GOBLIN = MONSTERS.get("goblin")
KNIFE = EQUIPMENT.get("dagger")

UNFINISHABLE, NOT_CHECKED, NEVER, REFEREE = ReviewSeverity
VAULT = AreaEnteredPattern(dungeon_id="crypt", level_number=1, area_id="vault")
QUIET = WanderingSpec(enabled=False)


def review(adventure: Adventure, referee: str = "absent", **ruleset) -> tuple[ReviewFinding, ...]:
    return review_adventure(adventure, MONSTERS, EQUIPMENT, Ruleset(referee=referee, **ruleset))


def summary(adventure: Adventure, referee: str = "absent", **ruleset) -> list[tuple[str, str, str]]:
    findings = review(adventure, referee, **ruleset)
    return [(finding.severity, finding.code, finding.location) for finding in findings]


def flag(key: str = "lever", value: str | int | bool = "down", **fields) -> FlagEqualsCondition:
    return FlagEqualsCondition(key=key, value=value, **fields)


def crypt(
    *,
    gate: ConditionSpec | None = None,
    vault: dict | None = None,
    hall: dict | None = None,
    level: dict | None = None,
    door: DoorSpec | None = None,
    below: LevelSpec | None = None,
    **fields,
) -> Adventure:
    """A hall at the entrance and a vault beside it, with a door between them when there's a gate or a door."""
    if gate is not None:
        door = DoorSpec(requires=GateSpec(condition=gate))
    edge = Edge(kind=EdgeKind.OPEN) if door is None else Edge(kind=EdgeKind.DOOR, door=door)
    first = LevelSpec(
        number=1,
        width=2,
        height=1,
        edges={"1,0:west": edge},
        areas=(
            AreaSpec(id="hall", cells=((0, 0),), **(hall or {})),
            AreaSpec(**{"id": "vault", "cells": ((1, 0),), **(vault or {})}),
        ),
        **{"entrance": (0, 0), "wandering": QUIET, **(level or {})},
    )
    levels = (first,) if below is None else (first, below)
    fields.setdefault("town", TownSpec(name="Ford"))
    return Adventure(name="The Crypt", dungeons=(DungeonSpec(id="crypt", levels=levels),), **fields)


def quest(
    *patterns: TriggerPattern, conditions: tuple = (), activation: TriggerPattern | None = None, **fields
) -> QuestSpec:
    """A quest that wins the adventure as it completes, so that only a test of the way home needs one."""
    fields.setdefault("concludes_adventure", True)
    fields.setdefault("wins_on", "completion" if fields["concludes_adventure"] else "return")
    return QuestSpec(
        id="last",
        name="The last quest",
        activation=None if activation is None else TriggerClause(pattern=activation),
        objectives=tuple(
            ObjectiveSpec(id=f"o{index}", when=TriggerClause(pattern=pattern, conditions=conditions))
            for index, pattern in enumerate(patterns)
        ),
        **fields,
    )


def trigger(when: TriggerPattern, *consequences: Command, **fields) -> TriggerSpec:
    return TriggerSpec(id=fields.pop("id", "t"), when=when, consequences=consequences, **fields)


HOME = TownEnteredPattern()
HALL_TRAP = TrapSpec(kind="room", trigger="enter", effect=TrapEffect(manual="Everyone forgets their name."))
OBJECTIVE = (UNFINISHABLE, "review.quest.objective_never_completes", "quests[0].objectives[0]")
SHUT_DOOR = (UNFINISHABLE, "review.gate.never_opens", 'dungeons[0].levels[0].edges["1,0:west"].door.requires')


class TestFlags:
    def test_a_flag_nothing_sets(self):
        reads = crypt(gate=flag())
        assert summary(reads) == [
            (NEVER, "review.flag.never_set", 'dungeons[0].levels[0].edges["1,0:west"].door.requires.condition')
        ]
        assert review(reads)[0].params == {"key": "lever"}
        assert summary(crypt(gate=flag(), triggers=(trigger(HOME, SetFlag(key="lever", value="down")),))) == []

    def test_one_finding_for_a_flag_at_the_first_place_that_reads_it(self):
        twice = crypt(gate=flag(), triggers=(trigger(FlagSetPattern(key="lever"), conditions=(flag(value="up"),)),))
        assert len(review(twice)) == 1

    @pytest.mark.parametrize(
        "read",
        [
            FlagEqualsCondition(key="k", value="v"),
            FlagAtLeastCondition(key="k", value=1),
            AnyOfCondition(conditions=(flag("k"), TimeOfDayCondition(period="day"))),
        ],
        ids=lambda read: read.condition_type,
    )
    def test_every_condition_that_reads_one(self, read):
        adventure = crypt(
            hall={"description": "A", "description_when": (DescriptionVariant(condition=read, text="B"),)}
        )
        assert [code for _, code, _ in summary(adventure)] == ["review.flag.never_set"]

    @pytest.mark.parametrize(
        "read", [FlagSetPattern(key="k"), TimeElapsedPattern(turns=3, since_flag="k")], ids=lambda p: p.pattern_type
    )
    def test_every_pattern_that_reads_one(self, read):
        assert summary(crypt(triggers=(trigger(read),))) == [(NEVER, "review.flag.never_set", "triggers[0].when")]
        written = trigger(HOME, RollFlag(key="k", expression="1d6"), id="w")
        assert summary(crypt(triggers=(trigger(read), written))) == []

    def test_a_value_nothing_sets(self):
        adventure = crypt(
            gate=flag(value=True), triggers=(trigger(HOME, SetFlag(key="lever", value=1)),)
        )  # True isn't 1 to the engine.
        (finding,) = review(adventure)
        assert finding.code == "review.flag.value_never_set"
        assert finding.params == {"key": "lever", "value": True}
        assert finding.params["value"] is True

    @pytest.mark.parametrize(
        ("write", "value", "reached"),
        [
            (SetFlag(key="k", value=4), 5, False),
            (SetFlag(key="k", value=5), 5, True),
            (RollFlag(key="k", expression="1d4"), 5, False),
            (RollFlag(key="k", expression="1d6"), 5, True),
            (IncrementFlag(key="k"), 5, True),
        ],
    )
    def test_a_number_nothing_reaches(self, write, value, reached):
        at_least = crypt(gate=FlagAtLeastCondition(key="k", value=value), triggers=(trigger(HOME, write),))
        exactly = crypt(gate=flag("k", value), triggers=(trigger(HOME, write),))
        assert [code for _, code, _ in summary(at_least)] == ([] if reached else ["review.flag.never_reached"])
        assert [code for _, code, _ in summary(exactly)] == ([] if reached else ["review.flag.value_never_set"])

    def test_an_increment_from_a_negative_number_reaches_the_numbers_above_it(self):
        writes = (trigger(HOME, SetFlag(key="k", value=-5), IncrementFlag(key="k"), repeatable=True),)
        assert summary(crypt(gate=flag("k", -3), triggers=writes)) == []

    @pytest.mark.parametrize(
        ("write", "read"),
        [
            (None, flag("k", True, negate=True)),
            (SetFlag(key="k", value=2), flag("k", 1, negate=True)),
            (SetFlag(key="k", value=2), FlagAtLeastCondition(key="k", value=5, negate=True)),
        ],
        ids=["never-set", "value-never-set", "never-reached"],
    )
    def test_a_condition_that_holds_because_nothing_sets_the_flag(self, write, read):
        """Only a condition that wants the value waits for it, and a negated `any_of` turns each of its own around."""
        writes = () if write is None else (trigger(HOME, write, id="w"),)
        wants = read.model_copy(update={"negate": False})

        def codes(condition: ConditionSpec) -> list[str]:
            found = {code for _, code, _ in summary(crypt(gate=condition, triggers=writes, quests=(quest(VAULT),)))}
            text = {"description": "A", "description_when": (DescriptionVariant(condition=condition, text="B"),)}
            described = [code for _, code, _ in summary(crypt(hall=text, triggers=writes))]
            assert described == [code for code in sorted(found) if code != SHUT_DOOR[1]]
            return described

        assert codes(read) == []
        assert codes(AnyOfCondition(conditions=(wants, wants), negate=True)) == []
        assert len(codes(wants)) == 1
        assert len(codes(AnyOfCondition(conditions=(read, read), negate=True))) == 1

    def test_a_negated_reader_doesnt_hide_the_next_one(self):
        adventure = crypt(gate=flag(negate=True), triggers=(trigger(HOME, conditions=(flag(),)),))
        assert summary(adventure) == [(NEVER, "review.flag.never_set", "triggers[0].conditions[0]")]

    def test_one_and_true_are_two_values(self):
        reads = (trigger(FlagSetPattern(key="k", value=1)), trigger(FlagSetPattern(key="k", value=True), id="u"))
        adventure = crypt(triggers=(*reads, trigger(HOME, SetFlag(key="k", value="x"), id="w")))
        assert [finding.params["value"] for finding in review(adventure)] == [1, True]

    def test_a_roll_has_a_lowest_number_too(self):
        writes = (trigger(HOME, RollFlag(key="k", expression="1d4+2")),)
        assert [bool(review(crypt(gate=flag("k", value), triggers=writes))) for value in (2, 3, 6, 7)] == [
            True,
            False,
            False,
            True,
        ]


NUMBERS = st.integers(min_value=-6, max_value=12)


@given(writes=st.lists(st.tuples(NUMBERS, st.sampled_from([0, 1, 2, 3, 5, 7]), st.integers(-1, 3)), max_size=12))
def test_the_numbers_a_flag_might_have(writes):
    """The merged spans answer as a plain table of who first wrote each number would."""
    writes = sorted(writes, key=lambda write: write[2] != -1)  # The search finds everything free first.
    flags = review_module._FlagWrites(lambda spans: None)
    first: dict[int, int] = {}
    for low, width, label in writes:
        command = RollFlag(key="k", expression=f"1d{width + 1}{low - 1:+d}") if width else SetFlag(key="k", value=low)
        numbers = range(low, low + width + 1)
        assert flags.add(command, label) == any(number not in first for number in numbers)
        for number in numbers:
            first.setdefault(number, label)
    for value in range(-8, 21):
        assert flags.equal("k", value) == first.get(value)
        above = {label for number, label in first.items() if number >= value}
        answer = flags.at_least("k", value)
        assert answer == -1 if -1 in above else answer in (above or {None})


class TestTheLastQuest:
    @pytest.mark.parametrize(
        ("pattern", "fields", "fixed"),
        [
            (
                MonsterDefeatedPattern(template_id="orc"),
                {},
                {"vault": {"encounter": KeyedEncounter(monsters=(KeyedMonster(template_id="orc", count_fixed=1),))}},
            ),
            (
                EncounterStartedPattern(template_id="npc:thief"),
                {},
                {"level": {"wandering": WanderingSpec()}},
            ),
            (
                EncounterEndedPattern(outcome="parley"),
                {"level": {"wandering": WanderingSpec()}},
                {
                    "level": {"wandering": WanderingSpec()},
                    "triggers": (trigger(EncounterStartedPattern(), EndEncounter(outcome="parley")),),
                },
            ),
            (
                MemberJoinedPattern(kind=MemberKind.COMPANION),
                {},
                {
                    "characters": (CharacterSpec(id="ana", name="Ana", class_id="thief"),),
                    "triggers": (trigger(HOME, JoinParty(character_ref="ana")),),
                },
            ),
        ],
        ids=["monster", "npc", "parley", "companion"],
    )
    def test_an_objective_no_event_would_match(self, pattern, fields, fixed):
        assert summary(crypt(quests=(quest(pattern),), **fields)) == [OBJECTIVE]
        assert summary(crypt(quests=(quest(pattern),), **fixed)) == []

    def test_a_bundled_item_nobody_can_get(self):
        idol = KNIFE.model_copy(update={"id": "idol"})
        wants = {"items": (idol,), "quests": (quest(ItemAcquiredPattern(item_id="idol")),)}
        assert summary(crypt(**wants)) == [OBJECTIVE]
        cache = FeatureSpec(id="niche", kind="treasure_cache", item_ids=("idol",))
        assert summary(crypt(vault={"features": (cache,)}, **wants)) == []
        assert (
            summary(crypt(triggers=(trigger(HOME, GrantItem(character_id="@first", item_id="idol")),), **wants)) == []
        )
        # A monster of the built-in catalog or a built-in item might come from anywhere.
        assert summary(crypt(quests=(quest(ItemAcquiredPattern(item_id="dagger")),))) == []

    def test_a_valuable_that_pays_for_an_act(self):
        use = FeatureUseSpec(label="Pay the toll", price=PriceSpec(items=(PriceItemSpec(item_id="ruby"),)))
        shrine = FeatureSpec(id="shrine", kind="custom", description="A shrine.", use=use)
        used = quest(FeatureUsedPattern(dungeon_id="crypt", level_number=1, feature_id="shrine"))
        ruby = ValuableSpec(id="ruby", kind="gem", value_gp=100)
        ruby_cache = FeatureSpec(id="niche", kind="treasure_cache", valuables=(ruby,))
        assert summary(crypt(vault={"features": (shrine, ruby_cache)}, quests=(used,))) == []
        grant = GrantValuable(character_id="@first", kind="gem", value_gp=5, id="ruby")
        never = trigger(MonsterDefeatedPattern(template_id="orc"), grant)
        assert summary(crypt(vault={"features": (shrine,)}, quests=(used,), triggers=(never,))) == [OBJECTIVE]
        granted = trigger(HOME, grant)
        assert summary(crypt(vault={"features": (shrine,)}, quests=(used,), triggers=(granted,))) == []

    def test_a_quest_nothing_starts(self):
        lost = crypt(quests=(quest(HOME, activation=MonsterDefeatedPattern(template_id="orc")),))
        assert summary(lost) == [(UNFINISHABLE, "review.quest.never_starts", "quests[0].activation")]
        assert summary(crypt(quests=(quest(HOME, activation=VAULT),))) == []

    def test_a_chain_of_triggers_in_any_order(self):
        """A quest waits on a flag that a trigger sets on another flag, whatever the document's order."""
        chain = [
            trigger(FlagSetPattern(key=f"f{step}"), SetFlag(key=f"f{step + 1}", value=1), id=f"t{step}")
            for step in range(5)
        ]
        start = trigger(VAULT, SetFlag(key="f0", value=1), id="start")
        last = (quest(FlagSetPattern(key="f5")),)
        assert summary(crypt(triggers=(*reversed(chain), start), quests=last)) == []
        broken = summary(crypt(triggers=(*reversed(chain[1:]), start), quests=last))
        assert OBJECTIVE in broken

    def test_the_reward_of_another_quest(self):
        errand = quest(VAULT, rewards=(SetFlag(key="paid", value=True),), concludes_adventure=False).model_copy(
            update={"id": "errand"}
        )
        waits = quest(HOME, conditions=(flag("paid", True),))
        assert summary(crypt(quests=(waits, errand))) == []

    def test_an_objective_the_quest_can_do_without(self):
        dead = MonsterDefeatedPattern(template_id="orc")
        assert summary(crypt(quests=(quest(dead, HOME),))) == [OBJECTIVE]
        either = quest(dead, HOME, completion="any")
        assert summary(crypt(quests=(either,))) == [(NEVER, *OBJECTIVE[1:])]
        assert [severity for severity, _, _ in summary(crypt(quests=(quest(dead, dead, completion="any"),)))] == [
            UNFINISHABLE,
            UNFINISHABLE,
        ]

    def test_another_ending(self):
        """One quest that can conclude the adventure is enough to finish it."""
        dead = quest(MonsterDefeatedPattern(template_id="orc"))
        other = quest(HOME).model_copy(update={"id": "other"})
        assert summary(crypt(quests=(dead, other))) == [(NEVER, *OBJECTIVE[1:])]

    def test_a_quest_that_ends_nothing(self):
        assert (
            summary(crypt(quests=(quest(MonsterDefeatedPattern(template_id="orc"), concludes_adventure=False),))) == []
        )


class TestTheWay:
    def test_a_door_nothing_opens(self):
        """A key that lies behind its own door."""
        key = KNIFE.model_copy(update={"id": "key"})
        cache = FeatureSpec(id="niche", kind="treasure_cache", item_ids=("key",))
        fields = {"gate": HasItemCondition(item_id="key"), "items": (key,), "quests": (quest(VAULT),)}
        assert summary(crypt(vault={"features": (cache,)}, **fields)) == [SHUT_DOOR]
        assert review(crypt(vault={"features": (cache,)}, **fields))[0].params == {"quest_id": "last"}
        assert summary(crypt(hall={"features": (cache,)}, **fields)) == []

    def test_the_same_door_when_nothing_needs_it(self):
        gated = {"gate": KeyedGroupCondition(dungeon_id="crypt", level_number=1, area_id="vault", state="gone")}
        guards = {"vault": {"encounter": KeyedEncounter(monsters=(KeyedMonster(template_id="orc", count_fixed=1),))}}
        assert summary(crypt(quests=(quest(HOME),), **gated, **guards)) == []
        assert summary(crypt(quests=(quest(VAULT),), **gated, **guards)) == [SHUT_DOOR]
        resolved = trigger(HOME, ResolveArea(dungeon_id="crypt", level_number=1, area_id="vault"))
        assert summary(crypt(quests=(quest(VAULT),), triggers=(resolved,), **gated, **guards)) == []

    @pytest.mark.parametrize(
        "consequence",
        [
            SetDoorState(dungeon_id="crypt", level_number=1, x=0, y=0, direction=Direction.EAST, open=True),
            PlaceParty(
                location=PartyLocation(
                    kind="dungeon", dungeon_id="crypt", level_number=1, position=(1, 0), facing=Direction.EAST
                )
            ),
        ],
        ids=lambda command: command.command_type,
    )
    def test_a_consequence_that_gets_the_party_through(self, consequence):
        guest = MemberCondition(character_ref="ana")
        people = {"characters": (CharacterSpec(id="ana", name="Ana", class_id="thief"),)}
        assert summary(crypt(gate=guest, quests=(quest(VAULT),), **people)) == [SHUT_DOOR]
        opened = (trigger(HOME, consequence),)
        assert summary(crypt(gate=guest, quests=(quest(VAULT),), triggers=opened, **people)) == []

    @pytest.mark.parametrize(
        "door",
        [
            DoorSpec(kind="secret"),
            DoorSpec(stuck=True),
            DoorSpec(locked=True),
            DoorSpec(wizard_lock_level=9),
            DoorSpec(starts_open=True, requires=GateSpec(condition=MemberCondition(character_ref="ana"))),
        ],
        ids=["secret", "stuck", "locked", "wizard-locked", "open"],
    )
    def test_a_door_the_party_might_get_through(self, door):
        people = {"characters": (CharacterSpec(id="ana", name="Ana", class_id="thief"),)}
        assert summary(crypt(door=door, quests=(quest(VAULT),), **people)) == []

    @pytest.mark.parametrize("swapped", [False, True])
    def test_a_gate_is_as_bad_as_the_worst_quest_behind_it(self, swapped):
        """One quest can do without the vault and has no start. The other can't do without it."""
        spared = quest(VAULT, HOME, completion="any", activation=MonsterDefeatedPattern(template_id="orc"))
        stopped = quest(VAULT).model_copy(update={"id": "stopped"})
        quests = (stopped, spared) if swapped else (spared, stopped)
        people = {"characters": (CharacterSpec(id="ana", name="Ana", class_id="thief"),)}
        adventure = crypt(gate=MemberCondition(character_ref="ana"), quests=quests, **people)
        (gate,) = [finding for finding in review(adventure) if finding.code == "review.gate.never_opens"]
        assert (gate.severity, gate.params) == (UNFINISHABLE, {"quest_id": "stopped"})

    def test_two_gates_with_a_quest_behind_each(self):
        """Each shut gate is a finding of its own."""
        shut = Edge(
            kind=EdgeKind.DOOR, door=DoorSpec(requires=GateSpec(condition=MemberCondition(character_ref="ana")))
        )
        names = ("west", "hall", "east")
        level = LevelSpec(
            number=1,
            width=3,
            height=1,
            entrance=(1, 0),
            wandering=QUIET,
            edges={edge_key((x, 0), Direction.EAST): shut for x in range(2)},
            areas=tuple(AreaSpec(id=name, cells=((x, 0),)) for x, name in enumerate(names)),
        )
        adventure = Adventure(
            name="The Crypt",
            town=TownSpec(name="Ford"),
            dungeons=(DungeonSpec(id="crypt", levels=(level,)),),
            characters=(CharacterSpec(id="ana", name="Ana", class_id="thief"),),
            quests=tuple(
                quest(AreaEnteredPattern(dungeon_id="crypt", level_number=1, area_id=name)).model_copy(
                    update={"id": name}
                )
                for name in ("west", "east")
            ),
        )
        found = review(adventure)
        assert {finding.code for finding in found} == {"review.gate.never_opens"}
        blamed = {finding.params["quest_id"]: finding.path[5] for finding in found}
        assert blamed == {
            "west": edge_key((0, 0), Direction.EAST),
            "east": edge_key((1, 0), Direction.EAST),
        }

    def test_a_dungeon_entered_on_its_second_level(self):
        second = BELOW.model_copy(update={"entrance": (0, 0)})
        adventure = crypt(
            level={"entrance": None},
            below=second,
            quests=(quest(LevelEnteredPattern(dungeon_id="crypt", level_number=2)),),
        )
        assert summary(adventure) == []

    def test_a_cell_two_areas_list_belongs_to_the_first(self):
        crowded = crypt(quests=(quest(VAULT),), vault={"cells": ((0, 0), (1, 0))}, gate=flag())
        assert SHUT_DOOR in summary(crowded)

    def test_a_consequence_that_shuts_the_door(self):
        shut = SetDoorState(dungeon_id="crypt", level_number=1, x=0, y=0, direction=Direction.EAST, open=False)
        assert SHUT_DOOR in summary(crypt(gate=flag(), quests=(quest(VAULT),), triggers=(trigger(HOME, shut),)))

    def test_a_monster_in_a_room_opens_a_gated_door_too(self):
        orcs = {"encounter": KeyedEncounter(monsters=(KeyedMonster(template_id="orc", count_fixed=1),))}
        adventure = crypt(gate=flag(), hall=orcs, quests=(quest(VAULT),))
        assert SHUT_DOOR in summary(adventure)
        assert SHUT_DOOR not in summary(adventure, combat_mode="tactical")

    def test_a_trapped_chest_that_drops_the_party_a_level(self):
        drop = TransitionSpec(**{**DOWN.model_dump(), "kind": "chute"})
        trap = TrapSpec(kind="treasure", trigger="open", effect=TrapEffect(transition=drop))
        chest = FeatureSpec(id="chest", kind="treasure_cache", trap=trap)
        below = {"below": BELOW, "quests": (quest(LevelEnteredPattern(dungeon_id="crypt", level_number=2)),)}
        assert summary(crypt(hall={"features": (chest,)}, **below)) == []
        assert summary(crypt(**below)) == [OBJECTIVE]

    def test_a_wall_is_no_gate(self):
        """An area with no way in at all leaves the objective to blame."""
        walled = crypt(quests=(quest(LevelEnteredPattern(dungeon_id="crypt", level_number=2)),), below=BELOW)
        assert summary(walled) == [OBJECTIVE]

    def test_a_stair_nothing_opens_and_a_trap_that_drops_the_party_past_it(self):
        gate = GateSpec(condition=MemberCondition(character_ref="ana"))
        fields = {
            "characters": (CharacterSpec(id="ana", name="Ana", class_id="thief"),),
            "quests": (quest(LevelEnteredPattern(dungeon_id="crypt", level_number=2)),),
            "below": BELOW,
        }
        stairs = {"level": {"transitions": (DOWN.model_copy(update={"requires": gate}),)}}
        assert summary(crypt(**stairs, **fields)) == [
            (UNFINISHABLE, "review.gate.never_opens", "dungeons[0].levels[0].transitions[0].requires")
        ]
        assert summary(crypt(level={"transitions": (DOWN,)}, **fields)) == []
        drop = TransitionSpec(**{**DOWN.model_dump(), "kind": "chute"})
        slide = TrapSpec(kind="room", trigger="enter", effect=TrapEffect(transition=drop))
        assert summary(crypt(hall={"trap": slide}, **stairs, **fields)) == []
        thrown = trigger(VAULT, ApplyHazard(character_ids=("@party",), effect=slide.effect))
        assert summary(crypt(triggers=(thrown,), **stairs, **fields)) == []

    def test_a_gate_that_waits_for_a_trap_the_party_never_nears(self):
        pit = TrapSpec(kind="room", trigger="enter", effect=TrapEffect(fall_feet=10))
        below = BELOW.model_copy(update={"areas": (AreaSpec(id="pit", cells=((0, 0),), trap=pit),)})
        sprung = TrapStateCondition(dungeon_id="crypt", level_number=2, area_id="pit", state="sprung")
        assert summary(crypt(gate=sprung, below=below, quests=(quest(VAULT),))) == [SHUT_DOOR]
        stairs = {"transitions": (DOWN,)}
        assert summary(crypt(gate=sprung, below=below, quests=(quest(VAULT),), level=stairs)) == []

    def test_only_the_first_of_two_gates(self):
        """What a quest needs lies behind two shut gates, and only the outer one is on the way so far."""
        gate = GateSpec(condition=MemberCondition(character_ref="ana"))
        adventure = crypt(
            gate=MemberCondition(character_ref="ana"),
            characters=(CharacterSpec(id="ana", name="Ana", class_id="thief"),),
            level={"transitions": (DOWN.model_copy(update={"position": (1, 0), "requires": gate}),)},
            below=BELOW,
            quests=(quest(LevelEnteredPattern(dungeon_id="crypt", level_number=2)),),
        )
        assert summary(adventure) == [SHUT_DOOR]

    def test_the_gate_behind_a_trigger_with_a_condition_that_holds(self):
        """The door is shut too, and only the stairs keep the trigger from firing."""
        gate = GateSpec(condition=MemberCondition(character_ref="ana"))
        waits = trigger(
            LevelEnteredPattern(dungeon_id="crypt", level_number=2),
            SetFlag(key="k", value=1),
            conditions=(TimeOfDayCondition(period="day"),),
        )
        adventure = crypt(
            gate=MemberCondition(character_ref="ana"),
            characters=(CharacterSpec(id="ana", name="Ana", class_id="thief"),),
            level={"transitions": (DOWN.model_copy(update={"requires": gate}),)},
            below=BELOW,
            triggers=(waits,),
            quests=(quest(FlagSetPattern(key="k")),),
        )
        assert summary(adventure) == [
            (UNFINISHABLE, "review.gate.never_opens", "dungeons[0].levels[0].transitions[0].requires")
        ]

    def test_a_gate_far_behind_a_trigger(self):
        """The quest waits on a flag, and the trigger that sets it needs the vault."""
        adventure = crypt(
            gate=MemberCondition(character_ref="ana"),
            characters=(CharacterSpec(id="ana", name="Ana", class_id="thief"),),
            triggers=(trigger(VAULT, SetFlag(key="lever", value="down")),),
            quests=(quest(FlagSetPattern(key="lever")),),
        )
        assert summary(adventure) == [SHUT_DOOR]

    def test_a_monster_opens_a_gated_door_only_on_the_grid(self):
        """In a tactical battle a monster opens a door whatever its gate asks, so one might open the way."""
        fields = {
            "gate": MemberCondition(character_ref="ana"),
            "characters": (CharacterSpec(id="ana", name="Ana", class_id="thief"),),
            "quests": (quest(VAULT),),
        }
        roamed = crypt(level={"wandering": WanderingSpec()}, **fields)
        assert summary(roamed) == [SHUT_DOOR]
        assert summary(roamed, combat_mode="tactical") == []
        assert summary(crypt(**fields), combat_mode="tactical") == [SHUT_DOOR]
        spawned = (trigger(HOME, SpawnMonsters(template_id="orc", count_fixed=1, distance_feet=30)),)
        assert summary(crypt(triggers=spawned, **fields), combat_mode="tactical") == []


class TestWhatHasToHappenFirst:
    """Each part of the adventure that waits for a condition gives nothing until the condition can hold."""

    WAITS = MemberCondition(character_ref="ana")
    PEOPLE = {"characters": (CharacterSpec(id="ana", name="Ana", class_id="thief"),)}
    JOINS = (trigger(HOME, JoinParty(character_ref="ana"), id="joins"),)

    def check(self, last: TriggerPattern, triggers: tuple[TriggerSpec, ...] = (), **fields) -> None:
        """The quest is dead until somebody joins."""
        adventure = {"quests": (quest(last),), **self.PEOPLE, **fields}
        assert summary(crypt(triggers=triggers, **adventure)) == [OBJECTIVE]
        assert summary(crypt(triggers=(*triggers, *self.JOINS), **adventure)) == []

    def test_a_keyed_encounter(self):
        orcs = KeyedEncounter(monsters=(KeyedMonster(template_id="orc", count_fixed=1),), requires=self.WAITS)
        self.check(MonsterDefeatedPattern(template_id="orc"), vault={"encounter": orcs})

    def test_a_row_of_a_wandering_table(self):
        entry = MonsterEncounterEntry(monster_ids=("orc",))
        row = WanderingRow(roll=1, roll_max=20, name="Orc", count_fixed=1, entry=entry, requires=self.WAITS)
        table = WanderingTable(id="own", label="The crypt", min_level=1, rows=(row,))
        self.check(MonsterDefeatedPattern(template_id="orc"), level={"wandering": WanderingSpec(table=table)})

    @pytest.mark.parametrize("where", ["feature", "use", "gate"])
    def test_a_feature_and_its_use(self, where):
        on_use = {"use": {"shown_when": (self.WAITS,)}, "gate": {"requires": GateSpec(condition=self.WAITS)}}
        use = FeatureUseSpec(label="Pull it", **on_use.get(where, {}))
        shown = {"shown_when": (self.WAITS,)} if where == "feature" else {}
        lever = FeatureSpec(id="lever", kind="custom", description="A lever.", use=use, **shown)
        pulled = FeatureUsedPattern(dungeon_id="crypt", level_number=1, feature_id="lever")
        self.check(pulled, hall={"features": (lever,)})

    def test_the_conditions_of_a_trigger(self):
        told = trigger(HOME, SetFlag(key="k", value=1), conditions=(self.WAITS,))
        self.check(FlagSetPattern(key="k"), triggers=(told,))

    def test_the_conditions_of_a_clause(self):
        waits = {"quests": (quest(HOME, conditions=(self.WAITS,)),)}
        self.check(HOME, **waits)

    @pytest.mark.parametrize("pattern", [MemberLeftPattern, MemberDiedPattern])
    def test_a_character_who_leaves_or_dies(self, pattern):
        self.check(pattern(character_ref="ana"))

    def test_a_valuable_the_party_sells(self):
        ruby = GrantValuable(character_id="@first", kind="gem", value_gp=5, id="ruby")
        found = trigger(MemberJoinedPattern(character_ref="ana"), ruby)
        self.check(TreasureSoldPattern(item_id="ruby"), triggers=(found,))

    def test_every_member_of_a_negated_list(self):
        """`not (A or B)` needs both to be false, and here "not Ana" is what has to be false."""
        both = AnyOfCondition(
            conditions=(self.WAITS.model_copy(update={"negate": True}), flag("k", 1, negate=False)), negate=True
        )
        never = trigger(MonsterDefeatedPattern(template_id="orc"), SetFlag(key="k", value=1))
        self.check(HOME, quests=(quest(HOME, conditions=(both,)),), triggers=(never,))

    def test_what_a_companion_brings(self):
        idol = KNIFE.model_copy(update={"id": "idol"})
        ana = CharacterSpec(id="ana", name="Ana", class_id="thief", item_ids=("idol",))
        held = quest(HOME, conditions=(HasItemCondition(item_id="idol"),))
        self.check(HOME, items=(idol,), characters=(ana,), quests=(held,))

    def test_what_a_hireling_brings(self):
        idol = KNIFE.model_copy(update={"id": "idol"})
        held = {"items": (idol,), "quests": (quest(HOME, conditions=(HasItemCondition(item_id="idol"),)),)}
        assert summary(crypt(**held)) == [OBJECTIVE]
        ana = RetainerCandidate(id="ana", name="Ana", class_id="fighter", item_ids=("idol",))
        town = TownSpec(name="Ford", retainers=TownRetainers(candidates=(ana,)))
        assert summary(crypt(town=town, **held)) == []

    def test_a_monster_of_its_own_that_nothing_places(self):
        """The built-in wandering tables have only built-in monsters."""
        haunt = GOBLIN.model_copy(update={"id": "haunt", "family_id": "haunt"})
        roamed = {"level": {"wandering": WanderingSpec()}, "monsters": (haunt,)}
        assert summary(crypt(quests=(quest(MonsterDefeatedPattern(template_id="haunt")),), **roamed)) == [OBJECTIVE]
        assert summary(crypt(quests=(quest(MonsterDefeatedPattern(template_id="orc")),), **roamed)) == []


DOWN = TransitionSpec(
    kind="stairs_down",
    position=(0, 0),
    to_dungeon_id="crypt",
    to_level_number=2,
    to_position=(0, 0),
    to_facing=Direction.EAST,
)
BELOW = LevelSpec(number=2, width=1, height=1, wandering=QUIET)


class TestTheWayHome:
    """A quest that wins on the return needs a way back to town from wherever completing it takes the party."""

    DEEP = LevelEnteredPattern(dungeon_id="crypt", level_number=2)
    STRANDED = (UNFINISHABLE, "review.quest.no_way_home", "quests[0]")
    UP = DOWN.model_copy(update={"kind": "stairs_up", "to_level_number": 1})
    TO_TOWN = PlaceParty(location=PartyLocation(kind="town"), ends_expedition=True)

    @staticmethod
    def pit(*patterns: TriggerPattern, below: LevelSpec = BELOW, wins_on: str = "return", **fields) -> Adventure:
        """A quest below a stair that leads down and not back up."""
        quests = (quest(*patterns, wins_on=wins_on, **fields.pop("quest", {})), *fields.pop("quests", ()))
        return crypt(level={"transitions": (DOWN,)}, below=below, quests=quests, **fields)

    def test_no_stair_leads_back_up(self):
        assert summary(self.pit(self.DEEP)) == [self.STRANDED]
        assert review(self.pit(self.DEEP))[0].params == {"quest_id": "last"}
        assert summary(self.pit(self.DEEP), "present") == []
        assert summary(self.pit(self.DEEP, below=BELOW.model_copy(update={"transitions": (self.UP,)}))) == []
        assert summary(self.pit(self.DEEP, wins_on="completion")) == []

    def test_what_the_quest_wants_from_below_has_to_come_home_too(self):
        idol = KNIFE.model_copy(update={"id": "idol"})
        cache = FeatureSpec(id="niche", kind="treasure_cache", item_ids=("idol",), cell=(0, 0))
        below = BELOW.model_copy(update={"features": (cache,)})
        wants = (ItemAcquiredPattern(item_id="idol"), HOME)
        assert summary(self.pit(*wants, below=below, items=(idol,))) == [self.STRANDED]

    @pytest.mark.parametrize(
        "way_home",
        [
            {"quest": {"rewards": (TO_TOWN,)}},
            {"triggers": (trigger(DEEP, TO_TOWN),)},
            {"triggers": (trigger(DEEP, ApplyHazard(character_ids=("@party",), effect=TrapEffect(transition=UP))),)},
            {
                "below": BELOW.model_copy(
                    update={
                        "areas": (
                            AreaSpec(
                                id="geyser",
                                cells=((0, 0),),
                                trap=TrapSpec(kind="room", trigger="enter", effect=TrapEffect(transition=UP)),
                            ),
                        )
                    }
                )
            },
        ],
        ids=["reward", "trigger", "hazard", "trap"],
    )
    def test_something_else_brings_the_party_back(self, way_home):
        assert summary(self.pit(self.DEEP, **way_home)) == []

    def test_a_consequence_that_comes_up_only_in_town_is_no_way_home(self):
        placed = trigger(HOME, self.TO_TOWN)
        assert summary(self.pit(self.DEEP, triggers=(placed,))) == [self.STRANDED]
        paid = quest(HOME, rewards=(self.TO_TOWN,), concludes_adventure=False).model_copy(update={"id": "errand"})
        assert summary(self.pit(self.DEEP, quests=(paid,))) == [self.STRANDED]

    def test_a_place_the_party_can_keep_out_of(self):
        """The pit strands a party, and the quest can complete without going down it."""
        assert summary(self.pit(self.DEEP, VAULT, quest={"completion": "any"})) == []

    def test_another_ending_the_party_can_come_home_from(self):
        other = quest(VAULT, wins_on="return").model_copy(update={"id": "other"})
        assert summary(self.pit(self.DEEP, quests=(other,))) == [(NEVER, *self.STRANDED[1:])]


class TestNothingInTheGame:
    @pytest.mark.parametrize(
        ("pattern", "possible"),
        [
            (
                StanceChangedPattern(cause="parley", stance="attacks"),
                StanceChangedPattern(cause="parley", stance="hostile"),
            ),
            (StanceChangedPattern(cause="turn_failed", stance="hostile"), StanceChangedPattern(cause="turn_failed")),
            (StanceChangedPattern(cause="attacked", stance="attacks"), StanceChangedPattern(stance="attacks")),
            (
                StanceChangedPattern(cause="reroll", stance="uncertain"),
                StanceChangedPattern(cause="opened", stance="uncertain"),
            ),
            (
                MemberJoinedPattern(character_ref="ana", kind=MemberKind.RETAINER),
                MemberJoinedPattern(character_ref="ana", kind=MemberKind.COMPANION),
            ),
        ],
    )
    @pytest.mark.parametrize("referee", ["present", "absent"])
    def test_a_pattern_no_event_matches(self, pattern, possible, referee):
        people = {"characters": (CharacterSpec(id="ana", name="Ana", class_id="thief"),)}
        never = (NEVER, "review.pattern.never_matches", "triggers[0].when")
        assert summary(crypt(triggers=(trigger(pattern),), **people), referee) == [never]
        assert summary(crypt(triggers=(trigger(possible),), **people), referee) == []

    @pytest.mark.parametrize("referee", ["present", "absent"])
    def test_night_where_there_is_none(self, referee):
        night = trigger(HOME, conditions=(TimeOfDayCondition(period="night"),))
        always_day = {"dawn_hour": 0, "dusk_hour": 24}
        assert summary(crypt(triggers=(night,), **always_day), referee) == [
            (NEVER, "review.condition.never_holds", "triggers[0].conditions[0]")
        ]
        assert summary(crypt(triggers=(night,)), referee) == []
        day = trigger(HOME, conditions=(TimeOfDayCondition(period="day"),))
        assert summary(crypt(triggers=(day,), **always_day), referee) == []
        # A day that ends at midnight still has a night before its dawn.
        assert summary(crypt(triggers=(night,), dawn_hour=6, dusk_hour=24), referee) == []
        late = crypt(quests=(quest(HOME, conditions=night.conditions),), dawn_hour=6, dusk_hour=24)
        assert summary(late, referee) == []

    @pytest.mark.parametrize("referee", ["present", "absent"])
    @pytest.mark.parametrize(
        ("period", "negate", "around", "night"),
        [
            ("night", False, False, True),
            ("night", True, False, False),
            ("night", False, True, False),
            ("night", True, True, True),
            ("day", False, False, False),
            ("day", True, False, True),
            ("day", False, True, True),
            ("day", True, True, False),
        ],
    )
    def test_what_waits_for_night(self, referee, period, negate, around, night):
        listed = AnyOfCondition(conditions=(TimeOfDayCondition(period=period, negate=negate),), negate=around)
        adventure = crypt(triggers=(trigger(HOME, conditions=(listed,)),), dawn_hour=0, dusk_hour=24)
        place = "triggers[0].conditions[0].conditions[0]"
        assert summary(adventure, referee) == ([(NEVER, "review.condition.never_holds", place)] if night else [])


class TestTextForAReferee:
    NOTES = {"referee_notes": "The mayor is a doppelganger."}

    @pytest.mark.parametrize("place", ["town", "dungeon", "level", "area", "feature"])
    def test_notes_with_nothing_beside_them(self, place):
        def build(**text) -> tuple[Adventure, str]:
            if place == "town":
                return crypt(town=TownSpec(name="Ford", **text)), "town.referee_notes"
            if place == "dungeon":
                plain = crypt()
                dungeon = plain.dungeons[0].model_copy(update=text)
                return plain.model_copy(update={"dungeons": (dungeon,)}), "dungeons[0].referee_notes"
            if place == "level":
                return crypt(level=text), "dungeons[0].levels[0].referee_notes"
            if place == "area":
                return crypt(vault=text), "dungeons[0].levels[0].areas[1].referee_notes"
            chest = FeatureSpec(id="chest", kind="treasure_cache", **text)
            return crypt(vault={"features": (chest,)}), "dungeons[0].levels[0].areas[1].features[0].referee_notes"

        adventure, location = build(**self.NOTES)
        assert summary(adventure) == [(REFEREE, "review.text.referee_only", location)]
        assert review(adventure)[0].params == {"field": "referee_notes"}
        assert summary(adventure, "present") == []
        assert summary(build(description="Something to see.", **self.NOTES)[0]) == []

    def test_what_else_the_players_read_in_an_area(self):
        orcs = KeyedEncounter(monsters=(KeyedMonster(template_id="orc", count_fixed=1),), description="They dice.")
        assert summary(crypt(vault={"encounter": orcs, **self.NOTES})) == []
        chest = FeatureSpec(id="chest", kind="treasure_cache", description="A chest.")
        assert summary(crypt(vault={"features": (chest,), **self.NOTES})) == []

    def test_what_else_the_players_read_in_a_town(self):
        def town(**fields) -> list[tuple[str, str, str]]:
            return summary(crypt(town=TownSpec(name="Ford", **self.NOTES, **fields)))

        assert town(features=(FeatureSpec(id="well", kind="custom", description="A well."),)) == []
        assert town(offered_services=(TownServiceSpec(kind="temple", name="The White Hart"),)) == []
        assert town(services=("smith",)) == []
        assert len(town(services=(" ",))) == 1
        assert len(town(features=(FeatureSpec(id="well", kind="custom"),))) == 1

    @pytest.mark.parametrize("text", ["sprung_text", "found_text"])
    def test_what_the_players_read_about_a_trap(self, text):
        room = TrapSpec(kind="room", trigger="enter", effect=TrapEffect(damage_dice="1d6"))
        chest = TrapSpec(kind="treasure", trigger="open", effect=TrapEffect(damage_dice="1d6"))

        def codes(told: dict[str, str]) -> list[str]:
            trap, chest_trap = room.model_copy(update=told), chest.model_copy(update=told)
            feature = FeatureSpec(id="chest", kind="treasure_cache", trap=chest_trap, **self.NOTES)
            return [location for _, _, location in summary(crypt(hall={"trap": trap, **self.NOTES}))] + [
                location for _, _, location in summary(crypt(vault={"features": (feature,)}))
            ]

        assert len(codes({})) == 2
        assert codes({text: "A dart flies out."}) == []

    def test_what_else_the_players_read_about_a_feature(self):
        def codes(**fields) -> int:
            feature = FeatureSpec(id="chest", **{"kind": "treasure_cache", **fields}, **self.NOTES)
            return len(review(crypt(vault={"features": (feature,)})))

        assert codes() == 1
        assert codes(description_emptied="An empty chest.") == 0
        assert codes(kind="custom", use=FeatureUseSpec(label="Pull it")) == 0

    def test_the_adventures_background(self):
        section = RefereeSection(kind="background", title="Background", text="Long ago.")
        adventure = crypt(referee_sections=(section,))
        assert summary(adventure) == [(REFEREE, "review.text.referee_only", "referee_sections")]
        assert summary(crypt(referee_sections=(section,), description="A crypt.")) == []
        assert summary(crypt(referee_sections=(section,), hooks=("A letter comes.",))) == []

    def test_a_trigger_that_tells_only_a_referee(self):
        fired = NarrativeBlock(fired="The wall slides back.")
        location = (REFEREE, "review.text.referee_only", "triggers[0].narrative.fired")
        assert summary(crypt(triggers=(trigger(VAULT, narrative=fired),))) == [location]
        both = NarrativeBlock(fired="The wall slides back.", journal="Stone grinds on stone.")
        assert summary(crypt(triggers=(trigger(VAULT, narrative=both),))) == []

    def test_a_trigger_on_an_act_with_a_text_of_its_own(self):
        def build(**fields) -> Adventure:
            lever = FeatureSpec(
                id="lever", kind="custom", description="A lever.", use=FeatureUseSpec(label="Pull it", **fields)
            )
            pulled = FeatureUsedPattern(dungeon_id="crypt", level_number=1, feature_id="lever")
            told = trigger(pulled, narrative=NarrativeBlock(fired="The wall slides back."))
            return crypt(hall={"features": (lever,)}, triggers=(told,))

        assert len(review(build())) == 1
        assert summary(build(narrative=NarrativeBlock(success="Stone grinds on stone."))) == []

    def test_the_roster_has_no_text_for_players_to_miss(self):
        assert summary(crypt(roster=(RosterEntry(id="mayor", name="Mayor Ash", **self.NOTES),))) == []

    def test_a_trap_that_waits_for_a_ruling(self):
        assert summary(crypt(hall={"trap": HALL_TRAP})) == [
            (REFEREE, "review.trap.needs_ruling", "dungeons[0].levels[0].areas[0].trap.effect.manual")
        ]
        told = HALL_TRAP.model_copy(update={"sprung_text": "A cold wind takes your names. Make up new ones."})
        assert summary(crypt(hall={"trap": told})) == []
        rolled = TrapSpec(
            kind="room",
            trigger="enter",
            effect=TrapEffect(save=SaveSpec(category=SaveCategory.DEATH), damage_dice="1d6"),
        )
        assert summary(crypt(hall={"trap": rolled})) == []
        blank = rolled.model_copy(update={"effect": rolled.effect.model_copy(update={"manual": " "})})
        assert summary(crypt(hall={"trap": blank})) == []

    def test_a_hazard_that_waits_for_a_ruling(self):
        hazard = ApplyHazard(character_ids=("@party",), effect=HALL_TRAP.effect)
        assert summary(crypt(triggers=(trigger(HOME, hazard),))) == [
            (REFEREE, "review.trap.needs_ruling", "triggers[0].consequences[0].effect.manual")
        ]
        told = hazard.model_copy(update={"text": "A cold wind takes your names."})
        fired = NarrativeBlock(fired="They forget.")
        assert summary(crypt(triggers=(trigger(HOME, told, narrative=fired),))) == []


class TestTheRestForAReferee:
    def test_a_disguised_character(self):
        plain = CharacterSpec(id="ana", name="Ana", class_id="thief")
        disguised = plain.model_copy(update={"appears_as": "fighter"})
        assert summary(crypt(characters=(disguised,))) == [
            (NEVER, "review.character.disguise_ignored", "characters[0].appears_as")
        ]
        assert summary(crypt(characters=(disguised,)), "present") == []
        assert summary(crypt(characters=(plain,))) == []

    @pytest.mark.parametrize(
        ("spell", "applied"),
        # The session lifts curses itself, though the spell's data marks it manual.
        [("esp", False), ("fire_ball", True), ("remove_curse_mu", True)],
    )
    def test_a_scroll_whose_spell_osrlib_doesnt_apply(self, spell, applied):
        scroll = MagicItemSpec(template_id="spell_scroll_1", spell_ids=(spell,))
        cache = FeatureSpec(id="niche", kind="treasure_cache", magic_items=(scroll,))
        place = "dungeons[0].levels[0].areas[1].features[0].magic_items[0].spell_ids[0]"
        found = [] if applied else [(REFEREE, "review.spell.not_applied", place)]
        assert summary(crypt(vault={"features": (cache,)})) == found
        grant = GrantItem(character_id="@first", item_id="spell_scroll_1", spell_ids=(spell,))
        granted = summary(crypt(triggers=(trigger(HOME, grant),)))
        assert [location for _, _, location in granted] == (
            [] if applied else ["triggers[0].consequences[0].spell_ids[0]"]
        )

    def test_a_spell_whose_other_form_osrlib_applies(self):
        spells = load_spells()
        esp, fire_ball = spells.get("esp"), spells.get("fire_ball")
        other = ReversedForm(name="Not ESP", description="It burns.", modes=fire_ball.modes)
        assert not review_module._applied(esp)
        assert review_module._applied(esp.model_copy(update={"reversed_form": other}))

    HAUNT = GOBLIN.model_copy(update={"id": "haunt", "name": "Haunt", "family_id": "haunt", "player_intro": ""})
    FINDING = (REFEREE, "review.monster.no_player_text", "monsters[0]")

    def test_a_monster_of_the_adventures_own(self):
        lines = (KeyedMonster(template_id="haunt", count_fixed=1),)
        assert summary(crypt(monsters=(self.HAUNT,))) == []  # Nothing places it.
        keyed = {"encounter": KeyedEncounter(monsters=lines)}
        assert summary(crypt(monsters=(self.HAUNT,), vault=keyed)) == [self.FINDING]
        assert summary(crypt(monsters=(self.HAUNT,), vault=keyed), "present") == []
        described = {"encounter": KeyedEncounter(monsters=lines, description="A cold light hangs here.")}
        assert summary(crypt(monsters=(self.HAUNT,), vault=described)) == []
        shown = self.HAUNT.model_copy(update={"player_intro": "A cold light."})
        assert summary(crypt(monsters=(shown,), vault=keyed)) == []

    def test_one_that_wanders_or_that_a_trigger_brings(self):
        row = WanderingRow(
            roll=1, roll_max=20, name="Haunt", count_fixed=1, entry=MonsterEncounterEntry(monster_ids=("haunt",))
        )
        table = WanderingTable(id="own", label="The crypt", min_level=1, rows=(row,))
        wandering = {"wandering": WanderingSpec(table=table)}
        assert summary(crypt(monsters=(self.HAUNT,), level=wandering)) == [self.FINDING]
        spawn = SpawnMonsters(template_id="haunt", count_fixed=1, distance_feet=30)
        assert summary(crypt(monsters=(self.HAUNT,), triggers=(trigger(VAULT, spawn),))) == [self.FINDING]
        journal = NarrativeBlock(journal="A cold light gathers.")
        assert summary(crypt(monsters=(self.HAUNT,), triggers=(trigger(VAULT, spawn, narrative=journal),))) == []
        met = trigger(EncounterStartedPattern(template_id="haunt"), id="met", narrative=journal)
        assert summary(crypt(monsters=(self.HAUNT,), level=wandering, triggers=(met,))) == []
        anything = trigger(EncounterStartedPattern(), id="met", narrative=journal)
        assert summary(crypt(monsters=(self.HAUNT,), level=wandering, triggers=(anything,))) == []

    def test_one_whose_room_describes_it_at_times(self):
        lines = (KeyedMonster(template_id="haunt", count_fixed=1),)
        variant = DescriptionVariant(condition=TimeOfDayCondition(period="night"), text="A cold light hangs here.")
        keyed = KeyedEncounter(monsters=lines, description_when=(variant,))
        assert summary(crypt(monsters=(self.HAUNT,), vault={"encounter": keyed})) == []

    def test_one_that_a_quest_brings(self):
        """The rewards of a quest that wins on completion come after the last thing anybody meets."""

        def build(**fields) -> Adventure:
            spawn = SpawnMonsters(template_id="haunt", count_fixed=1, distance_feet=30)
            return crypt(monsters=(self.HAUNT,), quests=(quest(VAULT, rewards=(spawn,), **fields),))

        assert summary(build(concludes_adventure=False)) == [self.FINDING]
        assert summary(build(concludes_adventure=False, narrative=NarrativeBlock(completion="A light."))) == []
        assert summary(build(wins_on="return")) == [self.FINDING]
        assert summary(build()) == []

    def test_what_its_sentence_says(self):
        keyed = {"encounter": KeyedEncounter(monsters=(KeyedMonster(template_id="haunt", count_fixed=1),))}
        described = crypt(monsters=(self.HAUNT,), vault={"description": "A cold light hangs here.", **keyed})
        assert [format_finding(finding) for finding in review(described)] == [
            "The monster haunt has no text of its own for the players."
        ]

    def test_one_in_disguise_shows_the_text_of_what_it_appears_as(self):
        lines = (KeyedMonster(template_id="mimic", count_fixed=1),)
        as_goblin = self.HAUNT.model_copy(update={"id": "mimic", "appears_as": "goblin"})
        keyed = {"encounter": KeyedEncounter(monsters=lines)}
        assert summary(crypt(monsters=(as_goblin,), vault=keyed)) == []
        as_haunt = as_goblin.model_copy(update={"appears_as": "haunt"})
        assert summary(crypt(monsters=(self.HAUNT, as_haunt), vault=keyed)) == [self.FINDING]


def broken_everywhere() -> Adventure:
    return crypt(
        gate=flag(),
        hall={"trap": HALL_TRAP, "referee_notes": "Cold."},
        characters=(CharacterSpec(id="ana", name="Ana", class_id="thief", appears_as="fighter"),),
        triggers=(trigger(StanceChangedPattern(cause="parley", stance="attacks")),),
        quests=(quest(VAULT, MonsterDefeatedPattern(template_id="orc")),),
    )


class TestOnAMap:
    """An adventure that bundles its setting: what the setting has counts, and its texts are read."""

    REGION = RegionSpec(rows=("PP",), legend={"P": "clear"})
    PATRON = FeatureSpec(id="patron", kind="custom", name="Patron", use=FeatureUseSpec(label="Ask"))
    PLACED = AdventurePlacement(town="alder", dungeons={"crypt": SitePlacement(at="0201")})

    def on_a_map(self, placement: AdventurePlacement = PLACED, town: dict | None = None, **fields) -> dict:
        alder = SettingTown(id="alder", at="0101", town=TownSpec(name="Alder", **(town or {})))
        setting = Setting(**{"id": "vale", "name": "Vale", "region": self.REGION, "towns": (alder,), **fields})
        return {"setting": setting, "placement": placement}

    def test_a_dungeon_with_no_place(self):
        omitted = crypt(**self.on_a_map(AdventurePlacement(town="alder")))
        finding = (NEVER, "review.dungeon.not_placed", "dungeons[0]")
        assert summary(omitted, "present") == summary(omitted) == [finding]
        assert review(omitted)[0].params == {"dungeon_id": "crypt"}
        assert summary(crypt(**self.on_a_map())) == []

    def test_a_dungeon_across_the_water(self):
        """The party can walk around the first water, and not past the second."""
        rows, legend = ("PWPWP", "PPPWP", "PPPWP"), {"P": "clear", "W": "water"}
        remote = (REFEREE, "review.dungeon.hard_to_find", "placement.dungeons.crypt")
        cut_off = (NEVER, "review.dungeon.cut_off", "placement.dungeons.crypt")
        for at, expected in (("0301", [remote]), ("0501", [cut_off])):
            placement = AdventurePlacement(town="alder", dungeons={"crypt": SitePlacement(at=at)})
            adventure = crypt(**self.on_a_map(placement, region=RegionSpec(rows=rows, legend=legend)))
            assert summary(adventure, "present") == summary(adventure) == expected
        assert review(adventure)[0].params == {"dungeon_id": "crypt"}

    def test_a_lost_party_has_nothing_to_guide_it_to_a_dungeon(self):
        def placed(*, row="PPPPP", guided_when=(), **fields):
            placement = AdventurePlacement(
                town="alder", dungeons={"crypt": SitePlacement(at="0402")}, guided_when=guided_when
            )
            legend = {"P": "clear", "S": "settled", "W": "water"}
            region = RegionSpec(rows=(row,) * 3, legend=legend, **fields)
            return crypt(**self.on_a_map(placement, region=region))

        tor = HexSpec(at="0202", name="Crow Tor", landmark_range=0)
        (finding,) = review(placed(places=(tor,)))
        assert (finding.severity, finding.code) == (REFEREE, "review.dungeon.hard_to_find")
        assert finding.location == "placement.dungeons.crypt" and finding.params == {"dungeon_id": "crypt"}
        assert "a landmark, a route, or a guide" in format_finding(finding)
        assert not review(placed(places=(tor.model_copy(update={"landmark_range": 1}),)))
        assert not review(placed(routes=(RouteSpec(kind="river", path=("0202", "0302")),)))
        assert not review(placed(guided_when=(HasItemCondition(item_id="torch"),)))
        assert not review(placed(row="SSSSWP")), "only settled land is reachable from home"

    def test_a_setting_reads_its_own_flags(self):
        """The adventure's `idol_returned` is the setting's `grateful`, which the adventure has no other name for."""
        placement = AdventurePlacement(town="alder", dungeons=self.PLACED.dungeons, flags={"idol_returned": "grateful"})
        patron = self.PATRON.model_copy(update={"shown_when": (flag("grateful", True),)})
        fields = {
            "triggers": (trigger(HOME, SetFlag(key="idol_returned", value=True)),),
            "quests": (quest(FeatureUsedPattern(feature_id="patron")),),
        }
        assert summary(crypt(**fields, **self.on_a_map(placement, town={"features": (patron,)}))) == []
        # One of the adventure's own features reads the adventure's flags, and nothing sets this one.
        own = TownSpec(name="Ford", features=(patron,))
        assert [code for _, code, _ in summary(crypt(town=own, **fields, **self.on_a_map(placement)))] == [
            OBJECTIVE[1],
            "review.flag.never_set",
        ]

    def test_what_a_placement_ignores_or_replaces(self):
        night = DescriptionVariant(condition=TimeOfDayCondition(period="night"), text="Dark.")
        unset = DescriptionVariant(condition=flag("nobody_sets_it"), text="Changed.")
        own_town = TownSpec(name="Ford", referee_notes="Unread.", description_when=(unset,), features=(self.PATRON,))
        replaced = self.PATRON.model_copy(
            update={"use": None, "referee_notes": "Unread.", "description_when": (night,)}
        )
        on_a_map = self.on_a_map(town={"features": (replaced,)}, dawn_hour=0, dusk_hour=24)
        assert summary(crypt(town=own_town, **on_a_map)) == []

    def test_what_the_setting_has_can_win_the_adventure(self):
        lever = AdventurePlacement(town="alder", dungeons=self.PLACED.dungeons, flags={"lever": "bridge_down"})
        on_a_map = self.on_a_map(lever, town={"features": (self.PATRON,)})
        wins = quest(FeatureUsedPattern(feature_id="patron"), VAULT, MonsterDefeatedPattern(template_id="orc"))
        assert summary(crypt(gate=flag(), quests=(wins,), **on_a_map)) == []
        # A pattern still waits for the adventure to set the flag, because taking the setting's value is no event.
        waits = crypt(quests=(quest(FlagSetPattern(key="lever")),), **on_a_map)
        assert [code for _, code, _ in summary(waits)] == [OBJECTIVE[1], "review.flag.never_set"]

    def test_a_feature_of_each_town_can_win_the_adventure(self):
        towns = tuple(
            SettingTown(id=town_id, at=at, town=TownSpec(name="Town", features=(self.PATRON,)))
            for town_id, at in (("alder", "0101"), ("bell", "0201"))
        )
        asked = [FeatureUsedPattern(feature_id="patron", town_id=town_id) for town_id in (None, "alder", "bell")]
        assert summary(crypt(quests=(quest(*asked),), **self.on_a_map(towns=towns))) == []

    def test_the_settings_own_flags_texts_and_monsters(self):
        haunt = GOBLIN.model_copy(update={"id": "haunt", "player_intro": ""})
        entry = MonsterEncounterEntry(monster_ids=("haunt",))
        row = WanderingRow(roll=1, roll_max=20, name="Haunts", count_fixed=1, entry=entry)
        table = WanderingTable(id="moor", label="The moor", die="1d20", min_level=1, rows=(row,))
        region = self.REGION.model_copy(
            update={
                "places": (HexSpec(at="0201", name="Tor", referee_notes="Hollow."),),
                "zones": (ZoneSpec(id="moor", hexes=("0201",), table=table),),
            }
        )
        grateful = DescriptionVariant(condition=flag("grateful", True), text="Bells ring.")
        night = DescriptionVariant(condition=TimeOfDayCondition(period="night"), text="Dark.")
        on_a_map = self.on_a_map(
            town={"description_when": (grateful, night)}, region=region, monsters=(haunt,), dawn_hour=0, dusk_hour=24
        )
        own_town = TownSpec(name="Ford", referee_notes="Nobody reads this on a map.")
        assert summary(crypt(town=own_town, **on_a_map)) == [
            (NEVER, "review.condition.never_holds", "setting.towns[0].town.description_when[1].condition"),
            (REFEREE, "review.text.referee_only", "setting.region.places[0].referee_notes"),
            (REFEREE, "review.monster.no_player_text", "setting.monsters[0]"),
        ]


class TestTheResult:
    def test_the_order_is_severity_and_then_the_document(self):
        assert summary(broken_everywhere()) == [
            SHUT_DOOR,
            (UNFINISHABLE, "review.quest.objective_never_completes", "quests[0].objectives[1]"),
            (NEVER, "review.flag.never_set", SHUT_DOOR[2] + ".condition"),
            (NEVER, "review.pattern.never_matches", "triggers[0].when"),
            (NEVER, "review.character.disguise_ignored", "characters[0].appears_as"),
            (REFEREE, "review.text.referee_only", "dungeons[0].levels[0].areas[0].referee_notes"),
            (REFEREE, "review.trap.needs_ruling", "dungeons[0].levels[0].areas[0].trap.effect.manual"),
        ]

    def test_the_same_every_time_and_the_adventure_is_untouched(self):
        adventure = broken_everywhere()
        before = adventure.model_dump_json()
        assert review(adventure) == review(adventure)
        reloaded = Adventure.model_validate_json(before)
        assert review(reloaded) == review(adventure)
        assert adventure.model_dump_json() == before

    def test_a_referee_leaves_only_what_no_referee_can_make_happen(self):
        assert summary(broken_everywhere(), "present") == [(NEVER, "review.pattern.never_matches", "triggers[0].when")]

    def test_a_finding_loads_from_its_dump(self):
        for finding in review(broken_everywhere()):
            document = json.loads(finding.model_dump_json())
            assert document["location"] == finding.location
            assert ReviewFinding.model_validate(document) == finding

    def test_an_adventure_that_doesnt_validate(self):
        with pytest.raises(ContentValidationError, match="adventure validation failed"):
            review(crypt(quests=(quest(MonsterDefeatedPattern(template_id="no_such_thing")),)))

    def test_past_the_limit_the_review_says_so_and_keeps_its_other_findings(self, monkeypatch):
        monkeypatch.setattr(review_module, "ROUTE_SEARCH_LIMIT", 3)
        assert summary(broken_everywhere())[0] == (NOT_CHECKED, "review.search.incomplete", "quests[0]")
        assert review(broken_everywhere())[0].params == {"limit": 3}
        assert [code for _, code, _ in summary(broken_everywhere())] == [
            "review.search.incomplete",
            "review.flag.never_set",
            "review.pattern.never_matches",
            "review.character.disguise_ignored",
            "review.text.referee_only",
            "review.trap.needs_ruling",
        ]

    def test_whatever_the_limit_the_search_answers_or_says_it_didnt(self, monkeypatch):
        """A higher limit goes from no answer, to what is dead, to which gate is the reason, with no half answer."""
        whole = summary(broken_everywhere())
        others = [finding for finding in whole if finding[0] != UNFINISHABLE]
        dead = [(*OBJECTIVE[:2], f"quests[0].objectives[{index}]") for index in range(2)]
        stages = [[(NOT_CHECKED, "review.search.incomplete", "quests[0]"), *others], [*dead, *others], whole]
        reached = []
        for limit in range(1, 60):
            monkeypatch.setattr(review_module, "ROUTE_SEARCH_LIMIT", limit)
            reached.append(stages.index(summary(broken_everywhere())))
        assert set(reached) == {0, 1, 2}
        assert reached == sorted(reached)

    @staticmethod
    def past_a_shut_stair(*quests: QuestSpec) -> Adventure:
        """A first level the search finishes, and more cells below its shut stair than the search may visit."""
        side = 60
        edges = {
            edge_key((x, y), direction): Edge(kind=EdgeKind.OPEN)
            for x in range(side)
            for y in range(side)
            for direction, inside in ((Direction.EAST, x + 1 < side), (Direction.SOUTH, y + 1 < side))
            if inside
        }
        levels = []
        for number in range(1, 31):
            down = DOWN.model_copy(
                update={
                    "position": (side - 1, side - 1),
                    "to_level_number": number + 1,
                    "requires": GateSpec(condition=flag()) if number == 1 else None,
                }
            )
            levels.append(
                LevelSpec(
                    number=number,
                    width=side,
                    height=side,
                    entrance=(0, 0) if number == 1 else None,
                    wandering=QUIET,
                    edges=edges,
                    transitions=(down,) if number < 30 else (),
                )
            )
        crypt_below = DungeonSpec(id="crypt", levels=tuple(levels))
        return Adventure(name="The Crypt", town=TownSpec(name="Ford"), dungeons=(crypt_below,), quests=quests)

    @pytest.mark.slow
    def test_an_adventure_too_large_only_for_blaming_a_gate(self):
        """The search knows before it goes past the gate whether the adventure can be finished."""
        deep = quest(LevelEnteredPattern(dungeon_id="crypt", level_number=30))
        unset = (NEVER, "review.flag.never_set", "dungeons[0].levels[0].transitions[0].requires.condition")
        assert summary(self.past_a_shut_stair(deep)) == [OBJECTIVE, unset]
        other = quest(HOME).model_copy(update={"id": "other"})
        assert summary(self.past_a_shut_stair(deep, other)) == [unset, (NEVER, *OBJECTIVE[1:])]

    def test_an_incomplete_search_names_the_first_quest_that_ends_the_adventure(self, monkeypatch):
        monkeypatch.setattr(review_module, "ROUTE_SEARCH_LIMIT", 1)
        errand = quest(HOME, concludes_adventure=False).model_copy(update={"id": "errand"})
        assert summary(crypt(quests=(errand, quest(HOME)))) == [(NOT_CHECKED, "review.search.incomplete", "quests[1]")]

    def test_a_grid_is_never_walked_past_what_is_drawn(self):
        """A level can say it's a billion cells wide. Only the cells the party can reach count."""
        wide = crypt(quests=(quest(VAULT),))
        level = wide.dungeons[0].levels[0].model_copy(update={"width": 10**9, "height": 10**9})
        dungeon = wide.dungeons[0].model_copy(update={"levels": (level,)})
        assert summary(wide.model_copy(update={"dungeons": (dungeon,)})) == []


class TestTheCostOfTheSearch:
    """The search counts what it does, so these count steps and never time."""

    @staticmethod
    def play(adventure: Adventure) -> review_module._Play:
        validate_adventure(adventure, MONSTERS, EQUIPMENT)
        play = review_module._Play(adventure, Ruleset(referee="absent"))
        play.run()
        return play

    @staticmethod
    def chain(length: int, *consequences: Command) -> list[TriggerSpec]:
        """Triggers that set each other off, each listed before the one that sets it off."""
        links = [
            trigger(
                FlagSetPattern(key=f"f{index}"),
                SetFlag(key=f"f{index + 1}", value=1),
                *(command.model_copy(update={"value": 3 * index}) for command in consequences),
                id=f"t{index}",
            )
            for index in range(length)
        ]
        return [*reversed(links), trigger(HOME, SetFlag(key="f0", value=1), id="start")]

    @staticmethod
    def waits_for(count: int) -> TriggerSpec:
        values = tuple(flag("r", 10_000_000 + index) for index in range(count))
        return trigger(HOME, id="waits", conditions=(AnyOfCondition(conditions=values),))

    def test_many_conditions_on_one_flag_that_many_rolls_write(self):
        size = 2_000
        rolls = [RollFlag(key="r", expression=f"1d4+{10 * index + 1}") for index in range(size)]
        triggers = (*self.chain(430), trigger(HOME, *rolls, id="rolls"), self.waits_for(size))
        play = self.play(crypt(triggers=triggers, quests=(quest(FlagSetPattern(key="f430")),)))
        assert not play.gave_up
        assert ("completed", 0) in play.facts
        assert play.steps < 4 * size

    def test_the_numbers_of_a_flag_merge_and_count(self):
        counted: list[int] = []
        flags = review_module._FlagWrites(counted.append)
        for value in range(100):
            flags.add(SetFlag(key="k", value=value), -1)
        counted.clear()
        flags.add(RollFlag(key="k", expression="1d100"), -1)
        assert counted == [1]
        # Numbers that need different gates stay apart, and a lookup counts each it reads.
        for value in range(100):
            flags.add(SetFlag(key="gated", value=value), value)
        counted.clear()
        assert flags.at_least("gated", 40) == 40
        assert sum(counted) >= 60

    def test_rooms_that_each_unlock_the_next(self):
        rooms = 460
        edges = {
            edge_key((x, 0), Direction.EAST): Edge(
                kind=EdgeKind.DOOR, door=DoorSpec(requires=GateSpec(condition=flag(f"g{x}", 1)))
            )
            for x in range(rooms)
        }
        areas = tuple(AreaSpec(id=f"a{x}", cells=((x, 0),)) for x in range(rooms + 1))
        level = LevelSpec(
            number=1, width=rooms + 1, height=1, entrance=(0, 0), wandering=QUIET, edges=edges, areas=areas
        )

        def enter(x: int) -> AreaEnteredPattern:
            return AreaEnteredPattern(dungeon_id="crypt", level_number=1, area_id=f"a{x}")

        adventure = Adventure(
            name="The Crypt",
            town=TownSpec(name="Ford"),
            dungeons=(DungeonSpec(id="crypt", levels=(level,)),),
            triggers=tuple(trigger(enter(x), SetFlag(key=f"g{x}", value=1), id=f"t{x}") for x in range(rooms)),
            quests=(quest(enter(rooms)),),
        )
        play = self.play(adventure)
        assert not play.gave_up
        assert ("completed", 0) in play.facts
        assert play.steps < 12 * rooms

    def test_conditions_met_one_at_a_time(self):
        """A trigger keeps the conditions it has met, and doesn't start over at each new one."""
        size = 300
        waits = trigger(HOME, id="waits", conditions=tuple(flag(f"f{index}", 1) for index in range(size)))
        play = self.play(crypt(triggers=(waits, *self.chain(size)), quests=(quest(HOME),)))
        assert play.steps < 12 * size

    def test_a_document_that_would_take_long_stops_at_the_limit(self):
        """Each of 200 writes of one flag brings 2,000 conditions back for another look."""
        triggers = (self.waits_for(2_000), *self.chain(200, SetFlag(key="r", value=0)))
        adventure = crypt(triggers=triggers, quests=(quest(FlagSetPattern(key="f200")),))
        play = self.play(adventure)
        assert play.gave_up
        assert play.steps == ROUTE_SEARCH_LIMIT + 1
        assert summary(adventure)[0] == (NOT_CHECKED, "review.search.incomplete", "quests[0]")

    def test_a_character_who_joins_many_times(self):
        """Only the first join brings anything, and the search counts what it reads."""
        ana = CharacterSpec(id="ana", name="Ana", class_id="thief", item_ids=("rope",) * 60_000)
        joins = trigger(HOME, *[JoinParty(character_ref="ana")] * 9_000)
        play = self.play(crypt(characters=(ana,), triggers=(joins,), quests=(quest(HOME),)))
        assert not play.gave_up
        assert 60_000 < play.steps < 60_100

    def test_a_gate_with_many_conditions_that_opens_late(self, monkeypatch):
        """A retest that stops at the first condition doesn't go through the others, which no step would count."""
        prepared = []
        conditions = review_module._Play._conditions

        def spy(play: review_module._Play, given: tuple[ConditionSpec, ...]):
            prepared.append(len(given))
            return conditions(play, given)

        monkeypatch.setattr(review_module._Play, "_conditions", spy)
        gate = GateSpec(conditions=(flag("r", -1), *(flag("s", 1) for _ in range(500))))
        triggers = tuple(self.chain(100, SetFlag(key="r", value=0)))
        play = self.play(crypt(door=DoorSpec(requires=gate), triggers=triggers, quests=(quest(HOME),)))
        assert not play.gave_up
        assert sum(prepared) < 1_000

    def test_every_character_a_pattern_reads_counts(self):
        people = tuple(CharacterSpec(id=f"c{index}", name="Ana", class_id="thief") for index in range(50))
        waits = tuple(trigger(MemberJoinedPattern(kind=MemberKind.COMPANION), id=f"t{index}") for index in range(50))
        play = self.play(crypt(characters=people, triggers=waits, quests=(quest(HOME),)))
        assert play.steps >= 50 * 50

    def test_a_pattern_counts(self):
        """A trigger costs the test, its pattern, and each fact the pattern reads."""
        without, town = self.play(crypt()), self.play(crypt(triggers=(trigger(HOME),)))
        area = self.play(crypt(triggers=(trigger(HOME), trigger(VAULT, id="u"))))
        slain = MonsterDefeatedPattern(template_id="orc")
        orc = self.play(crypt(triggers=(trigger(HOME), trigger(slain, id="u"))))
        assert town.steps - without.steps == 2
        assert area.steps - town.steps == 3
        assert orc.steps - town.steps == 4

    def test_what_nothing_new_can_change_isnt_tested_again(self):
        """A thousand triggers wait for something else while a chain runs beside them."""
        others = [trigger(MonsterDefeatedPattern(template_id="orc"), id=f"o{index}") for index in range(1_000)]
        play = self.play(crypt(triggers=(*others, *self.chain(400)), quests=(quest(HOME),)))
        assert play.steps < 10_000


class TestTheFormatter:
    SAMPLE = {
        "limit": 100_000,
        "quest_id": "last",
        "objective_id": "o0",
        "key": "lever",
        "value": 3,
        "pattern_type": "stance_changed",
        "character_id": "ana",
        "field": "referee_notes",
        "item_id": "spell_scroll_1",
        "spell_id": "esp",
        "monster_id": "haunt",
        "dungeon_id": "crypt",
    }

    def test_every_code_has_a_text(self):
        assert list(_FINDINGS) == list(get_args(FindingCode))

    @pytest.mark.parametrize("code", get_args(FindingCode))
    def test_it_is_one_sentence(self, code):
        finding = ReviewFinding(code=code, severity=NEVER, path=("quests", 0), params=self.SAMPLE)
        line = format_finding(finding)
        assert line.endswith(".") and "\n" not in line and "None" not in line

    def test_the_params_each_code_has_are_enough(self):
        for finding in review(broken_everywhere()):
            assert format_finding(finding)


class TestTheUnions:
    """The search decides what each condition, pattern, and consequence means for it, so none goes unnoticed."""

    @staticmethod
    def members(annotation: object) -> set[type]:
        union, *_ = get_args(annotation)
        return set(get_args(union))

    def test_every_condition(self):
        assert self.members(ConditionSpec) - {AnyOfCondition} == set(review_module._CONDITIONS)

    def test_every_pattern(self):
        assert self.members(TriggerPattern) == set(review_module._PATTERNS)

    def test_every_consequence(self):
        assert self.members(ConsequenceCommand) == set(review_module._CONSEQUENCES) | review_module._NO_CONSEQUENCE
        assert not set(review_module._CONSEQUENCES) & review_module._NO_CONSEQUENCE

    def test_only_a_consequence_or_a_referee_does_what_the_search_waits_for(self):
        """If players could send one of these, the search would have to count it as always possible."""
        assert all(cls.command_kind is CommandKind.REFEREE for cls in review_module._CONSEQUENCES)


def _builders() -> list:
    """Every function in the shared fixtures that builds an adventure from no arguments."""
    found = [
        builder
        for _, builder in inspect.getmembers(crawl_fixtures, inspect.isfunction)
        if builder.__module__ == crawl_fixtures.__name__
        and inspect.signature(builder).return_annotation is Adventure
        and all(p.default is not p.empty for p in inspect.signature(builder).parameters.values())
    ]
    return [*found, hold_adventure, build_module_text_adventure, leaky_quest_adventure]


def _saved() -> list[Path]:
    saves = sorted((REPO / "tests" / "saves").glob("*.json"))
    return [path for path in saves if "adventure" in json.loads(path.read_text(encoding="utf-8")).get("payload", {})]


# What the review says about the adventures in the repository, for a table with no referee. Each is true.
EXPECTED = {
    # Its last objective waits for a flag that the test's own referee sets.
    "build_barrow_adventure": ["review.quest.objective_never_completes", "review.flag.never_set"],
    "build_portcullis_adventure": ["review.flag.never_set"],
    "hold_adventure": ["review.character.disguise_ignored"],
    "build_module_text_adventure": ["review.text.referee_only", "review.text.referee_only"],
}


class TestTheRepository:
    def check(self, adventure: Adventure) -> list[str]:
        validate_adventure(adventure, MONSTERS, EQUIPMENT)
        for combat_mode in ("abstract", "tactical"):
            for referee in ("present", "absent"):
                findings = review(adventure, referee, combat_mode=combat_mode)
                assert findings == review(adventure, referee, combat_mode=combat_mode)
                assert all(format_finding(finding) for finding in findings)
                if referee == "present":
                    assert findings == ()
        return [finding.code for finding in findings]

    @pytest.mark.parametrize("builder", _builders(), ids=lambda builder: f"{builder.__module__}.{builder.__name__}")
    def test_an_adventure_it_builds(self, builder):
        assert self.check(builder()) == EXPECTED.get(builder.__name__, [])

    @pytest.mark.parametrize("name", ["tactical_battle", "tui_crawler"])
    def test_an_example(self, name, monkeypatch):
        """The FastAPI example serves the TUI crawler's adventure."""
        monkeypatch.syspath_prepend(str(REPO))
        assert self.check(importlib.import_module(f"examples.{name}.content").build_adventure()) == []

    @pytest.mark.parametrize("path", _saved(), ids=lambda path: path.stem)
    def test_an_adventure_in_a_save(self, path):
        document = json.loads(path.read_text(encoding="utf-8"))["payload"]["adventure"]
        assert find_unknown_fields(document) == ()
        adventure = Adventure.model_validate(document)
        if path.stem == "trapped_statue_2.36.0":
            # A save keeps an adventure that a new session refuses, for a trap that never springs.
            with pytest.raises(ContentValidationError, match="has a trap and no use to spring it"):
                review(adventure)
        else:
            self.check(adventure)

    @pytest.mark.parametrize("size", ["small", "medium", pytest.param("large", marks=pytest.mark.slow)])
    def test_a_generated_one(self, size):
        for seed in range(5):
            generated = generate_adventure(name="Depths", town=TownSpec(name="Hollin"), seed=seed, size=size)
            assert set(self.check(generated.adventure)) <= {"review.trap.needs_ruling"}


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    seed=st.integers(min_value=0, max_value=2**32),
    commands=st.lists(command_strategy(), min_size=1, max_size=25),
    adventure=st.sampled_from(
        [
            with_characters(leaky_quest_adventure()),
            crawl_fixtures.build_portcullis_adventure(),
            crawl_fixtures.build_barrow_adventure(),
            crawl_fixtures.build_gated_adventure(),
        ]
    ),
    ruleset=st.sampled_from([Ruleset(referee="absent"), Ruleset(referee="absent", combat_mode="tactical")]),
)
def test_play_with_no_referee_never_does_what_the_review_calls_impossible(seed, commands, adventure, ruleset):
    """Whatever players do, each place, character, and finished quest is one the search said might come up."""
    play = review_module._Play(adventure, ruleset)
    play.run()
    session = GameSession.new(build_party(), adventure, seed=seed, ruleset=ruleset)
    session.register_listener(Interpreter(session))
    for command in commands:
        if command.command_kind is not CommandKind.PLAY:
            continue
        session.execute(command)
        location = session.dungeon_state.location
        if location.kind == "dungeon":
            assert ("cell", location.dungeon_id, location.level_number, location.position) in play.facts
        assert all(("joined", ref) in play.facts for ref in session.joined_characters)
        for index, spec in enumerate(adventure.quests):
            if session.quests[spec.id].status == "completed":
                assert ("completed", index) in play.facts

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
from osrlib.core.spells import SaveSpec
from osrlib.core.tables import MonsterEncounterEntry
from osrlib.crawl import review as review_module
from osrlib.crawl.adventure import (
    Adventure,
    CharacterSpec,
    RefereeSection,
    RosterEntry,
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
from osrlib.crawl.review import FindingCode, ReviewFinding, ReviewSeverity, review_adventure
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import (
    AreaEnteredPattern,
    EncounterEndedPattern,
    EncounterStartedPattern,
    FeatureUsedPattern,
    FlagSetPattern,
    ItemAcquiredPattern,
    LevelEnteredPattern,
    MemberJoinedPattern,
    MonsterDefeatedPattern,
    StanceChangedPattern,
    TimeElapsedPattern,
    TownEnteredPattern,
    TriggerPattern,
    TriggerSpec,
)
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.messages import _FINDINGS, format_finding
from test_crawl_properties import command_strategy, leaky_quest_adventure, with_characters

REPO = Path(__file__).resolve().parent.parent
MONSTERS = load_monsters()
EQUIPMENT = load_equipment()
GOBLIN = MONSTERS.get("goblin")
KNIFE = EQUIPMENT.get("dagger")

UNFINISHABLE, NEVER, REFEREE = ReviewSeverity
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
        entrance=(0, 0),
        edges={"1,0:west": edge},
        areas=(
            AreaSpec(id="hall", cells=((0, 0),), **(hall or {})),
            AreaSpec(id="vault", cells=((1, 0),), **(vault or {})),
        ),
        **{"wandering": QUIET, **(level or {})},
    )
    levels = (first,) if below is None else (first, below)
    fields.setdefault("town", TownSpec(name="Ford"))
    return Adventure(name="The Crypt", dungeons=(DungeonSpec(id="crypt", levels=levels),), **fields)


def quest(
    *patterns: TriggerPattern, conditions: tuple = (), activation: TriggerPattern | None = None, **fields
) -> QuestSpec:
    return QuestSpec(
        id="last",
        name="The last quest",
        activation=None if activation is None else TriggerClause(pattern=activation),
        objectives=tuple(
            ObjectiveSpec(id=f"o{index}", when=TriggerClause(pattern=pattern, conditions=conditions))
            for index, pattern in enumerate(patterns)
        ),
        **{"concludes_adventure": True, **fields},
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
            FlagEqualsCondition(key="k", value="v", negate=True),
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


DOWN = TransitionSpec(
    kind="stairs_down",
    position=(0, 0),
    to_dungeon_id="crypt",
    to_level_number=2,
    to_position=(0, 0),
    to_facing=Direction.EAST,
)
BELOW = LevelSpec(number=2, width=1, height=1, wandering=QUIET)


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

    def test_past_the_limit_only_the_search_goes(self, monkeypatch):
        monkeypatch.setattr(review_module, "ROUTE_SEARCH_LIMIT", 3)
        assert [code for _, code, _ in summary(broken_everywhere())] == [
            "review.flag.never_set",
            "review.pattern.never_matches",
            "review.character.disguise_ignored",
            "review.text.referee_only",
            "review.trap.needs_ruling",
        ]

    def test_a_grid_is_never_walked_past_what_is_drawn(self):
        """A level can say it's a billion cells wide. Only the cells the party can reach count."""
        wide = crypt(quests=(quest(VAULT),))
        level = wide.dungeons[0].levels[0].model_copy(update={"width": 10**9, "height": 10**9})
        dungeon = wide.dungeons[0].model_copy(update={"levels": (level,)})
        assert summary(wide.model_copy(update={"dungeons": (dungeon,)})) == []


class TestTheFormatter:
    SAMPLE = {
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

    @pytest.mark.parametrize("size", ["small", "medium", "large"])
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

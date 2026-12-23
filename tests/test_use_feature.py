"""`UseFeature`, `FeatureUseSpec`, `FeatureUsedEvent`, and `FeatureUsedPattern` (issue #793).

A player works a custom feature by choosing to: the view offers the act under the feature's handle, the command checks
where the party stands and the use's gate, the event reports the act, the use's turns pass, and a trigger on the
pattern makes the act do what the author wrote.
"""

import copy
import json

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_party
from osrlib.core.character import party_to_document
from osrlib.core.clock import ROUNDS_PER_TURN
from osrlib.core.effects import Condition
from osrlib.core.events import Visibility
from osrlib.core.items import Coins
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import EncounterTable, EncounterTableRow, MonsterEncounterEntry
from osrlib.crawl._feature_handles import _authored_feature_id, _generated_feature_id
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import (
    DamageMember,
    EnterDungeon,
    GrantItem,
    MoveParty,
    PlaceParty,
    SessionMode,
    SetDoorState,
    SetFlag,
    SetHiddenState,
    SetMemberCondition,
    SpawnMonsters,
    TakeTreasure,
    UseFeature,
)
from osrlib.crawl.content_pack import ContentPack, ContentPackEntry, PackSection, validate_content_pack
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    FeatureSpec,
    FeatureUseSpec,
    GeneratedCache,
    LevelSpec,
    PartyLocation,
    ValuableSpec,
    WanderingSpec,
    cell_ref,
    edge_key,
    edge_ref,
)
from osrlib.crawl.events import FeatureUsedEvent, ItemConsumedEvent, player_copy
from osrlib.crawl.gates import FlagEqualsCondition, GateSpec, HasItemCondition
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import FeatureUsedPattern, TriggerSpec
from osrlib.crawl.views import build_player_view
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import replay_game, save_game

SEED = 5

CROWBAR_GATE = GateSpec(
    condition=HasItemCondition(item_id="crowbar"),
    narrative=NarrativeBlock(
        refusal="The lever is rusted fast.",
        success="The crowbar bites, and the lever groans down.",
    ),
)

LEVER = FeatureSpec(
    id="lever",
    kind="custom",
    description="A rusted lever by the portcullis.",
    use=FeatureUseSpec(label="Pull the lever", requires=CROWBAR_GATE),
)
"""Bound to the whole gatehouse: the party reaches it from either cell of the area."""

BELL = FeatureSpec(
    id="bell",
    kind="custom",
    description="A bronze bell hangs from a chain.",
    cell=(2, 0),
    use=FeatureUseSpec(label="Ring the bell", turns=1),
)
"""On one cell of the gatehouse."""

ALTAR = FeatureSpec(id="altar", kind="custom", description="A bare stone altar.")
"""A custom feature the players can only read about."""

CHEST = FeatureSpec(id="chest", kind="treasure_cache", description="A chest.", cell=(1, 0), item_ids=("torch",))

TRICK = FeatureSpec(id="trick", kind="construction_trick", description="The floor tilts.", cell=(1, 0))

WHEEL = FeatureSpec(
    id="wheel",
    kind="custom",
    description="An iron wheel set in the corridor wall.",
    cell=(3, 0),
    use=FeatureUseSpec(label="Turn the wheel"),
)
"""On a level cell outside every area."""

PORTCULLIS = (0, 0), Direction.SOUTH
"""The door the lever's trigger raises: on the south side of the entrance."""


def build_vault(
    *,
    lever: FeatureSpec = LEVER,
    triggers: tuple[TriggerSpec, ...] = (),
    wandering: WanderingSpec | None = None,
) -> Adventure:
    """A corridor west to east: the entrance, the two cells of the gatehouse, and a cell outside every area."""
    edges = {
        "1,0:west": Edge(kind=EdgeKind.OPEN),
        "2,0:west": Edge(kind=EdgeKind.OPEN),
        "3,0:west": Edge(kind=EdgeKind.OPEN),
        edge_key(*PORTCULLIS): Edge(kind=EdgeKind.DOOR, door=DoorSpec(stuck=True)),
    }
    gatehouse = AreaSpec(
        id="gatehouse",
        name="Gatehouse",
        cells=((1, 0), (2, 0)),
        features=(lever, BELL, ALTAR, CHEST, TRICK),
    )
    level = LevelSpec(
        number=1,
        width=4,
        height=2,
        entrance=(0, 0),
        edges=edges,
        areas=(gatehouse,),
        features=(WHEEL,),
        wandering=wandering or WanderingSpec(chance_in_six=0),
    )
    return Adventure(
        name="The Vault",
        town=TownSpec(name="Startingdale"),
        dungeons=(DungeonSpec(id="vault", name="The Vault", levels=(level,)),),
        triggers=triggers,
    )


def start(adventure: Adventure | None = None, *, interpreter: bool = False, seed: int = SEED) -> GameSession:
    session = GameSession.new(build_party(), adventure or build_vault(), seed=seed)
    if interpreter:
        session.register_listener(Interpreter(session))
    assert session.execute(EnterDungeon(dungeon_id="vault")).accepted
    return session


def walk(session: GameSession, *directions: Direction) -> None:
    for direction in directions:
        assert session.execute(MoveParty(direction=direction)).accepted


def handle(session: GameSession, feature_id: str) -> str:
    return _authored_feature_id(session, "vault", 1, feature_id)


def shown(session: GameSession, feature_id: str):
    """The feature's entry in the player view, or `None` when the view doesn't list it."""
    target = handle(session, feature_id)
    for level in build_player_view(session).explored:
        for feature in level.features:
            if feature.id == target:
                return feature
    return None


def codes(result) -> list[str]:
    return [rejection.code for rejection in result.rejections]


def frozen(session: GameSession) -> str:
    return json.dumps(save_game(session), sort_keys=True, default=str)


def crowbar_to(session: GameSession, index: int) -> None:
    member = session.party.members[index].id
    assert session.execute(GrantItem(character_id=member, item_id="crowbar")).accepted


class TestTheModels:
    def test_only_a_custom_feature_takes_a_use(self):
        use = FeatureUseSpec(label="Open it")
        for kind in ("treasure_cache", "construction_trick"):
            with pytest.raises(ValidationError, match="only a custom feature"):
                FeatureSpec(id="x", kind=kind, cell=(0, 0), use=use)
        assert FeatureSpec(id="x", kind="custom", cell=(0, 0), use=use).use == use

    @pytest.mark.parametrize("label", ["", "x" * 201])
    def test_a_label_is_from_1_to_200_characters(self, label):
        with pytest.raises(ValidationError):
            FeatureUseSpec(label=label)
        assert FeatureUseSpec(label="x" * 200).label == "x" * 200

    @pytest.mark.parametrize("turns", [-1, 4033])
    def test_turns_run_from_0_to_28_days(self, turns):
        with pytest.raises(ValidationError):
            FeatureUseSpec(label="Wait", turns=turns)
        assert FeatureUseSpec(label="Wait", turns=4032).turns == 4032

    def test_a_feature_without_a_use_serializes_it_as_null(self):
        assert ALTAR.model_dump(mode="json")["use"] is None
        assert FeatureSpec.model_validate(LEVER.model_dump(mode="json")) == LEVER


class TestValidation:
    def test_the_vault_is_valid(self):
        validate_adventure(build_vault(), load_monsters(), load_equipment())

    def test_a_use_gate_on_an_unknown_item_is_reported_as_a_doors_is(self):
        gate = GateSpec(condition=HasItemCondition(item_id="skeleton_key_of_doom"))
        lever = LEVER.model_copy(update={"use": FeatureUseSpec(label="Pull the lever", requires=gate)})
        with pytest.raises(ContentValidationError, match="feature 'lever' use gate references unknown item"):
            validate_adventure(build_vault(lever=lever), load_monsters(), load_equipment())

    @pytest.mark.parametrize(
        ("pattern", "message"),
        [
            (FeatureUsedPattern(dungeon_id="crypt", level_number=1, feature_id="lever"), "unknown 'crypt' level 1"),
            (FeatureUsedPattern(dungeon_id="vault", level_number=2, feature_id="lever"), "unknown 'vault' level 2"),
            (FeatureUsedPattern(dungeon_id="vault", level_number=1, feature_id="crank"), "unknown feature 'crank'"),
            (FeatureUsedPattern(dungeon_id="vault", level_number=1, feature_id="altar"), "which has no use"),
            (FeatureUsedPattern(dungeon_id="vault", level_number=1, feature_id="chest"), "which has no use"),
        ],
    )
    def test_a_pattern_names_a_feature_with_a_use(self, pattern, message):
        trigger = TriggerSpec(id="t", when=pattern, consequences=(SetFlag(key="k", value=True),))
        with pytest.raises(ContentValidationError, match=message):
            validate_adventure(build_vault(triggers=(trigger,)), load_monsters(), load_equipment())

    @pytest.mark.parametrize("feature_id", ["lever", "bell", "wheel"])
    def test_a_pattern_on_an_area_feature_or_a_level_feature_is_valid(self, feature_id):
        pattern = FeatureUsedPattern(dungeon_id="vault", level_number=1, feature_id=feature_id)
        trigger = TriggerSpec(id="t", when=pattern, consequences=(SetFlag(key="k", value=True),))
        validate_adventure(build_vault(triggers=(trigger,)), load_monsters(), load_equipment())

    def test_a_level_feature_with_a_use_and_no_cell_is_reported_for_its_missing_cell(self):
        # A level feature needs a cell, so the party can always reach a usable feature from somewhere.
        crank = FeatureSpec(id="crank", kind="custom", use=FeatureUseSpec(label="Turn the crank"))
        adventure = build_vault()
        dungeon = adventure.dungeons[0]
        level = dungeon.levels[0].model_copy(update={"features": (WHEEL, crank)})
        broken = adventure.model_copy(update={"dungeons": (dungeon.model_copy(update={"levels": (level,)}),)})
        with pytest.raises(ContentValidationError, match="level-scope feature 'crank' needs a cell"):
            validate_adventure(broken, load_monsters(), load_equipment())


class TestWhereThePartyStands:
    def test_an_area_feature_without_a_cell_is_used_from_every_cell_of_its_area(self):
        session = start()
        crowbar_to(session, 0)
        assert codes(session.execute(UseFeature(feature_id="lever"))) == ["exploration.feature.unknown"]
        for direction in (Direction.EAST, Direction.EAST):
            walk(session, direction)
            assert session.execute(UseFeature(feature_id=handle(session, "lever"))).accepted
        walk(session, Direction.EAST)
        assert codes(session.execute(UseFeature(feature_id="lever"))) == ["exploration.feature.unknown"]

    def test_a_feature_on_a_cell_is_used_only_from_that_cell(self):
        session = start()
        walk(session, Direction.EAST)
        assert codes(session.execute(UseFeature(feature_id="bell"))) == ["exploration.feature.unknown"]
        walk(session, Direction.EAST)
        assert session.execute(UseFeature(feature_id="bell")).accepted

    def test_a_level_feature_outside_every_area_is_used_from_its_cell(self):
        session = start()
        walk(session, Direction.EAST, Direction.EAST, Direction.EAST)
        result = session.execute(UseFeature(feature_id=handle(session, "wheel")))
        assert result.accepted
        (event,) = [event for event in result.events if isinstance(event, FeatureUsedEvent)]
        assert event.area_id is None

    def test_a_feature_elsewhere_and_a_missing_feature_get_the_same_refusal(self):
        session = start()
        elsewhere = session.execute(UseFeature(feature_id="wheel"))
        missing = session.execute(UseFeature(feature_id="crank"))
        assert codes(elsewhere) == codes(missing) == ["exploration.feature.unknown"]
        assert elsewhere.rejections[0].params == {"feature": "wheel"}
        stale = session.execute(UseFeature(feature_id="feature:" + "0" * 64))
        assert codes(stale) == ["exploration.feature.unknown"]

    def test_a_feature_here_without_a_use_is_not_usable(self):
        session = start()
        walk(session, Direction.EAST)
        for feature_id in ("altar", "chest"):
            assert codes(session.execute(UseFeature(feature_id=feature_id))) == ["exploration.feature.not_usable"]

    def test_a_construction_trick_the_party_has_not_found_is_unknown(self):
        session = start()
        walk(session, Direction.EAST)
        assert codes(session.execute(UseFeature(feature_id="trick"))) == ["exploration.feature.unknown"]
        session.dungeon_state.found_tricks.append("vault:1:trick")
        assert codes(session.execute(UseFeature(feature_id="trick"))) == ["exploration.feature.not_usable"]

    def test_a_generated_cache_here_is_not_usable(self):
        session = start()
        walk(session, Direction.EAST)
        cache_id = session.allocator.allocate("cache")
        session.dungeon_state.generated_caches[cache_id] = GeneratedCache(
            cell_ref=cell_ref("vault", 1, (1, 0)), coins=Coins(gp=10), origin="area"
        )
        cache = _generated_feature_id(session, "vault", 1, cache_id)
        assert codes(session.execute(UseFeature(feature_id=cache))) == ["exploration.feature.not_usable"]


class TestTheGate:
    def test_a_refused_gate_names_its_refusal_and_changes_nothing(self):
        session = start()
        walk(session, Direction.EAST)
        before = frozen(session)
        result = session.execute(UseFeature(feature_id=handle(session, "lever")))
        assert codes(result) == ["exploration.feature.gate_refused"]
        assert result.rejections[0].params == {
            "feature": handle(session, "lever"),
            "refusal": "The lever is rusted fast.",
        }
        assert result.events == ()
        assert frozen(session) == before

    def test_a_gate_without_text_has_no_refusal_param(self):
        gate = GateSpec(condition=FlagEqualsCondition(key="lever.down", value=True, negate=True))
        lever = LEVER.model_copy(update={"use": FeatureUseSpec(label="Pull the lever", requires=gate)})
        session = start(build_vault(lever=lever))
        walk(session, Direction.EAST)
        assert session.execute(UseFeature(feature_id="lever")).accepted
        assert session.execute(SetFlag(key="lever.down", value=True)).accepted
        result = session.execute(UseFeature(feature_id="lever"))
        assert codes(result) == ["exploration.feature.gate_refused"]
        assert result.rejections[0].params == {"feature": "lever"}

    def test_a_met_gate_puts_its_success_text_on_the_event(self):
        session = start()
        walk(session, Direction.EAST)
        crowbar_to(session, 0)
        result = session.execute(UseFeature(feature_id="lever"))
        (event,) = result.events
        assert isinstance(event, FeatureUsedEvent)
        assert event.narrative == "The crowbar bites, and the lever groans down."
        assert event.feature_handle == handle(session, "lever"), "a raw id still puts the handle on the event"
        assert session.party.members[0].inventory.carried_item("crowbar") is not None, "the gate takes no toll"

    def test_a_toll_comes_from_the_first_holder_in_marching_order(self):
        gate = GateSpec(condition=HasItemCondition(item_id="crowbar", consumes=True))
        lever = LEVER.model_copy(update={"use": FeatureUseSpec(label="Jam the crowbar in", requires=gate)})
        session = start(build_vault(lever=lever))
        walk(session, Direction.EAST)
        crowbar_to(session, 2)
        crowbar_to(session, 3)
        result = session.execute(UseFeature(feature_id="lever"))
        consumed, used = result.events
        assert isinstance(consumed, ItemConsumedEvent) and isinstance(used, FeatureUsedEvent)
        assert consumed.character_id == session.party.members[2].id
        assert session.party.members[2].inventory.carried_item("crowbar") is None
        assert session.party.members[3].inventory.carried_item("crowbar") is not None
        assert used.narrative is None

    def test_a_toll_carried_by_a_dead_member_is_still_paid(self):
        gate = GateSpec(condition=HasItemCondition(item_id="crowbar", consumes=True))
        lever = LEVER.model_copy(update={"use": FeatureUseSpec(label="Jam the crowbar in", requires=gate)})
        session = start(build_vault(lever=lever))
        walk(session, Direction.EAST)
        crowbar_to(session, 1)
        dead = session.party.members[1].id
        assert session.execute(DamageMember(character_id=dead, amount=50)).accepted
        result = session.execute(UseFeature(feature_id="lever"))
        assert result.accepted
        assert result.events[0].character_id == dead


class TestWhoCanAct:
    def test_the_dark_doesnt_stop_the_party(self):
        session = start()
        walk(session, Direction.EAST)
        crowbar_to(session, 0)
        assert not any(effect.definition.kind in ("torch", "lantern") for effect in session.ledger.effects)
        assert session.execute(UseFeature(feature_id="lever")).accepted

    def test_dead_and_petrified_members_dont_stop_the_others(self):
        session = start()
        walk(session, Direction.EAST)
        crowbar_to(session, 3)
        members = session.party.members
        assert session.execute(DamageMember(character_id=members[0].id, amount=50)).accepted
        assert session.execute(SetMemberCondition(character_id=members[1].id, condition=Condition.PETRIFIED)).accepted
        assert session.execute(UseFeature(feature_id="lever")).accepted

    @pytest.mark.parametrize("condition", [Condition.ASLEEP, Condition.PARALYSED])
    def test_nobody_able_to_act_is_refused_after_the_feature_is_resolved(self, condition):
        session = start()
        walk(session, Direction.EAST)
        for member in session.party.members:
            assert session.execute(SetMemberCondition(character_id=member.id, condition=condition)).accepted
        before = frozen(session)
        lever = session.execute(UseFeature(feature_id="lever"))
        assert codes(lever) == ["exploration.feature.nobody_able_to_act"]
        assert lever.rejections[0].params == {}
        for feature_id in ("wheel", "crank"):
            assert codes(session.execute(UseFeature(feature_id=feature_id))) == ["exploration.feature.unknown"]
        assert codes(session.execute(UseFeature(feature_id="altar"))) == ["exploration.feature.not_usable"]
        assert frozen(session) == before

    def test_a_sleeping_party_is_offered_only_the_feature_in_reach(self):
        session = start()
        walk(session, Direction.EAST, Direction.EAST, Direction.EAST, Direction.WEST, Direction.WEST)
        for member in session.party.members:
            assert session.execute(SetMemberCondition(character_id=member.id, condition=Condition.ASLEEP)).accepted
        answers = {
            feature_id: [rejection.code for rejection in shown(session, feature_id).use_rejections]
            for feature_id in ("lever", "bell", "wheel")
        }
        assert answers == {
            "lever": ["exploration.feature.nobody_able_to_act"],
            "bell": ["exploration.feature.unknown"],
            "wheel": ["exploration.feature.unknown"],
        }
        for feature_id in answers:
            view = shown(session, feature_id)
            assert session.execute(UseFeature(feature_id=view.id)).rejections == view.use_rejections

    @pytest.mark.parametrize("mode", ["town", "encounter"])
    def test_only_exploring_accepts_it(self, mode):
        session = GameSession.new(build_party(), build_vault(), seed=SEED)
        if mode == "encounter":
            session.execute(EnterDungeon(dungeon_id="vault"))
            walk(session, Direction.EAST)
            assert session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30)).accepted
            assert session.mode is SessionMode.ENCOUNTER
        before = frozen(session)
        result = session.execute(UseFeature(feature_id="lever"))
        assert codes(result) == ["session.command.wrong_mode"]
        assert frozen(session) == before
        assert all(feature.use_rejections == () for feature in _all_features(session))


def _all_features(session: GameSession):
    return [feature for level in build_player_view(session).explored for feature in level.features]


class TestTime:
    def test_a_use_without_turns_takes_no_time(self):
        session = start()
        walk(session, Direction.EAST)
        crowbar_to(session, 0)
        rounds, odometer = session.clock.rounds, session.odometer_thirds
        assert session.execute(UseFeature(feature_id="lever")).accepted
        assert (session.clock.rounds, session.odometer_thirds) == (rounds, odometer)

    def test_a_use_with_turns_spends_them_as_a_search_does(self):
        bell = BELL.model_copy(update={"use": FeatureUseSpec(label="Ring the bell", turns=3)})
        adventure = build_vault()
        dungeon = adventure.dungeons[0]
        area = dungeon.levels[0].areas[0]
        area = area.model_copy(update={"features": (LEVER, bell, ALTAR, CHEST, TRICK)})
        level = dungeon.levels[0].model_copy(update={"areas": (area,)})
        adventure = adventure.model_copy(update={"dungeons": (dungeon.model_copy(update={"levels": (level,)}),)})
        session = start(adventure)
        walk(session, Direction.EAST, Direction.EAST)
        rounds = session.clock.rounds
        result = session.execute(UseFeature(feature_id="bell"))
        assert isinstance(result.events[0], FeatureUsedEvent)
        boundary = rounds + (ROUNDS_PER_TURN - rounds % ROUNDS_PER_TURN) % ROUNDS_PER_TURN
        expected = (rounds // ROUNDS_PER_TURN + 3) * ROUNDS_PER_TURN if boundary != rounds else rounds + 180
        assert session.clock.rounds == expected
        assert session.odometer_thirds == 0

    def test_a_wandering_encounter_stops_the_turns_where_it_opens(self):
        rows = (
            EncounterTableRow(
                roll=1,
                roll_max=2,
                name="Goblins",
                entry=MonsterEncounterEntry(kind="monster", monster_ids=("goblin",)),
                count_dice="1d4",
            ),
        )
        table = EncounterTable(id="vault", label="Vault", min_level=1, max_level=1, dice="1d2", rows=rows)
        wandering = WanderingSpec(chance_in_six=6, interval_turns=1, table=table)
        long_bell = FeatureUseSpec(label="Ring the bell", turns=6)
        adventure = build_vault(wandering=wandering)
        dungeon = adventure.dungeons[0]
        area = dungeon.levels[0].areas[0]
        area = area.model_copy(update={"features": (LEVER, BELL.model_copy(update={"use": long_bell}))})
        level = dungeon.levels[0].model_copy(update={"areas": (area,)})
        adventure = adventure.model_copy(update={"dungeons": (dungeon.model_copy(update={"levels": (level,)}),)})
        session = GameSession.new(build_party(), adventure, seed=SEED)
        session.execute(EnterDungeon(dungeon_id="vault"))
        session.execute(PlaceParty(location=_at((2, 0))))
        rounds = session.clock.rounds
        result = session.execute(UseFeature(feature_id="bell"))
        assert result.accepted
        assert isinstance(result.events[0], FeatureUsedEvent)
        assert session.mode is SessionMode.ENCOUNTER
        assert session.clock.rounds < rounds + 6 * ROUNDS_PER_TURN


def _at(position) -> PartyLocation:
    return PartyLocation(kind="dungeon", dungeon_id="vault", level_number=1, position=position, facing=Direction.EAST)


class TestTheEvent:
    def test_the_event_names_the_feature_and_the_players_copy_names_its_handle(self):
        session = start()
        walk(session, Direction.EAST)
        crowbar_to(session, 0)
        (event,) = session.execute(UseFeature(feature_id=handle(session, "lever"))).events
        assert event.model_dump(mode="json") == {
            "event_type": "feature_used",
            "code": "exploration.feature.used",
            "visibility": "player",
            "feature_id": "lever",
            "feature_handle": handle(session, "lever"),
            "use_id": "",
            "use_handle": shown(session, "lever").uses[0].id,
            "dungeon_id": "vault",
            "level_number": 1,
            "area_id": "gatehouse",
            "label": "Pull the lever",
            "narrative": "The crowbar bites, and the lever groans down.",
        }
        copy_ = player_copy(event)
        assert copy_.feature_id == "" and copy_.feature_handle == shown(session, "lever").id
        assert format_message(copy_) == "The party acts: Pull the lever. The crowbar bites, and the lever groans down."

    def test_a_label_that_ends_a_sentence_gets_no_second_stop(self):
        event = FeatureUsedEvent(feature_id="x", dungeon_id="d", level_number=1, label="Shout for help!")
        assert format_message(event) == "The party acts: Shout for help!"

    def test_a_feature_can_be_used_again_and_again(self):
        session = start()
        walk(session, Direction.EAST, Direction.EAST)
        for _ in range(3):
            assert session.execute(UseFeature(feature_id="bell")).accepted


class TestTriggers:
    def portcullis_trigger(self, **fields) -> TriggerSpec:
        x, y = PORTCULLIS[0]
        return TriggerSpec(
            id="portcullis",
            when=FeatureUsedPattern(dungeon_id="vault", level_number=1, feature_id="lever"),
            consequences=(
                SetDoorState(dungeon_id="vault", level_number=1, x=x, y=y, direction=PORTCULLIS[1], open=True),
                SetFlag(key="portcullis", value="raised"),
                *fields.pop("consequences", ()),
            ),
            narrative=NarrativeBlock(journal="The portcullis grinds up into the ceiling."),
            **fields,
        )

    def test_the_trigger_fires_on_the_use_and_not_on_a_refusal(self):
        session = start(build_vault(triggers=(self.portcullis_trigger(),)), interpreter=True)
        walk(session, Direction.EAST)
        assert not session.execute(UseFeature(feature_id="lever")).accepted
        assert session.fired_triggers == []
        crowbar_to(session, 0)
        result = session.execute(UseFeature(feature_id="lever"))
        assert [event.code for event in result.events] == [
            "exploration.feature.used",
            "session.trigger.fired",
            "exploration.door.opened",
            "session.flag.set",
            "session.journal.entry_added",
        ]
        assert session.fired_triggers == ["portcullis"]
        assert session.dungeon_state.door(edge_ref("vault", 1, *PORTCULLIS)).open

    def test_a_once_only_trigger_fires_once_and_a_repeatable_one_every_time(self):
        once = self.portcullis_trigger()
        again = TriggerSpec(
            id="bell-tolls",
            when=FeatureUsedPattern(dungeon_id="vault", level_number=1, feature_id="bell"),
            repeatable=True,
            consequences=(SetFlag(key="bell", value=True),),
        )
        session = start(build_vault(triggers=(once, again)), interpreter=True)
        walk(session, Direction.EAST)
        crowbar_to(session, 0)
        for _ in range(2):
            assert session.execute(UseFeature(feature_id="lever")).accepted
        assert session.fired_triggers == ["portcullis"]
        walk(session, Direction.EAST)
        rings = [session.execute(UseFeature(feature_id="bell")) for _ in range(2)]
        assert all("session.trigger.fired" in [event.code for event in result.events] for result in rings)

    def test_a_consequence_that_moves_the_party_matches_on_the_event_not_the_new_place(self):
        place = PlaceParty(location=_at((3, 0)))
        trigger = self.portcullis_trigger(consequences=(place,))
        session = start(build_vault(triggers=(trigger,)), interpreter=True)
        walk(session, Direction.EAST)
        crowbar_to(session, 0)
        result = session.execute(UseFeature(feature_id="lever"))
        assert result.accepted
        assert session.dungeon_state.location.position == (3, 0)
        assert session.flags["portcullis"] == "raised"
        assert codes(session.execute(UseFeature(feature_id="lever"))) == ["exploration.feature.unknown"]

    def test_a_consequence_that_opens_an_encounter_leaves_the_session_in_the_encounter(self):
        spawn = SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30)
        trigger = self.portcullis_trigger(consequences=(spawn,))
        session = start(build_vault(triggers=(trigger,)), interpreter=True)
        walk(session, Direction.EAST)
        crowbar_to(session, 0)
        result = session.execute(UseFeature(feature_id="lever"))
        assert result.accepted
        assert session.mode is SessionMode.ENCOUNTER
        assert "encounter.started" in [event.code for event in result.events]
        assert codes(session.execute(UseFeature(feature_id="lever"))) == ["session.command.wrong_mode"]

    def test_the_pattern_reads_the_events_facts(self):
        from osrlib.crawl.interpreter import _matches

        session = start()
        pattern = FeatureUsedPattern(dungeon_id="vault", level_number=1, feature_id="lever")
        event = FeatureUsedEvent(feature_id="lever", dungeon_id="vault", level_number=1, label="Pull the lever")
        assert _matches(pattern, event, session)
        for other in (
            event.model_copy(update={"feature_id": "bell"}),
            event.model_copy(update={"level_number": 2}),
            event.model_copy(update={"dungeon_id": "crypt"}),
            player_copy(event),
        ):
            assert not _matches(pattern, other, session)


class TestTheView:
    def test_a_usable_feature_shows_its_label_where_the_view_lists_it(self):
        session = start()
        assert shown(session, "lever") is None, "the party hasn't entered the gatehouse"
        assert shown(session, "wheel") is None, "the party hasn't seen the wheel's cell"
        walk(session, Direction.EAST)
        lever = shown(session, "lever")
        assert lever.use_label == "Pull the lever"
        assert [rejection.code for rejection in lever.use_rejections] == ["exploration.feature.gate_refused"]
        assert shown(session, "altar").use_label == "" and shown(session, "altar").use_rejections == ()
        assert shown(session, "chest").use_label == ""
        assert lever.id not in build_player_view(session).features_here, "features_here lists caches"

    def test_the_view_answers_as_the_command_does(self):
        session = start()
        walk(session, Direction.EAST, Direction.EAST, Direction.EAST, Direction.WEST)
        steps = [
            lambda: None,
            lambda: crowbar_to(session, 0),
            lambda: walk(session, Direction.EAST),
            lambda: walk(session, Direction.WEST, Direction.WEST),
            lambda: [
                session.execute(SetMemberCondition(character_id=member.id, condition=Condition.ASLEEP))
                for member in session.party.members
            ],
        ]
        for step in steps:
            step()
            for feature_id in ("lever", "bell", "wheel"):
                view = shown(session, feature_id)
                state = frozen(session)
                result = session.execute(UseFeature(feature_id=view.id))
                assert view.use_rejections == result.rejections, feature_id
                if result.accepted:
                    # Put the session back, so the next feature is asked about the same state.
                    session = _restored(state, session)
        assert session.mode is SessionMode.EXPLORING

    def test_a_feature_the_party_hasnt_seen_shows_no_label(self):
        session = start()
        walk(session, Direction.EAST, Direction.EAST)
        assert shown(session, "wheel") is None
        walk(session, Direction.EAST)
        assert shown(session, "wheel").use_label == "Turn the wheel"


def _restored(state: str, session: GameSession) -> GameSession:
    from osrlib.persistence import load_game

    return load_game(json.loads(state))


class TestReplayAndPacks:
    def test_a_replay_of_the_log_rebuilds_the_same_session(self):
        party = build_party()
        starting = copy.deepcopy(party_to_document(party.members))
        adventure = build_vault(triggers=(TestTriggers().portcullis_trigger(),))
        session = GameSession.new(party, adventure, seed=SEED)
        session.register_listener(Interpreter(session))
        session.execute(EnterDungeon(dungeon_id="vault"))
        walk(session, Direction.EAST)
        session.execute(UseFeature(feature_id="lever"))
        crowbar_to(session, 1)
        session.execute(UseFeature(feature_id=handle(session, "lever")))
        walk(session, Direction.EAST)
        session.execute(UseFeature(feature_id="bell"))
        replayed = replay_game(SEED, starting, adventure, Ruleset(), list(session.command_log))
        original, again = (save_game(game, include_event_log=False)["payload"] for game in (session, replayed))
        # A replay runs no listener, so only the interpreter's empty state differs.
        assert original.pop("listener_state") == {"osrlib.interpreter": {}}
        assert again.pop("listener_state") == {}
        assert again == original
        assert replayed.flags == {"portcullis": "raised"}

    def test_a_pack_entry_carries_a_feature_with_a_use_and_its_gate(self):
        entry = ContentPackEntry(id="gatehouse", features=(LEVER, BELL))
        pack = ContentPack(name="Gates", sections=(PackSection(id="level-1", entries=(entry,)),))
        restored = ContentPack.from_document(json.loads(json.dumps(pack.to_document())))
        assert restored.sections[0].entries[0].features[0].use == LEVER.use
        # The pack's validation checks no condition: a gate's item, like a description variant's, is the target
        # adventure's to resolve.
        unknown = GateSpec(condition=HasItemCondition(item_id="skeleton_key_of_doom"))
        odd = LEVER.model_copy(update={"use": FeatureUseSpec(label="Pull the lever", requires=unknown)})
        pack = ContentPack(
            name="Gates",
            sections=(PackSection(id="level-1", entries=(ContentPackEntry(id="gatehouse", features=(odd,)),)),),
        )
        assert validate_content_pack(pack, load_monsters(), load_equipment()) == ()


def test_hidden_state_commands_dont_reach_a_custom_feature():
    """`SetHiddenState` names caches and transitions, never a custom feature, so a usable feature is never hidden."""
    session = start()
    result = session.execute(SetHiddenState(dungeon_id="vault", level_number=1, feature_id="lever", found=True))
    assert not result.accepted


def test_take_treasure_still_refuses_a_custom_feature():
    session = start()
    walk(session, Direction.EAST)
    assert codes(session.execute(TakeTreasure(feature_id="lever"))) == ["exploration.feature.unknown"]


def test_player_visibility_and_the_view_type():
    assert FeatureUsedEvent.model_fields["visibility"].default is Visibility.PLAYER


def test_a_use_gate_that_consumes_an_authored_valuable_takes_the_piece_from_its_holder():
    idol = ValuableSpec(id="jade_idol", kind="jewellery", name="Jade idol", value_gp=500)
    altar = FeatureSpec(
        id="offering", kind="treasure_cache", description="A jade idol.", cell=(1, 0), valuables=(idol,)
    )
    gate = GateSpec(
        condition=HasItemCondition(item_id="jade_idol", consumes=True),
        narrative=NarrativeBlock(refusal="The bowl waits for an offering."),
    )
    bowl = LEVER.model_copy(update={"use": FeatureUseSpec(label="Set the idol in the bowl", requires=gate)})
    adventure = build_vault(lever=bowl)
    dungeon = adventure.dungeons[0]
    level = dungeon.levels[0].model_copy(update={"features": (WHEEL, altar)})
    adventure = adventure.model_copy(update={"dungeons": (dungeon.model_copy(update={"levels": (level,)}),)})
    validate_adventure(adventure, load_monsters(), load_equipment())
    session = start(adventure)
    walk(session, Direction.EAST)
    assert codes(session.execute(UseFeature(feature_id="lever"))) == ["exploration.feature.gate_refused"]
    assert shown(session, "lever").use_rejections[0].params["refusal"] == "The bowl waits for an offering."
    assert session.execute(TakeTreasure(feature_id=handle(session, "offering"))).accepted
    (holder,) = [member for member in session.party.members if member.inventory.valuables]
    (piece,) = holder.inventory.valuables
    assert shown(session, "lever").use_rejections == ()
    result = session.execute(UseFeature(feature_id="lever"))
    consumed, used = result.events
    assert isinstance(consumed, ItemConsumedEvent) and isinstance(used, FeatureUsedEvent)
    assert (consumed.character_id, consumed.item_id) == (holder.id, piece.instance_id)
    assert holder.inventory.valuables == []
    assert codes(session.execute(UseFeature(feature_id="lever"))) == ["exploration.feature.gate_refused"]


def test_a_use_gate_naming_a_valuable_no_feature_places_is_reported():
    gate = GateSpec(condition=HasItemCondition(item_id="jade_idol"))
    lever = LEVER.model_copy(update={"use": FeatureUseSpec(label="Pull the lever", requires=gate)})
    with pytest.raises(ContentValidationError, match="feature 'lever' use gate references unknown item 'jade_idol'"):
        validate_adventure(build_vault(lever=lever), load_monsters(), load_equipment())

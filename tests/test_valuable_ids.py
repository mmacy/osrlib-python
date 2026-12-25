"""A valuable an author places with an id can be named by a trigger, a condition, and a removal (issue #795).

`ValuableSpec.id` is copied onto the `ValuableInstance` a member carries as `authored_id`. `ItemAcquiredPattern`,
`HasItemCondition`, and `RemoveItem` accept that id where they accept a catalog id, and the events keep listing the
piece by its instance id. `validate_adventure` makes one id name one thing.
"""

import json
from pathlib import Path

import pytest

from crawl_fixtures import build_party
from osrlib.core.abilities import AbilityScore
from osrlib.core.character import Character
from osrlib.core.effects import kill
from osrlib.core.events import Visibility
from osrlib.core.items import Coins, GearTemplate, Inventory, ItemInstance, ValuableInstance
from osrlib.core.tables import MonsterEncounterEntry
from osrlib.crawl import exploration
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import (
    AddMember,
    DropItems,
    EnterDungeon,
    GiveItems,
    GrantCoins,
    GrantItem,
    GrantValuable,
    OpenDoor,
    RemoveItem,
    RemoveMember,
    SellTreasure,
    SetFlag,
    TakeItems,
    TakeTreasure,
    TravelToTown,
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
    LevelSpec,
    ValuableSpec,
    WanderingRow,
    WanderingSpec,
    WanderingTable,
)
from osrlib.crawl.events import (
    ItemAcquiredEvent,
    ItemConsumedEvent,
    ItemsRemovedEvent,
    NoteRecordedEvent,
    TreasureSoldEvent,
    WanderingCheckEvent,
    player_copy,
)
from osrlib.crawl.gates import GateSpec, HasItemCondition, first_holder
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import (
    CARRIER_SELECTOR,
    FIRST_LIVING_SELECTOR,
    PARTY_SELECTOR,
    FlagSetPattern,
    ItemAcquiredPattern,
    TownEnteredPattern,
    TriggerSpec,
)
from osrlib.data import load_classes, load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game, session_state

IDOL = "jade_idol"
"""The authored id of the shrine's idol."""

SAVE_2_9_0 = Path(__file__).parent / "saves" / "view_valuable_phrases_2.9.0.json"
"""A save that osrlib 2.9.0 wrote, whose members carry named valuables."""


def _shrine(*, triggers: tuple[TriggerSpec, ...] = (), gate: GateSpec | None = None, valuables=None) -> Adventure:
    """A two-cell vault: the altar with the idol and a plain gem at the entrance, and a door east, gated or not."""
    if valuables is None:
        valuables = (
            ValuableSpec(id=IDOL, kind="jewellery", name="Jade idol", value_gp=500, weight_coins=10),
            ValuableSpec(kind="gem", value_gp=50),
        )
    altar = FeatureSpec(id="altar", kind="treasure_cache", cell=(0, 0), valuables=valuables)
    level = LevelSpec(
        number=1,
        width=2,
        height=1,
        entrance=(0, 0),
        edges={"1,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec(requires=gate))},
        areas=(
            AreaSpec(id="shrine", name="Shrine", cells=((0, 0),), features=(altar,)),
            AreaSpec(id="cell", name="Cell", cells=((1, 0),)),
        ),
    )
    return Adventure(
        name="The Jade Idol",
        town=TownSpec(name="Startingdale", travel_turns={"vault": 1}),
        dungeons=(DungeonSpec(id="vault", name="The Vault", levels=(level,)),),
        triggers=triggers,
    )


def _played(adventure: Adventure, seed: int = 7) -> GameSession:
    session = GameSession.new(build_party(), adventure, seed=seed)
    session.register_listener(Interpreter(session))
    return session


def _take_altar(session: GameSession) -> list:
    assert session.execute(EnterDungeon(dungeon_id="vault")).accepted
    (feature,) = session.view(Visibility.PLAYER).explored[0].features
    taken = session.execute(TakeTreasure(feature_id=feature.id))
    assert taken.accepted, taken.rejections
    return list(taken.events)


def _idol(session: GameSession) -> tuple[str, ValuableInstance] | None:
    """The member who carries the idol, and the piece, or `None`."""
    for member in session.party.members:
        for piece in member.inventory.valuables:
            if piece.authored_id == IDOL:
                return member.id, piece
    return None


def _holds(session: GameSession, item_id: str = IDOL, *, negate: bool = False) -> bool:
    return session._condition_holds(HasItemCondition(item_id=item_id, negate=negate))


def _replayed(session: GameSession) -> GameSession:
    fresh = GameSession.new(build_party(), session.adventure, seed=session.master_seed)
    for command in session.command_log:
        assert fresh.execute(command).accepted, command.command_type
    return fresh


# ---------------------------------------------------------------------- the carried piece


def test_taking_the_piece_copies_its_authored_id_and_a_piece_with_none_has_an_empty_one():
    session = _played(_shrine())
    _take_altar(session)
    pieces = [piece for member in session.party.members for piece in member.inventory.valuables]
    assert sorted(piece.authored_id for piece in pieces) == ["", IDOL]
    holder, idol = _idol(session)
    assert idol.name == "Jade idol" and idol.instance_id.startswith("valuable-")


def test_a_valuable_spec_and_an_instance_default_to_no_id():
    assert ValuableSpec(kind="gem", value_gp=10).id == ""
    assert ValuableInstance(instance_id="valuable-0001", kind="gem", value_gp=10).authored_id == ""


def test_a_save_from_osrlib_2_9_0_loads_every_piece_with_no_authored_id():
    document = json.loads(SAVE_2_9_0.read_text(encoding="utf-8"))
    assert all(
        "authored_id" not in piece
        for member in document["payload"]["party"]["members"]
        for piece in member["inventory"]["valuables"]
    ), "precondition: the save predates the field"
    loaded = load_game(document)
    pieces = [piece for member in loaded.party.members for piece in member.inventory.valuables]
    assert pieces, "precondition: the save's members carry valuables"
    assert all(piece.authored_id == "" for piece in pieces)


def test_the_authored_id_survives_a_save_and_a_load():
    session = _played(_shrine())
    _take_altar(session)
    restored = load_game(json.loads(json.dumps(save_game(session))))
    assert _idol(restored) == _idol(session)
    assert _holds(restored)


# ---------------------------------------------------------------------- the acquisition pattern


def test_the_pattern_matches_the_take_of_the_piece():
    taken = TriggerSpec(
        id="idol-taken", when=ItemAcquiredPattern(item_id=IDOL), consequences=(SetFlag(key="idol", value="taken"),)
    )
    session = _played(_shrine(triggers=(taken,)))
    events = _take_altar(session)
    assert session.flags["idol"] == "taken"
    holder, idol = _idol(session)
    (acquired,) = [event for event in events if isinstance(event, ItemAcquiredEvent) and event.character_id == holder]
    assert idol.instance_id in acquired.item_ids
    assert dict(acquired.valuable_authored_ids) == {idol.instance_id: IDOL}
    assert player_copy(acquired) == acquired, "the players see the id, as the inventory in their view shows it"
    others = [event for event in events if isinstance(event, ItemAcquiredEvent) and event is not acquired]
    assert all(not event.valuable_authored_ids for event in others), "a piece with no authored id isn't a key"


def _remove_then_flag(*, remover_first: bool) -> tuple[TriggerSpec, ...]:
    remover = TriggerSpec(
        id="a-remove",
        when=ItemAcquiredPattern(item_id=IDOL),
        consequences=(RemoveItem(character_id=CARRIER_SELECTOR, item_id=IDOL),),
    )
    flagger = TriggerSpec(
        id="b-flag", when=ItemAcquiredPattern(item_id=IDOL), consequences=(SetFlag(key="idol", value="taken"),)
    )
    return (remover, flagger) if remover_first else (flagger, remover)


@pytest.mark.parametrize("remover_first", [True, False])
def test_every_trigger_on_the_take_fires_whichever_removes_the_piece_first(remover_first):
    """The pattern reads the event, so a trigger that takes the piece away doesn't hide the take from the next."""
    session = _played(_shrine(triggers=_remove_then_flag(remover_first=remover_first)))
    _take_altar(session)
    assert sorted(session.fired_triggers) == ["a-remove", "b-flag"]
    assert session.flags["idol"] == "taken"
    assert _idol(session) is None


def test_a_quest_objective_on_the_take_completes_when_a_trigger_removes_the_piece():
    remover = TriggerSpec(
        id="a-remove",
        when=ItemAcquiredPattern(item_id=IDOL),
        consequences=(RemoveItem(character_id=CARRIER_SELECTOR, item_id=IDOL),),
    )
    quest = QuestSpec(
        id="the-idol",
        name="The idol",
        objectives=(ObjectiveSpec(id="find-it", when=TriggerClause(pattern=ItemAcquiredPattern(item_id=IDOL))),),
    )
    adventure = _shrine(triggers=(remover,)).model_copy(update={"quests": (quest,)})
    session = _played(adventure)
    _take_altar(session)
    assert session.fired_triggers == ["a-remove"] and _idol(session) is None
    assert session.quests["the-idol"].status == "completed"


def test_the_pattern_matches_a_pick_up_from_a_pile_and_not_a_give():
    taken = TriggerSpec(
        id="idol-taken",
        when=ItemAcquiredPattern(item_id=IDOL),
        repeatable=True,
        consequences=(SetFlag(key="seen", value=True),),
    )
    session = _played(_shrine(triggers=(taken,)))
    _take_altar(session)
    holder, idol = _idol(session)
    other = next(member.id for member in session.party.members if member.id != holder)
    session.flags.pop("seen")

    assert session.execute(GiveItems(character_id=holder, recipient_id=other, item_ids=(idol.instance_id,))).accepted
    assert "seen" not in session.flags, "a give reports an ItemsGivenEvent, which the pattern doesn't match"
    assert _idol(session) == (other, idol)

    assert session.execute(DropItems(character_id=other, item_ids=(idol.instance_id,))).accepted
    assert _idol(session) is None and not _holds(session)
    assert session.execute(TakeTreasure(feature_id="pile")).accepted
    assert session.flags["seen"] is True
    assert _idol(session)[1].authored_id == IDOL


def test_the_pattern_ignores_a_piece_with_no_authored_id():
    taken = TriggerSpec(
        id="idol-taken", when=ItemAcquiredPattern(item_id=IDOL), consequences=(SetFlag(key="x", value=True),)
    )
    adventure = _shrine(triggers=(taken,))
    session = _played(adventure)
    first = session.party.members[0].id
    assert session.execute(GrantValuable(character_id=first, kind="jewellery", name="Jade idol", value_gp=5)).accepted
    assert session.fired_triggers == []


# ---------------------------------------------------------------------- the condition


def test_the_condition_holds_while_a_member_carries_the_piece_and_not_after_its_sale():
    session = _played(_shrine())
    assert not _holds(session) and _holds(session, negate=True)
    _take_altar(session)
    assert _holds(session) and not _holds(session, negate=True)
    holder, idol = _idol(session)
    assert first_holder(session.party.members, IDOL).id == holder

    assert session.execute(TravelToTown()).accepted
    assert _holds(session)
    sold = session.execute(SellTreasure(item_ids=(idol.instance_id,)))
    assert sold.accepted
    (event,) = [event for event in sold.events if isinstance(event, TreasureSoldEvent)]
    assert event.instance_ids == (idol.instance_id,)
    assert not _holds(session) and _holds(session, negate=True)
    assert first_holder(session.party.members, IDOL) is None


def test_the_condition_reads_a_dead_members_pack_as_it_reads_an_item():
    session = _played(_shrine())
    _take_altar(session)
    holder, idol = _idol(session)
    assert session.execute(GrantItem(character_id=holder, item_id="holy_water")).accepted
    kill(session.member(holder))
    assert _holds(session) and _holds(session, "holy_water"), "the party carries its dead and their packs"

    taker = next(member.id for member in session.party.members if member.id != holder)
    assert session.execute(TakeItems(character_id=taker, from_id=holder, item_ids=(idol.instance_id,))).accepted
    assert _idol(session) == (taker, idol)
    assert _holds(session)


def test_a_removed_member_takes_a_piece_the_adventure_names_only_when_given_away():
    delivery = TriggerSpec(
        id="delivery",
        when=TownEnteredPattern(),
        conditions=(HasItemCondition(item_id=IDOL),),
        consequences=(RemoveItem(character_id=CARRIER_SELECTOR, item_id=IDOL),),
    )
    session = _played(_shrine(triggers=(delivery,)))
    _take_altar(session)
    holder, idol = _idol(session)
    refused = session.execute(RemoveMember(character_id=holder))
    assert not refused.accepted
    assert (refused.rejections[0].code, refused.rejections[0].params["item"]) == (
        "party.remove.carries_quest_item",
        IDOL,
    )
    other = next(member.id for member in session.party.members if member.id != holder)
    assert session.execute(RemoveMember(character_id=holder, give_to=other)).accepted
    assert _idol(session) == (other, idol)


# ---------------------------------------------------------------------- the removal


def _removal(selector: str) -> TriggerSpec:
    return TriggerSpec(
        id="take-it",
        when=FlagSetPattern(key="take"),
        consequences=(RemoveItem(character_id=selector, item_id=IDOL),),
    )


def _carried_by(session: GameSession, index: int) -> ValuableInstance:
    """Take the altar, hand the idol to the member at `index` in marching order, and return it."""
    _take_altar(session)
    holder, idol = _idol(session)
    target = session.party.members[index].id
    if holder != target:
        assert session.execute(
            GiveItems(character_id=holder, recipient_id=target, item_ids=(idol.instance_id,))
        ).accepted
    return idol


@pytest.mark.parametrize("index", [0, 2])
def test_the_carrier_selector_takes_the_piece_from_whoever_has_it(index):
    session = _played(_shrine(triggers=(_removal(CARRIER_SELECTOR),)))
    idol = _carried_by(session, index)
    result = session.execute(SetFlag(key="take", value=True))
    (removed,) = [event for event in session.event_log if isinstance(event, ItemsRemovedEvent)]
    assert removed.character_id == session.party.members[index].id
    assert removed.item_ids == (idol.instance_id,)
    assert dict(removed.valuable_names) == {idol.instance_id: "Jade idol"}
    assert result.accepted and _idol(session) is None and not _holds(session)
    removal = next(command for command in session.command_log if isinstance(command, RemoveItem))
    assert (removal.character_id, removal.item_id, removal.source) == (
        session.party.members[index].id,
        IDOL,
        "trigger:take-it",
    )


def test_the_carrier_selector_finds_nobody_once_the_piece_is_sold():
    session = _played(_shrine(triggers=(_removal(CARRIER_SELECTOR),)))
    _take_altar(session)
    assert session.execute(TravelToTown()).accepted
    assert session.execute(SellTreasure(item_ids=(_idol(session)[1].instance_id,))).accepted
    session.execute(SetFlag(key="take", value=True))
    assert not any(isinstance(event, ItemsRemovedEvent) for event in session.event_log)
    (note,) = [event for event in session.event_log if isinstance(event, NoteRecordedEvent)]
    assert "no living member carries it for @carrier" in note.text


def test_the_first_selector_takes_the_piece_from_the_first_member_alone():
    session = _played(_shrine(triggers=(_removal(FIRST_LIVING_SELECTOR),)))
    _carried_by(session, 0)
    session.execute(SetFlag(key="take", value=True))
    assert _idol(session) is None

    elsewhere = _played(_shrine(triggers=(_removal(FIRST_LIVING_SELECTOR),)))
    idol = _carried_by(elsewhere, 1)
    elsewhere.execute(SetFlag(key="take", value=True))
    assert _idol(elsewhere) == (elsewhere.party.members[1].id, idol), "the first member doesn't carry it"
    (note,) = [event for event in elsewhere.event_log if isinstance(event, NoteRecordedEvent)]
    assert "items.remove.not_carried" in note.text


def test_the_party_selector_takes_the_piece_from_its_carrier_and_notes_the_rest():
    session = _played(_shrine(triggers=(_removal(PARTY_SELECTOR),)))
    idol = _carried_by(session, 1)
    session.execute(SetFlag(key="take", value=True))
    assert _idol(session) is None
    (removed,) = [event for event in session.event_log if isinstance(event, ItemsRemovedEvent)]
    assert (removed.character_id, removed.item_ids) == (session.party.members[1].id, (idol.instance_id,))
    notes = [event for event in session.event_log if isinstance(event, NoteRecordedEvent)]
    assert len(notes) == len(session.party.members) - 1


def test_a_referee_removal_by_authored_id_takes_one_piece_and_refuses_a_larger_quantity():
    session = _played(_shrine())
    _take_altar(session)
    holder, idol = _idol(session)
    refused = session.execute(RemoveItem(character_id=holder, item_id=IDOL, quantity=2))
    assert [rejection.code for rejection in refused.rejections] == ["items.remove.not_carried"]
    assert _idol(session) == (holder, idol), "a refusal changes nothing"
    other = next(member.id for member in session.party.members if member.id != holder)
    assert not session.execute(RemoveItem(character_id=other, item_id=IDOL)).accepted
    removed = session.execute(RemoveItem(character_id=holder, item_id=IDOL))
    assert removed.accepted
    (event,) = removed.events
    assert isinstance(event, ItemsRemovedEvent) and event.item_ids == (idol.instance_id,)
    assert _idol(session) is None


# ---------------------------------------------------------------------- the delivery


def _delivery() -> TriggerSpec:
    return TriggerSpec(
        id="deliver-idol",
        when=TownEnteredPattern(),
        conditions=(HasItemCondition(item_id=IDOL),),
        consequences=(
            RemoveItem(character_id=CARRIER_SELECTOR, item_id=IDOL),
            GrantCoins(character_id=FIRST_LIVING_SELECTOR, coins=Coins(gp=1000)),
        ),
    )


def test_a_town_delivery_takes_the_piece_and_pays_and_replays_the_same():
    session = _played(_shrine(triggers=(_delivery(),)))
    _take_altar(session)
    first = session.party.members[0]
    gold_before = first.inventory.purse.gp
    assert session.execute(TravelToTown()).accepted
    assert session.fired_triggers == ["deliver-idol"]
    assert _idol(session) is None
    assert first.inventory.purse.gp >= gold_before + 1000

    fresh = _replayed(session)
    live, again = session_state(session), session_state(fresh)
    assert live["adventure_state"].pop("listener_state") == {"osrlib.interpreter": {}}
    assert again["adventure_state"].pop("listener_state") == {}
    assert live == again


def test_a_town_return_without_the_piece_delivers_nothing():
    session = _played(_shrine(triggers=(_delivery(),)))
    _take_altar(session)
    holder, idol = _idol(session)
    assert session.execute(DropItems(character_id=holder, item_ids=(idol.instance_id,))).accepted
    assert session.execute(TravelToTown()).accepted
    assert session.fired_triggers == []


# ---------------------------------------------------------------------- the gate


def test_a_gate_that_consumes_the_piece_takes_it_on_the_opening_and_refuses_after():
    gate = GateSpec(condition=HasItemCondition(item_id=IDOL, consumes=True))
    session = _played(_shrine(gate=gate))
    assert session.execute(EnterDungeon(dungeon_id="vault")).accepted
    refused = session.execute(OpenDoor(direction=Direction.EAST))
    assert [rejection.code for rejection in refused.rejections] == ["exploration.door.gate_refused"]

    (feature,) = session.view(Visibility.PLAYER).explored[0].features
    assert session.execute(TakeTreasure(feature_id=feature.id)).accepted
    holder, idol = _idol(session)
    view = session.view(Visibility.PLAYER)
    opened = session.execute(OpenDoor(direction=Direction.EAST))
    assert opened.accepted, opened.rejections
    (consumed,) = [event for event in opened.events if isinstance(event, ItemConsumedEvent)]
    assert (consumed.character_id, consumed.item_id) == (holder, idol.instance_id)
    assert dict(consumed.item_names) == {idol.instance_id: view.item_names[idol.instance_id]}
    assert dict(consumed.valuable_names) == {idol.instance_id: "Jade idol"}
    assert dict(consumed.valuable_phrases) == {idol.instance_id: view.valuable_phrases[idol.instance_id]}
    assert _idol(session) is None and not _holds(session)


# ---------------------------------------------------------------------- validation


def _errors(adventure: Adventure) -> list[str]:
    with pytest.raises(ContentValidationError) as raised:
        validate_adventure(adventure, load_monsters(), load_equipment())
    return str(raised.value).splitlines()[1:]


def test_an_adventure_that_names_its_valuable_everywhere_validates():
    gate = GateSpec(condition=HasItemCondition(item_id=IDOL, consumes=True))
    taken = TriggerSpec(
        id="taken", when=ItemAcquiredPattern(item_id=IDOL), consequences=(SetFlag(key="t", value=True),)
    )
    validate_adventure(_shrine(triggers=(taken, _delivery()), gate=gate), load_monsters(), load_equipment())


@pytest.mark.parametrize(
    ("valuables", "line"),
    [
        (
            (
                ValuableSpec(id=IDOL, kind="gem", value_gp=1),
                ValuableSpec(id=IDOL, kind="gem", value_gp=2),
            ),
            "vault level 1: feature 'altar' valuable 'jade_idol': id is not unique among the adventure's valuables",
        ),
        (
            (ValuableSpec(id="torch", kind="gem", value_gp=1),),
            "vault level 1: feature 'altar' valuable 'torch': id is also an item id in the equipment catalog",
        ),
        (
            (ValuableSpec(id="potion_of_healing", kind="gem", value_gp=1),),
            "vault level 1: feature 'altar' valuable 'potion_of_healing': id is also an item id in the magic-item "
            "catalog",
        ),
        (
            (ValuableSpec(id="valuable-0001", kind="gem", value_gp=1),),
            "vault level 1: feature 'altar' valuable 'valuable-0001': id has the form of an instance id the session "
            "gives out",
        ),
    ],
)
def test_a_valuable_id_that_names_two_things_fails_validation(valuables, line):
    assert _errors(_shrine(valuables=valuables)) == [line]


def test_a_valuable_id_shared_across_levels_fails_validation():
    shrine = _shrine()
    level = shrine.dungeons[0].levels[0]
    second = level.model_copy(update={"number": 2, "entrance": None})
    adventure = shrine.model_copy(
        update={"dungeons": (shrine.dungeons[0].model_copy(update={"levels": (level, second)}),)}
    )
    assert _errors(adventure) == [
        "vault level 2: feature 'altar' valuable 'jade_idol': id is not unique among the adventure's valuables"
    ]


def test_an_id_that_is_no_valuable_still_fails_as_an_unknown_item():
    taken = TriggerSpec(
        id="taken",
        when=ItemAcquiredPattern(item_id="ruby_idol"),
        conditions=(HasItemCondition(item_id="ruby_idol"),),
        consequences=(RemoveItem(character_id=CARRIER_SELECTOR, item_id="ruby_idol"),),
    )
    assert _errors(_shrine(triggers=(taken,))) == [
        "trigger 'taken': pattern references unknown item 'ruby_idol'",
        "trigger 'taken': condition references unknown item 'ruby_idol'",
        "trigger 'taken': consequence 0 references unknown item 'ruby_idol'",
    ]


def test_a_grant_and_a_door_key_cant_name_a_valuable():
    granted = TriggerSpec(
        id="granted",
        when=TownEnteredPattern(),
        consequences=(GrantItem(character_id=FIRST_LIVING_SELECTOR, item_id=IDOL),),
    )
    adventure = _shrine(triggers=(granted,))
    level = adventure.dungeons[0].levels[0]
    keyed = level.model_copy(
        update={"edges": {"1,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec(locked=True, key_item_id=IDOL))}}
    )
    adventure = adventure.model_copy(
        update={"dungeons": (adventure.dungeons[0].model_copy(update={"levels": (keyed,)}),)}
    )
    assert _errors(adventure) == [
        "vault level 1: door 1,0:west key references unknown item 'jade_idol'",
        "trigger 'granted': consequence 0 references unknown item 'jade_idol'",
    ]


def test_an_authored_removal_of_more_than_one_piece_fails_validation():
    removal = TriggerSpec(
        id="take-two",
        when=TownEnteredPattern(),
        consequences=(RemoveItem(character_id=CARRIER_SELECTOR, item_id=IDOL, quantity=2),),
    )
    assert _errors(_shrine(triggers=(removal,))) == [
        "trigger 'take-two': consequence 0 removes 2 of valuable 'jade_idol'; a valuable is one object, so its "
        "removal has quantity 1"
    ]


def test_a_gate_on_an_unplaced_valuable_id_fails_validation():
    gate = GateSpec(condition=HasItemCondition(item_id="ruby_idol"))
    assert _errors(_shrine(gate=gate)) == ["vault level 1: door 1,0:west gate references unknown item 'ruby_idol'"]


# ---------------------------------------------------------------------- an item that shares the id


def _recruit_with(template: GearTemplate) -> Character:
    """A level 1 fighter with no id, carrying one of `template`, as another adventure's bundle could leave him."""
    definition = load_classes().get("fighter")
    return Character(
        name="Ylva",
        class_id="fighter",
        race=definition.race,
        level=1,
        xp=0,
        scores={ability: 12 for ability in AbilityScore},
        alignment="neutral",
        max_hp=7,
        current_hp=7,
        inventory=Inventory(items=[ItemInstance(template=template, quantity=1)]),
    )


def test_an_authored_valuable_id_names_the_valuable_and_not_an_item_with_that_id():
    """The real idol lies on the floor, and a recruit carries gear called "idol" from another adventure's bundle."""
    removal = TriggerSpec(
        id="take-it",
        when=FlagSetPattern(key="take"),
        consequences=(RemoveItem(character_id=CARRIER_SELECTOR, item_id="idol"),),
    )
    valuables = (ValuableSpec(id="idol", kind="jewellery", name="Jade idol", value_gp=500),)
    session = _played(_shrine(triggers=(removal,), valuables=valuables))
    _take_altar(session)
    holder = next(member for member in session.party.members if member.inventory.valuables)
    (piece,) = holder.inventory.valuables
    assert session.execute(DropItems(character_id=holder.id, item_ids=(piece.instance_id,))).accepted
    assert session.valuable_ids == frozenset({"idol"})

    added = session.execute(AddMember(character=_recruit_with(GearTemplate(id="idol", name="Idol", cost_gp=0))))
    assert added.accepted, added.rejections
    recruit = session.party.members[-1]

    assert not _holds(session, "idol")
    assert first_holder(session.party.members, "idol", valuable_ids=session.valuable_ids) is None
    refused = session.execute(RemoveItem(character_id=recruit.id, item_id="idol"))
    assert [rejection.code for rejection in refused.rejections] == ["items.remove.not_carried"]
    session.execute(SetFlag(key="take", value=True))
    (note,) = [event for event in session.event_log if isinstance(event, NoteRecordedEvent)]
    assert "no living member carries it for @carrier" in note.text
    (stack,) = recruit.inventory.items
    assert (stack.template.id, stack.quantity) == ("idol", 1), "the stack is untouched"

    loaded = load_game(json.loads(json.dumps(save_game(session))))
    assert loaded.valuable_ids == frozenset({"idol"}), "a loaded save rebuilds the ids from its adventure"
    assert not _holds(loaded, "idol")


def test_a_description_variant_can_name_a_valuable():
    """A variant's `has_item` condition accepts the id, and the town reads differently while the party has the idol."""
    adventure = _shrine()
    variant = DescriptionVariant(condition=HasItemCondition(item_id=IDOL), text="The collector watches you closely.")
    adventure = adventure.model_copy(
        update={"town": adventure.town.model_copy(update={"description_when": (variant,)})}
    )
    validate_adventure(adventure, load_monsters(), load_equipment())
    session = _played(adventure)
    _take_altar(session)
    assert _holds(session)


def _guarded_shrine() -> Adventure:
    """The shrine, with a wandering table whose rows, the idol's guardians, come only while the party has the idol."""
    guardians = tuple(
        WanderingRow(
            roll=roll,
            name=name,
            entry=MonsterEncounterEntry(kind="monster", monster_ids=("ogre",)),
            count_fixed=1,
            requires=HasItemCondition(item_id=IDOL),
        )
        for roll, name in ((1, "the idol's guardian"), (2, "the idol's second guardian"))
    )
    table = WanderingTable(id="shrine", label="The shrine", min_level=1, max_level=1, dice="1d2", rows=guardians)
    adventure = _shrine()
    level = adventure.dungeons[0].levels[0]
    level = level.model_copy(update={"wandering": WanderingSpec(chance_in_six=6, interval_turns=1, table=table)})
    return adventure.model_copy(update={"dungeons": (adventure.dungeons[0].model_copy(update={"levels": (level,)}),)})


def test_a_wandering_row_can_require_a_valuable_and_reads_it_alone():
    adventure = _guarded_shrine()
    validate_adventure(adventure, load_monsters(), load_equipment())
    session = _played(adventure)
    assert session.execute(EnterDungeon(dungeon_id="vault")).accepted
    added = session.execute(AddMember(character=_recruit_with(GearTemplate(id=IDOL, name="Idol", cost_gp=0))))
    assert added.accepted, added.rejections

    events, encountered = exploration.wandering_check(session)
    (check,) = [event for event in events if isinstance(event, WanderingCheckEvent)]
    assert not encountered and check.absent_row is not None, "gear named like the idol doesn't count"

    (feature,) = session.view(Visibility.PLAYER).explored[0].features
    taken = session.execute(TakeTreasure(feature_id=feature.id))
    assert taken.accepted
    (check,) = [event for event in taken.events if isinstance(event, WanderingCheckEvent)]
    assert check.encounter and check.absent_row is None, "the guardian comes once a member carries the idol"

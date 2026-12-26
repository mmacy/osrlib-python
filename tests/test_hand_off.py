"""A party leaves one adventure and starts another: the hand-off, the start, and the party's own document."""

import json

import pytest

from crawl_fixtures import build_party, schema_five_delve
from osrlib.core.character import party_from_document, party_to_document
from osrlib.core.effects import ActiveCondition, Condition, EffectDefinition, has_condition
from osrlib.core.items import (
    AmmunitionTemplate,
    GearTemplate,
    Inventory,
    ItemInstance,
    MagicItemInstance,
    ValuableInstance,
)
from osrlib.core.monsters import IdAllocator
from osrlib.core.rng import RngStreams
from osrlib.core.spells import MemorizedSpell, SpellTemplate
from osrlib.core.treasure import TREASURE_STREAM, instantiate_magic_item
from osrlib.crawl.adventure import Adventure, RetainerCandidate, TownRetainers, TownSpec
from osrlib.crawl.commands import (
    AdvanceTime,
    CastSpell,
    CompleteQuest,
    DamageMember,
    DismissRetainer,
    DropItems,
    EnterDungeon,
    EquipItem,
    GrantItem,
    LeaveAdventure,
    MoveParty,
    OpenDoor,
    PlaceParty,
    RemoveMember,
    SeekRetainers,
    SellTreasure,
    SessionMode,
    SetFlag,
    SetMemberCondition,
    SetRetainer,
    TakeTreasure,
    TravelToTown,
    UnequipItem,
    UseItem,
)
from osrlib.crawl.dungeon import (
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    FeatureSpec,
    LevelSpec,
    PartyLocation,
    ValuableSpec,
    WanderingSpec,
)
from osrlib.crawl.gates import GateSpec, HasItemCondition
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.party import Party
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession
from osrlib.crawl.states import Handoff
from osrlib.crawl.triggers import ItemAcquiredPattern, TimeElapsedPattern, TriggerSpec
from osrlib.data import load_equipment
from osrlib.errors import ContentValidationError, StartRefused
from osrlib.persistence import (
    MAX_PARTY_STATE_ITEMS,
    load_game,
    load_party_state,
    replay_session,
    save_game,
    save_party_state,
    session_state,
)

LEAD, SECOND, THIRD, MAGE = (f"character-000{number}" for number in range(1, 5))
IN_THE_VAULT = EnterDungeon(dungeon_id="vault")


def adventure(name: str = "The mines") -> Adventure:
    """A vault with a door that opens and one that needs the vault's own key, and an idol that ends the adventure."""
    gear = load_equipment()
    bow = gear.get("short_bow").model_copy(update={"id": "yew-bow"})
    arrows = AmmunitionTemplate.model_validate(
        {**gear.get("arrows").model_dump(), "id": "yew-arrows", "fired_by": ("yew-bow",)}
    )
    key = GearTemplate(id="silver-key", name="Silver key", cost_gp=0)
    glow = SpellTemplate(
        id="glow",
        name="Silver light",
        spell_list="magic_user",
        level=1,
        duration="1 day",
        duration_spec={"kind": "fixed", "amount": 1, "unit": "day"},
        range="30 feet",
        range_spec={"kind": "feet", "feet": 30},
        modes=[
            {
                "key": "cast",
                "targeting": {"mode": "single"},
                "effect": {"kind": "modifiers", "modifiers": [{"kind": "attack_bonus", "value": 1}]},
            }
        ],
    )
    locked = DoorSpec(requires=GateSpec(condition=HasItemCondition(item_id="silver-key")))
    level = LevelSpec(
        number=1,
        width=3,
        height=1,
        light="daylight",
        entrance=(0, 0),
        edges={"1,0:west": Edge(kind="door", door=DoorSpec()), "2,0:west": Edge(kind="door", door=locked)},
        features=(
            FeatureSpec(
                id="shrine",
                kind="treasure_cache",
                cell=(0, 0),
                valuables=(ValuableSpec(id="idol", kind="jewellery", name="Jade idol", value_gp=500),),
            ),
        ),
        wandering=WanderingSpec(chance_in_six=0),
    )
    found = ObjectiveSpec(id="found", when=TriggerClause(pattern=ItemAcquiredPattern(item_id="idol")))
    return Adventure(
        name=name,
        town=TownSpec(name="Home", travel_turns={"vault": 0}),
        dungeons=(DungeonSpec(id="vault", levels=(level,)),),
        items=(bow, arrows, key),
        spells=(glow,),
        quests=(
            QuestSpec(id="last", name="The idol", objectives=(found,), concludes_adventure=True, wins_on="completion"),
        ),
    )


def play(game: GameSession, *commands) -> list:
    """Execute the commands and return the events of all of them."""
    events = []
    for command in commands:
        result = game.execute(command)
        assert result.accepted, (command, result.rejections)
        events.extend(result.events)
    return events


def codes(rejections) -> list[str]:
    return [rejection.code for rejection in rejections]


def hand_over(game: GameSession) -> Handoff:
    """Leave the adventure from town and hand it off."""
    play(game, LeaveAdventure())
    return game.hand_off()


def carried_over(party: Party) -> Party:
    """The party as an earlier release carried one to its next game, by way of the party document."""
    members = party_from_document(party_to_document(party.members))
    return Party(members=members)


class TestHandingOff:
    def test_the_party_leaves_the_place_and_the_session_stays_as_it_was(self):
        game = GameSession.new(build_party(), adventure(), seed=3)
        play(
            game,
            IN_THE_VAULT,
            GrantItem(character_id=LEAD, item_id="yew-bow"),
            SetMemberCondition(character_id=LEAD, condition="blind"),
            TakeTreasure(feature_id="shrine"),
            OpenDoor(direction=Direction.EAST),
        )
        lit = EffectDefinition(kind="light", duration_unit="day", duration_amount=1)
        cell = game.ledger.attach(
            lit, "cell:vault:1:0,0", clock=game.clock, allocator=game.allocator, registry=game.registry()
        )[0]
        play(game, CompleteQuest(quest_id="last"))
        before = session_state(game)
        handed = game.hand_off()
        assert session_state(game) == before

        party, state = handed.party_state, handed.adventure_state
        assert game.dungeon_state.location.kind == "dungeon" and state.dungeon.location.kind == "town"
        (door,) = game.dungeon_state.doors.values()
        assert door.open and not next(iter(state.dungeon.doors.values())).open
        assert [effect.target_ref for effect in party.ledger.effects] == [LEAD]
        assert state.parked_effects == [cell]
        assert party.party.member(LEAD).inventory.items[-1].template.id == "@the-mines/yew-bow"
        assert party.party.member(LEAD).inventory.valuables[0].authored_id == "@the-mines/idol"
        # The arrows come too, or the engine would take the bow for one that needs none.
        assert [item.id for item in party.items] == ["@the-mines/yew-arrows", "@the-mines/yew-bow"]
        assert state.left_round == party.clock.rounds == game.clock.rounds
        assert party.needed == {}, "the party won, so nothing holds it to what the adventure wrote"
        assert list(handed.setting_state.towns) == ["the-mines"]

    def test_only_an_ended_session_can_be_handed_off(self):
        game = GameSession.new(build_party(), adventure(), seed=3)
        assert codes(game.check_hand_off()) == ["session.hand_off.still_playing"]
        with pytest.raises(ValueError, match=r"session\.hand_off\.still_playing"):
            game.hand_off()
        play(game, LeaveAdventure())
        assert game.check_hand_off() == ()
        with pytest.raises(ValueError, match="invalid adventure key"):
            game.check_hand_off("The mines")

    def test_an_adventure_with_a_reserved_id_plays_but_cannot_be_handed_off(self):
        # Only a save from before the form was reserved has one, so it goes in behind the validation.
        game = GameSession.new(build_party(), adventure(), seed=3)
        game.adventure = game.adventure.model_copy(
            update={"items": (*game.adventure.items, GearTemplate(id="@old/key", name="Key", cost_gp=0))}
        )
        play(game, LeaveAdventure())
        (rejection,) = game.check_hand_off()
        assert (rejection.code, rejection.params) == ("session.hand_off.reserved_id", {"id": "@old/key"})

    def test_an_unfinished_adventure_records_what_it_needs_under_the_key_asked_for(self):
        game = GameSession.new(build_party(), adventure(), seed=3)
        play(game, LeaveAdventure())
        handed = game.hand_off("lost-mines")
        assert handed.party_state.needed == {"lost-mines": ["@lost-mines/idol", "@lost-mines/silver-key"]}
        assert handed.adventure_state.key == "lost-mines"
        assert list(handed.setting_state.towns) == ["lost-mines"]


class TestStartingFromAHandOff:
    def test_a_party_plays_one_adventure_and_goes_on_to_the_next_as_itself(self):
        party = build_party()
        party.members[3].memorized_spells = (MemorizedSpell(spell_id="glow"),)
        mines = GameSession.new(party, adventure(), seed=3)
        play(
            mines,
            CastSpell(character_id=MAGE, spell_id="glow", mode="cast", targets=(LEAD,)),
            GrantItem(character_id=LEAD, item_id="yew-bow"),
            GrantItem(character_id=LEAD, item_id="silver-key"),
            GrantItem(character_id=SECOND, item_id="potion_of_healing"),
            IN_THE_VAULT,
            TakeTreasure(feature_id="shrine", recipient_id=LEAD),
            TravelToTown(),
            AdvanceTime(n=5, unit="turn"),
        )
        handed = hand_over(mines)

        # The tomb has the mines' ids for things of its own, so nothing from the mines may pass for one of them.
        tomb = GameSession.new(handed.party_state, adventure("The tomb"), seed=9, setting_state=handed.setting_state)
        assert tomb.clock.rounds == mines.clock.rounds and tomb.hour == mines.hour
        assert tomb.allocator == mines.allocator
        assert [effect.effect_id for effect in tomb.ledger.effects] == [e.effect_id for e in mines.ledger.effects]
        assert tomb.party.members[0].inventory.purse == mines.party.members[0].inventory.purse
        assert tomb.adventure_state.opened_round == tomb.clock.rounds and tomb.mode is SessionMode.TOWN
        assert list(tomb.setting_state.towns) == ["the-mines", "the-tomb"]

        glow = tomb.ledger.effects[0]
        play(tomb, GrantItem(character_id=SECOND, item_id="potion_of_healing"))
        assert [item.instance_id for item in tomb.member(SECOND).inventory.items[-2:]] == [
            "magic-item-0001",
            "magic-item-0002",
        ]
        play(
            tomb,
            IN_THE_VAULT,
            DropItems(character_id=LEAD, item_ids=("@the-mines/yew-bow",)),
            TakeTreasure(feature_id="pile", recipient_id=LEAD),
            OpenDoor(direction=Direction.EAST),
            MoveParty(direction=Direction.EAST),
        )
        assert codes(tomb.execute(OpenDoor(direction=Direction.EAST)).rejections) == ["exploration.door.gate_refused"]
        play(tomb, GrantItem(character_id=LEAD, item_id="silver-key"), OpenDoor(direction=Direction.EAST))

        # What the mines still need stays with the party while it plays the tomb.
        assert codes(tomb.execute(RemoveMember(character_id=LEAD)).rejections) == ["party.remove.carries_quest_item"]
        play(tomb, PlaceParty(location=PartyLocation(kind="town"), ends_expedition=True))
        (idol,) = tomb.member(LEAD).inventory.valuables
        assert codes(tomb.execute(SellTreasure(item_ids=(idol.instance_id,))).rejections) == ["town.sell.still_needed"]

        play(tomb, AdvanceTime(n=glow.expires_round - tomb.clock.rounds - 1, unit="round"))
        assert tomb.ledger.active_on(LEAD, "@the-mines/glow")
        play(tomb, AdvanceTime(n=1, unit="round"))
        assert not tomb.ledger.active_on(LEAD, "@the-mines/glow") and not tomb.member(LEAD).stat_modifiers

        saved = json.loads(json.dumps(save_game(tomb)))
        assert session_state(load_game(saved)) == session_state(tomb)
        assert session_state(replay_session(saved)) == session_state(tomb)

    def test_a_statue_who_carries_what_an_earlier_adventure_needs_cannot_be_dismissed(self):
        mines = GameSession.new(build_party(), adventure(), seed=3)
        play(
            mines,
            SetRetainer(member_id=SECOND, employer_id=LEAD),
            GrantItem(character_id=SECOND, item_id="silver-key"),
            SetMemberCondition(character_id=SECOND, condition="petrified"),
        )
        tomb = GameSession.new(hand_over(mines).party_state, adventure("The tomb"), seed=9)
        (refusal,) = tomb.execute(DismissRetainer(member_id=SECOND)).rejections
        assert (refusal.code, refusal.params["item"]) == ("party.remove.carries_quest_item", "@the-mines/silver-key")

    def test_an_effect_that_two_members_shared_ends_for_both_after_a_hand_off(self):
        document = schema_five_delve()
        old = document["payload"]
        for member in old["party"]["members"][:2]:
            member["conditions"] = [{"condition": "blind", "effect_id": "effect-0001"}]
        old["ledger"]["effects"] = [
            {
                "effect_id": "effect-0001",
                "target_ref": old["party"]["members"][1]["id"],
                "definition": {"kind": "blindness", "condition": "blind"},
                "attached_round": old["clock_rounds"],
                "expires_round": old["clock_rounds"] + 600,
            }
        ]
        game = load_game(document)
        play(game, PlaceParty(location=PartyLocation(kind="town"), ends_expedition=True))
        tomb = GameSession.new(hand_over(game).party_state, adventure("The tomb"), seed=9)
        assert [has_condition(member, Condition.BLIND) for member in tomb.party.members[:2]] == [False, True]
        play(tomb, AdvanceTime(n=600, unit="round"))
        assert not any(has_condition(member, Condition.BLIND) for member in tomb.party.members)

    def test_time_counts_from_the_start_of_this_adventure(self):
        bell = TriggerSpec(id="bell", when=TimeElapsedPattern(turns=6), consequences=(SetFlag(key="rung", value=True),))
        mines = GameSession.new(build_party(), adventure(), seed=3)
        play(mines, AdvanceTime(n=10, unit="turn"))
        tomb = GameSession.new(
            hand_over(mines).party_state,
            adventure("The tomb").model_copy(update={"triggers": (bell,)}),
            seed=9,
        )
        tomb.register_listener(Interpreter(tomb))
        play(tomb, AdvanceTime(n=5, unit="turn"))
        assert tomb.flags == {}
        play(tomb, AdvanceTime(n=1, unit="turn"))
        assert tomb.flags == {"rung": True}

    def test_an_adventure_played_again_gets_the_next_free_key(self):
        first = hand_over(GameSession.new(build_party(), adventure(), seed=3))
        again = GameSession.new(first.party_state, adventure(), seed=9, setting_state=first.setting_state)
        assert again.adventure_state.key == "the-mines-2"
        assert again.party_state.needed == first.party_state.needed
        second = hand_over(again)
        assert list(second.party_state.needed) == ["the-mines", "the-mines-2"]
        assert codes(again.check_hand_off("the-mines")) == ["session.hand_off.key_in_use"]


class TestRefusals:
    """`check_new` is empty exactly when `new` accepts, and `new` raises the rejections it returns."""

    @staticmethod
    def refused(party, played: Adventure, **fields) -> list[str]:
        rejections = GameSession.check_new(party, played, seed=9, **fields)
        with pytest.raises(StartRefused) as raised:
            GameSession.new(party, played, seed=9, **fields)
        assert raised.value.rejections == rejections and str(raised.value)
        return codes(rejections)

    def test_an_adventure_or_a_plain_party_that_is_invalid(self):
        broken = adventure().model_copy(update={"items": ()})
        party = build_party()
        assert self.refused(party, broken) == ["session.start.adventure_invalid"]
        party.members[0].id = party.members[1].id = "character-0002"
        assert self.refused(party, adventure()) == ["session.start.party_invalid"]
        assert [member.id for member in party.members[2:]] == [None, None]

    def test_a_check_leaves_a_plain_party_as_it_was(self):
        party = build_party()
        before = party.model_copy(deep=True)
        assert GameSession.check_new(party, adventure(), seed=9) == ()
        assert party == before

    def test_a_party_that_fell_a_trip_that_is_open_and_a_key_that_is_taken(self):
        game = GameSession.new(build_party(), adventure(), seed=3)
        play(game, IN_THE_VAULT)
        assert self.refused(game.party_state, adventure("The tomb")) == ["session.start.expedition_open"]
        play(game, *(DamageMember(character_id=member.id, amount=member.max_hp) for member in game.party.members))
        state = game.hand_off().party_state
        assert self.refused(state, adventure("The tomb"), key="the-mines") == [
            "session.start.party_fallen",
            "session.start.key_in_use",
        ]

    def test_a_key_that_a_town_has_is_taken_though_the_adventure_is_won(self):
        # The new adventure would get the old one's town, and an applicant there who has its `silver-key`.
        candidate = RetainerCandidate(id="guide", name="Nim", class_id="fighter", item_ids=("silver-key",))
        home = TownSpec(
            name="Home",
            travel_turns={"vault": 0},
            retainers=TownRetainers(applicants_dice="1d4-4", candidates=(candidate,)),
        )
        game = GameSession.new(build_party(), adventure().model_copy(update={"town": home}), seed=3, key="mines")
        play(game, SeekRetainers(), CompleteQuest(quest_id="last"))
        handed = game.hand_off()
        assert not handed.party_state.needed
        towns = {"setting_state": handed.setting_state}
        assert self.refused(handed.party_state, adventure("The tomb"), key="mines", **towns) == [
            "session.start.key_in_use"
        ]
        assert self.refused(build_party(), adventure("The tomb"), key="mines", **towns) == ["session.start.key_in_use"]

    def test_a_party_whose_new_ids_would_pass_the_highest_a_save_can_have(self):
        party = build_party()
        party.members[0].id = "character-999999999998"
        assert self.refused(party, adventure()) == ["session.start.party_invalid"]
        assert [member.id for member in party.members[1:]] == [None] * 3
        party.members[0].id = "character-999999999997"
        game = GameSession.new(party, adventure(), seed=9)
        assert game.party.members[-1].id == "character-1000000000000"
        assert session_state(load_game(save_game(game))) == session_state(game)

    def test_a_state_that_no_save_could_contain(self):
        state = hand_over(GameSession.new(build_party(), adventure(), seed=3)).party_state
        state.allocator.counters["valuable"] = -1
        assert self.refused(state, adventure("The tomb")) == ["session.start.party_invalid"]
        state.allocator.counters["valuable"] = 0
        state.ledger.attach(
            EffectDefinition(kind="light"),
            "cell:vault:1:0,0",
            clock=state.clock,
            allocator=state.allocator,
            registry={},
        )
        assert self.refused(state, adventure("The tomb")) == ["session.start.party_invalid"]

    def test_two_things_with_one_id_are_refused_in_a_state_a_document_and_a_save(self):
        # Using the sword's id drank the potion.
        game = GameSession.new(build_party(), adventure(), seed=3)
        play(game, *(GrantItem(character_id=LEAD, item_id=item) for item in ("potion_of_healing", "sword_plus_1")))
        save = save_game(game)
        state = hand_over(game).party_state
        potion, sword = state.party.members[0].inventory.items[-2:]
        sword.instance_id = potion.instance_id
        assert self.refused(state, adventure("The tomb")) == ["session.start.party_invalid"]
        pack = save["payload"]["party_state"]["party"]["members"][0]["inventory"]
        pack["items"][-1]["instance_id"] = potion.instance_id
        for load, document in ((load_party_state, save_party_state(state)), (load_game, save)):
            with pytest.raises(ContentValidationError, match="more than one magic-item has the id 'magic-item-0001'"):
                load(document)

    def test_a_malformed_argument_is_a_value_error_from_both(self):
        for fields in ({"key": "The tomb"}, {"key": 123}, {"player_handle_key": b"short"}):
            for start in (GameSession.new, GameSession.check_new):
                with pytest.raises(ValueError):
                    start(build_party(), adventure(), seed=9, **fields)
        game = GameSession.new(build_party(), adventure(), seed=3)
        for hand_off in (game.check_hand_off, game.hand_off):
            with pytest.raises(ValueError, match="invalid adventure key 123"):
                hand_off(123)


class TestAPlainPartyStartsClean:
    def test_new_things_never_get_an_id_the_party_brought(self):
        # Issue 969. Both potions the party brings have the same id, as two parties of an earlier release could.
        party = build_party()
        stream = RngStreams(master_seed=1).get(TREASURE_STREAM)
        for member in party.members[:2]:
            member.inventory.items.append(
                instantiate_magic_item("potion_of_healing", tier="basic", stream=stream, allocator=IdAllocator())
            )
        game = GameSession.new(party, adventure(), seed=3)
        play(game, GrantItem(character_id=LEAD, item_id="potion_of_healing"))
        potions = [
            item.instance_id
            for member in game.party.members
            for item in member.inventory.items
            if isinstance(item, MagicItemInstance)
        ]
        assert potions == ["magic-item-0001", "magic-item-0003", "magic-item-0002"]

    def test_one_object_in_two_places_becomes_two_with_ids_of_their_own(self):
        party = build_party()
        potion = MagicItemInstance(instance_id="magic-item-0001", template_id="potion_of_healing")
        party.members[0].inventory.items += [potion, potion]
        # A plain copy of a character shares the pack.
        party.members[1] = party.members[0].model_copy(update={"name": "Twin"})
        kept = party.members[2].inventory
        game = GameSession.new(party, adventure(), seed=3)
        packs = [member.inventory for member in game.party.members]
        potions = [item for pack in packs[:2] for item in pack.items if isinstance(item, MagicItemInstance)]
        assert [item.instance_id for item in potions] == [f"magic-item-000{number}" for number in range(1, 5)]
        assert packs[2] is kept
        play(game, IN_THE_VAULT, UseItem(character_id=LEAD, item_id="magic-item-0002"))
        assert [len(pack.items) for pack in packs[:2]] == [len(packs[1].items) - 1, len(packs[1].items)]
        assert session_state(load_game(save_game(game))) == session_state(game)

    def test_a_potion_and_a_gem_with_one_id_both_keep_it(self):
        party = build_party()
        potion = MagicItemInstance(instance_id="shared", template_id="potion_of_healing")
        party.members[0].inventory.items.append(potion)
        party.members[1].inventory.valuables.append(ValuableInstance(instance_id="shared", kind="gem", value_gp=10))
        game = GameSession.new(party, adventure(), seed=9)
        assert potion.instance_id == game.party.members[1].inventory.valuables[0].instance_id == "shared"

    def test_a_staff_forgets_the_day_it_healed_somebody_in_an_earlier_game(self):
        first = GameSession.new(build_party(), adventure(), seed=3)
        heal = UseItem(character_id=THIRD, item_id="magic-item-0001", target_id=LEAD)
        play(first, GrantItem(character_id=THIRD, item_id="staff_of_healing"), IN_THE_VAULT, heal)
        assert codes(first.execute(heal).rejections) == ["items.use.target_healed_today"]
        play(GameSession.new(carried_over(first.party), adventure(), seed=4), IN_THE_VAULT, heal)

    def test_a_statue_whose_petrification_names_no_effect_can_be_cured(self):
        party = build_party()
        party.members[0].conditions = (ActiveCondition(condition=Condition.PETRIFIED),)
        party.members[3].memorized_spells = (MemorizedSpell(spell_id="stone_to_flesh"),)
        game = GameSession.new(party, adventure(), seed=3)
        assert has_condition(game.member(LEAD), Condition.PETRIFIED)
        play(game, CastSpell(character_id=MAGE, spell_id="stone_to_flesh", mode="restore", targets=(LEAD,)))
        assert not game.member(LEAD).conditions

    def test_no_condition_modifier_or_worn_ring_points_at_an_effect_the_game_lacks(self):
        # Issue 1005.
        first = GameSession.new(build_party(), adventure(), seed=3)
        play(
            first,
            SetMemberCondition(character_id=LEAD, condition="blind"),
            SetMemberCondition(character_id=THIRD, condition="petrified"),
            DamageMember(character_id=MAGE, amount=first.member(MAGE).max_hp),
            GrantItem(character_id=LEAD, item_id="ring_of_regeneration"),
            EquipItem(character_id=LEAD, item_id="magic-item-0001"),
        )
        game = GameSession.new(carried_over(first.party), adventure(), seed=4)
        lead, second, third, mage = game.party.members
        assert not has_condition(lead, Condition.BLIND)
        assert has_condition(third, Condition.PETRIFIED) and has_condition(mage, Condition.DEAD)
        assert [effect.definition.kind for effect in game.ledger.effects] == ["regeneration", "petrification"]

        play(
            game,
            SetMemberCondition(character_id=SECOND, condition="blind"),
            UnequipItem(character_id=LEAD, item_id="magic-item-0001"),
        )
        assert has_condition(second, Condition.BLIND), "the ring ended its own effect and nobody else's"
        stone, blindness = game.ledger.effects
        assert (stone.target_ref, blindness.target_ref) == (THIRD, SECOND)
        game.ledger.release(stone.effect_id, game.registry())
        assert not has_condition(third, Condition.PETRIFIED)

    def test_an_item_that_only_another_adventure_defines_can_be_dropped_and_picked_up(self):
        # Issue 978. The hand-off then names it as it names what the adventure wrote itself.
        party = build_party()
        charm = GearTemplate(id="copper-charm", name="Copper charm", cost_gp=0)
        party.members[0].inventory.items = [ItemInstance(template=charm)]
        game = GameSession.new(party, adventure(), seed=3)
        drop = DropItems(character_id=LEAD, item_ids=("copper-charm",))
        play(game, IN_THE_VAULT, drop)
        game = load_game(save_game(game))
        play(game, TakeTreasure(feature_id="pile", recipient_id=LEAD), TravelToTown())
        assert [item.template for item in game.member(LEAD).inventory.items] == [charm]
        assert hand_over(game).party_state.items[0].id == "@the-mines/copper-charm"

    def test_a_party_that_dropped_the_bow_its_own_arrows_fit_can_be_handed_off(self):
        party = build_party()
        catalog = load_equipment()
        bow = catalog.get("short_bow").model_copy(update={"id": "reed-bow", "name": "Reed bow"})
        arrow = catalog.get("arrows").model_copy(update={"id": "reed-arrow", "name": "Reed", "fired_by": ("reed-bow",)})
        party.members[0].inventory.items = [ItemInstance(template=bow), ItemInstance(template=arrow, quantity=20)]
        game = GameSession.new(party, adventure(), seed=3)
        play(game, IN_THE_VAULT, DropItems(character_id=LEAD, item_ids=("reed-bow",)), TravelToTown(), LeaveAdventure())
        handed = game.hand_off(key="mines")
        (reed,) = [item for item in handed.party_state.items if item.id == "@mines/reed-arrow"]
        assert reed.fired_by == ("@mines/reed-bow",)

    def test_a_retainer_brings_no_baseline_from_the_trip_an_earlier_game_was_on(self):
        first = GameSession.new(build_party(), adventure(), seed=3)
        play(first, SetRetainer(member_id=SECOND, employer_id=LEAD), IN_THE_VAULT)
        assert first.party.retainers[0].treasure_baseline_cp is not None
        game = GameSession.new(first.party.model_copy(deep=True), adventure(), seed=4)
        assert game.party.retainers[0].treasure_baseline_cp is None


class TestThePartyDocument:
    def test_a_party_goes_through_its_document_to_another_game(self):
        game = GameSession.new(build_party(), adventure(), seed=3)
        play(
            game,
            GrantItem(character_id=LEAD, item_id="yew-bow"),
            SetMemberCondition(character_id=LEAD, condition="blind", rounds=600),
            AdvanceTime(n=10, unit="round"),
        )
        state = hand_over(game).party_state
        document = json.loads(json.dumps(save_party_state(state)))
        assert document["kind"] == "party_state"
        assert load_party_state(document) == state
        assert GameSession.check_new(load_party_state(document), adventure("The tomb"), seed=9) == ()

    def test_a_document_is_checked_as_the_same_block_of_a_save_is(self):
        state = hand_over(GameSession.new(build_party(), adventure(), seed=3)).party_state
        for field, value in (("provisions_day", 4), ("clock", {"rounds": "x"}), ("needed", {"The mines": []})):
            document = save_party_state(state)
            document["payload"][field] = value
            with pytest.raises(ContentValidationError, match=field):
                load_party_state(document)
        document = save_party_state(state)
        del document["payload"]["fallen"]
        with pytest.raises(ContentValidationError, match="fallen"):
            load_party_state(document)
        document = save_party_state(state)
        document["payload"]["extra"] = json.loads("[" * 600 + "]" * 600)
        with pytest.raises(ContentValidationError, match="recursion"):
            load_party_state(document)

    def test_only_a_document_limits_how_much_a_party_carries(self):
        party = build_party()
        gems = [
            ValuableInstance(instance_id=f"valuable-{number:04d}", kind="gem", value_gp=1)
            for number in range(1, MAX_PARTY_STATE_ITEMS + 2)
        ]
        for member in party.members:
            member.inventory = Inventory()
        party.members[0].inventory.valuables = gems
        state = hand_over(GameSession.new(party, adventure(), seed=3)).party_state
        assert GameSession.check_new(state, adventure("The tomb"), seed=9) == ()
        with pytest.raises(ContentValidationError, match="5,001 separate items and valuables"):
            load_party_state(save_party_state(state))
        state.party.members[0].inventory.valuables.pop()
        assert load_party_state(save_party_state(state)) == state

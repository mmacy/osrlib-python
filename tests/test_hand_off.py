"""A party leaves one adventure and starts another: the hand-off, the start, and the party's own document."""

import pytest

from crawl_fixtures import build_party
from osrlib.core.effects import EffectDefinition
from osrlib.core.items import AmmunitionTemplate, GearTemplate
from osrlib.core.spells import SpellTemplate
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    CompleteQuest,
    EnterDungeon,
    GrantItem,
    LeaveAdventure,
    OpenDoor,
    SetMemberCondition,
    TakeTreasure,
)
from osrlib.crawl.dungeon import (
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    FeatureSpec,
    LevelSpec,
    ValuableSpec,
    WanderingSpec,
)
from osrlib.crawl.gates import GateSpec, HasItemCondition
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import ItemAcquiredPattern
from osrlib.data import load_equipment
from osrlib.persistence import session_state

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

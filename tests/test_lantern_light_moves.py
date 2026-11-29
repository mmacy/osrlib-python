"""A burning lantern's light goes where the lantern goes (#564).

A lit torch or lantern is a `light` effect on the member who carries it. Lighting a torch uses the torch up, and a
lantern stays in the pack while its oil burns. In 2.17.0 the effect stayed on the member a lantern left, so the old
holder kept lighting the party and the new holder could light the same lantern a second time. Now a lantern that
leaves a member takes its light with it, with the time it has left, and a dropped lantern goes out.
"""

import json
import random

import pytest

import positions_fixtures as pf
from osrlib.core.combat import incapacitated
from osrlib.core.effects import Condition, grant_condition, has_condition, kill
from osrlib.core.events import Visibility
from osrlib.crawl.commands import (
    AdvanceTime,
    DropItems,
    GiveItems,
    GrantItem,
    LightSource,
    RemoveItem,
    RemoveMember,
    SessionMode,
    TakeItems,
)
from osrlib.crawl.events import ItemsTakenEvent, LightEvent
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, save_game


def lanterns_burning(game: GameSession, member_id: str) -> list:
    return [
        effect
        for effect in game.ledger.active_on(member_id, "light")
        if effect.definition.params.get("source") == "lantern"
    ]


def lanterns_carried(game: GameSession, member_id: str) -> int:
    carried = game.member(member_id).inventory.carried_item("lantern")
    return (
        0
        if carried is None
        else sum(
            entry.quantity
            for entry in game.member(member_id).inventory.all_instances()
            if getattr(getattr(entry, "template", None), "id", None) == "lantern"
        )
    )


def light_lantern(game: GameSession, member_id: str) -> None:
    for item in ("lantern", "oil_flask", "tinder_box"):
        assert game.execute(GrantItem(character_id=member_id, item_id=item)).accepted
    result = game.execute(LightSource(character_id=member_id, item_id="lantern", until_lit=True))
    assert result.accepted
    assert any(event.code == "exploration.light.lit" for event in result.events), "precondition: the lantern lit"


@pytest.fixture
def game() -> GameSession:
    game = pf.session(1)
    light_lantern(game, pf.named(game, "Wren"))
    return game


def test_a_given_lantern_takes_its_light_and_its_time_left(game):
    wren, hild = pf.named(game, "Wren"), pf.named(game, "Hild")
    (burning,) = lanterns_burning(game, wren)
    expires = burning.expires_round
    result = game.execute(GiveItems(character_id=wren, recipient_id=hild, item_ids=("lantern",)))
    assert result.accepted
    assert lanterns_burning(game, wren) == []
    (moved,) = lanterns_burning(game, hild)
    assert (moved.effect_id, moved.expires_round) == (burning.effect_id, expires)
    assert game.party_light()[0]
    view = game.view(Visibility.PLAYER)
    assert [(effect.character_id, effect.kind) for effect in view.effects if effect.kind == "light"] == [
        (hild, "light")
    ]


def test_a_lantern_taken_from_a_sleeper_or_the_dead_takes_its_light(game):
    wren, hild = pf.named(game, "Wren"), pf.named(game, "Hild")
    kill(game.member(wren))
    assert not game.party_light()[0], "a dead member's lantern lights nothing"
    assert game.execute(TakeItems(character_id=hild, from_id=wren, item_ids=("lantern",))).accepted
    assert len(lanterns_burning(game, hild)) == 1
    assert game.party_light()[0], "the party sees by the lantern again"


def test_a_sleepers_lantern_moves_too(game):
    wren, hild = pf.named(game, "Wren"), pf.named(game, "Hild")
    grant_condition(game.member(wren), Condition.ASLEEP, None)
    assert game.execute(TakeItems(character_id=hild, from_id=wren, item_ids=("lantern",))).accepted
    assert (len(lanterns_burning(game, wren)), len(lanterns_burning(game, hild))) == (0, 1)


def test_a_dropped_lantern_goes_out_with_an_event(game):
    wren = pf.named(game, "Wren")
    result = game.execute(DropItems(character_id=wren, item_ids=("lantern",)))
    assert result.accepted
    (out,) = [event for event in result.events if isinstance(event, LightEvent)]
    assert (out.code, out.character_id, out.source, out.visibility) == (
        "exploration.light.extinguished",
        wren,
        "lantern",
        Visibility.PLAYER,
    )
    assert lanterns_burning(game, wren) == []
    assert not game.party_light()[0]


def test_a_member_with_a_second_lantern_keeps_one_light(game):
    wren, hild = pf.named(game, "Wren"), pf.named(game, "Hild")
    assert game.execute(GrantItem(character_id=wren, item_id="lantern")).accepted
    assert game.execute(GiveItems(character_id=wren, recipient_id=hild, item_ids=("lantern",))).accepted
    assert (len(lanterns_burning(game, wren)), len(lanterns_burning(game, hild))) == (1, 0)


def test_a_member_who_leaves_hands_the_lantern_and_its_light_over(game):
    wren, hild = pf.named(game, "Wren"), pf.named(game, "Hild")
    assert game.execute(RemoveMember(character_id=wren, give_to=hild)).accepted
    assert len(lanterns_burning(game, hild)) == 1


def test_an_unlit_lantern_moves_no_light():
    game = pf.session(1)
    wren, hild = pf.named(game, "Wren"), pf.named(game, "Hild")
    assert game.execute(GrantItem(character_id=wren, item_id="lantern")).accepted
    before = [effect.model_dump() for effect in game.ledger.effects]
    assert game.execute(GiveItems(character_id=wren, recipient_id=hild, item_ids=("lantern",))).accepted
    assert [effect.model_dump() for effect in game.ledger.effects] == before


@pytest.mark.parametrize("until_lit", [False, True])
def test_a_burning_lantern_cant_be_lit_again(game, until_lit):
    wren = pf.named(game, "Wren")
    assert game.execute(GrantItem(character_id=wren, item_id="oil_flask")).accepted
    before = json.dumps(save_game(game), sort_keys=True)
    result = game.execute(LightSource(character_id=wren, item_id="lantern", until_lit=until_lit))
    assert [(rejection.code, dict(rejection.params)) for rejection in result.rejections] == [
        ("exploration.light.already_burning", {"character": wren})
    ]
    assert json.dumps(save_game(game), sort_keys=True) == before
    assert not game.view(Visibility.PLAYER).supplies.light_reserve_usable, "the view agrees with the command"


def test_a_second_lantern_can_be_lit_beside_a_burning_one(game):
    wren = pf.named(game, "Wren")
    assert game.execute(GrantItem(character_id=wren, item_id="lantern")).accepted
    assert game.execute(GrantItem(character_id=wren, item_id="oil_flask")).accepted
    assert game.view(Visibility.PLAYER).supplies.light_reserve_usable
    assert game.execute(LightSource(character_id=wren, item_id="lantern")).accepted
    assert len(lanterns_burning(game, wren)) == 2


def test_a_second_torch_lights_beside_a_burning_one():
    """A torch is used up when it's lit, so each burning torch is its own light."""
    game = pf.session(1, light=True)
    first = game.party.members[0].id
    assert game.execute(LightSource(character_id=first, item_id="torch")).accepted
    torches = [e for e in game.ledger.active_on(first, "light") if e.definition.params.get("source") == "torch"]
    assert len(torches) == 2


def torches_burning(game: GameSession, member_id: str) -> list:
    return [
        effect
        for effect in game.ledger.active_on(member_id, "light")
        if effect.definition.params.get("source") == "torch"
    ]


def torch_bearer(game: GameSession) -> str:
    """Wren lights a torch and carries one more, unlit."""
    wren = pf.named(game, "Wren")
    for item, quantity in (("torch", 2), ("tinder_box", 1)):
        assert game.execute(GrantItem(character_id=wren, item_id=item, quantity=quantity)).accepted
    result = game.execute(LightSource(character_id=wren, item_id="torch", until_lit=True))
    assert any(event.code == "exploration.light.lit" for event in result.events), "precondition: the torch lit"
    return wren


@pytest.mark.parametrize("condition", [Condition.DEAD, Condition.ASLEEP])
def test_a_take_gets_the_burning_torch_from_the_hand_before_an_unlit_one(condition):
    game = pf.session(2)
    wren, hild = torch_bearer(game), pf.named(game, "Hild")
    (burning,) = torches_burning(game, wren)
    if condition is Condition.DEAD:
        kill(game.member(wren))
        assert not game.party_light()[0], "a dead member's torch lights nothing"
    else:
        grant_condition(game.member(wren), condition, None)
    result = game.execute(TakeItems(character_id=hild, from_id=wren, item_ids=("torch",)))
    assert result.accepted, result.rejections
    (taken,) = [event for event in result.events if isinstance(event, ItemsTakenEvent)]
    assert (taken.item_ids, taken.lit_item_ids, taken.item_names) == (("torch",), ("torch",), {"torch": "torch"})
    (moved,) = torches_burning(game, hild)
    assert (moved.effect_id, moved.expires_round) == (burning.effect_id, burning.expires_round)
    assert torches_burning(game, wren) == []
    assert game.member(wren).inventory.carried_item("torch").quantity == 1, "the unlit torch stays in the pack"
    assert game.party_light()[0]
    supplies = game.view(Visibility.PLAYER).supplies
    assert supplies.light_burning_rounds > 0


def test_a_second_torch_taken_is_the_unlit_one():
    game = pf.session(2)
    wren, hild = torch_bearer(game), pf.named(game, "Hild")
    kill(game.member(wren))
    result = game.execute(TakeItems(character_id=hild, from_id=wren, item_ids=("torch", "torch")))
    assert result.accepted
    (taken,) = [event for event in result.events if isinstance(event, ItemsTakenEvent)]
    assert taken.lit_item_ids == ("torch",)
    assert game.member(hild).inventory.carried_item("torch").quantity == 1
    assert game.member(wren).inventory.carried_item("torch") is None
    assert len(torches_burning(game, hild)) == 1
    refused = game.execute(TakeItems(character_id=hild, from_id=wren, item_ids=("torch",)))
    assert [rejection.code for rejection in refused.rejections] == ["exploration.item.not_carried"]


def test_a_burning_lantern_taken_is_listed_as_lit(game):
    wren, hild = pf.named(game, "Wren"), pf.named(game, "Hild")
    kill(game.member(wren))
    result = game.execute(TakeItems(character_id=hild, from_id=wren, item_ids=("lantern",)))
    (taken,) = [event for event in result.events if isinstance(event, ItemsTakenEvent)]
    assert taken.lit_item_ids == ("lantern",)


# ---------------------------------------------------------------------- conservation

LIGHT_CHANGES = {"exploration.light.lit": 1, "exploration.light.extinguished": -1, "exploration.light.expired": -1}


def lantern_lights(game: GameSession) -> int:
    return sum(len(lanterns_burning(game, member.id)) for member in game.party.members)


def torch_lights(game: GameSession) -> int:
    return sum(len(torches_burning(game, member.id)) for member in game.party.members)


def assert_consistent(game: GameSession) -> None:
    for member in game.party.members:
        assert len(lanterns_burning(game, member.id)) <= lanterns_carried(game, member.id), member.name
    supplies = game.view(Visibility.PLAYER).supplies
    lit, _ = game.party_light()
    assert lit == (supplies.light_burning_rounds > 0 or supplies.light_permanent)


@pytest.mark.parametrize("seed", range(30))
def test_no_lantern_light_is_made_or_lost_without_an_event(seed):
    """Random gives, takes, drops, deaths, sleeps, departures, lightings, and waits keep the lights and the lanterns in
    step, and every change in the count of burning lanterns has the event that reports it."""
    rng = random.Random(seed)
    game = pf.session(seed)
    for member in game.party.members:
        for item in ("lantern", "lantern", "oil_flask", "oil_flask", "tinder_box", "torch", "torch", "dagger"):
            assert game.execute(GrantItem(character_id=member.id, item_id=item)).accepted
    for _ in range(40):
        if game.mode is not SessionMode.EXPLORING or len(game.party.members) < 2:
            break
        members = [member.id for member in game.party.members]
        actor, other = rng.sample(members, 2)
        choice = rng.choice(
            [
                *("light", "torch", "give", "take", "take torch", "give torch", "drop", "kill", "sleep", "remove"),
                *("wait", "referee removes a lantern", "give a dagger", "drop an oil flask"),
            ]
        )
        if choice == "light":
            command = LightSource(character_id=actor, item_id="lantern", until_lit=True)
        elif choice == "torch":
            command = LightSource(character_id=actor, item_id="torch", until_lit=True)
        elif choice == "give torch":
            command = GiveItems(character_id=actor, recipient_id=other, item_ids=("torch",))
        elif choice == "referee removes a lantern":
            command = RemoveItem(character_id=actor, item_id="lantern")
        elif choice == "give a dagger":
            command = GiveItems(character_id=actor, recipient_id=other, item_ids=("dagger",))
        elif choice == "drop an oil flask":
            command = DropItems(character_id=actor, item_ids=("oil_flask",))
        elif choice == "take torch":
            command = TakeItems(character_id=actor, from_id=other, item_ids=("torch",))
        elif choice == "give":
            command = GiveItems(character_id=actor, recipient_id=other, item_ids=("lantern",))
        elif choice == "take":
            command = TakeItems(character_id=actor, from_id=other, item_ids=("lantern",))
        elif choice == "drop":
            command = DropItems(character_id=actor, item_ids=("lantern",))
        elif choice == "remove":
            command = RemoveMember(character_id=other, give_to=actor)
        elif choice == "wait":
            command = AdvanceTime(n=rng.choice([1, 10, 200]), unit="round")
        else:
            target = game.member(other)
            if not has_condition(target, Condition.DEAD) and sum(not incapacitated(m) for m in game.party.members) > 2:
                if choice == "kill":
                    kill(target)
                else:
                    grant_condition(target, Condition.ASLEEP, None)
            assert_consistent(game)
            continue
        before = {"lantern": lantern_lights(game), "torch": torch_lights(game)}
        leaving = len(torches_burning(game, other)) if choice == "remove" else 0
        result = game.execute(command)
        if result.accepted:
            # A burning torch leaves with a member who leaves play, and the member's removal is its event.
            before["torch"] -= leaving
        for source, count in (("lantern", lantern_lights(game)), ("torch", torch_lights(game))):
            change = sum(
                LIGHT_CHANGES.get(event.code, 0)
                for event in result.events
                if isinstance(event, LightEvent) and event.source == source
            )
            assert count == before[source] + change, (choice, source, [event.code for event in result.events])
        assert_consistent(game)
    restored = load_game(save_game(game))
    assert json.dumps([e.model_dump(mode="json") for e in restored.ledger.effects], sort_keys=True) == json.dumps(
        [e.model_dump(mode="json") for e in game.ledger.effects], sort_keys=True
    )

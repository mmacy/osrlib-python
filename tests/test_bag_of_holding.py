"""A bag of holding takes treasure only when that lightens the load, and taking it identifies the bag (#525).

The OSE SRD's bag of holding page says "Up to 10,000 coins of weight can be placed in the bag" and "When full: The
bag weighs 600 coins." It gives a weight only for a full bag, so a bag weighs the smaller of what it holds and 600
coins, and a load is never heavier with a bag than without one. The page on magic items says the most common way of
identifying one is "by trial and error", so the first time a bag takes treasure identifies it. Until then it holds
nothing, and every number the players see is what it would be with any other unidentified miscellaneous item.
"""

import json
from pathlib import Path

import pytest

from crawl_fixtures import _member
from osrlib.core.character import party_from_document, party_to_document
from osrlib.core.events import Visibility
from osrlib.core.items import (
    MAX_LOAD_COINS,
    CoinPurse,
    Coins,
    Inventory,
    MagicItemInstance,
    movement_rate_feet,
    tracked_weight_coins,
    treasure_weight_coins,
)
from osrlib.core.ruleset import EncumbranceMode, Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    DropItems,
    EnterDungeon,
    ExchangeCoins,
    GiveItems,
    GrantCoins,
    GrantItem,
    LightSource,
    MoveParty,
    RemoveItem,
    RemoveMember,
    SellTreasure,
    TakeTreasure,
    TravelToTown,
)
from osrlib.crawl.dungeon import Direction, DungeonSpec, Edge, EdgeKind, FeatureSpec, LevelSpec, ValuableSpec
from osrlib.crawl.events import ItemIdentifiedEvent, player_copy
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.views import EncumbranceView
from osrlib.persistence import load_game, replay_game, save_game

BASIC = Ruleset(encumbrance=EncumbranceMode.BASIC)
DETAILED = Ruleset(encumbrance=EncumbranceMode.DETAILED)
NONE = Ruleset(encumbrance=EncumbranceMode.NONE)


def game(
    ruleset: Ruleset = BASIC,
    *,
    members: int = 1,
    cache_coins: Coins | None = None,
    valuables: tuple[ValuableSpec, ...] = (),
) -> GameSession:
    """A session in town with unarmoured fighters, and a one-cell crypt whose cache holds the given treasure."""
    features = ()
    if cache_coins is not None or valuables:
        features = (
            FeatureSpec(
                id="hoard", kind="treasure_cache", cell=(0, 0), coins=cache_coins or Coins(), valuables=valuables
            ),
        )
    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), features=features)
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    adventure = Adventure(name="A", town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}), dungeons=(crypt,))
    party = Party(members=[_member(f"Fighter {number}", "fighter") for number in range(members)])
    return GameSession.new(party, adventure, seed=11, ruleset=ruleset)


def grant(session: GameSession, member_id: str, item_id: str) -> MagicItemInstance:
    result = session.execute(GrantItem(character_id=member_id, item_id=item_id))
    assert result.accepted
    return session.member(member_id).inventory.items[-1]


def coins(session: GameSession, member_id: str, **amounts: int):
    result = session.execute(GrantCoins(character_id=member_id, coins=Coins(**amounts)))
    assert result.accepted
    return result


def identified(result) -> list[str]:
    return [event.instance_id for event in result.events if isinstance(event, ItemIdentifiedEvent)]


def member_view(session: GameSession, index: int = 0):
    return session.view(Visibility.PLAYER).party[index]


# ---------------------------------------------------------------------- the issue's reproduction


@pytest.mark.parametrize("ruleset", [BASIC, DETAILED], ids=["basic", "detailed"])
def test_an_unidentified_bag_weighs_what_the_gauntlets_weigh(ruleset):
    """Two fighters with 300 gp each, one with an unidentified bag and one with unidentified gauntlets."""
    session = game(ruleset, members=2)
    first, second = (member.id for member in session.party.members)
    bag = grant(session, first, "bag_of_holding")
    grant(session, second, "gauntlets_of_ogre_power")
    coins(session, first, gp=300)
    coins(session, second, gp=300)

    with_bag, with_gauntlets = member_view(session, 0), member_view(session, 1)
    assert not bag.identified
    assert with_bag.encumbrance.carried_coins == with_gauntlets.encumbrance.carried_coins == 300
    assert with_bag.movement_rate_feet == with_gauntlets.movement_rate_feet == 120
    assert with_bag.encumbrance.treasure_room_coins == with_gauntlets.encumbrance.treasure_room_coins


# ---------------------------------------------------------------------- the weight rule


@pytest.mark.parametrize(
    ("loose", "bags", "weight"),
    [
        (0, 1, 0),
        (1, 1, 1),
        (300, 1, 300),
        (600, 1, 600),
        (601, 1, 600),
        (5000, 1, 600),
        (10000, 1, 600),
        (10300, 1, 900),
        (10601, 1, 1201),
        (10300, 2, 900),
        (10601, 2, 1200),
        (15000, 2, 1200),
        (25000, 2, 6200),
    ],
)
def test_each_identified_bag_weighs_the_smaller_of_its_contents_and_600_coins(loose, bags, weight):
    inventory = Inventory(purse=CoinPurse(gp=loose))
    for number in range(bags):
        inventory.items.append(
            MagicItemInstance(instance_id=f"magic-item-90{number:02d}", template_id="bag_of_holding", identified=True)
        )
    assert treasure_weight_coins(inventory) == weight


def test_a_bag_never_makes_a_load_heavier_or_slower():
    """The property sweep: for every load, with up to two identified bags, the bag never adds weight or slows."""
    for loose in [*range(0, 1700, 50), 599, 600, 601, 9999, 10000, 10001, 10599, 10600, 10601, 20601, 25000]:
        for bags in (1, 2):
            for equipped in (False, True):
                without = Inventory(purse=CoinPurse(gp=loose))
                carrying = Inventory(purse=CoinPurse(gp=loose))
                for number in range(bags):
                    carrying.items.append(
                        MagicItemInstance(
                            instance_id=f"magic-item-90{number:02d}", template_id="bag_of_holding", identified=True
                        )
                    )
                if equipped:
                    for inventory in (without, carrying):
                        inventory.items.append(
                            MagicItemInstance(
                                instance_id="magic-item-0100", template_id="sword_plus_1", base_item_id="sword"
                            )
                        )
                for ruleset in (BASIC, DETAILED):
                    mode = ruleset.encumbrance
                    assert tracked_weight_coins(carrying, mode) <= tracked_weight_coins(without, mode), (loose, bags)
                    moving = movement_rate_feet(carrying, ruleset)
                    assert moving >= movement_rate_feet(without, ruleset), (loose, bags, mode)
                    assert movement_rate_feet(carrying, ruleset, True) >= movement_rate_feet(without, ruleset, True)


def test_an_unidentified_bag_holds_nothing():
    inventory = Inventory(
        purse=CoinPurse(gp=5000), items=[MagicItemInstance(instance_id="magic-item-0001", template_id="bag_of_holding")]
    )
    assert treasure_weight_coins(inventory) == 5000


# ---------------------------------------------------------------------- what the players see before identification


@pytest.mark.parametrize("ruleset", [BASIC, DETAILED, NONE], ids=["basic", "detailed", "none"])
@pytest.mark.parametrize("gp", [0, 300, 600])
def test_an_unidentified_bag_looks_like_any_other_curious_device(ruleset, gp):
    """The member view and the item names match those for a bag of devouring and a crystal ball at the same load."""
    seen = []
    for item_id in ("bag_of_holding", "bag_of_devouring", "crystal_ball"):
        session = game(ruleset)
        member_id = session.party.members[0].id
        grant(session, member_id, item_id)
        if gp:
            result = coins(session, member_id, gp=gp)
            assert identified(result) == []
        view = session.view(Visibility.PLAYER)
        seen.append((view.party[0].model_dump(), dict(view.item_names), dict(view.item_names_plural)))
    assert seen[0] == seen[1] == seen[2]


def test_a_bag_of_devouring_is_never_identified_as_a_bag_and_lightens_nothing():
    session = game(BASIC)
    member_id = session.party.members[0].id
    bag = grant(session, member_id, "bag_of_devouring")
    result = coins(session, member_id, gp=5000)
    assert identified(result) == []
    assert not bag.identified
    assert member_view(session).encumbrance.carried_coins == 5000
    assert member_view(session).movement_rate_feet == 0


# ---------------------------------------------------------------------- the identification moment, command by command


def test_a_referees_grant_identifies_the_bag_when_the_treasure_passes_600_coins():
    session = game(BASIC)
    member_id = session.party.members[0].id
    bag = grant(session, member_id, "bag_of_holding")
    assert identified(coins(session, member_id, gp=600)) == []
    assert member_view(session).encumbrance.carried_coins == 600
    result = coins(session, member_id, gp=1)
    assert identified(result) == [bag.instance_id]
    event = next(event for event in result.events if isinstance(event, ItemIdentifiedEvent))
    assert (event.template_id, event.display_name) == ("bag_of_holding", "bag of holding")
    assert result.events[-1] is event, "the identification closes the command's events"
    assert member_view(session).encumbrance.carried_coins == 600
    assert identified(coins(session, member_id, gp=5000)) == [], "a bag is identified once"


def test_granting_a_bag_to_a_rich_member_identifies_it_at_once():
    session = game(BASIC)
    member_id = session.party.members[0].id
    coins(session, member_id, gp=900)
    result = session.execute(GrantItem(character_id=member_id, item_id="bag_of_holding"))
    bag = session.member(member_id).inventory.items[-1]
    assert identified(result) == [bag.instance_id]
    assert member_view(session).encumbrance.carried_coins == 600


def test_taking_treasure_identifies_the_bag_and_fills_it():
    session = game(BASIC, cache_coins=Coins(gp=5000))
    member_id = session.party.members[0].id
    bag = grant(session, member_id, "bag_of_holding")
    assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
    result = session.execute(TakeTreasure(feature_id="hoard"))
    assert identified(result) == [bag.instance_id]
    assert session.member(member_id).inventory.purse.gp == 5000, "the bag takes the haul in the same command"
    assert member_view(session).encumbrance.carried_coins == 600


def test_taking_a_little_treasure_leaves_the_bag_unidentified():
    session = game(BASIC, cache_coins=Coins(gp=500))
    member_id = session.party.members[0].id
    bag = grant(session, member_id, "bag_of_holding")
    assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
    assert identified(session.execute(TakeTreasure(feature_id="hoard"))) == []
    assert not bag.identified


def test_coins_from_another_member_identify_the_bag():
    session = game(BASIC, members=2)
    first, second = (member.id for member in session.party.members)
    bag = grant(session, first, "bag_of_holding")
    coins(session, first, gp=500)
    coins(session, second, gp=500)
    result = session.execute(GiveItems(character_id=second, recipient_id=first, coins=Coins(gp=200)))
    assert identified(result) == [bag.instance_id]
    assert member_view(session, 0).encumbrance.carried_coins == 600


def test_receiving_the_bag_from_another_member_identifies_it():
    session = game(BASIC, members=2)
    first, second = (member.id for member in session.party.members)
    bag = grant(session, first, "bag_of_holding")
    coins(session, second, gp=1000)
    result = session.execute(GiveItems(character_id=first, recipient_id=second, item_ids=(bag.instance_id,)))
    assert identified(result) == [bag.instance_id]
    assert member_view(session, 1).encumbrance.carried_coins == 600


@pytest.mark.parametrize("command", ["drop", "remove", "give"])
def test_parting_with_a_full_bag_identifies_a_second_one(command):
    """Two bags and 10,500 coins: the first bag holds 10,000 and the second would save nothing, until the first goes."""
    session = game(BASIC, members=2)
    first, second = (member.id for member in session.party.members)
    full = grant(session, first, "bag_of_holding")
    assert identified(coins(session, first, gp=10500)) == [full.instance_id]
    spare = grant(session, first, "bag_of_holding")
    assert not spare.identified
    assert member_view(session).encumbrance.carried_coins == 1100
    if command == "drop":
        assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
        result = session.execute(DropItems(character_id=first, item_ids=(full.instance_id,)))
    elif command == "remove":
        result = session.execute(RemoveItem(character_id=first, item_id=full.instance_id))
    else:
        result = session.execute(GiveItems(character_id=first, recipient_id=second, item_ids=(full.instance_id,)))
    assert result.accepted
    assert identified(result) == [spare.instance_id]
    assert member_view(session).encumbrance.carried_coins == 1100


def test_a_sale_in_town_identifies_the_bag():
    gem = ValuableSpec(kind="gem", name="An opal", value_gp=500, weight_coins=1)
    session = game(BASIC, cache_coins=Coins(gp=300), valuables=(gem,))
    member_id = session.party.members[0].id
    bag = grant(session, member_id, "bag_of_holding")
    assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
    assert identified(session.execute(TakeTreasure(feature_id="hoard"))) == []
    assert session.execute(TravelToTown()).accepted
    opal = session.member(member_id).inventory.valuables[0]
    result = session.execute(SellTreasure(item_ids=(opal.instance_id,)))
    assert identified(result) == [bag.instance_id]
    assert member_view(session).encumbrance.carried_coins == 600


def test_an_exchange_into_more_coins_identifies_the_bag():
    session = game(BASIC)
    member_id = session.party.members[0].id
    bag = grant(session, member_id, "bag_of_holding")
    assert identified(coins(session, member_id, gp=100, pp=20)) == []
    result = session.execute(ExchangeCoins(character_id=member_id, coins=Coins(pp=20), into="sp"))
    assert result.accepted
    assert identified(result) == [bag.instance_id], "20 pp become 1,000 sp, so the purse holds 1,100 coins"
    assert member_view(session).encumbrance.carried_coins == 600


def test_an_exchange_that_lightens_the_purse_leaves_the_bag_unidentified():
    session = game(BASIC)
    member_id = session.party.members[0].id
    bag = grant(session, member_id, "bag_of_holding")
    coins(session, member_id, sp=500)
    result = session.execute(ExchangeCoins(character_id=member_id, coins=Coins(sp=500), into="gp"))
    assert identified(result) == []
    assert not bag.identified


def test_a_rejected_command_identifies_nothing():
    session = game(BASIC)
    member_id = session.party.members[0].id
    bag = grant(session, member_id, "bag_of_holding")
    session.member(member_id).inventory.purse.gp = 5000  # a party built outside play, as a 2.15.0 save holds it
    refused = session.execute(ExchangeCoins(character_id=member_id, coins=Coins(pp=1), into="gp"))
    assert not refused.accepted
    assert not bag.identified


# ---------------------------------------------------------------------- saves, loads, and replays


def test_a_save_loads_and_replays_with_the_identification_in_the_same_place():
    session = game(BASIC)
    member_id = session.party.members[0].id
    bag = grant(session, member_id, "bag_of_holding")
    coins(session, member_id, gp=500)
    before = save_game(session)
    live = coins(session, member_id, gp=500)
    assert identified(live) == [bag.instance_id]

    restored = load_game(before)
    assert not restored.member(member_id).inventory.items[-1].identified
    again = restored.execute(GrantCoins(character_id=member_id, coins=Coins(gp=500)))
    assert [event.model_dump() for event in again.events] == [event.model_dump() for event in live.events]

    after = load_game(save_game(session))
    assert after.member(member_id).inventory.items[-1].identified
    assert after.view(Visibility.PLAYER).party[0].encumbrance == session.view(Visibility.PLAYER).party[0].encumbrance

    replayed = replay_game(
        session.master_seed, _fresh_party_document(), session.adventure, session.ruleset, session.command_log
    )
    assert [event.model_dump() for event in replayed.event_log] == [event.model_dump() for event in session.event_log]


def _fresh_party_document():
    from osrlib.core.character import party_to_document

    return party_to_document([_member("Fighter 0", "fighter")])


OLD_SAVES = {
    mode: Path(__file__).parent / "saves" / f"bag_of_holding_{mode}_2.15.0.json" for mode in ("basic", "detailed")
}
"""Saves written by osrlib 2.15.0, in which a fighter with a lit torch stands at a crypt's entrance with 2,000 gp and an
unidentified bag of holding. That engine weighed the bag at 600 coins, so the fighter could walk east."""


@pytest.mark.parametrize(("mode", "carried"), [("basic", 600), ("detailed", 680)])
def test_an_old_save_loads_with_its_filled_bag_identified_and_the_member_can_move(mode, carried):
    document = json.loads(OLD_SAVES[mode].read_text())
    assert document["engine_version"] == "2.15.0"
    session = load_game(document)
    bag = session.party.members[0].inventory.items[0]
    assert bag.template_id == "bag_of_holding"
    assert bag.identified, "the older engine had already put the treasure in the bag"
    assert not any(isinstance(event, ItemIdentifiedEvent) for event in session.event_log), "no event records it"
    view = member_view(session)
    assert view.encumbrance.carried_coins == carried
    assert view.movement_rate_feet > 0
    moved = session.execute(MoveParty(direction=Direction.EAST))
    assert moved.accepted, moved.rejections
    assert identified(moved) == []


def test_a_replay_of_an_old_save_identifies_the_bag_with_an_event_and_agrees_with_the_load():
    loaded = load_game(json.loads(OLD_SAVES["basic"].read_text()))
    party_document = party_to_document([_member("Carrier", "fighter")])
    replayed = replay_game(loaded.master_seed, party_document, loaded.adventure, loaded.ruleset, loaded.command_log)
    assert [bag.identified for bag in replayed.party.members[0].inventory.items[:1]] == [True]
    assert [event.instance_id for event in replayed.event_log if isinstance(event, ItemIdentifiedEvent)] == [
        loaded.party.members[0].inventory.items[0].instance_id
    ]
    assert member_view(replayed).encumbrance == member_view(loaded).encumbrance
    assert member_view(replayed).movement_rate_feet == member_view(loaded).movement_rate_feet


def _open_crypt() -> Adventure:
    level = LevelSpec(
        number=1,
        width=3,
        height=1,
        entrance=(0, 0),
        edges={"1,0:west": Edge(kind=EdgeKind.OPEN), "2,0:west": Edge(kind=EdgeKind.OPEN)},
    )
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    return Adventure(name="A", town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}), dungeons=(crypt,))


@pytest.mark.parametrize("ruleset", [BASIC, DETAILED], ids=["basic", "detailed"])
def test_a_new_party_with_a_filled_bag_has_it_identified_as_the_session_starts_and_can_set_out(ruleset):
    """The first view shows the bag identified and the carrier's true rate, so EnterDungeon passes the walking test."""
    carrier = _member("Carrier", "fighter")
    carrier.inventory.items.append(MagicItemInstance(instance_id="magic-item-7777", template_id="bag_of_holding"))
    carrier.inventory.purse.gp = 3000
    session = GameSession.new(Party(members=[carrier]), _open_crypt(), seed=3, ruleset=ruleset)
    assert carrier.inventory.items[-1].identified
    assert member_view(session).movement_rate_feet > 0
    assert session.event_log == []
    entered = session.execute(EnterDungeon(dungeon_id="crypt"))
    assert entered.accepted, entered.rejections
    assert identified(entered) == []
    for item_id in ("torch", "tinder_box"):
        assert session.execute(GrantItem(character_id=carrier.id, item_id=item_id)).accepted
    assert session.execute(LightSource(character_id=session.party.members[0].id, item_id="torch")).accepted
    moved = session.execute(MoveParty(direction=Direction.EAST))
    assert moved.accepted, moved.rejections


def test_a_replay_of_a_new_party_with_a_filled_bag_matches_the_game():
    def party_document():
        carrier = _member("Carrier", "fighter")
        carrier.inventory.items.append(MagicItemInstance(instance_id="magic-item-7777", template_id="bag_of_holding"))
        carrier.inventory.purse.gp = 3000
        return party_to_document([carrier])

    session = GameSession.new(Party(members=party_from_document(party_document())), _open_crypt(), seed=3)
    for command in (
        EnterDungeon(dungeon_id="crypt"),
        GrantItem(character_id="character-0001", item_id="torch"),
        GrantItem(character_id="character-0001", item_id="tinder_box"),
        LightSource(character_id="character-0001", item_id="torch"),
        MoveParty(direction=Direction.EAST),
    ):
        assert session.execute(command).accepted
    replayed = replay_game(
        session.master_seed, party_document(), session.adventure, session.ruleset, session.command_log
    )
    assert save_game(replayed) == save_game(session)


def test_removing_a_member_who_gives_their_coins_to_a_bags_carrier_identifies_the_bag():
    session = game(BASIC, members=2)
    first, second = (member.id for member in session.party.members)
    bag = grant(session, first, "bag_of_holding")
    coins(session, second, gp=900)
    result = session.execute(RemoveMember(character_id=second, give_to=first))
    assert result.accepted
    assert identified(result) == [bag.instance_id]


@pytest.mark.parametrize("ruleset", [BASIC, DETAILED, NONE], ids=["basic", "detailed", "none"])
@pytest.mark.parametrize(
    ("hoard", "before", "gear"),
    [
        (Coins(gp=300), (0, 0), ()),
        (Coins(gp=500, sp=99), (590, 0), ()),
        (Coins(gp=1234), (600, 1450), ()),
        (Coins(gp=4000, cp=7), (450, 1590), ("plate_mail", "shield")),
        (Coins(pp=601, gp=333), (200, 800), ("plate_mail",)),
        (Coins(gp=20), (600, 1600), ("plate_mail", "plate_mail")),
        (Coins(gp=600), (0, 1600), ()),
        (Coins(gp=1100), (0, 1000), ()),
        (Coins(gp=40), (550, 1590), ("plate_mail", "shield")),
    ],
)
def test_a_haul_that_leaves_the_bag_unidentified_is_spread_as_without_it(ruleset, hoard, before, gear):
    """The spreader counts unidentified bags, so a take that leaves the bag unidentified must match a look-alike's.

    The bag's carrier holds at most 600 coins beforehand, so the bag is unidentified when the take starts.
    """
    results = []
    for item_id in ("bag_of_holding", "bag_of_devouring", "crystal_ball"):
        session = game(ruleset, members=2, cache_coins=hoard)
        first, second = (member.id for member in session.party.members)
        grant(session, first, item_id)
        for gear_id in gear:
            grant(session, first, gear_id)
        for member_id, gp in zip((first, second), before, strict=True):
            if gp:
                coins(session, member_id, gp=gp)
        assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
        taken = session.execute(TakeTreasure(feature_id="hoard"))
        copies = [player_copy(event) for event in taken.events]
        results.append(
            (
                identified(taken),
                [copy.model_dump(mode="json") for copy in copies if copy is not None],
                session.view(Visibility.PLAYER).model_dump(mode="json"),
            )
        )
    bag, devouring, crystal_ball = results
    assert devouring == crystal_ball
    if not bag[0]:
        assert bag == devouring


# ---------------------------------------------------------------------- the room left


def test_the_room_is_none_without_a_load_limit_and_a_2_16_view_validates():
    session = game(NONE)
    assert member_view(session).encumbrance.treasure_room_coins is None
    old = EncumbranceView.model_validate({"mode": "basic", "carried_coins": 10, "max_load_coins": 1600})
    assert old.treasure_room_coins is None


def test_an_unidentified_bag_gives_no_room():
    session = game(BASIC)
    member_id = session.party.members[0].id
    grant(session, member_id, "bag_of_holding")
    coins(session, member_id, gp=400)
    assert member_view(session).encumbrance.treasure_room_coins == MAX_LOAD_COINS - 400


@pytest.mark.parametrize("ruleset", [BASIC, DETAILED], ids=["basic", "detailed"])
@pytest.mark.parametrize("with_bag", [False, True], ids=["no bag", "bag"])
def test_the_room_predicts_whether_a_sale_overloads_the_member(ruleset, with_bag):
    """A sale overloads the member exactly when the gold it adds, less the gem's weight, is more than the room."""
    start_gp = 10500 if with_bag else 1000
    room_probe = game(ruleset)
    if with_bag:
        grant(room_probe, room_probe.party.members[0].id, "bag_of_holding")
    coins(room_probe, room_probe.party.members[0].id, gp=start_gp)
    room = member_view(room_probe).encumbrance.treasure_room_coins
    assert room is not None and room > 0
    for value in (room - 1, room, room + 1, room + 2, room + 50):
        gem = ValuableSpec(kind="gem", name="An opal", value_gp=value, weight_coins=1)
        session = game(ruleset, valuables=(gem,))
        member_id = session.party.members[0].id
        if with_bag:
            grant(session, member_id, "bag_of_holding")
        coins(session, member_id, gp=start_gp - 1)  # the gem's 1 coin of weight brings the load to the probe's
        assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
        assert session.execute(TakeTreasure(feature_id="hoard")).accepted
        assert session.execute(TravelToTown()).accepted
        assert member_view(session).encumbrance.treasure_room_coins == room
        opal = session.member(member_id).inventory.valuables[0]
        assert session.execute(SellTreasure(item_ids=(opal.instance_id,))).accepted
        predicted = value - opal.weight_coins > room
        assert (member_view(session).movement_rate_feet == 0) is predicted, value

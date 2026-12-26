"""Exchanging coins in town, and the weight and limits a member view states (issue 509).

A party back from a dungeon with full purses could reach town and stand there at a movement rate of 0, because no
play command in town lowered the weight of its coins. `ExchangeCoins` changes a member's coins at the OSE SRD's
conversion rates, and `MemberView.encumbrance` states the weight carried and the limits where the rate changes.
"""

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_adventure, build_party
from osrlib.core.character import party_to_document
from osrlib.core.effects import Condition, grant_condition
from osrlib.core.events import Visibility
from osrlib.core.items import COIN_VALUES_CP, Coins, MagicItemInstance
from osrlib.core.ruleset import EncumbranceMode, Ruleset
from osrlib.crawl.commands import (
    EnterDungeon,
    EquipItem,
    ExchangeCoins,
    GrantCoins,
    GrantItem,
    MoveParty,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.events import CoinsExchangedEvent
from osrlib.crawl.session import GameSession, SessionMode
from osrlib.crawl.views import EncumbranceBandView, EncumbranceView, MemberView, PlayerView
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game, session_state

FIGHTER = "character-0001"
THIEF = "character-0002"
ROSTER = (("Brakk", "fighter"), ("Sable", "thief"))

# The "Value in cp" row of the OSE SRD's "Coin Conversion Rates" table (srd/Wealth.md): 500, 100, 50, 10, 1.
SRD_VALUE_CP = {"pp": 500, "gp": 100, "ep": 50, "sp": 10, "cp": 1}
DENOMINATIONS = ("pp", "gp", "ep", "sp", "cp")


def _session(ruleset: Ruleset | None = None) -> GameSession:
    return GameSession.new(
        build_party(ROSTER), build_adventure(wandering_chance=0), seed=5, ruleset=ruleset or Ruleset()
    )


def _player_view(session: GameSession) -> PlayerView:
    view = session.view(Visibility.PLAYER)
    assert isinstance(view, PlayerView)
    return view


def _member(session: GameSession, character_id: str) -> MemberView:
    return next(member for member in _player_view(session).party if member.id == character_id)


def _accept(session: GameSession, command):
    result = session.execute(command)
    assert result.accepted, result.rejections
    return result


def _plate_and_shield(session: GameSession) -> None:
    for item_id in ("plate_mail", "shield"):
        _accept(session, GrantItem(character_id=FIGHTER, item_id=item_id))
        _accept(session, EquipItem(character_id=FIGHTER, item_id=item_id))


def _maintainers_fighter() -> GameSession:
    """The fighter from the play test in issue 509: plate mail, a shield, 1,903 gp, and 887 sp, in town."""
    session = _session()
    _plate_and_shield(session)
    _accept(session, GrantCoins(character_id=FIGHTER, coins=Coins(gp=1903, sp=887)))
    return session


def _purse(session: GameSession, character_id: str) -> Coins:
    return Coins(**_member(session, character_id).inventory["purse"])


# ---------------------------------------------------------------------- the play test


def test_the_overloaded_fighter_from_the_play_test_exchanges_coins_and_can_move_again():
    session = _maintainers_fighter()
    before = _member(session, FIGHTER)
    assert before.movement_rate_feet == 0
    assert before.encumbrance == EncumbranceView(
        mode="basic", carried_coins=2790, max_load_coins=1600, treasure_room_coins=0
    )

    result = _accept(session, ExchangeCoins(character_id=FIGHTER, coins=Coins(gp=1903, sp=887), into="fewest"))

    (event,) = result.events
    assert isinstance(event, CoinsExchangedEvent)
    assert event.visibility is Visibility.PLAYER
    assert event.given == Coins(gp=1903, sp=887)
    assert event.received == Coins(pp=398, gp=1, ep=1, sp=2)
    after = _member(session, FIGHTER)
    assert _purse(session, FIGHTER) == Coins(pp=398, gp=1, ep=1, sp=2)
    assert after.encumbrance.carried_coins == 402
    assert after.movement_rate_feet == 60  # heavy armour, without treasure
    _accept(session, EnterDungeon(dungeon_id="delve"))
    _accept(session, MoveParty(direction=Direction.EAST))


def test_the_view_states_the_weight_and_the_maximum_load_under_basic_encumbrance():
    """A client reads the weight and the maximum load, so it can tell before a sale whether the gold would overload."""
    session = _session()
    _accept(session, GrantCoins(character_id=FIGHTER, coins=Coins(gp=1500)))
    before = _member(session, FIGHTER).encumbrance
    assert (before.carried_coins, before.max_load_coins) == (1500, 1600)
    assert before.movement_bands == ()  # basic encumbrance has no weight bands


def test_an_exchange_into_one_denomination_lightens_the_purse_by_the_srd_rate():
    session = _maintainers_fighter()

    result = _accept(session, ExchangeCoins(character_id=FIGHTER, coins=Coins(gp=1900), into="pp"))

    (event,) = result.events
    assert event.received == Coins(pp=380)
    assert _purse(session, FIGHTER) == Coins(pp=380, gp=3, sp=887)
    assert format_message(event) == f"{FIGHTER} exchanges 1900 gp for 380 pp."


def test_an_exchange_down_makes_change():
    session = _session()
    _accept(session, GrantCoins(character_id=FIGHTER, coins=Coins(pp=2)))

    _accept(session, ExchangeCoins(character_id=FIGHTER, coins=Coins(pp=1), into="sp"))

    assert _purse(session, FIGHTER) == Coins(pp=1, sp=50)


@pytest.mark.parametrize("source", DENOMINATIONS)
@pytest.mark.parametrize("target", DENOMINATIONS)
def test_every_pair_of_denominations_exchanges_at_the_srd_rate(source, target):
    """One coin's worth of the dearer denomination, given either way, comes back at the SRD's rate."""
    assert COIN_VALUES_CP == SRD_VALUE_CP
    # The smallest amount of `source` that is a whole number of `target` coins.
    given = max(SRD_VALUE_CP[target] // SRD_VALUE_CP[source], 1)
    expected = given * SRD_VALUE_CP[source] // SRD_VALUE_CP[target]
    session = _session()
    _accept(session, GrantCoins(character_id=FIGHTER, coins=Coins(**{source: given})))

    result = _accept(session, ExchangeCoins(character_id=FIGHTER, coins=Coins(**{source: given}), into=target))

    assert result.events[0].received == Coins(**{target: expected})
    assert _purse(session, FIGHTER) == Coins(**{target: expected})


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (Coins(cp=500), Coins(pp=1)),
        (Coins(sp=50), Coins(pp=1)),
        (Coins(ep=10), Coins(pp=1)),
        (Coins(gp=5), Coins(pp=1)),
        (Coins(gp=7, sp=6, cp=3), Coins(pp=1, gp=2, ep=1, sp=1, cp=3)),
        (Coins(pp=1), Coins(pp=1)),
    ],
)
def test_the_fewest_coins_of_the_same_value(given, expected):
    session = _session()
    _accept(session, GrantCoins(character_id=FIGHTER, coins=given))

    result = _accept(session, ExchangeCoins(character_id=FIGHTER, coins=given, into="fewest"))

    assert result.events[0].received == expected
    assert Coins(**_member(session, FIGHTER).inventory["purse"]).value_cp == given.value_cp


def test_an_exchange_takes_no_draw_and_no_time():
    session = _maintainers_fighter()
    before = session_state(session)

    _accept(session, ExchangeCoins(character_id=FIGHTER, coins=Coins(gp=5), into="pp"))

    after = session_state(session)
    assert after["run"]["rng_streams"] == before["run"]["rng_streams"]
    assert after["party_state"]["clock"]["rounds"] == before["party_state"]["clock"]["rounds"]


# ---------------------------------------------------------------------- refusals


def _refused(session: GameSession, command) -> tuple[str, dict]:
    before = save_game(session)
    result = session.execute(command)
    assert not result.accepted
    assert result.events == ()
    assert save_game(session) == before  # no draw, no time, no state, nothing logged
    (rejection,) = result.rejections
    return rejection.code, dict(rejection.params)


def test_an_exchange_outside_town_is_refused():
    session = _maintainers_fighter()
    _accept(session, ExchangeCoins(character_id=FIGHTER, coins=Coins(gp=1903, sp=887), into="fewest"))
    _accept(session, EnterDungeon(dungeon_id="delve"))

    code, params = _refused(session, ExchangeCoins(character_id=FIGHTER, coins=Coins(gp=1), into="sp"))

    assert code == "session.command.wrong_mode"
    assert ExchangeCoins.allowed_modes == frozenset({SessionMode.TOWN})


def test_an_exchange_for_an_unknown_member_is_refused():
    session = _maintainers_fighter()

    code, params = _refused(session, ExchangeCoins(character_id="character-0099", coins=Coins(gp=5), into="pp"))

    assert (code, params) == ("session.command.unknown_member", {"character": "character-0099"})


def test_an_exchange_for_a_member_who_cannot_act_is_refused():
    session = _maintainers_fighter()
    grant_condition(session.member(FIGHTER), Condition.PARALYSED, None)

    code, params = _refused(session, ExchangeCoins(character_id=FIGHTER, coins=Coins(gp=5), into="pp"))

    assert (code, params) == ("session.command.member_incapacitated", {"character": FIGHTER})


def test_an_exchange_of_coins_the_member_does_not_have_is_refused():
    session = _maintainers_fighter()

    code, params = _refused(session, ExchangeCoins(character_id=FIGHTER, coins=Coins(gp=5, ep=1), into="sp"))

    assert (code, params) == ("items.coins.insufficient", {"character": FIGHTER, "coin": "ep"})


def test_an_exchange_that_would_leave_a_fraction_of_a_coin_is_refused_with_the_amount_that_exchanges():
    session = _maintainers_fighter()

    code, params = _refused(session, ExchangeCoins(character_id=FIGHTER, coins=Coins(gp=1903), into="pp"))

    assert code == "town.exchange.inexact"
    assert params == {"character": FIGHTER, "into": "pp", "remainder_cp": 300, "coin": "gp", "exact_amount": 1900}
    # The amount the refusal names exchanges.
    _accept(session, ExchangeCoins(character_id=FIGHTER, coins=Coins(gp=params["exact_amount"]), into="pp"))


def test_an_inexact_exchange_of_mixed_coins_names_the_remainder_alone():
    session = _maintainers_fighter()

    code, params = _refused(session, ExchangeCoins(character_id=FIGHTER, coins=Coins(gp=4, sp=3), into="pp"))

    assert (code, params) == ("town.exchange.inexact", {"character": FIGHTER, "into": "pp", "remainder_cp": 430})


def test_an_exchange_of_too_few_coins_for_one_coin_names_an_exact_amount_of_zero():
    session = _maintainers_fighter()

    code, params = _refused(session, ExchangeCoins(character_id=FIGHTER, coins=Coins(sp=7), into="gp"))

    assert params["exact_amount"] == 0
    assert params["remainder_cp"] == 70


def test_an_exchange_of_no_coins_fails_validation():
    with pytest.raises(ValidationError):
        ExchangeCoins(character_id=FIGHTER, coins=Coins(), into="pp")
    with pytest.raises(ValidationError):
        ExchangeCoins(character_id=FIGHTER, coins=Coins(gp=1), into="mithril")


# ---------------------------------------------------------------------- saves and replays


def test_an_exchange_survives_a_save_and_a_load_in_the_middle():
    session = _maintainers_fighter()
    _accept(session, ExchangeCoins(character_id=FIGHTER, coins=Coins(gp=1900), into="pp"))

    restored = load_game(save_game(session))
    _accept(restored, ExchangeCoins(character_id=FIGHTER, coins=Coins(sp=850), into="pp"))

    assert _purse(restored, FIGHTER) == Coins(pp=397, gp=3, sp=37)
    assert _member(restored, FIGHTER).movement_rate_feet == 60
    assert [event.event_type for event in restored.event_log[-2:]] == ["coins_exchanged", "coins_exchanged"]


def test_a_replay_of_the_command_log_reaches_the_same_purse():
    party = build_party(ROSTER)
    document = party_to_document(party.members)
    session = GameSession.new(party, build_adventure(wandering_chance=0), seed=5)
    _plate_and_shield(session)
    _accept(session, GrantCoins(character_id=FIGHTER, coins=Coins(gp=1903, sp=887)))
    _accept(session, ExchangeCoins(character_id=FIGHTER, coins=Coins(gp=1903, sp=887), into="fewest"))

    replayed = replay_game(5, document, session.adventure, session.ruleset, session.command_log)

    assert _purse(replayed, FIGHTER) == Coins(pp=398, gp=1, ep=1, sp=2)
    assert _player_view(replayed).party == _player_view(session).party


# ---------------------------------------------------------------------- the member view's encumbrance


def test_the_view_under_detailed_encumbrance_states_the_weight_bands():
    session = _session(Ruleset(encumbrance=EncumbranceMode.DETAILED))
    _accept(session, GrantCoins(character_id=THIEF, coins=Coins(gp=450)))

    thief = _member(session, THIEF)

    assert thief.encumbrance.mode == "detailed"
    assert thief.encumbrance.max_load_coins == 1600
    assert thief.encumbrance.movement_bands == (
        EncumbranceBandView(up_to_coins=400, movement_rate_feet=120),
        EncumbranceBandView(up_to_coins=600, movement_rate_feet=90),
        EncumbranceBandView(up_to_coins=800, movement_rate_feet=60),
        EncumbranceBandView(up_to_coins=1600, movement_rate_feet=30),
    )
    # The weight counts the coins and, under detailed encumbrance, the equipment too.
    assert thief.encumbrance.carried_coins >= 450
    band = next(b for b in thief.encumbrance.movement_bands if thief.encumbrance.carried_coins <= b.up_to_coins)
    assert band.movement_rate_feet == thief.movement_rate_feet


def test_worn_gauntlets_of_ogre_power_raise_every_detailed_band():
    session = _session(Ruleset(encumbrance=EncumbranceMode.DETAILED))
    _accept(session, GrantItem(character_id=FIGHTER, item_id="gauntlets_of_ogre_power"))
    gauntlets = next(item for item in session.member(FIGHTER).inventory.items if hasattr(item, "instance_id"))
    _accept(session, EquipItem(character_id=FIGHTER, item_id=gauntlets.instance_id))

    encumbrance = _member(session, FIGHTER).encumbrance

    assert encumbrance.max_load_coins == 2600
    assert [band.up_to_coins for band in encumbrance.movement_bands] == [1400, 1600, 1800, 2600]


def test_the_view_under_no_encumbrance_tracks_nothing():
    session = _session(Ruleset(encumbrance=EncumbranceMode.NONE))
    _accept(session, GrantCoins(character_id=FIGHTER, coins=Coins(gp=5000)))

    assert _member(session, FIGHTER).encumbrance == EncumbranceView(mode="none")


def test_a_member_view_that_osrlib_2_14_1_built_still_validates():
    record = _member(_session(), FIGHTER).model_dump(mode="json")
    del record["encumbrance"]

    assert MemberView.model_validate(record).encumbrance is None


def test_the_weight_of_unidentified_armour_does_not_tell_a_curse_from_an_enchantment():
    """Cursed chainmail -2 weighs what chainmail +1 weighs, half its mundane base, so the view reveals no curse."""
    party = build_party(ROSTER)
    for member, template_id, instance_id in zip(
        party.members, ("armour_plus_1", "cursed_armour_minus_2"), ("magic-item-0001", "magic-item-0002"), strict=True
    ):
        member.inventory.items.append(
            MagicItemInstance(instance_id=instance_id, template_id=template_id, base_item_id="chainmail")
        )
    session = GameSession.new(
        party, build_adventure(wandering_chance=0), seed=5, ruleset=Ruleset(encumbrance=EncumbranceMode.DETAILED)
    )

    fighter, thief = (_member(session, member_id) for member_id in (FIGHTER, THIEF))

    assert fighter.encumbrance.carried_coins == thief.encumbrance.carried_coins == 200
    assert fighter.inventory["items"][0]["display"] == thief.inventory["items"][0]["display"]

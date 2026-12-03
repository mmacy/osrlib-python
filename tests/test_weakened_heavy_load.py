"""A member weakened by *raise dead* can't move under a heavy load (#608).

The OSE SRD's Raise Dead page says the raised subject, until two full weeks of bed rest, "cannot carry heavy items".
Its encumbrance rules measure what a character carries as a load, with the mechanism "Characters carrying more than
this cannot move". osrlib reads "heavy" as a lower limit on the load: under basic encumbrance, "carrying a significant
amount of treasure"; under detailed encumbrance, a load in the heaviest band, "Up to 1,600 coins", so past 800 coins.
With encumbrance off, nothing applies. A weakened member over the limit can't move, as a member past the maximum load
can't, and the party is refused as an overloaded party is. No command that hands over a load gets a new refusal.
"""

import pytest
from pydantic import ValidationError

import positions_fixtures as pf
from osrlib.core.effects import Condition, EffectDefinition
from osrlib.core.events import Visibility
from osrlib.core.items import Coins
from osrlib.core.ruleset import EncumbranceMode, Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    CastSpell,
    DamageMember,
    DropItems,
    Evade,
    GiveItems,
    GrantCoins,
    MoveParty,
    SessionMode,
    SetCarryingTreasure,
    SetMemberCondition,
    TakeTreasure,
)
from osrlib.crawl.dungeon import Direction, DoorSpec, DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.encounter import start_encounter
from osrlib.crawl.exploration import exploration_rate
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, save_game

ROSTER = (pf.HILD, pf.WREN, ("Cleo", "cleric"))
"""Hild carries the torches. Wren and Cleo are unarmoured and carry nothing."""

OVERLOADED = [("exploration.move.cannot_move", {"reason": "overloaded"})]


def party(mode: EncumbranceMode, *, raised: bool = True, seed: int = 1) -> GameSession:
    """The party in the corridor under `mode`, with Wren raised from the dead by Cleo when `raised`."""
    game = pf.session(
        seed,
        ROSTER,
        spells={"Cleo": ("raise_dead",)},
        levels={"Cleo": 9},
        light=True,
        ruleset=Ruleset(encumbrance=mode),
    )
    if raised:
        wren = pf.named(game, "Wren")
        assert game.execute(DamageMember(character_id=wren, amount=1000)).accepted
        cast = CastSpell(
            character_id=pf.named(game, "Cleo"), spell_id="raise_dead", mode="restore_life", targets=(wren,)
        )
        assert game.execute(cast).accepted
        assert game.ledger.active_on(wren, "raise_dead_weakness"), "precondition: Wren is weakened"
    return game


def wren_view(game: GameSession):
    return next(member for member in game.view(Visibility.PLAYER).party if member.name == "Wren")


def load(view):
    assert view.encumbrance is not None
    return view.encumbrance


def give_wren(game: GameSession, gp: int) -> None:
    assert game.execute(GrantCoins(character_id=pf.named(game, "Wren"), coins=Coins(gp=gp))).accepted


def move(game: GameSession) -> list[tuple[str, dict]]:
    result = game.execute(MoveParty(direction=Direction.EAST))
    return [(rejection.code, dict(rejection.params)) for rejection in result.rejections]


class TestDetailedEncumbrance:
    def test_the_view_gives_the_lower_limit(self):
        whole, raised = (
            wren_view(party(EncumbranceMode.DETAILED, raised=False)),
            wren_view(party(EncumbranceMode.DETAILED)),
        )
        assert load(whole).max_load_coins == 1600
        assert load(raised).max_load_coins == 800
        assert [band.up_to_coins for band in load(raised).movement_bands] == [400, 600, 800]
        assert load(raised).treasure_room_coins == 800 - load(raised).carried_coins
        assert load(whole).treasure_room_coins == 1600 - load(whole).carried_coins

    def test_a_load_past_800_coins_stops_the_weakened_member_and_the_party(self):
        game = party(EncumbranceMode.DETAILED)
        room = load(wren_view(game)).treasure_room_coins
        assert room is not None
        give_wren(game, room)
        assert load(wren_view(game)).carried_coins == 800
        assert wren_view(game).movement_rate_feet == 30, "the 600 to 800 band is 60', halved"
        assert move(game) == []

        give_wren(game, 1)
        view = wren_view(game)
        assert (view.movement_rate_feet, view.encounter_rate_feet) == (0, 0)
        assert load(view).treasure_room_coins == 0
        assert exploration_rate(game) == 0
        before = save_game(game)
        assert move(game) == OVERLOADED
        assert save_game(game) == before

    def test_the_same_load_doesnt_stop_a_member_who_isnt_weakened(self):
        game = party(EncumbranceMode.DETAILED, raised=False)
        give_wren(game, 801 - load(wren_view(game)).carried_coins)
        assert wren_view(game).movement_rate_feet == 30
        assert move(game) == []

    def test_handing_the_load_on_lets_the_party_move(self):
        game = party(EncumbranceMode.DETAILED)
        give_wren(game, 900)
        assert move(game) == OVERLOADED
        give = GiveItems(character_id=pf.named(game, "Wren"), recipient_id=pf.named(game, "Cleo"), coins=Coins(gp=200))
        assert game.execute(give).accepted
        assert move(game) == []

    def test_no_command_that_adds_to_the_load_is_refused(self):
        game = party(EncumbranceMode.DETAILED)
        cleo = pf.named(game, "Cleo")
        assert game.execute(GrantCoins(character_id=cleo, coins=Coins(gp=900))).accepted
        give = GiveItems(character_id=cleo, recipient_id=pf.named(game, "Wren"), coins=Coins(gp=900))
        assert game.execute(give).accepted
        assert wren_view(game).movement_rate_feet == 0

    def test_a_haul_is_spread_so_the_weakened_member_can_still_move(self):
        # An even split of 2,400 coins gives each member 800. Cleo has room for 600, and her surplus would go to the
        # others, which would put Wren past her limit.
        game = party(EncumbranceMode.DETAILED)
        cleo = pf.named(game, "Cleo")
        assert game.execute(GrantCoins(character_id=cleo, coins=Coins(gp=2400))).accepted
        assert game.execute(DropItems(character_id=cleo, coins=Coins(gp=2400))).accepted
        assert game.execute(GrantCoins(character_id=cleo, coins=Coins(gp=1000))).accepted
        assert game.execute(TakeTreasure(feature_id="pile")).accepted
        assert load(wren_view(game)).carried_coins <= 800
        assert exploration_rate(game) > 0
        assert move(game) == []

    def test_the_limit_outlives_a_save_and_a_load(self):
        game = party(EncumbranceMode.DETAILED)
        give_wren(game, 900)
        loaded = load_game(save_game(game))
        assert load(wren_view(loaded)).max_load_coins == 800
        assert move(loaded) == OVERLOADED


class TestBasicEncumbrance:
    def test_carrying_treasure_stops_the_weakened_member_and_the_party(self):
        game = party(EncumbranceMode.BASIC)
        wren = pf.named(game, "Wren")
        assert wren_view(game).movement_rate_feet == 60
        assert game.execute(SetCarryingTreasure(character_id=wren, carrying=True)).accepted
        view = wren_view(game)
        assert (view.movement_rate_feet, load(view).carrying_treasure) == (0, True)
        assert load(view).max_load_coins == 1600, "basic encumbrance has no weight limit for the weakness"
        assert move(game) == OVERLOADED
        assert game.execute(SetCarryingTreasure(character_id=wren, carrying=False)).accepted
        assert move(game) == []

    def test_carrying_treasure_only_slows_a_member_who_isnt_weakened(self):
        game = party(EncumbranceMode.BASIC, raised=False)
        assert game.execute(SetCarryingTreasure(character_id=pf.named(game, "Wren"), carrying=True)).accepted
        assert wren_view(game).movement_rate_feet == 90
        assert move(game) == []

    def test_coins_without_the_judgment_dont_stop_the_weakened_member(self):
        game = party(EncumbranceMode.BASIC)
        give_wren(game, 1000)
        assert wren_view(game).movement_rate_feet == 60
        assert move(game) == []


def test_with_encumbrance_off_nothing_applies():
    game = party(EncumbranceMode.NONE)
    wren = pf.named(game, "Wren")
    give_wren(game, 1500)
    assert game.execute(SetCarryingTreasure(character_id=wren, carrying=True)).accepted
    assert wren_view(game).movement_rate_feet == 60
    assert load(wren_view(game)).max_load_coins is None
    assert move(game) == []


def test_the_weakened_condition_limits_the_load_whatever_set_it():
    game = party(EncumbranceMode.DETAILED, raised=False)
    wren = pf.named(game, "Wren")
    assert game.execute(SetMemberCondition(character_id=wren, condition=Condition.WEAKENED)).accepted
    assert load(wren_view(game)).max_load_coins == 800
    give_wren(game, 900)
    assert move(game) == OVERLOADED


def test_an_effect_with_the_param_limits_the_load_without_the_condition():
    game = party(EncumbranceMode.DETAILED, raised=False)
    wren = pf.named(game, "Wren")
    pf.attach(game, EffectDefinition(kind="ordeal", params={"cannot_carry_heavy": True}), wren)
    give_wren(game, 900)
    assert move(game) == OVERLOADED


def test_a_param_that_isnt_a_flag_is_refused():
    with pytest.raises(ValidationError):
        EffectDefinition(kind="ordeal", params={"cannot_carry_heavy": "heavy"})


def test_an_evade_is_refused_for_the_weakened_member_as_for_an_overloaded_one():
    game = party(EncumbranceMode.DETAILED)
    wren = pf.named(game, "Wren")
    give_wren(game, 900)
    start_encounter(
        game,
        groups=[("goblin", game.spawn("goblin", 2))],
        kind="spawned",
        distance_feet=60,
        pinned_stance=ReactionResult.HOSTILE,
        party_aware=True,
    )
    assert game.mode is SessionMode.ENCOUNTER
    refused = game.execute(Evade(drop="none"))
    assert [(rejection.code, dict(rejection.params)) for rejection in refused.rejections] == [
        ("encounter.evade.cannot_move", {"character": wren, "reason": "overloaded"})
    ]
    assert game.execute(Evade(drop="treasure")).accepted, "the drop scatters the coins first"


def test_an_evade_through_a_door_is_refused_for_the_weakened_member_too():
    """The overload check comes before the door's checks, so a flight through an open door is refused the same way."""
    edges = {"1,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec(starts_open=True))}
    level = LevelSpec(number=1, width=2, height=1, entrance=(0, 0), edges=edges)
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    adventure = Adventure(name="A", town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}), dungeons=(crypt,))
    results = {}
    for heavy in (False, True):
        game = pf.session(
            1,
            ROSTER,
            spells={"Cleo": ("raise_dead",)},
            levels={"Cleo": 9},
            light=True,
            ruleset=Ruleset(encumbrance=EncumbranceMode.DETAILED),
            adventure=adventure,
        )
        wren = pf.named(game, "Wren")
        assert game.execute(DamageMember(character_id=wren, amount=1000)).accepted
        cast = CastSpell(
            character_id=pf.named(game, "Cleo"), spell_id="raise_dead", mode="restore_life", targets=(wren,)
        )
        assert game.execute(cast).accepted
        if heavy:
            give_wren(game, 900)
        start_encounter(
            game,
            groups=[("goblin", game.spawn("goblin", 2))],
            kind="spawned",
            distance_feet=60,
            pinned_stance=ReactionResult.HOSTILE,
            party_aware=True,
        )
        result = game.execute(Evade(drop="none", through=Direction.EAST))
        results[heavy] = [(rejection.code, dict(rejection.params)) for rejection in result.rejections]
    assert results[False] == [], "precondition: the light-laden party can flee through the door"
    assert results[True] == [("encounter.evade.cannot_move", {"character": wren, "reason": "overloaded"})]

"""Readying a carried weapon or shield in a fight (#706).

The SRD has no rule for changing weapons in a fight, so this is osrlib's ruling: a member readies one weapon, piece of
gear with a combat use, or shield from their pack as their action for the round, with a `ReadyItem` in an encounter, a
`ready_item` declaration in an abstract battle, or a `ready_item` action on a grid. The result is what `EquipItem`
gives while exploring, except that a readying puts away the items that `EquipItem` would refuse to equip beside, a
shield for a two-handed weapon and every wielded two-handed weapon for a shield. The tests check the shared rule, each
entry point, the view's `ready_items` and the tactical preview's options against the session, and the event.
"""

import json
from collections import Counter
from functools import cache
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from crawl_fixtures import build_party
from osrlib.core.effects import Condition, grant_condition, kill
from osrlib.core.events import DeclarationFizzledEvent, Visibility
from osrlib.core.items import ItemInstance, MagicItemInstance, equip, validate_equip
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.crawl import _readying
from osrlib.crawl import battle as battle_module
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.battle import preview_battle_round
from osrlib.crawl.commands import (
    BattleDeclaration,
    EngageBattle,
    EnterDungeon,
    EquipItem,
    Evade,
    GrantItem,
    IdentifyItem,
    ReadyItem,
    ResolveBattleRound,
    SessionMode,
    SetMemberCondition,
    TacticalAction,
    TakeTacticalAction,
    UnequipItem,
    UseItem,
    Wait,
)
from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.events import ItemAcquiredEvent, ItemReadiedEvent, PursuitEvent, player_copy
from osrlib.crawl.session import GameSession
from osrlib.crawl.tactical import preview_tactical_turn
from osrlib.crawl.views import PlayerView, ReadyItemOption
from osrlib.data import load_equipment
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game, session_state
from test_battle import hold_all
from test_confused_party import confuse
from test_tactical_magic import give, magic_session, open_round, until_acting

VIEW_2_30_0 = Path(__file__).parent / "saves" / "view_ready_items_player_view_2.30.0.json"
"""A `PlayerView` dumped as JSON by osrlib 2.30.0, as a client might store a feed entry: the stock party in an
encounter with two goblins 60' away, the fighter with a sword and a shield equipped and a short bow and arrows in the
pack. osrlib 2.30.0 had no `EncounterView.ready_items`."""

FIGHTER, THIEF, CLERIC, MAGIC_USER = "character-0001", "character-0002", "character-0003", "character-0004"
"""The stock party's ids, in marching order: Brakk the fighter, Sable the thief, Wynn the cleric, Elara the
magic-user."""

DEFAULT_RULES = Ruleset()
"""The ruleset of a session the helpers build unless a test passes another."""


def corridor() -> Adventure:
    """One level of a dungeon `delve`: a 10' corridor 210' long, with the entrance at its west end."""
    edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 21)}
    level = LevelSpec(number=1, width=21, height=1, entrance=(0, 0), edges=edges)
    delve = DungeonSpec(id="delve", name="The Delve", levels=(level,))
    return Adventure(name="A", town=TownSpec(name="Startingdale", travel_turns={"delve": 1}), dungeons=(delve,))


def grant(game: GameSession, member_id: str, item_id: str, quantity: int = 1) -> str:
    """Grant an item and return the id a command names it by: a magic item's instance id, or the catalog id."""
    result = game.execute(GrantItem(character_id=member_id, item_id=item_id, quantity=quantity))
    assert result.accepted, result.rejections
    (acquired,) = [event for event in result.events if isinstance(event, ItemAcquiredEvent)]
    return acquired.item_ids[0]


def exploring(
    *, pack=(), worn=(), member_id: str = FIGHTER, ruleset: Ruleset = DEFAULT_RULES
) -> tuple[GameSession, dict[str, str]]:
    """The stock party in the dungeon under `ruleset`, with `worn` granted and equipped and `pack` granted to a member.

    Returns the session and the id each catalog id was granted as.
    """
    game = GameSession.new(build_party(), corridor(), seed=5, ruleset=ruleset)
    ids: dict[str, str] = {}
    for item_id in (*worn, *pack):
        ids[item_id] = grant(game, member_id, item_id)
    for item_id in worn:
        result = game.execute(EquipItem(character_id=member_id, item_id=ids[item_id]))
        assert result.accepted, result.rejections
    assert game.execute(EnterDungeon(dungeon_id="delve")).accepted
    return game, ids


def meet(game: GameSession, *, monster="goblin", stance=ReactionResult.INDIFFERENT, distance=60, **kwargs) -> None:
    """Open an encounter with two monsters of one kind."""
    monsters = game.spawn(monster, 2)
    encounter_module.start_encounter(
        game, groups=[(monster, monsters)], kind="spawned", distance_feet=distance, pinned_stance=stance, **kwargs
    )
    assert game.mode is SessionMode.ENCOUNTER


def encounter(
    *, pack=(), worn=(), member_id: str = FIGHTER, ruleset: Ruleset = DEFAULT_RULES, **kwargs
) -> tuple[GameSession, dict[str, str]]:
    game, ids = exploring(pack=pack, worn=worn, member_id=member_id, ruleset=ruleset)
    meet(game, **kwargs)
    return game, ids


def battle(
    *, pack=(), worn=(), member_id: str = FIGHTER, distance=60, ruleset: Ruleset = DEFAULT_RULES
) -> tuple[GameSession, dict[str, str]]:
    """A battle with two goblins `distance` feet away, in which the goblins hold for the first round."""
    game, ids = encounter(
        pack=pack, worn=worn, member_id=member_id, stance=ReactionResult.HOSTILE, distance=distance, ruleset=ruleset
    )
    assert game.execute(EngageBattle()).accepted
    assert game.mode is SessionMode.BATTLE
    game.battle.monsters_hold_rounds = 1
    return game, ids


def fingerprint(game: GameSession) -> dict:
    """Everything a refused command or a view build must leave alone."""
    return {
        "state": json.loads(json.dumps(session_state(game))),
        "streams": {key: state.model_dump(mode="json") for key, state in game.streams.export_states().items()},
        "rounds": game.clock.rounds,
        "log": len(game.command_log),
    }


def codes(result) -> list[str]:
    return [rejection.code for rejection in result.rejections]


def readied(result) -> ItemReadiedEvent:
    (event,) = [event for event in result.events if isinstance(event, ItemReadiedEvent)]
    return event


def ready(game: GameSession, item_id: str, member_id: str = FIGHTER):
    return game.execute(ReadyItem(character_id=member_id, item_id=item_id))


def refused(game: GameSession, command, expected: list[str]) -> None:
    before = fingerprint(game)
    result = game.execute(command)
    assert codes(result) == expected
    assert fingerprint(game) == before


def gear(game: GameSession, member_id: str = FIGHTER) -> dict:
    """What the member holds, by the id a command names each item by."""
    inventory = game.member(member_id).inventory
    return {
        "wielded": [_readying._item_id(item) for item in inventory.wielded],
        "shield": None if inventory.shield is None else _readying._item_id(inventory.shield),
        "pack": [_readying._item_id(item) for item in inventory.items],
    }


def ready_items(game: GameSession) -> dict[str, tuple[ReadyItemOption, ...]]:
    view = game.view(Visibility.PLAYER)
    assert view.encounter is not None
    return view.encounter.ready_items


def round_with(game: GameSession, *declarations: BattleDeclaration):
    return game.execute(ResolveBattleRound(declarations=hold_all(game, extra=declarations)))


def readying(member_id: str, item_id: str, **fields) -> BattleDeclaration:
    return BattleDeclaration(character_id=member_id, action="ready_item", item_id=item_id, **fields)


# ---------------------------------------------------------------------- the shared rule


class TestTheRule:
    def test_a_weapon_joins_the_wielded_weapons_beside_the_ones_there(self):
        game, _ = encounter(pack=("dagger",), worn=("sword",))
        result = ready(game, "dagger")
        assert result.accepted, result.rejections
        assert gear(game)["wielded"] == ["sword", "dagger"]
        event = readied(result)
        assert (event.character_id, event.item_id, event.put_away_ids) == (FIGHTER, "dagger", ())

    def test_gear_with_a_combat_use_is_readied_and_gear_without_one_is_not_equippable(self):
        game, _ = encounter(pack=("torch", "rope"))
        assert ready(game, "torch").accepted
        assert gear(game)["wielded"] == ["torch"]
        refused(game, ReadyItem(character_id=FIGHTER, item_id="rope"), ["items.equip.not_equippable"])

    @pytest.mark.parametrize(
        ("member_id", "item_id", "code"),
        [
            (CLERIC, "sword", "items.equip.weapon_not_allowed"),
            (MAGIC_USER, "short_bow", "items.equip.weapon_not_allowed"),
            (MAGIC_USER, "shield", "items.equip.shield_forbidden"),
            (THIEF, "shield", "items.equip.shield_forbidden"),
        ],
    )
    def test_a_class_refusal_has_the_code_equip_item_gets(self, member_id, item_id, code):
        game, _ = exploring(pack=(item_id,), member_id=member_id)
        member = game.member(member_id)
        instance = member.inventory.carried_item(item_id)
        assert [rejection.code for rejection in validate_equip(member.definition, instance, member.inventory)] == [code]
        equipping = game.execute(EquipItem(character_id=member_id, item_id=item_id))
        meet(game)
        before = fingerprint(game)
        result = ready(game, item_id, member_id)
        assert result.rejections == equipping.rejections
        assert fingerprint(game) == before

    @pytest.mark.parametrize("item_id", ["chainmail", "ring_of_regeneration", "wand_of_fear"])
    def test_armour_and_other_equipment_that_is_not_a_weapon_or_shield_is_refused_with_its_own_code(self, item_id):
        game, ids = encounter(pack=(item_id,))
        before = fingerprint(game)
        result = ready(game, ids[item_id])
        assert [(rejection.code, dict(rejection.params)) for rejection in result.rejections] == [
            ("items.ready.not_weapon_or_shield", {"item": ids[item_id]})
        ]
        assert fingerprint(game) == before

    @pytest.mark.parametrize("item_id", ["arrows", "potion_of_healing"])
    def test_what_equip_item_calls_not_equippable_keeps_that_code(self, item_id):
        game, ids = encounter(pack=(item_id,))
        refused(game, ReadyItem(character_id=FIGHTER, item_id=ids[item_id]), ["items.equip.not_equippable"])

    def test_an_item_not_in_the_pack_and_one_already_wielded_are_not_carried(self):
        game, _ = encounter(worn=("sword",))
        refused(game, ReadyItem(character_id=FIGHTER, item_id="short_bow"), ["exploration.item.not_carried"])
        refused(game, ReadyItem(character_id=FIGHTER, item_id="sword"), ["exploration.item.not_carried"])

    def test_a_two_handed_weapon_puts_the_shield_away(self):
        game, _ = encounter(pack=("two_handed_sword",), worn=("sword", "shield"))
        assert ready_items(game)[FIGHTER] == (ReadyItemOption(item_id="two_handed_sword", puts_away=("shield",)),)
        result = ready(game, "two_handed_sword")
        assert result.accepted, result.rejections
        assert gear(game) == {"wielded": ["sword", "two_handed_sword"], "shield": None, "pack": ["shield"]}
        assert readied(result).put_away_ids == ("shield",)

    def test_a_shield_puts_every_wielded_two_handed_weapon_away(self):
        game, _ = encounter(pack=("shield",), worn=("two_handed_sword", "dagger", "battle_axe"))
        assert ready_items(game)[FIGHTER] == (
            ReadyItemOption(item_id="shield", puts_away=("two_handed_sword", "battle_axe")),
        )
        result = ready(game, "shield")
        assert result.accepted, result.rejections
        assert gear(game) == {"wielded": ["dagger"], "shield": "shield", "pack": ["two_handed_sword", "battle_axe"]}
        assert readied(result).put_away_ids == ("two_handed_sword", "battle_axe")

    def test_a_revealed_curse_on_the_shield_refuses_the_whole_readying_and_names_the_shield(self):
        game, ids = exploring(pack=("two_handed_sword",), worn=("cursed_shield_minus_2",))
        shield = ids["cursed_shield_minus_2"]
        assert game.execute(IdentifyItem(character_id=FIGHTER, item_id=shield)).accepted
        meet(game)
        (option,) = ready_items(game)[FIGHTER]
        assert option.puts_away == (shield,)
        assert [(rejection.code, dict(rejection.params)) for rejection in option.rejections] == [
            ("items.curse.stuck", {"item": shield})
        ]
        refused(game, ReadyItem(character_id=FIGHTER, item_id="two_handed_sword"), ["items.curse.stuck"])
        assert gear(game) == {"wielded": [], "shield": shield, "pack": ["two_handed_sword"]}

    def test_an_unrevealed_curse_lets_the_shield_go_back_to_the_pack_as_unequip_item_does(self):
        game, ids = exploring(pack=("two_handed_sword",), worn=("cursed_shield_minus_2",))
        shield = ids["cursed_shield_minus_2"]
        probe = load_game(save_game(game))
        assert probe.execute(UnequipItem(character_id=FIGHTER, item_id=shield)).accepted
        meet(game)
        result = ready(game, "two_handed_sword")
        assert result.accepted, result.rejections
        assert gear(game)["pack"] == [shield]
        (instance,) = game.member(FIGHTER).inventory.items
        assert not instance.identified and not instance.cursed_revealed
        assert readied(result).item_names[shield] == "shield with a faint aura"

    def test_a_magic_weapon_and_shield_ready_as_equip_item_equips_them_with_their_effects(self, monkeypatch):
        game, ids = encounter(pack=("sword_plus_1", "shield_plus_1"), worn=("two_handed_sword",))
        sword, shield = ids["sword_plus_1"], ids["shield_plus_1"]
        calls: list[tuple[str, str]] = []
        attach, release = _readying._attach_worn_item_effects, _readying._release_instance_effects

        def attaching(session, member, instance):
            calls.append(("attach", instance.instance_id))
            return attach(session, member, instance)

        def releasing(session, instance):
            calls.append(("release", instance.instance_id))
            return release(session, instance)

        monkeypatch.setattr(_readying, "_attach_worn_item_effects", attaching)
        monkeypatch.setattr(_readying, "_release_instance_effects", releasing)
        first = ready(game, sword)
        assert first.accepted, first.rejections
        assert readied(first).item_names == {sword: "sword with a faint aura"}
        assert calls == [("attach", sword)]
        # The magic shield puts the two-handed sword away. A mundane item has no worn effects to release.
        second = ready(game, shield)
        assert second.accepted, second.rejections
        assert calls == [("attach", sword), ("attach", shield)]
        assert gear(game) == {"wielded": [sword], "shield": shield, "pack": ["two_handed_sword"]}
        # Putting the magic shield away for a two-handed weapon releases its effects first.
        game.execute(Wait())
        if game.mode is SessionMode.ENCOUNTER:
            third = ready(game, "two_handed_sword")
            assert third.accepted, third.rejections
            assert calls[-1] == ("release", shield)

    def test_a_magic_item_with_worn_effects_releases_them_when_put_away(self, monkeypatch):
        """No built-in weapon or shield carries a worn effect, so a ring's stands in for one on the shield."""
        game, ids = encounter(pack=("two_handed_sword",), worn=("shield_plus_1",))
        shield = game.member(FIGHTER).inventory.shield
        assert isinstance(shield, MagicItemInstance)
        released = []
        monkeypatch.setattr(
            _readying, "_release_instance_effects", lambda session, instance: released.append(instance) or []
        )
        result = ready(game, "two_handed_sword")
        assert result.accepted, result.rejections
        assert released == [shield]
        assert readied(result).put_away_ids == (ids["shield_plus_1"],)

    def test_a_mundane_stack_is_readied_whole_as_equip_item_equips_it(self):
        game, _ = exploring(pack=(), worn=())
        grant(game, FIGHTER, "dagger", quantity=3)
        equipped = load_game(save_game(game))
        assert equipped.execute(EquipItem(character_id=FIGHTER, item_id="dagger")).accepted
        meet(game)
        assert ready(game, "dagger").accepted
        assert game.member(FIGHTER).inventory.model_dump() == equipped.member(FIGHTER).inventory.model_dump()
        (stack,) = game.member(FIGHTER).inventory.wielded
        assert stack.quantity == 3

    def test_the_result_is_what_equip_item_gives_while_exploring(self):
        game, _ = exploring(pack=("short_bow", "torch"), worn=("sword",))
        equipped = load_game(save_game(game))
        for item_id in ("short_bow", "torch"):
            assert equipped.execute(EquipItem(character_id=FIGHTER, item_id=item_id)).accepted
        meet(game)
        for item_id in ("short_bow", "torch"):
            assert ready(game, item_id).accepted
            if game.mode is not SessionMode.ENCOUNTER:
                pytest.skip("the encounter ended")
        assert game.member(FIGHTER).inventory.model_dump() == equipped.member(FIGHTER).inventory.model_dump()

    def test_the_items_put_away_are_listed_when_a_class_check_refuses(self):
        game, _ = encounter(pack=("shield",), worn=("two_handed_sword",), member_id=THIEF)
        (option,) = ready_items(game)[THIEF]
        assert option.puts_away == ("two_handed_sword",)
        assert [rejection.code for rejection in option.rejections] == ["items.equip.shield_forbidden"]
        refused(game, ReadyItem(character_id=THIEF, item_id="shield"), ["items.equip.shield_forbidden"])

    def test_a_refused_readying_can_t_be_carried_out_and_changes_nothing(self):
        # A thief may wield a two-handed sword but not a shield, so the judgement has something to put away.
        game, _ = exploring(pack=("shield",), worn=("two_handed_sword",), member_id=THIEF)
        member = game.member(THIEF)
        judged = _readying._ready_rejections(member, "shield")
        assert judged.put_away_ids == ("two_handed_sword",)
        assert [rejection.code for rejection in judged.rejections] == ["items.equip.shield_forbidden"]
        before = fingerprint(game)
        with pytest.raises(ValueError, match="accepted"):
            _readying._ready(game, member, judged)
        assert fingerprint(game) == before

    def test_a_shield_puts_the_worn_shield_away_first(self):
        game, ids = encounter(pack=("shield_plus_1",), worn=("shield",))
        magic = ids["shield_plus_1"]
        assert ready_items(game)[FIGHTER] == (ReadyItemOption(item_id=magic, puts_away=("shield",)),)
        result = ready(game, magic)
        assert result.accepted, result.rejections
        assert readied(result).put_away_ids == ("shield",)
        assert gear(game) == {"wielded": [], "shield": magic, "pack": ["shield"]}

    def test_a_worn_shield_whose_curse_is_revealed_refuses_a_shield_and_nothing_changes(self):
        game, ids = exploring(pack=("shield",), worn=("cursed_shield_minus_2",))
        cursed = ids["cursed_shield_minus_2"]
        assert game.execute(IdentifyItem(character_id=FIGHTER, item_id=cursed)).accepted
        meet(game)
        (option,) = ready_items(game)[FIGHTER]
        assert option.puts_away == (cursed,)
        assert [(rejection.code, dict(rejection.params)) for rejection in option.rejections] == [
            ("items.curse.stuck", {"item": cursed})
        ]
        refused(game, ReadyItem(character_id=FIGHTER, item_id="shield"), ["items.curse.stuck"])
        assert gear(game) == {"wielded": [], "shield": cursed, "pack": ["shield"]}

    def test_a_worn_shield_whose_curse_is_unrevealed_goes_to_the_pack_and_stays_unrevealed(self):
        game, ids = encounter(pack=("shield",), worn=("cursed_shield_minus_2",))
        cursed = ids["cursed_shield_minus_2"]
        result = ready(game, "shield")
        assert result.accepted, result.rejections
        assert readied(result).put_away_ids == (cursed,)
        assert gear(game) == {"wielded": [], "shield": "shield", "pack": [cursed]}
        (instance,) = game.member(FIGHTER).inventory.items
        assert not instance.identified and not instance.cursed_revealed

    def test_a_worn_magic_shield_releases_its_effects_when_another_shield_is_readied(self, monkeypatch):
        game, ids = encounter(pack=("shield",), worn=("shield_plus_1",))
        worn = game.member(FIGHTER).inventory.shield
        released = []
        monkeypatch.setattr(
            _readying, "_release_instance_effects", lambda session, instance: released.append(instance) or []
        )
        result = ready(game, "shield")
        assert result.accepted, result.rejections
        assert released == [worn]
        assert readied(result).put_away_ids == (ids["shield_plus_1"],)

    def test_a_shield_worn_beside_a_two_handed_weapon_puts_both_away_shield_first(self):
        """No command reaches this state, because `validate_equip` refuses the pair either way round, so the test
        builds it directly, as a hand-made document could."""
        game, ids = encounter(pack=("shield_plus_1",), worn=("shield",))
        member = game.member(FIGHTER)
        member.inventory.wielded.append(ItemInstance(template=load_equipment().get("two_handed_sword")))
        magic = ids["shield_plus_1"]
        assert ready_items(game)[FIGHTER] == (ReadyItemOption(item_id=magic, puts_away=("shield", "two_handed_sword")),)
        result = ready(game, magic)
        assert result.accepted, result.rejections
        assert readied(result).put_away_ids == ("shield", "two_handed_sword")
        assert gear(game) == {"wielded": [], "shield": magic, "pack": ["shield", "two_handed_sword"]}


# ---------------------------------------------------------------------- an encounter


class TestInAnEncounter:
    def test_readying_takes_one_round_as_use_item_does(self):
        game, ids = encounter(pack=("short_bow", "potion_of_healing"), worn=("sword", "shield"))
        used = load_game(save_game(game))
        rounds, clock = game.encounter.round, game.clock.rounds
        result = ready(game, "short_bow")
        assert result.accepted, result.rejections
        drunk = used.execute(UseItem(character_id=FIGHTER, item_id=ids["potion_of_healing"]))
        assert drunk.accepted, drunk.rejections
        assert (game.encounter.round, game.clock.rounds) == (rounds + 1, clock + 1)
        assert (game.encounter.round, game.clock.rounds) == (used.encounter.round, used.clock.rounds)
        assert gear(game) == {
            "wielded": ["sword", "short_bow"],
            "shield": None,
            "pack": [ids["potion_of_healing"], "shield"],
        }

    def test_the_event_comes_before_the_round(self):
        game, _ = encounter(pack=("short_bow",))
        result = ready(game, "short_bow")
        types = [event.event_type for event in result.events]
        assert types[0] == "item_readied"

    @pytest.mark.parametrize(
        ("change", "code"),
        [
            ("paralysed", "session.command.member_incapacitated"),
            ("dead", "session.command.member_incapacitated"),
            ("confused", "session.command.member_confused"),
            ("afraid", "session.command.member_afraid"),
        ],
    )
    def test_a_member_who_cant_be_told_to_act_is_refused_and_the_view_agrees(self, change, code):
        game, _ = encounter(pack=("short_bow",))
        if change == "dead":
            kill(game.member(FIGHTER))
        elif change == "confused":
            confuse(game, FIGHTER)
        else:
            assert game.execute(SetMemberCondition(character_id=FIGHTER, condition=change)).accepted
        refused(game, ReadyItem(character_id=FIGHTER, item_id="short_bow"), [code])
        assert [rejection.code for rejection in ready_items(game)[FIGHTER][0].rejections] == [code]

    def test_an_unknown_member_is_refused(self):
        game, _ = encounter()
        refused(game, ReadyItem(character_id="character-9999", item_id="sword"), ["session.command.unknown_member"])

    def test_readying_is_accepted_during_a_pursuit_and_runs_a_round_of_it(self):
        # Wolves outrun the party, so hostile ones chase it.
        game, _ = encounter(pack=("short_bow",), monster="normal_wolf", stance=ReactionResult.HOSTILE, distance=200)
        assert game.execute(Evade()).accepted
        assert game.encounter is not None and game.encounter.pursuit is not None, "precondition: a chase is on"
        assert_view_agrees_with_ready_item(game)
        rounds = game.encounter.pursuit.round
        result = ready(game, "short_bow")
        assert result.accepted, result.rejections
        assert any(isinstance(event, PursuitEvent) for event in result.events)
        if game.encounter is not None and game.encounter.pursuit is not None:
            assert game.encounter.pursuit.round == rounds + 1

    def test_readying_is_accepted_while_the_monsters_sit_out_their_surprise(self):
        game, _ = encounter(pack=("short_bow",))
        game.encounter.monsters_skip_rounds = 1
        assert_view_agrees_with_ready_item(game)
        assert ready(game, "short_bow").accepted

    @pytest.mark.parametrize("mode", ["town", "exploring", "battle", "tactical", "game_over", "victory"])
    def test_the_command_is_refused_in_every_other_mode(self, mode):
        if mode == "town":
            game = GameSession.new(build_party(), corridor(), seed=5)
            grant(game, FIGHTER, "short_bow")
        elif mode == "exploring":
            game, _ = exploring(pack=("short_bow",))
        elif mode == "battle":
            game, _ = battle(pack=("short_bow",))
        elif mode == "tactical":
            game = magic_session()
            grant(game, FIGHTER, "short_bow")
        else:
            game, _ = encounter(pack=("short_bow",))
            game.mode = SessionMode(mode)
        assert game.mode.value == mode
        refused(game, ReadyItem(character_id=FIGHTER, item_id="short_bow"), ["session.command.wrong_mode"])


def assert_view_agrees_with_ready_item(game: GameSession) -> None:
    """Every option of the view is what a `ReadyItem` of that item gets, and an accepted one puts away its list."""
    shown = ready_items(game)
    assert list(shown) == [member.id for member in game.party.members]
    for member_id, options in shown.items():
        pack = [_readying._item_id(item) for item in game.member(member_id).inventory.items]
        assert [option.item_id for option in options] == [
            item_id for item_id in dict.fromkeys(pack) if any(option.item_id == item_id for option in options)
        ]
        for option in options:
            probe = load_game(save_game(game))
            before = fingerprint(probe)
            result = probe.execute(ReadyItem(character_id=member_id, item_id=option.item_id))
            assert result.rejections == option.rejections, (member_id, option.item_id)
            if result.accepted:
                assert readied(result).put_away_ids == option.puts_away
            else:
                assert fingerprint(probe) == before


# ---------------------------------------------------------------------- an abstract battle


class TestInABattle:
    def test_the_issue_case_a_fighter_readies_the_bow_and_shoots_the_next_round(self):
        game, _ = battle(pack=("short_bow", "arrows"), worn=("sword", "shield"))
        group = game.encounter.groups[0].id
        shoot = BattleDeclaration(character_id=FIGHTER, action="attack", target_group_id=group, weapon_id="short_bow")
        assert codes(round_with(game, shoot)) == ["battle.declaration.weapon_not_wielded"]
        (bow,) = [option for option in ready_items(game)[FIGHTER] if option.item_id == "short_bow"]
        assert bow == ReadyItemOption(item_id="short_bow", puts_away=("shield",))

        result = round_with(game, readying(FIGHTER, "short_bow"))

        assert result.accepted, result.rejections
        assert readied(result).put_away_ids == ("shield",)
        assert gear(game) == {"wielded": ["sword", "short_bow"], "shield": None, "pack": ["arrows", "shield"]}
        if game.battle is None:
            pytest.skip("the battle ended")
        shot = round_with(game, shoot)
        assert shot.accepted, shot.rejections
        assert any(getattr(event, "attacker_id", None) == FIGHTER for event in shot.events)

    def test_a_shield_readied_in_a_battle_puts_the_worn_shield_away(self):
        game, ids = battle(pack=("shield_plus_1",), worn=("sword", "shield"))
        magic = ids["shield_plus_1"]
        (option,) = [option for option in ready_items(game)[FIGHTER] if option.item_id == magic]
        assert option == ReadyItemOption(item_id=magic, puts_away=("shield",))
        result = round_with(game, readying(FIGHTER, magic))
        assert result.accepted, result.rejections
        assert readied(result).put_away_ids == ("shield",)
        assert gear(game) == {"wielded": ["sword"], "shield": magic, "pack": ["shield"]}

    def test_a_worn_shield_whose_curse_is_revealed_refuses_the_round(self):
        game, ids = battle(pack=("shield",), worn=("cursed_shield_minus_2",))
        cursed = ids["cursed_shield_minus_2"]
        assert game.execute(IdentifyItem(character_id=FIGHTER, item_id=cursed)).accepted
        (option,) = ready_items(game)[FIGHTER]
        assert (option.puts_away, [rejection.code for rejection in option.rejections]) == (
            (cursed,),
            ["items.curse.stuck"],
        )
        refused(
            game,
            ResolveBattleRound(declarations=hold_all(game, extra=(readying(FIGHTER, "shield"),))),
            ["items.curse.stuck"],
        )

    def test_readying_resolves_in_the_magic_phase_with_the_party_s_item_uses(self):
        game, _ = battle(pack=("short_bow",))
        result = round_with(game, readying(FIGHTER, "short_bow"))
        types = [event.event_type for event in result.events]
        assert types.index("initiative_rolled") < types.index("item_readied")

    def test_a_readying_takes_no_move(self):
        game, _ = battle(pack=("short_bow",))
        group = game.encounter.groups[0].id
        for move in ("close", "fighting_withdrawal", "retreat"):
            declaration = readying(FIGHTER, "short_bow", move=move, target_group_id=group)
            before = fingerprint(game)
            result = round_with(game, declaration)
            assert codes(result) == ["battle.declaration.move_not_combinable"]
            assert fingerprint(game) == before

    def test_a_refused_round_costs_no_draw_no_time_and_no_state(self):
        game, _ = battle(pack=("chainmail", "short_bow"), worn=("cursed_shield_minus_2",))
        shield = game.member(FIGHTER).inventory.shield.instance_id
        assert game.execute(IdentifyItem(character_id=FIGHTER, item_id=shield)).accepted
        for item_id, code in (
            ("chainmail", "items.ready.not_weapon_or_shield"),
            ("short_bow", "items.curse.stuck"),
            ("sword", "exploration.item.not_carried"),
        ):
            before = fingerprint(game)
            result = round_with(game, readying(FIGHTER, item_id))
            assert codes(result) == [code]
            assert result.rejections[0].params["character"] == FIGHTER
            assert fingerprint(game) == before

    def test_an_afraid_member_may_only_retreat(self):
        game, _ = battle(pack=("short_bow",))
        assert game.execute(SetMemberCondition(character_id=FIGHTER, condition="afraid")).accepted
        refused(
            game,
            ResolveBattleRound(declarations=hold_all(game, extra=(readying(FIGHTER, "short_bow"),))),
            ["battle.declaration.member_afraid"],
        )
        assert [rejection.code for rejection in ready_items(game)[FIGHTER][0].rejections] == [
            "battle.declaration.member_afraid"
        ]

    def test_a_member_who_doesnt_declare_has_no_entry_and_can_t_ready(self):
        game, _ = battle(pack=("short_bow",))
        assert game.execute(SetMemberCondition(character_id=FIGHTER, condition="paralysed")).accepted
        assert FIGHTER not in ready_items(game)
        declarations = tuple(
            readying(member.id, "short_bow")
            if member.id == FIGHTER
            else BattleDeclaration(character_id=member.id, action="hold")
            for member in game.party.members
        )
        refused(game, ResolveBattleRound(declarations=declarations), ["battle.declaration.roster_mismatch"])

    def test_a_confused_member_s_readying_is_accepted_and_happens_only_with_free_will(self):
        """A confused member declares, and the behaviour table acts for them unless they make the round's save."""
        game, _ = battle(pack=("short_bow",))
        confuse(game, FIGHTER)
        assert [option.rejections for option in ready_items(game)[FIGHTER]] == [()]
        result = round_with(game, readying(FIGHTER, "short_bow"))
        assert result.accepted, result.rejections
        free = FIGHTER in game._free_will
        assert bool([event for event in result.events if isinstance(event, ItemReadiedEvent)]) is free
        assert ("short_bow" in gear(game)["wielded"]) is free

    @pytest.mark.parametrize("change", ["dead", "paralysed"])
    def test_a_member_disabled_before_the_magic_phase_doesnt_ready(self, monkeypatch, change):
        game, _ = battle(pack=("short_bow",), worn=("sword", "shield"))
        original = battle_module._party_magic

        def disabling(session, *args, **kwargs):
            member = session.member(FIGHTER)
            if change == "dead":
                kill(member)
            else:
                grant_condition(member, Condition.PARALYSED, None)
            return original(session, *args, **kwargs)

        monkeypatch.setattr(battle_module, "_party_magic", disabling)
        result = round_with(game, readying(FIGHTER, "short_bow"))
        assert result.accepted, result.rejections
        assert not [event for event in result.events if isinstance(event, (ItemReadiedEvent, DeclarationFizzledEvent))]
        assert gear(game) == {"wielded": ["sword"], "shield": "shield", "pack": ["short_bow"]}

    def test_a_curse_revealed_earlier_in_the_round_fizzles_the_readying(self, monkeypatch):
        game, ids = battle(pack=("two_handed_sword",), worn=("cursed_shield_minus_2",))
        shield = ids["cursed_shield_minus_2"]
        original = battle_module._party_magic

        def revealing(session, *args, **kwargs):
            # A goblin's blow identifies the worn shield, as `_identify_worn_items` does, before the magic phase.
            session.member(FIGHTER).inventory.shield.identified = True
            session.member(FIGHTER).inventory.shield.cursed_revealed = True
            return original(session, *args, **kwargs)

        monkeypatch.setattr(battle_module, "_party_magic", revealing)
        result = round_with(game, readying(FIGHTER, "two_handed_sword"))
        assert result.accepted, result.rejections
        (fizzle,) = [event for event in result.events if isinstance(event, DeclarationFizzledEvent)]
        assert (fizzle.code, fizzle.actor_id, fizzle.item_id, fizzle.reason) == (
            "battle.ready.fizzled",
            FIGHTER,
            "two_handed_sword",
            "items.curse.stuck",
        )
        assert dict(fizzle.item_names) == {"two_handed_sword": "two-handed sword"}
        assert format_message(fizzle) == f"{FIGHTER} can't ready the two-handed sword, and keeps what they hold."
        assert gear(game) == {"wielded": [], "shield": shield, "pack": ["two_handed_sword"]}

    def test_the_preview_judges_a_readying_as_the_round_does(self):
        game, _ = battle(pack=("short_bow", "chainmail"), worn=("sword",))
        for item_id in ("short_bow", "chainmail"):
            declarations = hold_all(game, extra=(readying(FIGHTER, item_id),))
            preview = preview_battle_round(game, declarations)
            before = fingerprint(game)
            probe = load_game(save_game(game))
            result = probe.execute(ResolveBattleRound(declarations=declarations))
            assert list(preview.rejections[FIGHTER]) == list(result.rejections)
            assert fingerprint(game) == before

    def test_the_view_agrees_with_the_round_for_every_declarer_and_item(self):
        game, _ = battle(pack=("short_bow", "two_handed_sword", "chainmail"), worn=("sword", "shield"))
        grant(game, MAGIC_USER, "sword")
        grant(game, CLERIC, "shield")
        shown = ready_items(game)
        assert list(shown) == [member.id for member in game.party.members]
        assert [option.item_id for option in shown[FIGHTER]] == ["short_bow", "two_handed_sword"]
        for member_id, options in shown.items():
            for option in options:
                probe = load_game(save_game(game))
                before = fingerprint(probe)
                result = round_with(probe, readying(member_id, option.item_id))
                assert result.rejections == option.rejections, (member_id, option.item_id)
                if result.accepted:
                    assert readied(result).put_away_ids == option.puts_away
                else:
                    assert fingerprint(probe) == before

    def test_a_save_after_readying_replays_the_next_round_the_same(self):
        game, _ = battle(pack=("short_bow", "arrows"), worn=("sword", "shield"))
        assert round_with(game, readying(FIGHTER, "short_bow")).accepted
        if game.battle is None:
            pytest.skip("the battle ended")
        restored = load_game(save_game(game))
        group = game.encounter.groups[0].id
        shoot = BattleDeclaration(character_id=FIGHTER, action="attack", target_group_id=group, weapon_id="short_bow")
        first, second = round_with(game, shoot), round_with(restored, shoot)
        assert first.accepted
        assert [event.model_dump() for event in first.events] == [event.model_dump() for event in second.events]
        assert save_game(game) == save_game(restored)


# ---------------------------------------------------------------------- a tactical battle


def tactical(*items: str):
    """A tactical battle, its round open, with the items granted to the fighter, who wields a sword and acts first."""
    game = magic_session()
    for item_id in items:
        grant(game, FIGHTER, item_id)
    open_round(game)
    until_acting(game, FIGHTER)
    return game


def take(game: GameSession, member_id: str, item_id: str):
    action = TacticalAction(character_id=member_id, action="ready_item", item_id=item_id)
    return game.execute(TakeTacticalAction(action=action))


class TestOnAGrid:
    def test_readying_ends_the_turn_as_use_item_does(self):
        game = tactical("short_bow")
        give(game, FIGHTER, "potion_of_healing")
        used = load_game(save_game(game))
        result = take(game, FIGHTER, "short_bow")
        assert result.accepted, result.rejections
        assert readied(result).item_id == "short_bow"
        assert gear(game)["wielded"] == ["sword", "short_bow"]
        drunk = used.execute(
            TakeTacticalAction(
                action=TacticalAction(character_id=FIGHTER, action="use_item", item_id="magic-item-9001")
            )
        )
        assert drunk.accepted, drunk.rejections
        for session in (game, used):
            assert FIGHTER not in session.view(Visibility.PLAYER).encounter.tactical.acting
        assert game.battle.grid.round.phase == used.battle.grid.round.phase == "spells"
        assert game.clock.rounds == used.clock.rounds

    def test_the_view_map_is_empty_on_a_grid(self):
        game = tactical("short_bow")
        assert ready_items(game) == {}

    def test_a_refused_action_costs_nothing(self):
        game = tactical("chainmail")
        before = fingerprint(game)
        result = take(game, FIGHTER, "chainmail")
        assert codes(result) == ["items.ready.not_weapon_or_shield"]
        assert fingerprint(game) == before

    def test_the_preview_lists_one_option_per_item_after_the_wake_and_each_agrees_with_the_session(self):
        game = tactical("short_bow", "shield", "two_handed_sword", "chainmail")
        grant(game, MAGIC_USER, "sword")
        for member_id in (FIGHTER, MAGIC_USER):
            magic = preview_tactical_turn(game, member_id).magic
            actions = [option.action for option in magic]
            options = [option for option in magic if option.action == "ready_item"]
            assert actions[-len(options) :] == ["ready_item"] * len(options)
            pack = list(dict.fromkeys(_readying._item_id(item) for item in game.member(member_id).inventory.items))
            assert [option.item_id for option in options] == [
                item_id for item_id in pack if item_id in {"torch", "short_bow", "shield", "two_handed_sword", "sword"}
            ]
            for option in options:
                assert option.targets == () and option.aim is None
                probe = load_game(save_game(game))
                result = take(probe, member_id, option.item_id)
                if option.rejection is None:
                    assert option.accepted_untargeted
                    assert result.accepted, (member_id, option.item_id, result.rejections)
                    assert readied(result).put_away_ids == option.puts_away
                else:
                    assert not option.accepted_untargeted
                    assert result.rejections[0] == option.rejection
        (shield,) = [
            option
            for option in preview_tactical_turn(game, FIGHTER).magic
            if option.action == "ready_item" and option.item_id == "two_handed_sword"
        ]
        assert shield.puts_away == ()
        (sword,) = [option for option in preview_tactical_turn(game, MAGIC_USER).magic if option.action == "ready_item"]
        assert sword.rejection is not None and sword.rejection.code == "items.equip.weapon_not_allowed"

    def test_an_option_names_the_shield_a_two_handed_weapon_puts_away(self):
        game = tactical("shield", "two_handed_sword")
        member = game.member(FIGHTER)
        equip(member.inventory, member.definition, member.inventory.carried_item("shield"))
        (option,) = [
            option
            for option in preview_tactical_turn(game, FIGHTER).magic
            if option.action == "ready_item" and option.item_id == "two_handed_sword"
        ]
        assert (option.puts_away, option.rejection) == (("shield",), None)
        result = take(game, FIGHTER, "two_handed_sword")
        assert result.accepted, result.rejections
        assert readied(result).put_away_ids == ("shield",)
        assert gear(game)["shield"] is None

    def test_an_option_names_the_worn_shield_another_shield_puts_away(self):
        game = tactical("shield")
        give(game, FIGHTER, "shield_plus_1")
        member = game.member(FIGHTER)
        equip(member.inventory, member.definition, member.inventory.carried_item("shield"))
        (option,) = [
            option
            for option in preview_tactical_turn(game, FIGHTER).magic
            if option.action == "ready_item" and option.item_id == "magic-item-9001"
        ]
        assert (option.puts_away, option.rejection) == (("shield",), None)
        result = take(game, FIGHTER, "magic-item-9001")
        assert result.accepted, result.rejections
        assert readied(result).put_away_ids == ("shield",)
        assert gear(game)["shield"] == "magic-item-9001"

    def test_every_other_option_has_nothing_to_put_away(self):
        game = tactical("short_bow")
        magic = preview_tactical_turn(game, FIGHTER).magic
        assert all(option.puts_away == () for option in magic if option.action != "ready_item")


# ---------------------------------------------------------------------- the view


class TestTheView:
    def test_the_options_list_only_weapons_gear_with_a_combat_use_and_shields_in_pack_order(self):
        game, ids = encounter(
            pack=("chainmail", "short_bow", "rope", "torch", "arrows", "shield", "potion_of_healing", "sword_plus_1")
        )
        grant(game, FIGHTER, "short_bow")
        assert [option.item_id for option in ready_items(game)[FIGHTER]] == [
            "short_bow",
            "torch",
            "shield",
            ids["sword_plus_1"],
        ]
        assert ready_items(game)[THIEF] == ()

    def test_every_member_has_an_entry_in_marching_order_the_dead_included(self):
        game, _ = encounter(pack=("short_bow",))
        kill(game.member(FIGHTER))
        shown = ready_items(game)
        assert list(shown) == [FIGHTER, THIEF, CLERIC, MAGIC_USER]
        assert [rejection.code for rejection in shown[FIGHTER][0].rejections] == [
            "session.command.member_incapacitated"
        ]

    def test_the_view_agrees_with_ready_item_across_the_party(self):
        game, _ = encounter(pack=("short_bow", "two_handed_sword", "chainmail", "shield"), worn=("sword", "shield"))
        grant(game, CLERIC, "sword")
        grant(game, MAGIC_USER, "shield")
        grant(game, THIEF, "two_handed_sword")
        assert_view_agrees_with_ready_item(game)

    def test_an_unidentified_magic_staff_gets_the_mundane_staff_s_answer(self):
        game, _ = exploring(member_id=MAGIC_USER)
        game.member(MAGIC_USER).inventory.items.append(
            MagicItemInstance(instance_id="magic-item-9001", template_id="staff_of_striking")
        )
        meet(game)
        (option,) = ready_items(game)[MAGIC_USER]
        staff = ItemInstance(template=load_equipment().get("staff"))
        member = game.member(MAGIC_USER)
        assert [rejection.code for rejection in option.rejections] == [
            rejection.code for rejection in validate_equip(member.definition, staff, member.inventory)
        ]
        assert_view_agrees_with_ready_item(game)

    def test_building_the_view_draws_nothing_and_changes_nothing(self):
        for game, _ in (encounter(pack=("short_bow",)), battle(pack=("short_bow",))):
            before = fingerprint(game)
            game.view(Visibility.PLAYER)
            game.view(Visibility.REFEREE)
            assert fingerprint(game) == before

    @pytest.mark.parametrize("mode", [SessionMode.GAME_OVER, SessionMode.VICTORY])
    def test_the_map_is_empty_once_play_has_ended(self, mode):
        game, _ = encounter(pack=("short_bow",))
        game.mode = mode
        assert ready_items(game) == {}

    def test_the_map_round_trips_through_json(self):
        game, _ = encounter(pack=("two_handed_sword",), worn=("shield",))
        view = game.view(Visibility.PLAYER)
        document = json.loads(view.model_dump_json())
        assert PlayerView.model_validate(document) == view
        assert document["encounter"]["ready_items"][FIGHTER] == [
            {"item_id": "two_handed_sword", "rejections": [], "puts_away": ["shield"]}
        ]

    def test_a_player_view_from_osrlib_2_30_0_validates_with_the_map_empty(self):
        document = json.loads(VIEW_2_30_0.read_text(encoding="utf-8"))
        assert document["mode"] == "encounter", "precondition: the stored view is of a party in an encounter"
        assert "ready_items" not in document["encounter"]
        view = PlayerView.model_validate(document)
        assert view.encounter is not None
        assert view.encounter.ready_items == {}
        assert view.encounter.stance == document["encounter"]["stance"]


# ---------------------------------------------------------------------- the event


class TestTheEvent:
    def test_the_event_is_a_player_event_whose_player_copy_is_the_same(self):
        game, _ = encounter(pack=("two_handed_sword",), worn=("sword", "shield"))
        event = readied(ready(game, "two_handed_sword"))
        assert event.visibility is Visibility.PLAYER
        assert event.code == "items.item.readied"
        assert dict(event.item_names) == {"two_handed_sword": "two-handed sword", "shield": "shield"}
        assert dict(event.item_names_plural) == {"two_handed_sword": "two-handed swords", "shield": "shields"}
        assert player_copy(event) == event

    def test_the_message_names_what_was_put_away_only_when_something_was(self):
        game, _ = encounter(pack=("two_handed_sword", "dagger"), worn=("sword", "shield"))
        assert format_message(readied(ready(game, "dagger"))) == f"{FIGHTER} readies the dagger."
        if game.mode is not SessionMode.ENCOUNTER:
            pytest.skip("the encounter ended")
        assert (
            format_message(readied(ready(game, "two_handed_sword")))
            == f"{FIGHTER} readies the two-handed sword and puts away the shield."
        )

    def test_the_message_lists_two_weapons_put_away(self):
        event = ItemReadiedEvent(
            character_id=FIGHTER,
            item_id="shield",
            put_away_ids=("two_handed_sword", "battle_axe"),
            item_names={"shield": "shield", "two_handed_sword": "two-handed sword", "battle_axe": "battle axe"},
        )
        assert format_message(event) == (
            f"{FIGHTER} readies the shield and puts away the two-handed sword and the battle axe."
        )


# ---------------------------------------------------------------------- what leaves the slots


SHIELDS = {
    "none": None,
    "shield": lambda: ItemInstance(template=load_equipment().get("shield")),
    "magic": lambda: MagicItemInstance(instance_id="magic-item-9101", template_id="shield_plus_1"),
    "cursed": lambda: MagicItemInstance(instance_id="magic-item-9102", template_id="cursed_shield_minus_2"),
    "revealed": lambda: MagicItemInstance(
        instance_id="magic-item-9103", template_id="cursed_shield_minus_2", identified=True, cursed_revealed=True
    ),
}
"""The shield a member can wear, by name."""

WIELDED = ("sword", "dagger", "two_handed_sword", "battle_axe", "short_bow", "staff", "torch")
"""Mundane items a member can wield, one-handed and two-handed."""

PACK = {
    "shield": lambda: ItemInstance(template=load_equipment().get("shield")),
    "shield_plus_1": lambda: MagicItemInstance(instance_id="magic-item-9201", template_id="shield_plus_1"),
    "two_handed_sword": lambda: ItemInstance(template=load_equipment().get("two_handed_sword")),
    "long_bow": lambda: ItemInstance(template=load_equipment().get("long_bow")),
    "mace": lambda: ItemInstance(template=load_equipment().get("mace")),
    "sword_plus_1": lambda: MagicItemInstance(instance_id="magic-item-9202", template_id="sword_plus_1"),
    "staff_of_healing": lambda: MagicItemInstance(instance_id="magic-item-9203", template_id="staff_of_healing"),
    "oil_flask": lambda: ItemInstance(template=load_equipment().get("oil_flask")),
}
"""Readyable items a member can carry in the pack."""


PATHS = {
    "encounter": ("encounter", Ruleset()),
    "free_encounter": ("encounter", Ruleset(readying_takes_action=False)),
    "free_battle": ("battle", Ruleset(readying_takes_action=False)),
}
"""The ways a `ReadyItem` command readies, by name: the mode it's sent in and the ruleset."""


@cache
def _quiet_session(path: str) -> str:
    """A save of the stock party in an encounter or, between rounds, in a battle, under the path's ruleset."""
    mode, ruleset = PATHS[path]
    game, _ = encounter(ruleset=ruleset) if mode == "encounter" else battle(ruleset=ruleset)
    return json.dumps(save_game(game))


def _equipped_ids(member) -> list[str]:
    inventory = member.inventory
    return [
        _readying._item_id(item) for item in (*inventory.wielded, *([inventory.shield] if inventory.shield else []))
    ]


@pytest.mark.slow
@settings(max_examples=150, deadline=None)
@given(
    path=st.sampled_from(sorted(PATHS)),
    member_id=st.sampled_from([FIGHTER, THIEF, CLERIC, MAGIC_USER]),
    shield=st.sampled_from(sorted(SHIELDS)),
    wielded=st.lists(st.sampled_from(WIELDED), max_size=3, unique=True),
    pack=st.lists(st.sampled_from(sorted(PACK)), min_size=1, max_size=4, unique=True),
)
def test_what_leaves_the_equipped_slots_is_what_the_event_and_the_option_name(path, member_id, shield, wielded, pack):
    """For every accepted readying over a spread of inventories, the items that left the member's wielded items and
    shield slot are the event's `put_away_ids` and the view option's `puts_away`, in that order of going.

    The command readies in an encounter that takes the round, in an encounter where readying is free, and between the
    rounds of an abstract battle where readying is free. The inventories are built directly, so they include a shield
    worn beside a two-handed weapon, which no command reaches.
    """
    game = load_game(json.loads(_quiet_session(path)))
    inventory = game.member(member_id).inventory
    inventory.shield = None if SHIELDS[shield] is None else SHIELDS[shield]()
    inventory.wielded = [ItemInstance(template=load_equipment().get(item_id)) for item_id in wielded]
    inventory.items = [PACK[item_id]() for item_id in pack]
    document = json.dumps(save_game(game))
    options = ready_items(game)[member_id]
    assert [option.item_id for option in options] == [_readying._item_id(item) for item in inventory.items]
    for option in options:
        probe = load_game(json.loads(document))
        member = probe.member(member_id)
        before = _equipped_ids(member)
        result = probe.execute(ReadyItem(character_id=member_id, item_id=option.item_id))
        assert result.rejections == option.rejections
        if not result.accepted:
            continue
        after = _equipped_ids(member)
        put_away = readied(result).put_away_ids
        # What is equipped now is what was equipped, less what went back to the pack, plus the readied item.
        assert Counter(after) == Counter(before) - Counter(put_away) + Counter([option.item_id])
        assert Counter(put_away) <= Counter(before)
        assert put_away == option.puts_away
        readied_item = next(
            item for item in member.inventory.equipped_instances() if _readying._item_id(item) == option.item_id
        )
        if _readying._is_shield(readied_item) or _readying._two_handed(readied_item):
            # A readied shield or two-handed weapon never leaves the pair `validate_equip` forbids behind it.
            assert member.inventory.shield is None or not any(
                _readying._two_handed(item) for item in member.inventory.wielded
            )

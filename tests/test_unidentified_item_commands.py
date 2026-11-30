"""A command of a magic item the party hasn't identified answers only from what the players have been shown.

The player view names an unidentified sword "a sword with a faint aura", whatever its enchantment, so the session
can't refuse a command of one sword and accept the same command of another before the command is given. The SRD's
Magic Items page says "The most common way of identifying magic items is by trial and error". A command of any
unidentified item other than a potion, a scroll, or a device is accepted and costs what a real command costs. A
sword that lights, lights. Any other item does nothing and stays unidentified.
"""

import pytest

import positions_fixtures
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import AttackRolledEvent
from osrlib.core.items import MagicItemInstance
from osrlib.crawl.battle import preview_battle_round
from osrlib.crawl.commands import (
    GrantItem,
    IdentifyItem,
    ResolveBattleRound,
    SetMemberCondition,
    UseItem,
)
from osrlib.crawl.events import player_copy
from osrlib.crawl.session import GameSession
from osrlib.crawl.views import build_player_view
from osrlib.persistence import load_game, save_game
from positions_fixtures import HILD, OSRIC, battle, declare, hold_monsters, named, plan, play, refused, strike

FLAMING = "sword_plus_1_flaming"
LIGHT_SWORD = "sword_plus_1_light"
PLAIN = "sword_plus_1"


def _sword(game: GameSession):
    member = game.member(named(game, HILD[0]))
    return next(item for item in member.inventory.wielded if isinstance(item, MagicItemInstance))


def _reload(game: GameSession) -> GameSession:
    return load_game(save_game(game))


def _view(game: GameSession) -> dict:
    return build_player_view(game).model_dump(mode="json")


def _copies(events) -> list:
    return [copy.model_dump(mode="json") for event in events if (copy := player_copy(event)) is not None]


def _result_record(result) -> dict:
    return {
        "accepted": result.accepted,
        "rejections": [(rejection.code, dict(rejection.params)) for rejection in result.rejections],
        "events": _copies(result.events),
    }


def _preview_record(game: GameSession, *declared) -> dict:
    preview = preview_battle_round(game, plan(game, *declared))
    return {
        member_id: [(rejection.code, dict(rejection.params)) for rejection in rejections]
        for member_id, rejections in preview.rejections.items()
    }


def _battle_world(monkeypatch, sword: str, seed: int) -> GameSession:
    monkeypatch.setitem(positions_fixtures.WEAPONS, HILD[0], (sword,))
    game = battle(roster=(HILD, OSRIC), template_id="ogre", count=3, distance=5, first_seed=seed)
    hold_monsters(game)
    return game


def _battle_trace(monkeypatch, sword: str, seed: int) -> tuple[list, GameSession]:
    """Play rounds before Hild commands her sword, and record what the players see and every answer they get.

    The record covers the whole player view, the players' copy of every event, the preview's rejections of the
    sword's command and of other declarations, and the answer to a declaration the session refuses, before and
    after a save and load. It ends with the command's acceptance, its rejections, and its cost: the battle round
    and the clock, that Hild makes no attack roll, and the random number streams after it.
    """
    game = _battle_world(monkeypatch, sword, seed)
    hild, osric = named(game, HILD[0]), named(game, OSRIC[0])
    instance_id = _sword(game).instance_id
    command = declare(hild, "use_item", item_id=instance_id)
    wild = declare(hild, "use_item", item_id=instance_id, target_group_id="group-bogus", targets=("monster-bogus",))
    record: list = [_view(game), _preview_record(game, command), _preview_record(game, wild)]
    record.append(_preview_record(game, declare(osric, "use_item", item_id=instance_id)))
    record.append(refused(game, declare(osric, "use_item", item_id=instance_id)))
    record.append(_copies(play(game, strike(game, osric))))
    record.append(_view(game))
    game = _reload(game)
    hild, osric = named(game, HILD[0]), named(game, OSRIC[0])
    record += [_view(game), _preview_record(game, command), _preview_record(game, wild)]
    record.append(_copies(play(game, strike(game, osric))))
    rounds = (game.battle.round, game.clock.rounds)
    result = game.execute(ResolveBattleRound(declarations=plan(game, command)))
    record.append((result.accepted, [rejection.code for rejection in result.rejections]))
    record.append((game.battle.round - rounds[0], game.clock.rounds - rounds[1]))
    record.append([e for e in result.events if isinstance(e, AttackRolledEvent) and e.attacker_id == hild])
    record.append(game.streams.export_states())
    return record, game


class TestInABattle:
    @pytest.mark.parametrize("sword", [FLAMING, LIGHT_SWORD])
    @pytest.mark.parametrize("seed", [0, 7, 21])
    def test_until_its_command_is_given_a_sword_that_lights_shows_as_a_plain_sword(self, monkeypatch, sword, seed):
        """The preview, the refusals, the view, and the events, and the command's acceptance and cost, agree."""
        lit, _ = _battle_trace(monkeypatch, sword, seed)
        plain, _ = _battle_trace(monkeypatch, PLAIN, seed)

        assert lit == plain

    def test_the_command_of_a_plain_sword_does_nothing_and_leaves_it_unidentified(self, monkeypatch):
        game = _battle_world(monkeypatch, PLAIN, 0)
        hild = named(game, HILD[0])
        instance = _sword(game)
        events = play(game, declare(hild, "use_item", item_id=instance.instance_id))

        (used,) = [event for event in events if event.code == "items.item.no_effect"]
        assert used.character_id == hild and used.instance_id == instance.instance_id
        assert used.item_names == {instance.instance_id: "sword with a faint aura"}
        assert not instance.identified
        assert "items.item.identified" not in [event.code for event in events]
        assert not [e for e in events if isinstance(e, AttackRolledEvent) and e.attacker_id == hild]

    def test_the_command_does_not_break_invisibility(self, monkeypatch):
        game = _battle_world(monkeypatch, PLAIN, 0)
        hild = named(game, HILD[0])
        assert game.execute(SetMemberCondition(character_id=hild, condition=Condition.INVISIBLE)).accepted

        events = play(game, declare(hild, "use_item", item_id=_sword(game).instance_id))

        assert "items.item.no_effect" in [event.code for event in events]
        assert has_condition(game.member(hild), Condition.INVISIBLE)

    def test_a_worn_ring_a_monster_identifies_before_the_magic_phase_still_reports_its_outcome(self, monkeypatch):
        """A goblin's attack on Hild identifies her worn ring before her declared use of it comes up.

        The declaration was accepted while the ring was unidentified, so it still ends in `items.item.no_effect`.
        """
        monkeypatch.setitem(positions_fixtures.WEAPONS, HILD[0], ("sword", "ring_of_invisibility"))
        for seed in range(40):
            game = battle(roster=(HILD,), template_id="goblin", count=6, distance=5, first_seed=seed)
            hild = named(game, HILD[0])
            (ring,) = game.member(hild).inventory.rings
            assert not ring.identified, "precondition: wearing the ring doesn't identify it"

            events = play(game, declare(hild, "use_item", item_id=ring.instance_id))

            codes = [event.code for event in events]
            assert codes.count("items.item.no_effect") == 1, codes
            if "items.item.identified" in codes and codes.index("items.item.identified") < codes.index(
                "items.item.no_effect"
            ):
                return
        raise AssertionError("precondition: a goblin's attack identified the ring before the magic phase")

    def test_an_identified_plain_sword_is_refused_at_no_cost(self, monkeypatch):
        game = _battle_world(monkeypatch, PLAIN, 0)
        hild = named(game, HILD[0])
        instance_id = _sword(game).instance_id
        assert game.execute(IdentifyItem(character_id=hild, item_id=instance_id)).accepted
        command = declare(hild, "use_item", item_id=instance_id)

        rejections = refused(game, command)

        assert [code for code, _ in rejections] == ["battle.declaration.item_unusable"]
        assert _preview_record(game, command)[hild] == [
            ("battle.declaration.item_unusable", {"item": instance_id, "character": hild})
        ]


def _exploring(monkeypatch, sword: str) -> GameSession:
    monkeypatch.setitem(positions_fixtures.WEAPONS, HILD[0], (sword,))
    return positions_fixtures.session(3, (HILD, OSRIC))


def _exploring_trace(monkeypatch, sword: str) -> list:
    """`UseItem` of Hild's sword by the member who doesn't carry it, and by Hild, before and after a save and load.

    The record ends with the clock's advance and the random number streams after the command.
    """
    game = _exploring(monkeypatch, sword)
    hild, osric = named(game, HILD[0]), named(game, OSRIC[0])
    instance_id = _sword(game).instance_id
    record: list = [_view(game)]
    record.append(_result_record(game.execute(UseItem(character_id=osric, item_id=instance_id))))
    record.append(_result_record(game.execute(UseItem(character_id=hild, item_id="magic-bogus"))))
    game = _reload(game)
    record.append(_view(game))
    before = game.clock.rounds
    result = game.execute(UseItem(character_id=hild, item_id=instance_id))
    record.append((result.accepted, [rejection.code for rejection in result.rejections]))
    record.append(game.clock.rounds - before)
    record.append(game.streams.export_states())
    return record


class TestOutsideABattle:
    @pytest.mark.parametrize("sword", [FLAMING, LIGHT_SWORD])
    def test_until_its_command_is_given_a_sword_that_lights_shows_as_a_plain_sword(self, monkeypatch, sword):
        assert _exploring_trace(monkeypatch, sword) == _exploring_trace(monkeypatch, PLAIN)

    def test_the_command_of_a_plain_sword_takes_the_round_and_does_nothing(self, monkeypatch):
        game = _exploring(monkeypatch, PLAIN)
        hild = named(game, HILD[0])
        instance = _sword(game)
        before = game.clock.rounds

        result = game.execute(UseItem(character_id=hild, item_id=instance.instance_id))

        assert result.accepted
        assert game.clock.rounds == before + 1
        codes = [event.code for event in result.events]
        assert "items.item.no_effect" in codes and "items.item.identified" not in codes
        assert not instance.identified
        assert not game.party_light()[0]

    def test_two_plain_swords_play_alike_through_the_command(self, monkeypatch):
        """Two swords with no command power give the same record after the command too."""

        def record(sword: str) -> list:
            game = _exploring(monkeypatch, sword)
            result = game.execute(UseItem(character_id=named(game, HILD[0]), item_id=_sword(game).instance_id))
            return [_result_record(result), _view(game)]

        assert record(PLAIN) == record("sword_plus_1_plus_3_vs_undead")

    def test_an_identified_plain_sword_is_refused_at_no_cost(self, monkeypatch):
        game = _exploring(monkeypatch, PLAIN)
        hild = named(game, HILD[0])
        instance_id = _sword(game).instance_id
        assert game.execute(IdentifyItem(character_id=hild, item_id=instance_id)).accepted
        before = positions_fixtures.state_without_logs(game)

        result = game.execute(UseItem(character_id=hild, item_id=instance_id))

        assert not result.accepted
        assert [rejection.code for rejection in result.rejections] == ["items.use.not_usable"]
        assert positions_fixtures.state_without_logs(game) == before

    @pytest.mark.parametrize("template_id", ["ring_of_protection", "sword_plus_2_charm_person"])
    def test_any_other_unidentified_item_takes_the_command_alike(self, monkeypatch, template_id):
        """A ring is named "ring" whatever it is, so its command is answered as a sword's is."""
        game = _exploring(monkeypatch, PLAIN)
        osric = named(game, OSRIC[0])
        assert game.execute(GrantItem(character_id=osric, item_id=template_id)).accepted
        item = game.member(osric).inventory.items[-1]

        result = game.execute(UseItem(character_id=osric, item_id=item.instance_id))

        assert result.accepted
        assert "items.item.no_effect" in [event.code for event in result.events]
        assert not item.identified

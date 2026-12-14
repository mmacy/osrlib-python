"""Free readying: a ruleset with `readying_takes_action` off.

The SRD has no rule for changing weapons in a fight. With the flag on, the default, readying takes the member's action,
as osrlib 2.31.0 rules it, and the tests in `test_ready_item.py` hold that behaviour. With the flag off, `ReadyItem`
is also legal in a battle and takes no time anywhere: in an encounter it passes no round, between the rounds of an
abstract battle a declarer readies and then declares any action, and on a grid a member readies during their own turn
before their action, keeping both the action and the movement. The `ready_item` declaration and tactical action stay
legal and still take the member's action. The tests check each mode under both settings, the view's
`ready_items` and `readying_takes_action` against the session, and saves from 2.31.0.
"""

import json
from pathlib import Path

import pytest

from crawl_fixtures import build_party
from osrlib.core.character import party_to_document
from osrlib.core.effects import Condition, grant_condition, kill
from osrlib.core.events import AttackRolledEvent, Visibility
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.core.tactical import Battlefield
from osrlib.core.validation import Rejection
from osrlib.crawl import _readying, _tactical_actions
from osrlib.crawl.commands import (
    ALL_COMMAND_CLASSES,
    BattleDeclaration,
    DeclareTacticalRound,
    EndTacticalTurn,
    EngageBattle,
    EnterDungeon,
    Evade,
    GrantItem,
    MoveCombatant,
    ReadyItem,
    SessionMode,
    SetMemberCondition,
    SpawnMonsters,
    TacticalAction,
    TacticalDeclaration,
    TakeTacticalAction,
    TurnParty,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.events import ItemReadiedEvent, PursuitEvent
from osrlib.crawl.session import GameSession
from osrlib.crawl.tactical import preview_tactical_turn
from osrlib.crawl.views import PlayerView
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_confused_party import confuse
from test_ready_item import (
    CLERIC,
    FIGHTER,
    MAGIC_USER,
    THIEF,
    assert_view_agrees_with_ready_item,
    battle,
    codes,
    encounter,
    fingerprint,
    gear,
    grant,
    readied,
    ready,
    ready_items,
    readying,
    refused,
    round_with,
    take,
)
from test_tactical_battle import (
    COMBATANTS,
    INDIVIDUAL,
    PHASES,
    at,
    corridor_adventure,
    corridor_session,
    declare,
    put,
    refused_without_change,
    tactical_session,
    west_exit,
)
from test_tactical_magic import magic_session, monster_ids, open_round, stand, until_acting

SAVES = Path(__file__).parent / "saves"

SAVE_2_31_0 = SAVES / "free_readying_2.31.0.json"
"""A save written by osrlib 2.31.0, which had no `readying_takes_action`: the stock party in an encounter with two
goblins 60' away, the fighter with a sword and a shield equipped and a short bow and arrows in the pack."""

VIEW_2_31_0 = SAVES / "view_readying_takes_action_player_view_2.31.0.json"
"""The `PlayerView` of the same session, dumped as JSON by osrlib 2.31.0, as a client might store a feed entry."""

FREE = Ruleset(readying_takes_action=False)
"""An abstract game in which readying is free."""


def free(rules: Ruleset) -> Ruleset:
    return rules.model_copy(update={"readying_takes_action": False})


FREE_GRIDS = [free(PHASES), free(COMBATANTS)]
"""The tactical rulesets with readying free, under each `tactical_side_turns` value."""

GRID_IDS = ["phases", "combatants"]


def streams_and_clock(game: GameSession) -> dict:
    return {
        "streams": {key: state.model_dump(mode="json") for key, state in game.streams.export_states().items()},
        "rounds": game.clock.rounds,
    }


def grid(rules: Ruleset, *items: str, member_id: str = FIGHTER, hold: bool = True) -> GameSession:
    """A tactical battle under `rules`, its round open, the items granted to the fighter, and `member_id` acting."""
    game = magic_session(rules, hold=hold)
    for item_id in items:
        grant(game, FIGHTER, item_id)
    open_round(game)
    until_acting(game, member_id)
    return game


def acting(game: GameSession) -> tuple[str, ...]:
    return game.view(Visibility.PLAYER).encounter.tactical.acting


def shoot(game: GameSession, member_id: str = FIGHTER, weapon_id: str = "short_bow"):
    """Take the first shot the preview offers with the weapon."""
    option = next(option for option in preview_tactical_turn(game, member_id).attacks if option.weapon_id == weapon_id)
    action = TacticalAction(character_id=member_id, action="attack", targets=(option.target_id,), weapon_id=weapon_id)
    return game.execute(TakeTacticalAction(action=action))


# ---------------------------------------------------------------------- the flag and what reports it


class TestTheFlag:
    def test_the_flag_is_on_by_default(self):
        assert Ruleset().readying_takes_action is True

    def test_the_modes_the_session_accepts_follow_the_flag_for_ready_item_alone(self):
        assert ReadyItem.allowed_modes == frozenset({SessionMode.ENCOUNTER})
        assert ReadyItem.allowed_modes_under(Ruleset()) == ReadyItem.allowed_modes
        assert ReadyItem.allowed_modes_under(FREE) == frozenset(
            {SessionMode.ENCOUNTER, SessionMode.BATTLE, SessionMode.TACTICAL}
        )
        for command_class in ALL_COMMAND_CLASSES:
            if command_class is not ReadyItem:
                assert command_class.allowed_modes_under(FREE) == command_class.allowed_modes, command_class.__name__

    @pytest.mark.parametrize("command_class", ALL_COMMAND_CLASSES, ids=lambda command_class: command_class.__name__)
    def test_allowed_modes_under_contains_allowed_modes_for_every_command(self, command_class):
        assert command_class.allowed_modes_under(Ruleset()) == command_class.allowed_modes
        assert command_class.allowed_modes_under(FREE) >= command_class.allowed_modes

    def test_ready_item_adds_battle_and_tactical_under_free_readying(self):
        assert ReadyItem.allowed_modes_under(FREE) == ReadyItem.allowed_modes | {
            SessionMode.BATTLE,
            SessionMode.TACTICAL,
        }

    @pytest.mark.parametrize("flag", [True, False])
    def test_the_encounter_view_mirrors_the_flag_and_round_trips(self, flag):
        game, _ = encounter(pack=("short_bow",), ruleset=Ruleset(readying_takes_action=flag))
        view = game.view(Visibility.PLAYER)
        assert view.encounter.readying_takes_action is flag
        document = json.loads(view.model_dump_json())
        assert document["encounter"]["readying_takes_action"] is flag
        assert PlayerView.model_validate(document) == view

    def test_a_save_from_osrlib_2_31_0_loads_with_the_flag_on_and_readying_takes_the_round(self):
        document = json.loads(SAVE_2_31_0.read_text(encoding="utf-8"))
        assert document["engine_version"] == "2.31.0"
        assert "readying_takes_action" not in document["payload"]["ruleset"]
        game = load_game(document)
        assert game.ruleset.readying_takes_action is True
        assert game.view(Visibility.PLAYER).encounter.readying_takes_action is True
        rounds, clock = game.encounter.round, game.clock.rounds
        result = ready(game, "short_bow")
        assert result.accepted, result.rejections
        assert readied(result).put_away_ids == ("shield",)
        assert (game.encounter.round, game.clock.rounds) == (rounds + 1, clock + 1)

    @pytest.mark.parametrize("flag", [True, False])
    @pytest.mark.parametrize("mode", ["battle", "tactical"])
    def test_the_battle_views_mirror_the_flag(self, mode, flag):
        rules = Ruleset(readying_takes_action=flag)
        if mode == "battle":
            game, _ = battle(pack=("short_bow",), ruleset=rules)
        else:
            game = grid(PHASES.model_copy(update={"readying_takes_action": flag}), "short_bow")
        assert game.mode.value == mode
        view = game.view(Visibility.PLAYER)
        assert view.encounter.readying_takes_action is flag
        document = json.loads(view.model_dump_json())
        assert document["encounter"]["readying_takes_action"] is flag
        assert PlayerView.model_validate(document) == view

    def test_a_player_view_from_osrlib_2_31_0_validates_with_the_flag_on(self):
        document = json.loads(VIEW_2_31_0.read_text(encoding="utf-8"))
        assert document["mode"] == "encounter", "precondition: the stored view is of a party in an encounter"
        assert "readying_takes_action" not in document["encounter"]
        view = PlayerView.model_validate(document)
        assert view.encounter.readying_takes_action is True
        assert [option.item_id for option in view.encounter.ready_items[FIGHTER]] == ["short_bow"]


# ---------------------------------------------------------------------- the flag on, as osrlib 2.31.0 plays


class TestTheFlagOn:
    @pytest.mark.parametrize("mode", ["battle", "tactical"])
    def test_ready_item_is_refused_in_a_battle_as_osrlib_2_31_0_refuses_it(self, mode):
        if mode == "battle":
            game, _ = battle(pack=("short_bow",))
        else:
            game = grid(PHASES, "short_bow")
        before = fingerprint(game)
        result = ready(game, "short_bow")
        assert result.rejections == (
            Rejection(code="session.command.wrong_mode", params={"command": "ready_item", "mode": mode}),
        )
        assert fingerprint(game) == before
        assert game.view(Visibility.PLAYER).encounter.readying_takes_action is True

    def test_on_a_grid_the_map_is_empty_and_the_preview_lists_the_action(self):
        game = grid(PHASES, "short_bow")
        assert ready_items(game) == {}
        assert any(option.action == "ready_item" for option in preview_tactical_turn(game, FIGHTER).magic)


# ---------------------------------------------------------------------- the flag off, in an encounter


class TestFreeInAnEncounter:
    def test_readying_passes_no_round_and_draws_nothing(self):
        game, _ = encounter(pack=("short_bow",), worn=("sword", "shield"), ruleset=FREE)
        rounds, before = game.encounter.round, streams_and_clock(game)
        result = ready(game, "short_bow")
        assert result.accepted, result.rejections
        assert [event.event_type for event in result.events] == ["item_readied"]
        assert readied(result).put_away_ids == ("shield",)
        assert game.mode is SessionMode.ENCOUNTER
        assert game.encounter.round == rounds
        assert streams_and_clock(game) == before
        assert gear(game)["wielded"] == ["sword", "short_bow"]

    def test_readying_during_a_pursuit_runs_no_round_of_it(self):
        game, _ = encounter(
            pack=("short_bow",),
            monster="normal_wolf",
            stance=ReactionResult.HOSTILE,
            distance=200,
            ruleset=FREE,
        )
        assert game.execute(Evade()).accepted
        assert game.encounter is not None and game.encounter.pursuit is not None, "precondition: a chase is on"
        assert_view_agrees_with_ready_item(game)
        rounds, gap, before = game.encounter.pursuit.round, game.encounter.pursuit.gap_feet, streams_and_clock(game)
        result = ready(game, "short_bow")
        assert result.accepted, result.rejections
        assert not any(isinstance(event, PursuitEvent) for event in result.events)
        assert (game.encounter.pursuit.round, game.encounter.pursuit.gap_feet) == (rounds, gap)
        assert streams_and_clock(game) == before

    def test_a_member_may_ready_again_at_once(self):
        game, _ = encounter(pack=("short_bow", "dagger"), ruleset=FREE)
        assert ready(game, "short_bow").accepted
        assert ready(game, "dagger").accepted
        assert gear(game)["wielded"][-2:] == ["short_bow", "dagger"]

    @pytest.mark.parametrize(
        ("change", "code"),
        [
            ("paralysed", "session.command.member_incapacitated"),
            ("confused", "session.command.member_confused"),
            ("afraid", "session.command.member_afraid"),
        ],
    )
    def test_a_member_who_cant_be_told_to_act_is_refused_as_before(self, change, code):
        game, _ = encounter(pack=("short_bow",), ruleset=FREE)
        if change == "confused":
            confuse(game, FIGHTER)
        else:
            assert game.execute(SetMemberCondition(character_id=FIGHTER, condition=change)).accepted
        refused(game, ReadyItem(character_id=FIGHTER, item_id="short_bow"), [code])
        assert_view_agrees_with_ready_item(game)


# ---------------------------------------------------------------------- the flag off, in an abstract battle


class TestFreeInABattle:
    def test_the_issue_case_a_fighter_readies_the_bow_and_shoots_in_the_same_round(self):
        game, _ = battle(pack=("short_bow", "arrows"), worn=("sword", "shield"), ruleset=FREE)
        group = game.encounter.groups[0].id
        battle_round, before = game.battle.round, streams_and_clock(game)

        result = ready(game, "short_bow")

        assert result.accepted, result.rejections
        assert readied(result).put_away_ids == ("shield",)
        assert gear(game) == {
            "wielded": ["sword", "short_bow"],
            "shield": None,
            "pack": ["arrows", "shield"],
        }
        assert game.battle.round == battle_round
        assert streams_and_clock(game) == before
        shot = BattleDeclaration(character_id=FIGHTER, action="attack", target_group_id=group, weapon_id="short_bow")
        fired = round_with(game, shot)
        assert fired.accepted, fired.rejections
        assert any(getattr(event, "attacker_id", None) == FIGHTER for event in fired.events)

    def test_the_declaration_is_still_accepted_and_still_takes_the_action(self):
        game, _ = battle(pack=("short_bow",), ruleset=FREE)
        result = round_with(game, readying(FIGHTER, "short_bow"))
        assert result.accepted, result.rejections
        types = [event.event_type for event in result.events]
        assert types.index("initiative_rolled") < types.index("item_readied")
        assert not any(getattr(event, "attacker_id", None) == FIGHTER for event in result.events)

    @pytest.mark.parametrize(
        ("change", "code"),
        [
            ("dead", "session.command.member_incapacitated"),
            ("paralysed", "session.command.member_incapacitated"),
            ("asleep", "session.command.member_incapacitated"),
            ("confused", "session.command.member_confused"),
            ("afraid", "battle.declaration.member_afraid"),
        ],
    )
    def test_a_member_who_cant_ready_for_free_is_refused_and_the_view_agrees(self, change, code):
        game, _ = battle(pack=("short_bow",), ruleset=FREE)
        member = game.member(FIGHTER)
        if change == "dead":
            kill(member)
        elif change == "confused":
            confuse(game, FIGHTER)
        else:
            grant_condition(member, Condition(change), None)
        before = fingerprint(game)
        result = ready(game, "short_bow")
        assert result.rejections == (Rejection(code=code, params={"character": FIGHTER}),)
        assert fingerprint(game) == before
        shown = ready_items(game)
        if change in ("dead", "paralysed", "asleep"):
            assert FIGHTER not in shown, "a member who doesn't declare has no entry"
        else:
            assert [option.rejections for option in shown[FIGHTER]] == [result.rejections]

    def test_an_unknown_member_is_refused(self):
        game, _ = battle(ruleset=FREE)
        refused(game, ReadyItem(character_id="character-9999", item_id="sword"), ["session.command.unknown_member"])

    def test_the_command_gets_the_declaration_s_rejections_for_every_declarer_but_a_confused_one(self):
        game, _ = battle(pack=("short_bow", "two_handed_sword", "chainmail"), worn=("sword", "shield"), ruleset=FREE)
        grant(game, MAGIC_USER, "sword")
        grant(game, CLERIC, "shield")
        assert game.execute(SetMemberCondition(character_id=THIEF, condition="afraid")).accepted
        for member_id in (FIGHTER, THIEF, CLERIC, MAGIC_USER):
            for item_id in ("short_bow", "two_handed_sword", "chainmail", "sword", "shield", "missing"):
                command = load_game(save_game(game)).execute(ReadyItem(character_id=member_id, item_id=item_id))
                declared = round_with(load_game(save_game(game)), readying(member_id, item_id))
                # The afraid thief's hold is refused in every round, so only the readying member's rejections count.
                own = tuple(
                    rejection for rejection in declared.rejections if rejection.params["character"] == member_id
                )
                assert command.rejections == own, (member_id, item_id)
        confuse(game, FIGHTER)
        declared = round_with(load_game(save_game(game)), readying(FIGHTER, "short_bow"))
        assert not [rejection for rejection in declared.rejections if rejection.params["character"] == FIGHTER]
        assert codes(ready(game, "short_bow")) == ["session.command.member_confused"]


# ---------------------------------------------------------------------- the flag off, on a grid


@pytest.mark.parametrize("rules", FREE_GRIDS, ids=GRID_IDS)
class TestFreeOnAGrid:
    def test_readying_before_the_action_keeps_the_action_and_the_movement(self, rules):
        game = grid(rules, "short_bow", "arrows")
        round_ = game.battle.grid.round
        phase, spent, before = round_.phase, dict(round_.movement_spent), streams_and_clock(game)
        shown = acting(game)
        result = ready(game, "short_bow")
        assert result.accepted, result.rejections
        assert [event.event_type for event in result.events] == ["item_readied"]
        round_ = game.battle.grid.round
        assert (round_.phase, round_.movement_spent, round_.acting) == (phase, spent, None)
        assert acting(game) == shown
        assert streams_and_clock(game) == before
        preview = preview_tactical_turn(game, FIGHTER)
        step = preview.moves[0].square
        moved = game.execute(MoveCombatant(character_id=FIGHTER, path=preview.path(step)))
        assert moved.accepted, moved.rejections
        fired = shoot(game)
        assert fired.accepted, fired.rejections

    def test_a_member_may_ready_again_before_the_action(self, rules):
        game = grid(rules, "short_bow", "shield")
        assert ready(game, "short_bow").accepted
        assert ready(game, "shield").accepted
        assert gear(game)["shield"] == "shield"

    def test_a_shield_can_t_be_taken_up_after_a_shot(self, rules):
        game = grid(rules, "short_bow", "arrows", "shield")
        assert ready(game, "short_bow").accepted
        fired = shoot(game)
        assert fired.accepted, fired.rejections
        refused(game, ReadyItem(character_id=FIGHTER, item_id="shield"), ["tactical.turn.finished"])
        assert FIGHTER not in ready_items(game)

    def test_readying_is_refused_once_the_member_ends_the_turn(self, rules):
        game = grid(rules, "short_bow")
        assert game.execute(EndTacticalTurn(character_id=FIGHTER)).accepted
        refused(game, ReadyItem(character_id=FIGHTER, item_id="short_bow"), ["tactical.turn.finished"])

    def test_readying_is_refused_between_rounds(self, rules):
        game = grid(rules, "short_bow")
        while game.battle is not None and game.battle.grid.round is not None:
            assert game.execute(EndTacticalTurn(character_id=acting(game)[0])).accepted
        assert game.mode is SessionMode.TACTICAL, "precondition: the battle goes on"
        refused(game, ReadyItem(character_id=FIGHTER, item_id="short_bow"), ["tactical.round.not_open"])
        assert ready_items(game) == {}

    def test_readying_is_refused_while_the_monsters_take_their_turns(self, rules, monkeypatch):
        game = grid(rules, "short_bow", hold=False)
        seen: list[list[str]] = []
        original = _tactical_actions._monster_run

        def watching(session, grid_, block):
            # The session asks the check it would run for a `ReadyItem` sent now, while the monsters act.
            seen.append(
                [rejection.code for rejection in _readying._ready_item_rejections(session, FIGHTER, "short_bow")[1]]
            )
            return original(session, grid_, block)

        monkeypatch.setattr(_tactical_actions, "_monster_run", watching)
        assert game.execute(EndTacticalTurn()).accepted
        assert seen, "precondition: the monsters took a turn"
        assert all(codes_ in (["tactical.turn.not_yours"], ["tactical.turn.finished"]) for codes_ in seen)

    def test_the_action_is_still_listed_and_still_ends_the_turn(self, rules):
        game = grid(rules, "short_bow")
        options = [option for option in preview_tactical_turn(game, FIGHTER).magic if option.action == "ready_item"]
        assert [option.item_id for option in options] == ["torch", "short_bow"]
        result = take(game, FIGHTER, "short_bow")
        assert result.accepted, result.rejections
        assert readied(result).item_id == "short_bow"
        assert FIGHTER not in acting(game)

    @pytest.mark.parametrize(
        ("change", "code"),
        [
            ("paralysed", "tactical.actor.cannot_act"),
            ("confused", "session.command.member_confused"),
            ("afraid", "battle.declaration.member_afraid"),
        ],
    )
    def test_a_member_who_cant_ready_for_free_is_refused(self, rules, change, code):
        game = grid(rules, "short_bow")
        if change == "confused":
            confuse(game, FIGHTER)
        else:
            grant_condition(game.member(FIGHTER), Condition(change), None)
        before = fingerprint(game)
        assert codes(ready(game, "short_bow")) == [code]
        assert fingerprint(game) == before

    def test_the_map_has_an_entry_for_each_member_who_may_act_and_agrees_with_the_session(self, rules):
        game = grid(rules, "short_bow", "two_handed_sword", "chainmail")
        grant(game, MAGIC_USER, "sword")
        assert_map_agrees_on_a_grid(game)


def assert_map_agrees_on_a_grid(game: GameSession) -> None:
    """The map has an entry for each member in `acting` and no other, and each option is what a `ReadyItem` gets."""
    shown = ready_items(game)
    assert list(shown) == list(acting(game))
    for member_id, options in shown.items():
        for option in options:
            probe = load_game(save_game(game))
            before = fingerprint(probe)
            result = ready(probe, option.item_id, member_id)
            assert result.rejections == option.rejections, (member_id, option.item_id)
            if result.accepted:
                assert readied(result).put_away_ids == option.puts_away
            else:
                assert fingerprint(probe) == before


class TestTurnsOnAGrid:
    def test_under_combatants_a_member_can_t_ready_while_another_is_partway_through_a_turn(self):
        game = grid(free(COMBATANTS), "short_bow", member_id=FIGHTER)
        preview = preview_tactical_turn(game, THIEF)
        moved = game.execute(MoveCombatant(character_id=THIEF, path=preview.path(preview.moves[0].square)))
        assert moved.accepted, moved.rejections
        refused(game, ReadyItem(character_id=FIGHTER, item_id="short_bow"), ["tactical.turn.not_yours"])
        assert list(ready_items(game)) == [THIEF]

    def test_under_combatants_readying_doesn_t_start_the_member_s_turn(self):
        game = grid(free(COMBATANTS), "short_bow")
        assert ready(game, "short_bow").accepted
        assert game.battle.grid.round.acting is None
        preview = preview_tactical_turn(game, THIEF)
        moved = game.execute(MoveCombatant(character_id=THIEF, path=preview.path(preview.moves[0].square)))
        assert moved.accepted, moved.rejections

    def test_under_individual_initiative_only_the_member_whose_turn_it_is_may_ready(self):
        game = grid(free(INDIVIDUAL), "short_bow")
        grant(game, THIEF, "short_bow")
        (leader,) = acting(game)
        other = THIEF if leader == FIGHTER else FIGHTER
        refused(game, ReadyItem(character_id=other, item_id="short_bow"), ["tactical.turn.not_yours"])
        assert ready(game, "short_bow", leader).accepted
        assert_map_agrees_on_a_grid(game)


# ---------------------------------------------------------------------- the view against the session


def _session(mode: str, flag: bool) -> GameSession:
    rules = Ruleset(readying_takes_action=flag)
    pack, worn = ("short_bow", "two_handed_sword", "chainmail", "shield_plus_1"), ("sword", "shield")
    if mode == "encounter":
        game, _ = encounter(pack=pack, worn=worn, ruleset=rules)
    elif mode == "battle":
        game, _ = battle(pack=pack, worn=worn, ruleset=rules)
    else:
        game = grid(PHASES.model_copy(update={"readying_takes_action": flag}), *pack)
    grant(game, MAGIC_USER, "sword")
    grant(game, CLERIC, "two_handed_sword")
    confuse(game, THIEF)
    grant(game, THIEF, "dagger")
    return game


@pytest.mark.parametrize("flag", [True, False], ids=["takes_action", "free"])
@pytest.mark.parametrize("mode", ["encounter", "battle", "tactical"])
def test_the_session_refuses_ready_item_for_the_mode_exactly_when_allowed_modes_under_leaves_it_out(mode, flag):
    game = _session(mode, flag)
    assert game.mode == SessionMode(mode)
    result = ready(game, "short_bow")
    refused_for_mode = any(rejection.code == "session.command.wrong_mode" for rejection in result.rejections)
    assert refused_for_mode == (game.mode not in ReadyItem.allowed_modes_under(game.ruleset))


@pytest.mark.parametrize("flag", [True, False], ids=["takes_action", "free"])
@pytest.mark.parametrize("mode", ["encounter", "battle", "tactical"])
def test_an_option_is_accepted_or_refused_as_the_view_says_when_sent_the_documented_way(mode, flag):
    """With no rejections, the session accepts the readying sent as the view documents; with some, it refuses it."""
    game = _session(mode, flag)
    view = game.view(Visibility.PLAYER).encounter
    assert view.readying_takes_action is flag
    shown = view.ready_items
    if mode == "tactical" and flag:
        assert shown == {}
        return
    assert shown and any(options for options in shown.values())
    for member_id, options in shown.items():
        for option in options:
            probe = load_game(save_game(game))
            before = fingerprint(probe)
            if mode == "battle" and flag:
                result = round_with(probe, readying(member_id, option.item_id))
            else:
                result = ready(probe, option.item_id, member_id)
            assert result.rejections == option.rejections, (member_id, option.item_id)
            if not result.accepted:
                assert fingerprint(probe) == before
                continue
            events = [event for event in result.events if isinstance(event, ItemReadiedEvent)]
            if mode == "battle" and flag and member_id == THIEF:
                # The confused thief's declaration stands, and the readying happens only if they keep their free will.
                assert len(events) <= 1
            else:
                assert len(events) == 1
            assert all(event.put_away_ids == option.puts_away for event in events)


# ---------------------------------------------------------------------- saves


@pytest.mark.parametrize("mode", ["encounter", "battle", "tactical"])
def test_a_save_after_a_free_readying_loads_back_and_plays_on_the_same(mode):
    if mode == "encounter":
        game, _ = encounter(pack=("short_bow", "arrows"), worn=("sword", "shield"), ruleset=FREE)
    elif mode == "battle":
        game, _ = battle(pack=("short_bow", "arrows"), worn=("sword", "shield"), ruleset=FREE)
    else:
        game = grid(free(PHASES), "short_bow", "arrows", "shield")
    assert ready(game, "short_bow").accepted
    restored = load_game(save_game(game))
    assert save_game(restored) == save_game(game)
    assert restored.ruleset.readying_takes_action is False
    assert restored.view(Visibility.PLAYER) == game.view(Visibility.PLAYER)
    if mode == "encounter":
        first, second = ready(game, "shield"), ready(restored, "shield")
    elif mode == "battle":
        group = game.encounter.groups[0].id
        shot = BattleDeclaration(character_id=FIGHTER, action="attack", target_group_id=group, weapon_id="short_bow")
        first, second = round_with(game, shot), round_with(restored, shot)
    else:
        first, second = shoot(game), shoot(restored)
    assert first.accepted, first.rejections
    assert [event.model_dump() for event in first.events] == [event.model_dump() for event in second.events]
    assert save_game(game) == save_game(restored)


def test_the_readied_event_is_the_same_under_either_setting():
    events = []
    for rules in (Ruleset(), FREE):
        game, _ = encounter(pack=("two_handed_sword",), worn=("sword", "shield"), ruleset=rules)
        events.append(readied(ready(game, "two_handed_sword")))
    assert events[0] == events[1]
    assert isinstance(events[0], ItemReadiedEvent)


# ---------------------------------------------------------------------- more on a grid


@pytest.mark.parametrize("rules", [*FREE_GRIDS, free(INDIVIDUAL)], ids=[*GRID_IDS, "individual"])
def test_a_declared_slow_weapon_put_away_by_a_free_readying_is_refused_for_the_attack(rules):
    """The fighter readies a two-handed sword, declares it at the next round's start, and readies a shield before
    attacking, which puts the sword away. The attack with the sword is refused, and the session goes on."""
    game = grid(rules, "two_handed_sword", "shield")
    assert ready(game, "two_handed_sword").accepted
    while game.battle is not None and game.battle.grid.round is not None:
        assert game.execute(EndTacticalTurn(character_id=acting(game)[0])).accepted
    assert game.mode is SessionMode.TACTICAL, "precondition: the battle goes on"
    open_round(game, TacticalDeclaration(character_id=FIGHTER, weapon_id="two_handed_sword"))
    until_acting(game, FIGHTER)
    readied_shield = ready(game, "shield")
    assert readied_shield.accepted, readied_shield.rejections
    assert readied(readied_shield).put_away_ids == ("two_handed_sword",)
    (target,) = monster_ids(game)[:1]
    action = TacticalAction(character_id=FIGHTER, action="attack", targets=(target,), weapon_id="two_handed_sword")
    refused(game, TakeTacticalAction(action=action), ["battle.declaration.weapon_not_wielded"])
    game.view(Visibility.PLAYER)
    preview_tactical_turn(game, FIGHTER)


class TestMembersWhoCantReadyOnAGrid:
    @pytest.mark.parametrize("condition", ["dead", "asleep", "petrified"])
    def test_a_member_out_of_the_fight_is_refused(self, condition):
        game = grid(free(PHASES), "short_bow")
        member = game.member(FIGHTER)
        if condition == "dead":
            kill(member)
        else:
            grant_condition(member, Condition(condition), None)
        refused_without_change(game, ReadyItem(character_id=FIGHTER, item_id="short_bow"), "tactical.actor.cannot_act")

    def test_a_member_who_left_the_field_is_refused(self):
        game = corridor_session("goblin", ruleset=free(PHASES))
        grant(game, FIGHTER, "short_bow")
        declare(game)
        put(game, fighter=at(game, 1, 0))
        path = (at(game, 1, 0), at(game, 0, 0))
        assert game.execute(MoveCombatant(character_id=FIGHTER, path=path, exit=west_exit(game))).accepted
        refused_without_change(game, ReadyItem(character_id=FIGHTER, item_id="short_bow"), "tactical.actor.left_field")

    def test_a_member_waiting_to_enter_the_field_is_refused(self):
        corridor = Battlefield(width=3, height=1)
        game = tactical_session(
            free(PHASES), field=corridor, party_anchor=(0, 0), monster_anchor=(2, 0), count=1, hold=True
        )
        grant(game, CLERIC, "short_bow")
        declare(game)
        assert CLERIC in game.battle.grid.waiting, "precondition: the cleric waits"
        refused_without_change(game, ReadyItem(character_id=CLERIC, item_id="short_bow"), "tactical.actor.waiting")


def test_a_member_who_delays_readies_before_and_after_the_monsters_act():
    """Under individual initiative a member readies a shield, delays, takes the goblin's blow against the shield's
    armour class, and on the delayed turn readies the bow, which puts the shield away, and shoots. That's within the
    ruling: the member never readies after acting, as for a member whose turn falls after the monsters'."""
    game = magic_session(free(INDIVIDUAL), hold=False, seed=4)
    for item_id in ("shield", "short_bow", "arrows"):
        grant(game, FIGHTER, item_id)
    near, far = monster_ids(game)
    stand(game, near, (3, 0))
    stand(game, far, (10, 3))
    events = open_round(game)
    order = list(game.battle.grid.round.order)
    assert acting(game) == (FIGHTER,) and order.index(FIGHTER) < order.index(near), "precondition: the fighter leads"
    assert not [event for event in events if isinstance(event, AttackRolledEvent)], "precondition: nobody struck yet"
    bare = game.view(Visibility.PLAYER).party[0].armour_class

    assert ready(game, "shield").accepted
    shielded = game.view(Visibility.PLAYER).party[0].armour_class
    assert shielded == bare - 1
    delayed = game.execute(EndTacticalTurn(character_id=FIGHTER, delay=True))
    assert delayed.accepted, delayed.rejections
    blows = [event for event in delayed.events if isinstance(event, AttackRolledEvent) and event.defender_id == FIGHTER]
    for _ in range(6):
        if acting(game) == (FIGHTER,):
            break
        result = game.execute(EndTacticalTurn(character_id=acting(game)[0]))
        assert result.accepted, result.rejections
        blows += [
            event for event in result.events if isinstance(event, AttackRolledEvent) and event.defender_id == FIGHTER
        ]
    assert acting(game) == (FIGHTER,), "precondition: the delayed turn comes up"
    assert blows and all(blow.defender_ac == shielded for blow in blows)

    bow = ready(game, "short_bow")
    assert bow.accepted, bow.rejections
    assert readied(bow).put_away_ids == ("shield",)
    fired = shoot(game)
    assert fired.accepted, fired.rejections


# ---------------------------------------------------------------------- replays


@pytest.mark.parametrize("combat_mode", ["abstract", "tactical"])
def test_a_replay_of_a_log_with_free_readyings_reproduces_the_session(combat_mode):
    """Free readyings in an encounter and in a battle, abstract or on a grid, replay from the command log alone."""
    rules = Ruleset(readying_takes_action=False, combat_mode=combat_mode)
    game = GameSession.new(build_party(), corridor_adventure(), seed=0, ruleset=rules)
    assert game.execute(EnterDungeon(dungeon_id="crypt")).accepted
    assert game.execute(TurnParty(facing=Direction.EAST)).accepted
    for item_id in ("shield", "short_bow", "arrows"):
        assert game.execute(GrantItem(character_id=FIGHTER, item_id=item_id)).accepted
    assert game.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=60)).accepted
    assert game.mode is SessionMode.ENCOUNTER, "precondition: the goblins don't attack at once"
    assert ready(game, "shield").accepted
    assert game.execute(EngageBattle()).accepted
    if combat_mode == "tactical":
        assert game.mode is SessionMode.TACTICAL
        assert game.execute(DeclareTacticalRound()).accepted
        assert FIGHTER in acting(game), "precondition: the fighter may act"
    else:
        assert game.mode is SessionMode.BATTLE
    bow = ready(game, "short_bow")
    assert bow.accepted, bow.rejections
    assert [command.command_type for command in game.command_log].count("ready_item") == 2

    replayed = replay_game(0, party_to_document(build_party().members), corridor_adventure(), rules, game.command_log)

    assert session_state(replayed) == session_state(game)

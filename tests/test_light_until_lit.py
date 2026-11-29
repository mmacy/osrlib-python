"""`LightSource` with `until_lit` keeps striking the tinder box as one command (#542).

The OSE SRD's Adventuring Gear page says of the tinder box: "Used to light fires, including torches. Using a tinder
box takes one round. There is a 2-in-6 chance of success per round." Each strike is still a round and a draw, so one
command with `until_lit` must make the strikes, the draws, and the clock that the same strikes sent one command at a
time make, and leave the same state. Only how the strikes are reported differs.
"""

import json

import pytest

import positions_fixtures as pf
from osrlib.core.clock import ROUNDS_PER_TURN, TimeUnit
from osrlib.core.effects import kill
from osrlib.core.events import Event
from osrlib.core.spells import MemorizedSpell, memorize_spells
from osrlib.core.tables import ReactionResult
from osrlib.crawl.commands import AdvanceTime, CastSpell, EquipItem, GrantItem, LightSource, parse_command
from osrlib.crawl.encounter import start_encounter
from osrlib.crawl.events import LightEvent, player_copy
from osrlib.crawl.session import GameSession
from osrlib.data import load_classes, load_spells
from osrlib.messages import format_message
from osrlib.persistence import save_game

SEEDS = range(40)
_RUN_FIELDS = ("tries", "rounds", "stopped_by")


def unlit(
    seed: int, *, dying_torch_rounds: int | None = None, weakening: bool = False, darkness_rounds: int | None = None
) -> GameSession:
    """The party in the dungeon with no light, Hild with torches and a tinder box.

    With `dying_torch_rounds`, Wren lit a torch and died, and the torch has that many rounds left: it burns out
    during Hild's run, and the run must stop at that round. With `weakening`, Wren has just put on a ring of
    weakness, whose onset ends six rounds later with events only the referee sees. With `darkness_rounds`, Wren's
    *light* is put out by a *darkness* on Hild that ends in that many rounds, with an event only the referee sees,
    and the party's light comes back.
    """
    game = pf.session(seed)
    hild, wren = pf.named(game, "Hild"), pf.named(game, "Wren")
    assert game.execute(GrantItem(character_id=hild, item_id="torch", quantity=3)).accepted
    assert game.execute(GrantItem(character_id=hild, item_id="tinder_box")).accepted
    if weakening:
        assert game.execute(GrantItem(character_id=wren, item_id="ring_of_weakness")).accepted
        ring = game.member(wren).inventory.items[-1].instance_id
        assert game.execute(EquipItem(character_id=wren, item_id=ring)).accepted
    if darkness_rounds is not None:
        caster = game.member(wren)
        caster.spell_book = ("light_mu",)
        prepared = [MemorizedSpell(spell_id="light_mu", reversed=True), MemorizedSpell(spell_id="light_mu")]
        memorize_spells(caster, load_classes().get("magic_user"), load_spells(), prepared)
        dark = CastSpell(character_id=wren, spell_id="light_mu", mode="darken", reversed=True, targets=(hild,))
        assert game.execute(dark).accepted
        assert game.execute(
            CastSpell(character_id=wren, spell_id="light_mu", mode="illuminate", targets=(wren,))
        ).accepted
        (effect,) = [effect for effect in game.ledger.effects if effect.definition.kind == "darkness"]
        assert game.execute(
            AdvanceTime(n=effect.expires_round - game.clock.rounds - darkness_rounds, unit=TimeUnit.ROUND)
        ).accepted
        assert not game.party_light()[0]
    if dying_torch_rounds is not None:
        assert game.execute(GrantItem(character_id=wren, item_id="torch")).accepted
        assert game.execute(GrantItem(character_id=wren, item_id="tinder_box")).accepted
        assert game.execute(LightSource(character_id=wren, item_id="torch", until_lit=True)).accepted
        assert game.party_light()[0]
        (torch,) = [effect for effect in game.ledger.effects if effect.target_ref == wren]
        left = torch.expires_round - game.clock.rounds - dying_torch_rounds
        assert game.execute(AdvanceTime(n=left, unit=TimeUnit.ROUND)).accepted
        kill(game.member(wren))
        assert not game.party_light()[0]
    return game


def strike(game: GameSession, **fields) -> list[Event]:
    result = game.execute(LightSource(character_id=pf.named(game, "Hild"), item_id="torch", **fields))
    assert result.accepted, [rejection.code for rejection in result.rejections]
    return list(result.events)


def one_at_a_time(game: GameSession) -> tuple[list[Event], int]:
    """Strike one command at a time until the torch lights, a round brings player news, or the light changes."""
    events: list[Event] = []
    for sent in range(1, ROUNDS_PER_TURN + 1):
        light_before = game.party_light()
        these = strike(game)
        lit = any(event.code == "exploration.light.lit" for event in these)
        news = [
            event
            for event in these
            if player_copy(event) is not None
            and not (isinstance(event, LightEvent) and event.code == "exploration.light.failed")
        ]
        if lit or news or game.party_light() != light_before or sent == ROUNDS_PER_TURN:
            return [*events, *these], sent
        events.extend(these)
    raise AssertionError("unreachable")


def without_run_fields(event: Event) -> dict:
    dumped = event.model_dump(mode="json")
    for name in _RUN_FIELDS:
        dumped.pop(name, None)
    return dumped


def state(game: GameSession) -> str:
    return json.dumps(pf.state_without_logs(game), sort_keys=True)


def assert_same_as_one_at_a_time(singles: GameSession, run: GameSession) -> LightEvent:
    single_events, sent = one_at_a_time(singles)
    run_events = strike(run, until_lit=True)
    closing = [event for event in run_events if isinstance(event, LightEvent) and event.tries is not None]
    assert len(closing) == 1
    assert closing[0].tries == sent
    assert closing[0].rounds == sent
    assert run.clock.rounds == singles.clock.rounds
    assert state(run) == state(singles), "the same draws, clock, and state"
    # The singles report each failed strike, and the run reports only the last one, with the run's fields.
    reported = [
        event
        for index, event in enumerate(single_events)
        if not (event.code == "exploration.light.failed" and _is_early(single_events, index))
    ]
    assert [without_run_fields(event) for event in run_events] == [without_run_fields(event) for event in reported]
    return closing[0]


def _is_early(events: list[Event], index: int) -> bool:
    """Whether the failed strike at `index` came before the last command's events."""
    later_strikes = [
        event
        for event in events[index + 1 :]
        if event.code in ("exploration.light.failed", "exploration.light.lit") and isinstance(event, LightEvent)
    ]
    return bool(later_strikes)


@pytest.mark.parametrize("seed", SEEDS)
def test_one_run_makes_the_draws_and_the_state_of_one_command_per_strike(seed):
    closing = assert_same_as_one_at_a_time(unlit(seed), unlit(seed))
    assert closing.code == "exploration.light.lit"
    assert closing.stopped_by is None


def test_a_light_that_burns_out_during_the_run_stops_it_at_that_round():
    stopped = 0
    for seed in SEEDS:
        closing = assert_same_as_one_at_a_time(unlit(seed, dying_torch_rounds=2), unlit(seed, dying_torch_rounds=2))
        if closing.code == "exploration.light.failed":
            assert closing.stopped_by == "interrupted"
            assert closing.tries == 2
            stopped += 1
    assert stopped, "precondition: some seed fails its first two strikes"


def test_rounds_with_only_referee_events_are_kept_and_do_not_stop_the_run():
    """The ring of weakness's onset ends with an expiry and a new effect that only the referee sees."""
    passed = 0
    for seed in SEEDS:
        run = unlit(seed, weakening=True)
        closing = assert_same_as_one_at_a_time(unlit(seed, weakening=True), run)
        if closing.tries > 6:
            assert closing.code == "exploration.light.lit" and closing.stopped_by is None
            codes = [event.code for event in run.event_log[-closing.tries * 3 :]]
            assert "effects.effect.expired" in codes and "effects.effect.attached" in codes
            passed += 1
    assert passed, "precondition: some seed strikes more than six times"


def test_a_darkness_ending_stops_the_run_because_the_party_can_see_again():
    """Only the referee sees the *darkness* end, but the party has light again, so the run stops there."""
    stopped = 0
    for seed in SEEDS:
        run = unlit(seed, darkness_rounds=2)
        closing = assert_same_as_one_at_a_time(unlit(seed, darkness_rounds=2), run)
        if closing.code == "exploration.light.failed":
            assert (closing.tries, closing.stopped_by) == (2, "interrupted")
            assert run.party_light()[0]
            stopped += 1
    assert stopped, "precondition: some seed fails its first two strikes"


def test_the_run_stops_at_the_limit_with_no_flame(monkeypatch):
    import osrlib.crawl._light as light

    monkeypatch.setattr(light, "_UNTIL_LIT_TRIES", 2)
    for seed in SEEDS:
        game = unlit(seed)
        clock = game.clock.rounds
        events = strike(game, until_lit=True)
        closing = next(event for event in events if isinstance(event, LightEvent))
        if closing.code == "exploration.light.failed":
            assert (closing.tries, closing.rounds, closing.stopped_by) == (2, 2, "limit")
            assert game.clock.rounds == clock + 2
            assert (
                format_message(closing)
                == f"{closing.character_id} fumbles with the tinder box and gets no flame after 2 tries."
            )
            return
    raise AssertionError("precondition: some seed fails two strikes")


def test_the_limit_is_one_turn_of_rounds():
    from osrlib.crawl._light import _UNTIL_LIT_TRIES

    assert _UNTIL_LIT_TRIES == ROUNDS_PER_TURN


def test_a_burning_flame_lights_the_source_at_once():
    game = pf.session(1, light=True)
    events = strike(game, until_lit=True)
    lit = next(event for event in events if isinstance(event, LightEvent))
    assert (lit.code, lit.tries, lit.rounds, lit.stopped_by) == ("exploration.light.lit", 0, 1, None)
    assert format_message(lit) == f"{lit.character_id} lights a torch."


def test_without_the_field_a_command_makes_one_strike_as_before():
    game = unlit(3)
    clock = game.clock.rounds
    events = strike(game)
    light = next(event for event in events if isinstance(event, LightEvent))
    assert (light.tries, light.rounds, light.stopped_by) == (None, None, None)
    assert game.clock.rounds == clock + 1
    payload = LightSource(character_id="character-0001", item_id="torch").model_dump(mode="json")
    del payload["until_lit"]
    assert parse_command(payload) == LightSource(character_id="character-0001", item_id="torch")


def test_a_refused_run_changes_nothing():
    game = pf.session(2)
    hild = pf.named(game, "Hild")
    assert game.execute(GrantItem(character_id=hild, item_id="torch")).accepted
    before = json.dumps(save_game(game), sort_keys=True)
    result = game.execute(LightSource(character_id=hild, item_id="torch", until_lit=True))
    assert [rejection.code for rejection in result.rejections] == ["exploration.light.no_flame"]
    assert json.dumps(save_game(game), sort_keys=True) == before


def test_an_encounter_refuses_the_command_with_or_without_the_field():
    game = unlit(4)
    start_encounter(
        game,
        groups=[("goblin", game.spawn("goblin", 2))],
        kind="spawned",
        distance_feet=120,
        pinned_stance=ReactionResult.FRIENDLY,
    )
    for until_lit in (False, True):
        result = game.execute(LightSource(character_id=pf.named(game, "Hild"), item_id="torch", until_lit=until_lit))
        assert [rejection.code for rejection in result.rejections] == ["session.command.wrong_mode"]


def test_the_lit_line_counts_the_tries():
    event = LightEvent(code="exploration.light.lit", character_id="Wren", source="torch", tries=4, rounds=4)
    assert format_message(event) == "Wren lights a torch after 4 tries."
    stopped = LightEvent(
        code="exploration.light.failed",
        character_id="Wren",
        source="torch",
        tries=3,
        rounds=3,
        stopped_by="interrupted",
    )
    assert format_message(stopped) == "Wren fumbles with the tinder box and gets no flame after 3 tries, and stops."
    one = LightEvent(
        code="exploration.light.failed",
        character_id="Wren",
        source="torch",
        tries=1,
        rounds=1,
        stopped_by="interrupted",
    )
    assert format_message(one) == "Wren fumbles with the tinder box and gets no flame after 1 try, and stops."
    first = LightEvent(code="exploration.light.lit", character_id="Wren", source="torch", tries=1, rounds=1)
    assert format_message(first) == "Wren lights a torch."
    at_once = LightEvent(code="exploration.light.lit", character_id="Wren", source="torch", tries=0, rounds=1)
    assert format_message(at_once) == "Wren lights a torch."

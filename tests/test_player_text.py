"""What the players read about a day's rest, *remove curse*, and a failed morale check (#897)."""

import pytest

import positions_fixtures as pf
from crawl_fixtures import build_adventure, build_party
from osrlib.core.effects import EFFECTS_STREAM
from osrlib.core.events import HealingAppliedEvent, HitPointsReportedEvent, MoraleCheckedEvent, SpellCastEvent
from osrlib.core.items import MagicItemInstance
from osrlib.core.spells import MemorizedSpell
from osrlib.crawl.commands import CastSpell, PurchaseHealing, Rest
from osrlib.crawl.session import GameSession
from osrlib.messages import format_message


def rest(hurt: dict[int, int]) -> tuple[GameSession, list]:
    session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=7)
    for position, damage in hurt.items():
        session.party.members[position].current_hp -= damage
    result = session.execute(Rest(kind="day"))
    assert result.accepted
    return session, list(result.events)


def test_a_days_rest_reports_healing_only_for_the_hurt():
    session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=7)
    tough = session.party.members[1]
    tough.max_hp = tough.current_hp = 8
    tough.current_hp = 1
    events = session.execute(Rest(kind="day")).events
    healed = [event for event in events if isinstance(event, HealingAppliedEvent)]
    assert [(event.target_id, event.amount > 0) for event in healed] == [(tough.id, True)]
    assert [event.target_id for event in events if isinstance(event, HitPointsReportedEvent)] == [tough.id]


def test_a_rest_draws_the_same_rolls_whether_or_not_anyone_is_hurt():
    whole, events = rest({})
    hurt, _ = rest({0: 1})
    assert not [event for event in events if isinstance(event, HealingAppliedEvent)]
    assert whole.streams.export_states()[EFFECTS_STREAM] == hurt.streams.export_states()[EFFECTS_STREAM]


def cursed_sword() -> MagicItemInstance:
    return MagicItemInstance(
        instance_id="magic-item-9001",
        template_id="sword_minus_1_cursed",
        base_item_id="sword",
        identified=True,
        cursed_revealed=True,
    )


def cast_event(events) -> SpellCastEvent:
    return next(event for event in events if isinstance(event, SpellCastEvent))


def test_the_temples_remove_curse_isnt_marked_manual():
    session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=7)
    member = session.party.members[0]
    member.inventory.purse.gp = 500
    member.inventory.wielded.append(cursed_sword())
    result = session.execute(PurchaseHealing(character_id=member.id, service="remove_curse"))
    assert result.accepted
    event = cast_event(result.events)
    assert not event.manual
    assert "narrated" not in format_message(event)


@pytest.mark.parametrize(("cursed", "manual"), [(True, False), (False, True)])
def test_a_cast_remove_curse_is_manual_only_when_it_lifts_nothing(cursed, manual):
    game = pf.session(0, (pf.HILD, pf.TAM), levels={"Tam": 6})
    tam = game.member(pf.named(game, "Tam"))
    tam.memorized_spells = (MemorizedSpell(spell_id="remove_curse_c"),)
    if cursed:
        game.member(pf.named(game, "Hild")).inventory.items.append(cursed_sword())
    result = game.execute(
        CastSpell(character_id=tam.id, spell_id="remove_curse_c", mode="cast", targets=(pf.named(game, "Hild"),))
    )
    assert result.accepted
    assert cast_event(result.events).manual is manual


def test_a_remove_curse_in_a_battle_isnt_marked_manual():
    game = pf.battle((pf.HILD, pf.TAM), levels={"Tam": 6})
    pf.hold_monsters(game)
    game.member(pf.named(game, "Hild")).inventory.items.append(cursed_sword())
    tam = game.member(pf.named(game, "Tam"))
    tam.memorized_spells = (MemorizedSpell(spell_id="remove_curse_c"),)
    declaration = pf.declare(
        tam.id, "cast", spell_id="remove_curse_c", spell_mode="cast", targets=(pf.named(game, "Hild"),)
    )
    events = pf.play(game, declaration)
    assert not cast_event(events if isinstance(events, list | tuple) else events.events).manual


def test_a_broken_group_is_said_to_flee():
    event = MoraleCheckedEvent(code="combat.morale.broke", subject="monster-0001", score=7, roll=9)
    text = format_message(event)
    assert "they flee" in text
    assert "surrender" not in text

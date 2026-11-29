"""An invisible caster can cast a spell on themself in a battle (issue 523).

The OSE SRD's Combat page says "the intended target ... must be visible to the caster". A caster doesn't have to see
themself to touch themself, and the Invisibility page says "If the subject attacks or casts a spell, the invisibility
is broken", so it expects an invisible creature to cast. In a battle, a caster who is invisible can name themself in
a declaration, in the re-check when the cast comes up, and in a candidate judgement of `preview_battle_round`, and an
NPC adventurer can do the same. Naming another creature who is invisible stays refused. The cast ends the caster's
invisibility before the spell resolves.
"""

import positions_fixtures as pf
from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.events import SpellCastEvent, SpellDisruptedEvent
from osrlib.crawl.battle import BattleCandidate, preview_battle_round

ROSTER = (pf.HILD, pf.WREN, pf.TAM)

INVISIBLE = EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE, permanent=True)


def _battle():
    game = pf.battle(ROSTER, spells={"Tam": ("cure_light_wounds",), "Wren": ("invisibility",)})
    pf.hold_monsters(game)
    tam = game.member(pf.named(game, "Tam"))
    tam.current_hp = tam.max_hp - 10
    return game, tam


def _cure(game, target_id: str):
    return pf.declare(
        pf.named(game, "Tam"), "cast", spell_id="cure_light_wounds", spell_mode="heal", targets=(target_id,)
    )


def test_an_invisible_cleric_cures_themself_and_the_cast_ends_the_invisibility():
    game, tam = _battle()
    pf.attach(game, INVISIBLE, tam.id)

    events = pf.play(game, _cure(game, tam.id))

    assert [event.target_ids for event in events if isinstance(event, SpellCastEvent)] == [(tam.id,)]
    assert tam.current_hp > tam.max_hp - 10
    assert not has_condition(tam, Condition.INVISIBLE)


def test_a_cure_declared_before_the_cleric_turns_invisible_still_resolves():
    """Wren's *invisibility* on Tam comes first in the magic phase, and Tam's re-check of the cure passes."""
    game, tam = _battle()
    wren = pf.named(game, "Wren")
    invisibility = pf.declare(wren, "cast", spell_id="invisibility", spell_mode="invisibility", targets=(tam.id,))

    events = pf.play(game, invisibility, _cure(game, tam.id))

    casts = [(event.caster_id, event.spell_id) for event in events if isinstance(event, SpellCastEvent)]
    assert casts == [(wren, "invisibility"), (tam.id, "cure_light_wounds")]
    assert not any(isinstance(event, SpellDisruptedEvent) for event in events)
    assert tam.current_hp > tam.max_hp - 10
    assert not has_condition(tam, Condition.INVISIBLE)


def test_the_preview_accepts_the_invisible_caster_and_refuses_an_invisible_ally():
    game, tam = _battle()
    hild = pf.named(game, "Hild")
    pf.attach(game, INVISIBLE, tam.id)
    pf.attach(game, INVISIBLE, hild)
    candidate = BattleCandidate(
        declaration=pf.declare(tam.id, "cast", spell_id="cure_light_wounds", spell_mode="heal"),
        target_field="targets",
        target_ids=(tam.id, hild),
    )

    [judgement] = preview_battle_round(game, pf.plan(game), [candidate]).candidates

    assert judgement.rejections[tam.id] == ()
    assert [rejection.code for rejection in judgement.rejections[hild]] == ["battle.declaration.invisible_target"]
    assert pf.refused(game, _cure(game, hild)) == [
        ("battle.declaration.invisible_target", {"target": hild, "character": tam.id})
    ]

"""A caster whose declared spell an energy drain took still reports the disrupted cast (#555).

A wight's hit on a member who declared a cast disrupts it, and the drain lowers the member's level, which makes them
forget the spells the new level can't hold. When the declared spell is among them, the magic phase has no memorized
copy left to take. In 2.16.0 that raised `ValueError` out of `GameSession.execute`.
"""

import positions_fixtures as pf
from osrlib.crawl.commands import ResolveBattleRound

SEED_LIMIT = 80


def _rounds():
    """Each battle of three wights at 5' from the fixture's seeds, with Wren's *haste* declared, and its result."""
    for seed in range(SEED_LIMIT):
        try:
            game = pf.battle(
                (pf.WREN, pf.HILD),
                template_id="wight",
                count=3,
                distance=5,
                first_seed=seed,
                spells={"Wren": ("haste",)},
                levels={"Wren": 5},
            )
        except AssertionError:
            continue
        if game.master_seed != seed:
            continue  # the fixture skipped ahead, and that seed has its own turn
        wren = pf.named(game, "Wren")
        declarations = (
            pf.declare(wren, "cast", spell_id="haste", spell_mode="haste", targets=(wren,)),
            pf.declare(pf.named(game, "Hild")),
        )
        yield game, wren, game.execute(ResolveBattleRound(declarations=declarations))


def test_a_drain_that_takes_the_declared_spell_leaves_the_cast_disrupted():
    drained = 0
    for game, wren, result in _rounds():
        forgotten = [
            event
            for event in result.events
            if event.code == "magic.memory.forgotten" and getattr(event, "caster_id", wren) == wren
        ]
        if not forgotten:
            continue
        drained += 1
        assert result.accepted
        caster = game.member(wren)
        assert all(copy.spell_id != "haste" for copy in caster.memorized_spells)
        disrupted = [event for event in result.events if event.code == "magic.cast.disrupted"]
        assert [(event.caster_id, event.spell_id) for event in disrupted] == [(wren, "haste")]
        assert not any(event.code == "magic.cast.cast" for event in result.events)
    assert drained, "precondition: a seed in which the drain takes the declared spell"

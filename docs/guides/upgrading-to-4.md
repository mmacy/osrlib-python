# Upgrading to osrlib 4.0

Update your client if you use [`Ruleset(combat_mode="tactical")`][osrlib.core.ruleset.Ruleset.combat_mode] with a hex map. In 3.2.0, fights on a wilderness hex always stayed abstract. In 4.0.0, a fight moves to a grid when a group willing to fight comes within 120 feet of a living member. Dungeon fights and games with the default `"abstract"` setting play as before.

## Follow the battle through both modes

A loop that sends `ResolveBattleRound` while the mode is `battle` can stop halfway through a fight or miss one that starts on the grid. Check [`GameSession.mode`][osrlib.crawl.session.GameSession.mode] after every command, including `SpawnMonsters`.

- In `battle`, [closing stops at 120 feet](tactical-combat.md#close-to-120-feet) from a group that will fight. A melee attack from farther away gets `combat.attack.out_of_reach` even with `move="close"`. Offer a move alone or a ranged attack.
- In `tactical`, another `ResolveBattleRound` gets `session.command.wrong_mode`. Reread the view for positions, rates and ranges. Use [the tactical turn loop](tactical-combat.md#build-a-turn-loop-from-the-previews), starting with `DeclareTacticalRound` between rounds.

See [a fight that switches after two rounds](overland-travel.md#close-with-an-orc-on-the-road).

## Resume a save or replay a log

Use [`load_game`][osrlib.persistence.load_game] to continue a 3.2.0 save. The schema is still 6. For an exact replay, run 3.2.0. Under 4.0, [a log of a tactical game on a hex](determinism-saves-replay.md#resume-a-battle-on-a-hex) can fail on a refused command or finish with a different result.

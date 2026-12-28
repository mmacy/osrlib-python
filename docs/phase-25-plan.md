# Phase 25 plan: a campaign from a finished game

In osrlib 4.1.0, `Campaign.from_game` turns a finished game that no campaign opened into a campaign. The party, its towns, its map, and the adventure all go into the campaign, and the game becomes run 1, already closed.

## The design in brief

- **One call and one check.** `Campaign.from_game(name, session, id=...)` returns a `Campaign`. `Campaign.check_from_game(session)` returns the reasons for a refusal.
- **The result matches a campaign that opened the game itself.** For a game that began with a new party, the two campaign documents differ in one value: the digest of run 1's opening.
- **A party on the road is accepted.** The next run starts on the same hex with the trip still open.
- **A fallen party is refused.** Somebody has to carry on first.
- **The game is unchanged.** Neither method changes the session, takes time, rolls dice, or emits an event.
- **Schema 7 stays.** The campaign document gets no new field, so this is a minor release.

```python
game.execute(LeaveAdventure())
if reasons := Campaign.check_from_game(game, key="mines"):
    ...  # Show why the game can't become a campaign.
campaign = Campaign.from_game("The Salt Road", game, id="road-31", key="mines")
document = save_campaign(campaign)
game = campaign.open("mines", seed=18)  # Return to the first adventure.
```

## Answers for bxapi

| Question | Answer |
| --- | --- |
| What are run 1's `opened_round` and `opening_digest`? | `opened_round` is the party's clock when the game opened: 0 for a new party, and the clock of the `PartyState` otherwise. `opening_digest` is the digest of `GameSession.opening` in both cases. See [Run 1](#run-1). |
| Does the call take a key? | Yes, `key` is optional and works as it does in `hand_off(key)`. Without it, the campaign uses the game's key. See [The adventure and the map](#the-adventure-and-the-map). |
| Which map does the campaign get? | The game's. The campaign's `setting` and the entry's `placement` are the ones the game was played with. A game with no map makes a campaign with no map, where each adventure has a town of its own. The call has no `setting` parameter. |
| Can it accept a party that left on the road? | Yes. |
| What about a party that's still fallen? | It's refused, with `campaign.party.can_carry_on` if somebody in town can go on, and with `session.start.party_fallen` if nobody can. |
| Can a referee replace the ruleset? | Yes, with `ruleset`. While a trip is open, the replacement must have the same `xp_award_timing` as the game. See [The ruleset](#the-ruleset). |
| Does the reason that `Campaign.start` begins with fresh towns and a fresh chart apply here? | No. See [Why the towns and the chart can stay](#why-the-towns-and-the-chart-can-stay). |

`Campaign.start` with a `PartyState` works as it does in 4.0.0. Use it to take the party to another map, or to no map.

## The call and the check

Both are class methods of `Campaign`, beside `start`:

```python
@classmethod
def from_game(
    cls,
    name: str,
    session: GameSession,
    *,
    id: str,
    key: str | None = None,
    ruleset: Ruleset | None = None,
) -> Self: ...

@classmethod
def check_from_game(
    cls,
    session: GameSession,
    *,
    key: str | None = None,
    ruleset: Ruleset | None = None,
) -> tuple[Rejection, ...]: ...
```

| Parameter | Meaning |
| --- | --- |
| `name`, `id` | As in `Campaign.start`. The check doesn't take them, because no refusal depends on them. |
| `session` | The finished game, live or from `load_game`. |
| `key` | A replacement for the adventure's key. Defaults to `session.adventure_state.key`. |
| `ruleset` | The rules for later runs. Defaults to `session.ruleset`. `Campaign.start` defaults to `Ruleset()`, because a `PartyState` doesn't say which rules it was played with. |

- **The call takes a `GameSession`, not a `Handoff`.** A `Handoff` contains the three states. Run 1 also needs the adventure, the map, the placement, the mode the game ended in, the opening, and the ruleset, which only the session has.
- **`from_game` raises `StartRefused`** with the rejections that `check_from_game` returns.
- **Both raise `ValueError`** for a malformed key or a ruleset that assigns companions to an absent referee, and `TypeError` if `session` isn't a `GameSession`. `from_game` also raises `ValueError` if the name or ID is empty or too long.
- **The states in the campaign are copies.** The campaign and the session share only the adventure document, which is frozen, as they do after `Campaign.open`.

The game still has no campaign ID in its opening, so a later `check_close` with it returns `campaign.run.mismatch`. osrlib can't tell that a game has already become a campaign. An application that allows this once per game has to record it, as bxapi does.

**Why not add a parameter to `start`?** `start` returns a campaign with no adventures or runs, and takes a `setting` that this call can't accept. One method with two results would need a rule for each combination of arguments.

## Which games it accepts

The call accepts a game that a new campaign could have opened as its first run, once that game has ended.

| The game | Result |
| --- | --- |
| Won, in `victory`, wherever the party won | Accepted. |
| Left in town, in `left` | Accepted. |
| Left on the road, in `left` | Accepted, with the trip still open. |
| Over, in `game_over`, and somebody carried on with `CarryOn` | Accepted. |
| Ended with the party still fallen, and somebody in town can carry on | `campaign.party.can_carry_on` |
| Ended with the party still fallen, and nobody can carry on | `session.start.party_fallen` |
| Won or left, and then the party fell | As for any party that's still fallen. |
| In progress, including during an encounter or a battle | `session.hand_off.still_playing` |
| Opened by a campaign | `campaign.game.in_campaign` |
| Began as a return to an adventure, or with the towns or chart of an earlier one | `campaign.game.earlier_runs` |

`Campaign.close` accepts a fallen party because the campaign existed before the fall, and its history should say how it ended. A new campaign that's already over can't be played, so `from_game` refuses that party, as `Campaign.start` does.

### The checks, in order

The check stops at the first row that refuses the game and returns every rejection from that row.

| Step | Code | Parameters | What to do |
| --- | --- | --- | --- |
| 1 | `campaign.game.in_campaign` (new) | `campaign`, `run` | Close the game in the campaign that opened it. |
| 2 | `campaign.game.earlier_runs` (new) | `adventures`, the sorted keys of the adventures whose earlier games are missing | Start a campaign from the party alone, with `Campaign.start`. |
| 3 | The codes of `GameSession.check_hand_off(key)`: `session.hand_off.still_playing`, `reserved_id`, `key_in_use`, and `key_fixed` | As in `check_hand_off` | As in `check_hand_off`. |
| 4 | `campaign.party.can_carry_on` | `characters`, and `town` on a map | Send `CarryOn` with characters from one group and check again. |
| 4 | `session.start.party_fallen` | None | Start again with new characters. |
| 5 | `campaign.ruleset.trip_open` (new) | `field`, which is `"xp_award_timing"` | Keep the game's timing for now. Assign the new rules to `campaign.ruleset` after a run closes with no trip open. |
| 6 | `campaign.game.inconsistent` (new) | None | Load an unedited save of the game. |

Steps 1 and 2 come first because further play can't change them, so an application can hide the choice while the game is still in progress.

- **Step 1** refuses a game whose opening has a `campaign_id`.
- **Step 2** refuses a game whose opening has a `left_round` in its adventure state, which marks a return. It also refuses one whose states name an adventure other than the game's own as the owner of a town without a map, of a chart entry in any region, or of an entry in a lost party's notes. A campaign's history has to include a run for each of these adventures, and this game is the only run there is.
- **Step 4** returns `session.start.party_fallen` when `PartyState.fallen` isn't empty and `_carry_on_options` returns nothing, or when nobody in the party stands.
- **Step 6** refuses a game whose states contradict each other, for example one that left on the road with no open trip. Play doesn't produce such a game, but an edited save or code that assigns to the states can.

A game that began with a `PartyState` can still name other adventures in its item IDs, in `PartyState.needed`, and in `PartyState.away`. Step 2 accepts those, as `Campaign.start` does.

## Run 1

| Field | Value |
| --- | --- |
| `number` | 1 |
| `key` | The adventure's key in the campaign. |
| `opened_round` | `adventure_state.opened_round`. It's 0 for a new party and the clock of the `PartyState` for a party from an earlier game. |
| `opening_digest` | The digest of `session.opening`, computed as `Campaign.open` computes it. |
| `closed_round` | `party_state.clock.rounds` at the hand-off. |
| `outcome` | `"won"` for `victory`, `"left"` for `left`, and `"fallen"` for `game_over`, including after `CarryOn`. |

`Campaign.check_close` compares `opening_digest` with the game's opening while a run is open. Run 1 is closed, so osrlib never compares this digest. The referee's view shows it, and it lets an application match the run to the stored save. Replay reads the opening in the game's save and doesn't use the digest.

The opening isn't changed. It has no `campaign_id` or `run_number`, and if `key` renamed the adventure, it still has the old key.

A save from before osrlib 3.0 has no opening. Its digest is the SHA-256 of the JSON text `null`, so every such game has the same one.

## The adventure and the map

The campaign gets one entry:

| Field | Value |
| --- | --- |
| `key` | `key`, or the game's key. |
| `adventure` | `session.adventure`. On a map, it bundles the setting and placement, as a placed entry does. |
| `placement` | `session.adventure.placement`, or `None` without a map. |
| `state` | `adventure_state` from the hand-off. |

- **A new key renames the adventure everywhere.** `hand_off(key)` changes the town of a game without a map, the chart entries, the qualified item IDs, `needed`, and the towns of waiting characters. `key_in_use` refuses a key that any of them already uses.
- **The placement is fixed.** `place_adventure` refuses an adventure that has a run.
- **The adventure isn't validated again.** `GameSession.new` validated it at the start, and `close` doesn't repeat that either. If a later osrlib adds an authoring rule, `check_open` reports it for this adventure and the rest of the campaign stays playable.

After the call, `open` with the key returns to the adventure. A win there removes its key from `needed`, and the party can sell what the quest needed. Other adventures are added with `add_adventure` as usual.

The other fields of the campaign:

| Field | Value |
| --- | --- |
| `party_state`, `setting_state` | From the hand-off. |
| `setting` | `session.adventure.setting`, or `None`. |
| `ruleset` | `ruleset`, or `session.ruleset`. |
| `from_party_state` | See below. |

A game doesn't record whether it began with a `Party` or a `PartyState`. `from_party_state` is true if the hand-off shows something that a new party can't have:

- The adventure's `opened_round` is above 0.
- The party's `start_hour` isn't the adventure's.
- `needed` has a key other than the adventure's.
- A character in `away` waits in a town that `setting_state` doesn't have.

Otherwise it's false. Those four facts are what the history checks in `load_campaign` use the field for once a run has closed, so a false value can't make a valid campaign fail to load.

### Why the towns and the chart can stay

A campaign requires each chart entry, and each town without a map, to belong to an adventure in its run history. `Campaign.start` receives only a `PartyState`, which has no towns or chart, and returns a campaign with no adventures, so there's nothing to keep and nothing they could belong to. `from_game` receives the adventure and its run along with the towns and the chart, so the requirement is met.

## The ruleset

A replacement works like assigning `campaign.ruleset` between runs. The next run uses it, and run 1 keeps what it earned. The stored states don't limit it, apart from an open trip.

**While a trip is open, `xp_award_timing` can't change.** The trip records what the party had when it set out, and its award assumes one timing for the whole trip. With 500 gp of treasure on the road, a change from `on_return` to `immediate` pays no experience for it, and a change from `immediate` to `on_return` pays it twice. Only a party that left on the road has an open trip at hand-off.

## The same campaign as if it had opened the game

Take a party `P`, an adventure with its map and placement if it has them, a seed, a player-handle key, a ruleset, and a list of commands that ends the game.

1. **Campaign first:** call `Campaign.start(name, P, id=id, ruleset=ruleset, setting=setting)` and `add_adventure(adventure, key=key, placement=placement)`, open the game, send the commands, and close it.
2. **Game first:** call `GameSession.new(P, adventure, ...)` with the same seed, handle key, ruleset, and map, send the commands, and call `Campaign.from_game(name, game, id=id, key=key)`.

If step 2 accepts the game, `save_campaign` returns the same payload for both, except for these values:

| Field | When it differs | Why |
| --- | --- | --- |
| `runs[0].opening_digest` | Always | `Campaign.open` puts the campaign ID, run number, and key in the opening. |
| `from_party_state` | `P` is a `PartyState` at round 0 with the adventure's starting hour, nothing needed elsewhere, and nobody waiting in another town | `from_game` can't tell it from a new party. The value is false where `start` sets true. Nothing in the campaign behaves differently. |

The player views are the same. The referee views differ only in the digest. The next game from `open` with the same key and seed has the same save.

One start isn't comparable. If `P` is a `PartyState` that's already on the same map, `Campaign.open` moves it to the first adventure's home town, but `GameSession.new` starts it where it stopped. The party begins in a different place, so the same commands don't mean the same thing. `from_game` accepts the game and keeps where the party really went.

## Saves

- **The document is a schema 7 campaign** with the fields of 4.0.0, and `save_campaign`, `load_campaign`, and `Campaign.view` need no change. osrlib 4.0.0 can load it.
- **`check_from_game` runs the campaign's history checks,** the same ones as `load_campaign`, so an accepted game makes a campaign whose history loads.
- **Games saved by an earlier osrlib need no special case.** `from_game` keeps what `hand_off()` returns for them. A game that an earlier version saved in `victory` underground gets no experience for the treasure of that trip.

## What changes in the API

| Member | Change |
| --- | --- |
| `Campaign.from_game`, `Campaign.check_from_game` | New. |
| `campaign.game.in_campaign`, `campaign.game.earlier_runs`, `campaign.game.inconsistent`, `campaign.ruleset.trip_open` | New rejection codes. |
| `CampaignRun`, `CampaignRun.opening_digest`, `Campaign.from_party_state`, `Campaign.runs`, `Campaign.start` | The docstrings cover a run that began outside a campaign. |
| `StartRefused` | The docstring lists `from_game` and its check. |

There are no new events, commands, or view fields. `osrlib.messages` formats events and has no text for rejections, so it doesn't change.

### In the code

A private class method builds the campaign and raises `StartRefused`. `from_game` returns its result, and `check_from_game` returns the rejections, as `open` and `check_open` do with `_prepare`. The method runs the checks, calls `session.hand_off(key)`, constructs the `Campaign`, and calls `_check_history` on it. `_digest` accepts `None` for a missing opening.

### Guides

- `campaigns.md` gets a section on turning a finished game into a campaign, with a tested example that goes back to the first adventure. "Start from a hand-off" then covers only the party on its own. The table of refusals gets the new codes.
- `carrying-a-party.md` points to the new section where it tells readers to settle the trip before starting a campaign.
- `determinism-saves-replay.md` says that the opening of a game that became run 1 has no campaign ID.
- `CHANGELOG.md` gets one bullet under "Added".

## Tests

These go in `tests/test_campaign.py`. They use fixed seeds and the adventures already in the test fixtures.

- **The same document, without a map.** The party leaves a character in town, falls, and carries on. The campaign-first and game-first documents differ only in `opening_digest`, and the game had another key before `from_game` renamed it.
- **The same document, on a map.** The party leaves on the road while lost, with the seed that `test_losing_the_way.py` uses. The documents and player views match as above, and the next game starts on the same hex with the trip open.
- **A needed valuable.** The party leaves with a valuable that an incomplete quest needs. A sale in the second adventure gets `town.sell.still_needed`. After a win in the first, the sale is accepted.
- **A game that began with a `PartyState`.** `opened_round` is the party's clock, `from_party_state` is true, and the document loads.
- **Refusals.** One parametrized test has a case for each new code, for a party in progress, and for a fallen party with and without somebody in town. It checks that the save of the game is unchanged and that `from_game` raises the same rejections.
- **The ruleset.** A replacement is stored and used by the next run. A changed `xp_award_timing` is refused on the road and accepted in town.
- **A save with no opening.** `barrow_won_2.38.0.json` becomes a won campaign that loads.

## Work

One pull request contains the code, tests, docstrings, guides, and changelog bullet. The 4.1.0 release follows it.

## Related issues

- [#1078](https://github.com/mmacy/osrlib-python/issues/1078): a party whose fallen members were all left behind still counts as fallen, so `from_game` refuses it. `from_game` reads `PartyState.fallen`, so it follows whichever fix that issue gets.
- [#1082](https://github.com/mmacy/osrlib-python/issues/1082) asks for the characters who can carry on in the player view. `check_from_game` returns them for a game outside a campaign, but the view is still the right place for players to see them.

[#1079](https://github.com/mmacy/osrlib-python/issues/1079), [#1080](https://github.com/mmacy/osrlib-python/issues/1080), and [#1081](https://github.com/mmacy/osrlib-python/issues/1081) don't affect this design.

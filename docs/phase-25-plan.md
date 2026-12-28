# Phase 25 plan: a campaign from a finished game

In osrlib 4.1.0, `Campaign.from_game` turns a finished game that no campaign opened into a campaign. The party, its towns, its map, and the adventure all go into the campaign, and the game becomes run 1, already closed.

## The design in brief

- **One call and one check.** `Campaign.from_game(name, session, id=...)` returns a `Campaign`. `Campaign.check_from_game(session)` returns the reasons for a refusal. [One table](#which-games-it-accepts) lists every refusal in order.
- **The result matches a campaign that opened the game itself,** apart from [three listed values](#the-same-campaign-as-if-it-had-opened-the-game).
- **The result always loads.** `load_campaign` accepts the saved document of every campaign that `from_game` returns.
- **Two rules stay fixed.** A new ruleset can't change `xp_award_timing` or `deprivation_penalties`.
- **The game is unchanged.** Neither method changes the session, takes game time, draws from its random streams, or emits an event. To find out who can carry on after a fall, the check can roll healing and poison on copies.
- **Schema 7 stays.** The campaign document gets no new field, so this is a minor release.

```python
game.execute(LeaveAdventure())
if reasons := Campaign.check_from_game(game, key="mines"):
    print("This game can't become a campaign:", [reason.code for reason in reasons])
else:
    campaign = Campaign.from_game("The Salt Road", game, id="road-31", key="mines")
    game = campaign.open("mines", seed=18)  # Go back to the first adventure.
    documents = save_campaign(campaign), save_game(game)
    game.register_listener(Interpreter(game))
    game.execute(ResumeAdventure())
```

## Answers for bxapi

| Question | Answer |
| --- | --- |
| What are run 1's `opened_round` and `opening_digest`? | `opened_round` is the party's clock when the game opened: 0 for a new party, and the clock of the `PartyState` otherwise. `opening_digest` is the digest of `GameSession.opening` in both cases. See [Run 1](#run-1) for what the digest can and can't identify. |
| Does the call take a key? | Yes, `key` is optional and works as it does in `hand_off(key)`. Without it, the campaign uses the game's key. See [The adventure and the map](#the-adventure-and-the-map). |
| Which map does the campaign get? | The game's. The campaign's `setting` and the entry's `placement` are the ones the game was played with. A game with no map makes a campaign with no map, where each adventure has a town of its own. The call has no `setting` parameter. |
| Can it accept a party that left on the road? | Yes. The trip stays open, and the next run starts on the same hex. |
| What about a party that's still fallen? | It's refused, with `campaign.party.can_carry_on` if somebody in town can go on, and with `session.start.party_fallen` if nobody can. |
| Can a referee replace the ruleset? | Yes, with `ruleset`, except for `xp_award_timing` and `deprivation_penalties`. A replacement that changes either is refused with `campaign.ruleset.field_fixed`. See [The ruleset](#the-ruleset). |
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
- **Malformed arguments raise before any check runs,** whatever state the game is in. Both methods raise `TypeError` if `session` isn't a `GameSession` or `ruleset` is neither a `Ruleset` nor `None`, and `ValueError` for a malformed key or a ruleset that assigns companions to an absent referee. `from_game` also raises `ValueError` if the name or ID is empty or too long.
- **`from_game` raises `StartRefused`** with the rejections that `check_from_game` returns.
- **The states in the campaign are copies.** The campaign shares the session's frozen adventure. It also shares the frozen ruleset if you don't supply a replacement.

The game's opening still has no campaign ID, so a later `check_close` with this game returns `campaign.run.mismatch`. osrlib can't tell that a game has already become a campaign. An application that allows this once per game has to record it.

**Why not add a parameter to `start`?** `start` returns a campaign with no adventures or runs, and takes a `setting` that this call can't accept. One method with two results would need a rule for each combination of arguments.

## Which games it accepts

`from_game` looks only at the finished game. It doesn't matter whether a campaign could have started with the party that began it.

The check stops at the first step that refuses the game and returns every rejection from that step. Steps 1 and 2 validate the opening fields they read before they report an existing campaign or earlier games.

| Step | Refused if | Code | Parameters | What to do |
| --- | --- | --- | --- | --- |
| 1 | The opening has a non-null `campaign_id`, but `run_number` is missing or isn't a JSON integer from 1 through `MAX_CAMPAIGN_RUNS`. | `campaign.game.inconsistent` (new) | None | Recover an unedited save. |
| 1 | The opening identifies a campaign and a valid run. | `campaign.game.in_campaign` (new) | `campaign`, `run` | Close the game in the campaign that opened it. If that campaign no longer exists, settle any open trip and start a campaign from the game's `PartyState` with `Campaign.start`. |
| 2 | The opening's adventure state has a non-null `left_round` that isn't a nonnegative JSON integer. | `campaign.game.inconsistent` | None | Recover an unedited save. |
| 2 | The game continues [earlier games](#games-that-continue-earlier-ones). | `campaign.game.earlier_runs` (new) | `adventures`, the sorted keys of the adventures whose earlier games are missing | Go on with those adventures as separate games. To start a campaign from the party alone, end one of those games with no trip open and pass its `PartyState` to `Campaign.start`. |
| 3 | The game hasn't ended. Its mode isn't `victory`, `left`, or `game_over`. | `session.hand_off.still_playing` | `mode` | Play on, or send `LeaveAdventure` in town or on the road. |
| 3 | The adventure, from an older save, uses an ID in the reserved form `@<key>/<id>`. | `session.hand_off.reserved_id` | `id` | None. The game can't be handed off. |
| 3 | `key` isn't the game's, and the party, a town, or the chart already uses it for another adventure. | `session.hand_off.key_in_use` | `key` | Omit `key` or choose another. |
| 4 | `PartyState.fallen` isn't empty, and somebody in town can carry on. | `campaign.party.can_carry_on`, once for each town | `characters`, and `town` on a map | Send `CarryOn` with characters from one group and check again. |
| 4 | Nobody can carry on, and either `PartyState.fallen` isn't empty or nobody in the party stands. | `session.start.party_fallen` | None | Rescue someone who fell and check again, or start over with new characters. |
| 5 | `ruleset` changes a [fixed field](#the-ruleset). | `campaign.ruleset.field_fixed` (new) | `fields`, the sorted names of the fields that differ | Pass a ruleset that has the game's values for those fields. |
| 6 | The game is on a map that the installed osrlib's `validate_setting` rejects. | `session.start.setting_invalid` | None, as in `Campaign.check_open` | Run `validate_setting` for details. After settling any open trip, pass the corrected map and the party from `hand_off()` to `Campaign.start`. |
| 7 | The [opening, hand-off or campaign fails validation](#games-that-contradict-themselves). | `campaign.game.inconsistent` | None | Read the `StartRefused` message from `from_game`, which states the problem. If the save was edited, load an unedited one. |

Play can't change the answer to step 1 or 2, so an application can hide the choice while the game is still in progress.

`Campaign.close` accepts a fallen party because the campaign existed before the fall, and its history should say how it ended. A new campaign that's already over can't be played, so `from_game` refuses that party, as `Campaign.start` does.

### Parties that recovered from a fall

A `game_over` game passes step 4 once `PartyState.fallen` is empty and someone stands. `CarryOn` is the usual way to get there, but it isn't required. If the last standing character was turned to stone with `SetMemberCondition`, for example, `ClearMemberCondition` ends the fall and the mode stays `game_over`.

- **The outcome comes from the mode at the hand-off.** Run 1 of a `game_over` game is `"fallen"`, even though the party goes on. A party that fell after `left` or `victory` and carried on keeps `"left"` or `"won"`.
- **An open trip survives only in `left` on a wilderness hex.** In every other state, the hand-off closes a trip that's still open, without an award. A party that recovers without `CarryOn` can resume play with `PlaceParty` and settle the trip for its award first.

### Games that continue earlier ones

A campaign's history has to include a run for each adventure that owns a town without a map or an entry on the chart. This game is the only run there is, so step 2 refuses a game if either is true:

- The opening's adventure state records a departure round in `left_round`, which means the game began as a return to the adventure.
- Its states show an adventure other than its own as the owner of a town without a map, of a chart entry in any region, or of an entry in a lost party's notes.

A game that began with a `PartyState` alone usually passes, even if other adventures appear in the party's item IDs, in `PartyState.needed`, or in `PartyState.away`. The exception is a party that was still lost at its last hand-off, with no trip open. It brings its `Journey.notes` to the next game on the same map, and a note can have an entry for the earlier adventure.

### Games that contradict themselves

Step 7 checks that the starting session, the progress at hand-off and the saved campaign agree.

1. **Check the serialized opening.** The seed, `party_state.clock.rounds` and `adventure_state.opened_round` must be JSON integers. Booleans, strings and floats don't count as integers. Before comparing rulesets, require every field a save writes for the game's rules. For example, the serializer omits `winning_town` when it's `"home"` but always writes `xp_award_timing`.
2. **Rebuild the starting session.** Use the same helper as `replay_session`, without executing the command log. The seed, ruleset and key must match the game. The adventure's digest must match when the installed engine version recorded the opening. The helper loads the starting states through `load_game`, including its checks for missing fields, and verifies that the adventure state's key matches the opening's key. Promotion also requires the opening clock, the opening adventure's `opened_round` and the live adventure's `opened_round` to agree.
3. **Check the hand-off.** After `session.hand_off(key)`, use `_stranger_problems` as a return would. The quests and objectives must match the adventure, and the adventure must define every joined character and explored level.
4. **Save and reload the campaign.** Pass the result of `save_campaign` to `load_campaign` to check the saved values, history and states. Discard the loaded copy. Even an unedited game can exceed a save limit. For example, `GrantCoins` accepts amounts above the loader's limit of `10**1000` ([#1087](https://github.com/mmacy/osrlib-python/issues/1087)).

**A game with no opening gets a weaker check.** `GameSession.opening` is `None` in a save from before osrlib 3.0 and in a session made by calling the `GameSession` constructor. osrlib then can't tell whether a campaign opened the game, whether it began as a return, or whether somebody changed its seed, key, ruleset, adventure, or opening round. All the other checks still apply.

## Run 1

| Field | Value |
| --- | --- |
| `number` | 1 |
| `key` | The adventure's key in the campaign. |
| `opened_round` | `adventure_state.opened_round`. It's 0 for a new party and the clock of the `PartyState` for a party from an earlier game. |
| `opening_digest` | The digest of the original `session.opening`, excluding `listener_state`, as in `Campaign.open`. |
| `closed_round` | `party_state.clock.rounds` at the hand-off. |
| `outcome` | `"won"` for `victory`, `"left"` for `left`, and `"fallen"` for `game_over`. |

`Campaign.check_close` compares `opening_digest` with the game's opening while a run is open. Run 1 is closed, so osrlib never compares this digest. The referee's view shows it.

**Two games can have the same digest,** because it covers only the opening. Games that start alike have the same one, whatever happens in them. The opening doesn't include the player-handle key, so games that differ only in that key share a digest too. A game with no opening gets the SHA-256 of the JSON text `null`, so all such games have the same digest. An application that needs to find the source game has to store its own link to it.

The opening isn't changed. Its `campaign_id` and `run_number` are missing or `None`, and if `key` renamed the adventure, it still has the old key. Replay reads the opening in the game's save and doesn't use the digest.

## The adventure and the map

The campaign gets one entry:

| Field | Value |
| --- | --- |
| `key` | `key`, or the game's key. |
| `adventure` | `session.adventure`. On a map, it bundles the setting and placement, as a placed entry does. |
| `placement` | `session.adventure.placement`, or `None` without a map. |
| `state` | `adventure_state` from the hand-off. |

- **A new key renames the references that osrlib manages.** `hand_off(key)` changes the town of a game without a map, the chart entries, the qualified item IDs, `needed`, and the towns of waiting characters. It doesn't change `listener_state`, so a listener that stored the old key still has it.
- **The placement is fixed.** `place_adventure` refuses an adventure that has a run.
- **Step 6 repeats the map's authoring checks** because `load_campaign` runs `validate_setting`. Neither `load_campaign` nor `close` repeats the authoring checks that `GameSession.new` made on the adventure and its placement. If only a new adventure authoring rule would prevent play, the game still becomes a campaign, `check_open` reports the problem for this adventure, and the rest of the campaign stays playable.

After the call, `open` with the key returns to the adventure. Other adventures are added with `add_adventure` as usual.

The other fields of the campaign:

| Field | Value |
| --- | --- |
| `party_state`, `setting_state` | From the hand-off. |
| `setting` | `session.adventure.setting`, or `None`. |
| `ruleset` | `ruleset`, or `session.ruleset`. |
| `from_party_state` | [What the history checks need](#from_party_state). |

### Items the adventure still needs

If the party didn't win, the adventure can still depend on what the party found there, such as a door key or a valuable that a quest asks for. The hand-off lists those items and valuables in `party_state.needed`, under the adventure's key. The rule that protects them changes as the campaign goes on:

1. **In another adventure,** the entry in `needed` protects them. The sale of a listed valuable is refused with `town.sell.still_needed`.
2. **When the party returns,** opening the adventure removes its key from the game's `needed`. The adventure in play then protects what it still depends on.
3. **After a win,** the hand-off adds nothing back to `needed`, so the party can sell the valuables in other adventures. If it returns to the adventure it won, a quest that's still unfinished there protects them again. After leaving without a win, the hand-off lists them again.

### `from_party_state`

A game doesn't record whether it began with a `Party` or a `PartyState`. In a campaign from `from_game`, the field therefore says what the history checks in `load_campaign` have to allow, not how the game began. It's true if the hand-off shows something that a party with no earlier game can't have:

- The adventure's `opened_round` is above 0.
- The party's `start_hour` isn't the adventure's.
- `needed` has a key other than the adventure's.
- A character in `away` waits in a town that `setting_state` doesn't have.

Otherwise it's false. The history checks refuse the first three in any campaign where the field is false, and the fourth in a campaign on a map. Once a run has closed, they use the field for nothing else.

### Why the towns and the chart can stay

A campaign requires each chart entry, and each town without a map, to belong to an adventure in its run history. `Campaign.start` receives only a `PartyState`, which has no towns or chart. It returns a campaign with no adventures, so a town or chart entry would have no run to belong to. `from_game` receives the adventure and its run along with the towns and the chart, so the requirement is met.

## The ruleset

`from_game` refuses a `ruleset` whose value for either of these fields differs from the game's:

| Fixed field | What the stored states record under it | What a change would do |
| --- | --- | --- |
| `xp_award_timing` | An open trip records what the party had when it set out. A pile on a hex or in a dungeon records what the party dropped there and how much of it the party had brought. Later awards use both. | A change from `on_return` to `immediate` pays no experience for treasure found on a trip that's still open, or for found treasure that the party dropped and comes back for after settling the trip. The opposite change pays for it twice. |
| `deprivation_penalties` | A character who goes hungry or thirsty with the penalties on gets an effect with -1 to attack rolls. The effect stays with the character. | With the penalties off, eating and drinking no longer release the effect, so the -1 stays. A character who is left in town for a day still loses it. |

osrlib has no way to convert either record to the other setting. The refusal applies to every game, whether or not its states have such a record, so the answer depends only on the two rulesets.

Every other field can change. The next run uses the new rules, and run 1 keeps what it earned. With `winning_town="any"`, a party that has completed the concluding quest and stopped in a town other than the home town wins as soon as it resumes the adventure.

**Assigning `campaign.ruleset` afterwards isn't checked.** osrlib 4.0.0 lets you assign any ruleset between runs, and `from_game` doesn't change that. Both problems in the table can happen that way in every campaign ([#1084](https://github.com/mmacy/osrlib-python/issues/1084) and [#1085](https://github.com/mmacy/osrlib-python/issues/1085)). Until those issues are fixed, give both fields their current values in any ruleset you assign.

## The same campaign as if it had opened the game

Take a party `P`, an adventure with its map and placement if it has them, a seed, a player-handle key, a ruleset, and a list of commands that ends the game.

1. **Campaign first:** call `Campaign.start(name, P, id=id, ruleset=ruleset, setting=setting)` and `add_adventure(adventure, key=key, placement=placement)`, open the game, send the commands, and close it.
2. **Game first:** call `GameSession.new(P, adventure, ...)` with the same seed, handle key, ruleset, and map, send the commands, and call `Campaign.from_game(name, game, id=id, key=key)`.

The listeners have to send the same commands and store the same data in both games. A listener that reads `session.opening` or the adventure's key might not: only the campaign's game has a campaign ID and run number, and the keys differ if `from_game` renames the adventure. The comparison covers the references that osrlib manages, and listener data isn't one of them.

If every step of both sequences succeeds, `save_campaign` returns the same payload for both, except for these values:

| Value | When it differs | Why |
| --- | --- | --- |
| `runs[0].opening_digest` | Always | `Campaign.open` puts the campaign ID, run number, and key in the opening. |
| `from_party_state` | `P` is a `PartyState`, and the hand-off shows [none of the four signs](#from_party_state) of an earlier game. For example, `P` is at round 0, and the one character who waited in another town has rejoined. | The value is false where `start` sets true. Nothing in the campaign behaves differently. |
| `party_state.journey.check` | `P` is a `PartyState` whose `journey.check` isn't `None`, and the game is on another map. The day's encounter check can be still to come, made, or lapsed. | `GameSession.new` keeps the field and `Campaign.start` drops it ([#1086](https://github.com/mmacy/osrlib-python/issues/1086)). Once the party marches or rests outdoors, the two games can roll different encounters, and nothing after that is comparable. |

When only the digest differs, the player views are the same and the referee views differ only in the digest. The next game from `open` with the same key, seed, and player-handle key then has the same save.

Two cases are outside this comparison:

- **`P` is a `PartyState` that's already on the same map.** `Campaign.open` moves it to the first adventure's home town, but `GameSession.new` starts it where it stopped. The same commands then have different results in the two games. `from_game` accepts the game and keeps where the party really went.
- **A step fails in one sequence only.** `from_game` can accept a game that no campaign could have opened the same way:
  - `Campaign.start` refuses a party of statues. `GameSession.new` accepts it, a standing character can join, and the party can leave.
  - `add_adventure` refuses the key `old` while a character in `P` waits in the town of an earlier adventure called `old`. A game can start under another key, the character can rejoin, and `from_game` then accepts `key="old"`.

## Saves

- **The document is a schema 7 campaign** with the fields of 4.0.0, and `save_campaign`, `load_campaign`, and `Campaign.view` need no change. osrlib 4.0.0 can load it.
- **Games saved by an earlier osrlib need no special case.** `from_game` keeps what `hand_off()` returns for them. A game that an earlier version saved in `victory` underground gets no experience for the treasure of that trip.

## What changes in the API

| Member | Change |
| --- | --- |
| `Campaign.from_game`, `Campaign.check_from_game` | New. |
| `campaign.game.in_campaign`, `campaign.game.earlier_runs`, `campaign.game.inconsistent`, `campaign.ruleset.field_fixed` | New rejection codes. |
| `CampaignRun`, `CampaignRun.opening_digest`, `Campaign.runs`, `Campaign.start` | The docstrings cover a run that began outside a campaign. |
| `Campaign.from_party_state` | The docstring says what the field means after `from_game`. |
| `Campaign.ruleset` | The docstring says that osrlib doesn't convert stored experience and deprivation records when you assign new rules. |
| `StartRefused` | The docstring lists `from_game` and its check. |

There are no new events, commands, or view fields. `osrlib.messages` formats events and has no text for rejections, so it doesn't change.

### In the code

A private class method checks the arguments, runs the seven steps, and returns the campaign or raises `StartRefused`. `from_game` returns its result, and `check_from_game` returns the rejections, as `open` and `check_open` do with `_prepare`. `check_from_game` passes a valid placeholder name and ID.

- **Step 3** calls `session.check_hand_off(key)`. Its fourth code, `session.hand_off.key_fixed`, applies only to a return, which step 2 has already refused.
- **Step 4** calls `_carry_on_options` if `PartyState.fallen` isn't empty, because `CarryOn` works only then, and returns what it finds. If nobody can carry on, it refuses a party with members in `fallen` or for which `_anyone_standing` is false.
- **Every step that reads the opening** reports `KeyError`, `TypeError`, `AttributeError` and validation errors as `campaign.game.inconsistent`. Include the error text in the `StartRefused` message. The extra checks apply only to promotion. `load_game`, `replay_session`, `Campaign.close` and `load_campaign` retain their existing behavior.
- **`_digest`** accepts `None` for a missing opening.

**Why not call the loader's checks directly?** `_check_campaign_states` works on states that were parsed from a document. It refuses a state with fields that nobody has set, which every new game has. It also relies on `load_campaign` to have validated each value. A save and a load cover both, and for an adventure of 480 KB they take about 0.1 seconds.

### Reference and guides

- `tools/docs/rejection_codes.json` gets a description of each new code. The description of `campaign.party.can_carry_on` covers `from_game` as well as closing a run.
- `campaigns.md` gets a section on turning a finished game into a campaign, with a tested example that goes back to the first adventure. "Start from a hand-off" then covers only the party on its own. The table of refusals gets the new codes. The paragraph on assigning a new ruleset says to leave the two fixed fields as they are.
- `carrying-a-party.md` points to the new section where it tells readers to settle the trip before starting a campaign.
- `determinism-saves-replay.md` says that the opening of a game that became run 1 has no campaign ID.
- `CHANGELOG.md` gets one bullet under "Added".

## Tests

These go in `tests/test_campaign.py`. They use fixed seeds and the adventures already in the test fixtures.

- **The same document, without a map.** The party leaves a character in town, falls, and carries on. The campaign-first and game-first documents differ only in `opening_digest`, and the game had another key before `from_game` renamed it.
- **The same document, on a map.** The party leaves on the road while lost, with the seed that `test_losing_the_way.py` uses. The documents and player views match as above, and the next game starts on the same hex with the trip open.
- **A party that changed maps.** A `PartyState` whose `journey.check` has already been made starts on a second map and leaves at once. The two documents differ only in `opening_digest` and `journey.check`, and the game-first document loads.
- **A needed valuable.** The party leaves with a valuable that an incomplete quest needs. A sale in the second adventure gets `town.sell.still_needed`. After a win in the first, the second accepts the sale.
- **A game that began with a `PartyState`.** Check each [sign of earlier play](#from_party_state) in isolation, plus a party with none of them.
- **A recovered party.** The last character turns to stone on the road and is cured without `CarryOn`. The run is `"fallen"`, the trip is closed without an award, the campaign isn't over, and the next game opens. If the cured party is placed on a hex and leaves, the outcome is `"left"` and the trip stays open. Check both a departure and a victory followed by a fall and `CarryOn`.
- **Refusals.** Check both methods against the ordered table, including an invalid run number, an invalid departure round, a replacement key already in use and a party of statues with no fallen records. Check the rejections and the unchanged game save.
- **Inconsistent states.** Test missing fields in each opening block, an empty clock, coerced integers, conflicting keys, each round comparison and starting states that fail replay validation. Test mismatched quests and explored levels at hand-off and a live flag round without its flag.
- **Openings that pass.** An opening whose `campaign_id` and `run_number` are both `None` is accepted, and so is one from another osrlib version whose adventure digest differs. Check the exact digest after renaming and verify that a rejected command in the log doesn't prevent promotion.
- **A map that fails validation.** A saved game from another osrlib version has a town with healing prices and no temple. Check both methods against step 6 and verify that `Campaign.start` raises `ContentValidationError` with that map.
- **An adventure that breaks an authoring rule.** A saved game from another osrlib version has a trigger for a hex that isn't on the map. It becomes a campaign that loads, `check_open` refuses that adventure, and a second adventure opens.
- **Arguments first.** A malformed key raises `ValueError` for a game that's still in progress.
- **The ruleset.** `campaign.ruleset.field_fixed` lists both fields when both differ, for a party in town with no trip open. A replacement that changes only other fields is stored and used by the next run. Also test a non-default session ruleset without a replacement.
- **A save with no opening.** `barrow_won_2.38.0.json` becomes a won campaign that loads.

## Work

One pull request contains the code, tests, docstrings, guides, and changelog bullet. The 4.1.0 release follows it.

## Related issues

Four defects in osrlib 4.0.0 affect campaigns with or without `from_game`. This phase doesn't fix them:

- [#1084](https://github.com/mmacy/osrlib-python/issues/1084): assigning a ruleset with a different `xp_award_timing` between runs pays treasure experience twice or never. `from_game` refuses the change.
- [#1085](https://github.com/mmacy/osrlib-python/issues/1085): turning off `deprivation_penalties` between runs leaves the attack penalty on characters after they've eaten. `from_game` refuses the change.
- [#1086](https://github.com/mmacy/osrlib-python/issues/1086): `Campaign.start` drops the `Journey.check` of a party from an earlier game. A fix removes `party_state.journey.check` from the list of values that can differ.
- [#1087](https://github.com/mmacy/osrlib-python/issues/1087): `GrantCoins` accepts an amount above the loader's limit of `10**1000`. `from_game` refuses the game.

Two open requests are related:

- [#1078](https://github.com/mmacy/osrlib-python/issues/1078): a party whose fallen members were all left behind still counts as fallen, so `from_game` refuses it. `from_game` reads `PartyState.fallen`, so it follows whichever fix that issue gets.
- [#1082](https://github.com/mmacy/osrlib-python/issues/1082) asks for the characters who can carry on in the player view. `check_from_game` returns them for a game outside a campaign, but the view is still the right place for players to see them.

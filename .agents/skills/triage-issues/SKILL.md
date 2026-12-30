---
name: triage-issues
description: Triages osrlib's GitHub issues with the maintainer. Ranks open bugs and enhancements by what players and referees are likely to hit, recommends which to accept, schedule, or close as wontfix, and records rulings. Use when asked to triage or prune the backlog, prioritize issues, choose issues for a sprint, or decide whether an issue from a client such as bxvtt belongs in osrlib.
---

# Triage issues

Recommend, then wait. Label, close, or edit an issue only after the maintainer agrees to that change.

## Labels

- `accepted`: the maintainer approved the work.
- `gameplay-priority`: in the current sprint. Add it to an issue that also has `accepted`.
- `wontfix`: declined. Close the issue as not planned, with the reason.
- `question`: needs a ruling. Remove it once the ruling is recorded.

An open issue with neither `accepted` nor a maintainer's comment is undecided.

## Recommend

1. List the whole backlog with `gh issue list --limit 500 --json number,title,labels`. The default limit is 30.
2. Read the body and comments of every issue you recommend something for. Titles mislead about severity.
3. Check `docs/adaptations.md` before calling behavior a bug. It may be a deliberate ruling.
4. Rank by how likely a normal table is to hit the issue, then by severity. Say whether you relied on the issue's text, read the code, or reproduced it.
5. Group issues that share a reason, call out the close calls, and keep each round small enough to answer in one reply.

If an issue says a decision came from an audit by AI agents, tell the maintainer. Don't present it as the maintainer's own decision.

### Close as `wontfix`

- It needs a hand-edited save, clashing IDs, or numbers that no real game reaches.
- It needs a rare combination of events and barely affects play.
- The behavior is intended.
- The fix costs more than it's worth, such as a new save schema to make files smaller.

Keep an issue open if a normal table could lose progress, get stuck, or be told something false.

### Issues from clients

Accept an issue only if it makes sense for any program that uses osrlib, with or without that client.

- **Accept** wrong engine behavior, and missing facts or rules that a client would otherwise have to guess or copy. The player view alone must tell a client what the players know, including after loading a save made during a battle.
- **Decline** presentation, convenience, and anything a client can work out from what osrlib already returns.

## Settle a ruling

Quote `srd/` first, then check the shelf of holding. Read the code to see what osrlib does today. Tell the maintainer which parts come from the SRD and which would be osrlib's own ruling. Don't put wording from printed books in an issue.

Record the ruling in one comment, and edit that comment if the ruling changes:

```markdown
**Decision (maintainer), YYYY-MM-DD.** The complete rule, including what doesn't change.

**For the register:** the entry in `docs/adaptations.md` that has to change, and how.
```

## Apply what was agreed

- Close with `gh issue close N --reason "not planned" --comment "..."` and add `wontfix`. Give the reason in one or two sentences that make sense to someone who wasn't in the discussion.
- Before closing an issue that's partly worth keeping, move that part to an open issue. For duplicates, keep the more detailed one and link to it.
- If the maintainer drops part of an issue, remove that part from its body.
- Read each issue back to confirm its state, labels, and comment, then report the totals.

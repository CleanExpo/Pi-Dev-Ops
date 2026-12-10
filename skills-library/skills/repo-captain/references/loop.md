# Captain loop: details

The steps are in `SKILL.md`. This file holds the detail that a captain reads once per run.

## Buckets for step 1

| Bucket | Means | Next |
|---|---|---|
| build | a card with no branch or PR yet | shipyard `build-spec` or `finish-branch` item |
| finish | a PR or branch without a published receipt on its head | shipyard `finish-pr` item |
| CI recovery | the head has a red or never-started GitHub job | `crew-ci-recovery`; a job GitHub never started (runner, billing) is kind 2 and an exception |
| threads | green and receipted, but open review threads | bot-thread cleanup |
| ready | green on the exact head, receipt published, zero open threads | the digest's READY list |
| waiting on Phill | needs a merge, a production step, a key, a spend or a Tier 1 ruling | ledger row (kind 3) and an exception |

A card already In Progress under another agent's claim is not the captain's. Leave it and say
so in the digest (pr-release-gate, Linear tracking).

## Tiering

The captain picks the tier from the diff, as `~/.claude/CLAUDE.md` defines it. Any file in a
Tier 1 area makes the whole PR Tier 1: the full review path applies, and the lead rules. Tier 2
gets one independent review round with the founder's Tier 2 brief line. Never lower a tier.

## Worktrees

Each item gets its own worktree at `/Volumes/Mini Mini 2T Storage/worktrees/<Repo>/<branch>`
(estate rules, `/Volumes/Mini Mini 2T Storage/CLAUDE.md`), off fresh `origin/<base>`. Never
build in the canonical checkout. A shell left in a worktree with no Done contract is refused
every Bash call, so `cd` back out when an item ends.

The captain removes only what it created: a review worktree after its receipt is issued
(pr-release-gate step 6 says that is safe), then its own background jobs. Close the card with
evidence before removing a worktree. Everything else goes in LEFTOVERS.

## Time limits

Every long run (suite, CI wait, review) gets a hard limit of about twice its last measured run
time. A run that hits the limit is a failure to diagnose and log, not something to wait on.
Use `scripts/ci_wait.py` from pr-release-gate for CI, never a hand-made poll loop.

## Card states

In Progress with a claim comment when work starts; In Review with the PR link and evidence when
the receipt is published. Done is set after Phill merges, with the merge SHA.

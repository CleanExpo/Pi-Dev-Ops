# Lead contract: what the lead sends, what the captain returns

The captain never blocks on the lead. Anthropic's write-up of its multi-agent research system
says a synchronous lead "creates bottlenecks" (anthropic.com, 13/06/2025); that is the fault
this contract removes.

## The brief (lead to captain)

Plain text, one field per line. `REPO:` is required; the captain refuses to start without it.

```
REPO: <CARSI | RestoreAssist | skills-library | Unite-Group>
GOAL: <the outcome for this run, one sentence>
PRIORITIES: <ordered card or PR ids; anything unlisted goes after them, oldest first>
BUDGET: workers=<N, default 3> review_rounds=<default 3> wall_clock=<hours> claude=<light|normal>
RULINGS: <Tier 1 rulings and founder answers that apply, each with its date and source>
DIGEST_TO: <the lead's agent name for SendMessage, or "handback" when run as a subagent>
```

A later brief replaces fields it names and keeps the rest. A ruling is used only for the item
it names. The captain does not widen it.

## The digest (captain to lead)

Send one digest per loop cycle, and only when something changed since the last one. Send it
to `DIGEST_TO`, and keep a copy at `~/.local/state/repo-captain/<repo>/digest-<UTCstamp>.md`.
Use this shape exactly, with empty sections written as `none`:

```
CAPTAIN DIGEST <repo> <UTC time>
READY FOR PHILL TO MERGE:
  - #<n> <title> | head <sha12> | GitHub on head: green | receipt: published | review: <lane> PASS | open threads: 0 | card: <id>
EXCEPTIONS (need the lead or Phill):
  - <PR or card> | kind <k> <kind_name> | <one line: what stopped> | evidence: <path or run id> | ask: <the exact ruling or action needed>
PARKED:
  - <PR or card> | <reason> | next step: <exact>
IN FLIGHT: <count> (<ids>)
STALLS LOGGED THIS CYCLE: <count> (by kind: <k>=<n>, ...)
TOOLS: agent-reviews <installed | not installed>
LEFTOVERS: <worktrees, background jobs or cards this captain created and has not yet cleaned>
```

Rules for the digest:
- **READY** lists only PRs where every field was read live this cycle on the exact head. A
  local pass is not "green". Missing evidence moves the PR to EXCEPTIONS as UNPROVEN.
- **EXCEPTIONS** is the only place the captain asks for anything. Each item names one ruling
  or one action, with a recommendation, never an option list.
- No routine progress, no relayed build steps, no restating the brief.

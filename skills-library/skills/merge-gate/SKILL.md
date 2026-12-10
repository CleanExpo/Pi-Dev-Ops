---
name: merge-gate
description: Use before opening any PR, pushing to a shared branch, or merging in this estate — where automation force-readies draft PRs and squash-merges them on green within minutes, so opening a PR is authorising its merge. Fires when about to run gh pr create / gh pr ready / gh pr merge, or push to a deploy-on-push branch.
allowed-tools: Read, Grep, Glob, Bash
---

# merge-gate — opening a PR here *is* merging it

The estate runs an autonomous **auto-merge** (an automation acting as the `CleanExpo`
account) that **force-readies draft PRs and squash-merges them on green, within minutes of
open**. `--draft` does **not** hold it; the "explicit merge authority" gate does **not** stop
it. So the only control point you actually own is **before the PR opens**. This skill moves the
full quality bar to that point and turns a hazard into a safe fast-ship — *when* the standard is
met first.

Verified 2026-07-10: draft PRs #545 and #546 were both flipped to ready by `CleanExpo` and
merged on green; #545 (spec-only) merged in the gap **between** opening the draft and pushing the
code, shipping a half-PR and stranding the implementation. Full worked example + the exact
detection/recovery commands are in [`references/playbook.md`](references/playbook.md) — read it
before you diagnose a premature or truncated merge.

## The Iron Law

```
NO PR OPENS UNTIL THE BRANCH IS COMPLETE AND GREEN.
```

Treat every `gh pr create` as `gh pr merge`. If the branch is not the whole, verified change at
the moment you open it, assume it ships exactly as-is.

## Enforce LEFT — the pre-open gate (MANDATORY)

Make a todo per item. **Every one must be true before `gh pr create`** (or before any push to a
deploy-on-push branch):

1. **Whole** — every commit of the change is pushed; nothing staged, stashed, or uncommitted
   belongs in it. `git status` clean, `git stash list` empty (see [[hermes-agent-autogit-hazard]]),
   `git log origin/<branch>` shows the *complete* change. *Never open, then push more.*
2. **Green on the exact pushed tip** — the repo's definition-of-done gates pass locally on the
   commit you are about to open: type-check, lint, tests, build, **and every project guard**
   (CARSI: `check:iicrc-terminology`, `check:designations`, `check:cec`). Paste real output; a
   subagent's "green" is unconfirmed until you re-ran it.
3. **Dark-by-default** — any behaviour change ships behind a flag defaulting **off**; DDL /
   destructive / prod-affecting changes are founder-gated or excluded. The test: *if this
   auto-merges in 90 seconds, is it harmless?* If not, it is not ready to open.
4. **Atomic** — spec + implementation land together unless a spec-only merge is intended.
   Do not open a branch that a mid-push merge could truncate.
5. **Standards clean** — brand/licence rules hold ([[no-coach8-in-branding]], AU-English,
   [[carsi-designations-not-iicrc]], [[carsi-cec-requires-iicrc-approval]]); no secrets; no
   unrelated files.
6. **Authority reconciled** — because open ≈ merge, settle merge authority *before* opening.
   If the auto-merge will fire regardless, tell the founder plainly and rely on #3 (flag-off) as
   the safety net — never on the draft flag or the authority gate holding.

**Completion criterion:** all six true, output pasted → push the final tip → `gh pr create`.
Any one false → do not open; fix first.

## After the merge — never trust it

The merge is not the finish line; verification is. Confirm on `origin/main` that the **full
intended tree** landed (not a truncated subset — #545's failure mode), the flag default is still
**off**, and you know which deploy the merge triggered (CARSI `main = prod` on DO deploy-on-push).
Commands in [`references/playbook.md`](references/playbook.md).

## When it goes wrong

Premature or truncated merge, stranded implementation, orphaned autostash → the recovery recipe
(fresh branch off the moved `origin/main`, `git checkout <old-branch> -- <files>`, new PR;
GitHub diffs trees so an already-squashed prefix shows no dup) is in
[`references/playbook.md`](references/playbook.md). To stop the automation for sustained work,
see the pause options there.

## A push is a merge (observed 03/11/2026)

Unite-Group, 03/11/2026: branch `fix/uni-3177-port-env` was pushed at 08:25 UTC with no PR. At
08:27 the CleanExpo account opened #1355 itself, using the blank PR template and a title built
from the branch name. It merged on green at 08:38. The pushing agent's own `gh pr create` came
after the merge and was refused (the branch was already merged). The job that opens the PR was
not identified: no PR-creating entry in the Mini's crontab or LaunchAgents, or the MacBook's
crontab (UNVERIFIED, card UG-AUTO-PR-ON-PUSH).
- Treat `git push` of any branch as `gh pr merge`. The whole pre-open gate above applies
  BEFORE THE PUSH, not before the PR. Here the gated commit was already complete, so nothing
  incomplete merged. That was luck of sequencing, not a control.
- Write the PR title and body before pushing. Edit them onto the auto-opened PR straight away
  (or record them on the Linear card), because a blank template is otherwise the permanent
  record.

## A blocker must block (added 03/11/2026)

PR 1335 (Unite-Group) merged with a known runtime defect. The reviewer found it and wrote the fix,
but posted the blocker as a plain comment and kept the fix commit local. A plain comment blocks nothing.
- A reviewer who finds a blocker leaves an **unresolved review thread** (a line or file comment). Since
  03/11, main on all five repos requires conversations to be resolved, so an open thread holds the merge.
  A REQUEST_CHANGES review does NOT work here: most PRs are authored by the CleanExpo account, GitHub
  refuses a changes-requested review from the PR's own author, and stale reviews are dismissed on push
  (checked on Unite-Group PR 1332, 03/11).
- The pr-release-gate hook blocks `gh api` writes under `pulls/`, including hold threads. An agent
  that cannot open the thread records the hold on the Linear card and on the board, and the PR's
  owner opens the thread. A PR with green checks and no open thread is one conflict fix away from
  auto-merge.
- A fix written for an open PR is pushed to that PR's branch before the reviewer stops. If it can't be
  pushed, leave the PR held, never green.
- Before merging, read the PR's latest comments and its unresolved threads, not just the checks.
- Since 03/11, main on Unite-Group, CARSI, RestoreAssist, Synthex and Pi-Dev-Ops enforces this on admins:
  PRs are required, stale approvals are dismissed on push, and the real CI jobs are required checks
  (Linear UNI-3199). A direct push to main is refused.

## Reading PR checks and conflicts (from pr-merge-ci-gate)

- Read which checks are **Required** from branch protection before deciding anything.
  A failing Vercel preview is ignorable only when it is not required, the same project
  builds green on `main`, and the failure names no file you changed. `pr-release-gate`'s
  all-green rule still governs `gh pr ready`. Never `--admin` past a required check.
- Conflict on a file both sides changed: default to `main`'s version (`--theirs`) for
  infrastructure files (`package.json`, lockfiles, `prisma/schema.prisma`, config); keep
  the branch's version (`--ours`) only for feature files `main` never touched.

## Branch discipline for gated PRs (from release-path)

Paid for by Synthex PR #820/#821. Full incident record: `skills/deprecated/release-path/SKILL.md`.

- **Merge Map before the first commit:** branch protection (required checks, reviews,
  `required_conversation_resolution`), bot reviewers, push-hook receipt binding, automation,
  environment, and every identity that can push to the branch. An unidentified writer or a
  founder-only credential is a day-one stop.
- **One defect per commit**, independent review between commits in a fix loop.
- **Review the branch, not the commit:** merge-base..HEAD review every 3–5 commits or daily.
- **Bot threads are merge locks:** verify each claim against source, fix real ones, reply
  with evidence and resolve false positives. Never resolve unverified or mass-resolve.
- **Close the class:** enumerate the twins (public/private, input/output, other media path,
  legacy route, cron copy, submit/webhook) and list every call site. One decider per judgement.
- **The fix is guilty until proven safer than the bug:** legitimate-input, blast-radius,
  mechanism-survives-context and failure-direction checks. A control may fail closed; it
  must never get looser when someone reaches for the brake.
- **Money paths:** price the request you actually send, reserve before dispatch, and only a
  proven non-dispatch charges zero.
- **Distrust the harness first:** recreate a persistent sandbox before debugging a red.
- **Stop:** the same defect class after two patch rounds means propose the structural fix;
  a findings curve that is not decaying goes back to the founder.
- **Head drift voids evidence:** a PASS and receipt bind to one SHA; never re-issue against
  a stale head.

## Connection

- **nexus** — this skill is the ship-safety clause of nexus **G7 (Deliver)**: any run step that
  opens a PR, pushes to a shared/deploy branch, or merges passes merge-gate first.
- **Hands off, does not duplicate** — the *idea→ship lifecycle* stays with `ship-chain` /
  `ship-it` / `ship-release`; the *definition-of-done gate run* stays with `session-handoff`.
  merge-gate owns only the **git-merge boundary** and the auto-merge threat around it.
- **Memory** — [[hermes-agent-autogit-hazard]] (the automation's full behaviour),
  [[agent-pr-merge-needs-explicit-authority]], [[merge-race-fixforward-window]],
  [[stacked-pr-train-merge-order-hazard]], [[carsi-preserve-sha-use-tag]].

## Field lessons (moved from local memories, UNI-3365)

- Helpers never push and never open PRs; they return a bundle and a report. The lead opens a PR only when it is whole, green on every local gate, independently reviewed to PASS and needs nothing outside the code, with at most 2 open per repo and a real title and a plain-English body that says what is still not done (founder, 26/10/2026, after half-ready PRs reached him). Run at most 2 helpers in parallel and finish them before starting new ones.

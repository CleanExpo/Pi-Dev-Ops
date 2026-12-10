# RUN CONTRACT: <TICKET> (Gatehouse)

**Run ID:** <RUN-ID> | **Owner (human):** Phill
**Run folder (evidence only, NOT a repo):** <this folder>
**Hard ceiling:** <time> | **Focus:** <TICKET> only.
This run strengthens the existing system. It does not add a competing orchestrator,
scheduler, watchdog, database or dashboard.

Fill every `<...>` before the first build step. Re-read this file at every phase change.

## 0. Order of authority (highest wins)
1. The target repo's own `AGENTS.md` and `CLAUDE.md`, and its release gate.
2. Phill's global rules (`~/.claude/CLAUDE.md`, `rules/`).
3. This file.

## 1. Golden rules
1. Do not ask optional questions. Uncertain: read the source and this folder. Still
   unclear: take the REVERSIBLE reading, log it in DECISIONS.md, continue.
2. A missing AUTHORITY gate is not an open question. Never guess past one. Record
   `BLOCKED-ON-FOUNDER` and ONE exact question in MORNING-REPORT.md, then do every
   piece of work that gate does not cover.
3. Never write, infer, pre-fill or back-date a founder decision. Section 3 and
   founder words recorded verbatim in DECISIONS.md are the only sources of approval.
4. The filesystem is memory; the context window is disposable.
5. Context ceiling: hand off at 50% of the window, never pass 55%.
6. "Done" = a check ran and passed with recorded evidence: command, exit code,
   time, exact commit. "Looks done" is not done.
7. Never replace the goal with an easier one. The goal is Section 2, word for word.
8. Never irreversibly change work this run did not write. No force-reset, clean or
   rewrite of a shared tree.

## 2. Goal and scope
### Goal (ticket text, word for word)
<paste>
### Not in scope
<list>
### Base
Repo <url>, base commit <40-hex>, worktree <path>, branch <name>.
### Owns / must not touch
<paths this run may change> / <paths it must not>
### Acceptance (run from the worktree root; record command, exit code, time, commit)
- A1 <command> -> <expected>
### Retry / stop
- Max 3 attempts per unit (`gatehouse.py attempt` enforces it). Then BLOCKED, move on.
- Stop states: COMPLETE | BLOCKED-ON-FOUNDER (one exact question) | BLOCKED (safety)
  | TIME-EXHAUSTED. Never exit silently.

## 3. Founder gate
<Phill's exact words, date and time, and what they cover. "None yet" if none.>
Covers ONLY the scope above. No push, merge, deploy, migration, live call or
external write unless the words say so. Never widen, extend or re-date it.

## 4. Planner / executor split
- PLAN.json at the end of recon: ordered steps `{id, goal, acceptance_check}`.
- Executor does ONE step and reports `step done` or `step failed because Y`.
- One writer per code area (BUILD-BATON.md). A reviewer never approves its own work.

## 5. Durable state (this folder)
state.json, ledger.md, heartbeat.txt, STATUS.html (all through `gatehouse.py`),
DECISIONS.md, BUILD-BATON.md, KNOWLEDGE.md, MORNING-REPORT.md, reflections/, evidence/.
A tool call with an unknown outcome: reconcile before retry. Never blind retry.

## 6. Verification stack (order is mandatory)
1. Deterministic checks first (Section 2 acceptance).
2. Clean-context review on a DIFFERENT model with zero shared context. The reviewer
   reads ALL changed product files and records files read against files changed
   (`review_evidence_audit.py` checks the record).
3. Harness self-tests (`selftest.py all`). A gate never seen red is UNVERIFIED.
Evidence binds to one exact commit (`verify_evidence.py`).

## 7. Receipts and model routing
`evidence/model-receipts.jsonl`: requested model, actual responding model, time,
unit. A silent substitution is an incident. No paid API fallback.

## 8. Tripwires
- The same KIND of finding twice: stop patching, list every finding by kind, change
  the design so the kind cannot occur.
- Three failed review rounds on one change: stop; the pass rule goes to Phill.
- Every long check has a time limit of about twice its last run time.

## 9. Lessons gate
Non-obvious lesson: append to KNOWLEDGE.md at once. It is an observation until a
failing-then-passing check proves it; only then a rule.

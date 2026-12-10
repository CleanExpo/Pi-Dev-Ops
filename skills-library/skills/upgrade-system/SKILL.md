---
name: upgrade-system
description: Phill's Upgrade System Method. Use after any failure, repeated finding or bad result when the fix must reach the instructions that caused it, not just the instance. Runs try, prove, diagnose, research, fix, review, verify, immunise, rewrite the manual, retire the old cache, publish globally, record, measure. A thin orchestrator that calls the existing chain skills.
---

# upgrade-system

Founder method (Phill, 12/11/2026): try, understand the failings, research to discover the fixes, test and trial until all issues are found and fixed, re-write the training manual that was used, remove the old cache, update the system, move on. The system that used the failed method is updated globally too.

This skill only orders the steps. Each step's rules live in the skill it names; do not restate them here or copy them elsewhere.

## Steps (in order, none skipped)

1. **Try.** Run the real task end to end and keep the output. A failure is anything that fails, stalls, is refused or is later found wrong.
2. **Prove the failure.** `prove-the-failure`: a red, repeatable loop. No loop, no fix.
3. **Diagnose.** `diagnose` for the root cause. `contain` first if harm is live. Check `classify` and `incident-memory` for the same kind seen before; a repeat means fix the design, not the instance.
4. **RESEARCH (new).** Run parallel scouts before choosing a fix: vendor docs, public guidance, and our own wiki, Linear and repo history. Every proposed fix cites at least one source (URL or file path, with date). A fix from model memory alone is WITHDRAWN and redone after research. `grill-me` owns the wording of this rule: follow it.
5. **Propose the fix.** `propose-fix`.
6. **Adversarial review.** `adversarial-review`, by a different model than the builder.
7. **Verify.** `verify`: the red loop goes green.
8. **Immunise.** `immunise`. A fix counts only as a code, skill or check change that was watched failing on the old behaviour. A note is not a fix.
9. **REWRITE THE MANUAL (new).** Edit the skill, rule or brief template whose instruction produced the failure. If the instruction came from a founder decision made with a scope, apply [founder-decision briefs](../spm/references/founder-decision-briefs.md).
10. **RETIRE OLD CACHE (new).** Every rewrite retires the instruction it replaces. Delete, or mark `SUPERSEDED by <link>`, each memory, wiki or skill passage the rewrite replaces. The old and new wording must not both stay readable as current.
11. **PUBLISH GLOBALLY (new).** Global means skills-library through review: a PR via `pr-release-gate`. Wiki pages go to brain-1 through its post-ingest loop. A local-only edit is not global. Merge stays with Phill.
12. **Incident memory.** `incident-memory`: write the failure whether or not it was fixed.
13. **MEASURE (new).** Weekly, run `python3 skills/upgrade-system/scripts/repeat_rate.py <ledger files>`. If same-kind repeats do not fall week on week, the fix failed: reopen the row and go back to step 3.

## Ledger

One markdown table per project, kept beside its handoff. `date` and `kind` lead so the weekly measure can count; `kind` is the defect class, not the file or line.

| date | kind | failure | root cause | fix | proof it fails on old behaviour | manual rewritten | old cache removed | global | status |
|---|---|---|---|---|---|---|---|---|---|

Status is `open`, `fixed-unpublished` or `closed`.

## Close rule

A row closes only when every column is filled with evidence: a command and its output, a file path with line, a commit or PR link. "n/a" needs a one-line reason. `repeat_rate.py` exits 1 on a closed row with a blank column, and on a kind that recurred after a row of that kind was closed.

## End of task

Before any done claim, `task-completion-gate` requires each failure met during the task to be a ledger row, or the words "no failures" with the evidence.

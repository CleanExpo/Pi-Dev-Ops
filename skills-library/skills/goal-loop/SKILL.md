---
name: goal-loop
description: Runs one cycle toward a registered long-running goal. Rehearses the whole journey (the Walk), takes the first failing or unknown stage as the next gap, builds one item through the normal phases and records the lesson. Use when Phill says "run the goal loop", "Run the Nexus goal loop", "keep going on the Nexus goal" or "what is the next gap", or when /spm starts a task inside a registered goal. Not for one-off tasks.
argument-hint: "[goal-name]"
---

# goal-loop

One session is one cycle: rehearse the whole journey, fix the first thing that breaks,
keep the lesson. The rehearsal (the Walk) is how the system finds what it is missing
while it rebuilds itself. The loop never marks itself as passed.

Each file in references/goals/ is one registered goal. A goal is added or changed only
by a skills-library PR that Phill merges.

## Hard limits (kept at the top so they survive compaction)

1. Never change a goal's Walk, pass conditions or scorer, the Done contract, release
   gates or hooks to make a stage pass. Propose the change to Phill as Tier 1 work,
   with the reason, and list it under his decisions.
2. A stage passes only on output observed this cycle. Could not run = UNKNOWN.
   Not built = FAIL. Never round up.
3. One build item per session, taken to a receipt or a named blocker.
4. Merges, releases, production, secrets, keys, account ownership, spend and plan
   changes are Phill's. Record them as his decisions; never act on them.
5. Invented test clients and test-mode payments only, until the goal file records that
   Phill has opened its real-client finish line.
6. Loaded CLAUDE.md, rules and skills win over this skill. Report any conflict.

## 0. Is this a goal task?

Match the task to a file in references/goals/. If none covers it, reply "No registered
goal covers this task" (goal: none), hand back to the skill-selector phase order, and
change nothing.
**Done when:** one goal file is open, or the "goal: none" reply is the whole answer.

## 1. Start of session

1. Your normal start-up order: seek-latest, Done status and selftest, lessons, blocked
   queue.
2. Open the goal file and the register it names. Update that register; never start a
   second one.
3. Cost and login, names only, never values: /status; whether ANTHROPIC_API_KEY,
   ANTHROPIC_AUTH_TOKEN or apiKeyHelper is set on this machine, in launch scripts or
   on hosts the goal names; any script using --bare; the login end date from
   claude auth status --text; /usage headroom; GitHub Actions usage against its
   budget. Unreadable = UNKNOWN. A live paid path means no build this session: report
   it first and do discovery only. Phill runs on Max and Pro plans with no API calls:
   when every check is clean, report only "Subscription only: confirmed". Give detail
   only for what breaks the rule or could not be read.

**Done when:** register, cost and login each read as a fact or as UNKNOWN.

## 2. Discover (read-only)

- Run the goal's Walk in order until a stage fails or cannot run. That stage is the
  head gap. A stage with no way to test it is itself a gap.
- Re-open the real source for every item you touch. READMEs, earlier reports, memory
  and subagent output are leads until checked.
- Record each gap once in the register: stage, what is missing, evidence, tier, owner,
  and the test that must fail before the fix. Update, never duplicate. Close a
  superseded item with a pointer to its replacement.
- Run the improve-system dry run and the lessons repeat count
  (scripts/weekly-failure-review.py). A repeated failure kind becomes a register item.

**Done when:** every stage has a result and the head gap is in the register.

## 3. Build (one item)

Take the first item in this order:
- P0 Custody and cost: paid paths, account ownership, exposed keys. Prepare the
  evidence and exact steps; the actions are Phill's.
- P1 Defects that expose clients, data or money.
- P2 The Walk's head gap.
- P3 Lean work (section 5).
- P4 Everything else: park it with an owner.

Run the item through the normal phases. Use the skill-selector phase table and find to
pull only the current phase's skills, and check them in when the phase ends: /spm for
the spec, a failing test seen red, the smallest change, local checks, tier review,
pr-release-gate, push, GitHub green on the exact SHA, receipt. Merging is Phill's.
**Done when:** the item has a receipt or a named blocker.

## 4. Learn

- Write each lesson where the next session will look (the owning skill or the register
  entry), in the same cycle.
- Every rule you add retires or merges an older one, or says why not. Report the net
  change in loaded instruction size.
- Regenerate Phill's status view from the register; never hand-edit it. No view = a gap.

**Done when:** each lesson has a location and the net size change is stated.

## 5. Lean lane

- One lead loop. Use subagents only for noisy read-only sweeps that return a short
  summary, independent review by a different vendor, or truly independent parallel
  work. Subagents do not start subagents.
- No agent holds all three of: untrusted input, private data and the power to change
  things. Scope work never folds into build work.
- Before any fold or trim, baseline the Walk and the goal's baseline tasks, two runs
  each. Change one thing at a time. Keep a change only if no task gets worse and
  tokens or time fall.

**Done when:** the before and after runs are recorded, or no lean item was taken.

## 6. End of session

Stop at the first of: a receipt or named blocker; the context soft ceiling; quota; the
attempt limits in your rules; a founder-only step is next. Write the handoff to
~/session-handoffs/, then report to Phill in plain English, outcome first:

    Walk: ■■■□□□□□□  Test client reached stage [n] of [N]; stopped at [stage] because [reason].
    Moved: [what changed, with PR and receipt links]
    Found: [new gaps, one line each]
    Ready for you to merge: [green PRs with receipts, or "none"]
    One decision: [question and my recommendation, or "none"]
    Subscription only: [confirmed, or BROKEN / UNKNOWN: the one thing that breaks it or could not be read]
    Login and budget: [login end date / Actions budget / plan headroom]
    Status: PASS only with evidence, otherwise UNPROVEN.

## 7. First session on a goal

Read-only recon. Find the register (or create it where the goal file says) and seed it
from the goal file's leads, if it lists any, marked as leads. Write and lock the Done
contract for cycle 1. Run the Walk if a harness exists; if not, draft its plan as the
first P2 item. List the baseline tasks. Build nothing else, then report.

## References

- [references/goals/nexus.md](references/goals/nexus.md): the Nexus goal, finish lines,
  Walk, baseline tasks and Phill's decisions. Read it at step 0 when the task matches.
- [tests/fixture.md](tests/fixture.md): an eval-only goal. Never copy it into
  references/goals/.
- [eval.md](eval.md): how this skill is checked. The loop never edits it.

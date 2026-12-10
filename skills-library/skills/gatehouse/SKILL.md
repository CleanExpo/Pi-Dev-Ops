---
name: gatehouse
description: Run a multi-step build, fix or overnight job under Gatehouse, the operating discipline proven on RA-8100 (golden rules, decisions log, ledger, build baton, receipts, status page, tripwires). Use for "/gatehouse", "run this under Gatehouse", "Gatehouse run", or any unattended or multi-session task where state must survive restarts and no claim may outrun its evidence. Starts a run folder with gatehouse.py, binds evidence to exact commits, and stops at founder gates.
---

# Gatehouse

> For build-to-PR work in CleanExpo repos, use repo-captain (`skills/repo-captain/SKILL.md`,
> founder ruling 24/11/2026). Gatehouse stays for its other uses.

Gatehouse is the name Phill gave on 15/11/2026 (RA-8100 run, decision D50) to the
operating discipline the Mac Mini lead used to build RA-8100: golden rules, a
decisions log, a ledger, a build baton, receipts and gates. That build merged as
Pi-Dev-Ops PR 1026 on 16/11/2026. This skill is the reusable pack extracted from
the finished run's folder (`Nexus-Evidence/Mission-Control-Recovery-20261114` on the
Mini). It adds no scheduler, database or dashboard, and it sits UNDER the existing
gates, never in place of them: `done-harness`, `pr-release-gate`, the reliability
ledger and the founder's merge authority still decide.

## When to use

- A task that runs unattended, overnight, or across more than one session.
- A build that needs a review loop, where findings can repeat.
- Any task where Phill wants one page that says what is done, what is proven and
  the one thing he must decide.

A one-line answer or a single small edit does not need a Gatehouse run.

## Start a run

```bash
GH="$HOME/.claude/skills/gatehouse/scripts"
RUN="<run folder, outside any repo, e.g. ~/session-handoffs/gatehouse/<TICKET>-<YYYYMMDD>>"
python3 "$GH/gatehouse.py" --dir "$RUN" init --run-id GH-<TICKET>-<YYYYMMDD> \
  --ticket <TICKET> --goal "<ticket text, word for word>" \
  --worktree <path> --branch <name> --base-sha <40-hex> --ceiling <ISO time>
python3 "$GH/selftest.py" all        # the harness must prove it can fail before it is trusted
```

`init` refuses to reset an existing run. It creates `state.json`, `ledger.md`,
`heartbeat.txt`, `STATUS.html`, `reflections/`, `evidence/`, and copies the
templates (RUN-CONTRACT, DECISIONS, BUILD-BATON, KNOWLEDGE, MORNING-REPORT) without
overwriting. Pass `--unit ID "title"` (repeatable) to replace the default units U0
to U7. Then fill every `<...>` in `RUN-CONTRACT.md` before the first build step.
Also open a Done contract in the target worktree (`done-harness`); Gatehouse
records the run, Done decides completion.

## During the run (at every step boundary)

| Command | Use |
|---|---|
| `gatehouse.py phase <name> [--status ALIVE\|PROGRESSING\|BLOCKED\|FINISHED]` | phase change |
| `gatehouse.py unit <ID> status=yellow next="..."` | update a unit; badges `local=yes tested=yes released=yes live_verified=yes` |
| `gatehouse.py attempt <ID>` | count a try; past the budget (3) the unit turns red, exit 3: write the blocker, move on |
| `gatehouse.py ledger <ID> "<digest>" "<evidence path>"` | record a finished unit; duplicates are ignored |
| `gatehouse.py decide "<one question>"` | the one thing Phill must decide, shown at the top of STATUS.html |
| `verify_evidence.py <results.jsonl> <sha> <max-dirty> <check>...` | every named check has a passing receipt on that exact commit |
| `review_evidence_audit.py --repo <wt> --report <report.json> --base origin/main` | the review report covers every changed file, at this HEAD, by a different agent; exit 2 = HOLD |

Use `--dir "$RUN"` or set `GATEHOUSE_DIR`. The state file refuses, on save and on
load, any field of the wrong type, any badge out of order (tested before local, and
so on), a green unit without a proof path, and attempts over budget. Attempts change
only through `attempt`; the budget is fixed at 3 by `init`.

Receipt rows in `results.jsonl` are one JSON object per line, appended, each with at
least `check` (text), `exit_code` (integer), `sha` (40 lower-case hex) and
`dirty_files` (integer); `command` and `time` may be added. One malformed row makes
the whole file fail: corrupt proof is not proof.

## The rules (full text in templates/RUN-CONTRACT.md)

1. No optional questions. Take the reversible reading, log it in DECISIONS.md.
2. A missing authority gate is a stop, not a question to guess past: one exact
   question in MORNING-REPORT.md, then all other work continues.
3. Never write, infer, pre-fill or back-date a founder decision. Record his exact
   words, the time, what they authorise and what they do not.
4. Done means a check ran and passed, with command, exit code, time and exact commit.
5. Never swap the goal for an easier one.
6. One builder at a time (BUILD-BATON.md). A reviewer never approves its own work.
7. Verification order: deterministic checks, then a clean-context review on a
   different model that reads every changed product file, then harness self-tests.
   A gate never seen red is UNVERIFIED.
8. Every model dispatch gets a receipt: requested model and actual model.

## Tripwires (learned on RA-8100, D52 to D63)

- **Same kind twice:** stop patching. List every finding by kind and change the
  design so the kind cannot occur (RA-8100: one invariants module, D55).
- **Identity:** an outside answer counts only when every part of what was asked
  (repository, number, commit) is compared exactly, or a written limit says why it
  cannot be (D58, D59). Ends-with, contains and case-folding are not comparisons.
- **Scope:** check a new file against the locked scope when it is committed, not only
  at the end (D52).
- **Three failed review rounds on one change:** stop; the pass rule goes to Phill
  with a table of finding kinds (D60, D61; `~/.claude/CLAUDE.md` rule 7).
- **Long checks** carry a time limit of about twice their last run (B7s).
- A founder ruling that accepts a build is not an independent PASS; report it as his
  ruling (D61).

## Stop states

COMPLETE (every acceptance check green, with receipts) | BLOCKED-ON-FOUNDER (one
exact question) | BLOCKED (safety) | TIME-EXHAUSTED. Never exit silently. Before
stopping: ledger and STATUS.html current, MORNING-REPORT.md written, `/session-handoff`.

## What Gatehouse never does

Push, open or ready a PR, merge, deploy, migrate, make a live call or spend money on
its own authority. Those stay with `pr-release-gate` and Phill. It never edits an
in-flight worktree it does not hold the baton for.

## Limits

- `review_evidence_audit.py` checks the declared report only. It cannot prove a file
  was read, that a reviewer is independent, or that the report is authentic.
- `selftest.py kill` uses SIGKILL and is POSIX only.
- The status page is regenerated from state; open it in a browser before calling it
  current.

## Files

- `scripts/gatehouse.py` run state, ledger, heartbeat and status page
- `scripts/verify_evidence.py` exact-commit receipt check
- `scripts/review_evidence_audit.py` review coverage audit (advisory)
- `scripts/selftest.py` kill-and-resume, duplicate, wrong-commit self-tests
- `templates/` run contract, decisions, baton, knowledge, report
- `tests/test_gatehouse.py` the pack's own suite (CI runs it)

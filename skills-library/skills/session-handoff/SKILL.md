---
name: session-handoff
description: "Durable session handoff before stopping, switching terminals, opening a PR, handing work to another agent, or resuming later. Gates the tree green via scripts/handoff-loop.sh, classifies the session SHIPPED / READY-TO-SHIP / WIP-BLOCKED against a Definition of Done, and refuses to present unfinished work as a clean stop. Writes a durable report and healthcheck log with the exact pickup point; the '1' of the 1-2 combo with /resume-from-handoff."
owner_role: Tier-Architect (end-of-session handoff; gate-then-report)
status: active
automation: manual
---

# session-handoff — Durable Session Handoff

The **"1" of the handoff combo** with `/resume-from-handoff`: gate the tree green, then write
a durable handoff the resume side verifies against. It runs LOCAL verification gates and
writes the report + log — but never commits, pushes, deploys, migrates, modifies tickets,
rotates secrets, or touches production. Any such mutation follows a separate, explicit user
request after the handoff.

Companion to `judge`: `/judge` decides *whether to build*; `/session-handoff` records
*what happened and where the next agent picks up*. Distinct from `tao-judge` (machine
loop-termination scorer).

## Phase 0 — Gate the tree green (run first, every time)

```bash
scripts/handoff-loop.sh          # --quick for interim; --full to install deps first
```

Runs the definition-of-done gates (clean → deps → generated-files → type → lint → tests →
build → audits), logging to `.handoff-logs/handoff-<ts>.log`. **Exit 0** → write the handoff.
**Non-zero** → write a **BLOCKED** handoff naming the failing gate; do not claim ready.

**That path is `~/.claude/scripts/handoff-loop.sh`, and it gates the skills-library repo only.**
It maps this pipeline onto a shell + Python tree and SKIPs type/lint/build with stated reasons,
so it is the wrong instrument for a product repo — and written bare above it resolves against
whatever repo you are standing in, where it does not exist. Therefore:

- **In `~/.claude`** — run it.
- **Anywhere else** — do not hunt for it, and never point it at a tree it was not written for
  (it `cd`s to `git rev-parse --show-toplevel`, so it will happily gate the wrong repo). Run
  that repo's own declared definition-of-done commands, and record the exact commands in §6.

Either way, an unrun gate blocks the handoff exactly as a failing one does. "No script found"
is never a route to green.

## Phase 0.5 — Definition of Done & ship classification (before writing the report)

Phase 0 proves the tree *green*; Phase 0.5 proves the session *finished* — a green tree can hide
half-done, uncommitted, or never-shipped work. Never let an unfinished session pass as a clean
stop. Classify into exactly one state and record it in §1:

- **SHIPPED** — committed, pushed, PR open/merged on a green tip. Record the PR URL in §3.
- **READY-TO-SHIP** — complete + green but no PR yet. Do not silently stop: run the `merge-gate`
  pre-open checklist, then make §8's `First command` the exact `gh pr create`. session-handoff
  does **not** open it — opening a PR here ≈ merging it (see `merge-gate`).
- **WIP / BLOCKED** — a task unfinished, a gate red, or a surface not demonstrable. Mark the
  handoff **INCOMPLETE**; §7 lists what remains to finish + test, §8 is the finish-then-ship path.

Definition-of-Done (answer each from a this-session tool result; any "no" forbids SHIPPED):

1. Every task/goal the session set out to do is done, or explicitly deferred in §7 with an owner.
2. Tests actually ran green (Phase 0 exit 0) — not just types compiling; cite the log path.
3. `git status` clean and `git stash list` empty — nothing uncommitted belongs in the change.
4. Work is PR'd (SHIPPED) or carries the exact ready-to-open command (READY-TO-SHIP).
5. Any user-visible change has a demonstrable outcome (RA-1109), not just HTTP 200 / green CI.

For READY-TO-SHIP, the handed-off `gh pr create` is only safe when all `merge-gate` Iron-Law
conditions already hold (Whole · Green-on-pushed-tip · Dark-by-default · Atomic · Standards-clean
· Authority reconciled). Any false ⇒ the session is WIP, not READY-TO-SHIP. Invoke `merge-gate`
for the full gate; do not paraphrase it.

## Input scope

Handoff scope is supplied as `$ARGUMENTS` (a ticket, branch, PR, feature, or repo area).
If empty, infer scope from the current branch, git status, recent commits, current diff,
recently changed files, conversation context, and the CLAUDE.md / AGENTS.md guidance.

## Inspection

```bash
git branch --show-current
git status --short
git log --oneline -n 8
git diff --stat
git diff --name-only
```

## Required output — Session Handoff

**Write it to `docs/session-handoffs/handoff-<ts>.md`** (so `/resume-from-handoff` can find
it) AND print it. Use this structure (see `.session-handoff/report-template.md`); cite the
Phase 0 log path in §5/§6:

1. Summary of what was done (attempted / completed / partial / not touched) + the Phase 0.5 state (SHIPPED / READY-TO-SHIP / WIP-BLOCKED) and one-line Definition-of-Done result
2. Where it started (request, branch, files, problem, constraints; `Unknown from available context` if unclear)
3. Decisions locked + what shipped (separate decisions from implementation; if nothing committed/pushed, say `Nothing shipped yet. Current work is local/session-only.`)
4. Key files (table; Status ∈ Created / Modified / Deleted / Read-only inspected / Needs review / Deferred / Unknown)
5. Running state (never claim a process is running unless verified)
6. Verification — exact commands (backend / dashboard / smoke / skill check)
7. Deferred + open questions (two separate lists, each with Owner / Blocking / Why)
8. Pick up here (`Start here` steps, `Do not redo`, and an explicit `First command to run`)
9. Risk notes (unverified assumptions, failed commands, stale context, secrets/env gaps)
10. Model routing (required; see below)
11. Handoff quality check (a handoff with no Model routing section is INCOMPLETE)

**Model routing (founder, 14/12/2026, UNI-3982).** A resumed session reads the handoff, not
the conversation, so a routing rule that is not written here is lost and the next session
does everything itself. Phill had to repeat "start using OpenAI GPT6-3 Astra" after a resume.
Read `~/.claude/skills/context-cockpit/references/model-routing.md` (the Library copy, from
any repo), then write one row for each remaining task in §7 and §8:

| Task | Model | Effort | Reason (one line) | Start |
|---|---|---|---|---|
| <task> | Codex `gpt-6.3-astra` | high | hard implementation, or review of Claude-written code | now |
| <task> | Codex `gpt-6-sol` | medium | routine implementation: boilerplate, simple tests, renames | after <step> |
| <task> | Claude `claude-opus-5-5` (this role) | n/a | orchestrate, brief, verify, commit, report; build only under that file's interim rule | now |

Take every model id and effort from that file, never from memory; the rows above show its
13/12/2026 values. While its interim rule holds (the Claude verdict lane is held), Claude builds
releasable code and Astra reviews it, so route those rows that way. `Start` is `now`, `after
<step>` for a task waiting on an earlier step's output, or `deferred: <blocker>` for a §7 item
that must not start until a decision or another owner clears it. No remaining task: write
`No remaining tasks`.
A handoff with no Model routing section is INCOMPLETE, whatever its other sections say.

**Release evidence carries a `valid until` time.** The release gate refuses a review or
receipt older than 24 h (`MAX_AGE` in `skills/pr-release-gate/scripts/pr_release_gate.py`,
counted from its `reviewed_at` / `issued_at`). On 07/11/2026 a handoff said "do not redo
review / issue" two days later, and publish failed with "receipt evidence is stale". So
beside every review, receipt, CI mirror run or publish in §3, §6 or `Do not redo`, write
the SHA it binds to, its own timestamp, and `valid until <timestamp + 24 h>` in ISO form with
the zone. `/resume-from-handoff` step 0 marks anything past that time EXPIRED.

**Where to write it.** If writing into `docs/session-handoffs/` would change a head that a
receipt is bound to (a git worktree mid-release), write the file to this session's
`side-session-notes` folder instead and name that path in the first line of the report;
`/resume-from-handoff` searches both. **A step refused for an agent** (permission or
auto-mode denial, or a founder-only action) goes on the source-of-truth board as a founder
card, not only into §7 (`/resume-from-handoff` step 0e gives the card fields).

**Release the handoff you resumed from.** Once the next handoff is saved, run
`python3 ~/.claude/skills/resume-from-handoff/scripts/handoff_claim.py release <old-handoff-file>`
(only the holder can; "NO_CLAIM" is fine; add `--session <id>` if you claimed with one). Do it
after the save succeeds, never before.

End with: `Handoff complete. Next safe action: <one sentence>.`

## What the handoff must preserve

A handoff IS this estate's compaction: the next session gets it instead of the transcript, so
anything missing here is forgotten. Be complete on these six even at the cost of length, and keep
everything else short. Adopted 23/09/2026 from Anthropic's compaction-summary guidance — see
`skills/context-cockpit/references/anthropic-adoption-20260923.md`.

1. **Difficulties that came up**, and how each was handled or resolved.
2. **Options raised, tried, or set aside** — including the ones rejected, and why.
3. **Anything asked for, decided, agreed, ruled out, or set as a preference, constraint or
   boundary — stated exactly.** Do not paraphrase a constraint into something weaker.
4. **Exactly where things stand** — what is covered, settled, or complete.
5. **Anything still open, promised, or expected next.**
6. **Details that would be hard to reconstruct** — names, numbers, dates, exact wording, SHAs,
   links, file paths — kept exactly.

Weight the two voices differently: keep what the founder said, asked for, or established close to
his own words; your own reasoning can be condensed hard, down to what it concluded or produced, as
long as nothing in the six above is dropped.

## Quality rules

- Do not claim tests passed unless they were actually run.
- Do not claim anything shipped unless commit/push/merge evidence exists.
- Do not claim a process is running unless verified.
- Clearly separate completed work from deferred work.
- Always provide the first command the next agent should run.

## The 1-2 combo

`/session-handoff` (this) gates + writes; `/resume-from-handoff` reads the latest
`docs/session-handoffs/` report and re-runs `scripts/handoff-loop.sh` before resuming — the
tree is proven green on the way out AND back in.

## Companion: merge-gate (the ship boundary)

Phase 0.5 decides *whether* a session is ready to ship; `merge-gate` owns *how* it ships safely.
session-handoff never opens a PR itself — for READY-TO-SHIP it hands off the exact `gh pr create`
in §8, gated by `merge-gate`'s Iron Law (opening a PR in this estate ≈ authorising its merge).
Division of labour: `session-handoff` = the definition-of-done gate run + completion
classification; `merge-gate` = the git-merge boundary and auto-merge threat; `ship-chain` /
`ship-it` / `ship-release` = the idea→ship lifecycle. Invoke `merge-gate` before any handed-off
ship command.

## Fork-slice mode (Pocock /handoff, 2026-07)

Lightweight alternative to the full Definition-of-Done gate for **mid-task context forks**:
spinning an out-of-scope task (bug, refactor, prototype spike) into a fresh agent while the
current session keeps working. No Phase 0 gate, no classification, no durable report — instead
of `/compact` (loses fork ability) or `/clear` (loses everything), the fresh agent boots from
a slice:

- Write a **context-slice markdown** to a temp path (e.g. `$TMPDIR/handoff-<slug>.md`), never
  the workspace — disposable by design. Contents: task state, decisions made, next action, and
  a **suggested-skills** list the fresh session should invoke.
- State the fork's purpose explicitly — a slice can't be written without knowing its consumer.
- Pointers, not duplication: reference existing docs/issues rather than restating them. Redact
  secrets/PII (the file lands in a temp dir).
- Boomerang: a spike session can write a slice back to the parent capturing non-obvious learnings.

**Which mode:** mid-task fork / parallel spike / prototype-and-return → fork-slice. Stopping,
switching terminals, opening a PR, or handing work to another agent → the full Phase 0 + DoD
gate above. Fork-slice never replaces the terminal gate.

Provenance: [[pocock-handoff-skill-2026-07-14-ingest]]

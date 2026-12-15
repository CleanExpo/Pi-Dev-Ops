# Workstreams: how /spm runs large work

## Contents
- [1. The lead manages; it does not build](#1-the-lead-manages-it-does-not-build)
- [2. One task folder per deliverable, written only by the lead](#2-one-task-folder-per-deliverable-written-only-by-the-lead)
- [3. The needs-you list: the only asks sent to Phill](#3-the-needs-you-list-the-only-asks-sent-to-phill)
- [4. Failures go back to the owner](#4-failures-go-back-to-the-owner)
- [5. Gates that still bind](#5-gates-that-still-bind)

Phill approved this on 12/12/2026 (UNI-3916). The lesson behind it: in the session that proposed
it, the lead did the coding, the reviews and the release steps itself across 16 review rounds, and
lost both speed and context. Use this for any Full-spec job with more than one deliverable, or any
job expected to outlive one session or one PR. A Micro-spec job keeps the plain crew of SKILL.md §3.

Sources, read 12/12/2026 (Factory's workstream docs; we adopt the method, not their product):
- https://docs.factory.com/workstreams/overview: one lead session, agents per area, a shared folder, PRs.
- https://docs.factory.com/workstreams/tasks: task fields, the five statuses, only the lead edits tasks.
- https://docs.factory.com/workstreams/steer: the lead coordinates and briefs; agents report back.
- https://docs.factory.com/workstreams/shared-folder: `tasks/<id>/task.json`, ids never reused.
- https://docs.factory.com/workstreams/pull-requests: Auto-fix routes failures to the owning agent.

## 1. The lead manages; it does not build

The lead is the session Phill talks to. It plans, writes briefs, checks results and talks to Phill.
It does not write the implementation, run the independent review or do the release steps: those go
to separate sessions or sub-agents (SKILL.md §3 crew table). Reading code to write a brief or check
a result is the lead's job; editing it is not.

- **Follow-ups go to the session that already knows the code.** Send it with `SendMessage` to that
  session's id before starting a new one. Start a new session only when no live session owns the area.
- **The brief is everything the agent knows.** An agent never sees the lead's chat, so `brief.md`
  carries the whole assignment.
- **Check, do not trust.** A report is a lead (evidence class L) until the lead re-reads the diff or
  re-runs the proof on the exact head.

## 2. One task folder per deliverable, written only by the lead

The spec folder is the one from SKILL.md workflow step 8: `.claude/done/spm/<YYYY-MM-DD>-<slug>/`,
or the `~/.local/state/gs/...` path in a repo with no Done tree. Each deliverable gets:

```text
<spec folder>/tasks/TASK-<n>/
  task.json   the record (lead only)
  brief.md    what the agent gets (lead only)
  report.md   what the agent did (agent's words)
```

`task.json` fields:

| Field | Rule |
|---|---|
| `id` | `TASK-<n>`, equal to the folder name; numbers are never reused, even for a canceled task |
| `title` | one plain line |
| `status` | `todo`, `in_progress`, `in_review`, `done` or `canceled`; nothing else |
| `owner_session` | the `local_...` id of the session doing the work, once one starts |
| `links` | object: `pr`, `linear`, `branch`, plus any other page; a link, never a copy |
| `waiting_on` | optional; `Phill` when a decision of his is needed before the task can move |
| `ask`, `recommendation` | required whenever the task is `in_review` or waiting on Phill: the question in one line and the lead's one recommended answer |

Statuses:

| Status | Means |
|---|---|
| `todo` | written, no session started |
| `in_progress` | a session is working on it |
| `in_review` | a human is needed: a decision, a plan to approve, or a PR to merge |
| `done` | the task's criteria in the locked Done contract verify on the exact commit, with the release receipt where a PR is involved; "the work landed" alone is never `done` |
| `canceled` | dropped; the folder stays as the record |

Only the lead changes `task.json` and the status. Where a Linear ticket exists, `links.linear`
names it and the folder does not copy its text: one home per fact.

`brief.md`: goal; the files and area; constraints (the gates below, the tier, what not to touch);
how to verify; and what done looks like, as the exact criteria and commands. Write it so a fresh
session can act on it alone.

`report.md`: the agent's result, its evidence (commands run and their output, head SHA, PR link)
and open items. The agent writes it when the folder is reachable from its own worktree and its own
Done gate allows the write. Otherwise the agent ends its turn with the report, and the lead files
that report into `report.md` word for word, headed with the session id; the lead never edits the
agent's words. No Done recipe names a file under `tasks/`: a pinned task file would make the
contract stale on every status change.

## 3. The needs-you list: the only asks sent to Phill

```bash
python3 ~/.claude/skills/spm/scripts/needs_you.py <spec folder>
```

It prints one line per task that is `in_review`, or unfinished and waiting on Phill: id, title,
the question, the one recommendation and a link. That output is the only list of asks sent to
Phill; every item carries one recommendation, never an open choice. With two or more items, put
them on one decision card (`decision-card.md`). The script refuses (exit 2, reasons on stderr,
nothing on stdout) on an unknown status, a missing id or title, a duplicate id, a folder name that
differs from its id, unreadable JSON, or an ask with no recommendation or link. A refusal means
fix the task file; it never means "nothing needs you".

## 4. Failures go back to the owner

The session that opens a PR binds it to the desktop app's Auto-fix (`ccd_pr` `get_status`, then
`bind_pr` if the PR is not already bound), so failed checks, review comments and merge conflicts
reach that session directly, not through the lead. The lead only moves the task to `in_review`
when the PR is ready for Phill to merge, with the ask "Merge PR <link>?" and its recommendation.
No session turns on auto-merge, readies a PR or merges one.

## 5. Gates that still bind

Every /spm gate stays: the locked Done contract and exact-commit verification, the
`pr-release-gate` receipt bound to the exact head, GitHub green on that head before a draft PR,
the independent review lane (Codex first), merges by Phill only, subscription accounts only, and
no secrets in any task file.

Deliberately not taken from Factory: "done when the work lands" (we keep the Done gate and
exact-commit receipts), anything that lets an agent ready or merge a PR, and its synced cloud
folder (our task folder lives in the lead's worktree and reaches other sessions through briefs
and reports).

# Pi-Dev-Ops — Claude Code Guidance

> **Every fact below was verified against this repo on 2026-08-18 at commit `d124c6af`.**
> Each block names the command that re-derives it. If a command disagrees with the text, the
> command is right and the text is stale — fix the text in the same PR.
> Claims that cannot be re-derived by a command are marked **POLICY** and are decisions, not facts.

## POLICY — Talking to the founder

**Phill is not a software engineer.** Explain in plain words. No jargon, and no assuming a term is
common knowledge because it is common in this file.

**Do not hand him technical either/or choices.** Make the sensible call, do it, then say plainly what
you did and why. "Which of these two shapes should the config entry take" is your job, not his. He
has had to say this more than once, which is why it is written here rather than left to each session
to rediscover.

Interrupt him only for what genuinely nobody else can decide:

- money — spending it, or committing to a cost
- secrets — passwords, API keys, service-role keys, anything he must paste himself
- destruction — deleting data, dropping a table, force-pushing over someone's work
- direction — which product or business outcome is wanted, when the options lead somewhere different

Everything else: choose, act, report. If a choice turns out wrong it can be reverted; asking him to
arbitrate a detail he has no way to judge wastes his time and produces a worse answer than picking
one and saying so.

When you do report, lead with what happened and what it means for him. Put the commands, file paths
and line numbers underneath for the record — they are evidence, not the explanation.

## Setup and gates

Use `.venv/bin/python`. The machine default `python3` is 3.9.6 and **cannot import this repo** —
`config.py:321` uses `str | None`, which needs 3.10+. Commands written as bare `python` fail.

```bash
# Backend
cd app && source .env.local && ../.venv/bin/uvicorn server.main:app --host 127.0.0.1 --port 7777
cd dashboard && npm run dev
node mcp/pi-ceo-server.js

# Gates — run in this order, first failure stops the work
.venv/bin/python -c "from app.server.main import app"   # must print a FastAPI instance
.venv/bin/python -m pytest tests/ -x -q                 # 250 test files
cd dashboard && npx tsc --noEmit && npm run build
bash scripts/handoff-loop.sh                            # full definition-of-done gate
```

### Release-gate receipts — record ONE command, not four

**The gate is not in this repo.** `pr_release_gate.py` ships in `CleanExpo/skills-library` under
`skills/pr-release-gate/scripts/`; `find . -name pr_release_gate.py` returns nothing here and never
has. It runs as a local pre-push hook on the developer's machine, and the **receipt** is what
crosses the boundary — a `.git/pr-release-gate.json` whose `tests` array names commands to run in
*this* tree. So the advice below is about what you write into that receipt while working here.
Findings about the gate itself route to `skills-library`, not to Pi-Dev-Ops (RA-7406).

`pr_release_gate.py` re-runs every command recorded in the receipt's `tests` array on each push.
`scripts/handoff-loop.sh` already runs ruff, `pytest tests/` and `pytest swarm/` as its own gates
(`lint-ruff`, `tests-python`, `tests-swarm`) plus 15 more. Recording those three *alongside*
`handoff-loop.sh` runs the 75-second Python suite twice — ~140 s total, which exceeds the
2-minute tool timeout and kills the push mid-gate. Two pushes died this way on 2026-08-18.

Record exactly this, and nothing else:

```
bash scripts/handoff-loop.sh
```

It is strictly stronger than the four-command list (18 gates versus 3) and finishes inside the
timeout. Verify with `wc -l` on the receipt's `tests` array: more than one entry means the next
push will time out.

Local auth: the dashboard password defaults to `dev` when `.env.local` holds unresolved `op://`
refs. Override with `DASHBOARD_PASSWORD` in `dashboard/.env.local`. `.env.local` is gitignored —
never commit a plaintext password.

## Known broken — do not trust the old text on these

Found by direct check on 2026-08-18. Each is real and unfixed; treat as work, not as background.

| # | Defect | Evidence |
|---|---|---|
| 1 | ~~`.harness/config.yaml` **does not exist**~~ — **RETRACTED 2026-08-30, was never a defect.** Absence is correct by design. `.harness/` is gitignored (`.gitignore:220`), so the file is absent from every fresh clone and from CI — it is per-project runtime state. The role→model map it once carried now lives in code as `config_loader.HARNESS_SPEC`; a present file only overrides it. `ls .harness/` can never show it, so the old row was a null result mistaken for evidence. Untracking `.harness/` in `#607` is what silently dropped planner/orchestrator/adversary to sonnet for four days; `config_loader.py` exists so that absence resolves to the correct models instead | `python3 -c "from app.server import config_loader; print(config_loader.harness_config()['agents'])"` |
| 2 | ~~`projects.json` repo→project lookup is ambiguous~~ — **RETRACTED, was never a defect.** `CleanExpo/Pi-Dev-Ops` legitimately carries two Linear projects (`pi-dev-ops`, `margot`). Every `id` value is unique and both consumers key on `id`, never `repo`. See the routing section | `python3 -c "import json;p=json.load(open('config/harness/projects.json'))['projects'];i=[x['id'] for x in p];print(len(i),len(set(i)))"` — the two numbers must match |
| 3 | ~~Four `.claude/skills/*/SKILL.md` missing~~ — **FIXED 2026-08-18.** Added as symlinks to the `.agents/skills/` originals, matching the existing `skybridge` convention. Six routes now resolve | `ls -la .claude/skills/` |
| 4 | ~~`HERMES.md` is **missing**, cited as Launch Crew governance~~ — **RETRACTED 2026-08-30.** The file is genuinely absent, but it is not governance and nothing depends on it: its only reference is one entry in an opportunistic inventory glob in `skills/launch-project-audit/SKILL.md`. Launch Crew governance is `skills/launch-charter/SKILL.md`, which exists | `git grep -n 'HERMES\.md'` |
| 5 | `app/server/routes/webhooks.py` is by far the largest route module and breaches the 300-line convention, along with most of `routes/`. The old row's other two counts were wrong — `mission_control.py` has since dropped under the ceiling — and "four files" repo-wide understated it by two orders of magnitude. The ceiling is now enforced for Python as a ratchet, not a hard limit — existing files are grandfathered in `.github/file-length.baseline.txt`; CI fails on a new file over 300 or a baselined file that grows. Covers `.py`, `.ts` and `.tsx`. Count it, never read a count from here | `python3 .github/scripts/file_length_lint.py` |
| 6 | ~~`Monorepo CI` on `main` red since 2026-08-14~~ — **RETRACTED 2026-08-30.** The claim was two weeks stale when checked: `main` had been green for many consecutive runs, and the most recent failure long predated the date the row named. The workflow's display name is also `CI`, not `Monorepo CI`. CI health rots by the hour — run the command, never trust a pasted verdict here | `gh run list --workflow ci.yml --branch main` |

Do not paste per-file line counts into this document again. They were wrong in every row of the
previous version — one claimed ~214 lines against an actual 1292. Run `wc -l` instead.

## Non-negotiables

**POLICY — Surface-treatment prohibition (RA-1109 — see the note below before concluding this
citation is stale).** A feature is not shipped until the
user-visible outcome is demonstrable. HTTP 200, clean types, and green lint are not shipping.

Reject on sight: `.catch(() => {})` on a user action; a button that logs `ok` and never updates
the UI; "200 so it works" without an end-to-end click-test on the live deploy; a 3-second toast as
the only feedback for a long action; a label overstating what the action did.

Require: every write action produces an immediate UI state change or a subscribable progress
surface; anything over 2 s gets a live progress surface, not a toast; destructive actions get
confirm plus success/undo or an actionable error; spawn actions get an inline log stream or a link
to watch it. `.github/PULL_REQUEST_TEMPLATE.md` carries the nearest thing to a gate — a
"Sandbox testing" URL and a "Manual smoke test of changed feature" checkbox. It has NO
"Manual verification path" section; that heading, cited here until 2026-09-01, appears
nowhere in the file (`grep -n "Manual verification" .github/PULL_REQUEST_TEMPLATE.md`).
Both are unenforced checkboxes an author ticks, not a check that can fail.

The RA-1109 citation is **correct but looks wrong**, so do not "fix" it. That ticket's own title
and description are about `@next/bundle-analyzer` bundle ceilings, it is Done, and it sits in the
RestoreAssist project — yet `feat(process): RA-1109 hardwire prevention of surface-treatment merges`
(PR #57) and `fix(dashboard): RA-1109 remove .catch swallowers` (PR #130) were both filed under it.
The number is right; the ticket is inconsistent with itself. The **enforcement gate** is a different
ticket again: RA-1154, PR #58, which built `.github/workflows/smoke_surface_gate.yml`. That gate has
its own defect — it checks that `.github/smoke-surfaces.json` was touched, never that the new
surface was declared (RA-7398).

**POLICY — Model routing (RA-1099).** Opus is reserved for the roles in `OPUS_ALLOWED_ROLES` — as of
2026-08-30 `planner`, `orchestrator`, `adversary` and `portfolio`, not the two this file claimed for
months. `adversary` is deliberate (RA-1743): the pre-push review gate needs genuine model diversity
against the Sonnet generator/evaluator. Every other role uses Sonnet or Haiku. Read the set, do not
trust this sentence — enforcement lives in code, not in a config file:

- `app/server/model_policy.py` — `select_model()` downshifts opus→sonnet for non-allowed roles and
  logs to `.harness/model-policy-violations.jsonl`
- `app/server/config.py:193` — `OPUS_ALLOWED_ROLES`, overridable via `TAO_OPUS_ALLOWED_ROLES`
- `app/server/model_policy.py:153` — `assert_model_allowed()`, called at
  `app/server/session_sdk.py:234` so it raises before the wire

Never pass `model="claude-opus-*"` directly. Budget-tier escalation changes retries, threshold and
timeout — never the model. The plan phase runs on Sonnet by intent: Haiku produced 5%-confidence
plans and prose refusals. Do not regress this.

**POLICY — Evidence.** Ground every progress claim in a tool result from this session. Before
writing "done", "fixed", "green" or "verified", point at the output that proves it. Two corollaries
that have both burned this repo:

- A null result is not evidence until you have proven the check can return non-null. Run a positive
  control. Zero findings from a broken query looks exactly like zero findings from a clean system.
- Counting the shape of a thing is not measuring its contents. A permissions audit describing 96
  RLS-off tables says nothing about exposure until you count the rows in them.

## Sandbox and scope

1. **Sandbox first.** Iterate in a worktree or `/tmp/pi-ceo-workspaces/` clone, never the root
   checkout. **POLICY (founder, 07/11/2026):** pushing a feature branch and opening a PR are routine
   once `pr-release-gate` passes on the exact head; do them without waiting to be asked. Only a
   merge to `main`, production, spend, secrets and destructive actions wait for Phill. "Stage the
   diff and stop" was the old rule and is what kept work sitting unshipped.
2. **File a Linear ticket for every discovery**, routed by `config/harness/projects.json`. Never
   file findings about another repo into Pi-Dev-Ops's own project.
3. **Smoke-test before committing:** `py_compile` on edited Python, `npx tsc --noEmit` on edited TS,
   probe changed endpoints, trigger changed workflows and wait.
4. **Report failures honestly:** name the error class and source line, then file a follow-up.
   Never dress a failure as "still running" and never retry silently.
5. **Skill-injection hooks are advisory.** They fire on patterns, not task context. When off-task,
   say so in one line and ignore. Never let them drive scope creep.
6. **POLICY — Finishing one item is not a stop signal (founder directive, 28/09/2026).** Carry
   straight on to the next safe item already on the handoff, ticket or backlog you were given, and
   stop only when that backlog is exhausted, a gate blocks every remaining thread, or Phill says
   stop. This does not license new scope nobody asked for, and the pause list below still binds.

Pause immediately for an explicit stop word, or for any decision requiring a human: branch-strategy
change, secret rotation, destructive migration, new service provisioning.


## More, on demand

These sections moved, word for word, to `docs/agent/claude-reference.md` so they no longer load into every session. Open that file when your task touches one of them:

- Identity
- What this repo does
- Command surface
- Conventions
- Operational facts worth keeping
- Observability
- Autonomy and kill switches
- Linear routing
- Sub-agent doctrine
- Keeping this file honest

Rule for this file: no fact without a re-derivation command, and fix contradictions in the same PR (full text under "Keeping this file honest").

<!-- TRD-INTEGRATION-START -->
## Mandatory Truth, Research & Deliver gate
Before declaring factual reports, training, scopes, reviews or research verified, invoke the `trd-truth-research-deliver` skill in this repository. Collect original evidence, independently challenge with Claude and JEV, and obtain a PASS from the trusted executable gate before release. HOLD/BLOCK is not release-ready. Do not invent source facts or reviewer attestations. See `.trd/README.md`.
<!-- TRD-INTEGRATION-END -->

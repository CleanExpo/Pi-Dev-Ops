# pi-dev-ops — agent reference (loaded on demand)

Moved verbatim from `CLAUDE.md` on 19 Dec 2026 to keep the always-loaded file under Anthropic's 200-line target. Nothing here was rewritten. `CLAUDE.md` still holds the commands, gates and hard boundaries.

## Identity

- **Repo:** `CleanExpo/Pi-Dev-Ops` (`git remote -v`)
- **Canonical checkout:** `/Users/phillmcgurk/Pi-Dev-Ops` — the main worktree (`git worktree list`)
- **Aliases seen in tickets:** "Pi DevOps", "Pi-CEO Dev Ops"

Other directories matching `pi-dev-ops*` on this machine are worktrees, Hermes profile copies, or
scan output. Only the path above has the `origin` remote. Do not edit the others.

**A second repo is load-bearing here and is NOT this one.** `CleanExpo/skills-library` — private,
checked out as `~/.claude` on each machine — holds the estate-wide skills: `pr-release-gate`,
`/spm`, swarm review, `estate-sync`. Three sections below reference it. It is `skills-library` in
`config/harness/projects.json` (added 2026-09-02, RA-7406), so route findings about it there.
Before filing anything against a path, check which repo actually holds it: `find . -name <file>`
returning nothing here usually means it lives in the library, not that the file is missing.

## What this repo does

Converts a GitHub repo URL plus a plain-English brief into an autonomous Claude Code session.
Generator and evaluator run through `claude_agent_sdk`. `TAO_USE_AGENT_SDK=0` raises at startup
(`app/server/config.py:291`) — the SDK path is the only supported mode.

| Layer | Tech | Location |
|-------|------|----------|
| Frontend | Next.js `^16.2.3`, React `^19.0.0`, Tailwind `4.1.9` | `dashboard/` |
| Backend | FastAPI, Python `>=3.11` (`pyproject.toml`) | `app/server/` |
| Routes | 8 modules | `app/server/routes/` |
| MCP server | Node, `@modelcontextprotocol/sdk` | `mcp/pi-ceo-server.js` |
| TAO engine | Python | `src/tao/` |
| Harness state | JSONL / JSON | `.harness/` |
| Skills | `SKILL.md` files | `skills/` |
| Database | Supabase (PostgreSQL) | `supabase/migration.sql` **and** `supabase/migrations/*.sql` |
| Deploy | Vercel (FE) · Railway (BE) | `dashboard/vercel.json`, `railway.pi-dev-ops.toml` |

Shared packages: `packages/brand-config/` (brand-token SSOT) and `packages/ui/` (shadcn New York
primitives, built with `tsup`). Consume via `"@unite-group/ui": "file:../packages/ui"`.

**Public contract:** `app.server.main:app` is the FastAPI instance. The Dockerfile and Railway
both reference it; `main.py` re-exports `app` from `app_factory`. Never break this import.

Re-derive: `python3 -c "import json;d=json.load(open('dashboard/package.json'));print(d['dependencies'])"`

## Command surface

| Command | Purpose | Claude Code | Codex | Shared docs |
|---|---|---|---|---|
| `/judge` | Read-only challenge gate — decides *whether to build*. Scores out of 100. Never implements. | `.claude/skills/judge` → symlink to `.agents/skills/judge` (defect 3 fixed) | `.agents/skills/judge/SKILL.md` | `.judge/` |
| `/spm` | Decision-grade spec before implementation. Read-only by default. | `.claude/skills/spm` → symlink to `.agents/skills/spm` (defect 3 fixed) | `.agents/skills/spm/SKILL.md` | `.spm/` |
| `/session-handoff` | Gates the tree via `scripts/handoff-loop.sh`, then writes `docs/session-handoffs/handoff-<ts>.md`. Non-zero exit ⇒ write a BLOCKED handoff naming the failing gate. | `.claude/skills/session-handoff` → symlink to `.agents/skills/session-handoff` (defect 3 fixed) | `.agents/skills/session-handoff/SKILL.md` | `.session-handoff/` |
| `/resume-from-handoff` | Re-runs the same gate, reconciles drift, then resumes. Verification is read-only and mandatory first. | `.claude/skills/resume-from-handoff` → symlink to `.agents/skills/resume-from-handoff` (defect 3 fixed) | `.agents/skills/resume-from-handoff/SKILL.md` | `.resume-from-handoff/` |
| `/plan-to-done` | Writes the whole-project delivery packet (intent → coverage → work packages → release and live checks). Planning only; never builds. **Candidate, quarantined** — not invocable until its evals run and it is promoted via `skills-library`. Routing it uses: `references/model-and-plan-routing.md` (reconciled against code in `docs/plans/idea-to-live/routing-reconciliation.md`). | **not installed** (by design) | package at `docs/plans/plan-to-done-v1.1/plan-to-done/SKILL.md` | `docs/plans/idea-to-live/` |

Planning inputs are layered, not stacked side by side: method (plan-to-done, `/spm`) → portfolio
(NEXUS-RELEASE-HARNESS) → track (e.g. `docs/plans/mission-control/`) → pathway (`docs/plans/idea-to-live/`).
Classify every new planning input in `docs/plans/nexus-release-harness/adoption.md` before adding files.

`/judge` decides whether to build. `/spm` specifies what to build. `/session-handoff` records what
happened. `/resume-from-handoff` picks it back up. Distinct from `tao-judge`, which scores
loop termination, not whether work should start.

Handoff rules: never claim tests passed unless they ran; never claim something shipped without
commit/push/merge evidence; never claim a process is running without checking; always give the
next agent a first command.

## Conventions

- **Python:** snake_case, type hints on every function, `logging.getLogger()`, structured JSON via
  `_JsonFormatter`.
- **TypeScript:** strict, no `any`, named exports, interfaces over types.
- **Commits:** Conventional Commits. **Branches:** `feature/{ticket}-{desc}` or `fix/{ticket}-{desc}`.
- **Size:** functions under 40 lines, files under 300. The file limit is enforced for `.py`,
  `.ts` and `.tsx` by `.github/scripts/file_length_lint.py`, in the `Size gates (file +
  function length)` CI job — ruff has no file-length rule, so it cannot live inside ruff. It ratchets: files already
  over are grandfathered in `.github/file-length.baseline.txt`, and CI fails only on a new file
  over the limit or a baselined file that grows. Extract when you edit one, then `--update` to
  ratchet the baseline down. Never raise an entry to get green. Two things are exempt rather
  than baselined: tracked build output (`/dist/`), which nobody authors, and
  `remotion-studio/src/compositions/`, where a composition is one declarative animation
  timeline and splitting it helps no reader. `remotion-studio/scripts/` is ordinary code and
  stays governed. The run prints the exempt paths, so check that line before concluding a
  file is covered. The 40-line **function** limit is enforced the same way by
  `.github/scripts/function_length_lint.py` (Python only — it walks `ast`). Ruff's
  `PLR0915` is not that rule: it counts statements, catching 10% of this repo's
  over-40-line functions at its default, so it was rejected rather than adopted —
  re-derive with `function_length_lint.py --report`.
  **Run both gates AFTER `git add`.** They enumerate via `git ls-files`, so a
  brand-new file is invisible until staged: the gate prints "passed" locally and
  then fails in CI on the file you just wrote. `git add -N` is enough. This is
  the same blindness that once hid `file_length_lint.py`'s own `main()` from
  itself, and it recurred on 2026-08-31 with `mesh_dispatch_service.py`.
- **Security:** bcrypt passwords, parameterised queries, CSP headers, no secrets in code. Run
  `detect-secrets scan` pre-commit.
- **Content:** no first-person business voice (we/our/I/us/my), no AI filler (delve, tapestry,
  landscape, leverage, robust, seamless, elevate). Every paragraph answers a specific question.

## Operational facts worth keeping

These cost real debugging time. Each is a behaviour of an external system, not a preference.

- **`ANTHROPIC_API_KEY=""`** — the `claude` CLI exports an empty string, which children inherit and
  then fail with 401. Empty is not unset. In Python `os.environ.pop("ANTHROPIC_API_KEY", None)` when
  no explicit key is given. In Next.js `.trim()` it — Vercel appends a trailing newline.
- **`CLAUDE_CODE_OAUTH_TOKEN` fails the Claude lane guard.** `claude setup-token` mints a long-lived
  subscription token for headless use, and it is the right tool on a runner or container. It is a
  refusal on a review host: `scripts/estate/guard_claude_lane.sh:44-51` fails on the variable's
  *presence*, value never read, alongside every other override route — an env-supplied credential
  would make the check self-approving. The lane demands `claude auth status` reporting
  `authMethod == "oauth_token"` **and** `apiProvider == "firstParty"` (`:80-81`), which is an
  interactive `claude login` on the host. Never export it from a shell profile on a machine that
  runs `review_bridge.sh`. `tests/estate/test_bridge_failclosed.sh:52-58` strips it in `clean_env()`
  for the same reason. The guard cannot read plan tier (`:85-90`) — confirm Max via `/status` by eye.
- **`op://` refs** resolve only under `op run --`. `dotenv` reads them literally. Add a Pydantic
  `field_validator(mode="before")` returning `None` for strings starting with `op://`.
- **Rate limiting behind a load balancer** — on Railway/Render/Fly, `request.client.host` is the
  LB's internal IP so per-IP buckets never fill. Trust `X-Forwarded-For` when `_IS_CLOUD`; use
  `request.client.host` locally to avoid spoofing.
- **`asyncio` do-while** — `while True: await sleep(interval)` delays the first run by a full
  interval after restart. Use a short `startup_delay` and log every skipped poll.
- **Cron trigger reset** — `config/harness/cron-triggers.json` `last_fired_at` reverts to committed values on
  Railway redeploy. Use `abs()` in the debounce check and fire overdue triggers within 10 s of boot.
- **GitHub `pull_request` path filters read the WHOLE PR diff, not the pushed commit.** A job with
  `paths:` re-runs on every commit of a PR whose base→head diff touches a filtered path, even a
  commit that touches nothing relevant. Established on 2026-09-01: `e2208b52` changed only
  `CLAUDE.md`, matches no filter in `pgtap-pilot.yml`, and this branch is not in that workflow's
  `push.branches` — yet `rls-assertions` ran. Two consequences, opposite in sign: **protection is
  per-PR**, so a filter gap is survivable while other files in the same PR pull the job in — which
  is how the missing `supabase/migration.sql` entry hid for months — and **CI cost is per-commit**,
  so a docs-only push re-runs the whole matched set. Neither is guessable from the workflow file.
- **Anthropic docs redirects** — `docs.claude.com` → `platform.claude.com`/`code.claude.com`. Any
  `httpx` fetcher needs `follow_redirects=True`.
- **`_sessions` is in-memory.** Persist status to disk after every state change: write to `.tmp`
  then `os.replace()`. Terminal states are GC'd after `TAO_GC_MAX_AGE` seconds
  (`config.py:230`, default `14400` = 4 h).
- **Path traversal** — `_safe_sid()` (`app/server/persistence.py:28`) strips non-alphanumerics from
  session IDs before any file-path use. **Webhook HMAC** — `hmac.compare_digest()` for GitHub and
  Linear signatures. The `pidev/` skip is at `app/server/routes/webhooks.py:187`.
- **Recursive self-modification guard** — the webhook handler skips refs containing `pidev/` when
  the repo is `CleanExpo/Pi-Dev-Ops`. Removing this produced 43 zombie branches on 2026-04-17.
- **Workspace isolation** — `TAO_WORKSPACE` must live outside any parent git repo (e.g.
  `/tmp/pi-ceo-workspaces`), or git uses the outer `.git` and pushes to the wrong remote. Plant a
  stub `CLAUDE.md` at the workspace root so Claude's upward search cannot inherit this file.
- **`Path("~").expanduser()` is `/` when `HOME=/`**, which this repo's own dev container sets. A
  path allowlist that expands `~` then does `prefix.rstrip("/") + "/"` gets `"/"` — and every
  absolute path starts with `"/"`, so the allowlist matches everything and stops constraining
  anything, silently. It voided the tmux `cd` sandbox and CI could not see it, because CI has
  `HOME=/home/runner` and no test set the variable. Any test over a guard that reads `HOME` must
  set it explicitly and vary it (`tests/swarm/test_tmux_validator_home.py`).
- **A prefix check is only as good as what it compares.** `swarm/path_allowlist.py` canonicalises
  both sides (`~` expanded, `.`/`..` collapsed) before comparing, because raw text let
  `/tmp/../var/log` pass as "under `/tmp`" and then run in `/var/log`. Use `os.path.normpath`,
  never `Path.resolve()`: resolve touches the filesystem and follows symlinks, so the verdict
  starts depending on what exists and on links an attacker may control.

## Observability

`app/server/supabase_log.py` is the single write path for server-side Supabase events. All writes
are fire-and-forget — observability failures must never block the pipeline.

Adding a logger means adding the matching idempotent `CREATE TABLE IF NOT EXISTS` in the same PR.
**New tables go in a dated file under `supabase/migrations/`, not in `supabase/migration.sql`** —
that is where every table since 2026-05 has landed. `migration.sql` is the base schema and is
still applied first; see the sequencing note below.

Re-derive the current table set across ALL THREE locations:

```bash
grep -hoiE 'create table (if not exists )?[a-z_."]+' \
  supabase/migration.sql supabase/migrations/*.sql mesh/schema/*.sql | sort -u
```

Every path is load-bearing, and the list has been wrong twice for the same reason. It first read
`migration.sql` alone and returned **16 tables against an actual 49**, so two thirds of the schema
were invisible to the one command this file offered for checking. Adding `supabase/migrations/*.sql`
fixed that and left `mesh/schema/*.sql` out — the four `mesh_*` tables, live in production, cited
by ADR-008 as the schema of record, and **65 against 69** on 2026-09-01. A re-derivation command
that quietly under-reports is worse than no command, because it looks like verification; a fix that
closes one omission and not its siblings is the same defect with better cover.

The general lesson, which cost a CI gate the same way on the same day (`pgtap-pilot.yml` applied
one migration of seventeen, and separately never triggered on the base schema it applies): when a
command or a gate enumerates inputs, enumerate what it MUST read and check the list against that,
rather than patching the one omission somebody happened to trip over.

Do not maintain a hand-written table list here. The previous version carried one that disagreed
with the migration file in both directions.

**Nothing in this repo applies a migration to production. It is a manual step, and it stopped on
2026-08-14.** Established 2026-09-01 from Supabase's own ledger, not inferred. Two consequences
that look like bugs until you know this:

- **Seven migrations dated after 2026-08-14 have never been applied.** Their tables do not exist
  in Pi CEO, and code touching them does not crash — `supabase_log` reads return `[]` and writes
  return `False`, each with a log warning — so the feature is present and silently does nothing
  (RA-7403).
- **Four migrations WERE applied whose files are not in this repo**, including `nexus_mesh_0002_rls`
  (2026-06-11). That is why `mesh/schema/0001_nexus_mesh.sql` could create policies without ever
  enabling RLS and still be correct in production: a second migration did it, and `mesh/schema/`
  contains only `0001`. Schema authored outside version control is the mirror of the first problem.

CI never touches a live project — `ci.yml` builds against `https://stub.supabase.co` and
`pgtap-pilot.yml` against `localhost`. There is no `supabase/config.toml`. Do not assume a merged
migration is live; the daily `Schema Drift` job (RA-7399) is what reports the difference, and it
needs `SUPABASE_DB_URL` to run at all.

Re-derive the ledger, which is the authority on what was actually applied. It is an MCP call, not a
shell command, so the two halves below are separate:

```text
mcp__Supabase__list_migrations(project_id="zbryrmxmgfmslqzizsto")   # 13 entries, last 20260814044712
```

The repo half is fully mechanical. It DERIVES the "seven never applied" count instead of asserting
it, needing only the last applied version from the ledger above:

```bash
ls supabase/migrations/ | awk '{d=$0; gsub(/[^0-9].*$/,"",d); if (substr(d,1,8) > "20260814") print}'
```

The other direction cannot be fully mechanised, and the attempt is worth keeping because the
discrepancy is itself the finding. Save the ledger's `version name` pairs to `ledger.txt`, then:

```bash
norm() { sed -E 's/^[0-9]{8,14}[a-z]?_?//; s/_?[0-9]{8,14}[a-z]?$//'; }
comm -23 <(awk '{print $2}' ledger.txt | norm | sort -u) \
         <(ls supabase/migrations/ | sed 's/\.sql$//' | norm | sort -u)
```

**That prints 7, not the 4 stated above, and the gap is the point.** A ledger name is typed by
whoever applied the migration, so it is not derivable from the filename; three of the seven are
matches no string comparison can make:

| Printed as unmatched | Actually |
|---|---|
| `nexus_mesh_0001` | `mesh/schema/0001_nexus_mesh.sql` — in the repo, outside `supabase/migrations/` |
| `nexus_v1_phase_a_8_tables` | `20260601_nexus_v1.sql`, renamed |
| `phase_c_workspace_resolver_stripe_customer_id` | `20260601_phase_c_workspace_resolver.sql`, renamed |

The other four — `ra_672_gate_checks_timing_columns`, `nexus_mesh_0002_rls`, `ra7014_eval_candidates`
and `ra7216_acceptance_attribution_and_outcome_events` — match no tracked file anywhere
(`git ls-files | grep -i`, with a matching slug as the positive control). Expect 7, subtract the
three above, and re-check the three rather than trusting this table.

**Sequencing — `supabase/migrations/` is NOT self-contained.** Establish this by applying them,
not by reading them; none of it is visible in the files:

- `supabase/migration.sql` must be applied FIRST. `20260830T000000_session_leases.sql` ALTERs
  `sessions`, which only the base file creates.
- The base file needs the **`vector`** extension (`build_episodes.embedding`), so a stock
  `postgres` image cannot apply it — CI uses `pgvector/pgvector:pg15`.
- Roles `anon`, `authenticated`, `service_role` must all exist. `anon` is easy to miss:
  `20260827_continuation_horizons.sql` grants to it and nothing else does.
- A stub `auth.uid()` must exist before any migration runs. `20260512_aip_core.sql` uses it in a
  policy, and Postgres resolves the function at `CREATE POLICY` time, not at first use.
- A stub `auth.users(id uuid primary key)` must exist too. Every `cc_*` table in
  `20260901T000000_backfill_live_tables.sql` declares `founder_id references auth.users(id)`, and a
  FOREIGN KEY needs its target at `CREATE TABLE` time. Supabase supplies this table; a shadow
  database has to fake it. Found by generating the DDL from the live catalog — hand-writing it
  would have hidden the dependency.

`.github/workflows/pgtap-pilot.yml` does all five, applies every migration **and**
`mesh/schema/*.sql`, and asserts over `supabase/tests/pgtap/rls_coverage.sql`. State that
invariant precisely, because an overstated one is the defect this whole section is about: **every
`public` table has RLS AND a policy, except the 9 in the shrink-only baseline, which are exempt
from both checks.** Of those 9, four have RLS off and five have RLS on with no policy. A baselined
table that starts passing must LEAVE the baseline — the file fails on it — so the list only ever
shrinks. Its coverage has been wrong
three times, each the same shape — the job reading a different set of files than it is triggered
by, or than exists:

- Until 2026-08-31 it applied `*pilot*.sql`, one file of seventeen, while triggering on all of
  `supabase/migrations/**`. Sixteen migrations summoned a green tick that had never read them, and
  four tables reached main with RLS never enabled that way.
- Until 2026-09-01 it never applied `mesh/schema/`, so the four live `mesh_*` tables were outside
  the assertion entirely. Applying them found that `0001_nexus_mesh.sql` creates four policies and
  never enables RLS — correct in production only because someone had enabled it by hand, and
  silently insecure on any rebuild.
- Until 2026-09-01 `supabase/migration.sql` was not in `pull_request.paths`, though the job applies
  it. `supabase/migrations/**` does not match it: the directory glob and the singular filename are
  different paths, so the base schema everything is layered on could change with no run.

**The gate asserts over the DECLARED schema, never the live one.** It builds a shadow database from
files in this repo, so anything created straight against production is invisible to it — 20 of Pi
CEO's 57 live tables were, until the 2026-09-01 back-fill. Green means the declared schema is
sound. Measuring the live catalog needs credentials CI does not hold and is a separate job that
does not exist (RA-7396).

## Autonomy and kill switches

`app/server/autonomy.py` polls Linear and creates sessions, every `TAO_AUTONOMY_POLL_INTERVAL`
seconds (default `300` = 5 min). **The poll filter is not
priority-based.** Every executor admits work through one function,
`issue_is_claimable()` in `app/server/autonomy_eligibility.py`: the Railway poller
(`fetch_todo_issues()`, every page), the mesh self-claim and dispatcher
(`mesh_lanes.candidates()`), and swarm intake. The poller claims only status name exactly
`"Ready for Pi-Dev"` **and** label `pi-dev:autonomous` or `pi-dev:machine-ship`, in a
project registered in `config/harness/projects.json`; the mesh build lane also takes
`pi-dev:autonomous` in `Todo`. A prior priority-based filter (`state.type=unstarted` +
`priority<=2`) was replaced because it claimed any high-priority Todo across the workspace.

`claim_refusal()` refuses a ticket with an open blocker, a move to `Pi-Dev: Blocked` in the
last 24 h, two session starts in the last 24 h (the third is parked with
`pi-dev:blocked-reason:repeat-claim`), or any `pi-dev:blocked-reason:*` label. A failed start
is parked Blocked, never re-queued. A ticket whose sessions have spent `TAO_TICKET_TOKEN_CAP`
tokens in total (default 300,000, summed from Supabase session checkpoints) is parked with
`pi-dev:blocked-reason:token-cap`; with no readable ledger (Supabase unset or failing) the
ticket is skipped, so set `TAO_TICKET_TOKEN_CAP=0` to run the poller without Supabase. A failed
session is labelled `pi-dev:blocked-reason:session-failed` before its claim is released. To restart a parked ticket: fix the cause, remove the
blocked-reason label, then move it to `Ready for Pi-Dev`. Re-derive:
`grep -n "def claim_refusal" -A30 app/server/autonomy_eligibility.py`

Three abort axes apply to every TAO loop (`app/server/kill_switch.py`):

| Axis | Env | Default |
|---|---|---|
| Iterations | `TAO_MAX_ITERS` | 25 |
| Cost | `TAO_MAX_COST_USD` | 5.00 |
| Hard stop | `TAO_HARD_STOP_FILE` | `~/.claude/HARD_STOP` — `touch` it to drain in-flight loops without a restart |

Master switch: `TAO_AUTONOMY_ENABLED=0`. Distinct from `swarm/kill_switch.py`, which is a per-bot
`/panic` flag.

`/health` must surface real state: whether the loop will fire next tick, the timestamp of the last
successful tick, and `linear_api_key: bool` — without the key `autonomy.py` skips every poll while
`/health` still returns 200.

**Always-on means Railway + Vercel + GitHub Actions only.** If a step needs a Mac awake or a local
process, it is not autonomous.

## Linear routing

`config/harness/projects.json` is canonical. **Route on `id`, never on `repo`.** `id` is unique
across every entry; `repo` is not — `CleanExpo/Pi-Dev-Ops` deliberately carries two Linear
projects (`pi-dev-ops` and `margot`), so a repo-keyed lookup would silently pick one. This is
already how the code works, and it is correct:

- `mcp/pi-ceo-server.js:313` — `resolveProjectRouting()` matches `p.id === project_key`
- `app/server/autonomy.py:82` — the poller iterates every entry, so both projects get polled

The previous version of this file described the lookup as repo-keyed. It never was.

Primary team/project for this repo: team `a8a52f07-63cf-4ece-9ad2-3e3bd3c15673`, project
`f45212be-3259-4bfb-89b1-54c122c939a7`. Ticket format `RA-xxx`.

Re-derive the full table:

```bash
python3 -c "import json;[print(f\"{p['id']:<22}{p['repo']:<38}{p.get('linear_project_id')}\") for p in json.load(open('config/harness/projects.json'))['projects']]"
```

**PR versus ticket:** discovered during smoke, audit or review → ticket. In scope for the session's
stated goal, or launch-critical → PR. When in doubt, ticket.

## Sub-agent doctrine

Keep one warm, named specialist per domain per session and resume it for follow-ups rather than
re-spawning. The main thread coordinates; noisy collection (grep sweeps, bulk reads, web fan-out)
goes to throwaway children that return distilled verdicts. Standing specialists here:
`backend-pi-fastapi`, `ops-railway-pi`. Names freeze at spawn and must still be accurate at
resume #8. A domain change means a fresh agent, always.

## Keeping this file honest

This document was rewritten on 2026-08-18 after an audit found twelve false claims in it, including
a wrong canonical path, a table of twelve file line-counts where eleven were wrong, and four
documented command routes pointing at files that do not exist. The failure mode was accumulation:
each session appended without re-checking what was already there.

Rules that prevent the recurrence:

1. **No fact without a re-derivation command.** If it cannot be checked by a command, mark it POLICY.
2. **No copied measurements.** Line counts, table lists and version numbers rot within days. Name
   the command instead of pasting its output.
3. **Delete on contradiction.** If a check disagrees with this file, fix the file in that same PR.
   Leaving both is how the whisper stack forms.
4. **Append only after reading.** New sections must be checked against existing ones for duplication.

---
name: senior-harness
description: Use before substantive project work that requires governed discovery, delegation, verification, or recovery from repeated failure.
allowed-tools: Read, Grep, Glob, LS, Bash
---

# Senior Harness

Put the control contract above the Lead LLM. The model may discover, propose, route, and report; it
may not expand authority, accept its own work, repeat a failed pathway, or promote a capability.

## Usage

In trusted Pi-Dev-Ops sessions, project lifecycle hooks run the setup driver before mediated local
tools. The first user prompt is frozen byte-for-byte as the primary objective; later prompts are
subordinate until a new task starts. The receipt binds the Git worktree, exact HEAD and dirty-state
digest, this driver, and the installed `senior-harness`, `model-router`, and `unlazy` skill folders.
It also executes the provider-neutral router and binds its `RoutingRequest` and `RouteDecision`, then
requires Unlazy as the downstream decomposition, gate, integration, and receipt controller.

Parallel-first enforcement activates only when a cryptographically verified signed dispatcher is
installed and proves cancellation, isolation, and capacity. This slice ships no such dispatcher, so
adapter JSON and hook presence cannot activate that policy. Use host-authorised parallel agents
directly when available, with Unlazy ownership and independent verification; do not claim the startup
hook admitted or controlled those workers. Grill interactions never receive an early dispatch instruction.

Install the same control stack into all three skill discovery roots with:

```bash
bash skills/senior-harness/scripts/install_senior_harness.sh
```

Add `--dry-run` to print the exact plan without changing anything. The installer refuses to
replace a real directory it did not make and rolls every change back if any root fails, so a
partial install cannot leave the three roots on different control stacks.

Claude's three slots under `~/.claude/skills` are real local copies, not links (RA-9087). The
claude-stable launcher's startup check (`~/.local/share/claude-stable/startup-preflight.py`)
refuses to start Claude unless `senior-harness` there is a local directory, and refuses any link
under `~/.claude/skills` that reaches an external drive, so an unmounted drive can never remove
the safeguard. Each copy carries a `.pi-dev-ops-installed-copy` marker naming its source checkout
and commit; `run_setup_driver.sh` imports `app.server` from that source. The installer replaces a
copy only when the marker is present or the folder already matches the source, and reports an
up-to-date copy as `CURRENT`. Do not turn these slots back into links: Claude will refuse to start.

A link that already resolves to another copy is live, so the installer refuses (exit `3`) to move
it and names both copies. Find out why it points there first. `--move-live-links` allows the move,
but never away from a Git checkout with uncommitted changes, from a copy its checkout ignores,
from a checkout with files hidden from `git status`, or from one Git cannot inspect.

On the MacBook the live copy of `senior-harness` is `~/.claude-worktrees/pdo-live-main`, the only
checkout its three links may point at (recorded 30/11/2026, RA-8715). `scripts/live_sync.py` owns
moving that copy: when main has green CI it proves the commit in a throwaway staging checkout beside
the real live copy, moves the live copy, proves it again, and returns to the old commit on failure
(or reports `ROLLBACK FAILED` and keeps your file, if one changed meanwhile and Git refuses). It
records the last commit that passed; a run that finds another commit there proves it or goes back.
It stops, changing nothing, if Claude's slot is neither a link to the live copy nor an installed
copy of it, or the live copy has local changes. When Claude's slots are installed copies of the live
copy, each run that leaves the live copy on a proved commit refreshes them to that commit.
Add `--dry-run` to stop after the staging proof. Use it, not the installer, to update that copy.

This aligns `senior-harness`, `model-router`, and `unlazy` under `~/.codex/skills`,
`~/.claude/skills`, and `~/.agents/skills`. Codex and Claude have lifecycle-hook adapters; the
Agents root is discovery-only unless its host separately proves a lifecycle adapter.

Ownership: Pi-Dev-Ops owns `senior-harness`, `model-router`, and `unlazy` (decided 28/11/2026).
The receipt binds the three folders as one control stack, so they live and change together here.
No other repository may track copies of them in a skill root. The skills-library checkout at
`~/.claude` must ignore `skills/senior-harness`, `skills/model-router`, and `skills/unlazy` (no
trailing slash, so the rule matches a link or a folder). The installer refuses, with exit `3`, any slot that
an enclosing Git checkout tracks or does not ignore, because a later pull there could re-vendor,
overwrite, or delete the slot. A real folder the installer did not make is not removed for you:
move it aside, then rerun the installer.

Lifecycle hooks invoke `scripts/run_setup_driver.sh`. The runner prefers an explicit
`SENIOR_HARNESS_PYTHON`, then the canonical checkout's `.venv`, then ambient `python3` when it is
version 3.10 or newer, then the versioned names `python3.14` down to `python3.10` on PATH (macOS
ships `python3` as 3.9, so a newer interpreter is often installed only under its versioned name).
The runner also puts the Pi-Dev-Ops checkout on `PYTHONPATH` so the driver can import
`app.server`: it walks up from the script's real location, then tries `SENIOR_HARNESS_REPO`,
`~/Pi-Dev-Ops` and the `pi-dev-ops-mods` plugin copy. A plain copy of this skill therefore still
works while a checkout exists. If the harness cannot run at all (no interpreter, a missing import,
a crash or a timeout), tool use fails closed, while prompt submission and session start warn and
let the prompt through, so a broken install never locks the operator out of typing. A deliberate
denial from a working driver blocks on every event.

Run the same driver explicitly from any Git project when hooks are unavailable or untrusted:

```bash
bash ~/.codex/skills/senior-harness/scripts/run_setup_driver.sh start \
  "<literal request>" --project "$(git rev-parse --show-toplevel)" --surface codex
```

Use `--surface claude` or `--surface vscode-openrouter` for the other hosts. Exit `0` plus a
`startup-admitted` JSON receipt proves deterministic startup only. It never grants mutation,
business, financial, privacy, deployment, or irreversible authority.

Explicit skill invocation also remains available when automatic triggering is uncertain:

```text
Codex:      $senior-harness <literal request>
Claude:     /senior-harness <literal request>
```

Locate the canonical source, then create the immutable intake envelope from any project:

```bash
bash ~/.codex/skills/senior-harness/scripts/run_setup_driver.sh contract where
bash ~/.codex/skills/senior-harness/scripts/run_setup_driver.sh contract intake "<literal request>" --horizon-required
```

Claude Code uses the same path under `~/.claude/skills/`. Do not assume the active project contains
Pi-Dev-Ops scripts.

Use `--horizon-required` for strategic, architectural, multi-project, product, or repeatedly stalled
work. Omit it for routine bounded work. Exit `0` plus valid JSON is an intake receipt, not execution
proof.

Project hooks cover normal trusted Codex/Claude lifecycle paths. Codex hosted or specialised tools,
Claude `--bare`/`--safe-mode`, disabled or untrusted project hooks, direct shells, and other hosts can
bypass them. Never claim universal interception; use the explicit driver and downstream scheduler
gate on those surfaces.

The hooks mechanically require a valid startup receipt before the first mediated local tool and keep
injecting the frozen objective afterward. In a `/grill-me` or `/grill-with-docs` interaction they
fail closed: only evidence discovery and receipt-bound machine transitions may run; edits, pushes, deploys, sends,
and worker dispatch are denied. Outside a Grill, existing host/repository policy still controls generic
mutations. `guard-dispatch` rejects every Grill delivery move until a confirmed shared-understanding
session is supplied and continues rejecting mutating moves until a trusted authority adapter exists.
The mediated model lane cannot submit `answer` or `confirm`; those human decisions must be entered by
the operator outside the model-controlled tool lane against the receipt-bound state path.

Recovery is deliberately asymmetric. A missing or invalid session receipt may still admit exact,
read-only discovery tools such as `Read`, `Grep`, `Glob`, `ToolSearch`, web search, and the named
read-only Exa tools, with an explicit zero-authority warning. Mutation, provider, worker, browser
computer-use, send, and deploy tools remain denied. Installed Harness control digests are strict at
startup and the first tool. After a normal delivery session has admitted its first tool, later
Harness-code drift is surfaced as stale-control evidence rather than denying the whole session;
normal host and repository policy still decides generic tools, and a fresh session is required to
produce new control-code evidence. Grill interactions continue revalidating project and control
bytes on every tool, with recovery reads as the only carve-out.

A session whose shell has left Git is not locked out. Outside Git, two Bash commands are
allowed, each only when it is the whole command: `cd "<CLAUDE_PROJECT_DIR>"` (the exact string
the deny message prints), and `cd <path>` or `cd "<path>"` where the path is absolute, has no
`..`, contains no `$`, backtick, `~`, `!`, quote, backslash, `; & | < > #`, brackets, braces or
glob characters (an unquoted path also has no spaces), and Git itself reports it as inside a
work tree. Either `cd` grants no authority: once back inside Git, the normal startup checks run
again. Anything else, including `cd` chained with another command, stays denied.

Governed Grill-Me entry, and the authority its receipt withholds, is specified in [`references/grill-contract.md`](references/grill-contract.md).

## 1. Ground

Preserve the literal request verbatim. Inspect repository instructions, current state, project
history, authoritative connectors, conversations, skills, tests, and vendor sources before proposing
new machinery. Keep the current user instruction above portfolio goals. Record inferred outcomes with
provenance, confidence, and `authorization_status: proposal`.

**Complete when:** the literal request is the only automatically authorised scope, source coverage
and missing sources are visible, and every inference remains a proposal.

## 2. Horizon

For horizon-bearing work, create a linked graph of 15–20 meaningful state transitions, not a list of
predictions or filler research steps. Every move needs a state delta, owner, prerequisites, evidence,
confidence, counter-case, value, cost, reversibility, observable trigger, expiry, status, and authority.
Discovery may broaden topically, but each scan run remains bounded by a question, source/privacy
allowlist, spend, retention, value-of-information threshold, and stop condition.

The normative machine contract and lifecycle rules are in
[`references/control-contract.md`](references/control-contract.md); load them whenever creating,
validating, retrying, accepting, or promoting a Senior Harness task.

**Complete when:** the deterministic checker proves the graph is acyclic, structurally distinct,
within its node and branch limits, and has a longest state-bearing path of 15–20 moves when required;
an independent verifier has rejected semantic filler.

## 3. Admit

Keep Horizon advisory. It cannot dispatch, edit, spend, deploy, publish, migrate, delete, or accept.
Only evidence-backed moves inside the literal request may enter delivery automatically. Any inferred,
business, ethical, financial, privacy, or irreversible decision stays a proposal until existing policy
or the human grants the specific authority.

**Complete when:** every execution move names the authority it would require, remains a proposal until
an external trusted runtime authenticates that authority, and no Horizon move connects directly to
execution. Schema v1 deliberately cannot approve mutations from request text alone.

When Pi-CEO is the consumer, load
[`references/admission-enforcement.md`](references/admission-enforcement.md) before configuring,
issuing, consuming, resuming, restoring, or promoting an enforce-mode admission. Production stays
`off` or `observe` until the external signer, function-only database roles, dedicated consumer token,
public key ring, revocation route, and live accept/replay evidence all exist.

## 4. Route

Call `skill.model-router` for each admitted executable node and for its verifier. Translate capability
floors through existing provider seams; never add a model ladder here. Give the admitted dependency
tree, file ownership, gates, integration, and exact-candidate proof to `skill.unlazy`. In Claude Code,
use `/spm` as the terminal builder when its isolated pipeline and human gates apply. Reach canonical
specialists by logical skill ID; do not copy their prompts.

Use specialists deliberately:

- `judge` challenges a new build or architecture before implementation.
- `storm` gathers public evidence when repository evidence cannot answer the question.
- `wayfinder` maps genuinely foggy pathways; skip it for an already precise task.
- an independent technical arbiter resolves evidence conflicts after specialist experiments.

**Complete when:** every ready node has a schema-valid route, disjoint ownership or a single integration
owner, bounded parallelism, executable gates, and a verifier independent from its builder.

## 5. Break spin

Fingerprint the route decision, immutable input digest, problem, method, tool path, order-normalised
source set, and model class before dispatch. Record the hypothesis, but exclude its free-text wording
from the fingerprint so paraphrasing cannot create a new pathway:

```bash
bash ~/.codex/skills/senior-harness/scripts/run_setup_driver.sh contract bind-attempt CONTRACT.json ATTEMPT.json
```

The binding command derives the input digest and stable route handle from the frozen task, then emits
the fingerprint; caller-supplied relabels fail lint. Reject a repeated fingerprint before spending model work. After two distinct failed attempts on one
problem, or five minutes without new authoritative evidence, stop the pathway. Open an uncertainty
case, dispatch at least two independent specialists using materially different evidence or methods,
and give the evidence packet to an arbiter who is neither specialist. Only unresolved authority or
business decisions reach the human.

**Complete when:** the stopped route cannot dispatch again, new attempts differ materially, and the
uncertainty case names its specialists, arbiter, evidence, experiment, and resolution criterion.

## 6. Prove and learn

Read `references/prove-and-learn.md` for step 6: contract lint and ready, the hard-stop rules, promotion requirements and the terminal statuses.


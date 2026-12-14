# Model routing (founder rule, 13/12/2026)

Read this before planning work or handing any of it to another model. `~/.claude/CLAUDE.md`
points here from its Orchestration section (kept short there to stay under the size cap
checked by `tests/test_context_entrypoint.py`). Ticket: UNI-3945.

Only these models exist on our plans (checked 13/12/2026; recheck before naming a new one):
Claude `claude-fable-5-2`, `claude-opus-5-5`, `claude-sonnet-5-5`, `claude-haiku-5-5`
(effort low / medium / high / xhigh / max). Codex `gpt-6.3-astra` (needs codex-cli 0.177.3+;
not on the PC yet), `gpt-6-sol`, `gpt-6-luna` and the older ids in `~/.codex/models_cache.json`
(effort low to ultra; luna to max). All run on subscription logins only.

- **Orchestrator: `claude-opus-5-5` (this session).** Planning, architecture, briefs,
  verification and the final report. Never delegated.
- **Hard implementation: Codex `gpt-6.3-astra`, effort `high`.** Self-contained work where
  correctness matters: tricky logic, maths, edge cases, anything Tier 1.
- **Routine implementation: Codex `gpt-6-sol`, effort `medium`.** Boilerplate, simple tests,
  renames, formatting.
- **Read-only help: Claude subagent on `claude-haiku-5-5`** (`claude-sonnet-5-5` when the
  reading needs judgement). Searching the codebase, reading docs, summarising files.
  Never writes code.
- **Review: a different model family from the writer.** Codex-written code is reviewed by
  Claude; Claude-written code is reviewed by Codex. The codex review lane runs
  `gpt-6.3-astra` for every tier (UNI-3954); set `CODEX_REVIEW_MODEL=gpt-6-sol` only when the
  ChatGPT allowance runs short, and say so on the card. The release-gate rules in CLAUDE.md
  still apply.

## Partner and parallel models (founder, 13-14/12/2026, UNI-3971)

Phill, 13/12/2026: "I think the 2 of you are and will be much better than you trying to do
everything". Phill, 14/12/2026, after two sessions still worked alone: "I know what you should be
doing, my question is why are you not". This is the canonical text. CLAUDE.md carries the short
form. Session memories may only point here, because memory is stored per working folder and a
new session never loads another folder's memory.

- **Design:** before the build, GPT-6.3-Astra challenges the design. A second model family does
  the same at the same time. Ask both the premise question too: "is there a simpler or
  different fix for the real goal?"
- **Discovery:** before every verdict round, discovery_sweep.py runs on the current head. At
  least two model families must answer. A sweep with one family is not a sweep. A sweep that
  backed a FAIL verdict cannot back the next round. Until independent_review.py enforces
  this (UNI-3971, staged), read `lanes_with_report` in the discovery record yourself before
  every verdict round. If fewer than two families answered, add a second family before the
  round: fix the dead lane, or on the Mini use the parallel Claude reviewer described below.
- **What counts as a family:** the vendor behind the model. GPT-6.3-Astra, gpt-6-sol and the
  codex review lane all run on the same codex CLI and ChatGPT account. They are one family
  (OpenAI). Astra plus the codex lane is still a one-family sweep.
- **Review:** the built code is reviewed by a family other than the writer's, as above.
- **A dead lane is part of the task.** Diagnose it, then fix or replace it. Never drop quietly
  to one model.
- **Which lanes answer on each machine** (checked 14/12/2026; recheck before relying on it):
  - Mac mini: only codex (OpenAI) answers. The Kimi and DeepSeek review lanes have no key
    here (it is kept on the MacBook). The Claude lane is held and its driver refuses current CLI output (UNI-3950).
    So a sweep run only through discovery_sweep.py on the Mini reaches at most one family,
    and none if codex also fails (then no record is written: restore a lane and rerun). Until
    UNI-3971 gives the Mini a second discovery family, run a Claude reviewer subagent on the
    same brief in parallel and fold its findings into the list. It is not release evidence.
  - MacBook: the Kimi and DeepSeek lane key is kept there (skills/library/connections.md
    says where). Whether those lanes answer there is not checked from the Mini: UNVERIFIED.
  - Cursor is not a review lane (UNI-3617).
- **While the Claude verdict lane is held** (B2 hold, UNI-3696, UNI-3950): code built by
  Codex has no eligible release reviewer on the Mini. So Claude builds releasable code and
  Astra reviews it. Astra still challenges every design and drafts the work it is suited
  to. This interim rule ends when the Claude lane is cleared for verdicts.

For every task in a plan, state the model, the effort and one line on why. Record the same
in `RUNLOG.md` in the task's working folder (not committed to a public repo).

Escalation ladder: `gpt-6-sol` medium, then `gpt-6.3-astra` medium, then `gpt-6.3-astra`
high, then `gpt-6.3-astra` xhigh. A task that fails verification twice on one rung moves
up one rung before the next try. Each failed attempt still counts under RELIABILITY-RULE.md.

---
name: boardroom
description: Multi-model triangulation for high-stakes decisions. Fan out 2–4 panellists, score divergence via Jaccard, synthesise one answer. Use for architecture, strategy, or machine spec pipeline board review — not routine single-model tasks.
owner_role: Orchestrator
status: active
automation: manual
---

# boardroom — multi-model triangulation

Programmatic API: `app.server.spec_pipeline.boardroom.boardroom_query`.

See ADR 007 (`adrs/007-machine-ship-gate.md`) for machine ship integration.

## When to invoke

- High-stakes outputs where wrong call cost exceeds extra panellist cost
- Machine spec pipeline stage after `/spm` spec is drafted
- User asks "what does the boardroom think"

## When NOT to invoke

- Routine routing — use single-model intent matrix
- More than 4 panellists

## Output contract

Returns `answer`, `panel` (verbatim per model), `min_pairwise_similarity`, `escalated`, `decision`, `confidence`.

## Default panel (subscription accounts only)

Every seat runs on a logged-in subscription account, never an API key (CLAUDE.md
"Subscription accounts only"; UNI-3835, 10/12/2026).

- Panellists: Claude Sonnet through the `claude` CLI (Claude Max login) and GPT through the
  `codex` CLI (ChatGPT Pro login), so the panel spans two vendors
- Synthesiser: Claude Sonnet through the `claude` CLI
- Escalation (Jaccard &lt; 0.35): Claude Opus through the `claude` CLI

If the programmatic API above is configured with an API-key gateway or model slugs, do not
run it: run the panel through the two CLIs instead and report the configuration as a defect.

## Hard rules

- Never skip synthesis — concatenate-only is banned
- Never swallow panellist responses
- Survive panellist failures (`asyncio.gather` with exceptions)

# Explore pack: guide for the lead agent

Why this exists (Phill, 17/11/2026): Haiku was under-used. Long scouting,
exploring and research cost far less on Haiku and keep the lead's context
small. This pack routes that work there by default.

What the pack installs (skills-library, synced to every machine by pull):
- agents/Explore.md  -> replaces the built-in Explore agent (same name wins;
  docs: code.claude.com/docs/en/sub-agents). model: haiku. Tool allow-list Read, Grep, Glob, Bash only.
  Every Agent call with subagent_type "Explore" now runs on Haiku. No skill
  may fork into Explore: /plan and /review used to, and now fork into the
  planner and reviewer agents on Opus (the test fails if any skill forks into
  Explore again).
  Both Haiku agents set omitClaudeMd: true, so they start without the rule
  files; the few rules they need are in their own text. Measured results and
  the probe script: references/proof.md, scripts/probe_explore_model.py.
- agents/scout.md    -> Haiku. Tool allow-list: the Explore four plus WebSearch, WebFetch and Exa search and fetch. No sending tool can be added without failing the test. For long web
  research, market and competitor scans, sourced lists.
- skills/explore     -> /explore <question> forks straight into scout.

When to use which:
- Codebase or folder sweep -> Agent(subagent_type: "Explore").
- Web, market or multi-source research -> Agent(subagent_type: "scout") or
  /explore.
- Judgement, review, security, legal reading or anything that decides an
  action -> not Haiku. Use the lead model or an independent review lane.

Overrides: pass model: "sonnet" on a single Agent call when a scout job
needs more reasoning. Never set CLAUDE_CODE_SUBAGENT_MODEL_FORCE: it would
force every subagent, including reviewers, onto one model.

Haiku output is a lead (evidence class L) until the lead reopens the source.

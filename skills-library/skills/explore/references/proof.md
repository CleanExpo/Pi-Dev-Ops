# explore pack: what was measured

Measured on the Mac Mini, Claude Code 2.1.322, 17/11/2026, Claude Max login (no API key),
lead model `claude-opus-5-5`. Tracked as UNI-3449.

## Method

Each probe is a fresh headless session (`claude -p ... --output-format stream-json --verbose`)
in a small folder holding three Python files and a project-level copy of the agent files.
The model is read from the `model` field of the subagent's own messages in the transcript,
never from what a model says about itself. "Start size" is the subagent's input tokens (new,
cache-written and cache-read) summed over its turns. Agent probes ask "which file defines
`compute_widget_total`"; command probes ask for a one-paragraph review or plan of one file.

Script: [`../scripts/probe_explore_model.py`](../scripts/probe_explore_model.py).

## Agents

| Probe | Agent file | Ran on | Start size (tokens) | Right answer |
|---|---|---|---|---|
| built-in | none | claude-opus-5-5 | 85,189 | yes |
| lower case | `name: explore`, `model: haiku` | claude-opus-5-5 | 85,189 | yes |
| block list | `name: Explore`, haiku, `disallowedTools`, `omitClaudeMd` | claude-haiku-5-5 | 86,695 | yes |
| Explore, no `omitClaudeMd` | this pack's file at `2b50fc33` | claude-haiku-5-5 | 47,294 | yes |
| Explore, shipped | this pack's file | claude-haiku-5-5 | 18,095 | yes |
| scout, no `omitClaudeMd` | this pack's file at `2b50fc33` | claude-haiku-5-5 | 51,011 | yes |
| scout, shipped | this pack's file | claude-haiku-5-5 | 22,355 | yes |

- **The name is case-sensitive.** `explore` did not replace the built-in; `Explore` did.
- **A block list saves nothing.** It left every connected tool's description in the scout's
  context. Only a `tools` allow-list shrinks it.
- **`omitClaudeMd: true` removes about 29,000 tokens per call** from each agent. The few
  rules a scout needs are written into its own text instead.

## Commands that used to fork into Explore

| Probe | Skill frontmatter | Ran on | Start size (tokens) |
|---|---|---|---|
| `/review`, installed copy, Explore replaced | `agent: Explore`, no model | claude-haiku-5-5 | 78,159 |
| `/plan`, installed copy, Explore replaced | `agent: Explore`, `model: opus` | claude-opus-5-5 | 48,917 |
| review, fixed frontmatter | `agent: reviewer`, `model: opus` | claude-opus-5-5 | 85,706 |
| plan, fixed frontmatter | `agent: planner`, `model: opus` | claude-opus-5-5 | 48,638 |

- **The fault was real.** With Explore replaced and nothing else changed, `/review` ran on
  Haiku with the scout's prompt and tools. `/plan` kept Opus because a skill's own `model:`
  wins, but it too was handed the scout's prompt and tools.
- **The fix holds.** The same skill text forking into `reviewer` and `planner` with
  `model: opus` ran on Opus.

## Limits of this evidence

- One question, one machine, one run per row. Token counts vary a little between runs.
- The fixed review and plan rows were run under other command names (`probereview`,
  `probeplan`), because the installed user-level `/review` and `/plan` win over a project
  copy. The real commands can only be probed after this change is merged and pulled.
- All agent files were project-level (`.claude/agents/`). The shipped files are user-level
  (`~/.claude/agents/`); Claude Code documents that both replace the built-in
  (https://code.claude.com/docs/en/sub-agents). Run the script on each machine after the pull.
- Answer quality on hard scouting was not compared. A scout's report is a lead to reopen at
  the source.
- Read-only is an instruction, not a sandbox: both agents hold Bash.

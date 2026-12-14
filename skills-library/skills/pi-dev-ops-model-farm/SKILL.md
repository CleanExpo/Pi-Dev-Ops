---
name: pi-dev-ops-model-farm
description: Orchestrates Claude Code (3 Max Plan accounts) and OpenAI Codex CLI (1 account) as tmux-based background workers, dispatching tasks and returning structured outputs via JSON-over-file IPC without API billing. Use when a task needs Claude Code and Codex CLI workers run as background agents, such as routing a /judge, /boardroom, /storm, /spm, /cto or /tao-loop request from Pi-Dev-Ops /nexus to a worker, or running pi-dev-ops-farm status, restart, dispatch, scale, drain or gc to manage workers, health and fallback.
allowed-tools: Read, Grep, Glob, Bash, Agent, terminal, process, cronjob
---

# Pi-Dev-Ops Model Farm — Claude + OpenAI Hybrid Orchestrator

## Overview

You have paid-tier access to:
- **3 × Claude Code (Max Plan)** — unlimited usage via OAuth
- **1 × OpenAI Codex CLI (ChatGPT/Plus/Max)** — flat-rate access

This skill turns those into a managed worker pool for Hermes, which itself runs on the Claude Max
subscription. No worker and no fallback uses an API key.

## Architecture

```
                Hermes Session (Claude Max)
                         |
                         v
                    Pi-Dev-Ops /nexus
                         |
                +--------+--------+
                |                 |
                v                 v
          [Claude Farm]     [OpenAI Farm]
          (3 workers)       (1 worker)
          Claude OAuth      Codex CLI
          via tmux          via tmux
                |                 |
                +--------+--------+
                         |
                     Results IPC
                  (JSON-over-file)
```

## Worker Definitions

| Worker | CLI | Auth | Model | Best For | Session File |
|--------|-----|------|-------|----------|--------------|
| `claude-1` | `claude` | Max Plan #1 | `claude-opus-5-5` | `/judge`, `/boardroom`, `/tao-judge` | `~/.hermes/.farm/claude-1.session` |
| `claude-2` | `claude` | Max Plan #2 | `claude-sonnet-5-5` | `/storm`, `/cto`, `security-audit` | `~/.hermes/.farm/claude-2.session` |
| `claude-3` | `claude` | Max Plan #3 | `claude-sonnet-5-5` | `/spm`, `/ceo-mode`, external comms | `~/.hermes/.farm/claude-3.session` |
| `codex-1` | `codex` | ChatGPT | Codex CLI default (see `codex --version`) | Coding agents, file editing, PR reviews | `~/.hermes/.farm/codex-1.session` |

## Farm Operations

Workers run as tmux sessions with JSON-over-file IPC. Read the file for the stage you are on.

- [`references/worker-ipc-protocol.md`](references/worker-ipc-protocol.md) - read when spinning up workers, writing a task envelope, or collecting results.
- [`references/health-and-accounting.md`](references/health-and-accounting.md) - read when setting up the health monitor or circuit breaker, or emitting cost telemetry.

## Routing Matrix (Pi-Dev-Ops /nexus Integration)

The `/nexus` skill dispatches to the farm via this decision table:

| Skill | Gate Stakes | Default Worker | Fallback |
|-------|-------------|----------------|----------|
| `/judge` | Final approval | `claude-1` (Opus) | `claude-2` |
| `/boardroom` | Multi-model consensus | `claude-1`, `claude-2`, `codex-1` | — |
| `/tao-judge` | Loop termination | `claude-1` (Opus) | `claude-2` |
| `/storm` | Deep multi-facet audit | `claude-2` (Sonnet) | `claude-3` |
| `/spm` | Spec generation | `claude-3` | `claude-2` |
| `/ceo-mode` | Board/strategic | `claude-3` (Sonnet) | `claude-2` |
| `/cto` | Architecture decisions | `claude-2` | `claude-3` |
| `/security-audit` | Security review | `claude-2` | `claude-3` |
| `/tao-loop` coding | Code generation | `codex-1` (Codex CLI default) | `claude-2` |
| Root `/tao` | Full autonomous mission | Farm round-robin | — |

Every fallback is a subscription worker. When no worker in the row is available, stop and report; do not fall back to an API-key lane (CLAUDE.md, "Subscription accounts only").

## Operational Commands

```bash
# List all farm workers
pi-dev-ops-farm status

# Restart a worker
pi-dev-ops-farm restart claude-1

# Force task to specific worker
pi-dev-ops-farm dispatch --worker claude-1 --task "Review this file" --file src/auth.py

# Scale workers up/down (dynamic range 1-3 per type)
pi-dev-ops-farm scale claude 3
pi-dev-ops-farm scale codex 1

# Emergency drain (finish in-flight, stop accepting new)
pi-dev-ops-farm drain

# Garbage-collect stale sessions
pi-dev-ops-farm gc
```

## File Locations

| File | Path |
|------|------|
| Farm skill | `skills/pi-dev-ops-model-farm/SKILL.md` |
| Farm daemon | `skills/pi-dev-ops-model-farm/scripts/model-farm.py` |
| Farm starter | `skills/pi-dev-ops-model-farm/scripts/init-farm.sh` |
| Farm config | `~/.hermes/.farm/farm-config.json` |
| Task queue | `~/.hermes/.farm/queue.jsonl` |
| Results buffer | `~/.hermes/.farm/<worker>.out-<taskid>.json` |
| Metrics log | `~/.hermes/.farm/metrics.jsonl` |
| Health log | `~/.hermes/.farm/health.jsonl` |

## Initialization Checklist

- [ ] All 3 Claude accounts logged in (`claude auth login` x3)
- [ ] Codex account logged in (`codex login` x1)
- [ ] Python 3.11+ available (`python3 --version`)
- [ ] `claude` CLI on PATH (Winget install)
- [ ] `codex` CLI on PATH (npm install -g @anthropic-ai/codex)
- [ ] Farm directory created (`mkdir -p ~/.hermes/.farm`)
- [ ] Run `python3 model-farm.py --start` to spin workers
- [ ] Test dispatch: write a `.in-*.json` task file and confirm result `.out-*.json` appears
- [ ] Hermes config updated with `model_farm.enabled: true`
- [ ] Cron health monitor set up if needed
## Safety Rules

1. Never run destructive CLI commands (rm, git reset --hard, rm -rf) through claude/codex farm workers without Hermes-level approval.
2. Farm workers are READ-ONLY by default. Edit mode requires explicit `--yolo` or `--dangerously-auto-approve` flag set by Pi-Dev-Ops gate.
3. External-facing outputs from farm workers still get CEO/Board gate before delivery.
4. Credential isolation: farm workers have their own auth (OAuth); no worker reads or is given an API key.

## References
- Hermes `terminal-orchestrator` skill — tmux session management
- Hermes `hermes-agent` skill — CLI spawning patterns
- Claude Code CLI docs — `claude --print`, permission modes
- OpenAI Codex CLI docs — `codex exec`, `--dangerously-auto-approve`

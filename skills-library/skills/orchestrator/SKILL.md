---
name: orchestrator
description: Use when changing, installing or debugging the Mini's Orchestrator v1 (the 30-minute read-only morning page of board, lanes, stalls and Needs-Phill items, plus its 15-minute deadman) or when reading MORNING.md.
---

# Orchestrator v1

No model, no paid API, stdlib Python under `/usr/bin/python3`. Read-only: it never writes `jobs.json` or `NEEDS-PHILL.md`, never dispatches work, and keeps no probe output. Spec and bench review: `.claude/done/spm/2026-10-30-orchestrator-v1/` in the branch that added this skill.

| Job | Cadence | Does | Writes |
|---|---|---|---|
| `com.unite.orchestrator` → `scripts/orchestrator.py` | every 1800 s | reads the board, checks lane logins, suggests owners for the top 5 unowned jobs, lists stalled `doing` jobs and tmux sessions idle over 6 h, reads NEEDS-PHILL.md | `~/.local/state/orchestrator/MORNING.md` (mirrored to `ops/MORNING.md` only when the volume is mounted) and one row per run in `orchestrator-runs.jsonl` |
| `com.unite.orchestrator-deadman` → `orchestrator.py --deadman` | every 900 s | no `ok:true` row in 75 min and not paused → first page line becomes `ORCHESTRATOR STALE` | the same page files |

A run gives up after 180 s (row `error: deadline`) and the deadman after 60 s (prints `TIMEOUT`), so a hung external drive cannot pile up stuck jobs. launchd output goes to `/dev/null`; the run rows are the record.

Lane states mean only what the check proved: `LOGGED_IN`, `NOT_LOGGED_IN`, `UNREACHABLE`, `UNKNOWN`, each with a fixed reason (`keychain_locked`, `api_key_mode`, `timeout`, ...). Logged in is not the same as having quota left.

Two false alarms fixed 24/11/2026 (UNI-3553). Both plists set `PATH` to `~/.local/bin` (expanded), `/opt/homebrew/bin`, `/usr/local/bin`, then the system dirs. Without it launchd gives the bare system PATH, every lane CLI exits 127 and the page shows `UNKNOWN (binary_missing)`. A plist change takes effect only after the installer runs again on the Mini. The `pc` probe runs `exit 0` over ssh because the PC's shell is cmd.exe, where `true` does not exist.

The jobs run Homebrew's `python3`, not `/usr/bin/python3` (UNI-3553, 24/11/2026). `/usr/bin/python3` is the xcode-select shim, one file with 78 hard links (`DeRez`, `make`, ...). macOS privacy control (TCC) sometimes resolves the job to a link with no Removable Volumes grant and refuses the external drive. At 18:14 that showed as `board_unreadable: PermissionError` and `crash: PermissionError`. The installer picks the first of `INTERPRETERS` that is executable and falls back to the shim. A refused mirror write is now recorded as `mirror: failed: <error>` in the run row and never fails the run or the deadman. To check TCC decisions on the Mini, use `/usr/bin/log show` (in zsh a bare `log` is a builtin) and grep `AUTHREQ_SUBJECT` and `AUTHREQ_RESULT`.

## Stop, start, undo

- Stop just this: `touch ~/.local/state/orchestrator/ORCHESTRATOR-DISABLED` (next run writes a banner and stops). `~/.claude/HARD_STOP` pauses it along with every other agent.
- Uninstall: `python3 install/install_orchestrator.py --uninstall` (boots out both jobs, removes both plists, writes the marker; `bootstrap.sh` will not reinstall while the marker exists).
- Reinstall: delete the marker, then `python3 install/install_orchestrator.py`. Only acts on a host named `Phills-Mac-mini*`.
- Nothing on the board needs undoing: v1 writes nothing there.

## Checks

- `python3 -m unittest discover -s skills/orchestrator/tests -p 'test_*.py'`
- `python3 skills/orchestrator/tests/run_mutants.py` breaks each safety property in a copy and requires its test to fail.

## Before v1.1 writes suggestions onto jobs

`hermes_health.py` and `site_watch.mjs` on the Mini replace `jobs.json` without the shared lock (found 30/10/2026). They must take `jobs_lock` first; then write notes only through `skills/guardian/scripts/jobs_lock.py`, never `pc-board.py edit()` (not importable, no lock timeout).

## Field lessons (moved from local memories, UNI-3365)

- A lane stuck on a terminal question the founder cannot see is a defect (founder, 25/10/2026). The lead runs a watcher over remote lanes (tmux capture of the lead panes plus the PC's `claude -p` processes), answers routine prompts (permissions, folder trust, own-worktree reads) itself or avoids them with `/add-dir`, and sends real founder decisions to NEEDS-PHILL.md plus a push notification. Every brief to a lane carries this rule.

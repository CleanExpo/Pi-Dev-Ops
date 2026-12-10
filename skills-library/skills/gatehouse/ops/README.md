# Gatehouse operations tick

One script, `tick.py`, run every 15 minutes by one LaunchAgent. Each run probes the model lanes,
checks a heartbeat file, and writes `state.json`, `STATUS.html` and a log line into an OPS_DIR.

Usage: `python3 tick.py --dir OPS_DIR [--once] [--baton FILE] [--heartbeat FILE] [--ledger FILE] [--receipts FILE]`

## What it writes (in OPS_DIR)

- `state.json`: exactly six keys: tick_at, tick_status (OK, DEGRADED, BLOCKED), active_baton, heartbeat_age, lane_table, last_watchdog_check. Written atomically; a crashed tick leaves the old file whole. `previous_tick_missed` (gap over 1.5 intervals) sits inside last_watchdog_check.
- `STATUS.html`: drawn from state.json only. Lane table first. A small inline script computes the age of tick_at in the browser: LATE after 17 minutes, STALE after 30, so a dead scheduler shows on the open page. The page also reloads every 60 seconds.
- `tick-log.jsonl`, `tick-heartbeat.txt`, `lane-memory.json` (last seen and down counts), `model-receipts.jsonl` (lane_down incidents, one per outage).
- On a watchdog alert only: `ALERTS.log` and `snapshots/ledger-<UTC>.md`, once per outage.

## Rules

- tick_status is BLOCKED when the watchdog alert is active, DEGRADED when codex or claude is not LIVE, else OK. Cursor, Jev, abliteration and openrouter never change it.
- Cursor is opportunistic only. It is probed once (`agent status`), never retried, and never affects another lane.
- abliteration and openrouter are NOT PROBED (accounts-only rule, founder, 26/10/2026). Jev is checked for key presence in the keychain (exit code only) and for HTTPS reachability; no key is sent.
- Codex quota is read from Codex's own newest session record (same method as pr-release-gate `_codex_limit_reached`). With no record it says UNKNOWN.
- Heartbeat older than 20 minutes, or missing, is an alert.

## Install the LaunchAgent (by hand, not done by this change)

1. Copy `com.unite.mc-ops-tick.plist.template` to `~/Library/LaunchAgents/com.unite.mc-ops-tick.plist`.
2. Replace `__REPO__`, `__OPS_DIR__`, `__BUILD_BATON_PATH__`, `__HEARTBEAT_PATH__`, `__LEDGER_PATH__`.
3. `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.unite.mc-ops-tick.plist`

## Prove it

Run `launchctl bootout gui/$(id -u)/com.unite.mc-ops-tick`, keep STATUS.html open, and wait: the page shows LATE at about 17 minutes and STALE at 30, with no tick running. Bootstrap again and the banner clears on the next tick.

## Limits

- The page can only warn while it is open in a browser; nothing pushes a message.
- A launchd job may lack the keychain or a running `claude` process, so lanes can read DOWN there when they are fine in a terminal. That is reported as seen, not corrected.
- The tick does not write the heartbeat it watches; whatever run owns that file must touch it.
- Checks: `check_no_api_lane_probe.py` and `check_no_emoji.py` in this folder.

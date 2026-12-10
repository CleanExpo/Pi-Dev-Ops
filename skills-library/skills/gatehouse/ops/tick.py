#!/usr/bin/env python3
"""Gatehouse operations tick: one entry point, run every 15 minutes by ONE LaunchAgent.

  tick.py --dir OPS_DIR [--once] [--baton FILE] [--heartbeat FILE] [--ledger FILE] [--receipts FILE]
          [--sync-status FILE]

Each run, in order: probe the lanes (lanes.py), run the heartbeat watchdog, then write
  OPS_DIR/state.json       atomic; exactly six top-level keys
  OPS_DIR/STATUS.html      rendered from state.json only (render(state, now) is pure)
  OPS_DIR/tick-log.jsonl   one line per tick
  OPS_DIR/tick-heartbeat.txt  touched every run
and, only when the watchdog fires, ALERTS.log and snapshots/ledger-<UTC>.md (once per outage).
A tick that dies midway leaves the previous state.json whole. --once is accepted and is the
only mode: the LaunchAgent is the loop, there is no second scheduler and no second process.
Standard library only. Defaults: heartbeat OPS_DIR/heartbeat.txt, ledger OPS_DIR/ledger.md,
receipts OPS_DIR/model-receipts.jsonl.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atomic_io  # noqa: E402
import lanes  # noqa: E402
import sync_status  # noqa: E402

TICK_INTERVAL_S = 900
HEARTBEAT_LIMIT_S = 20 * 60
FUTURE_SLACK_S = 300
MISSED_FACTOR = 1.5
LATE_GRACE_S = 120
REFRESH_S = 60


def atomic(path: Path, text: str) -> None:
    """Write via a temp file and replace. A failure leaves the old file whole and no temp file."""
    atomic_io.write_text(path, text)


def read_json(path: Path, default):
    try:
        return json.loads(atomic_io.read_text(path))
    except (OSError, ValueError):
        return default


def read_baton(path) -> str:
    if not path:
        return "none"
    try:
        text = Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return "none"
    return " ".join(text.split())[:500] or "none"


def watchdog(heartbeat: Path, ledger: Path, ops_dir: Path, now: datetime, mem: dict) -> dict:
    """Check the heartbeat file's age. Alert (once per outage) if over 20 minutes or missing.
    `mem` is the persisted watchdog memory; it is updated in place."""
    heartbeat = Path(heartbeat)
    try:
        written = heartbeat.stat().st_mtime
        age = now.timestamp() - written
    except OSError:
        written, age = None, None
    kind = message = None
    if age is None:
        kind, message = "heartbeat-missing", f"ALERT heartbeat-missing: {heartbeat} not found"
    elif age < -FUTURE_SLACK_S:
        kind = "future_timestamp"
        message = f"ALERT future_timestamp: {heartbeat} is beyond the clock-skew allowance"
    elif age > HEARTBEAT_LIMIT_S:
        when = datetime.fromtimestamp(written, now.tzinfo).isoformat(timespec="seconds")
        kind = "heartbeat-stale"
        message = f"ALERT heartbeat-stale: {heartbeat} last written {when}, {int(age // 60)} minutes ago"
    if age is not None:
        age = int(age) if kind == "future_timestamp" else max(0, int(age))
    if kind and mem.get("alert_kind") != kind:
        with open(ops_dir / "ALERTS.log", "a", encoding="utf-8") as fh:
            fh.write(f"{now.isoformat(timespec='seconds')} {message}\n")
        if Path(ledger).is_file():
            stamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            (ops_dir / "snapshots").mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ledger, ops_dir / "snapshots" / f"ledger-{stamp}.md")
    mem["alert_kind"] = kind
    return {"checked_at": now.isoformat(timespec="seconds"), "heartbeat_path": str(heartbeat),
            "heartbeat_age_seconds": age, "alert": kind is not None,
            "alert_kind": kind, "alert_message": message}


def run_tick(ops_dir, now: datetime, probes: dict, heartbeat, ledger, baton=None,
             receipts=None, interval: int = TICK_INTERVAL_S, sync_status_path=None) -> dict:
    ops_dir = Path(ops_dir)
    ops_dir.mkdir(parents=True, exist_ok=True)
    receipts = Path(receipts) if receipts else ops_dir / "model-receipts.jsonl"
    now_iso = now.isoformat(timespec="seconds")

    previous = read_json(ops_dir / "state.json", {})
    missed = False
    try:
        gap = (now - datetime.fromisoformat(previous["tick_at"])).total_seconds()
        missed = gap > MISSED_FACTOR * interval
    except (KeyError, TypeError, ValueError):
        pass

    memory = read_json(ops_dir / "lane-memory.json", {})
    rows, lane_mem = lanes.collect(probes, memory.get("lanes", {}), now_iso, receipts)
    if sync_status_path:
        rows.append(sync_status.sync_row(sync_status_path, now))
    wd_mem = dict(memory.get("watchdog", {}))
    check = watchdog(heartbeat, ledger, ops_dir, now, wd_mem)
    check["previous_tick_missed"] = missed
    atomic(ops_dir / "lane-memory.json",
           json.dumps({"lanes": lane_mem, "watchdog": wd_mem}, indent=2, sort_keys=True))

    state = {
        "tick_at": now_iso,
        "tick_status": lanes.tick_status(rows, check["alert"]),
        "active_baton": read_baton(baton),
        "heartbeat_age": check["heartbeat_age_seconds"],
        "lane_table": rows,
        "last_watchdog_check": check,
    }
    atomic(ops_dir / "state.json", json.dumps(state, indent=2))
    atomic(ops_dir / "STATUS.html", render(state, now))
    log = {"tick_at": now_iso, "tick_status": state["tick_status"], "previous_tick_missed": missed,
           "alert": check["alert"], "lanes": {r["lane"]: r["status"] for r in rows}}
    with open(ops_dir / "tick-log.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(log, sort_keys=True) + "\n")
    atomic(ops_dir / "tick-heartbeat.txt", now_iso + "\n")
    return state


def banner_text(tick_at: str, now: datetime) -> tuple[str, str]:
    """(css class, text) for the staleness banner. Empty text means no banner."""
    try:
        age = (now - datetime.fromisoformat(tick_at)).total_seconds()
    except (TypeError, ValueError):
        return "stale", "STALE: tick time unreadable"
    if age > 2 * TICK_INTERVAL_S:
        return "stale", f"STALE: no tick since {tick_at}"
    if age > TICK_INTERVAL_S + LATE_GRACE_S:
        return "late", f"LATE: no tick since {tick_at}"
    return "", ""


STYLE = """
:root{--bg:#fff;--fg:#1f2328;--mut:#59636e;--line:#d1d9e0;--ok:#1a7f37;--warn:#9a6700;--bad:#cf222e;--na:#6e7781}
@media (prefers-color-scheme:dark){:root{--bg:#0d1117;--fg:#e6edf3;--mut:#9198a1;--line:#30363d;--ok:#3fb950;--warn:#d29922;--bad:#f85149;--na:#8b949e}}
body{margin:0;padding:0 16px 32px;background:var(--bg);color:var(--fg);font:15px/1.45 -apple-system,system-ui,sans-serif}
main{max-width:960px;margin:0 auto}
.banner{display:none;padding:10px 12px;margin:0 -16px;font-weight:700;color:#fff}
.banner.show{display:block}.banner.stale,.banner.alert{background:var(--bad)}.banner.late{background:var(--warn)}
h1{font-size:20px;margin:16px 0 8px}
table{width:100%;border-collapse:collapse}
th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--mut);font-weight:600;font-size:13px}
.s-LIVE{color:var(--ok);font-weight:700}.s-DEGRADED{color:var(--warn);font-weight:700}
.s-DOWN,.s-FAILED{color:var(--bad);font-weight:700}.s-NOT_PROBED{color:var(--na);font-weight:700}
.inc{color:#fff;background:var(--bad);padding:0 6px;border-radius:4px;margin-left:6px;font-size:12px}
dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 14px;margin:18px 0}
dt{color:var(--mut)}dd{margin:0;word-break:break-word}
@media (max-width:600px){th:nth-child(5),td:nth-child(5){display:none}}
"""


def render(state: dict, now: datetime) -> str:
    """STATUS.html as a pure function of state and now. The page also checks its own age in the
    browser, so it shows STALE even if no tick ever runs again."""
    e = html.escape
    tick_at = state.get("tick_at", "")
    check = state.get("last_watchdog_check") or {}
    cls, text = banner_text(tick_at, now)
    stale = f'<div id="stale-banner" class="banner {cls} show">{e(text)}</div>' if text else \
            '<div id="stale-banner" class="banner"></div>'
    alert = ""
    if check.get("alert"):
        alert = f'<div class="banner alert show">{e(str(check.get("alert_message") or "ALERT"))}</div>'
    rows = []
    for r in state.get("lane_table", []):
        status = str(r.get("status", ""))
        mark = ' <span class="inc">INCIDENT</span>' if r.get("incident") else ""
        rows.append(
            f'<tr><td>{e(str(r.get("lane", "")))}</td>'
            f'<td class="s-{e(status.replace(" ", "_"))}">{e(status)}{mark}</td>'
            f'<td>{e(str(r.get("last_seen") or "never"))}</td>'
            f'<td>{e(str(r.get("detail", "")))}</td>'
            f'<td>{e(str(r.get("role", "")))}</td></tr>')
    age = state.get("heartbeat_age")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="{REFRESH_S}">
<title>Operations status</title>
<style>{STYLE}</style></head>
<body><main>
{stale}
{alert}
<h1>Operations status: {e(str(state.get("tick_status", "")))}</h1>
<table><thead><tr><th>Lane</th><th>Status</th><th>Last seen</th><th>Detail</th><th>Role</th></tr></thead>
<tbody>
{chr(10).join(rows)}
</tbody></table>
<dl>
<dt>Last tick</dt><dd id="tick-at" data-tick-at="{e(tick_at)}">{e(tick_at)}</dd>
<dt>Baton</dt><dd>{e(str(state.get("active_baton", "none")))}</dd>
<dt>Heartbeat age</dt><dd>{"unknown" if age is None else f"{age} seconds"}</dd>
<dt>Watchdog checked</dt><dd>{e(str(check.get("checked_at", "never")))} ({e(str(check.get("heartbeat_path", "")))})</dd>
<dt>Previous tick missed</dt><dd>{"yes" if check.get("previous_tick_missed") else "no"}</dd>
</dl>
<script>
(function () {{
  var INTERVAL_S = {TICK_INTERVAL_S};
  var LATE_AFTER_S = {TICK_INTERVAL_S + LATE_GRACE_S};
  var STALE_AFTER_S = {2 * TICK_INTERVAL_S};
  var tickAt = document.getElementById("tick-at").getAttribute("data-tick-at");
  var banner = document.getElementById("stale-banner");
  function check() {{
    var age = (Date.now() - new Date(tickAt).getTime()) / 1000;
    if (isNaN(age) || age > STALE_AFTER_S) {{
      banner.className = "banner stale show";
      banner.textContent = "STALE: no tick since " + tickAt;
    }} else if (age > LATE_AFTER_S) {{
      banner.className = "banner late show";
      banner.textContent = "LATE: no tick since " + tickAt;
    }} else {{
      banner.className = "banner";
      banner.textContent = "";
    }}
  }}
  check();
  setInterval(check, 30000);
}})();
</script>
</main></body></html>
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Gatehouse operations tick (run by one LaunchAgent).")
    ap.add_argument("--dir", required=True, help="OPS_DIR: where state.json and STATUS.html live")
    ap.add_argument("--once", action="store_true", help="accepted; a run is always exactly one tick")
    ap.add_argument("--baton", help="path to BUILD-BATON.md")
    ap.add_argument("--heartbeat", help="heartbeat text file to watch (default OPS_DIR/heartbeat.txt)")
    ap.add_argument("--ledger", help="ledger file to snapshot on an alert (default OPS_DIR/ledger.md)")
    ap.add_argument("--receipts", help="receipts JSONL (default OPS_DIR/model-receipts.jsonl)")
    ap.add_argument("--sync-status", help="fleet sync status JSON; adds the fleet-sync row (default: no row)")
    args = ap.parse_args(argv)
    ops = Path(args.dir)
    state = run_tick(
        ops_dir=ops, now=datetime.now().astimezone(), probes=lanes.default_probes(),
        heartbeat=args.heartbeat or ops / "heartbeat.txt", ledger=args.ledger or ops / "ledger.md",
        baton=args.baton, receipts=args.receipts, sync_status_path=args.sync_status)
    print(f"tick {state['tick_at']} {state['tick_status']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

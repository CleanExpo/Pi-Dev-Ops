#!/usr/bin/env python3
"""Lane-health pulse for the Gatehouse operations tick.

Each lane is one read-only probe with a hard timeout. A probe is a function that returns
(status, detail); tests inject fakes, so nothing here needs a network or a real CLI to be
tested. The lane rows feed state.json and STATUS.html.

Rules kept in this one file:
  - A probe that raises, times out or fails is DOWN, never a pass.
  - Unknown quota is reported as UNKNOWN, never as fine.
  - Cursor is opportunistic only. Its status never reaches tick_status() or any other lane.
  - abliteration and openrouter are NOT PROBED (accounts-only rule, founder, 26/10/2026):
    no call and no key lookup.
  - Jev: key PRESENCE only (the macOS keychain exit code, never the value) plus an
    unauthenticated reachability check. No key is sent and no model is called.
"""
from __future__ import annotations

import json
import os
import subprocess
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

PROBE_TIMEOUT_S = 10
LANE_ORDER = ("claude", "codex", "cursor", "jev", "abliteration", "openrouter")
ROLES = {
    "claude": "lead lane",
    "codex": "independent reviewer",
    "cursor": "opportunistic only - never judge, reviewer or blocking",
    "jev": "advisory triage only (TypeSafe Jev)",
    "abliteration": "not used (accounts-only rule)",
    "openrouter": "not used (accounts-only rule)",
}
NOT_PROBED_DETAIL = "accounts-only rule (founder, 26/10/2026); no call made"
JEV_URL = "https://api.typesafe.ai"
JEV_KEY_SERVICE = "typesafe-api-key"
CORE_LANES = ("codex", "claude")  # the only lanes that may change tick_status
INCIDENT_AFTER_TICKS = 2


def run_cmd(cmd: list[str], timeout: int = PROBE_TIMEOUT_S) -> tuple[int, str]:
    """Run one read-only command with a hard timeout. Raises on timeout or a missing program."""
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).strip()


def codex_quota(home: Path | None = None) -> str:
    """Codex quota headroom, read the way pr-release-gate/scripts/independent_review.py does
    (_codex_limit_reached): the last `rate_limits` record in Codex's own newest session file.
    Read-only. Returns text that starts with UNKNOWN when no record can be found."""
    base = Path(home) if home else Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        files = sorted((base / "sessions").glob("*/*/*/rollout-*.jsonl"))[-5:]
    except OSError:
        files = []
    for path in reversed(files):
        last = None
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"rate_limits"' in line:
                        last = line
            if not last:
                continue
            limits = json.loads(last).get("payload", {}).get("rate_limits") or {}
            stamp = datetime.fromtimestamp(path.stat().st_mtime).astimezone().strftime("%d/%m %H:%M")
        except (OSError, ValueError, AttributeError):
            continue
        parts = []
        for key, label in (("primary", "short window"), ("secondary", "weekly")):
            used = (limits.get(key) or {}).get("used_percent")
            if isinstance(used, (int, float)):
                parts.append(f"{label} {used:g}% used")
        if limits.get("rate_limit_reached_type"):
            parts.append("limit reached")
        if parts:
            return ", ".join(parts) + f" (as of {stamp})"
    return "UNKNOWN (no reader found)" if not files else "UNKNOWN (no rate-limit record in recent sessions)"


def default_probes(run=run_cmd, opener=urllib.request.urlopen, quota_reader=codex_quota) -> dict:
    """The real probes. `run`, `opener` and `quota_reader` are injected so tests can fake them."""

    def claude():
        rc, _ = run(["pgrep", "-x", "claude"], timeout=PROBE_TIMEOUT_S)
        return ("LIVE", "a claude process is running") if rc == 0 else ("DOWN", "no claude process found")

    def codex():
        rc, out = run(["codex", "login", "status"], timeout=PROBE_TIMEOUT_S)
        if rc != 0 or "logged in" not in out.lower():
            return "DOWN", "codex login status failed: " + out[:80]
        quota = quota_reader()
        if "limit reached" in quota or "100% used" in quota:
            return "DEGRADED", "logged in; quota: " + quota
        return "LIVE", "logged in; quota: " + quota

    def cursor():
        # One status call, never a login and never a retry. Any failure is reported as DOWN.
        rc, out = run(["agent", "status"], timeout=PROBE_TIMEOUT_S)
        if rc != 0:
            return "DOWN", "agent status failed: " + out[:80]
        return "LIVE", "agent status answered (opportunistic lane)"

    def jev():
        # `security find-generic-password` without -w or -g prints no secret; the output is dropped.
        rc, _ = run(["security", "find-generic-password", "-s", JEV_KEY_SERVICE], timeout=PROBE_TIMEOUT_S)
        if rc != 0:
            return "DOWN", "key not present in keychain (exit %d)" % rc
        try:
            opener(urllib.request.Request(JEV_URL, method="HEAD"), timeout=PROBE_TIMEOUT_S)
        except urllib.error.HTTPError as exc:
            return "LIVE", f"key present; api reachable (HTTP {exc.code}, no key sent)"
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            return "DOWN", "key present; api unreachable: " + str(exc)[:60]
        return "LIVE", "key present; api reachable (no key sent)"

    def not_probed():
        return "NOT PROBED", NOT_PROBED_DETAIL

    return {"claude": claude, "codex": codex, "cursor": cursor, "jev": jev,
            "abliteration": not_probed, "openrouter": not_probed}


def append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")


def collect(probes: dict, memory: dict, now_iso: str, receipts: Path) -> tuple[list[dict], dict]:
    """Run every probe once. Returns (lane rows, updated lane memory).

    memory[lane] = {"last_seen": iso or None, "down_ticks": int, "incident_open": bool}.
    An incident (DOWN for 2 or more ticks in a row) writes one receipt row per outage.
    A KeyboardInterrupt or SystemExit from a probe is not swallowed."""
    memory = json.loads(json.dumps(memory))  # never mutate the caller's copy
    rows = []
    for lane in LANE_ORDER:
        mem = memory.setdefault(lane, {"last_seen": None, "down_ticks": 0, "incident_open": False})
        try:
            status, detail = probes[lane]()
        except Exception as exc:  # noqa: BLE001 - any probe failure is DOWN, never a pass
            status, detail = "DOWN", f"probe error: {type(exc).__name__}: {exc}"[:120]
        if status not in ("LIVE", "DEGRADED", "DOWN", "NOT PROBED"):
            status, detail = "DOWN", f"probe returned unknown status {status!r}"
        if status in ("LIVE", "DEGRADED"):
            mem.update(last_seen=now_iso, down_ticks=0, incident_open=False)
        elif status == "DOWN":
            mem["down_ticks"] += 1
            if mem["down_ticks"] >= INCIDENT_AFTER_TICKS and not mem["incident_open"]:
                append_jsonl(receipts, {"time": now_iso, "kind": "lane_down", "lane": lane,
                                        "ticks_down": mem["down_ticks"], "detail": detail})
                mem["incident_open"] = True
        row = {"lane": lane, "status": status, "last_seen": mem["last_seen"],
               "detail": detail, "role": ROLES[lane]}
        if mem["incident_open"]:
            row["incident"] = True
        rows.append(row)
    return rows, memory


def tick_status(rows: list[dict], alert_active: bool) -> str:
    """BLOCKED if the watchdog alert is active; DEGRADED if codex or claude is not LIVE or the
    fleet-sync row (when present) is FAILED; else OK. No other lane can change the result."""
    if alert_active:
        return "BLOCKED"
    state = {r["lane"]: r["status"] for r in rows}
    if state.get("fleet-sync") == "FAILED":
        return "DEGRADED"
    return "DEGRADED" if any(state.get(lane) != "LIVE" for lane in CORE_LANES) else "OK"


def substitution_incident(requested_model: str, actual_model: str, lane: str,
                          receipts: Path, now_iso: str | None = None) -> bool:
    """Record a model substitution. Writes one row only when the two model ids differ."""
    if requested_model == actual_model:
        return False
    stamp = now_iso or datetime.now().astimezone().isoformat(timespec="seconds")
    append_jsonl(Path(receipts), {"time": stamp, "kind": "model_substitution", "lane": lane,
                                  "requested_model": requested_model, "actual_model": actual_model})
    return True

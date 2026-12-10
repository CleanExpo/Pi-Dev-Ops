#!/usr/bin/env python3
"""Fleet sync honesty row for the Gatehouse operations tick.

The skills library sync job calls `sync_status.py record` at the end of every run. The tick reads
the file back with sync_row(). Nothing is presumed fine: a missing, unreadable, stale or failed
status is FAILED.

  sync_status.py record --path P --result ok|failed [--detail TEXT]

Status file: JSON {"last_sync_at": ISO time, "result": "ok" | "failed", "detail": text}.
Standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atomic_io  # noqa: E402

LANE = "fleet-sync"
ROLE = "skills library sync on this machine"
FUTURE_SLACK_S = 300


def _row(status: str, last_seen, detail: str) -> dict:
    return {"lane": LANE, "status": status, "last_seen": last_seen, "detail": detail, "role": ROLE}


def sync_row(status_path, now: datetime, max_silent_hours: float = 6) -> dict:
    """LIVE only when the last run succeeded and is younger than max_silent_hours. Otherwise FAILED."""
    try:
        data = json.loads(atomic_io.read_text(status_path))
    except FileNotFoundError:
        return _row("FAILED", None, f"no status file at {status_path}")
    except (OSError, ValueError) as exc:
        return _row("FAILED", None, f"status file unreadable ({type(exc).__name__})")
    if not isinstance(data, dict):
        return _row("FAILED", None, "status file unreadable (not an object)")
    stamp = data.get("last_sync_at")
    try:
        when = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return _row("FAILED", None, "status file has no readable last_sync_at")
    if when.tzinfo is None:
        when = when.replace(tzinfo=now.tzinfo)
    age = (now - when).total_seconds()
    note = str(data.get("detail") or "")[:100]
    result = data.get("result")
    if result == "failed":
        return _row("FAILED", stamp, "last sync run failed" + (f": {note}" if note else ""))
    if result != "ok":
        return _row("FAILED", stamp, f"last sync result not recognised: {str(result)[:20]!r}")
    if age < -FUTURE_SLACK_S:
        return _row("FAILED", stamp, "last sync time is in the future (clock fault)")
    if age > max_silent_hours * 3600:
        return _row("FAILED", stamp, f"silent for {int(age // 3600)} hours (limit {max_silent_hours:g})")
    return _row("LIVE", stamp, "last sync ok" + (f": {note}" if note else ""))


def record(path, result: str, detail: str = "", now: datetime | None = None) -> None:
    """Atomically write the status file (temp file then os.replace)."""
    path = Path(path)
    stamp = (now or datetime.now().astimezone()).isoformat(timespec="seconds")
    body = json.dumps({"last_sync_at": stamp, "result": result, "detail": detail[:200]}, indent=2)
    atomic_io.write_text(path, body + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Record or read the fleet sync status file.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rec = sub.add_parser("record", help="write the status file")
    rec.add_argument("--path", required=True)
    rec.add_argument("--result", required=True, choices=("ok", "failed"))
    rec.add_argument("--detail", default="")
    args = ap.parse_args(argv)
    record(args.path, args.result, args.detail)
    return 0


if __name__ == "__main__":
    sys.exit(main())

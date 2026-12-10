#!/usr/bin/env python3
"""Ask Mission Control when it last heard this machine's heartbeat, and stamp a local file with that time.

The tick's watchdog reads a heartbeat FILE. The machine's own heartbeat log is written only on
failure, so its age proves nothing. The server's `last_seen` for this host is the real answer:
this script sets the modification time of `<OPS_DIR>/fleet-heartbeat.txt` to it. If the server
cannot be asked, or does not list the host, the file is left alone, so it grows stale and the
watchdog alerts. A failed read never looks like a fresh heartbeat.

The key comes from a wrapper command on stdout and goes to curl on stdin. It is never printed,
never an argument and never written to disk here.

  python3 fleet_probe.py --dir OPS_DIR --url BASE_URL --host HOSTNAME --key-cmd /path/to/wrapper
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atomic_io  # noqa: E402

TIMEOUT = 20

# The ONLY text this script may write or print about a failure. Nothing a key command or curl
# printed, and no exception message, is ever copied into a file or onto stderr: a wrapper that
# fails while echoing a key must not turn this probe into the leak.
REASONS = {
    "key-cmd-failed": "key command failed or timed out",
    "key-unusable": "key command returned a value that is not usable as a key",
    "fleet-read-failed": "fleet read failed or timed out",
    "fleet-answer-unreadable": "fleet answer was not readable JSON",
    "unexpected": "unexpected error",
}
KEY_SHAPE = re.compile(r"[A-Za-z0-9._~+/=-]{32,256}")


class ProbeError(Exception):
    """Carries a REASONS id and nothing else."""

    def __init__(self, reason_id: str):
        super().__init__(reason_id)
        self.reason_id = reason_id


def read_key(key_cmd: str) -> str:
    try:
        done = subprocess.run([key_cmd], capture_output=True, text=True, timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        raise ProbeError("key-cmd-failed") from None
    if done.returncode != 0:
        raise ProbeError("key-cmd-failed")
    key = done.stdout.strip()
    if not KEY_SHAPE.fullmatch(key):  # also keeps quotes and newlines out of the curl config
        raise ProbeError("key-unusable")
    return key


def fetch_fleet(url: str, key: str) -> dict:
    config = (f'url = "{url.rstrip("/")}/api/mesh/fleet"\nheader = "X-Pi-CEO-Secret: {key}"\n'
              f'silent\nfail\nmax-time = {TIMEOUT}\n')
    try:
        done = subprocess.run(["/usr/bin/curl", "-K", "-"], input=config, capture_output=True,
                              text=True, timeout=TIMEOUT + 5)
    except (OSError, subprocess.SubprocessError):
        raise ProbeError("fleet-read-failed") from None
    if done.returncode != 0:
        raise ProbeError("fleet-read-failed")
    try:
        answer = json.loads(done.stdout)
    except ValueError:
        raise ProbeError("fleet-answer-unreadable") from None
    if not isinstance(answer, dict):
        raise ProbeError("fleet-answer-unreadable")
    return answer


def parse_time(text: str) -> datetime:
    stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def atomic_write(path: Path, text: str) -> None:
    atomic_io.write_text(path, text)


def stamp(ops_dir: Path, host: str, fleet: dict, now: datetime) -> dict:
    """Write fleet-machines.json; touch fleet-heartbeat.txt to the host's last_seen. Returns a summary."""
    machines = []
    for row in fleet.get("machines") or []:
        if not isinstance(row, dict) or not isinstance(row.get("last_seen"), str):
            continue
        try:
            seen = parse_time(row["last_seen"])
        except ValueError:
            continue
        machines.append({"host": str(row.get("host")), "status": str(row.get("status")),
                         "last_seen": seen.isoformat(), "age_seconds": int((now - seen).total_seconds())})
    summary = {"checked_at": now.isoformat(), "host": host, "host_found": False, "machines": machines}
    mine = [m for m in machines if m["host"] == host]  # exact name only; no case-folding
    if len(mine) == 1:
        summary["host_found"] = True
        beat = ops_dir / "fleet-heartbeat.txt"
        seen_at = parse_time(mine[0]["last_seen"]).timestamp()
        if not beat.exists():
            atomic_write(beat, "Modification time = Mission Control's last_seen for this machine.\n")
        os.utime(beat, (seen_at, seen_at))
    atomic_write(ops_dir / "fleet-machines.json", json.dumps(summary, indent=1) + "\n")
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--host", required=True)
    parser.add_argument("--key-cmd", required=True)
    args = parser.parse_args(argv)
    ops_dir = Path(args.dir)
    ops_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    try:
        summary = stamp(ops_dir, args.host, fetch_fleet(args.url, read_key(args.key_cmd)), now)
    except Exception as exc:  # any failure leaves the heartbeat file untouched, and says so
        reason = REASONS.get(getattr(exc, "reason_id", None), REASONS["unexpected"])
        atomic_write(ops_dir / "fleet-machines.json", json.dumps(
            {"checked_at": now.isoformat(), "host": args.host, "host_found": False, "machines": [],
             "error": reason}, indent=1) + "\n")
        print(f"fleet probe FAILED: {reason}", file=sys.stderr)
        return 1
    if not summary["host_found"]:
        print(f"fleet probe: host {args.host!r} is not in Mission Control's list", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

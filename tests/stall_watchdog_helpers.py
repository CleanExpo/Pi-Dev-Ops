"""Shared helpers for the UNI-3552 stall watchdog tests.

One home for loading ``scripts/pytest_time_limit.py`` and for waiting on the
processes a run starts, so the core tests and the clean-up tests read the same.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
HELPER = REPO_ROOT / "scripts" / "pytest_time_limit.py"
GATE_SCRIPT = REPO_ROOT / "scripts" / "handoff-loop.sh"


def watchdog():
    """A fresh copy of the watchdog module, so no test sees another's state."""
    spec = importlib.util.spec_from_file_location("pytest_time_limit", HELPER)
    assert spec and spec.loader, f"missing helper: {HELPER}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def py(code: str) -> list[str]:
    return [sys.executable, "-c", code]


def gone(pid: int, wait_s: float = 10.0) -> bool:
    """True once ``pid`` no longer runs. A zombie waiting for its reaper counts as gone."""
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        stat_file = Path(f"/proc/{pid}/stat")
        if stat_file.exists() and stat_file.read_text().rsplit(")", 1)[1].split()[0] == "Z":
            return True
        time.sleep(0.1)
    return False


def read_pid(pidfile: Path, wait_s: float = 20.0) -> int:
    """The pid a run wrote to ``pidfile``, once it is there."""
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if pidfile.exists() and pidfile.read_text().strip():
            return int(pidfile.read_text())
        time.sleep(0.05)
    raise AssertionError(f"no pid written to {pidfile}")

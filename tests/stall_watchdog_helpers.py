"""Shared helpers for the UNI-3552 stall watchdog tests.

One home for loading ``scripts/pytest_time_limit.py`` and for waiting on the
processes a run starts, so the core tests and the clean-up tests read the same.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import threading
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
HELPER = REPO_ROOT / "scripts" / "pytest_time_limit.py"
GATE_SCRIPT = REPO_ROOT / "scripts" / "handoff-loop.sh"


STARTUP_S = 120.0


class ClockFromReady:
    """The watchdog's ``time``, standing still until the child writes its ``ready`` file.

    Starting Python and importing pytest prints nothing, and on a loaded machine that silence
    passed a 3 s and then an 8 s stall limit (RA-9108, RA-9133). A short test limit must time
    the child's behaviour, not its start-up. A child that is not ready after ``STARTUP_S``
    starts the clock anyway, so a hang during start-up is still killed."""

    sleep = staticmethod(time.sleep)

    def __init__(self, ready: Path, startup_s: float = STARTUP_S) -> None:
        self._ready, self._startup_s = ready, startup_s
        self._made = time.monotonic()
        self._began: float | None = None
        self._lock = threading.Lock()  # the watchdog reads the clock from two threads

    def monotonic(self) -> float:
        with self._lock:
            now = time.monotonic()
            if self._began is None and (self._ready.exists() or now - self._made > self._startup_s):
                self._began = now
            return self._made if self._began is None else self._made + now - self._began

    def elapsed(self) -> float:
        """Seconds since the child was ready; 0 when the clock never started."""
        return self.monotonic() - self._made


def watchdog(ready: Path | None = None, startup_s: float = STARTUP_S):
    """A fresh copy of the watchdog module, so no test sees another's state.

    Pass ``ready`` whenever the test's stall limit is short and its child must do something
    before the stall: the child writes that file once it has started."""
    spec = importlib.util.spec_from_file_location("pytest_time_limit", HELPER)
    assert spec and spec.loader, f"missing helper: {HELPER}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if ready is not None:
        module.time = ClockFromReady(ready, startup_s)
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


def read_pid(pidfile: Path, wait_s: float = 60.0) -> int:
    """The pid a run wrote to ``pidfile``, once it is there."""
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if pidfile.exists() and pidfile.read_text().strip():
            return int(pidfile.read_text())
        time.sleep(0.05)
    raise AssertionError(f"no pid written to {pidfile}")

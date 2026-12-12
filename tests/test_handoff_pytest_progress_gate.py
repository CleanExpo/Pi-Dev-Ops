"""UNI-3552: the handoff gate's real pytest block ends a run only when it stops making progress.

These tests run the ``# >>> pytest-limit`` block of ``scripts/handoff-loop.sh`` through
bash against a fake pytest, with the block's one stall setting lowered from 600 s to 2 s
so a test takes seconds:

- a slow run that prints one progress dot every 0.4 s for 6 s (three times the stall
  limit) must pass. Every total-time limit the gate has had (180 s, 420 s, load scaling,
  a per-machine record) killed exactly this kind of run on a slower machine.
- a run that prints once and then goes silent must be killed with exit 142, and the
  process it left sleeping must be gone.

On origin/main both fail: the block has a total-time alarm and no stall setting.
POSIX only: the gate runs under bash.
"""
from __future__ import annotations

import os
import re
import shlex
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.stall_watchdog_helpers import GATE_SCRIPT, REPO_ROOT, gone, read_pid

pytestmark = pytest.mark.skipif(os.name != "posix", reason="the gate and its process-group kill are POSIX")

STALL_LINE = "PYTEST_STALL_S=600"
TEST_STALL_S = 2

FAKE_PY = """#!/bin/bash
if [ "$1" = "-m" ] && [ "$2" = "pytest" ]; then
  case "$FAKE_PYTEST" in
    slow) for _ in $(seq 1 15); do printf .; sleep 0.4; done; exit 0 ;;
    hang) printf .; sleep 120 & echo $! > "$FAKE_PIDFILE"; wait; exit 0 ;;
  esac
  exit 3
fi
exec {real} "$@"
"""


def _gate_block() -> str:
    match = re.search(r"# >>> pytest-limit\n(.*?)# <<< pytest-limit", GATE_SCRIPT.read_text(), re.S)
    assert match, "handoff-loop.sh has no pytest-limit block"
    block = match.group(1)
    assert block.count(STALL_LINE) == 1, f"the gate block must set its stall limit once: {STALL_LINE}"
    return block.replace(STALL_LINE, f"PYTEST_STALL_S={TEST_STALL_S}")


def _run_gate(tmp_path: Path, outcome: str) -> tuple[dict[str, str], float, str]:
    shim = tmp_path / "fake-python"
    # Quote every path written into shell: the Mac mini's CI mirror runs from a volume with spaces (RA-8171).
    shim.write_text(FAKE_PY.format(real=shlex.quote(sys.executable)))
    shim.chmod(shim.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "gate.log"
    script = "\n".join([
        "set -uo pipefail",
        f"LOG={shlex.quote(str(log))}",
        "PASS=0; FAIL=0; SKIP=0; PY_OK=1; RC=none",
        f"PY={shlex.quote(str(shim))}",
        "log() { :; }; skip() { SKIP=$((SKIP+1)); }",
        'gate() { shift; "$@" >>"$LOG" 2>&1; RC=$?; if [ "$RC" -eq 0 ]; then PASS=$((PASS+1)); '
        'else FAIL=$((FAIL+1)); fi; }',
        _gate_block(),
        'echo "PASS=$PASS"', 'echo "FAIL=$FAIL"', 'echo "RC=$RC"',
    ])
    env = {"HOME": str(tmp_path), "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
           "FAKE_PYTEST": outcome, "FAKE_PIDFILE": str(tmp_path / "sleeper.pid")}
    start = time.monotonic()
    out = subprocess.run(["bash", "-c", script], cwd=REPO_ROOT, env=env, capture_output=True, text=True,
                         timeout=90).stdout
    elapsed = time.monotonic() - start
    result = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    return result, elapsed, log.read_text() if log.exists() else ""


def test_a_slow_run_that_keeps_finishing_tests_is_never_killed(tmp_path: Path) -> None:
    result, elapsed, log = _run_gate(tmp_path, "slow")
    assert (result.get("PASS"), result.get("FAIL"), result.get("RC")) == ("1", "0", "0"), log
    assert elapsed > 2 * TEST_STALL_S  # it ran well past the stall limit in total
    assert log.count(".") >= 15 and "STALLED" not in log


def test_a_hung_run_is_killed_with_142(tmp_path: Path) -> None:
    # Silent after some progress; a run silent from the start is covered in test_pytest_stall_watchdog.py.
    result, elapsed, log = _run_gate(tmp_path, "hang")
    assert (result.get("PASS"), result.get("FAIL"), result.get("RC")) == ("0", "1", "142"), log
    assert elapsed < 30
    assert "STALLED" in log
    assert gone(read_pid(tmp_path / "sleeper.pid")), "the hung run's process outlived the kill"

"""UNI-3552: the handoff gate ends ``pytest tests/`` only when the run stops making progress.

180 s, 420 s, RA-8171's load scaling and a per-machine record of the last clean
run were each a total-time limit that a clean suite outgrew. On 24/11/2026 the
founder's PC (no record) killed a run with exit 142 at 8,182 of 13,512 tests while
it was still finishing tests, slowly. ``scripts/pytest_time_limit.py`` now kills
the run only after ``STALL_S`` seconds with no output; ``pytest -q`` writes one
character per finished test.

These tests drive the watchdog with short stall limits and real child processes,
and drive the gate block of ``scripts/handoff-loop.sh`` through bash with a fake
pytest. How a run's processes are cleaned up on each exit path is tested in
``test_pytest_stall_watchdog_cleanup.py``. POSIX only: the gate runs under bash.
"""
from __future__ import annotations

import io
import os
import re
import shlex
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.stall_watchdog_helpers import GATE_SCRIPT, HELPER, REPO_ROOT, gone, py, read_pid, watchdog

pytestmark = pytest.mark.skipif(os.name != "posix", reason="the gate and its process-group kill are POSIX")


def test_a_silent_run_is_killed_with_142(tmp_path: Path) -> None:
    sink, ready = io.BytesIO(), tmp_path / "ready"
    code = f"import time; print('x', flush=True); open({str(ready)!r}, 'w').close(); time.sleep(60)"
    module = watchdog(ready)
    assert module.run(py(code), stall_s=1.5, sink=sink) == 142
    assert module.time.elapsed() < 20
    assert b"x\n" in sink.getvalue()
    assert b"STALLED" in sink.getvalue()


def test_a_run_that_keeps_making_progress_outlives_the_stall_limit(tmp_path: Path) -> None:
    sink, ready = io.BytesIO(), tmp_path / "ready"
    code = (f"import time\nopen({str(ready)!r}, 'w').close()\n"
            "for _ in range(12):\n    print('.', end='', flush=True)\n    time.sleep(0.4)\n")
    module = watchdog(ready)
    assert module.run(py(code), stall_s=1.5, sink=sink) == 0
    assert module.time.elapsed() > 2.0  # past the stall limit on the watchdog's clock, and never killed
    assert sink.getvalue() == b"." * 12


def test_a_run_silent_from_the_start_is_killed_with_142() -> None:
    sink = io.BytesIO()
    start = time.monotonic()
    assert watchdog().run(py("import time; time.sleep(60)"), stall_s=1.5, sink=sink) == 142
    assert time.monotonic() - start < 20
    assert b"STALLED" in sink.getvalue()


def test_a_slow_start_is_not_a_stall(tmp_path: Path) -> None:
    ready = tmp_path / "ready"
    code = f"import time; time.sleep(3); open({str(ready)!r}, 'w').close(); print('.', flush=True)"
    assert watchdog(ready).run(py(code), stall_s=1.5, sink=io.BytesIO()) == 0


def test_a_child_that_never_gets_ready_is_still_killed(tmp_path: Path) -> None:
    module = watchdog(tmp_path / "never", startup_s=1.0)
    assert module.run(py("import time; time.sleep(60)"), stall_s=1.5, sink=io.BytesIO()) == 142


SLOW_TESTS = ("import pathlib, time\n\n"
              "def test_0():\n    pathlib.Path(__file__).with_name('ready').touch()\n    time.sleep(1.1)\n\n"
              + "".join(f"def test_{i}():\n    time.sleep(1.1)\n\n" for i in range(1, 16)))


def test_real_pytest_q_dots_arrive_through_the_pipe_and_keep_a_slow_run_alive(tmp_path: Path) -> None:
    # A real `pytest -q`, not a fake: sixteen 1.1 s tests take over 17 s, twice an 8 s stall
    # limit, so the run survives only if each dot reaches the watchdog as its test finishes.
    # The clock starts when the first test starts, not when Python does: pytest can print a
    # warning and then stay silent while it imports, and that alone passed 8 s (RA-9108).
    (tmp_path / "test_slow.py").write_text(SLOW_TESTS)
    sink = io.BytesIO()
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(tmp_path),
           "-c", os.devnull, str(tmp_path / "test_slow.py")]
    module = watchdog(tmp_path / "ready")
    rc = module.run(cmd, stall_s=8, sink=sink)
    assert rc == 0, sink.getvalue().decode(errors="replace")
    assert module.time.elapsed() > 12.0  # well past the limit on the watchdog's clock, so the dots reset it
    assert b"16 passed" in sink.getvalue() and b"STALLED" not in sink.getvalue()


@pytest.mark.parametrize("code", [0, 1, 5])
def test_exit_codes_pass_through(code: int) -> None:
    assert watchdog().run(py(f"import sys; sys.exit({code})"), stall_s=60, sink=io.BytesIO()) == code


def test_a_run_killed_by_a_signal_reports_128_plus_the_signal() -> None:
    code = "import os, signal; os.kill(os.getpid(), signal.SIGKILL)"
    assert watchdog().run(py(code), stall_s=60, sink=io.BytesIO()) == 137


def test_stderr_reaches_the_output() -> None:
    sink = io.BytesIO()
    assert watchdog().run(py("import sys; sys.stderr.write('boom\\n')"), stall_s=60, sink=sink) == 0
    assert b"boom" in sink.getvalue()


def test_a_command_that_cannot_start_is_refused_without_a_traceback() -> None:
    out = subprocess.run([sys.executable, str(HELPER), "run", "--stall-s", "10", "--", "/definitely/not/a/program"],
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 127
    assert "cannot start" in out.stderr and "Traceback" not in out.stderr


class _BrokenOutput(io.RawIOBase):
    """Breaks on the child's own BREAK line, not on a warning printed while Python starts."""

    def write(self, data) -> int:
        if b"BREAK" in data:
            raise OSError(5, "Input/output error")
        return len(data)


def test_output_that_cannot_be_copied_ends_the_run_with_74(tmp_path: Path) -> None:
    pidfile = tmp_path / "child.pid"
    code = (
        "import os, time\n"
        f"open({str(pidfile)!r}, 'w').write(str(os.getpid()))\n"
        "print('BREAK', flush=True); time.sleep(60)\n"
    )
    module = watchdog(pidfile)
    assert module.run(py(code), stall_s=3, sink=_BrokenOutput()) == 74
    assert module.time.elapsed() < 20
    assert gone(read_pid(pidfile)), "the run outlived a broken output"


@pytest.mark.parametrize("args", [
    [], ["run"], ["run", "--"], ["run", "--", "true"], ["go", "--stall-s", "5", "--", "true"],
    ["run", "--stall-s", "5", "--"], ["run", "--stall-s", "5", "true"],
    *(["run", "--stall-s", bad, "--", "true"] for bad in ("0", "-1", "abc", "nan", "inf", "")),
])
def test_a_malformed_call_is_refused(args: list[str]) -> None:
    # No default stall limit and no unbounded one: the gate block is the one owner of the value.
    out = subprocess.run([sys.executable, str(HELPER), *args], capture_output=True, text=True, timeout=30)
    assert out.returncode == 2 and "usage" in out.stderr


FAKE_PY = """#!/bin/bash
if [ "$1" = "-m" ] && [ "$2" = "pytest" ]; then
  printf '...'
  case "$FAKE_PYTEST" in pass) exit 0 ;; fail) exit 1 ;; esac
  exit 3
fi
exec {real} "$@"
"""


def _gate_block() -> str:
    match = re.search(r"# >>> pytest-limit\n(.*?)# <<< pytest-limit", GATE_SCRIPT.read_text(), re.S)
    assert match, "handoff-loop.sh has no pytest-limit block"
    return match.group(1)


def test_the_gate_block_has_no_total_time_limit() -> None:
    block = _gate_block()
    assert 'scripts/pytest_time_limit.py run --stall-s "$PYTEST_STALL_S" --' in block
    assert "alarm" not in block and "PYTEST_LIMIT" not in block and " record " not in block


@pytest.mark.parametrize("outcome, passed, failed", [("pass", "1", "0"), ("fail", "0", "1")])
def test_the_gate_block_runs_pytest_through_the_watchdog(tmp_path: Path, outcome: str, passed: str,
                                                         failed: str) -> None:
    shim = tmp_path / "fake-python"
    # Quote every path written into shell: the Mac mini's CI mirror runs from a volume with spaces (RA-8171).
    shim.write_text(FAKE_PY.format(real=shlex.quote(sys.executable)))
    shim.chmod(shim.stat().st_mode | stat.S_IEXEC)
    script = "\n".join([
        "set -uo pipefail",
        f"LOG={shlex.quote(str(tmp_path / 'gate.log'))}",
        "PASS=0; FAIL=0; SKIP=0; PY_OK=1",
        f"PY={shlex.quote(str(shim))}",
        "log() { :; }; skip() { SKIP=$((SKIP+1)); }",
        'gate() { shift; if "$@" >>"$LOG" 2>&1; then PASS=$((PASS+1)); else FAIL=$((FAIL+1)); fi; }',
        _gate_block(),
        'echo "PASS=$PASS"',
        'echo "FAIL=$FAIL"',
    ])
    env = {"HOME": str(tmp_path), "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "FAKE_PYTEST": outcome}
    out = subprocess.run(["bash", "-c", script], cwd=REPO_ROOT, env=env, capture_output=True, text=True,
                         timeout=60).stdout
    result = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    assert (result.get("PASS"), result.get("FAIL")) == (passed, failed)
    assert "..." in (tmp_path / "gate.log").read_text()  # the run's output reached the gate log

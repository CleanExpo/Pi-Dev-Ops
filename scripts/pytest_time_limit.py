"""Stall watchdog for the handoff gate's ``pytest tests/`` run (UNI-3552).

    pytest_time_limit.py run --stall-s <seconds> -- <command...>

Runs the command and copies its output through unchanged. It ends the command
only when the command makes no progress: no output byte for ``--stall-s``
seconds. ``pytest -q`` writes one progress character as each test finishes, so a
slow machine or a growing suite keeps the run alive, and a genuine hang (RA-7528,
a thread-lock wait of 6+ minutes) still dies.

Why not a total-time limit: 180 s, 420 s, RA-8171's load scaling and a
per-machine record of the last clean run were each a guess that a clean suite
outgrew, and each blocked every release receipt by killing a run that was still
finishing tests (exit 142). On 24/11/2026 the founder's PC had no record, so the
420 s limit killed the suite at test 8,182 of 13,512 while it still progressed.
A limit on silence does not depend on how many tests there are or how fast the
machine is.

The stall limit has one owner: the gate block in ``scripts/handoff-loop.sh``
passes it, and the reason for its value is written there. This script has no
default and reads no environment, so nothing a caller sets can switch it off.

When it ends a run it kills the command's whole process group (POSIX) and exits
142, the code the old perl alarm gave, so the gate's FAIL reads the same. A
command killed by a signal exits 128 + that signal, and a command that cannot
start exits 127 with one line on stderr, as a shell reports them. Output that
cannot be copied exits 74 (EX_IOERR): the run's verdict is then unknown.

One owner cleans up. ``run`` sweeps the command's process group in its
``finally`` on every exit: normal end, stall, error or stop. A stop (SIGTERM,
Ctrl-C) that arrives before ``run`` owns the child is held, then raised inside
the ``try``, so no stop can land where nothing would clean up. The reader thread
never raises; it records a failure and the watcher decides what it means.
Stdlib only and Python 3.9 compatible, because the gate may run before the venv
is found.
"""
from __future__ import annotations

import contextlib
import math
import os
import signal
import subprocess
import sys
import threading
import time
from typing import BinaryIO, Sequence

KILLED = 142  # 128 + SIGALRM: what the gate's limit has always produced
CANNOT_START = 127  # what a shell reports for a command it cannot run
OUTPUT_FAILED = 74  # EX_IOERR: the run's output could not be copied, so its verdict is unknown
USAGE = "usage: pytest_time_limit.py run --stall-s <seconds> -- <command...>"
POLL_S = 0.5
GRACE_S = 5.0

# A stop (SIGTERM, Ctrl-C) that lands while no run owns a child is held here and raised once one
# does; one that lands during the final sweep is held so the sweep finishes, and main() reports it.
_STOP: dict = {"armed": False, "signum": None}


def _pump(fd: int, sink: BinaryIO, state: dict) -> None:
    """Copy the child's output to ``sink``. Every chunk read counts as progress.

    Never raises: a failure is recorded in ``state["error"]`` and the watcher decides what it means."""
    try:
        while True:
            data = os.read(fd, 65536)
            if not data:
                return
            state["last"] = time.monotonic()
            sink.write(data)
            sink.flush()
    except Exception as exc:  # noqa: BLE001 - any failure here makes the run's verdict unknown
        state["error"] = exc


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _kill(proc: subprocess.Popen) -> None:
    """End the child and everything in its process group: TERM, then KILL after GRACE_S.

    The KILL goes to the group whether or not the child itself has exited: a member that
    ignores TERM must not outlive the child that started it. Costs nothing when the group
    is already gone, so it is safe to call on every exit."""
    if os.name != "posix":
        with contextlib.suppress(OSError):
            proc.kill()
        proc.wait()
        return
    pgid = proc.pid  # start_new_session made the child its own group leader
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, signal.SIGTERM)
    deadline = time.monotonic() + GRACE_S
    while time.monotonic() < deadline:
        proc.poll()  # reap the child, so only live members keep the group alive
        if not _group_alive(pgid):
            break
        time.sleep(0.1)
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, signal.SIGKILL)
    proc.wait()


def _exit_code(returncode: int) -> int:
    return returncode if returncode >= 0 else 128 - returncode


def _output_failed(error: BaseException) -> int:
    print(f"cannot copy the run's output: {error!r}; killed the run, exit {OUTPUT_FAILED}", file=sys.stderr)
    return OUTPUT_FAILED


def _stalled(out: BinaryIO, silent: float, stall_s: float) -> int:
    with contextlib.suppress(OSError, ValueError):  # a broken output must not hide the exit code
        out.write(f"\nSTALLED: no output for {silent:.0f}s (limit {stall_s:.0f}s); "
                  f"killed the run, exit {KILLED}\n".encode())
        out.flush()
    return KILLED


def _arm() -> None:
    """From here a stop raises at once; one held from before is raised now."""
    _STOP["armed"] = True
    if _STOP["signum"] is not None:
        raise SystemExit(128 + _STOP["signum"])


def _watch(proc: subprocess.Popen, out: BinaryIO, stall_s: float) -> int:
    state: dict = {"last": time.monotonic(), "error": None}
    reader = threading.Thread(target=_pump, args=(proc.stdout.fileno(), out, state), daemon=True)
    reader.start()
    while proc.poll() is None:
        if state["error"] is not None:
            return _output_failed(state["error"])
        silent = time.monotonic() - state["last"]
        if silent > stall_s:
            _kill(proc)
            reader.join(GRACE_S)
            return _stalled(out, silent, stall_s)
        time.sleep(POLL_S)
    # A process the run left behind can hold the pipe open; never wait on it forever.
    reader.join(GRACE_S)
    if state["error"] is not None:
        return _output_failed(state["error"])
    return _exit_code(proc.returncode)


def run(cmd: Sequence[str], stall_s: float, sink: BinaryIO | None = None) -> int:
    """Run ``cmd``; return its exit code, or KILLED when it was silent for ``stall_s``."""
    out = sink if sink is not None else sys.stdout.buffer
    try:
        proc = subprocess.Popen(list(cmd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                start_new_session=(os.name == "posix"))
    except (OSError, ValueError) as exc:
        print(f"cannot start {cmd[0]!r}: {exc}", file=sys.stderr)
        return CANNOT_START
    try:
        _arm()
        return _watch(proc, out, stall_s)
    finally:
        _STOP["armed"] = False  # a stop now is held, so it cannot cut the sweep short
        _kill(proc)  # the one cleanup owner: every exit sweeps the run's whole process group


def _on_stop(signum: int, _frame: object) -> None:
    _STOP["signum"] = signum
    if _STOP["armed"]:
        raise SystemExit(128 + signum)


def _parse(argv: list[str]) -> tuple[float, list[str]] | None:
    """``run --stall-s <seconds> -- <command...>``; None for anything else."""
    if len(argv) < 5 or argv[0] != "run" or argv[1] != "--stall-s" or argv[3] != "--":
        return None
    try:
        stall_s = float(argv[2])
    except ValueError:
        return None
    if not math.isfinite(stall_s) or stall_s <= 0:
        return None
    return stall_s, argv[4:]


def main(argv: list[str]) -> int:
    parsed = _parse(argv)
    if parsed is None:
        print(USAGE, file=sys.stderr)
        return 2
    stall_s, cmd = parsed
    if os.name == "posix":
        for signum in (signal.SIGTERM, signal.SIGINT):
            signal.signal(signum, _on_stop)
    rc = run(cmd, stall_s)
    return 128 + _STOP["signum"] if _STOP["signum"] is not None else rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

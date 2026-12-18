"""UNI-3552: every way a gated run can end takes the run's whole process group down.

Two review rounds found runs left alive on four different exit paths: a group member
that ignored TERM, a start-up interrupted before the run was owned, a stop that landed
inside ``Popen``, and a stop while waiting on output after the child had exited. The
watchdog now has one clean-up owner: ``run``'s ``finally`` sweeps the group on every
exit, and a stop that lands before ``run`` owns the child is held and raised inside
the ``try``. These tests drive each path with real processes. POSIX only.
"""
from __future__ import annotations

import io
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.stall_watchdog_helpers import HELPER, gone, py, read_pid, watchdog

pytestmark = pytest.mark.skipif(os.name != "posix", reason="the gate and its process-group kill are POSIX")


def test_a_stall_kills_the_whole_process_group(tmp_path: Path) -> None:
    pidfile = tmp_path / "grandchild.pid"
    code = (
        "import subprocess, sys, time\n"
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        f"open({str(pidfile)!r}, 'w').write(str(p.pid))\n"
        "time.sleep(120)\n"
    )
    assert watchdog(pidfile).run(py(code), stall_s=1.5, sink=io.BytesIO()) == 142
    assert gone(read_pid(pidfile)), "the run's own child outlived the kill"


def test_a_group_member_that_ignores_term_still_dies(tmp_path: Path) -> None:
    # The child exits on TERM, its own child ignores TERM: KILL must still reach the group.
    pidfile = tmp_path / "stubborn.pid"
    stubborn = (
        "import os, signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        f"open({str(pidfile)!r}, 'w').write(str(os.getpid())); time.sleep(120)"
    )
    code = (
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', {stubborn!r}])\n"
        "time.sleep(120)\n"
    )
    assert watchdog(pidfile).run(py(code), stall_s=1.5, sink=io.BytesIO()) == 142
    assert gone(read_pid(pidfile)), "a TERM-ignoring member outlived the kill"


def test_an_interruption_during_start_up_takes_the_run_down(monkeypatch: pytest.MonkeyPatch) -> None:
    module = watchdog()
    started: list[subprocess.Popen] = []
    real_popen = module.subprocess.Popen

    def recording_popen(*args, **kwargs):
        started.append(real_popen(*args, **kwargs))
        return started[-1]

    def interrupted_start(self) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(module.subprocess, "Popen", recording_popen)
    monkeypatch.setattr(module.threading.Thread, "start", interrupted_start)
    with pytest.raises(KeyboardInterrupt):
        module.run(py("import time; time.sleep(60)"), stall_s=60, sink=io.BytesIO())
    monkeypatch.undo()
    assert started and started[0].poll() is not None, "the run outlived an interrupted start"


STOP_DURING_START = """
import importlib.util, os, signal, sys
spec = importlib.util.spec_from_file_location("w", sys.argv[1])
w = importlib.util.module_from_spec(spec); spec.loader.exec_module(w)
real_popen = w.subprocess.Popen
def popen_then_stop(*args, **kwargs):
    child = real_popen(*args, **kwargs)
    open(sys.argv[2], "w").write(str(child.pid))
    os.kill(os.getpid(), signal.SIGTERM)  # the stop lands before run() holds the child
    return child
w.subprocess.Popen = popen_then_stop
sys.exit(w.main(["run", "--stall-s", "60", "--", sys.executable, "-c", "import time; time.sleep(60)"]))
"""


def test_a_stop_during_start_up_takes_the_run_down(tmp_path: Path) -> None:
    driver, pidfile = tmp_path / "driver.py", tmp_path / "child.pid"
    driver.write_text(STOP_DURING_START)
    out = subprocess.run([sys.executable, str(driver), str(HELPER), str(pidfile)], capture_output=True,
                         text=True, timeout=60)
    assert out.returncode == 143, out.stderr
    assert gone(read_pid(pidfile)), "a stop during start-up orphaned the run"


@pytest.mark.parametrize("signum, code", [(signal.SIGTERM, 143), (signal.SIGINT, 130)])
def test_stopping_the_watchdog_takes_the_run_down(tmp_path: Path, signum: int, code: int) -> None:
    pidfile = tmp_path / "child.pid"
    child = (
        "import os, time\n"
        f"open({str(pidfile)!r}, 'w').write(str(os.getpid()))\n"
        "while True:\n"
        "    print('.', end='', flush=True)\n"
        "    time.sleep(0.2)\n"
    )
    stopped = subprocess.Popen([sys.executable, str(HELPER), "run", "--stall-s", "60", "--", sys.executable,
                                "-c", child],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pid = read_pid(pidfile)
    stopped.send_signal(signum)
    assert stopped.wait(timeout=30) == code
    assert gone(pid), "the run outlived the stopped watchdog"


def test_a_stop_after_the_child_exits_still_takes_its_group_down(tmp_path: Path) -> None:
    # The child exits, its own child keeps the output pipe open, and the stop lands while the
    # watchdog waits for the output to close.
    pidfile = tmp_path / "holder.pid"
    code = (
        "import subprocess, sys\n"
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pidfile)!r}, 'w').write(str(p.pid))\n"
    )
    stopped = subprocess.Popen([sys.executable, str(HELPER), "run", "--stall-s", "60", "--", sys.executable,
                                "-c", code],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    holder = read_pid(pidfile)
    time.sleep(1.5)  # the child has exited; the watchdog is waiting on the held pipe
    stopped.send_signal(signal.SIGTERM)
    assert stopped.wait(timeout=30) == 143
    assert gone(holder), "a group member outlived the stopped watchdog"


def test_a_process_left_holding_the_output_does_not_hold_the_gate(tmp_path: Path) -> None:
    ready = tmp_path / "ready"
    code = (
        "import subprocess, sys\n"
        f"open({str(ready)!r}, 'w').close()\n"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        "print('done', flush=True)\n"
    )
    module = watchdog(ready)
    assert module.run(py(code), stall_s=60, sink=io.BytesIO()) == 0
    assert module.time.elapsed() < 15


def test_every_exit_sweeps_the_group(tmp_path: Path) -> None:
    pidfile = tmp_path / "leftover.pid"
    code = (
        "import subprocess, sys\n"
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],\n"
        "                     stdout=subprocess.DEVNULL)\n"
        f"open({str(pidfile)!r}, 'w').write(str(p.pid))\n"
    )
    assert watchdog().run(py(code), stall_s=60, sink=io.BytesIO()) == 0
    assert gone(read_pid(pidfile)), "a process the run left behind outlived the gate"

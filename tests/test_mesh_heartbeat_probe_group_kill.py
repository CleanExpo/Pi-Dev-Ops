"""A timed-out heartbeat probe must not leave descendants running.

Incident 11/12/2026 on the Mac Mini: `tailscale ip -4` hung while the Tailscale
daemon was unhealthy and handed off to a second copy of itself. The old `_run`
used `subprocess.run(timeout=5)`, which kills only the direct child, so every
20-second beat orphaned one more process: 353 of them, load average 187.

The fake probe below reproduces that shape: it starts a long-running grandchild,
records the grandchild's pid, then hangs. After `_run` times out, no process may
survive. POSIX only: Windows has no process groups and its path is unchanged.
"""
import importlib.util
import os
import signal
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")


@pytest.fixture
def heartbeat(monkeypatch):
    # Prevent import-time fallback reads of workstation credentials.
    monkeypatch.setenv("PI_CEO_API_URL", "https://example.invalid")
    monkeypatch.setenv("PI_CEO_API_KEY", "test-only")
    source = Path(__file__).resolve().parents[1] / "mesh" / "heartbeat.py"
    spec = importlib.util.spec_from_file_location("heartbeat_probe_group_kill", source)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A killed grandchild is reparented to init and reaped; on some hosts it can
    # linger briefly as a zombie, which is dead for this purpose.
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split(")")[-1].split()[0] != "Z"
    except OSError:
        return True


def _wait_gone(pid: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.05)
    return not _alive(pid)


@pytest.fixture
def hanging_probe(tmp_path):
    """A /bin/sh probe that forks a 60 s grandchild, writes its pid, then hangs.

    /bin/sh, not a sys.executable shebang: a venv path with spaces breaks shebangs.
    The grandchild's output goes to /dev/null so it does not hold the probe's pipe.
    """
    pid_file = tmp_path / "grandchild.pid"
    script = tmp_path / "fake-tailscale.sh"
    script.write_text(
        "sleep 60 >/dev/null 2>&1 </dev/null &\n"
        f'echo $! > "{pid_file}"\n'
        "exec sleep 60\n"
    )
    survivors: list[int] = []
    yield ["/bin/sh", str(script)], pid_file, survivors
    for pid in survivors:  # never leave the test's own processes behind
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def _grandchild_pid(pid_file: Path) -> int:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        text = pid_file.read_text().strip() if pid_file.exists() else ""
        if text:
            return int(text)
        time.sleep(0.05)
    raise AssertionError("fake probe never recorded its grandchild pid")


def test_timed_out_probe_leaves_no_grandchild(heartbeat, hanging_probe):
    cmd, pid_file, survivors = hanging_probe
    started = time.monotonic()
    assert heartbeat._run(cmd, timeout=1) == ""
    assert time.monotonic() - started < 10, "_run must return soon after its timeout"

    grandchild = _grandchild_pid(pid_file)
    survivors.append(grandchild)
    assert _wait_gone(grandchild, 3), (
        f"grandchild pid {grandchild} survived the probe timeout (process leak)"
    )


def test_probe_is_skipped_once_after_a_timeout(heartbeat, hanging_probe, tmp_path):
    cmd, pid_file, survivors = hanging_probe
    assert heartbeat._run(cmd, timeout=1) == ""
    survivors.append(_grandchild_pid(pid_file))
    pid_file.unlink()

    # Next beat: the same binary is not started again while it is known to hang.
    started = time.monotonic()
    assert heartbeat._run(cmd, timeout=1) == ""
    assert time.monotonic() - started < 0.5
    assert not pid_file.exists(), "probe ran again in the beat right after a timeout"

    # The beat after that probes again, so a recovered daemon is seen.
    assert heartbeat._run(cmd, timeout=1) == ""
    survivors.append(_grandchild_pid(pid_file))


def test_successful_probe_returns_stripped_output(heartbeat, tmp_path):
    script = tmp_path / "ok.sh"
    script.write_text("echo '  100.64.0.7  '\n")
    assert heartbeat._run(["/bin/sh", str(script)], timeout=5) == "100.64.0.7"


def test_missing_binary_is_best_effort(heartbeat, tmp_path):
    assert heartbeat._run([str(tmp_path / "no-such-tailscale"), "ip", "-4"]) == ""

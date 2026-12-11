"""Run a short probe command so that a timeout leaves no process behind (POSIX).

subprocess.run(timeout=) kills only the direct child. A probe that hands off to a
second process (tailscale does, when its daemon is unhealthy) then leaves that
process orphaned. Incident 11/12/2026: the mesh heartbeat on the Mac Mini left
353 orphaned `tailscale ip -4` processes, load average 187 on 10 cores.

Here the probe starts in its own session, so it leads a new process group, and a
timeout kills that whole group before the call returns.
"""
from __future__ import annotations

import os
import signal
import subprocess


def run_in_own_group(cmd: list[str], timeout: float) -> str:
    """Return the probe's stripped stdout.

    Raises subprocess.TimeoutExpired after the whole process group is killed, and
    OSError when the command cannot start.
    """
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        start_new_session=True,
    )
    try:
        out, _ = proc.communicate(timeout=timeout)
        return out.strip()
    finally:
        if proc.returncode is None:
            kill_group(proc)


def kill_group(proc: subprocess.Popen) -> None:
    """Kill the probe's process group, close its pipes and reap the probe."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass
    try:
        proc.kill()
    except OSError:
        pass
    for stream in (proc.stdout, proc.stderr):
        try:
            if stream:
                stream.close()
        except OSError:
            pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass

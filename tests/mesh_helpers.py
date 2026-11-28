"""tests/mesh_helpers.py — shared fixtures-support for the mesh runner suites.

`test_mesh_runner_idle_autoclaim.py` and `test_mesh_runner_claim_reporting.py`
both load `mesh/runner.py` by path, both need a sentinel to end `main()`'s
loop deliberately, and both need a fake agent process that exits cleanly. Those
three were duplicated, and `ImmediateProc`/`_DoneProc` had drifted apart
slightly, which is the usual way two copies of a fake stop agreeing about what
they are faking.

Extracted when the autoclaim suite needed one more line and had none to spare:
it sits exactly on its 539-line size-gate baseline, and the repo's rule is to
extract rather than shave prose to fit.
"""
from __future__ import annotations

import functools
import importlib.util
import sys
import threading
import time
import types
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
_REAL_POPEN = __import__("subprocess").Popen  # captured before any test patches it
_REAL_SLEEP = time.sleep  # likewise: what every caller but the code under test still gets


def load_module(name: str, rel: str):
    """Import a repo module by path, exactly as the runner's tests expect.

    `mesh/runner.py` reads several environment variables at module scope
    (`MESH_REPO_DIR`, `MESH_MAX_CLAIMS`, …), so callers that want to control
    those must set or clear them BEFORE calling this.
    """
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Break(Exception):
    """Raised from a patched sleep to end `main()`'s loop deliberately.

    The loop only reaches its poll sleep once the work queue has drained, so
    arriving here is itself the assertion that it drained rather than spinning.
    """


@functools.lru_cache(maxsize=None)
def _repo_code(filename: str) -> bool:
    """True when `filename` is a source file of this repository: code a test
    drives. The standard library and installed packages are not, wherever the
    virtualenv sits, and neither is code with no file (`<string>`, `<frozen ...>`):
    such a name is not a path, and resolving it would place it under the
    working directory, which is this repository whenever the suite runs."""
    try:
        parts = Path(filename).resolve().relative_to(REPO_ROOT).parts if Path(filename).is_absolute() else ()
    except (OSError, ValueError):
        return False
    return bool(parts) and not parts[0].startswith(".") and "site-packages" not in parts


def install_sleep_fake(monkeypatch, mod, stop_when=None, *, each=None) -> list:
    """Replace `mod.time.sleep` with a fake that answers only to the code under test.

    `mod.time` is the standard `time` module, so whatever is put there is the
    sleep for every caller in the process (RA-8670). This fake records, and can
    raise, only for a call made on the thread that installed it, by a file of
    this repository. Every other call goes to the real `time.sleep`, untouched
    and uncounted. That is two callers a test never meant to count:

      - another thread, such as one left over from an earlier test;
      - the standard library on the owner's own thread: `Popen.wait(timeout=...)`
        polls with `time.sleep` until the child is reaped, so a loop that runs
        `subprocess.run(..., timeout=...)` spends a count whenever the child is
        slow to exit, and a raise there lands inside `subprocess`.

    Returns the list of seconds the code under test asked to sleep. On each
    counted call: the seconds are appended, `each(secs)` runs if given, then
    `Break` is raised if `stop_when(calls)` is true. This is the one place a
    test may put a fake that raises or keeps state on the shared `time.sleep`;
    `test_no_handwritten_sleep_fake.py` refuses any other.
    """
    owner = threading.get_ident()
    calls: list = []

    def sleep(secs):
        if threading.get_ident() != owner or not _repo_code(sys._getframe(1).f_code.co_filename):
            return _REAL_SLEEP(secs)
        calls.append(secs)
        if each is not None:
            each(secs)
        if stop_when is not None and stop_when(calls):
            raise Break()

    monkeypatch.setattr(mod.time, "sleep", sleep)
    return calls


class GroupLeaderPid:
    """A real pid for a fake agent handle (UNI-2963 review r10): on POSIX a handle without a pid
    is now never reaped, so fakes carry the pid of a process that led its own group, exited and
    was reaped. Its group is provably empty, so stop()'s end_group() answers "gone" honestly.
    One short-lived `true` per handle keeps the pid-reuse window to the length of a test."""

    @property
    def pid(self):
        if "_pid" not in self.__dict__:  # the REAL Popen: tests patch subprocess.Popen to return fakes
            leader = _REAL_POPEN(["true"], start_new_session=hasattr(__import__("os"), "killpg"))
            leader.wait()
            self.__dict__["_pid"] = leader.pid
        return self.__dict__["_pid"]


class ImmediateProc(GroupLeaderPid):
    """A fake agent process that has already exited cleanly on first poll.

    `returncode` is set as well as `poll()` because `_wait_for_agent` reads
    `getattr(proc, "returncode", status)` — without it the attribute lookup
    falls through to the poll status, which happens to agree here but would
    hide a real divergence in any test that set a non-zero exit.
    """

    returncode = 0

    def poll(self):
        """Clean exit, immediately — so `_wait_for_agent` lands `done`."""
        return 0

    def wait(self, timeout=None):
        """Already exited; nothing to wait for."""
        return 0

    def terminate(self):
        """No-op: there is no real process to signal."""

    def kill(self):
        """No-op: there is no real process to signal."""


def secret_token() -> str:
    """An Anthropic-API-key-shaped string, assembled at runtime so no key-like literal sits in source."""
    return "sk-ant-" + "api03-" + "Ab3_" * 24


def server_only_secret() -> str:
    """A secret shape the runner's transcript bank does not recognise (UNI-2796 review round 4)."""
    return "token='" + "qwertyuiop" + "asdfghjklz'"


def hostile_exception(base):
    """An exception class whose NAME is the secret (UNI-2796 review round 5)."""
    return type("SECRET_QWERTY_12345", (base,), {})


class UnprintableError(Exception):
    """An exception whose `__str__` raises (UNI-2796 review round 13)."""

    def __str__(self):
        raise ValueError("cannot print")


class InterruptOnce:
    """A real Popen whose first call to `step` raises KeyboardInterrupt (UNI-2796 review round 14).

    For `terminate` the interrupt lands after the signal is sent, so the agent
    still exits promptly; for every other step it lands before the call.
    """

    def __init__(self, proc, step):
        self._proc, self._step = proc, step

    def __getattr__(self, name):
        attr = getattr(self._proc, name)
        if name != self._step or not callable(attr):
            return attr

        def once(*args, **kwargs):
            self._step = None
            if name == "terminate":
                attr(*args, **kwargs)
            raise KeyboardInterrupt

        return once
# RA-7780: stands in for `mesh/ship_run.py` in suites that fake `subprocess.run` and
# are not about shipping. Their fake returns None, which the real module cannot read,
# and a run must ship before it lands `done`. The module's own behaviour is proven
# against real git in tests/test_mesh_runner_ships_own_work.py.
SHIPPED = types.SimpleNamespace(start_point=lambda *a, **k: "0" * 40,
                                settle=lambda *a, **k: None,
                                keep=lambda *a, **k: None)  # UNI-2963: WIP keep, faked with the ship


def short_temp_alias(tmp_path: Path) -> tuple[Path, Path]:
    """(alias, real): a temp dir and another name for it (RA-7801).

    On Windows, creating a folder with a space makes a real 8.3 short name
    (`DISAST~1`), exactly what the PC's scheduled task was handed as TEMP.
    Elsewhere a symlink stands in for it. On Windows there is no fallback: a
    missing short name fails the test, so a green run always exercised one."""
    real = tmp_path / "Disaster Recovery 4"
    real.mkdir()
    if sys.platform == "win32":
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        got = ctypes.windll.kernel32.GetShortPathNameW(str(real), buf, len(buf))
        assert got and "~" in Path(buf.value).name, f"no 8.3 short name for {real}: {buf.value!r}"
        assert Path(buf.value).resolve() == real.resolve()
        return Path(buf.value), real.resolve()
    alias = tmp_path / "short-alias"
    alias.symlink_to(real, target_is_directory=True)
    return alias, real.resolve()


# RA-7910: claim/self re-reads each cached candidate by id before claiming it, so a
# fake Linear that serves the queue must also answer `query{issue(id:"X")…}` as Linear
# does: that one ticket, or null. A ticket the list query returned is in the mesh pool
# (that is the query's filter), so it reads back open and labelled unless it says otherwise.
IN_POOL = {"labels": {"nodes": [{"name": "mesh:auto"}]}, "state": {"name": "Todo", "type": "unstarted"}}


def is_issue_read(query: str) -> bool:
    """True for Linear's single-ticket read (`mesh_lanes.explicit`)."""
    return query.startswith("query{issue(")


def issue_by_id(query: str, nodes) -> dict:
    """Linear's answer to `query{issue(id:"X")…}` over the fake's queue."""
    ident = query.split('issue(id:"', 1)[1].split('"', 1)[0]
    node = next((n for n in nodes if n.get("identifier") == ident), None)
    return {"issue": None if node is None else {**IN_POOL, **node}}

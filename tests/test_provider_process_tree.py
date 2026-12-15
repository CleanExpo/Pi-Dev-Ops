"""UNI-3306: a stop leaves nothing running, even when the process list is unreadable or the CLI already exited."""
import itertools
import os
import subprocess
import sys
import threading
import time

import pytest

from app.server import provider_execution as pe
from test_provider_execution_stop import _ESCAPING_CLI, _alive, _gone, _wait_for

pytestmark = pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX")


_DENIED_PS = "#!/bin/sh\necho 'ps: permission denied' >&2\nexit 1\n"
_HANGING_PS = "#!/bin/sh\nexec sleep 30\n"


@pytest.mark.parametrize("fake_ps", [_DENIED_PS, _HANGING_PS], ids=["ps-denied", "ps-hangs"])
def test_unreadable_process_list_is_warned_and_cannot_stretch_the_stop(fake_ps, tmp_path, monkeypatch, caplog):
    from app.server import provider_process_tree as tree
    ps = tmp_path / "ps"
    ps.write_text(fake_ps)
    ps.chmod(0o755)
    monkeypatch.setattr(tree, "PS", str(ps), raising=False)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")  # older code ran ps from PATH
    pidfile = tmp_path / "pids"
    cli = tmp_path / "fake-claude"
    cli.write_text(_ESCAPING_CLI.format(pidfile=str(pidfile)))
    cli.chmod(0o755)
    monkeypatch.setattr(pe, "CLAUDE_CLI", str(cli))
    stop, result = threading.Event(), {}
    worker = threading.Thread(target=lambda: result.update(
        out=pe._claude_process("prompt", "claude-test", 120, stop)))
    worker.start()
    parent, escaped = _wait_for(pidfile)
    try:
        with caplog.at_level("WARNING", logger=tree.__name__):
            started = time.monotonic()
            stop.set()
            worker.join(timeout=10)
            elapsed = time.monotonic() - started
        assert not worker.is_alive() and result["out"][0] == pe.STOPPED_RC
        assert elapsed < 5.0, elapsed
        assert _gone(parent) == []
        warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
        assert any("process list could not be read" in w for w in warnings), warnings
    finally:
        if _alive(escaped):
            os.kill(escaped, 9)


_ESCAPE_THEN_EXIT_CLI = """#!/usr/bin/env python3
import os, subprocess, sys
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], start_new_session=True)
with open({pidfile!r}, "w") as f:
    f.write(f"{{os.getpid()}} {{child.pid}}")
"""


def test_escaped_child_of_a_cli_that_already_exited_is_still_stopped(tmp_path, monkeypatch, caplog):
    from app.server import provider_process_tree as tree
    pidfile = tmp_path / "pids"
    cli = tmp_path / "fake-claude"
    cli.write_text(_ESCAPE_THEN_EXIT_CLI.format(pidfile=str(pidfile)))
    cli.chmod(0o755)
    monkeypatch.setattr(pe, "CLAUDE_CLI", str(cli))
    stop, result = threading.Event(), {}
    worker = threading.Thread(target=lambda: result.update(
        out=pe._claude_process("prompt", "claude-test", 120, stop)))
    worker.start()
    parent, escaped = _wait_for(pidfile)
    try:
        assert _gone(parent) == []  # the CLI exited; its child was reparented before any scan
        with caplog.at_level("WARNING", logger=tree.__name__):
            started = time.monotonic()
            stop.set()
            worker.join(timeout=10)
            elapsed = time.monotonic() - started
        assert not worker.is_alive() and result["out"][0] == pe.STOPPED_RC
        assert elapsed < 5.0, elapsed
        warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
        assert _gone(escaped) == [] or any(f"process {escaped}" in w for w in warnings), (
            "an escaped child was left running with no warning naming it")
        assert _gone(escaped) == [], f"escaped child left running: {warnings}"
    finally:
        if _alive(escaped):
            os.kill(escaped, 9)


_mac_only = pytest.mark.skipif(sys.platform != "darwin", reason="libproc is macOS")


@_mac_only
def test_escaped_child_is_stopped_when_lsof_is_too_slow_to_answer(tmp_path, monkeypatch, caplog):
    """RA-8681: on a busy Mac lsof overran its time slice and the child was left running."""
    from app.server import provider_process_tree as tree
    slow = tmp_path / "lsof"
    slow.write_text("#!/bin/sh\nexec sleep 30\n")
    slow.chmod(0o755)
    monkeypatch.setattr(tree, "LSOF", str(slow))
    test_escaped_child_of_a_cli_that_already_exited_is_still_stopped(tmp_path, monkeypatch, caplog)
    assert not [r for r in caplog.records if "could not be read" in r.getMessage()]


@_mac_only
def test_libproc_finds_the_same_holder_as_lsof():
    from app.server import provider_process_tree as tree
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        fds = [child.stdout.fileno(), child.stderr.fileno()]
        # 120 s, not 30: one full lsof -u scan on a busy Mac measured 25-31 s (Mac Mini, 15/12/2026),
        # so a 30 s budget made the lsof side return None and failed this test with no product fault.
        found = tree._libproc_holders(fds, 120, os.getpid())
        assert found is not None and child.pid in found
        assert found == tree._lsof_holders(fds, 120, os.getpid())
    finally:
        child.kill()
        child.communicate()


@_mac_only
def test_libproc_reads_as_unreadable_not_empty(monkeypatch):
    from app.server import provider_process_tree as tree
    r, w = os.pipe()
    try:
        assert tree._libproc_holders([r], 5, os.getpid()) == set(), "control: nobody else holds this pipe"
        assert tree._libproc_holders([r, 99999], 5, os.getpid()) is None, "an fd we cannot identify"
        monkeypatch.setattr(tree, "_MAX_PIDS", 1)
        assert tree._libproc_holders([r], 5, os.getpid()) is None, "a truncated process list"
        monkeypatch.undo()
        ticks = itertools.count()
        monkeypatch.setattr(tree.time, "monotonic", lambda: float(next(ticks)))
        assert tree._libproc_holders([r], 0.5, os.getpid()) is None, "a scan that ran out of time"
        monkeypatch.undo()

        def no_library():
            raise OSError("libproc is missing")
        monkeypatch.setattr(tree, "_libproc", no_library)
        assert tree._libproc_holders([r], 5, os.getpid()) is None
    finally:
        os.close(r)
        os.close(w)


def test_lsof_is_asked_when_libproc_cannot_answer(monkeypatch):
    from app.server import provider_process_tree as tree
    asked = []
    monkeypatch.setattr(tree.os.path, "isdir", lambda p: False)
    monkeypatch.setattr(tree.sys, "platform", "darwin")
    monkeypatch.setattr(tree, "_libproc_holders", lambda fds, t, me: None)
    monkeypatch.setattr(tree, "_lsof_holders", lambda fds, t, me: asked.append(t) or {4242})
    assert tree._holder_pids([1], 0.75, 1) == {4242}
    assert asked and asked[0] <= 0.75, "the fallback must share the caller's time slice"


def test_warning_names_every_process_recorded_before_the_read_failed(monkeypatch, caplog):
    from app.server import provider_process_tree as tree
    monkeypatch.setattr(tree, "_holder_pids", lambda fds, t, me: None)
    monkeypatch.setattr(tree, "ps_table", lambda t: None)
    known = {4243: "Sun Nov  8 14:00:01 2026 | worker-a", 4244: "Sun Nov  8 14:00:02 2026 | worker-b"}
    with caplog.at_level("WARNING", logger=tree.__name__):
        tree.stop_tree(_Proc(), known, budget_s=0.5, grace_s=0.1, fds=[1])
    warnings = " ".join(r.getMessage() for r in caplog.records)
    assert "could not be read" in warnings
    assert "process 4243: " in warnings and "process 4244: " in warnings and "worker-b" in warnings


def _rows(**started):
    """A process list holding pid 4242, started at the given time, running the given command."""
    return {4242: (1, "S", f"{started['at']} | {started['cmd']}")}


@pytest.mark.parametrize("before, after, signalled", [
    (_rows(at="Sun Nov  8 14:00:01 2026", cmd="child"), _rows(at="Sun Nov  8 14:09:59 2026", cmd="unrelated"), False),
    ({}, _rows(at="Sun Nov  8 14:09:59 2026", cmd="unrelated"), False),
    (_rows(at="Sun Nov  8 14:00:01 2026", cmd="stub"), _rows(at="Sun Nov  8 14:00:01 2026", cmd="exec-ed"), True),
], ids=["pid-reused", "started-meanwhile", "same-process-after-exec"])
def test_holder_is_signalled_only_if_it_is_the_process_that_was_searched(
        before, after, signalled, monkeypatch, caplog):
    from app.server import provider_process_tree as tree
    scanned = []
    monkeypatch.setattr(tree, "_holder_pids", lambda fds, t, me: scanned.append(1) or {4242})
    monkeypatch.setattr(tree, "ps_table", lambda t: {1: (0, "S", "boot | init"), **(after if scanned else before)})
    killed = []
    monkeypatch.setattr(tree, "kill_pid", lambda pid, sig: killed.append(pid))
    with caplog.at_level("WARNING", logger=tree.__name__):
        tree.stop_tree(_Proc(), {}, budget_s=0.5, grace_s=0.1, fds=[1])
    assert (4242 in killed) is signalled
    assert "process 4242" in caplog.text, "a holder still running must be named"


class _GrowingLib:
    """A libproc whose only other process opens more files between the size call and the read."""

    def __init__(self, tree, fds_open):
        self.tree, self.fds_open = tree, fds_open

    def proc_listpids(self, kind, uid, buf, size):
        buf[0] = 4242
        return 4

    def proc_pidinfo(self, pid, flavor, arg, buf, size):
        if buf is None:
            return 8
        count = 1 if pid != 4242 else min(self.fds_open, size // 8)
        for i in range(count):
            buf[i].fd, buf[i].type = (3, 6) if pid != 4242 else (i, 6 if i == self.fds_open - 1 else 1)
        return count * 8

    def proc_pidfdinfo(self, pid, fd, flavor, ref, size):
        info = ref._obj
        info.handle, info.peer = (1, 2) if pid != 4242 else (2, 1)
        return size


@pytest.mark.parametrize("fds_open, expected", [(66, {4242}), (10 ** 6, None)], ids=["grew-once", "kept-growing"])
def test_file_list_that_outgrew_the_buffer_is_never_read_as_empty(fds_open, expected, monkeypatch):
    from app.server import provider_process_tree as tree
    monkeypatch.setattr(tree, "_libproc", lambda: _GrowingLib(tree, fds_open))
    assert tree._libproc_holders([3], 5, 1) == expected


def test_lsof_fallback_shares_one_deadline(tmp_path, monkeypatch):
    from app.server import provider_process_tree as tree
    given = []

    def slow_lsof(args, timeout_s):
        given.append(timeout_s)
        time.sleep(0.1)
        return [(1, "d", "0xabc")]

    monkeypatch.setattr(tree, "_lsof", slow_lsof)
    tree._lsof_holders([1, 2], 0.5, 1)
    assert given[0] <= 0.5 and given[1] <= 0.4 and given[2] <= 0.3, given
    monkeypatch.undo()
    assert tree._lsof(["-u", "0"], 0) is None and tree._lsof(["-u", "0"], -1) is None


class _Proc:
    pid = 2 ** 22 + 12345  # no such process group; killpg is a no-op

    def wait(self, timeout=None):
        return 0


def test_unidentified_pipe_holder_is_named_but_never_signalled(monkeypatch, caplog):
    from app.server import provider_process_tree as tree
    monkeypatch.setattr(tree, "_holder_pids", lambda fds, t, me: {4242})
    monkeypatch.setattr(tree, "ps_table", lambda t: None)
    killed = []
    monkeypatch.setattr(tree, "kill_pid", lambda pid, sig: killed.append(pid))
    with caplog.at_level("WARNING", logger=tree.__name__):
        tree.stop_tree(_Proc(), {}, budget_s=0.5, grace_s=0.1, fds=[1])
    warnings = " ".join(r.getMessage() for r in caplog.records if r.levelname == "WARNING")
    assert 4242 not in killed, "a pid that may have been reused was signalled without its identity"
    assert "4242" in warnings, f"the pipe holder was not named in a warning: {warnings!r}"


def test_lsof_path_finds_the_holder_of_our_pipe_by_its_address(monkeypatch):
    from app.server import provider_process_tree as tree
    me = os.getpid()
    own = [(me, "d", "0xabc")]
    users = own + [(4242, "n->", "0xabc"), (777, "n->", "0xdef")]
    monkeypatch.setattr(tree, "_lsof", lambda args, t: own if "-p" in args else users)
    assert tree._lsof_holders([1], 0.5, me) == {4242}
    monkeypatch.setattr(tree, "_lsof", lambda args, t: None)
    assert tree._lsof_holders([1], 0.5, me) is None, "an lsof failure must read as unreadable, not empty"


def test_reused_pid_running_the_same_command_is_not_signalled(monkeypatch):
    from app.server import provider_process_tree as tree
    started = {"now": "Sun Nov  8 14:00:01 2026"}

    def fake_run(argv, **kw):
        fmt = argv[argv.index("-o") + 1]
        start = f" {started['now']}" if "lstart" in fmt else ""
        rows = [f"{os.getpid()} 1 S{start} python", f"500 {os.getpid()} S{start} /usr/bin/worker --x"]
        return subprocess.CompletedProcess(argv, 0, "\n".join(rows) + "\n", "")

    monkeypatch.setattr(tree.subprocess, "run", fake_run)
    known = tree.descendants(os.getpid(), 0.5)
    assert 500 in known
    started["now"] = "Sun Nov  8 14:09:59 2026"  # pid 500 ended and was reused by the same command
    assert tree.live(known, 0.5) == {}, "a reused pid with the same command would be signalled"

"""Controls for heavy_lock.py, the shared first-come-first-served heavy-run lock (UNI-3542).

Every waiter here is a real separate process, and the interop tests use the real
/usr/bin/lockf, because the defects are between processes. Plain Python, as
scripts/run-estate-checks.py runs it:
    python3 skills/done-harness/scripts/test_heavy_lock.py      (exit 1 on any failure)
"""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import heavy_lock  # noqa: E402

HL = os.path.join(HERE, "heavy_lock.py")
LOCKF = "/usr/bin/lockf"
PY = sys.executable
SPAWNED = []  # every child, so a failing test never leaves a holder or waiter behind


def spawn(args, **kw):
    p = subprocess.Popen(args, **kw)
    SPAWNED.append(p)
    return p


def wait_for(pred, what, limit=20.0):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if pred():
            return
        time.sleep(0.05)
    raise AssertionError("timed out waiting for: " + what)


def waiters(lock):
    return [w for w in heavy_lock.status(lock)["waiters"] if w.get("alive")]


def gate_cmd(gate):
    """Hold until the gate file exists; gives up after 60 s so a failed test leaves no orphan."""
    return [PY, "-c", "import os,sys,time\nt=time.time()\n"
            "while not os.path.exists(sys.argv[1]) and time.time()-t<60: time.sleep(0.05)", gate]


HOLD_SRC = ("import os,sys,time\ns=time.time(); open(sys.argv[2],'w').close()\n"
            "while not os.path.exists(sys.argv[1]) and time.time()-s<60: time.sleep(0.05)\n"
            "if len(sys.argv) > 3: open(sys.argv[3],'a').write('%s %r %r\\n' % (sys.argv[4], s, time.time()))")


def bare_holder(lock, gate, flags=("-k",), log=None, name="BARE"):
    """A real /usr/bin/lockf holding `lock` until `gate` exists. Returns once it holds:
    the held command itself writes a ready file, so no sleep stands in for "it has started"."""
    ready = gate + ".ready"
    extra = [log, name] if log else []
    p = spawn([LOCKF] + list(flags) + [lock, PY, "-c", HOLD_SRC, gate, ready] + extra)
    wait_for(lambda: os.path.exists(ready), "bare lockf holder to start")
    return p


def record_cmd(log, name, hold=0.0):
    """A command that appends `name start end` to log, holding for `hold` seconds."""
    return [PY, "-c",
            "import sys,time; s=time.time(); time.sleep(%r); "
            "open(sys.argv[1],'a').write('%%s %%r %%r\\n' %% (sys.argv[2], s, time.time()))"
            % hold, log, name]


def hl_run(lock, cmd, wait=None):
    args = [PY, HL, "run", "--lock", lock]
    if wait is not None:
        args += ["--wait", str(wait)]
    return spawn(args + ["--"] + cmd, stderr=subprocess.PIPE, text=True)


def read_log(log):
    if not os.path.exists(log):
        return []
    rows = []
    for line in open(log).read().splitlines():
        name, s, e = line.split()
        rows.append((name, float(s), float(e)))
    return rows


def test_three_waiters_are_served_in_arrival_order(tmp):
    # Three trials, so a lock with no ordering passes by chance at most 1 in 216.
    for trial in range(3):
        lock = os.path.join(tmp, "fifo-%d.lock" % trial)
        log = os.path.join(tmp, "fifo-%d.log" % trial)
        gate = os.path.join(tmp, "gate-%d" % trial)
        holder = hl_run(lock, gate_cmd(gate))
        wait_for(lambda: heavy_lock.status(lock)["holder"] is not None, "first holder")
        procs = []
        for i, name in enumerate(("A", "B", "C")):
            procs.append(hl_run(lock, record_cmd(log, name, 0.1)))
            # Arrival order is enforced by waiting for each ticket before the next starts.
            wait_for(lambda: len(waiters(lock)) == i + 1, "ticket %s" % name)
        open(gate, "w").close()
        for p in [holder] + procs:
            assert p.wait(timeout=60) == 0, p.stderr.read()
        order = [r[0] for r in read_log(log)]
        assert order == ["A", "B", "C"], "trial %d served %s" % (trial, order)


def test_a_dead_waiter_does_not_block_the_queue(tmp):
    lock = os.path.join(tmp, "dead.lock")
    log = os.path.join(tmp, "dead.log")
    gate = os.path.join(tmp, "dead-gate")
    holder = hl_run(lock, gate_cmd(gate))
    wait_for(lambda: heavy_lock.status(lock)["holder"] is not None, "holder")
    doomed = hl_run(lock, record_cmd(log, "DOOMED"))
    wait_for(lambda: len(waiters(lock)) == 1, "doomed ticket")
    live = hl_run(lock, record_cmd(log, "LIVE"))
    wait_for(lambda: len(waiters(lock)) == 2, "live ticket")
    os.kill(doomed.pid, signal.SIGKILL)  # a crash: no cleanup code runs
    doomed.wait(timeout=10)
    open(gate, "w").close()
    assert holder.wait(timeout=30) == 0
    try:
        rc = live.wait(timeout=20)
    except subprocess.TimeoutExpired:
        live.kill()
        raise AssertionError("the live waiter is stuck behind a dead waiter's ticket: %s"
                             % heavy_lock.status(lock))
    assert rc == 0 and [r[0] for r in read_log(log)] == ["LIVE"]
    assert heavy_lock.status(lock)["waiters"] == [], "the dead ticket was left in the queue"


def _bare_lockf_excludes_ticket_holder(tmp, flags):
    tag = "k" if flags else "nok"
    lock = os.path.join(tmp, "interop-%s.lock" % tag)
    log = os.path.join(tmp, "interop-%s.log" % tag)
    gate = os.path.join(tmp, "interop-%s-gate" % tag)
    bare = bare_holder(lock, gate, flags, log=log)
    ticket = hl_run(lock, record_cmd(log, "TICKET"))
    # Release only once the ticket process is live (queued, or wrongly already run).
    wait_for(lambda: waiters(lock) or "TICKET" in [r[0] for r in read_log(log)],
             "ticket process to reach the queue")
    time.sleep(0.5)  # a ticket holder that ignores the real lock runs inside this window
    open(gate, "w").close()
    assert bare.wait(timeout=30) == 0
    assert ticket.wait(timeout=30) == 0, ticket.stderr.read()
    rows = dict((r[0], r[1:]) for r in read_log(log))
    assert set(rows) == {"BARE", "TICKET"}, rows
    assert rows["TICKET"][0] >= rows["BARE"][1], (
        "ticket holder ran while bare lockf %s held the lock: %s" % (flags, rows))


def test_a_bare_lockf_holder_excludes_a_ticket_holder(tmp):
    _bare_lockf_excludes_ticket_holder(tmp, ["-k"])


def test_a_bare_lockf_holder_without_k_excludes_a_ticket_holder(tmp):
    # lockf without -k unlinks the file on exit: the case the inode re-check exists for.
    _bare_lockf_excludes_ticket_holder(tmp, [])


def test_a_ticket_holder_excludes_bare_lockf(tmp):
    lock = os.path.join(tmp, "reverse.lock")
    gate = os.path.join(tmp, "reverse-gate")
    holder = hl_run(lock, gate_cmd(gate))
    wait_for(lambda: heavy_lock.status(lock)["holder"] is not None, "holder")
    rc = subprocess.run([LOCKF, "-k", "-t", "0", lock, "true"], capture_output=True).returncode
    open(gate, "w").close()
    holder.wait(timeout=30)
    assert rc == 75, "bare lockf got the lock while a ticket holder held it (rc=%s)" % rc


def test_a_lock_wait_that_expires_never_runs_the_command(tmp):
    lock = os.path.join(tmp, "expire.lock")
    log = os.path.join(tmp, "expire.log")
    gate = os.path.join(tmp, "expire-gate")
    bare = bare_holder(lock, gate)
    p = hl_run(lock, record_cmd(log, "RAN"), wait=0.5)
    try:
        rc = p.wait(timeout=30)
        err = p.stderr.read()
    finally:
        open(gate, "w").close()  # released only after the waiter has given up
        bare.wait(timeout=30)
    assert rc == heavy_lock.EXIT_LOCK_WAIT and "did not run: lock wait" in err, (rc, err)
    assert read_log(log) == []
    assert heavy_lock.status(lock)["waiters"] == []


def test_the_run_timeout_starts_after_the_lock_is_acquired(tmp):
    lock = os.path.join(tmp, "timer.lock")
    log = os.path.join(tmp, "timer.log")
    gate = os.path.join(tmp, "timer-gate")
    bare = bare_holder(lock, gate)
    p = spawn([PY, HL, "run", "--lock", lock, "--timeout", "5", "--"]
              + record_cmd(log, "RAN", 0.1), stderr=subprocess.PIPE, text=True)
    wait_for(lambda: len(waiters(lock)) == 1, "the timed job to queue")
    time.sleep(6)  # queued longer than its whole time limit
    open(gate, "w").close()
    rc = p.wait(timeout=30)
    bare.wait(timeout=30)
    assert rc == 0, "a 0.1 s job with a 5 s limit failed after a 6 s queue wait: %s %s" % (
        rc, p.stderr.read())


# --- UNI-3782: a waiter whose own ancestor holds the lock can never get it ---

def gate_then(gate, cmd):
    """Wait for the gate file, then run cmd as a CHILD of this process and exit with its status."""
    return [PY, "-c", "import os,subprocess,sys,time\nt=time.time()\n"
            "while not os.path.exists(sys.argv[1]) and time.time()-t<60: time.sleep(0.05)\n"
            "raise SystemExit(subprocess.call(sys.argv[2:]))", gate] + cmd


def inner_run(lock, log):
    """argv of a `heavy_lock.py run` to be started by whatever already holds `lock`. Without the
    refusal it sits out the whole 20 s wait and says "lock wait": the message, not a stopwatch,
    is what tells the two apart."""
    return [PY, HL, "run", "--lock", lock, "--wait", "20", "--"] + record_cmd(log, "INNER")


def assert_refused_as_nested(p, lock, log):
    _, err = p.communicate(timeout=120)
    assert p.returncode == heavy_lock.EXIT_LOCK_WAIT, (p.returncode, err)
    assert "did not run: nested lock" in err and lock in err, err
    assert "did not run: lock wait" not in err, "it waited out its cap: " + err
    assert "INNER" not in [r[0] for r in read_log(log)], "the nested command ran"


def test_a_run_nested_inside_its_own_lock_is_refused_at_once(tmp):
    lock = os.path.join(tmp, "nested.lock")
    log = os.path.join(tmp, "nested.log")
    assert_refused_as_nested(hl_run(lock, inner_run(lock, log)), lock, log)
    assert waiters(lock) == [], "the refused run left a ticket in the queue"


def test_a_run_nested_below_an_intermediate_process_is_refused(tmp):
    lock = os.path.join(tmp, "deep.lock")
    log = os.path.join(tmp, "deep.log")
    shell = ["/bin/sh", "-c", '"$@"; exit $?', "sh"]  # `exit` after it: the shell cannot exec
    assert_refused_as_nested(hl_run(lock, shell + inner_run(lock, log)), lock, log)


def _nested_under_bare_lockf(tmp, flags, alias=False):
    # Spaces, as in the estate's own lock paths: lockf's file operand is read from ps.
    real = os.path.join(tmp, "mini  2T storage")
    os.makedirs(real, exist_ok=True)
    lock = os.path.join(real, "under-lockf%s.lock" % "".join(flags))
    outer_path = lock
    if alias:  # lockf given the file through a symlinked directory
        os.symlink(real, os.path.join(tmp, "alias"))
        outer_path = os.path.join(tmp, "alias", os.path.basename(lock))
    log = os.path.join(tmp, "under-lockf.log")
    p = spawn([LOCKF] + flags + [outer_path] + inner_run(lock, log),
              stderr=subprocess.PIPE, text=True)
    assert_refused_as_nested(p, lock, log)


def test_a_run_nested_under_a_bare_lockf_is_refused(tmp):
    _nested_under_bare_lockf(tmp, ["-k"])


def test_a_run_nested_under_a_bare_lockf_without_k_is_refused(tmp):
    _nested_under_bare_lockf(tmp, [])


def test_a_run_nested_under_a_lockf_with_a_time_limit_is_refused(tmp):
    _nested_under_bare_lockf(tmp, ["-k", "-t", "5"])


def test_a_run_nested_under_a_lockf_with_joined_flags_is_refused(tmp):
    _nested_under_bare_lockf(tmp, ["-skt5"])


def test_a_run_nested_under_a_lockf_on_a_symlinked_path_is_refused(tmp):
    _nested_under_bare_lockf(tmp, ["-k"], alias=True)


def test_a_nested_run_behind_another_waiter_is_still_refused(tmp):
    # Not at the head of the queue it never even tries the real lock, and the head never gets it.
    lock = os.path.join(tmp, "behind.lock")
    log = os.path.join(tmp, "behind.log")
    gate = os.path.join(tmp, "behind-gate")
    outer = hl_run(lock, gate_then(gate, inner_run(lock, log)))
    wait_for(lambda: heavy_lock.status(lock)["holder"] is not None, "outer holder")
    sibling = hl_run(lock, record_cmd(log, "SIBLING"), wait=60)
    wait_for(lambda: len(waiters(lock)) == 1, "the unrelated waiter's ticket")
    open(gate, "w").close()
    assert_refused_as_nested(outer, lock, log)
    assert sibling.wait(timeout=60) == 0, sibling.stderr.read()
    assert [r[0] for r in read_log(log)] == ["SIBLING"]


def test_unrelated_runs_still_exclude_each_other(tmp):
    """Positive control: no ancestry between the two, so the second waits its turn."""
    lock = os.path.join(tmp, "siblings.lock")
    log = os.path.join(tmp, "siblings.log")
    gate = os.path.join(tmp, "siblings-gate")
    first = hl_run(lock, gate_then(gate, record_cmd(log, "FIRST", 0.3)))
    wait_for(lambda: heavy_lock.status(lock)["holder"] is not None, "first holder")
    second = hl_run(lock, record_cmd(log, "SECOND"))
    wait_for(lambda: len(waiters(lock)) == 1 or second.poll() is not None, "second ticket")
    time.sleep(1)  # a second run that is refused or ignores the lock ends inside this window
    assert second.poll() is None, (second.returncode, second.stderr.read())
    open(gate, "w").close()
    assert first.wait(timeout=60) == 0, first.stderr.read()
    err = second.communicate(timeout=60)[1]
    assert second.returncode == 0 and "nested" not in err, (second.returncode, err)
    rows = dict((r[0], r[1:]) for r in read_log(log))
    assert set(rows) == {"FIRST", "SECOND"} and rows["SECOND"][0] >= rows["FIRST"][1], rows


def _waits_for_an_unrelated_holder(tmp, lock, outer_argv=(), before=None):
    """A run of `lock`, started below `outer_argv`, while an unrelated process holds it: it must
    wait, then run. `before(go)` may hold the start back until `lock` is ready to be taken."""
    log = os.path.join(tmp, "waits.log")
    gate = os.path.join(tmp, "waits-gate")
    inner = [PY, HL, "run", "--lock", lock, "--"] + record_cmd(log, "INNER")
    if before is None:
        unrelated = bare_holder(lock, gate)
        outer = spawn(list(outer_argv) + inner, stderr=subprocess.PIPE, text=True)
    else:
        go = os.path.join(tmp, "waits-go")
        outer = spawn(list(outer_argv) + inner, stderr=subprocess.PIPE, text=True)
        before(go)
        unrelated = bare_holder(lock, gate)
        open(go, "w").close()
    wait_for(lambda: len(waiters(lock)) == 1 or outer.poll() is not None, "inner ticket")
    time.sleep(1)  # a run that is wrongly refused ends inside this window
    assert outer.poll() is None, (outer.returncode, outer.stderr.read())
    open(gate, "w").close()
    unrelated.wait(timeout=30)
    err = outer.communicate(timeout=60)[1]
    assert outer.returncode == 0 and "nested" not in err, (outer.returncode, err)
    assert [r[0] for r in read_log(log)] == ["INNER"]


def test_a_heavy_lock_holder_of_a_different_lock_still_waits(tmp):
    mine, theirs = os.path.join(tmp, "mine.lock"), os.path.join(tmp, "theirs.lock")
    _waits_for_an_unrelated_holder(tmp, theirs, [PY, HL, "run", "--lock", mine, "--"])


def test_a_lockf_holder_of_a_different_lock_still_waits(tmp):
    mine, theirs = os.path.join(tmp, "mine.lock"), os.path.join(tmp, "theirs.lock")
    _waits_for_an_unrelated_holder(tmp, theirs, [LOCKF, "-k", mine])


# Nothing below proves that an ancestor HOLDS the lock, so each must wait (review P1 at 949eae44).

def test_an_ancestor_that_only_has_the_file_open_waits_behind_an_unrelated_holder(tmp):
    lock = os.path.join(tmp, "open-only.lock")
    opener = ("import subprocess,sys\nfh = open(sys.argv[1], 'a')\n"
              "raise SystemExit(subprocess.call(sys.argv[2:]))")
    _waits_for_an_unrelated_holder(tmp, lock, [PY, "-c", opener, lock])


def test_a_lockf_on_another_file_with_this_one_inherited_open_waits(tmp):
    mine, theirs = os.path.join(tmp, "own.lock"), os.path.join(tmp, "inherited.lock")
    shell = ["/bin/sh", "-c", 'exec 9>>"$1"; shift; exec "$@"', "sh", theirs]
    _waits_for_an_unrelated_holder(tmp, theirs, shell + [LOCKF, "-k", mine])


def test_a_lockf_whose_lock_file_was_replaced_does_not_hold_the_new_one(tmp):
    lock = os.path.join(tmp, "replaced.lock")
    removed = os.path.join(tmp, "replaced-removed")
    remover = ("import os,sys,time\nos.unlink(sys.argv[1]); open(sys.argv[2],'w').close()\n"
               "t=time.time()\n"
               "while not os.path.exists(sys.argv[3]) and time.time()-t<60: time.sleep(0.05)\n"
               "os.execv(sys.argv[4], sys.argv[4:])")
    go = os.path.join(tmp, "waits-go")
    _waits_for_an_unrelated_holder(
        tmp, lock, [LOCKF, "-k", lock, PY, "-c", remover, lock, removed, go],
        before=lambda _go: wait_for(lambda: os.path.exists(removed), "the file to be removed"))


def test_a_lockf_on_a_longer_name_with_spaces_is_not_a_lockf_on_this_file(tmp):
    """`ps` prints arguments joined with spaces, so this file name reads as a prefix of the
    other (review P1 at 4678e66a)."""
    lock = os.path.join(tmp, "shared.lock")
    shell = ["/bin/sh", "-c", 'exec 9>>"$1"; shift; exec "$@"', "sh", lock]
    _waits_for_an_unrelated_holder(tmp, lock, shell + [LOCKF, "-k", lock + " other.lock"])


def test_only_lockf_started_on_the_file_itself_counts(tmp):
    lock = os.path.join(tmp, "operand.lock")
    fd = os.open(lock, os.O_RDONLY | os.O_CREAT, 0o666)
    exe = "/usr/bin/lockf"
    table = [
        (True, exe, ["lockf", lock, "cmd"]),
        (True, exe, ["lockf", "-k", "-t", "5", lock, "cmd"]),
        (True, exe, ["lockf", "-skt5", "--", lock, "cmd"]),
        (False, os.path.join(tmp, "lockf"), ["lockf", lock, "cmd"]),  # some other program
        (False, exe, ["lockf", "-k", lock + " other.lock", "cmd"]),
        (False, exe, ["lockf", "-k", os.path.join(tmp, "elsewhere.lock"), lock]),
        (False, exe, ["lockf", "-Z", lock, "cmd"]),  # an option this does not know
        (False, exe, ["lockf", "/dev/fd/%d" % fd, "cmd"]),  # a descriptor of lockf's, not ours
        (False, exe, ["lockf", os.path.relpath(lock), "cmd"]),  # depends on lockf's directory
        (False, exe, ["lockf", "-k"]),
    ]
    real = heavy_lock._exec_args
    try:
        for want, path, argv in table:
            heavy_lock._exec_args = lambda pid, found=(path, argv): found
            assert heavy_lock._is_lockf_on(1, lock) is want, (want, path, argv)
        heavy_lock._exec_args = lambda pid: None  # unreadable
        assert heavy_lock._is_lockf_on(1, lock) is False
    finally:
        heavy_lock._exec_args = real
        os.close(fd)


def test_the_arguments_of_a_running_process_are_read_exactly(tmp):
    gate = os.path.join(tmp, "args gate")
    argv = [LOCKF, "-k", os.path.join(tmp, "a  b.lock c.lock")] + gate_cmd(gate)
    p = spawn(argv)
    try:
        wait_for(lambda: heavy_lock._exec_args(p.pid) == (LOCKF, argv), "the argument vector")
    finally:
        open(gate, "w").close()
        p.wait(timeout=30)


def test_a_holder_record_nobody_holds_is_not_evidence(tmp):
    """A crashed holder leaves holder.json behind, and its pid can be reused."""
    lock = os.path.join(tmp, "stale-record.lock")
    qdir = heavy_lock.queue_dir(lock)
    os.makedirs(qdir)
    with open(os.path.join(qdir, "holder.json"), "w") as fh:
        fh.write('{"pid": %d}' % os.getpid())  # an ancestor of the run below, holding nothing
    _waits_for_an_unrelated_holder(tmp, lock)


def test_the_holder_record_is_flocked_exactly_as_long_as_the_lock_is_held(tmp):
    lock = os.path.join(tmp, "record.lock")
    kept = os.path.join(tmp, "record-kept")  # a second name for the record, which release removes
    held = heavy_lock.acquire(lock, wait_s=30)
    try:
        os.link(os.path.join(heavy_lock.queue_dir(lock), "holder.json"), kept)
        assert heavy_lock._owner_alive(kept), "the record is not flocked while held"
    finally:
        held.release()
    assert not heavy_lock._owner_alive(kept), "the record stayed flocked after release"


def test_without_ps_or_lsof_only_the_parent_and_holder_record_remain(tmp):
    real = heavy_lock.PS, heavy_lock.LSOF
    heavy_lock.PS, heavy_lock.LSOF = os.path.join(tmp, "no-ps"), ()
    try:
        assert heavy_lock._ancestor_pids() == [os.getppid()]
        assert heavy_lock._openers([os.getppid()], tmp) == []
    finally:
        heavy_lock.PS, heavy_lock.LSOF = real


def main():
    if not os.path.exists(LOCKF) or not heavy_lock.available():
        print("CANNOT RUN: needs %s and fcntl.flock (macOS). Not a pass." % LOCKF)
        return 1
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_")]
    failed = 0
    for name, fn in tests:
        tmp = tempfile.mkdtemp(prefix="heavylock-")
        try:
            fn(tmp)
            print("ok   " + name)
        except Exception:  # noqa: BLE001
            failed += 1
            print("FAIL " + name)
            traceback.print_exc()
        finally:
            for p in SPAWNED:
                if p.poll() is None:
                    p.kill()
                    p.wait()
            del SPAWNED[:]
            shutil.rmtree(tmp, ignore_errors=True)
    print("%d/%d passed" % (len(tests) - failed, len(tests)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

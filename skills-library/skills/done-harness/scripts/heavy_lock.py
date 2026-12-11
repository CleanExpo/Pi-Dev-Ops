"""heavy_lock - the one first-come-first-served queue for the shared heavy-run locks.

The estate serialises its heaviest jobs (full test suites, type-checks, release-gate
provisioning) on shared lock files such as hot/tmp/ra-heavy.lock and carsi-heavy.lock.
Until UNI-3542 every caller wrapped its command in bare `/usr/bin/lockf <file> cmd`.
That has two faults:

  1. lockf does not serve waiters in order. On 22-23/11/2026 jobs that arrived later
     took the lock first, and some waited up to 9 hours.
  2. A caller that puts a time limit AROUND lockf counts its time in the queue against
     the job. donectl verify then reported correct code as FAILED, exit 124, for a
     check that never started (RA-8109, RA-8608).

This module is the single owner of the fix. Call it; never copy it.

How it works (POSIX only; it needs fcntl.flock):

  * The queue is the directory `<lock file>.queue/`. Every waiter writes one ticket
    file there, named by a sequence number taken under the queue mutex
    (`<lock file>.queue/.mutex`, flock'd). Lower number = arrived earlier.
  * A waiter holds an exclusive flock on its own ticket for as long as it is alive.
    The kernel drops that lock when the process dies, however it dies, so any waiter
    that can flock someone else's ticket knows that owner is gone and removes the
    ticket. A crashed waiter can never wedge the queue, and pid reuse cannot fool it.
  * Only the waiter at the head of the queue tries the real lock. It still takes a
    real flock on the lock file itself before it runs, so callers that still use bare
    `/usr/bin/lockf` on the same file (macOS lockf uses flock semantics) never run at
    the same time as a ticket holder. lockf without -k unlinks the file when it exits,
    so after taking the flock the holder checks the file it locked is still the one at
    that path, and retries if not.
  * Limit, stated plainly: order is first-come-first-served among callers that use this
    helper. A bare-lockf caller can still take the lock ahead of the queue head when the
    lock frees. Switching every caller to this helper removes that.

Nested locks (UNI-3782). A process whose ancestor already holds the wanted lock can never
get it: the ancestor keeps it until this process ends. `donectl verify` wrapped in
`heavy_lock.py run` on a criterion's own lock sat that way for 25 minutes, with 4 h allowed,
blocking every other session. `acquire` now raises NestedLockError the first time it finds
itself blocked by an ancestor, and only on proof that the ancestor HOLDS the lock:

  * holder.json names it and is still flocked. A holder keeps that flock on its record for
    as long as it holds the lock, so a record left by a crash proves nothing.
  * it is /usr/bin/lockf started on this lock file, and it has that file open (lsof). lockf
    starts its command only once it holds the file. It writes no record, so the proof is the
    kernel's own copy of its executable path and argument vector (macOS KERN_PROCARGS2),
    parsed with getopt as lockf parses it.

Nothing about another process is guessed from printed text or from which files it has open.
Both were tried and both refused unrelated waiters (reviews of 949eae44 and 4678e66a).

  * It refuses; it does not run on the ancestor's lock. Running through would let two
    children of one holder run at once, would let a child carry on unlocked after its holder
    was killed, and would turn a wrong ancestry reading into two jobs running together. A
    wrong refusal costs a rerun.
  * Any descendant of a holder counts. A job a holder backgrounds, meaning to use the lock
    after the holder ends, is refused too: start it outside the lock.
  * Limits, where the wait runs as before: a lock held any other way (a shell on its own
    descriptor, `lockf <fd>`, flock(1), another program); a lockf given a relative or
    /dev/fd path, run by another user, or not on macOS; without ps or lsof, any bare lockf;
    without ps, a holder that is not the parent. A bare `lockf` started under a holder is not
    this code and still waits. A process that detached from its holder is no longer its
    descendant and waits normally.

Visibility:

  python3 heavy_lock.py status --lock FILE     JSON: holder and waiters with positions
  python3 heavy_lock.py run --lock FILE [--wait S] [--timeout S] [--label L] -- CMD...

`run` starts the --timeout clock only once the lock is held. If the lock is not
acquired within --wait seconds the command never runs and `run` exits 75 with
"did not run: lock wait" on stderr: a result that is neither a pass nor a code failure.
A nested lock exits 75 the same way, at once, with "did not run: nested lock".

In a donectl criterion, set `"lock": "FILE"` and leave lockf out of the recipe. donectl
takes the lock through this module, starts the criterion timer only once it is held, and
runs the recipe as written (see the done-harness SKILL.md).
"""
import ctypes
import getopt
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone

try:
    import fcntl
except ImportError:  # Windows: no flock. Callers fall back to their old behaviour.
    fcntl = None

POLL_S = 0.5
EXIT_LOCK_WAIT = 75  # EX_TEMPFAIL, the same code lockf -t uses when its wait expires
EXIT_TIMEOUT = 124   # the same code timeout(1) uses
_TICKET = re.compile(r"^(\d{12})-(\d+)\.ticket$")
LOCKF_EXE = "/usr/bin/lockf"
LOCKF_OPTS = "knst:w"  # as its manual lists them
_CTL_KERN, _KERN_PROCARGS2, _ARG_MAX = 1, 49, 1 << 20  # macOS <sys/sysctl.h>
PS = "/bin/ps"
LSOF = ("/usr/sbin/lsof", "/usr/bin/lsof")  # absolute: a recipe's PATH may not carry it
PROBE_TIMEOUT_S = 30


class NestedLockError(RuntimeError):
    """An ancestor of this process holds the wanted lock, so waiting for it can never end."""


def available():
    return fcntl is not None and os.name != "nt"


def _utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def queue_dir(lock_path):
    return os.path.abspath(lock_path) + ".queue"


class _Mutex:
    """The queue mutex: every read-modify of the queue directory happens under it."""

    def __init__(self, qdir):
        self.path = os.path.join(qdir, ".mutex")

    def __enter__(self):
        self.fh = open(self.path, "a+")
        fcntl.flock(self.fh, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        try:
            fcntl.flock(self.fh, fcntl.LOCK_UN)
        finally:
            self.fh.close()
        return False


def _next_seq(qdir):
    path = os.path.join(qdir, ".seq")
    try:
        with open(path) as fh:
            n = int(fh.read().strip() or "0")
    except (OSError, ValueError):
        n = 0
    # Never reuse a number still on disk, even if .seq was lost.
    for name in os.listdir(qdir):
        m = _TICKET.match(name)
        if m:
            n = max(n, int(m.group(1)))
    n += 1
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        fh.write(str(n))
    os.replace(tmp, path)
    return n


def _tickets(qdir):
    """Ticket names in arrival order."""
    out = []
    for name in os.listdir(qdir):
        m = _TICKET.match(name)
        if m:
            out.append((int(m.group(1)), name))
    return [name for _, name in sorted(out)]


def _owner_alive(path):
    """True while the writer of this ticket or holder record keeps its flock on it."""
    try:
        fh = open(path, "r")
    except FileNotFoundError:
        return False
    try:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(fh, fcntl.LOCK_UN)
        return False
    finally:
        fh.close()


def _prune(qdir, own=None):
    """Remove tickets whose owner died. Call under the mutex."""
    removed = []
    for name in _tickets(qdir):
        if name == own:
            continue
        path = os.path.join(qdir, name)
        if not _owner_alive(path):
            try:
                os.unlink(path)
                removed.append(name)
            except FileNotFoundError:
                pass
    return removed


def _try_real_lock(lock_path):
    """Non-blocking flock on the real lock file; the fd, or None while someone holds it.

    Opens exactly as /usr/bin/lockf does without -n or -w (read-only, created if absent).
    An open that fails raises: a lock file nobody can open is an error to report, never a
    wait to time out, and never a pass (review P1 at daa99f8f)."""
    fd = os.open(lock_path, os.O_RDONLY | os.O_CREAT, 0o666)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    # lockf without -k unlinks the file on exit. A lock on an unlinked inode excludes
    # nobody who opens the path afterwards, so it is not the lock: retry next poll.
    try:
        st_fd, st_path = os.fstat(fd), os.stat(lock_path)
        same = (st_fd.st_dev, st_fd.st_ino) == (st_path.st_dev, st_path.st_ino)
    except OSError:
        same = False
    if not same:
        os.close(fd)
        return None
    return fd


def _read_json(path):
    try:
        with open(path) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _probe(argv):
    """stdout of a process-table query, or "" when it cannot be run."""
    try:
        return subprocess.run(argv, capture_output=True, text=True,
                              timeout=PROBE_TIMEOUT_S).stdout
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""


def _ancestor_pids():
    """Parent, grandparent and so on. Without ps, the parent alone."""
    parents = {}
    for line in _probe([PS, "-A", "-o", "pid=,ppid="]).splitlines():
        words = line.split()
        if len(words) == 2 and words[0].isdigit() and words[1].isdigit():
            parents[int(words[0])] = int(words[1])
    out, pid = [], os.getppid()
    while pid > 0 and pid not in out:
        out.append(pid)
        pid = parents.get(pid, 0)
    return out


def _openers(pids, path):
    """Those of `pids` that have `path` open, as lsof reports it. [] without lsof."""
    exe = next((p for p in LSOF if os.access(p, os.X_OK)), None)
    if exe is None or not pids:
        return []
    out = _probe([exe, "-a", "-n", "-P", "-t", "-p", ",".join(map(str, pids)), "--", path])
    return [pid for pid in pids if str(pid) in out.split()]


def _exec_args(pid):
    """(executable path, argument vector) of a process exactly as the macOS kernel records
    them, or None where they cannot be read (another system, another user's process)."""
    if sys.platform != "darwin":
        return None
    try:
        libc = ctypes.CDLL(None)
        mib = (ctypes.c_int * 3)(_CTL_KERN, _KERN_PROCARGS2, pid)
        buf = ctypes.create_string_buffer(_ARG_MAX)
        size = ctypes.c_size_t(_ARG_MAX)
        if libc.sysctl(mib, 3, buf, ctypes.byref(size), None, ctypes.c_size_t(0)):
            return None
    except (OSError, AttributeError):
        return None
    raw = buf.raw[:size.value]  # argc, the executable path, padding, then NUL-ended strings
    exe, _, rest = raw[4:].partition(b"\0")
    argv = rest.lstrip(b"\0").split(b"\0")[:int.from_bytes(raw[:4], sys.byteorder)]
    return os.fsdecode(exe), [os.fsdecode(a) for a in argv]


def _is_lockf_on(pid, lock_path):
    """True when pid is /usr/bin/lockf started on lock_path. lockf starts its command only once
    it holds the file and writes no record, so its own arguments are the proof. They are read
    as a vector and parsed as lockf parses them: nothing is guessed from printed text."""
    found = _exec_args(pid)
    if found is None or found[0] != LOCKF_EXE:
        return False
    try:
        operands = getopt.getopt(found[1][1:], LOCKF_OPTS)[1]
    except getopt.GetoptError:
        return False
    # A relative path depends on lockf's directory, which is not read here, so it waits. A
    # /dev/fd operand never matches: macOS gives that filesystem a device number of its own.
    if not operands or not os.path.isabs(operands[0]):
        return False
    try:
        return os.path.samefile(operands[0], lock_path)
    except (OSError, ValueError):
        return False


def _ancestor_holding(lock_path):
    """(pid, evidence) for an ancestor of this process that holds lock_path, else None.

    Only proof that it HOLDS the lock counts. That an ancestor has the file open proves
    nothing, since someone else may hold the flock (review P1 at 949eae44)."""
    pids = _ancestor_pids()
    qdir = queue_dir(lock_path)
    holder = os.path.join(qdir, "holder.json")
    with _Mutex(qdir):
        rec = _read_json(holder) or {}
        if rec.get("pid") in pids and _owner_alive(holder):
            return rec["pid"], "holder.json names it"
    # lsof as well as the operand: a lockf whose file was since replaced holds the old one.
    for pid in _openers(pids, lock_path):
        if _is_lockf_on(pid, lock_path):
            return pid, "it is lockf on that file"
    return None


class Held:
    """The lock, held. release() is idempotent; also a context manager."""

    def __init__(self, fd, record, lock_path, waited_s, entry_position):
        self.fd = fd
        self.record = record  # holder.json, flocked: proof that this process still holds
        self.lock_path = lock_path
        self.waited_s = waited_s
        self.entry_position = entry_position

    def release(self):
        if self.fd is None:
            return
        qdir = queue_dir(self.lock_path)
        try:
            with _Mutex(qdir):
                holder = os.path.join(qdir, "holder.json")
                rec = _read_json(holder) or {}
                if rec.get("pid") == os.getpid():
                    try:
                        os.unlink(holder)
                    except FileNotFoundError:
                        pass
        except OSError:
            pass
        finally:
            fd, self.fd = self.fd, None
            self.record.close()
            os.close(fd)  # closing drops the flock

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()
        return False


def acquire(lock_path, wait_s=None, label="", on_position=None, poll_s=POLL_S):
    """Join the queue for lock_path and return Held once the real lock is ours.

    Returns None when wait_s passes first; the ticket is removed and nothing ran.
    on_position(position, waiters) is called whenever this waiter's place changes
    (position 1 = next in line). Raises RuntimeError where flock is unavailable,
    NestedLockError (a RuntimeError) when an ancestor of this process holds the lock,
    and OSError when the queue directory cannot be used.
    """
    if not available():
        raise RuntimeError("heavy_lock needs fcntl.flock (POSIX)")
    lock_path = os.path.abspath(lock_path)
    qdir = queue_dir(lock_path)
    # Open the lock file exactly as lockf would BEFORE making anything: where lockf cannot
    # (missing directory, no permission) this raises, and nothing here may create the
    # parent directory that would let the open succeed (review P1 at daa99f8f).
    os.close(os.open(lock_path, os.O_RDONLY | os.O_CREAT, 0o666))
    try:
        os.mkdir(qdir)
    except FileExistsError:
        pass
    started = time.monotonic()

    # Create AND lock the ticket under the mutex: a pruner only looks under the mutex,
    # so it can never see this ticket unlocked and mistake it for a dead one.
    with _Mutex(qdir):
        seq = _next_seq(qdir)
        name = "%012d-%d.ticket" % (seq, os.getpid())
        path = os.path.join(qdir, name)
        tfh = open(path, "w")
        fcntl.flock(tfh, fcntl.LOCK_EX)
        tfh.write(json.dumps({"seq": seq, "pid": os.getpid(), "host": socket.gethostname(),
                              "label": label, "queued_utc": _utc()}))
        tfh.flush()

    got = None
    entry_position = None
    last = None
    ancestry_checked = False
    try:
        while True:
            with _Mutex(qdir):
                _prune(qdir, own=name)
                names = _tickets(qdir)
                if name not in names:  # someone removed a live ticket; that is a bug
                    raise RuntimeError("ticket %s vanished from %s" % (name, qdir))
                pos = names.index(name) + 1
                if entry_position is None:
                    entry_position = pos
                if pos == 1:
                    fd = _try_real_lock(lock_path)
                    if fd is not None:
                        waited = round(time.monotonic() - started, 1)
                        proof = None
                        try:
                            rec = {"pid": os.getpid(), "host": socket.gethostname(),
                                   "label": label, "seq": seq, "acquired_utc": _utc(),
                                   "waited_s": waited}
                            tmp = os.path.join(qdir, "holder.json.tmp")
                            proof = open(tmp, "w")
                            fcntl.flock(proof, fcntl.LOCK_EX)  # kept until release
                            proof.write(json.dumps(rec))
                            proof.flush()
                            os.replace(tmp, os.path.join(qdir, "holder.json"))
                            os.unlink(path)
                        except BaseException:
                            if proof is not None:
                                proof.close()
                            os.close(fd)  # never leak a held lock past a failed acquire
                            raise
                        got = Held(fd, proof, lock_path, waited, entry_position)
                        return got
            # Blocked. Once is enough: an ancestor that holds the lock held it before we
            # started. Outside the mutex, so a slow ps or lsof stalls nobody else.
            if not ancestry_checked:
                ancestry_checked = True
                nested = _ancestor_holding(lock_path)
                if nested:
                    raise NestedLockError(
                        "nested lock - process %d, an ancestor of this one, already holds %s "
                        "(%s), so waiting could never end. Run this without the outer "
                        "`heavy_lock.py run` or `lockf` on that file; donectl verify takes a "
                        "criterion's lock itself" % (nested[0], lock_path, nested[1]))
            if on_position and (pos, len(names)) != last:
                last = (pos, len(names))
                try:
                    on_position(pos, len(names))
                except Exception:  # noqa: BLE001 - a reporting hook never stops the queue
                    pass
            if wait_s is not None and time.monotonic() - started >= wait_s:
                return None
            time.sleep(poll_s)
    finally:
        if got is None:
            try:
                with _Mutex(qdir):
                    try:
                        os.unlink(path)
                    except FileNotFoundError:
                        pass
            finally:
                tfh.close()
        else:
            tfh.close()


def status(lock_path):
    """Read-only view: who holds the lock and who is waiting, in order."""
    lock_path = os.path.abspath(lock_path)
    qdir = queue_dir(lock_path)
    out = {"lock": lock_path, "queue": qdir, "holder": None, "waiters": []}
    if not os.path.isdir(qdir):
        return out
    with _Mutex(qdir):
        holder = _read_json(os.path.join(qdir, "holder.json"))
        if holder:
            try:
                os.kill(int(holder.get("pid")), 0)
                holder["alive"] = True
            except PermissionError:
                holder["alive"] = True
            except (OSError, TypeError, ValueError):
                holder["alive"] = False
            out["holder"] = holder
        for i, name in enumerate(_tickets(qdir), 1):
            path = os.path.join(qdir, name)
            rec = _read_json(path) or {}
            rec.update({"position": i, "ticket": name, "alive": _owner_alive(path)})
            out["waiters"].append(rec)
    return out


def _run_cli(lock_path, wait_s, timeout_s, label, cmd):
    def report(pos, n):
        sys.stderr.write("heavy_lock: waiting for %s: position %d of %d\n" % (lock_path, pos, n))
        sys.stderr.flush()

    try:
        held = acquire(lock_path, wait_s=wait_s, label=label or " ".join(cmd)[:200],
                       on_position=report)
    except NestedLockError as e:
        sys.stderr.write("heavy_lock: did not run: %s\n" % e)
        return EXIT_LOCK_WAIT
    if held is None:
        sys.stderr.write("heavy_lock: did not run: lock wait (%s still held after %ss)\n"
                         % (lock_path, wait_s))
        return EXIT_LOCK_WAIT
    with held:
        sys.stderr.write("heavy_lock: acquired %s after %ss\n" % (lock_path, held.waited_s))
        sys.stderr.flush()
        p = subprocess.Popen(cmd, start_new_session=True)
        try:
            return p.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(p.pid), signal.SIGKILL)
            except OSError:
                p.kill()
            p.wait()
            sys.stderr.write("heavy_lock: command exceeded %ss (counted from lock acquired)\n"
                             % timeout_s)
            return EXIT_TIMEOUT
        except KeyboardInterrupt:
            try:
                os.killpg(os.getpgid(p.pid), signal.SIGTERM)
            except OSError:
                pass
            p.wait()
            return 130


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(prog="heavy_lock.py", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("status")
    st.add_argument("--lock", required=True)
    rn = sub.add_parser("run")
    rn.add_argument("--lock", required=True)
    rn.add_argument("--wait", type=float, default=None, help="seconds to wait for the lock")
    rn.add_argument("--timeout", type=float, default=None,
                    help="seconds the command may run, counted from lock acquired")
    rn.add_argument("--label", default="")
    rn.add_argument("command", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    if not available():
        sys.stderr.write("heavy_lock: needs fcntl.flock (POSIX)\n")
        return 2
    if a.cmd == "status":
        print(json.dumps(status(a.lock), indent=2))
        return 0
    cmd = a.command[1:] if a.command[:1] == ["--"] else a.command
    if not cmd:
        ap.error("run needs a command after --")
    return _run_cli(a.lock, a.wait, a.timeout, a.label, cmd)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

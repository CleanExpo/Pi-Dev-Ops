"""Process-tree bookkeeping for stopping a model CLI call (UNI-3306).

A stop must leave nothing running. The CLI runs in its own process group, but a descendant
that calls setsid() leaves that group, so every descendant is also recorded by parent link and
stopped by pid. Anything still alive afterwards, and any failure to read the process list, is
logged as a warning; an unreadable list is never treated as an empty one. A process is
identified by pid, start time and command together, so a reused pid is never signalled.
"""
from __future__ import annotations
import ctypes
import logging
import os
import signal
import subprocess
import sys
import time

PS = "/bin/ps"
LSOF = "/usr/sbin/lsof"
_log = logging.getLogger(__name__)


def ps_table(timeout_s: float) -> dict[int, tuple[int, str, str]] | None:
    """pid -> (parent pid, state, "start time | command"); None when the list could not be read."""
    if os.name != "posix":
        return {}
    try:
        res = subprocess.run([PS, "-A", "-o", "pid=,ppid=,stat=,lstart=,command="], capture_output=True,
                             text=True, timeout=max(0.05, timeout_s), check=False,
                             env={**os.environ, "LC_ALL": "C", "TZ": "UTC"})
    except (OSError, subprocess.SubprocessError):
        return None
    table = {}
    for row in res.stdout.splitlines() if res.returncode == 0 else ():
        parts = row.split(None, 8)  # lstart is five words: "Sun Nov  8 14:00:01 2026"
        if len(parts) >= 8 and parts[0].isdigit() and parts[1].isdigit():
            ident = " ".join(parts[3:8]) + " | " + (parts[8] if len(parts) > 8 else "")
            table[int(parts[0])] = (int(parts[1]), parts[2], ident)
    return table or None  # a readable list always holds at least this process


def descendants(root: int, timeout_s: float) -> dict[int, str] | None:
    """Every descendant of root by parent link, so one that left the process group is still found."""
    table = ps_table(timeout_s)
    if table is None:
        return None
    children: dict[int, list[int]] = {}
    for pid, (ppid, _, _) in table.items():
        children.setdefault(ppid, []).append(pid)
    found, todo = {}, [root]
    while todo:
        for pid in children.get(todo.pop(), []):
            if pid not in found:
                found[pid] = table[pid][2]
                todo.append(pid)
    return found


def live(known: dict[int, str], timeout_s: float) -> dict[int, str] | None:
    """Recorded processes still alive with the same start time and command (a reused pid is never ours)."""
    table = ps_table(timeout_s)
    if table is None:
        return None
    return {pid: cmd for pid, cmd in known.items()
            if pid in table and not table[pid][1].startswith("Z") and table[pid][2] == cmd}


def pipe_holders(fds, timeout_s: float) -> dict[int, str] | None:
    """Processes holding the other end of our output pipes, found even after they were reparented.

    A child that calls setsid() and outlives the CLI is no longer a descendant by parent link,
    but it still holds the call's stdout/stderr, found by the pipe's identity (/proc on Linux,
    libproc on macOS, lsof if libproc cannot answer). When the process list cannot be read, a holder is returned with an empty
    identity. It is never signalled (its pid may already belong to another process); the warning
    names it instead.
    """
    pids = _holder_pids(fds, timeout_s, os.getpid())
    if pids is None:
        return None
    table = ps_table(timeout_s)
    if table is None:
        return dict.fromkeys(pids, "")
    return {pid: table[pid][2] for pid in pids if pid in table}


def _holder_pids(fds, timeout_s: float, me: int) -> set[int] | None:
    """Pids holding our pipes: /proc on Linux; on macOS libproc, then lsof in the time left."""
    if os.path.isdir("/proc/self/fd"):
        return _proc_holders(fds, timeout_s, me)
    end = time.monotonic() + timeout_s
    if sys.platform == "darwin":
        pids = _libproc_holders(fds, timeout_s, me)
        if pids is not None:
            return pids
    return _lsof_holders(fds, end - time.monotonic(), me)


# <sys/proc_info.h> and <libproc.h> on macOS
_UID_ONLY, _LIST_FDS, _FD_PIPE, _PIPE_INFO = 4, 1, 6, 6
_MAX_PIDS = 32768


class _FdInfo(ctypes.Structure):
    _fields_ = [("fd", ctypes.c_int32), ("type", ctypes.c_uint32)]


class _PipeFdInfo(ctypes.Structure):
    _fields_ = [("fileinfo", ctypes.c_byte * 24), ("stat", ctypes.c_byte * 136),
                ("handle", ctypes.c_uint64), ("peer", ctypes.c_uint64),
                ("status", ctypes.c_int32), ("reserved", ctypes.c_int32)]


def _libproc():
    lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    lib.proc_listpids.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_int]
    lib.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
    lib.proc_pidfdinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
    return lib


def _pipe_ends(lib, pid: int) -> dict[int, tuple[int, int]]:
    """fd -> (handle, peer handle) of every pipe pid has open; empty when it exited or is not ours to read."""
    need = lib.proc_pidinfo(pid, _LIST_FDS, 0, None, 0)
    if need <= 0:
        return {}
    buf = (_FdInfo * (need // ctypes.sizeof(_FdInfo) + 64))()  # room for files opened meanwhile
    got = lib.proc_pidinfo(pid, _LIST_FDS, 0, buf, ctypes.sizeof(buf))
    ends = {}
    for item in buf[:max(0, got) // ctypes.sizeof(_FdInfo)]:
        info = _PipeFdInfo()
        size = ctypes.sizeof(info)
        if item.type == _FD_PIPE and lib.proc_pidfdinfo(pid, item.fd, _PIPE_INFO, ctypes.byref(info), size) == size:
            ends[item.fd] = (info.handle, info.peer)
    return ends


def _libproc_holders(fds, timeout_s: float, me: int) -> set[int] | None:
    """macOS: read in-process in about 10 ms, so a busy machine cannot time it out; None when unreadable.

    The lsof scan answers the same question but takes 2 to 3 s on a loaded Mac (RA-8681).
    """
    deadline = time.monotonic() + max(0.05, timeout_s)
    try:
        lib = _libproc()
        own = _pipe_ends(lib, me)
        buf = (ctypes.c_int32 * _MAX_PIDS)()
        got = lib.proc_listpids(_UID_ONLY, os.getuid(), buf, ctypes.sizeof(buf))
    except (OSError, AttributeError):
        return None
    if not fds or any(fd not in own for fd in fds) or not 0 < got < ctypes.sizeof(buf):
        return None
    ends = {end for fd in fds for end in own[fd] if end}
    pids = set()
    for pid in buf[:got // ctypes.sizeof(ctypes.c_int32)]:
        if time.monotonic() > deadline:
            return None
        if pid > 0 and pid != me and any(peer in ends for _, peer in _pipe_ends(lib, pid).values()):
            pids.add(pid)
    return pids


def _proc_holders(fds, timeout_s: float, me: int) -> set[int] | None:
    """Linux: own-user processes whose /proc/<pid>/fd links to one of our pipes; None when unreadable."""
    deadline = time.monotonic() + max(0.05, timeout_s)
    try:
        ends = {os.readlink(f"/proc/self/fd/{fd}") for fd in fds}
        uid, entries = os.getuid(), [e for e in os.listdir("/proc") if e.isdigit()]
    except OSError:
        return None
    if not ends or not all(e.startswith("pipe:[") for e in ends):
        return None
    pids = set()
    for entry in entries:
        if time.monotonic() > deadline:
            return None
        pid = int(entry)
        try:
            if pid == me or os.stat(f"/proc/{entry}").st_uid != uid:
                continue
            fd_dir = f"/proc/{entry}/fd"
            if any(os.readlink(f"{fd_dir}/{n}") in ends for n in os.listdir(fd_dir)):
                pids.add(pid)
        except OSError:
            continue  # exited meanwhile, or not ours to read
    return pids


def _lsof_holders(fds, timeout_s: float, me: int) -> set[int] | None:
    """macOS: holders found by the pipe's address through lsof; None when lsof failed."""
    ends = set()
    for fd in fds:
        own = _lsof(["-a", "-p", str(me), "-d", str(fd)], timeout_s)
        if own is None:
            return None
        ends |= {v for _, kind, v in own if kind in ("d", "n->")}
    rows = _lsof(["-u", str(os.getuid())], timeout_s)
    if rows is None or not ends:
        return None
    return {pid for pid, kind, v in rows if pid != me and v in ends}


def _lsof(args, timeout_s: float) -> list[tuple[int, str, str]] | None:
    """(pid, 'd' or 'n->', pipe address) rows from lsof -F pdn; None when lsof failed."""
    try:
        res = subprocess.run([LSOF, "-nP", *args, "-F", "pdn"], capture_output=True, text=True,
                             timeout=max(0.05, timeout_s), check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode not in (0, 1) or not res.stdout:
        return None
    rows, pid = [], 0
    for line in res.stdout.splitlines():
        if line.startswith("p") and line[1:].isdigit():
            pid = int(line[1:])
        elif line.startswith("d0x"):
            rows.append((pid, "d", line[1:]))
        elif line.startswith("n->0x"):
            rows.append((pid, "n->", line[3:]))
    return rows


def kill_pid(pid: int, sig) -> None:
    try:
        os.kill(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _signal(group: int, pids, sig) -> None:
    try:
        os.killpg(group, sig)
    except (ProcessLookupError, PermissionError):
        pass
    for pid in pids:
        kill_pid(pid, sig)


def stop_tree(proc, known: dict[int, str], *, budget_s: float, grace_s: float, fds=()) -> None:
    """Freeze the group, record the tree, then end the group and every recorded descendant.

    Every step shares one deadline, so a slow or missing ps cannot stretch the stop.
    """
    end = time.monotonic() + budget_s

    def left(cap: float) -> float:
        return max(0.05, min(cap, end - time.monotonic()))

    pids: list[int] = []
    unnamed: list[int] = []
    found = holders = targets = None
    try:
        _signal(proc.pid, (), signal.SIGSTOP)  # nothing in the group exits or spawns while it is read
        found = descendants(proc.pid, left(0.75))
        holders = pipe_holders(fds, left(0.75)) if fds else {}
        unnamed = [pid for pid, ident in (holders or {}).items() if not ident]
        known = {**known, **(found or {}), **(holders or {})}
        targets = live(known, left(0.75))
        pids = list(targets or {})  # only processes identified by pid, start time and command
        _signal(proc.pid, pids, signal.SIGTERM)
        _signal(proc.pid, pids, signal.SIGCONT)
        try:
            proc.wait(timeout=left(grace_s))
        except subprocess.TimeoutExpired:
            pass
    finally:
        _signal(proc.pid, pids, signal.SIGKILL)  # children can outlive a parent that exited
    _report(known, found is None or holders is None or targets is None or bool(unnamed), left)


def _report(known: dict[int, str], unreadable: bool, left) -> None:
    survivors = live(known, left(0.5))
    settle = time.monotonic() + left(0.5)  # let the killed processes be reaped
    while survivors and time.monotonic() < settle:
        time.sleep(0.05)
        survivors = live(known, left(0.5))
    if unreadable or survivors is None:
        _log.warning("model call stop: the process list could not be read; a process outside the "
                     "group may still be running. Recorded: %s",
                     "; ".join(f"process {p}: {c[:200] or 'command unknown'}" for p, c in known.items()) or "none")
    for pid, cmd in (survivors or {}).items():
        _log.warning("model call stop: process %d is still running after the stop: %s", pid, cmd[:300])

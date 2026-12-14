"""One event per hook refusal, written by the hook itself at the moment it refuses.

Why this exists (founder approval 06/12/2026: "every hook block is logged with a rule name;
weekly report of real vs wrong blocks"). The earlier attempt inferred blocks from transcripts
and could not tell a real refusal from copied text, so it failed four independent reviews.
Here the hook that refuses writes the event, and the event holds ONLY fixed constants chosen
by the code (a hook id and a reason id), so there is nothing to infer and nothing to leak:

    {"ts": UTC ISO, "hook": HOOK_ID, "reason": REASON_ID, "session": id or null, "host": short}

Never stored: command text, paths, tool input, error text. `hook` and `reason` must match
[a-z0-9-]{1,48}; anything else is stored as "bad-id" so a caller that passes data by mistake
cannot put it in the log.

record() NEVER raises and never changes a decision: it returns None, swallows every error,
and a failure is only counted in a sibling `.errors` file. One line, under 512 bytes, one
os.write on an O_APPEND descriptor, so concurrent hooks never interleave a line.

Where: $HOOK_BLOCK_LOG_DIR if set (tests), else ~/.claude/state/hook-blocks, one file a month
(YYYY-MM.jsonl, UTC). The default location is written only for a real session (the payload's
transcript_path names an existing file, see note_payload); the hooks' own test payloads carry
none, so a test run cannot count as a real block. NAMED LIMIT: that is the same rule the
older control-blocks log uses (hooks/lib/block_log.py, which parses refusal text and is kept
as is); this module is the exact, constants-only log.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import socket
import stat
from pathlib import Path

LOG_DIR_ENV = "HOOK_BLOCK_LOG_DIR"
_ID = re.compile(r"[a-z0-9-]{1,48}")
_MAX_SESSION = 256
MAX_LINE = 511  # bytes, newline included

_state = {"session": None, "real": False, "count": 0}


def note_payload(payload: object) -> None:
    """Remember the session id and whether this is a real session. Never raises."""
    try:
        if not isinstance(payload, dict):
            return
        sid = payload.get("session_id")
        if isinstance(sid, str) and 0 < len(sid) <= _MAX_SESSION:
            _state["session"] = _digest(sid)
        transcript = payload.get("transcript_path")
        _state["real"] = bool(isinstance(transcript, str) and transcript
                              and Path(transcript).is_file())
    except Exception:  # noqa: BLE001
        pass


def events_recorded() -> int:
    """How many refusals this process has recorded (the hooks' catch-all uses it)."""
    return _state["count"]


def reset() -> None:
    """Forget the process state (in-process tests only)."""
    _state.update(session=None, real=False, count=0)


def _clean(value: object) -> str:
    return value if isinstance(value, str) and _ID.fullmatch(value) else "bad-id"


def _directory() -> Path | None:
    override = os.environ.get(LOG_DIR_ENV)
    if override:
        return Path(override)
    return Path.home() / ".claude" / "state" / "hook-blocks" if _state["real"] else None


def _digest(value: str) -> str:
    """A session id is never stored: only a short one-way digest, enough to group one session's
    events. A session id taken from a payload or the environment may be shaped like a credential."""
    return "s-" + hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()[:16]


def _session() -> str | None:
    env = os.environ.get("CLAUDE_SESSION_ID")
    if isinstance(env, str) and 0 < len(env) <= _MAX_SESSION:
        return _digest(env)
    return _state["session"]


def _host() -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "", socket.gethostname().split(".")[0])[:32] or None


def _append(path: Path, data: bytes) -> None:
    """Append `data` to a REGULAR file, with bounded work: never wait, never follow a link.

    A FIFO at the log path blocks a plain open() until a reader appears, which would hold a hook's
    refusal hostage. So: O_NONBLOCK (a FIFO with no reader fails at once), O_NOFOLLOW where the
    platform has it plus an lstat check where it does not, and an fstat on the opened descriptor
    that must say regular file. Anything else, and a short write, raises: the caller counts it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if stat.S_ISLNK(os.lstat(str(path)).st_mode):
            raise OSError("the log path is a symbolic link")
    except FileNotFoundError:
        pass
    flags = (os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0)
             | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    fd = os.open(str(path), flags, 0o644)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("the log path is not a regular file")
        if os.write(fd, data) != len(data):
            raise OSError("short write")
    finally:
        os.close(fd)


class _QuietStream:
    """A text stream whose write and flush never raise. Everything else goes to the real one."""

    def __init__(self, real):
        self._real = real

    def write(self, text):
        try:
            return self._real.write(text)
        except Exception:  # noqa: BLE001 - output is never part of a decision
            return len(text) if isinstance(text, str) else 0

    def flush(self):
        try:
            self._real.flush()
        except Exception:  # noqa: BLE001
            pass

    def __getattr__(self, name):
        return getattr(self._real, name)


def guard_streams() -> None:
    """Make stdout and stderr unable to raise, for the rest of this hook process. Never raises.

    THE ONE place that separates what a hook says from what it decides. Three review rounds
    (a97c929c, 6f72ff10, c1ca0600) each found one more write that, with a broken stream, changed
    a decision: a refusal that exited 120, a refusal counted twice, an allowed call turned into a
    block. Guarding writes one by one always leaves the next one; guarding the streams leaves
    none. A gate calls this first thing in hook mode."""
    import sys
    try:
        for name in ("stdout", "stderr"):
            stream = getattr(sys, name)
            if not isinstance(stream, _QuietStream):
                setattr(sys, name, _QuietStream(stream))
    except Exception:  # noqa: BLE001
        pass


def record(hook_id: str, reason_id: str) -> None:
    """Append one refusal event. Returns None whatever happens."""
    try:
        _state["count"] += 1
        directory = _directory()
        if directory is None:
            return
        now = _dt.datetime.now(_dt.timezone.utc)
        line = json.dumps({
            "ts": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "hook": _clean(hook_id), "reason": _clean(reason_id),
            "session": _session(),
            "host": _host(),
        }, separators=(",", ":")) + "\n"
        data = line.encode("utf-8")
        if len(data) > MAX_LINE:  # only an oversized session or host; keep the constants
            data = (json.dumps({
                "ts": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "hook": _clean(hook_id),
                "reason": _clean(reason_id), "session": None, "host": None,
            }, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            _append(directory / (now.strftime("%Y-%m") + ".jsonl"), data)
        except Exception:  # noqa: BLE001 - count the failure, never raise
            try:
                _append(directory / (now.strftime("%Y-%m") + ".errors"), b".\n")
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        pass

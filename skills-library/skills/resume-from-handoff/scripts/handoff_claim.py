#!/usr/bin/env python3
"""Exclusive claim on a session handoff file (UNI-3935). Python 3.9+, stdlib only.

On 13/12/2026 two Claude sessions resumed the same handoff and both acted on it, each
unaware of the other. A resume now takes a claim first: a sidecar file
`<handoff>.claim.json` holding session id, hostname and UTC times.

  acquire  create the sidecar exclusively: the full record is written and fsynced to a temp
           file, then hard-linked into place, so the sidecar never exists half-written and
           an existing one is never replaced. The same session renews it before expiry; after
           its own claim has expired it acquires afresh. Another session is refused while the
           claim is fresh and told who holds it. It may take over only once the two-hour
           expiry plus a five-minute clock-skew margin has passed.
  release  only the holder may release; the sidecar is then removed.
  status   print the claim, change nothing.

Every read-modify-write of the sidecar happens under a short flock on
`<handoff>.claim.lock`, so two contenders (including two racing for a stale takeover)
cannot both win. A malformed sidecar is evidence: the run stops and never overwrites it.
Malformed includes impossible times (renewed before acquired, a lifetime under a minute or
over a week) and bytes that are not UTF-8. Recovery: confirm no session is still working
from this handoff, then delete the sidecar by hand. The same validator checks every record
before it is published, so this script never writes a claim it would itself refuse.
Symlinked handoff, sidecar or lock file are refused, and so is a handoff with other hard
links (one handoff, one claim path). A missing session identity is refused. A disk error
becomes exit 3, not a traceback. Temp files are written in `.handoff-claim-tmp/` beside the
handoff (created 0700; refused if it is a link or not a folder), named `<handoff>.<hex>.tmp`.
This script deletes only a temp it created in the same call and, on release by the holder,
the sidecar; it never collects other files. A crash between writing and linking can leave a
temp in `.handoff-claim-tmp/`: it is never read, and is safe to delete by hand when no claim
is being taken.

Exit codes: 0 done, 2 refused (fresh claim held by another / not the holder),
3 cannot proceed safely (malformed or unsafe claim, no identity, lock unavailable, bad input).

Limits: claims need macOS or Linux (fcntl locking and hard links); run the resume from a Mac
or Linux machine. Cross-machine exclusion needs a shared filesystem with atomic hard links and
working flock; independently synced copies of a folder cannot guarantee it. Machines sharing
handoffs must keep their clocks in sync (NTP): a claim written by a clock more than five
minutes ahead of this machine is refused (exit 3). A session paused longer than the expiry
must acquire again before continuing.

Usage: handoff_claim.py {acquire|release|status} <handoff-file> [--session ID] [--ttl SECONDS]
The clock is always this machine's; tests inject a time through the Python API only.
Session id defaults to $CLAUDE_CODE_SESSION_ID, which Claude Code sets in every session.
"""
import argparse
import errno
import json
import os
import secrets
import socket
import stat
import sys
import time
from datetime import datetime, timedelta, timezone

try:
    import fcntl
except ImportError:  # no locking available: every command refuses rather than guess
    fcntl = None

TTL_SECONDS = 2 * 60 * 60
TTL_MIN, TTL_MAX = 60, 7 * 24 * 60 * 60  # a claim lasts at least a minute, at most a week
SKEW_SECONDS = 300  # tolerated clock difference between machines sharing a handoff folder
LOCK_WAIT_SECONDS = 10.0
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
LOCK_CONTENTION = {errno.EWOULDBLOCK, errno.EAGAIN}  # flock(2) "held by another" (macOS, Linux)
UNKNOWN_HOST = "unknown-host"
TEMP_DIR_NAME = ".handoff-claim-tmp"  # where temps are written; nothing here is ever collected
FIELDS = ("session_id", "hostname", "acquired_at", "expires_at")
PLATFORM_MESSAGE = ("claims need macOS or Linux (fcntl locking and hard links); "
                    "run the resume from a Mac or Linux machine; refusing")


class ClaimError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _fmt(moment):
    return moment.strftime(TIME_FORMAT)


def _parse_time(text):
    return datetime.strptime(text, TIME_FORMAT).replace(tzinfo=timezone.utc)


def _paths(handoff):
    handoff = os.path.abspath(handoff)
    return handoff, handoff + ".claim.json", handoff + ".claim.lock"


def _refuse_link(path):
    if os.path.islink(path):
        raise ClaimError(3, f"unsafe: {path} is a symbolic link; refusing")


def _checked_handoff(handoff):
    """The one place every command checks the handoff path: a regular file with exactly one
    name. A symbolic or hard link would give one handoff two claim sidecars and two locks."""
    handoff, sidecar, lock_path = _paths(handoff)
    _refuse_link(handoff)
    try:
        st = os.lstat(handoff)
    except OSError:
        st = None
    if st is None or not stat.S_ISREG(st.st_mode):
        raise ClaimError(3, f"handoff {handoff} is not a regular file; refusing")
    if st.st_nlink != 1:
        raise ClaimError(3, f"handoff {handoff} has other hard links ({st.st_nlink} names); a claim "
                            "needs one path per handoff, so remove the extra links; refusing")
    return handoff, sidecar, lock_path


def _checked_ttl(ttl):
    if not isinstance(ttl, int) or not TTL_MIN <= ttl <= TTL_MAX:
        raise ClaimError(3, f"expiry must be {TTL_MIN} to {TTL_MAX} seconds; refusing")
    return ttl


def _open_lock(lock_path):
    if fcntl is None:
        raise ClaimError(3, PLATFORM_MESSAGE)
    _refuse_link(lock_path)
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    except OSError as exc:
        raise ClaimError(3, f"cannot open lock {lock_path}: {exc}")
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError as exc:
            if exc.errno not in LOCK_CONTENTION:  # not contention: waiting cannot help
                os.close(fd)
                name = errno.errorcode.get(exc.errno, str(exc.errno))
                raise ClaimError(3, f"locking is not supported on this filesystem for {lock_path} "
                                    f"({name}: {exc.strerror}); refusing")
            if time.monotonic() >= deadline:
                os.close(fd)
                raise ClaimError(3, f"lock {lock_path} busy for {LOCK_WAIT_SECONDS:.0f}s; refusing")
            time.sleep(0.01)


def _base_time(claim):
    """When the claim was last written: its renewal if it has one, else its acquisition."""
    return _parse_time(claim.get("renewed_at") or claim["acquired_at"])


def _validate(data):
    """The one definition of a well-formed claim, used by the reader on every sidecar and by
    the writer on every record before publication. Raises ValueError naming the defect."""
    if not isinstance(data, dict):
        raise ValueError("not an object")
    for key in FIELDS:
        if not isinstance(data.get(key), str) or not data[key]:
            raise ValueError(f"missing or empty {key}")
    acquired = _parse_time(data["acquired_at"])
    expires = _parse_time(data["expires_at"])
    if "renewed_at" in data:
        if not isinstance(data["renewed_at"], str):
            raise ValueError("renewed_at is not text")
        renewed = _parse_time(data["renewed_at"])
        if renewed < acquired:
            raise ValueError("renewed before it was acquired")
        base = renewed
    else:
        base = acquired
    lifetime = (expires - base).total_seconds()  # subtracting two valid times cannot overflow
    if not TTL_MIN <= lifetime <= TTL_MAX:
        raise ValueError(f"lifetime {lifetime:.0f}s is outside {TTL_MIN} to {TTL_MAX}s")
    return data


def _read_claim(sidecar):
    """Return the claim dict, or None when no sidecar exists. Malformed raises code 3."""
    _refuse_link(sidecar)
    try:
        with open(sidecar, "rb") as fh:
            raw = fh.read()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ClaimError(3, f"cannot read {sidecar}: {exc}")
    try:
        return _validate(json.loads(raw.decode("utf-8")))  # UnicodeDecodeError is a ValueError
    except ValueError as exc:
        raise ClaimError(3, f"malformed claim {sidecar} ({exc}); left untouched. Confirm no session "
                            f"is still working from this handoff, then delete {sidecar} by hand")


def _check_skew(claim, now):
    ahead = (_base_time(claim) - now).total_seconds()
    if ahead > SKEW_SECONDS:
        raise ClaimError(3, f"claim written by a clock ahead of this machine's by {ahead:.0f}s "
                            f"(more than {SKEW_SECONDS}s); check that both machines sync time (NTP)")


def _record(session, hostname, acquired_at, now, ttl, extra=None):
    try:
        expires = now + timedelta(seconds=ttl)
    except OverflowError:
        raise ClaimError(3, f"an expiry {ttl}s after {_fmt(now)} is past the largest date; refusing")
    rec = {"session_id": session, "hostname": hostname, "acquired_at": _fmt(acquired_at),
           "expires_at": _fmt(expires)}
    if now != acquired_at:
        rec["renewed_at"] = _fmt(now)
    rec.update(extra or {})
    return rec


def _discard(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def _handoff_name(sidecar):
    return os.path.basename(sidecar)[:-len(".claim.json")]


def _temp_dir(sidecar):
    """The temp folder beside the handoff, created 0700 if absent: same filesystem, so a temp
    can be hard-linked into place. Checked by lstat, never by name: a link or a non-folder
    at that path is refused rather than written into."""
    path = os.path.join(os.path.dirname(sidecar), TEMP_DIR_NAME)
    for _ in range(2):
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            try:
                os.mkdir(path, 0o700)
            except FileExistsError:
                continue
            except OSError as exc:
                raise ClaimError(3, f"cannot create the temp folder {path}: {exc}")
            continue
        except OSError as exc:
            raise ClaimError(3, f"cannot inspect the temp folder {path}: {exc}")
        if not stat.S_ISDIR(st.st_mode):  # lstat: a symbolic link is not a folder here
            raise ClaimError(3, f"unsafe: {path} is a link or not a folder; refusing")
        return path
    raise ClaimError(3, f"cannot create the temp folder {path}; refusing")


def _write_temp(sidecar, rec):
    """The one place a record is written: a complete, fsynced temp file beside the sidecar.
    The record is first checked by the reader's own validator, so every publish path (create,
    renew, takeover) can only publish what the reader accepts."""
    text = json.dumps(rec, indent=2) + "\n"
    try:
        _validate(json.loads(text))
    except ValueError as exc:
        raise ClaimError(3, f"refusing to write a claim this script would itself reject ({exc}); "
                            f"nothing written to {sidecar}")
    tmp = os.path.join(_temp_dir(sidecar),
                       _handoff_name(sidecar) + "." + secrets.token_hex(8) + ".tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except OSError as exc:
        raise ClaimError(3, f"cannot write a claim beside {sidecar}: {exc}")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
    except OSError as exc:
        _discard(tmp)
        raise ClaimError(3, f"cannot write a claim beside {sidecar}: {exc}")
    except BaseException:
        _discard(tmp)
        raise
    return tmp


def _create_exclusive(sidecar, rec):
    """Publish a finished record with a hard link: it fails if the sidecar exists, and no
    reader ever sees a half-written sidecar. FileExistsError propagates to the caller."""
    tmp = _write_temp(sidecar, rec)
    try:
        os.link(tmp, sidecar)
    except FileExistsError:
        _discard(tmp)
        raise
    except OSError as exc:
        _discard(tmp)
        raise ClaimError(3, f"cannot create {sidecar} ({exc}); the folder's filesystem must "
                            "support hard links and locking")
    except BaseException:
        _discard(tmp)
        raise
    _discard(tmp)  # the sidecar already holds the record; a leftover temp must not fail the claim


def _replace_atomic(sidecar, rec):
    tmp = _write_temp(sidecar, rec)
    try:
        os.replace(tmp, sidecar)
    except OSError as exc:
        _discard(tmp)
        raise ClaimError(3, f"cannot replace {sidecar}: {exc}")
    except BaseException:
        _discard(tmp)
        raise


def _describe(claim, now=None):
    text = (f"held by session {claim['session_id']} on {claim['hostname']}, "
            f"claimed {claim['acquired_at']}, expires {claim['expires_at']}")
    if now is not None and (_base_time(claim) - now).total_seconds() > SKEW_SECONDS:
        text += (f" (WARNING: written by a clock more than {SKEW_SECONDS}s ahead of this machine's; "
                 "check that both machines sync time (NTP))")
    return text


def _given_time(given):
    """A time passed through the Python API (tests only), normalised to UTC; None if not given.
    A naive time is refused: its zone is unknown. Checked before the lock is taken."""
    if given is None:
        return None
    if given.tzinfo is None or given.utcoffset() is None:
        raise ClaimError(3, "a time without a time zone was given; refusing")
    try:
        return given.astimezone(timezone.utc).replace(microsecond=0)
    except OverflowError:
        raise ClaimError(3, "the given time is outside the representable range in UTC; refusing")


def _now(given):
    """The given time in UTC, else this machine's clock in UTC."""
    given = _given_time(given)
    return given if given is not None else datetime.now(timezone.utc).replace(microsecond=0)


def _need_session(session):
    if not session or not session.strip():
        raise ClaimError(3, "no session identity (pass --session or set CLAUDE_CODE_SESSION_ID); refusing")
    return session.strip()


def acquire(handoff, session, hostname=None, now=None, ttl=TTL_SECONDS):
    """Take, renew or take over the claim. Returns (outcome, record)."""
    session = _need_session(session)
    now = _given_time(now)
    hostname = (hostname or socket.gethostname() or "").strip() or UNKNOWN_HOST
    ttl = _checked_ttl(ttl)
    handoff, sidecar, lock_path = _checked_handoff(handoff)
    lock_fd = _open_lock(lock_path)
    try:
        now = _now(now)  # sampled after the lock wait, so the decision uses the real time
        claim = _read_claim(sidecar)
        if claim is None:
            rec = _record(session, hostname, now, now, ttl)
            try:
                _create_exclusive(sidecar, rec)
            except FileExistsError:
                raise ClaimError(3, f"{sidecar} appeared while locked; another writer ignores the lock")
            return "CLAIMED", rec
        _check_skew(claim, now)
        expires = _parse_time(claim["expires_at"])
        if claim["session_id"] == session:
            if now >= expires:  # its own claim lapsed: not a continuation, so start afresh
                rec = _record(session, hostname, now, now, ttl)
                _replace_atomic(sidecar, rec)
                return "CLAIMED", rec
            # A clock stepped back (within the skew margin) never moves the claim backwards.
            effective = max(now, _base_time(claim))
            rec = _record(session, hostname, _parse_time(claim["acquired_at"]), effective, ttl)
            _replace_atomic(sidecar, rec)
            return "RENEWED", rec
        past_expiry = (now - expires).total_seconds()  # subtraction, never addition: no overflow
        if past_expiry < 0:
            raise ClaimError(2, "REFUSED: handoff " + _describe(claim))
        if past_expiry < SKEW_SECONDS:
            raise ClaimError(2, f"REFUSED: claim expired but is inside the {SKEW_SECONDS}s clock-skew "
                                "margin; try again shortly. Handoff " + _describe(claim))
        rec = _record(session, hostname, now, now, ttl,
                      {"took_over_from": claim["session_id"], "took_over_from_host": claim["hostname"]})
        _replace_atomic(sidecar, rec)
        return "TOOK_OVER", rec
    finally:
        os.close(lock_fd)  # closing the descriptor drops the flock


def release(handoff, session, now=None):
    session = _need_session(session)
    now = _given_time(now)
    handoff, sidecar, lock_path = _checked_handoff(handoff)
    lock_fd = _open_lock(lock_path)
    try:
        now = _now(now)
        claim = _read_claim(sidecar)
        if claim is None:
            return "NO_CLAIM", None
        _check_skew(claim, now)
        if claim["session_id"] != session:
            raise ClaimError(2, "REFUSED: only the holder releases; handoff " + _describe(claim))
        try:
            os.unlink(sidecar)
        except OSError as exc:
            raise ClaimError(3, f"cannot remove {sidecar}: {exc}")
        return "RELEASED", claim
    finally:
        os.close(lock_fd)


def status(handoff):
    """Read-only: never creates the lock. acquire always makes the lock before any claim, so
    no lock file means no claim can be mid-write."""
    handoff, sidecar, lock_path = _checked_handoff(handoff)
    _refuse_link(lock_path)
    if not os.path.exists(lock_path):
        return _read_claim(sidecar)
    lock_fd = _open_lock(lock_path)
    try:
        return _read_claim(sidecar)
    finally:
        os.close(lock_fd)


def main(argv=None, *, now=None):
    """`now` is for tests only and never comes from the command line: a caller-supplied
    clock could claim a live claim had expired and take it over."""
    parser = argparse.ArgumentParser(description="Exclusive claim on a session handoff.")
    parser.add_argument("command", choices=("acquire", "release", "status"))
    parser.add_argument("handoff")
    parser.add_argument("--session", default=os.environ.get("CLAUDE_CODE_SESSION_ID", ""))
    parser.add_argument("--ttl", type=int, default=TTL_SECONDS)
    args = parser.parse_args(argv)
    try:
        if args.command == "acquire":
            outcome, rec = acquire(args.handoff, args.session, now=now, ttl=args.ttl)
            print(f"{outcome}: session {rec['session_id']} on {rec['hostname']}, expires {rec['expires_at']}")
        elif args.command == "release":
            outcome, rec = release(args.handoff, args.session, now=now)
            print(outcome if rec is None else f"{outcome}: session {rec['session_id']}")
        else:
            claim = status(args.handoff)
            print("NO_CLAIM" if claim is None else "CLAIMED: " + _describe(claim, _now(now)))
        return 0
    except ValueError as exc:
        print(f"bad input: {exc}", file=sys.stderr)
        return 3
    except ClaimError as exc:
        print(exc.message, file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    sys.exit(main())

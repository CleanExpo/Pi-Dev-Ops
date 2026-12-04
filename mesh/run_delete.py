"""Emptying a run folder that was moved aside, and the proof that it is that folder (RA-8885).

A removal can span several attempts and restarts, so what may be emptied is written down
before the folder is first renamed: the identity (inode) of the folder that was verified.
A folder found under a removal name without that record, or with another identity, is
somebody else's and is left alone.

On POSIX a directory is entered only through a handle checked to be the directory just
looked at, so one swapped for a link while the tree is being emptied is never followed. A
directory is removed only while its name still is the one that was emptied.

The system removes by name only, so something swapped in between that last look and the
removal itself (an empty directory, or a single file) goes in its place.

A `<run folder>.lost` mark goes on disk BEFORE anything is emptied, and if it cannot be
written nothing is. It comes off only when the walk can account for the folder: removed
(its handle, held to the end, takes no new entry), or still in place for the next
attempt. Otherwise it stays, and the run is held until a person deletes it: so after a
folder that moved or was replaced, after a stop between the last removal and the mark,
and whenever the mark will not come off. A mark beside the very folder the record names
is a walk that was cut off, and is carried on.

Windows offers no such handles: there the tree is walked by path. Each directory is held
(win_pin) while it is listed and emptied, so neither it nor anything above it can be
renamed or removed meanwhile, and once listed it must still be the directory looked at,
and no link. A junction or link is removed, never entered. A folder gone before it was
held keeps its mark, because nothing can show where it went. Not stopped: something that
itself empties a directory the walk has listed and then turns it into a junction where it
stands, through an attributes-only handle.
"""
from __future__ import annotations

import contextlib
import os
import stat
import sys
import time
from pathlib import Path
from typing import Optional

import run_settle
import win_pin

_PROBE = ".mesh-still-here"


class _OutOfTime(Exception):
    """The budget ran out; what is left goes on the next attempt."""


def is_link(info: os.stat_result) -> bool:
    """A symlink, or a Windows junction: removed itself, never entered."""
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & reparse)


def recorded(proof: Path) -> Optional[int]:
    try:
        return int(proof.read_text())
    except (OSError, ValueError):
        return None


def record(proof: Path, folder: Path) -> bool:
    """Write down which folder is about to be moved; True only once that is on disk."""
    try:
        identity = os.lstat(folder).st_ino
        if not identity:  # a filesystem that cannot name a file cannot prove one
            return False
        proof.parent.mkdir(exist_ok=True)
        draft = proof.with_name(f".{proof.name}.tmp")
        with open(draft, "w", encoding="ascii") as out:
            out.write(str(identity))
            out.flush()
            os.fsync(out.fileno())
        os.replace(draft, proof)
        run_settle._fsync_dir(proof.parent)
        return True
    except OSError:
        return False


def _holds(folder: Path | str, identity: Optional[int]) -> bool:
    """True when the entry at `folder` is itself, not through a link, the folder with that
    identity."""
    try:
        info = os.lstat(folder)
    except OSError:
        return False
    return not is_link(info) and info.st_ino == identity


def proven(proof: Path, folder: Path) -> bool:
    """True when `folder` is the very folder the record was written for."""
    return _holds(folder, recorded(proof))


def _same(found: os.stat_result, looked: os.stat_result) -> None:
    if not os.path.samestat(looked, found):
        raise OSError("a directory changed while it was being removed")


def _arm(mark: Path) -> bool:
    """Put the mark on disk before anything is emptied: holding the run must never depend on a
    write made after something has already gone wrong. True once a plain file is there."""
    try:
        with contextlib.suppress(FileExistsError):  # O_EXCL: nothing already there is opened
            os.close(os.open(mark, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        if not stat.S_ISREG(os.lstat(mark).st_mode):
            return False
        run_settle._fsync_dir(mark.parent)
        return True
    except OSError:
        print(f"mesh: could not write {mark}; nothing is emptied until it can be", file=sys.stderr)
        return False


def _disarm(mark: Path) -> None:
    """The folder is accounted for. A mark that will not come off goes on holding the run."""
    try:
        os.unlink(mark)
        run_settle._fsync_dir(mark.parent)
    except OSError:
        print(f"mesh: could not remove {mark}", file=sys.stderr)


def _strayed(parent: int, name: str, held: int) -> bool:
    """True when the directory `held` is open on still exists but is no longer `name`. A
    removed directory takes no new entry; one that merely moved still does."""
    try:
        if os.path.samestat(os.stat(name, dir_fd=parent, follow_symlinks=False), os.fstat(held)):
            return False  # still in its place: the next attempt carries on
    except OSError:
        pass
    try:
        os.mkdir(_PROBE, dir_fd=held)
    except FileNotFoundError:
        return False  # really removed
    except OSError:
        return True  # cannot show it is gone
    with contextlib.suppress(OSError):
        os.rmdir(_PROBE, dir_fd=held)
    return True


def _open_dir(parent: int, name: str, info: os.stat_result) -> int:
    """Open the directory `info` described, or raise: whatever took its place is not entered.
    A mode is only ever changed through that checked handle, never by name, so a directory
    its owner cannot open stops the removal."""
    handle = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        _same(os.fstat(handle), info)
        if info.st_mode & stat.S_IRWXU != stat.S_IRWXU:
            os.fchmod(handle, stat.S_IMODE(info.st_mode) | stat.S_IRWXU)
    except BaseException:
        os.close(handle)
        raise
    return handle


def _empty_at(parent: int, name: str, deadline: float, expect: Optional[int] = None) -> None:
    """Delete `name` under the open directory `parent`, bottom up. Each attempt deletes at
    least one entry, then stops once past `deadline`."""
    info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if expect is not None and info.st_ino != expect:
        raise OSError("not the folder that was moved aside")
    if stat.S_ISDIR(info.st_mode):
        handle = _open_dir(parent, name, info)
        try:
            with os.scandir(handle) as found:
                children = [child.name for child in found]
            for child in children:
                _empty_at(handle, child, deadline)
            _same(os.stat(name, dir_fd=parent, follow_symlinks=False), info)
            os.rmdir(name, dir_fd=parent)
        finally:
            os.close(handle)
    else:
        os.unlink(name, dir_fd=parent)
    if expect is None and time.monotonic() >= deadline:  # after the folder itself nothing is left
        raise _OutOfTime


def _unlink(path: str, info: os.stat_result) -> None:
    try:
        os.unlink(path)
    except OSError:
        if stat.S_ISDIR(info.st_mode):  # a junction goes with rmdir, which leaves its target
            os.rmdir(path)
        elif is_link(info):
            raise
        else:  # Windows refuses to delete a read-only file
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            os.unlink(path)


def _unchanged(path: str, looked: os.stat_result) -> None:
    """What is at `path` is still the directory that was looked at, and still no link."""
    now = os.lstat(path)
    _same(now, looked)
    if is_link(now):
        raise OSError("a directory became a link while it was being removed")


def _empty_path(path: str, deadline: float, expect: Optional[int] = None) -> None:
    """The walk by path, for Windows: bottom up, never through a link or junction."""
    info = os.lstat(path)
    if expect is not None and info.st_ino != expect:
        raise OSError("not the folder that was moved aside")
    if stat.S_ISDIR(info.st_mode) and not is_link(info):
        with win_pin.held(path):
            with os.scandir(path) as found:
                children = [child.path for child in found]
            _unchanged(path, info)  # what is held now, and was listed, is what was looked at
            for child in children:
                _empty_path(child, deadline)
        _same(os.lstat(path), info)
        os.rmdir(path)
    else:
        _unlink(path, info)
    if expect is None and time.monotonic() >= deadline:  # after the folder itself nothing is left
        raise _OutOfTime


def _walk_by_path(folder: str, expect: int, deadline: float, mark: Path) -> None:
    emptied = False
    try:
        _empty_path(folder, deadline, expect)
        emptied = True
    finally:
        if emptied or _holds(folder, expect):
            _disarm(mark)


def _walk(folder: Path, expect: int, deadline: float, mark: Path) -> None:
    if os.name == "nt":  # `node_modules` runs past the 260 character limit
        _walk_by_path("\\\\?\\" + os.path.abspath(folder), expect, deadline, mark)
        return
    parent = os.open(folder.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        held = os.open(folder.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            if os.fstat(held).st_ino != expect:
                raise OSError("not the folder that was moved aside")
            try:
                _empty_at(parent, folder.name, deadline, expect)
            finally:
                if not _strayed(parent, folder.name, held):
                    _disarm(mark)
        finally:
            os.close(held)
    finally:
        os.close(parent)


def delete(folder: Path, proof: Path, budget: float, mark: Path) -> bool:
    """Empty and remove `folder` if the record names it; True once nothing is left there and
    the mark put on before the walk has come off."""
    expect = recorded(proof)
    if not (_holds(folder, expect) and _arm(mark)):
        return False
    try:
        _walk(folder, expect, time.monotonic() + budget, mark)
    except (_OutOfTime, OSError):
        pass
    if not os.path.lexists(mark):
        return not os.path.lexists(folder)
    if not _holds(folder, expect):  # no later attempt can settle this by itself
        print(f"mesh: {folder} could not be accounted for; the run is held until someone has "
              f"looked and deleted {mark}", file=sys.stderr)
    return False

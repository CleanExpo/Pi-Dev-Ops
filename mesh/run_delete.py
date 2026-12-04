"""Emptying a run folder that was moved aside, and the proof that it is that folder (RA-8885).

A removal can span several attempts and restarts, so what may be emptied is written down
before the folder is first renamed: the identity (inode) of the folder that was verified.
A folder found under a removal name without that record, or with another identity, is
somebody else's and is left alone.

On POSIX a directory is entered only through a handle checked to be the directory just
looked at, so one swapped for a link while the tree is being emptied is never followed. A
directory is removed only while its name still is the one that was emptied.

The system removes by name only, so something swapped in between that last look and the
removal itself (an empty directory, or a single file) goes in its place. For the run
folder itself this is caught afterwards: its handle is held until the end, and if the
directory it holds still exists somewhere else, a `<run folder>.lost` mark is left and
the run is held until a person deletes the mark.

Windows offers no such handles: there the tree is walked by path, a junction or link is
removed rather than entered, a swap made during the walk can be followed, and a folder
that vanishes mid-walk is marked lost because nothing can show where it went.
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


def proven(proof: Path, folder: Path) -> bool:
    """True when `folder` is the very folder the record was written for."""
    try:
        info = os.lstat(folder)
    except OSError:
        return False
    return not is_link(info) and recorded(proof) == info.st_ino


def _same(found: os.stat_result, looked: os.stat_result) -> None:
    if not os.path.samestat(looked, found):
        raise OSError("a directory changed while it was being removed")


def _leave(mark: Path, folder: str) -> None:
    """The folder being emptied is not where it was and may still exist: say so on disk."""
    print(f"mesh: {folder} was moved while it was being removed; the run is held until "
          f"someone has looked and deleted {mark}", file=sys.stderr)
    try:  # O_EXCL: whatever is already at that name is never opened or written through
        os.close(os.open(mark, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        run_settle._fsync_dir(mark.parent)
    except FileExistsError:
        pass  # something at that name already holds the run
    except OSError:
        print(f"mesh: could not write {mark}", file=sys.stderr)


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
    if time.monotonic() >= deadline:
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


def _empty_path(path: str, deadline: float, expect: Optional[int] = None) -> None:
    """The walk by path, for Windows: bottom up, never through a link or junction."""
    info = os.lstat(path)
    if expect is not None and info.st_ino != expect:
        raise OSError("not the folder that was moved aside")
    if stat.S_ISDIR(info.st_mode) and not is_link(info):
        with os.scandir(path) as found:
            children = [child.path for child in found]
        for child in children:
            _empty_path(child, deadline)
        _same(os.lstat(path), info)
        os.rmdir(path)
    else:
        _unlink(path, info)
    if time.monotonic() >= deadline:
        raise _OutOfTime


def _walk_by_path(folder: str, expect: int, deadline: float, mark: Path) -> None:
    try:
        _empty_path(folder, deadline, expect)
    except OSError:
        if not os.path.lexists(folder):
            _leave(mark, folder)
        raise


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
                if _strayed(parent, folder.name, held):
                    _leave(mark, str(folder))
        finally:
            os.close(held)
    finally:
        os.close(parent)


def delete(folder: Path, proof: Path, budget: float, mark: Path) -> bool:
    """Empty and remove `folder` if the record names it; True once nothing is left there and
    nothing says it went somewhere else."""
    expect = recorded(proof)
    if expect is None:
        return False
    try:
        _walk(folder, expect, time.monotonic() + budget, mark)
    except (_OutOfTime, OSError):
        pass
    return not (os.path.lexists(folder) or os.path.lexists(mark))

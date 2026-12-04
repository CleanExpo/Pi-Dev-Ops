"""Emptying a run folder that was moved aside, and the proof that it is that folder (RA-8885).

A removal can span several attempts and restarts, so what may be emptied is written down
before the folder is first renamed: the identity (inode) of the folder that was verified.
A folder found under a removal name without that record, or with another identity, is
somebody else's and is left alone.

On POSIX every step is taken relative to an open directory handle that was checked to be
the directory just looked at, so a directory swapped for a link while the tree is being
emptied is never entered. Windows offers no such handles: there the tree is walked by
path, a junction or link is removed rather than entered, and a swap made during the walk
is a stated limit.
"""
from __future__ import annotations

import os
import stat
import time
from pathlib import Path
from typing import Optional

import run_settle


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


def _grant(parent: int, name: str, info: os.stat_result) -> None:
    """Let the owner read a directory that refuses it, without following a link where the
    platform can say so."""
    keep = {"follow_symlinks": False} if os.chmod in os.supports_follow_symlinks else {}
    os.chmod(name, stat.S_IMODE(info.st_mode) | stat.S_IRWXU, dir_fd=parent, **keep)


def _open_dir(parent: int, name: str, info: os.stat_result) -> int:
    """Open the directory `info` described, or raise: whatever took its place is not entered."""
    if not info.st_mode & stat.S_IRUSR:
        _grant(parent, name, info)
    handle = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        if not os.path.samestat(info, os.fstat(handle)):
            raise OSError("a directory changed while it was being removed")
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
        finally:
            os.close(handle)
        os.rmdir(name, dir_fd=parent)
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
        os.rmdir(path)
    else:
        _unlink(path, info)
    if time.monotonic() >= deadline:
        raise _OutOfTime


def _walk(folder: Path, expect: int, deadline: float) -> None:
    if os.name == "nt":  # `node_modules` runs past the 260 character limit
        _empty_path("\\\\?\\" + os.path.abspath(folder), deadline, expect)
        return
    parent = os.open(folder.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        _empty_at(parent, folder.name, deadline, expect)
    finally:
        os.close(parent)


def delete(folder: Path, proof: Path, budget: float) -> bool:
    """Empty and remove `folder` if the record names it; True once nothing is left there."""
    expect = recorded(proof)
    if expect is None:
        return False
    try:
        _walk(folder, expect, time.monotonic() + budget)
    except (_OutOfTime, OSError):
        pass
    return not os.path.lexists(folder)

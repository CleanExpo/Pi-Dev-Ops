"""A mesh run's folder: what is kept from it, once, and how it then goes (RA-8885).

04/12/2026: `git worktree remove --force` on a 1.5 GB run folder was cut off at its time
bound with 1839 tracked files gone. The next settlement ran the keep step again, and
`git add -A` over that folder records every missing file as a deletion. Two rules close
that, whatever cut the removal off (a time bound, Ctrl-C, SIGKILL, power):

  * KEEP RUNS AT MOST ONCE. `preserve` journals `kept` before any removal may start, and
    a journal that says `kept` is never committed from again.
  * NOTHING IS DELETED AT THE RUN'S OWN PATH. `remove` renames the folder aside
    (`<name>.removing`), has git forget that one worktree, renames it again
    (`<name>.deleting`) and only then empties it, against a time budget. The three names
    are the whole state, so the next attempt resumes where the last one stopped.

A folder left by a runner older than this has no such proof. Its journal carries no
`format`, so tracked files missing from it are never committed: the run is held and
run_alert raises it. An agent's own uncommitted deletion looks the same there, and is
held the same way.
"""
from __future__ import annotations

import os
import re
import stat
import time
from pathlib import Path
from typing import Any, Callable, Optional

import run_settle
import ship_run

REMOVE_BUDGET_S = float(os.environ.get("MESH_REMOVE_BUDGET_S", "120"))  # emptying, per attempt
FORMAT = 2  # journals written since `kept` exists
_RUN_FOLDER = re.compile(r"mesh-.+-[0-9a-f]{8}")


class _OutOfTime(Exception):
    """The budget ran out; what is left goes on the next attempt."""


def keep_wip(plan: dict, worktree: Path, host: str, shipper: Any = ship_run) -> Optional[str]:
    """Keep what a run that did not end `done` left, on a ref named after its own branch,
    before the worktree goes (ship_run.keep). `done` already shipped. None means kept or
    nothing to keep; anything else means hold the claim. Never raises an Exception."""
    if plan.get("state") == "done":
        return None
    try:
        return shipper.keep(Path(worktree), plan.get("branch") or "", plan.get("linear_id") or "?",
                             host, f"WIP, mesh run ended {plan.get('state') or 'unknown'}")
    except Exception as exc:  # noqa: BLE001 — git missing, timed out, or a faked subprocess
        return f"wip commit raised {type(exc).__name__}"


def _doubt(entry: dict, worktree: Path) -> Optional[str]:
    """Why an older runner's folder must not be committed from, or None."""
    if entry.get("format") == FORMAT:
        return None
    try:
        return ship_run.missing_files(Path(worktree))
    except Exception as exc:  # noqa: BLE001 — unknown is not clean
        return f"wip check raised {type(exc).__name__}"


def preserve(entry: dict, plan: dict, worktree: Path, host: str, save: Callable[[], bool],
             shipper: Any = ship_run) -> Optional[str]:
    """The keep step of every ending, live or settled. None once the work is kept AND `save`
    has journaled that it is; only then may the folder be removed. A run still `preparing`
    never started an agent: its folder holds a checkout, perhaps half made, and no work."""
    if entry.get("kept") is True:
        return None
    if entry.get("phase") != "preparing":
        error = _doubt(entry, worktree) or keep_wip(plan, worktree, host, shipper)
        if error:
            return error
    return None if save() else "kept work could not be journaled"


def _gitdir(folder: Path) -> Optional[Path]:
    """The admin folder a linked worktree's `.git` FILE names, or None for anything else."""
    marker = folder / ".git"
    try:
        if marker.is_symlink() or not marker.is_file():
            return None
        text = marker.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    if not text.startswith("gitdir:"):
        return None
    named = Path(text[len("gitdir:"):].strip())
    named = named if named.is_absolute() else folder / named
    return named if named.parent.name == "worktrees" else None


def _movable(folder: Path) -> bool:
    """Only an unlocked linked worktree with a mesh run's name is ever renamed and emptied."""
    admin = _gitdir(folder)
    return bool(admin and _RUN_FOLDER.fullmatch(folder.name) and not (admin / "locked").exists())


def _move(source: Path, target: Path) -> bool:
    try:
        os.rename(source, target)
        run_settle._fsync_dir(target.parent)
        return True
    except OSError:
        return False


def _is_link(info: os.stat_result) -> bool:
    """A symlink, or a Windows junction: removed itself, never entered."""
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & reparse)


def _unlink(path: str, info: os.stat_result) -> None:
    try:
        os.unlink(path)
    except OSError:
        if stat.S_ISDIR(info.st_mode):  # a junction goes with rmdir, which leaves its target
            os.rmdir(path)
        elif _is_link(info):
            raise
        else:  # Windows refuses to delete a read-only file
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            os.unlink(path)


def _empty(path: str, deadline: float) -> None:
    """Delete `path` bottom up, never through a link. Each attempt deletes at least one
    entry, then stops once past `deadline`."""
    info = os.lstat(path)
    if stat.S_ISDIR(info.st_mode) and not _is_link(info):
        if info.st_mode & stat.S_IRWXU != stat.S_IRWXU:
            os.chmod(path, stat.S_IMODE(info.st_mode) | stat.S_IRWXU)
        with os.scandir(path) as found:
            children = [child.path for child in found]
        for child in children:
            _empty(child, deadline)
        os.rmdir(path)
    else:
        _unlink(path, info)
    if time.monotonic() >= deadline:
        raise _OutOfTime


def _delete(folder: Path) -> bool:
    root = os.path.abspath(folder)
    if os.name == "nt":  # `node_modules` runs past the 260 character limit
        root = "\\\\?\\" + root
    try:
        _empty(root, time.monotonic() + REMOVE_BUDGET_S)
    except (_OutOfTime, OSError):
        pass
    return not os.path.lexists(folder)


def remove(worktree: Path, forget: Callable[[Path], None]) -> bool:
    """Take a run's folder away; True only once nothing is left of it under any of its names.
    `forget` asks git to remove the worktree at a path. It is only ever pointed at the run's
    own path once the folder has moved, or at a folder this will not move itself (git then
    deletes nothing it cannot validate). A link at the run's path is never touched."""
    aside = worktree.with_name(f"{worktree.name}.removing")
    doomed = worktree.with_name(f"{worktree.name}.deleting")
    moved = os.path.lexists(aside) or os.path.lexists(doomed)
    if os.path.lexists(worktree):
        if moved or os.path.islink(worktree):
            return False
        if not _movable(worktree):
            forget(worktree)
            return not os.path.lexists(worktree)
        if not _move(worktree, aside):
            return False
    elif not moved:
        forget(worktree)
        return True
    if os.path.lexists(aside):
        forget(worktree)
        admin = _gitdir(aside)
        if admin is None or admin.exists() or not _move(aside, doomed):
            return False
    return not os.path.lexists(doomed) or _delete(doomed)

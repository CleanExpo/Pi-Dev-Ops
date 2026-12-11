#!/usr/bin/env python3
"""Move worktree folders to an external drive and leave a symlink at the old path.

    move_worktrees.py --target DIR [--apply] WORKTREE [WORKTREE ...]

Default is a dry run. Why this exists: a hand-written mv loop whose only "in use" check was
`lsof +D` moved a live builder worktree mid-build (12/11/2026), because an agent between tool
calls holds no open files. Open files are not evidence of idleness, so this checks state instead.

A worktree is SKIPPED and reported, never moved, if any of these hold:
  - it has uncommitted changes (tracked or untracked, via `git status`);
  - any file in it was modified in the last 24 hours (node_modules and .next are not scanned);
  - it holds .claude/done/ACTIVE.json;
  - it is not a linked git worktree, is already a symlink, is already locked, or the
    destination already exists.

Each move is locked with `git worktree lock` first, the checks are repeated under the lock,
the copy is verified by content (sha256 per file) against the source, the original is renamed aside to
<name>.moved-<UTC timestamp> (never deleted; the path is printed) and compared again, and the lock is released in a
`finally` block. The worktree's gitdir record keeps pointing at the old path,
which now resolves through the symlink, so git needs no repair.

The mover never deletes anything. Leftovers (the renamed-aside original, a bad or partial copy) stay where they
are and are reported for a person, or estate-tidy, to remove.

NAMED LIMIT: a hostile process that swaps the destination directory between the exclusive mkdir and the copy can
make the copy write into a directory the mover does not own. Closing that needs inode-bound writes; the tool is run
by a person on their own machine, not a privileged service, so it is declared rather than defended. A second
limit: another process can write into the folder between the post-swap comparison and the person removing the
aside; the idleness checks above are the defence, so do not move a worktree a live agent is using. A third limit:
another process that creates an empty directory at the exact aside path between the collision check and the rename
can have it replaced by the rename; portable Python has no no-replace rename, the window is microseconds and the
path carries a timestamp and pid. The original worktree data is not lost.

Exit 0: ran (skips are reported, not errors). Exit 1: at least one ERROR, a worktree needing hand recovery. Exit 2: bad arguments. Stdlib only.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

RECENT_SECONDS = 24 * 3600
PRUNE = {"node_modules", ".next"}


def git(path: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True)


def recent_file(root: Path, now: float) -> str | None:
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in PRUNE]
        for f in fns:
            p = os.path.join(dp, f)
            try:
                if now - os.lstat(p).st_mtime < RECENT_SECONDS:
                    return os.path.relpath(p, root)
            except OSError:
                return os.path.relpath(p, root)  # unreadable counts as unsafe
    return None


def refusal(wt: Path, dest: Path, now: float) -> str | None:
    """Reason this worktree must not move right now, or None."""
    if wt.is_symlink():
        return "already a symlink"
    if not wt.is_dir():
        return "not a directory"
    if not (wt / ".git").is_file():
        return "not a linked git worktree (.git is not a file)"
    if (wt / ".claude" / "done" / "ACTIVE.json").exists():
        return "has .claude/done/ACTIVE.json (active Done contract)"
    st = git(wt, "status", "--porcelain", "--untracked-files=all")
    if st.returncode != 0:
        return f"git status failed: {st.stderr.strip()[:80]}"
    if st.stdout.strip():
        return f"uncommitted changes ({len(st.stdout.splitlines())} path(s))"
    hit = recent_file(wt, now)
    if hit:
        return f"file modified in the last 24h: {hit}"
    if os.path.lexists(dest):
        return f"destination exists: {dest}"
    return None


def digest(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def listing(root: Path) -> dict[str, str]:
    """Every path under root with its content: sha256 for files, target for symlinks.

    Sizes alone are not enough: an equal-length corrupted copy passes a size check and the
    original is then deleted (found in review 12/11/2026)."""
    out = {}
    for dp, dns, fns in os.walk(root):
        for n in dns + fns:
            p = os.path.join(dp, n)
            rel = os.path.relpath(p, root)
            if os.path.islink(p):
                out[rel] = "link:" + os.readlink(p)
            elif os.path.isdir(p):
                out[rel] = "dir"
            else:
                out[rel] = "file:" + digest(p)
    return out


def _restore(wt: Path, aside: Path, dest: Path, why: str) -> tuple[str, str]:
    """Put the renamed-aside original back at its path. Never raises; never deletes."""
    try:
        if os.path.lexists(wt):
            return "ERROR", f"{why}; {wt} is occupied, cannot restore. ORIGINAL IS AT {aside}, copy at {dest}"
        os.rename(aside, wt)
    except Exception as back:  # noqa: BLE001
        return "ERROR", f"{why}; restore failed ({str(back)[:80]}). ORIGINAL IS AT {aside}, copy at {dest}"
    return "SKIP", f"{why}; original restored; verified copy left at {dest} for a person to remove"


def move_one(wt: Path, target: Path, apply: bool, now: float) -> tuple[str, str]:
    dest = target / wt.name
    why = refusal(wt, dest, now)
    if why:
        return "SKIP", why
    if not apply:
        return "WOULD-MOVE", f"{wt} -> {dest}"
    lock = git(wt, "worktree", "lock", "--reason", "move_worktrees in progress", str(wt))
    if lock.returncode != 0:
        return "SKIP", f"could not lock: {lock.stderr.strip()[:80]} (already locked by someone else?)"
    try:
        why = refusal(wt, dest, time.time())  # state may have changed before the lock landed
        if why:
            return "SKIP", f"changed before lock landed: {why}"
        # NEVER DELETES. Review rounds 1-7 found one defect, "deletes something it did not prove it
        # owns", in six places. The cure is structural: nothing below removes anything. The original
        # is renamed aside to <name>.moved-<UTC> and its path is printed for a person (or estate-tidy)
        # to remove later. Every failure leaves its leftovers in place and reports them.
        try:
            os.mkdir(dest)  # exclusive: fails on any existing name, even an empty directory
        except OSError as exc:
            return "SKIP", f"could not claim {dest} exclusively: {exc}; original untouched"
        try:
            shutil.copytree(wt, dest, symlinks=True, dirs_exist_ok=True)
            same = listing(wt) == listing(dest)
        except (OSError, shutil.Error) as exc:
            return "SKIP", f"copy failed ({str(exc)[:80]}); original untouched; partial copy left at {dest} for a person to remove"
        if not same:
            return "SKIP", f"copy did not match the source by content; original untouched; bad copy left at {dest} for a person to remove"
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        aside = wt.with_name(f"{wt.name}.moved-{stamp}-{os.getpid()}")
        if os.path.lexists(aside):
            return "SKIP", f"{aside} already exists; original untouched; verified copy left at {dest}"
        os.rename(wt, aside)
        # From here the original lives at `aside`. ANY exception or mismatch must put it back, or
        # report its exact path; nothing may escape this block with the path left empty.
        try:
            # A writer can touch the source between the first comparison and the rename.
            # Compare the original again at its new name; keep it only if it still equals the copy.
            if listing(aside) != listing(dest):
                return _restore(wt, aside, dest, "source changed during the move")
            os.symlink(dest, wt)
        except Exception as exc:  # noqa: BLE001 - every failure here must restore or report
            return _restore(wt, aside, dest, f"post-rename step failed ({str(exc)[:80]})")
        return "MOVED", f"{wt} -> {dest}; ORIGINAL KEPT at {aside} (remove it yourself once you are happy)"
    finally:
        un = git(wt, "worktree", "unlock", str(wt))
        if un.returncode != 0:
            print(f"WARNING   could not unlock {wt}: {un.stderr.strip()[:100]}")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--target", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("worktrees", nargs="+")
    a = ap.parse_args(argv)
    target = Path(a.target)
    if not target.is_dir():
        print(f"ERROR target is not a directory: {target}")
        return 2
    now = time.time()
    failed = False
    for w in a.worktrees:
        verdict, msg = move_one(Path(w).absolute(), target.absolute(), a.apply, now)
        print(f"{verdict:10} {w}: {msg}")
        failed = failed or verdict == "ERROR"
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

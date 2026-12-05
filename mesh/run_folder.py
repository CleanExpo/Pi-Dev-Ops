"""A mesh run's folder: what is kept from it, once, and how it then goes (RA-8885).

04/12/2026: `git worktree remove --force` on a 1.5 GB run folder was cut off at its time
bound with 1839 tracked files gone. The next settlement ran the keep step again, and
`git add -A` over that folder records every missing file as a deletion. Two rules close
that, whatever cut the removal off (a time bound, Ctrl-C, SIGKILL, power):

  * KEEP RUNS AT MOST ONCE. `preserve` journals `kept` before any removal may start, and
    a journal that says `kept` is never committed from again.
  * A RUN FOLDER IS MOVED ASIDE BEFORE IT IS EMPTIED. `remove` renames it
    (`<name>.removing`), has git forget that one worktree, renames it again
    (`<name>.deleting`) and only then empties it, against a time budget. The names, one
    record and the mark below are the whole state, so the next attempt resumes where the
    last one stopped.
  * A FOLDER IS PROVEN BEFORE IT IS MOVED. The repository itself must list it as an
    unlocked linked worktree at that path, and its identity is recorded in the
    repository's git folder before the first rename (run_delete). Looking and renaming are
    two steps: something swapped in between them is renamed, then left, because its
    identity does not match.

  * A FOLDER THAT MOVED IS NOT GONE. run_delete puts a `<name>.lost` mark on before it
    empties and takes it off only once it can account for the folder. A marked run with
    nothing at its removal name stays held until a person deletes the mark.

A folder left by a runner older than this has no such proof. Its journal carries no
`format`, so tracked files missing from it are never committed: the run is held and
run_alert raises it. An agent's own uncommitted deletion looks the same there, and is
held the same way.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Callable, Optional

import run_delete
import run_settle
import ship_run

REMOVE_BUDGET_S = float(os.environ.get("MESH_REMOVE_BUDGET_S", "120"))  # emptying, per attempt
FORMAT = 2  # journals written since `kept` exists
_RUN_FOLDER = re.compile(r"mesh-.+-[0-9a-f]{8}")
_PROOFS = "mesh-removals"  # in the repository's common git folder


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


def _owned(folder: Path, common: Path) -> bool:
    """True only for a mesh run's folder that this repository lists as its own unlocked linked
    worktree AT THIS PATH: the `.git` file names an entry under the repository's `worktrees`,
    and that entry names this `.git` file back."""
    try:
        if not _RUN_FOLDER.fullmatch(folder.name):
            return False
        admin = _gitdir(folder)
        if admin is None or (admin / "locked").exists():
            return False
        back = Path((admin / "gitdir").read_text(encoding="utf-8").strip())
        back = back if back.is_absolute() else admin / back
        return os.path.samefile(admin.parent, common / "worktrees") and os.path.samefile(back, folder / ".git")
    except (OSError, UnicodeDecodeError):
        return False


def _move(source: Path, target: Path) -> bool:
    try:
        os.rename(source, target)
        run_settle._fsync_dir(target.parent)
        return True
    except OSError:
        return False


def _retire(worktree: Path, common: Callable[[], Optional[Path]]) -> None:
    """Nothing is left of a run: drop the record, if the repository can still be asked."""
    try:
        if store := common():
            (store / _PROOFS / worktree.name).unlink(missing_ok=True)
    except Exception:  # noqa: BLE001 — a record left behind names a folder that no longer exists
        pass


def _hand_over(worktree: Path, aside: Path, doomed: Path, proof: Path,
               forget: Callable[[Path], None]) -> bool:
    """The folder moved aside, proven again: git forgets the worktree at the run's now empty
    path, and only once its admin folder is gone is the folder renamed on to be emptied."""
    if not run_delete.proven(proof, aside):
        return False
    forget(worktree)
    admin = _gitdir(aside)
    return admin is not None and not admin.exists() and _move(aside, doomed)


def remove(worktree: Path, forget: Callable[[Path], None],
           common: Callable[[], Optional[Path]]) -> bool:
    """Take a run's folder away; True only once nothing is left of it under any of its names.
    `common` is the repository's common git folder. `forget` asks git to remove the worktree at
    a path. It is pointed at a path that holds nothing, or at a folder with no `.git` entry of
    any kind, which git refuses to delete. A link at the run's path is never touched."""
    aside = worktree.with_name(f"{worktree.name}.removing")
    doomed = worktree.with_name(f"{worktree.name}.deleting")
    lost = worktree.with_name(f"{worktree.name}.lost")
    if os.path.lexists(lost) and not os.path.lexists(doomed):  # only a person can say where it went
        return False
    moved = os.path.lexists(aside) or os.path.lexists(doomed)
    present = os.path.lexists(worktree)
    if present:
        if moved or run_delete.is_link(os.lstat(worktree)):
            return False
        if not os.path.lexists(worktree / ".git"):  # nothing claims to be a worktree: git decides
            forget(worktree)
            return not os.path.lexists(worktree)
    elif not moved:
        forget(worktree)
        _retire(worktree, common)
        return True
    store = common()
    if store is None:
        return False
    proof = store / _PROOFS / worktree.name
    if present:
        if not _owned(worktree, store):
            return False
        if not (run_delete.record(proof, worktree) and _move(worktree, aside)):
            return False
    if os.path.lexists(aside) and not _hand_over(worktree, aside, doomed, proof, forget):
        return False
    if os.path.lexists(doomed) and not run_delete.delete(doomed, proof, REMOVE_BUDGET_S, lost):
        return False
    _retire(worktree, common)
    return True

"""Ship a mesh run's worktree branch from the runner itself (RA-7780).

A run is not delivered until its commits are on the remote. The runner used to
report `done` on agent exit 0 and leave shipping to a per-machine Claude Stop hook
(mesh/hooks/mesh_ship.sh). A node without that hook — the Windows PC and the
MacBook on 28/09/2026 — then lost the work when `run_claim` force-removed the
worktree, while the fleet recorded a success.

`ship()` commits anything the agent left uncommitted, requires at least one
commit beyond the run's start point whose diff touches more than harness
bookkeeping (RA-7989), and pushes the branch with an explicit
refspec and never a force. On a node that still has the Stop hook, that hook has
usually pushed already and this push is an up-to-date no-op.

The start commit AND the push URL are read by the runner BEFORE the agent launches
and held in the runner's memory. Anything read from the repository afterwards can
be moved or rewritten by the agent running in that worktree. Review rounds showed
the checkout's HEAD, the branch reflog, `remote.origin.pushurl` and
`push.followTags` each faking or widening a ship. So the push names the held URL
directly rather than the `origin` remote, and it passes `--no-follow-tags`.

Threat model: this measures delivery, not quality, and it does not contain a
hostile agent. An agent set on faking work can commit junk, which the pushed branch
then shows for review. An agent that rewrites git's own URL rewriting or hooks has
the same shell and credentials it would need to push anywhere itself.

It returns None when the branch is on the remote, else a one-line reason, which
`run_claim` turns into `failed` so the ticket goes back to the pool instead of
reading as done.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import NamedTuple

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))  # siblings, as runner.py sets up
import git_lock  # noqa: E402

REMOTE = "origin"
_TIMEOUT = 120
# Paths the harness writes on its own during a run (RA-7989). A diff touching only
# these is not the agent's work: PR #929 carried just `.claude/done/**`, and its
# merge closed RA-7965 as Done with no code changed.
BOOKKEEPING_PREFIXES = (".claude/done/",)


class Start(NamedTuple):
    """What the runner holds from before the agent ran: the commit the run branches
    from and the URL its work must reach."""
    sha: str
    url: str


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True,
                          text=True, timeout=_TIMEOUT, check=False)


def commit_leftovers(worktree: Path, linear_id: str, host: str,
                     subject: str = "mesh run output") -> str | None:
    """Commit uncommitted agent output; run_folder.keep_wip's WIP commit too (UNI-2963). The identity is set only for this commit,
    so a node with no git identity configured still ships. A failed status or stage
    is an error, never "nothing to commit": either one left work behind that the
    worktree removal would then destroy."""
    status = _git(worktree, "status", "--porcelain")
    if status.returncode != 0:
        return f"status failed: {git_lock.clip(status.stderr)}"
    if not status.stdout.strip():
        return None
    staged = _git(worktree, "add", "-A")
    if staged.returncode != 0:
        return f"stage failed: {git_lock.clip(staged.stderr)}"
    done = _git(worktree, "-c", f"user.name=Nexus Mesh ({host})",
                "-c", "user.email=mesh@unite-group.invalid",
                "commit", "-q", "-m", f"{linear_id}: {subject} from {host}")
    return None if done.returncode == 0 else f"commit failed: {git_lock.clip(done.stderr)}"


def missing_files(worktree: Path) -> str | None:
    """Why this worktree must not be committed from when nothing says who removed its tracked
    files (RA-8885), staged or not; None when none are gone. Reads only. A worktree with no
    `.git` is left to `keep`, which holds it for its own reason."""
    if not (worktree / ".git").exists():
        return None
    gone = _git(worktree, "diff", "--name-only", "--diff-filter=D", "HEAD")
    if gone.returncode != 0:
        return f"status failed: {git_lock.clip(gone.stderr)}"
    count = len(gone.stdout.splitlines())
    return f"files missing: {count} tracked file(s) are gone from the worktree" if count else None


def _real_work(worktree: Path, start_sha: str) -> str | None:
    """None when the diff from the run's start touches a path outside the harness
    bookkeeping, else why the run delivered nothing. An unreadable diff is an error,
    never "has work": failing open here is how a bookkeeping-only run ships."""
    diff = _git(worktree, "diff", "--name-only", "-z", "--no-renames", start_sha, "HEAD")
    if diff.returncode != 0:
        return f"diff failed: {git_lock.clip(diff.stderr)}"
    paths = [p for p in diff.stdout.split("\0") if p]
    if any(not p.startswith(BOOKKEEPING_PREFIXES) for p in paths):
        return None
    if paths:
        return "no commits: agent changed nothing but harness bookkeeping"
    return "no commits: agent exited 0 but changed nothing"


def _holds(worktree: Path, ref: str, tip: str) -> bool:
    return _git(worktree, "merge-base", "--is-ancestor", tip, ref).returncode == 0


def keep(worktree: Path, branch: str, linear_id: str, host: str, subject: str) -> str | None:
    """Keep a run's work where removing its worktree cannot lose it (UNI-2963): commit any
    leftovers, then make sure a ref under `refs/heads/<branch>` holds the result. The agent
    may have detached HEAD or switched branch (review r1), so a commit on HEAD alone can be
    unreachable; such a tip gets its own `<branch>-wip-<sha>` ref. None once a ref is VERIFIED
    to contain the tip, else why not. No worktree at all holds nothing; one that exists without
    its `.git` is damaged, not empty, and is held (review r2)."""
    if not os.path.lexists(worktree):
        return None
    if not (worktree / ".git").exists():
        return "worktree metadata missing (.git gone); its files are left in place"
    if not branch.startswith("mesh/"):
        return f"refusing to keep work on non-mesh branch {branch}"
    error = commit_leftovers(worktree, linear_id, host, subject)
    if error:
        return error
    tip = _git(worktree, "rev-parse", "--verify", "-q", "HEAD^{commit}").stdout.strip()
    if not tip:
        return "no commit to keep: HEAD unreadable"
    ref = f"refs/heads/{branch}"
    if not _holds(worktree, ref, tip):
        ref = f"refs/heads/{branch}-wip-{tip[:12]}"
        _git(worktree, "update-ref", ref, tip, "")  # "" = create only, never move an existing ref
    return None if _holds(worktree, ref, tip) else f"WIP {tip[:12]} is on no ref"


def start_point(repo_dir: Path) -> Start:
    """The checkout's HEAD, which `worktree add -b` branches the run from, and the
    URL `origin` pushes to. Call it BEFORE the agent launches and keep the value.
    Either field is "" when unreadable, which ship() treats as nothing proven.
    It never raises: run_claim calls it before its try/finally, so an escaping git
    timeout would leave the claim `working` and lock the ticket from every node."""
    try:
        head = _git(Path(repo_dir), "rev-parse", "HEAD")
        url = _git(Path(repo_dir), "remote", "get-url", "--push", REMOTE)
    except (OSError, subprocess.SubprocessError):
        return Start("", "")
    return Start(head.stdout.strip() if head.returncode == 0 else "",
                 url.stdout.strip() if url.returncode == 0 else "")


def ship(start: Start, worktree: Path, branch: str, linear_id: str,
         host: str) -> str | None:
    """Put this run's branch on the remote. None on success, else why not."""
    if not branch.startswith("mesh/"):
        return f"refusing to push non-mesh branch {branch}"
    error = commit_leftovers(Path(worktree), linear_id, host)
    if error:
        return error
    ahead = _git(Path(worktree), "rev-list", "--count", f"{start.sha}..HEAD").stdout.strip()
    if not start.sha or ahead in ("", "0"):
        return "no commits: agent exited 0 but changed nothing"
    error = _real_work(Path(worktree), start.sha)
    if error:
        return error
    if not start.url:
        return "no push URL was readable before the agent ran"
    pushed = _git(Path(worktree), "push", "-q", "--no-follow-tags", start.url,
                  f"HEAD:refs/heads/{branch}")
    if pushed.returncode != 0:
        return f"push failed: {git_lock.clip(pushed.stderr)}"
    return None


def settle(plan: dict, start: Start, worktree: Path, branch: str, linear_id: str,
           host: str) -> None:
    """Turn a `done` run into `failed` when its work did not reach the remote.
    Any other state already says the run did not deliver, so it is left alone."""
    if plan.get("state") != "done":
        return
    error = ship(start, worktree, branch, linear_id, host)
    if error:
        plan.update(state="failed", error=error)

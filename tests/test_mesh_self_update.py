"""tests/test_mesh_self_update.py — a runtime moves to origin/main only if the new code passes (RA-7802).

Runtimes never updated themselves, so each runner fix meant carrying it to three
machines by hand, and on 28/09 two machines ran different code. These tests use
REAL git repositories: an "origin", and a runtime cloned from it, with the new
commit's `mesh/preflight.py` deciding whether the move sticks.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "tests"))

from mesh_helpers import load_module as _load  # noqa: E402

su = _load("mesh_self_update_under_test", "mesh/self_update.py")
hb = _load("mesh_heartbeat_version", "mesh/heartbeat.py")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def commit_preflight(repo: Path, exit_code: int, message: str) -> str:
    """Commit a mesh/preflight.py that prints `message` and exits `exit_code`."""
    (repo / "mesh").mkdir(exist_ok=True)
    commit_preflight.n += 1  # identical commits are ONE commit to git: keep each distinct
    (repo / "mesh" / "preflight.py").write_text(
        f"import sys\n# {commit_preflight.n}\nprint({message!r})\nsys.exit({exit_code})\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", message or "silent preflight")
    return git(repo, "rev-parse", "HEAD")


commit_preflight.n = 0


def origin_and_runtime(tmp_path: Path) -> tuple[Path, Path, str]:
    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    old = commit_preflight(origin, 0, "ok")
    runtime = tmp_path / "runtime"
    subprocess.run(["git", "clone", "-q", str(origin), str(runtime)], check=True)
    git(runtime, "checkout", "-q", "--detach", old)
    return origin, runtime, old


def test_nothing_new_is_current(tmp_path):
    _, runtime, old = origin_and_runtime(tmp_path)
    assert su.Updater(runtime, "claude").try_update() == "current"
    assert git(runtime, "rev-parse", "HEAD") == old


def test_new_code_that_passes_its_own_preflight_is_taken(tmp_path):
    origin, runtime, _ = origin_and_runtime(tmp_path)
    new = commit_preflight(origin, 0, "ok")
    assert su.Updater(runtime, "claude").try_update() == "updated"
    assert git(runtime, "rev-parse", "HEAD") == new


def test_new_code_that_fails_its_own_preflight_is_rolled_back(tmp_path):
    origin, runtime, old = origin_and_runtime(tmp_path)
    commit_preflight(origin, 1, "agent could not write a file")
    assert su.Updater(runtime, "claude").try_update() == "rolled back: agent could not write a file"
    assert git(runtime, "rev-parse", "HEAD") == old


def test_a_rewritten_main_is_refused_not_followed(tmp_path):
    origin, runtime, old = origin_and_runtime(tmp_path)
    git(origin, "checkout", "-q", "--orphan", "rewrite")
    commit_preflight(origin, 0, "ok")
    git(origin, "branch", "-q", "-D", "main")
    git(origin, "branch", "-q", "-m", "main")
    assert su.Updater(runtime, "claude").try_update().startswith("update refused")
    assert git(runtime, "rev-parse", "HEAD") == old


def test_the_heartbeat_reports_the_runner_version_and_its_gate():
    crumb = {"state": "quarantined", "version": "a" * 40}
    assert hb.node_version(crumb) == "nexus-mesh/" + "a" * 12
    assert hb.node_status([], crumb) == "quarantined"
    assert hb.node_status([{"runtime": "claude"}], {"state": "idle"}) == "working"
    # 08/11/2026 fleet version gate: no breadcrumb version is unknown (None), no longer the
    # made-up "nexus-mesh/0.1" that every machine showed on the live fleet.
    assert hb.node_version({}) is None


def _failing(target: str, *, raises: type[Exception] | None = None):
    """A real `subprocess.run`, except a `git checkout` of `target`, or running the
    program `target`, fails the way a locked index or a missing file would."""
    def run(cmd, *a, **k):
        hit = cmd[-1] == target and "checkout" in cmd or cmd[0] == target
        if hit and raises:
            raise raises("planted")
        if hit:
            return subprocess.CompletedProcess(cmd, 1, "", "planted")
        return subprocess.run(cmd, *a, **k)
    return run


def test_a_rollback_that_fails_says_stuck_never_rolled_back(tmp_path):
    """Codex round 1: the rollback exit was ignored, so a runtime left on the
    rejected commit still reported "rolled back"."""
    origin, runtime, old = origin_and_runtime(tmp_path)
    commit_preflight(origin, 1, "agent could not write a file")
    outcome = su.Updater(runtime, "claude", run=_failing(old)).try_update()
    assert outcome.startswith("stuck:"), outcome
    assert git(runtime, "rev-parse", "HEAD") != old  # the planted fault really held


def test_a_failed_forward_checkout_returns_to_the_old_commit(tmp_path):
    origin, runtime, old = origin_and_runtime(tmp_path)
    new = commit_preflight(origin, 0, "ok")
    assert su.Updater(runtime, "claude", run=_failing(new)).try_update() == "update failed: checkout"
    assert git(runtime, "rev-parse", "HEAD") == old


def test_a_preflight_that_cannot_start_rolls_back(tmp_path):
    """An OSError starting the new preflight escaped to try_update, which said
    "update failed" while HEAD stayed on the unproven commit."""
    origin, runtime, old = origin_and_runtime(tmp_path)
    commit_preflight(origin, 0, "ok")
    outcome = su.Updater(runtime, "claude", run=_failing(sys.executable, raises=OSError)).try_update()
    assert outcome.startswith("rolled back:"), outcome
    assert git(runtime, "rev-parse", "HEAD") == old


def test_a_rollback_that_raises_is_stuck_too(tmp_path):
    """Codex round 2: an OSError starting the rollback checkout escaped as
    "update failed: OSError" while HEAD stayed on the rejected commit."""
    origin, runtime, old = origin_and_runtime(tmp_path)
    commit_preflight(origin, 1, "agent could not write a file")
    outcome = su.Updater(runtime, "claude", run=_failing(old, raises=OSError)).try_update()
    assert outcome.startswith("stuck:"), outcome


def test_a_stuck_marker_is_read_back_and_absent_means_clear(tmp_path):
    marker = tmp_path / "mesh-runner-STUCK"
    assert su.stuck_reason(marker) == ""
    su.mark_stuck(marker, "stuck: could not return to 0123456789ab")
    assert su.stuck_reason(marker).startswith("stuck: could not return")


def test_a_checkout_that_claims_success_without_moving_head_is_not_an_update(tmp_path):
    """An exit code is not proof: HEAD is read back after every checkout."""
    origin, runtime, old = origin_and_runtime(tmp_path)
    new = commit_preflight(origin, 0, "ok")

    def run(cmd, *a, **k):
        if "checkout" in cmd and cmd[-1] == new:
            return subprocess.CompletedProcess(cmd, 0, "", "")  # "succeeded", did nothing
        return subprocess.run(cmd, *a, **k)
    assert su.Updater(runtime, "claude", run=run).try_update() == "update failed: checkout"
    assert git(runtime, "rev-parse", "HEAD") == old


def test_a_checkout_that_moves_head_and_then_fails_is_undone(tmp_path):
    """A failed forward checkout can still have moved HEAD; it must go back."""
    origin, runtime, old = origin_and_runtime(tmp_path)
    new = commit_preflight(origin, 0, "ok")

    def run(cmd, *a, **k):
        done = subprocess.run(cmd, *a, **k)
        if "checkout" in cmd and cmd[-1] == new:
            return subprocess.CompletedProcess(cmd, 1, done.stdout, "planted failure after moving")
        return done
    assert su.Updater(runtime, "claude", run=run).try_update() == "update failed: checkout"
    assert git(runtime, "rev-parse", "HEAD") == old


def test_a_candidate_preflight_that_exits_0_without_saying_ok_is_rolled_back(tmp_path):
    """Codex round 5: a candidate runner.py that called sys.exit(0) on import ended the
    preflight process with status 0 before any check ran, and that read as a pass."""
    origin, runtime, old = origin_and_runtime(tmp_path)
    commit_preflight(origin, 0, "")
    assert su.Updater(runtime, "claude").try_update().startswith("rolled back:")
    assert git(runtime, "rev-parse", "HEAD") == old


def _commit_lock_leaving_preflight(origin: Path) -> None:
    """A candidate whose own preflight leaves an index.lock in the runtime, then fails."""
    (origin / "mesh").mkdir(exist_ok=True)
    (origin / "mesh" / "preflight.py").write_text(
        "import pathlib, sys\n"
        "(pathlib.Path(sys.argv[1]) / '.git' / 'index.lock').write_text('')\n"
        "print('left a lock')\nsys.exit(1)\n")
    git(origin, "add", "-A")
    git(origin, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "lock")


def test_a_leftover_index_lock_is_not_stuck_when_head_never_moved(tmp_path):
    """RA-9095: a 0-byte index.lock failed the forward checkout, the rollback failed the
    same way, and the runner wrote STUCK for 17 days though HEAD had never moved. The
    reason named no lock, so nobody knew what to clear."""
    origin, runtime, old = origin_and_runtime(tmp_path)
    commit_preflight(origin, 0, "ok")
    lock = runtime / ".git" / "index.lock"
    lock.write_text("")
    outcome = su.Updater(runtime, "claude").try_update()
    assert outcome.startswith("update failed: checkout"), outcome
    assert str(lock.name) in outcome and "age" in outcome, outcome
    assert git(runtime, "rev-parse", "HEAD") == old
    assert lock.exists()  # named, never removed


def test_a_rollback_blocked_by_a_lock_is_stuck_and_names_the_lock(tmp_path):
    origin, runtime, old = origin_and_runtime(tmp_path)
    _commit_lock_leaving_preflight(origin)
    outcome = su.Updater(runtime, "claude").try_update()
    assert outcome.startswith("stuck:"), outcome
    assert "index.lock" in outcome and "age" in outcome, outcome
    assert git(runtime, "rev-parse", "HEAD") != old


def test_a_failed_checkout_that_left_files_changed_is_stuck(tmp_path):
    """HEAD unmoved is not enough: a checkout can fail after it rewrote files, and a plain
    checkout of the old commit keeps those edits. Before RA-9095 this read as a clean
    "update failed: checkout" on a half-written tree. Only a clean tree on the old
    commit counts as back."""
    origin, runtime, _ = origin_and_runtime(tmp_path)
    new = commit_preflight(origin, 0, "ok")
    target = runtime / "mesh" / "preflight.py"

    def run(cmd, *a, **k):
        if "checkout" in cmd and cmd[-1] == new:
            target.write_text("half written\n")
            return subprocess.CompletedProcess(cmd, 1, "", "planted")
        return subprocess.run(cmd, *a, **k)
    outcome = su.Updater(runtime, "claude", run=run).try_update()
    assert outcome.startswith("stuck:"), outcome
    assert target.read_text() == "half written\n"  # left as found for a person to see

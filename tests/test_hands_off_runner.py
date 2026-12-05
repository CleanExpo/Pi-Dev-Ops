"""UNI-3772: the mesh runner never resolves a hands-off checkout.

Companion to ``test_hands_off_repos.py``. Every checkout here is a throwaway one
created under ``tmp_path``; no real clone is read.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "mesh"))
sys.path.insert(0, str(REPO_ROOT / "tests"))

import claim_lifecycle  # noqa: E402
import repo_guard  # noqa: E402
import run_journal  # noqa: E402
from test_mesh_kill9_recovery import HOST, dead_pid, git, make_repo  # noqa: E402

CCW = "CleanExpo/CCW-CRM"
REFUSED = "hands-off-repo"
CONTROL = "CleanExpo/RestoreAssist"
AGENT = "agent-that-must-not-start"
HELD_CLAIMS = [
    {"lane": "plan", "repo": CCW},
    {"lane": "plan", "repo": CONTROL, "description": "repo: CleanExpo/ccw-warehouse"},
    {"labels": ["idea:plan", f"repo:{CCW}"]},
    {"lane": "plan", "repo": "CleanExpo/CCW%2DCRM"},
    {"description": f"repo: {CCW}"},
    {"labels": {"nodes": [{"name": f"repo:{CCW}"}]}},
]


def _clone(path: Path, slug: str) -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "remote", "add", "origin",
                    f"https://github.com/{slug}.git"], check=True, capture_output=True)
    return path


def _runner(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("MESH_REPOS_ROOT", str(tmp_path / "roots"))
    monkeypatch.delenv("MESH_REPO_DIR", raising=False)
    spec = importlib.util.spec_from_file_location("mesh_runner_hands_off", REPO_ROOT / "mesh" / "runner.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("slug", [CCW, "CleanExpo/ccw-warehouse"])
def test_mesh_guard_never_resolves_a_hands_off_checkout(tmp_path, slug):
    own = _clone(tmp_path / "own", "CleanExpo/Pi-Dev-Ops")
    target = _clone(tmp_path / "roots" / slug.split("/")[1], slug)
    got = repo_guard.repo_dir_for(slug, own, tmp_path / "roots")
    assert got != target.resolve()
    assert not (got / ".git").exists()


@pytest.mark.parametrize("folder,origin,extra", [
    ("renamed", CCW, {}),
    ("CCW-CRM", CONTROL, {}),
    ("plain", CONTROL, {"repo": CCW}),
])
def test_runner_refuses_an_explicit_repo_dir(monkeypatch, tmp_path, folder, origin, extra):
    runner = _runner(monkeypatch, tmp_path)
    target = _clone(tmp_path / "x" / folder, origin)
    got = runner._repo_dir_for({"repo_dir": str(target), **extra})
    assert not (got / ".git").exists()
    ordinary = _clone(tmp_path / "x" / "ordinary", CONTROL)
    assert runner._repo_dir_for({"repo_dir": str(ordinary)}) == ordinary.resolve()


def test_runner_ends_the_claim_when_the_origin_cannot_be_read(monkeypatch, tmp_path):
    """The guard runs before the claim's try block, so it must report, never raise."""
    runner = _runner(monkeypatch, tmp_path)
    target = _clone(tmp_path / "x" / "ordinary", CONTROL)
    posted: list[dict] = []
    monkeypatch.setattr(runner, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(runner, "_api", lambda _m, _p, body=None: posted.append(body or {}) or {})

    def no_git(*_a, **_k):
        raise OSError("git spawn failed")

    monkeypatch.setattr(runner.subprocess, "run", no_git)
    plan = runner.run_claim({"linear_id": "UNI-G", "repo_dir": str(target)}, dry_run=False)
    assert [b["state"] for b in posted] == ["failed"]
    assert repo_guard._REFUSED_DIR in plan["error"]


def _watched_runner(monkeypatch, tmp_path: Path):
    """The runner with its network faked, and every way of starting work recorded."""
    runner = _runner(monkeypatch, tmp_path)
    runner.posted, runner.started = [], []
    monkeypatch.setattr(runner, "AGENT_CMD", AGENT)
    monkeypatch.setattr(runner, "STATE_FILE", tmp_path / "state" / "state.json")
    monkeypatch.setattr(runner, "DEFAULT_REPO_DIR", _clone(tmp_path / "own", "CleanExpo/Pi-Dev-Ops"))
    monkeypatch.setattr(runner, "_api", lambda _m, _p, body=None: runner.posted.append(body or {}) or {})
    monkeypatch.setattr(runner.claim_lifecycle, "add_worktree",
                        lambda *_a: runner.started.append("worktree") and False)
    real = subprocess.Popen

    class Popen(real):
        def __init__(self, argv, *args, **kwargs):
            if argv[0] == AGENT:
                runner.started.append("agent")
                raise OSError("the agent was started")
            super().__init__(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", Popen)
    return runner


@pytest.mark.parametrize("held", HELD_CLAIMS)
def test_no_lane_starts_work_on_a_hands_off_claim(monkeypatch, tmp_path, held):
    """A claim held or handed over directly reaches the runner without any server path."""
    runner = _watched_runner(monkeypatch, tmp_path)
    plan = runner.run_claim({"linear_id": "UNI-H", "id": "c1", **held}, dry_run=False)
    assert runner.started == []
    assert [b["state"] for b in runner.posted] == ["failed"]
    assert (plan["state"], plan["error"]) == ("failed", REFUSED)


def test_a_dry_run_of_a_hands_off_claim_says_refused_and_posts_nothing(monkeypatch, tmp_path):
    runner = _watched_runner(monkeypatch, tmp_path)
    plan = runner.run_claim({"linear_id": "UNI-H", "lane": "plan", "repo": CCW}, dry_run=True)
    assert (plan["dry_run"], plan["error"]) == (True, REFUSED)
    assert (runner.started, runner.posted) == ([], [])


def test_an_ordinary_plan_claim_still_reaches_the_plan_lane(monkeypatch, tmp_path):
    runner = _watched_runner(monkeypatch, tmp_path)
    seen: list[str] = []
    monkeypatch.setattr(runner.plan_lane, "run_plan_claim",
                        lambda claim, _rt: seen.append(claim["linear_id"]) or {"state": "done"})
    assert runner.run_claim({"linear_id": "UNI-O", "lane": "plan", "repo": CONTROL}, dry_run=False)
    assert seen == ["UNI-O"]


@pytest.mark.parametrize("spelling", ["CleanExpo/CCW%2DCRM", "CleanExpo/CCW-CRM/.git"])
def test_runner_refuses_a_disguised_claim_slug_or_stored_origin(monkeypatch, tmp_path, spelling):
    runner = _runner(monkeypatch, tmp_path)
    ordinary = _clone(tmp_path / "x" / "ordinary", CONTROL)
    renamed = _clone(tmp_path / "x" / "renamed", spelling)
    for claim in ({"repo_dir": str(ordinary), "repo": spelling}, {"repo_dir": str(renamed)}):
        assert not (runner._repo_dir_for(claim) / ".git").exists()
    assert runner._repo_dir_for({"repo_dir": str(ordinary), "repo": CONTROL}) == ordinary.resolve()


@pytest.mark.skipif(not hasattr(os, "killpg"), reason="POSIX process groups")
@pytest.mark.parametrize("slug,settled", [(CONTROL, True), (CCW, False)])
def test_recovery_leaves_a_dead_run_on_a_hands_off_clone_untouched(tmp_path, slug, settled):
    """A run started before this rule left a journal. Recovery would commit in that clone."""
    repo, run_id = make_repo(tmp_path), "0a1b2c3d"
    # RA-8885: only a folder named as the runner names a run folder is ever removed.
    worktree = tmp_path / claim_lifecycle.worktree_path("UNI-J", run_id).name
    git(repo, "worktree", "add", "-q", "-b", "mesh/testnode/uni-j", str(worktree))
    git(repo, "remote", "set-url", "origin", f"https://github.com/{slug}.git")
    (worktree / "wip.txt").write_text("half\n")
    gone = dead_pid()
    journal = tmp_path / "mesh-runs" / f"{run_id}.json"
    journal.parent.mkdir()
    journal.write_text(json.dumps({
        "run_id": run_id, "linear_id": "UNI-J", "claim_id": "c1", "branch": "mesh/testnode/uni-j",
        "repo_dir": str(repo), "worktree": str(worktree), "host": HOST,
        "owner_pid": gone, "agent_pid": gone, "agent_pgid": gone}))
    tip, posted = git(repo, "rev-parse", "mesh/testnode/uni-j"), []
    run_journal.reconcile(tmp_path, HOST, lambda _m, _p, body=None: posted.append(body) or {}, pause=0)
    assert (not worktree.exists(), not journal.exists(), len(posted) == 1) == (settled,) * 3
    assert (git(repo, "rev-parse", "mesh/testnode/uni-j") != tip) is settled


def test_one_owner_drives_the_mesh_runner_guard(tmp_path):
    """A copy of the two files: no owner file, no guard; a name added to the owner reaches it."""
    (tmp_path / "mesh").mkdir()
    shutil.copy(REPO_ROOT / "mesh/repo_guard.py", tmp_path / "mesh/repo_guard.py")
    spec = importlib.util.spec_from_file_location("copied_repo_guard", tmp_path / "mesh/repo_guard.py")
    with pytest.raises(FileNotFoundError):  # the runner cannot import without the rule
        spec.loader.exec_module(importlib.util.module_from_spec(spec))
    owner = tmp_path / "app/server/hands_off_repos.py"
    owner.parent.mkdir(parents=True)
    owner.write_text((REPO_ROOT / "app/server/hands_off_repos.py").read_text(encoding="utf-8")
                     + "\nHANDS_OFF_NAMES = HANDS_OFF_NAMES | {'planted-third-repo'}\n", encoding="utf-8")
    copied = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(copied)
    target = _clone(tmp_path / "roots" / "planted-third-repo", "CleanExpo/planted-third-repo")
    got = copied.repo_dir_for("CleanExpo/planted-third-repo", tmp_path / "nowhere", tmp_path / "roots")
    assert got != target.resolve()

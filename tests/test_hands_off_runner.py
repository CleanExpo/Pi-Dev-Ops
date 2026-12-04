"""UNI-3772: the mesh runner never resolves a hands-off checkout.

Companion to ``test_hands_off_repos.py``. Every checkout here is a throwaway one
created under ``tmp_path``; no real clone is read.
"""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "mesh"))

import repo_guard  # noqa: E402

CCW = "CleanExpo/CCW-CRM"
CONTROL = "CleanExpo/RestoreAssist"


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

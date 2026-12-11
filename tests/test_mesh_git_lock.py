"""tests/test_mesh_git_lock.py - the one rule that names a git lock (RA-9095).

The builder (run_alert) and the self-updater both read git's own failure text. These
tests use REAL git, so the message format is git's, not a guess.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "tests"))

from mesh_helpers import load_module as _load  # noqa: E402

gl = _load("mesh_git_lock_under_test", "mesh/git_lock.py")
alert = _load("mesh_run_alert_lock_under_test", "mesh/run_alert.py")


def _locked_repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "r"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / ".git" / "index.lock").write_text("")
    done = subprocess.run(["git", "-C", str(repo), "add", "-A"], capture_output=True, text=True)
    assert done.returncode != 0  # the planted lock really stops git
    return repo, done.stderr


def test_git_names_its_own_lock_and_the_rule_reads_it(tmp_path):
    repo, stderr = _locked_repo(tmp_path)
    assert Path(gl.named_in(stderr)).name == "index.lock"
    described = gl.describe(stderr, now=lambda: (repo / ".git" / "index.lock").stat().st_mtime + 90)
    assert "index.lock" in described and "age 90s" in described


def test_no_lock_in_the_message_is_no_lock():
    assert gl.named_in("fatal: reference is not a tree: abc") == ""
    assert gl.describe("") == ""
    assert gl.describe(None) == ""


def test_a_lock_already_gone_says_so(tmp_path):
    repo, stderr = _locked_repo(tmp_path)
    (repo / ".git" / "index.lock").unlink()
    assert "gone now" in gl.describe(stderr)


def test_the_builder_alert_uses_the_same_rule(tmp_path):
    _, stderr = _locked_repo(tmp_path)
    assert alert.code_for({"wip_error": stderr}) == "stale_index_lock"
    assert alert.code_for({"wip_error": "files missing"}) == "files_missing"

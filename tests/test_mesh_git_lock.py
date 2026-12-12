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


def test_any_lock_git_names_is_the_lock_code_not_only_index_lock(tmp_path):
    """Codex round 2: every fixture used index.lock, so deleting the shared rule left the
    old substring rule passing them. HEAD.lock is caught by named_in alone."""
    repo = tmp_path / "h"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / ".git" / "HEAD.lock").write_text("")
    done = subprocess.run(["git", "-C", str(repo), "symbolic-ref", "HEAD", "refs/heads/x"],
                          capture_output=True, text=True)
    assert done.returncode != 0 and Path(gl.named_in(done.stderr)).name == "HEAD.lock", done.stderr
    assert alert.code_for({"wip_error": "stage failed: " + gl.clip(done.stderr)}) == "stale_index_lock"


def test_the_builder_alert_uses_the_same_rule(tmp_path):
    _, stderr = _locked_repo(tmp_path)
    assert alert.code_for({"wip_error": stderr}) == "stale_index_lock"
    assert alert.code_for({"wip_error": "files missing"}) == "files_missing"


def test_a_long_path_keeps_its_lock_through_the_builder_cut(tmp_path):
    """The builder keeps 200 characters of git's stderr. On a long temp path that cut fell
    inside "index.lock", so the alert said work_not_kept (failed on main on the MacBook)."""
    repo, real = _locked_repo(tmp_path)  # git's real message, on a path Windows can create
    short = gl.named_in(real)
    long_path = "/private/var/folders/r_/" + "a-long-folder-name/" * 10 + ".git/index.lock"
    stderr = real.replace(short, long_path)  # the MacBook's path length, git's own wording
    assert stderr != real
    assert "index.lock" not in stderr.strip()[:200]  # the cut really loses it
    kept = gl.clip(stderr)
    assert Path(gl.named_in(kept)).name == "index.lock"
    assert alert.code_for({"wip_error": "stage failed: " + kept}) == "stale_index_lock"


def test_a_short_message_is_cut_as_before():
    assert gl.clip("x" * 500) == "x" * 200
    assert gl.clip("  fatal: no  ") == "fatal: no"


def test_a_path_inside_the_cut_whose_closing_quote_falls_past_it_keeps_its_lock():
    """RA-9095 follow-up: clip() kept the cut whenever the path text sat inside the first 200
    characters, but named_in() needs the closing quote too. A path ending at character 200 was
    cut before its quote, so the lock was lost and the alert said work_not_kept (199 is the control)."""
    head = "fatal: Unable to create '"
    tail = "/.git/index.lock"
    for end in (199, 200):  # 199: quote inside the cut; 200: quote just past it
        path = "/r/" + "d" * (end - len(head) - len("/r/") - len(tail)) + tail
        stderr = head + path + "': File exists.\n\nAnother git process seems to be running."
        assert stderr.index(path) + len(path) == end and path in stderr[:200]
        kept = gl.clip(stderr)
        assert gl.named_in(kept) == path, (end, kept)
        assert alert.code_for({"wip_error": "stage failed: " + kept}) == "stale_index_lock"

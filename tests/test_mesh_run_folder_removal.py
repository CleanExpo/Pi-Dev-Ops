# ruff: noqa: F811
"""tests/test_mesh_run_folder_removal.py — what removing a run folder may and may not touch (RA-8885).

The folder is moved aside before anything in it is deleted, so these pin what that must
still honour: git forgets the worktree, nothing outside the folder is followed, and
anything that is not plainly a mesh run's linked worktree is left where it is.
"""
from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "tests"))

from test_mesh_kill9_recovery import git  # noqa: E402
from test_mesh_run_journal import orphan  # noqa: E402
from test_mesh_run_journal import runner  # noqa: E402,F401 — the shared fixture; F811 above is pytest injecting it

pytestmark = pytest.mark.skipif(not hasattr(os, "killpg"), reason="POSIX process groups")


def remove(runner, path) -> bool:
    return runner.claim_lifecycle.remove_worktree(runner.repo, path)


def test_a_removed_worktree_is_gone_from_disk_and_from_git(runner, tmp_path):
    _entry, wt, _path = orphan(runner, tmp_path)
    assert remove(runner, wt) is True
    assert list((tmp_path / "wts").iterdir()) == []
    assert str(wt) not in git(runner.repo, "worktree", "list", "--porcelain")


def test_a_link_inside_the_folder_is_removed_and_never_followed(runner, tmp_path):
    """A run folder can link to another checkout's `node_modules`."""
    outside = tmp_path / "shared"
    outside.mkdir()
    (outside / "keep.js").write_text("x")
    _entry, wt, _path = orphan(runner, tmp_path)
    (wt / "node_modules").symlink_to(outside, target_is_directory=True)
    assert remove(runner, wt) is True
    assert (outside / "keep.js").read_text() == "x"


def test_a_read_only_directory_inside_the_folder_still_goes(runner, tmp_path):
    _entry, wt, _path = orphan(runner, tmp_path)
    (wt / "cache").mkdir()
    (wt / "cache" / "x").write_text("x")
    (wt / "cache").chmod(0o500)
    assert remove(runner, wt) is True and list((tmp_path / "wts").iterdir()) == []


def test_a_directory_its_owner_cannot_open_is_left_and_its_mode_untouched(runner, tmp_path):
    """Opening it would need a mode change by name, which follows a swapped-in link on Linux.
    The removal stops instead, and the held run is raised for a person."""
    _entry, wt, _path = orphan(runner, tmp_path)
    (wt / "sealed").mkdir()
    (wt / "sealed" / "x").write_text("x")
    (wt / "sealed").chmod(0o000)
    try:
        assert remove(runner, wt) is False
        [sealed] = (tmp_path / "wts").glob("*/sealed")
        assert stat.S_IMODE(sealed.lstat().st_mode) == 0
    finally:
        for left in (tmp_path / "wts").glob("*/sealed"):  # a failed run must stay deletable
            left.chmod(0o700)
    assert remove(runner, wt) is True and list((tmp_path / "wts").iterdir()) == []


def test_a_git_that_will_not_forget_the_worktree_deletes_nothing(runner, monkeypatch, tmp_path):
    _entry, wt, _path = orphan(runner, tmp_path)
    real = subprocess.run
    with monkeypatch.context() as patch:
        patch.setattr(subprocess, "run", lambda args, *a, **k: subprocess.CompletedProcess(args, 1)
                      if list(args[3:5]) == ["worktree", "remove"] else real(args, *a, **k))
        assert remove(runner, wt) is False
    assert [p.read_text() for p in (tmp_path / "wts").glob("*/wip.txt")] == ["unsaved\n"]
    assert remove(runner, wt) is True and list((tmp_path / "wts").iterdir()) == []


def test_a_locked_worktree_stays_where_it_is(runner, tmp_path):
    _entry, wt, _path = orphan(runner, tmp_path)
    git(runner.repo, "worktree", "lock", str(wt))
    assert remove(runner, wt) is False and (wt / "wip.txt").exists()


def test_the_main_checkout_is_never_removed(runner, tmp_path):
    clone = tmp_path / "wts" / "mesh-UNI-R-abcd1234"
    git(tmp_path, "clone", "-q", str(runner.repo), str(clone))
    assert runner.claim_lifecycle.remove_worktree(clone, clone) is False and (clone / "README").exists()


def test_a_link_where_the_folder_should_be_is_left_alone(runner, tmp_path):
    _entry, wt, _path = orphan(runner, tmp_path)
    moved = tmp_path / "elsewhere"
    wt.rename(moved)
    wt.symlink_to(moved, target_is_directory=True)
    assert remove(runner, wt) is False and (moved / "wip.txt").exists()


def test_a_folder_not_named_like_a_mesh_run_is_never_deleted(runner, tmp_path):
    other = tmp_path / "wts" / "keep-me"
    git(runner.repo, "worktree", "add", "-q", "-b", "other", str(other))
    (other / "notes.txt").write_text("mine")
    runner.claim_lifecycle.remove_worktree(tmp_path / "not-a-repo", other)
    assert (other / "notes.txt").read_text() == "mine"

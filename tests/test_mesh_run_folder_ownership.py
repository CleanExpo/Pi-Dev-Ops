# ruff: noqa: F811
"""tests/test_mesh_run_folder_ownership.py — only a folder proven to be this run's is deleted (RA-8885).

Review of e016f850: a `.git` text file naming a worktree that does not exist, or any folder
sitting at `<run>.deleting`, was taken as permission to empty it, and a directory swapped
for a link while it was being emptied took the removal outside the folder.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "tests"))
sys.path.insert(0, str(REPO_ROOT / "mesh"))

from test_mesh_kill9_recovery import git  # noqa: E402
from test_mesh_run_journal import orphan  # noqa: E402
from test_mesh_run_journal import runner  # noqa: E402,F401 — the shared fixture; F811 above is pytest injecting it

pytestmark = pytest.mark.skipif(not hasattr(os, "killpg"), reason="POSIX process groups")


def remove(runner, path) -> bool:
    return runner.claim_lifecycle.remove_worktree(runner.repo, path)


def stranger(folder: Path, gitfile: str = "") -> Path:
    """Somebody's data in a folder that only looks like a run folder."""
    folder.mkdir(parents=True)
    (folder / "mine.txt").write_text("mine")
    if gitfile:
        (folder / ".git").write_text(f"gitdir: {gitfile}\n")
    return folder


def run_path(tmp_path: Path) -> Path:
    (tmp_path / "wts").mkdir(exist_ok=True)
    return tmp_path / "wts" / "mesh-UNI-F-abcd1234"


def kept(folder: Path) -> bool:
    return (folder / "mine.txt").read_text() == "mine"


def test_a_folder_with_a_made_up_git_file_is_never_deleted(runner, tmp_path):
    fake = stranger(run_path(tmp_path), str(tmp_path / "other" / ".git" / "worktrees" / "x"))
    assert remove(runner, fake) is False and kept(fake)


@pytest.mark.parametrize("suffix", ["removing", "deleting"])
def test_a_folder_under_a_removal_name_without_proof_is_never_deleted(runner, tmp_path, suffix):
    run = run_path(tmp_path)
    beside = stranger(run.with_name(f"{run.name}.{suffix}"),
                      str(tmp_path / "other" / ".git" / "worktrees" / "x"))
    assert remove(runner, run) is False and kept(beside)


def test_another_repositorys_worktree_is_left_where_it_is(runner, tmp_path):
    other = tmp_path / "other-repo"
    git(tmp_path, "clone", "-q", str(runner.repo), str(other))
    run = run_path(tmp_path)
    git(other, "worktree", "add", "-q", "-b", "theirs", str(run))
    (run / "mine.txt").write_text("mine")
    assert remove(runner, run) is False and kept(run)


def test_this_repositorys_own_worktree_without_a_mesh_run_name_is_left(runner, tmp_path):
    other = run_path(tmp_path).with_name("keep-me")
    git(runner.repo, "worktree", "add", "-q", "-b", "keep-me", str(other))
    (other / "mine.txt").write_text("mine")
    assert remove(runner, other) is False and kept(other)


def test_a_worktree_whose_git_file_became_a_link_is_never_deleted_in_place(runner, tmp_path):
    _entry, wt, _path = orphan(runner, tmp_path)
    (wt / ".git").rename(tmp_path / "gitfile")
    (wt / ".git").symlink_to(tmp_path / "gitfile")
    assert remove(runner, wt) is False and (wt / "wip.txt").exists()


def test_a_worktree_that_lost_its_git_file_is_never_deleted_in_place(runner, tmp_path):
    _entry, wt, _path = orphan(runner, tmp_path)
    (wt / ".git").unlink()
    assert remove(runner, wt) is False and (wt / "wip.txt").exists()


def test_a_git_file_copied_from_another_worktree_deletes_nothing(runner, tmp_path):
    _entry, wt, _path = orphan(runner, tmp_path)
    copy = stranger(wt.with_name("mesh-UNI-F-abcd1234"))
    shutil.copy(wt / ".git", copy / ".git")
    assert remove(runner, copy) is False and kept(copy)
    assert (wt / "wip.txt").exists() and str(wt) in git(runner.repo, "worktree", "list", "--porcelain")


def test_a_folder_swapped_in_under_the_removal_name_is_not_deleted(runner, monkeypatch, tmp_path):
    _entry, wt, _path = orphan(runner, tmp_path)
    run_folder = runner.claim_lifecycle.run_folder
    with monkeypatch.context() as patch:
        patch.setattr(run_folder, "REMOVE_BUDGET_S", 0)  # one entry: the removal is left half done
        assert remove(runner, wt) is False
    doomed = wt.with_name(f"{wt.name}.deleting")
    doomed.rename(tmp_path / "the-run")
    stranger(doomed)
    assert remove(runner, wt) is False and kept(doomed)


def test_a_removal_that_cannot_record_its_proof_moves_nothing(runner, tmp_path):
    _entry, wt, _path = orphan(runner, tmp_path)
    (runner.repo / ".git" / "mesh-removals").write_text("a file where the folder should be")
    assert remove(runner, wt) is False and (wt / "wip.txt").exists()
    (runner.repo / ".git" / "mesh-removals").unlink()
    assert remove(runner, wt) is True and not wt.exists()


def test_a_finished_removal_leaves_no_proof_behind(runner, tmp_path):
    _entry, wt, _path = orphan(runner, tmp_path)
    assert remove(runner, wt) is True
    assert list((runner.repo / ".git").glob("mesh-removals/*")) == []


def swap_after_look(monkeypatch, outside: Path) -> list:
    """Replace the directory `inside` with a link to `outside` just after it was last looked at,
    while the run's folder is being emptied."""
    done: list = []

    def hooked(real):
        def look(path, *args, **kwargs):
            info = real(path, *args, **kwargs)
            emptying = kwargs.get("dir_fd") is not None or ".deleting" in str(path)
            if not done and emptying and os.path.basename(str(path)) == "inside":
                done.append(path)
                [doomed] = outside.parent.glob("wts/*.deleting")
                os.rename(doomed / "inside", outside.parent / "was-inside")
                os.symlink(outside, doomed / "inside")
            return info
        return look

    monkeypatch.setattr(os, "stat", hooked(os.stat))
    monkeypatch.setattr(os, "lstat", hooked(os.lstat))
    return done


def test_a_directory_swapped_for_a_link_while_emptying_is_not_entered(runner, monkeypatch, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "victim").write_text("x")
    _entry, wt, _path = orphan(runner, tmp_path)
    (wt / "inside").mkdir()
    (wt / "inside" / "x").write_text("x")
    with monkeypatch.context() as patch:
        swapped = swap_after_look(patch, outside)
        remove(runner, wt)
    assert swapped, "the swap must have happened for this to prove anything"
    assert (outside / "victim").read_text() == "x"

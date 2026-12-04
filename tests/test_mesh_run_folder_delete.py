"""tests/test_mesh_run_folder_delete.py — the deletion walk itself, on any platform (RA-8885).

The walk by path is what Windows uses. These need no process groups, so they run there
too, with a real junction; elsewhere the same walk is given a symlink.
"""
from __future__ import annotations

import importlib
import os
import stat
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "mesh"))


@pytest.fixture
def run_delete():
    return importlib.import_module("run_delete")


def link(source: Path, target: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(source))
    else:
        source.symlink_to(target, target_is_directory=True)


def tree_with_a_link(tmp_path: Path) -> tuple:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("x")
    tree = tmp_path / "mesh-UNI-D-abcd1234.deleting"
    (tree / "sub").mkdir(parents=True)
    (tree / "sub" / "read-only").write_text("x")
    (tree / "sub" / "read-only").chmod(stat.S_IREAD)
    link(tree / "sub" / "link", outside)
    return tree, outside


def test_the_walk_by_path_removes_a_link_and_never_enters_it(run_delete, tmp_path):
    tree, outside = tree_with_a_link(tmp_path)
    run_delete._empty_path(str(tree), time.monotonic() + 60, os.lstat(tree).st_ino)
    assert not os.path.lexists(tree) and (outside / "keep").read_text() == "x"


def test_the_walk_by_path_never_enters_a_directory_that_counts_as_a_link(run_delete, monkeypatch, tmp_path):
    """A junction looks like a directory; only `is_link` keeps the walk out of it."""
    junction = tmp_path / "tree" / "junction"
    junction.mkdir(parents=True)
    (junction / "keep").write_text("x")
    marked = os.lstat(junction).st_ino
    real = run_delete.is_link
    monkeypatch.setattr(run_delete, "is_link", lambda info: info.st_ino == marked or real(info))
    with pytest.raises(OSError):  # it is only ever removed itself, and this one is not empty
        run_delete._empty_path(str(tmp_path / "tree"), time.monotonic() + 60)
    assert (junction / "keep").read_text() == "x"


@pytest.mark.skipif(os.name == "nt", reason="on Windows the walk holds the directory: test_mesh_run_folder_pin.py")
def test_the_walk_by_path_does_not_remove_a_directory_swapped_in_under_a_name(run_delete, monkeypatch, tmp_path):
    inner = tmp_path / "tree" / "inner"
    inner.mkdir(parents=True)
    (inner / "one").write_text("x")
    real = os.unlink

    def unlink_then_swap(path, *args, **kwargs):
        real(path, *args, **kwargs)
        os.rename(inner, tmp_path / "was-inner")
        os.mkdir(inner)

    monkeypatch.setattr(os, "unlink", unlink_then_swap)
    with pytest.raises(OSError):
        run_delete._empty_path(str(tmp_path / "tree"), time.monotonic() + 60)
    assert inner.is_dir()


@pytest.mark.skipif(os.name == "nt", reason="on Windows the walk holds the folder: test_mesh_run_folder_pin.py")
def test_a_folder_that_vanishes_during_the_walk_by_path_is_marked_lost(run_delete, monkeypatch, tmp_path):
    tree, mark = tmp_path / "tree.deleting", tmp_path / "tree.lost"
    (tree / "inner").mkdir(parents=True)
    (tree / "inner" / "one").write_text("x")
    identity = os.lstat(tree).st_ino
    real = os.unlink

    def unlink_then_move(path, *args, **kwargs):
        real(path, *args, **kwargs)
        os.rename(tree, tmp_path / "away")

    monkeypatch.setattr(os, "unlink", unlink_then_move)
    assert run_delete._arm(mark)
    with pytest.raises(OSError):
        run_delete._walk_by_path(str(tree), identity, time.monotonic() + 60, mark)
    assert mark.exists()


@pytest.mark.parametrize("budget", [60.0, 0.0])
def test_the_walk_by_path_takes_the_mark_off_a_folder_it_can_account_for(run_delete, tmp_path, budget):
    """Emptied, or cut off by its time budget with the folder still in place."""
    tree, mark = tmp_path / "tree.deleting", tmp_path / "tree.lost"
    (tree / "inner").mkdir(parents=True)
    (tree / "inner" / "one").write_text("x")
    identity = os.lstat(tree).st_ino
    assert run_delete._arm(mark)
    try:
        run_delete._walk_by_path(str(tree), identity, time.monotonic() + budget, mark)
    except run_delete._OutOfTime:
        assert budget == 0.0 and tree.is_dir()
    assert not mark.exists()


def test_the_walk_by_path_does_not_run_out_of_time_after_the_folder_itself_is_gone(run_delete, tmp_path):
    tree, mark = tmp_path / "tree.deleting", tmp_path / "tree.lost"
    tree.mkdir()
    assert run_delete._arm(mark)
    run_delete._walk_by_path(str(tree), os.lstat(tree).st_ino, time.monotonic() - 1, mark)
    assert not tree.exists() and not mark.exists()


@pytest.mark.skipif(os.name == "nt", reason="a file symlink needs a privilege on Windows")
def test_the_lost_mark_is_never_written_through_a_link(run_delete, tmp_path):
    mark = tmp_path / "tree.lost"
    mark.symlink_to(tmp_path / "somewhere-else")
    assert run_delete._arm(mark) is False
    assert not (tmp_path / "somewhere-else").exists() and mark.is_symlink()


def test_a_windows_junction_counts_as_a_link(run_delete):
    junction = types.SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
    folder = types.SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x10)
    assert run_delete.is_link(junction) and not run_delete.is_link(folder)


def test_nothing_is_deleted_without_a_record_of_the_folder(run_delete, tmp_path):
    tree, outside = tree_with_a_link(tmp_path)
    assert run_delete.delete(tree, tmp_path / "no-record", 60, tmp_path / "mark") is False
    assert (tree / "sub" / "read-only").exists() and (outside / "keep").exists()


def test_a_recorded_folder_is_deleted_and_its_link_target_kept(run_delete, tmp_path):
    tree, outside = tree_with_a_link(tmp_path)
    proof = tmp_path / "proofs" / tree.name
    assert run_delete.record(proof, tree)
    assert run_delete.delete(tree, proof, 60, tmp_path / "mark") is True
    assert not os.path.lexists(tree) and (outside / "keep").read_text() == "x"
    assert not os.path.lexists(tmp_path / "mark")


def git(where: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(where), "-c", "user.name=t", "-c", "user.email=t@example.test", *args],
                          capture_output=True, text=True, check=True, timeout=60)
    return done.stdout


def test_a_real_worktree_is_removed_whole_on_this_platform(tmp_path):
    """The whole removal against real git: ownership, record, rename, forget, empty."""
    lifecycle = importlib.import_module("claim_lifecycle")
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "README").write_text("x")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "one")
    run = tmp_path / "wts" / "mesh-UNI-D-abcd1234"
    git(repo, "worktree", "add", "-q", "-b", "run", str(run))
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("x")
    link(run / "shared", outside)
    assert lifecycle.remove_worktree(repo, run) is True
    assert list((tmp_path / "wts").iterdir()) == [] and (outside / "keep").exists()
    assert "mesh-UNI-D" not in git(repo, "worktree", "list", "--porcelain")
    assert list((repo / ".git").glob("mesh-removals/*")) == []

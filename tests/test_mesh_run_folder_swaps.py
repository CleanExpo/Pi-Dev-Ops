"""tests/test_mesh_run_folder_swaps.py — the folder changing under the removal (RA-8885).

Review of 9c6f61b3: the emptied folder was removed by name without asking whether the
name still was that folder, and a free name was then read as "the run's folder is gone".
A held directory handle can tell: an entry can still be made in a folder that merely
moved, and not in one that was removed.
"""
# ruff: noqa: F811
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "tests"))

from test_mesh_run_journal import orphan  # noqa: E402
from test_mesh_run_journal import runner  # noqa: E402,F401 — the shared fixture; F811 above is pytest injecting it

pytestmark = pytest.mark.skipif(not hasattr(os, "killpg"), reason="POSIX process groups")


def remove(runner, path) -> bool:
    return runner.claim_lifecycle.remove_worktree(runner.repo, path)


def names(wt: Path, tmp_path: Path) -> tuple:
    return wt.with_name(f"{wt.name}.deleting"), tmp_path / "escaped"


def once(patch, call: str, wanted, action) -> list:
    """Run `action` once, immediately before the first `os.<call>` that `wanted` picks."""
    done: list = []
    real = getattr(os, call)

    def hooked(path, *args, **kwargs):
        if not done and wanted(str(path), kwargs):
            done.append(path)
            action()
        return real(path, *args, **kwargs)

    patch.setattr(os, call, hooked)
    return done


def final_removal(path: str, kwargs: dict) -> bool:
    return path.endswith(".deleting")


def while_emptying(path: str, kwargs: dict) -> bool:
    return kwargs.get("dir_fd") is not None


def mark(wt: Path) -> Path:
    return wt.with_name(f"{wt.name}.lost")


def swap(doomed: Path, escaped: Path, contents: str = "") -> None:
    os.rename(doomed, escaped)
    os.mkdir(doomed)
    if contents:
        (doomed / "theirs").write_text(contents)


def test_a_swap_at_the_final_removal_holds_the_run_until_a_person_looks(runner, monkeypatch, tmp_path):
    _entry, wt, _path = orphan(runner, tmp_path)
    doomed, escaped = names(wt, tmp_path)
    with monkeypatch.context() as patch:
        done = once(patch, "rmdir", final_removal, lambda: swap(doomed, escaped))
        assert remove(runner, wt) is False
    assert done and escaped.is_dir()
    assert remove(runner, wt) is False, "a free name is not proof that the run's folder went"
    mark(wt).unlink()
    assert remove(runner, wt) is True


def test_a_folder_with_contents_put_there_at_the_final_removal_survives(runner, monkeypatch, tmp_path):
    _entry, wt, _path = orphan(runner, tmp_path)
    doomed, escaped = names(wt, tmp_path)
    with monkeypatch.context() as patch:
        done = once(patch, "rmdir", final_removal, lambda: swap(doomed, escaped, "keep"))
        assert remove(runner, wt) is False
    assert done and (doomed / "theirs").read_text() == "keep"
    assert remove(runner, wt) is False and (doomed / "theirs").exists()


def test_an_empty_folder_swapped_in_while_emptying_is_not_removed(runner, monkeypatch, tmp_path):
    _entry, wt, _path = orphan(runner, tmp_path)
    doomed, escaped = names(wt, tmp_path)
    with monkeypatch.context() as patch:
        done = once(patch, "unlink", while_emptying, lambda: swap(doomed, escaped))
        assert remove(runner, wt) is False
    assert done and doomed.is_dir()


def test_a_folder_moved_away_while_emptying_holds_the_run(runner, monkeypatch, tmp_path):
    _entry, wt, _path = orphan(runner, tmp_path)
    doomed, escaped = names(wt, tmp_path)
    with monkeypatch.context() as patch:
        done = once(patch, "unlink", while_emptying, lambda: os.rename(doomed, escaped))
        assert remove(runner, wt) is False
    assert done and escaped.is_dir() and mark(wt).exists()
    assert list(escaped.iterdir()) == [], "the probe leaves nothing behind"
    assert remove(runner, wt) is False


def test_a_removal_that_merely_runs_out_of_time_leaves_no_mark(runner, monkeypatch, tmp_path):
    _entry, wt, _path = orphan(runner, tmp_path)
    for number in range(3):
        (wt / f"file-{number}").write_text("x")
    with monkeypatch.context() as patch:
        patch.setattr(runner.claim_lifecycle.run_folder, "REMOVE_BUDGET_S", 0.0)
        assert remove(runner, wt) is False
    assert not mark(wt).exists()
    assert remove(runner, wt) is True


@pytest.mark.parametrize("suffix", ["", ".removing"])
def test_a_folder_swapped_in_at_a_rename_is_moved_but_never_emptied(runner, monkeypatch, tmp_path, suffix):
    """The look and the rename are two steps; what arrives in between is left whole."""
    _entry, wt, _path = orphan(runner, tmp_path)
    source, escaped = wt.with_name(wt.name + suffix), tmp_path / "escaped"
    with monkeypatch.context() as patch:
        done = once(patch, "rename", lambda path, _kwargs: path == str(source),
                    lambda: swap(source, escaped, "keep"))
        assert remove(runner, wt) is False
    assert done and escaped.is_dir()
    assert remove(runner, wt) is False
    assert [found.read_text() for found in wt.parent.glob(f"{wt.name}*/theirs")] == ["keep"]


def test_a_stop_between_the_last_removal_and_the_record_still_settles(runner, tmp_path):
    _entry, wt, _path = orphan(runner, tmp_path)
    assert remove(runner, wt) is True
    proof = runner.repo / ".git" / "mesh-removals" / wt.name
    proof.parent.mkdir(exist_ok=True)
    proof.write_text("12345")
    assert remove(runner, wt) is True and not proof.exists()

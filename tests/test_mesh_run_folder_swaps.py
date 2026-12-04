"""tests/test_mesh_run_folder_swaps.py — the folder changing under the removal (RA-8885).

Review of 9c6f61b3: the emptied folder was removed by name without asking whether the
name still was that folder, and a free name was then read as "the run's folder is gone".
A held directory handle can tell: an entry can still be made in a folder that merely
moved, and not in one that was removed.
"""
# ruff: noqa: F811
from __future__ import annotations

import errno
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


def refuse_creating(patch, wanted: Path, full: list) -> None:
    """While `full` holds anything, the disk will not create `wanted`."""
    real = os.open

    def hooked(path, flags, *args, **kwargs):
        if full and str(path) == str(wanted) and flags & os.O_CREAT:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(path, flags, *args, **kwargs)

    patch.setattr(os, "open", hooked)


def stop_part_way(runner, monkeypatch, wt: Path) -> None:
    """Leave `wt` half emptied under its removal name, as a spent time budget does."""
    for number in range(3):
        (wt / f"file-{number}").write_text("x")
    with monkeypatch.context() as patch:
        patch.setattr(runner.claim_lifecycle.run_folder, "REMOVE_BUDGET_S", 0.0)
        assert remove(runner, wt) is False


def test_a_move_the_disk_will_not_let_us_note_afterwards_still_holds_the_run(runner, monkeypatch, tmp_path):
    """The disk fills as the folder goes: whatever holds the run has to be there already."""
    _entry, wt, _path = orphan(runner, tmp_path)
    doomed, escaped = names(wt, tmp_path)
    with monkeypatch.context() as patch:
        full: list = []
        refuse_creating(patch, mark(wt), full)
        done = once(patch, "unlink", while_emptying, lambda: (os.rename(doomed, escaped), full.append(True)))
        assert remove(runner, wt) is False
    assert done and escaped.is_dir() and mark(wt).exists()
    assert remove(runner, wt) is False


def test_nothing_is_emptied_until_the_run_has_been_marked(runner, monkeypatch, tmp_path, capsys):
    _entry, wt, _path = orphan(runner, tmp_path)
    doomed, _escaped = names(wt, tmp_path)
    (wt / "waits-for-the-mark").write_text("x")
    with monkeypatch.context() as patch:
        refuse_creating(patch, mark(wt), [True])
        assert remove(runner, wt) is False
    assert (doomed / "waits-for-the-mark").exists()
    assert "held until" not in capsys.readouterr().err
    assert remove(runner, wt) is True and not mark(wt).exists()


def test_a_folder_moved_just_before_the_walk_opens_it_holds_the_run(runner, monkeypatch, tmp_path):
    _entry, wt, _path = orphan(runner, tmp_path)
    doomed, escaped = names(wt, tmp_path)
    with monkeypatch.context() as patch:
        done = once(patch, "open", lambda path, kwargs: path == doomed.name and "dir_fd" in kwargs,
                    lambda: os.rename(doomed, escaped))
        assert remove(runner, wt) is False
    assert done and escaped.is_dir() and mark(wt).exists()
    assert remove(runner, wt) is False


def test_a_walk_cut_off_with_its_mark_still_on_is_carried_on(runner, monkeypatch, tmp_path):
    """A killed process leaves the mark behind; the folder still proven in place settles it."""
    _entry, wt, _path = orphan(runner, tmp_path)
    doomed, _escaped = names(wt, tmp_path)
    stop_part_way(runner, monkeypatch, wt)
    mark(wt).touch()
    assert doomed.is_dir()
    assert remove(runner, wt) is True and not mark(wt).exists() and not doomed.exists()


def test_a_mark_that_will_not_come_off_keeps_the_run_held(runner, monkeypatch, tmp_path, capsys):
    """Also where a stop between the last removal and the mark leaves a run: with a person."""
    _entry, wt, _path = orphan(runner, tmp_path)
    doomed, _escaped = names(wt, tmp_path)
    real = os.unlink

    def keep_the_mark(path, *args, **kwargs):
        if str(path) == str(mark(wt)):
            raise OSError(errno.EPERM, "not permitted")
        return real(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "unlink", keep_the_mark)
        assert remove(runner, wt) is False
    assert not doomed.exists() and mark(wt).exists()
    assert "held until" in capsys.readouterr().err
    assert remove(runner, wt) is False
    mark(wt).unlink()
    assert remove(runner, wt) is True


@pytest.mark.parametrize("kind", ["link", "directory"])
def test_only_a_plain_file_is_taken_for_the_mark(runner, monkeypatch, tmp_path, kind):
    _entry, wt, _path = orphan(runner, tmp_path)
    doomed, _escaped = names(wt, tmp_path)
    stop_part_way(runner, monkeypatch, wt)
    before = sorted(found.name for found in doomed.iterdir())
    if kind == "link":
        mark(wt).symlink_to(tmp_path / "somewhere-else")
    else:
        mark(wt).mkdir()
    assert remove(runner, wt) is False
    assert sorted(found.name for found in doomed.iterdir()) == before
    assert os.path.lexists(mark(wt)) and not (tmp_path / "somewhere-else").exists()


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

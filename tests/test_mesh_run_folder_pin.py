"""tests/test_mesh_run_folder_pin.py — the walk by path never goes through a swapped-in link (RA-8885).

Windows walks by path. A directory swapped for a junction after the look would be entered,
and the files behind the junction deleted. Windows is where that walk runs in service, so
the tests that need the system to refuse a move run there only.
"""
from __future__ import annotations

import contextlib
import importlib
import os
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "mesh"))
sys.path.insert(0, str(REPO_ROOT / "tests"))

from test_mesh_run_folder_delete import link  # noqa: E402

ONLY_WINDOWS = pytest.mark.skipif(os.name != "nt", reason="only Windows can refuse the move")


@pytest.fixture
def run_delete():
    return importlib.import_module("run_delete")


def tree_beside_theirs(tmp_path: Path) -> tuple:
    """A run folder, and a directory outside it that nothing may delete from."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "one").write_text("theirs")
    tree = tmp_path / "mesh-UNI-D-abcd1234.deleting"
    (tree / "inner").mkdir(parents=True)
    (tree / "inner" / "one").write_text("x")
    return tree, outside


def swap_for_a_link(folder: Path, aside: Path, outside: Path) -> bool:
    """Move `folder` away and put a link to `outside` there; False if the system refuses."""
    try:
        os.rename(folder, aside)
    except OSError:
        return False
    link(folder, outside)
    return True


def test_a_directory_swapped_for_a_link_just_after_the_look_is_never_entered(run_delete, monkeypatch, tmp_path):
    tree, outside = tree_beside_theirs(tmp_path)
    inner = tree / "inner"
    real, swapped = os.lstat, []

    def look_then_swap(path, *args, **kwargs):
        found = real(path, *args, **kwargs)
        if not swapped and str(path) == str(inner):
            swapped.append(True)  # first, as making the link may look at the path itself
            assert swap_for_a_link(inner, tmp_path / "moved-aside", outside)
        return found

    monkeypatch.setattr(os, "lstat", look_then_swap)
    with pytest.raises(OSError):
        run_delete._empty_path(str(tree), time.monotonic() + 60)
    assert swapped and (outside / "one").read_text() == "theirs"


@pytest.mark.parametrize("victim", ["inner", "run folder"])
def test_a_directory_cannot_be_swapped_for_a_junction_while_it_is_listed(run_delete, monkeypatch, tmp_path, victim):
    tree, outside = tree_beside_theirs(tmp_path)
    target = tree / "inner" if victim == "inner" else tree
    real, swapped = os.scandir, []

    def swap_then_list(path="."):
        if not swapped and str(path).endswith("inner"):
            swapped.append(swap_for_a_link(target, tmp_path / "moved-aside", outside))
        return real(path)

    monkeypatch.setattr(os, "scandir", swap_then_list)
    with contextlib.suppress(OSError):
        run_delete._empty_path(str(tree), time.monotonic() + 60)
    assert (outside / "one").read_text() == "theirs"
    refused = os.name == "nt"  # elsewhere the move goes through, and only the check after listing stops it
    assert swapped == [not refused], "Windows refuses the move while the walk holds the directory"


@ONLY_WINDOWS
@pytest.mark.parametrize("victim", ["inner", "run folder"])
def test_nothing_can_be_moved_from_under_the_walk_while_it_deletes(run_delete, monkeypatch, tmp_path, victim):
    tree, outside = tree_beside_theirs(tmp_path)
    target = tree / "inner" if victim == "inner" else tree
    mark = tmp_path / "tree.lost"
    real, swapped = os.unlink, []

    def swap_then_delete(path, *args, **kwargs):
        if not swapped and str(path).endswith("one"):
            swapped.append(swap_for_a_link(target, tmp_path / "moved-aside", outside))
        return real(path, *args, **kwargs)

    assert run_delete._arm(mark)
    monkeypatch.setattr(os, "unlink", swap_then_delete)
    run_delete._walk_by_path(str(tree), os.lstat(tree).st_ino, time.monotonic() + 60, mark)
    assert swapped == [False] and not tree.exists() and not mark.exists()
    assert (outside / "one").read_text() == "theirs"


def test_a_run_folder_gone_between_the_look_and_the_hold_keeps_its_mark(run_delete, monkeypatch, tmp_path):
    tree, _outside = tree_beside_theirs(tmp_path)
    mark = tmp_path / "tree.lost"
    identity = os.lstat(tree).st_ino
    real, gone = os.lstat, []

    def look_then_move(path, *args, **kwargs):
        found = real(path, *args, **kwargs)
        if not gone and str(path) == str(tree):
            gone.append(True)
            os.rename(tree, tmp_path / "away")
        return found

    assert run_delete._arm(mark)
    monkeypatch.setattr(os, "lstat", look_then_move)
    with pytest.raises(OSError):
        run_delete._walk_by_path(str(tree), identity, time.monotonic() + 60, mark)
    assert gone and mark.exists() and (tmp_path / "away" / "inner" / "one").exists()


@ONLY_WINDOWS
def test_a_held_directory_can_still_be_read_and_gives_way_afterwards(tmp_path):
    win_pin = importlib.import_module("win_pin")
    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "one").write_text("x")
    with win_pin.held(str(folder)):
        assert os.listdir(folder) == ["one"]
        with pytest.raises(OSError):
            os.rename(folder, tmp_path / "elsewhere")
        with pytest.raises(OSError):
            os.rename(tmp_path, tmp_path.with_name(f"{tmp_path.name}-moved"))
    os.rename(folder, tmp_path / "elsewhere")


def to_junction_where_it_stands(folder: Path, target: Path) -> None:
    """Turn the EMPTY directory `folder` into a junction, through an attributes-only handle."""
    import ctypes
    import struct
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                       wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateFileW(str(folder), 0x0100, 7, None, 3, 0x02000000 | 0x00200000, None)
    assert handle != ctypes.c_void_p(-1).value, ctypes.get_last_error()
    try:
        full, shown = ("\\??\\" + str(target)).encode("utf-16-le"), str(target).encode("utf-16-le")
        paths = full + b"\0\0" + shown + b"\0\0"
        data = struct.pack("<IHHHHHH", 0xA0000003, 8 + len(paths), 0, 0, len(full), len(full) + 2, len(shown)) + paths
        returned = wintypes.DWORD()
        assert kernel.DeviceIoControl(handle, 0x000900A4, data, len(data), None, 0, ctypes.byref(returned), None)
    finally:
        kernel.CloseHandle(handle)


@ONLY_WINDOWS
def test_a_held_empty_directory_turned_into_a_junction_before_listing_is_not_entered(run_delete, monkeypatch, tmp_path):
    """Holding does not refuse this one; the look after listing has to."""
    tree, outside = tree_beside_theirs(tmp_path)
    (tree / "inner" / "one").unlink()
    real, turned = os.scandir, []

    def turn_then_list(path="."):
        if not turned and str(path).endswith("inner"):
            turned.append(True)
            to_junction_where_it_stands(tree / "inner", outside)
        return real(path)

    monkeypatch.setattr(os, "scandir", turn_then_list)
    with pytest.raises(OSError):
        run_delete._empty_path(str(tree), time.monotonic() + 60)
    assert turned and (outside / "one").read_text() == "theirs"


@ONLY_WINDOWS
def test_holding_a_directory_that_is_not_there_raises(tmp_path):
    win_pin = importlib.import_module("win_pin")
    with pytest.raises(OSError):
        with win_pin.held(str(tmp_path / "nothing")):
            pytest.fail("held a directory that does not exist")

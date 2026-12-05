# ruff: noqa: F811
"""tests/test_mesh_run_folder.py — a partly removed run folder is never committed (RA-8885).

04/12/2026: `git worktree remove --force` on a 1.5 GB run folder was cut off at its 120 s
bound, leaving 1839 tracked files gone. The next settlement ran the keep step again, whose
`git add -A` would commit every missing file as a deletion on top of the saved work. Each
test here drives real git through the runner's own entry points.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "tests"))

from test_mesh_kill9_recovery import git, show  # noqa: E402
from test_mesh_run_journal import agent, journals, orphan, reconcile, run, states  # noqa: E402
from test_mesh_run_journal import runner  # noqa: E402,F401 — the shared fixture; F811 above is pytest injecting it

pytestmark = pytest.mark.skipif(not hasattr(os, "killpg"), reason="POSIX process groups")
FILES = ("src/a.txt", "src/b.txt", "src/c.txt")


def seed(runner) -> None:
    """Tracked files a removal can lose, and an ignored folder like `node_modules`."""
    (runner.repo / "src").mkdir()
    for name in FILES:
        (runner.repo / name).write_text(f"{Path(name).stem}\n")
    (runner.repo / ".gitignore").write_text("node_modules/\n")
    git(runner.repo, "add", "src", ".gitignore")
    git(runner.repo, "commit", "-q", "-m", "seed")


def tick(runner) -> None:
    """The poll loop's own retry: it settles this runner's journals too."""
    rt = types.SimpleNamespace(killed=lambda: False, STATE_FILE=runner.STATE_FILE, HOST=runner.HOST,
                               _api=runner._api, LOG=runner.LOG)
    runner.run_journal.Ticker()(rt, False)


def cut_off(patch, tmp_path, error: BaseException, on_call=lambda: None) -> None:
    """`git worktree remove` deletes a tracked file, wherever the folder now is, then is cut off."""
    real = subprocess.run

    def fake(args, *a, **k):
        if list(args[3:5]) != ["worktree", "remove"]:
            return real(args, *a, **k)
        on_call()
        for victim in (tmp_path / "wts").glob("mesh-*/src/a.txt"):
            victim.unlink()
        raise error

    patch.setattr(subprocess, "run", fake)


def branch_of(runner) -> str:
    return next(b["branch"] for _p, b in runner.calls if b.get("state") == "working")


def leftovers(tmp_path) -> list:
    return sorted(p.name for p in (tmp_path / "wts").iterdir())


# ── cut off mid removal, both callers, every way of being cut off ────────────

def test_a_live_ending_cut_off_mid_removal_never_commits_the_missing_files(runner, monkeypatch, tmp_path):
    """THE FAULT: the retry ran the keep step over a half-deleted folder."""
    seed(runner)
    agent(runner, monkeypatch, tmp_path, "echo x > wip.txt\nexit 1")
    with monkeypatch.context() as patch:
        cut_off(patch, tmp_path, subprocess.TimeoutExpired("git", 120))
        run(runner)
    assert states(runner) == ["working"] and len(journals(runner)) == 1

    tick(runner)

    assert show(runner.repo, branch_of(runner), "src/a.txt") == "a\n"
    assert show(runner.repo, branch_of(runner), "wip.txt") == "x\n"
    assert states(runner) == ["working", "failed"]
    assert journals(runner) == [] and leftovers(tmp_path) == []


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired("git", 120), OSError("io"),
                                   KeyboardInterrupt(), SystemExit(1)], ids=["timeout", "oserror", "sigint", "exit"])
def test_a_settlement_cut_off_mid_removal_never_commits_the_missing_files(runner, monkeypatch, tmp_path, error):
    seed(runner)
    entry, _wt, path = orphan(runner, tmp_path)
    with monkeypatch.context() as patch:
        cut_off(patch, tmp_path, error)
        if isinstance(error, Exception):
            reconcile(runner)
        else:
            with pytest.raises(type(error)):
                reconcile(runner)

    _out, calls = reconcile(runner)

    assert show(runner.repo, entry["branch"], "src/a.txt") == "a\n"
    assert show(runner.repo, entry["branch"], "wip.txt") == "unsaved\n"
    assert [c["state"] for c in calls] == ["released"]
    assert not path.exists() and leftovers(tmp_path) == []


def test_the_journal_says_the_work_was_kept_before_any_removal_starts(runner, monkeypatch, tmp_path):
    """A runner killed with SIGKILL mid removal runs nothing afterwards: the proof must already be on disk."""
    seen: list = []

    def look():
        seen.append(json.loads(journals(runner)[0].read_text()).get("kept"))

    agent(runner, monkeypatch, tmp_path, "echo x > wip.txt\nexit 1")
    with monkeypatch.context() as patch:
        cut_off(patch, tmp_path, OSError("killed"), look)
        run(runner)
    journals(runner)[0].unlink()
    orphan(runner, tmp_path)
    with monkeypatch.context() as patch:
        cut_off(patch, tmp_path, OSError("killed"), look)
        reconcile(runner)

    assert seen == [True, True], "both callers journal `kept` before git is asked to remove anything"


@pytest.mark.parametrize("caller", ["live", "settlement"])
def test_a_kept_marker_that_cannot_be_written_holds_the_removal(runner, monkeypatch, tmp_path, caller):
    removed: list = []
    real = runner.run_journal.write
    monkeypatch.setattr(runner.run_journal, "write",
                        lambda base, run_id, entry: False if entry.get("kept") else real(base, run_id, entry))
    monkeypatch.setattr(runner.claim_lifecycle, "remove_worktree", lambda *a: removed.append(a) or True)
    if caller == "live":
        agent(runner, monkeypatch, tmp_path, "echo x > wip.txt\nexit 1")
        run(runner)
        sent = states(runner)[1:]
    else:
        orphan(runner, tmp_path)
        _out, sent = reconcile(runner)
    assert removed == [] and sent == [] and len(journals(runner)) == 1


def test_a_journal_that_says_kept_is_never_committed_from_again(runner, monkeypatch, tmp_path):
    """The second guard: even a folder still at the run's own path, files since gone, is left."""
    sys.path.insert(0, str(REPO_ROOT / "mesh"))
    import run_folder

    seed(runner)
    entry, wt, _path = orphan(runner, tmp_path, format=run_folder.FORMAT)
    with monkeypatch.context() as patch:
        patch.setattr(runner.claim_lifecycle, "remove_worktree", lambda *a: False)
        reconcile(runner)
    (wt / "src" / "a.txt").unlink()  # whatever removed it, after the work was kept

    reconcile(runner)

    assert show(runner.repo, entry["branch"], "src/a.txt") == "a\n"
    assert show(runner.repo, entry["branch"], "wip.txt") == "unsaved\n"


# ── damage that is already there ─────────────────────────────────────────────

@pytest.mark.parametrize("staged", [False, True], ids=["unstaged", "staged"])
def test_files_an_older_runner_already_lost_are_never_committed(runner, tmp_path, staged):
    """The journal the old runner holds at the moment it updates itself says nothing about `kept`."""
    seed(runner)
    entry, wt, path = orphan(runner, tmp_path)
    (wt / "src" / "a.txt").unlink()
    if staged:
        git(wt, "add", "-A")

    _out, calls = reconcile(runner)

    assert show(runner.repo, entry["branch"], "src/a.txt") == "a\n"
    assert calls == [] and path.exists() and (wt / "wip.txt").exists()


def test_a_half_made_checkout_is_never_committed(runner, monkeypatch, tmp_path):
    """`git worktree add` cut off partway: no agent ran, so the folder holds nothing of anyone's."""
    seed(runner)
    real = runner.claim_lifecycle.add_worktree

    def half(repo, branch, worktree):
        assert real(repo, branch, worktree)
        (worktree / "src" / "a.txt").unlink()
        return False

    monkeypatch.setattr(runner.claim_lifecycle, "add_worktree", half)
    run(runner)

    assert show(runner.repo, branch_of(runner), "src/a.txt") == "a\n"
    assert states(runner) == ["working", "failed"]
    assert journals(runner) == [] and leftovers(tmp_path) == []


def test_an_agent_that_deletes_a_file_still_has_the_deletion_kept(runner, monkeypatch, tmp_path):
    """The control: a deletion the agent made is real work."""
    seed(runner)
    agent(runner, monkeypatch, tmp_path, "rm src/a.txt\nexit 1")
    run(runner)
    assert show(runner.repo, branch_of(runner), "src/a.txt") is None
    assert states(runner) == ["working", "failed"] and journals(runner) == []


# ── a large folder can finish being removed ──────────────────────────────────

def test_a_folder_too_large_for_one_attempt_is_finished_over_several(runner, monkeypatch, tmp_path):
    sys.path.insert(0, str(REPO_ROOT / "mesh"))
    import run_folder

    seed(runner)
    entry, wt, path = orphan(runner, tmp_path)
    (wt / "node_modules").mkdir()
    for n in range(8):
        (wt / "node_modules" / f"{n}.js").write_text("x")
    monkeypatch.setattr(run_folder, "REMOVE_BUDGET_S", 0)  # one file per attempt
    sizes, sent = [], []
    while path.exists() and len(sizes) < 60:
        _out, calls = reconcile(runner)
        sent += calls
        sizes.append(sum(1 for p in (tmp_path / "wts").rglob("*") if p.is_file()))

    assert len(sizes) > 8 and sizes == sorted(sizes, reverse=True) and sizes[-1] == 0, sizes
    assert [c["state"] for c in sent] == ["released"] and leftovers(tmp_path) == []
    assert all(show(runner.repo, entry["branch"], name) is not None for name in FILES)

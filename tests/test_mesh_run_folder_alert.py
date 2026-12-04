# ruff: noqa: F811
"""tests/test_mesh_run_folder_alert.py — a run that cannot settle raises exactly one alert (RA-8885).

Five runs sat held on the Mini and the PC with the only trace a repeating runner log line.
The runner now asks the server for one ticket per held run, and remembers on disk that it
was told. Only the network is faked.
"""
from __future__ import annotations

import importlib
import json
import os
import shutil
import sys
import time
import types
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "tests"))
sys.path.insert(0, str(REPO_ROOT / "mesh"))

from test_mesh_kill9_recovery import HOST, git  # noqa: E402
from test_mesh_run_journal import orphan  # noqa: E402
from test_mesh_run_journal import runner  # noqa: E402,F401 — the shared fixture; F811 above is pytest injecting it

pytestmark = pytest.mark.skipif(not hasattr(os, "killpg"), reason="POSIX process groups")
HELD = "/api/mesh/run/held"
FIELDS = {"host", "run_id", "linear_id", "code", "held_s"}


class Server:
    """The mesh API: records what the runner posts, and answers as told."""

    def __init__(self, **replies):
        self.sent: list = []
        self.replies = {HELD: {"ticket": "RA-1"}, **replies}

    def __call__(self, _method, path, body=None):
        self.sent.append((path, dict(body or {})))
        return self.replies.get(path, {})

    def alerts(self) -> list:
        return [body for path, body in self.sent if path == HELD]


def tick(runner, server) -> None:
    """One reconcile of a freshly started runner: nothing is remembered but what is on disk."""
    if "run_alert" in sys.modules:
        importlib.reload(sys.modules["run_alert"])
    rt = types.SimpleNamespace(killed=lambda: False, STATE_FILE=runner.STATE_FILE, HOST=runner.HOST,
                               _api=server, LOG=runner.LOG)
    runner.run_journal.Ticker()(rt, False)


@pytest.fixture
def at_once(monkeypatch):
    monkeypatch.setenv("MESH_HELD_ALERT_AFTER_S", "0")


def admin_of(wt) -> Path:
    return Path(git(wt, "rev-parse", "--absolute-git-dir"))


def stale_index_lock(_runner, wt, _path) -> None:
    (admin_of(wt) / "index.lock").touch()


def lost_git_file(_runner, wt, _path) -> None:
    (wt / ".git").unlink()


def lost_admin_folder(_runner, wt, _path) -> None:
    shutil.rmtree(admin_of(wt))


def lost_files(_runner, wt, _path) -> None:
    (wt / "README").unlink()


def unproven_agent(_runner, _wt, path) -> None:
    entry = json.loads(path.read_text())
    path.write_text(json.dumps({**entry, "agent_pgid": None}))


def unreadable(_runner, _wt, path) -> None:
    path.write_text("{half a jour")


def outcome_lost(_runner, _wt, path) -> None:
    entry = json.loads(path.read_text())
    path.write_text(json.dumps({**entry, "ending": True}))


def hands_off_origin(runner, _wt, _path) -> None:
    """The clone now points at a repository no agent may change (UNI-3772)."""
    git(runner.repo, "config", "remote.origin.url", "https://github.com/CleanExpo/CCW-CRM.git")


STUCK = [(hands_off_origin, "repo_hands_off"), (stale_index_lock, "stale_index_lock"), (lost_git_file, "git_metadata_missing"),
         (lost_admin_folder, "git_metadata_missing"), (lost_files, "files_missing"),
         (unproven_agent, "run_not_proven_dead"), (unreadable, "journal_unreadable"),
         (outcome_lost, "outcome_unknown")]


@pytest.mark.parametrize("break_it,code", STUCK, ids=[f.__name__ for f, _c in STUCK])
def test_a_run_that_cannot_settle_raises_exactly_one_alert(runner, tmp_path, at_once, break_it, code):
    _entry, wt, path = orphan(runner, tmp_path)
    break_it(runner, wt, path)
    server = Server()

    for _ in range(4):
        tick(runner, server)

    assert len(server.alerts()) == 1, server.sent
    alert = server.alerts()[0]
    assert set(alert) == FIELDS, "closed-set facts only; no git output or path leaves the machine"
    assert (alert["host"], alert["run_id"], alert["code"]) == (HOST, "abcd1234", code)
    assert path.exists() and (wt / "wip.txt").exists(), "a held run loses nothing"


def test_a_server_that_refuses_the_release_raises_one_alert(runner, tmp_path, at_once, monkeypatch):
    monkeypatch.setattr(runner.run_journal.claim_lifecycle, "REPORT_ATTEMPTS", 1)
    _entry, _wt, path = orphan(runner, tmp_path)
    server = Server(**{"/api/mesh/claim/update": {"error": "HTTP 409"}})
    tick(runner, server)
    tick(runner, server)
    assert [a["code"] for a in server.alerts()] == ["server_refused_release"] and path.exists()


def test_an_alert_the_server_did_not_file_is_sent_again(runner, tmp_path, at_once):
    _entry, wt, path = orphan(runner, tmp_path)
    stale_index_lock(runner, wt, path)
    server = Server(**{HELD: {"error": "HTTP 404"}})
    tick(runner, server)
    tick(runner, server)
    assert len(server.alerts()) == 2, "an older server answers 404: nothing was raised yet"
    server.replies[HELD] = {"ticket": "RA-1"}
    tick(runner, server)
    tick(runner, server)
    assert len(server.alerts()) == 3


def test_a_run_held_only_briefly_raises_nothing(runner, tmp_path, monkeypatch):
    monkeypatch.delenv("MESH_HELD_ALERT_AFTER_S", raising=False)
    _entry, wt, path = orphan(runner, tmp_path)
    stale_index_lock(runner, wt, path)
    server = Server()
    tick(runner, server)
    assert server.alerts() == []
    seen = path.with_suffix(".held")
    seen.write_text(json.dumps({**json.loads(seen.read_text()), "since": time.time() - 3 * 3600}))
    tick(runner, server)
    assert [a["held_s"] >= 3 * 3600 for a in server.alerts()] == [True]


def test_a_disk_that_refuses_the_record_does_not_repeat_the_alert(runner, tmp_path, at_once, monkeypatch):
    import run_alert

    _entry, wt, path = orphan(runner, tmp_path)
    stale_index_lock(runner, wt, path)
    path.with_suffix(".held").write_text(json.dumps({"since": time.time() - 60}))
    monkeypatch.setattr(run_alert.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("full")))
    server = Server()
    for _ in range(3):  # one long-lived runner: no reload between ticks
        run_alert.watch(runner.STATE_FILE.parent, HOST, server, [{"journal": path.name, "wip_error": "x"}])
    assert len(server.alerts()) == 1


def test_a_run_that_settles_leaves_no_alert_state_behind(runner, tmp_path, monkeypatch):
    monkeypatch.delenv("MESH_HELD_ALERT_AFTER_S", raising=False)
    _entry, wt, path = orphan(runner, tmp_path)
    stale_index_lock(runner, wt, path)
    server = Server()
    tick(runner, server)
    assert path.with_suffix(".held").exists()
    (admin_of(wt) / "index.lock").unlink()
    tick(runner, server)
    assert list(path.parent.iterdir()) == [] and server.alerts() == []


def test_a_healthy_settlement_raises_nothing(runner, tmp_path, at_once):
    _entry, _wt, path = orphan(runner, tmp_path)
    server = Server()
    tick(runner, server)
    assert server.alerts() == [] and not path.exists()

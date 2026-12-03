"""Removing a worker session's worktree must not hang or fail unseen.

`cleanup_session` ran the worktree removal with no time limit and ignored
its result: a stuck git (a lock file, a slow disk) froze the caller forever,
and a failed removal left a stale worktree registered with no trace.
"""
import logging
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

from app.server import sessions


def _worker(tmp_path):
    ws = tmp_path / "worker"
    ws.mkdir()
    return SimpleNamespace(workspace=str(ws), shared_workspace=str(tmp_path), parent_session_id="p1")


def test_worktree_removal_has_a_time_limit_and_a_hang_is_logged(tmp_path, monkeypatch, caplog):
    monkeypatch.setitem(sessions._sessions, "w1", _worker(tmp_path))
    seen = {}

    def hung(cmd, **kw):
        seen.update(kw)
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))

    with patch("subprocess.run", side_effect=hung), \
         patch.object(sessions.persistence, "delete_session_file"), \
         caplog.at_level(logging.WARNING):
        sessions.cleanup_session("w1")
    assert seen.get("timeout"), "worktree removal ran with no time limit"
    assert any("worktree" in r.getMessage() for r in caplog.records)


def test_failed_worktree_removal_is_logged(tmp_path, monkeypatch, caplog):
    monkeypatch.setitem(sessions._sessions, "w2", _worker(tmp_path))
    failed = subprocess.CompletedProcess([], 128, stdout=b"", stderr=b"fatal: locked")
    with patch("subprocess.run", return_value=failed), \
         patch.object(sessions.persistence, "delete_session_file"), \
         caplog.at_level(logging.WARNING):
        sessions.cleanup_session("w2")
    assert any("locked" in r.getMessage() for r in caplog.records)


def test_git_launch_error_is_logged_and_cleanup_continues(tmp_path, monkeypatch, caplog):
    monkeypatch.setitem(sessions._sessions, "w3", _worker(tmp_path))
    with patch("subprocess.run", side_effect=FileNotFoundError("git missing")), \
         patch.object(sessions.persistence, "delete_session_file") as deleted, \
         caplog.at_level(logging.WARNING):
        sessions.cleanup_session("w3")
    deleted.assert_called_once_with("w3")
    assert any("git missing" in r.getMessage() for r in caplog.records)

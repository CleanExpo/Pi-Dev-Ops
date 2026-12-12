"""UNI-3550: threads in one process queue on a lock; they do not starve on SQLite's sleep-and-retry wait.

SQLite's busy wait is not a queue: one thread can lose every retry while others keep taking the lock, then fail
with "database is locked" after TIMEOUT_S. The write is slowed inside its transaction (the real lock is held about
25 ms) and TIMEOUT_S is shortened, so the starvation shows in well under a second instead of after 10 s.
"""
import threading
from pathlib import Path

import pytest

from jev_platform import spend

THREADS = 8
PER_THREAD = 3
HOLD_S = 0.05
TIMEOUT = 0.1  # 8 queued writers x HOLD_S = 0.4 s of waiting for the last one: over this limit unless they queue


class SlowWrite:
    """A connection whose INSERT and UPDATE hold the write lock a little longer, as a real disk does."""

    def __init__(self, db):
        self._db = db

    def execute(self, sql, *args):
        head = sql.lstrip().upper()
        if head.startswith("UPDATE"):  # autocommit: take the write lock first so the hold below is a real one
            self._db.execute("BEGIN IMMEDIATE")
            threading.Event().wait(HOLD_S)
            try:
                return self._db.execute(sql, *args)
            finally:
                self._db.execute("COMMIT")
        if head.startswith("INSERT"):  # reserve_call already holds BEGIN IMMEDIATE here
            threading.Event().wait(HOLD_S)
        return self._db.execute(sql, *args)

    def close(self):
        self._db.close()


@pytest.fixture
def slow_ledger(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("JEV_SPEND_LEDGER", str(tmp_path / "spend.sqlite"))
    monkeypatch.setenv("JEV_DAILY_CAP_USD", "1000000")
    monkeypatch.setattr(spend, "TIMEOUT_S", TIMEOUT)
    real = spend._connect
    monkeypatch.setattr(spend, "_connect", lambda path: SlowWrite(real(path)))


def run_threads(work) -> list:
    """Run `work(i)` in THREADS threads released together; return every raised exception."""
    errors: list = []
    gate = threading.Barrier(THREADS)

    def body(i: int) -> None:
        gate.wait()
        for _ in range(PER_THREAD):
            try:
                work(i)
            except Exception as exc:  # noqa: BLE001 — collecting every failure is the point
                errors.append(exc)

    pool = [threading.Thread(target=body, args=(i,)) for i in range(THREADS)]
    for t in pool:
        t.start()
    for t in pool:
        t.join(timeout=60)
    assert not any(t.is_alive() for t in pool), "a writer thread never finished"
    return errors


def test_threads_reserving_at_once_all_record(slow_ledger):
    errors = run_threads(lambda i: spend.reserve_call(f"t{i}", 0.01))
    assert errors == []
    db = spend._connect(spend.ledger_path())
    try:
        assert db.execute("SELECT COUNT(*) FROM calls").fetchone()[0] == THREADS * PER_THREAD
    finally:
        db.close()


def test_threads_settling_at_once_all_settle(slow_ledger):
    ids = [spend.reserve_call("seed", 0.01) for _ in range(THREADS * PER_THREAD)]
    pending = list(ids)
    take = threading.Lock()

    def settle(_i: int) -> None:
        with take:
            row, call_id = pending.pop()
        assert spend.finish(row, "answered", 0.005, 100, call_id) is True

    assert run_threads(settle) == []
    db = spend._connect(spend.ledger_path())
    try:
        assert db.execute("SELECT COUNT(*) FROM calls WHERE status='answered'").fetchone()[0] == THREADS * PER_THREAD
    finally:
        db.close()

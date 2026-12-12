"""One canonical Jev spend ledger per machine (.claude/done/spm/2026-10-28-jev-spend-ledger/spec.md).

Every TypeSafe request this repository sends reserves its worst case here before it leaves and settles
after the reply. The Guardian watcher sums `COALESCE(actual_usd, reserved_usd)` by UTC `day`.
Each row also carries `call_id`, a random id that is never reused, even after the ledger file is reset. Ledgers
that mirror a call store it, so the watcher can tell a mirrored copy from a different call with the same row id
(.claude/done/spm/2026-10-28-jev-spend-call-id/spec.md).

Path: JEV_SPEND_LEDGER if set, else ~/.local/state/jev/spend.sqlite; resolved on every call, never at import.
A reserve that cannot be written raises SpendUnrecorded and the caller must not send. A settle never raises:
the row keeps its reserve, which overcounts (the safe direction). The machine's Jev spend is capped per UTC
day at $20 (founder, 28/10/2026); JEV_DAILY_CAP_USD overrides it, and a set-but-empty value raises. A call
refused before it left the machine is settled "not_sent" at 0.0; a 401/403 is "refused" and keeps its reserve.
"""
from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import sqlite3
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger(__name__)
DEFAULT = "~/.local/state/jev/spend.sqlite"
REFUSALS = "spend-refusals.jsonl"
TIMEOUT_S = 10.0
# One lock for every ledger write in this process (UNI-3550). SQLite's busy wait sleeps and retries, it does not
# queue, so 8 threads could starve one writer past TIMEOUT_S. Threads queue here instead. Separate processes
# still wait on SQLite's TIMEOUT_S (a named limit).
_WRITE_LOCK = threading.Lock()
SCHEMA = ("CREATE TABLE IF NOT EXISTS calls (id INTEGER PRIMARY KEY, day TEXT NOT NULL, caller TEXT NOT NULL, "
          "reserved_usd REAL NOT NULL, actual_usd REAL, input_tokens INTEGER, status TEXT NOT NULL, created_at TEXT NOT NULL, "
          "call_id TEXT)")
_now = time.time  # tests freeze this; every day and timestamp comes from it, in UTC


class SpendUnrecorded(RuntimeError):
    """The reserve could not be written; the request must not be sent."""


class SpendCapReached(RuntimeError):
    """JEV_DAILY_CAP_USD would be exceeded; the request must not be sent."""


MAX_REQUEST_TOKENS = 64_000  # documented per-request limit (docs/vendor/typesafe/llms-full.txt:13008)
USD_PER_TOKEN = 0.042 / 1_000_000


def valid_tokens(value) -> int | None:
    """The one settlement validator: a non-bool int in [0, MAX_REQUEST_TOKENS], else None. Anything else (missing,
    negative, oversized, wrong type) is not believed: the row keeps its reserve with actual NULL, so a settle can
    never lower the day's total by a lie nor exceed what was reserved."""
    ok = isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_REQUEST_TOKENS
    return value if ok else None


def settled(data) -> tuple[str, float | None, int | None]:
    """(status, actual_usd, input_tokens) for finish(): priced only from a valid reported token count."""
    usage = (data or {}).get("usage") if isinstance(data, dict) else None
    tokens = valid_tokens(usage.get("input_tokens") if isinstance(usage, dict) else None)
    return ("answered", tokens * USD_PER_TOKEN, tokens) if tokens is not None else ("answered", None, None)


def ledger_path() -> Path:
    raw = os.environ.get("JEV_SPEND_LEDGER")
    if raw is not None and not raw.strip():
        raise ValueError("JEV_SPEND_LEDGER is set but empty")
    path = Path(os.path.expanduser(DEFAULT if raw is None else raw))
    if not path.is_absolute() or path.is_dir():
        raise ValueError(f"JEV_SPEND_LEDGER must be an absolute file path, got {raw!r}")
    return path


DEFAULT_DAILY_CAP_USD = 20.0  # founder, 28/10/2026: $20/day hard cap on Jev unless JEV_DAILY_CAP_USD overrides it


def daily_cap() -> float:
    raw = os.environ.get("JEV_DAILY_CAP_USD")
    if raw is None:
        return DEFAULT_DAILY_CAP_USD
    if not raw.strip():
        raise ValueError("JEV_DAILY_CAP_USD is set but empty")
    cap = float(raw)
    if not math.isfinite(cap) or cap <= 0:
        raise ValueError("JEV_DAILY_CAP_USD must be a positive finite number")
    return cap


def _stamp() -> tuple[str, str]:
    stamp = _now()
    moment = datetime.fromtimestamp(stamp, UTC)
    return moment.date().isoformat(), moment.isoformat()


def _note_dir() -> Path | None:
    """Where refusal lines go: beside the configured ledger. A configured path that is empty or relative
    names no directory, and the line is only logged (it must never land in some other ledger's folder)."""
    raw = os.environ.get("JEV_SPEND_LEDGER")
    path = Path(os.path.expanduser(DEFAULT if raw is None else raw))
    if raw is not None and not raw.strip() or not path.is_absolute():
        return None
    return path.parent


def _note(kind: str, caller: str, exc: BaseException | None, row: int | None = None) -> None:
    """Best effort: one JSON line beside the ledger, and one error log line. Never request text."""
    entry = {"kind": kind, "caller": caller, "ledger": os.environ.get("JEV_SPEND_LEDGER", DEFAULT), "row": row,
             "at": _stamp()[1], "error": type(exc).__name__ if exc else None, "errno": getattr(exc, "errno", None)}
    log.error("jev spend %s: %s", kind, json.dumps(entry, sort_keys=True))
    target = _note_dir()
    if target is None:
        return
    try:
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(target / REFUSALS, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, sort_keys=True) + "\n")
    except OSError:
        pass


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=TIMEOUT_S, isolation_level=None)
    db.execute(SCHEMA)
    db.execute("CREATE INDEX IF NOT EXISTS calls_day ON calls(day)")
    _ensure_call_id(db)
    return db


def add_column(db: sqlite3.Connection, name: str, kind: str) -> None:
    """Add a column to `calls` in place unless it is there. Two processes upgrading one old ledger at the same
    moment both see it missing; the second ALTER then fails with "duplicate column", which is success."""
    if name not in {row[1] for row in db.execute("PRAGMA table_info(calls)")}:
        try:
            db.execute(f"ALTER TABLE calls ADD COLUMN {name} {kind}")
        except sqlite3.OperationalError as exc:
            if "duplicate column" not in str(exc):
                raise


def _ensure_call_id(db: sqlite3.Connection) -> None:
    """A ledger written before call ids gains the column in place; its old rows keep a NULL id."""
    add_column(db, "call_id", "TEXT")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS calls_call_id ON calls(call_id)")


def reserve(caller: str, reserved_usd: float) -> int:
    """Record one attempted request before it is sent; return its row id."""
    return reserve_call(caller, reserved_usd)[0]


def reserve_call(caller: str, reserved_usd: float, call_id: str | None = None) -> tuple[int, str]:
    """As reserve(), and also return the row's call id, for a ledger that mirrors this call. A mirror that writes
    its own row first passes that row's call id, so both rows carry it from their first write."""
    if call_id is None:
        call_id = uuid.uuid4().hex
    try:
        target = ledger_path()
        cap = daily_cap()
        day, created = _stamp()
        with _WRITE_LOCK:
            with contextlib.closing(_connect(target)) as db:
                db.execute("BEGIN IMMEDIATE")
                spent = db.execute("SELECT COALESCE(SUM(COALESCE(actual_usd, reserved_usd)), 0) FROM calls WHERE day=?",
                                   (day,)).fetchone()[0]
                if cap is not None and spent + reserved_usd > cap:
                    db.execute("ROLLBACK")
                    _note("cap_reached", caller, None)
                    raise SpendCapReached(f"daily Jev cap ${cap} reached")
                row = db.execute("INSERT INTO calls(day, caller, reserved_usd, status, created_at, call_id) "
                                 "VALUES (?, ?, ?, 'attempted', ?, ?)",
                                 (day, caller, float(reserved_usd), created, call_id)).lastrowid
                db.execute("COMMIT")
        return int(row), call_id
    except SpendCapReached:
        raise
    except (sqlite3.Error, OSError, ValueError) as exc:
        _note("reserve_failed", caller, exc)
        raise SpendUnrecorded(f"jev spend not recorded: {type(exc).__name__}")  # chained implicitly


def finish(row: int, status: str, actual_usd: float | None = None, input_tokens: int | None = None,
           call_id: str | None = None) -> bool:
    """Settle a reserved row. Never raises: on failure the row keeps its reserve and a line is logged.

    Pass the call id from reserve_call(): a row id is reused once the ledger file is reset, so settling by row
    id alone can overwrite a different call's amount. A settle that matches no row is reported, not assumed."""
    where, key = ("id=? AND call_id=?", (row, call_id)) if call_id is not None else ("id=?", (row,))
    try:
        with _WRITE_LOCK, contextlib.closing(_connect(ledger_path())) as db:
            hit = db.execute(f"UPDATE calls SET status=?, actual_usd=?, input_tokens=? WHERE {where}",
                             (status, actual_usd, input_tokens, *key)).rowcount
        if hit != 1:
            _note("settle_missing", "finish", None, row)
            return False
        return True
    except Exception as exc:  # noqa: BLE001 — a settle failure must never lose a paid reply
        _note("settle_failed", "finish", exc, row)
        return False  # settle failed

"""One alert for a mesh run that cannot settle (RA-8885).

A held run keeps its claim, its folder and its journal, and the reconcile retries it for
ever. That is right for a transient failure and silent for a permanent one: on 04/12/2026
five such runs had been named in the runner's log over and over, and nobody was told.

So once a run has been held for MESH_HELD_ALERT_AFTER_S (two hours: past the one hour an
agent may run), the runner asks the server for a ticket. What it has seen, and the ticket
it got, are kept in `<run_id>.held` beside the journal, so a restart neither forgets the
age nor raises the run twice. The run counts as raised only once the server names a
ticket; an older or unconfigured server is asked again at the next reconcile.

Only closed-set facts are sent: a held reason can carry git's stderr, which stays here.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))  # siblings, as runner.py sets up
import git_lock  # noqa: E402

HELD_PATH = "/api/mesh/run/held"
CODES = ("stale_index_lock", "git_metadata_missing", "files_missing", "work_not_kept",
         "folder_not_removed", "outcome_unknown", "journal_unreadable", "settle_lock_held",
         "run_not_proven_dead", "server_refused_release", "reconcile_failed", "repo_hands_off")
# A git lock is decided by git_lock.named_in alone (RA-9095): a second "index.lock"
# substring rule here let either rule be deleted with every test still green.
_WIP = (("metadata missing", "git_metadata_missing"),
        ("not a git repository", "git_metadata_missing"), ("gitfile", "git_metadata_missing"),
        ("files missing", "files_missing"))
_HELD = (("hands-off", "repo_hands_off"), ("worktree remove failed", "folder_not_removed"), ("ending began", "outcome_unknown"),
         ("unreadable", "journal_unreadable"), ("malformed", "journal_unreadable"),
         ("incomplete journal", "journal_unreadable"), ("not a mesh branch", "journal_unreadable"),
         ("being settled", "settle_lock_held"), ("reconcile raised", "reconcile_failed"))
_SEEN: dict = {}  # the same records in memory, so a disk that refuses one never repeats an alert


def after_s() -> float:
    try:
        return float(os.environ.get("MESH_HELD_ALERT_AFTER_S", "7200"))
    except ValueError:
        return 7200.0


def code_for(line: dict) -> str:
    """The closed-set reason for one reconcile line that left its journal in place."""
    wip, held = str(line.get("wip_error") or ""), str(line.get("held") or "")
    if wip:
        if git_lock.named_in(wip):  # the one lock rule, shared with self_update (RA-9095)
            return "stale_index_lock"
        return next((code for text, code in _WIP if text in wip), "work_not_kept")
    if held:
        return next((code for text, code in _HELD if text in held), "run_not_proven_dead")
    return "server_refused_release"


def _read(path: Path) -> dict:
    try:
        found = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _save(path: Path, mark: dict) -> None:
    _SEEN[str(path)] = mark
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        tmp.write_text(json.dumps(mark))
        os.replace(tmp, path)
    except OSError:
        print(f"mesh: could not record the alert state of run {path.stem}", file=sys.stderr)


def _linear_id(journal: Path) -> str:
    found = str(_read(journal).get("linear_id") or "")
    return found if re.fullmatch(r"[A-Za-z0-9_-]{1,40}", found) else "unknown"


def _one(journal: Path, host: str, send: Callable[..., Any], line: dict, now: float) -> None:
    path = journal.with_suffix(".held")
    disk, memory = _read(path), _SEEN.get(str(path), {})
    if disk.get("ticket") or memory.get("ticket"):  # memory covers a record the disk refused
        return
    since = disk.get("since", memory.get("since"))
    mark = {"since": since if isinstance(since, (int, float)) else now}
    _save(path, mark)
    held_s = max(0, int(now - mark["since"]))
    if held_s < after_s():
        return
    code = code_for(line)
    print(f"mesh: ALERT run {journal.stem} has been held for {held_s}s ({code})", file=sys.stderr)
    reply = send("POST", HELD_PATH, {
        "host": re.sub(r"[^A-Za-z0-9_.-]", "-", host)[:80], "run_id": journal.stem,
        "linear_id": _linear_id(journal), "code": code, "held_s": held_s})
    ticket = reply.get("ticket") if isinstance(reply, dict) else None
    if ticket:
        _save(path, {**mark, "ticket": str(ticket)[:40]})
    else:
        print(f"mesh: the alert for run {journal.stem} was not filed; it is sent again", file=sys.stderr)


def watch(base_dir: Path, host: str, send: Callable[..., Any], lines: list,
          clock: Callable[[], float] = time.time) -> None:
    """After a reconcile: raise each run it left journaled for too long, and drop the alert
    state of runs that have since settled. Never raises an Exception."""
    runs = Path(base_dir) / "mesh-runs"
    for line in lines:
        try:
            name = line.get("journal")
            if name and (journal := runs / name).exists():
                _one(journal, host, send, line, clock())
        except Exception as exc:  # noqa: BLE001 — one bad run never silences the next
            print(f"mesh: alerting a held run raised {type(exc).__name__}", file=sys.stderr)
    try:
        for seen in runs.glob("*.held"):
            if not seen.with_suffix(".json").exists():
                seen.unlink(missing_ok=True)
                _SEEN.pop(str(seen), None)
    except OSError:
        pass

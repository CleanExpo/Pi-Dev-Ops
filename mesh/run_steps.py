"""mesh/run_steps.py - read one run's Claude session JSONL and return ordered, redacted, capped steps.

UNI-2800 Slice 1. No network, no table, no upload, no transcript locating: the caller passes an explicit path.
It is TOTAL: it never raises, whatever the file holds, and it never reports a failed or unread input as success.

What is kept (an allow-list, never a deny-list):
  - only lines whose top-level `type` is user or assistant and whose `message` is an object produce steps;
  - only `message.content` is read; every other top-level key (toolUseResult included) is ignored;
  - text is kept for the assistant and for the first user message (the brief) unless it starts with `<`;
  - a tool_result keeps its status and character length, never its content;
  - thinking and unknown blocks keep their character length only;
  - a tool_call keeps only the allow-listed input fields for that tool (Write/Edit keep a length, not content).
Every kept string is redacted whole with secret_bank.REDACTION_BANK, THEN capped at 2 KB; the record is capped
at 256 KB. Later steps are dropped and counted. `redactions` counts matches per tag, never the matched text.

Outcome, in this order: bank_incomplete, no_transcript, unreadable, empty, unrecognised, partial, ok_truncated, ok.
Lines: lines_total == lines_skipped + lines_unrecognised + lines_structural + lines_message always.
Python 3.9 safe: it runs on the node runner, with sys.path[0] set to mesh/.
"""
from __future__ import annotations

import json
import os
import re
import stat
import sys
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
from scripts import secret_bank  # noqa: E402

SCHEMA_VERSION = 1
FIELD_CAP = 2048
RECORD_CAP = 256 * 1024
MAX_LINE_BYTES = 8 * 1024 * 1024
_BOM = b"\xef\xbb\xbf"
_PATH_FIELDS = ("file_path", "path", "pattern")
_STRING_FIELDS = {"Bash": ("command", "description"), "Read": _PATH_FIELDS, "Glob": _PATH_FIELDS, "Grep": _PATH_FIELDS}


def _warn(message):
    try:
        print("mesh: " + message, file=sys.stderr)
    except Exception:  # noqa: BLE001 - a closed stderr must not break the claim path
        pass


def _strlen(value):
    return len(value) if isinstance(value, str) else 0


def _length(content):
    """Character count of string content, or of the text fields of list content."""
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        return sum(_strlen(b.get("text")) for b in content if isinstance(b, dict))
    return 0


class _Run:
    """One pass over one file: steps so far, counters, and the call-id to step map."""

    def __init__(self, bank):
        self.bank = bank
        self.steps = []
        self.size = 2
        self.next_i = 0
        self.kinds = {}
        self.redactions = {}
        self.dropped = 0
        self.full = False
        self.calls = {}
        self.brief_pending = True
        self.counts = {"total": 0, "skipped": 0, "unrecognised": 0, "structural": 0, "message": 0}

    def _redact(self, text):
        for rx, tag in self.bank:
            text, hits = rx.subn("[REDACTED:" + tag + "]", text)
            if hits:
                self.redactions[tag] = self.redactions.get(tag, 0) + hits
        return text

    def clean(self, value):
        """Redact the whole field, then cap it. Never the other way round."""
        if self.full or not isinstance(value, str):
            return ""
        return self._redact(value)[:FIELD_CAP]

    def add(self, role, kind, text=None, tool=None, tool_input=None, call=None, status="none", length=0):
        index = self.next_i
        self.next_i += 1
        self.kinds[kind] = self.kinds.get(kind, 0) + 1
        step = {"i": index, "role": role, "kind": kind, "text": text, "tool": tool, "input": tool_input,
                "call": call, "status": status, "length": length}
        cost = len(json.dumps(step)) + 2
        if self.full or self.size + cost > RECORD_CAP:
            self.full = True
            self.dropped += 1
        else:
            self.size += cost
            self.steps.append(step)
        return index


def _tool_input(run, name, raw):
    raw = raw if isinstance(raw, dict) else {}
    if name in _STRING_FIELDS:
        return {key: run.clean(raw[key]) for key in _STRING_FIELDS[name] if isinstance(raw.get(key), str)}
    if name in ("Write", "Edit", "MultiEdit"):
        total = _strlen(raw.get("content")) + _strlen(raw.get("old_string")) + _strlen(raw.get("new_string"))
        for edit in raw.get("edits") if isinstance(raw.get("edits"), list) else []:
            total += _strlen(edit.get("old_string")) + _strlen(edit.get("new_string")) if isinstance(edit, dict) else 0
        return {"file_path": run.clean(raw.get("file_path")), "content_length": total}
    if name == "TodoWrite":
        return {"count": len(raw["todos"]) if isinstance(raw.get("todos"), list) else 0}
    return {}


def _tool_use(run, role, block):
    name = block.get("name") if isinstance(block.get("name"), str) else ""
    tool = run.clean(name)
    index = run.add(role, "tool_call", tool=tool, tool_input=_tool_input(run, name, block.get("input")))
    if isinstance(block.get("id"), str) and not run.full:
        run.calls[block["id"][:200]] = (index, tool)


def _tool_result(run, role, block):
    ident = block.get("tool_use_id")
    index, tool = run.calls.get(ident[:200], (None, None)) if isinstance(ident, str) else (None, None)
    status = "error" if block.get("is_error") is True else "ok"
    run.add(role, "tool_result", tool=tool, call=index, status=status, length=_length(block.get("content")))


def _text(run, role, value, brief):
    value = value if isinstance(value, str) else ""
    keep = role == "assistant" or (brief and not value.startswith("<"))
    run.add(role, "text", text=run.clean(value) if keep else None, length=len(value))


def _block(run, role, block, brief):
    kind = block.get("type") if isinstance(block, dict) else None
    if kind == "text":
        _text(run, role, block.get("text"), brief)
    elif kind == "thinking":
        run.add(role, "thinking", length=_length(block.get("thinking")))
    elif kind == "tool_use":
        _tool_use(run, role, block)
    elif kind == "tool_result":
        _tool_result(run, role, block)
    else:
        run.add(role, "unknown")


def _message(run, role, message, brief):
    """Steps for one message. True when the content was a string or a list, False when it was neither."""
    content = message.get("content")
    if isinstance(content, str):
        _text(run, role, content, brief)
    elif isinstance(content, list):
        for block in content:
            _block(run, role, block, brief)
    else:
        run.add(role, "unknown")
        return False
    return True


def _classify(run, obj):
    """Add this line's steps and name its L1 category: skipped, unrecognised, structural or message."""
    if not isinstance(obj, dict):
        run.add("unknown", "unknown")
        return "unrecognised"
    role = obj.get("type")
    if role not in ("user", "assistant"):
        return "structural"
    message = obj.get("message")
    if not isinstance(message, dict):
        run.add(role, "unknown")
        return "unrecognised"
    brief = role == "user" and run.brief_pending
    if role == "user":
        run.brief_pending = False
    return "message" if _message(run, role, message, brief) else "unrecognised"


def _process(run, raw):
    if raw is None:  # an over-long line, discarded unread by _lines: counted, never parsed
        run.counts["total"] += 1
        run.counts["skipped"] += 1
        return
    if raw.startswith(_BOM):
        raw = raw[len(_BOM):]
    if not raw.strip():
        return
    run.counts["total"] += 1
    try:
        category = _classify(run, json.loads(raw.decode("utf-8")))
    except Exception:  # noqa: BLE001 - undecodable, not JSON, too deep, or a shape we mishandled: count it
        category = "skipped"
    run.counts[category] += 1


def _lines(handle):
    """Raw lines as bytes. A line over MAX_LINE_BYTES yields None once and its remainder is discarded unread."""
    while True:
        chunk = handle.readline(MAX_LINE_BYTES + 1)
        if not chunk:
            return
        if len(chunk) > MAX_LINE_BYTES and not chunk.endswith(b"\n"):
            while chunk and not chunk.endswith(b"\n"):
                chunk = handle.readline(MAX_LINE_BYTES)
            yield None
        else:
            yield chunk


def _read(run, path):
    """Stream the file into `run`. Returns None, or the outcome that stops the read (no_transcript, unreadable)."""
    if not isinstance(path, (str, bytes, os.PathLike)):
        return "unreadable"
    try:
        # Non-blocking open, then fstat the handle itself: a FIFO or a device (/dev/zero) would block or never end,
        # so only a regular file is read. Only "no such file" is no_transcript; a path that exists but cannot be
        # reached (permissions, a symlink loop) is unreadable, never reported as absent.
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    except FileNotFoundError:
        return "no_transcript"
    except (OSError, ValueError, TypeError):
        return "unreadable"
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            return "unreadable"
        with os.fdopen(fd, "rb") as handle:
            for raw in _lines(handle):
                _process(run, raw)
    except OSError:
        return "unreadable"
    return None


def _missing_tags():
    if secret_bank.bank_complete():
        return []
    try:
        present = {tag for _pattern, tag in secret_bank.REDACTION_BANK}
        return sorted(t for t in secret_bank.REQUIRED_TAGS if t not in present) or ["(bank not verifiable)"]
    except Exception:  # noqa: BLE001
        return ["(bank not verifiable)"]


def _result(run, outcome):
    counts = run.counts
    return {"schema_version": SCHEMA_VERSION, "outcome": outcome, "steps": run.steps, "lines_total": counts["total"],
            "lines_skipped": counts["skipped"], "lines_unrecognised": counts["unrecognised"],
            "lines_structural": counts["structural"], "lines_message": counts["message"], "kinds": run.kinds,
            "steps_dropped_by_cap": run.dropped, "redactions": run.redactions}


def _outcome(run, stopped):
    if stopped:
        return stopped
    if run.counts["total"] == 0:
        return "empty"
    if run.kinds.get("text", 0) + run.kinds.get("tool_call", 0) == 0:
        return "unrecognised"
    if run.counts["skipped"] > 0:
        return "partial"
    return "ok_truncated" if run.dropped else "ok"


def _run_steps(path):
    missing = _missing_tags()
    try:
        bank = [] if missing else [(re.compile(pattern), tag) for pattern, tag in secret_bank.REDACTION_BANK]
    except (re.error, TypeError, ValueError):
        bank, missing = [], ["(a bank pattern does not compile)"]
    if missing:
        _warn("bank_incomplete: the redaction bank cannot be trusted, missing: " + ", ".join(missing))
        return _result(_Run([]), "bank_incomplete")
    run = _Run(bank)
    outcome = _outcome(run, _read(run, path))
    if outcome in ("unreadable", "unrecognised", "partial"):
        _warn("%s for %r: lines_total=%d lines_skipped=%d lines_unrecognised=%d" % (
            outcome, path, run.counts["total"], run.counts["skipped"], run.counts["unrecognised"]))
    return _result(run, outcome)


def run_steps(path):
    """Ordered, redacted, capped steps of one run's transcript. Total: never raises."""
    try:
        return _run_steps(path)
    except Exception as exc:  # noqa: BLE001 - the claim-release path must never see an exception from here
        _warn("unreadable: run_steps failed internally (%s)" % type(exc).__name__)
        return _result(_Run([]), "unreadable")

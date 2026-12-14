"""One block-log format for every blocking hook (grill 18 scope change, 07/11/2026).

Why: 1,143 logged blocks existed on 07/11/2026 and nobody had read them together. The
database gate's log showed 573 blocks in 27 days, about 69% of them "cannot read the
command", and only one was the database write tool the gate was built for. The secrets
gate's log has no timestamps; the release-gate hook kept no log at all. No log stored the
command, so whether any block stopped real harm was UNPROVEN.

How: a hook does not change its own logic. Its entry point calls

    sys.exit(run_logged("hook-name", main))

and this module captures the payload, runs `main` unchanged, and when the hook refused
(exit 2, or a JSON `permissionDecision: deny`) appends one line to the shared log:

    {"ts", "hook", "rule", "tool", "program", "digest", "length", "session"}

NO TEXT FROM THE COMMAND IS STORED, except the program's own file name (grill 18 round 6,
08/11/2026). Rounds 2 to 5 kept some words of the command and each round found a credential
shape that got through: redaction patterns missed a password holding @ or %40 and an
`Authorization: Basic` value; a public-word allow-list kept `token` as a Bearer value. So no
argument word is kept, and there is no word list to get wrong.

- rule: the hook's first refusal line, with its "<name> BLOCKED:" prefix removed, every run of
  4 or more characters that also occurs in the command replaced by <c> (a hook's reason can
  quote the command), then variable parts (backticked words, quoted text, numbers, paths)
  replaced, so a week of blocks groups by rule. scripts/control-block-report.py reads it.
- program: the file name of the command's first word (`/usr/bin/psql` gives psql), only when
  that name is letters, digits and . _ + - ; anything else (NAME=value, &, $(...)) is `_`.
  NAMED LIMIT K3: a secret typed as the first word of a command is stored as the program.
- digest: sha256 of the whole command (or tool input), so repeats are countable without
  storing the command.
- length: the command's length in characters.
- session: the payload's session_id.

Logging never changes a decision: any error here is reported on stderr after the hook has
already decided, and the hook's exit code and output pass through untouched.

The log path is ~/.claude/logs/control-blocks.jsonl, written only for a payload that names
an existing `transcript_path`: every real Claude Code hook call carries one, and the hooks'
own test payloads do not. Without that, a test run would count as a real block, which is how
the secrets gate's log came to hold test refusals. CONTROL_BLOCK_LOG names another file and
then every refusal is written there; tests use it to check a copy, never the real file. Neither
is a security hole: the log is a measurement, not a control, and no decision depends on it.
"""
from __future__ import annotations

import contextlib
import datetime as _dt
import hashlib
import io
import json
import os
import re
import sys
from pathlib import Path

LOG_ENV = "CONTROL_BLOCK_LOG"
DEFAULT_LOG = Path.home() / ".claude" / "logs" / "control-blocks.jsonl"
SHARED_RUN = 4  # a run of this many characters shared with the command is removed from the rule
_PROGRAM = re.compile(r"[A-Za-z0-9._+-]{1,64}")


def program_of(command: str) -> str:
    """The file name of the command's first word, or `_` when it is not a plain file name.

    No shell parsing: the first word is the text up to the first space, or the quoted text when
    the command starts with a quote."""
    s = command.lstrip()
    if not s:
        return ""
    if s[0] in "\"'":
        close = s.find(s[0], 1)
        first = s[1:close] if close > 0 else s[1:]
    else:
        first = s.split(None, 1)[0]
    name = re.split(r"[\\/]", first)[-1]
    return name if _PROGRAM.fullmatch(name) else "_"


def _without_command_text(line: str, command: str) -> str:
    """`line` with every run of SHARED_RUN or more characters that occurs in `command` replaced,
    ignoring case (a hook may print a lowercased copy). NAMED LIMIT K3: a hook that rewrites the
    text in another way (decoding %40, say) can leave pieces shorter than SHARED_RUN."""
    if not command:
        return line
    low, cmd = line.lower(), command.lower()
    out, i = [], 0
    while i < len(line):
        n = 0
        if len(line) - i >= SHARED_RUN and low[i:i + SHARED_RUN] in cmd:
            n = SHARED_RUN
            while i + n < len(line) and low[i:i + n + 1] in cmd:
                n += 1
        if n:
            out.append("<c>")
            i += n
        else:
            out.append(line[i])
            i += 1
    return "".join(out)


_PREFIX = re.compile(r"^\s*[\w .:-]{0,40}?\bBLOCKED\b\s*[:-]\s*", re.I)
_VARIABLE = [
    (re.compile(r"`[^`]*`"), "<x>"),
    (re.compile(r"'[^']*'|\"[^\"]*\""), "<s>"),
    (re.compile(r"(?:[A-Za-z]:)?(?:[\\/][\w .~-]+){2,}"), "<path>"),
    (re.compile(r"\b\d+(?:\.\d+)?\b"), "<n>"),
    (re.compile(r"\s+"), " "),
]


def rule_from_reason(reason: str, command: str = "") -> str:
    """A stable rule id from a hook's refusal text: command text and variable parts replaced,
    120 chars max."""
    line = next((ln for ln in (reason or "").splitlines() if ln.strip()), "")
    line = _without_command_text(_PREFIX.sub("", line)[:2000], command)
    for rx, repl in _VARIABLE:
        line = rx.sub(repl, line)
    return line.strip()[:120] or "(no reason given)"


def _command_of(payload: dict) -> str:
    ti = payload.get("tool_input")
    if isinstance(ti, dict) and isinstance(ti.get("command"), str):
        return ti["command"]
    try:
        return json.dumps(ti, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        return repr(ti)


def entry(hook: str, payload: object, reason: str, rule: str | None = None,
          raw: str = "") -> dict:
    """One log line. A payload that is not a JSON object is logged by its own raw text."""
    if isinstance(payload, dict):
        command = _command_of(payload)
    else:
        payload, command = {}, raw
    return {
        "ts": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "hook": hook,
        "rule": rule or rule_from_reason(reason, command),
        "tool": str(payload.get("tool_name") or payload.get("tool") or ""),
        "program": program_of(command) if isinstance(payload.get("tool_input"), dict)
        and isinstance(payload["tool_input"].get("command"), str) else "",
        "digest": hashlib.sha256(command.encode("utf-8", "replace")).hexdigest(),
        "length": len(command),
        "session": str(payload.get("session_id") or ""),
    }


def log_path(payload: object) -> Path | None:
    """Where this refusal is written, or None when it is not from a real session."""
    raw = os.environ.get(LOG_ENV)
    if raw:
        return Path(raw)
    transcript = payload.get("transcript_path") if isinstance(payload, dict) else None
    if isinstance(transcript, str) and transcript and Path(transcript).is_file():
        return DEFAULT_LOG
    return None


def append(record: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def _denied_json(stdout_text: str) -> str | None:
    """The reason of a JSON `permissionDecision: deny` on stdout, else None."""
    for chunk in (stdout_text.strip(), *stdout_text.strip().splitlines()):
        try:
            data = json.loads(chunk)
        except (ValueError, TypeError):
            continue
        out = data.get("hookSpecificOutput") if isinstance(data, dict) else None
        if isinstance(out, dict) and out.get("permissionDecision") == "deny":
            return str(out.get("permissionDecisionReason") or "denied")
    return None


class _Tee:
    """Writes go to the real stream and a copy. Everything else (fileno, buffer, encoding,
    isatty) is the real stream's, so a hook using them behaves as it did unwrapped."""

    def __init__(self, real, copy):
        self.real, self.copy = real, copy

    def write(self, s):
        with contextlib.suppress(Exception):
            self.copy.write(s)
        return self.real.write(s)

    def __getattr__(self, name):
        return getattr(self.real, name)


def run_logged(hook: str, main) -> int:
    """Run a hook's `main()` unchanged; log one line when it refused. Returns its exit code."""
    real_in = sys.stdin
    try:
        data = real_in.buffer.read() if hasattr(real_in, "buffer") else real_in.read().encode("utf-8")
        raw = data.decode("utf-8", "replace")
        # Same bytes, same encoding: a hook reading text, or bytes through .buffer, sees what
        # it would have seen without this wrapper.
        sys.stdin = io.TextIOWrapper(io.BytesIO(data), encoding=getattr(real_in, "encoding", None)
                                     or "utf-8", errors=getattr(real_in, "errors", None) or "strict")
    except Exception:  # noqa: BLE001 - the log never stands between a hook and its decision
        return main()
    err, out = io.StringIO(), io.StringIO()
    real_err, real_out = sys.stderr, sys.stdout
    sys.stderr, sys.stdout = _Tee(real_err, err), _Tee(real_out, out)
    try:
        try:
            code = main()
        except SystemExit as exc:
            code = exc.code
    finally:
        sys.stderr, sys.stdout = real_err, real_out
    code = 0 if code is None else code
    try:
        reason = _denied_json(out.getvalue())
        if code == 2 or reason is not None:
            try:
                payload = json.loads(raw)
            except (ValueError, TypeError):
                payload = None
            path = log_path(payload)
            if path is not None:
                append(entry(hook, payload, reason or err.getvalue(), raw=raw), path)
    except Exception as exc:  # noqa: BLE001 - logging never changes the decision
        with contextlib.suppress(Exception):
            real_err.write(f"[block log not written: {type(exc).__name__}: {exc}]\n")
    return code if isinstance(code, int) else 1

#!/usr/bin/env python3
"""Claude Code PostToolUse hook: one metadata row per model dispatch.

Reads the hook JSON on stdin. For an Agent/Task call, or a Bash call whose real command word is
codex, agent (Cursor CLI) or independent_review.py, appends ONE line to the receipts file
(env MC_RECEIPTS_PATH, default ~/session-handoffs/gatehouse/model-receipts.jsonl) with exactly:
time, lane, requested_model, actual_model, worktree, cost_estimate, source.

It never stores command, prompt or output text (they can hold secrets). cost_estimate is always
null with source "not measured". It always exits 0 and prints nothing: a broken receipts hook must
not break tool calls. On bad input it appends {time, kind: "receipt_hook_error", detail: class name}.
When both models are known and differ it also calls lanes.substitution_incident.
Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

UNKNOWN = "UNKNOWN"
# Only text shaped like a real model id is stored, so a flag value that is really free text
# (a secret passed in the wrong place) is dropped, never recorded.
MODEL_RE = re.compile(
    r"^(gpt|o\d|claude|opus|sonnet|haiku|fable|composer|gemini|codex|grok|auto)[A-Za-z0-9._:/\-]{0,70}$", re.I)
OUTPUT_MODEL_RE = re.compile(r"(?im)^\s*model\s*[:=]\s*(\S{1,80})\s*$")
SEPARATORS = {";", "&&", "||", "|", "&", "|&"}
WRAPPERS = {"env", "command", "sudo", "nohup", "time", "exec"}
NON_DISPATCH = {"login", "logout", "status", "whoami", "--version", "--help", "-h", "-v"}
ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def receipts_path() -> Path:
    env = os.environ.get("MC_RECEIPTS_PATH")
    return Path(env) if env else Path.home() / "session-handoffs" / "gatehouse" / "model-receipts.jsonl"


def clean_model(value):
    return value if isinstance(value, str) and MODEL_RE.match(value) else None


def segments(command: str):
    """Yield token lists, one per simple command. Quoted text stays inside one token."""
    for line in command.splitlines():
        try:
            lex = shlex.shlex(line, posix=True, punctuation_chars=True)
            lex.whitespace_split = True
            lex.commenters = "#"
            tokens = list(lex)
        except ValueError:
            continue
        current = []
        for tok in tokens:
            if tok in SEPARATORS:
                if current:
                    yield current
                current = []
            else:
                current.append(tok)
        if current:
            yield current


def dispatch_lane(tokens: list):
    """(lane, args) when the real command word is a model CLI, else None."""
    i = 0
    while i < len(tokens) and (ASSIGN_RE.match(tokens[i]) or Path(tokens[i]).name in WRAPPERS):
        i += 1
    if i >= len(tokens):
        return None
    word, args = Path(tokens[i]).name, tokens[i + 1:]
    if word in ("python", "python3") or re.fullmatch(r"python3(\.\d+)?", word):
        script = next((a for a in args if not a.startswith("-")), "")
        return ("review", args) if Path(script).name == "independent_review.py" else None
    if word == "independent_review.py":
        return "review", args
    if word in ("codex", "agent"):
        if args and args[0] in NON_DISPATCH:
            return None
        return ("codex" if word == "codex" else "cursor"), args
    return None


def requested_from_flags(args: list) -> str:
    for n, arg in enumerate(args):
        value = None
        if arg in ("-m", "--model") and n + 1 < len(args):
            value = args[n + 1]
        elif arg.startswith("--model="):
            value = arg.split("=", 1)[1]
        if value is not None:
            return clean_model(value) or "default"
    return "default"


def actual_from_response(response) -> str:
    if isinstance(response, dict):
        for key in ("actual_model", "model", "modelUsed", "model_used"):
            found = clean_model(response.get(key))
            if found:
                return found
        text = "\n".join(str(response.get(k) or "") for k in ("stdout", "stderr"))
    elif isinstance(response, str):
        text = response
    else:
        return UNKNOWN
    match = OUTPUT_MODEL_RE.search(text)
    return (clean_model(match.group(1)) if match else None) or UNKNOWN


def same_model(requested: str, actual: str) -> bool:
    a, b = requested.lower(), actual.lower()
    return a == b or a in b or b in a  # an alias such as "opus" matches the full id


def classify(payload: dict):
    """(lane, requested_model) or None."""
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    if tool in ("Agent", "Task"):
        return "claude-subagent", clean_model(tool_input.get("model")) or "inherit"
    if tool == "Bash" and isinstance(tool_input.get("command"), str):
        for tokens in segments(tool_input["command"]):
            hit = dispatch_lane(tokens)
            if hit:
                return hit[0], requested_from_flags(hit[1])
    return None


def handle(raw: str, receipts: Path) -> None:
    import lanes

    now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise TypeError("hook input is not an object")
        hit = classify(payload)
    except Exception as exc:  # noqa: BLE001 - class name only, never the message
        lanes.append_jsonl(receipts, {"time": now_iso, "kind": "receipt_hook_error",
                                      "detail": type(exc).__name__})
        return
    if hit is None:
        return
    lane, requested = hit
    actual = actual_from_response(payload.get("tool_response"))
    cwd = payload.get("cwd")
    lanes.append_jsonl(receipts, {
        "time": now_iso, "lane": lane, "requested_model": requested, "actual_model": actual,
        "worktree": cwd if isinstance(cwd, str) else UNKNOWN,
        "cost_estimate": None, "source": "not measured"})
    if requested not in ("inherit", "default") and actual != UNKNOWN and not same_model(requested, actual):
        lanes.substitution_incident(requested, actual, lane, receipts, now_iso)


def main() -> int:
    try:
        handle(sys.stdin.read(), receipts_path())
    except BaseException:  # noqa: BLE001 - this hook must never break a tool call
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())

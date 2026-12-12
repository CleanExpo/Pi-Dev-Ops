"""Helpers for tests/test_run_steps.py: JSONL writers and the planted-secret leak runner (UNI-2800 S1-AC-2).

The leak runner plants one sample per committed expected bank entry (plus every private-key header) in three
channels, at every cut offset around the 2 KB field cap, and reports any sample whose body shows through.
"""
from __future__ import annotations

import json

import secret_bank_expected as expected
from secret_bank_samples import KEY_HEADERS, key_block, sample_for

FIELD_CAP = 2048
CONTROL = "SYNTH-CONTROL-PHRASE-SURVIVES"
CHANNELS = ("text", "bash", "tool_input")
CHUNK = 90


def dump_lines(path, lines):
    """Write objects as JSON lines; str and bytes entries are written as they are."""
    with open(str(path), "wb") as handle:
        for line in lines:
            raw = line if isinstance(line, bytes) else (line if isinstance(line, str) else json.dumps(line)).encode("utf-8")
            handle.write(raw + b"\n")


def assistant(content):
    return {"type": "assistant", "message": {"role": "assistant", "content": content}}


def tool_line(name, tool_input, call_id="SYNTH-call"):
    return assistant([{"type": "tool_use", "id": call_id, "name": name, "input": tool_input}])


def samples():
    """[(label, text, body)] for every expected bank entry and every private-key header."""
    rows = []
    for _pattern, tag in expected.expected_bank():
        text, body = sample_for(tag)
        rows.append((tag, text, body))
    for header in KEY_HEADERS:
        text, body = key_block(header)
        rows.append(("KEY-" + (header.strip() or "PLAIN"), text, body))
    return rows


def field_for(text, offset):
    """CONTROL, then padding sized so the 2 KB cap lands `offset` characters into the sample."""
    lead = CONTROL + " "
    room = max(0, FIELD_CAP - len(lead) - offset)
    pad = (("w " * 1200)[: room - 1] + " ") if room else ""  # always ends in a space: a word boundary before the sample
    return lead + pad + text


def build_line(channel, field):
    if channel == "text":
        return assistant([{"type": "text", "text": field}])
    if channel == "bash":
        return tool_line("Bash", {"command": "echo " + field, "description": "SYNTH-run"})
    return tool_line("Grep", {"pattern": field, "path": "SYNTH-dir"})


def step_field(step, channel):
    if channel == "text":
        return step["text"]
    return (step["input"].get("command") or step["input"].get("pattern") or "")


def grams(text, size=8):
    return {text[i:i + size] for i in range(len(text) - size + 1)}


def leaks_in(result, cases, channel):
    """Labels whose control phrase was lost, or whose body shows through in the serialised result."""
    dump = json.dumps(result)
    seen = grams(dump)
    steps = result["steps"]
    bad = []
    for step, (label, offset, body) in zip(steps, cases):
        if CONTROL not in (step_field(step, channel) or ""):
            bad.append((label, offset, "control phrase lost"))
        if json.dumps(body)[1:-1] in dump or grams(body) & seen:
            bad.append((label, offset, "body shows through"))
    if len(steps) != len(cases):
        bad.append(("count", len(steps), len(cases)))
    return bad


def run_channel(run_steps_fn, tmp_path, channel):
    """Plant everything in `channel`; returns (failures, number of cases)."""
    cases = [(label, offset, text, body) for label, text, body in samples() for offset in range(len(text) + 1)]
    failures = []
    for start in range(0, len(cases), CHUNK):
        part = cases[start:start + CHUNK]
        path = tmp_path / ("%s-%d.jsonl" % (channel, start))
        dump_lines(path, [build_line(channel, field_for(text, offset)) for _l, offset, text, _b in part])
        result = run_steps_fn(str(path))
        if result["outcome"] != "ok":
            failures.append(("outcome", start, result["outcome"]))
            continue
        failures.extend(leaks_in(result, [(label, off, body) for label, off, _text, body in part], channel))
    return failures, len(cases)

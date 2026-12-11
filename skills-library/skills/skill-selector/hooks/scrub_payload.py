#!/usr/bin/env python3
"""Turn a captured Claude Code hook payload into a committable fixture.

Every leaf value becomes a typed placeholder ("<str>", "<int>", "<float>", "<bool>",
"<null>"). Key names stay literal only when they are on the allow-list in
fixtures/allowed_keys.json; any other key becomes "<key1>", "<key2>"... (a key can be
captured text too, for example a map keyed by path). Only the values of top-level
hook_event_name and tool_name stay literal. So the fixture keeps the payload's shape
and nothing captured at run time can reach the repository.

Usage: scrub_payload.py <captured.json> > fixture.json
Exit 2 if the input is not one JSON object.
"""
import json
import os
import sys

LITERAL = {"hook_event_name", "tool_name"}
ALLOWED_KEYS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "allowed_keys.json")


def allowed_keys():
    with open(ALLOWED_KEYS_FILE, encoding="utf-8") as f:
        return set(json.load(f)["keys"])


def placeholder(v):
    if v is None:
        return "<null>"
    if isinstance(v, bool):
        return "<bool>"
    if isinstance(v, int):
        return "<int>"
    if isinstance(v, float):
        return "<float>"
    return "<str>"


def scrub(v, allowed, counter):
    if isinstance(v, dict):
        out = {}
        for k, x in sorted(v.items()):
            if k not in allowed:
                counter[0] += 1
                k = f"<key{counter[0]}>"
            out[k] = scrub(x, allowed, counter)
        return out
    if isinstance(v, list):
        return [scrub(x, allowed, counter) for x in v]
    return placeholder(v)


def scrub_payload(data, allowed=None):
    """Top-level hook_event_name and tool_name keep their string values; all else is typed."""
    out = scrub(data, allowed_keys() if allowed is None else allowed, [0])
    for k in LITERAL:
        if isinstance(data.get(k), str):
            out[k] = data[k]
    return out


def main(argv):
    if len(argv) != 2:
        sys.stderr.write("usage: scrub_payload.py <captured.json>\n")
        return 2
    try:
        with open(argv[1], encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        sys.stderr.write("scrub_payload: input is not readable JSON\n")
        return 2
    if not isinstance(data, dict):
        sys.stderr.write("scrub_payload: input is not a JSON object\n")
        return 2
    sys.stdout.write(json.dumps(scrub_payload(data), indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

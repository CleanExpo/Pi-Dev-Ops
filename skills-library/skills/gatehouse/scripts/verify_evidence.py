#!/usr/bin/env python3
"""Fail unless every named check has a passing receipt bound to one exact commit.

Usage: verify_evidence.py <results.jsonl> <expected-40-hex-sha> <max-dirty-files> <check-id>...

Exit 0 only when, for every check id given, the NEWEST receipt for that id has
exit_code 0, sha equal to the expected sha, and dirty_files <= the allowed count.

Every line of the file must be one receipt with at least these fields, or the whole
file is refused: "check" (non-empty string), "exit_code" (integer), "sha" (40 lower-case
hex), "dirty_files" (integer, 0 or more). Booleans are not integers here. Other fields
(command, time) are allowed. A corrupt row anywhere means the file cannot be trusted as
proof, so it fails even when another row looks good. A missing receipt, an unreadable
file or a malformed line is a failure, never a pass.

Exit codes: 0 pass, 1 fail, 2 usage.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

SHA = re.compile(r"[0-9a-f]{40}")
REQUIRED = ("check", "exit_code", "sha", "dirty_files")


def is_int(value: object) -> bool:
    return type(value) is int  # bool subclasses int; True is not an exit code or a count


def row_problem(row: object) -> str | None:
    """The one shape check for a receipt row. None means the row is well formed."""
    if not isinstance(row, dict):
        return "not a JSON object"
    missing = [key for key in REQUIRED if key not in row]
    if missing:
        return f"missing fields {missing}"
    if not isinstance(row["check"], str) or not row["check"].strip():
        return "check is not a non-empty string"
    if not is_int(row["exit_code"]):
        return f"exit_code {row['exit_code']!r} is not an integer"
    if not isinstance(row["sha"], str) or not SHA.fullmatch(row["sha"]):
        return f"sha {row['sha']!r} is not 40 lower-case hex characters"
    if not is_int(row["dirty_files"]) or row["dirty_files"] < 0:
        return f"dirty_files {row['dirty_files']!r} is not a whole number"
    return None


def problems(path: Path, sha: str, max_dirty: int, checks: list[str]) -> list[str]:
    if not SHA.fullmatch(sha):
        return [f"expected sha is not 40 lower-case hex characters: {sha!r}"]
    if not checks:
        return ["no check ids were named"]
    try:
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except (OSError, UnicodeDecodeError) as exc:
        return [f"receipt file unreadable: {exc}"]
    rows, found = [], []
    for n, line in enumerate(lines, 1):
        try:
            row = json.loads(line)
        except ValueError:
            found.append(f"line {n}: not JSON")
            continue
        bad = row_problem(row)
        if bad:
            found.append(f"line {n}: {bad}")
        else:
            rows.append(row)
    if found:
        return found
    newest = {row["check"]: row for row in rows}
    for check in checks:
        row = newest.get(check)
        if row is None:
            found.append(f"{check}: no receipt")
            continue
        if row["exit_code"] != 0:
            found.append(f"{check}: exit code {row['exit_code']}")
        if row["sha"] != sha:
            found.append(f"{check}: receipt is for {row['sha']}, not {sha}")
        if row["dirty_files"] > max_dirty:
            found.append(f"{check}: {row['dirty_files']} uncommitted files (allowed {max_dirty})")
    return found


def main(argv: list[str]) -> int:
    if len(argv) < 5 or not argv[3].isdigit():
        print(__doc__)
        return 2
    found = problems(Path(argv[1]), argv[2], int(argv[3]), argv[4:])
    for line in found:
        print("FAIL " + line)
    if not found:
        print(f"PASS {len(argv[4:])} checks bound to {argv[2]}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

#!/usr/bin/env python3
"""Pre-handoff check for a draft message that Phill will send (UNI-3421).

    python3 check_draft.py --body-file draft.txt [--to a@b --thread-from sender@x [--thread-from ...] | --new-thread]

Why: on 10 Nov 2026 a reply went to a client with seven [FILL IN: ...] blocks still in the body, and drafts
on 16 Nov 2026 repeated it ([amount], [payment date], [date]). One draft was also addressed to toby@ while the
thread's real sender was tobyb@. Nothing between draft and send looked.

DESIGN (one owner, no growing word list). A draft is clean only when, after removing the few bracket forms that
are legitimate (markdown links, reference links, checkboxes) and quoted reply lines (start with ">"), NO square
bracket remains. Any other bracketed span is a placeholder by definition, whatever it says. Curly, double-angle
and unfinished-marker words (TODO, TBC, TBD, FILL IN, CONFIRM BEFORE SENDING, XXX, lorem ipsum) are refused too.
Rules live in RULES; the tests drop each one and prove a known-bad body then gets through.

Recipient: with --to, the address must equal (case-folded) one of the --thread-from senders, or the caller must
say --new-thread. With neither, the output says "recipient: NOT CHECKED" and never "ok".

Exit codes: 0 clean, 1 refused (lines named), 2 usage error (unreadable body, --to without a thread source).
Nothing is sent, read from a mailbox or written.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ALLOWED_BRACKETS = (
    re.compile(r"\[[^\[\]]+\]\([^)\s]*\)"),      # [text](url)
    re.compile(r"\[[^\[\]]+\]\[\d*\]"),          # [text][1]
    re.compile(r"^\s*\[[^\[\]]+\]:\s*\S+\s*$"),  # [1]: url
    re.compile(r"\[[ xX]\]"),                    # checkbox
)


def _brackets(line: str) -> str | None:
    rest = line
    for pat in ALLOWED_BRACKETS:
        rest = pat.sub("", rest)
    if "[" in rest or "]" in rest:
        return "bracketed placeholder"
    return None


def _pattern(pat: str, why: str):
    rx = re.compile(pat)
    return lambda line: why if rx.search(line) else None


RULES = {
    "brackets": _brackets,
    "curly": _pattern(r"\{\{.*?\}\}", "template placeholder {{ }}"),
    "angle": _pattern(r"<<.*?>>", "template placeholder << >>"),
    "markers": _pattern(r"\b(?:TODO|TBC|TBD|XXX+|FILL IN|CONFIRM BEFORE SENDING)\b", "unfinished marker"),
    "lorem": _pattern(r"(?i)\blorem ipsum\b", "filler text"),
}


def problems(body: str) -> list[tuple[int, str, str]]:
    found = []
    if not body.strip():
        return [(0, "empty draft", "")]
    for n, line in enumerate(body.splitlines(), 1):
        if line.lstrip().startswith(">"):
            continue
        for why in (rule(line) for rule in RULES.values()):
            if why:
                found.append((n, why, line.strip()[:100]))
                break
    return found


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--body-file", required=True)
    ap.add_argument("--to")
    ap.add_argument("--thread-from", action="append", default=[])
    ap.add_argument("--new-thread", action="store_true")
    a = ap.parse_args()
    if a.to and not (a.thread_from or a.new_thread):
        print("usage: --to needs --thread-from (the thread's real sender) or --new-thread", file=sys.stderr)
        return 2
    try:
        body = Path(a.body_file).read_text(encoding="utf-8")
    except OSError as exc:
        print(f"usage: cannot read body file: {exc}", file=sys.stderr)
        return 2
    bad = problems(body)
    for n, why, text in bad:
        print(f"REFUSED line {n}: {why}: {text}")
    if not a.to:
        recipient = "recipient: NOT CHECKED (no --to given)"
    elif a.thread_from:
        senders = {s.strip().lower() for s in a.thread_from}
        if a.to.strip().lower() in senders:
            recipient = "recipient: ok (matches a sender on the thread)"
        else:
            print(f"REFUSED recipient {a.to} is not a sender on the thread ({', '.join(sorted(senders))})")
            bad.append((0, "recipient mismatch", a.to))
            recipient = "recipient: MISMATCH"
    else:
        recipient = "recipient: new thread (address not verified against a sender)"
    print(recipient)
    print("DRAFT_REFUSED" if bad else "DRAFT_CLEAN")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

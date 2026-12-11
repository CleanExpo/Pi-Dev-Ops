#!/usr/bin/env python3
"""Weekly repeat-rate of failure kinds from upgrade-system ledger tables.

    repeat_rate.py LEDGER.md [LEDGER.md ...]

Reads markdown tables whose header has `date`, `kind` and `status` columns (see
skills/upgrade-system/SKILL.md). Counts rows per kind and per ISO week and lists kinds
seen more than once.

Exit 0: no recurrence after closure and no incomplete closed row.
Exit 1: a kind recurred after a row of that kind was closed, or a closed row has a blank
        column (the close rule).
Exit 2: unreadable input, no ledger rows, or a bad date. Unknown is never clean.
Stdlib only.
"""
from __future__ import annotations

import datetime as dt
import sys
from collections import defaultdict
from pathlib import Path

CLOSED = {"closed", "done"}


def parse_tables(text: str, src: str) -> list[dict]:
    rows, header = [], None
    for ln in text.splitlines():
        if not ln.strip().startswith("|"):
            header = None
            continue
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        low = [c.lower() for c in cells]
        if {"date", "kind", "status"} <= set(low):
            header = low
            continue
        if header is None or all(set(c) <= set("-: ") for c in cells):
            continue
        if len(cells) != len(header):
            raise ValueError(f"{src}: row has {len(cells)} cells, header has {len(header)}: {ln[:60]}")
        rows.append(dict(zip(header, cells), _src=src))
    return rows


def load(paths: list[str]) -> list[dict]:
    rows = []
    for p in paths:
        rows += parse_tables(Path(p).read_text(encoding="utf-8"), p)
    for r in rows:
        try:
            r["_date"] = dt.date.fromisoformat(r["date"])
        except ValueError:
            raise ValueError(f"{r['_src']}: bad date {r['date']!r} (need YYYY-MM-DD)")
        r["kind"] = r["kind"].strip().lower()
    return rows


def week(d: dt.date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def analyse(rows: list[dict]) -> tuple[list[str], list[str]]:
    """Return (report lines, failures)."""
    out, bad = [], []
    by_kind = defaultdict(list)
    for r in sorted(rows, key=lambda r: r["_date"]):
        by_kind[r["kind"]].append(r)
    per_week: dict[str, int] = defaultdict(int)
    repeats: dict[str, int] = defaultdict(int)
    for kind, rs in by_kind.items():
        for i, r in enumerate(rs):
            per_week[week(r["_date"])] += 1
            if i:
                repeats[week(r["_date"])] += 1
        if len(rs) > 1:
            out.append(f"REPEATED kind={kind} rows={len(rs)}")
        closed = [r for r in rs if r["status"].lower() in CLOSED]
        if closed:
            first = min(r["_date"] for r in closed)
            later = [r for r in rs if r["_date"] > first]
            if later:
                bad.append(f"RECURRED after closed: kind={kind} closed {first}, seen again {later[0]['_date']}")
    for r in rows:
        if r["status"].lower() in CLOSED:
            blank = [k for k, v in r.items() if not k.startswith("_") and not v]
            if blank:
                bad.append(f"INCOMPLETE closed row kind={r['kind']} date={r['date']}: blank {', '.join(blank)}")
    ws = sorted(per_week)
    out.append("rows per week: " + " ".join(f"{w}={per_week[w]}" for w in ws))
    out.append("repeat rows per week: " + " ".join(f"{w}={repeats[w]}" for w in ws))
    if len(ws) >= 2 and repeats[ws[-1]] and repeats[ws[-1]] >= repeats[ws[-2]]:
        out.append(f"TREND NOT FALLING: {ws[-2]}={repeats[ws[-2]]} -> {ws[-1]}={repeats[ws[-1]]}; the fix has not worked")
    return out, bad


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    try:
        rows = load(argv)
    except (OSError, ValueError) as e:
        print(f"ERROR {e}")
        return 2
    if not rows:
        print("ERROR no ledger rows found; an empty read is not a clean result")
        return 2
    out, bad = analyse(rows)
    print("\n".join(out + bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

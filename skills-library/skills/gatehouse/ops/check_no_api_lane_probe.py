#!/usr/bin/env python3
"""Exit 0 only if no file in this folder probes the openrouter or abliteration lanes.

A banned host (openrouter.ai) anywhere in a file is a violation. The generic lane name
"abliteration" is a violation on a line carrying a network-call marker (urlopen, requests,
curl, http:// or https://). This file and any tests folder are skipped. Usage: check_no_api_lane_probe.py [--root DIR]   (default: the folder this file is in)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

LANE_WORDS = ("openrouter.ai", "abliteration")
CALL_MARKERS = ("urlopen", "requests", "curl", "http://", "https://")


def scan(root: Path, skip: Path | None = None) -> list[str]:
    found = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path == skip or "tests" in path.relative_to(root).parts \
                or path.suffix in (".pyc",) or "__pycache__" in path.parts:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            found.append(f"{path.relative_to(root)}: unreadable file")
            continue
        for number, line in enumerate(text.splitlines(), 1):
            low = line.lower()
            if "openrouter.ai" in low or (any(w in low for w in LANE_WORDS)
                                          and any(m in low for m in CALL_MARKERS)):
                found.append(f"{path.relative_to(root)}:{number}: {line.strip()[:100]}")
    return found


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent))
    args = ap.parse_args(argv)
    found = scan(Path(args.root), skip=Path(__file__).resolve())
    for item in found:
        print("API-LANE PROBE: " + item)
    print("no_api_lane_probe: " + ("FAIL" if found else "ok"))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())

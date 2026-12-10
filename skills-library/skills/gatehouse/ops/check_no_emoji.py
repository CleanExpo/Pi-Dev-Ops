#!/usr/bin/env python3
"""Exit 1 if any file in this folder contains an emoji character.

Ranges checked: U+1F000-U+1FAFF, U+2600-U+27BF and U+FE0F. This file and any tests folder
are skipped. Usage: check_no_emoji.py [--root DIR]   (default: the folder this file is in)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

RANGES = ((0x1F000, 0x1FAFF), (0x2600, 0x27BF), (0xFE0F, 0xFE0F))


def is_emoji(ch: str) -> bool:
    return any(lo <= ord(ch) <= hi for lo, hi in RANGES)


def scan(root: Path, skip: Path | None = None) -> list[str]:
    found = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path == skip or "tests" in path.relative_to(root).parts \
                or "__pycache__" in path.parts:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            found.append(f"{path.relative_to(root)}: unreadable file")
            continue
        for number, line in enumerate(text.splitlines(), 1):
            bad = sorted({f"U+{ord(c):04X}" for c in line if is_emoji(c)})
            if bad:
                found.append(f"{path.relative_to(root)}:{number}: {' '.join(bad)}")
    return found


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent))
    args = ap.parse_args(argv)
    found = scan(Path(args.root), skip=Path(__file__).resolve())
    for item in found:
        print("EMOJI: " + item)
    print("no_emoji: " + ("FAIL" if found else "ok"))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())

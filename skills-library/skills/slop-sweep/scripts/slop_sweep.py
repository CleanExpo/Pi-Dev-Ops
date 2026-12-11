#!/usr/bin/env python3
"""slop-sweep: banned-pattern lint for client-facing copy.

Scans files or folders for the Nexus doctrine's banned phrases, emoji, brand names a
project must not show, and (in prose files) figures with no source on the same line.
Prints one line per hit as `file:line  kind "label"  text`.

Exit 0: files scanned, no hits. Exit 1: hits, or no files found (an empty scan is not a
pass). Exit 2: a config file that cannot be read.

    python3 slop_sweep.py [--exclude-brand NAME ...] [--config FILE] PATH [PATH ...]

The config file is JSON: {"brands": ["Name", ...], "phrases": ["extra phrase", ...]}.
Stdlib only. Ported from the Unite-Group portal console lint (check-console-copy.mjs).
"""
import argparse
import json
import os
import re
import sys

EXTENSIONS = {".md", ".mdx", ".txt", ".html", ".htm", ".ts", ".tsx", ".js", ".jsx",
              ".mjs", ".css", ".json"}
# Figures are only judged in prose. In code, '50%' is usually a width, not a claim.
PROSE = {".md", ".mdx", ".txt", ".html", ".htm"}

BANNED = [
    ("leverage", r"\bleverag(e|es|ed|ing)\b"),
    ("unleash", r"\bunleash(es|ed|ing)?\b"),
    ("transformative", r"\btransformative\b"),
    ("holistic", r"\bholistic(ally)?\b"),
    ("synergy", r"\bsynerg(y|ies|istic)\b"),
    ("journey", r"\bjourneys?\b"),
    ("in today's fast-paced world", r"in today['’]s fast[- ]paced world"),
    ("not just ... but", r"\bnot just\b[^.\n]{0,80}?\bbut\b"),
    ("it's important to note", r"\bit['’]?s important to note\b"),
]

EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF☀-➿⭐⭕⌚⌛⏩-⏺️]"
)

FIGURES = [
    re.compile(r"\b\d+(\.\d+)?\s?%"),
    re.compile(r"\b\d+(\.\d+)?x\b", re.I),
    re.compile(r"\b\d[\d,]*\+?\s+(clients|customers|businesses|users|reviews|brands)\b", re.I),
    re.compile(r"\btrusted by\b", re.I),
]
SOURCE_MARK = re.compile(r"https?://|\bsource:|\[\^|\(source", re.I)


def build_rules(brands, phrases):
    rules = [("banned phrase", label, re.compile(p, re.I)) for label, p in BANNED]
    for phrase in phrases:
        rules.append(("banned phrase", phrase, re.compile(r"\b" + re.escape(phrase) + r"\b", re.I)))
    for brand in brands:
        words = r"\s?".join(re.escape(w) for w in brand.split())
        rules.append(("brand name", brand, re.compile(r"\b" + words + r"\b", re.I)))
    return rules


def scan_text(text, rules, prose):
    hits = []
    for number, line in enumerate(text.splitlines(), start=1):
        found = [(kind, label) for kind, label, pattern in rules if pattern.search(line)]
        if EMOJI.search(line):
            found.append(("emoji", "emoji"))
        if prose and not SOURCE_MARK.search(line) and any(f.search(line) for f in FIGURES):
            found.append(("unsourced figure", "figure or proof claim with no source"))
        hits.extend((number, kind, label, line.strip()[:160]) for kind, label in found)
    return hits


def collect(target, out):
    if os.path.isfile(target):
        out.append(target)
        return
    if not os.path.isdir(target):
        return
    for root, dirs, files in os.walk(target):
        dirs[:] = sorted(d for d in dirs if d != "node_modules" and not d.startswith("."))
        for name in sorted(files):
            if os.path.splitext(name)[1].lower() in EXTENSIONS:
                out.append(os.path.join(root, name))


def main(argv):
    parser = argparse.ArgumentParser(description="Banned-pattern lint for client-facing copy.")
    parser.add_argument("paths", nargs="+")
    parser.add_argument("--exclude-brand", action="append", default=[],
                        help="a brand name that must not appear (repeatable)")
    parser.add_argument("--config", help='JSON file: {"brands": [...], "phrases": [...]}')
    args = parser.parse_args(argv)

    brands, phrases = list(args.exclude_brand), []
    if args.config:
        try:
            with open(args.config, encoding="utf-8") as handle:
                config = json.load(handle)
            if not isinstance(config, dict):
                raise ValueError("top level must be an object")
            for key, into in (("brands", brands), ("phrases", phrases)):
                values = config.get(key, [])
                if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                    raise ValueError(f'"{key}" must be a list of strings')
                into.extend(values)
        except (OSError, ValueError) as error:
            print(f"slop-sweep: cannot read config {args.config}: {error}", file=sys.stderr)
            return 2
    rules = build_rules(brands, phrases)

    missing = [path for path in args.paths if not os.path.exists(path)]
    if missing:
        for path in missing:
            print(f"slop-sweep: {path} does not exist; a named path that is missing is not a pass.",
                  file=sys.stderr)
        return 1

    files = []
    for path in args.paths:
        collect(path, files)
    if not files:
        print("slop-sweep: no files found to scan. An empty scan is not a pass.", file=sys.stderr)
        return 1

    total = 0
    for path in files:
        try:
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
        except (OSError, UnicodeDecodeError) as error:
            print(f"{path}  unreadable  {error}", file=sys.stderr)
            total += 1
            continue
        prose = os.path.splitext(path)[1].lower() in PROSE
        for number, kind, label, line in scan_text(text, rules, prose):
            print(f'{path}:{number}  {kind} "{label}"  {line}', file=sys.stderr)
            total += 1
    if total:
        print(f"slop-sweep: {total} problem(s) in {len(files)} file(s).", file=sys.stderr)
        return 1
    print(f"slop-sweep: {len(files)} file(s) clean.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

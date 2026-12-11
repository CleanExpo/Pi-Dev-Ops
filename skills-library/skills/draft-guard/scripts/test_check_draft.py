#!/usr/bin/env python3
"""Tests for check_draft.py (UNI-3421). Plain python3, no pytest needed.

Known-bad bodies are the real shapes that reached Phill on 10 and 16 Nov 2026 (references/known-bad-drafts).
Planted-fault tests then drop one rule at a time and prove a known-bad body gets through, so the controls
are shown able to fail.
"""
import importlib.util
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "check_draft.py"
REF = HERE.parent / "references"
BAD = sorted((REF / "known-bad-drafts").glob("*.txt"))
GOOD = REF / "known-good-draft.txt"


def load():
    spec = importlib.util.spec_from_file_location("check_draft", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


M = load()
fails = []


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)


# 1 fixtures present (a glob that matches nothing would make every loop below vacuous)
check("three known-bad fixtures present", len(BAD) == 3)
check("known-good fixture present", GOOD.is_file())

# 2 every known-bad body is refused, with a line number named
for f in BAD:
    r = run("--body-file", str(f))
    check(f"refuses {f.name} (exit 1)", r.returncode == 1)
    check(f"{f.name} names a line", "line " in r.stdout)

# 3 the known-good draft passes (links, checkbox, quoted lines are not placeholders)
r = run("--body-file", str(GOOD))
check("known-good draft passes", r.returncode == 0)
check("body-only run says recipient not checked", "recipient: NOT CHECKED" in r.stdout)

# 4 spot shapes
shapes_bad = {
    "fill in": "Total [FILL IN: amount]",
    "confirm": "[CONFIRM BEFORE SENDING: x]",
    "todo word": "TODO check the date",
    "tbc word": "Meeting on TBC",
    "tbd word": "Price is TBD",
    "curly": "Hello {{first_name}}",
    "angle": "Hello <<name>>",
    "lorem": "Lorem ipsum dolor",
    "bare bracket": "Pay on [payment date]",
    "nested": "[a / b [c]]",
}
for k, body in shapes_bad.items():
    check(f"bad shape refused: {k}", bool(M.problems(body)))
shapes_good = {
    "link": "See [the page](https://x.example/y) now",
    "ref link": "See [the page][1] now\n\n[1]: https://x.example",
    "checkbox": "- [x] done\n- [ ] later",
    "quoted": "> [FILL IN] quoted from earlier mail\nNew text.",
    "plain": "I will confirm by Friday 20 November.",
}
for k, body in shapes_good.items():
    check(f"good shape passes: {k}", not M.problems(body))

# 5 recipient must match a real sender on the thread (toby@ vs tobyb@, 16 Nov 2026)
r = run("--body-file", str(GOOD), "--to", "toby@ccwarehouse.com.au", "--thread-from", "tobyb@ccwarehouse.com.au")
check("wrong recipient refused", r.returncode == 1 and "recipient" in r.stdout)
r = run("--body-file", str(GOOD), "--to", "Tobyb@CCWarehouse.com.au", "--thread-from", "tobyb@ccwarehouse.com.au")
check("matching recipient passes (case folded)", r.returncode == 0 and "recipient: ok" in r.stdout)
r = run("--body-file", str(GOOD), "--to", "a@b.example", "--new-thread")
check("new thread passes, labelled unverified", r.returncode == 0 and "recipient: new thread" in r.stdout)
r = run("--body-file", str(GOOD), "--to", "a@b.example")
check("--to without --thread-from or --new-thread is a usage error", r.returncode == 2)
r = run("--body-file", str(HERE / "does-not-exist.txt"))
check("missing body file is a usage error, not a pass", r.returncode == 2)
empty = HERE / "_empty.tmp"
empty.write_text("   \n")
r = run("--body-file", str(empty))
empty.unlink()
check("empty body refused", r.returncode == 1)

# 6 planted faults: drop one rule, a bad body must now get through
for rule in list(M.RULES):
    saved = M.RULES.copy()
    del M.RULES[rule]
    got_through = [f.name for f in BAD if not M.problems(f.read_text())]
    shape_through = [k for k, b in shapes_bad.items() if not M.problems(b)]
    M.RULES.clear()
    M.RULES.update(saved)
    check(f"dropping rule '{rule}' lets something bad through", bool(got_through or shape_through))
check("rules restored after planted faults", len(M.RULES) >= 4)

print(f"\n{len(fails)} failed" if fails else "\nall passed")
sys.exit(1 if fails else 0)

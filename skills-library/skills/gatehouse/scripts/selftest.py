#!/usr/bin/env python3
"""Gatehouse harness self-tests. Every test works on a COPY in a temp folder, never a real run.

Usage: selftest.py <kill|kill-noresume|dup|sha|all>   (exit 0 = pass, 1 = fail)
       selftest.py worker <sandbox> [--ignore-ledger]   (internal)

kill           kill a worker with SIGKILL mid-step, restart it, and require that every
               step finished exactly once and no finished step ran again.
kill-noresume  the same, but the restarted worker ignores the ledger. This MUST fail;
               it is the negative control that proves the kill test can go red.
               `all` therefore passes only when kill-noresume FAILS.
dup            record the same finished unit twice; the ledger must hold one row.
sha            receipts for the wrong commit, a failed check, a missing check, a dirty
               tree and a pass followed by a fail must each be rejected by
               verify_evidence.py; a correct set passes.

Extracted from harness_selftest.py of the RA-8100 run (Mac Mini, 15/11/2026).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STEPS = ["S1", "S2", "S3"]


def sandbox() -> Path:
    box = Path(tempfile.mkdtemp(prefix="gatehouse-selftest-", dir=os.environ.get("GATEHOUSE_TMP")))
    subprocess.run([sys.executable, str(HERE / "gatehouse.py"), "--dir", str(box), "init",
                    "--run-id", "SELFTEST", "--ticket", "SELFTEST", "--goal", "harness self-test"],
                   check=True, stdout=subprocess.DEVNULL)
    return box


def gh(box: Path, *args: str) -> None:
    subprocess.run([sys.executable, str(HERE / "gatehouse.py"), "--dir", str(box), *args],
                   check=True, stdout=subprocess.DEVNULL)


def rows(box: Path, unit: str) -> int:
    return sum(1 for ln in (box / "ledger.md").read_text().splitlines() if ln.startswith(f"| {unit} |"))


def worker(box: Path, ignore_ledger: bool) -> None:
    for step in STEPS:
        if not ignore_ledger and rows(box, step):
            continue
        with (box / "exec.log").open("a") as fh:
            fh.write(f"start {step}\n")
        time.sleep(2.0 if step == "S2" else 0.1)
        tmp = box / f"{step}.out.tmp"
        tmp.write_text("done\n")
        os.replace(tmp, box / f"{step}.out")
        with (box / "exec.log").open("a") as fh:
            fh.write(f"finish {step}\n")
        gh(box, "ledger", step, "step done", f"{step}.out")


def test_kill(ignore_ledger_on_resume: bool) -> list[str]:
    box = sandbox()
    cmd = [sys.executable, str(Path(__file__).resolve()), "worker", str(box)]
    proc = subprocess.Popen(cmd)
    deadline = time.time() + 20
    while not rows(box, "S1") and time.time() < deadline:
        time.sleep(0.05)
    time.sleep(0.7)
    # Popen.kill() is the platform's hard kill: SIGKILL on POSIX, TerminateProcess on
    # Windows, where signal.SIGKILL does not exist (AttributeError, 20/11/2026).
    proc.kill()
    rc = proc.wait()
    log = (box / "exec.log").read_text()
    found = []
    # Prove the intended worker died from the kill, not by finishing on its own.
    if rc == 0:
        found.append("setup: the worker exited 0, so the kill did not terminate it")
    if "finish S2" in log or "start S2" not in log:
        found.append("setup: the worker was not killed in the middle of S2")
    subprocess.run(cmd + (["--ignore-ledger"] if ignore_ledger_on_resume else []), check=True)
    log = (box / "exec.log").read_text().splitlines()
    for step in STEPS:
        if log.count(f"finish {step}") != 1:
            found.append(f"{step} finished {log.count(f'finish {step}')} times, expected 1")
        if rows(box, step) != 1:
            found.append(f"{step} has {rows(box, step)} ledger rows, expected 1")
        if not (box / f"{step}.out").exists():
            found.append(f"{step} output is missing")
    if log.count("start S1") != 1:
        found.append(f"finished step S1 was started {log.count('start S1')} times, expected 1")
    if log.count("start S2") != 2:
        found.append(f"killed step S2 was started {log.count('start S2')} times, expected 2")
    shutil.rmtree(box, ignore_errors=True)
    return found


def test_dup() -> list[str]:
    box = sandbox()
    for _ in range(2):
        gh(box, "ledger", "UX", "same unit", "x.out")
    count = rows(box, "UX")
    shutil.rmtree(box, ignore_errors=True)
    return [] if count == 1 else [f"duplicate dispatch left {count} ledger rows, expected 1"]


def test_sha() -> list[str]:
    box = sandbox()
    good, other = "a" * 40, "b" * 40

    def verdict(name: str, receipts: list[dict], checks: list[str]) -> int:
        path = box / f"{name}.jsonl"
        path.write_text("".join(json.dumps(r) + "\n" for r in receipts))
        return subprocess.run([sys.executable, str(HERE / "verify_evidence.py"), str(path), good, "0", *checks],
                              stdout=subprocess.DEVNULL).returncode

    ok = {"check": "A1", "exit_code": 0, "sha": good, "dirty_files": 0}
    cases = {
        "correct": (verdict("correct", [ok], ["A1"]), 0),
        "wrong-sha": (verdict("wrong-sha", [dict(ok, sha=other)], ["A1"]), 1),
        "failed-check": (verdict("failed-check", [dict(ok, exit_code=1)], ["A1"]), 1),
        "missing-check": (verdict("missing-check", [ok], ["A1", "A2"]), 1),
        "dirty-tree": (verdict("dirty-tree", [dict(ok, dirty_files=3)], ["A1"]), 1),
        "stale-pass-then-fail": (verdict("stale", [ok, dict(ok, exit_code=1)], ["A1"]), 1),
    }
    shutil.rmtree(box, ignore_errors=True)
    return [f"{name}: verifier exit {got}, expected {want}" for name, (got, want) in cases.items() if got != want]


TESTS = {"kill": lambda: test_kill(False), "kill-noresume": lambda: test_kill(True), "dup": test_dup, "sha": test_sha}


def main(argv: list[str]) -> int:
    mode = argv[1] if len(argv) > 1 else ""
    if mode == "worker":
        worker(Path(argv[2]), "--ignore-ledger" in argv)
        return 0
    if mode == "all":
        failed = []
        for name, test in TESTS.items():
            found = test()
            expect_red = name == "kill-noresume"
            ok = bool(found) if expect_red else not found
            print(f"RESULT {name}: {'FAIL' if found else 'PASS'}"
                  f"{' (negative control, must fail)' if expect_red else ''} -> {'ok' if ok else 'WRONG'}")
            if not ok:
                failed.append(name)
        return 1 if failed else 0
    if mode not in TESTS:
        print(__doc__)
        return 2
    found = TESTS[mode]()
    for line in found:
        print("FAIL " + line)
    print(f"RESULT {mode}: {'FAIL' if found else 'PASS'}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

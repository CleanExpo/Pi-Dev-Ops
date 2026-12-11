"""Run every test that reads the skills-library copy, and list every failure (UNI-3842).

`sync_skills_library.py sync` calls run() after it writes a new copy and before it keeps the
new lock. The suite is every test marked `library_scan` under tests/ and evals/;
tests/test_library_scan_marker.py fails when a test reads the copy without that mark. Every
test runs, so a re-sync sees all of its failures at once, not one per release receipt.

The copy is staged first (`git add -A -- skills-library skills-library.lock`): several tests
list the tracked tree with `git ls-files`, so a new library file that was not staged would be
invisible to them, and a deleted one would still be listed."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

COMMAND = ("-m", "pytest", "-m", "library_scan", "-q", "-rfE", "--tb=line", "-p", "no:cacheprovider", "tests", "evals")


def run(root: Path) -> list[str]:
    """Every failing library_scan test as one line each; empty means the whole suite passed."""
    subprocess.run(["git", "-C", str(root), "add", "-A", "--", "skills-library", "skills-library.lock"],
                   check=True, capture_output=True)
    proc = subprocess.run([sys.executable, *COMMAND], cwd=root, capture_output=True, text=True)
    if proc.returncode == 0:
        return []
    failed = [line for line in proc.stdout.splitlines() if line.startswith(("FAILED ", "ERROR "))]
    # Exit 5 (no test collected), a collection crash or an interrupted run lists no FAILED line;
    # each is still a failure, never an empty pass.
    return failed or [f"library_scan suite exited {proc.returncode} with no failure listed: "
                      + (proc.stdout + proc.stderr).strip()[-1500:]]

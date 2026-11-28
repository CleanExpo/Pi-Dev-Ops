"""RA-8670 Done checks. Each subcommand's exit code is the evidence for one criterion.

Run from the repo root as:
    ./.venv/bin/python .claude/done/work/w_53abb342d7e8/checks.py <name> [arg]

`old-red` is the negative control for the whole contract: the driver and the
check that pass on HEAD must both be red on the pinned commit that carried the
defect, and the old test must pass there without the background sleeper, so the
red is the sleeper's doing and not an unrunnable tree.
"""
from __future__ import annotations

import io
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
PY = sys.executable
OLD = "d8d57d834542a71e09de5fea9955e2c64e1e36a3"
OLD_PATHS = ["tests", "mesh", "app", "conftest.py", "pyproject.toml"]  # what the old test imports
WORK = ".claude/done/work/w_53abb342d7e8/"
DRIVER = "tests/run_with_background_sleeper.py"
HOLD = ("tests/test_mesh_runner_hold_reporting.py::"
        "test_every_hold_line_is_timestamped_with_its_reason_and_a_long_hold_alerts")
NEW = ["tests/test_mesh_sleep_fake_isolation.py", "tests/test_no_handwritten_sleep_fake.py"]
MIGRATED = [
    "tests/test_mesh_runner_hold_reporting.py",
    "tests/test_mesh_quota_hold.py",
    "tests/test_mesh_run_journal_r2.py",
    "tests/test_mesh_fleet_state.py",
    "tests/test_mesh_node_health.py",
    "tests/test_mesh_runner_claim_reporting.py",
    "tests/test_mesh_runner_idle_autoclaim.py",
    "tests/test_mesh_version_gate.py",
]
ALLOWED_OUTSIDE_TESTS = {".github/file-length.baseline.txt", ".github/function-length.baseline.txt"}
QUIET = ["-q", "-p", "no:cacheprovider"]


def rc(cmd: list[str], cwd: Path = ROOT, timeout: int = 900, limit: int | None = None) -> int:
    """Exit code of `cmd`; a run that outlives `timeout` counts as killed (-9).

    `limit` sets the driver's own wall-clock limit (it exits 124 when it is hit).
    """
    env = dict(os.environ)
    if limit is not None:
        env["SLEEPER_LIMIT_SECONDS"] = str(limit)
    try:
        return subprocess.run(cmd, cwd=cwd, timeout=timeout, env=env).returncode
    except subprocess.TimeoutExpired:
        return -9


def guard() -> int:
    return rc([PY, "-m", "pytest", *NEW, *QUIET])


def migrated() -> int:
    return rc([PY, "-m", "pytest", *MIGRATED, *QUIET])


def twenty() -> int:
    for i in range(1, 21):
        code = rc([PY, str(ROOT / DRIVER), HOLD, *QUIET], timeout=300)
        print(f"run {i}/20 with background sleeper: exit {code}", flush=True)
        if code != 0:
            return 1
    return 0


def _scan(tree: Path) -> list[str]:
    """Violations HEAD's check reports for `tree`, one per line of its stdout."""
    code = ("import sys; sys.path.insert(0, sys.argv[1]); "
            "from pathlib import Path; import test_no_handwritten_sleep_fake as t; "
            "print('\\n'.join(t.find_violations(Path(sys.argv[2]))))")
    out = subprocess.run([PY, "-c", code, str(ROOT / "tests"), str(tree)],
                         capture_output=True, text=True, timeout=300)
    if out.returncode != 0:
        print(out.stderr)
        raise SystemExit(2)
    return [line for line in out.stdout.splitlines() if line.strip()]


def _old_fails_with_sleeper(old: Path) -> bool:
    """True once the old test fails (1) or hangs to the driver's limit (124).

    The old defect is a race between two threads, so one clean run does not
    clear it: up to five attempts, and one red attempt is the evidence.
    """
    for attempt in range(1, 6):
        code = rc([PY, str(ROOT / DRIVER), HOLD, *QUIET], cwd=old, timeout=300, limit=20)
        print(f"old tree, with sleeper, attempt {attempt}: exit {code} "
              "(1 = failed, 124 = hung to the limit)", flush=True)
        if code in (1, 124):
            return True
    return False


def old_red() -> int:
    """HEAD's driver and HEAD's check are both red on the pinned old tree."""
    if _scan(ROOT):
        print("FAIL: the check reports violations on HEAD")
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        blob = subprocess.run(["git", "archive", OLD, *OLD_PATHS], cwd=ROOT,
                              capture_output=True, check=True).stdout
        with tarfile.open(fileobj=io.BytesIO(blob)) as tar:
            tar.extractall(tmp)
        old = Path(tmp)
        alone = rc([PY, "-m", "pytest", HOLD, *QUIET], cwd=old, timeout=300)
        print(f"old tree, no sleeper: exit {alone} (must be 0)", flush=True)
        if alone != 0:
            return 1
        if not _old_fails_with_sleeper(old):
            return 1
        found = _scan(old)
        missing = [f for f in MIGRATED if not any(f in line for line in found)]
        print(f"old tree: check reports {len(found)} sites; files not reported: {missing}")
        return 1 if missing else 0


def scope(base: str = "origin/main") -> int:
    out = subprocess.run(["git", "diff", "--name-only", f"{base}...HEAD"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout.split()
    stray = [p for p in out if not (p.startswith("tests/") or p.startswith(WORK)
                                    or p in ALLOWED_OUTSIDE_TESTS)]
    needed = ["tests/mesh_helpers.py", *NEW, DRIVER, *MIGRATED]
    absent = [p for p in needed if p not in out]
    print(f"changed: {len(out)} paths; outside scope: {stray}; expected but absent: {absent}")
    return 1 if stray or absent else 0


def lint() -> int:
    files = ["tests/mesh_helpers.py", DRIVER, *NEW, *MIGRATED]
    steps = [
        [PY, "-m", "ruff", "check", *files],
        [PY, ".github/scripts/file_length_lint.py"],
        [PY, ".github/scripts/function_length_lint.py"],
    ]
    return 1 if any(rc(step) != 0 for step in steps) else 0


CHECKS = {"guard": guard, "migrated": migrated, "twenty": twenty,
          "old-red": old_red, "scope": scope, "lint": lint}

if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else ""
    if name not in CHECKS:
        print(f"usage: checks.py {{{'|'.join(CHECKS)}}}")
        raise SystemExit(2)
    raise SystemExit(CHECKS[name](*sys.argv[2:]))

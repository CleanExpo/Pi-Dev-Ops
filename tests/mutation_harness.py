"""Mutation harness for the UNI-2800 "seen red" meta-tests (D3, R11).

A mutant is the real module with one edit, copied into a temp tree together with the test
files, and run by a fresh interpreter (the one running this test). The harness proves four things:
(i) the unmutated copy passes the target test, (ii) the edit really changed the source,
(iii) the mutant is loaded from the temp tree, never from this repo (the test files derive
their root from __file__), and (iv) the target test, by exact id, is the one that fails.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TEST_SUPPORT = ("secret_bank_expected.py", "secret_bank_samples.py", "mutation_harness.py",
                "run_steps_fixture.py", "run_steps_helpers.py")
_FAILED = re.compile(r"^FAILED (\S+)", re.M)


def _copy_tree(dest, test_file):
    for rel in ("scripts/secret_bank.py", "mesh/run_steps.py", "tests/" + test_file):
        if (REPO / rel).exists():
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO / rel, dest / rel)
    (dest / "tests").mkdir(exist_ok=True)
    for name in TEST_SUPPORT:
        if (REPO / "tests" / name).exists():
            shutil.copy(REPO / "tests" / name, dest / "tests" / name)


def _pytest(root, node_id):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rf", node_id]
    proc = subprocess.run(cmd, cwd=str(root), env=env, capture_output=True, text=True, timeout=300)
    return proc.returncode, proc.stdout + proc.stderr


def run_mutant(test_file, test_name, edits):
    """edits: list of (relative path, old text, new text). Returns the mutant run's (rc, output).

    Raises AssertionError when the unmutated copy does not pass, or when an edit changes nothing.
    """
    node_id = "tests/%s::%s" % (test_file, test_name)
    with tempfile.TemporaryDirectory(prefix="uni2800-mut-") as tmp:
        root = Path(tmp)
        _copy_tree(root, test_file)
        rc, out = _pytest(root, node_id)
        assert rc == 0, "unmutated copy must pass first (i):\n" + out[-1500:]
        for rel, old, new in edits:
            path = root / rel
            source = path.read_text(encoding="utf-8")
            assert old in source and old != new, "mutation does not apply to %s (ii): %r" % (rel, old)
            path.write_text(source.replace(old, new, 1), encoding="utf-8")
        return _pytest(root, node_id)


def assert_goes_red(test_file, test_name, edits):
    """The mutant makes exactly the named test fail: rc 1 and its FAILED line (iv)."""
    rc, out = run_mutant(test_file, test_name, edits)
    failed = _FAILED.findall(out)
    want = "tests/%s::%s" % (test_file, test_name)
    assert rc == 1 and want in failed, "mutant did not turn %s red (rc=%s):\n%s" % (want, rc, out[-1500:])
